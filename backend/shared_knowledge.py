"""Read-only access to existing shared knowledge from the single-machine workbench."""

from threading import Lock
from time import monotonic

from memory.scope import PROJECT_ID
from relay_cluster.db import SCHEMA, ClusterError, Database
from relay_cluster.shared import SharedStore


class SharedKnowledge:
    def __init__(self, db, projects, *, error=None):
        self._db = db
        self._projects = projects
        self._lock = Lock()
        self._checked_at = float("-inf")
        self._status = {"state": "unchecked" if db else "disabled", "scoped_projects": len(projects)}
        if error:
            self._status.update(state="degraded", code=error)

    @classmethod
    def from_env(cls, env):
        projects = frozenset(item.strip() for item in env.get("RELAY_SHARED_KNOWLEDGE_PROJECTS", "").split(",")
                             if item.strip())
        if len(projects) > 16 or any(not PROJECT_ID.fullmatch(item) for item in projects):
            return cls(None, (), error="invalid_project_scope")
        if not env.get("DATABASE_URL"):
            return cls(None, projects, error="database_url_missing" if projects else None)

        # The workbench needs existing transport settings, independent of the
        # remote queue, learning and deployment settings used by a Coordinator.
        transport = {key: env[key] for key in (
            "RELAY_CLUSTER_EXPECTED_DB_HOST", "RELAY_CLUSTER_EXPECTED_DB_NAME", "RELAY_CLUSTER_DB_TRANSPORT",
            "RELAY_CLUSTER_LOCAL_DEV", "RELAY_CLUSTER_CA_FILE",
        ) if key in env}
        try:
            db = Database(env["DATABASE_URL"], transport, read_only=True)
        except ClusterError as error:
            return cls(None, projects, error=error.code)
        return cls(db, projects)

    def close(self):
        if self._db is not None:
            self._db.close()

    def includes(self, project):
        return project in self._projects

    def snapshot(self):
        return dict(self._status)

    def _record(self, state, **details):
        self._status = {"state": state, "scoped_projects": len(self._projects), **details}
        self._checked_at = monotonic()
        return self.snapshot()

    def _inspect(self, conn):
        row = conn.execute("""
            WITH namespace AS (SELECT oid FROM pg_namespace WHERE nspname='relay_cluster'),
            relations AS (
                SELECT oid,relname FROM pg_class WHERE relnamespace=(SELECT oid FROM namespace)
                  AND relname IN ('schema_version', 'knowledge')
            )
            SELECT COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()), false) AS tls,
                   COALESCE(has_schema_privilege(current_user, (SELECT oid FROM namespace), 'USAGE'), false)
                       AS schema_access,
                   COALESCE(has_table_privilege(current_user, (SELECT oid FROM relations WHERE relname='schema_version'),
                                                'SELECT'), false) AS version_access,
                   COALESCE(has_table_privilege(current_user, (SELECT oid FROM relations WHERE relname='knowledge'),
                                                'SELECT'), false) AS knowledge_access,
                   EXISTS(SELECT 1 FROM relations WHERE relname='schema_version') AS has_version,
                   EXISTS(SELECT 1 FROM relations WHERE relname='knowledge') AS has_knowledge
        """).fetchone()
        schema = (conn.execute("SELECT max(version) AS version FROM relay_cluster.schema_version").fetchone()["version"]
                  if row["schema_access"] and row["version_access"] else None)
        details = {"schema": schema, "tls": row["tls"], "permissions": {
            "schema": row["schema_access"], "version": row["version_access"], "knowledge": row["knowledge_access"],
        }}
        if not row["has_version"] or not row["has_knowledge"] or (schema is not None and schema != SCHEMA):
            return self._record("degraded", code="schema_unready", **details)
        if not all(details["permissions"].values()):
            return self._record("degraded", code="shared_access_denied", **details)
        if schema != SCHEMA:
            return self._record("degraded", code="schema_unready", **details)
        return self._record("ready", **details)

    def status(self):
        if self._db is None or monotonic() - self._checked_at < 10 or not self._lock.acquire(blocking=False):
            return self.snapshot()
        try:
            with self._db.transaction() as conn:
                return self._inspect(conn)
        except ClusterError as error:
            return self._record("degraded", code=error.code)
        finally:
            self._lock.release()

    def lookup(self, project, query):
        """Only current verified rows in an explicitly shared project may enter chat."""
        if not self.includes(project):
            return [], None
        if self._db is None:
            return [], self.snapshot()
        if not self._lock.acquire(blocking=False):
            return [], {"state": "degraded", "code": "shared_lookup_busy"}
        try:
            status = self.snapshot()
            # On a sustained outage avoid creating a new connection for every
            # dependent message. A later request is allowed to probe recovery.
            if status["state"] == "degraded" and monotonic() - self._checked_at < 10:
                return [], status
            with self._db.transaction() as conn:
                if status["state"] != "ready" or monotonic() - self._checked_at >= 10:
                    status = self._inspect(conn)
                if status["state"] != "ready":
                    return [], status
                return SharedStore(self._db).lookup(project, query, limit=4, conn=conn), status
        except ClusterError as error:
            return [], self._record("degraded", code=error.code)
        finally:
            self._lock.release()

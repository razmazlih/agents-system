"""Read-only access to existing shared knowledge from the single-machine workbench."""

from threading import Lock
from time import monotonic

from fastapi import APIRouter, Depends, Request

from backend.api_types import Project
from memory.postgres import KnowledgeDatabase, SharedDatabaseError
from memory.retrieval import tokens
from memory.scope import PROJECT_ID
from security.ingress import administrator


# Versions 1 through 10 have the same knowledge row format.
KNOWN_SCHEMAS = range(1, 11)
router = APIRouter(dependencies=[Depends(administrator)])


@router.get("/api/projects/{project}/learning/archive")
def experiment_archive(request: Request, project: Project):
    return request.app.state.memory.shared_knowledge.history(project)


def _projects(raw):
    values = frozenset(item.strip() for item in raw.split(",") if item.strip())
    if len(values) > 16 or any(not PROJECT_ID.fullmatch(item) for item in values):
        return None
    return values


class SharedKnowledge:
    def __init__(self, db, projects, history_projects, db_error):
        self._db = db
        self._db_error = db_error
        self._projects = projects
        self._history_projects = history_projects
        self._history_lock = Lock()
        self._lock = Lock()
        self._checked_at = float("-inf")
        self._status = {"state": "unchecked" if db else "disabled", "scoped_projects": len(projects or ())}
        error = "invalid_project_scope" if projects is None else db_error
        if error:
            self._status.update(state="degraded", code=error)

    @classmethod
    def from_env(cls, env):
        projects = _projects(env.get("RELAY_SHARED_KNOWLEDGE_PROJECTS", ""))
        history = _projects(env.get("RELAY_SHARED_LEARNING_PROJECTS", ""))
        db, error = None, None
        if env.get("DATABASE_URL"):
            try:
                db = KnowledgeDatabase(env["DATABASE_URL"], env)
            except SharedDatabaseError as exc:
                error = exc.code
        elif projects or history:
            error = "database_url_missing"
        return cls(db, projects, history, error)

    def history(self, project):
        if self._history_projects is None:
            return {"state": "degraded", "code": "invalid_project_scope", "experiments": []}
        if project not in self._history_projects:
            return {"state": "disabled", "experiments": []}
        if self._db_error:
            return {"state": "degraded", "code": self._db_error, "experiments": []}
        if not self._history_lock.acquire(blocking=False):
            return {"state": "degraded", "code": "shared_lookup_busy", "experiments": []}
        try:
            with self._db.transaction() as conn:
                version = conn.execute("SELECT max(version) AS version FROM relay_cluster.schema_version").fetchone()
                if version["version"] not in range(6, 11):
                    raise SharedDatabaseError("schema_unready")
                # Only public summary columns. Protected plans, cohort seeds, full
                # metrics, strategy configurations and pending jobs stay in storage.
                rows = conn.execute("""
                    SELECT left(id,64) AS id, left(state,24) AS state, left(area,80) AS area,
                           left(model,200) AS model, left(reason,100) AS reason, created_at, updated_at,
                           CASE WHEN gains ~ '^[0-9]{1,2}$' THEN gains::int END AS gains,
                           CASE WHEN losses ~ '^[0-9]{1,2}$' THEN losses::int END AS regressions,
                           CASE WHEN n ~ '^[0-9]{1,2}$' THEN n::int END AS paired
                    FROM (SELECT id,state,area,model,reason,created_at,updated_at,
                                 metrics#>>'{fresh,gains}' AS gains, metrics#>>'{fresh,regressions}' AS losses,
                                 metrics#>>'{fresh,paired}' AS n
                          FROM relay_cluster.learning_experiments WHERE project=%s
                          ORDER BY created_at DESC,id DESC LIMIT 30) AS recent
                    ORDER BY created_at DESC,id DESC
                """, (project,)).fetchall()
            return {"state": "ready", "experiments": rows}
        except SharedDatabaseError as error:
            return {"state": "degraded", "code": error.code, "experiments": []}
        finally:
            self._history_lock.release()

    def includes(self, project):
        return self._projects is not None and project in self._projects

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
        if not row["has_version"] or not row["has_knowledge"] or (schema is not None and schema not in KNOWN_SCHEMAS):
            return self._record("degraded", code="schema_unready", **details)
        if not all(details["permissions"].values()):
            return self._record("degraded", code="shared_access_denied", **details)
        if schema not in KNOWN_SCHEMAS:
            return self._record("degraded", code="schema_unready", **details)
        return self._record("ready", **details)

    def status(self):
        if self._projects is None or self._db is None or monotonic() - self._checked_at < 10 or not self._lock.acquire(blocking=False):
            return self.snapshot()
        try:
            with self._db.transaction() as conn:
                return self._inspect(conn)
        except SharedDatabaseError as error:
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
                return self._lookup(conn, project, query), status
        except SharedDatabaseError as error:
            return [], self._record("degraded", code=error.code)
        finally:
            self._lock.release()

    @staticmethod
    def _lookup(conn, project, query):
        if type(query) is not str or not query.strip() or "\0" in query or len(query.encode()) > 16_384:
            raise ValueError("Invalid lookup")
        patterns = [f"%{term}%" for term in dict.fromkeys(tokens(query))][:16]
        if not patterns:
            return []
        rows = conn.execute(
            "SELECT id,version,body FROM relay_cluster.knowledge WHERE project=%s "
            "AND body->>'verification'='verified' "
            "AND (lower(body->>'title') LIKE ANY(%s) OR lower(body->>'body') LIKE ANY(%s)) "
            "ORDER BY updated_at DESC,id LIMIT 4",
            (project, patterns, patterns),
        ).fetchall()
        return [dict(id=row["id"], version=row["version"], kind=row["body"]["kind"],
                     title=row["body"]["title"], body=row["body"]["body"],
                     provenance=row["body"]["provenance"], scope=row["body"]["scope"]) for row in rows]

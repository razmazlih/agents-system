"""Project source history, independent of the lifetime or content of a chat.

The broker owns immutable bytes and checks. The application owns the pointer
to a verified revision. All transitions run inside the caller's write transaction.
"""

import re


SCHEMA = """CREATE TABLE project_revisions (
    sequence INTEGER PRIMARY KEY,
    project TEXT NOT NULL REFERENCES projects(id),
    project_scope TEXT NOT NULL,
    revision TEXT NOT NULL,
    parent_revision TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    run_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(project, revision),
    UNIQUE(project, parent_revision)
)"""


def head(db, project):
    # The general inbox can contain many unrelated one-off builds.
    if project == "default":
        return None
    row = db.execute("""
        SELECT revision,project_scope,run_id FROM project_revisions
        WHERE project=? ORDER BY sequence DESC LIMIT 1
    """, (project,)).fetchone()
    return dict(row) if row else None


def conflict(db, project, route, *, except_run=None):
    if not route or not route.get("project_scope") or route.get("intent") == "test":
        return None
    current = head(db, project) or {}
    if (project == "default" or current.get("revision") != (route.get("base") or {}).get("revision")
            or current and route["project_scope"] != current["project_scope"]):
        return "project_changed"
    # Explicit engineering writes can have a NULL intent. Only an affirmative
    # read-only check may run alongside another writer.
    if db.execute("""
        SELECT 1 FROM conversations c JOIN conversation_runs r ON r.conversation=c.id
        JOIN conversation_run_events e ON e.run_id=r.id AND e.kind='delivery.route'
        WHERE c.project=? AND r.status IN ('queued','running') AND r.id IS NOT ?
          AND json_extract(e.detail,'$.project_scope') IS NOT NULL
          AND json_extract(e.detail,'$.intent') IS NOT 'test' LIMIT 1
    """, (project, except_run)).fetchone():
        return "project_busy"
    return None


def record(db, project, run_id, route, result, timestamp):
    """Recheck the exact parent before publishing. Keep a losing branch in its own chat."""
    if (not route or not route.get("project_scope") or route.get("intent") == "test"
            or result.get("simulated") is not False):
        return
    evidence, proof = result.get("engineering") or {}, result.get("delivery") or {}
    parent = (route.get("base") or {}).get("revision")
    revision, source, archive = (proof.get(key) for key in ("revision", "source_sha256", "sha256"))
    if ((result.get("completion") or {}).get("status") not in {"verified", "waiting_for_delivery"}
            or (result.get("verification") or {}).get("status") != "passed"
            or not re.fullmatch("[0-9a-f]{32}", str(revision))
            or not re.fullmatch("[0-9a-f]{32}", route["project_scope"])
            or not all(re.fullmatch("[0-9a-f]{64}", str(value)) for value in (source, archive))
            or proof.get("parent_revision") != parent or revision != evidence.get("revision")
            or source != evidence.get("source_sha256") or archive != evidence.get("archive_sha256")):
        raise ValueError("Missing verified project revision")
    if conflict(db, project, route, except_run=run_id) or db.execute(
            "SELECT 1 FROM project_revisions WHERE project=? AND revision=?", (project, revision)).fetchone():
        result["completion"] = {"status": "project_conflict"}
        return
    db.execute("""
        INSERT INTO project_revisions
            (project,project_scope,revision,parent_revision,source_sha256,sha256,run_id,created_at)
        VALUES(?,?,?,?,?,?,?,?)
    """, (project, route["project_scope"], revision, parent or "", source, archive, run_id, timestamp))

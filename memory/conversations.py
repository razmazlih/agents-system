"""Project-scoped conversation state and atomic execution transitions."""

from __future__ import annotations

import json
import re
import uuid

from . import project_revisions
from .conversation_research import expire_review
from .knowledge import Knowledge
from .passages import PassageQuery
from .scope import PROJECT_ID
from .store import checked_limit, decoded, identifier, now, packed, text_field

ACTIVE = {"queued", "running"}
TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
MODES = {"auto", "direct", "specialist", "multi_agent", "workflow", "dynamic"}
MAX_DISPATCHES = 3
MAX_NODE_ATTEMPTS = 4
MAX_ENGINEERING_CURSOR_BYTES = 262_144
MAX_CONSTRUCTION_CURSOR_BYTES = 409_600
INTERRUPTED = {"code": "interrupted", "message": "Execution was interrupted", "retryable": True}


class ConversationConflict(ValueError):
    """The requested change conflicts with the current persisted conversation state."""


class ProjectConflict(ConversationConflict):
    def __init__(self, code):
        self.code = code
        super().__init__("Another build is in progress in this project." if code == "project_busy"
                         else "The project changed. Review the latest version before resending.")


def build_project(conversation):
    """Stable managed scope for one new build, independent of its display name."""
    return "quick-" + identifier(conversation)


class AttemptLimit(ValueError):
    """The persisted attempt limit for a step has been reached."""


def seed_projects(db):
    """Expose legacy projects backed by tasks or notes without rewriting those records."""
    timestamp = now()
    db.execute("INSERT INTO projects VALUES('default', 'Default', ?, ?)", (timestamp, timestamp))
    rows = db.execute("""
        SELECT project, min(created_at), max(updated_at)
        FROM (SELECT project, created_at, updated_at FROM tasks
              UNION ALL SELECT project, created_at, updated_at FROM notes)
        GROUP BY project
    """)
    for project, created, updated in rows:
        if PROJECT_ID.fullmatch(project):
            db.execute("""
                INSERT INTO projects VALUES(?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET created_at=excluded.created_at, updated_at=excluded.updated_at
            """, (project, project, created, updated))


def _project(value):
    if not isinstance(value, str) or not PROJECT_ID.fullmatch(value):
        raise ValueError("Invalid project identifier")
    return value


def _title(value):
    text_field(value, "title", 400)
    if len(value) > 100:
        raise ValueError("Title exceeds 100 characters")
    return value.strip()


def _cursor(value):
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise ValueError("Invalid event or message cursor")
    return value


def recover_usage(usage):
    """Charge reservations whose provider response was lost on process exit."""
    if usage.get("pending_calls", 0):
        usage = dict(usage)
        usage["uncertain_calls"] += usage["pending_calls"]
        usage["input_tokens"] += usage["reserved_input_tokens"]
        usage["output_tokens"] += usage["reserved_output_tokens"]
        usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
        usage.update(pending_calls=0, reserved_tokens=0, reserved_input_tokens=0,
                     reserved_output_tokens=0, reserved_cost_usd=0)
    return usage


class ConversationStore:
    def __init__(self, store):
        self._store = store
        self._db = store._db

    def projects(self, limit=100, *, after=None):
        beginning = "" if after is None else _project(after)
        with self._store._lock:
            return [dict(row) for row in self._db.execute(
                "SELECT * FROM projects WHERE id>? ORDER BY id LIMIT ?",
                (beginning, checked_limit(limit, 100)))]

    def create_project(self, project, title, *, actor):
        with self._store._write():
            return self._insert_project(project, title, actor)

    def _insert_project(self, project, title, actor, timestamp=None):
        data = {"id": _project(project), "title": _title(title),
                "created_at": timestamp or now()}
        data["updated_at"] = data["created_at"]
        inserted = self._db.execute(
            "INSERT OR IGNORE INTO projects VALUES(:id,:title,:created_at,:updated_at)", data)
        if not inserted.rowcount:
            raise ConversationConflict("Project already exists")
        self._store._audit(actor, "project.create", {"project": project})
        return data

    def rename_project(self, project, title, *, expected_title, actor):
        title = _title(title)
        with self._store._write():
            saved = self.project(project)
            if saved["title"] == title:
                return saved
            if saved["title"] != _title(expected_title):
                raise ConversationConflict("Project name changed. Refresh and try again.")
            self._db.execute("UPDATE projects SET title=?,updated_at=? WHERE id=?", (title, now(), project))
            self._store._audit(actor, "project.rename", {"project": project})
            return self.project(project)

    def _require_project(self, project):
        if not self._db.execute("SELECT 1 FROM projects WHERE id=?", (_project(project),)).fetchone():
            raise KeyError("Resource unavailable")

    def project(self, project):
        with self._store._lock:
            data = decoded(self._db.execute(
                "SELECT * FROM projects WHERE id=?", (_project(project),)).fetchone())
            if current := project_revisions.head(self._db, project):
                data["revision"] = current["revision"]
            return data

    def builds(self, project):
        with self._store._lock:
            self._require_project(project)
            return [dict(row) for row in self._db.execute("""
                SELECT revision,nullif(parent_revision,'') AS parent_revision,source_sha256,sha256,created_at
                FROM project_revisions WHERE project=? ORDER BY sequence DESC LIMIT 24
            """, (project,))]

    def build(self, project, revision):
        with self._store._lock:
            return decoded(self._db.execute("""
                SELECT project_scope,revision,source_sha256,sha256,run_id FROM project_revisions
                WHERE project=? AND revision=?
            """, (_project(project), revision)).fetchone())

    def conversations(self, project, limit=100, *, before=None):
        with self._store._lock:
            self._require_project(project)
            params = [project]
            boundary = ""
            if before is not None:
                boundary = "AND (created_at,id)<(?,?)"
                params.extend((self._conversation(project, before)["created_at"], before))
            params.append(checked_limit(limit, 100))
            return [dict(row) for row in self._db.execute(
                f"""SELECT * FROM conversations WHERE project=? {boundary}
                    ORDER BY created_at DESC, id DESC LIMIT ?""", params)]

    def register_legacy_project(self, project, timestamp):
        # Called only while the legacy writer holds the same SQLite transaction.
        if PROJECT_ID.fullmatch(project):
            self._db.execute("INSERT OR IGNORE INTO projects VALUES(?,?,?,?)",
                             (project, project, timestamp, timestamp))

    def created_conversation(self, project, conversation):
        with self._store._lock:
            try:
                return self._conversation(project, conversation)
            except KeyError:
                if project != "default":
                    return None
                # Only a creation receipt can follow the initial draft to its
                # deterministic project. Transcript reads stay strictly scoped.
                return self.created_conversation(build_project(conversation), conversation)

    def create_conversation(self, project, title, *, actor, conversation=None):
        data = {"id": conversation or uuid.uuid4().hex, "project": _project(project), "title": _title(title),
                "created_at": now()}
        data["updated_at"] = data["created_at"]
        with self._store._write():
            self._require_project(project)
            saved = self.created_conversation(project, conversation) if conversation else None
            if saved:
                if saved["title"] != data["title"]:
                    raise ConversationConflict("This request key belongs to a different conversation")
                return saved
            self._db.execute(
                "INSERT INTO conversations VALUES(:id,:project,:title,:created_at,:updated_at)", data)
            self._db.execute("UPDATE projects SET updated_at=? WHERE id=?", (data["updated_at"], project))
            self._store._audit(actor, "conversation.create", {"project": project, "conversation": data["id"]})
        return data

    def delete_conversation(self, project, conversation, *, actor):
        expire_review(self, project, conversation)
        with self._store._write():
            self._conversation(project, conversation)
            if self._db.execute("""
                SELECT 1 FROM conversation_runs WHERE conversation=? AND status IN ('queued','running')
            """, (conversation,)).fetchone():
                raise ConversationConflict("Finish or cancel the active conversation run before deleting it")
            self._db.execute("DELETE FROM conversations WHERE project=? AND id=?", (project, conversation))
            self._store._audit(actor, "conversation.delete", {"project": project, "conversation": conversation})

    def _conversation(self, project, conversation):
        return decoded(self._db.execute(
            "SELECT * FROM conversations WHERE project=? AND id=?",
            (_project(project), identifier(conversation))).fetchone())

    def _run_row(self, project, conversation, run_id, fields="r.*"):
        # Field expressions are internal constants, never client input.
        row = self._db.execute(
            f"""SELECT {fields} FROM conversation_runs AS r
                JOIN conversations AS c ON c.id=r.conversation
                WHERE c.project=? AND c.id=? AND r.id=?""",
            (_project(project), identifier(conversation), identifier(run_id))).fetchone()
        if row is None:
            raise KeyError("Resource unavailable")
        return row

    def _latest(self, conversation):
        return self._db.execute(
            "SELECT id FROM conversation_runs WHERE conversation=? ORDER BY sequence DESC LIMIT 1",
            (conversation,)).fetchone()

    def _resumable(self, record, latest):
        if record.get("strategy") in {"research", "local_page"}:
            return False
        eligible = (record["id"] == latest and record["dispatches"] < MAX_DISPATCHES
                    and (record["status"] in {"cancelled", "interrupted"}
                         or record["status"] == "failed" and record["error"]["retryable"]))
        return eligible and self._db.execute("""
            SELECT 1 FROM conversation_run_steps WHERE run_id=? AND checkpoint IS NULL AND attempts>=?
        """, (record["id"], MAX_NODE_ATTEMPTS)).fetchone() is None

    def _partial_answer(self, info):
        if info["status"] == "completed":
            return
        rows = self._db.execute("""
            SELECT id,kind,detail FROM conversation_run_events WHERE run_id=?
            AND kind IN ('answer_delta','answer_reset') AND id>=COALESCE((
                SELECT max(id) FROM conversation_run_events WHERE run_id=? AND kind='answer_reset'
            ),0) ORDER BY id
        """, (info["id"], info["id"]))
        fragments = []
        for row in rows:
            info["answer_cursor"] = row["id"]
            if row["kind"] == "answer_delta":
                fragments.append(json.loads(row["detail"])["text"])
        if fragments:
            info["partial_answer"] = "".join(fragments)

    def _run(self, project, conversation, run_id):
        data = decoded(self._run_row(project, conversation, run_id), "plan", "result", "error", "usage")
        data.pop("sequence")
        if data.pop("dynamic_requested"):
            data["mode"] = "dynamic"
        data["project"] = project
        if self._db.execute("SELECT 1 FROM engineering_conversation_runs WHERE run_id=?", (run_id,)).fetchone():
            data["strategy"] = "engineering"
        elif data["plan"] and data["plan"].get("strategy") in (
                "repository", "application", "skill", "research", "capabilities", "local_page"):
            data["strategy"] = data["plan"]["strategy"]
        if data.get("strategy") in {"engineering", "application", "repository"}:
            route = self._db.execute("""
                SELECT detail FROM conversation_run_events WHERE run_id=? AND kind='delivery.route' LIMIT 1
            """, (run_id,)).fetchone()
            if route:
                data["delivery_route"] = json.loads(route["detail"])
        receipt = self._db.execute("""
            SELECT kind, detail, created_at FROM conversation_run_events
            WHERE run_id=? AND kind IN ('run.request', 'run.submitted') ORDER BY id LIMIT 1
        """, (run_id,)).fetchone()
        if receipt:
            data["submission_receipt"] = {"accepted_at": receipt["created_at"]}
            if receipt["kind"] == "run.request":
                data["submission_receipt"].update(json.loads(receipt["detail"]))
        data["resumable"] = self._resumable(data, self._latest(conversation)["id"])
        self._partial_answer(data)
        data["steps"] = {row["node_id"]: decoded(row, "checkpoint") for row in self._db.execute(
            "SELECT node_id, attempts, checkpoint FROM conversation_run_steps WHERE run_id=?", (run_id,))}
        if data.get("delivery_route") and data["status"] == "failed":
            code = (data.get("error") or {}).get("code")
            blocked = code in {"broker_unavailable", "sandbox_unavailable", "workspace_required", "conflict",
                               "denied", "capability_denied", "scope_denied", "dependency_approval_required",
                               "model_unavailable", "ollama_offline", "model_not_installed", "review_expired",
                               "revision_capacity", "revision_storage_unavailable", "revision_unavailable",
                               "delivery_unavailable", "delivery_capacity"}
            partial = any(step["checkpoint"] is not None for step in data["steps"].values())
            data["completion"] = {"status": "blocked" if blocked else "partial" if partial else "unverified"}
        return data

    def run(self, project, conversation, run_id):
        expire_review(self, project, conversation)
        with self._store._lock:
            return self._run(project, conversation, run_id)

    def status(self, project, conversation, run_id):
        expire_review(self, project, conversation)
        with self._store._lock:
            return self._run_row(project, conversation, run_id, "r.status")["status"]

    def conversation(self, project, conversation, *, before=None, limit=100):
        expire_review(self, project, conversation)
        limit = checked_limit(limit, 100)
        boundary = 2**63 - 1 if before is None else _cursor(before) - 1
        with self._store._lock:
            data = self._conversation(project, conversation)
            messages = [decoded(row, "replies") for row in self._db.execute("""
                SELECT id, role, content, run_id, created_at, replies FROM conversation_messages
                WHERE conversation=? AND id<=? ORDER BY id DESC LIMIT ?
            """, (conversation, boundary, limit + 1))]
            messages, overflow = messages[:limit], len(messages) > limit
            locators = {f"{conversation}/{message['id']}": message for message in messages}
            if locators:
                slots = ",".join("?" for _ in locators)
                for row in self._db.execute(f"""
                    SELECT DISTINCT locator FROM project_memory
                    WHERE project=? AND source_kind='conversation' AND locator IN ({slots})
                """, (project, *locators)):
                    locators[row["locator"]]["memory_saved"] = True
            for message in messages:
                if message["replies"] is None:
                    del message["replies"]
            data["messages"] = list(reversed(messages))
            if current := project_revisions.head(self._db, project):
                data["project_revision"] = current["revision"]
            data["next_cursor"] = messages[-1]["id"] if overflow else None
            ids = tuple(dict.fromkeys(message["run_id"] for message in messages))
            placeholders = ",".join("?" for _ in ids) or "NULL"
            latest = self._latest(conversation)
            data["runs"] = []
            for row in self._db.execute(f"""
                SELECT id,status,CASE WHEN dynamic_requested THEN 'dynamic' ELSE mode END AS mode,
                    strength,error,dispatches,created_at,updated_at,
                    json_extract(plan,'$.strategy') AS plan_strategy,
                    CASE WHEN status='completed' AND json_extract(plan,'$.strategy')='research'
                         THEN json_extract(result,'$.sources') END AS web_sources,
                    EXISTS(SELECT 1 FROM engineering_conversation_runs WHERE run_id=r.id) AS engineering
                FROM conversation_runs AS r WHERE conversation=? AND id IN ({placeholders})
                ORDER BY sequence
            """, (conversation, *ids)):
                info = decoded(row, "error", "web_sources")
                web_sources = info.pop("web_sources")
                if web_sources:
                    info["web_sources"] = [
                        {"id": source["id"], "url": source["url"], "title": source["title"],
                         "excerpt": source["excerpt"][:240]}
                        for source in web_sources]
                plan_strategy = info.pop("plan_strategy")
                if info.pop("engineering"):
                    info["strategy"] = "engineering"
                elif plan_strategy in {"repository", "application", "skill", "research", "capabilities", "local_page"}:
                    info["strategy"] = plan_strategy
                info["resumable"] = self._resumable(info, latest["id"])
                self._partial_answer(info)
                data["runs"].append(info)
            return data

    def _web_excluded(self, conversation):
        """Read the durable request events under the same lock as the validated origin."""
        return self._db.execute("""
            SELECT 1 FROM conversation_runs r
            JOIN conversation_run_events e ON e.run_id=r.id AND e.kind='run.request'
            WHERE r.conversation=? AND json_extract(e.detail,'$.exclude_chat_web')=1 LIMIT 1
        """, (conversation,)).fetchone() is not None

    def delivery_context(self, project, conversation):
        """Select project files independently from this thread's private turns."""
        expire_review(self, project, conversation)
        with self._store._lock:
            self._conversation(project, conversation)
            head = self._db.execute("""
                SELECT id,status FROM conversation_runs WHERE conversation=? ORDER BY sequence DESC LIMIT 1
            """, (conversation,)).fetchone()
            recent = self.routing_turns(conversation)
            exclude_web = self._web_excluded(conversation)
            row = self._db.execute("""
                SELECT id AS run_id, CASE WHEN json_type(result,'$.delivery')='object' THEN 'engineering'
                            ELSE json_extract(plan,'$.strategy') END AS mode,
                       coalesce(json_extract(result,'$.delivery.revision'),
                                json_extract(result,'$.application.candidate_revision'),
                                json_extract(result,'$.repository.adoption.candidate_revision')) AS revision,
                       json_extract(result,'$.application.base_revision') AS base,
                       (SELECT json_extract(e.detail,'$.project_scope')
                          FROM conversation_run_events e
                         WHERE e.run_id=conversation_runs.id AND e.kind='delivery.route'
                         LIMIT 1) AS project_scope
                FROM conversation_runs
                WHERE conversation=? AND status='completed'
                AND (json_type(result,'$.delivery')='object'
                     OR json_type(result,'$.application')='object'
                     OR json_type(result,'$.repository.adoption')='object')
                ORDER BY sequence DESC LIMIT 1
            """, (conversation,)).fetchone()
            artifact = dict(row) if row else None
            artifact_is_latest = bool(artifact and artifact.pop("run_id") == head["id"])
            scope = artifact.pop("project_scope") if artifact else None
            current = project_revisions.head(self._db, project)
            if current and artifact and artifact["mode"] == "engineering" and scope != current["project_scope"]:
                # A pre-upgrade delivery lives under its conversation ID. A
                # sibling's newer project build must never retarget that chat.
                current = None
            if current and (not artifact or artifact["mode"] == "engineering"):
                artifact = {"mode": "engineering", "revision": current["revision"], "base": None}
                artifact_is_latest = not head or current["run_id"] == head["id"]
            return {"head": head["id"] if head else None, "active": bool(head and head["status"] in ACTIVE),
                    "project_build": current,
                    "artifact": artifact, "artifact_is_latest": artifact_is_latest,
                    "recent": [item["content"] for item in recent if item["role"] == "user"],
                    "turns": recent, "exclude_chat_web": exclude_web}

    def routing_turns(self, conversation, before=None):
        """Only completed exchanges can bind values. Keep chronological role boundaries."""
        with self._store._lock:
            rows = self._db.execute("""
                SELECT m.role,substr(m.content,1,601) AS content FROM conversation_messages m
                JOIN conversation_runs r ON r.id=m.run_id
                WHERE m.conversation=? AND r.status='completed'
                  AND (? IS NULL OR r.sequence < (SELECT sequence FROM conversation_runs WHERE id=?))
                ORDER BY m.id DESC LIMIT 12
            """, (conversation, before, before)).fetchall()
        return [dict(row) for row in reversed(rows)]

    def previous_public_search(self, project, conversation, *, before_sequence=None):
        """Reuse only the immediately preceding successfully dispatched public search."""
        with self._store._lock:
            self._conversation(project, conversation)
            row = self._db.execute("""
                SELECT coalesce(json_extract(r.plan,'$.web_search.arguments.query'),
                                json_extract(a.arguments,'$.query')) AS query
                FROM conversation_runs r
                LEFT JOIN integration_approvals a ON a.id=r.id AND a.project=? AND a.capability='research.run'
                WHERE r.id=(SELECT id FROM conversation_runs WHERE conversation=?
                            AND (? IS NULL OR sequence<?) ORDER BY sequence DESC LIMIT 1)
                AND r.status='completed' AND json_extract(r.plan,'$.strategy')='research'
                AND COALESCE(json_extract(r.plan,'$.individual_query_review'), 0)=0
                AND json_array_length(r.result,'$.sources')>0
                AND ((json_extract(r.plan,'$.web_search.status')='completed'
                      AND json_array_length(r.plan,'$.web_search.arguments.sources')=0)
                     OR (a.status='completed' AND json_array_length(a.arguments,'$.sources')=0))
                """, (project, conversation, before_sequence, before_sequence)).fetchone()
            return row["query"] if row else None

    def public_search_origin(self, project, run_id, query):
        """Read the immutable user turn and, only for a derived query, its last public search."""
        with self._store._lock:
            row = self._db.execute("""
                SELECT m.content, r.conversation, r.sequence FROM conversation_runs r
                JOIN conversation_messages m ON m.run_id=r.id AND m.conversation=r.conversation
                JOIN conversations c ON c.id=r.conversation
                WHERE c.project=? AND r.id=? AND r.status='running' AND m.role='user' AND m.replies IS NULL
                """, (project, run_id)).fetchone()
            if not row:
                return "", None, True
            prompt = row["content"].strip()
            previous = None if query == prompt else self.previous_public_search(
                project, row["conversation"], before_sequence=row["sequence"])
            return prompt, previous, self._web_excluded(row["conversation"])

    def context(self, conversation, run_id, *, max_chars=6000, max_messages=12, user_only=False):
        """Return bounded, query-relevant passages preceding the target user turn."""
        with self._store._lock:
            target = self._db.execute("""SELECT id,content FROM conversation_messages
                WHERE conversation=? AND run_id=? AND role='user'""", (conversation, run_id)).fetchone()
            if target is None:
                return []
            rows = [dict(row) for row in self._db.execute("""
                SELECT m.role,m.content,m.replies FROM conversation_messages m
                JOIN conversation_runs r ON r.id=m.run_id
                WHERE m.conversation=? AND m.id < ? AND r.status='completed' AND (?=0 OR m.role='user')
                ORDER BY m.id DESC LIMIT ?
            """, (conversation, target["id"], int(user_only), max_messages))]
        for row in rows:
            if row["replies"]:
                comments = [item["comment"] for item in json.loads(row["replies"]) if item["comment"].strip()]
                row["content"] = "\n".join(filter(None, [row["content"], *comments]))
        return PassageQuery(target["content"]).pack_turns(reversed(rows), max_chars, 1600, utf8=False)

    def _event(self, run_id, kind, detail):
        self._db.execute(
            "INSERT INTO conversation_run_events(run_id,kind,detail,created_at) VALUES(?,?,?,?)",
            (run_id, identifier(kind), packed(detail, maximum=16_384), now()))

    def event(self, run_id, kind, detail):
        with self._store._write():
            self._event(run_id, kind, detail)

    def events(self, project, conversation, run_id, *, after=0, limit=100):
        expire_review(self, project, conversation)
        with self._store._lock:
            self._run_row(project, conversation, run_id, "r.id")
            rows = self._db.execute("""
                SELECT id,kind,detail,created_at FROM conversation_run_events
                WHERE run_id=? AND id>? ORDER BY id LIMIT ?
            """, (run_id, _cursor(after), checked_limit(limit, 100)))
            return [decoded(row, "detail") for row in rows]

    def _touch(self, conversation, timestamp):
        self._db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (timestamp, conversation))
        self._db.execute(
            "UPDATE projects SET updated_at=? WHERE id=(SELECT project FROM conversations WHERE id=?)",
            (timestamp, conversation))

    def submitted_run(self, project, conversation, submission):
        """Resolve a scoped receipt, validating the payload digest on write retries."""
        if submission is None:
            return None
        run_id, digest = submission
        with self._store._lock:
            row = self._db.execute("""
                SELECT e.detail FROM conversation_run_events e
                JOIN conversation_runs r ON r.id=e.run_id
                JOIN conversations c ON c.id=r.conversation
                WHERE r.id=? AND c.id=? AND c.project=? AND e.kind='run.submitted'
            """, (run_id, conversation, project)).fetchone()
            if row is None:
                return None
            if digest is not None and json.loads(row["detail"])["digest"] != digest:
                raise ConversationConflict("This request key belongs to a different message")
            return self._run(project, conversation, run_id)

    def create_run(self, project, conversation, prompt, mode, max_tokens, *, actor, engineering=False, plan=None,
                   replies=None, strength=None, submission=None, delivery_route=None, routing_usage=None,
                   submission_diagnostic=None, new_project_title=None):
        expire_review(self, project, conversation)
        if not replies or prompt:
            text_field(prompt, "prompt", 64_000)
        encoded_replies = None
        if replies:
            if not isinstance(replies, list) or len(replies) > 8:
                raise ValueError("A message can include up to 8 excerpt replies")
            total = 0
            for pair in replies:
                if not isinstance(pair, dict) or set(pair) != {"quote", "comment"}:
                    raise ValueError("Each reply needs a quote and a comment field")
                for name, value in pair.items():
                    if not isinstance(value, str) or len(value) > 4000 or "\x00" in value:
                        raise ValueError("Invalid excerpt reply text")
                    if not value.strip() and (name == "quote" or not prompt.strip()):
                        raise ValueError("Add a comment to each excerpt or write a message")
                    total += len(value)
            if total > 16000:
                raise ValueError("Excerpt replies exceed 16000 characters")
            encoded_replies = packed(replies, maximum=98_304)
        if mode not in MODES:
            raise ValueError("Unknown execution mode")
        initial_usage = dict(routing_usage or {})
        intent_events = initial_usage.pop("intent_events", ())
        run_id, timestamp = submission[0] if submission else uuid.uuid4().hex, now()
        with self._store._write():
            if new_project_title is not None:
                # A new build claims an empty draft, never an existing transcript.
                # Roll the project and draft ownership back if run admission fails.
                self._conversation("default", conversation)
                if (project != build_project(conversation) or not submission or replies
                        or not (engineering or (plan or {}).get("strategy") == "application")
                        or (delivery_route or {}).get("intent") != "build" or self._latest(conversation)):
                    raise ConversationConflict("Quick Start requires an empty chat and a new software build")
                self._insert_project(project, new_project_title, actor, timestamp)
                self._db.execute("UPDATE conversations SET project=? WHERE id=?", (project, conversation))
                self._store._audit(actor, "project.start", {"project": project, "conversation": conversation})
            self._conversation(project, conversation)
            if delivery_route:
                head = self._latest(conversation)
                if (head["id"] if head else None) != delivery_route["head"]:
                    raise ConversationConflict("The conversation changed while selecting its workspace. Send the request again.")
                if code := project_revisions.conflict(self._db, project, delivery_route):
                    raise ProjectConflict(code)
            if self._db.execute("""
                SELECT 1 FROM conversation_runs WHERE conversation=? AND status IN ('queued','running')
            """, (conversation,)).fetchone():
                raise ConversationConflict("Finish or cancel the active conversation run before sending another message")
            self._db.execute("""
                INSERT INTO conversation_runs(id,conversation,mode,status,usage,max_tokens,dispatches,
                    created_at,updated_at,plan,strength,dynamic_requested) VALUES(?,?,?,'queued',?,?,1,?,?,?,?,?)
            """, (run_id, conversation, "workflow" if mode == "dynamic" else mode, packed(initial_usage),
                  max_tokens, timestamp,
                  timestamp, packed(plan) if plan else None, strength, int(mode == "dynamic")))
            if engineering:
                self._db.execute("INSERT INTO engineering_conversation_runs VALUES(?)", (run_id,))
            self._db.execute("""
                INSERT INTO conversation_messages(conversation,run_id,role,content,created_at,replies)
                VALUES(?,?,'user',?,?,?)
            """, (conversation, run_id, prompt, timestamp, encoded_replies))
            # Insert first so SQLite cannot reuse a deleted message's ID and memory locator.
            removed = self._db.execute("""
                DELETE FROM conversation_messages WHERE conversation=? AND run_id IN (
                    SELECT id FROM conversation_runs WHERE conversation=? AND status='failed'
                )
            """, (conversation, conversation))
            if removed.rowcount:
                # Older transcripts may already have compacted a failed turn.
                self._db.execute("DELETE FROM conversation_compactions WHERE conversation=?", (conversation,))
            self._touch(conversation, timestamp)
            self._event(run_id, "run.status", {"status": "queued"})
            for kind, detail in intent_events:
                self._event(run_id, kind, detail)
            if selection := initial_usage.get("selection"):
                self._event(run_id, "intent.classified", selection)
            if delivery_route:
                self._event(run_id, "delivery.route", delivery_route)
            if submission_diagnostic:
                self._event(run_id, "run.request", submission_diagnostic)
            if submission:
                self._event(run_id, "run.submitted", {"digest": submission[1]})
            action = "engineering.submit" if engineering else "conversation.submit"
            if plan:
                self._event(run_id, "run.planned", {"mode": mode, "nodes": len(plan["nodes"])})
                action = plan["strategy"] + ".submit"
            self._store._audit(actor, action, {"project": project, "conversation": conversation, "id": run_id})
            return self._run(project, conversation, run_id)

    def run_message(self, conversation, run_id):
        with self._store._lock:
            return decoded(self._db.execute("""
                SELECT content,replies FROM conversation_messages WHERE conversation=? AND run_id=? AND role='user'
            """, (conversation, run_id)).fetchone(), "replies")

    def resume(self, project, conversation, run_id, *, actor):
        with self._store._write():
            data = self._run(project, conversation, run_id)
            if not data["resumable"]:
                raise ConversationConflict("This run cannot be resumed")
            if code := project_revisions.conflict(self._db, project, data.get("delivery_route")):
                raise ProjectConflict(code)
            timestamp = now()
            self._db.execute("""
                UPDATE conversation_runs SET status='queued', error=NULL, dispatches=dispatches+1,
                    updated_at=? WHERE id=?
            """, (timestamp, run_id))
            self._touch(conversation, timestamp)
            if data.get("partial_answer"):
                self._event(run_id, "answer_reset", {})
            self._event(run_id, "run.status", {"status": "queued", "resumed": True})
            self._store._audit(actor, "conversation.resume", {"project": project, "conversation": conversation, "id": run_id})
            return self._run(project, conversation, run_id)

    def start(self, run_id):
        with self._store._write():
            update = self._db.execute("""
                UPDATE conversation_runs SET status='running', updated_at=? WHERE id=? AND status='queued'
            """, (now(), run_id))
            if not update.rowcount:
                raise RuntimeError("Run did not enter the running state")
            self._event(run_id, "run.status", {"status": "running"})

    def set_plan(self, run_id, plan, *, runtime_policy=None):
        with self._store._write():
            update = self._db.execute("""
                UPDATE conversation_runs SET plan=?, updated_at=? WHERE id=? AND status='running' AND plan IS NULL
            """, (packed(plan), now(), run_id))
            if not update.rowcount:
                raise RuntimeError("Run plan could not be published")
            self._event(run_id, "run.planned", {"mode": plan["mode"], "nodes": len(plan["nodes"])})
            if runtime_policy is not None:
                self._event(run_id, "runtime.policy", runtime_policy)

    def math_interpretation(self, conversation, run_id, *, previous=False):
        """Replay only this run or its immediately preceding completed exchange."""
        with self._store._lock:
            if previous:
                prior = self._db.execute("""
                    SELECT id FROM conversation_runs WHERE conversation=? AND status='completed'
                    AND sequence < (SELECT sequence FROM conversation_runs WHERE id=? AND conversation=?)
                    ORDER BY sequence DESC LIMIT 1""", (conversation, run_id, conversation)).fetchone()
                if not prior:
                    return None
                run_id = prior[0]
            row = self._db.execute("""
                SELECT e.detail FROM conversation_run_events e JOIN conversation_runs r ON r.id=e.run_id
                WHERE r.conversation=? AND e.run_id=? AND e.kind='math.interpretation' ORDER BY e.id LIMIT 1
            """, (conversation, run_id)).fetchone()
            return json.loads(row[0])["expression"] if row else None

    def planned_runtime_policy(self, run_id):
        with self._store._lock:
            row = self._db.execute("""SELECT detail FROM conversation_run_events
                WHERE run_id=? AND kind='runtime.policy' ORDER BY id LIMIT 1""", (run_id,)).fetchone()
            return json.loads(row["detail"]) if row else None

    def claim_replan(self, run_id, node_id):
        with self._store._write():
            if self._db.execute("""
                SELECT 1 FROM conversation_run_events WHERE run_id=? AND kind='run.replan_requested'
            """, (run_id,)).fetchone():
                return False
            self._event(run_id, "run.replan_requested", {"node_id": node_id})
            return True

    def revise_plan(self, run_id, before, after, detail):
        with self._store._write():
            update = self._db.execute("""
                UPDATE conversation_runs SET plan=?, updated_at=?
                WHERE id=? AND status='running' AND plan=?
            """, (packed(after), now(), run_id, packed(before)))
            if not update.rowcount:
                raise RuntimeError("Saved plan changed before revision")
            self._event(run_id, "run.replanned", detail)

    def skip_node(self, run_id, node_id, agent, data):
        with self._store._write():
            self._db.execute("""
                INSERT INTO conversation_run_steps(run_id,node_id,attempts,checkpoint) VALUES(?,?,1,?)
                ON CONFLICT(run_id,node_id) DO UPDATE SET checkpoint=excluded.checkpoint
                WHERE checkpoint IS NULL
            """, (run_id, identifier(node_id), packed(data, maximum=131_072)))
            self._event(run_id, "node.skipped", {"node_id": node_id, "agent": agent})

    def begin_node(self, run_id, node_id, agent):
        with self._store._write():
            row = self._db.execute("""
                INSERT INTO conversation_run_steps(run_id,node_id,attempts) VALUES(?,?,1)
                ON CONFLICT(run_id,node_id) DO UPDATE SET attempts=attempts+1
                WHERE attempts<? AND checkpoint IS NULL RETURNING attempts
            """, (run_id, identifier(node_id), MAX_NODE_ATTEMPTS)).fetchone()
            if row is None:
                raise AttemptLimit("This step reached its lifetime attempt limit")
            self._event(run_id, "node.started", {"node_id": node_id, "agent": agent, "attempt": row["attempts"]})
            return row["attempts"]

    def _pack_run_payload(self, run_id, data):
        # A verified engineering node can contain the edited files and one
        # receipt per script. Reuse the construction limit only for those runs.
        try:
            return packed(data, maximum=131_072)
        except ValueError as error:
            if str(error) != "JSON payload exceeds limit" or not self._db.execute("""
                SELECT 1 FROM conversation_runs WHERE id=? AND
                (json_extract(plan,'$.strategy')='engineering' OR json_extract(plan,'$.mode')='engineering')
            """, (run_id,)).fetchone():
                raise
        return packed(data, maximum=MAX_CONSTRUCTION_CURSOR_BYTES)

    def checkpoint(self, run_id, node_id, agent, data, *, event="node.completed"):
        with self._store._write():
            update = self._db.execute("""
                UPDATE conversation_run_steps SET checkpoint=? WHERE run_id=? AND node_id=? AND checkpoint IS NULL
            """, (self._pack_run_payload(run_id, data), run_id, node_id))
            if not update.rowcount:
                raise RuntimeError("Run checkpoint could not be published")
            if event:
                self._event(run_id, event, {"node_id": node_id, "agent": agent})

    def skill_checkpoint(self, project, conversation, run_id, pin):
        """Recover completed work even if the underlying project or active skill has since changed."""
        with self._store._lock:
            row = self._run_row(project, conversation, run_id, "r.status,r.plan")
            plan = decoded(row, "plan")["plan"]
            if (row["status"] != "running" or not plan or plan.get("strategy") != "skill"
                    or plan.get("skill") != pin or pin.get("project") != project):
                raise ConversationConflict("The conversation does not match the pinned skill execution")
            saved = self._db.execute("""SELECT checkpoint FROM conversation_run_steps
                WHERE run_id=? AND node_id='skill'""", (run_id,)).fetchone()
            if saved is None:
                return None
            checkpoint = decoded(saved, "checkpoint")["checkpoint"]
            if (not isinstance(checkpoint, dict) or checkpoint.get("pin") != pin
                    or checkpoint.get("conversation") != conversation or checkpoint.get("run_id") != run_id):
                raise ConversationConflict("Saved skill result does not match its original execution")
            result = checkpoint["result"]
            if (result.get("status") != "completed" or any(result.get(key) != pin[key]
                    for key in ("project", "scope", "slug", "version", "generation", "digest"))):
                raise ConversationConflict("Saved skill result does not match the reviewed version")
            return result

    def save_skill_checkpoint(self, project, conversation, run_id, pin, result):
        """Called inside the skill receipt writer transaction."""
        if not self._db.in_transaction or self.skill_checkpoint(project, conversation, run_id, pin) is not None:
            raise ConversationConflict("The skill result has already been saved or its run is inactive")
        checkpoint = {"conversation": conversation, "run_id": run_id, "pin": pin, "result": result}
        self._db.execute("""INSERT INTO conversation_run_steps(run_id,node_id,attempts,checkpoint)
            VALUES(?,'skill',1,?)""", (run_id, packed(checkpoint, maximum=131_072)))
        self._event(run_id, "skill.completed", {key: result[key] for key in ("scope", "slug", "version", "receipt_id")})

    def save_engineering_progress(self, run_id, strategy, state, usage, *, slot=None):
        """Commit the resumable cursor and corresponding resource usage together."""
        # A software cursor retains both source edits and the observed checks.
        maximum = MAX_ENGINEERING_CURSOR_BYTES if strategy == "engineering" else 131_072
        if strategy == "engineering" and slot in {"engineering_build", "engineering_repair"}:
            maximum = MAX_CONSTRUCTION_CURSOR_BYTES
        try:
            cursor = packed(state, maximum=maximum)
        except ValueError as error:
            anchor = state.get("repair_anchor")
            if (str(error) != "JSON payload exceeds limit" or not anchor
                    or strategy != "engineering" or slot is not None):
                raise
            # Persist the verified repair starting point if the staged proposal
            # and the starting point together exceed the existing byte limit.
            compact = {key: value for key, value in state.items() if key != "repair_anchor"}
            if state.get("version") == 2:
                # Reuse the same repair slot when its staged candidate does not fit.
                compact["repair_pending"] = True
            cursor = packed(dict(compact, **anchor), maximum=maximum)
        with self._store._write():
            changed = self._db.execute("""
                UPDATE conversation_runs SET usage=?, updated_at=?
                WHERE id=? AND status='running' AND (
                    json_extract(plan,'$.strategy')=? OR
                    (?='engineering' AND json_extract(plan,'$.mode')='engineering')
                )
            """, (packed(usage, maximum=4096), now(), run_id, strategy, strategy))
            if not changed.rowcount:
                raise ConversationConflict("Engineering run is no longer active")
            self._db.execute("""
                INSERT INTO conversation_run_steps(run_id,node_id,attempts,checkpoint)
                VALUES(?,?,1,?)
                ON CONFLICT(run_id,node_id) DO UPDATE SET checkpoint=excluded.checkpoint
            """, (run_id, identifier(slot or strategy), cursor))

    def engineering_progress(self, run_id, strategy):
        with self._store._lock:
            row = self._db.execute("""
                SELECT checkpoint FROM conversation_run_steps WHERE run_id=? AND node_id=?
            """, (run_id, strategy)).fetchone()
            return decoded(row, "checkpoint")["checkpoint"] if row else None

    def set_usage(self, run_id, usage):
        with self._store._write():
            update = self._db.execute("""
                UPDATE conversation_runs SET usage=? WHERE id=? AND status='running'
            """, (packed(usage, maximum=4096), run_id))
            if not update.rowcount:
                raise RuntimeError("Run budget could not be published")

    def _finish(self, run_id, status, result, error, usage, actor):
        row = self._db.execute("""
            SELECT r.status,r.conversation,r.usage,c.project,e.detail AS route
            FROM conversation_runs r JOIN conversations c ON c.id=r.conversation
            LEFT JOIN conversation_run_events e ON e.run_id=r.id AND e.kind='delivery.route'
            WHERE r.id=?
        """, (run_id,)).fetchone()
        if status not in TERMINAL or row is None or row["status"] not in ACTIVE:
            raise RuntimeError("Invalid terminal run transition")
        timestamp = now()
        usage = recover_usage(decoded(row, "usage")["usage"] if usage is None else usage)
        if status == "completed":
            if row["status"] != "running":
                raise RuntimeError("Cannot complete a run before execution")
            if row["route"]:
                route = json.loads(row["route"])
                if route.get("project_scope") and result.get("simulated") is False:
                    # Check the same pinned decisions in the transaction that
                    # promotes the files. A late edit cannot race this read.
                    knowledge = Knowledge(self._store)
                    for pin in (result.get("memory") or {}).get("items", ()):
                        try:
                            current = knowledge.get(row["project"], pin["id"])
                        except KeyError:
                            raise ProjectConflict("project_changed") from None
                        if (current["revision"] != pin["revision"] or current["status"] != "active"
                                or current["conflict"] or not current["model_context"]):
                            raise ProjectConflict("project_changed")
                project_revisions.record(self._db, row["project"], run_id, route, result, timestamp)
            answer = text_field(result["answer"], "assistant answer", 131_072)
            self._db.execute("""
                INSERT INTO conversation_messages(conversation,run_id,role,content,created_at)
                VALUES(?,?,'assistant',?,?)
            """, (row["conversation"], run_id, answer, timestamp))
            self._event(run_id, "run.stage", {"stage": "complete"})
        self._db.execute("""
            UPDATE conversation_runs SET status=?,result=?,error=?,usage=?,updated_at=? WHERE id=?
        """, (status, self._pack_run_payload(run_id, result) if result is not None else None,
              packed(error) if error is not None else None, packed(usage, maximum=4096), timestamp, run_id))
        self._event(run_id, "run.status", {"status": status})
        self._touch(row["conversation"], timestamp)
        if actor is not None:
            self._store._audit(actor, "conversation.cancel", {"conversation": row["conversation"], "id": run_id})

    def finish(self, run_id, status, *, result=None, error=None, usage=None, actor=None):
        with self._store._write():
            self._finish(run_id, status, result, error, usage, actor)

    def pending_deliveries(self, after, limit):
        """Read only retained, completed conversation runs awaiting publication."""
        with self._store._lock:
            rows = self._db.execute("""
                SELECT r.rowid AS position, r.id, r.conversation, c.project,
                       json_extract(r.result, '$.delivery') AS delivery,
                       json_extract(e.detail, '$.project_scope') AS project_scope
                FROM conversation_runs AS r
                JOIN conversations AS c ON c.id=r.conversation
                LEFT JOIN conversation_run_events e ON e.run_id=r.id AND e.kind='delivery.route'
                WHERE r.rowid>? AND r.status='completed'
                  AND json_extract(r.result, '$.completion.status')='waiting_for_delivery'
                  AND json_extract(r.result, '$.delivery.status')='waiting_for_delivery'
                ORDER BY r.rowid LIMIT ?
            """, (after, limit)).fetchall()
            return [decoded(row, "delivery") for row in rows]

    def resolve_delivery(self, project, conversation, run_id, delivery):
        """Attach issued links once to the corresponding completed, verified revision."""
        with self._store._write():
            row = self._run_row(project, conversation, run_id)
            result = json.loads(row["result"]) if row["result"] else {}
            current = result.get("delivery") or {}
            if (row["status"] != "completed" or current.get("status") != "waiting_for_delivery"
                    or (result.get("completion") or {}).get("status") != "waiting_for_delivery"):
                return
            keys = ("revision", "source_sha256", "sha256")
            if not delivery.get("download_url") or any(delivery.get(key) != current.get(key) for key in keys):
                return
            result["delivery"] = delivery
            result["completion"] = {"status": "verified"}
            for criterion in result["verification"]["criteria"]:
                if criterion["id"] == "delivery" and criterion["status"] == "pending":
                    criterion["status"] = "passed"
            result["engineering"]["coverage"]["live_preview"] = bool(delivery.get("preview_url")) and (
                (delivery.get("service") or {}).get("status") not in {"waiting_for_capacity", "ready_to_start"}
            )
            self._db.execute("UPDATE conversation_runs SET result=?,updated_at=? WHERE id=?",
                             (self._pack_run_payload(run_id, result), now(), run_id))
            self._event(run_id, "engineering.delivered", {
                "node_id": "delivery", "source_sha256": delivery["source_sha256"],
            })

    def recover(self):
        with self._store._write():
            self._db.execute("""UPDATE conversation_runs
                SET plan=json_set(plan,'$.web_search.status','interrupted')
                WHERE status IN ('running','cancelled') AND json_extract(plan,'$.web_search.status')='executing'""")
            ids = self._db.execute("SELECT id FROM conversation_runs WHERE status IN ('queued','running')").fetchall()
            for row in ids:
                self._finish(row["id"], "interrupted", None, INTERRUPTED, None, None)

    def counts(self, ids):
        placeholders = ",".join("?" for _ in ids) or "NULL"
        with self._store._lock:
            return dict(self._db.execute(
                f"SELECT status,count(*) FROM conversation_runs WHERE id IN ({placeholders}) GROUP BY status", ids))

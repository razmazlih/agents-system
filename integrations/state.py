"""Project-bound integration state and one-use external action approvals."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
import uuid

from memory.conversation_research import finish_search, review_changed
from memory.store import decoded, now
from orchestration.web_intent import explicit_web_lookup, matches_public_turn
from security.integration_vault import redact, variants

from .research_destinations import LINKED_SITE_SCOPE, review_scope
from .sdk import IntegrationError, canonical, mutating_action

_ID = re.compile(r"[a-z][a-z0-9_-]{0,47}")
_TTL = 300
_CHAT_WEB = "chat-web"


def integration_id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Invalid integration identifier")
    return value


class IntegrationState:
    def __init__(self, store, vault, *, chat_web_available):
        self.store = store
        self.db = store._db
        self.vault = vault
        self.chat_web_available = chat_web_available

    def recover(self):
        with self.store._write():
            error = canonical({"code": "interrupted", "message": "Service stopped before the action receipt was recorded",
                               "dispatch": "unknown"})
            for row in self.db.execute("""UPDATE integration_approvals SET status='interrupted',
                    error=CASE WHEN effect!='read' THEN ? ELSE error END WHERE status='executing' RETURNING *""", (error,)):
                review_changed(self.store.conversations, self._approval(row))
            for row in self.db.execute("""UPDATE integration_approvals SET status='invalidated'
                    WHERE status='pending' RETURNING *"""):
                review_changed(self.store.conversations, self._approval(row))

    def _project(self, project):
        self.store.conversations.project(project)

    def _get(self, project, key):
        return decoded(self.db.execute(
            "SELECT * FROM project_integrations WHERE project=? AND id=?", (project, integration_id(key)),
        ).fetchone(), "config")

    def get(self, project, key):
        with self.store._lock:
            return self._get(project, key)

    def list(self, project):
        with self.store._lock:
            self._project(project)
            return [decoded(row, "config") for row in self.db.execute(
                "SELECT * FROM project_integrations WHERE project=? ORDER BY id", (project,),
            )]

    @staticmethod
    def builtin_chat_web(profile):
        return (profile["kind"] == "web" and profile["id"] == _CHAT_WEB and profile["enabled"]
                and profile["epoch"].startswith("builtin-") and profile["revision"] == 1
                and not profile["credential_ref"] and profile["config"] == {
                    "search_provider": "duckduckgo", "allowed_hosts": [], "discover_sources": True})

    def chat_search_policy(self, project):
        """Use the public defaults unless this project already limited or disabled search."""
        with self.store._lock:
            policy = self.db.execute("""SELECT expanded_discovery, follow_links, adaptive_research,
                secondary_search, pasted_sources FROM chat_search_policy WHERE project=?""", (project,)).fetchone()
            # A saved policy predating the wider index never grants new destinations.
            choice = self.db.execute("""SELECT json_extract(detail,'$.public_index'), json_extract(detail,'$.linked_sites')
                FROM audit
                WHERE action='integration.chat_search_policy' AND json_extract(detail,'$.project')=?
                ORDER BY id DESC LIMIT 1""", (project,)).fetchone()
            if self.chat_web_available and policy is not None:
                return {"automatic_chat_search": True, "public_index": bool(choice and choice[0] == 1),
                        "linked_sites": bool(choice and choice[1] == 1 and policy["follow_links"] and policy["pasted_sources"]),
                        **{name: bool(policy[name]) for name in policy.keys()}}
            # Turning the setting off deletes the row. The project-scoped audit persists that decision.
            enabled = self.chat_web_available and choice is None
            return {"automatic_chat_search": enabled, "expanded_discovery": enabled, "follow_links": enabled,
                    "adaptive_research": enabled, "secondary_search": enabled, "public_index": enabled,
                    "pasted_sources": False, "linked_sites": False}

    def set_automatic_chat_search(self, project, enabled, actor, expanded=False, follow_links=False, adaptive=False,
                                  secondary=False, pasted_sources=False, public_index=False, linked_sites=False):
        with self.store._write():
            self._project(project)
            if enabled and not self.chat_web_available:
                raise IntegrationError("capability_denied", "The host web transport is unavailable")
            if enabled:
                self.db.execute("""INSERT INTO chat_search_policy(project, expanded_discovery, follow_links, adaptive_research,
                                secondary_search, pasted_sources) VALUES(?,?,?,?,?,?)
                                ON CONFLICT(project) DO UPDATE SET expanded_discovery=excluded.expanded_discovery,
                                follow_links=excluded.follow_links, adaptive_research=excluded.adaptive_research,
                                secondary_search=excluded.secondary_search, pasted_sources=excluded.pasted_sources""",
                                (project, int(expanded), int(follow_links), int(adaptive), int(secondary), int(pasted_sources)))
            else:
                self.db.execute("DELETE FROM chat_search_policy WHERE project=?", (project,))
            self._audit(actor, "chat_search_policy", project, _CHAT_WEB, enabled=enabled,
                        expanded_discovery=bool(enabled and expanded), follow_links=bool(enabled and follow_links),
                        adaptive_research=bool(enabled and adaptive), secondary_search=bool(enabled and secondary),
                        pasted_sources=bool(enabled and pasted_sources), public_index=bool(enabled and public_index),
                        linked_sites=bool(enabled and pasted_sources and follow_links and linked_sites))
        return {"enabled": enabled}

    def chat_web_profiles(self, project):
        """Stage the default only in projects without an operator-defined web policy."""
        if not self.chat_web_available:
            return []
        with self.store._write():
            profiles = self.list(project)
            configured = [row for row in profiles if row["kind"] == "web"]
            if configured:
                return configured
            # Legacy removals did not record the kind. Respect that decision when
            # the removed profile's original type can no longer be established.
            removed = self.db.execute("""SELECT 1 FROM audit WHERE action='integration.remove'
                AND json_extract(detail,'$.project')=?
                AND COALESCE(json_extract(detail,'$.kind'),'web')='web' LIMIT 1""", (project,)).fetchone()
            if removed or any(row["id"] == _CHAT_WEB for row in profiles):
                return []
            if len(profiles) >= 16:
                raise IntegrationError("limit", "Project integration limit reached")
            config = {"search_provider": "duckduckgo", "allowed_hosts": [], "discover_sources": True}
            self.db.execute("INSERT INTO project_integrations VALUES(?,?,?,?,1,?,1,NULL,?)",
                            (project, _CHAT_WEB, "web", canonical(config), "builtin-" + uuid.uuid4().hex, now()))
            self._audit("system", "provision", project, _CHAT_WEB)
            return [self._get(project, _CHAT_WEB)]

    def install(self, project, key, kind, config, actor):
        integration_id(key)
        with self.store._write():
            self._project(project)
            if self.db.execute("SELECT count(*) FROM project_integrations WHERE project=?", (project,)).fetchone()[0] >= 16:
                raise IntegrationError("limit", "Project integration limit reached")
            row = self.db.execute(
                "INSERT OR IGNORE INTO project_integrations VALUES(?,?,?,?,1,?,0,NULL,?)",
                (project, key, kind, canonical(config, max_bytes=48_000), uuid.uuid4().hex, now()),
            )
            if not row.rowcount:
                raise IntegrationError("conflict", "Integration already exists")
            if kind == "web":
                # An explicitly installed policy supersedes the untouched chat default,
                # including any approval staged while the default was still active.
                disabled = self.db.execute("""UPDATE project_integrations SET enabled=0,
                    revision=revision+1,updated_at=? WHERE project=? AND id=? AND
                    epoch LIKE 'builtin-%' AND enabled=1 AND revision=1""", (now(), project, _CHAT_WEB))
                if disabled.rowcount:
                    self._invalidate(project, _CHAT_WEB)
                    self._audit("system", "disable", project, _CHAT_WEB)
            self._audit(actor, "install", project, key)
            return self._get(project, key)

    def _invalidate(self, project, key):
        rows = self.db.execute(
            """UPDATE integration_approvals SET status='invalidated'
               WHERE project=? AND integration=? AND status='pending' RETURNING *""", (project, key),
        )
        for row in rows:
            review_changed(self.store.conversations, self._approval(row))

    def _audit(self, actor, action, project, key, **fields):
        self.store._audit(actor, "integration." + action, {"project": project, "integration": key, **fields})

    def configure(self, project, key, config, actor, *, epoch):
        with self.store._write():
            previous = self._get(project, key)
            if previous["epoch"] != epoch:
                raise IntegrationError("conflict", "The integration was replaced during this update")
            self.db.execute(
                """UPDATE project_integrations SET config=?, revision=revision+1, enabled=0,
                   credential_ref=NULL, updated_at=? WHERE project=? AND id=?""",
                (canonical(config, max_bytes=48_000), now(), project, key),
            )
            self._invalidate(project, key)
            self._audit(actor, "configure", project, key)
            result = self._get(project, key)
        self.vault.remove(previous["credential_ref"])
        return result

    def enable(self, project, key, enabled, actor):
        with self.store._write():
            self._get(project, key)
            self.db.execute(
                """UPDATE project_integrations SET enabled=?,revision=revision+1,updated_at=?
                   WHERE project=? AND id=?""", (int(enabled), now(), project, key),
            )
            self._invalidate(project, key)
            self._audit(actor, "enable" if enabled else "disable", project, key)
            return self._get(project, key)

    def rotate(self, project, key, secret, actor):
        ref = self.vault.put(secret) if secret is not None else None
        try:
            with self.store._write():
                previous = self._get(project, key)
                self.db.execute(
                    """UPDATE project_integrations SET credential_ref=?, revision=revision+1,updated_at=?
                       WHERE project=? AND id=?""", (ref, now(), project, key),
                )
                self._invalidate(project, key)
                self._audit(actor, "credential.rotate", project, key)
                result = self._get(project, key)
        except BaseException:
            self.vault.remove(ref)
            raise
        self.vault.remove(previous["credential_ref"])
        return result

    def remove(self, project, key, actor):
        with self.store._write():
            previous = self._get(project, key)
            self.db.execute("DELETE FROM project_integrations WHERE project=? AND id=?", (project, key))
            self._invalidate(project, key)
            self._audit(actor, "remove", project, key, kind=previous["kind"])
        self.vault.remove(previous["credential_ref"])

    @staticmethod
    def _approval(row):
        data = decoded(row, "arguments", "destinations", "result", "error")
        if data["status"] == "pending" and data["expires_at"] <= now():
            data["status"] = "expired"
        data.pop("epoch")
        if data["capability"] == "research.run" and data["status"] == "pending":
            data["review_scope"] = review_scope(data["arguments"], data["destinations"])
        if data["capability"] == "pull.create_pinned":
            data["dispatch_notice"] = (
                "GitHub creates a draft from branch names. The tips may move during submission. "
                "One draft may already exist on different commits if confirmation fails. "
                "Check GitHub manually before any further action."
            )
        return data

    def approval(self, project, key):
        with self.store._lock:
            return self._approval(self.db.execute(
                "SELECT * FROM integration_approvals WHERE project=? AND id=?", (project, key),
            ).fetchone())

    def bound_receipt(self, profile, key):
        with self.store._lock:
            row = self.db.execute("""
                SELECT * FROM integration_approvals WHERE project=? AND integration=? AND revision=? AND epoch=? AND id=?
            """, (profile["project"], profile["id"], profile["revision"], profile["epoch"], key)).fetchone()
            if row is None:
                raise IntegrationError("invalidated", "Review a receipt from this enabled integration revision")
            return self._approval(row)

    def completed_read(self, profile, key, capability):
        with self.store._lock:
            row = self.db.execute("""
                SELECT * FROM integration_approvals WHERE project=? AND integration=? AND revision=? AND epoch=?
                    AND id=? AND capability=? AND effect='read' AND status='completed'
            """, (profile["project"], profile["id"], profile["revision"], profile["epoch"], key, capability)).fetchone()
            if row is None:
                raise IntegrationError("invalidated", "The reviewed source is missing or belongs to a different integration revision")
            return self._approval(row)["result"]

    def approvals(self, project):
        with self.store._lock:
            self._project(project)
            return [self._approval(row) for row in self.db.execute(
                """SELECT * FROM integration_approvals WHERE project=?
                   ORDER BY (status='pending' AND expires_at>?) DESC,created_at DESC LIMIT 40""", (project, now()),
            )]

    def _same_effect(self, project, integration, capability, arguments, destinations, timestamp, *, allow_repeat):
        # Older installations already have typed, canonical approval receipts. Consult
        # them as well as new ones, including the last claim before an unclean shutdown.
        return self.db.execute(
            """SELECT id FROM integration_approvals WHERE project=? AND integration=? AND capability=?
               AND effect=? AND arguments=? AND destinations=? AND (
                   (status='pending' AND expires_at>?) OR status IN ('executing','interrupted','uncertain')
                   OR (status='completed' AND ?=0)
                   OR (status='failed' AND COALESCE(json_extract(error,'$.dispatch'),'') != 'not_sent'))
               ORDER BY created_at DESC LIMIT 1""",
            (project, integration, capability.name, capability.effect, arguments, destinations, timestamp, allow_repeat),
        ).fetchone()

    def _unresolved_draft(self, project, branch, target, timestamp):
        # Both supported draft operations publish the same branch to the same repository.
        # An ambiguous POST cannot be re-armed by editing its title, pins or profile alias.
        return self.db.execute(
            """SELECT 1 FROM integration_approvals WHERE project=? AND capability IN ('pull.create','pull.create_pinned')
               AND json_extract(arguments,'$.branch')=?
               AND lower(json_extract(destinations,'$[#-1]'))=lower(?)
               AND ((status='pending' AND expires_at>?) OR status IN ('executing','uncertain','interrupted')
                    OR (status='failed' AND COALESCE(json_extract(error,'$.dispatch'),'') != 'not_sent'))
               LIMIT 1""", (project, branch, target, timestamp),
        ).fetchone() is not None

    def request(self, profile, capability, arguments, actor, *, idempotency_key=None, chat_run_id=None):
        project, key = profile["project"], profile["id"]
        identifier = chat_run_id or uuid.uuid4().hex
        with self.store._write():
            current = self._get(project, key)
            if (not current["enabled"] or current["epoch"] != profile["epoch"]
                    or current["revision"] != profile["revision"]):
                raise IntegrationError("invalidated", "The integration is disabled or its configuration changed")
            private = ()
            if current["credential_ref"]:
                try:
                    private = variants(self.vault.get(current["credential_ref"]))
                except (OSError, ValueError) as error:
                    raise IntegrationError("credential_unavailable", "The integration credential is unavailable") from error
            if redact(arguments, private) != arguments:
                raise IntegrationError("sensitive_input", "Use the credential store for credentials")
            timestamp = now()
            args = canonical(arguments, max_bytes=32_000)
            destinations = canonical(list(capability.destinations), max_bytes=24_000)
            key_hash = None
            if idempotency_key is not None:
                if (not isinstance(idempotency_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", idempotency_key)
                        or redact(idempotency_key, private) != idempotency_key):
                    raise IntegrationError("invalid_arguments", "Use a bounded, non-secret operation key")
                key_hash = sha256(idempotency_key.encode()).hexdigest()
                scope = canonical([current["epoch"], current["revision"], capability.name, capability.effect, args, destinations])
                scope_hash = sha256(scope.encode()).hexdigest()
                bound = self.db.execute(
                    "SELECT scope_hash,approval FROM integration_action_keys WHERE project=? AND integration=? AND key_hash=?",
                    (project, key, key_hash),
                ).fetchone()
                if bound:
                    if bound["scope_hash"] != scope_hash:
                        raise IntegrationError("conflict", "Operation key is already bound to another reviewed action")
                    return self.approval(project, bound["approval"])
            prior = None
            if mutating_action(current["kind"], capability.name, capability.effect):
                prior = self._same_effect(project, key, capability, args, destinations, timestamp, allow_repeat=key_hash is not None)
            if prior:
                if key_hash is not None:
                    count = self.db.execute("SELECT count(*) FROM integration_action_keys WHERE approval=?", (prior["id"],)).fetchone()[0]
                    if count >= 16:
                        raise IntegrationError("limit", "Equivalent operation already has the maximum number of request keys")
                    self.db.execute("INSERT INTO integration_action_keys VALUES(?,?,?,?,?)",
                                    (project, key, key_hash, scope_hash, prior["id"]))
                return self.approval(project, prior["id"])
            if current["kind"] == "github" and capability.name in {"delivery.publish", "branch.create"}:
                branch = arguments["branch"] if capability.name == "delivery.publish" else arguments["name"]
                ref_target = f"POST https://api.github.com/repos/{current['config']['repository']}/git/refs"
                unresolved = self.db.execute("""SELECT 1 FROM integration_approvals a, json_each(a.destinations) d
                    WHERE a.project=? AND a.capability IN ('delivery.publish','branch.create') AND lower(d.value)=lower(?)
                    AND coalesce(json_extract(a.arguments,'$.branch'), json_extract(a.arguments,'$.name'))=?
                    AND ((a.status='pending' AND a.expires_at>?) OR a.status IN ('executing','uncertain','interrupted'))
                    LIMIT 1""", (project, ref_target, branch, timestamp)).fetchone()
                if unresolved:
                    raise IntegrationError("conflict", "Review the unresolved branch creation before another write")
            if (current["kind"] == "github" and capability.name in {"pull.create", "pull.create_pinned"}
                    and self._unresolved_draft(project, arguments["branch"], capability.destinations[-1], timestamp)):
                raise IntegrationError("conflict", "Review the unresolved draft request for this branch and repository")
            if self.db.execute(
                """SELECT count(*) FROM integration_approvals WHERE project=?
                   AND status='pending' AND expires_at>?""", (project, timestamp),
            ).fetchone()[0] >= 32:
                raise IntegrationError("limit", "Project pending approval limit reached")
            expiry = (datetime.now(timezone.utc) + timedelta(seconds=_TTL)).isoformat(timespec="microseconds")
            self.db.execute(
                """INSERT INTO integration_approvals VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?,NULL,NULL)""",
                (identifier, project, key, current["epoch"], current["revision"], capability.name, capability.effect,
                 args, destinations,
                 capability.description or capability.title, timestamp, expiry),
            )
            if key_hash is not None:
                self.db.execute("INSERT INTO integration_action_keys VALUES(?,?,?,?,?)", (project, key, key_hash, scope_hash, identifier))
            self._audit(actor, "request", project, key, approval=identifier, capability=capability.name)
            receipt = self.approval(project, identifier)
            if chat_run_id:
                review_changed(self.store.conversations, receipt)
            return receipt

    def claim(self, project, key, approve, actor, *, acknowledge_branch_race=False):
        with self.store._write():
            raw = self.db.execute(
                "SELECT * FROM integration_approvals WHERE project=? AND id=?", (project, key),
            ).fetchone()
            item = self._approval(raw)
            if raw["status"] != "pending":
                raise IntegrationError("conflict", "Approval has already been resolved")
            destination, secret = None, None
            if item["status"] == "expired":
                state = "expired"
            elif not approve:
                state = "denied"
            else:
                try:
                    profile = self._get(project, raw["integration"])
                except KeyError:
                    profile = None
                if (profile and profile["enabled"] and profile["epoch"] == raw["epoch"]
                        and profile["revision"] == raw["revision"]):
                    if raw["capability"] == "pull.create_pinned" and acknowledge_branch_race is not True:
                        raise IntegrationError("approval_required", item["dispatch_notice"])
                    destination = profile
                    if profile["credential_ref"]:
                        try:
                            secret = self.vault.get(profile["credential_ref"])
                        except (OSError, ValueError) as error:
                            raise IntegrationError("credential_unavailable", "The integration credential is unavailable") from error
                    state = "executing"
                else:
                    state = "invalidated"
            self.db.execute("UPDATE integration_approvals SET status=? WHERE id=?", (state, key))
            consent = {"acknowledge_branch_race": True} if state == "executing" and raw["capability"] == "pull.create_pinned" else {}
            self._audit(actor, state, project, raw["integration"], approval=key, **consent)
            item["status"] = state
            review_changed(self.store.conversations, item)
            return item, destination, secret

    def start_chat_search(self, profile, capability, arguments, actor, run_id, *, policy, subject=None):
        """Bind a bounded public read once to the active turn, outside the approval queue."""
        project, key = profile["project"], profile["id"]
        if capability.name != "research.run" or not self.builtin_chat_web(profile):
            raise IntegrationError("capability_denied", "Direct search requires the built-in public provider")
        if redact(arguments, ()) != arguments:
            raise IntegrationError("sensitive_input", "Use only public research terms")
        canonical(arguments, max_bytes=32_000)
        targets = list(capability.destinations)
        canonical(targets, max_bytes=24_000)
        search = {"status": "executing", "integration": key, "revision": profile["revision"],
                  "arguments": arguments, "destinations": targets, "subject": subject}
        with self.store._write():
            if (self._get(project, key) != profile or not policy["automatic_chat_search"]
                    or (arguments["sources"] and not policy["pasted_sources"])
                    or (LINKED_SITE_SCOPE in targets and not (arguments["sources"] and policy["linked_sites"]))
                    or self.chat_search_policy(project) != policy):
                raise IntegrationError("research_invalidated", "Project search settings changed during planning")
            # Reconstruct consent inside the existing turn-binding transaction. The proposed
            # arguments and the plan are not evidence that the user supplied these terms.
            prompt, previous, excluded = self.store.conversations.public_search_origin(project, run_id, arguments["query"])
            if ((excluded and not explicit_web_lookup(prompt)) or
                    not matches_public_turn(prompt, previous, arguments["query"], arguments["sources"])):
                raise IntegrationError("research_public_question_required",
                                       "Send one standalone public question without personal details.")
            bound = self.db.execute("""UPDATE conversation_runs
                SET plan=json_set(plan,'$.web_search',json(?)),updated_at=?
                WHERE id=? AND status='running' AND json_extract(plan,'$.strategy')='research'
                AND json_type(plan,'$.web_search') IS NULL AND json_type(plan,'$.approval') IS NULL
                AND (? OR coalesce(json_extract(plan,'$.individual_query_review'),0)=0)
                AND conversation IN (SELECT id FROM conversations WHERE project=?)""",
                (canonical(search), now(), run_id, bool(arguments["sources"]), project))
            if not bound.rowcount:
                raise IntegrationError("chat_cancelled", "Search cannot start outside an active chat turn")
            self.store.conversations._event(run_id, "research.search", {"status": "executing"})
            self._audit(actor, "search.start", project, key, run_id=run_id)
        return dict(search, id=run_id, project=project, capability=capability.name, effect=capability.effect)

    def finish_chat_search(self, item, actor, *, result=None, error=None, note=None, uncertain=False, chat_answer=None):
        """Keep the report, terminal status and reply in a single transaction."""
        with self.store._write():
            status = finish_search(self.store.conversations, item, result, error, chat_answer)
            if status:
                self._audit(actor, "search." + status, item["project"], item["integration"], run_id=item["id"])

    def chat_research_run(self, project, run_id):
        with self.store._lock:
            return self.db.execute("""SELECT r.status, r.strength, r.max_tokens-COALESCE(json_extract(r.usage,'$.total_tokens'),0)
                AS remaining_tokens FROM conversation_runs r JOIN conversations c ON c.id=r.conversation
                WHERE r.id=? AND c.project=? AND json_extract(r.plan,'$.strategy')='research'""",
                (run_id, project)).fetchone()

    def research_activity(self, project, run_id, stage, host=None):
        detail = {"stage": stage}
        if host:
            detail["host"] = host
        self.research_event(project, run_id, "research.activity", detail)

    def research_event(self, project, run_id, kind, detail):
        # Both live paths publish progress only to the originating active chat turn.
        with self.store._write():
            running = self.db.execute("""SELECT 1 FROM conversation_runs r
                JOIN conversations c ON c.id=r.conversation
                WHERE r.id=? AND c.project=? AND r.status='running' AND json_extract(r.plan,'$.strategy')='research'
                AND (json_extract(r.plan,'$.web_search.status')='executing'
                     OR json_extract(r.plan,'$.approval.status')='executing')""",
                (run_id, project)).fetchone()
            if running:
                self.store.conversations._event(run_id, kind, detail)

    def finish(self, item, actor, *, result=None, error=None, note=None, uncertain=False, chat_answer=None):
        project, key = item["project"], item["id"]
        state = "uncertain" if uncertain else "failed" if error else "completed"
        with self.store._write():
            if note:
                note_id = self.store._insert_note(project, "private", "user", note["title"], note["report"], "document")
                result = dict(result, note_id=note_id)
            fields = (state, None if result is None else canonical(result), None if error is None else canonical(error))
            row = self.db.execute(
                "UPDATE integration_approvals SET status=?,result=?,error=? WHERE id=? AND status='executing'",
                (*fields, key),
            )
            if not row.rowcount:
                raise IntegrationError("conflict", "The integration receipt could not be recorded")
            self._audit(actor, state, project, item["integration"], approval=key)
            receipt = self.approval(project, key)
            review_changed(self.store.conversations, receipt, answer=chat_answer)
            return receipt

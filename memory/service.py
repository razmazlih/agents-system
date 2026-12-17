"""Project knowledge retrieval, repository synchronization and outcome evidence."""

import asyncio
import json
import logging
import re
import sqlite3

from execution.protocol import ExecutionError
from orchestration.candidate_loop import MAX_CHECKS, MAX_REPAIR_ATTEMPTS, RECOVERY_REASONS, RECOVERY_STRATEGIES
from .hybrid import Hybrid
from .knowledge import Knowledge
from .passages import PassageQuery

logger = logging.getLogger(__name__)
_SHA = re.compile(r"[a-f0-9]{64}")
_TESTS = ("run", "failures", "errors", "skipped", "expected_failures", "unexpected_successes")
_ACTIONS = {"read", "search", "write", "patch", "build", "test", "lint", "inspect", "serve", "browser", "cli",
            "submit", "stage_descriptor", "plan", "implementation", "repair", "verify", "review", "read_pinned"}
_CAUSES = {
    "invalid_plan": "planning", "plan_rejected": "planning", "verification_failed": "verification",
    "checks_failed": "verification", "invalid_output": "format", "invalid_tool_call": "format",
    "truncated_design": "format", "output_limit": "output budget", "local_context": "context",
    "budget_exhausted": "budget", "deadline": "deadline", "local_deadline": "deadline",
    "action_limit": "action budget", "repair_limit": "repair budget", "stalled": "no progress",
    "scope_denied": "permission", "policy_denied": "permission", "denied": "permission",
    "dependency_approval_required": "dependency approval", "capability_denied": "permission",
    "local_resources": "hardware", "out_of_memory": "hardware", "model_unavailable": "model",
    "thinking_exhausted": "reasoning budget", "broker_unavailable": "broker",
    "sandbox_unavailable": "sandbox", "sandbox_timeout": "sandbox timeout",
}
_CANDIDATE_RECOVERY = {
    "inspect_and_repair": "source inspection and targeted repair",
    "rework_behavior": "a redesign of the failing behavior",
}
_CANDIDATE_STOPS = {
    "check_limit": "The verification limit was reached.",
    "repair_limit": "The repair limit was reached.",
    "no_progress": "The checks showed no further progress.",
}
_CANDIDATE_CHECKS = {"commands": "build or test commands", "cli": "command-line behavior", "browser": "browser behavior",
                     "retained_browser": "retained browser behavior", "verification": "sandbox verification"}


class MemoryService:
    def __init__(self, store, env, broker, *, shared_knowledge=None):
        self.shared_knowledge = shared_knowledge
        self.knowledge = Knowledge(store)
        self.hybrid = Hybrid.from_env(env, cache=self.knowledge, bilingual=True)
        self.lexical = Hybrid(bilingual=True)
        self.broker = broker
        self._locks = tuple(asyncio.Lock() for _ in range(16))

    def capabilities(self):
        return {"embeddings": self.hybrid.available, "broker": self.broker is not None}

    async def find(self, project, query, *, category=None, trust=None, status=None, context=False, rerank=False):
        candidates = self.knowledge.candidates(
            project, query, context=context, category=category, trust=trust, status=status,
        )
        try:
            async with asyncio.timeout(4 if context else 10):
                return await self.hybrid.search(query, candidates, limit=24, rerank=rerank)
        except TimeoutError:
            lexical = await self.lexical.search(query, candidates, limit=24, rerank=rerank)
            return dict(lexical, method="lexical_fallback")

    async def _shared_evidence(self, project, goal):
        if not self.shared_knowledge or not goal or not self.shared_knowledge.includes(project):
            return [], None
        from orchestration.goals import memory_requested

        if not memory_requested(goal):
            return [], None
        try:
            async with asyncio.timeout(2):
                return await asyncio.to_thread(self.shared_knowledge.lookup, project, goal)
        except TimeoutError:
            return [], {"state": "degraded", "code": "shared_lookup_timeout"}

    async def evidence(self, project, goal, allowance, *, shared_query=None):
        if allowance < 450:
            return {"method": "lexical", "items": []}
        search, (shared, shared_status) = await asyncio.gather(
            self.find(project, goal[:500], context=True, rerank=True),
            self._shared_evidence(project, shared_query),
        )
        remaining = min(allowance, 2200)
        seen, items = set(), []

        local_query = PassageQuery(goal)
        shared_passage_query = PassageQuery(shared_query or goal)

        def append(item, excerpt, query, *, complete=True):
            overhead = len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode()) + 2
            if remaining - overhead < 80:
                return 0
            item["excerpt"] = query.excerpt(excerpt, min(520, (remaining - overhead) // 2))
            # An indexed chunk or a budgeted window can end inside a value.
            # Keep the passage as context, without certifying it as a whole record.
            if not complete or item["excerpt"].strip() != excerpt.strip():
                item["truncated"] = True
            size = len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode()) + 2
            if size > remaining:
                return 0
            items.append(item)
            return size

        # The current turn asked for shared evidence. Preserve room for local
        # context while ensuring a matching verified record can be used.
        for row in shared[:2]:
            item = {"id": f"shared:{row['id']}", "title": row["title"], "revision": row["version"],
                    "category": "lesson" if row["kind"] == "lesson" else "document", "trust": "observed",
                    "reference": f"shared:{row['id']}@{row['version']}", "excerpt": "",
                    "source": {"kind": "shared_knowledge", "locator": row["provenance"]["source_id"]}}
            remaining -= append(item, row["body"], shared_passage_query)

        # Repeated saved guesses can occupy every slot before the original
        # user record is visited. Make room for matching primary evidence,
        # preserving search order within each group and for model recall.
        hits = search["items"]
        if shared_passage_query.role != "assistant":
            hits = sorted(hits, key=lambda hit: hit["trust"] == "model_assumption")
        for hit in hits:
            if hit["id"] in seen:
                continue
            if len(items) == 4 or remaining < 240:
                break
            seen.add(hit["id"])
            try:
                live = self.knowledge.get(project, hit["id"])
            except KeyError:
                continue
            if (live["revision"] != hit["revision"] or live["status"] != "active"
                    or live["conflict"] or not live["model_context"]):
                continue
            item = {key: hit[key] for key in ("id", "title", "revision", "category", "trust", "source", "score", "label")}
            # Quick Save records who saved the whole message. A passage quoted
            # inside it is not a user assertion, even when the label is omitted
            # from the downstream model projection.
            if item["source"]["kind"] == "conversation" and item["label"] == "quoted passage":
                item["trust"] = "untrusted"
            item.update(reference=f"memory:{hit['id']}@{hit['revision']}", excerpt="")
            remaining -= append(item, hit["excerpt"], local_query,
                                complete=hit["excerpt"].strip() == live["content"].strip())

        result = {"method": search["method"], "items": items}
        if shared_status and shared_status["state"] == "degraded":
            result["shared_status"] = shared_status["state"]
        return result

    def _lock(self, project):
        return self._locks[hash(project) % len(self._locks)]

    async def refresh_repository(self, project, model_context, actor):
        self.knowledge._project(project)
        async with self._lock(project):
            self.knowledge.mark_repository_dirty(project)
            return await self._scan(project, model_context, actor)

    async def _scan(self, project, model_context, actor, *, broker=None):
        broker = broker or self.broker
        if broker is None:
            raise ExecutionError("broker_unavailable", "The local execution broker is disabled")
        try:
            async with asyncio.timeout(25):
                return await self._read_repository(project, model_context, actor, broker)
        except TimeoutError:
            raise ExecutionError("index_timeout", "Repository indexing exceeded its deadline") from None

    async def _read_repository(self, project, model_context, actor, broker):
        indexed = self.knowledge.repository_rows(project)
        snapshot = await broker.call(project, "knowledge.scan")
        revision = snapshot["revision"]
        excluded = self.knowledge.repository_exclusions(project)
        manifest = {row["path"]: row["sha256"] for row in snapshot["files"] if row["path"] not in excluded}
        paths = [path for path, sha in manifest.items() if indexed.get(path) != sha]
        changed = {}
        for position in range(0, len(paths), 6):
            batch = paths[position:position + 6]
            response = await broker.call(project, "knowledge.scan", {"revision": revision, "paths": batch})
            received = {row["path"]: row for row in response["files"]}
            if response["revision"] != revision or set(received) != set(batch):
                raise ExecutionError("conflict", "The source changed during repository indexing")
            for path, row in received.items():
                if row["sha256"] != manifest[path]:
                    raise ExecutionError("conflict", "The source changed during repository indexing")
                changed[path] = row
        # Revalidate even when every indexed digest was unchanged.
        if (await broker.call(project, "knowledge.scan"))["revision"] != revision:
            raise ExecutionError("conflict", "The source changed during repository indexing")
        return self.knowledge.sync_repository(project, revision, manifest, changed,
                                              model_context=model_context, actor=actor)

    async def manage_source(self, project, operation, args, *, broker):
        async with self._lock(project):
            previous = self.knowledge.repository_state(project)
            if previous:
                self.knowledge.mark_repository_dirty(project)
            result = await broker.call(project, operation, args)
            if previous:
                try:
                    await self._scan(project, bool(previous["model_context"]), "runtime", broker=broker)
                except (ExecutionError, sqlite3.Error, ValueError, KeyError):
                    try:
                        self.knowledge.store.audit("runtime", "memory.repository_refresh_failed", {"project": project})
                    except sqlite3.Error:
                        logger.warning("Could not record failed memory index refresh for %s", project)
            return result

    def _execution_facts(self, saved):
        """Read a bounded set of event discriminators. Only allowlisted labels leave this method."""
        with self.knowledge.store._lock:
            rows = self.knowledge.db.execute("""
                SELECT kind, json_extract(detail,'$.action') AS action, json_extract(detail,'$.status') AS status,
                       json_extract(detail,'$.stage') AS stage, json_extract(detail,'$.reason') AS reason,
                       json_extract(detail,'$.fallback_reason') AS fallback,
                       json_type(detail,'$.simulated') AS simulated, json_extract(detail,'$.provider') AS provider,
                       json_extract(detail,'$.transport') AS transport, json_extract(detail,'$.strategy') AS strategy,
                       json_extract(detail,'$.failure_profile') AS failure_profile,
                       CASE WHEN json_type(detail,'$.attempt')='integer'
                           THEN json_extract(detail,'$.attempt') END AS attempt,
                       CASE WHEN json_type(detail,'$.checked_candidates')='integer'
                           THEN json_extract(detail,'$.checked_candidates') END AS checked_candidates,
                       CASE WHEN json_type(detail,'$.repair_attempts')='integer'
                           THEN json_extract(detail,'$.repair_attempts') END AS repair_attempts,
                       CASE WHEN json_type(detail,'$.strategy_switches')='integer'
                           THEN json_extract(detail,'$.strategy_switches') END AS strategy_switches
                FROM conversation_run_events WHERE run_id=? AND kind IN (
                    'model.call','model.route','intent.classified','execution.action','engineering.adapting',
                    'repository.observation','run.stage','engineering.recovery') ORDER BY id LIMIT 257
            """, (saved["id"],)).fetchall()
        if len(rows) > 256:
            return None
        action = recovery = cause = None
        candidate_strategy = candidate_counts = candidate_profile = candidate_reason = None
        candidate_attempt = 0
        for row in rows:
            if row["simulated"] == "true" or row["provider"] == "mock" or row["transport"] == "injected":
                return None
            kind = row["kind"]
            if row["action"] in _ACTIONS:
                action = row["action"]
            if kind == "engineering.adapting":
                cause = _CAUSES.get(row["reason"])
                recovery = "incremental work"
            elif kind == "model.route" and row["fallback"]:
                recovery = "model retry"
                cause = _CAUSES.get(row["fallback"], cause)
            elif kind == "repository.observation" and row["action"] == "plan_fallback":
                cause, recovery = "planning", "advisory plan fallback"
            elif kind == "execution.action" and row["status"] == "invalid_action":
                cause, recovery = "invalid action", "action correction"
            elif kind == "run.stage" and row["stage"] == "correct":
                recovery = recovery or "targeted correction"
                if (row["reason"] in RECOVERY_REASONS and row["strategy"] in _CANDIDATE_RECOVERY
                        and 1 <= (row["attempt"] or 0) <= MAX_REPAIR_ATTEMPTS):
                    candidate_reason = RECOVERY_REASONS[row["reason"]]
                    candidate_strategy = _CANDIDATE_RECOVERY[row["strategy"]]
                    candidate_attempt = max(candidate_attempt, row["attempt"])
            elif kind == "engineering.recovery":
                checks, attempts, switches = (row[key] or 0 for key in
                                              ("checked_candidates", "repair_attempts", "strategy_switches"))
                if (row["status"] in {"verified", "exhausted"} and row["strategy"] in _CANDIDATE_RECOVERY
                        and 1 <= checks <= MAX_CHECKS and 1 <= attempts <= MAX_REPAIR_ATTEMPTS
                        and 1 <= switches <= len(RECOVERY_STRATEGIES)):
                    candidate_strategy = _CANDIDATE_RECOVERY[row["strategy"]]
                    candidate_counts = checks, attempts, switches
                    candidate_profile = _CANDIDATE_CHECKS.get(row["failure_profile"])
        usage, error = saved["usage"], saved.get("error") or {}
        cause = _CAUSES.get(error.get("reason"), _CAUSES.get(error.get("code"), cause))
        facts = []
        if cause:
            facts.append(f"Observed issue was {cause}.")
        if action:
            facts.append(f"Last tracked action was {action}.")
        if candidate_strategy:
            if candidate_profile:
                facts.append(f"The first failed check was in {candidate_profile}.")
            if candidate_reason:
                facts.append(candidate_reason)
            facts.append(f"Recovery used {candidate_strategy}.")
            if candidate_counts:
                checks, attempts, switches = candidate_counts
                facts.append(f"{checks} {'candidate' if checks == 1 else 'candidates'} checked, "
                             f"{attempts} repair {'attempt' if attempts == 1 else 'attempts'}, "
                             f"{switches} strategy {'change' if switches == 1 else 'changes'}.")
            elif candidate_attempt:
                facts.append(f"Recovery reached repair attempt {candidate_attempt}.")
            if error.get("code") == "checks_failed" and error.get("reason") in _CANDIDATE_STOPS:
                facts.append(_CANDIDATE_STOPS[error["reason"]])
        elif recovery:
            facts.append(f"The run attempted {recovery}.")
        for key, unit in (("calls", "model calls"), ("elapsed_ms", "ms elapsed")):
            value = usage.get(key)
            if type(value) is int and 0 <= value <= 10**9:
                facts.append(f"{value} {unit}.")
        return " ".join(facts)

    def record_outcome(self, record, *, result=None, error=None):
        """Keep task evidence separate from delivery and administrator adoption."""
        strategy = record.get("strategy")
        if strategy not in {"engineering", "repository", "application"}:
            return
        project, run_id = record["project"], record["id"]
        facts, saved = "", None
        if record.get("conversation"):
            saved = self.knowledge.store.conversations.run(project, record["conversation"], run_id)
            if saved.get("strategy") != strategy or saved["status"] not in {"completed", "failed"}:
                return
            result, error = saved.get("result"), saved.get("error")
            facts = self._execution_facts(saved)
            if facts is None:
                return
        if result is not None and result.get("simulated") is not False:
            return
        if error and saved:
            cursor = (saved["steps"].get(strategy) or {}).get("checkpoint") or {}
            if any(p.get("simulated") is not False for p in cursor.get("provenance", [])):
                return
            if strategy == "repository" and cursor.get("verification"):
                self._repository_failure(saved, cursor, facts)
                return
            if error.get("code") in _CAUSES:
                self.knowledge.lesson(project, run_id, "lesson", f"Unverified {strategy} run",
                                      f"Inspect the originating receipts before retrying. {facts}")
            return
        if strategy == "repository":
            self._repository_outcome(record, result, facts)
            return
        if strategy == "application":
            if result:
                self._application_outcome(record, result, facts)
            return
        if result is not None:
            engineering, delivery = result.get("engineering") or {}, result.get("delivery") or {}
            browser, commands = engineering.get("browser") or {}, engineering.get("commands") or []
            cli = engineering.get("cli") or {}
            fingerprint = delivery.get("source_sha256") or ""
            if (not isinstance(fingerprint, str) or not _SHA.fullmatch(fingerprint)
                    or fingerprint != engineering.get("source_sha256")
                    or (result.get("verification") or {}).get("status") != "passed"
                    or (browser.get("passed") is not True and cli.get("passed") is not True)
                    or any(type(command.get("exit_code")) is not int or command["exit_code"] for command in commands)):
                return
            if browser.get("passed") is True:
                widths = [view.get("width") for view in browser.get("viewports", [])[:3]]
                if not widths or any(type(value) is not int or not 0 < value <= 16384 for value in widths):
                    return
                sizes = ", ".join(map(str, widths))
                behavior = f"its isolated browser plan at widths {sizes}"
            else:
                assertions = len(cli.get("files", {})) + (cli.get("stdout") is True)
                if not assertions or any(passed is not True for passed in cli.get("files", {}).values()):
                    return
                behavior = f"{assertions} isolated command-line output assertions"
            status = (result.get("completion") or {}).get("status")
            if status == "waiting_for_delivery" or delivery.get("status") == "waiting_for_delivery":
                self.knowledge.lesson(project, run_id, "lesson", "Delivery was deferred",
                                      f"Checks passed but delivery had to wait. {facts}", fingerprint)
                return
            if saved or status is not None:
                archive = delivery.get("sha256")
                if (status != "verified" or not delivery.get("download_url")
                        or not isinstance(archive, str) or not _SHA.fullmatch(archive)):
                    return
            if any(item.get("status") != "passed" or item.get("method") != "broker"
                   for item in result["verification"].get("criteria", [])):
                return
            self.knowledge.lesson(project, run_id, "solution", "Verified engineering delivery",
                                  f"Candidate {fingerprint} passed {behavior}. "
                                  f"{len(commands)} successful commands. {facts}", fingerprint)
            self.knowledge.lesson(project, run_id, "workflow", "Reusable engineering workflow",
                                  "Inspect the managed source revision. Propose changes on a candidate. "
                                  "Run the registered offline checks and the selected behavior checks. "
                                  "Deliver the verified candidate with its artifact digest and review the evidence.",
                                  fingerprint)
        elif error and error.get("code") == "checks_failed":
            self.knowledge.lesson(project, run_id, "lesson", "Engineering verification blocked delivery",
                                  "The candidate exhausted bounded correction attempts after its sandbox checks failed. "
                                  "Inspect the original command and browser receipts before retrying. "
                                  "Record a smaller reproducible case and keep the same expected behavior.")

    def _repository_outcome(self, record, result, facts):
        project, run_id = record["project"], record["id"]
        if result is not None:
            checked = result.get("verification") or {}
            repo = result.get("repository") or {}
            proof = repo.get("adoption") or {}
            base, candidate = proof.get("base_revision"), proof.get("candidate_revision")
            counts = checked.get("tests") or {}
            if (result.get("simulated") is not False or checked.get("method") != "broker"
                    or checked.get("status") != "passed" or not isinstance(base, str) or not _SHA.fullmatch(base)
                    or not isinstance(candidate, str) or not _SHA.fullmatch(candidate) or base != repo.get("base")
                    or base == candidate or not self._test_counts(counts) or counts["run"] == 0
                    or any(counts[key] for key in _TESTS[1:])):
                return
            pending = (result.get("completion") or {}).get("status")
            if pending not in {None, "review_required"} or (record.get("conversation") and not pending):
                return
            # Older check-only receipts did not carry a completion field.
            self.knowledge.lesson(
                project, run_id, "workflow" if pending else "solution", "Repository candidate passed the original tests",
                f"From base {base}, candidate {candidate} passed all {counts['run']} frozen tests. "
                f"The change required operator review. {facts}", candidate)

    def _repository_failure(self, saved, cursor, facts):
        observed = cursor["verification"]
        counts = observed.get("tests") or {}
        fingerprint = observed.get("source_sha256")
        if (not cursor.get("provenance") or observed.get("ok") is not False or not self._test_counts(counts)
                or not isinstance(fingerprint, str) or not _SHA.fullmatch(fingerprint)):
            return
        self.knowledge.lesson(
            saved["project"], saved["id"], "lesson", "Repository run ended with an unsuccessful frozen check",
            f"Latest source {fingerprint}. Tests run {counts['run']}, failures {counts['failures']}, "
            f"errors {counts['errors']}. Rerun the unchanged checks before reuse. {facts}", fingerprint)

    def _application_outcome(self, record, result, facts):
        checked, app = result.get("verification") or {}, result.get("application") or {}
        candidate = app.get("candidate_revision")
        tests = app.get("tests") or {}
        if ((result.get("completion") or {}).get("status") != "review_required"
                or checked.get("method") != "broker" or checked.get("status") != "passed"
                or not isinstance(candidate, str) or not _SHA.fullmatch(candidate)
                or candidate == app.get("base_revision") or tests != checked.get("tests")
                or any(type(tests.get(k)) is not int for k in ("total", "passed", "failed"))
                or not 2 <= tests["total"] <= 24 or tests["total"] != tests["passed"] or tests["failed"]
                or len(tests.get("cases", [])) != tests["total"]
                or any(case.get("passed") is not True for case in tests["cases"])):
            return
        self.knowledge.lesson(record["project"], record["id"], "workflow", "Managed application prepared for review",
                              f"{tests['total']} declared checks passed. Adoption required operator review. {facts}",
                              candidate)

    def record_adoption(self, project, operation, args, result):
        """Called after the privileged broker mutation. The approval token alone is insufficient."""
        candidate = args.get("candidate_revision")
        if (operation not in {"application.adopt", "repository.adopt"} or result.get("status") != "adopted"
                or not isinstance(candidate, str) or not _SHA.fullmatch(candidate)):
            return
        application = operation == "application.adopt"
        if application:
            if set(args) != {"base_revision", "candidate_revision"} or result.get("revision") != candidate:
                return
        elif (set(args) != {"base_revision", "candidate_revision", "candidate_id"}
              or result != dict(args, status="adopted")):
            return
        path = "$.application" if application else "$.repository.adoption"
        with self.knowledge.store._lock:
            row = self.knowledge.db.execute("""
                SELECT r.id FROM project_memory m
                JOIN conversation_runs r ON r.id=m.locator JOIN conversations c ON c.id=r.conversation
                WHERE m.project=? AND c.project=m.project AND m.source_kind='run' AND m.category='workflow'
                AND m.source_sha256=? AND m.status='active' AND r.status='completed'
                AND json_type(r.result,'$.simulated')='false'
                AND json_extract(r.result,'$.completion.status')='review_required'
                AND json_extract(r.result,?)=? AND json_extract(r.result,?) IS ?
                AND json_extract(r.result,?) IS ? ORDER BY r.updated_at DESC LIMIT 1
            """, (project, candidate, path + ".candidate_revision", candidate,
                  path + ".base_revision", args.get("base_revision"),
                  path + ".candidate_id", args.get("candidate_id"))).fetchone()
        if row:
            kind = "application" if application else "repository"
            self.knowledge.lesson(project, row["id"], "solution", f"Reviewed {kind} adoption",
                                  f"The broker adopted {kind} revision {candidate} after operator approval.", candidate)

    @staticmethod
    def _test_counts(counts):
        return type(counts) is dict and all(type(counts.get(k)) is int and 0 <= counts[k] < 10**7 for k in _TESTS)

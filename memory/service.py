"""Project knowledge retrieval, repository synchronization and outcome evidence."""

import asyncio
import json
import logging
import re
import sqlite3

from execution.protocol import ExecutionError
from .hybrid import Hybrid
from .knowledge import Knowledge, clip
from .passages import PassageQuery

logger = logging.getLogger(__name__)
_SHA = re.compile(r"[a-f0-9]{64}")
_TESTS = ("run", "failures", "errors", "skipped", "expected_failures", "unexpected_successes")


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

        def append(item, excerpt, query):
            overhead = len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode()) + 2
            if remaining - overhead < 80:
                return 0
            item["excerpt"] = query.excerpt(excerpt, min(520, (remaining - overhead) // 2))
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

        for hit in search["items"]:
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
            item.update(reference=f"memory:{hit['id']}@{hit['revision']}", excerpt="")
            remaining -= append(item, hit["excerpt"], local_query)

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

    def record_outcome(self, record, *, result=None, error=None):
        """Learn from verified broker evidence, never from self-reported success."""
        if record.get("strategy") == "repository":
            self._repository_outcome(record, result, error)
            return
        if record.get("strategy") != "engineering":
            return
        project, run_id = record["project"], record["id"]
        if result is not None:
            engineering, delivery = result.get("engineering") or {}, result.get("delivery") or {}
            browser, commands = engineering.get("browser") or {}, engineering.get("commands") or []
            cli = engineering.get("cli") or {}
            fingerprint = delivery.get("source_sha256") or ""
            if (result.get("simulated") is not False or not _SHA.fullmatch(fingerprint)
                    or fingerprint != engineering.get("source_sha256")
                    or (result.get("verification") or {}).get("status") != "passed"
                    or (browser.get("passed") is not True and cli.get("passed") is not True)
                    or any(command.get("exit_code") != 0 for command in commands)):
                return
            checks = ", ".join(clip(" ".join(command["argv"]), 140) for command in commands[:12])
            if browser.get("passed") is True:
                sizes = ", ".join(str(view["width"]) for view in browser["viewports"][:3])
                behavior = f"its isolated browser plan at widths {sizes}"
            else:
                assertions = len(cli.get("files", {})) + (cli.get("stdout") is True)
                if not assertions or any(passed is not True for passed in cli.get("files", {}).values()):
                    return
                behavior = f"{assertions} isolated command-line output assertions"
            self.knowledge.lesson(project, run_id, "solution", "Verified engineering delivery",
                                  f"Candidate {fingerprint} passed {behavior}. "
                                  f"Successful commands: {checks or 'none required'}.", fingerprint)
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

    def _repository_outcome(self, record, result, error):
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
            self.knowledge.lesson(
                project, run_id, "solution", "Repository candidate passed the original tests",
                f"From base {base}, candidate {candidate} passed all {counts['run']} frozen tests. "
                "Review the recorded diff and its test scope before reusing the change.", candidate)
        elif error and record.get("conversation"):
            saved = self.knowledge.store.conversations.run(project, record["conversation"], run_id)
            cursor = (saved["steps"].get("repository") or {}).get("checkpoint") or {}
            observed = cursor.get("verification") or {}
            counts = observed.get("tests") or {}
            fingerprint = observed.get("source_sha256")
            provenance = cursor.get("provenance") or []
            if (saved["status"] != "failed" or not provenance or any(p.get("simulated") is not False for p in provenance)
                    or observed.get("ok") is not False or not self._test_counts(counts)
                    or not isinstance(fingerprint, str) or not _SHA.fullmatch(fingerprint)):
                return
            self.knowledge.lesson(
                project, run_id, "lesson", "Repository run ended with an unsuccessful frozen check",
                f"Latest source {fingerprint}. Tests run {counts['run']}, failures {counts['failures']}, "
                f"errors {counts['errors']}. Inspect the originating run and rerun the unchanged checks before reuse.",
                fingerprint)

    @staticmethod
    def _test_counts(counts):
        return type(counts) is dict and all(type(counts.get(k)) is int and 0 <= counts[k] < 10**7 for k in _TESTS)

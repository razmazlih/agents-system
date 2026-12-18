import asyncio
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from agents import AgentRegistry
from backend.conversation_runs import ConversationRuns
from memory.conversations import ConversationConflict, ProjectConflict
from memory.knowledge import Knowledge
from memory.store import SCHEMA, SCHEMA_VERSION, Store
from models import ProviderUnavailable
from models.budget import Usage
from orchestration import EngineBusy, EngineLimits
from orchestration.engineering import EngineeringPlan
from orchestration.goals import Criterion, GoalPlan, Step
from scripts.archive import DATABASE, MANIFEST, backup, restore, verify


class ConversationStorageTests(unittest.TestCase):
    def test_only_a_verified_current_writer_can_advance_the_project(self):
        with closing(Store(":memory:")) as store:
            chats = store.conversations
            project, scope = "gallery", "d" * 32
            chats.create_project(project, "Gallery", actor="operator")
            route = {"head": None, "mode": "engineering", "intent": "build", "project_scope": scope}
            delivery = {"source_sha256": "a" * 64, "sha256": "b" * 64, "revision": "c" * 32,
                        "status": "waiting_for_delivery", "download_url": None}
            result = ConversationRuns._engineering_completion({
                "answer": "A candidate", "simulated": False,
                "engineering": {"source_sha256": "a" * 64, "archive_sha256": "b" * 64, "revision": "c" * 32},
                "delivery": delivery, "verification": {"status": "passed"},
            }, route)

            def writer():
                conversation = chats.create_conversation(project, "Trial", actor="operator")["id"]
                run = chats.create_run(project, conversation, "Create a gallery", "auto", 512, actor="operator",
                                       delivery_route=route, engineering=True)
                chats.start(run["id"])
                return conversation, run["id"]

            _, fixture = writer()
            chats.finish(fixture, "completed", result=dict(result, simulated=True))
            self.assertEqual(chats.builds(project), [])
            # A second writer can revise a consulted decision after the last
            # node check, before the transaction that advances the project.
            knowledge = Knowledge(store)
            fields = dict(title="Gallery order", content="Newest first", evidence_key="order",
                          model_context=True, actor="operator")
            entry = knowledge.create(project, category="decision", trust="user_recorded", **fields)
            stale_chat, stale_run = writer()
            selected = {"items": [{"id": entry["id"], "revision": entry["revision"]}]}
            updated = knowledge.update(project, entry["id"], expected_revision=entry["revision"],
                                       status="active", **dict(fields, content="Oldest first"))
            with self.assertRaises(ProjectConflict):
                chats.finish(stale_run, "completed", result=dict(result, memory=selected))
            self.assertEqual(chats.run(project, stale_chat, stale_run)["status"], "running")
            self.assertEqual(chats.builds(project), [])
            chats.finish(stale_run, "failed", error={"code": "conflict", "retryable": False})
            result["memory"] = {"items": [{"id": entry["id"], "revision": updated["revision"]}]}
            chat, run_id = writer()
            with self.assertRaises(ValueError):
                chats.finish(run_id, "completed", result=dict(result, delivery=dict(delivery, sha256="1" * 64)))
            self.assertEqual(chats.builds(project), [])
            # Inject a head change between admission and finish. Completion
            # must retain the losing revision without replacing the winner.
            with store._write():
                store._db.execute("INSERT INTO project_revisions VALUES(NULL,?,?,?,?,?,?,?,?)",
                                  (project, scope, "e" * 32, "", "a" * 64, "b" * 64, "f" * 32, "2026-12-16"))
            chats.finish(run_id, "completed", result=result)
            chats.resolve_delivery(project, chat, run_id, dict(delivery, download_url="/d/other"))
            saved = chats.run(project, chat, run_id)["result"]
            self.assertEqual(saved["completion"]["status"], "project_conflict")
            self.assertEqual(saved["delivery"]["revision"], "c" * 32)
            self.assertEqual([r["revision"] for r in chats.builds(project)], ["e" * 32])
            self.assertEqual(chats.delivery_context(project, chat)["artifact"]["revision"], "e" * 32)

    def test_immediate_and_pending_archives_must_match_the_verified_revision_and_parent(self):
        from execution.protocol import ExecutionError

        prior = "a" * 32
        route = {"intent": "edit", "base": {"revision": prior}}
        evidence = {"source_sha256": "b" * 64, "archive_sha256": "c" * 64, "revision": "d" * 32}
        result = {"engineering": evidence, "verification": {"status": "passed"}}
        published = {"source_sha256": evidence["source_sha256"], "sha256": evidence["archive_sha256"],
                     "revision": evidence["revision"], "parent_revision": prior, "download_url": "/d/fixture"}
        pending = dict(published, status="waiting_for_delivery", download_url=None)
        for proof, status in ((published, "verified"), (pending, "waiting_for_delivery")):
            actual = ConversationRuns._engineering_completion(dict(result, delivery=proof), route)
            self.assertEqual(actual["completion"]["status"], status)
            for field, replacement in (("source_sha256", "e" * 64), ("sha256", "f" * 64),
                                       ("parent_revision", None), ("revision", prior)):
                with self.subTest(status=status, field=field), self.assertRaises(ExecutionError) as rejected:
                    ConversationRuns._engineering_completion(dict(result, delivery={**proof, field: replacement}), route)
                self.assertEqual(rejected.exception.code, "digest_mismatch")

    def test_pending_delivery_accepts_only_matching_issued_links(self):
        from execution.protocol import ExecutionError

        source, archive, revision = "a" * 64, "b" * 64, "c" * 32
        pending = {"status": "waiting_for_delivery", "source_sha256": source, "sha256": archive,
                   "revision": revision, "download_url": None, "preview_url": None}
        result = {"answer": "Project verified.",
                  "engineering": {"source_sha256": source, "archive_sha256": archive, "revision": revision,
                                  "coverage": {"live_preview": False}},
                  "verification": {"status": "passed", "criteria": [{"id": "delivery", "status": "pending"}]},
                  "delivery": pending}
        route = {"intent": "build"}
        checked = ConversationRuns._engineering_completion(result, route)
        self.assertEqual(checked["completion"]["status"], "waiting_for_delivery")
        with self.assertRaisesRegex(ExecutionError, "pending deliverable"):
            ConversationRuns._engineering_completion({**result, "delivery": {**pending, "sha256": ""}}, route)
        with closing(Store(":memory:")) as store:
            repo = store.conversations
            chat = repo.create_conversation("default", "Chat", actor="operator")["id"]
            run = repo.create_run("default", chat, "Build project", "workflow", 100, actor="operator",
                                  engineering=True)["id"]
            repo.start(run)
            repo.finish(run, "completed", result=checked)
            issued = {"source_sha256": source, "sha256": archive, "revision": revision,
                      "download_url": "http://127.0.0.1:4200/d/archive/project.zip",
                      "preview_url": "http://127.0.0.1:4200/p/preview/"}
            repo.resolve_delivery("default", chat, run, {**issued, "sha256": "f" * 64})
            self.assertEqual(repo.run("default", chat, run)["result"]["delivery"], pending)
            repo.resolve_delivery("default", chat, run, issued)
            repo.resolve_delivery("default", chat, run, {**issued, "preview_url": None})
            resolved = repo.run("default", chat, run)["result"]
            self.assertEqual(resolved["completion"]["status"], "verified")
            self.assertEqual(resolved["delivery"], issued)
            self.assertEqual(resolved["verification"]["criteria"][0]["status"], "passed")
            self.assertTrue(resolved["engineering"]["coverage"]["live_preview"])

    def test_delivery_without_verification_and_forged_verification_are_rejected(self):
        from backend.conversation_runs import require_verified_completion
        from execution.protocol import ExecutionError

        source, archive, revision = "a" * 64, "b" * 64, "c" * 32
        evidence = {"source_sha256": source, "archive_sha256": archive, "revision": revision}
        delivery = {"source_sha256": source, "sha256": archive, "revision": revision,
                    "download_url": "/d/app.zip"}
        route = {"intent": "build"}
        # A delivery without a passing verification receipt is rejected.
        for verification in (None, {"status": "failed"}, {"status": "needs_review"}):
            result = {"engineering": evidence, "delivery": delivery}
            if verification is not None:
                result["verification"] = verification
            with self.subTest(verification=verification), self.assertRaises(ExecutionError) as rejected:
                ConversationRuns._engineering_completion(result, route)
            self.assertEqual(rejected.exception.code, "verification_failed")
        # A forged completion status or receipt is rejected even when the result
        # claims the verification passed.
        forged = (
            {"completion": {"status": "verified"}, "delivery": delivery,
             "verification": {"status": "passed"}},
            {"completion": {"status": "verified"}, "engineering": evidence,
             "verification": {"status": "passed"}, "delivery": {**delivery, "sha256": "f" * 64}},
            {"completion": {"status": "review_required"},
             "verification": {"status": "passed", "method": "model", "tests": {"run": 3}}},
            {"completion": {"status": "verified_checks"},
             "verification": {"status": "passed", "method": "broker",
                              "tests": {"passed": 0, "failed": 1, "total": 1}}},
            {"completion": {"status": "verified"}, "verification": {"status": "passed"}},
        )
        for result in forged:
            with self.subTest(result=result), self.assertRaises(ExecutionError) as rejected:
                require_verified_completion(result)
            self.assertEqual(rejected.exception.code, "verification_failed")
        # A genuine bound delivery and a broker review stay accepted.
        require_verified_completion({"engineering": evidence, "delivery": delivery,
                                     "verification": {"status": "passed"},
                                     "completion": {"status": "verified"}})
        require_verified_completion({"completion": {"status": "review_required"},
                                     "verification": {"status": "passed", "method": "broker",
                                                      "tests": {"run": 4, "passed": 4, "total": 4}}})

    def test_engineering_repair_cursor_holds_edits_and_observed_failure_together(self):
        with closing(Store(":memory:")) as store:
            repo = store.conversations
            chat = repo.create_conversation("default", "Chat", actor="operator")["id"]
            created = repo.create_run("default", chat, "Build example", "workflow", 100, actor="operator",
                                      engineering=True)
            repo.start(created["id"])
            repo.set_plan(created["id"], EngineeringPlan().as_data())
            cursor = {"edits": [{"path": "example.py", "content": "value = '''" + "\x07" * 21_670 + "'''",
                                 "expected_sha256": None}],
                      "failure": "פעולה נכשלה" * 400}
            repo.save_engineering_progress(created["id"], "engineering", cursor, {"calls": 1})
            self.assertEqual(repo.engineering_progress(created["id"], "engineering"), cursor)
            with self.assertRaisesRegex(ValueError, "JSON payload exceeds limit"):
                repo.save_engineering_progress(created["id"], "engineering", {"oversized": "a" * 262_144}, {"calls": 2})
            self.assertEqual(repo.engineering_progress(created["id"], "engineering"), cursor)
            self.assertEqual(repo.run("default", chat, created["id"])["usage"]["calls"], 1)

    def test_oversized_staged_repair_saves_anchor_without_raising_checkpoint_limit(self):
        with closing(Store(":memory:")) as store:
            repo = store.conversations
            chat = repo.create_conversation("default", "Chat", actor="operator")["id"]
            run = repo.create_run("default", chat, "Build example", "workflow", 100, actor="operator",
                                  engineering=True)["id"]
            repo.start(run)
            repo.set_plan(run, EngineeringPlan().as_data())
            anchor = {"edits": [{"path": "app.js", "content": "/*" + "\x01" * 23_000 + "*/"}],
                      "failure": "Observed browser failure"}
            staged = {"edits": [{"path": "app.js", "content": "/*" + "\x02" * 23_000 + "*/"}],
                      "repair_anchor": anchor, "failure": None, "checked": ["a" * 64]}
            repo.save_engineering_progress(run, "engineering", staged, {"calls": 2})
            self.assertEqual(repo.engineering_progress(run, "engineering"),
                             {**anchor, "checked": staged["checked"]})
            self.assertEqual(repo.run("default", chat, run)["usage"]["calls"], 2)

    def test_user_context_selects_prior_requirements_before_packing(self):
        with closing(Store(":memory:")) as store:
            repo = store.conversations
            chat = repo.create_conversation("default", "Chat", actor="operator")["id"]
            first = repo.create_run("default", chat, "Use violet for the label.", "auto", 100, actor="operator")["id"]
            repo.start(first)
            repo.finish(first, "completed", result={"answer": "Unrelated explanation. " * 120})
            follow_up = repo.create_run("default", chat, "Apply the convention.", "auto", 100, actor="operator")["id"]
            context = repo.context(chat, follow_up, max_chars=160, max_messages=1, user_only=True)
            self.assertEqual(context, [{"role": "user", "content": "Use violet for the label."}])

    def test_delete_conversation_protects_active_runs_and_cascades_transcript(self):
        with closing(Store(":memory:")) as store:
            repo = store.conversations
            chat = repo.create_conversation("default", "Chat", actor="operator")["id"]
            run = repo.create_run("default", chat, "Question", "direct", 100, actor="operator")["id"]
            for state in ("queued", "running"):
                if state == "running":
                    repo.start(run)
                with self.assertRaises(ConversationConflict):
                    repo.delete_conversation("default", chat, actor="operator")
                self.assertEqual(repo.status("default", chat, run), state)
            repo.finish(run, "completed", result={"answer": "Answer"})
            repo.delete_conversation("default", chat, actor="operator")
            with self.assertRaises(KeyError):
                repo.conversation("default", chat)
            for table in ("conversation_runs", "conversation_messages", "conversation_run_events"):
                self.assertEqual(store._db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_only_an_accepted_send_clears_failed_messages_in_its_own_chat(self):
        with closing(Store(":memory:")) as store:
            repo = store.conversations
            chat, other = [repo.create_conversation("default", title, actor="operator")["id"]
                           for title in ("Current", "Other")]
            def send(conversation, prompt, **kwargs):
                return repo.create_run("default", conversation, prompt, "auto", 100, actor="operator", **kwargs)["id"]

            earlier = send(chat, "Earlier")
            repo.start(earlier)
            repo.finish(earlier, "completed", result={"answer": "Saved answer"})
            for conversation in (chat, other):
                failed = send(conversation, "Try this")
                repo.finish(failed, "failed", error={"code": "unavailable", "retryable": False})
            with self.assertRaises(KeyError):
                # A malformed internal plan fails after inserting the replacement turn.
                send(chat, "Rejected", plan={"strategy": "research"})
            def transcript(conversation):
                return [msg["content"] for msg in repo.conversation("default", conversation)["messages"]]

            self.assertEqual(transcript(chat), ["Earlier", "Saved answer", "Try this"])
            send(chat, "Try this")
            self.assertEqual(transcript(chat), ["Earlier", "Saved answer", "Try this"])
            self.assertEqual(transcript(other), ["Try this"])

    def test_old_schema_upgrade_and_archive_preserves_original_for_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "previous"
            path.mkdir()
            (path / "workspace").mkdir()
            with closing(sqlite3.connect(path / DATABASE)) as connection:
                connection.executescript(SCHEMA.read_text() + "\nPRAGMA user_version=1;")
                connection.execute(
                    "INSERT INTO tasks VALUES('prior','legacy','question','completed',?,NULL,'{}','A','B')",
                    (json.dumps("exact answer"),))
                connection.commit()
            with self.assertRaisesRegex(ValueError, "Start the current workbench"):
                Store(path / DATABASE, allow_schema_upgrade=False)
            snapshot = root / "snapshot"
            restored = root / "restored"
            self.assertEqual(backup(path, snapshot)["schema"], 1)
            self.assertEqual(verify(snapshot)["schema"], 1)
            self.assertEqual(restore(snapshot, restored)["schema"], 1)
            with closing(Store(restored / DATABASE)) as upgraded:
                self.assertEqual(upgraded.task("prior")["result"], "exact answer")
                self.assertEqual(upgraded.conversations.project("legacy")["created_at"], "A")
                conversation = upgraded.conversations.create_conversation("legacy", "Discussion", actor="operator")
                new_run = upgraded.conversations.create_run("legacy", conversation["id"], "New turn", "direct", 100,
                                                            actor="operator")
                upgraded.conversations.start(new_run["id"])
                upgraded.conversations.finish(new_run["id"], "completed", result={"answer": "Exact. 1234"})
            with closing(sqlite3.connect(path / DATABASE)) as original:
                self.assertEqual(original.execute("PRAGMA user_version").fetchone()[0], 1)
            next_archive = root / "next"
            self.assertEqual(backup(restored, next_archive)["schema"], SCHEMA_VERSION)
            destination = root / "round-trip"
            restore(next_archive, destination)
            with closing(Store(destination / DATABASE)) as upgraded:
                self.assertEqual(upgraded.conversations.run("legacy", conversation["id"], new_run["id"])["result"],
                                 {"answer": "Exact. 1234"})
            manifest = next_archive / MANIFEST
            metadata = json.loads(manifest.read_text())
            manifest.write_text(json.dumps({**metadata, "schema": 1}))
            with self.assertRaisesRegex(ValueError, "manifest schema mismatch"):
                verify(next_archive)

    def test_interrupted_answer_replays_once_and_resumes_from_a_clean_cursor(self):
        with closing(Store(":memory:")) as store:
            repo = store.conversations
            conversation = repo.create_conversation("default", "Chat", actor="operator")["id"]
            key = ("default", conversation)
            run_id = repo.create_run(*key, "Hello", "direct", 100, actor="operator")["id"]
            repo.start(run_id)
            repo.event(run_id, "answer_delta", {"text": "א"})
            repo.event(run_id, "answer_delta", {"text": " ב"})
            repo.finish(run_id, "interrupted")
            run = repo.conversation(*key)["runs"][0]
            self.assertEqual(run["partial_answer"], "א ב")
            replay = repo.events(*key, run_id, after=run["answer_cursor"])
            self.assertEqual([event["kind"] for event in replay], ["run.status"])
            resumed = repo.resume(*key, run_id, actor="operator")
            self.assertGreater(resumed["answer_cursor"], run["answer_cursor"])
            self.assertFalse(resumed.get("partial_answer"))
            repo.start(run_id)
            repo.event(run_id, "answer_delta", {"text": "חדש"})
            self.assertEqual(repo.run(*key, run_id)["partial_answer"], "חדש")
            repo.finish(run_id, "completed", result={"answer": "חדש"})
            transcript = repo.conversation(*key)
            self.assertNotIn("partial_answer", transcript["runs"][0])
            self.assertEqual([msg["content"] for msg in transcript["messages"]], ["Hello", "חדש"])

    def test_project_scope_paging_and_legacy_project_discovery(self):
        with closing(Store(":memory:")) as store:
            repo = store.conversations
            store.create_task("new-run", "legacy", "Legacy task")
            self.assertEqual(repo.project("legacy")["id"], "legacy")
            repo.create_project("other", "Other", actor="operator")
            self.assertEqual([item["id"] for item in repo.projects(after="default", limit=1)], ["legacy"])
            first = repo.create_conversation("legacy", "א", actor="operator")
            second = repo.create_conversation("legacy", "ב", actor="operator")
            self.assertEqual(repo.conversations("legacy", limit=1), [second])
            self.assertEqual(repo.conversations("legacy", before=second["id"]), [first])
            with self.assertRaises(KeyError):
                repo.conversations("other", before=first["id"])
            run_id = repo.create_run("legacy", first["id"], "Ask", "auto", 100, actor="operator")["id"]
            with self.assertRaises(KeyError):
                repo.run("other", first["id"], run_id)
            with self.assertRaises(KeyError):
                repo.events("legacy", second["id"], run_id)


class _Fixture:
    def __init__(self, controller, *, workflow=False):
        self.registry = AgentRegistry.load()
        self.controller = controller
        self.prepared = 0
        self.executed = []
        if workflow:
            self.plan = GoalPlan("workflow", "fixture", (
                Step("step-1", "research", "Extract evidence", (), (), "specialist"),
                Step("step-2", "quality_assurance", "Check evidence", ("step-1",), (), "specialist"),
                Step("synthesis", "manager", "Prepare answer", ("step-1", "step-2"), (), "synthesis"),
            ), (Criterion("criterion-1", "Keep the exact amount"),))
        else:
            self.plan = GoalPlan("direct", "fixture", (Step("answer", "manager", "Answer", (), (), "answer"),), ())

    async def prepare(self, goal, context, mode, budget, emit):
        self.prepared += 1
        return self.plan

    async def execute_step(self, step, *, goal, context, prior, budget, **kwargs):
        self.executed.append((step.id, goal, context, prior))
        estimate = Usage(9, 6, budget.cost)
        budget.reserve(estimate)
        actual = None
        try:
            await self.controller(step)
            actual = Usage(6, 4, budget.cost)
            if step.kind == "specialist":
                return {"finding": "1,024"}
            return {"answer": "Exact amount: 1,024", "verification": {"status": "verified"}, "simulated": True}
        finally:
            budget.settle(estimate, actual)


async def _no_wait(step):
    return None


class ConversationRunTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / DATABASE
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        self.repo = self.store.conversations
        self.project = "default"
        self.conversation = self.repo.create_conversation(self.project, "Thread", actor="operator")["id"]
        self.key = self.project, self.conversation

    async def service(self, fixture, limits=None):
        service = ConversationRuns(self.store, fixture, limits or EngineLimits(max_tokens=100))
        await service.start()
        self.addAsyncCleanup(service.close)
        return service

    async def wait(self, service, run_id):
        job = service._jobs.get(run_id)
        if job is not None:
            await asyncio.wait_for(asyncio.shield(job.task), 3)
        return self.repo.run(*self.key, run_id)

    async def test_background_delivery_picks_up_a_retained_run_on_start(self):
        from unittest.mock import patch

        source = "a" * 64
        identity = {"source_sha256": source, "sha256": "b" * 64, "revision": "c" * 32}
        pending = {**identity, "status": "waiting_for_delivery", "download_url": None, "preview_url": None}
        result = {"answer": "Project verified.", "delivery": pending,
                  "engineering": {"source_sha256": source, "archive_sha256": identity["sha256"],
                                  "revision": identity["revision"], "coverage": {"live_preview": False}},
                  "verification": {"status": "passed", "criteria": []}}
        run = self.repo.create_run(*self.key, "Build project", "workflow", 100, actor="operator",
                                   engineering=True)["id"]
        self.repo.start(run)
        self.repo.finish(run, "completed", result=ConversationRuns._engineering_completion(result, {"intent": "build"}))
        delivered = asyncio.Event()
        calls = []

        class Broker:
            async def call(_, project, operation, scope):
                calls.append((project, operation, scope))
                delivered.set()
                return {**identity, "download_url": "http://127.0.0.1:4200/d/archive/project.zip"}

        worker = ConversationRuns(self.store, _Fixture(_no_wait), EngineLimits(max_tokens=100), execution_broker=Broker())
        with patch("backend.pending_delivery.POLL_SECONDS", 0.001):
            await worker.start()
            try:
                await asyncio.wait_for(delivered.wait(), 3)
                state = self.repo.run(*self.key, run)["result"]
                self.assertEqual(state["completion"]["status"], "verified")
                self.assertEqual(calls, [(self.project, "engineering.reopen", {
                    "conversation": self.conversation, "revision": identity["revision"],
                })])
                self.assertEqual(await worker.queue_status(), {"ready": True, "queued": 0, "running": 0})
            finally:
                await worker.close()

    async def test_auto_calculates_literal_expressions_without_a_model(self):
        fixture = _Fixture(_no_wait)
        scheduler = await self.service(fixture)
        for goal, expected in (("What is 17 × 23?", "391"), ("חשב 17 ÷ 4?", "17/4"),
                               ("Calculate 1 - 1", "0"), ("37 * 14", "518")):
            with self.subTest(goal=goal):
                run = await scheduler.submit(*self.key, goal, actor="operator")
                completed = await self.wait(scheduler, run["id"])
                self.assertEqual(completed["status"], "completed")
                self.assertEqual(completed["result"]["answer"], expected)
                self.assertEqual(completed["result"]["verification"]["status"], "passed")
                self.assertFalse(completed["result"]["simulated"])
                self.assertEqual(completed["usage"]["calls"], 0)
                self.assertEqual(completed["usage"]["total_tokens"], 0)
                events = self.repo.events(*self.key, run["id"])
                self.assertIn({"text": expected}, [row["detail"] for row in events if row["kind"] == "answer_delta"])
        self.assertEqual(fixture.prepared, 0)
        self.assertEqual(fixture.executed, [])

    async def test_exact_calculation_does_not_override_manual_modes_or_partial_expressions(self):
        fixture = _Fixture(_no_wait)
        scheduler = await self.service(fixture)
        for goal, mode in (("Calculate 6 * 7", "direct"), ("Calculate 1 / 0 and explain the history of division", "auto"),
                           ("Calculate 6 * 7 and use it in a sentence", "auto")):
            run = await scheduler.submit(*self.key, goal, mode=mode, actor="operator")
            completed = await self.wait(scheduler, run["id"])
            self.assertEqual(completed["usage"]["calls"], 1)
        self.assertEqual(fixture.prepared, 3)

    async def test_invalid_arithmetic_never_guesses_an_answer_or_claims_success(self):
        fixture = _Fixture(_no_wait)
        scheduler = await self.service(fixture)
        for goal, message in (("Calculate 1 / 0", "Division by zero"), ("כמה זה 4 חלקי (7 פחות 7)?", "באפס"),
                              ("0^0", "undefined"), ("3^0.5", "integer"), ("9^9^9", "limits")):
            run = await scheduler.submit(*self.key, goal, actor="operator")
            completed = await self.wait(scheduler, run["id"])
            self.assertEqual(completed["status"], "completed")
            self.assertEqual(completed["usage"]["calls"], 0)
            self.assertIn(message, completed["result"]["answer"])
            self.assertEqual(completed["result"]["verification"]["status"], "needs_review")
        self.assertEqual(fixture.prepared, 0)

    async def test_misleading_completion_claim_fails_the_run_and_resets_the_preview(self):
        class ClaimFixture(_Fixture):
            def __init__(self, answer):
                super().__init__(_no_wait)
                self.answer = answer

            async def execute_step(self, step, *, goal, context, prior, budget, on_delta=None, **kwargs):
                self.executed.append((step.id, goal, context, prior))
                estimate = Usage(9, 6, budget.cost)
                budget.reserve(estimate)
                try:
                    if on_delta is not None:
                        await on_delta(self.answer)
                    return {"answer": self.answer, "verification": {"status": "passed"}, "simulated": False}
                finally:
                    budget.settle(estimate, Usage(6, 4, budget.cost))

        for answer in ("I updated the file app.py and the tests passed.",
                       "עדכנתי את הקובץ app.py והבדיקות עברו."):
            with self.subTest(answer=answer):
                scheduler = await self.service(ClaimFixture(answer))
                run = await scheduler.submit(*self.key, "Update app.py", mode="direct", actor="operator")
                failed = await self.wait(scheduler, run["id"])
                self.assertEqual(failed["status"], "failed")
                self.assertEqual(failed["error"]["code"], "verification_failed")
                self.assertNotIn("partial_answer", failed)
                kinds = [row["kind"] for row in self.repo.events(*self.key, run["id"])]
                self.assertIn("answer_delta", kinds)
                self.assertIn("answer_reset", kinds)

    async def test_fixed_plan_respects_current_hardware_parallelism(self):
        first = Step("step-1", "research", "Find evidence", (), (), "specialist")
        second = Step("step-2", "quality_assurance", "Check the data", (), (), "specialist")
        final = Step("synthesis", "manager", "Combine findings", (first.id, second.id), (), "synthesis")
        plan = GoalPlan("multi_agent", "Two independent tasks", (first, second, final), ())
        checkpoints = {}
        active = set()
        observed = []

        async def execute(step, _):
            self.assertTrue(set(step.dependencies) <= checkpoints.keys())
            active.add(step.id)
            await asyncio.sleep(0)
            observed.append(len(active))
            active.remove(step.id)
            checkpoints[step.id] = {}

        from types import SimpleNamespace

        await ConversationRuns._execute_fixed(plan, checkpoints, execute, resources=SimpleNamespace(parallelism=1))
        self.assertEqual(list(checkpoints), [first.id, second.id, final.id])
        self.assertEqual(observed, [1, 1, 1])

    async def test_interrupt_resume_reuses_checkpoints_and_keeps_cumulative_budget(self):
        reached = asyncio.Event()
        stalled = asyncio.Event()

        async def interrupt_at_review(step):
            if step.id == "step-2":
                reached.set()
                await stalled.wait()

        initial = _Fixture(interrupt_at_review, workflow=True)
        scheduler = await self.service(initial)
        started = await scheduler.submit(*self.key, "Compute the exact amount", mode="workflow", actor="operator")
        run_id = started["id"]
        await asyncio.wait_for(reached.wait(), 3)
        await scheduler.close()
        stopped = self.repo.run(*self.key, run_id)
        self.assertEqual(stopped["status"], "interrupted")
        self.assertEqual(stopped["steps"]["step-1"]["checkpoint"], {"finding": "1,024"})
        self.assertIsNone(stopped["steps"]["step-2"]["checkpoint"])
        self.assertEqual(stopped["usage"]["total_tokens"], 25)

        recovery = _Fixture(_no_wait, workflow=True)
        resumed = await self.service(recovery)
        resumed_id = (await resumed.resume(*self.key, run_id, actor="operator"))["id"]
        self.assertEqual(resumed_id, run_id)
        finished = await self.wait(resumed, run_id)
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(recovery.prepared, 0)
        self.assertEqual([step[0] for step in recovery.executed], ["step-2", "synthesis"])
        self.assertEqual(recovery.executed[0][3], {"step-1": {"finding": "1,024"}})
        self.assertEqual(finished["usage"]["total_tokens"], 45)
        self.assertEqual(finished["usage"]["calls"], 4)
        messages = self.repo.conversation(*self.key)["messages"]
        self.assertEqual([item["role"] for item in messages], ["user", "assistant"])
        self.assertEqual(messages[-1]["content"], "Exact amount: 1,024")
        events = self.repo.events(*self.key, run_id)
        self.assertEqual([entry["kind"] for entry in events].count("run.planned"), 1)
        self.assertEqual(self.repo.events(*self.key, run_id, after=events[-2]["id"]), [events[-1]])

    async def test_engineering_lifetime_deadline_cannot_be_resumed(self):
        from unittest.mock import patch

        cursor = {"version": 2, "checked": ["a" * 64, "b" * 64], "failure": "private check sentinel",
                  "repair_attempts": 3, "strategy_switches": 1}

        async def wait_past_deadline(record, budget, **kwargs):
            self.repo.set_plan(record["id"], EngineeringPlan().as_data())
            self.repo.save_engineering_progress(record["id"], "engineering", cursor, budget.snapshot())
            await asyncio.Event().wait()

        fixture = _Fixture(_no_wait)
        worker = ConversationRuns(self.store, fixture, EngineLimits(timeout_seconds=0.02), engineering=fixture)
        await worker.start()
        self.addAsyncCleanup(worker.close)
        with patch.object(worker, "_execute", new=wait_past_deadline):
            run = await worker.submit(*self.key, "Build an example", mode="engineering", actor="operator")
            failed = await self.wait(worker, run["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error"]["code"], "deadline")
        self.assertFalse(failed["error"]["retryable"])
        self.assertEqual(failed["error"]["recovery"], {"checked_candidates": 2, "repair_attempts": 3, "strategy_switches": 1})
        self.assertNotIn("private check sentinel", str(failed["error"]))
        self.assertEqual(failed["steps"]["engineering"]["checkpoint"], cursor)
        self.assertFalse(failed["resumable"])
        self.assertFalse(self.repo.conversation(*self.key)["runs"][-1]["resumable"])
        with self.assertRaises(ConversationConflict):
            await worker.resume(*self.key, run["id"], actor="operator")
        self.assertEqual(self.repo.run(*self.key, run["id"])["dispatches"], 1)

    async def test_engineering_short_continuation_deadline_keeps_resume_available(self):
        from unittest.mock import patch

        async def stop_early(record, budget, **kwargs):
            raise TimeoutError

        async def wait_past_deadline(record, budget, **kwargs):
            await asyncio.Event().wait()

        fixture = _Fixture(_no_wait)
        worker = ConversationRuns(self.store, fixture, EngineLimits(timeout_seconds=3), engineering=fixture)
        await worker.start()
        self.addAsyncCleanup(worker.close)
        with patch.object(worker, "_execute", new=stop_early):
            run = await worker.submit(*self.key, "Build an example", mode="engineering", actor="operator")
            self.assertTrue((await self.wait(worker, run["id"]))["resumable"])
        with patch.object(worker, "_execute", new=wait_past_deadline):
            await worker.resume(*self.key, run["id"], actor="operator", timeout_seconds=0.02)
            failed = await self.wait(worker, run["id"])
        self.assertEqual((failed["status"], failed["error"]["code"], failed["dispatches"]), ("failed", "deadline", 2))
        self.assertTrue(failed["resumable"])

    async def test_stop_wins_when_provider_translates_cancellation_to_io_error(self):
        entered = asyncio.Event()

        async def provider(step):
            entered.set()
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                raise ConnectionError("closed by cancellation") from None

        running = await self.service(_Fixture(provider, workflow=True))
        record = await running.submit(*self.key, "Review the labels", mode="workflow", actor="operator")
        await asyncio.wait_for(entered.wait(), 3)
        stopped = await running.cancel(*self.key, record["id"], actor="operator")
        self.assertEqual(stopped["status"], "cancelled")
        self.assertIsNone(stopped["error"])

    async def test_cancel_active_then_double_resume_in_new_scheduler(self):
        entered = asyncio.Event()
        wait_forever = asyncio.Event()

        async def block_review(step):
            if step.id == "step-2":
                entered.set()
                await wait_forever.wait()

        first_fixture = _Fixture(block_review, workflow=True)
        running = await self.service(first_fixture)
        submitted = await running.submit(*self.key, "Return the exact number of stock labels",
                                         mode="workflow", actor="operator")
        run_id = submitted["id"]
        await asyncio.wait_for(entered.wait(), 3)
        await running.cancel(*self.key, run_id, actor="operator")
        cancelled = self.repo.run(*self.key, run_id)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(cancelled["steps"]["step-1"]["checkpoint"], {"finding": "1,024"})
        self.assertEqual(cancelled["usage"]["total_tokens"], 25)
        await running.close()

        review_reached, allow_finish = asyncio.Event(), asyncio.Event()

        async def review_once(step):
            if step.id == "step-2":
                review_reached.set()
                await allow_finish.wait()
        recovered_fixture = _Fixture(review_once, workflow=True)
        resumed = await self.service(recovered_fixture)
        attempts = await asyncio.gather(
            resumed.resume(*self.key, run_id, actor="operator"),
            resumed.resume(*self.key, run_id, actor="operator"),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(x, ConversationConflict) for x in attempts), 1, attempts)
        self.assertEqual([x["id"] for x in attempts if isinstance(x, dict)], [run_id])
        await asyncio.wait_for(review_reached.wait(), 3)
        allow_finish.set()
        verified = await self.wait(resumed, run_id)
        self.assertEqual(verified["status"], "completed")
        self.assertEqual(verified["usage"]["total_tokens"], 45)
        self.assertEqual(verified["usage"]["calls"], 4)
        self.assertEqual([x[0] for x in recovered_fixture.executed], ["step-2", "synthesis"])
        self.assertEqual([item["role"] for item in self.repo.conversation(*self.key)["messages"]],
                         ["user", "assistant"])

    async def test_hard_exit_charges_lost_provider_reservation(self):
        run = self.repo.create_run(*self.key, "Finish", "direct", 25, actor="operator")
        child = """
import os, sys
from backend.conversation_runs import DurableBudget
from memory.store import Store
from models.budget import Usage
from orchestration import EngineLimits
from decimal import Decimal
repo = Store(sys.argv[1]).conversations
record = repo.run("default", sys.argv[2], sys.argv[3])
repo.start(record["id"])
budget = DurableBudget(record, EngineLimits(), lambda usage: repo.set_usage(record["id"], usage))
budget.reserve(Usage(12, 8, Decimal(0)))
os._exit(0)
"""
        output = await asyncio.to_thread(subprocess.run, [sys.executable, "-c", child, str(self.db_path),
                                                          self.conversation, run["id"]],
                                         check=True, capture_output=True, timeout=8)
        self.assertEqual(output.returncode, 0)
        recovered = await self.service(_Fixture(_no_wait))
        stopped = self.repo.run(*self.key, run["id"])
        self.assertEqual(stopped["status"], "interrupted")
        self.assertEqual(stopped["usage"]["uncertain_calls"], 1)
        self.assertEqual(stopped["usage"]["total_tokens"], 20)
        self.assertEqual(stopped["usage"]["reserved_tokens"], 0)
        await recovered.resume(*self.key, run["id"], actor="operator")
        outcome = await self.wait(recovered, run["id"])
        self.assertEqual(outcome["status"], "failed")
        self.assertEqual(outcome["error"]["code"], "budget_exhausted")
        self.assertFalse(outcome["resumable"])
        self.assertEqual(outcome["usage"]["total_tokens"], 20)

    async def test_initial_chat_deadline_includes_intent_routing_time(self):
        fixture = _Fixture(_no_wait)
        service = await self.service(fixture, EngineLimits(timeout_seconds=1))
        run = await service.submit(*self.key, "A routed request", actor="operator", mode="auto",
                                   routing_usage={"elapsed_ms": 1_000, "calls": 1})
        outcome = await self.wait(service, run["id"])
        self.assertEqual(outcome["status"], "failed")
        self.assertEqual(outcome["error"]["code"], "budget_exhausted")
        self.assertEqual(outcome["error"]["reason"], "task_time")
        self.assertEqual(outcome["usage"]["elapsed_ms"], 1_000)
        self.assertEqual(fixture.executed, [])

    def test_budget_reports_only_the_limit_that_blocked_admission(self):
        from backend.conversation_runs import _failure
        from models import BudgetExceeded, RunBudget

        for expected in ("task_calls", "task_tokens", "task_cost"):
            budget = RunBudget(max_tokens=100)
            if expected == "task_calls":
                budget.limit_calls(1)
                budget.calls = 1
            estimate = Usage(5, 96 if expected == "task_tokens" else 12,
                             budget.cost + int(expected == "task_cost"))
            with self.assertRaises(BudgetExceeded) as blocked:
                budget.reserve(estimate)
            error = _failure(blocked.exception)
            self.assertEqual((error["code"], error.get("reason")), ("budget_exhausted", expected))
            self.assertEqual(budget.remaining_tokens, 100)
        for reason in ("context_fit", "private prompt", None):
            error = _failure(ExceptionGroup("private prompt", [BudgetExceeded("private prompt", reason=reason)]))
            self.assertEqual(error.get("reason"), "context_fit" if reason == "context_fit" else None)
            self.assertNotIn("private prompt", str(error))
            self.assertFalse(error["retryable"])

    async def test_retries_are_bounded_and_failed_turn_can_have_a_followup(self):
        async def failing(step):
            raise ProviderUnavailable("provider diagnostics are private")

        service = await self.service(_Fixture(failing))
        run = await service.submit(*self.key, "Needs a route", actor="operator")
        initial = await self.wait(service, run["id"])
        self.assertEqual(initial["error"]["code"], "model_unavailable")
        self.assertNotIn("diagnostics", initial["error"]["message"])
        self.assertEqual(initial["steps"]["answer"]["attempts"], 2)
        self.assertTrue(initial["resumable"])
        await service.resume(*self.key, run["id"], actor="operator")
        terminal = await self.wait(service, run["id"])
        self.assertEqual(terminal["error"]["code"], "attempt_limit")
        self.assertEqual(terminal["steps"]["answer"]["attempts"], 4)
        self.assertFalse(terminal["resumable"])
        self.assertEqual(terminal["usage"]["uncertain_calls"], 4)
        with self.assertRaises(ConversationConflict):
            await service.resume(*self.key, run["id"], actor="operator")
        fixed = _Fixture(_no_wait)
        service.orchestrator = fixed
        failed_message = self.repo.conversation(*self.key)["messages"][0]
        self.assertEqual(failed_message["content"], "Needs a route")
        following = await service.submit(*self.key, "Follow up", actor="operator")
        await self.wait(service, following["id"])
        self.assertEqual(fixed.executed[0][2], [])
        page = self.repo.conversation(*self.key, limit=2)
        self.assertEqual([item["content"] for item in page["messages"]], ["Follow up", "Exact amount: 1,024"])
        self.assertGreater(page["messages"][0]["id"], failed_message["id"])
        self.assertIsNone(page["next_cursor"])
        self.assertEqual([item["id"] for item in page["runs"]], [following["id"]])
        self.assertEqual(self.repo.run(*self.key, run["id"])["usage"], terminal["usage"])

    async def test_queued_cancellation_releases_capacity_and_blocks_old_resume(self):
        held = asyncio.Event()
        release = asyncio.Event()

        async def block(step):
            held.set()
            await release.wait()

        service = await self.service(_Fixture(block), EngineLimits(max_active=1, max_queued=1, max_tokens=100))
        first = await service.submit(*self.key, "Running now", actor="operator")
        await asyncio.wait_for(held.wait(), 3)
        with self.assertRaises(ConversationConflict):
            await service.submit(*self.key, "Concurrent turn", actor="operator")
        other = self.repo.create_conversation("default", "Other", actor="operator")["id"]
        second = await service.submit("default", other, "Waiting", actor="operator")
        with self.assertRaises(EngineBusy):
            await service.submit("default", other, "Queue is full", actor="operator")
        self.assertEqual(await service.queue_status(), {"ready": True, "running": 1, "queued": 1})
        cancelled = await service.cancel("default", other, second["id"], actor="operator")
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertTrue(cancelled["resumable"])
        third = await service.submit("default", other, "Next turn", actor="operator")
        self.assertFalse(self.repo.run("default", other, second["id"])["resumable"])
        release.set()
        await self.wait(service, first["id"])
        other_job = service._jobs.get(third["id"])
        if other_job:
            await asyncio.wait_for(asyncio.shield(other_job.task), 3)
        self.assertEqual(self.repo.status("default", other, third["id"]), "completed")

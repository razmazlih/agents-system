"""Synthetic durable runs and broker receipts. No model inference or live adoption."""

import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from backend.engineering import Action, invoke, prepare_approval
from backend.pending_delivery import reopen_delivery
from execution.protocol import ExecutionError
from memory.service import MemoryService
from memory.store import Store


BASE, CANDIDATE = "a" * 64, "b" * 64
PROOF = {"base_revision": BASE, "candidate_revision": CANDIDATE}
ARTIFACT = {"revision": "c" * 32, "sha256": "d" * 64, "source_sha256": CANDIDATE}


class EngineeringLearningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.memory = MemoryService(self.store, {}, None)
        self.chats = self.store.conversations
        self.chat = self.chats.create_conversation("default", "Synthetic", actor="operator")["id"]
        self.broker = SimpleNamespace(call=AsyncMock())
        state = SimpleNamespace(store=self.store, memory=self.memory, execution_broker=self.broker)
        self.request = SimpleNamespace(app=SimpleNamespace(state=state), state=SimpleNamespace(role="admin"))

    def finish(self, strategy, *, result=None, error=None, simulated=False, recovery_events=()):
        options = ({"engineering": True} if strategy == "engineering" else
                   {"plan": dict(strategy=strategy, version=1, mode="workflow", nodes=[])})
        run = self.chats.create_run("default", self.chat, "PRIVATE_PROMPT", "workflow", 4000,
                                    actor="operator", **options)
        identifier = run["id"]
        self.chats.start(identifier)
        self.chats.event(identifier, "model.call", {
            "provider": "local", "simulated": simulated, "action": "implementation", "model": "PRIVATE_MODEL"})
        self.chats.event(identifier, "engineering.adapting", {"reason": "plan_rejected", "text": "PRIVATE_TEXT"})
        self.chats.event(identifier, "execution.action", {"status": "observed", "action": "read"})
        self.chats.event(identifier, "execution.action", {"status": "observed", "action": "PRIVATE_ACTION"})
        for kind, detail in recovery_events:
            self.chats.event(identifier, kind, detail)
        self.chats.finish(identifier, "failed" if error else "completed", result=result, error=error,
                          usage={"elapsed_ms": 2345, "calls": 1})
        self.memory.record_outcome(run, result=result, error=error)
        return run

    def entries(self, category=None):
        rows, _ = self.memory.knowledge.list("default", category=category)
        self.assertNotIn("PRIVATE_", str(rows))
        self.assertTrue(all(row["trust"] == "observed" and not row["model_context"] for row in rows))
        return rows

    @staticmethod
    def engineering(pending=False):
        return {
            "answer": "PRIVATE_ANSWER", "simulated": False,
            "delivery": dict(ARTIFACT, **({"status": "waiting_for_delivery"} if pending else
                                          {"download_url": "PRIVATE_URL"})),
            "completion": {"status": "waiting_for_delivery" if pending else "verified"},
            "verification": {"status": "passed", "criteria": []},
            "engineering": {"source_sha256": CANDIDATE, "coverage": {}, "browser": {
                "passed": True, "viewports": [{"width": 960}]},
                "commands": [{"exit_code": 0, "argv": ["PRIVATE_COMMAND"]}]},
        }

    def test_durable_causes_progress_and_timing_never_include_payloads(self):
        error = {"code": "local_context", "message": "PRIVATE_FAILURE", "retryable": True}
        self.finish("engineering", error=error, simulated=True)
        self.assertFalse(self.entries())
        run = self.finish("engineering", error=error)
        self.memory.record_outcome(run, error=error)
        lesson, = self.entries()
        self.assertEqual(lesson["category"], "lesson")
        for fact in ("context", "read", "incremental", "2345"):
            self.assertIn(fact, lesson["content"])
        self.assertFalse(self.memory.knowledge.candidates("default", "context", context=True))

    def test_exhausted_candidate_recovery_records_one_project_lesson(self):
        failure = {"code": "checks_failed", "reason": "repair_limit", "message": "PRIVATE_FAILURE", "retryable": False}
        recovery = {"status": "exhausted", "strategy": "rework_behavior", "checked_candidates": 2,
                    "repair_attempts": 4, "strategy_switches": 2, "failure_profile": "commands",
                    "evidence": "PRIVATE_STDERR"}
        events = [("engineering.recovery", recovery)]
        self.finish("engineering", error=failure, simulated=True, recovery_events=events)
        self.assertFalse(self.entries())
        run = self.finish("engineering", error=failure, recovery_events=events)
        self.memory.record_outcome(run, error=failure)
        lesson, = self.entries()
        self.assertEqual(lesson["category"], "lesson")
        for fact in ("build or test commands", "redesign of the failing behavior", "2 candidates checked", "4 repair attempts",
                     "2 strategy changes", "repair limit was reached"):
            self.assertIn(fact, lesson["content"])
        self.assertFalse(self.memory.knowledge.candidates("default", "repeated candidate", context=True))

    def test_candidate_recovery_is_learned_as_a_solution_only_after_verified_delivery(self):
        summary = {"status": "verified", "strategy": "inspect_and_repair", "checked_candidates": 2,
                   "repair_attempts": 2, "strategy_switches": 1, "failure_profile": "PRIVATE_PROFILE"}
        events = [("engineering.recovery", summary)]
        self.finish("engineering", result=self.engineering(pending=True), recovery_events=events)
        self.assertFalse(self.entries("solution"))
        self.finish("engineering", result=self.engineering(), recovery_events=events)
        solution, = self.entries("solution")
        self.assertIn("source inspection and targeted repair", solution["content"])
        self.assertIn("2 candidates checked", solution["content"])

    def test_blocked_recovery_keeps_only_allowlisted_progress(self):
        start = {"stage": "correct", "reason": "repeated_candidate", "strategy": "inspect_and_repair", "attempt": 3}
        malformed = {"status": "exhausted", "strategy": "rework_behavior", "checked_candidates": -1,
                     "repair_attempts": 200, "strategy_switches": 2, "extra": "PRIVATE_FEEDBACK"}
        events = [("run.stage", start), ("run.stage", dict(start, strategy="PRIVATE_STRATEGY")),
                  ("run.stage", dict(start, strategy="rework_behavior", attempt=True)),
                  ("engineering.recovery", malformed)]
        failure = {"code": "broker_unavailable", "message": "PRIVATE_FAILURE", "retryable": True}
        self.finish("engineering", error=failure, recovery_events=events)
        lesson, = self.entries("lesson")
        self.assertIn("source inspection and targeted repair", lesson["content"])
        self.assertIn("Recovery reached repair attempt 3", lesson["content"])
        self.assertNotIn("candidates checked", lesson["content"])
        self.assertFalse(self.entries("solution"))

    def test_changed_draft_with_same_failure_does_not_teach_a_duplicate_source_lesson(self):
        start = {"stage": "correct", "reason": "repeated_failure", "strategy": "inspect_and_repair", "attempt": 2}
        events = [("run.stage", start), ("run.stage", dict(start, reason="PRIVATE_EVIDENCE", attempt=3))]
        self.finish("engineering", error={"code": "broker_unavailable", "retryable": True}, recovery_events=events)
        lesson, = self.entries("lesson")
        self.assertIn("failed the same check", lesson["content"])
        self.assertIn("repair attempt 2", lesson["content"])
        self.assertNotIn("reproduced", lesson["content"])

    async def test_pending_is_not_delivery_and_reopening_requires_the_exact_archive(self):
        pending = self.engineering(pending=True)
        run = self.finish("engineering", result=pending)
        self.assertFalse(self.entries("solution"))
        self.broker.call.return_value = dict(ARTIFACT, sha256="f" * 64, download_url="PRIVATE_URL")
        args = self.broker, self.chats, "default", self.chat, run["id"], pending["delivery"]
        with self.assertRaises(ExecutionError):
            await reopen_delivery(*args, memory=self.memory)
        self.assertFalse(self.entries("solution"))
        self.broker.call.return_value = dict(ARTIFACT, download_url="PRIVATE_URL")
        await reopen_delivery(*args, memory=self.memory)
        solution, = self.entries("solution")
        self.assertEqual(solution["source"]["sha256"], CANDIDATE)
        self.assertIn("2345", solution["content"])

    async def test_optional_lesson_failure_cannot_change_a_confirmed_delivery(self):
        pending = self.engineering(pending=True)
        run = self.finish("engineering", result=pending)
        self.broker.call.return_value = dict(ARTIFACT, download_url="PRIVATE_URL")
        with patch.object(self.memory, "record_outcome", side_effect=sqlite3.Error("PRIVATE_DIAGNOSTIC")), \
                self.assertLogs("backend.pending_delivery", level="WARNING") as logs:
            receipt = await reopen_delivery(self.broker, self.chats, "default", self.chat, run["id"],
                                            pending["delivery"], memory=self.memory)
        self.assertEqual(receipt, self.broker.call.return_value)
        self.assertNotIn("PRIVATE_", str(logs.output))

    async def test_repository_and_application_wait_for_the_exact_administrator_approval(self):
        for name in ("application", "repository"):
            args = dict(PROOF)
            if name == "application":
                counts = dict(total=2, passed=2, failed=0, cases=[
                    {"name": "PRIVATE_POSITIVE", "passed": True}, {"name": "PRIVATE_NEGATIVE", "passed": True}])
                receipt = dict(args, tests=counts)
                adopted = {"revision": CANDIDATE, "status": "adopted"}
            else:
                args["candidate_id"] = "f" * 32
                counts = dict(run=3, failures=0, errors=0, skipped=0, expected_failures=0, unexpected_successes=0)
                receipt = dict(base=BASE, adoption=args)
                adopted = dict(args, status="adopted")
            result = {"answer": "PRIVATE_ANSWER", "simulated": False, name: receipt,
                      "completion": {"status": "review_required"},
                      "verification": {"method": "broker", "status": "passed", "tests": counts}}
            run = self.finish(name, result=result)
            operation = name + ".adopt"
            self.memory.record_adoption("default", operation, dict(args, base_revision="1" * 64), adopted)
            self.memory.record_adoption("foreign", operation, args, adopted)
            self.assertFalse(any(row["source"]["locator"] == run["id"] for row in self.entries("solution")))
            self.broker.call.side_effect = [{"truncated": False, "status": "verified"}, adopted]
            action = Action(operation=operation, arguments=args)
            approval = await prepare_approval(self.request, "default", action)
            action.approval = approval["approval"]
            self.assertEqual(await invoke(self.request, "default", action), adopted)
            self.memory.record_adoption("default", operation, args, adopted)
            solution, = [row for row in self.entries("solution") if row["source"]["locator"] == run["id"]]
            self.assertIn("adopted", solution["content"])
            self.assertNotIn(approval["approval"], str(self.entries()))

    def test_failed_checks_and_injected_receipts_do_not_promote_delivery(self):
        self.finish("engineering", result=self.engineering(), simulated=True)
        result = self.engineering()
        result["engineering"]["commands"][0]["exit_code"] = 1
        self.finish("engineering", result=result)
        missing_digest = self.engineering()
        del missing_digest["delivery"]["sha256"]
        self.finish("engineering", result=missing_digest)
        self.assertFalse(self.entries("solution"))

    async def test_broker_receipt_survives_optional_adoption_memory_error(self):
        adopted = {"revision": CANDIDATE, "status": "adopted"}
        self.broker.call.side_effect = [{"status": "verified"}, adopted]
        action = Action(operation="application.adopt", arguments=PROOF)
        action.approval = (await prepare_approval(self.request, "default", action))["approval"]
        with patch.object(self.memory, "record_adoption", side_effect=sqlite3.Error("PRIVATE_DIAGNOSTIC")), \
                self.assertLogs("backend.engineering", level="WARNING") as logs:
            self.assertEqual(await invoke(self.request, "default", action), adopted)
        self.assertNotIn("PRIVATE_", str(logs.output))
        with self.assertRaises(ExecutionError):
            await invoke(self.request, "default", action)
        self.assertEqual(self.broker.call.await_count, 2)
        self.assertFalse(self.entries("solution"))

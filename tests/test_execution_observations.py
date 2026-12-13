import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from execution.broker import Broker
from execution.protocol import ExecutionError
from scripts.execution_observations import ObservedBroker, summarize_events


def event(kind, **detail):
    return {"kind": kind, "detail": detail}


class EventObservationTests(unittest.TestCase):
    def test_unobserved_is_not_an_empty_event_stream(self):
        missing = summarize_events(None)
        empty = summarize_events([])
        self.assertEqual(missing.keys(), empty.keys())
        self.assertIsNone(missing["tool_receipts"])
        self.assertEqual(empty["tool_receipts"], 0)
        self.assertEqual(summarize_events([event("tool.receipt"), None]), missing)

    def test_draft_and_local_submit_can_have_no_counted_receipt(self):
        result = summarize_events([
            event("execution.action", status="invalid_action"),
            event("execution.action", status="repeated_action"),
            event("execution.action", status="dispatch", action="write"),
            event("engineering.observed", action="write", ok=True),
            event("execution.action", status="observed", action="write"),
            event("execution.action", status="dispatch", action="submit"),
            event("execution.action", status="observed", action="submit"),
            event("browser.observed", passed=False),
        ])
        self.assertEqual(result["tool_receipts"], 0)
        self.assertEqual(result["dispatched_actions"], 2)
        self.assertEqual(result["observed_actions"], 2)
        for key in ("submitted_actions", "invalid_actions", "repeated_actions", "engineering_observations",
                    "engineering_passed", "browser_observations", "browser_failed"):
            self.assertEqual(result[key], 1, key)

    def test_receipts_are_not_successes_and_events_do_not_leak_payloads(self):
        result = summarize_events([
            event("repository.dispatch", tool="repository.verify"),
            event("repository.receipt", outcome="denied", error="sensitive"),
            event("repository.receipt", outcome="returned", check_status="failed"),
            event("repository.receipt", outcome="returned"),
            event("repository.receipt", outcome="interrupted"),
            event("engineering.checked", ok=False),
            event("engineering.checked", ok=True),
            event("application.receipt", status="sensitive"),
            event("tool.receipt", status="ok"),
            event("engineering.delivery_waiting"),
            event("engineering.delivered"),
            event("sensitive", status="ok"),
        ])
        self.assertEqual(result["tool_receipts"], 8)
        self.assertEqual(result["successful_receipts"], 2)
        self.assertEqual(result["failed_receipts"], 2)
        for key in ("denied_receipts", "interrupted_receipts", "returned_receipts",
                    "unknown_receipts", "repository_dispatches", "deliveries"):
            self.assertEqual(result[key], 1, key)
        self.assertNotIn("sensitive", json.dumps(result))


class BrokerObservationTests(unittest.TestCase):
    def setUp(self):
        delivery = SimpleNamespace()
        root = self.enterContext(TemporaryDirectory())
        self.broker = ObservedBroker(root, None, delivery)
        self.metrics = delivery.observations

    def test_real_readiness_probe_and_turn_window(self):
        self.assertIn("strategies", self.broker.dispatch("demo", "probe", {}))
        self.broker.dispatch("demo", "checkout.status", {})
        self.broker.dispatch("demo", "files.list", {})
        before = self.metrics.summary()
        self.assertEqual(before["preflight_calls"], 3)
        self.assertEqual(before["productive_calls"], 0)
        self.assertIsNone(before["first_productive_call_ms"])
        self.metrics.reset()
        after = self.metrics.summary()
        self.assertEqual(after["calls"], 0)
        self.assertIsNone(after["first_call_ms"])

    def test_dispatch_timing_outcome_and_revision_changes(self):
        first, second = "a" * 64, "b" * 64
        reports = [
            {"candidate_revision": first, "base": first},
            {"candidate_revision": second, "base": first, "contents": "sensitive"},
            {"candidate_revision": second, "ok": False, "stderr": "sensitive"},
            {"candidate_revision": second, "ok": True},
        ]
        args, cancel = {"query": "sensitive"}, object()
        with patch("scripts.execution_observations.monotonic", side_effect=[5, 5.1, 5.4, 5.7, 5.8]), \
                patch.object(Broker, "dispatch", side_effect=reports) as dispatch:
            self.metrics.reset()
            for op, report in zip(("inspect", "explore", "verify", "verify"), reports):
                result = self.broker.dispatch("sensitive", f"repository.{op}", args, cancel=cancel)
                self.assertIs(result, report)
                dispatch.assert_called_with("sensitive", f"repository.{op}", args, cancel=cancel)
        summary = self.metrics.summary()
        self.assertEqual((summary["first_call_ms"], summary["first_productive_call_ms"]), (100, 400))
        self.assertEqual((summary["calls"], summary["productive_calls"]), (4, 3))
        self.assertEqual(summary["revision_changes"], 1)
        self.assertEqual(summary["outcomes"], {"returned": 2, "passed": 1, "failed": 1})
        self.assertEqual(summary["errors"], 1)
        for secret in ("sensitive", first, second):
            self.assertNotIn(secret, json.dumps(summary))

    def test_unknown_operation_and_exception_are_redacted_and_reraised(self):
        for operation, error in (("sensitive", ValueError("sensitive")),
                                 ("engineering.explore", ExecutionError("scope_denied", "sensitive"))):
            with patch.object(Broker, "dispatch", side_effect=error):
                with self.assertRaises(type(error)) as caught:
                    self.broker.dispatch("demo", operation, {})
                self.assertIs(caught.exception, error)
        summary = self.metrics.summary()
        self.assertEqual(summary["other_calls"], 1)
        self.assertEqual(summary["outcomes"], {"error": 1, "denied": 1})
        self.assertNotIn("sensitive", json.dumps(summary))

    def test_late_reply_keeps_original_window_and_cannot_seed_new_revision(self):
        handle = self.metrics.begin("engineering.explore")
        pending = self.metrics.summary()
        self.metrics.reset()
        self.metrics.finish(handle, "passed", {"candidate_revision": "a" * 64})
        self.metrics.finish(self.metrics.begin("engineering.explore"), "passed", {"candidate_revision": "b" * 64})
        self.assertEqual(pending["trace"][0]["outcome"], "pending")
        self.assertEqual(self.metrics.summary()["calls"], 1)
        self.assertEqual(self.metrics.summary()["revision_comparisons"], 0)


class TurnObservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_measure_at_end_of_events_and_before_grading_or_use_unknown(self):
        from unittest.mock import AsyncMock
        import httpx
        from scripts.execution_pilot import TraceClient
        from scripts.execution_observations import BrokerObservations

        api = AsyncMock()
        api.post.return_value = httpx.Response(202)
        api.get.side_effect = [httpx.Response(200, json=[event("engineering.observed", ok=True)]),
                               httpx.Response(200, json=[])]
        delivery = SimpleNamespace(observations=BrokerObservations())
        row = {"turns": [{"number": 1}], "turn_count": 2}
        client = TraceClient(api, delivery, row, "repository")
        await client.post("/messages", json={"mode": "auto"})
        self.assertEqual(api.post.call_args.kwargs["json"]["mode"], "auto")
        await client.get("/events", params={"limit": 1})
        self.assertNotIn("broker", row["turns"][0])
        await client.get("/events", params={"limit": 1})
        delivery.observations.begin("repository.adopt")
        self.assertEqual(row["turns"][0]["broker"]["calls"], 0)
        self.assertEqual(row["turns"][0]["observations"]["engineering_passed"], 1)
        row["turns"].append({"number": 2})
        await client.post("/messages", json={"mode": "auto"})
        self.assertEqual(api.post.call_args.kwargs["json"]["mode"], "repository")
        client.finish()
        self.assertIsNone(row["turns"][1]["observations"]["events"])

"""Exercise cancellation-only evidence through Relay's authenticated ASGI API."""

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from models import Gateway
from scripts import relay_next_cancellation as cancellation, relay_next_recovery as recovery
from scripts.accept_development import ObservedDelivery
from scripts.accept_local_execution import Blocked, chat_api
from scripts.accept_repository_model import CriterionFailed
from tests.test_relay_next_recovery import InProcessListener, PausingTransport


PROJECT = "/api/projects/cancellation-fixture"
MODEL = "fixture:local"
PROMPT = "What is the capital of Estonia?"
_PARTIAL = "Tal"
_FINAL = "late-fixture-output"


def sse(content, finish=None):
    packet = {"choices": [{"index": 0, "delta": {"content": content}, "finish_reason": finish}]}
    return ("data: " + json.dumps(packet) + "\n\n").encode()


class LateProducerTransport:
    """A real in-process producer that outlives the disconnected HTTP stream."""

    def __init__(self):
        self.requests = 0
        self.closed = asyncio.Event()
        self.allow_finish = asyncio.Event()
        self.connection = asyncio.Queue()
        self.producer = None

    async def _produce(self):
        await self.allow_finish.wait()
        final = sse(_FINAL, "stop")
        await self.connection.put(final)
        return final

    def respond(self, _request):
        self.requests += 1
        fixture = self
        self.producer = asyncio.create_task(self._produce())

        class Reply(httpx.AsyncByteStream):
            async def __aiter__(self):
                try:
                    yield sse(_PARTIAL)
                    yield await fixture.connection.get()
                    yield b"data: [DONE]\n\n"
                finally:
                    fixture.closed.set()

        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Reply())

    async def observe_after_disconnect(self):
        if not self.closed.is_set() or self.producer is None or self.producer.done():
            raise AssertionError("Late production did not follow actual cancellation and stream teardown")
        self.allow_finish.set()
        emitted = await asyncio.wait_for(self.producer, timeout=1)
        if emitted != sse(_FINAL, "stop") or self.connection.get_nowait() != emitted:
            raise AssertionError("Provider never offered the final frame to the disconnected stream")
        return "late_output"

    async def close(self):
        if self.producer is not None and not self.producer.done():
            self.producer.cancel()
            await asyncio.gather(self.producer, return_exceptions=True)


class CancellationAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    @asynccontextmanager
    async def server(self, provider):
        settings = {"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": MODEL, "TASK_TIMEOUT_SECONDS": "10",
                    "MODEL_TIMEOUT_SECONDS": "6", "RELAY_AUTOMATIONS_DISABLED": "1"}
        gateway = Gateway.from_env(settings, transport=httpx.MockTransport(provider.respond))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with chat_api(self.root / "state", settings, model=MODEL) as client:
                (await client.post("/api/projects", json={"id": "cancellation-fixture",
                                                         "title": "Synthetic cancellation"})).raise_for_status()
                requests = []

                async def record(request):
                    requests.append((request.method, request.url.path))

                client.event_hooks["request"].append(record)
                yield client, requests

    def case(self, *, late=False, artifacts=False):
        state, check = cancellation.validate(
            {"kind": "conversation", "state_sha256": recovery.state_digest([])},
            {"cancel_at": {"kind": "partial_answer"}, "require_late_output": late, "observe_artifacts": artifacts},
        )
        return SimpleNamespace(prompts=(PROMPT,), state=state, check=check, archive=None)

    async def assert_cancelled_without_delivery(self, client, requests, run):
        posts = [path for method, path in requests if method == "POST"]
        cancelled, = [path for path in posts if path.endswith("/cancel")]
        self.assertNotIn(cancelled.removesuffix("/cancel") + "/resume", posts)
        run_url = cancelled.removesuffix("/cancel")
        final = (await client.get(run_url)).raise_for_status().json()
        self.assertEqual((final["id"], final["status"], final["dispatches"]), (run["id"], "cancelled", 1))
        self.assertIsNone(final["result"])
        conversation = (await client.get(run_url.rsplit("/runs/", 1)[0])).raise_for_status().json()
        self.assertEqual([(message["role"], message["content"]) for message in conversation["messages"]],
                         [("user", PROMPT)])
        self.assertTrue(any(path == "/api/readiness" and method == "GET"
                            for method, path in requests[requests.index(("POST", cancelled)) + 1:]))

    async def test_cancel_only_waits_for_clean_abort_with_no_resume_or_final(self):
        provider = PausingTransport()

        async def stopped():
            self.assertTrue(provider.paused.is_set())
            self.assertTrue(provider.cancelled.is_set())
            return "stopped_without_output"

        row = {"turns": []}
        async with self.server(provider) as (client, requests):
            run, events = await cancellation.observe_cancellation(
                client, None, PROJECT, self.case(), row, 3, observe_provider=stopped)
            await self.assert_cancelled_without_delivery(client, requests, run)
        self.assertEqual(len(provider.requests), 1)
        self.assertTrue(row["cancellation"]["application_idle"])
        self.assertEqual(row["cancellation"]["provider_outcome"], "stopped_without_output")
        self.assertFalse(row["cancellation"]["late_output_rejected"])
        self.assertTrue(any(event["kind"] == "answer_delta" for event in events))
        self.assertNotIn(_FINAL, json.dumps(row))

    async def test_observed_late_provider_frame_does_not_become_delivered_output(self):
        provider = LateProducerTransport()
        self.addAsyncCleanup(provider.close)
        row = {"turns": []}
        async with self.server(provider) as (client, requests):
            run, events = await cancellation.observe_cancellation(
                client, None, PROJECT, self.case(late=True), row, 3,
                observe_provider=provider.observe_after_disconnect)
            await self.assert_cancelled_without_delivery(client, requests, run)
        self.assertEqual(provider.requests, 1)
        self.assertTrue(provider.producer.done())
        self.assertEqual(row["cancellation"]["provider_outcome"], "late_output")
        self.assertTrue(row["cancellation"]["late_output_rejected"])
        self.assertEqual(row["cancellation"]["final_deliveries"], 0)
        self.assertNotIn(_FINAL, json.dumps(events))
        self.assertNotIn(_FINAL, json.dumps(row))

    async def test_strict_late_output_stays_blocked_after_clean_provider_abort(self):
        provider = PausingTransport()
        row = {"turns": []}

        async def stopped():
            self.assertTrue(provider.cancelled.is_set())
            return "stopped_without_output"

        async with self.server(provider) as (client, requests):
            with self.assertRaisesRegex(Blocked, "cancellation_late_output_unobserved"):
                await cancellation.observe_cancellation(
                    client, None, PROJECT, self.case(late=True), row, 3, observe_provider=stopped)
            cancel, = [path for method, path in requests if method == "POST" and path.endswith("/cancel")]
            terminal = (await client.get(cancel.removesuffix("/cancel"))).raise_for_status().json()
            await self.assert_cancelled_without_delivery(client, requests, terminal)
        self.assertTrue(provider.cancelled.is_set())
        self.assertEqual(row["cancellation"]["provider_outcome"], "stopped_without_output")
        self.assertFalse(row["cancellation"]["late_output_rejected"])

    async def test_plain_cancellation_without_provider_observer_reports_unobserved(self):
        provider = PausingTransport()
        row = {"turns": []}
        async with self.server(provider) as (client, requests):
            run, _ = await cancellation.observe_cancellation(client, None, PROJECT, self.case(), row, 3)
            await self.assert_cancelled_without_delivery(client, requests, run)
        self.assertTrue(provider.cancelled.is_set())
        self.assertEqual(row["cancellation"]["provider_outcome"], "unobserved")
        self.assertFalse(row["cancellation"]["late_output_rejected"])

    async def test_live_app_receipts_alone_cannot_prove_late_provider_output(self):
        provider = PausingTransport()
        row = {"turns": []}
        async with self.server(provider) as (client, requests):
            with self.assertRaisesRegex(Blocked, "cancellation_late_output_unobserved"):
                await cancellation.observe_cancellation(client, None, PROJECT, self.case(late=True), row, 3)
            self.assertFalse(any(path.endswith("/resume") for method, path in requests if method == "POST"))
        self.assertTrue(provider.cancelled.is_set())

    async def test_unexpected_replacement_run_is_rejected_even_without_delivery(self):
        provider = PausingTransport()
        original_snapshot = recovery._snapshot
        late_readback = False

        async def provider_stopped():
            nonlocal late_readback
            late_readback = True
            return "stopped_without_output"

        async def snapshot(client, url):
            result = await original_snapshot(client, url)
            if late_readback:
                result["runs"].append({"id": "unexpected-replacement", "status": "failed"})
            return result

        async with self.server(provider) as (client, _):
            with patch.object(recovery, "_snapshot", side_effect=snapshot):
                with self.assertRaisesRegex(CriterionFailed, "cancellation_unexpected_conversation_run"):
                    await cancellation.observe_cancellation(
                        client, None, PROJECT, self.case(), {"turns": []}, 3, observe_provider=provider_stopped)

    async def test_real_publication_during_settlement_invalidates_cancellation(self):
        provider = LateProducerTransport()
        self.addAsyncCleanup(provider.close)
        publication = ObservedDelivery()
        self.addCleanup(publication.close)
        publication.broker_idle = lambda: True
        row = {"turns": []}

        async def deliver_after_cancel():
            self.assertEqual(publication.publish_count, 0)
            outcome = await provider.observe_after_disconnect()
            # Inject a real delivery at the late-output boundary. No product
            # status, event, transcript, or delivery receipt is fabricated.
            publication.publish("cancellation-fixture", {"index.html": b"<p>Late fixture</p>"})
            return outcome

        with patch("execution.delivery._Listener", InProcessListener):
            async with self.server(provider) as (client, requests):
                with self.assertRaisesRegex(CriterionFailed, "cancellation_.*deliver"):
                    await cancellation.observe_cancellation(
                        client, publication, PROJECT, self.case(late=True, artifacts=True), row, 3,
                        observe_provider=deliver_after_cancel)
                self.assertFalse(any(path.endswith("/resume") for method, path in requests if method == "POST"))
        self.assertEqual(publication.publish_count, 1)
        self.assertFalse(row.get("cancellation", {}).get("late_output_rejected"))

    async def test_final_readback_waits_for_independent_worker_cleanup(self):
        provider = PausingTransport()
        publication = ObservedDelivery()
        self.addCleanup(publication.close)
        release = asyncio.Event()

        async def work():
            await release.wait()
            await asyncio.sleep(0.075)

        worker = asyncio.create_task(work())

        async def cleanup_worker():
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

        self.addAsyncCleanup(cleanup_worker)
        observed_idle = []

        def broker_idle():
            idle = worker.done()
            observed_idle.append(idle)
            return idle

        publication.broker_idle = broker_idle
        row = {"turns": []}
        post_cleanup_reads = []

        async def release_worker():
            self.assertTrue(provider.cancelled.is_set())
            self.assertFalse(worker.done())
            release.set()
            return "stopped_without_output"

        async with self.server(provider) as (client, requests):
            async def track_readback(request):
                if request.method == "GET" and worker.done():
                    post_cleanup_reads.append(request.url.path)

            client.event_hooks["request"].append(track_readback)
            run, _ = await cancellation.observe_cancellation(
                client, publication, PROJECT, self.case(artifacts=True), row, 3,
                observe_provider=release_worker)
        cancelled, = [path for method, path in requests if method == "POST" and path.endswith("/cancel")]
        run_url = cancelled.removesuffix("/cancel")
        self.assertEqual(observed_idle[0], False)
        self.assertEqual(observed_idle[-1], True)
        self.assertIn(run_url, post_cleanup_reads)
        self.assertIn(run_url + "/events", post_cleanup_reads)
        self.assertIn(run_url.rsplit("/runs/", 1)[0], post_cleanup_reads)
        self.assertEqual((run["status"], publication.publish_count), ("cancelled", 0))
        self.assertTrue(row["cancellation"]["broker_idle"])

    def test_cancellation_schema_rejects_archived_state_and_unobserved_actions(self):
        state = {"kind": "conversation", "state_sha256": recovery.state_digest([])}
        with self.assertRaisesRegex(ValueError, "private_cancellation_requires_live_run"):
            cancellation.validate({**state, "conversation_id": "a" * 32},
                                  {"cancel_at": {"kind": "running"}, "require_late_output": False})
        with self.assertRaisesRegex(ValueError, "private_cancellation_action_unsupported"):
            cancellation.validate(state, {"cancel_at": {"kind": "action", "event": "browser.observed"},
                                          "require_late_output": False})

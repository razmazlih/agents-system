"""Exercise recovery through Relay's authenticated API and disposable real state."""

import asyncio
from contextlib import asynccontextmanager
from email.message import Message
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from execution.broker import Broker
from execution.client import BrokerClient
from scripts import accept_relay_next as gate, accept_website, archive, relay_next_recovery as recovery, relay_next_restore
from scripts.accept_development import ObservedDelivery
from scripts.fixtures.relay_next import Case
from scripts.accept_local_execution import chat_api
from scripts.accept_repository_model import CriterionFailed, observe_run
from scripts.acceptance_profile import AcceptanceProfile
from models import Gateway


PROMPT = "What is the capital of Finland?"
PROJECT = "/api/projects/workshop"
PROFILE = AcceptanceProfile(model="fixture:local")
ARTIFACT_PROMPT = ("Build a standalone working workshop ticket tally website in index.html, styles.css and app.js. "
                   "An Add ticket button increases the displayed total by one. Deliver a preview and downloadable ZIP.")
ARTIFACT_FILES = {
    "index.html": ('<!doctype html><html lang="en"><meta charset="utf-8">'
                   '<meta name="viewport" content="width=device-width"><title>Workshop tickets</title>'
                   '<link rel="stylesheet" href="styles.css"><script src="app.js" defer></script>'
                   '<main><button id="add" type="button">Add ticket</button><p id="total">0</p></main></html>'),
    "styles.css": "main { max-width: 40rem; margin: auto; padding: 1rem; }",
    "app.js": ("const result = document.querySelector('#total');\n"
               "document.querySelector('#add').onclick = () => { result.textContent = Number(result.textContent) + 1; };"),
}
ARTIFACT_ACTIONS = [
    {"type": "expect_text_exact", "selector": "#total", "text": "0"},
    {"type": "click", "selector": "#add"},
    {"type": "expect_text_exact", "selector": "#total", "text": "1"},
]


class PausingTransport:
    def __init__(self):
        self.requests = []
        self.paused = asyncio.Event()
        self.cancelled = asyncio.Event()

    def respond(self, request):
        fixture = self
        self.requests.append(json.loads(request.content))
        pause = len(self.requests) == 1

        class Reply(httpx.AsyncByteStream):
            async def __aiter__(self):
                packet = {"choices": [{"index": 0, "delta": {"content": "Hel" if pause else "Helsinki"},
                                       "finish_reason": None}]}
                yield ("data: " + json.dumps(packet) + "\n\n").encode()
                if pause:
                    fixture.paused.set()
                    try:
                        await asyncio.Future()
                    finally:
                        fixture.cancelled.set()
                yield (b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}],'
                       b'"usage":{"prompt_tokens":10,"completion_tokens":4}}\n\ndata: [DONE]\n\n')

        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Reply())


class InProcessListener:
    """Give the real delivery service an inert local HTTP transport in this test only."""

    server_port = 43109

    def __init__(self, _service):
        pass

    def serve_forever(self):
        pass

    def shutdown(self):
        pass

    def server_close(self):
        pass


class InProcessBrokerClient(BrokerClient):
    def __init__(self, broker):
        self.broker = broker

    async def call(self, project, operation, arguments=None):
        return await asyncio.to_thread(self.broker.dispatch, project, operation, arguments or {})


class ScriptedBrowser:
    """Check the evaluator reaches the browser with exact reviewed bytes, without running them."""

    def __init__(self):
        self.scenarios = []

    def run(self, snapshot, argv, *, artifacts=(), **_options):
        sources = {name: source.encode() for name, source in ARTIFACT_FILES.items()}
        if argv == ("node", "--check", "app.js") and snapshot == sources and not artifacts:
            return SimpleNamespace(exit_code=0, stdout="", stderr="", duration_ms=1, artifacts={})
        if argv[0] != "browser" or artifacts != ("preview.png",):
            raise AssertionError("Unexpected sandbox command")
        scenario = json.loads(argv[1])
        static = scenario["server"] == "static"
        protected = sources if static else {**sources, "site_grade.py": accept_website.POLICY_SERVER,
                                            "policy.json": snapshot["policy.json"]}
        if snapshot != protected or not static and "sandbox allow-scripts;" not in snapshot["policy.json"].decode():
            raise AssertionError("Unexpected browser inputs or preview policy")
        checks = [{"type": "http_status", "passed": True}]
        total = 0
        for item in scenario["actions"]:
            op = item["type"]
            if op in {"click", "click_expect_change"} and item["selector"] == "#add":
                total += 1
                if op == "click_expect_change" and not (item["result_selector"] == "#total" and item["text"] == str(total)):
                    raise AssertionError("Unexpected scripted browser change")
            elif op != "expect_text_exact" or item["selector"] != "#total" or item["text"] != str(total):
                raise AssertionError("Unexpected scripted browser assertion")
            checks.append({"type": op, "passed": True})
        checks.append({"type": "responsive", "passed": True})
        self.scenarios.append(scenario["server"])
        receipt = {"passed": True, "error": None, "screenshot": True, "isolated_backend": not static,
                   "viewports": [{"width": width, "height": 800, "document_width": width, "status": 200,
                                  "checks": checks} for width in scenario["viewports"]]}
        return SimpleNamespace(exit_code=0, stdout=json.dumps(receipt), stderr="", duration_ms=1,
                               artifacts={"preview.png": b"\x89PNG\r\n\x1a\nfixture"})


class ScriptedArtifactTransport:
    def __init__(self, publication):
        self.publication = publication
        self.designs = 0
        self.publications_before_resume = None
        self.cancelled_implementation = False

    async def respond(self, request):
        messages = json.loads(request.content)["messages"]
        system, content = (message["content"] for message in messages)
        data = json.loads(content)
        if system.startswith("Software delivery intent"):
            result = {"intent": "build", "target": "source"}
        elif "browser_test_date" in data:
            self.designs += 1
            result = {"design": "A static ticket counter", "browser": {"actions": ARTIFACT_ACTIONS}}
        else:
            if self.publications_before_resume is None:
                self.publications_before_resume = self.publication.publish_count
                try:
                    await asyncio.Future()
                finally:
                    self.cancelled_implementation = True
            target = data.get("target_file")
            sources = ARTIFACT_FILES if target is None else {target: ARTIFACT_FILES[target]}
            result = {"edits": [{"path": path, "content": source} for path, source in sources.items()]}
        return httpx.Response(200, json={"model": PROFILE.model,
                                         "choices": [{"message": {"content": json.dumps(result)}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 25, "completion_tokens": 10}})


class DuplicatingDelivery(ObservedDelivery):
    def publish(self, *args, **kwargs):
        result = super().publish(*args, **kwargs)
        super().publish(*args, **kwargs)
        return result


class TestRecoveryAcceptance(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory)
        self.provider = PausingTransport()

    @asynccontextmanager
    async def server(self, root=None, *, create=True):
        config = {"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": PROFILE.model, "TASK_TIMEOUT_SECONDS": "10",
                  "MODEL_TIMEOUT_SECONDS": "6", "RELAY_AUTOMATIONS_DISABLED": "1"}
        gateway = Gateway.from_env(config, transport=httpx.MockTransport(self.provider.respond))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with chat_api(root or self.root / "state", config, model=PROFILE.model) as client:
                if create:
                    (await client.post("/api/projects", json={"id": "workshop", "title": "Synthetic tests"})).raise_for_status()
                yield client

    def case(self, *, history=(), trigger="partial_answer", answer="Helsinki", **state_fields):
        transcript = [{"role": role, "content": item[field]} for item in history
                      for role, field in (("user", "prompt"), ("assistant", "answer"))]
        state = {"kind": "conversation", "state_sha256": recovery.state_digest(transcript)}
        if history:
            state["history"] = list(history)
        state.update(state_fields)
        criterion = {"cancel_at": {"kind": trigger}, "answers": [answer]}
        state, criterion = recovery.validate(state, criterion)
        return SimpleNamespace(state=state, check=criterion, prompts=(PROMPT,),
                               archive={"id": "synthetic"} if "conversation_id" in state else None)

    async def test_real_cancel_resume_preserves_one_run_and_one_delivered_reply(self):
        case = self.case(history=({"prompt": "Calculate 19 * 13.", "answer": "247"},))
        row = {"turns": []}
        async with self.server() as client:
            run, events = await recovery.observe_recovery(client, None, PROJECT, case, row, 3)
        self.assertEqual(row["preflight"], {"status": "VERIFIED", "state_sha256": case.state["state_sha256"],
                                            "observed_state_sha256": case.state["state_sha256"]})
        self.assertTrue(self.provider.paused.is_set())
        self.assertTrue(self.provider.cancelled.is_set())
        self.assertEqual(len(self.provider.requests), 2)
        self.assertEqual(run["result"]["answer"], "Helsinki")
        self.assertEqual(row["recovery"],
                         {"same_run": True, "dispatches": 2, "completed_deliveries": 1, "cancelled": True, "kind": "reply"})
        self.assertEqual(sum(event["kind"] == "answer_reset" for event in events), 1)
        self.assertNotIn(PROMPT, json.dumps(row))

    async def test_changed_observed_starting_digest_stops_before_target_dispatch(self):
        case = self.case(state_sha256="a" * 64)
        row = {"turns": []}
        async with self.server() as client:
            with self.assertRaisesRegex(CriterionFailed, "recovery_state_digest_mismatch"):
                await recovery.observe_recovery(client, None, PROJECT, case, row, 3)
        self.assertEqual(row["preflight"]["status"], "FAILED")
        self.assertEqual(row["preflight"]["observed_state_sha256"], recovery.state_digest([]))
        self.assertEqual(row["turns"], [])
        self.assertEqual(self.provider.requests, [])

    async def test_wrong_final_answer_fails_even_with_real_recovery_evidence(self):
        case = self.case(answer="Oslo")
        row = {"turns": []}
        async with self.server() as client:
            with self.assertRaisesRegex(CriterionFailed, "recovery_answer_incorrect"):
                await recovery.exercise(client, None, None, PROJECT, case, PROFILE, row, 0)
        self.assertTrue(row["recovery"]["same_run"])
        self.assertNotIn("Oslo", json.dumps(self.provider.requests))

    async def test_evaluator_never_accepts_injected_transport_as_live_evidence(self):
        row = {"turns": []}
        async with self.server() as client:
            with self.assertRaisesRegex(CriterionFailed, "local_model_provenance"):
                await recovery.exercise(client, None, None, PROJECT, self.case(), PROFILE, row, 0)
        self.assertTrue(row["recovery"]["same_run"])

    async def test_ordinary_archive_restore_resumes_real_cancelled_run_and_same_id(self):
        base = PROJECT + "/conversations"
        original_root = self.root / "state"
        async with self.server(original_root) as client:
            conversation = (await client.post(base, json={"title": "Temporary saved test"})).raise_for_status().json()
            url = f"{base}/{conversation['id']}"
            admitted = await client.post(url + "/messages", json={"mode": "auto", "prompt": PROMPT})
            run_id = admitted.raise_for_status().json()["id"]
            run_url = f"{url}/runs/{run_id}"
            await recovery._await_running(client, run_url, {"kind": "partial_answer"}, 3)
            cancelled = (await client.post(run_url + "/cancel")).raise_for_status().json()
            transcript = (await client.get(url)).raise_for_status().json()["messages"]
        bundles = (self.root / "archives").resolve()
        bundles.mkdir(mode=0o700)
        archive_path = bundles / "recovery-fixture"
        restored = self.root / "restored"
        restored.mkdir(mode=0o700)
        archive.backup(original_root, archive_path, allow_missing_workspace=True)
        pin = sha256((archive_path / archive.MANIFEST).read_bytes()).hexdigest()
        relay_next_restore.restore({"id": "recovery-fixture", "format": "workbench", "project": "workshop",
                                    "sha256": pin}, bundles, restored)

        case = self.case(conversation_id=conversation["id"], run_id=run_id,
                         state_sha256=recovery.state_digest(transcript, cancelled))
        row = {"turns": []}
        async with self.server(restored / "state", create=False) as client:
            run, events = await recovery.observe_recovery(client, None, PROJECT, case, row, 3)
        self.assertEqual(run["id"], run_id)
        self.assertEqual(row["preflight"]["status"], "VERIFIED")
        self.assertEqual(len(self.provider.requests), 2)
        self.assertEqual(sum(event["kind"] == "run.status" and event["detail"]["status"] == "cancelled"
                             for event in events), 1)

    async def test_already_finished_saved_run_does_not_claim_cancellation(self):
        base = PROJECT + "/conversations"
        async with self.server() as client:
            conversation = (await client.post(base, json={"title": "Temporary completed test"})).raise_for_status().json()
            url = f"{base}/{conversation['id']}"
            admitted = await client.post(url + "/messages", json={"mode": "auto", "prompt": "Calculate 81 + 47."})
            run_id = admitted.raise_for_status().json()["id"]
            completed, _ = await observe_run(client, f"{url}/runs/{run_id}", timeout=3)
            self.assertEqual(completed["status"], "completed")
            transcript = (await client.get(url)).raise_for_status().json()["messages"]
            case = self.case(conversation_id=conversation["id"], run_id=run_id,
                             state_sha256=recovery.state_digest(transcript, completed))
            row = {"turns": []}
            with self.assertRaisesRegex(CriterionFailed, "recovery_archived_cancellation_unsupported"):
                await recovery.observe_recovery(client, None, PROJECT, case, row, 3)
        self.assertEqual(row["preflight"]["status"], "FAILED")
        self.assertEqual(row["turns"], [])
        self.assertEqual(self.provider.requests, [])

    async def test_observed_checkpoint_is_retained_and_does_not_run_twice(self):
        prompt = "Tasks:\n- Review the sample ledger\n- Check the sample itinerary"
        state, check = recovery.validate(
            {"kind": "conversation", "state_sha256": recovery.state_digest([])},
            {"cancel_at": {"kind": "checkpoint", "node_id": "step-1"}, "answers": ["dummy"]},
        )
        case = SimpleNamespace(state=state, check=check, prompts=(prompt,), archive=None)
        settings = {"MODEL_PROVIDER": "mock", "MODEL_MOCK_DELAY_MS": "300", "RELAY_AUTOMATIONS_DISABLED": "1"}
        scope = "/api/projects/default"
        async with chat_api(self.root / "checkpoint", settings) as client:
            row = {"turns": []}
            run, events = await recovery.observe_recovery(client, None, scope, case, row, 3)
            self.assertEqual(run["steps"]["step-1"]["attempts"], 1)
            self.assertEqual(row["recovery"]["checkpoint_sha256"], recovery._digest(run["steps"]["step-1"]["checkpoint"]))
            self.assertEqual(sum(item["kind"] == "node.started" and item["detail"]["node_id"] == "step-1"
                                 for item in events), 1)
            case.check["cancel_at"]["checkpoint_sha256"] = "a" * 64
            row = {"turns": []}
            with self.assertRaisesRegex(CriterionFailed, "recovery_checkpoint_digest_mismatch"):
                await recovery.observe_recovery(client, None, scope, case, row, 3)
        self.assertNotIn("recovery", row)

    async def test_artifact_recovery_refuses_missing_observer_before_dispatch(self):
        case = self.case()
        case.check["delivery"] = True
        row = {"turns": []}
        async with self.server() as client:
            with self.assertRaisesRegex(CriterionFailed, "recovery_delivery_observer_unavailable"):
                await recovery.observe_recovery(client, None, PROJECT, case, row, 3)
            conversations = (await client.get(PROJECT + "/conversations")).raise_for_status().json()
        self.assertEqual(conversations, [])
        self.assertEqual(row["preflight"]["status"], "FAILED")
        self.assertEqual(row["turns"], [])
        self.assertEqual(self.provider.requests, [])

    @asynccontextmanager
    async def artifact_server(self, publication):
        provider = ScriptedArtifactTransport(publication)
        sandbox = ScriptedBrowser()
        settings = {"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": PROFILE.model, "TASK_TIMEOUT_SECONDS": "10",
                    "RELAY_EXECUTION_SOCKET": str(self.root / "broker.sock")}
        gateway = Gateway.from_env(settings, transport=httpx.MockTransport(provider.respond))
        broker = InProcessBrokerClient(Broker(self.root / "broker", sandbox, publication))
        with (patch("backend.app.Gateway.from_env", return_value=gateway),
              patch("backend.app.BrokerClient", return_value=broker),
              patch("execution.delivery._Listener", InProcessListener)):
            async with chat_api(self.root / "artifact-state", settings, model=PROFILE.model) as client:
                yield client, sandbox, provider

    def artifact_case(self):
        state, check = recovery.validate(
            {"kind": "conversation", "state_sha256": recovery.state_digest([])},
            {"cancel_at": {"kind": "checkpoint", "node_id": "design"},
             "delivery": {"viewports": [390, 1280], "actions": ARTIFACT_ACTIONS}},
        )
        return SimpleNamespace(prompts=(ARTIFACT_PROMPT,), state=state, check=check, archive=None)

    async def test_same_artifact_run_publishes_one_downloadable_zip_after_resume(self):
        case = self.artifact_case()
        row = {"turns": []}
        publication = ObservedDelivery()
        self.addCleanup(publication.close)
        async with self.artifact_server(publication) as (client, sandbox, provider):
            run, events = await recovery.observe_recovery(client, publication, "/api/projects/default", case, row, 3)
            self.assertEqual(row["recovery"]["kind"], "artifact")
            self.assertEqual(row["turns"][0]["run_id"], run["id"])
            self.assertTrue(provider.cancelled_implementation)
            self.assertEqual(provider.publications_before_resume, 0)
            self.assertEqual(provider.designs, 1)
            cancel = next(event["id"] for event in events
                          if event["kind"] == "run.status" and event["detail"]["status"] == "cancelled")
            deliveries = [event["id"] for event in events if event["kind"] == "engineering.delivered"]
            self.assertEqual(publication.publish_count, 1)
            self.assertEqual(len(deliveries), 1)
            self.assertGreater(deliveries[0], cancel)

            def route_delivery(request):
                headers = Message()
                for key, value in request.headers.multi_items():
                    headers.add_header(key, value)
                code, body, headers = publication.response(headers, request.url.raw_path.decode(), method=request.method)
                return httpx.Response(code, content=body, headers=headers)

            browser_case = Case("recovery-site", "continue", case.prompts, "browser", case.check["delivery"])
            client_class = partial(httpx.AsyncClient, transport=httpx.MockTransport(route_delivery))
            with patch("scripts.accept_website.httpx.AsyncClient", client_class):
                count = await gate.grade_browser(sandbox, browser_case, run, publication, row, 0)
        self.assertEqual(count, 10)
        self.assertEqual(sandbox.scenarios, ["static", "python"])

    async def test_recovery_rejects_two_real_zip_publications_for_one_delivery_event(self):
        row = {"turns": []}
        publication = DuplicatingDelivery()
        self.addCleanup(publication.close)
        async with self.artifact_server(publication) as (client, _, provider):
            with self.assertRaisesRegex(CriterionFailed, "recovery_duplicate_delivery"):
                await recovery.observe_recovery(client, publication, "/api/projects/default", self.artifact_case(), row, 3)
        self.assertTrue(provider.cancelled_implementation)
        self.assertEqual(publication.publish_count, 2)
        self.assertNotIn("recovery", row)

    def test_schema_rejects_raw_snapshot_and_non_deterministic_presets(self):
        check = {"cancel_at": {"kind": "running"}, "answers": ["a"]}
        with self.assertRaisesRegex(ValueError, "private_recovery_state_unsupported"):
            recovery.validate({"kind": "conversation", "state_sha256": "a" * 64, "snapshot": []}, check)
        with self.assertRaisesRegex(ValueError, "private_recovery_history_unsupported"):
            recovery.validate({"kind": "conversation", "state_sha256": "a" * 64,
                               "history": [{"prompt": PROMPT, "answer": "Helsinki"}]}, check)

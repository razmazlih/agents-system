"""Exercise thermal recovery with a virtual sensor clock and an injected native transport."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from execution.broker import Broker
from execution.protocol import fingerprint
from models import Gateway, ProviderUnavailable, RunBudget
from models.routing import RouteRequest
from models.thermal_recovery import ThermalRecovery
from orchestration.capacity import JobCapacity
from orchestration.planning import EngineLimits
from scripts.accept_development import services
from scripts.accept_repository_model import observe_run


class DesktopRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 0
        self.requests, self.events, self.pauses = [], [], []
        self.room = True
        self.propose = lambda body: {}
        self.tag = {"name": "qwen3.6:27b", "size": 18_800_000_000, "capabilities": ["completion"],
                    "digest": "a" * 64}
        self.resident = dict(self.tag, size=38000 << 20, size_vram=38000 << 20,
                             context_length=16384, runner="mlx")
        self.sample = dict(version="mac_unified_v1", total_mib=65536, available_mib=20980, cores=16,
                           power="ac", pressure="normal", thermal="nominal", swapout_mib=0)
        self.policy = ThermalRecovery(lambda: self.room)
        self.budget = RunBudget(24000, timeout_seconds=180)
        self.budget.thermal_recovery = self.policy
        self.budget.limit_calls(4)
        self.args = dict(agent="software_engineer", system="Draft", prompt="Continue", budget=self.budget,
                         requirements=RouteRequest("structured", action="implementation", domain="software"),
                         json_object=True, max_output_tokens=1200, min_output_tokens=256, on_route=self.events.append)
        env = {"MODEL_PROVIDER": "local", "RELAY_COMPOSE": "1", "MODEL_LOCAL_SERVICE": "docker-desktop",
               "MODEL_LOCAL_URL": "http://host.docker.internal:11434/v1", "MODEL_ENGINE_PARALLEL": "1",
               "RELAY_DESKTOP_TELEMETRY": "1", "MODEL_CONTEXT_TOKENS": "16384"}
        self.settings = env
        self.configure_gateway()
        self.resources.bind_desktop_telemetry(self.fetch)
        self.enterContext(patch("models.resources.time", SimpleNamespace(monotonic=lambda: self.now)))
        self.enterContext(patch("models.thermal_recovery.asyncio",
                                SimpleNamespace(sleep=self.advance, timeout=asyncio.timeout)))
        self.after_pause = lambda: self.sample.update(thermal="nominal")

    def configure_gateway(self):
        self.gateway = Gateway.from_env(self.settings, transport=httpx.MockTransport(self.transport),
                                        pinned_model=self.tag["name"])
        self.resources = self.gateway.resources

    async def fetch(self):
        return dict(self.sample, sampled_at_ms=time.time_ns() // 1_000_000)

    async def advance(self, seconds):
        self.assertEqual(self.resources.describe()["active"], 0)
        self.assertEqual(self.budget.reserved_tokens, 0)
        self.pauses.append(seconds)
        self.now += seconds
        self.after_pause()

    def transport(self, request):
        if request.url.path in ("/api/tags", "/api/ps"):
            return httpx.Response(200, json={"models": [self.tag if request.url.path == "/api/tags" else self.resident]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": self.tag["capabilities"]})
        self.assertEqual(request.url.path, "/api/chat")
        self.assertEqual(self.resources.describe()["health"], "normal")
        self.requests.append(json.loads(request.content))
        result = self.propose(self.requests[-1])
        if result is None:
            return httpx.Response(200, json={"model": self.tag["name"], "message": {"content": "", "thinking": "..."},
                "done": True, "done_reason": "length", "prompt_eval_count": 12, "eval_count": 2400})
        return httpx.Response(200, json={"model": self.tag["name"], "message": {"content": json.dumps(result)},
            "done": True, "done_reason": "stop", "prompt_eval_count": 12, "eval_count": 2})

    async def prime(self):
        result = await self.gateway.generate(**self.args)
        self.assertEqual(result.inventory_digest, self.tag["digest"])
        self.assertEqual(result.context_tokens, 16384)
        self.assertTrue(self.policy.previous)
        self.sample["thermal"] = "fair"

    async def denied(self, count=1):
        with self.assertRaises(ProviderUnavailable):
            await self.gateway.generate(**self.args)
        self.assertEqual((len(self.requests), self.budget.calls, self.budget.reserved_tokens), (count, count, 0))
        self.assertEqual(self.resources.describe()["active"], 0)

    async def test_wait_preserves_hysteresis_request_limits_and_only_one_opportunity(self):
        deadline = self.budget.deadline
        await self.prime()
        await self.gateway.generate(**self.args)
        self.assertEqual(self.pauses, [5] * 6)
        self.assertEqual(self.requests, [self.requests[0]] * 2)
        waiting, = [r for r in self.events if r.get("reason") == "thermal_recovery"]
        self.assertEqual((waiting["phase"], waiting["dispatched"]), ("queued", False))
        self.assertEqual(sum("thermal_wait_ms" in r and r["phase"] == "dispatch" for r in self.events), 1)
        self.assertEqual((self.budget.calls, self.budget.deadline, self.budget.max_calls), (2, deadline, 4))
        self.sample["thermal"] = "fair"
        await self.denied(2)
        self.assertEqual(self.now, 30)

    async def test_fair_does_not_dispatch_by_timeout_or_leave_queued_work(self):
        await self.prime()
        self.after_pause = lambda: None
        await self.denied()
        self.assertEqual(self.now, 75)
        self.assertEqual(self.resources.describe()["queued"], 0)

    async def test_cancel_escapes_without_another_call(self):
        await self.prime()
        def stop():
            raise asyncio.CancelledError()
        self.after_pause = stop
        with self.assertRaises(asyncio.CancelledError):
            await self.gateway.generate(**self.args)
        self.assertEqual((self.now, self.budget.calls, self.resources.describe()["active"]), (5, 1, 0))

    async def test_recovered_dispatch_cannot_trigger_a_second_thinking_attempt(self):
        self.tag["capabilities"].append("thinking")
        self.args.update(requirements=RouteRequest("structured", action="implementation", reasoning=True,
                                                  domain="software", strength="deep", complexity="complex"),
                         max_output_tokens=2400)
        await self.prime()

        def exhausted(body):
            self.assertTrue(body["think"])
            self.room = False
            self.sample["swapout_mib"] = 1

        self.propose = exhausted
        with self.assertRaises(ProviderUnavailable) as error:
            await self.gateway.generate(**self.args)
        self.assertEqual(error.exception.reason, "thinking_exhausted")
        self.assertEqual((self.now, len(self.requests), self.budget.calls), (30, 2, 2))
        self.assertEqual(self.resources.describe()["active"], 0)

    async def test_no_wait_without_confirmation_time_room_and_clean_observations(self):
        self.sample["thermal"] = "fair"
        await self.denied(0)
        self.sample["thermal"] = "nominal"
        await self.resources.refresh()
        self.now += 25
        await self.prime()
        for obj, attr, value in ((self, "room", False), (self.budget, "uncertain_calls", 1),
                                (self.budget, "deadline", time.monotonic() + 89),
                                (self.resources, "memory_limit_mib", 35000)):
            with self.subTest(field=attr), patch.object(obj, attr, value):
                await self.denied()
        for change in (dict(swapout_mib=1), dict(available_mib=8600)):
            with self.subTest(change=change), patch.dict(self.sample, change):
                await self.denied()
        with patch.dict(self.resident, context_length=8192):
            await self.denied()
        self.assertFalse(self.pauses)

    async def test_stop_on_snapshot_loss_and_competition_while_waiting(self):
        await self.prime()
        for change in (dict(pressure="critical"), dict(thermal="serious"), dict(power="battery"),
                       dict(swapout_mib=1), dict(cores=0)):
            with self.subTest(change=change), patch.dict(self.sample):
                self.policy.used = False
                self.after_pause = lambda: self.sample.update(change)
                start = self.now
                await self.denied()
                self.assertEqual(self.now, start + 5)
            self.sample.update(thermal="nominal")
            await self.resources.refresh()
            self.now += 25
            await self.resources.refresh()
            self.sample.update(thermal="fair")
        self.policy.used = False
        self.after_pause = lambda: setattr(self, "room", False)
        await self.denied()
        self.assertFalse(self.room)

    async def test_model_swap_stops_recovery_before_dispatch(self):
        await self.prime()
        def replace():
            self.tag["digest"] = self.resident["digest"] = "b" * 64
        self.after_pause = replace
        await self.denied()
        self.assertEqual(self.now, 5)

    async def test_new_swap_activity_at_atomic_reservation_blocks_dispatch(self):
        await self.prime()
        def route(event):
            if event["phase"] == "planned":
                self.sample["swapout_mib"] = 1
        self.args.update(on_route=route)
        await self.denied()
        self.assertEqual(self.now, 30)

    async def test_no_spare_capacity_when_alone_on_one_slot_or_other_work_is_admitted(self):
        for slots in (1, 2):
            capacity = JobCapacity(EngineLimits(max_active=slots))
            capacity.admitted()
            async with capacity.slots:
                self.assertEqual(capacity.spare_foreground_slot(), slots == 2)
                with capacity.foreground_activity():
                    self.assertFalse(capacity.spare_foreground_slot())
                capacity.admitted()
                self.assertFalse(capacity.spare_foreground_slot())
                capacity.finished()
            capacity.finished()

    async def test_auto_foreground_resumes_same_draft_through_broker_and_verification(self):
        files = {"score.py": b"print(12 * 6)"}
        drafts = []
        sample = self.sample

        def propose(body):
            first, last = body["messages"][0]["content"], json.loads(body["messages"][-1]["content"])
            if first.startswith("Software delivery intent"):
                return {"intent": "build", "target": "source"}
            if "browser_test_date" in last:
                return {"design": "Validate output", "cli": {
                    "runtime": "python", "entry": "score.py", "stdout_contains": "72"}}
            if last.get("draft"):
                return {"action": "submit"}
            return {"action": "write", "path": "score.py", "content": files["score.py"].decode()}

        class ObservedBroker(Broker):
            def __init__(self, *args):
                super().__init__(*args)
                self._desktop_sampler = lambda: dict(sample, sampled_at_ms=time.time_ns() // 1_000_000)

            def dispatch(self, project, operation, args, **options):
                result = super().dispatch(project, operation, args, **options)
                if operation == "engineering.explore" and args["action"]["name"] == "inspect":
                    drafts.append(args["edits"])
                    sample.update(thermal="fair")
                return result

        class Commands:
            def run(self, current, argv, **options):
                if current != files or argv not in (("python", "score.py"), ("python", "-m", "compileall", "-q", ".")):
                    raise AssertionError("Unexpected fixture command")
                return SimpleNamespace(exit_code=0, stderr="", stdout="72", duration_ms=1, artifacts={})

        self.propose = propose
        self.configure_gateway()  # The app binds the private broker exactly once.
        settings = {"TASK_TIMEOUT_SECONDS": "180", "RELAY_CHAT_MODEL_CALL_LIMIT": "14"}
        with TemporaryDirectory(dir="/tmp") as root, patch("backend.app.Gateway.from_env", return_value=self.gateway):
            async with services(Path(root), Commands(), broker_factory=ObservedBroker, model_settings=settings,
                                client_role="OPERATOR") as (api, publication):
                route = "/api/projects/default/conversations"
                chat = (await api.post(route, json={"title": "Thermal recovery"})).raise_for_status().json()
                goal = "Build a Python CLI script named score.py that prints the number 72."
                messages = f"{route}/{chat['id']}"
                run = (await api.post(messages + "/messages", json={
                    "prompt": goal, "mode": "auto", "strength": "medium"})).raise_for_status().json()
                row, events = await observe_run(api, f"{messages}/runs/{run['id']}", timeout=12)
                self.assertEqual(row["status"], "completed", row.get("error"))
                self.assertEqual(self.now, 30)
                self.assertEqual((len(drafts), publication.publish_count), (1, 1))
                self.assertTrue(row["result"]["simulated"])
                self.assertEqual(row["result"]["delivery"]["source_sha256"], fingerprint(files))
                self.assertEqual(sum(e["kind"] == "model.route" and e["detail"].get("reason") == "thermal_recovery"
                                     for e in events), 1)

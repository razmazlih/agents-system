import json
import secrets
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx

from agents import AgentRegistry
from backend.app import create_app
from memory.store import Store
from models import Gateway, ProviderUnavailable, RunBudget
from models.hardware import GPU, Hardware, OllamaInventory
from models.resources import ResourceManager
from models.routing import RouteRequest
from orchestration.adaptive import AdaptiveRun
from orchestration.planning import EngineLimits
from tools.registry import ToolRegistry


LIGHT = "qwen2.5:7b"
STRONG = "qwen3.6:27b"
ENV = {"MODEL_PROVIDER": "local", "MODEL_HARDWARE_MODE": "balanced", "MODEL_CLOUD_MODE": "local-only",
       "MODEL_CONTEXT_TOKENS": "4096", "MODEL_LOCAL_MAX_PARALLEL": "1"}


def native(model, content="answer"):
    return dict(model=model, message={"content": content}, done=True, done_reason="stop",
                prompt_eval_count=5, eval_count=3)


def make_gateway(handler, *, available=45_000, env=None):
    def transport_handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [
                {"name": LIGHT, "size": 4_700_000_000}, {"name": STRONG, "size": 18_800_000_000},
            ]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if request.url.path != "/api/chat":
            raise AssertionError(f"Unexpected dispatch {request.url.path}")
        return handler(json.loads(request.content))

    transport = httpx.MockTransport(transport_handler)
    manager = ResourceManager(
        mode="balanced", context_limit=4096, parallel_limit=1,
        probe=lambda: Hardware("Darwin", "arm64", logical_cores=16, unified_memory=True,
                               ram_total_mib=65536, ram_available_mib=available, thermal="nominal",
                               gpus=(GPU("fixture", "metal"),)),
        inventory=OllamaInventory("http://127.0.0.1:11434/v1", transport),
    )
    return Gateway.from_env(ENV | (env or {}), transport=transport, resources=manager)


class AdaptiveGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def generate(self, gateway, **kwargs):
        return await gateway.generate(agent="manager", system="Synthetic.", prompt="Fixture.",
                                      budget=RunBudget(), **kwargs)

    async def test_oom_and_low_memory_route_to_light_model(self):
        requests = []

        def handler(payload):
            requests.append(payload)
            if payload["model"] == STRONG:
                return httpx.Response(500, json={"error": "out of memory"})
            return httpx.Response(200, json=native(LIGHT))

        request = RouteRequest("analysis")
        result = await self.generate(make_gateway(handler), requirements=request, max_output_tokens=900)
        self.assertEqual([x["model"] for x in requests], [STRONG, LIGHT])
        self.assertEqual(result.routing, ("out_of_memory", "quality_fit"))
        self.assertIs(requests[0]["think"], True)
        self.assertEqual(requests[0]["options"], {"num_ctx": 4096, "num_predict": 900})
        requests.clear()
        result = await self.generate(make_gateway(handler, available=16_000), requirements=request)
        self.assertEqual([x["model"] for x in requests], [LIGHT])
        self.assertEqual(result.model, LIGHT)

    async def test_installed_override_can_disable_tag_and_context_refuses_dispatch(self):
        disable = dict(name=STRONG, capabilities=["analysis"], quality=100, latency_ms=1, memory_mib=19_000,
                       context_tokens=32768, available=False)
        seen = []

        def handler(payload):
            seen.append(payload["model"])
            return httpx.Response(200, json=native(LIGHT))

        gateway = make_gateway(handler, env={"MODEL_LOCAL_CATALOG": json.dumps([disable])})
        self.assertEqual((await self.generate(gateway, requirements=RouteRequest("analysis"))).model, LIGHT)
        with self.assertRaises(ProviderUnavailable):
            await self.generate(gateway, requirements=RouteRequest("analysis"), max_output_tokens=4096)
        self.assertEqual(seen, [LIGHT])

    async def test_invalid_structured_output_uses_one_alternate(self):
        seen = []

        def handler(payload):
            self.assertEqual(payload["format"], "json")
            model = payload["model"]
            seen.append(model)
            return httpx.Response(200, json=native(model, "[]" if model == STRONG else '{"ok": true}'))

        result = await self.generate(make_gateway(handler), requirements=RouteRequest("structured"), json_object=True)
        self.assertEqual(seen, [STRONG, LIGHT])
        self.assertEqual(result.routing, ("invalid_output", "quality_fit"))
        self.assertEqual(json.loads(result.text), {"ok": True})

    async def test_structured_output_limit_keeps_the_route_available_for_a_larger_retry(self):
        models = []

        def handler(payload):
            model = payload["model"]
            models.append(model)
            frame = native(model, '{"ok": true}')
            if payload["options"]["num_predict"] == 256:
                frame["done_reason"] = "length"
            return httpx.Response(200, json=frame)

        gateway = make_gateway(handler)
        options = {"requirements": RouteRequest("structured"), "json_object": True}
        with self.assertRaises(ProviderUnavailable) as error:
            await self.generate(gateway, **options)
        self.assertEqual(error.exception.reason, "output_limit")
        completed = await self.generate(gateway, max_output_tokens=512, **options)
        self.assertEqual(completed.model, STRONG)
        self.assertEqual(models, [STRONG, LIGHT, STRONG])

    async def test_native_ndjson_stream_ignores_reasoning_trace(self):
        fragments = []

        def handler(payload):
            self.assertTrue(payload["stream"])
            self.assertEqual(payload["model"], STRONG)
            frames = [
                dict(model=STRONG, message={"thinking": "private reasoning", "content": ""}, done=False),
                dict(model=STRONG, message={"content": "שלום"}, done=False),
                {**native(STRONG, " עולם"), "load_duration": 812_000_000,
                 "prompt_eval_duration": 31_400_000, "eval_duration": 404_000_000,
                 "total_duration": 1_300_000_000, "unused_counter": 2},
            ]
            return httpx.Response(200, content="\n".join(map(json.dumps, frames)).encode())

        async def publish(text):
            fragments.append(text)

        result = await self.generate(make_gateway(handler), requirements=RouteRequest("analysis"), on_delta=publish)
        self.assertEqual(fragments, ["שלום", " עולם"])
        self.assertEqual(result.text, "שלום עולם")
        self.assertFalse(result.simulated)
        self.assertEqual(result.provider_ms, {"load": 812, "prompt_eval": 31, "eval": 404, "total": 1300})

    async def test_answer_depth_selects_a_quality_route_with_native_reasoning_when_available(self):
        requests = []

        def handler(payload):
            requests.append(payload)
            return httpx.Response(200, json=native(payload["model"]))

        goal = "Which option should the museum choose given its limited budget?"
        for strength, available in (("instant", 45_000), ("strong", 45_000), ("strong", 16_000)):
            gateway = make_gateway(handler, available=available)
            runner = AdaptiveRun(AgentRegistry.load(), gateway, None, EngineLimits())
            budget = RunBudget()
            def emit(*_):
                pass
            plan = await runner.prepare(goal, [], "direct", budget, emit, strength=strength)
            await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=budget,
                                      project="test", run_id="fixture", emit=emit, strength=strength)

        self.assertEqual([request["model"] for request in requests], [LIGHT, STRONG, LIGHT])
        self.assertIs(requests[1]["think"], True)
        self.assertNotIn("think", requests[2])

    async def test_failed_exact_check_escalates_through_normal_conversation_path(self):
        seen = []

        def handler(payload):
            model = payload["model"]
            seen.append(model)
            return httpx.Response(200, json=native(model, "5" if model == LIGHT else "4"))

        gateway = make_gateway(handler)
        registry = AgentRegistry.load()
        events = []
        emit = lambda name, data: events.append((name, data))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with closing(Store(root / "workbench.sqlite3")) as store:
                run = AdaptiveRun(registry, gateway, ToolRegistry(store, root / "files"), EngineLimits())
                budget = RunBudget()
                plan = await run.prepare("Calculate 2 + 2", [], "direct", budget, emit)
                result = await run.execute_step(plan.nodes[0], plan=plan, goal="Calculate 2 + 2", context=[],
                                                prior={}, budget=budget, project="test", run_id="fixture", emit=emit)
        self.assertEqual(result["answer"], "4")
        self.assertEqual(seen, [LIGHT, STRONG])
        self.assertTrue(any(data.get("routing") == ["verification_retry"] for _, data in events))

    async def test_hebrew_retry_fits_local_context_and_keeps_the_recent_turn(self):
        requests = []
        goal = "אפשר להמשיך?"
        history = [{"role": "assistant", "content": "דיברנו על ציפורים. " * 17}]
        drifted = "אפשר להמשיך. " + "鸟类" * 70 + " על ציפוrים."

        def handler(payload):
            requests.append(payload)
            return httpx.Response(200, json=native(payload["model"], drifted if len(requests) == 1
                                                   else "כן, אפשר להמשיך לדבר על ציפורים."))

        gateway = make_gateway(handler)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with closing(Store(root / "workbench.sqlite3")) as store:
                run = AdaptiveRun(AgentRegistry.load(), gateway, ToolRegistry(store, root / "files"), EngineLimits())
                budget = RunBudget()
                emit = lambda name, detail: None
                plan = await run.prepare(goal, history, "direct", budget, emit)
                result = await run.execute_step(plan.nodes[0], plan=plan, goal=goal, context=history,
                                                prior={}, budget=budget, project="test", run_id="fixture", emit=emit)

        self.assertEqual(result["answer"], "כן, אפשר להמשיך לדבר על ציפורים.")
        self.assertEqual([request["model"] for request in requests], [LIGHT, STRONG])
        initial, retry = (request["messages"] for request in requests)
        self.assertEqual(retry[1]["content"], initial[1]["content"])
        self.assertIn(history[0]["content"], retry[1]["content"])
        self.assertNotIn(drifted, retry[1]["content"])
        self.assertIn("Rewrite in the requested language", retry[0]["content"])


class SingleMachineGatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.online = True
        self.details_available = True
        self.model = "custom-chat:fixed"
        self.models = [
            {"name": self.model, "size": 3_000_000_000, "details": {"context_length": 4096}},
            {"name": LIGHT, "size": 4_700_000_000, "capabilities": ["completion"]},
            {"name": STRONG, "size": 18_800_000_000, "capabilities": ["completion", "thinking"]},
            {"name": "embedding-only:latest", "size": 120_000_000, "capabilities": ["embedding"]},
            {"name": "remote:latest", "size": 2000, "remote_host": "example.com", "capabilities": ["completion"]},
        ]
        self.calls = []
        self.stages = []
        self.fail = False
        self.exhaust_thinking = False

    def gateway(self, model=""):
        def provider(request):
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": self.models}) if self.online else httpx.Response(503)
            if request.url.path == "/api/ps":
                return httpx.Response(200, json={"models": []}) if self.online else httpx.Response(503)
            if request.url.path == "/api/show":
                self.assertEqual(json.loads(request.content)["model"], self.model)
                return (httpx.Response(200, json={"capabilities": ["completion", "thinking"]})
                        if self.details_available else httpx.Response(503))
            self.assertEqual(request.url.path, "/api/chat")
            payload = json.loads(request.content)
            self.calls.append(payload)
            model = payload["model"]
            frames = [dict(model=model, message={"thinking": "private reasoning"}, done=False),
                      native(model, "תשובה")]
            if self.fail:
                frames = frames[:1]
            if self.exhaust_thinking and payload.get("think"):
                frames = [dict(model=model, message={"thinking": "thought-only"}, done=True,
                               done_reason="length", eval_count=900, prompt_eval_count=5)]
            if not payload["stream"] and not self.fail:
                return httpx.Response(200, json=frames[-1])
            return httpx.Response(200, content="\n".join(map(json.dumps, frames)).encode())

        transport = httpx.MockTransport(provider)
        manager = ResourceManager(
            mode="auto", context_limit=8192, refresh_seconds=0,
            probe=lambda: Hardware("Darwin", "arm64", logical_cores=16, unified_memory=True,
                                   ram_total_mib=65536, ram_available_mib=45000, thermal="nominal",
                                   gpus=(GPU("fixture", "metal"),)),
            inventory=OllamaInventory("http://127.0.0.1:11434/v1", transport),
        )
        return Gateway.from_env({"RELAY_SINGLE_MACHINE": "1", "MODEL_LOCAL_NAME": model},
                                resources=manager, transport=transport, selection_path=self.directory)

    async def ask(self, gateway, **kwargs):
        return await gateway.generate(agent="manager", system="Respond naturally.", prompt="مرحبا hello שלום",
                                      budget=RunBudget(), **kwargs)

    async def test_single_machine_clarifies_via_model_and_preserves_current_request(self):
        store = Store(Path(self.directory) / "chat.sqlite3")
        self.addCleanup(store.close)
        gateway = self.gateway(LIGHT)
        registry = AgentRegistry.load()
        runtime = AdaptiveRun(registry, gateway, ToolRegistry(store, Path(self.directory) / "files"), EngineLimits())
        goal = "Can you explain this?"
        emit = lambda *_: None
        for history in ([], [{"role": "user", "content": "We are discussing the lighthouse."}]):
            budget = RunBudget()
            plan = await runtime.prepare(goal, history, "direct", budget, emit)
            result = await runtime.execute_step(plan.nodes[0], plan=plan, goal=goal, context=history,
                                                prior={}, budget=budget, project="default", run_id="fixture", emit=emit)
            self.assertEqual(result["answer"], "תשובה")
            messages = self.calls[-1]["messages"]
            self.assertIn("current request", messages[0]["content"])
            self.assertTrue(messages[-1]["content"].endswith(goal))
            if history:
                self.assertIn("Earlier conversation (context only)", messages[-1]["content"])
                self.assertIn("lighthouse", messages[-1]["content"])
        self.assertEqual(len(self.calls), 2)

    async def test_real_inventory_autoselection_and_persistence(self):
        gateway = self.gateway()
        await gateway.refresh_hardware()
        status = gateway.ollama_status()
        self.assertTrue(status["service_ready"])
        self.assertTrue(status["selected_available"])
        self.assertFalse(status["inference_verified"])
        self.assertEqual(status["installed"], (self.model, LIGHT, STRONG))
        result = await self.ask(gateway)
        self.assertEqual(result.model, self.model)
        self.assertEqual(self.calls[-1]["options"]["num_ctx"], 4096)
        self.assertIs(self.calls[-1]["think"], False)
        self.assertTrue(gateway.ollama_status()["inference_verified"])
        await gateway.select_model(LIGHT)
        self.assertFalse(gateway.ollama_status()["inference_verified"])
        restored = self.gateway(STRONG)
        await restored.refresh_hardware()
        self.assertEqual((await self.ask(restored)).model, LIGHT)
        self.assertNotIn("think", self.calls[-1])
        with self.assertRaisesRegex(ValueError, "installed"):
            await restored.select_model("embedding-only:latest")

    async def test_auto_choice_survives_restart_and_never_substitutes_after_removal(self):
        gateway = self.gateway()
        await gateway.refresh_hardware()
        self.assertTrue(gateway.ollama_status()["selection_saved"])
        self.assertEqual(gateway.selected_model, self.model)
        self.models = [row for row in self.models if row["name"] != self.model]
        restored = self.gateway()
        with self.assertRaises(ProviderUnavailable) as missing:
            await self.ask(restored)
        self.assertEqual(missing.exception.reason, "model_not_installed")
        self.assertEqual(restored.selected_model, self.model)
        self.assertFalse(self.calls)
        await restored.select_model(LIGHT)
        self.assertEqual(self.gateway().selected_model, LIGHT)

    async def test_auto_choice_still_runs_when_selection_storage_is_blocked(self):
        gateway = self.gateway()
        with patch("models.gateway.write_model_selection", side_effect=PermissionError):
            self.assertEqual((await self.ask(gateway)).model, self.model)
            self.assertFalse(gateway.ollama_status()["selection_saved"])
        await gateway.select_model(self.model)
        self.assertTrue(gateway.ollama_status()["selection_saved"])

    async def test_runtime_pin_verifies_current_selection_capabilities(self):
        self.details_available = False
        gateway = self.gateway(self.model)
        await gateway.refresh_hardware()
        self.assertIsNone(gateway.pinned_runtime_model())
        await gateway.select_model(STRONG)
        self.assertEqual(gateway.pinned_runtime_model(), (STRONG, 8192))
        await gateway.select_model(LIGHT)
        self.assertEqual(gateway.pinned_runtime_model(), (LIGHT, 8192))

    async def test_missing_model_does_not_fall_back_and_ollama_can_recover(self):
        gateway = self.gateway("missing:latest")
        with self.assertRaises(ProviderUnavailable) as missing:
            await self.ask(gateway)
        self.assertEqual(missing.exception.reason, "model_not_installed")
        self.assertFalse(self.calls)
        self.online = False
        with self.assertRaises(ProviderUnavailable) as offline:
            await self.ask(gateway)
        self.assertEqual(offline.exception.reason, "ollama_offline")
        self.assertFalse(gateway.ollama_status()["service_ready"])
        self.online = True
        await gateway.select_model(STRONG)
        result = await self.ask(gateway)
        self.assertEqual(result.model, STRONG)
        self.assertEqual([call["model"] for call in self.calls], [STRONG])

    async def test_thinking_progress_and_incomplete_stream(self):
        tracked = []

        async def publish(fragment):
            tracked.append(fragment)

        gateway = self.gateway(STRONG)
        self.fail = True
        options = dict(requirements=RouteRequest("analysis"), max_output_tokens=900,
                       on_status=self.stages.append, on_delta=publish)
        with self.assertRaises(ProviderUnavailable):
            await self.ask(gateway, **options)
        self.assertFalse(gateway.ollama_status()["inference_verified"])
        self.assertEqual(tracked, [])
        self.assertTrue(self.calls[-1]["think"])
        self.fail = False
        self.stages.clear()
        self.assertEqual((await self.ask(gateway, **options)).text, "תשובה")
        self.assertEqual(tracked, ["תשובה"])
        self.assertEqual(self.stages, ["model_queued", "model_loading", "model_thinking", "model_generating"])

    async def test_thinking_budget_retries_with_same_model_and_no_empty_answer(self):
        gateway = self.gateway(STRONG)
        self.exhaust_thinking = True
        answer = await self.ask(gateway, requirements=RouteRequest("analysis"), max_output_tokens=900)
        self.assertEqual(answer.text, "תשובה")
        self.assertEqual(answer.routing, ("selected_local_model", "thinking_exhausted"))
        self.assertEqual([(call["model"], call["think"]) for call in self.calls],
                         [(STRONG, True), (STRONG, False)])

    async def test_picker_api_requires_workbench_writer_and_persists(self):
        gateway = self.gateway()
        roles = {role: secrets.token_urlsafe(32) for role in ("admin", "operator", "viewer")}
        env = {role.upper() + "_TOKEN": key for role, key in roles.items()}
        env.update(RELAY_SINGLE_MACHINE="1", DATA_DIR=self.directory)
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            app = create_app(env)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                path = "/api/local-models"

                def auth(role):
                    return {"Authorization": "Bearer " + roles[role]}

                viewer = await client.put(path, headers=auth("viewer"), json={"model": LIGHT})
                self.assertEqual(viewer.status_code, 403)
                forbidden_origin = auth("operator") | {"Origin": "http://different.test"}
                rejected = await client.put(path, headers=forbidden_origin, json={"model": LIGHT})
                self.assertEqual(rejected.status_code, 403)
                status = await client.get(path, headers=auth("operator"))
                self.assertEqual(status.json()["selected_model"], self.model)
                self.assertFalse(status.json()["inference_verified"])
                updated = await client.put(path, headers=auth("operator"), json={"model": LIGHT})
                self.assertEqual(updated.status_code, 200, updated.text)
                self.assertEqual(updated.json()["selected_model"], LIGHT)
                self.assertEqual(self.gateway().selected_model, LIGHT)

    async def test_single_machine_rejects_other_providers(self):
        for overrides in ({"MODEL_PROVIDER": "mock"}, {"MODEL_FALLBACK": "mock"},
                          {"MODEL_ROUTES": '{"manager":"external"}'},
                          {"MODEL_LOCAL_SERVICE": "ollama", "MODEL_LOCAL_URL": "http://ollama:11434/v1"}):
            with self.subTest(overrides=overrides), self.assertRaisesRegex(ValueError, "Single Machine"):
                Gateway.from_env({"RELAY_SINGLE_MACHINE": "1", **overrides})
        with self.assertRaisesRegex(ValueError, "loopback"):
            Gateway.from_env({"RELAY_SINGLE_MACHINE": "1", "MODEL_LOCAL_URL": "https://example.invalid/v1"})

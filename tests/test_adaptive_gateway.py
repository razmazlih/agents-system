import asyncio
import json
import secrets
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx

from agents import AgentRegistry
from backend.app import create_app
from backend.conversation_runs import _failure
from memory.store import Store
from models import BudgetExceeded, Gateway, Generation, ModelError, ProviderUnavailable, RunBudget, ToolSpec
from models.hardware import GPU, Hardware, OllamaInventory
from models.resources import ResourceManager, inference_probe
from models.route_evidence import RouteEvidence
from models.routing import RouteRequest
from models.tool_calls import prepare_tools
from orchestration.adaptive import AdaptiveRun
from orchestration.hebrew import date_and_time_question
from orchestration.planning import EngineLimits
from orchestration.reports import AnswerLanguageError
from tools.registry import ToolRegistry


LIGHT = "qwen2.5:7b"
STRONG = "qwen3.6:27b"
ENV = {"MODEL_PROVIDER": "local", "MODEL_HARDWARE_MODE": "balanced", "MODEL_CLOUD_MODE": "local-only",
       "MODEL_CONTEXT_TOKENS": "4096", "MODEL_LOCAL_MAX_PARALLEL": "1"}


def native(model, content="answer"):
    return dict(model=model, message={"content": content}, done=True, done_reason="stop",
                prompt_eval_count=5, eval_count=3)


def make_gateway(handler, *, available=45_000, total=65_536, env=None, selection_path=None, tools=False, pinned_model=None,
                 loaded=(), installed=None):
    def transport_handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": installed if installed is not None else [
                {"name": LIGHT, "size": 4_700_000_000, "capabilities": ["completion"] + (["tools"] if tools else [])},
                {"name": STRONG, "size": 18_800_000_000,
                 "capabilities": ["completion", "thinking"] + (["tools"] if tools else [])},
            ]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": loaded})
        if request.url.path != "/api/chat":
            raise AssertionError(f"Unexpected dispatch {request.url.path}")
        return handler(json.loads(request.content))

    transport = httpx.MockTransport(transport_handler)
    manager = ResourceManager(
        mode="balanced", context_limit=4096, parallel_limit=1,
        probe=lambda: Hardware("Darwin", "arm64", logical_cores=16, unified_memory=True,
                               ram_total_mib=total, ram_available_mib=available, thermal="nominal",
                               gpus=(GPU("fixture", "metal"),)),
        inventory=OllamaInventory("http://127.0.0.1:11434/v1", transport),
    )
    return Gateway.from_env(ENV | (env or {}), transport=transport, resources=manager,
                            selection_path=selection_path, pinned_model=pinned_model)


class AdaptiveGatewayTests(unittest.IsolatedAsyncioTestCase):
    note_tool = ToolSpec("read_note", "Read a selected project note", {
        "type": "object", "additionalProperties": False, "required": ["name"],
        "properties": {"name": {"type": "string", "minLength": 1, "maxLength": 40},
                       "limit": {"type": "integer", "minimum": 1, "maximum": 5}},
    })

    @staticmethod
    def action_reply(model, calls, *, text="", finish="stop"):
        frame = native(model, text)
        frame["done_reason"] = finish
        frame["message"]["tool_calls"] = calls
        return frame

    def test_compose_uses_the_declared_inference_scope_instead_of_backend_cgroup(self):
        from models.settings import Settings

        env = {"RELAY_COMPOSE": "1", "MODEL_LOCAL_SERVICE": "ollama",
               "MODEL_LOCAL_URL": "http://ollama:11434/v1", "OLLAMA_MEMORY_LIMIT": "12GiB",
               "OLLAMA_CONTEXT_LENGTH": "3072", "MODEL_CONTEXT_TOKENS": "8192",
               "MODEL_LOCAL_NAME": "invalid old preference", "MODEL_LOCAL_MODELS": "invalid old mapping"}
        for form, expected in (({}, "cpu"), ({"COMPOSE_PROFILES": "gpu"}, "gpu"),
                               ({"RELAY_PROFILE": "gpu", "COMPOSE_OLLAMA_EXECUTION": "cpu"}, "cpu")):
            settings = Settings.from_env(env | form)
            self.assertEqual(settings.inference_scope, "ollama_container")
            self.assertEqual(settings.inference_execution, expected)
            self.assertEqual(settings.inference_memory_mib, 12 * 1024)
            self.assertEqual(settings.hardware_policy.context_limit, 3072)
            self.assertEqual((settings.local_model, settings.local_models), ("", {}))
        desktop = Settings.from_env(env | {"MODEL_LOCAL_SERVICE": "docker-desktop",
                                           "MODEL_LOCAL_URL": "http://host.docker.internal:11434/v1"})
        self.assertEqual(desktop.inference_scope, "desktop_host")
        self.assertEqual(desktop.inference_memory_mib, 8192)
        self.assertEqual(desktop.hardware_policy.engine_parallel, 1)

    def test_route_measurements_require_comparable_samples_and_verified_quality(self):
        evidence = RouteEvidence()
        key = ("digest-1", "Q4_K_M", "answer", None, "analysis", "he", "complex", "deep", "on")
        other_language = key[:5] + ("en",) + key[6:]
        other_revision = ("digest-2",) + key[1:]
        for tokens in (64, 128, 256):
            receipt = Generation("private fixture", "local", "fixture", 5, tokens, 0, 1500,
                                 False, False, provider_ms={"eval": tokens * 2, "load": 1000})
            evidence.observe(key, receipt)
        self.assertEqual(evidence.cost(key, loaded=True), 256)
        self.assertEqual(evidence.cost(key, loaded=False), 1256)
        self.assertIsNone(evidence.cost(other_language, loaded=True))
        self.assertIsNone(evidence.cost(other_revision, loaded=True))
        self.assertIsNone(evidence.quality(key))
        for passed in (True, True, False, True, True):
            evidence.verify(key, passed)
        self.assertEqual(evidence.quality(key), 0.8)
        self.assertIsNone(evidence.quality(other_revision))

    async def test_native_tool_proposal_is_validated_and_does_not_dispatch_tools(self):
        def handler(payload):
            self.assertFalse(payload["stream"])
            self.assertNotIn("format", payload)
            self.assertEqual(payload["tools"], [self.note_tool.payload()])
            calls = [{"id": "ignored", "function": {"name": "read_note", "arguments": {"name": "launch", "limit": 2}}}]
            return httpx.Response(200, json=self.action_reply(payload["model"], calls))

        result = await self.generate(make_gateway(handler, tools=True), requirements=RouteRequest("structured"),
                                     json_object=True, native_tools=(self.note_tool,))
        self.assertEqual(result.tool_call.name, "read_note")
        self.assertEqual(result.tool_call.arguments, {"name": "launch", "limit": 2})
        self.assertFalse(result.text)
        self.assertEqual(result.routing, ("quality_fit", "native_tools"))

    async def test_invalid_native_tool_proposals_fall_back_to_json_and_charge_both_calls(self):
        known = {"function": {"name": "read_note", "arguments": {"name": "launch"}}}
        for calls, text, finish in (
            ([{"function": {"name": "unsupported", "arguments": {"name": "launch"}}}], "", "stop"),
            ([known, known], "", "stop"),
            ([known], '{"safe":true}', "stop"),
            ([known], "", "length"),
            ([{"function": {"name": "read_note", "arguments": {"name": "launch", "limit": True}}}], "", "stop"),
            ([{"function": {"name": "read_note", "arguments": {"name": "launch", "extra": "value"}}}], "", "stop"),
        ):
            with self.subTest(calls=calls, text=text, finish=finish):
                seen = []

                def handler(payload):
                    seen.append((payload["model"], "tools" in payload, payload.get("format")))
                    data = (self.action_reply(payload["model"], calls, text=text, finish=finish)
                            if "tools" in payload else native(payload["model"], '{"fallback":true}'))
                    return httpx.Response(200, json=data)

                budget = RunBudget()
                result = await make_gateway(handler, tools=True).generate(
                    agent="manager", system="Choose an action.", prompt="Inspect the project note.", budget=budget,
                    requirements=RouteRequest("structured"), json_object=True, native_tools=(self.note_tool,),
                )
                self.assertEqual(seen, [(STRONG, True, None), (STRONG, False, "json")])
                self.assertIsNone(result.tool_call)
                self.assertEqual(result.routing, ("quality_fit", "native_tool_fallback", "invalid_tool_call"))
                self.assertEqual(json.loads(result.text), {"fallback": True})
                self.assertEqual((budget.calls, budget.input_tokens, budget.output_tokens), (2, 10, 6))

    async def test_native_proposal_never_retries_native_after_oom(self):
        seen = []

        def handler(payload):
            seen.append((payload["model"], "tools" in payload))
            if payload["model"] == STRONG:
                return httpx.Response(500, json={"error": "out of memory"})
            return httpx.Response(200, json=native(LIGHT, '{}'))

        result = await self.generate(make_gateway(handler, tools=True), requirements=RouteRequest("structured"),
                                     json_object=True, native_tools=(self.note_tool,))
        self.assertEqual(seen, [(STRONG, True), (LIGHT, False)])
        self.assertEqual(result.routing, ("out_of_memory", "quality_fit"))

    async def test_required_native_tool_survives_fallback_and_is_checked_during_preview(self):
        requests = []

        def handler(payload):
            requests.append(payload)
            if payload["model"] == STRONG:
                return httpx.Response(507)
            proposal = {"function": {"name": "read_note", "arguments": {"name": "launch"}}}
            return httpx.Response(200, json=self.action_reply(LIGHT, [proposal]))

        gateway = make_gateway(handler, tools=True)
        requirement = RouteRequest("structured", requires_tools=True)
        await gateway.refresh_hardware()
        tools, budget = (self.note_tool,), RunBudget()
        self.assertEqual(gateway.request_output_limit("manager", requirement, 12, 256, budget), 0)
        self.assertEqual(gateway.request_output_limit("manager", requirement, 12, 256, budget, native_tools=tools), 256)
        self.assertEqual(gateway.request_output_limit("manager", requirement, 3900, 256, budget, native_tools=tools), 0)
        result = await self.generate(gateway, requirements=requirement, native_tools=tools)
        self.assertEqual(result.tool_call.name, "read_note")
        self.assertEqual([payload["model"] for payload in requests], [STRONG, LIGHT])
        self.assertEqual([payload["tools"] for payload in requests], [[self.note_tool.payload()]] * 2)

    async def test_shared_provider_failure_does_not_try_another_weight(self):
        for status, reason in ((503, "provider"), (403, "provider_authorization"), (504, "timeout")):
            with self.subTest(status=status):
                requests = []

                def handler(payload):
                    requests.append(payload["model"])
                    return httpx.Response(status)

                with self.assertRaises(ProviderUnavailable) as rejected:
                    await self.generate(make_gateway(handler), requirements=RouteRequest("analysis"))
                self.assertEqual(rejected.exception.reason, reason)
                self.assertEqual(requests, [STRONG])

    async def test_desktop_intent_does_not_retain_a_cold_classifier_across_routes(self):
        requests = []

        def handler(payload):
            requests.append(payload)
            return httpx.Response(200, json=native(payload["model"]))

        desktop = {"RELAY_COMPOSE": "1", "MODEL_LOCAL_SERVICE": "docker-desktop",
                   "MODEL_LOCAL_URL": "http://host.docker.internal:11434/v1",
                   "COMPOSE_OLLAMA_HOST_MEMORY_MIB": "30720"}
        intent = RouteRequest("structured", strength="medium", action="intent", complexity="routine",
                              prefer_quality=False, reasoning=False)
        for env, pin, warm, expected in (
                (desktop, None, [], 0), ({}, None, [], "90s"), (desktop, LIGHT, [], "90s"),
                (desktop, None, [{"name": LIGHT, "size": 4_700_000_000}], "90s")):
            with self.subTest(desktop=bool(env), pin=pin, warm=bool(warm)):
                gateway = make_gateway(handler, env=env, pinned_model=pin, loaded=warm)
                await self.generate(gateway, requirements=intent)
                self.assertEqual(requests[-1]["keep_alive"], expected)
        retry = RouteRequest("structured", strength="medium", action="plan", domain="software")
        gateway = make_gateway(handler, env=desktop)
        result = await self.generate(gateway, requirements=retry, strengthen_after=STRONG)
        self.assertEqual((result.model, requests[-1]["keep_alive"]), (LIGHT, 0))
        for memory, expected in ((30720, 0), (40960, "90s")):
            gateway = make_gateway(handler, env={**desktop, "MODEL_CONTEXT_TOKENS": "16384",
                                                  "COMPOSE_OLLAMA_HOST_MEMORY_MIB": str(memory)})
            gateway.resources._probe = inference_probe("desktop_host", memory, "gpu")
            gateway.resources.context_limit = 16384
            result = await self.generate(gateway, requirements=retry)
            self.assertEqual((result.model, requests[-1]["keep_alive"]), (STRONG, expected))

    async def test_context_planning_reobserves_expired_residency_before_dropping_evidence(self):
        from orchestration.model_requirements import refresh_context

        loaded = [{"name": STRONG, "size": 18_800_000_000, "size_vram": 18_800_000_000,
                   "context_length": 4096}]
        gateway = make_gateway(lambda _: self.fail("Sizing cannot dispatch inference"),
                               available=19_000, loaded=loaded, pinned_model=STRONG)
        budget = RunBudget()

        def limit():
            return gateway.request_output_limit("engineer", RouteRequest("coding"), 1700, 3600, budget, minimum=1024)

        await gateway.refresh_local_models()
        original = limit()
        self.assertGreater(original, 0)
        gateway.resources._refreshed_at -= 10
        self.assertEqual(limit(), 0)
        await refresh_context(gateway, budget)
        self.assertEqual(limit(), original)
        self.assertFalse(gateway.resources.planning_refresh_due)
        loaded.clear()
        gateway.resources._refreshed_at -= 10
        await refresh_context(gateway, budget)
        self.assertEqual(limit(), 0)
        self.assertEqual(budget.calls, 0)

    async def test_grounding_schema_is_sized_with_fresh_residency_and_keeps_the_veto(self):
        from types import SimpleNamespace
        from orchestration.answer_review import GROUNDING

        sent = []

        def handler(payload):
            sent.append(payload)
            # A provider can ignore constrained decoding. Keep the veto
            # without accepting its invented evidence as a record.
            raw = json.dumps({"grounding": "fail", "issue": {
                "kind": "unsupported", "claim": "installed", "evidence": "invented record"}})
            return httpx.Response(200, json=native(payload["model"], raw))

        loaded = [{"name": STRONG, "size": 18_800_000_000, "size_vram": 18_800_000_000,
                   "context_length": 4096}]
        gateway = make_gateway(handler, available=19_000, loaded=loaded, pinned_model=STRONG)
        runner = AdaptiveRun(AgentRegistry.load(), gateway, None, EngineLimits())
        await gateway.refresh_local_models()
        gateway.resources._refreshed_at -= 10
        result = await runner._assess(SimpleNamespace(id="answer"), [GROUNDING],
                                      "Check the record.\nHardware was ordered.", "It was installed.",
                                      RunBudget(), lambda *_: None, history=[], sources=[], replies=[],
                                      strength="medium", risk="records")
        self.assertEqual(len(sent), 1)
        self.assertIsInstance(sent[0]["format"], dict)
        self.assertEqual(sent[0]["format"]["required"], ["grounding"])
        self.assertTrue(result.rejected)
        self.assertFalse(result.conforms)
        self.assertEqual(result.issue, {"kind": "unsupported", "claim": "installed"})

    async def test_warm_route_satisfies_routine_action_without_unnecessary_thinking(self):
        requests = []
        loaded = [{"name": STRONG, "size": 18_800_000_000, "size_vram": 18_800_000_000,
                   "context_length": 4096}]

        def handler(payload):
            requests.append(payload)
            return httpx.Response(200, json=native(payload["model"]))

        gateway = make_gateway(handler, loaded=loaded)
        for depth in ("instant", "weak", "medium", "deep", "strong"):
            requirement = RouteRequest("conversation", strength=depth, complexity="routine")
            generation = await self.generate(gateway, requirements=requirement)
            self.assertEqual((generation.model, generation.routing), (STRONG, ("warm_fit",)))
        self.assertTrue(all(payload.get("think") is False for payload in requests))

    async def test_native_prose_sampling_matches_receipt_and_does_not_override_structured_or_software_calls(self):
        from orchestration.model_requirements import depth_receipt

        requests = []

        def handler(payload):
            requests.append(payload)
            return httpx.Response(200, json=native(payload["model"], "{}" if "format" in payload else "answer"))

        gateway = make_gateway(handler)
        for route, expected in (
                (RouteRequest("conversation", language="he"), 0.25),
                (RouteRequest("analysis", language="he", action="repair"), 0.25),
                (RouteRequest("conversation", language="en"), None),
                (RouteRequest("coding", language="he"), None),
                (RouteRequest("structured", language="he", action="review", requires_structured=True), 0.1)):
            with self.subTest(route=route):
                reply = await self.generate(gateway, requirements=route, json_object=route.requires_structured)
                self.assertEqual(requests[-1]["options"].get("temperature"), expected)
                self.assertEqual(depth_receipt(reply, route).get("temperature"), expected)

    async def test_quick_software_design_prefers_a_coding_profile_when_it_fits(self):
        warm = [{"name": LIGHT, "size": 4_700_000_000, "size_vram": 4_700_000_000,
                 "context_length": 4096}]
        generalist = {"name": LIGHT, "capabilities": ["conversation", "structured"],
                      "context_tokens": 4096, "quality": None, "latency_ms": None,
                      "memory_mib": 5800, "available": True}
        requirement = RouteRequest("structured", strength="instant", action="plan", domain="software",
                                   complexity="complex", requires_structured=True)

        def handler(payload):
            self.assertEqual(payload.get("format"), "json")
            return httpx.Response(200, json=native(payload["model"], '{"plan":[]}'))

        env = {"MODEL_LOCAL_CATALOG": json.dumps([generalist])}
        for available, expected in ((45_000, STRONG), (12_000, LIGHT)):
            with self.subTest(available=available):
                gateway = make_gateway(handler, available=available, env=env, loaded=warm)
                result = await self.generate(gateway, requirements=requirement, json_object=True)
                self.assertEqual(result.model, expected)
                retry = await self.generate(gateway, requirements=requirement, json_object=True,
                                            strengthen_after=STRONG)
                self.assertEqual(retry.model, expected)

    async def test_software_specialist_answer_fits_2048_context_without_edit_allowance(self):
        goal = "Explain a Python function."
        answer = "A function groups reusable instructions."
        requests = []

        def handler(payload):
            if payload.get("format") == "json":
                proposal = {"mode": "specialist", "rationale": "One software question.",
                            "work": [{"specialist": "software_engineer", "objective": goal}],
                            "acceptance_criteria": []}
                return httpx.Response(200, json=native(payload["model"], json.dumps(proposal)))
            options = payload["options"]
            requests.append((options["num_ctx"], options["num_predict"]))
            return httpx.Response(200, json=native(payload["model"], answer))

        gateway = make_gateway(handler, env={"MODEL_CONTEXT_TOKENS": "2048"}, pinned_model=LIGHT)
        runner = AdaptiveRun(AgentRegistry.load(), gateway, None, EngineLimits())
        budget = RunBudget()
        emit = lambda *_: None
        plan = await runner.prepare(goal, [], "specialist", budget, emit)
        self.assertEqual(plan.nodes[0].agent, "software_engineer")
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="test", run_id="fixture", emit=emit)
        self.assertEqual(result["answer"], answer)
        self.assertEqual(requests, [(2048, 512)])

    async def test_software_worker_report_fits_2048_context_without_edit_allowance(self):
        from dataclasses import replace
        from orchestration import Engine

        goal = "Describe a Python function."
        requests = []

        def handler(payload):
            requests.append(payload)
            report = {"summary": "A callable block.", "findings": [], "limitations": []}
            return httpx.Response(200, json=native(payload["model"], json.dumps(report)))

        gateway = make_gateway(handler, env={"MODEL_CONTEXT_TOKENS": "2048"}, pinned_model=LIGHT)
        registry = AgentRegistry.load()
        # Fit the separate manager synthesis in this window. Keep every worker at its registered limit.
        registry = AgentRegistry([replace(registry["manager"], max_output_tokens=512), *registry.ranked(goal)])
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = self.enterContext(closing(Store(":memory:")))
        engine = Engine(store, gateway, ToolRegistry(store, root), EngineLimits(max_depth=1), registry)
        self.addAsyncCleanup(engine.close)
        await engine.start()
        result = await engine.wait(await engine.submit(goal, workers=["software_engineer"]))
        self.assertEqual(result["status"], "completed", result["error"])
        worker, manager = requests
        self.assertEqual((worker["options"]["num_ctx"], worker["options"]["num_predict"]), (2048, 512))
        contribution, = json.loads(manager["messages"][-1]["content"])["worker_reports"]
        self.assertEqual(contribution["agent"], "software_engineer")
        self.assertEqual(contribution["report"]["summary"], "A callable block.")

    async def test_model_without_observed_native_tools_uses_existing_json_request(self):
        def handler(payload):
            self.assertNotIn("tools", payload)
            self.assertEqual(payload["format"], "json")
            return httpx.Response(200, json=native(payload["model"], "{}"))

        result = await self.generate(make_gateway(handler), requirements=RouteRequest("structured"),
                                     json_object=True, native_tools=(self.note_tool,))
        self.assertIsNone(result.tool_call)
        self.assertEqual(result.routing, ("quality_fit", "structured_action"))

    async def test_schema_that_does_not_fit_context_preserves_large_required_prompt(self):
        prompt = "a" * 3_500
        tool = ToolSpec(self.note_tool.name, "x" * 399, self.note_tool.parameters)

        def handler(payload):
            self.assertNotIn("tools", payload)
            self.assertEqual(payload["messages"][-1]["content"], prompt)
            return httpx.Response(200, json=native(payload["model"], "{}"))

        budget = RunBudget()
        result = await make_gateway(handler, tools=True).generate(
            agent="manager", system="Inspect.", prompt=prompt, budget=budget, requirements=RouteRequest("structured"),
            json_object=True, native_tools=(tool,), max_output_tokens=256,
        )
        self.assertEqual(budget.calls, 1)
        self.assertEqual(result.routing, ("quality_fit", "structured_action"))

    async def test_small_intent_window_drops_optional_schema_but_not_local_validation(self):
        from backend.strategy_routing import _classify, parse_delivery_decision
        from orchestration.capacity import JobCapacity
        from orchestration.reports import InvalidReport

        requests = []
        def handler(payload):
            requests.append(payload)
            return httpx.Response(200, json=native(payload["model"], '{"intent":" Edit ","target":"CURRENT"}'))

        limits = EngineLimits()
        gateway = make_gateway(handler, env={"MODEL_CONTEXT_TOKENS": "2048"}, pinned_model=LIGHT)
        decision, _, error = await _classify(gateway, JobCapacity(limits), limits, None, "Make this easier to use",
                                              {"recent": [], "artifact": None})
        self.assertEqual(decision, ("edit", "current"), error)
        self.assertEqual(requests[0]["format"], "json")
        # Disambiguating an actual page operation from a new build must
        # never lose the middle of a directive to a shortened prompt.
        decision, _, error = await _classify(gateway, JobCapacity(limits), limits, None, "אבג" * 1200,
                                              {"recent": [], "artifact": None}, complete=True)
        self.assertIsNone(decision)
        self.assertIn("cannot fit", error)
        self.assertEqual(len(requests), 1)
        with self.assertRaises(InvalidReport):
            parse_delivery_decision('{"intent":"edit","target":"current","approved":true}')

    async def test_wide_context_dispatch_sizes_the_window_and_still_checks_resources(self):
        requests = []

        def handler(payload):
            requests.append(payload["options"])
            return httpx.Response(200, json=native(payload["model"], "{}"))

        env = {"MODEL_CONTEXT_TOKENS": "262144", "MODEL_EDIT_OUTPUT_TOKENS": "24576"}
        route = RouteRequest("structured", domain="software", action="implementation", requires_structured=True)
        for available, model_limit, length, output, expected in (
            (45_000, 262_144, 100, 256, 8192),
            (45_000, 262_144, 15_000, 24_576, 65_536),
            (45_000, 262_144, 52_000, 24_576, 76_640),
            (110_000, 262_144, 245_000, 24_576, 262_144),
            (110_000, 32_768, 18_000, 24_576, 32_768),
            (45_000, 262_144, 245_000, 256, None),
        ):
            with self.subTest(available=available, model_limit=model_limit, length=length):
                gateway = make_gateway(handler, env=env, pinned_model=STRONG,
                                       available=available, total=65_536 if available < 50_000 else 131_072,
                                       installed=[{"name": STRONG, "size": 18_800_000_000,
                                                   "details": {"context_length": model_limit},
                                                   "capabilities": ["completion"]}])
                gateway.resources.context_limit = 262_144
                budget = RunBudget(max_tokens=512_000)
                args = dict(agent="engineer", requirements=route, budget=budget)
                await gateway.refresh_local_models()
                plan = gateway.request_output_limit(**args, input_bytes=length, max_output=output, minimum=256)
                count = len(requests)
                call = gateway.generate(**args, system="", prompt="x" * length,
                                        max_output_tokens=output, min_output_tokens=256)
                if expected is None:
                    self.assertEqual(plan, 0)
                    with self.assertRaises(ProviderUnavailable):
                        await call
                    self.assertEqual(len(requests), count)
                else:
                    reply = await call
                    self.assertEqual(reply.context_tokens, expected)
                    self.assertEqual(requests[-1]["num_ctx"], expected)
                    self.assertEqual(requests[-1]["num_predict"], plan)
                    self.assertEqual(plan, min(output, expected - length - 64))

    async def test_operator_edit_window_is_bounded_by_route_context_and_reserve(self):
        requests = []

        def handler(payload):
            requests.append(payload)
            return httpx.Response(200, json=native(payload["model"], "{}"))

        route = RouteRequest("structured", domain="software", action="implementation", requires_structured=True)
        env = {"MODEL_CONTEXT_TOKENS": "24576", "MODEL_EDIT_OUTPUT_TOKENS": "16384"}
        gateway = make_gateway(handler, env=env, pinned_model=STRONG)
        gateway.resources.context_limit = 24576
        await gateway.refresh_local_models()
        budget = RunBudget(max_tokens=96_000)
        args = dict(agent="engineer", requirements=route, budget=budget)
        self.assertEqual(gateway.edit_allowance("plan", "build", None, budget, reserve=8000), 16384)
        self.assertEqual(gateway.request_output_limit(**args, input_bytes=9, max_output=16384, minimum=256), 16384)
        reply = await gateway.generate(**args, system="plan", prompt="build", max_output_tokens=16384,
                                       min_output_tokens=256)
        self.assertEqual(requests[0]["options"]["num_predict"], reply.output_limit)
        self.assertEqual(reply.output_limit, 16384)
        self.assertEqual(gateway.request_output_limit(**args, input_bytes=20000, max_output=16384,
                                                      minimum=256), 24576 - 20000 - 64)
        schema = {"type": "object"}
        small = RunBudget(max_tokens=13000)
        self.assertEqual(gateway.edit_allowance("s", "א", schema, small, reserve=8000),
                         5000 - 64 - 3 - len('{"type":"object"}'))
        ordinary = make_gateway(handler)
        self.assertEqual(ordinary.edit_allowance("", "", None, budget, reserve=8000), 3600)
        for instance, request, tokens in ((ordinary, route, 8193), (gateway, route, 16385),
                                          (gateway, RouteRequest("conversation"), 8193),
                                          (gateway, RouteRequest("structured", action="intent"), 8193)):
            self.assertEqual(instance.request_output_limit("engineer", request, 2, tokens, budget), 0)
            with self.assertRaises(ModelError):
                await instance.generate(agent="engineer", system="s", prompt="p", budget=budget,
                                        requirements=request, max_output_tokens=tokens)
        self.assertEqual(len(requests), 1)
        with self.assertRaises(ValueError):
            make_gateway(handler, env={"MODEL_EDIT_OUTPUT_TOKENS": "24577"})

    async def test_schema_preview_and_dispatch_agree_on_pinned_utf8_context(self):
        requests = []

        def handler(payload):
            requests.append(payload)
            return httpx.Response(200, json=native(payload["model"], "{}"))

        gateway = make_gateway(handler, pinned_model=LIGHT)
        await gateway.refresh_hardware()
        route = RouteRequest("structured", requires_structured=True)
        schema = {"type": "object", "properties": {"שם": {"type": "string"}}}
        budget = RunBudget()
        system, prompt = "Plan.", "א" * 1700
        size = len((system + prompt).encode())
        room = 4096 - 64 - size - len(json.dumps(schema, separators=(",", ":")).encode())
        args = dict(agent="manager", requirements=route, budget=budget, response_schema=schema)
        preview = gateway.request_output_limit(**args, input_bytes=size, max_output=4096, minimum=room)
        self.assertEqual(preview, room)
        reply = await gateway.generate(**args, system=system, prompt=prompt, json_object=True,
                                       max_output_tokens=4096, min_output_tokens=room)
        self.assertEqual((reply.model, reply.output_limit), (LIGHT, room))
        self.assertEqual(requests[0]["format"], schema)
        for invalid in ({"type": "array"}, {"type": "object", "description": "X" * 4096}):
            self.assertEqual(gateway.request_output_limit(
                **dict(args, response_schema=invalid), input_bytes=size, max_output=4096, minimum=1), 0)
        self.assertEqual(gateway.request_output_limit(**args, input_bytes=size, max_output=4096, minimum=room + 1), 0)
        with self.assertRaises(ProviderUnavailable) as error:
            await gateway.generate(**args, system=system, prompt=prompt, json_object=True,
                                   max_output_tokens=4096, min_output_tokens=room + 1)
        self.assertEqual(error.exception.reason, "local_context")
        self.assertEqual((len(requests), budget.calls), (1, 1))

    async def test_adaptive_output_obeys_resource_floor_and_never_unpins(self):
        requests = []

        def handler(payload):
            requests.append(payload)
            return httpx.Response(200, json=native(payload["model"]))

        gateway = make_gateway(handler, pinned_model=LIGHT)
        await gateway.refresh_hardware()
        fits = gateway.resources.fits

        def limited(model, weight, context, *args, **kwargs):
            return (model != LIGHT or context <= 700) and fits(model, weight, context, *args, **kwargs)

        with patch.object(gateway.resources, "fits", limited):
            args = dict(agent="manager", requirements=RouteRequest("conversation"), budget=RunBudget())
            room = 700 - 64 - len("SystemPrompt")
            self.assertEqual(gateway.request_output_limit(
                **args, input_bytes=12, max_output=1500, minimum=240), room)
            result = await gateway.generate(**args, system="System", prompt="Prompt",
                                            max_output_tokens=1500, min_output_tokens=240)
            self.assertEqual((result.model, result.output_limit), (LIGHT, room))
            with self.assertRaises(ProviderUnavailable) as error:
                await gateway.generate(**args, system="System", prompt="Prompt",
                                       max_output_tokens=1500, min_output_tokens=room + 1)
            self.assertEqual(error.exception.reason, "local_resources")
            self.assertEqual(len(requests), 1)

    def queued_desktop(self, *, on_queue=None, on_call=None):
        # Physical reserve, fixture weight and fixed workspace leave 4096 tokens.
        sample = dict(version="mac_unified_v1", total_mib=65536, available_mib=8192 + 21500 + 256 + 768,
                      cores=16, power="ac", pressure="normal", thermal="nominal", swapout_mib=0)
        tag = dict(name=STRONG, digest="a" * 64, size=18_800_000_000, capabilities=["completion", "thinking", "tools"])
        requests, events = [], []

        async def fetch():
            return dict(sample, sampled_at_ms=time.time_ns() // 1_000_000)

        def transport(request):
            if request.url.path in {"/api/tags", "/api/ps"}:
                return httpx.Response(200, json={"models": [tag] if request.url.path == "/api/tags" else []})
            if request.url.path == "/api/show":
                return httpx.Response(200, json={"capabilities": tag["capabilities"]})
            self.assertEqual(request.url.path, "/api/chat")
            requests.append(json.loads(request.content))
            return httpx.Response(200, json=on_call(sample) if on_call else native(STRONG, "{}"))

        def track(event):
            events.append(event)
            if event["phase"] == "queued":
                sample["available_mib"] -= 192  # 3072 tokens after the atomic refresh.
                if on_queue:
                    on_queue(sample, tag)

        env = ENV | {"RELAY_COMPOSE": "1", "MODEL_LOCAL_SERVICE": "docker-desktop", "RELAY_DESKTOP_TELEMETRY": "1",
                     "MODEL_LOCAL_URL": "http://host.docker.internal:11434/v1", "MODEL_ENGINE_PARALLEL": "1"}
        gateway = Gateway.from_env(env, transport=httpx.MockTransport(transport), pinned_model=STRONG)
        gateway.resources.bind_desktop_telemetry(fetch)
        args = dict(agent="manager", system="Plan.", prompt="שלום", budget=RunBudget(), max_output_tokens=3600,
                    min_output_tokens=256, requirements=RouteRequest("structured"), json_object=True, on_route=track)
        return gateway, args, requests, events

    async def test_queued_desktop_flexible_output_uses_new_lease_without_replaying(self):
        gateway, args, requests, events = self.queued_desktop()
        schema = {"type": "object", "properties": {"שם": {"type": "string"}}}
        room = 3072 - 64 - len("Plan.שלום".encode()) - len(json.dumps(schema, separators=(",", ":")).encode())
        reply = await gateway.generate(**args, response_schema=schema)
        self.assertEqual((reply.model, reply.context_tokens, reply.output_limit), (STRONG, 3072, room))
        sent, = requests
        self.assertEqual((sent["model"], sent["options"]["num_ctx"], sent["options"]["num_predict"]),
                         (STRONG, 3072, room))
        self.assertEqual(sent["format"], schema)
        self.assertEqual([row["output_limit"] for row in events if row["phase"] == "dispatch"], [room])
        self.assertEqual((args["budget"].calls, gateway.resources.describe()["active"]), (1, 0))

    async def test_queued_desktop_preserves_native_tools_and_their_floor(self):
        def call(sample):
            return self.action_reply(STRONG, [{"function": {"name": "read_note", "arguments": {"name": "job"}}}])

        tools = (self.note_tool,)
        room = 3072 - 64 - len("Plan.שלום".encode()) - prepare_tools(tools)[1]
        for minimum in (room, room + 1):
            with self.subTest(minimum=minimum):
                gateway, args, requests, _ = self.queued_desktop(on_call=call)
                args.update(native_tools=tools, min_output_tokens=minimum,
                            requirements=RouteRequest("structured", requires_tools=True))
                if minimum == room:
                    reply = await gateway.generate(**args)
                    self.assertEqual(reply.tool_call.name, "read_note")
                    sent, = requests
                    self.assertEqual(sent["tools"], [self.note_tool.payload()])
                    self.assertEqual(sent["options"]["num_predict"], room)
                else:
                    with self.assertRaises(ProviderUnavailable) as error:
                        await gateway.generate(**args)
                    self.assertEqual((error.exception.reason, requests), ("local_resources", []))

    async def test_queued_desktop_bounds_optional_tool_and_plain_fallback_separately(self):
        def call(sample):
            if len(requests) == 1:
                return self.action_reply(STRONG, [{"function": {"name": "invalid", "arguments": {}}}])
            return native(STRONG, "{}")

        tools = (self.note_tool,)
        gateway, args, requests, _ = self.queued_desktop(on_call=call)
        reply = await gateway.generate(**args, native_tools=tools)
        room = 3072 - 64 - len("Plan.שלום".encode())
        self.assertEqual([sent["options"]["num_predict"] for sent in requests], [room - prepare_tools(tools)[1], room])
        self.assertEqual([bool(sent.get("tools")) for sent in requests], [True, False])
        self.assertEqual((reply.output_limit, args["budget"].calls), (room, 2))

    async def test_queued_desktop_retains_floor_pressure_and_identity_vetoes(self):
        for minimum, change, reason in (
            (None, None, "local_resources"), (3100, None, "local_resources"),
            (256, lambda sample, tag: sample.update(pressure="critical"), "local_resources"),
            (256, lambda sample, tag: sample.update(power="battery"), "local_resources"),
            (256, lambda sample, tag: sample.update(thermal="serious"), "local_resources"),
            (256, lambda sample, tag: sample.update(swapout_mib=513), "local_resources"),
            (256, lambda sample, tag: sample.clear(), "local_resources"),
            (256, lambda sample, tag: tag.update(digest="b" * 64), "model_not_installed"),
        ):
            with self.subTest(minimum=minimum, reason=reason):
                gateway, args, requests, events = self.queued_desktop(on_queue=change)
                args.update(min_output_tokens=minimum)
                with self.assertRaises(ProviderUnavailable) as error:
                    await gateway.generate(**args)
                self.assertEqual((error.exception.reason, requests, args["budget"].calls), (reason, [], 0))
                self.assertFalse(events[-1]["dispatched"])
                self.assertEqual(gateway.resources.describe()["active"], 0)

    async def test_queued_desktop_requires_approval_at_dispatch_after_resize(self):
        gateway, args, requests, events = self.queued_desktop()

        async def revoked():
            raise PermissionError("revoked")

        with gateway.pin_runtime_model(STRONG, digest="sha256:" + "a" * 64, before_dispatch=revoked):
            with self.assertRaisesRegex(PermissionError, "revoked"):
                await gateway.generate(**args)
        self.assertFalse(any(e["phase"] == "dispatch" for e in events))
        self.assertEqual((args["budget"].calls, requests, gateway.resources.describe()["active"]), (0, [], 0))

    async def test_queued_desktop_does_not_resize_after_thinking_dispatch(self):
        def call(sample):
            sample["available_mib"] -= 192
            return dict(model=STRONG, message={"thinking": "working", "content": ""}, done=True,
                        done_reason="length", prompt_eval_count=5, eval_count=900)

        gateway, args, requests, events = self.queued_desktop(on_call=call)
        args.update(requirements=RouteRequest("analysis"), json_object=False)
        with self.assertRaises(ProviderUnavailable) as error:
            await gateway.generate(**args)
        self.assertEqual((error.exception.reason, len(requests), args["budget"].calls), ("local_resources", 1, 1))
        self.assertEqual([(e["failure_reason"], e["dispatched"]) for e in events if e["phase"] == "failed"],
                         [("thinking_exhausted", True), ("local_resources", False)])

    async def test_complete_native_text_fallback_does_not_duplicate_inference(self):
        def handler(payload):
            self.assertIn("tools", payload)
            return httpx.Response(200, json=native(payload["model"], '{"query":"launch"}'))

        budget = RunBudget()
        result = await make_gateway(handler, tools=True).generate(
            agent="manager", system="Propose a note lookup.", prompt="Find launch notes.", budget=budget,
            requirements=RouteRequest("structured"), json_object=True, native_tools=(self.note_tool,),
        )
        self.assertEqual(budget.calls, 1)
        self.assertIsNone(result.tool_call)
        self.assertEqual(result.routing, ("quality_fit", "native_tools", "native_tool_response_text"))
        self.assertEqual(json.loads(result.text), {"query": "launch"})

    async def test_unbounded_native_schema_is_rejected_before_inference(self):
        open_tool = ToolSpec("unsafe", "Unbounded fixture", {"type": "object", "properties": {}})

        def handler(_):
            self.fail("Invalid application schema reached model inference")

        with self.assertRaisesRegex(ModelError, "Invalid or oversized"):
            await self.generate(make_gateway(handler), requirements=RouteRequest("structured"),
                                json_object=True, native_tools=(open_tool,))

    def test_transient_provider_reasons_keep_the_retryable_route_code_without_leaking_details(self):
        # A private provider message must never reach the persisted run error.
        transient = ProviderUnavailable("private provider diagnostics", reason="provider")
        timeout = ProviderUnavailable("private diagnostics", reason="timeout")
        incomplete = ProviderUnavailable("private diagnostics", reason="invalid_output")
        memory = ProviderUnavailable("private diagnostics", reason="out_of_memory")
        for error in (transient, timeout, incomplete, memory):
            with self.subTest(reason=error.reason):
                failure = _failure(error)
                self.assertEqual((failure["code"], failure["retryable"], failure["reason"]),
                                 ("model_unavailable", True, error.reason))
                self.assertNotIn("private", failure["message"])
        self.assertEqual(_failure(timeout)["message"],
                         "The local model did not answer before the deadline. Retry shortly.")
        self.assertEqual(_failure(incomplete)["message"],
                         "The local model returned an incomplete answer. Retry shortly.")
        self.assertEqual(_failure(memory)["message"],
                         "The local model ran out of memory. Retry with a shorter request.")
        self.assertEqual(_failure(transient)["message"], "Requested model route is unavailable")
        for reason in ("output_limit", "thinking_exhausted"):
            with self.subTest(reason=reason):
                self.assertEqual(_failure(ProviderUnavailable("private diagnostics", reason=reason))["reason"], reason)
        self.assertNotIn("reason", _failure(ProviderUnavailable("private diagnostics", reason="future_reason")))
        # Operator-action reasons keep their own actionable code.
        offline = ProviderUnavailable("private diagnostics", reason="ollama_offline")
        self.assertEqual(_failure(offline), {
            "code": "ollama_offline", "retryable": True,
            "message": "Ollama is unavailable. Start the local Ollama service and retry."})

    async def generate(self, gateway, **kwargs):
        return await gateway.generate(agent="manager", system="Synthetic.", prompt="Fixture.",
                                      budget=RunBudget(), **kwargs)

    async def test_native_residency_credit_requires_the_window_sent_to_ollama(self):
        sent = []

        def handler(payload):
            sent.append(payload["options"]["num_ctx"])
            return httpx.Response(200, json=native(STRONG))

        # At 21,000 MiB free there is room for a fresh workspace, but
        # not for a different context with only disk-weight credit.
        for window, free, expected in ((4096, 21000, []), (8192, 21000, [8192]), (4096, 35000, [4096])):
            with self.subTest(window=window, available=free):
                sent.clear()
                tag = dict(name=STRONG, size=17000 << 20, capabilities=["completion"],
                           details={"context_length": window})
                loaded = dict(tag, size=31000 << 20, size_vram=31000 << 20, context_length=8192, runner="mlx")
                gateway = make_gateway(handler, available=free, pinned_model=STRONG, installed=[tag],
                                       loaded=[loaded], env={"MODEL_CONTEXT_TOKENS": "8192"})
                gateway.resources.context_limit = 8192
                budget = RunBudget()
                request = dict(agent="manager", prompt="Fixture.", system="Synthetic.", budget=budget,
                               max_output_tokens=64, requirements=RouteRequest("conversation"))
                if expected:
                    await gateway.generate(**request)
                else:
                    with self.assertRaises(ProviderUnavailable) as error:
                        await gateway.generate(**request)
                    self.assertEqual(error.exception.reason, "local_resources")
                self.assertEqual(sent, expected)
                self.assertEqual((budget.calls, budget.reserved_tokens), (len(expected), 0))

    async def test_no_route_reports_the_preflight_rejection_without_dispatch(self):
        catalog = json.dumps([dict(name=LIGHT, capabilities=["conversation"], quality=100, latency_ms=60_000,
                                   memory_mib=4_000, context_tokens=4096, available=True)])
        calls = []

        def handler(payload):
            calls.append(payload["model"])
            return httpx.Response(200, json=native(LIGHT))

        for capability, available, timeout, output, reason in (
            ("reasoning", 45_000, 120, 256, "local_capability"),
            ("conversation", 45_000, 10, 256, "local_deadline"),
            ("conversation", 45_000, 120, 4096, "local_context"),
            ("conversation", 9_000, 120, 256, "local_resources"),
        ):
            with self.subTest(reason=reason):
                gateway = make_gateway(handler, available=available, pinned_model=LIGHT,
                                       env={"MODEL_LOCAL_CATALOG": catalog})
                events = []
                with self.assertRaises(ProviderUnavailable) as error:
                    await gateway.generate(agent="manager", system="Synthetic.", prompt="Fixture.",
                                           budget=RunBudget(timeout_seconds=timeout), max_output_tokens=output,
                                           requirements=RouteRequest(capability), on_route=events.append)
                self.assertEqual(error.exception.reason, reason)
                self.assertEqual(_failure(error.exception)["code"], reason)
                self.assertEqual([(event["phase"], event["failure_reason"], event["dispatched"])
                                  for event in events], [("failed", reason, False)])
                self.assertNotIn("model", events[0])
        self.assertEqual(calls, [])
        gateway = make_gateway(handler, pinned_model=LIGHT, env={"MODEL_LOCAL_CATALOG": catalog})
        result = await gateway.generate(agent="manager", system="Synthetic.", prompt="Fixture.",
                                        budget=RunBudget(timeout_seconds=120), max_output_tokens=256,
                                        requirements=RouteRequest("conversation"))
        self.assertEqual((result.text, calls), ("answer", [LIGHT]))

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

        gateway = make_gateway(handler)
        result = await self.generate(gateway, requirements=RouteRequest("structured"), json_object=True)
        self.assertEqual(seen, [STRONG, LIGHT])
        self.assertEqual(result.routing, ("invalid_output", "quality_fit"))
        self.assertEqual(json.loads(result.text), {"ok": True})
        await self.generate(gateway, requirements=RouteRequest("structured"), json_object=True)
        self.assertEqual(seen, [STRONG, LIGHT, STRONG, LIGHT])

    async def test_provider_context_failure_is_identified_without_publishing_its_payload(self):
        def too_long(_):
            return httpx.Response(400, json={"error": "private prompt: input exceeds the context length"})

        with self.assertRaises(ProviderUnavailable) as rejected:
            await self.generate(make_gateway(too_long), requirements=RouteRequest("analysis"))
        self.assertEqual(rejected.exception.reason, "local_context")
        self.assertNotIn("private prompt", str(rejected.exception))

    async def test_provider_context_failure_selects_a_larger_window_over_higher_ranked_peer(self):
        models, events = [], []
        large_window = "large-window:fixture"
        catalog = [dict(name=model, capabilities=["analysis"], quality=quality, latency_ms=None,
                        context_tokens=context, memory_mib=3000, available=True)
                   for model, quality, context in [(STRONG, 90, 2048), (LIGHT, 80, 2048), (large_window, 70, 4096)]]
        installed = [dict(name=row["name"], size=3_000_000_000, capabilities=["completion"]) for row in catalog]

        def handler(payload):
            model = payload["model"]
            models.append((model, payload["options"]["num_ctx"]))
            if model == STRONG:
                return httpx.Response(413, json={"error": "private prompt"})
            return httpx.Response(200, json=native(model))

        gateway = make_gateway(handler, env={"MODEL_LOCAL_CATALOG": json.dumps(catalog)}, installed=installed)
        generation = await self.generate(gateway, requirements=RouteRequest("analysis"), on_route=events.append)
        self.assertEqual(generation.model, large_window)
        self.assertEqual(models, [(STRONG, 2048), (large_window, 4096)])
        failed, = [event for event in events if event["phase"] == "failed"]
        self.assertEqual((failed["model"], failed["failure_reason"], failed["dispatched"], failed["estimated"]),
                         (STRONG, "local_context", True, True))
        self.assertNotIn("private prompt", json.dumps(events))
        self.assertEqual(events[-1]["fallback_reason"], "local_context")

    async def test_model_discovery_is_bounded_by_the_task_deadline(self):
        gateway = make_gateway(lambda _: self.fail("Expired task dispatched inference"))
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def slow_refresh():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        budget = RunBudget(timeout_seconds=1)
        with patch.object(gateway, "refresh_local_models", slow_refresh):
            with self.assertRaisesRegex(BudgetExceeded, "deadline"):
                await asyncio.wait_for(gateway.generate(
                    agent="manager", system="Synthetic.", prompt="Fixture.", budget=budget,
                    requirements=RouteRequest("analysis")), 2)
            self.assertTrue(started.is_set())
            self.assertTrue(stopped.is_set())
        self.assertEqual(budget.calls, 0)

    async def test_structured_output_limit_skips_same_budget_alternate_and_allows_larger_retry(self):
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
        self.assertEqual(models, [STRONG, STRONG])

    async def test_structured_output_limit_can_use_an_alternate_with_a_larger_output_allowance(self):
        requests = []
        catalog = [dict(name=model, capabilities=["structured"], quality=quality, latency_ms=None,
                        context_tokens=context, memory_mib=3000, available=True)
                   for model, quality, context in [(STRONG, 90, 2048), (LIGHT, 80, 4096)]]

        def handler(payload):
            model = payload["model"]
            requests.append((model, payload["options"]["num_predict"]))
            frame = native(model, '{"ok":true}')
            if model == STRONG:
                frame["done_reason"] = "length"
            return httpx.Response(200, json=frame)

        gateway = make_gateway(handler, env={"MODEL_LOCAL_CATALOG": json.dumps(catalog)})
        generation = await gateway.generate(agent="manager", system="Synthetic.", prompt="a" * 1700,
                                            budget=RunBudget(), requirements=RouteRequest("structured"),
                                            max_output_tokens=512, min_output_tokens=64, json_object=True)
        first, second = requests
        self.assertEqual((first[0], second[0]), (STRONG, LIGHT))
        self.assertLess(first[1], second[1])
        self.assertEqual(generation.model, LIGHT)
        self.assertIn("output_limit", generation.routing)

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
        self.assertIn(goal, initial[1]["content"])
        self.assertIn(goal, retry[1]["content"])
        self.assertIn(history[0]["content"], retry[1]["content"])
        self.assertNotIn(drifted, retry[1]["content"])
        self.assertIn("ענה בעברית טבעית", retry[0]["content"])
        self.assertNotIn("עברית:", retry[1]["content"])

    async def test_direct_hebrew_build_repairs_language_without_changing_pinned_model(self):
        goal = "תבנה מחשבון"
        valid = "הנה מחשבון פשוט בפייתון.\n\n```python\nprint(2 + 3)\n```"
        drifted = "הנה מחשבון: 请输入数字并选择运算。"
        directory = self.enterContext(tempfile.TemporaryDirectory())
        for first, repaired in ((drifted, valid), (valid, None), (drifted, drifted)):
            with self.subTest(first=first, repaired=repaired):
                requests = []

                def handler(payload):
                    requests.append(payload)
                    system, user = (item["content"] for item in payload["messages"])
                    if len(requests) == 1:
                        return httpx.Response(200, json=native(LIGHT, first))
                    self.assertIn("ענה בעברית טבעית", system)
                    self.assertIn("הבקשה המקורית", system)
                    self.assertIn(goal, user)
                    self.assertNotIn(drifted, user)
                    self.assertNotIn("עברית:", user)
                    self.assertEqual(payload.get("format"), "json")
                    self.assertFalse(payload["stream"])
                    return httpx.Response(200, json=native(LIGHT, json.dumps({"answer": repaired})))

                gateway = make_gateway(handler, selection_path=directory, pinned_model=LIGHT)
                self.assertTrue(gateway.native_selection)
                run = AdaptiveRun(AgentRegistry.load(), gateway, None, EngineLimits())
                budget = RunBudget()
                emit = lambda *_: None
                plan = await run.prepare(goal, [], "auto", budget, emit, strength="medium")
                execution = run.execute_step(
                    plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=budget,
                    project="test", run_id="fixture", emit=emit, strength="medium",
                )
                if repaired == drifted:
                    with self.assertRaises(AnswerLanguageError) as failure:
                        await execution
                    self.assertEqual(_failure(failure.exception), {
                        "code": "verification_failed", "reason": "response_language", "retryable": True,
                        "message": "The model could not answer in the requested language",
                    })
                else:
                    self.assertEqual((await execution)["answer"], valid)
                self.assertEqual([request["model"] for request in requests], [LIGHT] * (1 if repaired is None else 2))

    async def test_hebrew_clarification_retries_without_publishing_mixed_language(self):
        goal = ("צריך לתאם פגישה. לא נתתי כתובת. "
                "שאל אותי בעברית שאלה קצרה כדי להשלים את הפרט החסר.")
        valid = "מה כתובת הפגישה?"
        for rejected in ("איפה התางירת מתקיימת?",
                         "מה ה-time או date של הפגישה?"):
            with self.subTest(rejected=rejected):
                drafts = iter((rejected, valid))
                requests, published = [], []

                def handler(payload):
                    requests.append(payload)
                    return httpx.Response(200, json=native(payload["model"], next(drafts)))

                async def publish(fragment):
                    published.append(fragment)

                gateway = make_gateway(handler)
                run = AdaptiveRun(AgentRegistry.load(), gateway, None, EngineLimits())
                budget = RunBudget()
                emit = lambda *_: None
                plan = await run.prepare(goal, [], "direct", budget, emit)
                result = await run.execute_step(
                    plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=budget,
                    project="test", run_id="fixture", emit=emit, on_delta=publish,
                )
                self.assertEqual(result["answer"], valid)
                self.assertEqual(published, [valid])
                self.assertEqual(len(requests), 2)
                self.assertIn(goal, requests[1]["messages"][-1]["content"])
                self.assertNotIn(rejected, requests[1]["messages"][-1]["content"])

    async def test_hebrew_clarification_uses_explicit_missing_date_and_time_without_inference(self):
        goal = ("בבדיקה מקומית מדומה צריך לתאם פגישה. לא נתתי זמן או תאריך. "
                "שאל אותי בעברית שאלה קצרה כדי להשלים את הפרט החסר.")

        def handler(_):
            self.fail("The user explicitly stated that both scheduling details were missing")

        run = AdaptiveRun(AgentRegistry.load(), make_gateway(handler), None, EngineLimits())
        budget = RunBudget()
        emit = lambda *_: None
        plan = await run.prepare(goal, [], "auto", budget, emit)
        result = await run.execute_step(
            plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=budget,
            project="test", run_id="fixture", emit=emit,
        )
        self.assertEqual(result["answer"], "מה התאריך והשעה המתאימים?")
        self.assertIsNone(date_and_time_question(
            "לא נתתי זמן או תאריך. שאל אותי בעברית שאלה קצרה על מיקום הפגישה."
        ))


class SingleMachineGatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.online = True
        self.available_mib = 45_000
        self.details_available = True
        self.show_details = {"capabilities": ["completion", "thinking"]}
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
        self.interrupt_stream = False
        self.exhaust_thinking = False
        self.partial_after_thinking = ""
        self.reply_text = "תשובה"

    def gateway(self, model="", *, pinned_model=None):
        def provider(request):
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": self.models}) if self.online else httpx.Response(503)
            if request.url.path == "/api/ps":
                return httpx.Response(200, json={"models": []}) if self.online else httpx.Response(503)
            if request.url.path == "/api/show":
                self.assertEqual(json.loads(request.content)["model"], self.model)
                return (httpx.Response(200, json=self.show_details)
                        if self.details_available else httpx.Response(503))
            self.assertEqual(request.url.path, "/api/chat")
            payload = json.loads(request.content)
            self.calls.append(payload)
            model = payload["model"]
            frames = [dict(model=model, message={"thinking": "private reasoning"}, done=False),
                      native(model, self.reply_text)]
            if self.interrupt_stream:
                frames = frames[:1]
            if self.exhaust_thinking and payload.get("think"):
                frames = [dict(model=model, message={"thinking": "thought-only", "content": self.partial_after_thinking}, done=True,
                               done_reason="length", eval_count=900, prompt_eval_count=5)]
            if not payload["stream"] and not self.interrupt_stream:
                return httpx.Response(200, json=frames[-1])
            return httpx.Response(200, content="\n".join(map(json.dumps, frames)).encode())

        transport = httpx.MockTransport(provider)
        manager = ResourceManager(
            mode="auto", context_limit=8192, refresh_seconds=0,
            probe=lambda: Hardware("Darwin", "arm64", logical_cores=16, unified_memory=True,
                                   ram_total_mib=65536, ram_available_mib=self.available_mib, thermal="nominal",
                                   gpus=(GPU("fixture", "metal"),)),
            inventory=OllamaInventory("http://127.0.0.1:11434/v1", transport),
        )
        return Gateway.from_env({"MODEL_LOCAL_NAME": model},
                                resources=manager, transport=transport, selection_path=self.directory, pinned_model=pinned_model)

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

    async def test_automatic_inventory_ignores_saved_choice_and_model_name_at_restart(self):
        legacy = Path(self.directory) / "selected-ollama-model"
        legacy.write_text(STRONG + "\n")
        for gateway in (self.gateway(LIGHT), self.gateway(STRONG)):
            await gateway.refresh_hardware()
            status = gateway.ollama_status()
            self.assertTrue(status["service_ready"])
            self.assertTrue(status["selected_available"])
            self.assertFalse(status["inference_verified"])
            self.assertEqual(status["selection_mode"], "auto")
            self.assertEqual(status["installed"], (self.model, LIGHT, STRONG))
            self.assertEqual(status["available"], [self.model, LIGHT, STRONG])
            result = await self.ask(gateway, requirements=RouteRequest("conversation", prefer_quality=False))
            self.assertEqual(result.model, self.model)
            self.assertEqual(self.calls[-1]["options"]["num_ctx"], 4096)
            self.assertIs(self.calls[-1]["think"], False)
            self.assertFalse(gateway.ollama_status()["inference_verified"])
        self.assertEqual(legacy.read_text(), STRONG + "\n")

    async def test_instance_pin_does_not_substitute_after_removal(self):
        gateway = self.gateway(pinned_model=self.model)
        self.assertEqual((await self.ask(gateway)).model, self.model)
        self.models = [row for row in self.models if row["name"] != self.model]
        self.calls.clear()
        with self.assertRaises(ProviderUnavailable) as missing:
            await self.ask(gateway)
        self.assertEqual(missing.exception.reason, "model_not_installed")
        self.assertFalse(self.calls)
        self.assertEqual((await self.ask(self.gateway())).model, STRONG)

    async def test_automatic_selection_routes_by_capability_and_respects_a_scoped_pin(self):
        gateway = self.gateway(LIGHT)
        light = RouteRequest("conversation", prefer_quality=False)
        deep = RouteRequest("analysis", reasoning=True)
        self.assertEqual((await self.ask(gateway, requirements=light)).model, self.model)
        result = await self.ask(gateway, requirements=deep, max_output_tokens=900)
        self.assertEqual((result.model, result.routing), (STRONG, ("quality_fit",)))
        self.assertTrue(self.calls[-1]["think"])
        with gateway.pin_runtime_model(LIGHT):
            pinned = await self.ask(gateway, requirements=deep)
        self.assertEqual((pinned.model, pinned.routing), (LIGHT, ("pinned_model",)))
        self.assertEqual((await self.ask(gateway, requirements=deep)).model, STRONG)

    async def test_automatic_selection_reports_offline_and_never_dispatches_an_unverified_model(self):
        gateway = self.gateway("auto")
        self.online = False
        with self.assertRaises(ProviderUnavailable) as offline:
            await self.ask(gateway)
        self.assertEqual(offline.exception.reason, "ollama_offline")
        self.online = True
        self.details_available = False
        self.models = [row for row in self.models if row["name"] not in {LIGHT, STRONG}]
        with self.assertRaises(ProviderUnavailable) as missing:
            await self.ask(gateway)
        self.assertEqual(missing.exception.reason, "model_not_installed")
        self.assertFalse(gateway.ollama_status()["selected_available"])
        self.assertFalse(self.calls)

    async def test_show_context_and_capabilities_expire_when_the_local_tag_changes(self):
        tag = self.models[0]
        tag.pop("details")
        tag["digest"] = "1" * 64
        self.show_details["model_info"] = {"general.architecture": "new_arch", "new_arch.context_length": 1024,
                                           "unrelated.context_length": 8192}
        gateway = self.gateway(pinned_model=self.model)
        self.assertEqual(await gateway.verify_runtime_model(), (self.model, 1024))
        with self.assertRaises(ProviderUnavailable) as rejected:
            await self.ask(gateway, max_output_tokens=1200, min_output_tokens=1100)
        self.assertEqual(rejected.exception.reason, "local_context")
        self.assertFalse(self.calls)
        await self.ask(gateway)
        self.assertEqual(self.calls[-1]["options"]["num_ctx"], 1024)
        self.assertIs(self.calls[-1]["truncate"], False)
        self.assertIs(self.calls[-1]["shift"], False)

        tag["digest"] = "2" * 64
        self.show_details["capabilities"] = ["embedding"]
        self.assertIsNone(await gateway.verify_runtime_model())
        with self.assertRaises(ProviderUnavailable) as embedding:
            await self.ask(gateway)
        self.assertEqual(embedding.exception.reason, "model_not_installed")
        self.assertEqual(len(self.calls), 1)

    async def test_runtime_pin_verifies_current_selection_capabilities(self):
        self.details_available = False
        gateway = self.gateway(pinned_model=self.model)
        self.assertIsNone(await gateway.verify_runtime_model())
        with self.assertRaisesRegex(ProviderUnavailable, "confirm"):
            await self.ask(gateway)
        self.assertFalse(self.calls)
        self.details_available = True
        gateway = self.gateway(pinned_model=self.model)
        self.assertEqual(await gateway.verify_runtime_model(), (self.model, 4096))
        self.assertEqual(await gateway.verify_runtime_model(STRONG), (STRONG, 8192))
        self.assertEqual(await gateway.verify_runtime_model(LIGHT), (LIGHT, 8192))

    async def test_missing_pinned_model_stays_missing_and_auto_recovers_when_service_returns(self):
        gateway = self.gateway(pinned_model="missing:latest")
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
        result = await self.ask(self.gateway())
        self.assertEqual(result.model, STRONG)
        self.assertEqual([call["model"] for call in self.calls], [STRONG])

    async def test_thinking_progress_and_incomplete_stream(self):
        tracked = []

        async def publish(fragment):
            tracked.append(fragment)

        gateway = self.gateway(pinned_model=STRONG)
        self.interrupt_stream = True
        options = dict(requirements=RouteRequest("analysis"), max_output_tokens=900,
                       on_status=self.stages.append, on_delta=publish)
        with self.assertRaises(ProviderUnavailable):
            await self.ask(gateway, **options)
        self.assertFalse(gateway.ollama_status()["inference_verified"])
        self.assertEqual(tracked, [])
        self.assertTrue(self.calls[-1]["think"])
        self.interrupt_stream = False
        self.stages.clear()
        self.assertEqual((await self.ask(gateway, **options)).text, "תשובה")
        self.assertEqual(tracked, ["תשובה"])
        self.assertEqual(self.stages, ["model_queued", "model_loading", "model_thinking", "model_generating"])

    async def test_thinking_budget_retries_with_same_model_and_counts_both_receipts(self):
        gateway = self.gateway(pinned_model=STRONG)
        self.exhaust_thinking = True
        budget = RunBudget()
        events = []
        answer = await gateway.generate(agent="manager", system="Respond naturally.", prompt="שלום", budget=budget,
                                        requirements=RouteRequest("analysis"), max_output_tokens=900,
                                        on_route=events.append)
        self.assertEqual(answer.text, "תשובה")
        self.assertEqual(answer.routing, ("pinned_model", "thinking_exhausted"))
        self.assertEqual([(call["model"], call["think"]) for call in self.calls],
                         [(STRONG, True), (STRONG, False)])
        usage = budget.snapshot()
        self.assertEqual(usage["calls"], 2)
        self.assertEqual(usage["uncertain_calls"], 0)
        self.assertEqual((usage["input_tokens"], usage["output_tokens"]), (10, 903))
        self.assertEqual(usage["provider_usage"], {"measured_calls": 2, "unmeasured_calls": 0,
                                                  "input_tokens": 10, "output_tokens": 903,
                                                  "duration_calls": 0, "elapsed_ms": 0})
        failed, = [event for event in events if event["phase"] == "failed"]
        self.assertEqual(failed.get("response_model"), STRONG)
        self.assertEqual((failed["model"], failed["failure_reason"], failed["dispatched"], failed["estimated"],
                          failed["input_tokens"], failed["output_tokens"], failed["reasoning_applied"]),
                         (STRONG, "thinking_exhausted", True, False, 5, 900, "on"))
        self.assertEqual((events[-1]["phase"], events[-1]["fallback_reason"], events[-1]["reasoning_applied"]),
                         ("dispatch", "thinking_exhausted", "none"))

    async def test_runtime_pin_requires_the_approved_digest_before_first_dispatch(self):
        from models import ProviderIdentityError

        tag = self.models[0]
        gateway = self.gateway(pinned_model=self.model)
        with gateway.pin_runtime_model(self.model, digest="sha256:" + "1" * 64):
            for observed in (None, "2" * 64):
                tag["digest"] = observed
                events = []
                budget = RunBudget()
                with self.subTest(digest=observed), self.assertRaises(ProviderIdentityError):
                    await gateway.generate(agent="manager", system="Reply.", prompt="שלום", budget=budget,
                                           requirements=RouteRequest("analysis"), on_route=events.append)
                self.assertEqual(budget.snapshot()["calls"], 0)
                self.assertEqual(events[-1]["failure_reason"], "model_identity")
                self.assertFalse(events[-1]["dispatched"])
                self.assertEqual(gateway.resources.describe()["active"], 0)
                self.assertFalse(self.calls)
            tag["digest"] = "1" * 64
            self.assertEqual((await self.ask(gateway)).model, self.model)
        tag["digest"] = "2" * 64
        self.assertEqual((await self.ask(gateway)).model, self.model)
        self.assertEqual(len(self.calls), 2)

    async def test_replaced_model_is_not_dispatched_again_after_thinking_retry(self):
        tag = self.models[0]
        tag["digest"] = "1" * 64
        gateway = self.gateway(pinned_model=self.model)
        self.exhaust_thinking = True
        budget = RunBudget()
        events = []

        def track(event):
            events.append(event)
            if event.get("failure_reason") == "thinking_exhausted":
                tag["digest"] = "2" * 64

        with self.assertRaises(ProviderUnavailable) as rejected:
            await gateway.generate(agent="manager", system="Respond naturally.", prompt="שלום", budget=budget,
                                   requirements=RouteRequest("analysis"), max_output_tokens=900, on_route=track)
        self.assertEqual(rejected.exception.reason, "model_not_installed")
        self.assertEqual([(call["model"], call["think"]) for call in self.calls], [(self.model, True)])
        self.assertEqual(budget.snapshot()["calls"], 1)
        self.assertEqual((events[-1]["phase"], events[-1]["failure_reason"], events[-1]["dispatched"]),
                         ("failed", "model_not_installed", False))

    async def test_thinking_retry_rechecks_live_resources_before_redispatch(self):
        gateway = self.gateway(pinned_model=STRONG)
        self.exhaust_thinking = True
        events = []

        def track(event):
            events.append(event)
            if event.get("failure_reason") == "thinking_exhausted":
                self.available_mib = 9000

        with self.assertRaises(ProviderUnavailable) as rejected:
            await self.ask(gateway, requirements=RouteRequest("analysis"),
                           max_output_tokens=900, on_route=track)
        self.assertEqual(rejected.exception.reason, "local_resources")
        self.assertEqual([call["model"] for call in self.calls], [STRONG])
        self.assertEqual([(row["failure_reason"], row["dispatched"]) for row in events if row["phase"] == "failed"],
                         [("thinking_exhausted", True), ("local_resources", False)])
        self.assertEqual(gateway.resources.describe()["active"], 0)

    async def test_replaced_queued_tag_cannot_run_under_the_old_model_identity(self):
        tag = self.models[0]
        tag["digest"] = "1" * 64
        gateway = self.gateway(pinned_model=self.model)
        events = []

        def track(event):
            events.append(event)
            if event["phase"] == "queued":
                tag["digest"] = "2" * 64

        with self.assertRaises(ProviderUnavailable) as rejected:
            await self.ask(gateway, requirements=RouteRequest("analysis"), on_route=track)
        self.assertEqual(rejected.exception.reason, "model_not_installed")
        self.assertEqual(self.calls, [])
        self.assertEqual((events[-1]["phase"], events[-1]["failure_reason"], events[-1]["dispatched"]),
                         ("failed", "model_not_installed", False))
        generation = await self.ask(gateway, requirements=RouteRequest("analysis"))
        self.assertEqual(generation.model, self.model)

    async def test_shared_ollama_outage_during_resource_admission_stops_routing(self):
        gateway = self.gateway()
        events = []

        def track(event):
            events.append(event)
            if event["phase"] == "queued":
                self.online = False

        with self.assertRaises(ProviderUnavailable) as rejected:
            await self.ask(gateway, requirements=RouteRequest("analysis"), on_route=track)
        self.assertEqual(rejected.exception.reason, "ollama_offline")
        self.assertEqual(self.calls, [])
        self.assertEqual([event["phase"] for event in events], ["planned", "queued", "failed"])
        self.assertFalse(events[-1]["dispatched"])

    async def test_resource_loss_after_route_selection_is_reported_at_admission(self):
        gateway = self.gateway(pinned_model=self.model)
        events = []

        def track(event):
            events.append(event)
            if event["phase"] == "queued":
                self.available_mib = 9_000

        with self.assertRaises(ProviderUnavailable) as rejected:
            await self.ask(gateway, requirements=RouteRequest("analysis"), on_route=track)
        self.assertEqual(rejected.exception.reason, "local_resources")
        self.assertEqual(self.calls, [])
        self.assertEqual([event["phase"] for event in events], ["planned", "queued", "failed"])
        failed = events[-1]
        self.assertEqual((failed["model"], failed["failure_reason"], failed["dispatched"]),
                         (self.model, "local_resources", False))

    async def test_incomplete_structured_answer_after_thinking_retries_without_thinking(self):
        gateway = self.gateway(pinned_model=STRONG)
        self.exhaust_thinking = True
        self.partial_after_thinking = '{"answer":'
        self.reply_text = '{"answer":"ready"}'
        generation = await self.ask(gateway, requirements=RouteRequest("structured", reasoning=True),
                                    max_output_tokens=900, json_object=True)
        self.assertEqual(generation.text, self.reply_text)
        self.assertEqual(generation.routing, ("pinned_model", "thinking_exhausted"))
        self.assertEqual([(call["model"], call["think"]) for call in self.calls], [(STRONG, True), (STRONG, False)])

        self.calls.clear()
        fragments = []

        async def publish(fragment):
            fragments.append(fragment)

        generation = await self.ask(gateway, requirements=RouteRequest("analysis", reasoning=True),
                                    max_output_tokens=900, on_delta=publish)
        self.assertTrue(generation.truncated)
        self.assertEqual(fragments, [self.partial_after_thinking])
        self.assertEqual(len(self.calls), 1)

    async def test_structured_calls_can_request_reasoning_with_room_for_the_result(self):
        gateway = self.gateway(pinned_model=STRONG)
        self.reply_text = '{"answer":"ready"}'
        for output, reasoning, expected in ((900, True, True), (300, True, False), (900, None, False)):
            result = await self.ask(gateway, requirements=RouteRequest("structured", reasoning=reasoning),
                                    max_output_tokens=output, json_object=True)
            self.assertEqual(json.loads(result.text), {"answer": "ready"})
            self.assertIs(self.calls[-1]["think"], expected)

    async def test_structured_retry_reuses_only_matching_in_run_budget_evidence(self):
        self.models[0]["digest"] = "1" * 64
        self.show_details["thinking"] = {"values": [False, "low", "medium", "high"], "default": "medium"}
        gateway = self.gateway(pinned_model=self.model)
        budget = RunBudget(max_tokens=48000)
        self.exhaust_thinking = True
        self.reply_text = '{"action":"verify"}'

        async def ask(ledger=budget, action="repair", strength="medium", output=900):
            request = RouteRequest("structured", domain="software", requires_structured=True, action=action,
                                   strength=strength, complexity="complex")
            return await gateway.generate(agent="manager", system="Return one action", prompt="Inspect the result",
                                          budget=ledger, requirements=request, json_object=True, max_output_tokens=output)

        await ask()
        self.assertEqual([r["think"] for r in self.calls], ["low", False])
        repeat = await ask()
        self.assertEqual([r["think"] for r in self.calls], ["low", False, False])
        self.assertEqual((budget.calls, repeat.reasoning_requested, repeat.reasoning_applied), (3, "low", "none"))
        self.assertIn("reasoning_budget", repeat.routing)
        self.exhaust_thinking = False
        await ask(action="review")
        await ask(output=1800)
        await ask(strength="deep", output=1800)
        await ask(RunBudget())
        self.assertEqual([r["think"] for r in self.calls[3:]], ["low", "low", "medium", "low"])

        from types import SimpleNamespace
        from orchestration.repository_agent import _CallBudget

        limits = {"model_calls": 9}
        state = {"stage": "act", "strategy": "reviewed", "model_calls": 8, "limits": limits}
        cursor = SimpleNamespace(s=state, budget=budget, user_context=[])
        await ask(_CallBudget(cursor), output=1800)
        state["model_calls"] = 7
        await ask(_CallBudget(cursor), output=1800)
        self.assertEqual([r["think"] for r in self.calls[-2:]], [False, "low"])
        self.assertEqual(limits, {"model_calls": 9})

    async def test_depth_reaches_advertised_wire_controls_and_records_actual_receipt(self):
        tag = self.models[0]
        tag["digest"] = "1" * 64
        self.show_details["thinking"] = {"values": [False, "low", "medium", "high"], "default": "medium"}
        gateway = self.gateway(pinned_model=self.model)
        for depth, control in zip(("instant", "weak", "medium", "deep", "strong"),
                                  (False, "low", "low", "medium", "high"), strict=True):
            with self.subTest(depth=depth):
                events = []
                requirement = RouteRequest("analysis", strength=depth, action="review", complexity="complex")
                generation = await self.ask(gateway, requirements=requirement, max_output_tokens=1800,
                                            on_route=events.append)
                self.assertIs(type(self.calls[-1]["think"]), type(control))
                self.assertEqual(self.calls[-1]["think"], control)
                expected = control or "none"
                self.assertEqual((generation.reasoning_requested, generation.reasoning_applied), (expected, expected))
                self.assertIs(generation.reasoning_observed, False)
                self.assertEqual([event["phase"] for event in events], ["planned", "queued", "loading", "dispatch"])
                self.assertTrue(all(event["strength"] == depth and event["model"] == self.model for event in events))

    async def test_limited_budget_and_boolean_controls_do_not_claim_requested_depth(self):
        gateway = self.gateway(pinned_model=STRONG)
        weak = RouteRequest("analysis", strength="weak", complexity="complex")
        result = await self.ask(gateway, requirements=weak, max_output_tokens=2000)
        self.assertEqual((result.reasoning_requested, result.reasoning_applied), ("low", "none"))
        self.assertIn("reasoning_boolean_budget", result.routing)
        strong = RouteRequest("analysis", strength="strong", complexity="complex")
        result = await self.ask(gateway, requirements=strong, max_output_tokens=2000)
        self.assertEqual((result.reasoning_requested, result.reasoning_applied), ("high", "on"))
        self.assertIn("reasoning_boolean_only", result.routing)

    async def test_new_model_uses_technical_capabilities_without_claiming_domain_expertise(self):
        self.models = [self.models[0]]
        gateway = self.gateway()
        requirement = RouteRequest("coding", strength="deep", domain="software", action="implementation",
                                   complexity="complex", requires_structured=True)
        self.reply_text = '{"answer":"ready"}'
        result = await self.ask(gateway, requirements=requirement)
        self.assertEqual(result.model, self.model)
        profile = gateway.describe()["local_catalog"][-1]
        self.assertEqual(profile["name"], self.model)
        self.assertEqual(profile["capabilities"], ["conversation", "structured"])
        self.assertEqual(profile["engine_capabilities"], ["completion", "thinking"])
        self.assertIsNone(profile["quality"])
        self.assertIsNone(profile["latency_ms"])

    async def test_failed_provider_attempt_that_exceeds_reservation_prevents_retry(self):
        gateway = self.gateway(pinned_model=STRONG)
        self.exhaust_thinking = True
        budget = RunBudget()
        with self.assertRaisesRegex(BudgetExceeded, "reserved allowance"):
            await gateway.generate(agent="manager", system="Respond naturally.", prompt="שלום",
                                   budget=budget, requirements=RouteRequest("analysis"), max_output_tokens=800)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(budget.snapshot()["provider_usage"]["output_tokens"], 900)
        self.assertEqual(budget.snapshot()["output_tokens"], 900)

    async def test_local_inventory_api_is_read_only_and_requires_workbench_access(self):
        gateway = self.gateway()
        roles = {role: secrets.token_urlsafe(32) for role in ("admin", "operator", "viewer")}
        env = {role.upper() + "_TOKEN": key for role, key in roles.items()}
        env.update(DATA_DIR=self.directory)
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            app = create_app(env)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                path = "/api/local-models"

                def auth(role):
                    return {"Authorization": "Bearer " + roles[role]}

                viewer = await client.get(path, headers=auth("viewer"))
                self.assertEqual(viewer.status_code, 403)
                status = await client.get(path, headers=auth("operator"))
                self.assertEqual(status.status_code, 200)
                self.assertEqual(status.json()["selection_mode"], "auto")
                self.assertFalse(status.json()["inference_verified"])
                for role in ("operator", "admin"):
                    update = await client.put(path, headers=auth(role), json={"model": LIGHT})
                    self.assertEqual(update.status_code, 405)
                self.assertTrue(gateway.auto_selection)

    async def test_single_machine_rejects_other_providers(self):
        for overrides in ({"MODEL_PROVIDER": "external"}, {"MODEL_FALLBACK": "mock"},
                          {"MODEL_ROUTES": '{"manager":"external"}'},
                          {"MODEL_LOCAL_SERVICE": "ollama", "MODEL_LOCAL_URL": "http://ollama:11434/v1"}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                Gateway.from_env(overrides)
        with self.assertRaisesRegex(ValueError, "loopback"):
            Gateway.from_env({"MODEL_LOCAL_URL": "https://example.invalid/v1"})


class LocalModelBoundaryTests(unittest.IsolatedAsyncioTestCase):
    """Exercise the real HTTP adapter with scripted local replies and synthetic machine identity."""

    def setUp(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        self.calls = []
        self.tags = [{"name": "fixture:small", "size": 128 * 1024**2, "digest": "1" * 64,
                      "capabilities": ["completion"]},
                     {"name": "fixture:large", "size": 256 * 1024**2, "digest": "2" * 64,
                      "capabilities": ["completion"]},
                     {"name": "remote:latest", "size": 1, "remote_host": "example.invalid"}]
        calls, tags = self.calls, self.tags

        class Endpoint(BaseHTTPRequestHandler):
            def send_json(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode() + b"\n")

            def do_GET(self):
                if self.path in ("/api/tags", "/api/ps"):
                    self.send_json({"models": tags if self.path == "/api/tags" else []})
                else:
                    self.send_error(404)

            def do_POST(self):
                if self.path != "/api/chat":
                    self.send_error(404)
                    return
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(data["model"])
                text = json.dumps({"summary": "Fixture summary", "findings": ["Recorded"], "limitations": []})
                self.send_json(native(data["model"], text))

            def log_message(self, *_):
                pass

        http = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Endpoint))
        worker = Thread(target=http.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(http.shutdown)
        self.env = {"MODEL_LOCAL_URL": f"http://127.0.0.1:{http.server_port}/v1", "MODEL_LOCAL_ENGINE": "ollama",
                    "DATA_DIR": self.enterContext(tempfile.TemporaryDirectory()),
                    **{role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}}
        self.hardware = Hardware("Linux", "x86_64", cpu="fixture", logical_cores=8, ram_total_mib=32768,
                                 ram_available_mib=24000, pressure="normal", thermal="nominal", power="ac")
        self.enterContext(patch("models.resources.NativeHardwareProbe", return_value=lambda: self.hardware))

    async def serve(self, overrides=None, *, pinned_model=None):
        app = create_app({**self.env, **(overrides or {})}, pinned_model=pinned_model)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        client = await self.enterAsyncContext(httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                        base_url="http://relay.test", headers={"Authorization": "Bearer " + self.env["ADMIN_TOKEN"]}))
        return app, client

    async def exercise_ordinary_role_routes(self, app, client):
        job = (await client.post("/api/tasks", json={"prompt": "Review the record", "workers": ["research"]})).raise_for_status().json()
        async with asyncio.timeout(6):
            while True:
                row = (await client.get("/api/tasks/" + job["id"])).raise_for_status().json()
                if row["status"] not in ("running", "queued"):
                    break
                await asyncio.sleep(.02)
        self.assertEqual(row["status"], "completed", row["error"])
        self.assertEqual(set(self.calls), {"fixture:small"})
        self.assertFalse(app.state.engine.gateway.uses_injected_transport)

    async def test_managed_application_preserves_transport_on_rejected_design_and_repair(self):
        from scripts.accept_repository_model import observe_run, repository_api

        # The loopback endpoint returns a summary, never a valid app descriptor.
        # Its failed run still needs a complete, attributable call history.
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        async with repository_api(root, None, self.env, pinned_model="fixture:small") as client:
            base = "/api/projects/default/conversations"
            chat = (await client.post(base, json={"title": "Managed"})).raise_for_status().json()
            url = base + "/" + chat["id"]
            job = (await client.post(url + "/messages", json={
                "mode": "application", "prompt": "Create a managed inventory."
            })).raise_for_status().json()
            row, events = await observe_run(client, url + "/runs/" + job["id"], timeout=15)
        self.assertEqual((row["strategy"], row["status"]), ("application", "failed"))
        terminal = [e["detail"] for e in events if e["kind"] == "model.call"]
        self.assertEqual([e["action"] for e in terminal], ["plan", "repair"])
        self.assertEqual(self.calls, ["fixture:small", "fixture:small"])
        for call in terminal:
            self.assertEqual((call["transport"], call["simulated"]), ("local", False))
            self.assertEqual((call["model"], call["response_model"]), ("fixture:small", "fixture:small"))
            self.assertEqual(call["inventory_digest"], "1" * 64)

    async def study_client(self, settings=None, *, pinned_model=None):
        from backend.local_learning import LocalLearning

        revision = "a" * 40
        self.enterContext(patch("backend.runtime_policy.clean_revision", return_value=revision))
        self.enterContext(patch("lab.learning.host.clean_revision", return_value=revision))
        self.enterContext(patch("backend.local_learning.os.getloadavg", return_value=(0, 0, 0)))
        self.enterContext(patch.object(LocalLearning, "quiet_seconds", 0))
        return await self.serve(settings, pinned_model=pinned_model)

    async def test_idle_learning_pins_one_of_multiple_installed_models(self):
        app, client = await self.study_client(pinned_model="fixture:large")
        status = (await client.get("/api/local-models")).raise_for_status().json()
        self.assertEqual(status["installed"], ["fixture:small", "fixture:large"])
        self.assertEqual(status["selection_mode"], "auto")
        self.assertEqual(await app.state.learning.gateway.verify_runtime_model(), ("fixture:large", 8192))
        await self.exercise_learning_pin(client, self.tags[1])

    async def test_auto_routing_and_local_learning_share_the_same_host(self):
        app, client = await self.study_client({"MODEL_LOCAL_MODELS": '{"research":"fixture:large","manager":"fixture:small"}'})
        await self.exercise_ordinary_role_routes(app, client)
        self.calls.clear()
        await self.exercise_learning_pin(client, self.tags[0])
        await self.exercise_ordinary_role_routes(app, client)

    async def test_normal_chat_attributes_loopback_http_to_the_automatic_model(self):
        from scripts import accept_local_execution as gate

        _, client = await self.serve({"MODEL_LOCAL_NAME": "fixture:large"})
        base = "/api/projects/default/conversations"
        chat = (await client.post(base, json={"title": "Local transport"})).raise_for_status().json()
        endpoint = f"{base}/{chat['id']}"
        run = (await client.post(endpoint + "/messages", json={
            "prompt": "Write a short greeting.", "mode": "direct",
        })).raise_for_status().json()
        row, events = await gate.repository.observe_run(client, f"{endpoint}/runs/{run['id']}", timeout=5)

        self.assertEqual(self.calls, ["fixture:small"])
        self.assertEqual(row["status"], "completed", row["error"])
        self.assertEqual(gate.provenance(row, events, "fixture:small"), {"confirmed_model_events": 1})
        call, = [event["detail"] for event in events if event["kind"] == "model.call"]
        dispatch, = [event["detail"] for event in events
                     if event["kind"] == "model.route" and event["detail"]["phase"] == "dispatch"]
        self.assertEqual(call["response_model"], self.calls[0])
        self.assertNotIn("response_model", dispatch)
        for detail in (call, dispatch):
            self.assertEqual((detail["model"], detail["inventory_digest"]), ("fixture:small", "1" * 64))
            self.assertEqual((detail["context_tokens"], detail["profile_evidence"]), (8192, "uncatalogued"))
            self.assertIs(detail["resident_before_dispatch"], False)
            self.assertGreaterEqual(detail["resource_wait_ms"], 0)

    async def test_reviewer_protocol_failures_change_only_the_comparable_review_route(self):
        from dataclasses import replace
        from types import SimpleNamespace
        from orchestration.answer_review import GROUNDING
        from orchestration.model_requirements import action_route

        gateway = Gateway.from_env(self.env)
        runner = AdaptiveRun(AgentRegistry.load(), gateway, None, EngineLimits())
        goal = "Read this record and check the outcome."
        route = action_route("structured", goal, action="review", strength="medium", complexity="complex",
                             reasoning=False, structured=True)

        async def call(request=route):
            return await gateway.generate(agent="manager", system="Check the outcome", prompt=goal,
                                          requirements=request, budget=RunBudget())

        first = await call()
        for altered in (dict(truncated=True), dict(simulated=True), dict(estimated=True),
                        dict(inventory_digest="4" * 64), dict(response_model="fixture:unexpected")):
            sample = replace(first, **altered)
            gateway.record_verified_outcome(sample, passed=False)
            gateway.record_proposal_validation(sample, accepted=False)
        self.assertIsNone(gateway._evidence.quality(first.evidence_key))
        self.assertIsNone(gateway._evidence.acceptance(first.evidence_key))

        # The loopback peer sends valid JSON of the wrong schema. It cannot
        # gain or lose factual credit by agreeing with the candidate.
        for _ in range(5):
            result = await runner._assess(SimpleNamespace(id="answer"), [GROUNDING], goal,
                                          "A sample conclusion", RunBudget(), lambda *_: None,
                                          history=[], sources=[], replies=[], strength="medium")
            self.assertFalse(result.verdicts)
            self.assertEqual(self.calls[-1], "fixture:small")
        self.assertEqual(gateway._evidence.acceptance(first.evidence_key), 0)
        self.assertIsNone(gateway._evidence.quality(first.evidence_key))
        self.assertEqual((await call()).model, "fixture:large")
        for request in (replace(route, action="answer"), replace(route, language="he"),
                        replace(route, strength="deep")):
            self.assertEqual((await call(request)).model, "fixture:small")

    async def test_validated_proposals_have_separate_digest_and_protocol_scoped_history(self):
        # Both peers can produce JSON. Only one has a history of rejected
        # proposals. The endpoint runs locally and returns scripted responses.
        from dataclasses import replace
        from orchestration.engineering import Design, EngineeringRun, EngineeringStep
        from orchestration.reports import InvalidReport

        self.tags.insert(2, {"name": "fixture:new", "size": 512 * 1024**2, "digest": "3" * 64,
                             "capabilities": ["completion"]})
        gateway = Gateway.from_env(self.env)
        runner = EngineeringRun(None, gateway, AgentRegistry.load())
        step = EngineeringStep("design", "software_engineer", "Synthetic", (), (), "medium", "Synthetic")
        route = runner._route(step, structured=True)

        async def draft(request=route, **extra):
            return await gateway.generate(agent="fixture", system="Return a proposal", prompt="Synthetic",
                                          requirements=request, budget=RunBudget(), **extra)

        result = await draft()
        for _ in range(5):
            with self.assertRaisesRegex(InvalidReport, "did not return a valid proposal"):
                await runner._model(step, "Design", {}, Design, 256, RunBudget(), lambda *_: None,
                                    minimum=64, attempts=1, validate=lambda value: value)
            self.assertEqual(self.calls[-1], "fixture:small")
        self.assertEqual(gateway._evidence.acceptance(result.evidence_key), 0)
        self.assertIsNone(gateway._evidence.quality(result.evidence_key))
        self.assertEqual((await draft()).model, "fixture:large")
        for variant in (replace(route, language="he"), replace(route, action="repair"),
                        replace(route, strength="strong")):
            self.assertEqual((await draft(variant)).model, "fixture:small")
        self.assertEqual((await draft(response_schema={"type": "object"})).model, "fixture:small")
        with gateway.pin_runtime_model("fixture:large"):
            self.assertIsNone((await draft()).evidence_key)
        # A third peer without observations cannot disable verified outcomes.
        # A known behavioral success takes precedence over structural evidence.
        for _ in range(5):
            gateway._evidence.verify(result.evidence_key, True)
        self.assertEqual((await draft()).model, "fixture:small")
        self.tags[0]["digest"] = "4" * 64
        gateway.resources._refresh_seconds = 0
        new = await draft()
        self.assertEqual(new.inventory_digest, "4" * 64)
        self.assertIsNone(gateway._evidence.acceptance(new.evidence_key))
        self.assertIsNone(gateway._evidence.quality(new.evidence_key))

    async def test_unknown_peer_preserves_measured_order_and_retry_skips_a_duplicate_digest(self):
        self.tags.insert(2, {"name": "fixture:new", "size": 512 * 1024**2, "digest": "3" * 64,
                             "capabilities": ["completion"]})
        gateway = Gateway.from_env(self.env)
        await gateway.refresh_hardware()
        route = RouteRequest("conversation", strength="medium", complexity="routine")
        for name, duration in (("fixture:small", 900), ("fixture:large", 100)):
            profile = gateway._installed_profile(name)
            key = gateway._evidence_key(profile, route, None)
            for _ in range(3):
                gateway._evidence.observe(key, Generation("{}", "local", name, 4, 128, 0, duration, False, False,
                                          provider_ms={"load": 100, "eval": duration}, resident_before_dispatch=False))

        async def ask(**options):
            return await gateway.generate(agent="fixture", system="Reply", prompt="Synthetic",
                                          requirements=route, budget=RunBudget(), **options)

        self.assertEqual((await ask()).model, "fixture:large")
        self.tags[0]["digest"] = self.tags[1]["digest"]
        gateway.resources._refresh_seconds = 0
        self.assertEqual((await ask(strengthen_after="fixture:large")).model, "fixture:new")

    async def test_catalog_pin_requires_an_installed_compatible_chat_profile(self):
        def profile(name):
            return {"name": name, "context_tokens": 4096, "capabilities": ["conversation", "analysis"],
                    "memory_mib": 500, "available": True, "quality": 4, "latency_ms": 2}
        catalog = json.dumps([profile("fixture:large"), profile("fixture:small")])
        app, _ = await self.serve({"MODEL_LOCAL_CATALOG": catalog, "MODEL_LOCAL_NAME": "fixture:large"})
        gateway = app.state.learning.gateway
        self.assertEqual(await gateway.verify_runtime_model("fixture:large"), ("fixture:large", 4096))
        self.tags[1]["remote_host"] = "example.invalid"
        gateway.resources._refresh_seconds = 0
        self.assertIsNone(await gateway.verify_runtime_model("fixture:large"))
        self.assertFalse(self.calls)

    async def exercise_learning_pin(self, client, tag):
        path = "/api/projects/default/learning"
        (await client.patch(path, json={"enabled": True, "daily_tokens": 24_000})).raise_for_status()
        async with asyncio.timeout(8):
            while True:
                result = (await client.get(path)).raise_for_status().json()
                studies = result["experiments"]
                if studies and studies[0]["completed_steps"] >= 1:
                    break
                await asyncio.sleep(.03)
        self.assertEqual(studies[0]["model_digest"], "sha256:" + tag["digest"])
        self.assertEqual(set(self.calls), {tag["name"]})
        (await client.patch(path, json={"enabled": False, "daily_tokens": 24_000})).raise_for_status()
        self.calls.clear()

"""Injected Ollama controls for action fit, continuity and fallback boundaries."""

import json
import unittest
from dataclasses import replace

import httpx

from agents import AgentRegistry
from backend.schemas import ConversationMessage
from backend.strategy_routing import select_strategy
from models import Generation, ProviderUnavailable, RunBudget, ToolSpec
from models.providers import ProviderIdentityError
from models.routing import RouteRequest
from models.route_evidence import RouteEvidence
from orchestration.adaptive import AdaptiveRun
from orchestration.capacity import JobCapacity
from orchestration.model_requirements import action_route, referenced_goal
from orchestration.planning import EngineLimits
from tests.test_adaptive_gateway import make_gateway, native


def profile(name, **overrides):
    return {"name": name, "capabilities": ["conversation", "structured", "coding"],
            "quality": None, "latency_ms": None, "memory_mib": 3000, "context_tokens": 4096,
            "available": True, "priority": 28, "evidence": "estimate", **overrides}


REPAIR = RouteRequest("structured", domain="software", action="repair", strength="medium",
                      complexity="complex", requires_structured=True)


class ActionRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        self.events = []
        self.small = profile("fixture:light")
        self.specialist = profile("fixture:expert", priority=32, memory_mib=8_000)

    def serve(self, *rows, warm=None, reply=None, features=None, desktop=False):
        def handler(payload):
            self.calls.append(payload)
            return httpx.Response(200, json=reply(payload) if reply else native(payload["model"], "{}"))

        inventory = [{"name": row["name"], "size": row["memory_mib"] * 2**20,
                      "capabilities": ["completion", *(features or {}).get(row["name"], [])]} for row in rows]
        loaded = [row for row in inventory if row["name"] == warm]
        env = {"MODEL_LOCAL_CATALOG": json.dumps(rows)}
        if desktop:
            env.update(RELAY_COMPOSE="1", MODEL_LOCAL_SERVICE="docker-desktop",
                       MODEL_LOCAL_URL="http://host.docker.internal:11434/v1",
                       COMPOSE_OLLAMA_HOST_MEMORY_MIB="30720")
        return make_gateway(handler, env=env, installed=inventory, loaded=loaded)

    async def ask(self, gateway, requirements=REPAIR, **options):
        return await gateway.generate(agent="fixture", system="S", prompt="P" * 1700,
                                      requirements=requirements, budget=RunBudget(),
                                      max_output_tokens=1500, min_output_tokens=128,
                                      on_route=self.events.append, **options)

    async def test_warmth_only_breaks_quality_ties_and_routine_actions_remain_cheap(self):
        gateway = self.serve(self.small, self.specialist, warm=self.small["name"])
        for action in ("plan", "implementation", "repair", "review"):
            result = await self.ask(gateway, replace(REPAIR, action=action))
            self.assertEqual(result.model, self.specialist["name"])
        routine = replace(REPAIR, action="extraction", complexity="routine")
        self.assertEqual((await self.ask(gateway, routine)).model, self.small["name"])
        # Neither memory size nor a warm model is itself evidence of higher quality.
        gateway = self.serve(dict(self.small, priority=40), self.specialist, warm=self.specialist["name"])
        self.assertEqual((await self.ask(gateway)).model, self.small["name"])
        self.assertEqual(len(self.calls), 6)

    async def test_auto_keeps_a_routine_explanation_on_the_warm_intent_model(self):
        goal = ("Why do some trees lose their leaves during autumn? Please answer in 2 short sentences "
                "for a child visiting a natural history museum.")

        def response(payload):
            text = ('{"intent":"explain","target":"none"}' if payload.get("format")
                    else "Losing leaves helps trees conserve water.")
            return native(payload["model"], text)

        gateway = self.serve(self.small, self.specialist, warm=self.small["name"], reply=response)
        limits = EngineLimits(max_tokens=9600)
        choice = await select_strategy(ConversationMessage(prompt=goal, strength="medium"),
                                       {"artifact": None, "recent": []}, gateway=gateway,
                                       capacity=JobCapacity(limits), limits=limits)
        self.assertEqual((choice.mode, choice.intent), ("auto", "explain"))
        runner = AdaptiveRun(AgentRegistry.load(), gateway, None, limits)
        budget = RunBudget()
        plan = await runner.prepare(goal, [], choice.mode, budget, lambda *_: None, strength="medium")
        self.assertEqual(plan.mode, "direct")
        await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=budget,
                                  project="test", run_id="fixture", emit=lambda *_: None, strength="medium")
        self.assertEqual([call["model"] for call in self.calls], [self.small["name"]] * 2)

    async def test_reply_cost_tracks_both_the_current_instruction_and_its_topic(self):
        topic = ("הסבר במילים פשוטות לילדים שמגיעים לראשונה לביקור ליד הים מדוע הקצף על פני הגלים "
                 "נראה לבן כשהגלים נשברים בקרבת החוף.")
        goal = "תסביר לי עוד"
        previous = referenced_goal(goal, [{"role": "user", "content": topic}])
        self.assertEqual(previous, topic)
        gateway = self.serve(self.small, self.specialist, warm=self.small["name"])
        for text, subject in ((topic, None), (goal, previous)):
            route = action_route("conversation", text, topic=subject, action="answer", strength="medium")
            self.assertEqual(route.complexity, "routine")
            self.assertEqual((await self.ask(gateway, route)).model, self.small["name"])
        for text, subject in ((goal, "Compare the alternatives and recommend a route."),
                              ("Prove this result.", topic)):
            route = action_route("conversation", text, topic=subject, action="answer", strength="medium")
            self.assertEqual(route.complexity, "complex")
            self.assertEqual((await self.ask(gateway, route)).model, self.specialist["name"])

    async def test_substantive_answers_keep_quality_priority_over_a_warm_light_model(self):
        gateway = self.serve(self.small, self.specialist, warm=self.small["name"])
        brief = ("Design a seating arrangement for a hall with several entrances and a central stage. "
                 "People sitting together need a clear view and a continuous path to the exit "
                 "that does not cross the performance area.")
        for text, options in (
            ("Explain the concept.", {"strength": "deep"}),
            ("Explain the concept.", {"strength": "strong"}),
            ("Explain the concept.", {"domain": "research"}),
            ("Explain the concept.", {"reasoning": True}),
            ("Explain the concept.", {"structured": True}),
            ("Explain the concept.", {"complexity": "standard"}),
            ("Explain the loop.", {"capability": "coding"}),
            ("What does `return items[::-1]` do?", {}),
            ("Find x when x² + y² = 25.", {}),
            ("A tank loses 7 litres each hour. When will its 84 litres run out?", {}),
            ("Explain the steps.\n- Sketch a timeline.\n- Reconcile the conflicting dates.", {}),
            ("Draft an outline, then review it for gaps.", {}),
            ("מדוע התוצאה משתנה למרות התנאים הקבועים?", {}),
            (brief, {}),
            (brief.replace(". ", ".\n"), {}),
        ):
            with self.subTest(text=text, options=options):
                route = action_route(goal=text, action="answer",
                                     **({"capability": "conversation", "strength": "medium"} | options))
                self.assertTrue(route.prefer_quality)
                self.assertEqual((await self.ask(gateway, route)).model, self.specialist["name"])

    async def test_full_repair_has_priority_over_a_peer_barely_fitting_the_minimum(self):
        short = dict(self.specialist, context_tokens=2048)
        gateway = self.serve(self.small, short, warm=short["name"])
        await gateway.refresh_hardware()
        self.assertEqual(gateway.request_output_limit("fixture", REPAIR, 1701, 1500, RunBudget(), minimum=128),
                         1500)
        self.assertEqual((await self.ask(gateway)).model, self.small["name"])
        self.assertEqual(self.calls[0]["options"]["num_predict"], 1500)
        # A bounded pin may intentionally trade optional output capacity for continuity.
        with gateway.pin_runtime_model(short["name"]):
            pinned = await self.ask(gateway)
        self.assertEqual((pinned.model, pinned.output_limit), (short["name"], 283))
        self.assertEqual(self.calls[0]["messages"], self.calls[1]["messages"])

    async def test_near_full_output_does_not_displace_a_better_specialist(self):
        expert = dict(self.specialist, context_tokens=3264, quality=99, evidence="operator")
        weak = dict(self.small, quality=1, evidence="operator")
        gateway = self.serve(weak, expert, warm=weak["name"])
        answer = await self.ask(gateway)
        self.assertEqual((answer.model, answer.output_limit), (expert["name"], 1499))

    async def test_recovery_rotates_among_peers_without_dropping_software_fit(self):
        plain = dict(self.small, capabilities=["conversation", "structured"])
        failed = self.specialist["name"]
        gateway = self.serve(plain, self.specialist)
        for action in ("plan", "implementation", "repair", "review"):
            result = await self.ask(gateway, replace(REPAIR, action=action), strengthen_after=failed)
            self.assertEqual(result.model, failed)
        gateway = self.serve(self.small, self.specialist)
        self.assertEqual((await self.ask(gateway, strengthen_after=failed)).model, self.small["name"])

    async def test_review_can_reuse_a_reasoning_peer_only_within_equivalent_residents(self):
        from unittest.mock import AsyncMock

        peers = [self.small, dict(self.specialist, priority=self.small["priority"])]
        inventory = [dict(name=row["name"], size=row["memory_mib"] * 2**20, digest=digit * 64,
                          capabilities=["completion"]) for row, digit in zip(peers, "ab")]
        first, second = (row["name"] for row in peers)
        route = RouteRequest("structured", action="review", strength="medium", complexity="complex",
                             requires_structured=True, reasoning=False, review_digest="b" * 64)

        def serve(rows, loaded):
            gateway = make_gateway(lambda payload: httpx.Response(200, json=native(payload["model"], "{}")),
                                   env={"MODEL_LOCAL_CATALOG": json.dumps(rows)}, installed=inventory, loaded=loaded)
            gateway._inventory_client.model_details = AsyncMock(return_value=None)
            return gateway

        gateway = serve(peers, inventory)
        self.assertEqual((await self.ask(gateway, replace(route, review_digest=None))).model, first)
        self.assertEqual((await self.ask(gateway, route)).model, second)
        self.assertEqual((await self.ask(gateway, replace(route, review_digest="f" * 64))).model, first)
        with gateway.pin_runtime_model(first):
            self.assertEqual((await self.ask(gateway, route)).model, first)
        self.assertEqual((await self.ask(serve(peers, inventory[:1]), route)).model, first)
        ranked = [dict(peers[0], priority=45), peers[1]]
        self.assertEqual((await self.ask(serve(ranked, inventory), route)).model, first)
        with self.assertRaises(ValueError):
            replace(route, action="answer")
        with self.assertRaises(ValueError):
            replace(route, review_digest=second)

    async def test_depth_cannot_override_explicit_capability_limits(self):
        plain = dict(self.small, capabilities=["conversation", "structured"])
        gateway = self.serve(plain)
        for capability in ("coding", "reasoning", "hebrew"):
            with self.subTest(capability=capability):
                route = RouteRequest(capability, strength="deep", complexity="complex")
                with self.assertRaises(ProviderUnavailable) as error:
                    await self.ask(gateway, route)
                self.assertEqual(error.exception.reason, "local_capability")
                self.assertIs(self.events[-1]["dispatched"], False)
        self.assertEqual(self.calls, [])
        self.assertEqual((await self.ask(gateway, RouteRequest("conversation", strength="medium"))).model,
                         plain["name"])

    async def test_same_prompt_and_constraints_survive_an_actual_transport_switch(self):
        def reply(payload):
            return native(payload["model"], "[]" if payload["model"] == self.specialist["name"] else "{}")

        gateway = self.serve(self.small, self.specialist, reply=reply)
        goal = {"goal": "שמור את התוצאה", "constraints": ["keep the source"], "evidence": {"exit": 3}}
        budget = RunBudget()
        result = await gateway.generate(agent="fixture", system="Read only", prompt=json.dumps(goal),
                                        budget=budget, requirements=REPAIR, on_route=self.events.append)
        first, second = self.calls
        self.assertEqual(first["messages"], second["messages"])
        self.assertEqual(json.loads(second["messages"][1]["content"]), goal)
        self.assertEqual([first["model"], second["model"]], [self.specialist["name"], self.small["name"]])
        self.assertEqual((budget.calls, budget.input_tokens, budget.output_tokens), (2, 10, 6))
        self.assertEqual(result.response_model, second["model"])
        self.assertIsNone(result.evidence_key)
        failures = [event for event in self.events if event["phase"] == "failed"]
        self.assertEqual(failures[0]["response_model"], first["model"])
        self.assertEqual(failures[0]["failure_reason"], "invalid_output")
        self.assertNotIn("keep the source", json.dumps(self.events))

    async def test_identity_mismatch_cannot_masquerade_as_dispatch_evidence(self):
        gateway = self.serve(self.small, self.specialist, reply=lambda _: native("private:other", "{}"))
        with self.assertRaises(ProviderIdentityError):
            await self.ask(gateway)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.events[-1]["failure_reason"], "provider_identity")
        self.assertNotIn("response_model", self.events[-1])
        self.assertNotIn("private:other", json.dumps(self.events))

    async def test_transient_extraction_leaves_space_for_a_subsequent_software_route(self):
        extraction = replace(REPAIR, action="extraction", complexity="routine")
        for warm, expected in ((None, 0), (self.small["name"], "90s")):
            gateway = self.serve(self.small, self.specialist, desktop=True, warm=warm)
            await self.ask(gateway, extraction)
            self.assertEqual(self.calls[-1]["keep_alive"], expected)
            await self.ask(gateway)
            self.assertEqual(self.calls[-1]["model"], self.specialist["name"])

    async def test_optional_tools_are_ranked_only_with_an_admissible_schema(self):
        gateway = self.serve(self.small, self.specialist, warm=self.specialist["name"],
                             features={self.small["name"]: ["tools"]})
        tools = (ToolSpec("read_item", "Read an item", {
            "type": "object", "additionalProperties": False,
            "properties": {"name": {"type": "string", "maxLength": 20}}, "required": ["name"],
        }),)
        await self.ask(gateway, native_tools=tools)
        self.assertEqual(self.calls[-1]["model"], self.small["name"])
        self.assertIn("tools", self.calls[-1])
        await gateway.generate(agent="fixture", system="S", prompt="p" * 3860, requirements=REPAIR,
                               budget=RunBudget(), max_output_tokens=128, native_tools=tools)
        self.assertEqual(self.calls[-1]["model"], self.specialist["name"])
        self.assertNotIn("tools", self.calls[-1])

    def test_measured_warm_loads_do_not_pollute_cold_timing(self):
        evidence = RouteEvidence()
        key = ("sha", "plan")
        receipt = Generation("{}", "local", "fixture", 10, 128, 0, 1000, False, False,
                             provider_ms={"eval": 200, "load": 800}, resident_before_dispatch=True)
        for _ in range(3):
            evidence.observe(key, receipt)
        self.assertEqual(evidence.cost(key, loaded=True), 200)
        self.assertIsNone(evidence.cost(key, loaded=False))
        for _ in range(3):
            evidence.observe(key, replace(receipt, resident_before_dispatch=False,
                                          provider_ms={"eval": 200, "load": 150}))
        self.assertEqual(evidence.cost(key, loaded=False), 350)

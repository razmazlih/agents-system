import asyncio
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx

from agents import AgentRegistry
from backend.conversation_runs import ConversationRuns
from backend.schemas import ConversationMessage
from backend.strategy_routing import select_strategy
from memory.conversations import ACTIVE
from memory.store import Store
from models import Gateway, RunBudget
from orchestration.adaptive import AdaptiveRun
from orchestration.engineering import EngineeringRun
from orchestration.goals import GoalPlan
from orchestration.planning import EngineLimits, InvalidTask
from tests.test_adaptive import response


EXHIBIT_GOAL = ("How can a small museum redesign a sound exhibit to serve visitors with different access needs "
                "while preserving the original experience and working within a small budget?")


class ExecutionStrengthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.registry = AgentRegistry.load()
        self.limits = EngineLimits(max_depth=4, max_workers=4)
        self.runner = AdaptiveRun(self.registry, Gateway.from_env({"MODEL_PROVIDER": "mock"}), None, self.limits)

    async def prepare(self, goal, mode, strength):
        return await self.runner.prepare(goal, [], mode, RunBudget(), lambda *_: None, strength=strength)

    async def stored_chat(self, goal, strength, handler):
        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"}, transport=httpx.MockTransport(handler))
        runner = AdaptiveRun(self.registry, gateway, None, self.limits)
        with tempfile.TemporaryDirectory() as directory, closing(Store(Path(directory) / "chat.db")) as store:
            scheduler = ConversationRuns(store, runner, self.limits)
            await scheduler.start()
            try:
                project = "default"
                conversation = store.conversations.create_conversation(project, "Depth", actor="tester")["id"]
                run_id = (await scheduler.submit(project, conversation, goal, mode="auto", strength=strength,
                                                 actor="tester"))["id"]
                async with asyncio.timeout(5):
                    while store.conversations.status(project, conversation, run_id) in ACTIVE:
                        await asyncio.sleep(0.01)
                record = store.conversations.run(project, conversation, run_id)
                self.assertEqual(record["status"], "completed", record["error"])
                events = store.conversations.events(project, conversation, run_id)
                return record, events
            finally:
                await scheduler.close()

    async def test_same_question_uses_one_quick_answer_or_two_independent_contributions(self):
        work = [
            {"role": "Exhibit Access Reviewer", "objective": "Identify the access barriers in the sound exhibit."},
            {"role": "Museum Budget Reviewer", "objective": "Find low-cost changes that preserve the exhibit."},
        ]
        findings = {
            work[0]["role"]: "Provide written captions for the exhibit audio.",
            work[1]["role"]: "Reuse the existing labels to keep costs low.",
        }
        final_answer = "Reuse the existing exhibit labels to display written captions."
        stages = []
        started = set()
        both_started = asyncio.Event()

        async def handler(request):
            messages = json.loads(request.content)["messages"]
            system, prompt = (message["content"] for message in messages)
            if system.startswith("Return one JSON object with mode"):
                stages.append("planner")
                self.assertEqual(json.loads(prompt)["max_workers"], 4)
                return response(json.dumps({"mode": "multi_agent", "rationale": "Access and cost benefit from separate work.",
                                            "work": work}))
            if prompt == EXHIBIT_GOAL:
                stages.append("direct")
                return response("Add written captions.")
            data = json.loads(prompt)
            if role := data.get("assigned_role"):
                stages.append("worker")
                self.assertIn("only findings for your assigned objective", system)
                started.add(role)
                if started == findings.keys():
                    both_started.set()
                await asyncio.wait_for(both_started.wait(), 2)
                if role == work[1]["role"] and "single short paragraph" not in system:
                    return httpx.Response(200, json={"choices": [{"message": {"content": "Incomplete draft"},
                                                                "finish_reason": "length"}],
                                                     "usage": {"prompt_tokens": 8, "completion_tokens": 7}})
                return response(findings[role])
            stages.append("synthesis")
            self.assertIn("Depth policy (strong)", system)
            self.assertEqual({item["text"] for item in data["evidence"]}, set(findings.values()))
            return response(final_answer)

        quick, events = await self.stored_chat(EXHIBIT_GOAL, "instant", handler)
        self.assertEqual(quick["plan"]["mode"], "direct")
        self.assertEqual(quick["result"]["answer"], "Add written captions.")
        self.assertTrue(any(event["kind"] == "answer_delta" for event in events))
        self.assertEqual(stages, ["direct"])

        strong, events = await self.stored_chat(EXHIBIT_GOAL, "strong", handler)
        self.assertEqual(strong["strength"], "strong")
        self.assertEqual(strong["plan"]["mode"], "multi_agent")
        workers = [node for node in strong["plan"]["nodes"] if node["kind"] == "specialist"]
        self.assertEqual({node["assigned_role"]: node["objective"] for node in workers},
                         {item["role"]: item["objective"] for item in work})
        self.assertEqual(strong["result"]["answer"], final_answer)
        self.assertEqual(stages, ["direct", "planner", "worker", "worker", "worker", "synthesis"])
        calls = [event["detail"] for event in events if event["kind"] == "model.call"]
        self.assertEqual(sorted(call["action"] for call in calls), ["plan", "synthesis", "worker", "worker", "worker"])
        self.assertTrue(all(call["requested_depth"] == "strong" for call in calls))
        dispatched = {(event["detail"]["node_id"], event["detail"]["model"])
                      for event in events if event["kind"] == "model.route" and event["detail"]["phase"] == "dispatch"}
        self.assertEqual(dispatched, {(call["node_id"], call["model"]) for call in calls})

    async def test_instant_delivery_and_referenced_followups_keep_the_execution_strategy(self):
        async def strategy(text, context):
            return await select_strategy(ConversationMessage(prompt=text, strength="instant"), context,
                                         gateway=None, capacity=None, limits=self.limits)

        with tempfile.TemporaryDirectory() as directory, closing(Store(Path(directory) / "chat.db")) as store:
            chats = store.conversations
            conversation = chats.create_conversation("default", "Bakery", actor="tester")["id"]
            goal = "Build me a static website for a bakery."
            context = chats.delivery_context("default", conversation)
            self.assertEqual((await strategy(goal, context)).mode, "engineering")
            build = chats.create_run("default", conversation, goal, "workflow", 16000, actor="tester", engineering=True)
            chats.start(build["id"])
            chats.finish(build["id"], "completed", result={"answer": "Website", "delivery": {"revision": "fixture"}})
            context = chats.delivery_context("default", conversation)
            for text in ("Continue", "תתקן את זה", "תעשה אותו יותר מקצועי"):
                self.assertEqual((await strategy(text, context)).mode, "engineering", text)

            chat = chats.create_run("default", conversation, "Tell me about trees", "direct", 16000, actor="tester")
            chats.start(chat["id"])
            chats.finish(chat["id"], "completed", result={"answer": "Trees grow outdoors."})
            context = chats.delivery_context("default", conversation)
            self.assertEqual(context["artifact"]["revision"], "fixture")
            self.assertEqual((await strategy("Continue", context)).mode, "auto")

    async def test_short_fact_skips_software_intent_but_following_work_request_keeps_it(self):
        async def strategy(text):
            return await select_strategy(
                ConversationMessage(prompt=text, strength="strong"), {"artifact": None, "recent": []},
                gateway=None, capacity=None, limits=self.limits,
            )

        with patch("backend.strategy_routing._classify", return_value=(("build", "source"), None, None)) as classify:
            for question in ("מה הגובה של הר האוורסט? ענה במשפט אחד.", "Which planet has the shortest year?"):
                self.assertEqual((await strategy(question)).mode, "auto")
            classify.assert_not_awaited()
            self.assertEqual((await strategy("מה חסר ברשימה? תכין כלי שעוקב אחרי הציוד.")).mode, "engineering")
            classify.assert_awaited_once()

    async def test_reference_to_previous_text_bypasses_classifier_without_claiming_an_artifact(self):
        context = {"artifact": None, "recent": ["The project name for this quiz is Glass Harbor."]}
        with patch("backend.strategy_routing._classify", return_value=(("build", "source"), None, None)) as classify:
            for prompt, mode in (("Give me the original name in uppercase.", "auto"),
                                 ("Give me the previous title. Create a website around it.", "engineering")):
                chosen = await select_strategy(ConversationMessage(prompt=prompt), context, gateway=None,
                                               capacity=None, limits=self.limits)
                self.assertEqual(chosen.mode, mode)
            classify.assert_awaited_once()

    async def test_project_recall_is_not_a_command_to_resume_software_work(self):
        async def route(prompt, *, existing=False):
            context = {"artifact": {"mode": "engineering"} if existing else None,
                       "artifact_is_latest": existing, "recent": []}
            return await select_strategy(ConversationMessage(prompt=prompt), context, gateway=None,
                                         capacity=None, limits=self.limits)

        with patch("backend.strategy_routing._classify", return_value=(("continue", "current"), None, None)) as classify:
            for question in (
                "Resume our studio project. What paper weight did we pick?",
                "Continue the bridge project. Which inspection day did we agree on?",
                "Back to the discussion: What code name did I choose?",
                "נחזור לפרויקט הדפוס. איזה גוון בחרנו?",
                "המשך בשיחה על הגינה. מה החלטנו לגבי ההשקיה?",
            ):
                for existing in (False, True):
                    with self.subTest(question=question, existing=existing):
                        choice = await route(question, existing=existing)
                        self.assertEqual((choice.mode, choice.local_answer), ("auto", True))
            classify.assert_not_awaited()
            for request in (
                "Continue the bridge project.",
                "Resume our studio project. What paper weight did we pick? Update the order form.",
                "Continue building the bridge project. Which day did we choose?",
                "Resume our studio project. Which color did we pick and can you apply it?",
                "המשך בפרויקט הגינה. מה החלטנו? הוסף כפתור.",
            ):
                with self.subTest(execution=request):
                    choice = await route(request, existing=True)
                    self.assertFalse(choice.local_answer)
                    self.assertEqual(choice.mode, "engineering")

    async def test_followup_keeps_software_domain_and_current_language_at_dispatch(self):
        goal = "תמשיך"
        earlier = "Compare the software architectures for a Python application and evaluate their trade-offs."

        def handler(request):
            prompt = json.loads(request.content)["messages"][-1]["content"]
            self.assertIn(earlier, prompt)
            self.assertIn(goal, prompt)
            return response("הפתרון המתאים תלוי באופן שבו הרכיבים מתקשרים ביניהם.")

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(handler))
        runner = AdaptiveRun(self.registry, gateway, None, self.limits)
        history = [{"role": "user", "content": earlier}]
        budget = RunBudget()
        plan = await runner.prepare(goal, history, "direct", budget, lambda *_: None, strength="deep")
        with patch.object(gateway, "generate", wraps=gateway.generate) as generate:
            await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=history, prior={},
                                      budget=budget, project="default", run_id="fixture", emit=lambda *_: None,
                                      strength="deep")
        route = generate.await_args.kwargs["requirements"]
        self.assertEqual((route.capability, route.domain, route.complexity, route.language, route.strength),
                         ("coding", "software", "complex", "he", "deep"))

    async def test_strong_factual_lookup_still_makes_only_one_model_call(self):
        async def handler(request):
            payload = json.loads(request.content)
            self.assertEqual(payload["messages"][-1]["content"], "What is a dataset?")
            return response("A dataset is a collection of related data.")

        record, _ = await self.stored_chat("What is a dataset?", "strong", handler)
        self.assertEqual(record["plan"]["mode"], "direct")
        self.assertEqual(record["usage"]["calls"], 1)

    async def test_medium_uses_the_budget_for_reasoning_in_the_answer_not_short_routing_json(self):
        for goal, strength, expected in (
            (EXHIBIT_GOAL, "medium", [("answer", "low")]),
            (EXHIBIT_GOAL + "\nConsider the available time.", "medium", [("plan", "none"), ("answer", "low")]),
            (EXHIBIT_GOAL, "deep", [("plan", "medium"), ("answer", "medium")]),
        ):
            with self.subTest(strength=strength, goal=goal):
                def reply(request):
                    wire = json.loads(request.content)
                    if wire["messages"][0]["content"].startswith("Return one JSON object with mode"):
                        return response('{"mode":"direct","rationale":"One assessment.","work":[]}')
                    return response("Add captions alongside the audio.")

                gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                           transport=httpx.MockTransport(reply))
                calls = []
                generate = gateway.generate

                async def observe(**kwargs):
                    route = kwargs["requirements"]
                    calls.append((route.action, route.requested_effort("auto")))
                    return await generate(**kwargs)

                gateway.generate = observe
                adapter = AdaptiveRun(self.registry, gateway, None, self.limits)
                budget = RunBudget()
                plan = await adapter.prepare(goal, [], "auto", budget, lambda *_: None, strength=strength)
                await adapter.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=budget,
                                           project="example", run_id="abc", emit=lambda *_: None, strength=strength)
                self.assertEqual(calls, expected)

    async def test_hebrew_constraint_can_plan_one_direct_stream_without_delegation(self):
        goal = "איך אפשר לתכנן תערוכת סאונד נגישה תוך שמירה על התקציב ועל החוויה המקורית?"
        answer = "אפשר לשמור על הצליל המקורי ולהוסיף תמלול לצד התצוגה."

        async def handler(request):
            payload = json.loads(request.content)
            system, prompt = (row["content"] for row in payload["messages"])
            if system.startswith("Return one JSON object with mode"):
                self.assertEqual(json.loads(prompt)["task"], goal)
                return response(json.dumps({"mode": "direct", "rationale": "הסבר קצר מספיק.", "work": []}))
            self.assertIn("Depth policy (deep)", system)
            self.assertTrue(payload["stream"])
            return response(answer)

        record, events = await self.stored_chat(goal, "deep", handler)
        self.assertEqual(record["plan"]["mode"], "direct")
        self.assertEqual(record["result"]["answer"], answer)
        self.assertEqual(record["usage"]["calls"], 2)
        self.assertTrue(any(event["kind"] == "answer_delta" for event in events))
        self.assertFalse(any(event["kind"] == "plan.fallback" for event in events))

    async def test_unusable_depth_plan_falls_back_to_a_deep_direct_answer(self):
        answer_systems = []

        async def handler(request):
            messages = json.loads(request.content)["messages"]
            system, prompt = (message["content"] for message in messages)
            if system.startswith("Return one JSON object with mode"):
                return response(json.dumps({"mode": "multi_agent", "rationale": "Invalid worker count.",
                                            "work": [], "acceptance_criteria": []}))
            self.assertEqual(prompt, EXHIBIT_GOAL)
            answer_systems.append(system)
            return response("Use captions and a tactile map to make the exhibit accessible.")

        record, events = await self.stored_chat(EXHIBIT_GOAL, "deep", handler)
        self.assertEqual(record["plan"]["mode"], "direct")
        self.assertEqual(record["usage"]["calls"], 2)
        self.assertEqual(len(answer_systems), 1)
        self.assertIn("Depth policy (deep)", answer_systems[0])
        self.assertTrue(any(event["kind"] == "plan.fallback" for event in events))

    async def test_four_domains_obey_tier_and_keep_remaining_work(self):
        tasks = ["Review the code", "Analyze the dataset", "Inspect server deployment", "Audit privacy"]
        goal = "Tasks:\n" + "\n".join(f"- {task}" for task in tasks)
        for strength, count in (("weak", 1), ("medium", 2), ("deep", 3), ("strong", 4)):
            with self.subTest(strength=strength):
                plan = await self.prepare(goal, "auto", strength)
                workers = [step for step in plan.nodes if step.agent != "manager"]
                self.assertEqual(len(workers), count)
                self.assertTrue(all(task in " ".join(step.objective for step in workers) for task in tasks))
                if count == 4:
                    self.assertEqual([step.agent for step in workers],
                                     ["software_engineer", "data_analyst", "devops", "security_reviewer"])
                    with self.assertRaisesRegex(InvalidTask, "strength"):
                        GoalPlan.from_data(plan.as_data(), self.registry, self.limits, strength="weak")
                    self.assertEqual(GoalPlan.from_data(plan.as_data(), self.registry, self.limits), plan)

    async def test_auto_chains_a_list_using_an_earlier_result_and_hebrew_stages(self):
        for goal in ("Tasks:\n- Design the software\n- Verify the draft",
                     "תחילה נתח את הנתונים, ולבסוף סקור את הקוד"):
            with self.subTest(goal=goal):
                plan = await self.prepare(goal, "auto", "medium")
                self.assertEqual(plan.mode, "workflow")
                self.assertEqual(plan.nodes[1].dependencies, ("step-1",))

    async def test_manual_workflows_and_fallback_follow_the_current_domain(self):
        for goal, roles in (("בנה את הקוד ואז נתח את הנתונים", ["software_engineer", "data_analyst"]),
                            ("Review the server then audit privacy", ["devops", "security_reviewer"])):
            with self.subTest(goal=goal):
                plan = await self.prepare(goal, "workflow", "medium")
                self.assertEqual([step.agent for step in plan.nodes[:-1]], roles)
                self.assertEqual(plan.nodes[1].dependencies, ("step-1",))
                self.assertNotEqual(plan.nodes[0].objective, plan.nodes[1].objective)

        plans = [await self.prepare(goal, "multi_agent", "medium")
                 for goal in ("Docker deployment and server privacy", "Code quality and software tests")]
        self.assertEqual([p.nodes[0].agent for p in plans], ["devops", "software_engineer"])
        self.assertEqual([p.nodes[1].agent for p in plans], ["security_reviewer", "quality_assurance"])
        self.assertIn("Docker deployment", plans[0].nodes[0].objective)

    async def test_simple_request_stays_direct_at_every_strength(self):
        for strength in ("instant", "weak", "medium", "deep", "strong"):
            plan = await self.prepare("What is a dataset?", "auto", strength)
            self.assertEqual([step.agent for step in plan.nodes], ["manager"])
        with self.assertRaises(InvalidTask):
            await self.prepare("Review the code", "auto", "extreme")

    async def test_weak_engineering_keeps_all_broker_gates_with_one_specialist(self):
        runner = EngineeringRun(None, None, self.registry)
        legacy = await runner.prepare("Build a form", [], "engineering", None, None)
        self.assertEqual(runner.parse_plan(legacy.as_data()).as_data(), legacy.as_data())
        weak = await runner.prepare("Build a form", [], "engineering", None, None, strength="weak")
        self.assertEqual({node.agent for node in weak.nodes}, {"software_engineer"})
        self.assertEqual([node.capabilities for node in weak.nodes], [node.capabilities for node in legacy.nodes])
        self.assertEqual(runner.parse_plan(weak.as_data(), strength="weak").as_data(), weak.as_data())
        tampered = weak.as_data()
        tampered["nodes"][2]["agent"] = "quality_assurance"
        with self.assertRaises(InvalidTask):
            runner.parse_plan(tampered, strength="weak")

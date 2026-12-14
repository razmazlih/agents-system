"""Adaptive construction, scope, interruption and end-to-end Auto conversation controls."""

import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from agents import AgentRegistry
from execution.broker import Broker
from execution.engineering_checks import verification_digest
from execution.protocol import ExecutionError, digest, fingerprint
from execution.source_index import source_excerpt
from models import BudgetExceeded, Gateway, RunBudget
from orchestration.engineering import Design, EngineeringRun, EngineeringPlan
from orchestration.engineering_actions import InspectedEdit, develop
from orchestration.model_requirements import engineering_memory
from orchestration.reports import EngineeringProposalRejected, InvalidReport
from scripts.accept_development import services
from scripts.accept_repository_model import observe_run
from tests.test_adaptive_gateway import LIGHT, make_gateway, native


BASE = "c" * 64
SCOPE = {"conversation": "f" * 32, "fresh": True}


class WorkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.records, self.events, self.calls = [], [], []

        async def probe(project, op, args):
            self.assertEqual((project, op), ("home", "engineering.explore"))
            self.assertEqual(args["base"], BASE)
            self.calls.append(args)
            return {"ok": True, "base": BASE, "action": args["action"]["name"], "candidate_revision": "b" * 64}

        self.probe = probe
        self.broker = SimpleNamespace(call=AsyncMock(side_effect=probe))

    async def work(self, *actions, state=None, **options):
        async def propose(_):
            return next(iterator)
        iterator = iter(actions)
        return await develop(
            workspace=options.pop("workspace", {"base": BASE, "files": []}), scope=SCOPE, project="home",
            goal="Synthetic editor", broker=self.broker, propose=propose, emit=lambda *args: self.events.append(args),
            node_id="implementation", persist=lambda row: self.records.append(deepcopy(row)), state=state, **options)

    async def test_contextual_source_build_keeps_the_selected_stack_through_construction_and_checks(self):
        from execution.web_builds import REACT

        spec = "Use React, Vite and TypeScript. " + "Layout. " * 70 + "A button adds two to the displayed number."
        goal = "Build a website based on that specification."
        seen = []

        def respond(body):
            data = json.loads(body["messages"][-1]["content"])
            seen.append(data)
            self.assertEqual(data["requirements"], goal)
            self.assertEqual(data["source_specification"], spec)
            self.assertNotIn("earlier_user_turns", data)
            if "browser_test_date" in data:
                self.assertNotIn("draft", data)
                answer = {"design": "Check increments", "browser": {"actions": [
                    ["click_expect_change", "#add", "#score", "2"],
                    ["click_expect_change", "#add", "#score", "4"]]}}
            elif "src/App.tsx" in data["draft"]:
                answer = {"action": "submit"}
            else:
                self.assertEqual(data["missing_files"], ["src/App.tsx"])
                answer = {"action": "write", "path": "src/App.tsx", "content": (
                    'import {useState} from "react"; export default function App(){const [n,setN]=useState(0);'
                    'return <main><output id="score">{n}</output>'
                    '<button id="add" onClick={()=>setN(n+2)}>More</button></main>;}')}
            return httpx.Response(200, json=native(body["model"], json.dumps(answer)))

        async def inspect(project, op, args):
            self.assertTrue(args["fresh"])
            self.assertNotIn("revision", args)
            if op == "engineering.inspect":
                return {"base": BASE, "files": [], "engineering_explore": 1, "web_builds": [REACT.profile]}
            return await self.probe(project, op, args)

        self.broker.call.side_effect = inspect
        gateway = make_gateway(respond, env={"MODEL_CONTEXT_TOKENS": "16384"})
        gateway.resources.context_limit = 16384
        runner = EngineeringRun(self.broker, gateway, AgentRegistry.load())
        plan = EngineeringPlan(adaptive=True)
        common = dict(plan=plan, context=[{"role": "user", "content": spec}], budget=RunBudget(24000),
                      project="home", run_id="run", emit=lambda *_: None, intent="build", source_context=True,
                      conversation=SCOPE["conversation"])
        design = await runner.execute_step(plan.nodes[0], goal=goal, prior={}, **common)
        self.assertEqual(design["workspace"]["selected_web_build"], REACT.profile)
        result = await runner.execute_step(plan.nodes[1], goal=goal, prior={"design": design}, **common)
        self.assertEqual(result["contract"]["browser"]["entry"], "dist")
        self.assertEqual(result["contract"]["build_outputs"], list(REACT.outputs))
        self.assertEqual(len(seen), 3)
        common["context"] = [{"role": "user", "content": "Another specification"}]
        with self.assertRaisesRegex(ExecutionError, "requirements changed"):
            await runner.execute_step(plan.nodes[1], goal=goal, prior={"design": design}, **common)

    async def test_context_cannot_grant_scopes_or_override_current_source_requirements(self):
        from execution.web_builds import REACT

        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        plan = EngineeringPlan(adaptive=True)
        args = dict(plan=plan, prior={}, budget=RunBudget(24000), project="home", run_id="run",
                    emit=lambda *_: None, intent="build", source_context=True, conversation=SCOPE["conversation"])
        goal = "Build a website based on that specification."
        spec = "Use React with Vite."
        read = [{"role": "user", "content": spec}]
        for options in ({"context": [{"role": "assistant", "content": spec}]}, {"context": read, "revision": BASE},
                        {"context": []}, {"context": read + read}):
            with self.assertRaises(ExecutionError):
                await runner.execute_step(plan.nodes[0], goal=goal, **args, **options)
        self.broker.call.assert_not_awaited()
        self.broker.call.side_effect = None
        for previous, current in ((spec, "Build that site in plain HTML and JavaScript instead."),
                                  ('Show the phrase "Use React and Vite".', goal),
                                  ("Read src/React.tsx", goal), ("Explain how React works.", goal)):
            self.broker.call.return_value = {"base": BASE, "files": [], "engineering_explore": 1,
                                             "web_builds": [REACT.profile]}
            design = await runner.execute_step(plan.nodes[0], goal=current, **args,
                                               context=[{"role": "user", "content": previous}])
            self.assertNotIn("selected_web_build", design["workspace"])
            self.assertTrue(design["adaptive"])
            self.assertEqual(self.broker.call.await_args.args[2], dict(SCOPE, preflight=True))

    async def test_interruption_restores_revised_candidate(self):
        put = {"action": "write", "path": "main.js", "content": "let n=1;"}
        change = {"action": "patch", "path": "main.js", "old": "n=1", "new": "n=2"}

        async def interrupt(project, op, args):
            if args["action"]["name"] == "build":
                raise asyncio.CancelledError
            return await self.probe(project, op, args)

        self.broker.call.side_effect = interrupt
        with self.assertRaises(asyncio.CancelledError):
            await self.work(put, change, {"action": "build"})
        checkpoint = self.records[-1]
        self.assertEqual(checkpoint["action_engine"]["pending"], {"action": "build"})
        self.broker.call.side_effect = self.probe
        with self.assertRaisesRegex(ExecutionError, "contract"):
            await self.work(state=deepcopy(checkpoint), contract={"changed": True})
        result = await self.work({"action": "submit"}, state=checkpoint)
        self.assertEqual([args["action"]["name"] for args in self.calls], ["inspect", "inspect", "build"])
        self.assertEqual(result, [{"path": "main.js", "expected_sha256": None, "content": "let n=2;"}])

    async def test_partial_read_cannot_authorize_replacement(self):
        content = "א" * 1888 + "tail"
        sha = digest(content.encode())
        workspace = {"base": BASE, "files": [{"path": "a.js", "sha256": sha}]}

        async def paged(project, op, args):
            row = await self.probe(project, op, args)
            if row["action"] == "read":
                row.update(source_excerpt("a.js", content, args["action"]["offset"], 1000))
            return row

        self.broker.call.side_effect = paged
        read = {"action": "read", "path": "a.js"}
        result = await self.work(read, {"action": "write", "path": "a.js", "content": "invalid"},
                                 dict(read, offset=1000),
                                 {"action": "patch", "path": "a.js", "old": "tail", "new": "done"},
                                 {"action": "submit"}, workspace=workspace)
        self.assertEqual(result[0]["content"], content[:-4] + "done")
        self.assertEqual(result[0]["expected_sha256"], sha)
        self.assertEqual(len(self.calls), 3)
        self.assertIn("read_entire_file_before_edit", [row.get("reason") for _, row in self.events])

        self.calls.clear()
        revised = await self.work(
            read, dict(read, offset=500), dict(read, offset=1000), dict(read, offset=1446),
            {"action": "patch", "path": "a.js", "old": "tail", "new": "updated"},
            {"action": "submit"}, workspace=workspace, read_fits=lambda row, _: len(row["content"]) <= 500)
        self.assertEqual(revised[0]["content"], content[:-4] + "updated")
        self.assertEqual(len(self.calls), 5)
        self.assertEqual([(row["offset"], row["end_offset"]) for row in self.records[-1]["history"]
                          if row["action"] == "read"], [(0, 500), (500, 1000), (1000, 1446), (1446, len(content))])

    async def test_new_read_evidence_allows_recovery_without_repeating_identical_dispatches(self):
        source = "export const label = 'start';"
        workspace = {"base": BASE, "files": [{"path": "label.js", "sha256": digest(source.encode())}]}

        async def observe(project, op, args):
            result = await self.probe(project, op, args)
            if result["action"] == "read":
                read = args["action"]
                result.update(source_excerpt("label.js", source, read["offset"], read["limit"]))
            return result

        self.broker.call.side_effect = observe
        bad = {"action": "patch", "path": "label.js"}
        read = {"action": "read", "path": "label.js"}
        edit = {"action": "patch", "path": "label.js", "old": "start", "new": "end"}
        result = await self.work(bad, read, bad, edit, {"action": "submit"}, workspace=workspace)
        self.assertEqual(result[0]["content"], source.replace("start", "end"))
        with self.assertRaisesRegex(InvalidReport, "invalid_edit_fields"):
            await self.work(dict(read, limit=10), bad, dict(read, limit=5), bad, workspace=workspace)
        self.assertEqual(self.records[-1]["partial"]["label.js"], source[:10])

    async def test_cannot_invent_approval_scope_or_ticket(self):
        for forged in ({"action": "deliver"}, {"action": "build", "fresh": True},
                       {"action": "write", "path": "x", "content": "z", "approved": True}):
            with self.assertRaises(InvalidReport):
                await self.work(forged, forged)
        with self.assertRaises(ExecutionError):
            await self.work({"action": "write", "path": "extra.js", "content": "x"}, manifest=["index.html"])
        self.broker.call.assert_not_awaited()

    async def test_mismatched_observation_and_legacy_plan(self):
        self.broker.call.side_effect = None
        self.broker.call.return_value = {"action": "build", "base": "a" * 64, "ok": True}
        with self.assertRaisesRegex(ExecutionError, "Mismatched"):
            await self.work({"action": "build"})
        for strength in (None, "deep"):
            plan = EngineeringPlan(strength)
            self.assertEqual(EngineeringPlan.parse(plan.as_data(), strength=strength).as_data(), plan.as_data())

    async def test_only_inspection_source_delivered_in_full_can_authorize_a_direct_edit(self):
        source = 'print("ראשון")'
        path = "intro.py"
        sha = digest(source.encode())
        edit = {"action": "patch", "path": path, "old": "ראשון", "new": "שני"}
        for excerpt, fits, inspect_first, direct in (
            (source, True, False, True), (source[:-1], True, False, False),
            (source.replace("א", "ב"), True, False, False), (source, False, False, False),
            (source, True, True, False),
        ):
            with self.subTest(excerpt=excerpt, fits=fits, inspect_first=inspect_first):
                self.calls.clear()
                manifest = [dict(path=path, bytes=len(source.encode()), sha256=sha, excerpt=excerpt)]
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                runner._fits = lambda step, system, data, *args: (
                    "inspected_source" not in data or (fits and not (inspect_first and self.calls)))
                choices = [edit, {"action": "submit"}] if direct else [edit, edit, {"action": "submit"}]
                if inspect_first:
                    choices.insert(0, {"action": "inspect"})
                runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(row), model="fixture")
                                                          for row in choices])

                async def observe(project, op, args):
                    result = await self.probe(project, op, args)
                    if result["action"] == "read":
                        result.update(source_excerpt(path, source, 0, 1000))
                    return result

                self.broker.call.side_effect = observe
                result = await runner._work(EngineeringPlan().nodes[1], "Update a greeting",
                                            {"base": BASE, "files": manifest}, SCOPE, "home", "run",
                                            RunBudget(24000), lambda *args: None, context=[], replies=None,
                                            memory=None, state=None, persist=None)
                self.assertEqual(result["edits"][0]["expected_sha256"], sha)
                self.assertEqual(self.calls[int(inspect_first)]["action"]["name"], "inspect" if direct else "read")
                first = json.loads(runner._generate.await_args_list[0].args[2])
                self.assertEqual(first.get("inspected_source"), {path: source} if direct or inspect_first else None)
                if inspect_first:
                    self.assertNotIn("inspected_source", json.loads(runner._generate.await_args_list[1].args[2]))

    async def test_open_native_work_begins_after_inspection_without_a_team_or_plan_call(self):
        plan = EngineeringPlan(adaptive=True)
        broker = SimpleNamespace(call=AsyncMock(return_value={
            "base": BASE, "files": [], "wheels": [], "engineering_explore": 1,
        }))
        runner = EngineeringRun(broker, SimpleNamespace(supports_native_tools=True), AgentRegistry.load())
        runner._generate = AsyncMock()
        with patch("orchestration.engineering.route_goal") as route:
            result = await runner.execute_step(
                plan.nodes[0], plan=plan, goal="Create a local command line program to parse sensor readings.",
                context=[], prior={}, budget=RunBudget(24000), project="home", run_id="run",
                emit=lambda *args: self.events.append(args), conversation=SCOPE["conversation"], intent="build")
        self.assertTrue(result["adaptive"])
        self.assertEqual(broker.call.await_args.args[1], "engineering.inspect")
        runner._generate.assert_not_awaited()
        route.assert_not_called()

    async def test_team_route_uses_available_schema_then_can_start_an_incremental_draft(self):
        plan = EngineeringPlan(adaptive=True)
        broker = SimpleNamespace(call=AsyncMock(return_value={
            "base": BASE, "files": [], "wheels": [], "engineering_explore": 1,
        }))
        gateway = SimpleNamespace(uses_ollama=True)
        runner = EngineeringRun(broker, gateway, AgentRegistry.load())
        goal = "Build a portfolio website. Use exactly public/index.html, public/palette.css and scripts/main.js."

        async def start():
            with patch("orchestration.engineering.route_goal", return_value=SimpleNamespace(mode="workflow")):
                return await runner.execute_step(
                    plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=RunBudget(24000),
                    project="home", run_id="run", emit=lambda *args: self.events.append(args),
                    conversation=SCOPE["conversation"], intent="build")

        runner._generate = AsyncMock(return_value=SimpleNamespace(
            text='{"design": "missing checks"}', model="local", output_tokens=10))
        fallback = await start()
        self.assertTrue(fallback["adaptive"])
        self.assertEqual(fallback["design"], {})
        self.assertEqual(runner._generate.await_count, 2)
        self.assertIn("browser", runner._generate.await_args_list[0].kwargs["response_schema"]["required"])
        runner._generate = AsyncMock(return_value=SimpleNamespace(
            text=json.dumps({"design": "Show the title", "browser": {
                "actions": [["expect_text_exact", "h1", "Gallery"]]}}), model="local", output_tokens=20))
        accepted = await start()
        self.assertEqual(accepted["design"]["browser"]["entry"], "public")
        runner._generate.assert_awaited_once()
        self.assertTrue(all(c.args[1] == "engineering.inspect" for c in broker.call.await_args_list))

    async def test_static_interaction_can_replan_missing_effect_without_extra_attempts(self):
        plan = EngineeringPlan(adaptive=True)
        broker = SimpleNamespace(call=AsyncMock(return_value={
            "base": BASE, "files": [], "wheels": [], "engineering_explore": 1,
        }))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        goal = ("Build an interactive timer. Initially #state shows Running. Click #pause to show Paused in #state. "
                "Use exactly public/index.html and timer.js.")
        prefix = [["navigate", "/"], ["expect_text_exact", "#state", "Running"],
                  ["fill", "#minutes", "3"], ["expect_text_exact", "#state", "Paused"]]
        for button, first, second, accepted in (
                ("#pause", prefix, {}, True),
                ("#other", prefix, {}, False),
                ("#pause", [["click", "#pause"]], {"initial": {"#state": "Running"}}, True),
                ("#pause", [["click", "#pause"]], {"initial": {"#state": "Invented"}}, False),
                ("#pause", prefix, {"initial": {"#state": "Paused"}}, False)):
            runner._generate = AsyncMock(side_effect=[SimpleNamespace(
                text=json.dumps(proposal), model="local", output_tokens=40) for proposal in (
                    {"design": "Timer", "browser": {"actions": first}},
                    {"design": "Timer", **second, "scenarios": [
                        {"button": button, "result": "#state", "after": "Paused", "fields": {}}]},
                )])
            result = await runner.execute_step(
                plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=RunBudget(24000),
                project="home", run_id="run", emit=lambda *args: self.events.append(args),
                conversation=SCOPE["conversation"], intent="build")
            self.assertEqual(runner._generate.await_count, 2)
            self.assertIn("scenarios", runner._generate.await_args.kwargs["response_schema"]["required"])
            if accepted:
                browser = result["design"]["browser"]
                self.assertEqual(browser["entry"], "public")
                self.assertEqual(browser["actions"][0], {
                    "type": "expect_text_exact", "selector": "#state", "text": "Running"})
                self.assertEqual(browser["actions"][-1]["type"], "click_expect_change")
                self.assertEqual(browser["actions"][-1]["selector"], "#pause")
            else:
                self.assertTrue(result["adaptive"])
                self.assertEqual(result["design"], {})

    async def test_initial_assertions_survive_both_retry_formats_without_a_file_manifest(self):
        goal = "Initially #signal shows Low. Click #calibrate to show High in #signal."
        opening = ["expect_text_exact", "#signal", "Low"]
        click = ["click_expect_change", "#calibrate", "#signal", "High"]
        scenario = {"design": "Inspect signal", "initial": {"#signal": "Low"}, "scenarios": [
            {"button": "#calibrate", "result": "#signal", "after": "High", "fields": {}}]}
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        for first, second, attempts in (
                ([opening], {"design": "Inspect signal", "browser": {"actions": [click]}}, 3),
                ([["click", "#calibrate"]], scenario, 2)):
            runner._generate = AsyncMock(side_effect=[SimpleNamespace(
                text=json.dumps(proposal), model="local", output_tokens=40) for proposal in (
                    {"design": "Inspect signal", "browser": {"actions": first}}, second,
                )])
            result = await runner._model(
                EngineeringPlan().nodes[0], "Design", {"requirements": goal}, Design, 1200, RunBudget(24000),
                lambda *_: None, validate=lambda value: runner._check_design(value, goal),
                scenario_retry=True, attempts=attempts,
            )
            self.assertEqual([action["text"] for action in result["browser"]["actions"]], ["Low", "High"])
            self.assertEqual(runner._generate.await_count, 2)

    async def test_compact_checks_inherit_a_retained_entry_and_reject_a_different_one(self):
        plan = EngineeringPlan(adaptive=True)
        runner = EngineeringRun(self.broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        source = {"path": "public/index.html", "content": "<h1>Library</h1>"}
        workspace = {"base": BASE, "files": [{"path": source["path"], "sha256": "a" * 64}],
                     "verification": {"browser": {"server": "static", "entry": "public"}}}

        async def revise(**options):
            response = {"design": "Check heading", "browser": {
                "actions": [["expect_text_exact", "h1", "Library"]], **options}}
            runner._generate = AsyncMock(return_value=SimpleNamespace(
                text=json.dumps(response), model="local", output_tokens=30))
            with patch("orchestration.engineering.develop", AsyncMock(return_value=[source])):
                return await runner._work(plan.nodes[1], "Revise the title", workspace, SCOPE, "home", "run",
                                          RunBudget(24000), lambda *args: None, context=[], replies=None,
                                          memory=None, state=None, persist=None)

        contract = (await revise())["contract"]
        self.assertEqual(contract["browser"]["entry"], "public")
        self.assertTrue(contract["replay_previous_browser"])
        self.assertIn("browser", runner._generate.await_args.kwargs["response_schema"]["required"])
        with self.assertRaises(InvalidReport):
            await revise(entry=".")

    async def test_post_draft_keeps_a_closed_browser_plan_when_full_grammar_does_not_fit(self):
        goal = "Build a website to record deliveries."
        markup = ('<div id="page"><div id="heading"><div id="results"><table id="table"><tbody id="records">'
                  '<div id="editor"><div id="form"><input type="date" id="day"><input type="time" id="start">'
                  '<input type="time" id="end"><select id="driver"></select><button type="button" id="add">')
        edits = [{"path": path, "content": markup if path == "index.html" else ""}
                 for path in ("index.html", "app.js", "app.css")]
        answer = {"design": "Record one delivery", "browser": {"actions": [
            ["fill", "#day", "2026-04-08"], ["fill", "#start", "09:30"], ["fill", "#end", "10:30"],
            ["fill", "#driver", "K"], ["click_expect_change", "#add", "#records td", "2026-04-08"]]}}
        calls, events = [], []

        def respond(body):
            calls.append(body)
            self.assertEqual(body["options"]["num_ctx"], 4096)
            self.assertGreaterEqual(body["options"]["num_predict"], 384)
            self.assertIsInstance(body["format"], dict)
            self.assertFalse(body["format"]["additionalProperties"])
            self.assertIn("browser", body["format"]["required"])
            self.assertIn("actions", body["format"]["properties"]["browser"]["required"])
            return httpx.Response(200, json=native(body["model"], json.dumps(answer)))

        runner = EngineeringRun(self.broker, make_gateway(respond, pinned_model=LIGHT), AgentRegistry.load())
        budget = RunBudget(24000)
        budget.limit_calls(1)
        step = replace(EngineeringPlan().nodes[1], strength="medium", route_goal=goal)
        with patch("orchestration.engineering.develop", AsyncMock(return_value=edits)):
            result = await runner._work(step, goal, {"base": BASE, "files": []}, SCOPE, "home", "run", budget,
                                        lambda *args: events.append(args), context=[], replies=None,
                                        memory=None, state=None, persist=None)
        self.assertEqual(budget.calls, 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["contract"]["browser"]["actions"][-1]["text"], "2026-04-08")
        self.assertEqual(result["edits"], edits)

    async def test_post_draft_replay_respects_short_context_and_observed_class_bounds(self):
        goal = "Build an interactive browser guest book. Keep saved names after refreshing the page."
        field = "label.className = 'saved'; label.textContent = visitor.name;"
        long_history = [{"role": "user", "content": str(i) + "א" * 449} for i in range(4)]
        unicode_classes = "".join(f"row.className='c{'א' * 49}{i}';" for i in range(20))
        decoration = "".join(f"row.className='box{i}';" for i in range(32))
        for case, history, script in (
                ("compact", long_history, field),
                ("late", [], decoration + field),
                ("multi", [], field.replace("'saved'", "'saved shared-style'")),
                ("oversized", [], "label.className='saved';" + unicode_classes),
                ("invented", [], "label.className='saved';" + unicode_classes)):
            with self.subTest(case=case):
                calls, events = [], []
                markup = '<input id="city"><button id="save">Save</button>'
                edits = [{"path": "index.html", "content": markup}, {"path": "app.js", "content": script},
                         {"path": "app.css", "content": "body{}"}]

                def respond(body):
                    calls.append(body)
                    data = json.loads(body["messages"][-1]["content"])
                    self.assertEqual(data["requirements"], goal)
                    self.assertIn(".saved", data["dynamic_classes"])
                    self.assertNotIn(".shared-style", data["dynamic_classes"])
                    self.assertLessEqual(len(data["dynamic_classes"]), 32)
                    self.assertNotIn("visitor.name", str(data))
                    if case == "compact":
                        self.assertEqual(data["earlier_user_turns"], [history[-1]["content"]])
                    if case in {"oversized", "invented"}:
                        self.assertEqual(body["format"], "json")
                    else:
                        self.assertEqual(data["rendered_field_selectors"], [".saved"])
                    answer = {"design": "A saved city", "scenarios": [{
                        "button": "#save", "fields": {"#city": "Lima"}, "after": "Lima",
                        "result": ".absent" if case == "invented" else ".saved"}]}
                    return httpx.Response(200, json=native(body["model"], json.dumps(answer)))

                runner = EngineeringRun(self.broker, make_gateway(respond, pinned_model=LIGHT), AgentRegistry.load())
                budget = RunBudget(24000)
                budget.limit_calls(2)
                step = replace(EngineeringPlan().nodes[1], strength="medium", route_goal=goal)
                with patch("orchestration.engineering.develop", AsyncMock(return_value=edits)):
                    request = runner._work(step, goal, {"base": BASE, "files": []}, SCOPE, "home", "run",
                                           budget, lambda *args: events.append(args), context=history,
                                           replies=None, memory=None, state=None, persist=None)
                    if case == "invented":
                        with self.assertRaises(EngineeringProposalRejected):
                            await request
                    else:
                        actions = (await request)["contract"]["browser"]["actions"]
                        self.assertEqual([a["type"] for a in actions],
                                         ["fill", "click_expect_change", "navigate", "expect_text_exact"])
                        self.assertEqual(actions[1]["result_selector"], ".saved")
                        self.assertEqual((actions[-1]["selector"], actions[-1]["text"]), (".saved", "Lima"))
                self.assertEqual(budget.calls, len(calls))
                self.assertEqual(len(calls), 2 if case == "invented" else 1)
                if case == "compact":
                    self.assertTrue(any(k == "model.route" and d.get("failure_reason") == "local_context"
                                        and not d["dispatched"] for k, d in events))

    async def test_nonpersistent_draft_offers_dynamic_locators_without_source_or_expected_text(self):
        edits = [{"path": "index.html", "content": '<input id="city"><button id="add">Add</button>'},
                 {"path": "app.css", "content": ".shared {display:block}"},
                 {"path": "app.js", "content": """
                  name.className = "city-label shared"; name.textContent = record.privateField;
                  badge.className = "badge shared"; badge.textContent = "private caption";
                  other.className = "shared rounded"; other.textContent = record.other;
                  """}]
        runner = EngineeringRun(self.broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        runner._generate = AsyncMock(return_value=SimpleNamespace(model="local", output_tokens=42,
            text=json.dumps({"design": "Show a city", "browser": {"actions": [
                ["fill", "#city", "Lima"], ["click_expect_change", "#add", ".city-label", "Lima"]]}})))
        with patch("orchestration.engineering.develop", AsyncMock(return_value=edits)):
            result = await runner._work(
                EngineeringPlan().nodes[1], "Build a web page to add a city to a list",
                {"base": BASE, "files": []}, SCOPE, "home", "run", RunBudget(24000), lambda *args: None,
                context=[], replies=None, memory=None, state=None, persist=None)
        data = json.loads(runner._generate.await_args.args[2])
        self.assertIn(".city-label", data["dynamic_classes"])
        self.assertEqual(data["rendered_field_selectors"], [".city-label"])
        self.assertNotIn("private", str(data))
        actions = result["contract"]["browser"]["actions"]
        self.assertEqual([a["type"] for a in actions], ["fill", "click_expect_change"])
        self.assertEqual(actions[-1]["result_selector"], ".city-label")

    async def test_post_draft_verifier_requires_css_for_observed_ids(self):
        source = {"path": "index.html", "content": (
            '<input id="range-start"><button id="convert">Go</button><output id="distance"></output>')}
        for first in ("range-start", "#range-start"):
            with self.subTest(first=first):
                runner = EngineeringRun(self.broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
                runner._generate = AsyncMock(side_effect=[
                    SimpleNamespace(text=json.dumps(proposal), model="local", output_tokens=42)
                    for proposal in (
                        {"design": "Convert", "browser": {"actions": [
                            ["fill", first, "7"], ["click_expect_change", "#convert", "#distance", "7000"]]}},
                        {"design": "Convert", "scenarios": [{"fields": {"#range-start": "7"},
                            "button": "#convert", "result": "#distance", "after": "7000"}]})])
                with patch("orchestration.engineering.develop", AsyncMock(return_value=[source])):
                    result = await runner._work(
                        EngineeringPlan().nodes[1], "Build a web page to convert km to meters",
                        {"base": BASE, "files": [{"path": "existing.css", "sha256": digest(b"body{}")}]},
                        SCOPE, "home", "run", RunBudget(24000), lambda *args: None,
                        context=[], replies=None, memory=None, state=None, persist=None)
                self.assertEqual(runner._generate.await_count, 1 if first.startswith("#") else 2)
                interface = json.loads(runner._generate.await_args_list[0].args[2])["interface"]
                self.assertEqual(interface["index.html"][0]["selector"], "#range-start")
                self.assertEqual(result["contract"]["browser"]["actions"][0]["selector"], "#range-start")

    async def test_small_retained_source_finishes_its_read_before_the_next_decision(self):
        content = "// " + "x" * 1060 + "\nlet value = 1;"
        workspace = {"base": BASE, "files": [{"path": "a.js", "sha256": digest(content.encode()),
                                             "bytes": len(content)}]}

        async def paged(project, op, args):
            row = await self.probe(project, op, args)
            if row["action"] == "read":
                read = args["action"]
                row.update(source_excerpt("a.js", content, read["offset"], read["limit"]))
            return row

        self.broker.call.side_effect = paged
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        runner._fits = lambda *args: True
        runner._model = AsyncMock(return_value={"steps": []})
        choices = [{"action": "read", "path": "a.js"},
                   {"action": "patch", "path": "a.js", "old": "value = 1", "new": "value = 2"},
                   {"action": "submit"}]
        runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(row), model="fixture")
                                                 for row in choices])
        await runner._work(EngineeringPlan().nodes[1], "Revise the value", workspace, SCOPE, "home", "run",
                           RunBudget(24000), lambda *args: None, context=[], replies=None,
                           memory=None, state=None, persist=None)
        data = json.loads(runner._generate.await_args_list[1].args[2])
        self.assertEqual(data["observation"]["content"], content)
        self.assertNotIn("current_source", data)
        self.assertNotIn("draft_continuation", data)
        self.assertEqual([row["action"].get("offset") for row in self.calls], [0, 1000, None])

    async def _read_private_draft(self, source, *, context=16384, stale=False, **window):
        self.calls.clear()
        self.records.clear()
        path = "measure.py"
        check = {"entry": path, "runtime": "python", "stdout_contains": "3"}

        async def observe(project, op, args):
            result = await self.probe(project, op, args)
            read = args["action"]
            if read["name"] == "read":
                text = source + "stale" if stale else source
                result.update(source_excerpt(path, text, read["offset"], read["limit"]))
            return result

        self.broker.call.side_effect = observe
        choices = iter([{"action": "write", "path": path, "content": source},
                        {"action": "read", "path": path, **window},
                        {"action": "patch", "path": path, "old": "print(2)", "new": "print(3)"},
                        {"action": "submit"}])
        requests = []

        def respond(body):
            data = json.loads(body["messages"][-1]["content"])
            requests.append(data)
            if "draft_continuation" in data:
                self.assertEqual(body["options"]["num_predict"], 3600)
            return httpx.Response(200, json=native(body["model"], json.dumps(next(choices))))

        gateway = make_gateway(respond, env={"MODEL_CONTEXT_TOKENS": str(context)})
        gateway.resources.context_limit = context
        runner = EngineeringRun(self.broker, gateway, AgentRegistry.load())
        result = await runner._work(EngineeringPlan().nodes[1], "Print the measurement", {"base": BASE, "files": []},
                                    SCOPE, "home", "run", RunBudget(24000), lambda *args: None,
                                    context=[], replies=None, memory=None, state=None,
                                    persist=lambda row: self.records.append(deepcopy(row)), contract={"cli": check})
        self.assertEqual(result["edits"][0]["content"], source.replace("print(2)", "print(3)"))
        self.assertEqual([row["action"]["name"] for row in self.calls], ["inspect", "read", "inspect"])
        self.assertEqual(len(requests), 4)
        self.assertTrue(all(not row["read"] and not row["partial"] for row in self.records))
        self.assertTrue(all(row["frozen_checks"] == check for row in requests))
        self.assertNotIn("draft_continuation", requests[-1])
        return requests[2]

    async def test_default_draft_preview_keeps_the_actual_read_and_offers_the_remaining_source_once(self):
        source = "# מדידה\n" * 320 + "print(2)"
        data = await self._read_private_draft(source)
        self.assertEqual(data["observation"]["content"], source[:1000])
        self.assertEqual(data["observation"]["next_offset"], 1000)
        self.assertEqual(data["draft_continuation"], {"path": "measure.py", "offset": 1000, "content": source[1000:]})
        self.assertEqual(data["history"][-1], {"action": "read", "path": "measure.py", "ok": True,
                                              "offset": 0, "end_offset": 1000})
        self.assertTrue(all("draft_continuation" not in row for row in self.records))

    async def test_draft_preview_respects_windows_context_and_source_identity(self):
        source = "# note\n" * 350 + "print(2)"
        for options in ({"limit": 1000}, {"limit": 16}, {"offset": 1000}, {"context": 4096}, {"stale": True}):
            with self.subTest(options=options):
                data = await self._read_private_draft(source, **options)
                self.assertNotIn("draft_continuation", data)
                start = options.get("offset", 0)
                self.assertEqual(data["observation"]["content"], source[start:start + options.get("limit", 1000)])
        for body in ("print(2)", "# long\n" * 700 + "print(2)"):
            self.assertNotIn("draft_continuation", await self._read_private_draft(body))

    async def test_post_draft_cli_verifier_uses_a_bound_object_and_checks_its_own_fixtures(self):
        for path, runtime, goal, malformed in (
                ("rates.py", "python", "Build a Python program that reads rates.txt and prints the sum.", True),
                ("sort.mjs", "node", "Write a Node CLI that sorts names from names.txt into sorted.txt.", False)):
            with self.subTest(runtime=runtime):
                calls = []
                target = {"runtime": runtime, "entry": path}
                assertion = ({"fixtures": {"rates.txt": "3\n7\n"}, "stdout_contains": "10"} if malformed else
                             {"fixtures": {"names.txt": "Zed\nAda"}, "outputs": {"sorted.txt": "Ada\nZed"}})

                def respond(body):
                    calls.append(body)
                    system, message = body["messages"]
                    self.assertNotIn("click_expect_change", system["content"])
                    self.assertNotIn("private-source", str(body))
                    self.assertEqual(json.loads(message["content"])["cli_target"], target)
                    plan = body["format"]
                    self.assertIn("cli", plan["required"])
                    cli = plan["properties"]["cli"]
                    self.assertEqual(cli["type"], "object")
                    for field, value in target.items():
                        self.assertEqual(cli["properties"][field]["enum"], [value])
                    for field in ("fixtures", "outputs"):
                        self.assertEqual(cli["properties"][field]["additionalProperties"]["type"], "string")
                    answer = {"design": "Check file behavior", "cli": {**target, **assertion}}
                    if malformed and len(calls) == 1:
                        answer["cli"] = "python rates.py"
                    return httpx.Response(200, json=native(body["model"], json.dumps(answer)))

                runner = EngineeringRun(self.broker, make_gateway(respond, pinned_model=LIGHT), AgentRegistry.load())
                budget = RunBudget(24000)
                budget.limit_calls(3)
                result = await runner._work(
                    replace(EngineeringPlan().nodes[1], strength="medium", route_goal=goal),
                    goal, {"base": BASE, "files": []}, SCOPE, "home", "run", budget,
                    lambda *args: self.events.append(args), context=[], replies=None, memory=None, state=None, persist=None,
                    initial={"action": "write", "path": path, "content": "private-source"})
                self.assertEqual(len(calls), 2 if malformed else 1)
                self.assertEqual(budget.calls, len(calls))
                self.assertEqual(result["contract"]["source_files"], [path])
                self.assertIsNone(result["contract"]["browser"])
                for key, value in {**target, **assertion}.items():
                    self.assertEqual(result["contract"]["cli"][key], value)

    async def test_post_draft_cli_checks_line_fixtures_and_distinguishes_output_files(self):
        goal = "Build a Python CLI that reads data/scores.txt with one value per line and prints the sum."
        source = {"path": "scores.py", "content": "private-source"}
        valid = {"fixtures": {"data/scores.txt": ["11", "23"]}, "stdout_contains": "34"}
        for case, request, proposal, expected in (
                ("correction", goal, {"fixtures": {"data/scores.txt": "1123"},
                 "outputs": {"stdout_contains": "34"}, "stdout_contains": "34"}, 2),
                ("protocol key", goal, dict(valid, outputs={"stdout_contains": "34"}), 2),
                ("protocol word", goal + " Include a check of the outputs.", dict(valid, outputs={"outputs": "34"}), 2),
                ("single line", goal, dict(valid, fixtures={"data/scores.txt": "1123\n \n"}), 2),
                ("wrong file", goal, dict(valid, fixtures={"other.txt": ["11", "23"]}), 2),
                ("missing input", goal, {"stdout_contains": "34"}, 2),
                ("embedded break", goal, dict(valid, fixtures={"data/scores.txt": ["1\n1", "23"]}), 2),
                ("wrong type", goal, dict(valid, fixtures={"data/scores.txt": [11, 23]}), 2),
                ("too many lines", goal, dict(valid, fixtures={"data/scores.txt": ["1"] * 33}), 2),
                ("too long", goal, dict(valid, fixtures={"data/scores.txt": ["1" * 256, "2" * 256]}), 2),
                ("typed lines", goal, valid, 1),
                ("hebrew", "כתוב תוכנית פייתון שקוראת מקובץ data/scores.txt מספר אחד בכל שורה, ומדפיסה סכום.",
                 valid, 1),
                ("explicit output", goal + " Also write the sum to a file named 'stdout_contains'.",
                 dict(valid, outputs={"stdout_contains": "34"}), 1),
                ("plain text", goal, dict(valid, fixtures={"data/scores.txt": "11\n23"}), 1)):
            with self.subTest(case=case):
                calls = []

                def respond(body):
                    calls.append(body)
                    cli = body["format"]["properties"]["cli"]
                    self.assertIn("fixtures", cli["required"])
                    self.assertIn("array", str(cli["properties"]["fixtures"]))
                    self.assertNotIn("private-source", str(body))
                    reported = proposal if len(calls) == 1 else valid
                    answer = {"design": "Check sum", "cli": {"runtime": "python", "entry": source["path"], **reported}}
                    return httpx.Response(200, json=native(body["model"], json.dumps(answer)))

                runner = EngineeringRun(self.broker, make_gateway(respond, pinned_model=LIGHT), AgentRegistry.load())
                budget = RunBudget(24000)
                budget.limit_calls(2)
                with patch("orchestration.engineering.develop", AsyncMock(return_value=[source])):
                    result = await runner._work(
                        EngineeringPlan().nodes[1], request, {"base": BASE, "files": []}, SCOPE, "home", "run",
                        budget, lambda *args: None, context=[], replies=None, memory=None, state=None, persist=None)
                self.assertEqual((len(calls), budget.calls), (expected, expected))
                cli = result["contract"]["cli"]
                self.assertEqual(cli["fixtures"], {"data/scores.txt": "11\n23"})
                self.assertEqual(cli["outputs"], {"stdout_contains": "34"} if case == "explicit output" else {})
                self.assertEqual(cli["stdout_contains"], "34")
                self.broker.call.assert_not_awaited()

    def test_cli_line_fixture_only_for_explicit_input_file_and_print_requests(self):
        from orchestration.engineering import _cli_line_input
        self.assertEqual(_cli_line_input("Read a file with one value per line and print the count."), "")
        self.assertEqual(_cli_line_input("Read ערכים.txt, one per line, and print the sum."), "ערכים.txt")
        for goal in ("Read grades.txt and print one value per line.",
                     "Write report.txt one record per line and print the row count.",
                     "Read grades.txt, one entry per line, and write the sum to totals.txt.",
                     "Read a value from grades.txt and print its square.",
                     "Read stdin one word per line and print the average."):
            with self.subTest(goal=goal):
                self.assertIsNone(_cli_line_input(goal))

    async def test_cli_verifier_rejects_changed_entry_or_missing_output_after_context_fallback(self):
        goal = "Build a Python CLI in main.py that prints the average."
        edits = [{"path": path, "content": "private-source"} for path in ("main.py", "helper.py")]
        for proposed in ({"entry": "helper.py", "stdout_contains": "5"}, {"entry": "main.py"},
                         {"entry": "main.py", "outputs": {"other.txt": "5"}},
                         {"entry": "main.py", "fixtures": {"helper.py": "5"}, "stdout_contains": "5"}):
            with self.subTest(proposed=proposed):
                calls = []

                def respond(body):
                    calls.append(body)
                    self.assertEqual(json.loads(body["messages"][-1]["content"])["cli_target"]["entry"], "main.py")
                    answer = {"design": "Check average", "cli": {"runtime": "python", **proposed}}
                    return httpx.Response(200, json=native(body["model"], json.dumps(answer)))

                runner = EngineeringRun(self.broker, make_gateway(respond, pinned_model=LIGHT), AgentRegistry.load())
                events = []
                with patch("orchestration.engineering.develop", AsyncMock(return_value=edits)):
                    with self.assertRaises(EngineeringProposalRejected):
                        await runner._work(
                            EngineeringPlan().nodes[1], goal, {"base": BASE, "files": []}, SCOPE, "home", "run",
                            RunBudget(24000), lambda *args: events.append(args),
                            context=[{"role": "user", "content": "א" * 350}] * 3, replies=None,
                            memory=None, state=None, persist=None)
                self.assertEqual(len(calls), 2)
                self.assertTrue(any(k == "model.route" and d.get("failure_reason") == "local_context"
                                    and not d["dispatched"] for k, d in events))
                self.assertNotIn("private-source", str(events))
                self.broker.call.assert_not_awaited()

    def test_only_unambiguous_draft_scripts_get_cli_guidance(self):
        from orchestration.engineering import _draft_cli_target
        known = {"runtime": "python", "entry": "src/main.py"}
        sources = ["src/main.py", "src/helper.py"]
        self.assertEqual(_draft_cli_target("Update the CLI", sources, {"cli": known}), known)
        self.assertEqual(_draft_cli_target("כתוב תוכנית פייתון שמדפיסה את הממוצע", [sources[0]], {}), known)
        self.assertEqual(_draft_cli_target("Build a Node.js CLI in ./src/app.js", ["src/app.js", "lib.js"], {}),
                         {"runtime": "node", "entry": "src/app.js"})
        for goal, inventory, saved in (
                ("Build a Python server that prints its address.", ["start.py"], {}),
                ("Build a Python library that prints diagnostics.", ["report.py"], {}),
                ("Build a web app with a CLI.", ["server.py"], {}),
                ("Build a Python script.", ["transform.py"], {}),
                ("Build a Python CLI.", ["run.js"], {}),
                ("Build a CLI in run.py.", ["helper.py"], {}),
                ("Create a script that prints the title.", ["pkg/__init__.py"], {}),
                ("Write a Node script that prints the title.", ["app.js", "home.html"], {}),
                ("Build a Python program that prints dates.", sources, {}),
                ("Update the CLI", sources, {"browser": {"server": "python", "entry": "src/main.py"}})):
            with self.subTest(goal=goal):
                self.assertIsNone(_draft_cli_target(goal, inventory, saved))

    async def test_anchor_recovery_sends_one_verified_source_and_omits_unrelated_bodies(self):
        original, other = "let score = 12;", "let unrelated = 42;"
        files = [dict(path=name, bytes=len(body), sha256=digest(body.encode()), excerpt=body)
                 for name, body in (("score.js", original), ("other.js", other))]
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        runner._fits = lambda *args: True
        runner._advice = AsyncMock(return_value=[])
        runner._model = AsyncMock(return_value={"steps": []})
        choices = [{"action": "patch", "path": "score.js", "old": "absent", "new": "14"},
                   {"action": "write", "path": "score.js", "content": "let score = 14;"}, {"action": "submit"}]
        runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(row), model="fixture")
                                                  for row in choices])
        await runner._work(EngineeringPlan().nodes[1], "Update the score", {"base": BASE, "files": files},
                           SCOPE, "home", "run", RunBudget(24000), lambda *args: None,
                           context=[], replies=None, memory=None, state=None, persist=None)
        correction = runner._generate.await_args_list[1].args[2]
        self.assertEqual(correction.count(original), 1)
        self.assertNotIn(other, correction)
        self.assertEqual([call["action"]["name"] for call in self.calls], ["inspect"])

    async def test_truncated_action_retries_a_patch_against_verified_source_or_stops_safely(self):
        path, source = "reading.py", "print(40 + 1)"
        sha = digest(source.encode())
        workspace = {"base": BASE, "files": [{"path": path, "sha256": sha, "excerpt": source,
                                               "bytes": len(source.encode())}]}
        checks = {"entry": path, "runtime": "python", "stdout_contains": "42"}
        for pin, limit, repeat in ((None, 3, False), (LIGHT, 3, False), (LIGHT, 3, True), (LIGHT, 1, False)):
            with self.subTest(pin=pin, limit=limit, repeat=repeat):
                self.calls.clear()
                calls, events = [], []

                def respond(body):
                    calls.append(body)
                    if len(calls) == 1 or repeat:
                        # Even a parseable truncated response cannot authorize a write.
                        answer = {"action": "write", "path": path, "content": "private-truncated-value"}
                        return httpx.Response(200, json={**native(body["model"], json.dumps(answer)), "done_reason": "length"})
                    answer = ({"action": "patch", "path": path, "old": "+ 1", "new": "+ 2"}
                              if len(calls) == 2 else {"action": "submit"})
                    return httpx.Response(200, json=native(body["model"], json.dumps(answer)))

                runner = EngineeringRun(self.broker, make_gateway(respond, pinned_model=pin), AgentRegistry.load())
                budget = RunBudget(24000)
                budget.limit_calls(limit)
                work = runner._work(EngineeringPlan().nodes[1], "Correct the reading", workspace,
                                    SCOPE, "home", "run", budget, lambda *args: events.append(args),
                                    context=[], replies=None, memory=None, state=None, persist=None,
                                    contract={"cli": checks})
                if repeat or limit == 1:
                    with self.assertRaises(EngineeringProposalRejected if repeat else BudgetExceeded) as caught:
                        await work
                    self.assertFalse(self.calls)
                    self.assertEqual(len(calls), 2 if repeat else 1)
                    if repeat:
                        self.assertEqual(caught.exception.diagnostic,
                                         {"stage": "implementation", "reason": "output_limit", "attempt": 2})
                else:
                    result = await work
                    self.assertEqual(len(calls), 3)
                    self.assertEqual(result["edits"], [{"path": path, "expected_sha256": sha, "content": "print(40 + 2)"}])
                    self.assertEqual([row["action"]["name"] for row in self.calls], ["inspect"])
                    self.assertEqual(calls[0]["model"] == calls[1]["model"], pin is not None)
                self.assertEqual(budget.calls, len(calls))
                self.assertNotIn("private-truncated-value", json.dumps([calls, events]))
                if len(calls) > 1:
                    messages = calls[1]["messages"]
                    self.assertIn("one small patch", messages[0]["content"])
                    retry = json.loads(messages[-1]["content"])
                    self.assertEqual(retry["inspected_source"], {path: source})
                    self.assertEqual(retry["frozen_checks"], checks)

    async def test_repeated_inspection_refocuses_on_the_checked_source(self):
        calls, events = [], []
        def respond(body):
            calls.append(json.loads(body["messages"][-1]["content"]))
            action = ({"action": "inspect"} if len(calls) <= 2 else
                      {"action": "patch", "path": "units.py", "old": "2", "new": "3"})
            if len(calls) == 4:
                action = {"action": "submit"}
            return httpx.Response(200, json=native(body["model"], json.dumps(action)))

        runner = EngineeringRun(self.broker, make_gateway(respond), AgentRegistry.load())
        checks = {"entry": "units.py", "runtime": "python", "stdout_contains": "3"}
        result = await runner._work(
            EngineeringPlan().nodes[2], "Correct the unit count", {"base": BASE, "files": []},
            SCOPE, "home", "run", RunBudget(24000), lambda *args: events.append(args),
            context=[], replies=None, memory=None, state=None, persist=None,
            previous=[{"path": "units.py", "content": "print(2)"}],
            failure=json.dumps({"error": "cli_assertion_failed"}), contract={"cli": checks})
        self.assertEqual(calls[-1]["current_source"], {"units.py": "print(2)"})
        self.assertNotIn("omitted_draft_files", calls[-1])
        self.assertEqual(calls[-1]["frozen_checks"], checks)
        self.assertTrue(any(d.get("strategy") == "focused_patch" for _, d in events))
        self.assertEqual(result["edits"][0]["content"], "print(3)")
        self.assertEqual(len(self.calls), 2)

        # Repeated inspection before verification can also use the complete
        # draft, without automatically submitting it or fabricating a failure.
        calls.clear()
        events.clear()
        self.calls.clear()
        result = await runner._work(
            EngineeringPlan().nodes[1], "Print the unit count", {"base": BASE, "files": []},
            SCOPE, "home", "run", RunBudget(24000), lambda *args: events.append(args),
            context=[], replies=None, memory=None, state=None, persist=None,
            previous=[{"path": "units.py", "content": "print(2)"}], contract={"cli": checks},
            initial=None)
        self.assertEqual(calls[2]["current_source"], {"units.py": "print(2)"})
        self.assertNotIn("failure_evidence", calls[2])
        self.assertTrue(any(d.get("strategy") == "focused_patch" for _, d in events))
        self.assertEqual(result["edits"][0]["content"], "print(3)")

    async def _repeat_draft_read(self, *, react=False, oversized=False, blocked=False):
        from execution.web_builds import REACT

        path = "src/App.tsx" if react else "total.py"
        draft = ("export default function App(){return <output id=\"sum\">{5+1}</output>;}"
                 if react else "print(5+1)")
        draft += "\n" + ("//" if react else "#") + "x" * (22000 if oversized else 2500)
        files = ({name: body.decode() for name, body in REACT.starter().items()} if react
                 else {"data.py": "#" + "y" * 22000})
        files[path] = draft
        workspace = {"base": BASE, "files": []}
        if react:
            workspace["selected_web_build"] = REACT.profile
            contract = {"browser": {"entry": "dist", "server": "static", "actions": [
                {"type": "expect_text_exact", "selector": "#sum", "text": "7"}]}, "build_outputs": list(REACT.outputs)}
        else:
            workspace["files"] = [{"path": path, "sha256": digest(b"print(0)")}]
            contract = {"cli": {"entry": path, "runtime": "python", "stdout_contains": "7"}}
        failure = {"error": "browser_assertion_failed" if react else "cli_assertion_failed"}
        if react:
            failure["candidate_recovery"] = {"strategy": "inspect_and_repair", "reason": "repeated_failure"}
        requests = []

        def respond(body):
            self.assertEqual(body["options"]["num_ctx"], 16384)
            data = json.loads(body["messages"][-1]["content"])
            requests.append(data)
            choice = {"action": "read", "path": path, "limit": 96}
            if data.get("feedback") == "repeated_action" and data.get("current_source", {}).get(path) == draft:
                choice = ({"action": "write", "path": REACT.lockfile, "content": "replacement"} if blocked else
                          {"action": "patch", "path": path, "old": "5+1", "new": "5+2"})
            return httpx.Response(200, json=native(body["model"], json.dumps(choice)))

        async def observe(project, op, args):
            row = await self.probe(project, op, args)
            if row["action"] == "read":
                row.update(source_excerpt(path, draft, 0, args["action"]["limit"]))
            return row

        self.broker.call.side_effect = observe
        gateway = make_gateway(respond, env={"MODEL_CONTEXT_TOKENS": "16384"})
        gateway.resources.context_limit = 16384
        runner = EngineeringRun(self.broker, gateway, AgentRegistry.load())
        budget = RunBudget(36000)
        work = runner._work(EngineeringPlan(adaptive=True).nodes[2], "Show the sum of five and two", workspace,
                            SCOPE, "home", "run", budget, lambda *a: self.events.append(a), context=[], replies=None,
                            memory=None, state=None, persist=lambda state: self.records.append(deepcopy(state)),
                            initial={"action": "inspect"} if react else None, contract=contract,
                            previous=[{"path": name, "content": text} for name, text in files.items()],
                            failure=json.dumps(failure))
        if oversized or blocked:
            with self.assertRaises(ExecutionError) as stopped:
                await work
            self.assertEqual(stopped.exception.code, "stalled")
            self.assertEqual(self.records[-1]["files"], files)
            self.assertFalse(self.records[-1]["submitted"])
        else:
            edits = (await work)["edits"]
            self.assertEqual({e["path"]: e["content"] for e in edits}, {**files, path: draft.replace("5+1", "5+2")})
            self.assertEqual(edits[-1]["expected_sha256"], None if react else digest(b"print(0)"))
        self.assertEqual([a["action"]["name"] for a in self.calls],
                         (["inspect"] if react else []) + ["read"] + ([] if oversized or blocked else ["inspect"]))
        self.assertEqual(budget.calls, 4 if blocked else 3)
        self.assertTrue(all(not cursor["read"] and not cursor["partial"] for cursor in self.records))
        focus = requests[2]
        self.assertEqual(focus["frozen_checks"], contract["browser" if react else "cli"])
        self.assertEqual(json.loads(focus["failure_evidence"]), failure)
        self.assertEqual(any(d.get("strategy") == "focused_patch" for _, d in self.events), not oversized)
        if oversized:
            self.assertNotIn("omitted_draft_files", focus)
            self.assertEqual(focus["observation"]["content"], draft[:96])
        else:
            shown = {name: text for name, text in files.items() if (REACT.editable(name) if react else name == path)}
            self.assertEqual(focus["current_source"], shown)
            self.assertEqual(set(focus["omitted_draft_files"]), files.keys() - shown.keys())
            self.assertEqual(set(focus["draft"]), files.keys())

    async def test_repeated_read_refocuses_without_locked_react_boilerplate(self):
        await self._repeat_draft_read(react=True)

    async def test_repeated_read_keeps_one_whole_draft_file_with_its_original_hash(self):
        await self._repeat_draft_read()

    async def test_unfittable_read_keeps_its_actual_window_and_stalls(self):
        await self._repeat_draft_read(react=True, oversized=True)

    async def test_repeated_read_does_not_grant_a_write_to_the_omitted_lock(self):
        await self._repeat_draft_read(react=True, blocked=True)

    async def test_empty_draft_read_recovery_constrains_only_the_first_write(self):
        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"})
        gateway.uses_ollama = True
        runner = EngineeringRun(self.broker, gateway, AgentRegistry.load())
        runner._advice = AsyncMock(return_value=[])
        write = {"action": "write", "path": "units.py", "content": "print(12)"}
        runner._generate = AsyncMock(side_effect=[
            SimpleNamespace(text=json.dumps(action), model="fixture:local")
            for action in ({"action": "read", "path": "missing.py"}, write, {"action": "submit"})])
        await runner._work(
            EngineeringPlan().nodes[1], "Build a Python CLI that prints twelve.",
            {"base": BASE, "files": []}, SCOPE, "home", "run", RunBudget(24000), lambda *_: None,
            context=[], replies=None, memory=None, state=None, persist=None,
            contract={"cli": {"entry": "units.py", "runtime": "python", "stdout_contains": "12"}})
        first, retry, submit = runner._generate.await_args_list
        self.assertNotIn('"action":"read"', first.args[1])
        self.assertIsNone(first.kwargs["response_schema"])
        self.assertEqual(retry.kwargs["response_schema"]["properties"]["action"], {"const": "write"})
        self.assertEqual(retry.kwargs["strengthen_after"], "fixture:local")
        self.assertIn('"action":"read"', submit.args[1])
        self.assertIsNone(submit.kwargs["response_schema"])
        self.assertEqual([row["action"]["name"] for row in self.calls], ["inspect"])

    async def test_truncated_new_file_only_expands_the_corrective_action_within_budget(self):
        calls = []
        put = {"action": "write", "path": "count.py", "content": "print(6 * 7)"}

        def send(request):
            calls.append(json.loads(request.content))
            answer = put if len(calls) < 3 else {"action": "submit"}
            return httpx.Response(200, json={"model": "fixture:local", "choices": [
                {"message": {"content": json.dumps(answer)}, "finish_reason": "length" if len(calls) == 1 else "stop"}],
                "usage": {"prompt_tokens": 150, "completion_tokens": 30}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(send))
        runner = EngineeringRun(self.broker, gateway, AgentRegistry.load())
        budget = RunBudget(24000)
        budget.limit_calls(3)
        result = await runner._work(
            EngineeringPlan().nodes[1], "Build a Python CLI to calculate six times seven.",
            {"base": BASE, "files": []}, SCOPE, "home", "run", budget, lambda *args: self.events.append(args),
            context=[], replies=None, memory=None, state=None, persist=None,
            contract={"cli": {"entry": put["path"], "runtime": "python", "stdout_contains": "42"}})
        self.assertEqual([call["max_tokens"] for call in calls], [3600, 5400, 3600])
        self.assertEqual(budget.calls, 3)
        self.assertEqual([row["action"]["name"] for row in self.calls], ["inspect"])
        self.assertEqual(result["edits"][0]["content"], put["content"])
        self.assertEqual([d["strategy"] for k, d in self.events if k == "engineering.adapting"], ["compact_write"])

    async def test_rejected_inspection_edit_leaves_no_coverage_for_a_different_decision(self):
        original = "export const size = 12;"
        workspace = {"base": BASE, "files": [{"path": "unit.js", "sha256": digest(original.encode())}]}
        patch = {"action": "patch", "path": "unit.js"}
        replace = {"action": "write", "path": "unit.js", "content": "export const size = 16;"}
        for rejected in (patch, dict(patch, old="absent", new="replacement")):
            with self.subTest(rejected=rejected):
                self.records.clear()
                with self.assertRaisesRegex(InvalidReport, "read_entire_file_before_edit"):
                    await self.work(InspectedEdit(rejected, original), replace, replace, workspace=workspace)
                self.assertTrue(all(not s["read"] for s in self.records))
                self.assertEqual(self.calls, [])
        with self.assertRaisesRegex(ExecutionError, "does not match"):
            await self.work(InspectedEdit(replace, "stale"), workspace=workspace)

    async def test_budget_reserves_checks_after_full_draft_reread_but_not_partial_evidence(self):
        source = 'print("sample")'
        for complete in (True, False):
            with self.subTest(complete=complete):
                budget = RunBudget(24000, timeout_seconds=60)
                budget.limit_calls(5)
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args: True
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                decisions = iter([{"action": "write", "path": "report.py", "content": source},
                                  {"action": "read", "path": "report.py"}, {"action": "submit"}])

                async def decide(*args, **kwargs):
                    budget.calls += 1
                    return SimpleNamespace(text=json.dumps(next(decisions)), model="fixture")

                async def observe(project, op, args):
                    result = await self.probe(project, op, args)
                    if result["action"] == "read":
                        result.update(path="report.py", offset=0, content=source if complete else source[:4],
                                      next_offset=None if complete else 4)
                    return result

                self.broker.call.side_effect = observe
                runner._generate = decide
                await runner._work(EngineeringPlan().nodes[1], "Produce a short report", {"base": BASE, "files": []},
                                   SCOPE, "home", "run", budget, lambda *args: None, context=[], replies=None,
                                   memory=None, state=None, persist=None)
                self.assertEqual(budget.calls, 2 if complete else 3)
                runner._model.assert_awaited_once()

    async def test_closed_inventory_moves_to_verification_only_after_last_confirmed_write(self):
        manifest = ["index.html", "theme.css"]
        first = {"action": "write", "path": manifest[0], "content": "<p>Draft</p>"}
        last = {"action": "write", "path": manifest[1], "content": "p {color: red}"}
        result = await self.work(first, last, manifest=manifest, required=manifest)
        self.assertEqual([row["path"] for row in result], manifest)
        self.assertEqual(self.records[-1]["action_engine"]["decisions"], 2)
        self.assertTrue(self.records[-1]["submitted"])
        self.assertEqual([row["action"]["name"] for row in self.calls], ["inspect", "inspect"])
        # A model can still probe or coordinate further edits before verification.
        revised = await self.work(first, {**last, "continue": True}, {"action": "lint"},
                                  {**first, "content": "<p>Complete</p>"}, manifest=manifest)
        self.assertEqual(revised[0]["content"], "<p>Complete</p>")
        self.assertEqual(self.calls[-2]["action"]["name"], "lint")
        self.broker.call.side_effect = ExecutionError("scope_denied", "No authority")
        with self.assertRaisesRegex(ExecutionError, "No authority"):
            await self.work(first, manifest=[first["path"]])
        self.assertFalse(self.records[-1]["submitted"])

    async def test_frozen_inventory_cannot_be_dropped_by_submitting_or_repairing(self):
        put = {"action": "write", "path": "entry.js", "content": "let x = 1"}
        submit = {"action": "submit"}
        with self.assertRaises(InvalidReport):
            await self.work(put, submit, submit, required=["entry.js", "helper.js"])
        with self.assertRaises(ExecutionError):
            await self.work(dict(put, path="second.js"), manifest=["entry.js"],
                            previous=[{"path": "entry.js", "content": "let x = 0"}])
        self.assertEqual(len(await self.work(
            {**put, "continue": True}, dict(put, path="helper.js"),
            contract={"source_files": ["entry.js", "helper.js"]}, failure="diagnostic",
            previous=[{"path": "entry.js", "content": "let x = 0"}],
        )), 2)
        repaired = await self.work(submit, put, contract={"source_files": ["entry.js"]},
                                   failure="original failed", previous=[{"path": "entry.js", "content": "let x = 0"}])
        self.assertEqual(repaired[0]["content"], "let x = 1")
        self.assertIn("repair_before_resubmitting", [row.get("reason") for _, row in self.events])

    async def test_no_missing_or_failed_browser_replays_and_large_evidence(self):
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        receipts = [{"id": str(i).zfill(32), "argv": ["node", "--check", f"file{i}.js"],
                     "duration_ms": 2, "exit_code": 0} for i in range(160)]
        self.broker.call.side_effect = None
        plan = {"browser": {"entry": "."}, "replay_previous_browser": True}
        request = runner._verification_request(BASE, [], plan, None, False)
        expected = [{"actions": [["expect_text_exact", "h1", title]]} for title in ("Start", "Next")]

        async def verify(replays, contracts=expected):
            self.broker.call.return_value = {
                "ok": True, "browser": {"passed": True}, "browser_replays": replays, "commands": receipts,
                "verification_sha256": verification_digest("home", request, contracts), "archive_sha256": "b" * 64,
                "source_sha256": BASE, "ticket": "a" * 32}
            return await runner._verify("home", EngineeringPlan().nodes[2], BASE, [], plan,
                                        lambda _, d: self.events.append(d), expected_replays=expected)

        passed = {"passed": True}
        for missing in ([], [passed], [passed, {"passed": False}]):
            with self.assertRaises(ExecutionError):
                await verify(missing)
        with self.assertRaisesRegex(ExecutionError, "required verification evidence"):
            await verify([passed, passed], contracts=[expected[0], expected[0]])
        result = await verify([passed, passed])
        self.assertEqual(result["commands"], receipts)
        self.assertEqual(self.events[-1]["command_count"], len(receipts))
        self.assertLess(len(json.dumps(self.events[-1]).encode()), 16384)

    def test_an_older_replay_does_not_prove_the_immediate_parent_was_checked(self):
        def contract(title):
            return {"browser": {"actions": [{"type": "expect_text_exact", "selector": "h1", "text": title}]}}

        evidence = {"commands": [], "browser": {"passed": True}, "source_sha256": BASE,
                    "archive_sha256": "b" * 64, "browser_replays": [{"passed": True}]}
        parent = dict(contract("Second"), browser_replays=[contract("First")["browser"]])
        delivery = {"source_sha256": BASE, "download_url": "/d/fixture"}
        result = EngineeringRun._result(EngineeringPlan(), "Revise", contract("Third"), evidence,
                                        delivery=delivery, earlier_checks=parent)
        self.assertEqual(result["engineering"]["coverage"]["previous"], "not_run")
        self.assertIn("not rerun", result["answer"])

    def test_attribution_excludes_repository_mirrors_and_credentials(self):
        memory = engineering_memory({"method": "lexical", "items": [
            {"reference": "memory:" + "a" * 32 + "@1", "category": "repository", "excerpt": "mirror"},
            {"reference": "memory:" + "b" * 32 + "@1", "excerpt": "token=internal"},
            {"reference": "memory:" + "c" * 32 + "@3", "excerpt": "safe", "source": "not public"},
        ]})
        self.assertEqual(memory["items"], [{"id": "c" * 32, "revision": 3, "excerpt": "safe",
                                            "reference": "memory:" + "c" * 32 + "@3",
                                            "title": "memory:" + "c" * 32 + "@3"}])
        live = dict(revision=3, status="active", conflict=False, model_context=True, category="decision", content="safe")
        self.assertEqual(engineering_memory(memory, lookup=lambda _: live), memory)
        for change in (dict(model_context=False), dict(revision=4), dict(conflict=True), dict(status="stale")):
            self.assertFalse(engineering_memory(memory, lookup=lambda _: live | change)["items"])
        self.assertFalse(engineering_memory(memory, lookup={}.__getitem__)["items"])
        for marker in ("סיסמה", "Cookie", "API key"):
            current = dict(live, content=marker + ": fixture\n" + "." * 4096 + "safe")
            self.assertFalse(engineering_memory(memory, lookup=lambda _: current)["items"])

    async def test_light_work_skips_advice_and_specialists_cannot_call_tools(self):
        runner = EngineeringRun(self.broker, SimpleNamespace(resources=SimpleNamespace(parallelism=2)),
                                AgentRegistry.load())
        runner._generate = AsyncMock(return_value=SimpleNamespace(text="Inspect the boundary"))
        for strength in ("weak", "deep"):
            step = replace(EngineeringPlan().nodes[1], strength=strength)
            advice = await runner._advice(step, "1. Build a server\n2. Test a database", RunBudget(), lambda *_: None)
            self.assertEqual(len(advice), 2 if strength == "deep" else 0)
        self.broker.call.assert_not_awaited()


class AdaptiveChatTests(unittest.IsolatedAsyncioTestCase):
    async def test_auto_medium_post_draft_browser_correction_preserves_sources_and_fails_closed(self):
        goal = "Build a website to calculate the area of a rectangle from its width and height."
        sources = {
            "index.html": '<html><link href="app.css"><input id="width"><input id="height">'
                          '<button id="measure" type="button">Measure</button><output id="area"></output>'
                          '<script src="app.js" defer></script></html>\n',
            "app.js": 'const field = id => document.getElementById(id); field("measure").onclick = () => '
                      'field("area").textContent = field("width").value * field("height").value;\n',
            "app.css": "input { max-width: 100%; }\n",
        }
        snapshot = {name: source.encode() for name, source in sources.items()}
        fields = {"#width": "3", "#height": "4"}
        sentinel = "private_proposal_value"
        fixed = {**snapshot, "app.css": snapshot["app.css"] + b"\n*, *::before, *::after { box-sizing: border-box; }\n"}

        def expected_source():
            return fixed if case == "layout" and operations.count("engineering.verify") == 2 else snapshot

        def command(files, argv, **options):
            self.assertEqual((files, argv), (expected_source(), ("node", "--check", "app.js")))
            return SimpleNamespace(exit_code=0, stdout="", stderr="", duration_ms=1, artifacts={})

        def browser(sandbox, files, check, **options):
            self.assertEqual(files, expected_source())
            self.assertEqual([(a.type, a.selector, a.text) for a in check.actions], [
                ("fill", "#width", "3"), ("fill", "#height", "4"), ("click_expect_change", "#measure", "12")])
            self.assertEqual(check.actions[-1].result_selector, "#area")
            if case == "layout" and files == snapshot:
                return {"passed": False, "error": "browser_assertion_failed", "viewports": [
                    {"width": 390, "status": 200, "document_width": 402,
                     "checks": [{"type": "http_status", "passed": True},
                                *({"type": a.type, "passed": True} for a in check.actions),
                                {"type": "responsive", "passed": False}]}]}, None
            return {"passed": True, "viewports": [], "error": None}, None

        class ObservedBroker(Broker):
            def dispatch(self, project, operation, args, **options):
                operations.append(operation)
                return super().dispatch(project, operation, args, **options)

        def send(body):
            payload = json.loads(body["messages"][-1]["content"])
            if "target_file" in payload:
                writes.append(payload["target_file"])
                answer = sources[writes[-1]]
            else:
                self.assertIn("browser_test_date", payload)
                checks.append(body["format"])
                if case == "valid":
                    proposal = {"design": "Area", "browser": {"actions": [
                        ["fill", "#width", "3"], ["fill", "#height", "4"],
                        ["click_expect_change", "#measure", "#area", "12"]]}}
                elif len(checks) == 1:
                    proposal = {"design": "Area", sentinel: "unexpected"}
                else:
                    self.assertIn("Previous rejection", body["messages"][0]["content"])
                    self.assertNotIn(sentinel, str(body["messages"]))
                    proposal = {"design": "Area", "independent": True, "scenarios": [{
                        "fields": fields, "button": "#measure", "result": "#measure" if reject else "#area",
                        "after": sentinel if reject else "12"}]}
                answer = json.dumps(proposal)
            return httpx.Response(200, json=native(body["model"], answer))

        for case in ("valid", "recovered", "overlap", "layout"):
            reject = case == "overlap"
            operations, writes, checks = [], [], []
            gateway = make_gateway(send, pinned_model=LIGHT)
            with self.subTest(case=case), TemporaryDirectory(dir="/tmp") as root, patch(
                    "backend.app.Gateway.from_env", return_value=gateway):
                async with services(Path(root), SimpleNamespace(run=command), client_role="OPERATOR",
                                    broker_factory=lambda *args: ObservedBroker(*args, browser=browser)) as (api, delivery):
                    route = "/api/projects/default/conversations"
                    chat = (await api.post(route, json={"title": "Area"})).raise_for_status().json()
                    path = f"{route}/{chat['id']}"
                    response = await api.post(path + "/messages", json={
                        "prompt": goal, "mode": "auto", "strength": "medium"})
                    self.assertEqual(response.status_code, 202)
                    row, events = await observe_run(api, f"{path}/runs/{response.json()['id']}", timeout=12)
                    self.assertEqual(row["strategy"], "engineering")
                    self.assertEqual(writes, list(sources))
                    self.assertEqual([e["detail"]["action"] for e in events if e["kind"] == "engineering.observed"],
                                     ["write"] * 3)
                    self.assertEqual(len(checks), 1 if case == "valid" else 2)
                    self.assertNotIn(sentinel, str((row["error"], events)))
                    diagnostics = [e["detail"] for e in events if e["kind"] == "engineering.draft_diagnostic"]
                    if case != "valid":
                        self.assertEqual(diagnostics[0]["issue"], "extra_forbidden")
                        self.assertIn("scenarios", checks[-1]["required"])
                        props = checks[-1]["properties"]["scenarios"]["items"]["properties"]
                        self.assertEqual(set(props["fields"]["properties"]), set(fields))
                        self.assertFalse(props["fields"]["additionalProperties"])
                        self.assertEqual(props["button"]["enum"], ["#measure"])
                        self.assertEqual(props["result"]["enum"], ["#area"])
                        self.assertEqual(set(props["also"]["properties"]), {"#area"})
                        self.assertNotIn("enum", props["after"])
                    if reject:
                        self.assertEqual(row["status"], "failed")
                        self.assertFalse(row["result"])
                        self.assertNotIn("engineering.verify", operations)
                        self.assertNotIn("engineering.deliver", operations)
                        self.assertEqual(delivery.publish_count, 0)
                        failure = row["error"]
                        self.assertEqual((failure["stage"], failure["attempt"], failure["reason"]),
                                         ("design", 2, "browser_scenario_overlap"))
                        self.assertEqual(failure["layer"], "verification_plan")
                        self.assertEqual(diagnostics[-1]["category"], failure["reason"])
                    else:
                        self.assertEqual(row["status"], "completed", row["error"])
                        self.assertEqual(operations.count("engineering.verify"), 2 if case == "layout" else 1)
                        self.assertEqual(delivery.publish_count, 1)
                        self.assertEqual(row["result"]["delivery"]["source_sha256"], fingerprint(expected_source()))

    async def test_auto_medium_rejects_empty_design_before_verification(self):
        await self._exercise_design(reject=True)

    async def test_auto_medium_valid_design_goes_straight_to_verified_delivery(self):
        await self._exercise_design(reject=False)

    async def _exercise_design(self, *, reject):
        operations, designs = [], []
        source = "print(24 * 60)"

        class ScopedBroker(Broker):
            def dispatch(self, project, operation, args, **options):
                operations.append(operation)
                result = super().dispatch(project, operation, args, **options)
                if operation in {"probe", "engineering.inspect"}:
                    result.pop("engineering_explore", None)
                return result

        class Commands:
            def run(self, files, argv, **options):
                if files != {"day.py": source.encode()} or argv not in (
                        ("python", "-m", "compileall", "-q", "."), ("python", "day.py")):
                    raise AssertionError("Unexpected command or source")
                return SimpleNamespace(exit_code=0, stderr="", stdout="1440", duration_ms=1, artifacts={})

        def send(request):
            messages = json.loads(request.content)["messages"]
            if messages[0]["content"].startswith("Software delivery intent"):
                answer = {"intent": "build", "target": "source"}
            elif "browser_test_date" in json.loads(messages[-1]["content"]):
                designs.append(messages[0]["content"])
                answer = {} if reject else {"design": "Convert hours to minutes", "cli": {
                    "runtime": "python", "entry": "day.py", "stdout_contains": "1440"}}
            else:
                answer = {"edits": [{"path": "day.py", "content": source}]}
            return httpx.Response(200, json={"model": "fixture:local", "choices": [
                {"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 150, "completion_tokens": 30}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(send))
        with TemporaryDirectory(dir="/tmp") as root, patch("backend.app.Gateway.from_env", return_value=gateway):
            async with services(Path(root), Commands(), broker_factory=ScopedBroker,
                                client_role="OPERATOR") as (api, publication):
                route = "/api/projects/default/conversations"
                created = (await api.post(route, json={"title": "Minutes"})).raise_for_status().json()
                chat = f"{route}/{created['id']}"
                response = await api.post(chat + "/messages", json={
                    "mode": "auto", "strength": "medium",
                    "prompt": "Build a Python CLI named day.py that prints the number of minutes in a day.",
                })
                row, events = await observe_run(api, f"{chat}/runs/{response.raise_for_status().json()['id']}",
                                                timeout=12)
                self.assertEqual(row["strategy"], "engineering")
                self.assertIn("engineering.inspect", operations)
                self.assertNotIn("engineering.explore", operations)
                if reject:
                    self.assertEqual(row["status"], "failed")
                    self.assertFalse(row["result"])
                    self.assertEqual(publication.publish_count, 0)
                    self.assertNotIn("engineering.verify", operations)
                    self.assertNotIn("engineering.deliver", operations)
                    self.assertEqual(len(designs), 3)
                    self.assertNotEqual(designs[1], designs[2])
                    failure = row["error"]
                    self.assertEqual(failure["code"], "verification_failed")
                    self.assertEqual((failure["stage"], failure["reason"], failure["attempt"]),
                                     ("design", "proposal_schema", 3))
                    self.assertEqual((failure["field"], failure["issue"]), ("design", "missing"))
                    self.assertEqual([e["detail"]["error"] for e in events if e["kind"] == "node.failed"], [failure])
                else:
                    self.assertEqual(row["status"], "completed", row.get("error"))
                    self.assertEqual(len(designs), 1)
                    self.assertEqual(operations.count("engineering.verify"), 1)
                    self.assertEqual(publication.publish_count, 1)
                    self.assertEqual(row["result"]["delivery"]["source_sha256"], fingerprint({"day.py": source.encode()}))
                    self.assertFalse(any(e["kind"] == "engineering.proposal_rejected" for e in events))

    async def test_auto_medium_changes_strategy_when_a_failed_candidate_returns(self):
        await self._exercise_candidate_recovery(can_fix=True)

    async def test_auto_medium_exhausts_repeated_repairs_without_delivery_or_resume(self):
        await self._exercise_candidate_recovery(can_fix=False)

    async def test_auto_medium_resumes_the_same_recovery_without_rechecking_failed_drafts(self):
        await self._exercise_candidate_recovery(can_fix=True, interrupt=True)

    async def _exercise_candidate_recovery(self, *, can_fix, interrupt=False):
        goal = "Build a Python CLI script named answer.py that prints the number 81."
        original, repeated, fixed = "print(9*2)", "print(9+2)", "print(9**2)"
        observed, corrections = [], []
        interrupted = False

        class ObservedBroker(Broker):
            def dispatch(self, project, operation, args, **options):
                nonlocal interrupted
                if operation in {"engineering.explore", "engineering.verify"}:
                    action = args.get("action", {}).get("name", "verify")
                    edits = [edit["content"] for edit in args.get("edits", [])]
                    if (interrupt and not interrupted and action == "inspect" and edits == [original]
                            and ("verify", [repeated]) in observed):
                        interrupted = True
                        raise ExecutionError("broker_unavailable", "Synthetic interruption during recovery")
                    observed.append((action, edits))
                return super().dispatch(project, operation, args, **options)

        class Commands:
            def run(self, files, argv, **options):
                source = files["answer.py"].decode()
                if set(files) != {"answer.py"} or source not in {original, repeated, fixed}:
                    raise AssertionError("Unexpected fixture source")
                if argv == ("python", "-m", "compileall", "-q", "."):
                    compile(source, "answer.py", "exec")
                    return SimpleNamespace(exit_code=0, stderr="", stdout="", duration_ms=1, artifacts={})
                if argv != ("python", "answer.py"):
                    raise AssertionError("Unexpected fixture command")
                result = subprocess.run([sys.executable, "-I", "-c", source], capture_output=True, text=True,
                                        check=False, timeout=3)
                return SimpleNamespace(exit_code=result.returncode, stderr=result.stderr, stdout=result.stdout,
                                       duration_ms=1, artifacts={})

        def send(request):
            messages = json.loads(request.content)["messages"]
            payload = json.loads(messages[-1]["content"])
            if messages[0]["content"].startswith("Software delivery intent"):
                answer = {"intent": "build", "target": "source"}
            elif "browser_test_date" in payload:
                answer = {"design": "Check the requested stdout", "cli": {
                    "runtime": "python", "entry": "answer.py", "stdout_contains": "81"}}
            elif "failure_evidence" in payload:
                corrections.append(payload)
                self.assertEqual(payload["frozen_checks"]["stdout_contains"], "81")
                changed_strategy = len(corrections) > 2
                if changed_strategy:
                    evidence = json.loads(payload["failure_evidence"])
                    self.assertEqual(evidence["error"], "cli_assertion_failed")
                    self.assertIn("candidate_recovery", evidence)
                    self.assertEqual(payload["current_source"]["answer.py"], original)
                replacement = "9**2" if changed_strategy and can_fix else "9+2"
                answer = {"action": "patch", "path": "answer.py", "old": "9*2", "new": replacement}
            elif payload.get("draft"):
                answer = {"action": "submit"}
            else:
                answer = {"action": "write", "path": "answer.py", "content": original}
            return httpx.Response(200, json={"model": "fixture:local", "choices": [
                {"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 150, "completion_tokens": 30}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(send))
        with TemporaryDirectory(dir="/tmp") as root, patch("backend.app.Gateway.from_env", return_value=gateway):
            async with services(Path(root), Commands(), broker_factory=ObservedBroker,
                                client_role="OPERATOR") as (api, publication):
                route = "/api/projects/default/conversations"
                created = (await api.post(route, json={"title": "Adaptive recovery"})).raise_for_status().json()
                chat = f"{route}/{created['id']}"
                response = await api.post(chat + "/messages", json={"prompt": goal, "mode": "auto", "strength": "medium"})
                run_path = f"{chat}/runs/{response.raise_for_status().json()['id']}"
                row, events = await observe_run(api, run_path, timeout=12)
                if interrupt:
                    self.assertTrue(interrupted)
                    self.assertEqual(row["error"]["code"], "broker_unavailable")
                    self.assertTrue(row["resumable"])
                    self.assertEqual(publication.publish_count, 0)
                    (await api.post(run_path + "/resume", json={})).raise_for_status()
                    row, events = await observe_run(api, run_path, timeout=12)
                checked = [edits for action, edits in observed if action == "verify"]
                strategies = [(event["detail"]["strategy"], event["detail"]["attempt"]) for event in events
                              if event["kind"] == "run.stage" and event["detail"].get("reason") == "repeated_candidate"]
                self.assertEqual((row["strategy"], row["status"]),
                                 ("engineering", "completed" if can_fix else "failed"), row.get("error"))
                self.assertIn(("inspect", [original]), observed[observed.index(("verify", [repeated])) + 1:])
                if can_fix:
                    self.assertEqual(checked, [[original], [repeated], [fixed]])
                    self.assertEqual(len(corrections), 3)
                    self.assertEqual(strategies, [("inspect_and_repair", 3)] * (2 if interrupt else 1))
                    delivery = row["result"]["delivery"]
                    self.assertEqual(delivery["source_sha256"], fingerprint({"answer.py": fixed.encode()}))
                    self.assertEqual(delivery["download_url"], publication.last_url)
                    self.assertEqual(publication.publish_count, 1)
                    self.assertTrue(row["result"]["simulated"])
                else:
                    self.assertEqual(checked, [[original], [repeated]])
                    self.assertEqual(len(corrections), 4)
                    self.assertEqual(strategies, [("inspect_and_repair", 3), ("rework_behavior", 4)])
                    self.assertEqual(row["error"]["code"], "checks_failed")
                    self.assertEqual(row["error"]["recovery"], {
                        "checked_candidates": 2, "repair_attempts": 4, "strategy_switches": 2})
                    self.assertFalse(row["resumable"])
                    self.assertFalse(row["result"])
                    self.assertEqual(publication.publish_count, 0)
                    self.assertEqual((await api.post(run_path + "/resume")).status_code, 409)

    async def test_incomplete_design_can_probe_revise_and_verify_without_leaking_observations(self):
        await self._exercise_incremental_chat(False)

    async def test_auto_medium_recovers_from_read_of_not_yet_created_file(self):
        await self._exercise_incremental_chat(True)

    async def _exercise_incremental_chat(self, rejected_read):
        goal = "Build a Python CLI script named answer.py that prints the number 81."
        source = "print(9**2)"
        observed = []
        checks = []

        class Commands:
            def run(self, files, argv, **options):
                if files == {"answer.py": b"print(missing)"} and argv == ("python", "answer.py"):
                    return SimpleNamespace(exit_code=1, stderr="NameError: missing", stdout="", duration_ms=1)
                if files["answer.py"] not in (source.encode(), b"print(9*2)") or argv not in (
                    ("python", "answer.py"), ("python", "-m", "compileall", "-q", ".")
                ):
                    raise AssertionError("Unexpected source or command")
                stdout = "81" if files["answer.py"] == source.encode() else "18"
                return SimpleNamespace(exit_code=0, stderr="", stdout=stdout, duration_ms=1, artifacts={})

        proposals = iter([
            {"action": "write", "path": "answer.py", "content": "print(missing)"},
            {"action": "cli", "runtime": "python", "entry": "answer.py"},
            {"action": "patch", "path": "answer.py", "old": "missing", "new": "9*2"},
            {"action": "submit"},
            {"action": "patch", "path": "answer.py", "old": "9*2", "new": "9**2"},
        ])

        def send(request):
            messages = json.loads(request.content)["messages"]
            payload = json.loads(messages[-1]["content"])
            if messages[0]["content"].startswith("Software delivery intent"):
                answer = {"intent": "build", "target": "source"}
            elif "browser_test_date" in payload:
                if "interface" in payload:
                    checks.append(payload)
                    self.assertNotIn("missing", str(payload))
                    self.assertNotIn(source, str(payload))
                    answer = {"design": "Check the requested stdout", "cli": {
                        "runtime": "python", "entry": "answer.py", "stdout_contains": "81"}}
                else:
                    answer = {"design": "An incomplete proposal"}
            else:
                if rejected_read and not observed and "nothing to read" not in messages[0]["content"]:
                    answer = {"action": "read", "path": "answer.py"}
                else:
                    answer = next(proposals)
                    observed.append(payload["observation"])
                if "failure_evidence" in payload:
                    self.assertIn("cli_assertion_failed", payload["failure_evidence"])
                    self.assertEqual(payload["frozen_checks"]["stdout_contains"], "81")
            return httpx.Response(200, json={"model": "fixture:local", "choices": [
                {"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 150, "completion_tokens": 30}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(send))
        with TemporaryDirectory(dir="/tmp") as root, patch("backend.app.Gateway.from_env", return_value=gateway):
            async with services(Path(root), Commands(), client_role="OPERATOR") as (api, publication):
                route = "/api/projects/default/conversations"
                created = (await api.post(route, json={"title": "Adaptive"})).raise_for_status().json()
                chat = f"{route}/{created['id']}"
                response = await api.post(chat + "/messages", json={"prompt": goal, "mode": "auto", "strength": "medium"})
                row, events = await observe_run(api, f"{chat}/runs/{response.raise_for_status().json()['id']}",
                                                timeout=12)
                self.assertEqual(row["status"], "completed", (row.get("error"), observed))
                rejected = [e["detail"].get("reason") for e in events if e["kind"] == "execution.action"
                            and e["detail"].get("status") == "invalid_action"]
                self.assertEqual(rejected, ["read_listed_paths"] if rejected_read else [])
                self.assertEqual(observed[2]["stderr"], "NameError: missing")
                self.assertEqual(row["result"]["delivery"]["source_sha256"], fingerprint({"answer.py": source.encode()}))
                self.assertEqual(row["result"]["delivery"]["download_url"], publication.last_url)
                self.assertTrue(row["result"]["simulated"])
                self.assertEqual([e["detail"]["action"] for e in events if e["kind"] == "engineering.observed"],
                                 ["write", "cli", "write", "write"])
                self.assertEqual(len(checks), 1)
                self.assertEqual([e["detail"]["ok"] for e in events if e["kind"] == "engineering.checked"],
                                 [False, True])

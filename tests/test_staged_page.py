"""A fresh browser build uses full files without granting additional tools."""
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

from agents import AgentRegistry
from models import RunBudget
from orchestration.engineering import EngineeringRun, EngineeringPlan
from orchestration.reports import EngineeringProposalRejected


class StagedPageTests(IsolatedAsyncioTestCase):
    async def build(self, cutoffs, *, goal="Build a website for storing a phrase.", verification=None):
        self.saved, self.calls, self.events = [], [], []
        self.checkpoints = []

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            self.calls.append(data.get("target_file"))
            text = {
                "index.html": '<html><link href="app.css"><input id="x"><button id="save">Store</button>'
                              '<output id="result"></output><script src="app.js"></script></html>',
                "app.js": "save.onclick = () => result.textContent = x.value",
                "app.css": "body {margin:0}",
                None: json.dumps(verification or {"design": "Store the value", "browser": {"actions": [
                    ["fill", "#x", "dawn"], ["click_expect_change", "#save", "#result", "dawn"]]}}),
            }[self.calls[-1]]
            truncated = len(self.calls) <= cutoffs
            return SimpleNamespace(text="partial" if truncated else text, truncated=truncated,
                                   model="fixture", provider="local", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        async def dispatch(project, operation, args):
            self.assertEqual(operation, "engineering.explore")
            self.assertEqual(args["action"]["name"], "inspect")
            self.saved.append(args["edits"])
            return {"base": "b"*64, "action": "inspect", "ok": True, "candidate_revision": "a"*64}

        runner = EngineeringRun(SimpleNamespace(call=dispatch), SimpleNamespace(uses_ollama=True, generate=generate),
                                AgentRegistry.load())
        return await runner._work(EngineeringPlan().nodes[1], goal,
                                  {"base": "b"*64, "files": []}, {"conversation":"a"*32, "fresh":True},
                                  "local", "run", RunBudget(), lambda k,d: self.events.append((k,d)),
                                  context=[], replies=[], memory=None, state=None, persist=self.checkpoints.append)

    async def test_complete_files_only_cross_the_broker_boundary(self):
        for cutoffs in (0, 1):
            result = await self.build(cutoffs)
            self.assertEqual(self.calls, ["index.html"]*(1+cutoffs)+["app.js", "app.css", None])
            self.assertEqual([len(batch) for batch in self.saved], [1,2,3])
            self.assertTrue(self.checkpoints[0]["staged_page"])
            self.assertNotIn("partial", str(self.saved))
            self.assertEqual(result["contract"]["browser"]["actions"][1]["text"], "dawn")

    async def test_staged_inventory_cannot_disable_independent_verifier_calculations(self):
        # The staged script simply echoes its input. Neither that implementation
        # nor the proposed wrong numbers may decide the expected result.
        draft = await self.build(0, goal="Build a website that converts feet to inches.", verification={
            "design": "Convert", "browser": {"actions": [
                ["fill", "#x", "2"], ["click_expect_change", "#save", "#result", "25"],
                ["fill", "#x", "3"], ["click_expect_change", "#save", "#result", "35"],
            ]}})
        self.assertEqual([a["text"] for a in draft["contract"]["browser"]["actions"]], ["2", "24", "3", "36"])
        self.assertEqual(self.calls, ["index.html", "app.js", "app.css", None])

    async def test_exhausted_source_never_dispatched(self):
        with self.assertRaises(EngineeringProposalRejected):
            await self.build(4)
        self.assertFalse(self.saved)

    async def test_staged_empty_readouts_are_visible_before_script_generation(self):
        from unittest.mock import AsyncMock
        source = ('<html><link href="app.css"><input id="qty" type="number">'
                  '<input id="summary" type="text" readonly><input id="fixed" readonly value="42">'
                  '<script src="app.js"></script></html>\n')
        generate = AsyncMock(return_value=SimpleNamespace(
            text=source, model="fixture", provider="local", simulated=False,
            input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1))
        runner = EngineeringRun(None, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
        for goal in ("Calculate a volume", "Display a result in a readonly input"):
            row = await runner._page_source(EngineeringPlan().nodes[1], {"requirements": goal},
                                            "index.html", {}, RunBudget(), lambda *a: None)
            expected = source if "readonly" in goal else source.replace(
                '<input id="summary" type="text" readonly>', '<output id="summary"></output>')
            self.assertEqual(row["content"], expected)

    def test_replay_target_is_a_single_observed_leaf(self):
        from orchestration.engineering import _dynamic_classes, _scenario_browser_proposal, _scenario_plan_schema
        from orchestration.reports import InvalidReport
        names = _dynamic_classes([{"path": "view.js", "content": """
            label.className = 'city-name'; label.textContent = "never send this";
            row.className = "city-row selected";"""}])
        self.assertEqual(names, [".city-name", ".city-row"])
        shape = _scenario_plan_schema(dynamic_classes=names)
        result = shape["properties"]["scenarios"]["items"]["properties"]["result"]
        self.assertEqual(result["anyOf"][1]["enum"], names)

        def proposal(selector):
            return _scenario_browser_proposal({"design": "Record a city", "scenarios": [
                {"button": "#save", "fields": {"#city": "Lisbon"}, "result": selector, "after": "Lisbon"},
            ]}, dynamic_classes=names)

        self.assertIn(".city-name", str(proposal(".city-name")))
        for selector in [".invented", ".city-name, body", "body", ".city-name div"]:
            with self.assertRaises(InvalidReport):
                proposal(selector)

    def test_observed_dynamic_results_do_not_reopen_input_selection(self):
        from orchestration.engineering import _bind_submission_schema, _scenario_plan_schema
        observed = {"interface": {"index.html": [
            {"tag": "input", "selector": "#code"}, {"tag": "button", "selector": "#lookup"},
            {"tag": "p", "selector": "#answer"},
        ]}, "dynamic_classes": [".match"], "sources": ["index.html"], "required_files": ["index.html"]}
        schema = _scenario_plan_schema(dynamic_classes=observed["dynamic_classes"])
        self.assertTrue(_bind_submission_schema(schema, observed))
        props = schema["properties"]["scenarios"]["items"]["properties"]
        self.assertEqual(props["result"]["enum"], ["#answer", ".match"])
        self.assertEqual(list(props["fields"]["properties"]), ["#code"])
        self.assertFalse(props["fields"]["additionalProperties"])
        for change in ({"operator_checks": [["click", "#lookup"]]}, {"previous_browser_entry": "."},
                       {"sources": ["index.html", "existing.css"]}):
            original = _scenario_plan_schema()
            self.assertFalse(_bind_submission_schema(original, observed | change))
            self.assertEqual(original, _scenario_plan_schema())

    async def test_competing_listeners_require_a_new_complete_script(self):
        calls = []
        fixed = "control.onclick = () => update();"
        async def generate(**kwargs):
            calls.append(kwargs["system"])
            text = fixed if len(calls) > 1 else "control.addEventListener('click', save); " + fixed
            return SimpleNamespace(text=text, truncated=False, model="fixture", provider="local",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)
        runner = EngineeringRun(None, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
        result = await runner._page_source(EngineeringPlan().nodes[1], {"requirements": "Update a score."},
                                           "app.js", {"index.html": "<button>Score</button>"}, RunBudget(),
                                           lambda *_: None)
        self.assertIn("mixes click listeners", calls[1])
        self.assertEqual(result["content"].strip(), fixed)

    def test_dynamic_value_extraction_excludes_captions_and_unrelated_nodes(self):
        from orchestration.engineering import _value_classes
        markers = _value_classes([{"path": "app.js", "content": """
            title.className = 'item-label'; title.textContent = entry.name;
            help.className = 'button'; help.textContent = 'Read more';
            row.className = 'wrapper'; other.textContent = entry.value;
        """}])
        self.assertEqual(markers, [".item-label"])

    def test_bad_scenario_diagnostics_distinguish_inputs_from_extra_assertions(self):
        from orchestration.engineering import _rejection, _scenario_browser_proposal, Design
        from orchestration.reports import InvalidReport
        case = {"fields": {"#item": "A"}, "button": "#save", "result": "#name", "after": "A"}
        for change, category in (
                ({"fields": {"name": "private"}}, "browser_scenario_input"),
                ({"also": {"#rows td": "private"}}, "browser_scenario_assertion"),
                ({"also": {"#item": "A"}}, "browser_scenario_overlap"),
                ({"fields": {"select#item": "A"}, "also": {"#item": "A"}}, "browser_scenario_overlap"),
                ({"checked": {"#toggle": True}, "also": {"#toggle": "on"}}, "browser_scenario_overlap"),
                ({"fields": {"select#name": "A"}}, "browser_scenario_overlap"),
                ({"after": ["private"]}, "browser_scenario_after"),
                ({"also": {"#name": "private"}}, "browser_scenario_conflict"),
                ({"fields": {f"#x{i}": "private" for i in range(20)}}, "browser_action_limit")):
            with self.subTest(category=category), self.assertRaises(InvalidReport) as failure:
                _scenario_browser_proposal({"design": "Append", "scenarios": [case | change]})
            self.assertEqual(_rejection(failure.exception, Design, malformed_json=False), (category, {}))

    def test_independent_submissions_cannot_freeze_contradictory_checks(self):
        from orchestration.engineering import _scenario_browser_proposal
        from orchestration.reports import InvalidReport

        case = {"fields": {"#value": "3"}, "button": "#submit", "result": "#total", "after": "6"}
        proposal = {"design": "Display the result", "scenarios": [case, dict(case, after="12")]}
        with self.assertRaises(InvalidReport) as failure:
            _scenario_browser_proposal(proposal, independent=True)
        self.assertEqual(failure.exception.category, "browser_conflicting_submissions")
        # The same amount can legitimately increase a running balance twice.
        actions = _scenario_browser_proposal(proposal, independent=False)["browser"]["actions"]
        self.assertEqual([a[-1] for a in actions if a[0] == "click_expect_change"], ["6", "12"])
        proposal["scenarios"][1]["fields"] = {"#value": "6"}
        self.assertEqual(len(_scenario_browser_proposal(proposal, independent=True)["browser"]["actions"]), 4)

    def test_primitive_field_types_get_only_unambiguous_corrections(self):
        from orchestration.browser_records import InvalidLayout, parse_record_brief

        brief = parse_record_brief("Build a website to track tool loans.")
        layout = [{"label": "Borrower", "type": "text"}, {"label": "Units", "type": "number"},
                  {"label": "Fee", "type": "number"}, {"label": "Status", "type": "text"}]
        normalized = brief.validate({"fields": layout})
        self.assertEqual(normalized[:2], layout[:2])
        self.assertEqual([f["type"] for f in normalized[2:]], ["amount", "status"])
        self.assertEqual(brief.validate({"fields": normalized}), normalized)
        quantity = {"label": "Capacity (ml)", "type": "number"}
        self.assertEqual(brief.validate({"fields": [layout[0], quantity]})[1],
                         {"label": "Capacity - ml", "type": "number"})
        with self.assertRaises(InvalidLayout):
            brief.validate({"fields": layout + [{"label": "Cost", "type": "amount"}]})
        with self.assertRaises(InvalidLayout):
            brief.validate({"fields": [layout[0], quantity, {"label": "Capacity - ml", "type": "text"}]})

    async def test_collection_layout_is_bounded_and_revalidated_on_resume(self):
        from unittest.mock import AsyncMock
        from execution.protocol import ExecutionError
        from orchestration.browser_records import parse_record_brief

        goal = "Build a website to track tool loans."
        for other in (goal + " Use a database.", "Explain how to build a website to track loans",
                      "Build a website to track loans with reminders", "תבנה אתר לניהול הזמנות עם שרת",
                      "Build a website to manage passwords", "Build a website to track live flights",
                      "תבנה אתר לניהול עובדים בענן", "תבנה מערכת לניהול פרויקטים משותפים"):
            self.assertIsNone(parse_record_brief(other))
        layout = [{"label": "Borrower", "type": "text"}, {"label": "Return date", "type": "date"}]
        generate = AsyncMock(side_effect=[
            SimpleNamespace(text=json.dumps({"fields": fields}), provider="local", model="fixture",
                            simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)
            for fields in ([layout[0], {"label": "<script>private", "type": "text"}], layout)])
        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "a"*64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
        plan = EngineeringPlan("medium", adaptive=True)
        events = []
        args = dict(plan=plan, goal=goal, context=[], budget=RunBudget(), project="home", run_id="test",
                    emit=lambda k, d: events.append((k, d)))
        saved = await runner.execute_step(plan.nodes[0], prior={}, **args)
        self.assertEqual(saved["fields"], layout)
        extraction = generate.await_args_list[0].kwargs["requirements"]
        self.assertEqual((extraction.action, extraction.complexity, extraction.requested_effort("auto")),
                         ("extraction", "routine", "none"))
        self.assertTrue(extraction.requires_structured)
        self.assertNotIn("private", str(events))
        self.assertIn("record_labels", str(events))
        self.assertEqual(generate.await_count, 2)
        build = await runner.execute_step(plan.nodes[1], prior={"design": saved}, **args)
        self.assertEqual(build["source_method"], "record_form_compiler")
        self.assertEqual(len(build["edits"]), 3)
        for invalid in ([], [layout[0], {"label": "Other", "type": "date"}]):
            with self.assertRaises(ExecutionError):
                await runner.execute_step(plan.nodes[1], prior={"design": dict(saved, fields=invalid)}, **args)
        self.assertEqual(generate.await_count, 2)

    async def test_rejected_layout_changes_strategy_but_resource_denial_stops(self):
        from unittest.mock import AsyncMock
        from models import ProviderUnavailable

        broker = SimpleNamespace(call=AsyncMock(return_value={
            "base": "a"*64, "files": [], "wheels": [], "engineering_explore": 1}))
        plan = EngineeringPlan("medium", adaptive=True)
        invalid = SimpleNamespace(text='{"fields":[]}', provider="local", model="fixture", simulated=False,
                                  input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)
        generate = AsyncMock(side_effect=[invalid, invalid, ProviderUnavailable("busy", reason="local_resources")])
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
        events = []
        args = dict(plan=plan, goal="Build a website to track tool loans.", context=[], conversation="a"*32,
                    project="home", run_id="test", prior={}, emit=lambda k, d: events.append((k, d)))
        result = await runner.execute_step(plan.nodes[0], budget=RunBudget(), **args)
        self.assertTrue(result["adaptive"])
        self.assertEqual(result["design"], {})
        self.assertEqual(events[-1][1]["reason"], "record_layout_rejected")
        self.assertEqual(generate.await_count, 2)
        self.assertEqual(generate.await_args.kwargs["strengthen_after"], "fixture")
        with self.assertRaises(ProviderUnavailable) as stop:
            await runner.execute_step(plan.nodes[0], budget=RunBudget(), **args)
        self.assertEqual(stop.exception.reason, "local_resources")
        self.assertEqual(generate.await_count, 3)

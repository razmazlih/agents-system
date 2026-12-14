"""A fresh browser build uses full files without granting additional tools."""
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase

from agents import AgentRegistry
from execution.browser import BrowserCheck
from models import RunBudget
from orchestration.browser_list import normalize_indexed_submissions
from orchestration.engineering import EngineeringRun, EngineeringPlan
from orchestration.reports import EngineeringProposalRejected


class IndexedSubmissionTests(TestCase):
    def setUp(self):
        from orchestration.engineering import _design_actions

        compact = [
            ["fill", "#mineral", "Quartz"],
            ["click_expect_change", "#record", "#tray li:nth-child(1)", "Quartz"],
            ["click", "#record"],
            ["fill", "#mineral", "Opal"],
            ["click", "#record"],
            ["expect_text_exact", "#tray li:nth-child(2)", "Opal"],
            ["click", "#record"],
            ["fill", "#mineral", "Garnet"],
            ["click", "#record"],
            ["expect_text_exact", "#tray li:nth-child(3)", "Garnet"],
        ]
        self.plan = BrowserCheck.model_validate({"actions": _design_actions(compact)}).model_dump()

    def test_only_unchecked_clicks_between_consecutive_echoes_are_removed(self):
        before = deepcopy(self.plan)
        corrected = normalize_indexed_submissions(self.plan)
        self.assertEqual(self.plan, before)
        kept = [action for index, action in enumerate(before["actions"]) if index not in (2, 6)]
        self.assertEqual(corrected, dict(before, actions=kept))
        self.assertEqual(BrowserCheck.model_validate(corrected).model_dump(), corrected)
        self.assertIs(normalize_indexed_submissions(corrected), corrected)

    def test_only_before_freeze_and_never_for_requested_repeats(self):
        from orchestration.engineering import Design

        design = Design.model_validate({"design": "Add minerals", "browser": self.plan}).model_dump()
        recorded = []
        for goal, notify, count in (("Record entries", recorded.append, 8),
                                    ("Record entries", None, 10),
                                    ("Record entries. Click the button twice.", recorded.append, 10)):
            plan = EngineeringRun._check_design(design, goal, generated_plan=notify)
            self.assertEqual(len(plan["browser"]["actions"]), count)
        self.assertEqual(recorded, [2])
        self.assertEqual(len(design["browser"]["actions"]), 10)

    def test_checked_submissions_are_preserved(self):
        actions = self.plan["actions"]
        actions[4:] = [dict(actions[1], result_selector="#tray li:nth-child(2)", text="Opal")]
        self.assertEqual(normalize_indexed_submissions(self.plan)["actions"], actions[:2] + actions[3:])

    def test_ambiguous_or_conflicting_suffix_preserves_the_entire_plan(self):
        def unchanged(plan):
            before = deepcopy(plan)
            self.assertIs(normalize_indexed_submissions(plan), plan)
            self.assertEqual(plan, before)

        for index, change in (
            (1, {"text_parts": ["Qu", "rtz"]}), (1, {"result_selector": "#tray li:first-child"}),
            (2, {"type": "click_expect_change", "result_selector": "#tray", "text": "Quartz"}),
            (6, {"selector": "#clear"}),
            (7, {"selector": "#other"}), (7, {"type": "type_text"}), (8, {"selector": "#undo"}),
            (9, {"selector": "#tray li:nth-child(4)"}), (9, {"selector": "#shelf li:nth-child(3)"}),
            (9, {"type": "expect_text"}), (9, {"text": "garnet"}),
        ):
            with self.subTest(index=index, change=change):
                plan = deepcopy(self.plan)
                plan["actions"][index].update(change)
                unchanged(plan)
        actions = self.plan["actions"]
        for steps in (
            actions + [actions[8]], actions[:6] + [actions[6]] + actions[6:],
            actions[:7] + [actions[5]] + actions[7:],
            actions[:7] + [dict(actions[7], text="Opal"), actions[8], dict(actions[9], text="Opal")],
        ):
            unchanged(dict(self.plan, actions=steps))
        for server in ("node", "python"):
            unchanged(dict(self.plan, server=server))


class NumericReviewTests(IsolatedAsyncioTestCase):
    goal = "Add #west and #east. Clicking #combine updates #cities with the exact integer total."

    def contract(self, results):
        from orchestration.engineering import Design

        actions = []
        for (left, right), result in zip(((8, 2), (11, 5), (17, 7)), results, strict=True):
            actions.extend([["fill", "#west", str(left)], ["fill", "#east", str(right)],
                            ["click_expect_change", "#combine", "#cities", str(result)]])
        value = Design.model_validate({"design": "Combine", "browser": {"actions": actions}}).model_dump()
        return self.check(value)

    def check(self, value):
        return EngineeringRun._check_delivery_design(value, self.goal, manifest=(), entry=None,
                                                     require_state=False, compact_browser=True)

    async def review(self, plan, decision):
        async def generate(**kwargs):
            self.requests.append(json.loads(kwargs["prompt"]))
            self.assertEqual(kwargs["requirements"].action, "review")
            return SimpleNamespace(text=json.dumps({"operation": decision}), truncated=False, model="fixture",
                                   provider="local", simulated=False, input_tokens=5, output_tokens=10,
                                   cost_usd=0, latency_ms=1)

        self.events, self.requests = [], []
        engine = EngineeringRun(None, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
        return await engine._review_samples(EngineeringPlan().nodes[0], self.goal, plan, self.check,
                                            RunBudget(), lambda k, v: self.events.append((k, v)))

    async def test_independent_interpretation_can_correct_one_generated_value_before_freezing(self):
        plan = self.contract((10, 601, 24))
        before = deepcopy(plan)
        result = await self.review(plan, "sum")
        self.assertEqual(self.requests, [{"requirements": self.goal, "a": "#west", "b": "#east"}])
        self.assertEqual(plan, before)
        self.assertEqual(result, self.contract((10, 16, 24)))
        event, = [d for k, d in self.events if k == "engineering.adapting"]
        self.assertEqual(event["action_number"], 6)
        self.assertNotEqual(event["original_digest"], event["revised_digest"])
        self.assertNotIn("601", str(self.requests))

    async def test_ambiguous_review_has_no_power_to_replace_an_assertion(self):
        plan = self.contract((10, 601, 24))
        self.assertIs(await self.review(plan, "other"), plan)
        with self.assertRaises(EngineeringProposalRejected):
            await self.review(plan, "product")
        self.assertEqual(plan["browser"]["actions"][5]["text"], "601")

    async def test_no_review_of_consistent_explicit_or_unbound_samples(self):
        from orchestration.browser_quantities import inconsistent_samples

        complete = self.contract((10, 16, 24))
        self.assertIs(await self.review(complete, "product"), complete)
        self.assertFalse(self.requests)
        browser = self.contract((10, 601, 24))["browser"]
        for goal in (self.goal + " With these switches always show 601.", self.goal.replace("#west", "#western")):
            self.assertIsNone(inconsistent_samples(goal, browser))
        self.assertIsNone(inconsistent_samples(self.goal, dict(browser, server="python")))
        self.assertIsNone(inconsistent_samples(self.goal, dict(browser, actions=browser["actions"][:6])))
        self.assertIsNone(inconsistent_samples(self.goal, dict(browser, actions=browser["actions"][:3]*3)))


class StagedPageTests(IsolatedAsyncioTestCase):
    def test_fill_checks_distinguish_the_bounded_model_view_from_complete_source(self):
        from orchestration.engineering import _file_interface, _unknown_fill

        actions = [{"type": "fill", "selector": "#late", "text": "Dawn"}]
        control = '<input id="late">'
        many = "".join(f'<input id="field{i}">' for i in range(50))
        files = {"index.html": many + control, "app.js": ""}
        self.assertFalse(_unknown_fill("Test entry", actions, files))
        decorative = '<div class="space"></div>' * 50
        view = _file_interface({"content": decorative + control, "path": "index.html"})
        self.assertEqual(len(view["bindings"]), 32)
        self.assertIn("late", [b.get("id") for b in view["bindings"]])
        files["index.html"] = many
        self.assertTrue(_unknown_fill("Test #later", actions, files))
        self.assertFalse(_unknown_fill("Test #late", actions, files))
        files["app.js"] = "const element=document.createElement('input');element.id='late';"
        self.assertFalse(_unknown_fill("Test entry", actions, files))
        files["app.js"] = "document.getElementById('field4').id='late';"
        self.assertFalse(_unknown_fill("Test entry", actions, files))

    async def test_indirect_collection_requires_both_a_routed_build_and_complete_scope(self):
        from unittest.mock import AsyncMock

        from execution.protocol import ExecutionError
        from orchestration.browser_records import parse_record_brief

        plan = EngineeringPlan("medium", adaptive=True)
        workspace = {"base": "a" * 64, "files": [], "wheels": [], "engineering_explore": 1}
        for goal, labels in (("I'd like a website for tracking rehearsals.", ("Ensemble", "Day")),
                             ("אשמח לקבל אתר לניהול השאלות", ("משאיל", "תאריך"))):
            with self.subTest(goal=goal):
                self.assertIsNone(parse_record_brief(goal))
                fields = [{"label": labels[0], "type": "text"}, {"label": labels[1], "type": "date"}]
                generate = AsyncMock(side_effect=[SimpleNamespace(
                    text=json.dumps(body), model="fixture", provider="local", simulated=False, input_tokens=10,
                    output_tokens=30, cost_usd=0, latency_ms=1) for body in (
                        {"scope": "complete", "fields": fields}, {"scope": "custom", "fields": []})])
                broker = SimpleNamespace(call=AsyncMock(return_value=workspace))
                runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
                args = dict(plan=plan, goal=goal, context=[],
                            budget=RunBudget(), conversation="1"*32, intent="build",
                            project="home", run_id="test", emit=lambda *_: None)
                saved = await runner.execute_step(plan.nodes[0], prior={}, **args)
                self.assertEqual(saved["collection_scope"], "complete")
                self.assertTrue(broker.call.await_args.args[-1]["fresh"])
                self.assertEqual(json.loads(generate.await_args.kwargs["prompt"]), {"requirements": goal})
                build = await runner.execute_step(plan.nodes[1], prior={"design": saved}, **args)
                self.assertEqual(build["source_method"], "record_form_compiler")
                for change in ({"intent": "edit"}, {"revision": "f"*32}, {"memory": {"items": ["old"]}}):
                    with self.assertRaises(ExecutionError):
                        await runner.execute_step(plan.nodes[1], prior={"design": saved}, **{**args, **change})
                rejected = await runner.execute_step(plan.nodes[0], prior={}, **args)
                self.assertTrue(rejected["adaptive"])
                self.assertNotIn("source_method", rejected)
                self.assertEqual(generate.await_count, 2)
        for additional in ("A shared website to track sessions", "A website for tracking live flights",
                           "אשמח לקבל אתר לניהול סיסמאות", "אשמח לקבל אתר לניהול השאלות עם תזכורות",
                           "A website to track customers. Also sync contacts", "React: website to manage parcels"):
            self.assertIsNone(parse_record_brief(additional, assess_scope=True))

    async def test_staged_script_can_reopen_missing_controls_once_before_the_verifier(self):
        from orchestration.engineering import _unbound_fields

        initial = ('<html><link href="app.css"><button id="log">Log</button><ul id="list"></ul>'
                   '<script src="app.js" defer></script></html>')
        corrected = initial.replace("<button", '<input id="note"><button')
        script = ("document.getElementById('log').onclick = () => {"
                  "const li=document.createElement('li'); li.textContent=document.getElementById('note').value;"
                  "document.getElementById('list').append(li); }")
        files = {"index.html": initial, "app.js": script}
        self.assertEqual(_unbound_fields(files), ("note",))
        for source in ("// " + script, "/* " + script + " */", "const f = document.createElement('input');" + script,
                       "const s = \"document.getElementById('note').value\";",
                       "const v=document.querySelector('#note')?.value;"):
            self.assertFalse(_unbound_fields({**files, "app.js": source}))
        calls, events, writes = [], [], []
        browser = {"design": "Log notes", "browser": {"actions": [
            ["fill", "#note", "Alpha"], ["click_expect_change", "#log", "#list li:nth-child(1)", "Alpha"],
            ["click", "#log"], ["fill", "#note", "Beta"], ["click", "#log"],
            ["expect_text_exact", "#list li:nth-child(2)", "Beta"],
        ]}}

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            calls.append(data)
            answers = [initial, script, corrected, "body {margin:0}", json.dumps(browser)]
            return SimpleNamespace(text=answers[len(calls)-1], truncated=False, model="fixture",
                                   provider="local", simulated=False, input_tokens=5, output_tokens=10,
                                   cost_usd=0, latency_ms=1)

        async def dispatch(project, operation, args):
            self.assertEqual((operation, args["action"]["name"]), ("engineering.explore", "inspect"))
            writes.append(args["edits"])
            return {"base": "b"*64, "action": "inspect", "ok": True, "candidate_revision": "a"*64}

        runner = EngineeringRun(SimpleNamespace(call=dispatch), SimpleNamespace(uses_ollama=True, generate=generate),
                                AgentRegistry.load())
        result = await runner._work(EngineeringPlan().nodes[1], "Build a website for logging field observations.",
                                    {"base": "b"*64, "files": []}, {"conversation": "a"*32, "fresh": True},
                                    "local", "run", RunBudget(), lambda k, v: events.append((k, v)),
                                    context=[], replies=[], memory=None, state=None, persist=None)
        self.assertEqual([c.get("target_file") for c in calls],
                         ["index.html", "app.js", "index.html", "app.css", None])
        self.assertEqual(calls[2]["missing_field_ids"], ["note"])
        self.assertEqual(calls[3]["markup"], corrected + "\n")
        self.assertNotIn("append(li)", str(calls[-1]))
        self.assertEqual([len(batch) for batch in writes], [1, 2, 2, 3])
        self.assertEqual(len(result["contract"]["browser"]["actions"]), 5)
        self.assertEqual([row.get("reason") for k, row in events if k == "engineering.adapting"],
                         ["missing_entry_fields", "duplicate_submission"])
    async def build(self, cutoffs, *, goal="Build a website for storing a phrase.", verification=None):
        self.saved, self.calls, self.events = [], [], []
        self.checkpoints = []

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            self.calls.append(data.get("target_file"))
            proposal = verification
            if callable(verification):
                proposal = verification(kwargs) if self.calls[-1] is None else None
            text = {
                "index.html": '<html><link href="app.css"><input id="x"><button id="save">Store</button>'
                              '<output id="result"></output><script src="app.js"></script></html>',
                "app.js": "save.onclick = () => result.textContent = x.value",
                "app.css": "body {margin:0}",
                None: json.dumps(proposal or {"design": "Store the value", "browser": {"actions": [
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

    async def test_retained_state_requires_an_explicit_check_before_freeze(self):
        start = [["fill", "#x", "cold"], ["click_expect_change", "#save", "#result", "cold"],
                 ["fill", "#x", "invalid"]]
        conflict = start + [["click_expect_change", "#save", "#result", "cold"]]
        corrected = start + [["click", "#save"], ["expect_text_exact", "#result", "cold"]]
        goal = "Build a website to store a setting. Refuse invalid values and retain the last valid setting."

        def plan(actions):
            return {"design": "Preserve stored setting", "browser": {"actions": actions}}

        attempts = []

        def verifier(request):
            attempts.append(request["system"])
            return plan(conflict if len(attempts) == 1 else corrected)

        delivery = await self.build(0, goal=goal, verification=verifier)
        self.assertEqual(len(attempts), 2)
        self.assertIn("Keep both cases", attempts[1])
        self.assertEqual(delivery["contract"]["browser"]["actions"], [
            {"type": "fill", "selector": "#x", "text": "cold"},
            {"type": "click_expect_change", "selector": "#save", "result_selector": "#result", "text": "cold"},
            {"type": "fill", "selector": "#x", "text": "invalid"},
            {"type": "click", "selector": "#save"},
            {"type": "expect_text_exact", "selector": "#result", "text": "cold"},
        ])
        self.assertEqual(self.calls.count("app.js"), 1)
        with self.assertRaises(EngineeringProposalRejected):
            await self.build(0, goal=goal, verification=plan(conflict))
        self.assertEqual(self.calls.count(None), 2)
        self.assertTrue(any(kind == "engineering.proposal_rejected"
                            and row["category"] == "browser_unobservable_change" for kind, row in self.events))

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

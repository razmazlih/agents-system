"""A click path can pass a reset-to-default implementation while missing a state bug."""

import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from agents import AgentRegistry
from models import RunBudget
from orchestration.browser_state_checks import requested_checkbox, weak_reverse_check
from orchestration.engineering import EngineeringPlan, EngineeringRun, _design_actions
from orchestration.reports import InvalidReport


def observe(value):
    return ["expect_text_exact", "#item", value]


ENABLE = ["set_checked", "#filter", True]
DISABLE = ["set_checked", "#filter", False]
START = [observe("First"), ["click", "#pick"], observe("Second"), ENABLE, observe("Third")]
WEAK = [*START, ["click", "#home"], observe("First"), DISABLE, observe("First")]
STRONG = [*START, DISABLE, observe("Third")]


class ReverseChecks(unittest.TestCase):
    def test_verified_spacing_exposes_only_differences_and_requires_repeated_consistent_transitions(self):
        from orchestration.browser_persistence import observed_form_spacing

        form = {"fields": ["#score"], "submit": "#grade", "result": "#rank"}

        def estimate(pairs, extra=()):
            steps = []
            for score, rank in pairs:
                steps.extend([{"type": "fill", "selector": "#score", "text": str(score)},
                              {"type": "click_expect_change", "selector": "#grade",
                               "result_selector": "#rank", "text": str(rank)}])
            return observed_form_spacing({"actions": steps + list(extra)}, form)

        measured = [(144, 32), (138, 31), (143, 31), (137, 30)]
        hints = estimate(measured + [("private input", "unknown")])
        self.assertEqual(hints, {"input": "#score", "output": "#rank",
                                 "ordered_input_output_deltas": [[1, 1], [5, 0], [1, 1]],
                                 "input_distance_between_unit_increases": 6})
        self.assertEqual(hints, estimate([(x + 40, y + 8) for x, y in measured]))
        for points in (measured[:3], measured + [(144, 33)], measured + [(142, 28)],
                       measured + [(150, 32), (151, 33)], [(i, i) for i in range(6)]):
            self.assertIsNone(estimate(points))
        for action in ({"type": "navigate", "path": "/"}, {"type": "click", "selector": "#reset"},
                       {"type": "fill", "selector": "#other", "text": "100"}):
            self.assertIsNone(estimate(measured, [action]))

    def test_generated_collection_sample_must_follow_an_unambiguous_user_assertion(self):
        from orchestration.browser_state_checks import bind_input_transitions

        def samples(field, letters, first, second, root, child):
            return _design_actions([["expect_text", root, first], ["expect_text", root, second],
                                    ["fill", field, letters], ["expect_text", root + " > " + child, first]])

        goal = 'Add #needle. After entering "ice", verify "Spiced tea" appears in #results > li:first-child.'
        actions = samples("#needle", "ice", "Mint", "Spiced tea", "#results", "li:first-child")
        self.assertEqual(bind_input_transitions(actions, goal=goal),
                         [*actions[:-1], dict(actions[-1], text="Spiced tea")])
        self.assertEqual(actions[-1]["text"], "Mint")
        he = samples("#part", "אב", "עץ", "אבן", "#grid", ".cell")
        self.assertEqual(bind_input_transitions(he, goal="הוסף #part. לאחר הקלדת אב בדוק שאבן מופיעה ב־#grid > .cell"),
                         [*he[:-1], dict(he[-1], text="אבן")])
        for spec in ("", goal.replace("After entering", "Do not enter"), goal.replace("appears", "is hidden"),
                     goal.replace("verify", "do not verify"), goal.replace("#needle", "#needles"),
                     goal.replace("#results", "#other"), goal.replace("ice\"", "ICE\""),
                     goal.replace("first-child.", "first-child > a."), goal.replace("first-child.", "first-child and Mint too.")):
            with self.subTest(spec=spec):
                self.assertEqual(bind_input_transitions(actions, goal=spec), actions)
        for plan in (actions[1:], [*actions[:-1], dict(actions[-1], type="expect_text_exact")],
                     [dict(actions[0], text="Ice cream"), *actions], [*actions[:-1], {"type": "navigate"}, actions[-1]]):
            self.assertEqual(bind_input_transitions(plan, goal=goal), plan)

    def test_a_single_visible_match_and_its_container_share_the_same_sample_until_reset(self):
        from orchestration.browser_state_checks import bind_input_transitions

        goal = 'Add #query. Type "ap", verify Maple in #trees > :only-child. Clearing restores the list.'
        full = [["expect_text", "#trees", name] for name in ("Ash", "Maple")]
        plan = _design_actions([*full, ["fill", "#query", "ap"],
                                ["expect_text", "#trees > :only-child", "Ash"], full[0],
                                ["fill", "#query", ""], *full])
        actual = bind_input_transitions(plan, goal=goal)
        self.assertEqual(actual, [*plan[:3], dict(plan[3], text="Maple"), plan[1], *plan[5:]])
        self.assertEqual(bind_input_transitions(actual, goal=goal), actual)
        self.assertEqual(plan[4]["text"], "Ash")
        for idx, fields in ((4, {"type": "expect_text_exact"}), (4, {"selector": "#snapshot"}),
                            (5, {"text": "ash"}), (5, {"selector": "#different"}), (7, {"text": "Cedar"})):
            control = [*plan[:idx], dict(plan[idx], **fields), *plan[idx + 1:]]
            self.assertEqual(bind_input_transitions(control, goal=goal)[4:], control[4:])
        alternate = "#trees > :first-child"
        shared = [*plan[:3], dict(plan[3], selector=alternate), *plan[4:]]
        free = goal.replace(plan[3]["selector"], alternate)
        self.assertEqual(bind_input_transitions(shared, goal=free)[4:], shared[4:])
        self.assertEqual(bind_input_transitions(plan, goal=goal.replace("Maple", "Ash")), plan)

    def test_operator_flow_is_never_rebound_to_a_generated_sample(self):
        from orchestration.engineering import Design
        explicit = 'Fill #who with "ed", click #go, and expect "Cedar" in #list.'
        goal = explicit + ' After typing ed, verify Cedar appears in #list > span.'
        plan = Design.model_validate({"design": "Show labels", "browser": {"actions": [
            ["expect_text", "#list", "Cedar"], ["expect_text", "#list", "Oak"],
            ["fill", "#who", "ed"], ["expect_text", "#list > span", "Oak"],
            ["click", "#go"], ["expect_text", "#list", "Cedar"],
        ]}}).model_dump()
        actions = EngineeringRun._check_design(plan, goal)["browser"]["actions"]
        self.assertEqual(actions, _design_actions(plan["browser"]["actions"]))

    def test_repeated_form_reuses_only_stable_control_ids_from_the_same_page(self):
        from orchestration.browser_state_checks import form_locators, repeated_form

        def row(value, button="#post"):
            return [{"type": "fill", "selector": "#label", "text": value},
                    {"type": "fill", "selector": "#weight", "text": "3"},
                    {"type": "click_expect_change", "selector": button,
                     "result_selector": "#summary", "text": "confidential"}]

        first, second = row("private first"), row("private second")
        self.assertEqual(repeated_form(first + second),
                         {"fields": ["#label", "#weight"], "submit": "#post", "result": "#summary"})
        self.assertIsNone(repeated_form(first))
        self.assertIsNone(repeated_form(first + row("next", "#change")))
        self.assertIsNone(repeated_form(first + [{"type": "navigate", "path": "/"}] + second))
        self.assertIsNone(repeated_form(first + [{"type": "click", "selector": "#clear"}] + second))
        self.assertIsNone(repeated_form([dict(a, selector="body .name") for a in first + second]))
        setup = repeated_form(first + second)
        self.assertEqual(form_locators("Inspect #shelf > li:first-child after a change", setup),
                         {"prior_form": setup, "container_to_restricted_selector":
                          {"#shelf": "#shelf > li:first-child"}})
        self.assertEqual(form_locators("Keep #shelf unchanged.", setup), {"prior_form": setup})

        # An exact aggregate does not imply that a label is the entire text
        # of a row. Keep row locators separate and never copy submitted data.
        def locate(tag, selector="#shelf > li:first-child", *, duplicate=False, form=setup):
            nodes = [{"tag": tag, "id": "shelf"}] * (2 if duplicate else 1)
            return form_locators("Inspect " + selector, form, first + second, interface={"x.html": nodes})

        for tag, target in (("ol", "li:first-child"), ("ul", ".match"), ("tbody", "tr:last-child")):
            selector = "#shelf > " + target
            hints = locate(tag, selector)
            self.assertEqual(hints["prior_form"], setup)
            self.assertEqual(hints["record_label_checks"][0]["under_requested_condition"],
                             ["expect_text", selector, "matching label"])
            self.assertNotIn("private", str(hints))
            self.assertNotIn("confidential", str(hints))
        for hints in (locate("output"), locate("ul", duplicate=True), locate("ul", "#shelf > li > .value"),
                      locate("ul", form=dict(setup, result="#shelf")),
                      locate("ul", form=dict(setup, fields=["#topic"]))):
            self.assertNotIn("record_label_checks", hints)

    def test_prior_submit_comparisons_disclose_only_stable_ids_and_preserve_match_kind(self):
        from orchestration.browser_state_checks import form_locators, repeated_form

        def saved(text):
            return [{"type": "fill", "selector": "#location", "text": text},
                    {"type": "click", "selector": "#add"},
                    {"type": "expect_text", "selector": "#rows", "text": text}]
        actions = [*saved("private input"),
                   {"type": "expect_text_exact", "selector": "#size", "text": "previous value"},
                   *saved("another private value"),
                   {"type": "expect_text_exact", "selector": "#size", "text": "private count"},
                   {"type": "expect_text", "selector": "div.user-info", "text": "private"},
                   {"type": "navigate", "path": "/"},
                   {"type": "expect_text_exact", "selector": "#name", "text": "secret"}]
        setup = repeated_form(actions)
        self.assertEqual(form_locators("Add ordering", setup, actions), {
            "prior_form": {"fields": ["#location"], "submit": "#add", "result": "#size"},
            "prior_submit_observations": {"expect_text": ["#rows"], "expect_text_exact": ["#size"]},
        })
        self.assertNotIn("prior_submit_observations", form_locators("Reorder", dict(setup, result="#size"), actions))
        self.assertEqual(form_locators("Check #rows > .row", setup, actions)["record_label_checks"],
                         [{"under_requested_condition": ["expect_text", "#rows > .row", "matching label"],
                           "whole_collection": ["expect_text", "#rows", "each visible label"]}])
        unchanged = [dict(a, text="same heading") if a.get("selector") == "#size" else a for a in actions]
        self.assertNotIn("result", form_locators("Reorder", setup, unchanged)["prior_form"])
        self.assertNotIn("result", form_locators("Reorder", setup, actions[:4])["prior_form"])
        changed = {"type": "click_expect_change", "selector": "#add", "result_selector": "#size", "text": "another"}
        for step in (dict(changed, selector="#clear"), dict(changed, text_parts=["x", "y"]), changed):
            evidence = form_locators("Reorder", setup, actions[:4] + [step])
            self.assertEqual("result" in evidence["prior_form"], step == changed)
        for kind, target in (("expect_text_exact", "#other"), ("expect_text", "#size")):
            extra = {"type": kind, "selector": target, "text": "private"}
            ambiguous = form_locators("Reorder", setup, actions[:-2] + [extra, dict(extra, text="changed")])
            self.assertNotIn("result", ambiguous["prior_form"])

    def test_unambiguous_one_named_checkbox(self):
        field = {"id": "local", "tag": "input", "type": "checkbox"}
        self.assertEqual(requested_checkbox({"a": [field]}, {"#local"}), "#local")
        for inputs, names in (([field], {"#elsewhere"}), ([field, dict(field, id="more")], {"#local"}),
                              ([field, {"id": "local", "tag": "div"}], {"#local"}),
                              ([dict(field, type="radio")], {"#local"}), ([dict(field, tag="i")], {"#local"})):
            self.assertIsNone(requested_checkbox({"a": inputs}, names))

    def test_reset_at_the_initial_value_is_not_an_informative_control(self):
        for setup in (START, [observe("First"), ["click_expect_change", "#pick", "#item", "Second"],
                              ENABLE, observe("Third")]):
            weak = [*setup, *WEAK[len(START):]]
            self.assertEqual(weak_reverse_check(_design_actions(weak), "#filter"), "#item")
            self.assertIsNone(weak_reverse_check(_design_actions(weak), "#other"))
            for after in ("Second", "Third", "First"):
                # The expected reverse outcome belongs to the independent proposer.
                self.assertIsNone(weak_reverse_check(_design_actions([*setup, DISABLE, observe(after)]),
                                                     "#filter", pending="#item"))

    def test_feedback_never_interpolates_an_arbitrary_locator(self):
        for name in ('[data-label="a private value"]', 'p', '#filter'):
            actions = [dict(a, selector=name) if a.get("selector") == "#item" else a
                       for a in _design_actions(WEAK)]
            self.assertIsNone(weak_reverse_check(actions, "#filter"))
            self.assertEqual(weak_reverse_check(actions, "#filter", pending="#item"), "#item")

    def test_replacement_cannot_omit_or_substitute_the_challenge(self):
        for steps in (START, START + [DISABLE], START + [DISABLE, ["click", "#pick"], observe("Third")],
                      START + [DISABLE, ["expect_text_exact", "#different", "Third"]],
                      [observe("First"), ENABLE, observe("Third"), DISABLE, observe("Third")],
                      [["click", "#pick"], *STRONG], [observe("First"), ["navigate", "/"], *STRONG]):
            self.assertEqual(weak_reverse_check(_design_actions(steps), "#filter", pending="#item"), "#item")

    def test_distinct_ordinary_switches_and_multi_field_forms_are_unaffected(self):
        for steps in ([observe("5"), ENABLE, observe("7"), DISABLE, observe("5")],
                      [*START, DISABLE, observe("Second")], [*WEAK, ENABLE, observe("Third"), DISABLE, observe("Third")],
                      [*WEAK[:1], ["fill", "#quantity", "5"], *WEAK[1:]],
                      [*WEAK[:1], ["navigate", "/"], *WEAK[1:]],
                      [*WEAK[:1], ["set_checked", "#other", True], *WEAK[1:]], WEAK[1:],
                      [*START, ["click", "#home"], observe("First"), DISABLE, observe("Second")]):
            self.assertIsNone(weak_reverse_check(_design_actions(steps), "#filter"))


class NativeStateTests(unittest.IsolatedAsyncioTestCase):
    def test_checkbox_obligations_cannot_be_dropped_moved_or_replaced_by_a_write(self):
        from orchestration.browser_state_checks import pending_checkbox_reads

        prefix = [ENABLE, observe("Third"), ["click", "#home"]]
        wrong = ["expect_text_exact", "#filter", "false"]
        state = ["expect_checked", "#filter", False]
        required = pending_checkbox_reads(_design_actions([*prefix, wrong]), {"#filter"})
        self.assertTrue(required)
        self.assertFalse(pending_checkbox_reads(_design_actions([*prefix, wrong]), {"#other"}))
        self.assertFalse(pending_checkbox_reads(_design_actions([*prefix, state]), {"#filter"}, required))
        for actions in (prefix, [state, *prefix], [*prefix, DISABLE], [*prefix, ["expect_checked", "#other", False]],
                        [*prefix, ["expect_checked", "#filter", True]], [ENABLE, ["click", "#other"], state],
                        [*prefix, wrong, state], [*prefix, ["navigate", "/"], state]):
            with self.subTest(actions=actions):
                self.assertTrue(pending_checkbox_reads(_design_actions(actions), {"#filter"}, required))

    def test_observing_the_control_cannot_replace_a_visible_effect(self):
        from orchestration.engineering import _check_browser_behavior

        actions = _design_actions([ENABLE, ["expect_checked", "#filter", True]])
        with self.assertRaises(InvalidReport):
            _check_browser_behavior("Revise the page.", {"actions": actions}, [])

    async def test_replan_cannot_omit_the_effect_even_if_an_unrelated_button_passes(self):
        setup = [observe("Open"), ["click", "#next"], observe("Other"), ENABLE]
        prior = [*setup, ["expect_text_exact", "#filter", "true"], observe("2")]
        correction = [*setup, ["expect_checked", "#filter", True]]
        with self.assertRaises(InvalidReport):
            await self.check(correction, first=prior)
        # A successful unrelated click must not be the only remaining effect.
        with self.assertRaises(InvalidReport):
            await self.check([*correction, observe("Other")], first=prior)
        rederived = [*correction, observe("3")]
        contract, _ = await self.check(rederived, first=prior)
        self.assertEqual(contract["browser"]["actions"], _design_actions(rederived))

    def test_recalculation_preserves_each_exact_output_transition_at_the_checkbox(self):
        from orchestration.browser_state_checks import pending_checkbox_reads

        def plan(typed, *, current, total, label, switch=ENABLE):
            def value(n):
                return ["expect_value_exact", "#total", str(n)]

            def tag(text):
                return ["expect_text_exact", "#tag", text]

            control = ["expect_checked", "#filter", True] if typed else ["expect_text", "#filter", "true"]
            return _design_actions([observe("Low"), value(1), tag("Ready"), switch, control,
                                    observe(current), value(total), tag(label)])

        for switch in (ENABLE, ["click", "#filter"]):
            def required(typed, **values):
                return plan(typed, switch=switch, **values)

            selectors = {"#filter"}
            original = required(False, current="High", total=3, label="Ready")
            pending = pending_checkbox_reads(original, selectors)
            self.assertTrue(pending)
            corrected = dict(current="Higher", total=4, label="Ready")
            self.assertFalse(pending_checkbox_reads(required(True, **corrected), selectors, pending))
            for change in ({"current": "Low"}, {"total": 1}, {"label": "Unexpected"}):
                with self.subTest(switch=switch, weakened=change):
                    updated = required(True, **{**corrected, **change})
                    self.assertTrue(pending_checkbox_reads(updated, selectors, pending))

    def test_only_unique_native_locators_can_trigger_a_replan(self):
        from orchestration.browser_state_checks import native_checkboxes, with_checkbox_reads

        box = {"tag": "input", "type": "checkbox", "id": "mail"}
        entries = {"a": [box, dict(box, id="tag-2"), dict(box, type="radio", id="other"),
                         dict(box, id="invalid id"), dict(box, id="ab" * 40)],
                   "b": [{"tag": "div", "id": "mail"}, dict(box, id="")]}
        self.assertEqual(native_checkboxes(entries), {"#tag-2"})
        self.assertIsNone(with_checkbox_reads(None))
        from orchestration.browser_state_checks import with_control_read
        from orchestration.engineering import _static_plan_schema
        initial = _static_plan_schema(4)
        amended = with_control_read(with_checkbox_reads(initial), "expect_value_exact")
        self.assertEqual(with_control_read(amended, "expect_value_exact"), amended)
        self.assertNotIn("expect_value_exact", str(initial))
        self.assertIn("expect_value_exact", str(amended))
        self.assertIn("expect_checked", str(amended))

    def test_checkbox_read_does_not_hide_a_vacuous_reverse_check(self):
        actions = _design_actions([["expect_checked", "#filter", False], *WEAK[:-1],
                                   ["expect_checked", "#filter", False], WEAK[-1]])
        self.assertEqual(weak_reverse_check(actions, "#filter"), "#item")

    async def check(self, replacement, *, first=None, compiled=False):
        self.runner = runner = EngineeringRun(SimpleNamespace(), SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        self.first = first or [observe("Open"), ENABLE, observe("Restricted"),
                               ["expect_text_exact", "#filter", "true"]]
        runner._generate = AsyncMock(side_effect=[
            SimpleNamespace(text=json.dumps({"design": "Review the display", "browser": {"actions": steps}}),
                            model="local", output_tokens=50) for steps in (self.first, replacement)])
        workspace = {"base": "a" * 64, "files": [{"path": "index.html", "sha256": "b" * 64}],
                     "verification": {"browser": {"server": "static", "entry": ".", "actions": [
                         {"type": "expect_text_exact", "selector": "#item", "text": "Open"}]}}}
        if compiled:
            from execution.web_builds import REACT
            workspace["selected_web_build"] = REACT.profile
            workspace["verification"]["browser"]["entry"] = REACT.entry
            workspace["files"] = [{"path": path, "sha256": "b" * 64} for path in (*REACT.starter(), "src/App.tsx")]
        goal = "Add a #filter checkbox that restricts #item when checked. Keep the existing initial state."
        source = '<input type="checkbox" id="filter" /><div id="item">private draft</div>'
        edit = {"path": "src/App.tsx" if compiled else "index.html", "content": source}
        if compiled:
            edit["content"] = "export default function App() {return <>" + source + "</>}"
        events = []
        with patch("orchestration.engineering.develop", AsyncMock(return_value=[edit])):
            result = await runner._work(EngineeringPlan(adaptive=True).nodes[1], goal, workspace,
                                        {"conversation": "d" * 32, "revision": "e" * 32},
                                        "home", "run", RunBudget(24000), lambda k, d: events.append((k, d)),
                                        context=[], replies=None, memory=None, state=None, persist=None)
        return result["contract"], events

    async def test_text_on_checkbox_requests_a_new_typed_plan_before_execution(self):
        valid = [observe("Open"), ENABLE, observe("Restricted"), ["expect_checked", "#filter", True]]
        contract, events = await self.check(valid)
        self.assertEqual(contract["browser"]["actions"], _design_actions(valid))
        self.assertTrue(contract["replay_previous_browser"])
        initial, revised = self.runner._generate.await_args_list
        self.assertNotIn("expect_checked", initial.args[1])
        self.assertIn("expect_checked", revised.args[1])
        self.assertNotIn("private draft", revised.args[2])
        self.assertEqual(json.loads(revised.args[2])["rejected_actions"], self.first)
        self.assertIn("expect_checked", json.dumps(revised.kwargs["response_schema"]))
        self.assertEqual([d["category"] for k, d in events if k == "engineering.proposal_rejected"],
                         ["browser_state_conflict"])

    async def test_compiled_draft_keeps_the_previous_replay_and_uses_the_typed_read(self):
        steps = [observe("Open"), ENABLE, observe("Restricted"), ["expect_checked", "#filter", True]]
        contract, _ = await self.check(steps, compiled=True)
        self.assertTrue(contract["replay_previous_browser"])
        self.assertEqual(contract["browser"]["actions"], _design_actions(steps))
        self.assertEqual(self.runner._generate.await_count, 2)

    async def test_unproved_checkbox_state_stops_after_existing_retry(self):
        with self.assertRaises(InvalidReport):
            await self.check([observe("Open"), ENABLE, observe("Restricted")])
        self.assertEqual(self.runner._generate.await_count, 2)

    async def test_regular_checkbox_effect_needs_no_new_prompt(self):
        valid = [observe("Open"), ENABLE, observe("Restricted")]
        contract, _ = await self.check([], first=valid)
        self.assertEqual(contract["browser"]["actions"], _design_actions(valid))
        self.assertEqual(self.runner._generate.await_count, 1)
        self.assertNotIn("expect_checked", self.runner._generate.await_args.args[1])


class RevisionCheckTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_chat_check_designer_can_use_only_the_pinned_parents_relative_changes(self):
        actions = []
        for score, rank in ((416, 38), (417, 39), (421, 39), (422, 40)):
            actions.extend([["fill", "#score", str(score)],
                            ["click_expect_change", "#grade", "#rank", str(rank)]])
        parent = {"server": "static", "entry": ".", "actions": _design_actions(actions)}
        work = {"files": [{"path": "index.html"}], "base": "b" * 64, "revision": "a" * 32,
                "verification": {"browser": parent}}
        draft = {"path": "index.html", "content": '<input id="score"><output id="rank">private</output>'}
        for revision, history, expect in ((work["revision"], [], True), ("c" * 32, [], False),
                                          (work["revision"], [{"role": "user", "content": "Use a new scale"}], False)):
            runner = EngineeringRun(None, SimpleNamespace(), AgentRegistry.load())
            runner._model = AsyncMock(return_value={"steps": []})
            with (patch("orchestration.engineering.develop", AsyncMock(return_value=[draft])),
                  patch.object(runner, "_fits", return_value=True)):
                await runner._work(EngineeringPlan(adaptive=True).nodes[1], "Add a result to the current page", work,
                                   {"revision": revision}, "home", "run", RunBudget(24000), lambda *_: None,
                                   context=history, replies=None, memory=None, state=None, persist=None)
            data = runner._model.await_args.args[2]
            self.assertEqual("parent_numeric_observations" in data, expect)
            for value in ("416", "417", "421", "422", "private"):
                self.assertNotIn(value, json.dumps(data.get("parent_numeric_observations")))

    async def test_step_reference_binds_every_output_to_the_verified_parent_without_disclosing_it(self):
        runner = EngineeringRun(SimpleNamespace(), SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        advance, restore = ["click", "#advance"], ["click", "#home"]
        start = [observe("Stage 8"), ["expect_text_exact", "#zone", "Coast"]]
        second = [observe("Stage 9"), ["expect_text_exact", "#zone", "Ridge"]]
        prior = {"server": "static", "entry": ".", "actions": _design_actions(
            [*start, advance, *second, advance, observe("Stage 10"), ["expect_text_exact", "#zone", "Dune"]])}
        workspace = {"base": "a" * 64, "files": [{"path": "index.html", "sha256": "b" * 64}],
                     "revision": "b" * 32, "verification": {"browser": prior}}
        proposal = [advance, observe("A"), restore, observe("B"), restore, observe("B")]
        replan = {"initial": "0", "sequence": [["#advance", "1"], ["#home", "0"], ["#home", "0"]]}
        runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(raw),
            model="local", output_tokens=90) for raw in (
                {"design": "Check transitions", "browser": {"actions": proposal}}, replan)])
        with patch("orchestration.engineering.develop", AsyncMock(
                return_value=[{"path": "index.html", "content": '<button id="home">Home</button>'}])):
            result = await runner._work(EngineeringPlan(adaptive=True).nodes[1],
                                        "Add a #home button to reset both fields to the opening state.",
                                        workspace, {"conversation": "a" * 32, "revision": "b" * 32},
                                        "home", "run", RunBudget(24000), lambda *_: None,
                                        context=[], replies=None, memory=None, state=None, persist=None)
        self.assertTrue(result["contract"]["replay_previous_browser"])
        self.assertEqual(result["contract"]["browser"]["actions"],
                         _design_actions([advance, *second, restore, *start, restore, *start]))
        prompt = runner._generate.await_args.args[1:3]
        self.assertIn("prior_control", str(prompt))
        for value in ("Stage 8", "Coast", "Stage 9", "Ridge", "Stage 10", "Dune"):
            self.assertNotIn(value, str(prompt))

        from orchestration.browser_persistence import prior_click_states
        from orchestration.browser_state_checks import expand_button_sequence, state_retry

        states = prior_click_states([prior], ["#advance"])
        rejected = dict(prior, actions=_design_actions(proposal))
        scope = state_retry(rejected, states, "#advance")
        for invalid in (dict(replan, initial="1"), dict(replan, sequence=replan["sequence"][:-1]),
                        dict(replan, sequence=[["#advance", "1"], ["#home", "1"], ["#home", "1"]]),
                        dict(replan, sequence=[["#advance", "3"], *replan["sequence"][1:]])):
            with self.assertRaises(InvalidReport):
                expand_button_sequence(invalid, scope, scope["required_buttons"], states=states)
        self.assertIsNone(state_retry(dict(rejected, path="/different"), states, "#advance"))
        self.assertIsNone(state_retry(dict(rejected, actions=_design_actions([*proposal, ["click", "#other"]])),
                                      states, "#advance"))
        for other in (dict(prior, path="/other"), dict(prior, entry="elsewhere"), dict(prior, server="node"),
                      dict(prior, actions=_design_actions([observe("Changed")])),
                      dict(prior, actions=_design_actions([["fill", "#name", "private"]]))):
            self.assertFalse(prior_click_states([prior, other], ["#advance"]))
        self.assertFalse(prior_click_states([dict(prior, actions=prior["actions"][:-1])], ["#advance"]))
        self.assertFalse(prior_click_states([prior], ["#advance", "#other"]))

    def test_effect_hints_are_relations_between_repeated_isolated_checks(self):
        from orchestration.browser_persistence import repeated_effects

        def history(control, start, *after):
            return {"actions": _design_actions([observe(start), *(
                ["click_expect_change", control, "#item", text] for text in after)])}

        old = history("#turn", "110", "97", "84")
        swap = history("#flip", "Internal status", "Second status", "Internal status")
        form = history("#apply", "10", "20", "30")
        form["actions"].insert(0, {"type": "fill", "selector": "#account", "text": "Private input"})
        focus = {"#turn", "#flip", "#apply"}
        self.assertEqual(repeated_effects([old, swap, form], focus), [
            {"control": "#turn", "output": "#item", "observed_change_per_click": -13},
            {"control": "#flip", "output": "#item", "reversed_after_second_click": True},
        ])
        for previous in ([history("#turn", "110", "97")], [old, history("#turn", "60", "40")],
                         [history("#flip", "Private A", "Private B", "Private C")],
                         [history("#apply", "100002", "100008", "100014")], [form]):
            self.assertEqual(repeated_effects(previous, focus), [])
        self.assertEqual(repeated_effects([old], {"#other"}), [])

        from orchestration.browser_persistence import stable_results, restore_results

        def bind(*checks):
            return stable_results(checks, ["#lock"])

        saved = {"server": "static", "entry": "dist", "actions": _design_actions([
            observe("Original"), ["click_expect_change", "#lock", "#item", "Private"],
            ["click", "#lock"], observe("Private")])}
        refs = bind(saved)
        self.assertEqual(refs, {("#lock", "#item"): "Private"})
        value = {"actions": [["click_expect_change", "#other", "#item", "Else"],
                             ["click_expect_previous", "#lock", "#item"]]}
        required = {("#other", "#item")}
        bound = restore_results(value, refs, required)
        self.assertEqual(bound["actions"], [value["actions"][0], ["click_expect_change", "#lock", "#item", "Private"]])
        self.assertNotIn("Private", str(value))
        for other in (["click_expect_previous", "#other", "#item"], ["click_expect_previous", "#lock"],
                      ["click_expect_previous", "#lock", "#other"], ["click_expect_previous", [], "#item"]):
            with self.subTest(other=other), self.assertRaises(InvalidReport):
                restore_results({"actions": [value["actions"][0], other]}, refs, required)
        sentence = {"category": "decision", "trust": "user_recorded", "excerpt": "Use the label On call."}
        literal = dict(sentence, excerpt='Use the label "On call."')
        ambiguous = {"actions": [["click_expect_change", "#other", "#item", "On call."], value["actions"][1]]}
        with self.assertRaisesRegex(InvalidReport, "sentence delimiter"):
            restore_results(ambiguous, refs, required, evidence=[sentence])
        for data in ({"evidence": [literal]}, {"evidence": [sentence], "goal": 'Set it to "On call."'},
                     {"evidence": [dict(sentence, trust="model_assumption")]}, {}):
            checked = restore_results(ambiguous, refs, required, **data)
            self.assertEqual(checked["actions"][0][-1], "On call.")
        for controls in ([old], [form], [dict(saved, path="/page")],
                         [dict(saved, actions=saved["actions"][:2])],
                         # Two one-off checks with different openings do
                         # not establish a repeat on the same page.
                         [dict(saved, actions=saved["actions"][:2]),
                          dict(saved, actions=history("#lock", "Different", "Private")["actions"])],
                         [dict(saved, actions=saved["actions"][1:])],
                         [dict(saved, actions=_design_actions([
                             ["expect_text_exact", "#lock", "Original"],
                             ["click_expect_change", "#lock", "#lock", "Private"],
                             ["click", "#lock"], ["expect_text_exact", "#lock", "Private"]]))],
                         [saved, dict(saved, actions=history("#lock", "One", "Two", "Two")["actions"])],
                         [dict(saved, actions=[{"type": "fill", "selector": "#name", "text": "Hi"},
                                               *saved["actions"]])]):
            self.assertEqual(bind(*controls), {})

    def test_replay_conflict_requires_the_same_page_inputs_action_prefix_and_exact_target(self):
        from orchestration.browser_persistence import replay_conflict

        def page(actions):
            return {"server": "static", "entry": ".", "path": "/", "actions": _design_actions(actions)}

        first = ["fill", "#title", "first"]
        second = ["fill", "#title", "second"]
        save = ["click", "#store"]
        saved = page([first, save, observe("Saved"), save, observe("Already exists")])
        fresh = [["navigate", "/"], first, ["click_expect_change", "#store", "#item", "Rejected"]]
        self.assertEqual(replay_conflict(page(fresh), [saved]), "interaction")
        self.assertEqual(replay_conflict(page([first, save, save, observe("Saved")]), [saved]), "interaction")
        self.assertEqual(replay_conflict(page([observe("A")]), [page([observe("B")])]), "opening")
        for different in (
                [second, save, observe("Rejected")],
                [first, save, ["expect_text_exact", "#other", "Rejected"]],
                [first, save, observe("Saved"), save, observe("Already exists")],
                [first, save, ["navigate", "/"], observe("Reset")],
                [first, save, ["expect_text", "#item", "Save"]],
        ):
            self.assertIsNone(replay_conflict(page(different), [saved]))
        self.assertIsNone(replay_conflict(page(fresh), [dict(saved, path="/other")]))

    async def test_compatible_replan_keeps_the_original_checks_and_never_discloses_earlier_text(self):
        runner = EngineeringRun(SimpleNamespace(), SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        prior = {"server": "static", "entry": ".", "actions": _design_actions([
            ["click", "#archive"], observe("Prior project text")])}
        workspace = {"base": "a" * 64, "files": [{"path": "index.html", "sha256": "b" * 64}],
                     "revision": "b" * 32, "verification": {"browser": prior}}
        change = ["click_expect_change", "#restore", "#item", "Ready"]
        runner._generate = AsyncMock(side_effect=[SimpleNamespace(
            text=json.dumps({"design": "verify", "browser": {"actions": proposal}}),
            model="local", output_tokens=60) for proposal in
            ([["click_expect_change", "#archive", "#item", "Assumed"], change], [change])])
        events = []
        with patch("orchestration.engineering.develop", AsyncMock(
                return_value=[{"path": "index.html", "content": '<button id="restore">Restore</button>'}])):
            result = await runner._work(EngineeringPlan(adaptive=True).nodes[1],
                                        "Add a restore control that returns the status to Ready",
                                        workspace, {"conversation": "a" * 32, "revision": "b" * 32},
                                        "home", "run", RunBudget(24000), lambda k, d: events.append((k, d)),
                                        context=[], replies=None, memory=None, state=None, persist=None)
        self.assertEqual([d["category"] for k, d in events if k == "engineering.proposal_rejected"],
                         ["browser_state_conflict"])
        self.assertEqual(result["contract"]["browser"]["actions"], _design_actions([change]))
        self.assertTrue(result["contract"]["replay_previous_browser"])
        self.assertNotIn("Prior project text", str([call.args[1:3] for call in runner._generate.await_args_list]))

        # A retained, verified, idempotent effect can be used in a new
        # interaction without sending the old assertion to the planner.
        from execution.web_builds import REACT, starter

        workspace["selected_web_build"] = REACT.profile
        workspace["files"] = [{"path": path, "sha256": "b" * 64} for path in starter()]
        prior.update(entry="dist", actions=_design_actions([
            observe("Opening label"), ["click_expect_change", "#archive", "#item", "Prior project text"],
            ["click", "#archive"], observe("Prior project text")]))
        source = {"path": "src/App.tsx", "content": (
            '<button id="archive">Store</button><button id="restore">Restore</button>'
            '<output id="item">Draft output</output>')}
        binding = ["click_expect_previous", "#archive", "#item"]
        proposed = json.dumps({"design": "Check both effects", "browser": {"actions": [change, binding]}})
        goal = "Add button #restore setting #item to Ready. Check #archive works afterwards."

        async def update(revision):
            replies = [proposed] * 2 if isinstance(proposed, str) else proposed
            runner._generate = AsyncMock(side_effect=[
                SimpleNamespace(text=text, model="local", output_tokens=80) for text in replies])
            with patch("orchestration.engineering.develop", AsyncMock(return_value=[source])):
                return await runner._work(EngineeringPlan(adaptive=True).nodes[1], goal,
                    workspace, {"conversation": "a" * 32, "revision": revision},
                    "home", "run", RunBudget(24000), lambda *_: None,
                    context=[], replies=None, memory=None, state=None, persist=None)

        planned = await update(workspace["revision"])
        self.assertTrue(planned["contract"]["replay_previous_browser"])
        self.assertEqual(planned["contract"]["browser"]["actions"], _design_actions([
            change, ["click_expect_change", "#archive", "#item", "Prior project text"]]))
        request = runner._generate.await_args.args[2]
        self.assertEqual(json.loads(request)["unchanged_actions"], [binding])
        for untrusted in ("Prior project text", "Opening label", "Draft output"):
            self.assertNotIn(untrusted, request)
        with self.assertRaises(InvalidReport):
            await update("c" * 32)
        # Replaying only an old button cannot prove the newly requested effect.
        proposed = json.dumps({"design": "Check old only", "browser": {"actions": [binding]}})
        with self.assertRaises(InvalidReport):
            await update(workspace["revision"])
        # A change can disable old controls only in the new state. Running
        # the parent in a fresh browser does not exercise that transition.
        guess = ["click_expect_change", "#archive", "#item", "Invented"]
        for actions in ([change], [binding, change], [change, guess]):
            proposed = json.dumps({"design": "Incomplete return", "browser": {"actions": actions}})
            with self.assertRaises(InvalidReport):
                await update(workspace["revision"])
        # A generic scenario cannot express the parent's verified effect.
        proposed = [proposed, json.dumps({"design": "Check both effects", "browser": {"actions": [change, binding]}})]
        recovered = await update(workspace["revision"])
        self.assertEqual(recovered["contract"], planned["contract"])
        self.assertEqual(json.loads(runner._generate.await_args.args[2])["unchanged_actions"], [binding])

    async def verify(self, second, *, explicit=False, no_revision=False, replies=None):
        self.runner = runner = EngineeringRun(SimpleNamespace(), SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        runner._generate = AsyncMock(side_effect=[SimpleNamespace(
            text=json.dumps({"design": "Test playlist switching", "browser": {"actions": sequence}}),
            model="local", output_tokens=50) for sequence in (WEAK, second)])
        workspace = {"base": "a" * 64, "files": [{"path": "index.html", "sha256": "b" * 64}],
                     "verification": {"browser": {"server": "static", "entry": ".", "actions": [
                         {"type": "click_expect_change", "selector": "#pick",
                          "result_selector": "#item", "text": "Second"}]}}}
        goal = ("Add the #filter checkbox to this playlist. Turning it on skips unavailable tracks. "
                "When it is turned off keep the playing track.")
        if explicit:
            goal += ' Click #pick, expect "Second" in #item.'
        source = '<input type="checkbox" id="filter"><div id="item">private result</div>'
        events = []
        with patch("orchestration.engineering.develop", AsyncMock(
                return_value=[{"path": "index.html", "content": source}])):
            result = await runner._work(EngineeringPlan(adaptive=True).nodes[1], goal, workspace,
                                        {"conversation": "a" * 32, "revision": None if no_revision else "b" * 32},
                                        "home", "run", RunBudget(24000), lambda k, d: events.append((k, d)),
                                        context=[], replies=replies, memory=None, state=None, persist=None)
        return result["contract"], events

    async def test_correction_preserves_replay_and_derives_its_own_expectation(self):
        contract, events = await self.verify(STRONG)
        self.assertEqual(self.runner._generate.await_count, 2)
        retry = self.runner._generate.await_args
        self.assertEqual(json.loads(retry.args[2])["rejected_actions"], WEAK)
        self.assertNotIn("private result", retry.args[2])
        self.assertIn("noninitial", retry.args[1])
        self.assertEqual([d["category"] for k, d in events if k == "engineering.proposal_rejected"],
                         ["browser_reverse_coverage"])
        self.assertEqual(contract["browser"]["actions"], _design_actions(STRONG))
        self.assertTrue(contract["replay_previous_browser"])

    async def test_incomplete_retry_still_fails_and_does_not_expand_budget(self):
        with self.assertRaises(InvalidReport):
            await self.verify(START)
        self.assertEqual(self.runner._generate.await_count, 2)

    async def test_first_version_and_quoted_instructions_are_excluded(self):
        for options in ({"no_revision": True}, {"replies": [{"quote": "select a track", "comment": "check it"}]}):
            with self.subTest(options=options):
                await self.verify(WEAK, **options)
                self.assertEqual(self.runner._generate.await_count, 1)

    async def test_user_sequence_takes_priority(self):
        contract, _ = await self.verify(WEAK, explicit=True)
        self.assertEqual(self.runner._generate.await_count, 1)
        self.assertTrue(contract["replay_previous_browser"])


class ButtonSequenceRetryTests(unittest.IsolatedAsyncioTestCase):
    def test_ordered_returns_use_the_actual_prior_field_and_keep_every_other_assertion(self):
        from orchestration.browser_state_checks import bind_reverse_history

        def see(name, text):
            return dict(type="expect_text_exact", selector=name, text=text)

        def change(control, name, text):
            return dict(type="click_expect_change", selector=control, result_selector=name, text=text)

        forward = [see("#card", "open"), see("#room", "A"), change("#close", "#card", "closed"),
                   change("#move", "#room", "B"), change("#send", "#card", "sent")]
        first = change("#back", "#card", "closed")
        second = change("#back", "#room", "A")
        tail = [see("#room", "A"), see("#card", "open"), change("#move", "#room", "B")]
        back = dict(type="click", selector="#back")
        plan = forward + [first, second, back] + tail
        request = "#back reverts the last edit until history is empty, then it has no effect."
        result = bind_reverse_history(plan, request)
        self.assertEqual(result, forward + [first, second, change("#back", "#card", "open"),
                                           *tail[:2], back, *forward[:2], tail[-1]])
        self.assertEqual(bind_reverse_history(result, request), result)
        # A later field was predicted one click too early. Restore the intermediate
        # state first, then check that both fields return to their starting values.
        more = forward + [change("#move", "#room", "C")]
        twice = [change("#back", "#room", "B"), first]
        early = change("#back", "#card", "open")
        repaired = bind_reverse_history(more + twice + [early, back], request)
        self.assertEqual(repaired[:len(more) + 4], more + twice + [second, early])
        self.assertEqual(bind_reverse_history(plan, "#back מבטל את הפעולה האחרונה עד שההיסטוריה ריקה."),
                         forward + [first, second, change("#back", "#card", "open")] + tail)
        for suffix in ("disables itself with no effect on the score", "it has no effect unless Shift is held",
                       "there is no change to the label", "no change is allowed"):
            goal = request.replace("it has no effect", suffix)
            self.assertEqual(bind_reverse_history(plan, goal),
                             forward + [first, second, change("#back", "#card", "open")] + tail, suffix)
        for other in ("#back reverts the last edit once.", "Never " + request,
                      request.replace("#back", "#else"), request.replace("last", "first")):
            self.assertEqual(bind_reverse_history(plan, other), plan)
        for seq in (plan[1:], forward + [second, first, back], forward + [first, second],
                    forward + [first, second, dict(back, selector="#clear")],
                    forward + [first, second, change("#back", "#card", "unknown")],
                    forward + [first, second, back, see("#room", "C")]):
            self.assertEqual(bind_reverse_history(seq, request), seq)

    def test_only_unambiguous_button_plans_replan_as_sequences(self):
        from orchestration.browser_state_checks import button_retry
        data = {"button_captions": {"#arm": "Arm"}, "required_control_labels": ["Arm"]}
        actions = [observe("Off"), ["click", "#arm"], observe("On"),
                   ["click_expect_change", "#arm", "#item", "On"]]
        self.assertEqual(button_retry(data, actions), {
            "result_selector": "#item", "boundary_buttons": ["#arm"], "repeated_buttons": ["#arm"],
        })
        for change in ({"operator_checks": [{}]}, {"replies": [{}]}, {"required_control_labels": ["Reset"]},
                       {"input_selectors": ["#input"]}, {"button_captions": {}}):
            self.assertIsNone(button_retry({**data, **change}, actions))
        for extra in (["click", "#arm"], ["click_expect_change", "#other", "#item", "Off"],
                      ["fill", "#input", "Off"], ["navigate", "/"], ["expect_text_exact", "#second", "Off"]):
            self.assertIsNone(button_retry(data, [*actions, extra]))
        self.assertIsNone(button_retry(data, [["expect_text_exact", "span", "Off"], *actions[1:]]))

    def test_opening_and_repeat_at_reset_are_separate_obligations(self):
        from orchestration.browser_state_checks import button_retry, expand_button_sequence
        buttons = {"#clear": "Clear", "#add": "Add"}
        data = {"button_captions": buttons, "required_control_labels": ["Clear"]}
        rejected = [observe("Empty"), ["click_expect_change", "#clear", "#item", "Empty"],
                    ["click_expect_change", "#add", "#item", "One"], ["click", "#clear"], observe("Empty"),
                    ["click_expect_change", "#clear", "#item", "Empty"]]
        scope = button_retry(data, rejected)
        clear, add = ["#clear", "Zero"], ["#add", "First"]
        # The verifier predicts fresh text. A legitimate reset can return to the opening value.
        valid = {"initial": "Zero", "sequence": [clear, add, clear, clear]}
        actions = expand_button_sequence(valid, scope, buttons)["browser"]["actions"]
        self.assertEqual(actions, [observe("Zero"), ["click", "#clear"], observe("Zero"),
                                   ["click_expect_change", "#add", "#item", "First"],
                                   ["click_expect_change", "#clear", "#item", "Zero"],
                                   ["click", "#clear"], observe("Zero")])
        for rows in ([add, clear, clear], [clear, add, clear], [clear, clear, add, clear]):
            with self.subTest(rows=rows), self.assertRaises(InvalidReport):
                expand_button_sequence({"initial": "Zero", "sequence": rows}, scope, buttons)

    def test_requested_ids_preserve_real_change_and_repeat_without_captions(self):
        from orchestration.browser_state_checks import button_retry, expand_button_sequence
        controls = [{"id": "open", "tag": "button"}, {"id": "lock", "tag": "button"}]
        interface = {"a.tsx": controls, "b.tsx": [{"id": "item", "tag": "output"}]}
        data = {"interface": interface, "requested_ids": ["#item", "#open", "#lock"]}
        cycle = [["#open", "Unlocked"], ["#open", "Unlocked"], ["#lock", "Locked"]]
        bad = [observe("Locked"), *[["click_expect_change", button, "#item", text] for button, text in cycle]]
        scope = button_retry(data, bad)
        self.assertEqual(scope["repeated_buttons"], ["#open"])
        self.assertEqual(scope["required_buttons"], ["#lock", "#open"])
        self.assertNotIn("Unlocked", json.dumps(scope))
        def expand(rows):
            return expand_button_sequence({"initial": "Locked", "sequence": rows}, scope, scope["required_buttons"])
        self.assertEqual(expand(cycle)["browser"]["actions"],
                         [*bad[:2], ["click", "#open"], observe("Unlocked"), bad[-1]])
        for rows in (cycle[1:], cycle[:-1], [["#open", "Locked"], ["#lock", "Other"]]):
            with self.subTest(rows=rows), self.assertRaises(InvalidReport):
                expand(rows)
        for other in ({"operator_checks": [{}]}, {"replies": [{}]}, {"input_selectors": ["#query"]},
                      {"required_control_labels": ["Close"]}, {"requested_ids": ["#open", "#lock"]},
                      {"requested_ids": ["#item", "#open"]}, {"interface": {"a": controls}},
                      {"interface": dict(interface, dup=controls)},
                      {"interface": dict(interface, field=[{"tag": "input", "id": "query"}])}):
            with self.subTest(other=other):
                self.assertIsNone(button_retry({**data, **other}, bad))

    def test_selector_and_caption_can_each_require_their_own_repeat(self):
        from orchestration.browser_state_checks import button_retry, expand_button_sequence
        buttons = {"#go": "Start", "#stop": "Stop"}
        data = {"button_captions": buttons, "required_control_labels": ["Stop"]}
        cycle = [["#go", "Running"], ["#go", "Running"], ["#stop", "Idle"], ["#stop", "Idle"]]
        actions = [observe("Idle"), *[["click_expect_change", button, "#item", text] for button, text in cycle]]
        self.assertEqual(button_retry(data, actions)["repeated_buttons"], ["#stop"])
        scope = button_retry(dict(data, required_control_selectors=["#go"]), actions)
        self.assertEqual(scope["repeated_buttons"], ["#go", "#stop"])
        expand_button_sequence({"initial": "Idle", "sequence": cycle}, scope, buttons)
        for rows in (cycle[1:], cycle[:-1]):
            with self.subTest(rows=rows), self.assertRaises(InvalidReport):
                expand_button_sequence({"initial": "Idle", "sequence": rows}, scope, buttons)

    async def design(self, retry):
        run = EngineeringRun(SimpleNamespace(), SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        self.run_engine = run
        rejected = {"design": "Change and preserve", "browser": {"actions": [
            ["expect_text_exact", "#state", "Idle"],
            ["click_expect_change", "#start", "#state", "Playing"],
            ["click_expect_change", "#pause", "#state", "Paused"],
            ["click_expect_change", "#pause", "#state", "Paused"],
        ]}}
        run._generate = AsyncMock(side_effect=[SimpleNamespace(
            text=json.dumps(row), model="fixture", output_tokens=70) for row in (rejected, retry)])
        page = ('<button id="start">Start</button><button id="pause">Pause</button>'
                '<div id="state">private answer</div>')
        workspace = {"base": "a" * 64, "files": [{"path": "index.html", "sha256": "b" * 64}],
                     "verification": {"browser": {"server": "static", "entry": ".", "actions": [
                         {"type": "click_expect_change", "selector": "#start", "result_selector": "#state",
                          "text": "old private result"}]}}}
        with patch("orchestration.engineering.develop", AsyncMock(
                return_value=[{"path": "index.html", "content": page}])):
            result = await run._work(EngineeringPlan(adaptive=True).nodes[1],
                'Add a button labeled "Pause" to pause playback. Repeat clicks leave it paused.',
                workspace, {"conversation": "a" * 32, "revision": "b" * 32},
                "home", "run", RunBudget(24000), lambda *_: None,
                context=[{"role": "user", "content": 'Button "Start" starts playing.'}],
                replies=None, memory=None, state=None, persist=None)
        return result["contract"]

    async def test_new_predictions_preserve_changed_click_no_op_and_exact_caption(self):
        contract = await self.design({"initial": "Idle", "sequence": [
            ["#start", "Playing"], ["#pause", "Paused"], ["#pause", "Paused"]]})
        request = self.run_engine._generate.await_args
        self.assertEqual(self.run_engine._generate.await_count, 2)
        self.assertIn("sequence", request.kwargs["response_schema"]["required"])
        self.assertEqual(json.loads(request.args[2])["result_selector"], "#state")
        self.assertEqual(json.loads(request.args[2])["repeated_buttons"], ["#pause"])
        for field in ("private", "rejected_actions", "Paused"):
            self.assertNotIn(field, request.args[2])
        self.assertTrue(contract["replay_previous_browser"])
        actions = contract["browser"]["actions"]
        self.assertEqual(actions, _design_actions([
            ["expect_text_exact", "#state", "Idle"],
            ["click_expect_change", "#start", "#state", "Playing"],
            ["expect_text_exact", "#pause", "Pause"],
            ["click_expect_change", "#pause", "#state", "Paused"],
            ["expect_text_exact", "#pause", "Pause"],
            ["click", "#pause"], ["expect_text_exact", "#state", "Paused"],
        ]))

    async def test_an_unrelated_no_op_cannot_replace_a_repeated_click(self):
        for steps in (
            [["#pause", "Idle"], ["#start", "Playing"], ["#pause", "Paused"]],
            [["#pause", "Paused"], ["#start", "Playing"], ["#pause", "Playing"]],
        ):
            with self.subTest(steps=steps), self.assertRaises(InvalidReport):
                await self.design({"initial": "Idle", "sequence": steps})
            self.assertEqual(self.run_engine._generate.await_count, 2)

    async def test_redundant_unknown_and_dropped_clicks_fail_closed(self):
        good = [["#start", "Playing"], ["#pause", "Paused"]]
        for steps in ([], good[:1], [["#pause", "Idle"]], good, [*good, ["#reset", "Paused"]],
                      [*good, ["#pause", 3]], [*good, ["#pause"]], [*good, [[], "Paused"]]):
            with self.subTest(steps=steps), self.assertRaises(InvalidReport):
                await self.design({"initial": "Idle", "sequence": steps})
            self.assertEqual(self.run_engine._generate.await_count, 2)

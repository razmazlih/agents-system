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


class RevisionCheckTests(unittest.IsolatedAsyncioTestCase):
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

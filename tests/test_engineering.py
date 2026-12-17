"""Phase 2 offline infrastructure checks. Real inference is exercised by scripts.accept_engineering."""

from contextlib import asynccontextmanager, closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
import asyncio
import json
import os
import sqlite3
import unittest

import httpx

from agents import AgentRegistry
from backend.app import create_app
from execution.broker import Broker
from execution.browser import MAX_BROWSER_ACTIONS
from execution.client import BrokerClient
from execution.dependencies import ApprovedDependencies
from execution.delivery import _zip
from execution.engineering_checks import verification_digest
from execution.protocol import ExecutionError, VERSION, digest, encode, fingerprint
from memory.store import CONVERSATION_SCHEMA, SCHEMA, SCHEMA_VERSION, Store
from models import Gateway, ProviderUnavailable, RunBudget
from models.hardware import OllamaInventory
from models.resources import ResourceManager
from tests.test_adaptive_gateway import LIGHT, make_gateway, native
from tests.test_hardware_resources import mac
from tests.website_delivery_cases import CASES, plan as website_plan
from orchestration.browser_counter import explicit_counter_plan, simple_counter_plan
from orchestration.browser_division import explicit_division_plan, parse_division
from orchestration.browser_queue import parse_declared_queue
from orchestration.browser_choice import parse_monthly_choice, parse_swatch_choice
from orchestration.browser_flashcards import parse_flashcards
from orchestration.browser_heading import server_heading_plan
from orchestration.browser_markable_list import parse_markable_list
from orchestration.browser_server_form import parse_server_append_form
from orchestration.browser_temperature import parse_declared_temperature, parse_temperature_app
from orchestration.browser_text_transform import explicit_text_transform_plan
from orchestration.browser_seeded_search import parse_seeded_search
from orchestration.browser_page_content import literal_page_plan, repair_literal_page_content
from orchestration.browser_disclosure import parse_native_faq
from orchestration.browser_list import bind_append_submission, ground_append_scenarios, simple_append_plan, unseed_append_script
from orchestration.engineering import (Design, EngineeringRun, Implementation, _one_source_proposal,
                                       _repair_evidence, _scenario_browser_proposal, _initial_static_output,
                                       _repair_generated_layout,
                                       _align_generated_output_precision, _rebind_generated_output,
                                       _python_entry_failure_excerpt, _repair_literal_selector_ids,
                                       _wire_generated_script,
                                       _missing_static_ids, _restore_bound_outputs)
from orchestration.reports import InvalidReport
from orchestration.source_actions import source_signature


BROWSER = {"server": "static", "entry": ".", "actions": [
    {"type": "expect_text", "selector": "h1", "text": "Verified"},
]}
HTML = {"path": "index.html", "content": "<h1>Verified</h1>", "expected_sha256": None}


class BrokerTests(unittest.TestCase):
    def setUp(self):
        storage = TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name)
        self.browser_passes = True
        self.calls = []
        self.delivery = SimpleNamespace(publish=self.publish)
        sandbox = SimpleNamespace(run=self.command)
        self.broker = Broker(self.root, sandbox, self.delivery, browser=self.browser)

    def command(self, snapshot, argv, **kwargs):
        self.calls.append(argv)
        return SimpleNamespace(exit_code=0, stdout="", stderr="", duration_ms=1,
                               artifacts={name: snapshot[name.removeprefix("dist/")] for name in kwargs["artifacts"]})

    def browser(self, sandbox, snapshot, browser, **kwargs):
        self.calls.append(tuple(snapshot))
        return {"passed": self.browser_passes, "viewports": [], "error": None}, None

    def publish(self, project, files, *, entry="index.html", screenshot=None):
        return {"artifact_id": "synthetic", "files": len(files), "sha256": digest(_zip(files))}

    def test_verified_ticket_is_bound_to_project_and_candidate_never_edits_source(self):
        base = self.broker.dispatch("one", "engineering.inspect", {})["base"]
        args = {"base": base, "edits": [HTML], "browser": BROWSER}
        self.browser_passes = False
        failed = self.broker.dispatch("one", "engineering.verify", args)
        self.assertFalse(failed["ok"])
        self.assertNotIn("ticket", failed)
        self.browser_passes = True
        verified = self.broker.dispatch("one", "engineering.verify", args)
        with self.assertRaises(ExecutionError) as context:
            self.broker.dispatch("two", "engineering.deliver", {"ticket": verified["ticket"]})
        self.assertEqual(context.exception.code, "review_expired")
        delivered = self.broker.dispatch("one", "engineering.deliver", {"ticket": verified["ticket"]})
        self.assertEqual(delivered["source_sha256"], fingerprint({"index.html": HTML["content"].encode()}))
        self.assertEqual(self.broker.dispatch("one", "engineering.inspect", {})["files"], [])
        self.broker.dispatch("one", "files.write", dict(HTML, content="User change"))
        with self.assertRaisesRegex(ExecutionError, "changed"):
            self.broker.dispatch("one", "engineering.verify", args)

    def test_cli_delivery_requires_real_output_and_excludes_fixtures(self):
        base = self.broker.dispatch("one", "engineering.inspect", {})["base"]
        program = {"path": "organize.py", "content": "print('done')", "expected_sha256": None}
        check = {"runtime": "python", "entry": "organize.py", "fixtures": {"incoming/a.txt": "sample"},
                 "outputs": {"organized/a.txt": "sample"}, "stdout_contains": "done"}
        observed = []

        def run(files, argv, **kwargs):
            if argv != ("python", "organize.py"):
                return self.command(files, argv, **kwargs)
            self.assertEqual(files["incoming/a.txt"], b"sample")
            self.assertEqual(kwargs["artifacts"], ("organized/a.txt",))
            return SimpleNamespace(exit_code=0, stdout="done", stderr="", duration_ms=1,
                                   artifacts={"organized/a.txt": observed.pop(0)})

        self.broker.sandbox.run = run
        args = {"base": base, "edits": [program], "cli": check}
        observed.extend([b"wrong", b"sample"])
        failed = self.broker.dispatch("one", "engineering.verify", args)
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["cli"]["files"], {"organized/a.txt": False})
        self.assertNotIn("ticket", failed)
        verified = self.broker.dispatch("one", "engineering.verify", args)
        self.assertTrue(verified["ok"])
        delivery = self.broker.dispatch("one", "engineering.deliver", {"ticket": verified["ticket"]})
        self.assertEqual(delivery["source_sha256"], fingerprint({"organize.py": b"print('done')"}))
        self.assertEqual(delivery["files"], 1)

    def test_fresh_conversation_snapshot_does_not_include_or_modify_manual_files(self):
        manual = dict(HTML, content="<h1>Manual workspace</h1>")
        self.broker.dispatch("one", "files.write", manual)
        scope = {"conversation": "a" * 32, "fresh": True}
        inspected = self.broker.dispatch("one", "engineering.inspect", scope)
        self.assertEqual(inspected["files"], [])
        verified = self.broker.dispatch("one", "engineering.verify",
                                        {**scope, "base": inspected["base"], "edits": [HTML], "browser": BROWSER})
        self.assertTrue(verified["ok"])
        delivery = self.broker.dispatch("one", "engineering.deliver",
                                        {"conversation": scope["conversation"], "ticket": verified["ticket"]})
        self.assertEqual(delivery["files"], 1)
        self.assertEqual(self.broker.dispatch("one", "files.read", {"path": "index.html"})["content"], manual["content"])
        with self.assertRaises(ExecutionError) as denied:
            self.broker.dispatch("one", "engineering.inspect", {"fresh": True})
        self.assertEqual(denied.exception.code, "invalid_arguments")

    def test_test_only_detects_zero_tests_and_never_delivers_a_candidate(self):
        file = {"path": "tests/test_math.py", "content": "pass", "expected_sha256": None}
        self.broker.dispatch("one", "files.write", file)
        base = self.broker.dispatch("one", "engineering.inspect", {})["base"]
        args = {"base": base, "edits": [], "test_only": True}
        with self.assertRaises(ExecutionError) as denied:
            self.broker.dispatch("one", "engineering.verify", dict(args, edits=[HTML]))
        self.assertEqual(denied.exception.code, "invalid_arguments")

        def run_for_count(count):
            def run(files, argv, **kwargs):
                result = self.command(files, argv, **kwargs)
                if "unittest" in argv:
                    self.assertEqual(argv[-2:], ("-s", "tests"))
                    result.stderr = f"\n----------------------------------------------------------------------\nRan {count} test in 0.000s\n\nOK\n"
                return result
            return run

        for count in (0, 1):
            self.broker.sandbox.run = run_for_count(count)
            result = self.broker.dispatch("one", "engineering.verify", args)
            self.assertEqual(result["ok"], bool(count))
            self.assertNotIn("ticket", result)
            self.assertEqual(result["commands"][-1]["tests"]["run"], count)

    def test_retained_browser_replay_uses_the_same_candidate_and_blocks_delivery_on_failure(self):
        conversation = "a" * 32
        scope = {"conversation": conversation, "fresh": True}
        base = self.broker.dispatch("one", "engineering.inspect", scope)["base"]
        proof = self.broker.dispatch("one", "engineering.verify",
                                     {**scope, "base": base, "edits": [HTML], "browser": BROWSER})
        receipt = self.broker.dispatch("one", "engineering.deliver",
                                       {"ticket": proof["ticket"], "conversation": conversation})
        retained = {"conversation": conversation, "revision": receipt["revision"]}
        child = "<h1>Hello</h1><p>New behavior</p>"
        args = {**retained, "base": self.broker.dispatch("one", "engineering.inspect", retained)["base"],
                "edits": [{**HTML, "content": child, "expected_sha256": digest(HTML["content"].encode())}],
                "replay_previous_browser": True,
                "browser": {"actions": [{"type": "expect_text_exact", "selector": "p", "text": "New behavior"}]}}
        seen = []
        pass_prior = False

        def browser(sandbox, files, check, **kwargs):
            seen.append((files["index.html"], check.actions[0].selector))
            return {"passed": pass_prior or check.actions[0].selector == "p"}, None

        self.broker.browser = browser
        rejected = self.broker.dispatch("one", "engineering.verify", args)
        self.assertFalse(rejected["ok"])
        self.assertEqual(rejected["error"], "retained_browser_replay_failed")
        self.assertNotIn("ticket", rejected)
        self.assertEqual(len(seen), 1)
        pass_prior = True
        seen.clear()
        verified = self.broker.dispatch("one", "engineering.verify", args)
        self.assertTrue(verified["ok"])
        self.assertIn("ticket", verified)
        self.assertEqual([item[0] for item in seen], [child.encode(), child.encode()])
        self.assertEqual(seen[-1][1], "p")

        delivered = self.broker.dispatch("one", "engineering.deliver",
                                         {"ticket": verified["ticket"], "conversation": conversation})
        self.assertEqual(delivered["parent_revision"], retained["revision"])
        self.assertEqual(delivered["revision"], verified["revision"])
        self.assertEqual(delivered["sha256"], verified["archive_sha256"])
        self.assertEqual(delivered["sha256"], digest(_zip({"index.html": child.encode()})))
        retained["revision"] = delivered["revision"]
        base = self.broker.dispatch("one", "engineering.inspect", retained)["base"]
        pass_prior = False
        edit = {**HTML, "content": "<h1>Changed</h1><p>New behavior</p>",
                "expected_sha256": digest(child.encode())}
        rejected = self.broker.dispatch("one", "engineering.verify",
                                        {**retained, "base": base, "edits": [edit], "browser": args["browser"]})
        self.assertEqual(rejected["error"], "retained_browser_replay_failed")
        self.assertNotIn("ticket", rejected)

    def test_test_only_checks_exact_retained_build_and_rejects_different_output(self):
        conversation = "a" * 32
        scope = {"conversation": conversation, "fresh": True}
        base = self.broker.dispatch("one", "engineering.inspect", scope)["base"]
        package = {"path": "package.json", "expected_sha256": None, "content": '{"scripts":{"build":"fixture"}}'}
        browser = dict(BROWSER, entry="dist")
        proof = self.broker.dispatch("one", "engineering.verify",
                                     {**scope, "base": base, "edits": [HTML, package], "browser": browser,
                                      "build_outputs": ["dist/index.html"]})
        receipt = self.broker.dispatch("one", "engineering.deliver", {"ticket": proof["ticket"], "conversation": conversation})
        retained = {"conversation": conversation, "revision": receipt["revision"]}
        args = {**retained, "base": self.broker.dispatch("one", "engineering.inspect", retained)["base"],
                "edits": [], "test_only": True, "browser": {"actions": []}}
        checked = self.broker.dispatch("one", "engineering.verify", args)
        self.assertTrue(checked["ok"])
        self.assertEqual(checked["source_sha256"], receipt["source_sha256"])
        self.assertNotIn("ticket", checked)

        def changed_build(files, argv, **kwargs):
            return SimpleNamespace(exit_code=0, stdout="", stderr="", duration_ms=1,
                                   artifacts={"dist/index.html": b"<h1>Different output</h1>"})

        self.broker.sandbox.run = changed_build
        changed = self.broker.dispatch("one", "engineering.verify", args)
        self.assertFalse(changed["ok"])
        self.assertEqual(changed["error"], "rebuilt_digest_mismatch")

    def test_nominal_build_returns_exact_dist_bytes_and_denies_overwrite(self):
        base = self.broker.dispatch("one", "engineering.inspect", {})["base"]
        files = [HTML, {"path": "package.json", "expected_sha256": None, "content": '{"scripts":{"build":"fixture"}}'}]
        args = {"base": base, "browser": dict(BROWSER, entry="dist"), "edits": files,
                "build_outputs": ["dist/index.html"]}
        result = self.broker.dispatch("one", "engineering.verify", args)
        self.assertEqual(result["commands"][0]["argv"], ["npm", "run", "build"])
        self.assertEqual(result["commands"][0]["outputs"]["dist/index.html"], digest(HTML["content"].encode()))
        self.assertIn("dist/index.html", self.calls[-1])
        with self.assertRaises(ExecutionError) as context:
            self.broker.dispatch("one", "engineering.verify", dict(args, build_outputs=["index.html"]))
        self.assertEqual(context.exception.code, "invalid_artifacts")
        for action, values in (("terminal.run", {"argv": ["browser", "{}"]}), ("network.proxy", {})):
            with self.assertRaises(ExecutionError) as context:
                self.broker.dispatch("one", action, values)
            self.assertEqual(context.exception.code, "capability_denied")

    def test_approved_download_denies_egress_before_dispatch_and_checks_digest(self):
        body = b"synthetic transport fixture"
        url = "https://files.pythonhosted.org/packages/aa/bb/cc/sample-1.0-py3-none-any.whl"
        seen = []

        def transport(request):
            seen.append(str(request.url))
            return httpx.Response(200, stream=httpx.ByteStream(body))

        cache = ApprovedDependencies(self.root / "cache", transport=httpx.MockTransport(transport))
        expected = digest(body)
        token = lambda path, sha: digest((path + "\n" + sha).encode())
        with self.assertRaises(ExecutionError):
            cache.fetch(url, expected, "unapproved")
        with self.assertRaises(ExecutionError):
            cache.fetch("https://localhost/cache/sample.whl", expected,
                        token("https://localhost/cache/sample.whl", expected))
        self.assertEqual(seen, [])
        with self.assertRaisesRegex(ExecutionError, "differ"):
            cache.fetch(url, "0" * 64, token(url, "0" * 64))
        self.assertFalse(cache.wheels())
        first = cache.fetch(url, expected, token(url, expected))
        repeat = cache.fetch(url, expected, token(url, expected))
        self.assertFalse(first["cached"])
        self.assertTrue(repeat["cached"])
        self.assertEqual(seen, [url, url])


class StrategyTests(unittest.IsolatedAsyncioTestCase):
    def test_long_model_plan_preserves_each_exact_result_and_no_op(self):
        def outcome(value):
            return ["expect_text_exact", "#mode", value]

        values = ["A", "B", "B", "C", "D", "C", "B", "A", "A", "B", "C"]
        steps = [outcome(values[0])]
        for index, value in enumerate(values[1:]):
            steps.extend([["click", "#option" + str(index)], outcome(value)])
        self.assertGreater(len(steps), MAX_BROWSER_ACTIONS)

        def check(actions):
            proposal = Design(design="Cycle through choices", browser={"actions": actions}).model_dump()
            return EngineeringRun._check_design(proposal, "Show the available choices")["browser"]["actions"]

        result = check(steps)
        self.assertLessEqual(len(result), MAX_BROWSER_ACTIONS)
        self.assertEqual([a["text"] for a in result if "text" in a], values)
        self.assertEqual([a["selector"] for a in result if a["type"].startswith("click")],
                         [s[1] for s in steps if s[0] == "click"])
        self.assertEqual([a["selector"] for a in result if a["type"] == "click"], ["#option1", "#option7"])
        self.assertTrue(all(a.get("result_selector") == "#mode"
                            for a in result if a["type"] == "click_expect_change"))
        self.assertEqual(len(check(steps[:-2])), len(steps) - 2)
        for invalid in (
            [steps[0], {"type": "click", "selector": "#option", "path": "/bad"}, *steps[2:]],
            [*steps[:2], {"type": "expect_text_exact", "selector": "#mode", "text": "Z", "extra": 1},
             *steps[3:]],
            [outcome("A")] * (MAX_BROWSER_ACTIONS + 1),
            [outcome("A"), *(["click", "#set"], ["expect_text", "#mode", "B"]) * 10],
            [outcome("A"), *(["click", "#set"], outcome("A")) * 10],
            [outcome("A"), *(["click", "#set"], outcome("B"), outcome("A")) * 14],
        ):
            with self.subTest(first=invalid[1]), self.assertRaises(InvalidReport):
                check(invalid)

    async def test_saved_verification_cannot_certify_different_edits_checks_or_zip(self):
        scope = {"conversation": "a" * 32, "fresh": True}
        base = "b" * 64
        design = {"browser": BROWSER, "build_outputs": []}
        request = EngineeringRun._verification_request(base, [HTML], design, scope, False)
        evidence = {"ok": True, "ticket": "c" * 32, "commands": [], "browser": {"passed": True},
                    "source_sha256": fingerprint({"index.html": HTML["content"].encode()}),
                    "archive_sha256": digest(_zip({"index.html": HTML["content"].encode()})),
                    "revision": "d" * 32, "verification_sha256": verification_digest("one", request, [])}
        issued = {"source_sha256": evidence["source_sha256"], "sha256": evidence["archive_sha256"],
                  "revision": evidence["revision"], "download_url": "/d/fixture"}
        broker = SimpleNamespace(call=AsyncMock(return_value=issued))
        runner = EngineeringRun(broker, SimpleNamespace(), AgentRegistry.load())
        budget = RunBudget()
        plan = await runner.prepare("Build a page", [], "engineering", budget, lambda *_: None)

        async def deliver(edit=HTML, contract=design):
            prior = {"design": {"design": contract, "workspace": {"base": base}},
                     "verification": {"edits": [edit], "evidence": evidence}}
            return await runner.execute_step(
                plan.nodes[-1], plan=plan, goal="Build a page", context=[], prior=prior, budget=budget,
                project="one", run_id="fixture", emit=lambda *_: None, conversation=scope["conversation"], intent="build")

        for override in ({"edit": dict(HTML, content="Different")},
                         {"contract": dict(design, browser=dict(BROWSER, path="/another"))}):
            with self.assertRaises(ExecutionError) as rejected:
                await deliver(**override)
            self.assertEqual(rejected.exception.code, "invalid_evidence")
        broker.call.assert_not_awaited()
        broker.call.return_value = dict(issued, sha256="e" * 64)
        with self.assertRaises(ExecutionError) as rejected:
            await deliver()
        self.assertEqual(rejected.exception.code, "digest_mismatch")
        broker.call.return_value = issued
        self.assertEqual((await deliver())["delivery"], issued)

    def test_unfamiliar_workflow_still_requires_a_changed_result(self):
        goal = "Use #sample to calibrate #signal."
        actions = [["fill", "#sample", "7"], ["click", "#apply"], ["expect_text_exact", "#signal", "14"]]
        design = Design(design="Calibrate", browser={"actions": actions}).model_dump()
        checked = EngineeringRun._check_design(design, goal)["browser"]["actions"]
        self.assertEqual(checked[-1], {"type": "click_expect_change", "selector": "#apply",
                                      "result_selector": "#signal", "text": "14"})
        with self.assertRaisesRegex(InvalidReport, "observable"):
            EngineeringRun._check_design(dict(design, browser={"actions": [["expect_text", "h1", "OK"], *actions[:2]]}), goal)

    def test_initial_literal_is_required_even_when_missing_from_the_first_design(self):
        from orchestration.engineering import _check_browser_behavior
        actions = [["click_expect_change", "#send", "#info", "Sent"]]
        for opening in ('Initially #info shows "Draft".', 'בתחילה הצג ב־#info "Draft".'):
            goal = opening + ' Click #send, expect "Sent" in #info.'
            proposal = Design(design="Message status", browser={"actions": actions}).model_dump()
            checked = EngineeringRun._check_design(proposal, goal)["browser"]["actions"]
            first = {"type": "expect_text_exact", "selector": "#info", "text": "Draft"}
            self.assertEqual(checked[0], first)
            for invalid in (checked[1:], [*checked[1:], first], [dict(first, text="Sent"), *checked[1:]]):
                with self.assertRaisesRegex(InvalidReport, "initial text"):
                    _check_browser_behavior(goal, {"actions": invalid}, [])

    def test_literal_input_sequence_cannot_be_preconditioned_by_an_extra_mutation(self):
        goal = ('Fill #sample with "4", click #apply, and expect "8" in #signal. '
                'Fill #sample with "7", click #apply, and expect "14" in #signal.')
        design = Design(design="Calibrate", browser=BROWSER).model_dump()
        expected = EngineeringRun._check_design(design, goal)["browser"]["actions"]
        self.assertEqual([a["text"] for a in expected if a["type"] == "fill"], ["4", "7"])
        for extra in ([["click", "#prepare"], *expected], [*expected, ["fill", "#sample", "4"]]):
            checked = EngineeringRun._check_design(dict(design, browser={"actions": extra}), goal)
            self.assertEqual(checked["browser"]["actions"], expected)

    def test_distinct_submissions_and_each_explicit_control_need_their_own_proof(self):
        goal = "Use #sample to calibrate #signal with #apply and #clear."
        first = [["fill", "#sample", "7"], ["click_expect_change", "#apply", "#signal", "14"]]
        second = [["fill", "#sample", "8"], ["click", "#apply"]]
        reset = ["click_expect_change", "#clear", "#signal", ""]

        def design(actions):
            return EngineeringRun._check_design(Design(design="Calibrate", browser={"actions": actions}).model_dump(), goal)

        with self.assertRaisesRegex(InvalidReport, "distinct value of #sample"):
            design([*first, *second, reset])
        with self.assertRaisesRegex(InvalidReport, "#clear"):
            design([*first, ["click", "#clear"]])
        checked = design([*first, *second, ["expect_text_exact", "#signal", "16"], reset])
        self.assertEqual(checked["browser"]["actions"][-2]["text"], "16")

    async def test_native_faq_checks_both_disclosures_and_independent_state(self):
        goal = ('Create a responsive web FAQ for a repair cafe. Use native details and summary controls, '
                'with both answers collapsed initially. The questions should be "Do I need to book?" and '
                '"What should I bring?". The answers should be "Walk-ins are welcome." and "Bring the item.". '
                'Opening either answer should leave the other unchanged.')
        brief = parse_native_faq(goal)
        self.assertIsNotNone(brief)
        actions = brief.browser_plan()["browser"]["actions"]
        self.assertIn(["expect_text_exact", "#faq-1[open] > p", "Walk-ins are welcome."], actions)
        self.assertIn(["expect_text_exact", "#faq-2[open] > p", "Bring the item."], actions)
        self.assertEqual(set(brief.source()), {"index.html", "app.css"})
        self.assertNotIn("<script", brief.source()["index.html"])
        self.assertNotIn(" open", brief.source()["index.html"])
        self.assertIsNone(parse_native_faq(goal.replace("leave the other unchanged", "close the other")))
        generate = AsyncMock(side_effect=AssertionError("The recognized FAQ should use the compiler"))
        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "a" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(generate=generate, uses_ollama=True), AgentRegistry.load())
        budget = RunBudget()
        plan = await runner.prepare(goal, [], "engineering", budget, lambda *_: None)
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="one", run_id="fixture", emit=lambda *_: None)
        self.assertEqual(result["source_method"], "native_faq_compiler")
        self.assertEqual(result["design"]["source_files"], ["index.html", "app.css"])
        generate.assert_not_awaited()

    def test_hebrew_literal_page_requires_hebrew_language_and_rtl(self):
        goal = ('בנה אתר רספונסיבי לסטודיו לקרמיקה. כותרת העמוד צריכה להיות בית החומר. '
                'הוסף מקטע שכותרתו סדנאות קרמיקה. הצג את הטקסט "פתוח בשבת 10:00–14:00". '
                'הצג את העמוד בעברית מימין לשמאל.')
        actions = literal_page_plan(goal)["browser"]["actions"]
        self.assertEqual(actions[0], ["expect_text_exact", 'html[lang|="he"][dir="rtl"] h1', "בית החומר"])
        self.assertIn(["expect_text_exact", 'main h2[data-relay-section="1"]', "סדנאות קרמיקה"], actions)
        self.assertIn(["expect_text", "main", "פתוח בשבת 10:00–14:00"], actions)
        repaired = repair_literal_page_content(goal, '<html lang="en" dir=ltr data-app="studio">'
                                              '<head></head><body><main>סדנאות קרמיקה</main></body></html>')
        self.assertIn('<html data-app="studio" lang="he" dir="rtl">', repaired)
        self.assertIn('<meta charset="utf-8">', repaired)
        self.assertIn('<h1>בית החומר</h1>', repaired)
        self.assertIn('<h2 data-relay-section="1">סדנאות קרמיקה</h2>', repaired)

    def test_literal_content_plan_preserves_requested_text_and_hours(self):
        goal = ('Create a responsive website for a bookshop. The page title should be Paper Current. '
                'Show the hours Friday 09:00–13:00. Add a section titled Weekend Reading. '
                'Display "Independent books since 2014".')
        plan = literal_page_plan(goal)
        self.assertEqual(plan["source_files"], ["index.html", "app.css"])
        self.assertEqual(plan["browser"]["actions"], [
            ["expect_text_exact", "h1", "Paper Current"],
            ["expect_text_exact", 'head:has(meta[name="viewport"][content*="width=device-width"]) title', "Paper Current"],
            ["expect_text_exact", 'main h2[data-relay-section="1"]', "Weekend Reading"],
            ["expect_text", "main", "Friday 09:00–13:00"], ["expect_text", "main", "Independent books since 2014"],
        ])
        repaired = repair_literal_page_content(goal, '<title>Paper Current</title><h1>Wrong</h1>'
                                              '<main><p class="section-title">Weekend Reading</p><p>Friday 09:00–13:00</p></main>')
        self.assertIn("<h1>Paper Current</h1>", repaired)
        self.assertIn("<p>Independent books since 2014</p>", repaired)
        self.assertIn('<h2 class="section-title" data-relay-section="1">Weekend Reading</h2>', repaired)
        wrapped = repair_literal_page_content(goal, '<main><section title="Weekend Reading">Weekend Reading</section></main>')
        self.assertIn('<section title="Weekend Reading"><h2 data-relay-section="1">Weekend Reading</h2></section>',
                      wrapped)
        multi_goal = goal + " Add a section headed New Releases."
        nested = repair_literal_page_content(multi_goal, '<main><main data-relay-section="1"><h2>Weekend Reading</h2>'
                                             '</main><main data-relay-section="2"><h2>New Releases</h2></main></main>')
        self.assertEqual(nested.count("<main"), 1)
        self.assertIn('<section><h2 data-relay-section="2">New Releases</h2></section>', nested)
        no_main = repair_literal_page_content(goal, '<html><head></head><body><p>Weekend Reading</p></body></html>')
        self.assertIn('<title>Paper Current</title>', no_main)
        self.assertIn('<main>', no_main)
        self.assertIn('<h1>Paper Current</h1>', no_main)
        self.assertIn('<h2 data-relay-section="1">Weekend Reading</h2>', no_main)
        self.assertIsNone(literal_page_plan(goal + " Add a button to save a book."))

    def test_seeded_search_plan_checks_order_filter_empty_and_reset(self):
        goal = ("Create an interactive web app with an art supply list containing Sketch Pad, Ink Bottle, and Canvas. "
                "Type a search term into the filter box and click Find to display only matching entries. "
                "A Reset button must restore all three entries.")
        brief = parse_seeded_search(goal)
        self.assertIsNotNone(brief)
        actions = brief.browser_plan()["browser"]["actions"]
        self.assertEqual([action[1:] for action in actions if action[0] == "click_expect_change"], [
            ["#filter", "#items", "Sketch Pad"], ["#clear", "#items", "Sketch Pad\nInk Bottle\nCanvas"],
            ["#filter", "#items", ""], ["#clear", "#items", "Sketch Pad\nInk Bottle\nCanvas"],
        ])
        self.assertIsNone(parse_seeded_search(goal.replace("three entries", "two entries")))
        self.assertIsNone(parse_seeded_search(goal + " Persist saved items."))

    def test_layout_only_repair_keeps_interaction_source(self):
        evidence = {"browser": {"error": "browser_assertion_failed",
                                "viewports": [{"failed_checks": ["responsive"]}, {"failed_checks": []}]}}
        files = {"index.html": "<main>Example</main>", "app.js": "const ready = true;",
                 "app.css": "main { width: 100%; padding: 20px; }"}
        repaired = _repair_generated_layout(json.dumps(evidence), files, "Build a phone-friendly page.")
        self.assertEqual(repaired["path"], "app.css")
        self.assertTrue(repaired["content"].startswith(files["app.css"]))
        self.assertIn("box-sizing: border-box", repaired["content"])
        self.assertIn("max-inline-size: 100%", repaired["content"])
        self.assertIsNone(_repair_generated_layout(json.dumps(evidence), files, "Preserve content-box."))
        self.assertIsNone(_repair_generated_layout(json.dumps(evidence), {**files, "extra.css": "h1 {}"}, "Build"))
        self.assertIsNone(_repair_generated_layout(json.dumps(evidence), {**files, "app.css": " " + "a" * 31990}, "Build"))
        self.assertIsNone(_repair_generated_layout(json.dumps(evidence), {**files, "app.css": repaired["content"]}, "Build"))
        evidence["browser"]["viewports"][0]["failed_checks"].append("expect_direction")
        evidence["failed_actions"] = [{"action": {"type": "expect_direction", "selector": "body", "direction": "rtl"},
                                       "failure_reason": "direction_mismatch"}]
        repaired = _repair_generated_layout(json.dumps(evidence), files, "Build a phone-friendly page in RTL.")
        self.assertIn('html[dir="rtl"] body, html[dir="rtl"] main { direction: rtl; }', repaired["content"])
        self.assertIn("box-sizing: border-box", repaired["content"])
        evidence["browser"]["viewports"][1]["failed_checks"] = ["click_expect_change"]
        self.assertIsNone(_repair_generated_layout(json.dumps(evidence), files, "Build a phone-friendly page."))

    def test_explicit_text_transform_plan_has_exact_outputs_for_each_input(self):
        for goal, label, outputs in [
            ("Display characters in reverse order.", "Reverse", ["!24 nooM", "?tac-eulB"]),
            ("Convert entered text to uppercase.", "Convert", ["MOON 42!", "BLUE-CAT?"]),
            ("Convert entered text to lowercase.", "Convert", ["moon 42!", "blue-cat?"]),
        ]:
            with self.subTest(goal=goal):
                plan = explicit_text_transform_plan(goal, {label})
                actions = plan["browser"]["actions"]
                self.assertEqual([step[-1] for step in actions if step[0] == "click_expect_change"], outputs)
                self.assertIn(["expect_text_exact", "#" + label.lower(), label], actions)
        self.assertIsNone(explicit_text_transform_plan("Reverse the text and copy it to the clipboard.", {"Reverse"}))

    def test_browser_plan_checks_both_submitted_values(self):
        from orchestration.engineering import _BrowserBehavior, _check_browser_behavior

        goal = "Enter a name and a company, click Generate, and display both values on the badge."
        name = {"type": "fill", "selector": "#name", "text": "Sam Rivera"}
        company = {"type": "fill", "selector": "#company", "text": "Juniper Works"}
        label = {"type": "expect_text_exact", "selector": "#generate", "text": "Generate"}
        submit = {"type": "click_expect_change", "selector": "#generate", "result_selector": "#badge",
                  "text": "Sam Rivera / Juniper Works"}
        with self.assertRaisesRegex(_BrowserBehavior, "two different input selectors"):
            _check_browser_behavior(goal, {"actions": [name, submit]}, [])
        with self.assertRaisesRegex(_BrowserBehavior, "two different input selectors"):
            _check_browser_behavior(goal, {"actions": [name, company, dict(submit, text=name["text"])]}, [])
        with self.assertRaisesRegex(_BrowserBehavior, "two different input selectors"):
            _check_browser_behavior(goal, {"actions": [
                dict(name, selector="#given", text="Sam"),
                dict(company, selector="#family", text="Rivera"),
                dict(submit, text="Sam Rivera"),
            ]}, [])
        _check_browser_behavior(goal, {"actions": [name, company, label, submit]}, [])

    def test_repeated_output_placeholder_is_grounded_in_both_submitted_values(self):
        cases = [
            {"button": "#show", "result": "#location", "after": "Location Preview",
             "fields": {"#city": city, "#country": country}}
            for city, country in (("Lima", "Peru"), ("Oslo", "Norway"))
        ]
        draft = {"design": "Show the location", "scenarios": cases}
        goal = "Enter a city and a country, click Show, and display both values."
        actions = _scenario_browser_proposal(draft, json.dumps({"requirements": goal}), operator_goal=goal)[
            "browser"]["actions"]
        self.assertEqual([action["text_parts"] for action in actions if isinstance(action, dict)],
                         [["Lima", "Peru"], ["Oslo", "Norway"]])
        literal = _scenario_browser_proposal(draft, goal + ' Use "Location Preview" as the exact output.')
        self.assertIn(["click_expect_change", "#show", "#location", "Location Preview"],
                      literal["browser"]["actions"])

    async def test_repeated_invalid_proposal_can_request_an_alternate_local_model(self):
        requests = []
        plan_reply = {"summary": "Fixture", "design": "Local HTML", "steps": ["Build"], "browser": BROWSER}

        async def generate(**kwargs):
            requests.append(kwargs.get("strengthen_after"))
            alternate = requests[-1] == "first"
            return SimpleNamespace(text=json.dumps(plan_reply if alternate else {}), provider="local",
                                   model="second" if alternate else "first", simulated=False, input_tokens=1,
                                   output_tokens=1, cost_usd=0, latency_ms=1)

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "a" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget()
        plan = await runner.prepare("Build a site", [], "engineering", budget, lambda *_: None)
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal="Build a site", context=[], prior={},
                                           budget=budget, project="one", run_id="fixture", emit=lambda *_: None)
        self.assertEqual(result["design"]["summary"], "Fixture")
        self.assertEqual(requests, [None, None, "first"])

    async def test_new_browser_build_with_named_click_uses_compact_design(self):
        goal = ("Build a responsive browser app where I enter a line of text, click Join, "
                "and see spaces replaced with dashes. Make it usable on a phone.")
        proposal = {"design": "Join words with dashes", "browser": {"actions": [
            ["fill", "#text", "two words"], ["expect_text_exact", "#join", "Join"],
            ["click_expect_change", "#join", "#result", "two-words"],
        ]}}
        generate = AsyncMock(return_value=SimpleNamespace(
            text=json.dumps(proposal), provider="local", model="fixture", simulated=False,
            input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1,
        ))
        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "a" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(generate=generate, uses_ollama=True), AgentRegistry.load())
        budget = RunBudget()
        plan = await runner.prepare(goal, [], "engineering", budget, lambda *_: None)
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="one", run_id="fixture", emit=lambda *_: None)
        self.assertIn("response_schema", generate.await_args.kwargs)
        self.assertEqual(result["design"]["source_files"], ["index.html", "app.js", "app.css"])

    async def test_context_recovery_leaves_final_alternate_for_rejected_browser_behavior(self):
        requests = []
        async def generate(**kwargs):
            requests.append(kwargs.get("strengthen_after"))
            if len(requests) == 1:
                raise ProviderUnavailable("Too much context", reason="local_context")
            alternate = requests[-1] == "first"
            scenario = {"design": "Saved guest names", "scenarios": [
                {"button": "#add", "result": "#guests", "fields": {"#name": "Mira"},
                 "after": "Mira" if alternate else "Saved"},
            ]}
            return SimpleNamespace(
                text=json.dumps(scenario),
                provider="local", model="second" if alternate else "first", simulated=False,
                input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1,
            )

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "a" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(generate=generate, uses_ollama=True), AgentRegistry.load())
        goal = "Build an interactive browser guest book. Keep saved names after refreshing the page."
        budget = RunBudget()
        emit = lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        result = await runner.execute_step(
            plan.nodes[0], plan=plan, goal=goal, context=[{"role": "compacted", "content": "old" * 700}],
            prior={}, budget=budget, project="one", run_id="fixture", emit=emit,
        )
        self.assertEqual(result["design"]["design"], "Saved guest names")
        actions = result["design"]["browser"]["actions"]
        self.assertEqual([step["type"] for step in actions],
                         ["fill", "click_expect_change", "navigate", "expect_text_exact"])
        self.assertEqual(actions[-1]["text"], "Mira")
        self.assertEqual(requests, [None, None, "first"])

    async def test_repair_can_fix_unchanged_file_from_verified_base(self):
        markup = '<script src="app.js"></script>'
        source = 'const total = 0;'
        workspace = {"files": [{"path": "app.js", "sha256": digest(source.encode()), "bytes": len(source)},
                               {"path": "index.html", "sha256": digest(markup.encode()), "bytes": len(markup)}],
                     "wheels": []}
        prior = [{"path": "index.html", "content": markup + '<output id="result"></output>',
                  "expected_sha256": digest(markup.encode())}]

        async def generate(**kwargs):
            request = json.loads(kwargs["prompt"])
            self.assertIn({"path": "app.js", "content": source}, request["candidate_files"])
            response = {"edits": [{"path": "app.js", "content": "const total = 2;"}]}
            return SimpleNamespace(text=json.dumps(response), provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        runner = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget()
        plan = await runner.prepare("Fix the calculated total", [], "engineering", budget, lambda *_: None)
        edits = await runner._implementation(
            plan.nodes[2], "Fix the calculated total", {"browser": BROWSER, "single_file": False},
            workspace, budget, lambda *_: None, previous=prior, failure="Wrong total",
            sources=[{"path": "app.js", "content": source}],
        )
        self.assertEqual(edits[0], prior[0])
        self.assertEqual(edits[1]["expected_sha256"], digest(source.encode()))

    async def test_provider_rejection_compacts_history_then_corrects_output(self):
        calls = []
        plan_reply = {"summary": "Fixture", "design": "Local HTML", "steps": ["Build", "Test"], "browser": BROWSER}

        async def generate(**kwargs):
            request = json.loads(kwargs["prompt"])
            calls.append((request, kwargs["system"]))
            if len(calls) == 1:
                raise ProviderUnavailable("Too much context", reason="local_context")
            if len(calls) == 2:
                raise ProviderUnavailable("Bad JSON", reason="invalid_output")
            return SimpleNamespace(text=json.dumps(plan_reply), provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "a" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(generate=generate), AgentRegistry.load())
        goal = "Build a site with a form"
        budget = RunBudget()
        emit = lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, budget=budget, prior={}, project="one",
                                  context=[{"role": "compacted", "content": "older" * 700},
                                           {"role": "user", "content": "Keep the referral form read-only."},
                                           {"role": "assistant", "content": "Earlier proposed design"}],
                                  run_id="fixture", emit=emit)
        self.assertEqual([request["requirements"] for request, _system in calls], [goal] * 3)
        self.assertIn("older_conversation_extracts", calls[0][0])
        self.assertNotIn("older_conversation_extracts", calls[1][0])
        self.assertEqual(calls[1][0]["earlier_conversation"],
                         [{"role": "user", "content": "Keep the referral form read-only."}])
        self.assertIn("complete proposal", calls[2][1])

    async def test_pinned_test_only_turn_skips_generation_and_delivery(self):
        scope = {"conversation": "a" * 32, "revision": "b" * 32}
        material = {"base": "c" * 64, "files": [{"path": "index.html"}], "wheels": [],
                    "verification": {"browser": BROWSER, "build_outputs": []}}
        proof = {"ok": True, "commands": [], "browser": {"passed": True}, "source_sha256": "d" * 64}
        proof["verification_sha256"] = verification_digest("one", {
            **scope, "base": material["base"], "browser": BROWSER, "edits": [], "worktree": None,
            "build_outputs": [], "test_only": True,
        }, [])
        broker = SimpleNamespace(call=AsyncMock(side_effect=[material, proof]))
        model = SimpleNamespace(generate=AsyncMock(side_effect=AssertionError("unexpected model call")))
        runner = EngineeringRun(broker, model, AgentRegistry.load())
        budget = RunBudget()
        emit = lambda *_: None
        plan = await runner.prepare("Run checks", [], "engineering", budget, emit, intent="test")
        saved_plan = runner.parse_plan(plan.as_data())
        self.assertEqual([step.id for step in saved_plan.nodes], ["design", "verification", "delivery"])
        self.assertEqual([criterion.id for criterion in saved_plan.criteria], ["sandbox"])
        results = {}
        for step in plan.nodes:
            results[step.id] = await runner.execute_step(
                step, plan=plan, goal="Run checks", context=[], budget=budget, project="one", prior=results,
                run_id="fixture", emit=emit, intent="test", **scope,
            )
        response = results["delivery"]
        self.assertNotIn("delivery", response)
        self.assertEqual(response["engineering"]["revision"], scope["revision"])
        self.assertEqual(response["verification"]["status"], "passed")
        self.assertEqual([call.args[1] for call in broker.call.await_args_list], ["engineering.inspect", "engineering.verify"])
        args = broker.call.await_args.args[2]
        self.assertEqual({key: args[key] for key in scope}, scope)
        self.assertEqual(args["browser"], BROWSER)
        self.assertEqual(args["edits"], [])
        self.assertTrue(args["test_only"])
        model.generate.assert_not_called()

    async def test_failed_runtime_and_contradictory_proof_do_not_start_repair_or_delivery(self):
        adapter = EngineeringRun(SimpleNamespace(call=AsyncMock()),
                                 SimpleNamespace(generate=AsyncMock()), AgentRegistry.load())
        budget = RunBudget()
        emit = lambda *_: None
        plan = await adapter.prepare("Build", [], "engineering", budget, emit)
        prior = {"design": {"design": {"browser": BROWSER}, "workspace": {"base": "c" * 64}},
                 "implementation": {"edits": [HTML]}}
        browser = {"passed": False, "error": "chromium_unavailable"}
        request = adapter._verification_request("c" * 64, [HTML], {"browser": BROWSER}, None, False)
        adapter.broker.call.side_effect = [{"ok": False, "commands": [], "browser": browser},
                                           {"ok": False, "commands": [], "error": "retained_browser_replay_failed",
                                            "browser_replays": [{"passed": False, "error": "browser_runtime_error"}]},
                                           {"ok": True, "commands": [], "browser": browser,
                                            "verification_sha256": verification_digest("one", request, []),
                                            "archive_sha256": "f" * 64,
                                            "source_sha256": "d" * 64, "ticket": "fixture"}]
        for code in ("sandbox_unavailable", "sandbox_unavailable", "invalid_evidence"):
            with self.assertRaises(ExecutionError) as failed:
                await adapter.execute_step(plan.nodes[2], plan=plan, goal="Build", context=[], prior=prior,
                                           budget=budget, project="one", run_id="fixture", emit=emit)
            self.assertEqual(failed.exception.code, code)
        adapter.gateway.generate.assert_not_called()
        self.assertEqual(adapter.broker.call.await_count, 3)

    async def test_staged_repair_switches_with_a_broker_without_draft_exploration(self):
        source = {"path": "answer.py", "content": "print(5)", "expected_sha256": None}
        fixed = dict(source, content="print(25)")
        contract = {"cli": {"entry": "answer.py", "runtime": "python", "stdout_contains": ["25"]},
                    "single_file": False}
        workspace = {"base": "c" * 64, "files": [], "wheels": []}
        request = EngineeringRun._verification_request(workspace["base"], [fixed], contract, None, False)
        broker = SimpleNamespace(call=AsyncMock(side_effect=[
            {"ok": False, "commands": [], "cli": {"passed": False, "stdout": False}},
            {"ok": True, "commands": [], "cli": {"passed": True, "stdout": True},
             "verification_sha256": verification_digest("one", request, []),
             "archive_sha256": "f" * 64, "source_sha256": "d" * 64, "ticket": "fixture"},
        ]))
        prompts = []

        async def generate(**kwargs):
            prompts.append(json.loads(kwargs["prompt"]))
            proposal = source if len(prompts) == 1 else fixed
            return SimpleNamespace(text=json.dumps({"edits": [{"path": proposal["path"],
                                                              "content": proposal["content"]}]}),
                                   provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        runner = EngineeringRun(broker, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget()
        goal = "Build a command line program to print five squared"
        emit = lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        result = await runner.execute_step(plan.nodes[2], plan=plan, goal=goal, context=[],
                                           prior={"design": {"design": contract, "workspace": workspace},
                                                  "implementation": {"edits": [source]}},
                                           budget=budget, project="one", run_id="fixture", emit=emit)
        self.assertEqual(result["edits"], [fixed])
        self.assertEqual([call.args[1] for call in broker.call.await_args_list], ["engineering.verify"] * 2)
        self.assertEqual(len(prompts), 2)
        failure = json.loads(prompts[1]["failure_evidence"])
        self.assertEqual(failure["candidate_recovery"]["strategy"], "inspect_and_repair")
        self.assertFalse(failure["cli"]["stdout"])

    async def test_native_envelope_progresses_at_same_budget_and_refuses_large_required_input(self):
        shift_goal, sources = CASES["shifts"]

        async def exercise(limit, goal):
            requests = []
            async def inspect(*_args):
                return {"base": "a" * 64, "files": [], "wheels": []}

            def ollama(request):
                if request.url.path == "/api/tags":
                    models = [{"name": LIGHT, "size": 4_700_000_000, "capabilities": ["completion"]}]
                    return httpx.Response(200, json={"models": models})
                if request.url.path == "/api/ps":
                    return httpx.Response(200, json={"models": []})
                self.assertEqual(request.url.path, "/api/chat")
                body = json.loads(request.content)
                self.assertEqual(body["options"]["num_ctx"], limit)
                system, user = (msg["content"] for msg in body["messages"])
                self.assertLessEqual(64 + len(system.encode()) + len(user.encode())
                                     + body["options"]["num_predict"], limit)
                data = json.loads(user)
                self.assertEqual(data["requirements"], goal)
                target = data.get("target_file")
                requests.append(target or "design")
                reply = sources[target] if target else json.dumps(
                    website_plan("shifts", data["browser_test_date"]), ensure_ascii=False)
                return httpx.Response(200, json=native(LIGHT, reply))

            transport = httpx.MockTransport(ollama)
            resources = ResourceManager(context_limit=limit, probe=mac,
                                        inventory=OllamaInventory("http://127.0.0.1:11434/v1", transport))
            with TemporaryDirectory() as state:
                gateway = Gateway.from_env({"MODEL_CONTEXT_TOKENS": str(limit), "MODEL_LOCAL_NAME": LIGHT},
                                           resources=resources, transport=transport, selection_path=Path(state))
                runner = EngineeringRun(SimpleNamespace(call=inspect), gateway, AgentRegistry.load())
                budget = RunBudget(24_000)
                def ignore(*_args):
                    pass
                plan = await runner.prepare(goal, [], "engineering", budget, ignore)
                prior = {}
                for step in plan.nodes[:2]:
                    try:
                        prior[step.id] = await runner.execute_step(
                            step, plan=plan, goal=goal, context=[], prior=prior, budget=budget, project="test",
                            run_id="0" * 32, emit=ignore,
                        )
                    except ProviderUnavailable as error:
                        return requests, (error.reason, str(error))
            edits = prior["implementation"]["edits"]
            self.assertEqual({item["path"]: item["content"].strip() for item in edits},
                             {name: text.strip() for name, text in sources.items()})
            return requests, None

        for limit, goal in (
                (4096, "Build a Hebrew shift website. Include all planned files and exact checked interactions."),
                (4096, "בנה אתר לניהול משמרות עם שלושת קובצי התכנון והממשק שנבדק."),
                (8192, shift_goal), (16384, shift_goal)):
            with self.subTest(limit=limit, goal=goal[:22]):
                calls, failure = await exercise(limit, goal)
                self.assertIsNone(failure)
                self.assertEqual(calls, ["design", "index.html", "app.js", "styles.css"])
        calls, failure = await exercise(4096, "Build a website with a required literal: " + "א" * 4000)
        self.assertEqual(calls, [])
        self.assertEqual(failure[0], "local_context")
        self.assertIn("design:", failure[1])
        self.assertIn("minimum output", failure[1])

    async def test_design_retry_identifies_invalid_fields_without_echoing_proposal(self):
        valid = {"summary": "Planner", "design": "Static application", "steps": ["Build", "Verify"],
                 "browser": BROWSER, "source_files": ["index.html"]}
        invalid = {**valid, "steps": [{"title": "Untrusted model text"}], "private-extra-marker": True}
        calls, events = [], []

        async def generate(**kwargs):
            self.assertEqual(json.loads(kwargs["prompt"])["browser_test_date"], "2026-12-07")
            calls.append(kwargs["system"])
            proposal = invalid if len(calls) == 1 else valid
            return SimpleNamespace(text=json.dumps(proposal), provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        async def inspect(*_args):
            return {"base": "f" * 64, "files": [], "wheels": []}

        adapter = EngineeringRun(SimpleNamespace(call=inspect), SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Build a shift planner", [], "workflow", RunBudget(), lambda *_: None)
        with patch("orchestration.engineering.date") as calendar:
            calendar.today.return_value = date(2026, 12, 7)
            result = await adapter.execute_step(
                plan.nodes[0], plan=plan, goal="Build a shift planner", context=[], budget=RunBudget(),
                project="fixture", prior={}, run_id="fixture", emit=lambda kind, detail: events.append((kind, detail)),
            )
        self.assertEqual(result["design"]["steps"], ["Build", "Verify"])
        self.assertIn("steps[0]: expected a string", calls[1])
        self.assertIn("proposal: remove fields outside the requested schema", calls[1])
        self.assertNotIn("private-extra-marker", calls[1])
        self.assertNotIn("Untrusted model text", calls[1])
        feedback = [detail["reason"] for kind, detail in events if kind == "run.stage"]
        self.assertEqual(len(feedback), 1)
        self.assertIn("steps[0]: expected a string", feedback[0])

    async def test_design_corrects_browser_action_and_accepts_an_exact_assertion(self):
        exact = {"type": "expect_text_exact", "selector": "#total", "text": "8"}
        plan = {"summary": "Planner", "design": "Static application", "steps": ["Build"],
                "browser": dict(BROWSER, actions=[exact])}
        invalid_action = {"type": "expect_text_exact", "selector": "#total", "private-marker": True}
        invalid = dict(plan, browser=dict(BROWSER, actions=[invalid_action],
                                         server="private-server-value", unrelated="private-schema-key"))
        calls = []

        async def generate(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(text=json.dumps(invalid if len(calls) == 1 else plan), provider="local",
                                   model="fixture", simulated=False, input_tokens=1, output_tokens=1,
                                   cost_usd=0, latency_ms=1)

        workspace = {"base": "f" * 64, "files": [], "wheels": []}
        broker = SimpleNamespace(call=AsyncMock(return_value=workspace))
        adapter = EngineeringRun(broker, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget()
        emit = lambda *_: None
        run_plan = await adapter.prepare("Build a website", [], "engineering", budget, emit)
        result = await adapter.execute_step(run_plan.nodes[0], plan=run_plan, goal="Build a website",
                                            context=[], prior={}, budget=budget, project="fixture",
                                            run_id="fixture", emit=emit)
        self.assertEqual(result["design"]["browser"]["actions"], [exact])
        self.assertIn(f"Use at most {MAX_BROWSER_ACTIONS} browser actions", calls[0]["system"])
        self.assertIn('server: use exactly "static", "python" or "node"', calls[1]["system"])
        self.assertIn("browser: use only server, entry, path, actions, viewports, require_responsive and api_checks",
                      calls[1]["system"])
        self.assertIn("actions[0].text: required field missing", calls[1]["system"])
        self.assertNotIn("private-marker", calls[1]["system"])
        self.assertNotIn("private-server-value", calls[1]["system"])
        self.assertNotIn("private-schema-key", calls[1]["system"])

    async def test_design_accepts_standard_device_names_without_another_model_call(self):
        proposal = {
            "design": "One local service", "source_files": ["server.py"], "single_file": True,
            "browser": {"server": "python", "entry": "server.py", "viewports": ["phone", "desktop"],
                        "actions": [{"type": "expect_text_exact", "selector": "#title", "text": "Records"}]},
        }
        reply = SimpleNamespace(text=json.dumps(proposal), provider="local", model="fixture",
                                simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)
        gateway = SimpleNamespace(generate=AsyncMock(return_value=reply))
        workspace = {"base": "f" * 64, "files": [], "wheels": []}
        adapter = EngineeringRun(SimpleNamespace(call=AsyncMock(return_value=workspace)), gateway, AgentRegistry.load())
        goal = "Build a private records app. Verify it at phone and desktop widths."
        budget = RunBudget()
        emit = lambda *_: None
        plan = await adapter.prepare(goal, [], "engineering", budget, emit)
        result = await adapter.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                            budget=budget, project="fixture", run_id="fixture", emit=emit)
        gateway.generate.assert_awaited_once()
        browser = result["design"]["browser"]
        self.assertTrue(browser["require_responsive"])
        self.assertEqual(browser["viewports"], [390, 1280])
        self.assertEqual(browser["actions"], proposal["browser"]["actions"])

    def test_design_normalizes_exact_pixel_widths_without_changing_coverage(self):
        def checked(widths):
            design = {"browser": dict(BROWSER, viewports=widths), "single_file": False, "build_outputs": []}
            return EngineeringRun._check_design(design, "Check at 360 and 1440 pixels")["browser"]

        self.assertEqual(checked(["360px", "1440 px"])["viewports"], [360, 1440])
        for widths in (["desktop", "1080px"], ["mobile", "phone", 1280], ["20%", 1280], [True, 1280]):
            with self.subTest(widths=widths), self.assertRaises(InvalidReport):
                checked(widths)

    def test_state_probe_design_error_explains_how_to_correct_the_proposal(self):
        design = {"browser": dict(BROWSER, server="python", entry="server.py"),
                  "single_file": False, "build_outputs": []}
        with self.assertRaisesRegex(InvalidReport, r"api_checks: include a successful API GET, POST, and final GET"):
            EngineeringRun._check_delivery_design(
                design, "Use the database across restarts", require_state=True, manifest=(), entry=None,
            )

    async def test_explicit_static_manifest_controls_design_and_source_proposals(self):
        goal = "Serve a preview from public/index.html, public/palette.css and scripts/main.js."
        files = {
            "public/index.html": "<h1>Verified</h1>",
            "public/palette.css": "body { color: black; }",
            "scripts/main.js": "const ready = true;",
        }
        calls = []
        proposals = [
            {"summary": "Preview", "design": "Static application", "steps": ["Build"],
             "browser": dict(BROWSER, entry="dist"), "source_files": ["index.html", "style.css"]},
            {"edits": [{"path": path, "content": content} for path, content in {
                **files, "packages.json": "{}",
            }.items()]},
            {"edits": [{"path": path, "content": content} for path, content in files.items()]},
        ]

        async def generate(**kwargs):
            calls.append((kwargs["system"], json.loads(kwargs["prompt"])))
            return SimpleNamespace(text=json.dumps(proposals.pop(0)), provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        workspace = {"base": "a" * 64, "files": [], "wheels": []}
        adapter = EngineeringRun(SimpleNamespace(call=AsyncMock(return_value=workspace)),
                                 SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget()
        emit = lambda *_: None
        plan = await adapter.prepare(goal, [], "engineering", budget, emit)
        designed = await adapter.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                              budget=budget, project="fixture", run_id="fixture", emit=emit)
        self.assertEqual(designed["design"]["source_files"], list(files))
        self.assertEqual(designed["design"]["browser"]["entry"], "public")
        built = await adapter.execute_step(plan.nodes[1], plan=plan, goal=goal, context=[],
                                           prior={"design": designed}, budget=budget, project="fixture",
                                           run_id="fixture", emit=emit)
        self.assertEqual({row["path"]: row["content"] for row in built["edits"]}, files)
        self.assertEqual([data["allowed_source_files"] for _, data in calls], [list(files)] * 3)
        self.assertIn("Write only the explicitly listed source files", calls[-1][0])

    def test_explicit_manifest_is_bilingual_and_ignores_open_ended_mentions(self):
        from orchestration.source_actions import standalone_manifest

        for request in (
            "ספק לי עמוד סטטי בקובץ יחיד בשם index.html.",
            "צור אתר בקובץ `index.html` אחד ללא תלויות.",
            "Build a web page in a single file named ui/index.html.",
            "Deliver a static site as one file: index.html without dependencies.",
        ):
            path = "ui/index.html" if "ui/" in request else "index.html"
            self.assertEqual(standalone_manifest(request), ((path,), path.rpartition("/")[0] or "."))
        for request in (
            "Explain how to deliver a site as one file: index.html.",
            "Provide a site in one file named index.html or another layout.",
            "Build a site in a single file named index.html. Include separate theme.css.",
            "צור תיאור של אתר בקובץ index.html יחיד.",
            "ספק דף בקובץ index.html יחיד וגם סקריפט נפרד.",
            "הדוגמה שלי. \"צור אתר בקובץ index.html יחיד.\"",
        ):
            self.assertEqual(standalone_manifest(request), ((), None))
        paths = ("index.html", "theme.css", "app/main.mjs")
        self.assertEqual(standalone_manifest("השתמש בדיוק ב־`index.html`, theme.css ו־app/main.mjs."), (paths, "."))
        self.assertEqual(standalone_manifest("Deliver a bundle containing exactly index.html, theme.css and app/main.mjs."),
                         (paths, "."))
        self.assertEqual(standalone_manifest("Provide an archive containing index.html and other files."), ((), None))
        self.assertEqual(standalone_manifest("Provide an archive with only index.html + lib.js."), ((), None))
        self.assertEqual(standalone_manifest("Provide a preview with index.html and other files."), ((), None))
        self.assertEqual(standalone_manifest("Serve a preview using index.html, theme.css and app/main.mjs."),
                         (paths, "."))
        self.assertEqual(standalone_manifest(
            "Create a checklist. Provide a description of an archive containing exactly index.html and app.js."),
            ((), None))
        self.assertEqual(standalone_manifest("Build a site and include index.html, theme.css and app/main.mjs."),
                         ((), None))

    def test_closed_archive_counts_and_nonempty_file_qualifiers_are_binding(self):
        from orchestration.source_actions import standalone_manifest

        for request in (
            "Provide a ZIP containing only index.html, paint.css and draw.js, all non-empty.",
            "Provide only the following source files:\nindex.html, paint.css and draw.js.",
            "Create exactly 3 files: index.html, paint.css and draw.js.",
            "Write exactly three source files:\n  index.html, paint.css, and draw.js.",
            "בנה אתר נגיש ובדיוק ב־3 קבצים: index.html, paint.css ו־draw.js.",
            "צור בדיוק שלושה קובצי מקור:\n  index.html, paint.css ו־draw.js.",
            "ספק דף סטטי רק בשלושה קבצים: index.html, paint.css ו־draw.js.",
            "Deliver an archive with exactly three files: index.html, paint.css and draw.js.",
            "ספק ארכיון עם 3 קבצים בלבד, index.html, paint.css ו־draw.js.",
            "מסור תצוגה מקומית ו־ZIP עם שלושה קבצים בלבד בשם index.html, paint.css ו־draw.js, עם תוכן בכל אחד.",
            "ספק תצוגה וקובץ ZIP עם שלושה קבצים בלבד: index.html, paint.css, draw.js.",
        ):
            with self.subTest(request=request):
                self.assertEqual(standalone_manifest(request), (("index.html", "paint.css", "draw.js"), "."))
        for unbound in (
            "Provide a ZIP with only index.html, paint.css, all nonempty, and anything else.",
            "Create a guide explaining how to deliver exactly two files: index.html and draw.js.",
            "Create exactly two files: index.html and paint.css, plus any required scripts.",
            "Explain this example.\n> Write exactly two source files: index.html and draw.js.",
            'Translate “Provide only the following files: index.html and draw.js.”',
            "צור מדריך לבניית אתר בדיוק בשני קבצים: index.html ו־draw.js.",
            "מסור תיאור של דף בדיוק בשני קבצים: index.html ו־draw.js.",
            "בנה דף בדיוק בשני קבצים: index.html ו־draw.js או קבצים אחרים.",
            "Provide only index.html and any other file.",
            "Provide a ZIP with only index.html, paint.css, plus other files.",
            "Deliver a description of a ZIP with exactly two files: index.html and paint.css.",
            "מסור תיאור של ZIP עם שני קבצים בלבד בשם index.html ו־paint.css.",
            "ספק ארכיון עם שני קבצים בלבד: index.html ו־paint.css, ועוד.",
            "ספק ארכיון עם שני קבצים בשם index.html ו־paint.css.",
        ):
            self.assertEqual(standalone_manifest(unbound), ((), None))
        for inconsistent in (
            "Deliver a ZIP containing exactly four files: index.html and paint.css.",
            "Deliver exactly four source files:\nindex.html and paint.css.",
            "ספק עמוד בדיוק בשלושה קבצים: index.html ו־draw.js.",
            "ספק ארכיון עם שלושה קבצים בלבד: index.html ו־paint.css.",
        ):
            with self.assertRaises(InvalidReport):
                standalone_manifest(inconsistent)

    async def test_new_page_preserves_requested_text_and_exact_change_with_literal_button_locators(self):
        await self._verify_literal_button_locators(with_manifest=True)

    async def test_adaptive_build_without_file_names_keeps_literal_button_checks(self):
        await self._verify_literal_button_locators(with_manifest=False)

    async def test_an_offered_id_must_still_prove_the_actual_caption_and_transition(self):
        from orchestration.engineering import _ground_button_checks

        goal = 'Build a website with a button "ימינה" and a button "שמאלה".'
        workspace = {"base": "a" * 64, "files": [], "wheels": []}
        broker = SimpleNamespace(call=AsyncMock(return_value=workspace))
        offered = {}

        async def generate(**kwargs):
            ids = json.loads(kwargs["prompt"])["button_captions"]
            offered.update(ids)
            lookup = {caption: selector for selector, caption in ids.items()}
            samples = [["expect_text_exact", "#offset", "0"],
                       ["click_expect_change", lookup["שמאלה"], "#offset", "-1"],
                       ["click_expect_change", lookup["ימינה"], "#offset", "0"]]
            value = {"design": "Move", "browser": {"actions": samples}}
            return SimpleNamespace(text=json.dumps(value), model="fixture", provider="local", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        runner = EngineeringRun(broker, SimpleNamespace(generate=generate, uses_ollama=True), AgentRegistry.load())
        budget = RunBudget(24000)
        plan = await runner.prepare(goal, [], "engineering", budget, lambda *_: None)
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=budget,
                                           project="one", run_id="fixture", emit=lambda *_: None,
                                           conversation="e" * 32, intent="build")
        actions = result["design"]["browser"]["actions"]
        self.assertEqual([a["text"] for a in actions], ["0", "שמאלה", "-1", "ימינה", "0"])
        for index in (1, 3):
            self.assertEqual(actions[index]["type"], "expect_text_exact")
            self.assertEqual(actions[index]["selector"], actions[index + 1]["selector"])
        raw = {"browser": {"actions": [["click_expect_change", next(iter(offered)), "#offset", "1"]]}}
        self.assertEqual(_ground_button_checks(raw, goal, offered=offered), raw)
        self.assertEqual(_ground_button_checks(raw, goal, new_page=True, offered={"#other": "ימינה"}), raw)

    async def _verify_literal_button_locators(self, *, with_manifest):
        paths = ["index.html", "site.css", "event.js"]
        goal = ('Build a website with buttons. A button labeled "עצירה" pauses and a button labeled '
                '"הפעלה" resumes playback. Provide a ZIP with only index.html, site.css and event.js.')
        if not with_manifest:
            goal = goal.split("Provide a ZIP")[0] + "Give me the download and preview."
        workspace = {"base": "a" * 64, "files": [], "wheels": []}
        broker = SimpleNamespace(call=AsyncMock(return_value=workspace))
        proposal = {"design": "Check the player", "source_files": paths, "browser": {"actions": [
            ["expect_text_exact", "#status", "Playing"],
            ["click_expect_change", "button:has-text('עצירה')", "#status", "Paused"],
            ["click_expect_change", 'button:has-text("הפעלה")', "#status", "Playing"],
        ]}}
        if not with_manifest:
            del proposal["source_files"]
        generate = AsyncMock(return_value=SimpleNamespace(text=json.dumps(proposal), provider="local",
                             model="fixture", simulated=False, input_tokens=1, output_tokens=1,
                             cost_usd=0, latency_ms=1))
        runner = EngineeringRun(broker, SimpleNamespace(generate=generate, uses_ollama=not with_manifest), AgentRegistry.load())
        budget = RunBudget(24000)
        plan = await runner.prepare(goal, [], "engineering", budget, lambda *_: None)
        checked = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=budget,
                                            project="one", run_id="fixture", emit=lambda *_: None,
                                            conversation="a" * 32, intent="build")
        generate.assert_awaited_once()
        actions = checked["design"]["browser"]["actions"]
        self.assertEqual([a["text"] for a in actions], ["Playing", "עצירה", "Paused", "הפעלה", "Playing"])
        for pos, name in ((1, "עצירה"), (3, "הפעלה")):
            selector = f'button[aria-label="{name}"]'
            self.assertEqual(actions[pos], {"type": "expect_text_exact", "selector": selector, "text": name})
            self.assertEqual(actions[pos + 1]["selector"], selector)
            self.assertEqual(actions[pos + 1]["result_selector"], "#status")
            self.assertEqual(actions[pos + 1]["type"], "click_expect_change")

    async def test_named_button_with_explicit_source_files_keeps_caption_and_transition(self):
        paths = ["index.html", "site.css", "event.js"]
        goal = ("Build a website with a Publish button #publish that updates #status. "
                "Provide a ZIP with only index.html, site.css and event.js.")
        workspace = {"base": "a" * 64, "files": [], "wheels": []}
        broker = SimpleNamespace(call=AsyncMock(return_value=workspace))
        captures = []

        async def generate(**kwargs):
            captures.append(json.loads(kwargs["prompt"]))
            proposal = {"design": "Check the published state", "source_files": paths, "browser": {"actions": [
                ["click", selector], ["expect_text_exact", "#status", "Published"],
            ]}}
            return SimpleNamespace(text=json.dumps(proposal), provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        runner = EngineeringRun(broker, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget(24000)
        plan = await runner.prepare(goal, [], "engineering", budget, lambda *_: None)

        async def design():
            return await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=budget,
                                             project="one", run_id="fixture", emit=lambda *_: None,
                                             conversation="a" * 32, intent="build")

        selector = "#publish"
        first = await design()
        self.assertEqual(len(captures), 1)
        self.assertEqual(captures[0]["required_control_labels"], ["Publish"])
        self.assertEqual(first["design"]["browser"]["actions"], [
            {"type": "expect_text_exact", "selector": "#publish", "text": "Publish"},
            {"type": "click_expect_change", "selector": "#publish", "result_selector": "#status", "text": "Published"},
        ])

        selector = "#other"
        with self.assertRaises(InvalidReport):
            await design()

    def test_literal_flow_and_named_control_must_both_be_verified(self):
        from orchestration.engineering import Design, _has_operator_sequence, _operator_browser_actions

        def check(label, flow):
            goal = "Build a page with a " + label + " button #archive. " + flow
            proposed = Design.model_validate({"design": "Archive an item", "browser": {"actions": [
                ["fill", "#title", "River"], ["expect_value_exact", "#title", "River"],
                ["click", "#archive"], ["expect_text", "#result", "River"],
            ]}}).model_dump()
            actions = EngineeringRun._check_design(proposed, goal)["browser"]["actions"]
            self.assertTrue(_has_operator_sequence(actions, _operator_browser_actions(goal)))
            return actions

        flow = 'Fill #title with "River", click #archive, and expect "River" in #result.'
        self.assertEqual(check("Archive", flow), [
            {"type": "fill", "selector": "#title", "text": "River"},
            {"type": "expect_text_exact", "selector": "#archive", "text": "Archive"},
            {"type": "click_expect_change", "selector": "#archive", "result_selector": "#result", "text": "River"},
        ])
        for label, request in (("Publish", flow), ("Archive", flow.replace("#result", "#archive")),
                               ("Archive", flow.replace("#archive", "#upload"))):
            with self.subTest(label=label, flow=request), self.assertRaises(InvalidReport):
                check(label, request)

    async def test_named_control_in_a_new_static_plan_keeps_the_authored_selector_and_change(self):
        workspace = {"base": "e" * 64, "files": [], "wheels": []}
        broker = SimpleNamespace(call=AsyncMock(return_value=workspace))
        goal = ("Build an offline web app with a Restore button #restore and a result #state. "
                "Use local HTML and JS. Provide index.html and local resources.")
        calls = []

        async def generate(**kwargs):
            calls.append(json.loads(kwargs["prompt"]))
            proposal = {"design": "Restore defaults", "source_files": ["index.html"],
                        "browser": {"server": "static", "entry": ".", "actions": [
                            ["click", "#restore"], ["expect_text_exact", "#state", "Restored"],
                        ]}}
            return SimpleNamespace(text=json.dumps(proposal), provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        runner = EngineeringRun(broker, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget(24000)
        plan = await runner.prepare(goal, [], "engineering", budget, lambda *_: None)
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=budget,
                                           project="one", run_id="fixture", emit=lambda *_: None,
                                           conversation="e" * 32, intent="build")
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["design"]["browser"]["actions"], [
            {"type": "expect_text_exact", "selector": "#restore", "text": "Restore"},
            {"type": "click_expect_change", "selector": "#restore", "result_selector": "#state", "text": "Restored"},
        ])

    async def test_incomplete_manifest_is_corrected_before_any_build(self):
        calls = []
        paths = ("index.html", "styles.css", "app.js", "build.js", "package.json")
        edits = [{"path": path, "content": path} for path in paths]

        async def generate(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(text=json.dumps({"edits": edits if len(calls) > 1 else edits[:1]}),
                                   provider="local", model="fixture", simulated=False, input_tokens=1,
                                   output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Build a site", [], "engineering", RunBudget(), lambda *_: None)
        design = {"browser": dict(BROWSER, entry="dist"), "single_file": False,
                  "source_files": list(paths[:-1]), "build_outputs": ["dist/index.html"]}
        result = await adapter._implementation(plan.nodes[1], "Build a site", design,
                                               {"files": [], "wheels": []}, RunBudget(), lambda *_: None)
        self.assertEqual([edit["path"] for edit in result], list(paths))
        self.assertEqual(json.loads(calls[0]["prompt"])["required_source_files"], sorted(paths))
        self.assertIn("app.js, build.js, package.json, styles.css", calls[1]["system"])

    async def test_truncated_batch_switches_to_files_and_retries_even_plausible_partial_source(self):
        requests = []

        async def generate(**kwargs):
            request = json.loads(kwargs["prompt"])
            target = request.get("target_file")
            requests.append((target, kwargs["max_output_tokens"]))
            if target is None:
                text, truncated = '{"edits":[{"path":"app.js","content":"partial', True
            elif target == "index.html" and len(requests) == 2:
                text, truncated = "const incomplete = true;", True
            else:
                text, truncated = {"app.js": "const complete = true;", "index.html": "<h1>Verified</h1>"}[target], False
            return SimpleNamespace(text=text, truncated=truncated, provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Build a website", [], "engineering", RunBudget(), lambda *_: None)
        design = {"browser": BROWSER, "single_file": False, "source_files": ["app.js", "index.html"]}
        edits = await adapter._implementation(plan.nodes[1], "Build a website", design,
                                              {"files": [], "wheels": []}, RunBudget(), lambda *_: None)
        self.assertEqual([target for target, _ in requests], [None, "index.html", "index.html", "app.js"])
        self.assertGreater(requests[2][1], requests[1][1])
        self.assertEqual([row["content"].strip() for row in edits],
                         ["<h1>Verified</h1>", "const complete = true;"])

    async def test_small_new_project_can_generate_declared_files_separately(self):
        requests = []

        async def generate(**kwargs):
            request = json.loads(kwargs["prompt"])
            requests.append(request)
            target = request.get("target_file")
            source = {"index.html": "<h1>Verified</h1>", "styles.css": "body { color: black; }"}
            text = source[target] if target else '{"edits":[]}'
            return SimpleNamespace(text=text, provider="local", model="fixture", simulated=False, input_tokens=1,
                                   output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Build a site", [], "engineering", RunBudget(), lambda *_: None)
        design = {"browser": BROWSER, "single_file": False, "source_files": ["index.html", "styles.css"]}
        result = await adapter._implementation(plan.nodes[1], "Build a site", design,
                                               {"files": [], "wheels": []}, RunBudget(), lambda *_: None)
        self.assertEqual([edit["path"] for edit in result], ["index.html", "styles.css"])
        self.assertEqual([request.get("target_file") for request in requests],
                         [None, None, None, "index.html", "styles.css"])
        self.assertEqual(requests[-1]["siblings"], [{"path": "index.html"}])

    async def test_long_workflow_starts_with_individual_files_and_keeps_the_frozen_design(self):
        requests = []
        sources = {"index.html": '<h1 id="result">Verified</h1>', "app.js": "const saved = [];", "styles.css": "h1 {}"}
        actions = [{"type": "fill", "selector": f"#field-{i}", "text": str(i)} for i in range(7)]
        actions.extend([{"type": "click", "selector": "#save"}, *BROWSER["actions"]])
        design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "source_files": list(sources)}
        budget = RunBudget(max_tokens=36000)

        async def generate(**kwargs):
            request = json.loads(kwargs["prompt"])
            requests.append(request)
            self.assertIs(kwargs["budget"], budget)
            self.assertFalse(kwargs["json_object"])
            browser_context = request["design"]["browser"]
            if request["target_file"] == "styles.css":
                self.assertNotIn("actions", browser_context)
                self.assertNotIn("viewports", browser_context)
                self.assertIn("border-box", kwargs["system"])
            else:
                self.assertEqual(browser_context["actions"], [
                    *[["fill", f"#field-{i}", str(i)] for i in range(7)],
                    ["click", "#save"], ["expect_text", "h1", "Verified"],
                ])
            self.assertEqual(request["required_source_files"], sorted(sources))
            return SimpleNamespace(text=sources[request["target_file"]], provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        emit = lambda *_: None
        plan = await adapter.prepare("Build a website", [], "engineering", budget, emit)
        edits = await adapter._implementation(plan.nodes[1], "Build a website", design,
                                              {"files": [], "wheels": []}, budget, emit)
        self.assertEqual([request["target_file"] for request in requests], list(sources))
        self.assertEqual(requests[1]["siblings"],
                         [{"path": "index.html", "bindings": [{"tag": "h1", "id": "result"}]}])
        self.assertEqual(requests[2]["siblings"][1], {"path": "app.js", "references": ["saved"]})
        self.assertEqual(design["browser"]["actions"], actions)
        self.assertEqual({edit["path"]: edit["content"].strip() for edit in edits}, sources)

    async def test_tight_context_groups_repeated_source_bindings_without_changing_checks(self):
        requests = {}
        brief = "Use independent checkboxes and show the remaining count."
        actions = [{"type": "expect_text_exact", "selector": "#remaining", "text": "3"}]
        actions.extend({"type": "click_expect_change", "selector": control,
                        "result_selector": "#remaining", "text": result}
                       for control, result in (("#first", "2"), ("#second", "1"), ("#first", "2")))
        sources = {"index.html": "<main></main>", "app.js": "const model = [];", "app.css": "main {}"}
        design = {"browser": dict(BROWSER, actions=actions), "single_file": False,
                  "source_files": list(sources), "build_outputs": [], "design": brief}

        async def generate(**kwargs):
            request = json.loads(kwargs["prompt"])
            requests[request["target_file"]] = request["design"]
            return SimpleNamespace(text=sources[request["target_file"]], provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        class SmallContext(EngineeringRun):
            def _fits(self, step, system, data, *args, **kwargs):
                return "actions" not in data.get("design", {}).get("browser", {})

        adapter = SmallContext(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        emit = lambda *_: None
        budget = RunBudget(max_tokens=36000)
        goal = "Build a packing list with independent checkbox states"
        plan = await adapter.prepare(goal, [], "engineering", budget, emit)
        await adapter._implementation(plan.nodes[1], goal, design, {"files": [], "wheels": []}, budget, emit)
        for path in ("index.html", "app.js"):
            self.assertEqual(requests[path]["browser"]["bindings"], {
                "expect_text_exact": [["#remaining", ["3"]]],
                "click_expect_change": [["#first", "#remaining", ["2"]], ["#second", "#remaining", ["1"]]],
            })
        self.assertNotIn("bindings", requests["app.css"]["browser"])
        self.assertEqual(design["browser"]["actions"], actions)
        self.assertEqual(len(actions), 4)

        class SmallerContext(SmallContext):
            def _fits(self, step, system, data, *args, **kwargs):
                return (super()._fits(step, system, data, *args, **kwargs)
                        and "bindings" not in data.get("design", {}).get("browser", {}))

        adapter = SmallerContext(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        await adapter._implementation(plan.nodes[1], goal, design, {"files": [], "wheels": []}, budget, emit)
        for path in ("index.html", "app.js"):
            self.assertEqual(requests[path], {"design": brief, "selectors": ["#remaining", "#first", "#second"]})
        await adapter._implementation(plan.nodes[1], goal, dict(design, design=None),
                                      {"files": [], "wheels": []}, budget, emit)
        for path in ("index.html", "app.js"):
            self.assertEqual(requests[path], {"selectors": ["#remaining", "#first", "#second"]})
        with_manifest = goal + ". Use exactly index.html, app.js and app.css."
        await adapter._implementation(plan.nodes[1], with_manifest, design,
                                      {"files": [], "wheels": []}, budget, emit)
        for path in ("index.html", "app.js"):
            self.assertEqual(requests[path], {"design": brief, "selectors": ["#remaining", "#first", "#second"]})
        self.assertEqual(len(design["browser"]["actions"]), 4)

    def test_seeded_checklist_counts_each_native_toggle_including_undo(self):
        from orchestration.browser_seeded_checklist import seeded_checklist_plan

        goal = ("Build an interactive web app for a supply list. Start with four items: Paper, Tape, "
                "Glue, and Pens. Each item has a checkbox. Display the number of items still unchecked. "
                "Checking or unchecking any item should update the count immediately.")
        plan = EngineeringRun._check_delivery_design(
            Design.model_validate(seeded_checklist_plan(goal)).model_dump(), goal,
            require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        actions = plan["browser"]["actions"]
        self.assertEqual(actions[0]["text"], "4")
        self.assertEqual([action["text"] for action in actions if action["type"] == "click_expect_change"],
                         ["3", "2", "1", "0", "1"])
        self.assertEqual([action["text"] for action in actions if action["selector"].startswith("label[")],
                         ["Paper", "Tape", "Glue", "Pens"])
        self.assertTrue(actions[-1]["selector"].endswith(":not(:checked)"))
        self.assertIsNone(seeded_checklist_plan(goal.replace("Pens", "Paper")))
        self.assertIsNone(seeded_checklist_plan(goal + " Save the state after reload."))
        natural = ("Build an interactive browser app with a travel checklist. "
                   "Start with these items: Passport, Phone charger, Water bottle. "
                   "Each item has a checkbox. Show the number of items still unchecked.")
        alternative = seeded_checklist_plan(natural)
        self.assertEqual(alternative["browser"]["actions"][0], ["expect_text_exact", "#remaining", "3"])
        self.assertIn(["expect_text_exact", "label[for='item-2']", "Phone charger"],
                      alternative["browser"]["actions"])
        self.assertIsNone(seeded_checklist_plan(natural + " Allow users to add items."))
        self.assertIsNone(seeded_checklist_plan(natural.replace("these", "four")))

    def test_sqlite_list_fixes_an_independent_restore_probe(self):
        from execution.browser import BrowserCheck
        from orchestration.browser_server_form import parse_server_append_form

        goal = ("Build a browser app with a Python backend using SQLite. Start with no contacts. "
                "Let me enter a contact name and click Add. "
                "List the saved names and keep them after the server restarts.")
        recipe = parse_server_append_form(goal)
        self.assertTrue(recipe.persistent)
        source = recipe.source()
        compile(source, recipe.entry, "exec")
        self.assertIn("Contact name", source)
        checked = EngineeringRun._check_delivery_design(
            Design.model_validate(recipe.browser_plan()).model_dump(), goal,
            require_state=True, manifest=(), entry=None,
        )
        browser = BrowserCheck.model_validate(checked["browser"])
        self.assertEqual(browser.restore_probe.expect, {"entries": [{"name": "Independent restore entry"}]})
        self.assertEqual([step.method for step in browser.api_checks], ["GET", "POST", "GET"])
        self.assertIsNone(parse_server_append_form(goal + " Also remove saved contacts."))

    def test_affirmative_reload_intent_has_a_scoped_language_boundary(self):
        from orchestration.browser_persistence import asks_for_page_replay

        self.assertTrue(asks_for_page_replay("שמור את הנתונים אחרי רענון."))
        self.assertTrue(asks_for_page_replay("Build a list. Retain the records across a reload."))
        self.assertTrue(asks_for_page_replay("הבחירות יישמרו גם לאחר רענון הדף."))
        self.assertTrue(asks_for_page_replay("שמור על הסינון ועל השמירה בטעינה מחדש."))
        self.assertTrue(asks_for_page_replay("תשמור על כל האפשרויות, כולל שמירה ברענון."))
        self.assertFalse(asks_for_page_replay("השאר את השאר בלי שמירה ברענון."))
        self.assertFalse(asks_for_page_replay("שמור על הסינון והסר את השמירה ברענון."))
        self.assertFalse(asks_for_page_replay("שמור על הסינון ולא על השמירה ברענון."))
        self.assertFalse(asks_for_page_replay("שמור על הסימון כולל שמירה ברענון התפריט בלבד."))
        self.assertTrue(asks_for_page_replay("The revised table must survive a page reload."))
        self.assertFalse(asks_for_page_replay("הבחירות לא נשמרות לאחר רענון הדף."))
        self.assertFalse(asks_for_page_replay("The revised table must not survive a reload."))
        self.assertFalse(asks_for_page_replay("Build a list. Do not keep records after a refresh."))
        self.assertFalse(asks_for_page_replay("Build a list. Keep records until the page resets after a reload."))
        self.assertFalse(asks_for_page_replay("Build an app. Show the welcome screen after a reload."))
        self.assertFalse(asks_for_page_replay("Build a form. Restore defaults after a refresh."))
        for text in ("צריך לצבור נקודות ולשמור את המאזן גם אחרי רענון.",
                     "יש לשמור את המסננים לאחר טעינה מחדש.",
                     "תשמור את בחירת התאריך אחרי רענון הדף."):
            self.assertTrue(asks_for_page_replay(text), text)
        for text in ("אין לשמור את הקלט אחרי רענון.", "לא צריך להזין ולשמור את השינויים אחרי רענון.",
                     "שמור את המידע עד לסגירה אבל לא אחרי רענון.", "צריך להדפיס את הרשימה אחרי רענון.",
                     "יש לשמור את הנתונים. אחרי רענון פתח תפריט."):
            self.assertFalse(asks_for_page_replay(text), text)
        for text in ("בחירת השפה צריכה להישמר ברענון הדף.", "הבחירה תישמר גם בטעינה מחדש.",
                     "שיטת המיון תישמר כשמרעננים את הדף.", "התצוגה תישמר אם מרעננים את העמוד.",
                     "גם אחרי טעינה מחדש יש להציג את הערך האחרון."):
            self.assertTrue(asks_for_page_replay(text), text)
        for text in ("הבחירה לא תישמר ברענון.", "אין לשמור או להישמר ברענון.",
                     "השפה אינה צריכה להישמר ברענון.", "ההזמנה תישמר אם מאשרים אותה.",
                     "אחרי רענון צריך לראות את מסך הפתיחה.", "אחרי טעינה מחדש לא להציג את הערך האחרון.",
                     "ההודעה לא תישמר אם מרעננים את הדף.", "הבחירה תישמר ברענון מלאי.",
                     "אחרי רענון צריך להציג את המחיר האחרון."):
            self.assertFalse(asks_for_page_replay(text), text)

    def test_only_one_exact_changed_display_can_supply_a_missing_button_reload_witness(self):
        from orchestration.browser_persistence import add_page_replay

        start = dict(type="expect_text_exact", selector="#mode", text="waiting")
        caption = dict(start, selector="#go", text="Start")
        switch = dict(type="click_expect_change", selector="#go", result_selector="#mode", text="running")
        reset = dict(switch, selector="#stop", text="waiting")
        check = dict(server="static", path="/lab", actions=[start, caption, switch, reset])
        reload = dict(type="navigate", path="/lab")
        new = add_page_replay(check, limit=6)
        self.assertEqual(new["actions"], [start, caption, switch, reload, dict(start, text="running"), reset])
        self.assertEqual(add_page_replay(new, limit=10), new)
        self.assertEqual(add_page_replay(check, limit=5), check)
        # Setup and a later no-op are not themselves witnesses. Keep both
        # exact reads around the genuine change which must survive reload.
        prepare = dict(type="click", selector="#ready")
        primed = dict(start, text="ready")
        boundary = dict(type="click", selector="#go")
        observed = dict(start, text="running")
        mixed = dict(check, actions=[start, prepare, primed, caption, switch, boundary, observed])
        self.assertEqual(add_page_replay(mixed, limit=9)["actions"],
                         [start, prepare, primed, caption, switch, reload, observed, boundary, observed])
        for skipped in ([prepare], [prepare, dict(primed, selector="#wrong")], [prepare, dict(primed, text="")]):
            incomplete = dict(check, actions=[start, *skipped, switch])
            self.assertEqual(add_page_replay(incomplete, limit=20), incomplete)
        for other in (dict(check, server="python"), dict(check, actions=[caption, switch]),
                      dict(check, actions=[start, reset]), dict(check, actions=[start, switch, reload]),
                      dict(check, actions=[start, switch, dict(reset, result_selector="#another")]),
                      dict(check, actions=[start, switch, dict(start, text="conflict")]),
                      dict(check, actions=[start, dict(type="fill", selector="#edit", text="x"), switch])):
            self.assertEqual(add_page_replay(other, limit=20), other)

    def test_a_guarded_repeat_must_prove_both_the_effect_and_the_preserved_value(self):
        goal = "Extend the reservation form. On click, reserve seats. If demand > availability, do not change the count."
        before = ["expect_text_exact", "#free", "9"]
        enter = ["fill", "#group", "6"]
        submit = ["click_expect_change", "#book", "#free", "3"]
        steps = [before, enter, submit, enter, submit]

        def design(actions, request=goal):
            return EngineeringRun._check_design(
                Design(design="Reserve seats", browser={"actions": actions}).model_dump(), request,
                check_static_plan=True,
            )["browser"]["actions"]

        original = design(steps, "Extend the reservation form.")
        actual = design(steps)
        exact = {"type": "expect_text_exact", "selector": "#free", "text": "3"}
        self.assertEqual(actual, [*original[:-1], exact, {"type": "click", "selector": "#book"}, exact])
        self.assertEqual(design(actual), actual)
        for control in ([before, enter, submit],
                        [*steps[:-1], ["click_expect_change", "#other", "#free", "3"]],
                        [*steps[:-1], ["click_expect_change", "#book", "#free", "1"]],
                        [*steps[:-2], ["fill", "#group", "1"], submit],
                        [*steps[:-2], ["navigate", "/"], enter, submit]):
            self.assertEqual(design(control), design(control, "Extend the reservation form."))
        self.assertEqual(design(steps, 'Extend the form. Only a quote. "' + goal + '"'), original)
        # An identical input can still fit. Never certify a button which
        # simply stops working after its first success.
        for amount, expected in (("3", "6"), ("5", "5"), ("6", "1"), ("3", "unknown")):
            enter_again = ["fill", "#group", amount]
            reserve = ["click_expect_change", "#book", "#free", expected]
            start = ["expect_text_exact", "#free", "10" if amount == "5" else "9"]
            sequence = [start, enter_again, reserve, enter_again, reserve]
            self.assertEqual(design(sequence), design(sequence, "Extend the reservation form."))
        for other in ("demand < availability", "demand > 80", "demand >= availability",
                      "demand > temperature", "demand > availability and confirmed"):
            self.assertEqual(design(steps, goal.replace("demand > availability", other)), original)
        # A score can decrease by the requested amount without being
        # the resource that authorizes a transaction.
        independent = ("Extend the reservation form. Availability starts at 30. On click, subtract demand "
                       "from availability and score. Scores can go negative. "
                       "If demand > availability, do not change the score.")
        scored = [[("#score" if item == "#free" else item) for item in row] for row in steps]
        for other in (independent, independent.replace(" Availability starts at 30.", ""),
                      goal.replace("the count", "the score"), goal.replace("On click", "Quota is 30. On click"),
                      independent.replace("score", "count").replace(" Availability starts at 30.", "")):
            self.assertEqual(design(scored, other), design(scored, "Extend the reservation form."))
        for measure in (["expect_text_exact", "#quota", "30"],
                        ["click_expect_change", "#init", "#quota", "30"]):
            for records in ([measure, *steps], [*steps, measure]):
                self.assertEqual(design(records), design(records, "Extend the reservation form."))
        larger = ["fill", "#group", "12"]
        trailing = ["expect_text_exact", "#status", "Full"]
        self.assertEqual(design([before, enter, submit, larger, submit, trailing]),
                         [*actual[:3], {"type": "fill", "selector": "#group", "text": "12"},
                          *actual[4:], {"type": "expect_text_exact", "selector": "#status", "text": "Full"}])

        # Two independent exact subtractions and one oversize input leave
        # the equality boundary untested. Exercise the very same controls.
        first = [["expect_text_exact", "#free", "13"], ["fill", "#group", "4"],
                 ["click_expect_change", "#book", "#free", "9"]]
        extended = [*first, *steps[1:]]
        for ending in ([submit], [["click", "#book"], ["expect_text_exact", "#free", "3"]]):
            tested = design([*extended[:-1], *ending])
            self.assertEqual(tested[-2:], [{"type": "fill", "selector": "#group", "text": "3"},
                                          {"type": "click_expect_change", "selector": "#book",
                                           "result_selector": "#free", "text": "0"}])
            self.assertEqual(design(tested), tested)
        self.assertEqual(design([*extended, trailing])[-1]["selector"], "#status")
        for unchanged in (["fill", "#other", "4"], ["fill", "#group", "2"]):
            self.assertEqual(design([first[0], unchanged, *extended[2:]])[-1], exact)

    def test_contrasting_submission_separates_equal_results_without_dropping_invalid_inputs(self):
        def submit(x, y, result):
            return [["fill", "#left", x], ["fill", "#right", y],
                    ["click_expect_change", "#compute", "#total", result]]

        def design(steps):
            return EngineeringRun._check_design(
                Design(design="Compare both numbers", browser={"actions": steps}).model_dump(),
                "Build a local calculator with two input fields.", check_static_plan=True,
            )["browser"]["actions"]

        good = submit("3", "2", "5")
        first, second = submit("?", "2", "Invalid"), submit("3", "?", "Invalid")
        original = good + first + second
        actual = design(original)
        self.assertEqual(actual, design(good + first + good + second))
        self.assertEqual([step["text"] for step in actual if step["type"] == "click_expect_change"],
                         ["5", "Invalid", "5", "Invalid"])
        self.assertEqual(design(actual), actual)
        self.assertEqual(len(design(good + first + second[1:])), 8)
        self.assertEqual(len(design(good + first + [["navigate", "/"]] + second)), 10)
        self.assertEqual(len(design(good + first + first)), 9)
        with self.assertRaisesRegex(InvalidReport, "action limit"):
            design(original + first + second)

        # Equal results can precede the first contrasting sample. A later
        # repeat must prove the very same submission changes the result.
        leading = first + second + good + second
        checked = design(leading)
        direct = first + second[:-1] + [["click", "#compute"], ["expect_text_exact", "#total", "Invalid"]]
        self.assertEqual(checked, design(direct + good + second))
        self.assertEqual(design(checked), checked)
        self.assertEqual(len(design(first + second + good)), 9)
        self.assertEqual(len(design(first + first + good)), 9)
        for tail in (good[1:], [["navigate", "/"]] + good, [*good[:-1], ["click_expect_change", "#save", "#total", "5"]],
                     [*good[:-1], ["click_expect_change", "#compute", "#other", "5"]],
                     submit("?", "2", "5"), submit("3", "?", "5")):
            with self.subTest(tail=tail):
                self.assertEqual(len(design(first + second + tail + second)), 9 + len(tail))

        # Typing may clear the result. The final click can lock the game.
        # Never assume that a different sample from later can be replayed.
        game = []
        for value, reply in (("red", "Try again"), ("blue", "Try again"), ("teal", "Won")):
            game.extend([["fill", "#guess", value], ["click_expect_change", "#try", "#reply", reply]])
        self.assertEqual(len(design(game)), len(game))

    async def test_conflicting_form_probe_rechecks_same_bytes_and_binds_delivery_to_the_full_proof(self):
        goal = "Build a web page to compare the lengths of two words."
        actions = []
        for word, length in (("sun", "3"), ("ice", "3"), ("stone", "5"), ("it", "2")):
            actions.extend([["fill", "#word", word], ["click_expect_change", "#show", "#size", length]])
        contract = EngineeringRun._check_design(
            Design(design="length", browser={"actions": actions}, source_files=["index.html"]).model_dump(), goal)
        submitted = []
        failures = []

        async def execute(project, method, args):
            self.assertEqual(method, "engineering.verify")
            submitted.append(args)
            if len(submitted) == 1:
                views = []
                for width in (390, 1280):
                    checks = [{"type": "http_status", "passed": True}]
                    for i, action in enumerate(args["browser"]["actions"]):
                        check = {"type": action["type"], "passed": i < 3}
                        if i == 3:
                            check.update(failure_reason="text_unchanged", observed_text="3")
                        elif i > 3:
                            check["skipped"] = True
                        checks.append(check)
                    views.append({"width": width, "document_width": width, "status": 200, "checks": checks})
                failures.append({"ok": False, "commands": [], "browser": {
                    "passed": False, "error": "browser_assertion_failed", "viewports": views}})
                return failures[-1]
            return {"ok": True, "commands": [], "browser": {"passed": True}, "ticket": "verified",
                    "revision": "1" * 32, "source_sha256": "d" * 64, "archive_sha256": "b" * 64,
                    "verification_sha256": verification_digest(project, args, [])}

        owner = EngineeringRun(SimpleNamespace(call=execute), None, AgentRegistry.load())
        plan = await owner.prepare(goal, [], "engineering", RunBudget(), lambda *_: None)
        workspace = {"base": "c" * 64, "files": [], "wheels": [], "engineering_explore": 1}
        prior = {"design": {"design": {}, "adaptive": True, "workspace": workspace},
                 "implementation": {"edits": [HTML], "contract": contract}}
        result = await owner.execute_step(plan.nodes[-2], plan=plan, goal=goal, context=[], prior=prior,
                                          budget=RunBudget(), project="one", run_id="fixture", emit=lambda *_: None,
                                          conversation="e" * 32, intent="build")
        original, proof = submitted
        self.assertEqual(original["edits"], proof["edits"])
        self.assertEqual(original["browser"], contract["browser"])
        self.assertEqual(proof["browser"], result["contract"]["browser"])
        before, after = (item["browser"]["actions"] for item in submitted)
        self.assertEqual(after, before[:3] + [{"type": "click", "selector": "#show"},
                         {"type": "expect_text_exact", "selector": "#size", "text": "3"}] + before[4:] + before[2:4])
        owner._check_evidence("one", proof, [], result["evidence"])
        with self.assertRaises(ExecutionError):
            owner._check_evidence("one", original, [], result["evidence"])

        from orchestration.engineering import _corroborate_unchanged_form, _repair_evidence
        failure = _repair_evidence(failures[0], before)
        browser = contract["browser"]
        for request in ('Fill #word with "ice", click #show, and expect "3" in #size.',
                        "Press #show twice.", "Save and keep the value after refreshing the page."):
            with self.subTest(request=request):
                self.assertIsNone(_corroborate_unchanged_form(browser, request, failure))
        for rejected in (failure.replace("text_unchanged", "text_mismatch", 1),
                         failure.replace("text_unchanged", "control_disabled")):
            self.assertIsNone(_corroborate_unchanged_form(browser, goal, rejected))
        for suffix in ([], [{"type": "navigate", "path": "/"}, *before[4:]],
                       [dict(before[4], selector="#other"), before[5]], [before[2], before[5]],
                       before[4:] * 4):
            self.assertIsNone(_corroborate_unchanged_form(dict(browser, actions=before[:4] + suffix), goal, failure))

    def test_mixed_list_requires_nondefault_state_after_same_page_reload(self):
        goal = ("Build an interactive browser app for a recipe box. Enter a recipe name and click Add. "
                "Allow clearing the list with Clear. Keep saved recipes after refreshing the page.")
        setup = [
            ["expect_text_exact", "#items", "0"],
            ["fill", "#name", "Lemon"], ["expect_text_exact", "#add", "Add"],
            ["click_expect_change", "#add", "#items", "1"],
            ["fill", "#name", "Orange"], ["expect_text_exact", "#add", "Add"],
            ["click_expect_change", "#add", "#items", "2"],
        ]
        clear = [["expect_text_exact", "#clear", "Clear"], ["click_expect_change", "#clear", "#items", "0"]]

        def check(actions):
            return EngineeringRun._check_delivery_design(
                Design(design="Save and clear recipes", browser={"actions": actions}).model_dump(), goal,
                require_state=False, manifest=(), entry=None, compact_browser=True,
            )

        with self.assertRaisesRegex(InvalidReport, "reload the same page"):
            check(setup + clear)
        with self.assertRaisesRegex(InvalidReport, "reload the same page"):
            check(setup + clear + [["navigate", "/"], ["expect_text_exact", "#items", "0"]])
        with self.assertRaisesRegex(InvalidReport, "reload the same page"):
            check(setup + clear + [["navigate", "/"], ["expect_text_exact", "#items", "2"]])
        check(setup + [["navigate", "/"], ["expect_text_exact", "#items", "2"]] + clear)

    def test_generated_reload_assertions_require_a_live_change_in_the_original_step(self):
        from orchestration.browser_persistence import add_page_replay

        click = {"type": "click", "selector": "#restore"}
        assertion = {"type": "expect_text_exact", "selector": "#mode", "text": "Edited"}
        page = {"type": "navigate", "path": "/work"}
        plan = {"actions": [click, assertion, page, assertion], "path": "/work"}
        result = add_page_replay(plan, limit=20)
        self.assertEqual(result["actions"], [
            dict(click, type="click_expect_change", result_selector="#mode", text="Edited"), page, assertion])
        for steps in ([click, assertion, page, dict(assertion, text="Other")],
                      [click, assertion, dict(page, path="/"), assertion],
                      [assertion, *plan["actions"]]):
            invalid = dict(plan, actions=steps)
            self.assertEqual(add_page_replay(invalid, limit=20), invalid)

    def test_checked_text_submission_supplies_missing_page_replay(self):
        goal = ("Build an interactive browser app for a recipe box. Enter a recipe name and click Add. "
                "Add a Clear button. Keep saved recipes after refreshing the page.")
        draft = Design(design="Recipe list", browser={"actions": [
            ["expect_text_exact", "#items", ""],
            ["fill", "#name", "Lemon"], ["expect_text_exact", "#add", "Add"], ["click", "#add"],
            ["expect_text_exact", "#items", "Lemon"],
            ["fill", "#name", "Orange"], ["expect_text_exact", "#add", "Add"],
            ["click_expect_change", "#add", "#items", "Lemon, Orange"],
            ["expect_text_exact", "#clear", "Clear"], ["click_expect_change", "#clear", "#items", ""],
        ]}).model_dump()
        from execution.browser import observes_page_reload
        plan = EngineeringRun._check_delivery_design(
            draft, goal, require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        actions = plan["browser"]["actions"]
        self.assertTrue(observes_page_reload(plan["browser"]))
        self.assertEqual(actions[3:6], [
            {"type": "click_expect_change", "selector": "#add", "result_selector": "#items", "text": "Lemon"},
            {"type": "navigate", "path": "/"},
            {"type": "expect_text_exact", "selector": "#items", "text": "Lemon"},
        ])
        self.assertEqual(actions[-1]["selector"], "#clear")

    def test_saved_submission_uses_one_checked_click_before_reload(self):
        goal = ("Build a guest book with a name and Add button. "
                "Keep the saved names after refreshing the page.")
        draft = Design(design="Save guest names", browser={"actions": [
            ["fill", "#name", "Mira"], ["click", "#add"],
            ["click_expect_change", "#add", "#guests", "Mira"],
            ["navigate", "/"], ["expect_text_exact", "#guests", "Mira"],
        ]}).model_dump()
        result = EngineeringRun._check_delivery_design(
            draft, goal, require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        self.assertEqual([step["type"] for step in result["browser"]["actions"]],
                         ["fill", "click_expect_change", "navigate", "expect_text_exact"])
        repeated = EngineeringRun._check_delivery_design(
            draft, goal + " Click Add twice.", require_state=False, manifest=(), entry=None,
            compact_browser=True,
        )
        self.assertEqual([step["type"] for step in repeated["browser"]["actions"]],
                         ["fill", "click", "click_expect_change", "navigate", "expect_text_exact"])

    def test_declared_single_count_step_uses_one_checked_click(self):
        goal = ("Build a browser counter. Start with 0 guests in #count (just the number). "
                "#enter adds one and #leave removes one.")
        draft = Design(design="Guest count", browser={"actions": [
            ["expect_text_exact", "#count", "0"],
            ["click", "#enter"], ["click_expect_change", "#enter", "#count", "1"],
            ["click", "#leave"], ["click_expect_change", "#leave", "#count", "0"],
        ]}).model_dump()
        result = EngineeringRun._check_delivery_design(
            draft, goal, require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        self.assertEqual([step["type"] for step in result["browser"]["actions"]],
                         ["expect_text_exact", "click_expect_change", "click_expect_change"])

    def test_sqlite_rename_checks_the_target_and_unchanged_row_after_restore(self):
        from execution.browser import BrowserCheck
        from orchestration.browser_server_form import parse_server_append_form

        goal = ("Build a browser app with a Python backend using SQLite. Start with no bookmarks. "
                "Let me enter a bookmark name and click Save. List the saved names. "
                "Provide a Rename button beside each bookmark so I can change just that bookmark. "
                "Keep the renamed bookmarks after the server restarts.")
        form = parse_server_append_form(goal)
        result = EngineeringRun._check_delivery_design(
            Design.model_validate(form.browser_plan()).model_dump(), goal, require_state=True,
            manifest=(), entry=None,
        )
        browser = BrowserCheck.model_validate(result["browser"])
        self.assertEqual(browser.api_checks[-2].path, "/api/entries/2")
        self.assertEqual(browser.restore_probe.expect, {"entries": [
            {"name": "Independent restore entry"}, {"name": "Renamed restore entry"},
        ]})
        self.assertEqual([action.text for action in browser.actions[-2:]], ["Morning delivery", "Updated name"])
        self.assertIsNone(parse_server_append_form(goal + " Also export as CSV."))

    def test_row_removal_checks_both_survivors_before_and_after_refresh(self):
        from execution.browser import observes_page_reload
        from orchestration.browser_row_removal import parse_row_removal

        goal = ("Build an interactive web app for a task list. Start with no tasks. "
                "Enter a task name and click Save. Display the name in the list and a Delete button "
                "next to each task. Each Delete button removes only its own task. "
                "Retain the remaining tasks after reloading the page.")
        draft = parse_row_removal(goal).browser_plan()
        plan = EngineeringRun._check_delivery_design(
            Design.model_validate(draft).model_dump(), goal,
            require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        actions = plan["browser"]["actions"]
        self.assertTrue(observes_page_reload(plan["browser"]))
        self.assertEqual(actions[-5]["selector"], "#entries > li:nth-child(2) button.remove")
        self.assertEqual(actions[-5]["text"], "Cobalt task")
        self.assertEqual(actions[-4], actions[-2])
        self.assertEqual(actions[-3], {"type": "navigate", "path": "/"})
        self.assertEqual(actions[-1], {"type": "expect_text_exact",
                                      "selector": actions[-5]["result_selector"], "text": "Cobalt task"})
        self.assertIsNone(parse_row_removal(goal + " Also make removal undoable."))

    def test_seeded_numeric_sort_checks_full_order_after_clearing_partial_filters(self):
        from orchestration.browser_sorted_records import parse_sorted_records

        goal = ('Build an interactive web app for a reading score board. Start with '
                'Fern (5.25), Fir (10), Moss (-2), and Pine (5.2). '
                'Add a search box that filters the records by name while typing, and a "Sort by score" button '
                'that toggles between ascending and descending score. Show the matching names and scores.')
        recipe = parse_sorted_records(goal)
        self.assertEqual(recipe.records[-1], ("Pine", "5.2"))
        plan = EngineeringRun._check_delivery_design(
            Design.model_validate(recipe.browser_plan()).model_dump(), goal,
            require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        actions = plan["browser"]["actions"]
        self.assertEqual(actions[5]["text"], "")
        self.assertEqual(actions[6]["text"], "Fern (5.25)\nFir (10)\nMoss (-2)\nPine (5.2)")
        self.assertEqual(actions[-3]["text"], "Moss (-2)\nPine (5.2)\nFern (5.25)\nFir (10)")
        self.assertEqual(actions[-1]["text"], "Fir (10)\nFern (5.25)\nPine (5.2)\nMoss (-2)")
        self.assertIsNone(parse_sorted_records(goal + " Save changes after reload."))
        self.assertIsNone(parse_sorted_records(goal.replace("Pine", "Fir")))

    def test_hebrew_numeric_sort_preserves_names_and_freezes_localized_checks(self):
        from orchestration.browser_sorted_records import parse_sorted_records

        goal = ('בנה אפליקציית ווב אינטראקטיבית לניהול מלאי. התחל עם קקאו (5), וניל (4.5) '
                'וקינמון (10). הוסף שדה חיפוש שמסנן את הפריטים לפי שם תוך כדי הקלדה, '
                'וכפתור "מיון לפי מחיר" שמחליף בין סדר עולה לסדר יורד. '
                'הצג את השמות והמחירים של הפריטים התואמים.')
        recipe = parse_sorted_records(goal)
        self.assertEqual(recipe.records, (("קקאו", "5"), ("וניל", "4.5"), ("קינמון", "10")))
        source = recipe.source()
        self.assertIn('lang="he" dir="rtl"', source["index.html"])
        self.assertIn("סינון לפי שם", source["index.html"])
        design = Design.model_validate(recipe.browser_plan()).model_dump()
        plan = EngineeringRun._check_delivery_design(
            design, goal, require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        actions = plan["browser"]["actions"]
        self.assertEqual(actions[2]["text"], "קקאו (5)")
        self.assertEqual(actions[4]["text"], "וניל (4.5)")
        self.assertEqual(actions[-4]["text"], "סדר עולה")
        self.assertEqual(actions[-3]["text"], "וניל (4.5)\nקקאו (5)\nקינמון (10)")
        self.assertEqual(actions[-2]["text"], "סדר יורד")
        literal = parse_sorted_records(goal.replace("וניל (4.5) וקינמון (10)", "וניל (4.5), וילון (10)"))
        self.assertEqual(literal.records[-1][0], "וילון")
        self.assertIsNone(parse_sorted_records(goal.replace("והמחירים", "והציונים")))
        self.assertIsNone(parse_sorted_records(goal + " שמור את הסינון אחרי רענון."))
        design["browser"]["actions"] = design["browser"]["actions"][:-2]
        with self.assertRaisesRegex(InvalidReport, "same sort button twice"):
            EngineeringRun._check_delivery_design(
                design, goal, require_state=False, manifest=(), entry=None, compact_browser=True,
            )

    def test_named_input_and_live_event_must_use_the_requested_fields(self):
        goal = ("Build a web app. Add a product in #entry with the #put button. "
                "While I type in #term, filter the list.")
        sequence = [
            ["fill", "#entry", "Berry"], ["click_expect_change", "#put", "#rows", "Berry"],
            ["type_text", "#term", "z"], ["expect_text_exact", "#rows", "None"],
            ["type_text", "#term", "err"], ["expect_text_exact", "#rows", "Berry"],
        ]

        def check(actions):
            return EngineeringRun._check_delivery_design(
                Design(design="Find items", browser={"actions": actions}).model_dump(), goal,
                require_state=False, manifest=(), entry=None, compact_browser=True,
            )

        self.assertEqual(len(check(sequence)["browser"]["actions"]), len(sequence))
        for wrong in (
            [sequence[0], ["click_expect_change", "#wrong", "#rows", "Berry"], *sequence[2:]],
            [sequence[1], sequence[0], *sequence[2:]],
            [["fill", "#different", "Berry"], *sequence[1:]],
            [["expect_value_exact", "#entry", "Berry"], *sequence[1:]],
            [*sequence[:2], ["fill", "#term", "z"], *sequence[3:]],
            [*sequence[:2], ["type_text", "#other", "z"], *sequence[3:]],
            [*sequence[:2], ["type_text", "#term", "z"], ["click", "#put"], *sequence[3:]],
        ):
            with self.subTest(actions=wrong), self.assertRaises(InvalidReport):
                check(wrong)

    def test_live_correction_identifies_both_strict_operations_without_reusing_predictions(self):
        goal = "Build a store in the browser. While I type in #query, filter the products."
        for entry, result in (("fill", "expect_text"), ("type_text", "expect_text"),
                              ("fill", "expect_text_exact")):
            actions = [[entry, "#query", "untrusted_value"], [result, "#rows", "untrusted_prediction"],
                       [entry, "#query", "other"], [result, "#rows", "untrusted_other"]]
            design = Design(design="Search", browser={"actions": actions})
            with self.subTest(entry=entry, result=result), self.assertRaises(InvalidReport) as rejected:
                EngineeringRun._check_delivery_design(
                    design.model_dump(), goal, require_state=False, manifest=(), entry=None, compact_browser=True,
                )
            message = str(rejected.exception)
            self.assertIn("type_text", message)
            self.assertIn("expect_text_exact", message)
            self.assertNotIn("untrusted", message)

    def test_live_typing_requires_distinct_unsubmitted_results_and_both_sort_states(self):
        goal = ("Build an interactive browser app. Filter rows as I type. "
                "Add a button that toggles sort between ascending and descending.")
        typing = [
            ["expect_text_exact", "#rows", "All"],
            ["type_text", "#query", "al"],
            ["expect_text_exact", "#rows", "Alpha"],
            ["type_text", "#query", "be"],
            ["expect_text_exact", "#rows", "Beta"],
        ]
        sorting = [
            ["type_text", "#query", ""],
            ["click_expect_change", "#sort", "#rows", "Alpha, Beta"],
            ["click_expect_change", "#sort", "#rows", "Beta, Alpha"],
        ]

        def check(actions):
            design = Design(design="Filter and sort", browser={"actions": actions})
            return EngineeringRun._check_delivery_design(
                design.model_dump(), goal, require_state=False, manifest=(), entry=None, compact_browser=True,
            )

        self.assertEqual(len(check(typing + sorting)["browser"]["actions"]), 8)
        with self.assertRaisesRegex(InvalidReport, "same sort button twice"):
            check(typing + sorting[:-1])
        with self.assertRaisesRegex(InvalidReport, "Clear the filter"):
            check(typing + sorting[1:])
        with self.assertRaisesRegex(InvalidReport, "Do not click"):
            check(typing[:2] + [["click", "#submit"]] + typing[2:] + sorting)
        with self.assertRaisesRegex(InvalidReport, "two different nonempty values"):
            check(typing[:3] + [["type_text", "#query", "al"], typing[4]] + sorting)

    async def test_source_actions_choose_order_and_observe_only_scoped_staged_files(self):
        from models.tool_calls import ToolCall

        requests, events = [], []
        proposals = [
            ToolCall("write_source", {"path": "style.css", "content": "h1 { color: black; }"}),
            ToolCall("read_source", {"path": "style.css"}),
            ToolCall("write_source", {"path": "index.html", "content": '<h1 id="result">Verified</h1>'}),
        ]

        async def generate(**kwargs):
            requests.append(json.loads(kwargs["prompt"]))
            for tool in kwargs["native_tools"]:
                tool.payload()
            return SimpleNamespace(text="", tool_call=proposals.pop(0), provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate, supports_native_tools=True), AgentRegistry.load())
        budget = RunBudget()
        plan = await adapter.prepare("Build a site", [], "engineering", budget, lambda *_: None)
        design = {"browser": BROWSER, "single_file": False, "source_files": ["style.css", "index.html"]}
        edits = await adapter._implementation(plan.nodes[1], "Build a site", design, {"files": [], "wheels": []},
                                              budget, lambda kind, data: events.append((kind, data)))
        self.assertEqual([row["path"] for row in edits], ["index.html", "style.css"])
        self.assertEqual(requests[2]["source_observation"],
                         {"path": "style.css", "content": "h1 { color: black; }", "truncated": False})
        observed = [data["action"] for kind, data in events
                    if kind == "execution.action" and data["status"] == "observed"]
        self.assertEqual(observed, ["write", "read", "write", "submit"])

    async def test_source_tool_fallback_reuses_the_working_protocol_within_the_draft_only(self):
        from orchestration.engineering import EngineeringPlan

        tools = []

        async def generate(**kwargs):
            tools.append(bool(kwargs.get("native_tools")))
            path = json.loads(kwargs["prompt"])["target_file"]
            text = {"index.html": '<h1 id="result">Verified</h1>', "style.css": "h1 { color: black; }"}[path]
            return SimpleNamespace(text=text, provider="local", model="fixture", simulated=False, truncated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1,
                                   routing=("native_tool_fallback", "invalid_tool_call") if tools[-1] else ())

        runner = EngineeringRun(None, SimpleNamespace(generate=generate, supports_native_tools=True), AgentRegistry.load())
        design = {"browser": BROWSER, "single_file": False, "source_files": ["style.css", "index.html"]}
        for _ in range(2):
            edits = await runner._implementation(EngineeringPlan().nodes[1], "Build a site", design,
                                                 {"files": [], "wheels": []}, RunBudget(), lambda *_: None)
            self.assertEqual([e["path"] for e in edits], ["index.html", "style.css"])
        self.assertEqual(tools, [True, False, True, False])

        async def closed_file(**kwargs):
            payload = json.loads(kwargs["prompt"])
            self.assertNotIn("workspace", payload)
            self.assertCountEqual(payload["allowed_source_files"], design["source_files"])
            if payload["target_file"] == "index.html":
                self.assertEqual(payload["design"]["browser"]["actions"], [["expect_text", "h1", "Verified"]])
            return await generate(**kwargs)

        runner.gateway.generate = closed_file
        await runner._implementation(EngineeringPlan().nodes[1],
                                     "Deliver exactly two source files: index.html and style.css.",
                                     design, {"files": [], "wheels": []}, RunBudget(), lambda *_: None)
        self.assertEqual(tools[-2:], [False, False])

    async def test_incremental_source_resume_preserves_completed_files_and_design_binding(self):
        from copy import deepcopy

        requested, states = [], []
        failure = True

        async def generate(**kwargs):
            path = json.loads(kwargs["prompt"])["target_file"]
            requested.append(path)
            if path == "app.js" and failure:
                raise ProviderUnavailable("Interrupted source generation", reason="provider")
            text = {"index.html": '<h1 id="result">Verified</h1>', "app.js": "const ready = true;",
                    "style.css": "h1 { color: black; }"}[path]
            return SimpleNamespace(text=text, provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget(max_tokens=30000)
        plan = await adapter.prepare("Build a site", [], "engineering", budget, lambda *_: None)
        actions = [{"type": "fill", "selector": f"#field-{i}", "text": str(i)} for i in range(8)] + BROWSER["actions"]
        design = {"browser": dict(BROWSER, actions=actions), "single_file": False,
                  "source_files": ["index.html", "app.js", "style.css"]}
        workspace = {"base": "a" * 64, "files": [], "wheels": []}
        args = plan.nodes[1], "Build a site", design, workspace, budget, lambda *_: None
        with self.assertRaises(ProviderUnavailable):
            await adapter._implementation(*args, persist_construction=lambda state: states.append(deepcopy(state)))
        self.assertEqual(list(states[-1]["files"]), ["index.html"])
        self.assertEqual(requested, ["index.html", "app.js"])
        failure = False
        resumed = await adapter._implementation(*args, construction_state=deepcopy(states[-1]))
        self.assertEqual([row["path"] for row in resumed], ["index.html", "app.js", "style.css"])
        self.assertEqual(requested, ["index.html", "app.js", "app.js", "style.css"])
        newer = plan.nodes[1], "Build a site", design, dict(workspace, base="b" * 64), budget, lambda *_: None
        with self.assertRaisesRegex(ExecutionError, "current design and base"):
            await adapter._implementation(*newer, construction_state=states[-1])

    def test_explicit_browser_flow_is_preserved_when_proposal_omits_interactions(self):
        design = {"browser": BROWSER, "single_file": False, "build_outputs": []}
        goal = 'Fill #new with "proof", click #submit, and expect "proof" in #output. Then navigate to / and expect "proof" in #output.'
        plan = EngineeringRun._check_design(design, goal)
        self.assertEqual([item["type"] for item in plan["browser"]["actions"]],
                         ["fill", "click", "expect_text", "navigate", "expect_text"])
        self.assertEqual(plan["browser"]["actions"][0], {"type": "fill", "selector": "#new", "text": "proof"})

    def test_browser_checks_require_explicit_conditional_result(self):
        normal = [
            {"type": "fill", "selector": "#amount", "text": "4"},
            {"type": "click_expect_change", "selector": "#calculate", "result_selector": "#result", "text": "3"},
        ]
        boundary = {"type": "fill", "selector": "#amount", "text": "0"}
        click = {"type": "click", "selector": "#calculate"}
        exact = {"type": "expect_text_exact", "selector": "#result", "text": "×"}
        goals = (
            'Clicking #calculate updates #result. If #amount equals 0, show only "×" in #result.',
            "Clicking #calculate updates #result. אם הכמות היא 0, הצג ב־#result רק ×.",
        )
        for goal in goals:
            def check(actions):
                design = {"browser": dict(BROWSER, actions=normal + actions),
                          "single_file": False, "build_outputs": []}
                return EngineeringRun._check_design(design, goal)["browser"]["actions"]

            for incomplete in (
                [], [boundary, click, dict(exact, text="∞")], [boundary, click, dict(exact, selector="#other")],
                [dict(boundary, text="1"), click, exact], [boundary, exact],
            ):
                with self.subTest(goal=goal, incomplete=incomplete), self.assertRaisesRegex(InvalidReport, "exact text"):
                    check(incomplete)
            self.assertEqual(check([boundary, click, exact]), normal + [boundary, click, exact])
            checked_click = {"type": "click_expect_change", "selector": "#calculate",
                             "result_selector": "#result", "text": "×"}
            self.assertEqual(check([boundary, checked_click]), normal + [boundary, checked_click])

    def test_conditional_capacity_uses_declared_per_unit_field(self):
        goal = ("Enter the workload in #quantity and jobs per batch in #per-batch. "
                "Clicking #run updates #result. If capacity is 0, show only \"Unavailable\" in #result.")
        actions = [
            {"type": "fill", "selector": "#quantity", "text": "5"},
            {"type": "fill", "selector": "#per-batch", "text": "2"},
            {"type": "click_expect_change", "selector": "#run", "result_selector": "#result", "text": "3"},
            {"type": "fill", "selector": "#per-batch", "text": "0"},
            {"type": "click", "selector": "#run"},
            {"type": "expect_text_exact", "selector": "#result", "text": "Unavailable"},
        ]

        def check(actions):
            design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "build_outputs": []}
            return EngineeringRun._check_design(design, goal)["browser"]["actions"]

        wrong = actions[:3] + [dict(actions[3], selector="#quantity")] + actions[4:]
        confounded = actions[:4] + [dict(actions[3], selector="#quantity")] + actions[4:]
        for invalid in (wrong, confounded):
            with self.assertRaisesRegex(InvalidReport, "Fill #per-batch"):
                check(invalid)
        self.assertEqual(check(actions), actions)

    def test_editable_input_assertions_are_distinct_from_visible_result_evidence(self):
        from orchestration.engineering import _static_plan_schema
        goal = "Build a small web app with a number input, a button and a visible result."
        start = [["expect_value_exact", "#units", "0"], ["fill", "#units", "3"]]
        click = ["click_expect_change", "#calculate", "#output", "12"]

        def check(actions):
            return EngineeringRun._check_delivery_design(
                Design(design="Calculate and display", browser={"actions": actions}).model_dump(), goal,
                require_state=False, manifest=(), entry=None, compact_browser=True,
            )

        accepted = check(start + [click, ["expect_value_exact", "#units", "3"]])
        self.assertEqual([step["type"] for step in accepted["browser"]["actions"]],
                         ["expect_value_exact", "fill", "click_expect_change", "expect_value_exact"])
        with self.assertRaises(InvalidReport):
            check(start + [["click", "#calculate"], ["expect_value_exact", "#units", "12"]])
        with self.assertRaisesRegex(InvalidReport, "expect_value_exact"):
            check(start + [click, ["click_expect_change", "#restore", "#units", "0"]])
        reset = check(start + [click, ["click", "#restore"], ["expect_value_exact", "#units", "0"]])
        self.assertEqual(reset["browser"]["actions"][-1]["type"], "expect_value_exact")
        restore = ["click_expect_change", "#restore", "#units", "3"]
        change = check(start + [click, restore])["browser"]["actions"]
        self.assertEqual(change[-2:], [{"type": "click", "selector": "#restore"},
                                       {"type": "expect_value_exact", "selector": "#units", "text": "3",
                                        "require_change": True}])
        with self.assertRaisesRegex(InvalidReport, "editable field"):
            check(start + [click, ["fill", "#units", "8"], restore])
        with self.assertRaisesRegex(InvalidReport, "editable field"):
            check(start + [click, ["expect_text_exact", "#units", "3"]])
        for prompt, enabled in ((goal, True), ("בנה טופס עם שדה קלט", True), ("Build a timer.", False)):
            self.assertEqual("expect_value_exact" in json.dumps(_static_plan_schema(4, goal=prompt)), enabled)

    def test_contrasting_submissions_measure_only_the_real_button_effect(self):
        goal = "Click #filter to apply the selected category and click #clear to restore all."

        def submission(value, result, *, field="#query", assertion="expect_text_exact"):
            return [["fill", field, value], ["click", "#filter"], [assertion, "#names", result]]

        def check(actions):
            data = Design(design="Apply a category", browser={"entry": "dist", "actions": actions}).model_dump()
            return EngineeringRun._check_design(data, goal)["browser"]["actions"]

        first = submission("", "All")
        second = submission("metal", "Copper")
        clear = [["click", "#clear"], ["expect_text_exact", "#names", "All"]]
        checked = check(first + second + clear)
        self.assertEqual([a["type"] for a in checked],
                         ["fill", "click", "expect_text_exact", "fill", "click_expect_change",
                          "click", "expect_text_exact"])
        self.assertEqual(checked[2]["text"], "All")
        self.assertEqual(checked[4], dict(type="click_expect_change", selector="#filter",
                                          result_selector="#names", text="Copper"))
        for bad in (second, first + submission("", "Copper"), first + submission("red", "All"),
                    first + submission("metal", "Copper", field="#other"),
                    first + submission("metal", "Copper", assertion="expect_text"),
                    first + [["navigate", "/"]] + second, first + [["click", "#unknown"]] + second,
                    first + [["fill", "#query", "a"], *second],
                    first + [second[0], second[1], ["expect_text_exact", "#query", "metal"]]):
            with self.subTest(bad=bad), self.assertRaises(InvalidReport):
                check(bad + clear)

    def test_static_numeric_click_samples_the_named_result_before_clicking(self):
        goal = ("Clicking #estimate shows the average as a number with two decimals in #answer. "
                "Show a dash for an empty input.")
        normal = [["fill", "#input", "5"], ["click", "#estimate"], ["expect_text_exact", "#answer", "2.50"]]
        boundary = [["fill", "#input", ""], ["click", "#estimate"], ["expect_text_exact", "#answer", "—"]]

        def check(actions):
            design = Design(design="Calculate and render the average", browser={"actions": actions}).model_dump()
            return EngineeringRun._check_design(design, goal, manifest=("index.html",), entry=".")["browser"]["actions"]

        expected = check([normal[0], ["click_expect_change", "#estimate", "2.50"], *boundary])
        self.assertEqual(expected[1], {
            "type": "click_expect_change", "selector": "#estimate", "result_selector": "#answer", "text": "2.50",
        })
        self.assertEqual(check(normal + boundary), expected)
        self.assertEqual(expected[3:], [
            {"type": "click", "selector": "#estimate"},
            {"type": "expect_text_exact", "selector": "#answer", "text": "—"},
        ])
        with self.assertRaisesRegex(InvalidReport, "observable"):
            check([*normal[:2], ["expect_text_exact", "h1", "2.50"], *boundary])

    def test_explicit_browser_contract_retains_all_operator_checks_in_order(self):
        design = {"browser": BROWSER, "single_file": False, "build_outputs": []}
        goal = ('Fill #label with "Sample", click #apply, and expect "Sample" in #output. '
                'Then navigate to / and expect "Sample" in #output. '
                'Then click #clear, and expect "Empty" in #output.')
        self.assertEqual(EngineeringRun._check_design(design, goal)["browser"]["actions"], [
            {"type": "fill", "selector": "#label", "text": "Sample"},
            {"type": "click", "selector": "#apply"},
            {"type": "expect_text", "selector": "#output", "text": "Sample"},
            {"type": "navigate", "path": "/"},
            {"type": "expect_text", "selector": "#output", "text": "Sample"},
            {"type": "click", "selector": "#clear"},
            {"type": "expect_text", "selector": "#output", "text": "Empty"},
        ])

    def test_explicit_selector_actions_require_each_effect_across_verb_forms(self):
        initial = {"type": "expect_text_exact", "selector": "#inventory", "text": "0"}
        updated = dict(initial, text="1")
        add = {"type": "click", "selector": "#increase"}
        remove = {"type": "click", "selector": "#decrease"}
        for goal in (
            "Build a badge counter. Clicking on #increase adds one badge. Pressing #decrease removes one.",
            "Build a badge counter. #increase adds a badge. #decrease removes one.",
        ):
            for actions in ([initial, add, updated], [initial, add, updated, remove, updated]):
                design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "build_outputs": []}
                with self.subTest(goal=goal, actions=actions), self.assertRaisesRegex(InvalidReport, "#decrease"):
                    EngineeringRun._check_design(design, goal)
            actions = [initial, add, updated, remove, initial]
            design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "build_outputs": []}
            self.assertEqual(EngineeringRun._check_design(design, goal)["browser"]["actions"], actions)

    def test_literal_flow_preserves_additional_non_mutating_observations(self):
        goal = ('Click #raise, and expect "High" in #level. '
                'Click #lower, and expect "Low" in #level.')
        actions = [
            {"type": "expect_text_exact", "selector": "#level", "text": "Low"},
            {"type": "click", "selector": "#raise"},
            {"type": "expect_text_exact", "selector": "#level", "text": "High"},
            {"type": "expect_text_exact", "selector": "#lower", "text": "Lower"},
            {"type": "click", "selector": "#lower"},
            {"type": "expect_text_exact", "selector": "#level", "text": "Low"},
        ]
        design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "build_outputs": []}
        self.assertEqual(EngineeringRun._check_design(design, goal)["browser"]["actions"], actions)
        unexpected = {"type": "click", "selector": "#reset"}
        design["browser"]["actions"] = [*actions[:4], unexpected, *actions[4:]]
        actual = EngineeringRun._check_design(design, goal)["browser"]["actions"]
        self.assertNotIn(unexpected, actual)

    def test_static_navigation_normalizes_only_enrolled_local_markup(self):
        actions = [["navigate", "./panel.htm"], ["expect_text_exact", "#count", "0"]]
        design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "build_outputs": []}
        manifest = ("index.html", "panel.htm", "main.js")
        check = lambda: EngineeringRun._check_design(design, "Display an inventory", manifest=manifest, entry=".")
        self.assertEqual(check()["browser"]["actions"][0], {"type": "navigate", "path": "/panel.htm"})
        for invalid in ("../panel.htm", "https://example.invalid/panel.htm", "secret.htm", "main.js"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(InvalidReport, "Invalid browser design"):
                design["browser"]["actions"] = [["navigate", invalid], actions[1]]
                check()

    def test_proposed_static_root_reload_stays_local_and_unambiguous(self):
        actions = [["expect_text_exact", "#result", "4"], ["navigate", "."], ["expect_text_exact", "#result", "4"]]
        design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "build_outputs": []}
        check = lambda: EngineeringRun._check_design(design, "Display a local page")["browser"]["actions"]
        self.assertEqual(check()[1], {"type": "navigate", "path": "/"})
        self.assertEqual(design["browser"]["actions"], actions)
        for changes in ({"path": "/other"}, {"entry": "dist"}, {"server": "python", "entry": "app.py"},
                        {"actions": [["navigate", "/archive"], *actions]},
                        {"actions": [["navigate", "../"], actions[-1]]}):
            design["browser"] = {**BROWSER, "actions": actions, **changes}
            with self.subTest(changes=changes), self.assertRaises(InvalidReport):
                check()

    def test_compact_change_checks_each_real_transition_after_fill(self):
        goal = "Build an interactive request tray. Click #add and click #remove."
        actions = [
            ["fill", "#new", "plum"],
            ["change", "#add", "#count", "0", "1"],
            ["change", "#remove", "#count", "1", "0"],
        ]
        design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "build_outputs": []}
        checked = EngineeringRun._check_design(design, goal)["browser"]["actions"]
        self.assertEqual([a["type"] for a in checked],
                         ["fill", "expect_text_exact", "click", "expect_text_exact",
                          "expect_text_exact", "click", "expect_text_exact"])
        design["browser"]["actions"] = [*actions[:2], ["change", "#remove", "#count", "1", "1"]]
        with self.assertRaisesRegex(InvalidReport, "observable"):
            EngineeringRun._check_design(design, goal)
        design["browser"]["actions"] = actions * 4
        with self.assertRaisesRegex(InvalidReport, "Invalid browser design"):
            EngineeringRun._check_design(design, goal)

    def test_interactive_build_requires_browser_behavior_unless_cli_requested(self):
        cli = Design.model_validate({"design": "Convert units", "cli": {
            "runtime": "node", "entry": "convert.js", "stdout_contains": "3",
        }}).model_dump()
        for goal in ("תבנה לי מחשבון", "Build an interactive unit converter", "Build a timer with a live preview"):
            with self.subTest(goal=goal), self.assertRaisesRegex(InvalidReport, "browser"):
                EngineeringRun._check_design(cli, goal)
        explicit_cli = EngineeringRun._check_design(cli, "Build a CLI calculator")
        self.assertEqual(explicit_cli["cli"], cli["cli"])

        browser = Design.model_validate({"design": "Convert units", "browser": BROWSER}).model_dump()
        with self.assertRaisesRegex(InvalidReport, "observable result change"):
            EngineeringRun._check_design(browser, "Build an interactive unit converter")
        browser["browser"] = dict(BROWSER, actions=[
            ["fill", "#cm", "300"], ["click_expect_change", "#convert", "#result", "3"],
        ])
        checked = EngineeringRun._check_design(browser, "Build an interactive unit converter")
        self.assertEqual(checked["browser"]["actions"][-1]["text"], "3")

    async def test_fresh_interactive_plan_keeps_runnable_source_in_a_short_context(self):
        goal = "תבנה לי מחשבון"
        calls = []

        def respond(payload):
            calls.append(payload)
            self.assertEqual(payload["options"]["num_ctx"], 4096)
            self.assertIn("browser", payload["format"]["required"])
            proposal = {"design": "Add two numbers", "source_files": ["index.html"], "browser": {
                "actions": [["fill", "#first", "2"], ["fill", "#second", "3"],
                            ["click_expect_change", "#add", "#result", "5"]],
            }}
            return httpx.Response(200, json=native(payload["model"], json.dumps(proposal)))

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, make_gateway(respond), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit, strength="medium")
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        self.assertEqual(result["design"]["source_files"], ["index.html", "app.js", "app.css"])
        self.assertEqual(result["design"]["browser"]["actions"][-1]["text"], "5")
        self.assertEqual(len(calls), 1)

    async def test_malformed_interaction_replans_before_implementation(self):
        goal = "Build an interactive inventory browser app to add an item and show the total."
        for actions in (
            [["click", "#add", "Add"]],
            [["fill", "#item", "Stickers"], ["click_expect_change", "#add", "1", "Stickers"]],
        ):
            with self.subTest(actions=actions):
                calls = []

                def respond(payload):
                    calls.append(payload)
                    if len(calls) == 1:
                        proposal = {"design": "Add inventory", "browser": {"actions": actions}}
                    else:
                        self.assertIn("scenarios", payload["format"]["required"])
                        proposal = {"design": "Add inventory", "scenarios": [
                            {"fields": {"#item": "Stickers"}, "button": "#add", "result": "#total", "after": "1"},
                        ]}
                    return httpx.Response(200, json=native(payload["model"], json.dumps(proposal)))

                broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
                runner = EngineeringRun(broker, make_gateway(respond), AgentRegistry.load())
                budget, emit = RunBudget(), lambda *_: None
                plan = await runner.prepare(goal, [], "engineering", budget, emit, strength="medium")
                result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                                   budget=budget, project="fixture", run_id="fixture", emit=emit)
                self.assertEqual(result["design"]["browser"]["actions"][-1]["result_selector"], "#total")
                self.assertEqual(len(calls), 2)

    async def test_empty_plan_for_explicit_hebrew_web_app_switches_to_scenarios(self):
        goal = ("בנה אפליקציית ווב אינטראקטיבית לחישוב נפח של תיבה. "
                "הזן את האורך, הרוחב והגובה של התיבה, ולחץ על חשב כדי להציג את נפח התיבה. "
                "בדוק שהחישוב עובד גם כשמכניסים מידות שונות.")
        calls = []

        def respond(payload):
            calls.append(payload)
            self.assertIn(goal, payload["messages"][-1]["content"])
            if len(calls) == 1:
                self.assertIn("browser", payload["format"]["required"])
                proposal = {}
            else:
                self.assertIn("scenarios", payload["format"]["required"])
                proposal = {"design": "Calculate volume", "scenarios": [
                    {"fields": {"#length": "2", "#width": "3", "#height": "4"},
                     "button": "#calculate", "result": "#volume", "after": "24"},
                ]}
            return httpx.Response(200, json=native(payload["model"], json.dumps(proposal)))

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, make_gateway(respond), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit, strength="medium")
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        actions = result["design"]["browser"]["actions"]
        self.assertEqual([action["selector"] for action in actions[:-1]], ["#length", "#width", "#height"])
        self.assertEqual(actions[-1]["text"], "24")
        self.assertEqual(len(calls), 2)

    async def test_rejected_short_plan_retries_with_single_action_scenarios(self):
        for goal, fields in (("Build an interactive packing list", {"#item": "Jacket"}),
                             ("Build an interactive vote counter", {})):
            with self.subTest(goal=goal):
                calls = []
                assert_text = {"#first_item": "Jacket"} if fields else {}

                def respond(payload):
                    calls.append(payload)
                    self.assertIn(goal, payload["messages"][-1]["content"])
                    if len(calls) < 3:
                        proposal = {"design": "Record entries", "browser": {
                            "actions": [["click", "#add"], ["expect_text_exact", "#count", "1"]],
                        }}
                    else:
                        self.assertIn("Each scenario performs ONE operation", payload["messages"][0]["content"])
                        proposal = {"design": "Record entries", "scenarios": [
                            {"fields": fields, "button": "#add", "result": "#count",
                             "after": "1", "also": assert_text},
                        ]}
                    return httpx.Response(200, json=native(payload["model"], json.dumps(proposal)))

                broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
                runner = EngineeringRun(broker, make_gateway(respond), AgentRegistry.load())
                budget, emit = RunBudget(), lambda *_: None
                plan = await runner.prepare(goal, [], "engineering", budget, emit, strength="medium")
                result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                                   budget=budget, project="fixture", run_id="fixture", emit=emit)
                actions = result["design"]["browser"]["actions"]
                self.assertEqual(actions[bool(fields)], {"type": "click_expect_change", "selector": "#add",
                                                        "result_selector": "#count", "text": "1"})
                if fields:
                    self.assertEqual(actions[0], {"type": "fill", "selector": "#item", "text": "Jacket"})
                    self.assertEqual(actions[-1], {"type": "expect_text_exact", "selector": "#first_item",
                                                   "text": "Jacket"})
                self.assertEqual(len(calls), 3)

    async def test_form_scenario_conflict_can_be_corrected_within_the_original_attempt_limit(self):
        goal = "Build an interactive lookup form. Enter a reference and show it in the confirmation."
        calls = []

        def respond(payload):
            calls.append(payload)
            if len(calls) == 1:
                proposal = {"design": "Look up references", "browser": {
                    "actions": [["fill", "#ref", "X42"], ["click", "#find"],
                                ["expect_text_exact", "#output", "X42"]],
                }}
            else:
                self.assertIn("scenarios", payload["format"]["required"])
                if len(calls) == 3:
                    self.assertIn("including any submitted text", payload["messages"][0]["content"])
                    properties = payload["format"]["properties"]["scenarios"]["items"]["properties"]
                    self.assertNotIn("also", properties)
                    self.assertEqual(properties["button"]["enum"], ["#find"])
                    self.assertEqual(properties["result"]["enum"], ["#output"])
                    retry = json.loads(payload["messages"][-1]["content"])
                    self.assertEqual(retry["requirements"], goal)
                    conflict = retry["rejected_scenario"]
                    self.assertEqual(conflict["after"], "Found")
                    self.assertEqual(conflict["also"], {"#output": "X42"})
                proposal = {"design": "Look up references", "scenarios": [
                    {"fields": {"#ref": reference}, "button": "#find", "result": "#output",
                     "after": "Found" if len(calls) == 2 else f"Found {reference}",
                     "also": {"#output": reference} if len(calls) == 2 else {}}
                    for reference in ("X42", "M17")
                ]}
            return httpx.Response(200, json=native(payload["model"], json.dumps(proposal)))

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, make_gateway(respond), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit, strength="medium")
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        actions = result["design"]["browser"]["actions"]
        self.assertEqual([action["text"] for action in actions if action["type"] == "click_expect_change"],
                         ["Found X42", "Found M17"])
        self.assertEqual(len(calls), 3)

    async def test_scenario_keeps_a_single_control_caption_from_the_current_request(self):
        goal = "Build an interactive converter. Enter a value and click Convert."

        def respond(payload):
            scenario = "scenarios" in payload["format"]["required"]
            proposal = ({"design": "Convert values", "scenarios": [
                {"fields": {"#value": "23"}, "button": "#apply", "result": "#result", "after": "46"},
            ]} if scenario else {"design": "Convert values", "browser": {
                "actions": [["fill", "#value", "23"], ["click_expect_change", "#apply", "#result", "46"]],
            }})
            return httpx.Response(200, json=native(payload["model"], json.dumps(proposal)))

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, make_gateway(respond), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit, strength="medium")
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        self.assertEqual(result["design"]["browser"]["actions"][1],
                         {"type": "expect_text_exact", "selector": "#apply", "text": "Convert"})

    def test_scenario_deduplicates_the_same_exact_result_without_losing_other_checks(self):
        scenario = {"button": "#apply", "result": "#count", "after": "1",
                    "also": {"#count": "1", "#label": "Added"}}
        proposal = _scenario_browser_proposal({"design": "Record entries", "scenarios": [scenario]})
        self.assertEqual(proposal["browser"]["actions"], [
            ["click_expect_change", "#apply", "#count", "1"], ["expect_text_exact", "#label", "Added"],
        ])

    def test_scenario_instantiates_only_a_grounded_input_placeholder(self):
        scenario = {"fields": {"#entry": "Copper tape"}, "button": "#add", "result": "#message",
                    "after": "Added [Item]", "also": {"#added_item": "Copper tape"}}
        raw = {"design": "Report the added item", "scenarios": [scenario]}
        self.assertEqual(_scenario_browser_proposal(raw)["browser"]["actions"][1][-1], "Added Copper tape")
        self.assertEqual(_scenario_browser_proposal(raw, "Display the literal [Item]")["browser"]["actions"][1][-1],
                         "Added [Item]")
        scenario["also"] = {"#message_copy": "Added Copper tape"}
        self.assertEqual(_scenario_browser_proposal(raw)["browser"]["actions"][1][-1], "Added Copper tape")
        scenario["after"] = "Receipt: Added [Item]"
        self.assertEqual(_scenario_browser_proposal(raw)["browser"]["actions"][1][-1], "Receipt: Added Copper tape")
        scenario["after"] = "Added [Item]"
        scenario["also"] = {"#message": "Added [Item]", "#added_item": "Copper tape"}
        self.assertEqual(_scenario_browser_proposal(raw)["browser"]["actions"][1][-1], "Added Copper tape")
        scenario["also"] = {"#added_item": "Other text"}
        self.assertEqual(_scenario_browser_proposal(raw)["browser"]["actions"][1][-1], "Added [Item]")
        scenario["after"] = "#entry"
        self.assertEqual(_scenario_browser_proposal(raw)["browser"]["actions"][1][-1], "Copper tape")
        self.assertEqual(_scenario_browser_proposal(raw, "Display the literal #entry")["browser"]["actions"][1][-1],
                         "#entry")

    def test_saved_list_scenarios_replay_each_independently_submitted_row(self):
        goal = ("Build a guest book. Show each saved name in a list. "
                "Keep saved names after refreshing the page.")
        draft = {"design": "Guest list", "scenarios": [
            {"fields": {"#name": "Mira"}, "button": "#add", "result": "#names", "after": "#name"},
            {"fields": {"#name": "Noa"}, "button": "#add", "result": "#names", "after": "Noa"},
        ]}
        actions = _scenario_browser_proposal(draft, goal)["browser"]["actions"]
        self.assertEqual(actions[-3:], [
            ["navigate", "/"],
            ["expect_text_exact", "#names > li:nth-of-type(1)", "Mira"],
            ["expect_text_exact", "#names > li:nth-of-type(2)", "Noa"],
        ])
        draft["scenarios"][0]["after"] = "Name recorded"
        grounded = _scenario_browser_proposal(draft, goal)["browser"]["actions"]
        self.assertEqual(grounded[-3:], actions[-3:])
        literal = _scenario_browser_proposal(draft, goal + " Use #names as the result.")["browser"]["actions"]
        self.assertEqual(literal[1], ["click_expect_change", "#add", "#names", "Name recorded"])
        sorted_result = _scenario_browser_proposal(draft, goal + " Sort the names alphabetically.")
        self.assertEqual(sorted_result["browser"]["actions"], literal)

    def test_accumulation_keeps_first_interaction_and_checks_distinct_retained_values(self):
        from orchestration.browser_list import retained_submission
        actions = [{"selector": "#title", "type": "fill", "text": "Orange"},
                   {"selector": "#insert", "type": "click_expect_change", "result_selector": "#shelf",
                    "text": "Orange"}]
        goal = "Add each book to the list #shelf and show the counter in #size starting at zero."
        proof = retained_submission(goal, actions, limit=12)
        self.assertEqual(proof[:2], actions)
        self.assertEqual([a["text"] for a in proof if a["selector"] == "#size"], ["1", "2"])
        first, other = [a["text"] for a in proof if a["type"] == "fill"]
        self.assertNotEqual(first, other)
        self.assertEqual([a["text"] for a in proof if a["selector"] == "#shelf"], [first, other])
        for brief in ("Show each book independently.", goal + " Click once.", "Do not append more titles.",
                      goal + " No additional interactions.", goal + " Use only this sequence."):
            self.assertIs(retained_submission(brief, actions, limit=12), actions)
        self.assertIs(retained_submission(goal, actions, limit=6), actions)
        self.assertIs(retained_submission(goal, proof, limit=24), proof)
        echo = [actions[0], dict(actions[1], result_selector="#latest")]
        self.assertIs(retained_submission(goal + " Mirror the newest addition in #latest.", echo, limit=12), echo)
        leaf = [actions[0], dict(actions[1], result_selector="#shelf > :last-child")]
        self.assertIs(retained_submission(goal, leaf, limit=12), leaf)

    def test_corroboration_preserves_and_rechecks_the_original_operator_sequence(self):
        from orchestration.browser_list import corroborate_append
        from orchestration.engineering import _check_browser_behavior, _operator_browser_actions
        goal = ('Append each entry to the list #notes and keep previous items. '
                'Fill #entry with "Field trip", click #keep, and expect "Field trip" in #notes.')
        expected = _operator_browser_actions(goal)
        self.assertEqual(len(expected), 3)
        plan = {"browser": {"server": "static", "actions": [expected[0],
            {"type": "click_expect_change", "selector": "#keep", "result_selector": "#notes", "text": "Field trip"}]}}
        _check_browser_behavior(goal, plan["browser"], expected)
        probes = corroborate_append(goal, plan, limit=12)
        self.assertEqual(probes["browser"]["actions"][:2], plan["browser"]["actions"])
        self.assertGreater(len(probes["browser"]["actions"]), 2)
        self.assertEqual(probes, corroborate_append(goal, plan, limit=12))
        with self.assertRaises(InvalidReport):
            _check_browser_behavior(goal, probes["browser"], expected)
        service = {"browser": dict(plan["browser"], server="python")}
        self.assertIs(corroborate_append(goal, service, limit=12), service)

    async def test_fresh_append_request_builds_its_checks_without_a_model_draft(self):
        async def unexpected(**_kwargs):
            raise AssertionError("A complete append-only request should use the direct plan")

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=unexpected), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        goal = "Build a packing list where users can enter items and add them to the list and show the item count."
        plan = await runner.prepare(goal, [], "engineering", budget, emit, strength="medium")
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        actions = result["design"]["browser"]["actions"]
        self.assertEqual([step["text"] for step in actions if step["type"] == "click_expect_change"], ["1", "2", "3"])
        self.assertEqual(actions[-2:], [actions[2], actions[5]])
        self.assertIsNone(simple_append_plan(goal + " Add a way to move entries."))
        self.assertIsNone(simple_append_plan(goal + " Use #count as the output."))

    async def test_fresh_counter_checks_initial_score_increment_and_reset_without_a_model_draft(self):
        async def unexpected(**_kwargs):
            raise AssertionError("The complete counter brief should use its direct plan")

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=unexpected), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        goal = "Build an interactive score counter with Increase and Reset buttons. Start at zero."
        plan = await runner.prepare(goal, [], "engineering", budget, emit, strength="medium")
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        steps = result["design"]["browser"]["actions"]
        self.assertEqual(steps[0], {"type": "expect_text_exact", "selector": "#count", "text": "0"})
        self.assertEqual([(action["selector"], action["text"]) for action in steps
                          if action["type"] == "click_expect_change"],
                         [("#increment", "1"), ("#increment", "2"), ("#reset", "0"), ("#increment", "1")])
        self.assertNotIn("fill", {action["type"] for action in steps})
        self.assertIsNone(simple_counter_plan(goal + " Add an input for the step."))
        self.assertIsNone(simple_counter_plan(goal.replace("zero", "five")))

    async def test_fresh_heading_server_checks_the_requested_text_without_inventing_controls(self):
        async def unexpected(**_kwargs):
            raise AssertionError("The literal heading does not require a model-authored plan")

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=unexpected), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        for runtime, entry in [("Python", "server.py"), ("Node.js", "server.js")]:
            goal = f'Build a {runtime} web server that displays a web page with the heading "Salt and light".'
            plan = await runner.prepare(goal, [], "engineering", budget, emit, strength="medium")
            result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                               budget=budget, project="fixture", run_id="fixture", emit=emit)
            self.assertEqual(result["design"]["source_files"], [entry])
            self.assertEqual(result["design"]["browser"]["actions"], [
                {"type": "expect_text_exact", "selector": "h1", "text": "Salt and light"},
            ])
            notes = runner._system_notes({"design": result["design"], "requirements": goal})
            self.assertNotIn("RELAY_SERVICE_STATE", notes)
        self.assertIsNone(server_heading_plan(goal + " Add a button that changes the theme."))
        self.assertIsNone(server_heading_plan("Build a Python web server that renders a page with a heading "
                                              "Hello and a form"))

    async def test_fresh_server_form_checks_separate_submissions_and_the_reloaded_records(self):
        async def generate(**_kwargs):
            raise AssertionError("The complete form should compile without a model call")

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        for goal, entry, caption, values in [
            ("Build a guestbook web app using a Python HTTP server. Visitors enter their name and a message, "
             "click Sign, and see the new entry. The server must retain entries after the page reloads.",
             "server.py", "Sign", ["Zohar: Morning delivery", "Alon: Evening collection"]),
            ("Build a notes board with a Node.js web server. Enter a note, click Save, and show the new note. "
             "Keep it visible after reload.",
             "server.js", "Save", ["Morning delivery", "Evening collection"]),
        ]:
            plan = await runner.prepare(goal, [], "engineering", budget, emit, strength="medium")
            result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                               budget=budget, project="fixture", run_id="fixture", emit=emit)
            self.assertEqual(result["design"]["source_files"], [entry])
            actions = result["design"]["browser"]["actions"]
            self.assertEqual(actions[0], {"type": "expect_text_exact", "selector": "#entries", "text": ""})
            self.assertEqual([row["text"] for row in actions if row["type"] == "click_expect_change"], values)
            self.assertEqual([row["text"] for row in actions if row.get("selector") == "#submit"
                              and row["type"] == "expect_text_exact"], [caption, caption])
            self.assertEqual(actions[-3]["type"], "navigate")
            self.assertEqual([row["text"] for row in actions[-2:]], values)
            source = await runner.execute_step(plan.nodes[1], plan=plan, goal=goal, context=[], prior={"design": result},
                                               budget=budget, project="fixture", run_id="fixture", emit=emit)
            self.assertEqual([row["path"] for row in source["edits"]], [entry])
            self.assertEqual(source["source_method"], "server_form_compiler")
            content = source["edits"][0]["content"]
            self.assertIn(f'<button id="submit" type="submit">{caption}</button>', content.replace('\\"', '"'))
            self.assertTrue(all(value not in content for value in values))
            self.assertIsNone(parse_server_append_form(goal + " Add editing and deletion."))
            self.assertIsNone(parse_server_append_form(goal + " Preserve entries after a server restart."))

    async def test_long_browser_request_grounds_multiple_named_buttons_without_changing_the_results(self):
        async def generate(**kwargs):
            request = json.loads(kwargs["prompt"])
            self.assertEqual(request["required_control_labels"], ["Basic", "Plus"])
            self.assertIn("actions", kwargs["response_schema"]["properties"]["browser"]["properties"])
            proposal = {"design": "Show the current plan", "browser": {"actions": [
                ["expect_text_exact", "#summary", "No plan selected"],
                ["click_expect_change", "#basic", "#summary", "Basic $8"],
                ["click", "#plus"], ["expect_text_exact", "#summary", "Plus $15"],
            ]}}
            return SimpleNamespace(text=json.dumps(proposal), provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        goal = ("Build an interactive browser app for choosing a monthly subscription. Show Basic and Plus plans "
                "at $8 and $15. Click Basic or click Plus to show its name and monthly price in the summary. "
                "Start with no plan selected. Use a responsive layout.")
        plan = await runner.prepare(goal, [], "engineering", budget, emit, strength="medium")
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        self.assertEqual([row["text"] for row in result["design"]["browser"]["actions"]],
                         ["No plan selected", "Basic", "Basic $8", "Plus", "Plus $15"])

    async def test_compiled_choices_and_flashcards_use_the_same_verified_content(self):
        texts = [
            {"question": "How many beats are in a measure of 3/4?", "answer": "Three"},
            {"question": "What lowers a note by one semitone?", "answer": "A flat"},
            {"question": "What is the opposite of forte?", "answer": "Piano"},
        ]
        calls = []

        async def generate(**kwargs):
            calls.append(json.loads(kwargs["prompt"]))
            self.assertIn("cards", kwargs["response_schema"]["required"])
            return SimpleNamespace(text=json.dumps({"cards": texts}), provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        for goal, method, first, last in (
            ("Build an interactive browser app to choose a monthly plan. Show Solo and Team plans at €7 "
             "and €18. Click Solo or click Team to display its name and monthly price in the summary. "
             "Start with no plan selected.", "monthly_choice_compiler", "No plan selected", "Solo — €7 per month"),
            ("Build an interactive flashcard web app with three cards about music theory. Start with a question, "
             "click Flip to reveal its answer, click Next to show the next question, and click Previous to "
             "return to the previous question.", "flashcard_compiler", texts[0]["question"], texts[1]["question"]),
        ):
            plan = await runner.prepare(goal, [], "engineering", budget, emit)
            result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                               budget=budget, project="fixture", run_id="fixture", emit=emit)
            actions = result["design"]["browser"]["actions"]
            self.assertEqual((actions[0]["text"], actions[-1]["text"]), (first, last))
            source = await runner.execute_step(plan.nodes[1], plan=plan, goal=goal, context=[], prior={"design": result},
                                               budget=budget, project="fixture", run_id="fixture", emit=emit)
            self.assertEqual(source["source_method"], method)
            self.assertEqual({row["path"] for row in source["edits"]}, {"index.html", "app.js", "app.css"})
            content = "".join(row["content"] for row in source["edits"])
            self.assertIn(first, content)
            if method == "flashcard_compiler":
                self.assertTrue(all(row["answer"] in content for row in texts))
                self.assertIsNone(parse_flashcards(goal + " Add editing and shuffle."))
            else:
                self.assertIn("€18", content)
                self.assertIsNone(parse_monthly_choice(goal + " Add checkout."))
        self.assertEqual(calls, [{"topic": "music theory", "count": 3}])

    def test_literal_background_revision_keeps_old_interactions_and_checks_the_new_color(self):
        from orchestration.browser_revision_edits import edit_background

        runner = EngineeringRun(None, None, AgentRegistry.load())
        action = {"type": "expect_text_exact", "selector": "#result", "text": "Ready"}
        workspace = {"files": [{"path": "index.html"}, {"path": "theme.css"}],
                     "verification": {"browser": dict(BROWSER, actions=[action])}}
        goal = "In the same app, change the background to pale gold. Keep everything else unchanged."
        checked, previous_color = runner._literal_background_revision(goal, workspace)
        self.assertIsNone(previous_color)
        css = "body { margin: 0 }\n@media (prefers-color-scheme: dark) { html { color: white } }"
        amended = edit_background(css, "#eee8aa")
        self.assertTrue(amended.startswith(css))
        self.assertTrue(amended.endswith("html { background-color: #eee8aa; color: #071a3a; }\n"))
        self.assertIn("color: #ffffff", edit_background(css, "#071a3a"))
        self.assertEqual(checked["source_files"], ["theme.css"])
        self.assertEqual(checked["browser"]["actions"], [
            action, {"type": "expect_background_color", "selector": "html", "color": "#eee8aa"},
        ])
        saved = {**workspace, "verification": {"browser": checked["browser"]}}
        updated, previous_color = runner._literal_background_revision(
            "Give this app a lavender page background. Keep everything else unchanged.", saved,
        )
        self.assertEqual(previous_color, "#eee8aa")
        self.assertEqual(updated["browser"]["actions"], [
            action, {"type": "expect_background_color", "selector": "html", "color": "#e6e6fa"},
        ])
        self.assertEqual(edit_background(amended, "#e6e6fa", previous_color), edit_background(css, "#e6e6fa"))
        self.assertIsNone(runner._literal_background_revision(goal + " Add a new view.", workspace))
        self.assertIsNone(runner._literal_background_revision(
            goal, {**workspace, "files": [*workspace["files"], {"path": "other.css"}]},
        ))

    async def test_compact_revision_plan_keeps_prior_checks_and_binds_reasonable_edit_scope(self):
        prior = {"type": "click_expect_change", "selector": "#add", "result_selector": "#count", "text": "1"}
        workspace = {"files": [{"path": "index.html"}, {"path": "style.css"}],
                     "verification": {"browser": dict(BROWSER, actions=[prior])}}
        proposal = {"design": "Use a gold background", "source_files": ["style.css"],
                    "checks": [["expect_background_color", "html", "#eee8aa"]]}

        async def propose(*args, validate, **kwargs):
            self.assertNotIn("previous_verification", args[2])
            self.assertIn("#count", args[2]["retained_selectors"])
            with self.assertRaisesRegex(InvalidReport, "supplied paths"):
                validate({**proposal, "source_files": ["other.css"]})
            with self.assertRaisesRegex(InvalidReport, "observable result"):
                validate({**proposal, "checks": [["click", "#add"]]})
            return validate(proposal)

        runner = EngineeringRun(None, None, AgentRegistry.load())
        runner._model = propose
        plan = await runner._compact_static_revision(
            None, "Change the app background to pale gold", workspace, RunBudget(), lambda *_: None,
        )
        self.assertEqual(plan["source_files"], ["style.css"])
        self.assertEqual(plan["browser"]["actions"], [
            prior, {"type": "expect_background_color", "selector": "html", "color": "#eee8aa"},
        ])
        self.assertEqual(workspace["verification"]["browser"]["actions"], [prior])

    async def test_revision_preserves_explicit_no_op_after_a_proven_control_change(self):
        goal = ('Add a button named "Seal" to the existing page. A click changes Draft to Sealed. '
                'A second click leaves it Sealed.')
        initial = {"type": "expect_text_exact", "selector": "#state", "text": "Draft"}
        browser = dict(BROWSER, actions=[initial])
        workspace = {"files": [{"path": "index.html"}, {"path": "app.js"}],
                     "verification": {"browser": browser, "browser_replays": [browser]}}
        saved = json.dumps(workspace)
        proposal = {"design": "Add a one-way status control", "source_files": ["app.js"], "checks": [
            ["expect_text_exact", "#state", "Draft"],
            ["click", "#seal"], ["expect_text_exact", "#state", "Sealed"],
            ["expect_text_exact", "#seal", "Seal"],
            ["click", "#seal"], ["expect_text_exact", "#state", "Sealed"],
        ]}

        async def generate(**kwargs):
            return SimpleNamespace(text=json.dumps(proposal), provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        runner = EngineeringRun(SimpleNamespace(call=AsyncMock(return_value=workspace)),
                                SimpleNamespace(generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit,
                                           conversation="a" * 32, revision="b" * 32)
        self.assertTrue(result["design"]["replay_previous_browser"])
        self.assertEqual(json.dumps(workspace), saved)
        caption = {"type": "expect_text_exact", "selector": "#seal", "text": "Seal"}
        actions = result["design"]["browser"]["actions"]
        self.assertEqual(sum(row["type"] == "click_expect_change" for row in actions), 1)
        self.assertEqual(actions, [
            initial, caption,
            {"type": "click_expect_change", "selector": "#seal", "result_selector": "#state", "text": "Sealed"},
            caption, {"type": "click", "selector": "#seal"},
            {"type": "expect_text_exact", "selector": "#state", "text": "Sealed"},
        ])
        # An unchanged state alone cannot certify the requested control.
        proposal["checks"] = [["expect_text_exact", "#state", "Draft"],
                              ["click", "#seal"], ["expect_text_exact", "#state", "Draft"]]

        async def validate_once(*args, validate, **kwargs):
            return validate(proposal)

        runner._model = validate_once
        with self.assertRaisesRegex(InvalidReport, "observable result change"):
            await runner._compact_static_revision(plan.nodes[0], goal, workspace, RunBudget(), emit, separate=True)

    def test_followup_context_compresses_prior_actions_without_losing_the_contract(self):
        from orchestration.engineering import _design_actions

        actions = [
            {"type": "fill", "selector": "#name", "text": "Rae"},
            {"type": "click_expect_change", "selector": "#save", "result_selector": "#status", "text": "Saved"},
            {"type": "expect_font_size", "selector": "h1", "pixels": 24},
        ]
        saved = {"browser": {"server": "static", "entry": ".", "actions": actions}, "build_outputs": []}
        context = EngineeringRun._compact_payload({"requirements": "Update the color palette",
                                                   "previous_verification": saved})
        browser = context["previous_verification"]["browser"]
        self.assertLess(len(json.dumps(browser["actions"])), len(json.dumps(actions)))
        self.assertEqual(_design_actions(browser["actions"]), actions)
        self.assertEqual(saved["browser"]["actions"], actions)

    async def test_literal_heading_followup_replays_prior_browser_plan_with_one_extra_check(self):
        from hashlib import sha256
        from orchestration.browser_revision_edits import edit_heading, heading_change

        page = "<title>Kitchen tools</title><h1 id='title'>Kitchen tools</h1>"
        fingerprint = sha256(page.encode()).hexdigest()
        goal = "In the same app, change the visible main heading from Kitchen tools to Pantry tools. Keep everything else unchanged."
        action = {"type": "click_expect_change", "selector": "#add", "result_selector": "#count", "text": "1"}
        previous = {"browser": dict(BROWSER, actions=[action]), "source_files": ["index.html", "app.js"],
                    "build_outputs": []}
        workspace = {"base": "b" * 64, "files": [{"path": "index.html", "sha256": fingerprint}],
                     "verification": previous}
        broker = SimpleNamespace(call=AsyncMock(return_value={"files": [{"path": "index.html", "content": page}]}))
        runner = EngineeringRun(broker, None, AgentRegistry.load())

        plan, edit = await runner._heading_edit("fixture", {"conversation": "chat", "revision": "v1"}, workspace, goal)
        self.assertEqual(plan["browser"]["actions"], [action, {
            "type": "expect_text_exact", "selector": "h1", "text": "Pantry tools",
        }])
        self.assertEqual(edit["content"], "<title>Kitchen tools</title><h1 id='title'>Pantry tools</h1>")
        self.assertEqual(edit["expected_sha256"], fingerprint)
        self.assertIsNone(edit_heading("<!-- <h1>Kitchen tools</h1> -->", "Kitchen tools", "Pantry tools"))
        self.assertIsNone(edit_heading(page + "<h1>Other</h1>", "Kitchen tools", "Pantry tools"))
        self.assertIsNone(heading_change(goal + " Add a footer."))
        self.assertIsNone(await runner._heading_edit("fixture", {"conversation": "chat"}, workspace, goal))

    async def test_literal_hebrew_footer_followup_retains_all_existing_checks(self):
        from orchestration.browser_revision_edits import append_footer, footer_addition

        page = '<html lang="he" dir="rtl"><body><main><h1>שוק הגינה</h1></main></body></html>'
        goal = ('באותו עמוד, הוסף כותרת תחתונה עם הטקסט "להתראות בשוק ביום חמישי". '
                'שמור על הכותרות, התוכן וכיוון העברית הקיימים.')
        checks = [{"type": "expect_text_exact", "selector": "h1", "text": "שוק הגינה"},
                  {"type": "expect_direction", "selector": "body", "direction": "rtl"}]
        fingerprint = digest(page.encode())
        workspace = {"base": "b" * 64, "files": [{"path": "index.html", "sha256": fingerprint}],
                     "verification": {"browser": dict(BROWSER, actions=checks), "build_outputs": []}}
        broker = SimpleNamespace(call=AsyncMock(return_value={"files": [{"path": "index.html", "content": page}]}))
        runner = EngineeringRun(broker, None, AgentRegistry.load())
        plan, edit = await runner._footer_edit("fixture", {"conversation": "chat", "revision": "v1"}, workspace, goal)
        self.assertEqual(plan["browser"]["actions"], [*checks, {
            "type": "expect_text_exact", "selector": "body > footer", "text": "להתראות בשוק ביום חמישי",
        }])
        self.assertEqual(edit["content"], page.replace("</body>", "\n<footer>להתראות בשוק ביום חמישי</footer>\n</body>"))
        self.assertEqual(edit["expected_sha256"], fingerprint)
        self.assertIsNone(footer_addition(goal + " שנה את הכותרת."))
        self.assertIsNone(append_footer(edit["content"], "Another footer"))

    def test_categorized_price_plan_keeps_exact_cents_and_untouched_category(self):
        from orchestration.browser_entry_totals import parse_entry_totals

        goal = ("Build an interactive browser app for a studio materials budget. "
                "Enter a material name and a cost, choose Paper or Ink, and click Record. "
                "Show each material with its cost and show a separate total for each category.")
        brief = parse_entry_totals(goal)
        checked = EngineeringRun._check_delivery_design(
            Design.model_validate(brief.browser_plan()).model_dump(), goal, require_state=False,
            manifest=(), entry=None, compact_browser=True,
        )
        actions = checked["browser"]["actions"]
        self.assertEqual([a["text"] for a in actions if a.get("selector") == "#category"], ["1", "2", "1"])
        self.assertEqual([(a["result_selector"], a["text"]) for a in actions if a["type"] == "click_expect_change"],
                         [("#total-1", "1.25"), ("#total-2", "3.20"), ("#total-1", "4.00")])
        self.assertEqual(actions[-2]["text"], "3.20")
        self.assertIn('option value="2">Ink', brief.source()["index.html"])
        self.assertIsNone(parse_entry_totals(goal.replace("Paper or Ink", "Paper or Paper")))
        self.assertIsNone(parse_entry_totals(goal + " Include a monthly graph."))

    def test_numeric_entries_rerun_the_accumulated_total_and_keep_the_first_pair(self):
        from orchestration.browser_entry_totals import parse_entry_totals

        goal = ("Create an interactive browser app for tracking reading pages. "
                "Enter a book name and a number of pages, and click Save. "
                "Show each book and its pages in the list, and show the total pages.")
        brief = parse_entry_totals(goal)
        checked = EngineeringRun._check_delivery_design(
            Design.model_validate(brief.browser_plan()).model_dump(), goal, require_state=False,
            manifest=(), entry=None, compact_browser=True,
        )
        actions = checked["browser"]["actions"]
        self.assertEqual([row["text"] for row in actions if row.get("result_selector") == "#total"], ["17", "41"])
        self.assertEqual([row["text"] for row in actions[-2:]], ["First entry", "17"])
        self.assertIn("Pages", brief.source()["index.html"])
        self.assertIsNone(parse_entry_totals(goal.replace("its pages", "its minutes")))
        self.assertIsNone(parse_entry_totals(goal + " Let me change previous entries."))

    def test_named_choice_requires_each_value_to_be_selected_before_submission(self):
        from orchestration.browser_selections import choice_preview_script, choice_source_contract, ground_named_choice_scenarios

        goal = ("Build an interactive browser app for a sign preview. Enter a title, choose Small or Wide, "
                "then click Preview. Show the title and chosen size. Start with no preview.")
        raw = {"design": "Preview a sign", "scenarios": [
            {"button": "#Preview", "result": "#title", "after": name,
             "fields": {"#name": name}, "also": {"#size": size}}
            for name, size in (("Studio", "Small"), ("Workshop", "Wide"))
        ]}

        def check(proposal):
            return EngineeringRun._check_delivery_design(
                Design.model_validate(_scenario_browser_proposal(
                    proposal, goal, control_labels={"Preview"},
                )).model_dump(), goal, require_state=False, manifest=(), entry=None, compact_browser=True,
            )

        malformed = {**raw, "scenarios": [{**raw["scenarios"][0], "button": []}, raw["scenarios"][1]]}
        self.assertIs(ground_named_choice_scenarios(malformed, goal), malformed)
        self.assertIs(ground_named_choice_scenarios(raw, goal.replace("Small or Wide", "Small or Small")), raw)
        with self.assertRaisesRegex(InvalidReport, "each requested option"):
            check(raw)
        grounded = ground_named_choice_scenarios(raw, goal)
        fragments = {"design": raw["design"], "scenarios": [
            {"button": "#Preview", "result": result, "after": value,
             "fields": {field: value}, "also": {result: value}}
            for field, value, result in (
                ("#name", "Studio", "#title"), ("#width", "Wide", "#size"),
                ("#name", "Workshop", "#title"), ("#width", "Small", "#size"),
            )
        ]}
        from_fragments = check(ground_named_choice_scenarios(fragments, goal))
        self.assertEqual(choice_source_contract(from_fragments["browser"]["actions"])["select_values"],
                         {"select#width": ["small", "wide"]})
        result = check(grounded)
        self.assertEqual([(action["selector"], action["text"]) for action in result["browser"]["actions"]
                          if action.get("selector") == "select#choice"], [
            ("select#choice", "small"), ("select#choice", "wide"), ("select#choice", "small"),
        ])
        self.assertEqual(result["browser"]["actions"][0]["text"], "")
        self.assertEqual(choice_source_contract(result["browser"]["actions"]), {
            "initial_text": {"#size": ""},
            "select_values": {"select#choice": ["small", "wide"]},
            "input_selectors": ["#name"], "submit_buttons": ["#preview"], "text_outputs": ["#size", "#title"],
        })
        script = choice_preview_script(goal, result["browser"]["actions"])
        self.assertIn('document.querySelector("select#choice")', script)
        self.assertIn("choice.selectedOptions[0]", script)
        self.assertIsNone(choice_preview_script(goal + " Also draw an image.", result["browser"]["actions"]))
        second = grounded["scenarios"][1]["fields"]
        self.assertEqual(second["#name"], "Studio")
        second["#name"] = "Reading room"
        with self.assertRaisesRegex(InvalidReport, "each requested option"):
            check(grounded)

    def test_model_scenario_can_assert_an_indexed_cell_within_a_row(self):
        scenario = {"design": "Append a record", "scenarios": [
            {"button": "#save", "result": "#total", "after": "7",
             "fields": {"#title": "Maps", "#amount": "7"}, "also": {"#rows > :nth-child(1) > :nth-child(2)": "7"}},
        ]}
        actions = _scenario_browser_proposal(scenario)["browser"]["actions"]
        self.assertEqual(actions[-1], ["expect_text_exact", "#rows > :nth-child(1) > :nth-child(2)", "7"])
        scenario["scenarios"][0]["also"] = {"#rows > :nth-child(1) > :nth-child(2) > :nth-child(3)": "7"}
        with self.assertRaisesRegex(InvalidReport, "indexed selector"):
            _scenario_browser_proposal(scenario)

    def test_saved_entries_reload_contract_keeps_each_fields_exact_value(self):
        from execution.browser import observes_page_reload
        from orchestration.browser_saved_entries import parse_saved_entries

        goal = ("Build an interactive website for a travel journal. Let me save a trip name and its notes, "
                "and show both together in the trip list. Keep the saved trips after reloading the page.")
        brief = parse_saved_entries(goal)
        result = EngineeringRun._check_delivery_design(
            Design.model_validate(brief.browser_plan()).model_dump(), goal, require_state=False,
            manifest=(), entry=None, compact_browser=True,
        )
        actions = result["browser"]["actions"]
        reload_index = next(i for i, action in enumerate(actions) if action["type"] == "navigate")
        self.assertEqual([action["text"] for action in actions[reload_index + 1:]],
                         ["First trip", "Fresh notes", "Second trip", "Prepared notes"])
        self.assertTrue(observes_page_reload(result["browser"]))
        no_reload = {**result, "browser": {**result["browser"], "actions": actions[:reload_index]}}
        self.assertFalse(observes_page_reload(no_reload["browser"]))
        self.assertIsNone(parse_saved_entries(goal + " Add export to a spreadsheet."))

    def test_filtered_list_keeps_counter_and_checks_each_view(self):
        from orchestration.browser_markable_list import parse_filtered_list

        goal = ("Create an interactive web app for a weekly task board. Let me add a task name, "
                "filter between all tasks and open tasks, and mark a task as done. Show how many open tasks remain.")
        brief = parse_filtered_list(goal)
        checked = EngineeringRun._check_delivery_design(
            Design.model_validate(brief.browser_plan()).model_dump(), goal, require_state=False,
            manifest=(), entry=None, compact_browser=True,
        )
        actions = checked["browser"]["actions"]
        self.assertEqual([a["text"] for a in actions if a.get("selector") == "#packed-count"],
                         ["0", "2", "1", "1", "1"])
        filters = [a for a in actions if a["selector"] in {"#show-all", "#show-unmarked"}]
        self.assertEqual([a["text"] for a in filters], ["Second task", "First task"])
        self.assertIn("Open tasks", brief.source()["index.html"])
        self.assertIsNone(parse_filtered_list(goal + " Persist everything across reloads."))
        self.assertIsNone(parse_filtered_list(goal.replace("and open tasks", "and done tasks")))

    def test_font_size_recipe_preserves_requested_copy_and_verifies_rendered_changes(self):
        from orchestration.browser_font_size import parse_font_size_app

        goal = ("בנה אפליקציית אינטרנט אינטראקטיבית לשינוי גודל הטקסט. הצג את המילים בדיקת תצוגה. "
                "לחץ על כפתור הרחבה כדי להגדיל את הטקסט ולהציג את הגודל 28, "
                "ולחץ על כפתור צמצום כדי להקטין אותו ולהציג את הגודל 13.")
        brief = parse_font_size_app(goal)
        checked = EngineeringRun._check_delivery_design(
            Design.model_validate(brief.browser_plan()).model_dump(), goal, require_state=False,
            manifest=(), entry=None, compact_browser=True,
        )
        self.assertEqual([row["pixels"] for row in checked["browser"]["actions"]
                          if row["type"] == "expect_font_size"], [28, 13, 28])
        self.assertIn('lang="he" dir="rtl"', brief.source()["index.html"])
        self.assertIn("בדיקת תצוגה", brief.source()["index.html"])
        self.assertIsNone(parse_font_size_app(goal + " הוסף גם מחוון."))
        self.assertIsNone(parse_font_size_app(goal.replace("13", "36")))

    async def test_temperature_recipe_keeps_operator_examples_and_checks_unseen_input(self):
        async def unexpected(**_kwargs):
            raise AssertionError("A fully specified temperature converter needs no model call")

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=unexpected), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        for goal, results in (
            ("Build an interactive temperature converter web app. Enter a Celsius value, click Convert, and "
             "display the Fahrenheit value. Show 32 for 0, 212 for 100, and -40 for -40.",
             ["32", "212", "-40", "54.5"]),
            ("Create a temperature converter browser app. Enter a Fahrenheit value, click Calculate, and "
             "show the Celsius value. Show 0 for 32 and 100 for 212.",
             ["0", "100", "-10.83333333"]),
        ):
            plan = await runner.prepare(goal, [], "engineering", budget, emit)
            design = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                               budget=budget, project="fixture", run_id="fixture", emit=emit)
            actions = design["design"]["browser"]["actions"]
            self.assertEqual([row["text"] for row in actions if row["type"] == "click_expect_change"], results)
            source = await runner.execute_step(plan.nodes[1], plan=plan, goal=goal, context=[], prior={"design": design},
                                               budget=budget, project="fixture", run_id="fixture", emit=emit)
            self.assertEqual(source["source_method"], "temperature_compiler")
            self.assertEqual({row["path"] for row in source["edits"]}, {"index.html", "app.js", "app.css"})
            self.assertIsNone(parse_temperature_app(goal + " Add a history panel."))
        self.assertIsNone(parse_temperature_app(goal.replace("100 for 212", "101 for 212")))

    async def test_swatch_recipe_checks_rendered_color_and_selection_text(self):
        async def unexpected(**_kwargs):
            raise AssertionError("The fully specified swatch selection should compile directly")

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=unexpected), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        goal = ("Build an interactive palette browser app. Show two swatches, labeled Coral and Navy. "
                "Click Coral to show Coral selected, and click Navy to show Navy selected. "
                "Show the selection as text and color. Start with no swatch selected.")
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        design = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        actions = design["design"]["browser"]["actions"]
        self.assertEqual([row["color"] for row in actions if row["type"] == "expect_background_color"],
                         ["#ff7f50", "#000080", "#ff7f50"])
        self.assertEqual([row["text"] for row in actions if row["type"] == "click_expect_change"],
                         ["Coral selected", "Navy selected", "Coral selected"])
        source = await runner.execute_step(plan.nodes[1], plan=plan, goal=goal, context=[], prior={"design": design},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        self.assertEqual(source["source_method"], "swatch_choice_compiler")
        self.assertIsNone(parse_swatch_choice(goal + " Add editing controls."))
        self.assertIsNone(parse_swatch_choice(goal.replace("show Navy selected", "show Coral selected")))

    async def test_markable_list_recipe_checks_isolated_row_changes_and_totals(self):
        async def unexpected(**_kwargs):
            raise AssertionError("A complete append-and-mark list compiles directly")

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=unexpected), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        goal = ("Create a reading checklist browser app. Enter a new book and click Add to add it to the list. "
                "Each book has its own Read button that marks only that book as read. Show how many books are read "
                "and keep both books visible when one is marked read. Start with an empty list.")
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        design = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        actions = design["design"]["browser"]["actions"]
        self.assertEqual([row["text"] for row in actions if row["selector"] == "#packed-count"], ["0", "1", "2"])
        first_mark = next(i for i, row in enumerate(actions) if row["type"] == "click_expect_change"
                          and row["selector"] == "#items > li:nth-child(1) .mark")
        self.assertEqual(actions[first_mark]["result_selector"], "#items > li:nth-child(1) .item-status")
        self.assertEqual(actions[first_mark + 1]["text"], "Not read")
        self.assertEqual([row["text"] for row in actions[first_mark + 3:first_mark + 5]],
                         ["First book", "Second book"])
        source = await runner.execute_step(plan.nodes[1], plan=plan, goal=goal, context=[], prior={"design": design},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        self.assertEqual(source["source_method"], "markable_list_compiler")
        self.assertIsNone(parse_markable_list(goal + " Add editing and deletion."))
        self.assertIsNone(parse_markable_list(goal.replace("books are read", "books are deleted")))

    def test_scenarios_drop_only_redundant_model_fills_into_literal_named_buttons(self):
        proposal = {"design": "Choose an option", "scenarios": [
            {"button": "#coral", "result": "#summary", "after": "Coral selected",
             "fields": {"#coral": "Coral", "#navy": "Navy", "#note": "sample"}},
            {"button": "#navy", "result": "#summary", "after": "Navy selected",
             "fields": {"#navy": "Navy"}},
        ]}
        labels = ("Coral", "Navy")
        actions = _scenario_browser_proposal(proposal, control_labels=labels)["browser"]["actions"]
        self.assertEqual([action for action in actions if action[0] == "fill"], [["fill", "#note", "sample"]])
        with self.assertRaisesRegex(InvalidReport, "separate"):
            _scenario_browser_proposal(proposal, "Fill #coral explicitly", control_labels=labels)

    def test_scenario_collapses_duplicate_text_child_without_discarding_requested_checks(self):
        cases = {"design": "Convert length", "scenarios": [
            {"button": "#convert", "result": "#output", "fields": {"#value": "1.25"}, "after": "125",
             "also": {"#output > text": "125", "#unit": "cm"}},
            {"button": "#convert", "result": "#output", "fields": {"#value": "0"}, "after": "0",
             "also": {"#output > text": "0"}},
        ]}
        actions = _scenario_browser_proposal(cases, control_labels={"Convert"})["browser"]["actions"]
        self.assertIn(["click_expect_change", "#convert", "#output", "125"], actions)
        self.assertIn(["expect_text_exact", "#unit", "cm"], actions)
        self.assertTrue(all("#output > text" not in action for action in actions))
        with self.assertRaises(InvalidReport):
            _scenario_browser_proposal(cases, "Check #output > text explicitly.")
        cases["scenarios"][1]["also"]["#output > text"] = "100"
        with self.assertRaises(InvalidReport):
            _scenario_browser_proposal(cases)

    def test_explicit_unselected_start_cannot_use_a_recorded_choice_as_its_baseline(self):
        goal = ("Build an interactive browser page for recording a vote. Click Yes to show Yes recorded, "
                "and click No to show No recorded. Start with no vote recorded.")
        actions = [
            ["expect_text_exact", "#summary", "No recorded"],
            ["expect_text_exact", "#yes", "Yes"], ["click_expect_change", "#yes", "#summary", "Yes recorded"],
            ["expect_text_exact", "#no", "No"], ["click_expect_change", "#no", "#summary", "No recorded"],
        ]
        def check():
            proposal = Design.model_validate({"design": "Vote", "browser": {"actions": actions}}).model_dump()
            return EngineeringRun._check_delivery_design(proposal, goal, require_state=False,
                                                         manifest=(), entry=None, compact_browser=True)["browser"]["actions"]

        self.assertEqual(check()[0], {"type": "expect_text_exact", "selector": "#summary",
                                      "text": "No vote recorded"})
        actions[0][-1] = ""
        self.assertEqual(check()[0]["text"], "")

    async def test_long_static_split_generates_behavior_before_the_stylesheet(self):
        calls = []
        sources = {"index.html": ('<button id="convert">Convert</button><output id="result"></output>'
                                  '<script src="app.js"></script>'),
                   "app.js": "document.querySelector('#result').textContent = 'Ready';",
                   "app.css": "body { margin: 0; }"}

        async def generate(**kwargs):
            path = json.loads(kwargs["prompt"])["target_file"]
            calls.append((path, kwargs["min_output_tokens"]))
            return SimpleNamespace(text=sources[path], provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        runner = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        goal = "Build an interactive browser summary"
        budget, emit = RunBudget(), lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        browser = dict(BROWSER, actions=[
            {"type": "expect_text_exact", "selector": "#Convert", "text": "Convert"},
            {"type": "click_expect_change", "selector": "#Convert", "result_selector": "#result", "text": "Ready"},
            *({"type": "expect_text_exact", "selector": "#result", "text": str(index)} for index in range(7)),
        ])
        design = Design.model_validate({"design": "Summary", "source_files": list(sources), "browser": browser}).model_dump()
        edits = await runner._implementation(plan.nodes[1], goal, design, {"files": [], "wheels": []}, budget, emit)
        self.assertIn('<button id="Convert">Convert</button>', edits[0]["content"])
        self.assertEqual([path for path, _ in calls], ["index.html", "app.js", "app.css"])
        self.assertLess(calls[-1][1], calls[-2][1])
        calls.clear()
        legacy = {
            "version": 1, "signature": source_signature(goal, design, None, ["index.html", "app.css", "app.js"]),
            "files": {"index.html": sources["index.html"]}, "observation": None, "submitted": False,
        }
        await runner._implementation(plan.nodes[1], goal, design, {"files": [], "wheels": []}, budget, emit,
                                     construction_state=legacy)
        self.assertEqual([path for path, _ in calls], ["app.css", "app.js"])

    async def test_fresh_named_backend_uses_a_structured_browser_plan(self):
        async def generate(**kwargs):
            schema = kwargs["response_schema"]
            browser = schema["properties"]["browser"]
            self.assertEqual(browser["properties"]["server"]["enum"], ["python"])
            self.assertIn("entry", browser["required"])
            self.assertIn("source_files", schema["required"])
            self.assertLessEqual(len(json.dumps(schema, separators=(",", ":")).encode()), 4096)
            proposal = {"design": "Save a message and display it after reload", "source_files": ["app.py"],
                        "single_file": True, "browser": {"server": "python", "entry": "app.py", "actions": [
                            ["fill", "#message", "Hello"], ["click", "#save"],
                            ["expect_text_exact", "#result", "Hello"],
                            ["navigate", "/"], ["expect_text_exact", "#result", "Hello"],
                        ]}}
            return SimpleNamespace(text=json.dumps(proposal), provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        goal = "Build a page with a Python HTTP server. Fill a message, click Save, and show it after reload."
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="fixture", run_id="fixture", emit=emit)
        self.assertEqual(result["design"]["source_files"], ["app.py"])
        self.assertEqual(result["design"]["browser"]["server"], "python")
        self.assertEqual(result["design"]["browser"]["actions"][1:3], [
            {"type": "expect_text_exact", "selector": "#save", "text": "Save"},
            {"type": "click_expect_change", "selector": "#save", "result_selector": "#result", "text": "Hello"},
        ])
        self.assertEqual(result["design"]["browser"]["actions"][-2]["type"], "navigate")

    async def test_named_python_entry_retries_without_a_missing_template(self):
        prompts = []

        async def generate(**kwargs):
            self.assertFalse(kwargs["json_object"])
            self.assertIn("Do not load separate HTML files", kwargs["system"])
            self.assertIn("no approved Python wheels", kwargs["system"])
            prompts.append(kwargs["system"])
            source = (
                "import unapproved_module",
                'page = render_template("guestbook.html")',
                'page = "<h1>Guestbook</h1>"',
            )[len(prompts) - 1]
            return SimpleNamespace(text=source, provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        runner = EngineeringRun(None, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        goal = "Build a guestbook with a Python HTTP server."
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        design = {"design": "Guestbook", "source_files": ["app.py"], "single_file": False,
                  "browser": {"server": "python", "entry": "app.py", "actions": []}}
        edits = await runner._implementation(plan.nodes[1], goal, design, {"files": [], "wheels": []}, budget, emit)
        self.assertEqual(len(prompts), 3)
        self.assertIn("unapproved_module", prompts[1])
        self.assertIn("the one-file plan has no template files", prompts[-1])
        self.assertEqual([(row["path"], row["content"].strip()) for row in edits],
                         [("app.py", 'page = "<h1>Guestbook</h1>"')])

    def test_python_startup_excerpt_uses_the_candidate_entry_and_failed_line(self):
        source = "import http.server\n" + "\n" * 20 + "server = wrong.Server()\n" + "\n" * 20 + "# unrelated"
        browser = {"error": "server_unavailable",
                   "backend_log_excerpt": '  File "/tmp/relay-app/project/app.py", line 22, in <module>\n'
                                          'AttributeError: missing Server'}
        excerpt = _python_entry_failure_excerpt(json.dumps({"browser": browser}), "app.py", source)
        self.assertEqual(excerpt["imports"], ["import http.server"])
        self.assertIn("server = wrong.Server()", excerpt["near_failed_line"])
        self.assertNotIn("# unrelated", excerpt["near_failed_line"])
        self.assertIsNone(_python_entry_failure_excerpt(json.dumps({"browser": browser}), "other.py", source))
        browser["error"] = "browser_assertion_failed"
        browser["backend_log_excerpt"] = ('  File "/tmp/relay-app/project/app.py", line 22, in do_POST\n'
                                          'ValueError: failed to decode form')
        excerpt = _python_entry_failure_excerpt(json.dumps({"browser": browser}), "app.py", source)
        self.assertIn("ValueError: failed to decode form", excerpt["backend_error"])

    def test_append_scenario_checks_submitted_items_and_uses_count_as_an_output(self):
        goal = "Build an interactive packing list. Type items, add each to the visible list, and show the item count."
        proposal = {"design": "Packing items", "scenarios": [
            {"button": "#add", "result": "#entries", "fields": {"#item": "Jacket"},
             "after": "Item 1", "also": {"#count": "1"}},
            {"button": "#count", "result": "#count", "fields": {}, "after": "2", "also": {"#count": "2"}},
            {"button": "#add", "result": "#entries", "fields": {"#item": "Sandals"},
             "after": "Item 1, Item 2", "also": {"#list > li:nth-child(2)": "Sandals"}},
            {"button": "#clear", "result": "#entries", "fields": {}, "after": ""},
        ]}
        grounded = ground_append_scenarios(proposal, goal)
        self.assertEqual(_scenario_browser_proposal(grounded)["browser"]["actions"], [
            ["fill", "#item", "Jacket"], ["click_expect_change", "#add", "#count", "1"],
            ["expect_text_exact", "#entries li:nth-of-type(1)", "Jacket"],
            ["fill", "#item", "Sandals"], ["click_expect_change", "#add", "#count", "2"],
            ["expect_text_exact", "#entries li:nth-of-type(2)", "Sandals"],
            ["expect_text_exact", "#entries li:nth-of-type(1)", "Jacket"],
        ])
        self.assertIs(ground_append_scenarios(proposal, goal + " Include a Count button."), proposal)
        self.assertIs(ground_append_scenarios(proposal, goal + " Remove items too."), proposal)
        self.assertIs(ground_append_scenarios(proposal, goal + " Include a way to empty it."), proposal)

    def test_scenario_removes_redundant_xpath_text_alias_only(self):
        case = {"button": "#calculate", "result": "#area", "after": "12", "also": {"#area > text()": "12"}}
        proposal = {"design": "Compute area", "scenarios": [case]}
        self.assertEqual(_scenario_browser_proposal(proposal)["browser"]["actions"],
                         [["click_expect_change", "#calculate", "#area", "12"]])
        with self.assertRaises(InvalidReport):
            _scenario_browser_proposal(proposal, "Verify #area > text()")
        case["also"]["#area > text()"] = "13"
        with self.assertRaises(InvalidReport):
            _scenario_browser_proposal(proposal)

    def test_scenario_can_assert_an_indexed_list_row(self):
        scenario = {"design": "Track entries", "scenarios": [
            {"button": "#add", "result": "#count", "after": "1", "fields": {"#entry": "Tote"},
             "also": {"#entries > li:nth-child(1)": "Tote"}},
        ]}
        checked = _scenario_browser_proposal(scenario)
        self.assertEqual(checked["browser"]["actions"][-1],
                         ["expect_text_exact", "#entries > li:nth-child(1)", "Tote"])
        scenario["scenarios"][0]["also"] = {"#entries > li": "Tote"}
        with self.assertRaisesRegex(InvalidReport, "indexed selector"):
            _scenario_browser_proposal(scenario)

    def test_generated_list_repair_removes_only_the_seeded_frozen_values(self):
        actions = []
        for number, value in enumerate(("Jacket", "Sandals"), 1):
            actions.extend([
                {"type": "fill", "selector": "#item", "text": value},
                {"type": "click_expect_change", "selector": "#add", "result_selector": "#count", "text": str(number)},
                {"type": "expect_text_exact", "selector": f"#entries li:nth-of-type({number})", "text": value},
            ])
        source = (
            "addButton.onclick = () => append(input.value);\n"
            "  append('Jacket');\n"
            '  append("Sandals");\n'
        )
        failure = [{"failure_reason": "text_mismatch", "action": actions[1], "observed_text": "3"}]
        goal = "Build an interactive packing list and display the item count."
        self.assertEqual(unseed_append_script(goal, actions, failure, source),
                         "addButton.onclick = () => append(input.value);\n")
        self.assertEqual(unseed_append_script(goal + " Preload Jacket and Sandals.", actions, failure, source), source)
        self.assertEqual(unseed_append_script(goal + " Add Jacket when opened.", actions, failure, source), source)
        self.assertEqual(unseed_append_script(goal, actions, [{"failure_reason": "text_mismatch",
                                                             "action": actions[1], "observed_text": "2"}], source), source)

    def test_append_repair_moves_input_callback_to_the_frozen_submit_control(self):
        goal = "Build an interactive packing list. Type items, add each to the visible list, and show the item count."
        source = "const field = document.getElementById('value');\nfield.addEventListener('input', append);"
        failure = [{"failure_reason": "text_unchanged", "observed_text": "1",
                    "action": {"selector": "#add", "result_selector": "#count", "text": "1"},
                    "preceding_fills": [{"selector": "#value", "text": "Notebook"}]}]
        expected = source.replace("field.addEventListener('input'", "document.getElementById('add').addEventListener('click'")
        self.assertEqual(bind_append_submission(goal, failure, source), expected)
        anonymous = source.replace("append);", "function() { append(field.value); });")
        self.assertEqual(bind_append_submission(goal, failure, anonymous), anonymous.replace(
            "field.addEventListener('input'", "document.getElementById('add').addEventListener('click'"))
        self.assertEqual(bind_append_submission(goal + " Preview changes while typing.", failure, source), source)
        both = source + "\nbutton.addEventListener('click', append);"
        self.assertEqual(bind_append_submission(goal, failure, both), both)

    def test_scenario_plan_rejects_invalid_or_conflicting_selectors(self):
        scenario = {"button": "#apply", "result": "#count", "after": "1"}
        for invalid in ({"button": "Apply"}, {"result": "#apply"}, {"fields": {"#apply": "1"}},
                        {"also": {"#count": "2"}}, {"after": 1}):
            with self.subTest(invalid=invalid), self.assertRaises(InvalidReport):
                _scenario_browser_proposal({"design": "Update count", "scenarios": [scenario | invalid]})

    def test_scenario_checks_each_appended_item_under_the_same_list(self):
        scenarios = [
            {"button": "#apply", "result": "#count", "after": str(number),
             "fields": {"#label": value}, "also": {f"#labels > :nth-child({number})": value}}
            for number, value in enumerate(("Tape", "Brush"), 1)
        ]
        actions = _scenario_browser_proposal({"design": "Record entries", "scenarios": scenarios})["browser"]["actions"]
        self.assertEqual(actions[2], ["expect_text_exact", "#labels > :nth-child(1)", "Tape"])
        self.assertEqual(actions[5], ["expect_text_exact", "#labels > :nth-child(2)", "Brush"])

    def test_scenario_checks_changes_on_a_grounded_witness_and_keeps_the_acknowledgement(self):
        def request(fields, expected):
            return {"button": "#apply", "result": "#state", "after": "Saved",
                    "fields": {"#label": fields}, "also": {"#message": expected}}

        raw = {"design": "Save labels", "scenarios": [
            request("Copper tape", "Added Copper tape"),
            request("Brush handles", "Added Brush handles"),
        ]}
        self.assertEqual(_scenario_browser_proposal(raw)["browser"]["actions"], [
            ["fill", "#label", "Copper tape"],
            ["click_expect_change", "#apply", "#message", "Added Copper tape"],
            ["expect_text_exact", "#state", "Saved"],
            ["fill", "#label", "Brush handles"],
            ["click_expect_change", "#apply", "#message", "Added Brush handles"],
            ["expect_text_exact", "#state", "Saved"],
        ])
        self.assertEqual(_scenario_browser_proposal(raw, "Check #state after clicking")["browser"]["actions"][1][2],
                         "#state")
        raw["scenarios"][1]["also"] = {"#message": "Unexpected message"}
        self.assertEqual(_scenario_browser_proposal(raw)["browser"]["actions"][1][2], "#state")

    def test_compact_button_plan_rejects_filling_the_button(self):
        design = Design.model_validate({"design": "Count clicks", "browser": {
            "actions": [["fill", "#add", "1"], ["click_expect_change", "#add", "#count", "1"]],
        }}).model_dump()
        with self.assertRaisesRegex(InvalidReport, "editable fields"):
            EngineeringRun._check_delivery_design(
                design, "Build an interactive click counter", require_state=False,
                manifest=(), entry=None, compact_browser=True,
            )

    def test_compact_plan_must_exercise_requested_typing(self):
        goal = "Build an interactive label log. Type a label and add it."
        raw = {"design": "Add a label", "browser": dict(BROWSER, actions=[
            ["click_expect_change", "#add", "#entries", "Shelf"],
        ])}
        def check():
            return EngineeringRun._check_delivery_design(
                Design.model_validate(raw).model_dump(), goal, require_state=False,
                manifest=(), entry=None, compact_browser=True,
            )

        with self.assertRaisesRegex(InvalidReport, "requested typing needs a nonempty fill"):
            check()
        raw["browser"]["actions"].insert(0, ["fill", "#label", "Shelf"])
        self.assertEqual(check()["browser"]["actions"][0]["text"], "Shelf")

    def test_compact_plan_requires_entering_the_next_item_before_adding_it(self):
        actions = [
            ["fill", "#label", "Shelf"], ["click", "#add"],
            ["expect_text_exact", "#entries", "Shelf"],
            ["click_expect_change", "#add", "#entries", "Shelf, Cabinet"],
        ]

        def check():
            design = Design.model_validate({"design": "Add labels", "browser": dict(BROWSER, actions=actions)})
            return EngineeringRun._check_delivery_design(
                design.model_dump(), "Build an interactive list. Type a label and add it.",
                require_state=False, manifest=(), entry=None, compact_browser=True,
            )

        with self.assertRaisesRegex(InvalidReport, "Fill the field with the next item"):
            check()
        actions[-1][-1] = "Shelf, Shelf"
        check()
        actions[-1][-1] = "Shelf, Cabinet"
        actions.insert(-1, ["fill", "#label", "Cabinet"])
        check()

    def test_compact_plan_rejects_a_checked_click_with_the_same_exact_before_and_after(self):
        design = Design.model_validate({"design": "Track entries", "browser": dict(BROWSER, actions=[
            ["expect_text_exact", "#entries", "Shelf"],
            ["click_expect_change", "#clear", "#entries", "Shelf"],
        ])}).model_dump()
        with self.assertRaisesRegex(InvalidReport, "repeats its exact current text"):
            EngineeringRun._check_delivery_design(
                design, "Build an interactive list", require_state=False,
                manifest=(), entry=None, compact_browser=True,
            )

    def test_generated_browser_plans_reject_impossible_changes_before_freezing(self):
        for folder, outputs in ((".", []), ("dist", ["dist/index.html"])):
            with self.subTest(entry=folder):
                actions = [
                    ["click_expect_change", "#open", "#state", "open"],
                    ["expect_text_exact", "#unlock", "Unlock"],
                    ["click_expect_change", "#unlock", "#state", "open"],
                ]
                raw = Design(design="Check the controls", browser={"actions": actions, "entry": folder},
                             build_outputs=outputs).model_dump()
                def validate():
                    return EngineeringRun._check_delivery_design(
                        raw, "Create an interactive locker", require_state=False, manifest=(), entry=None,
                        actual_sources=("src/Locker.tsx",) if outputs else ("app.js",))

                with self.assertRaisesRegex(InvalidReport, "repeats its exact current text"):
                    validate()
                # A setup action can change the current state. Do not infer a
                # contradiction from stale observations, or remove a check.
                raw["browser"]["actions"].insert(1, ["click_expect_change", "#lock", "#state", "locked"])
                checked = validate()["browser"]["actions"]
                self.assertEqual([step["text"] for step in checked], ["open", "locked", "Unlock", "open"])

    def test_compact_name_echo_checks_the_value_actually_submitted(self):
        raw = Design.model_validate({"design": "Show a name", "browser": dict(BROWSER, actions=[
            ["fill", "#name", "Maya Chen"], ["click_expect_change", "#make", "#card", "Liora"],
            ["fill", "#name", "Sasha"], ["click_expect_change", "#make", "#card", "Nora"],
        ])}).model_dump()

        def expected(goal):
            checked = EngineeringRun._check_delivery_design(
                raw, goal, require_state=False, manifest=(), entry=None, compact_browser=True,
            )
            return [action["text"] for action in checked["browser"]["actions"] if action["type"] == "click_expect_change"]

        goal = "Build an interactive name badge. Enter a name and display it on the badge when submitted."
        self.assertEqual(expected(goal), ["Maya Chen", "Sasha"])
        self.assertEqual(expected(goal + " Use initials."), ["Liora", "Nora"])
        self.assertEqual(expected(goal + " Include Liora as the initial example."), ["Liora", "Nora"])
        self.assertEqual(expected("Build an interactive name generator."), ["Liora", "Nora"])

    def test_compact_conversion_corrects_wrong_numeric_fixtures_before_freezing(self):
        raw = Design.model_validate({"design": "Convert temperatures", "browser": dict(BROWSER, actions=[
            ["fill", "#value", "25"], ["click_expect_change", "#convert", "#result", "77.0 °F"],
            ["fill", "#value", "-40"], ["click_expect_change", "#convert", "#result", "-4.0 °F"],
        ])}).model_dump()

        def results(goal):
            checked = EngineeringRun._check_delivery_design(
                raw, goal, require_state=False, manifest=(), entry=None, compact_browser=True,
            )
            return [action["text"] for action in checked["browser"]["actions"]
                    if action["type"] in {"click_expect_change", "expect_text", "expect_text_exact"}]

        self.assertEqual(results("Build an interactive converter from Celsius to Fahrenheit."), ["77.0 °F", "-40.0 °F"])
        self.assertEqual(results("Build an interactive calculator with Celsius and Fahrenheit labels."),
                         ["77.0 °F", "-4.0 °F"])
        literal = 'Fill #value with "-40", click #convert, and expect "-4.0 °F" in #result.'
        self.assertEqual(results("Build an interactive converter from Celsius to Fahrenheit. " + literal),
                         ["-4.0 °F"])

    def test_syntax_repair_uses_node_diagnostic_for_trailing_html_only(self):
        from orchestration.engineering import _strip_appended_html

        prefix = "const total = 3;\n"
        document = "<!DOCTYPE html>\n<html><body>Sample</body></html>\n"
        receipt = {"commands": [{"argv": ["node", "--check", "app.js"], "exit_code": 1,
                                 "error_excerpt": "/workspace/app.js:2\n<!DOCTYPE html>\n^\n\n"
                                                  "SyntaxError: Unexpected token '<'"}]}
        self.assertEqual(_strip_appended_html(json.dumps(receipt), "app.js", prefix + document), prefix)
        self.assertIsNone(_strip_appended_html(json.dumps(receipt), "app.js", prefix + document + "console.log(total);"))
        self.assertIsNone(_strip_appended_html(json.dumps(receipt), "app.js", "const html = `\n" + document + "`;"))
        self.assertIsNone(_strip_appended_html(json.dumps(receipt), "other.js", prefix + document))

    def test_generated_output_repair_preserves_a_duplicate_visible_text_assertion(self):
        files = {
            "index.html": '<button id="go">Apply</button><p id="total_text"></p><script src="app.js"></script>',
            "app.js": "const output = document.getElementById('total_text'); output.textContent = '3';",
        }
        click = {"type": "click_expect_change", "selector": "#go", "result_selector": "#total", "text": "3"}
        exact = {"type": "expect_text_exact", "selector": "#total_text", "text": "3"}
        failure = json.dumps({"failed_actions": [{"action": click, "failure_reason": "selector_missing"}]})
        repaired = _rebind_generated_output(failure, "index.html", files, [click, exact], "Apply the count")
        self.assertEqual(repaired, [{"path": "index.html", "content": files["index.html"].replace(
            '<p id="total_text"></p>', '<div id="total"><p id="total_text"></p></div>')}])
        self.assertEqual(_rebind_generated_output(
            failure, "index.html", files, [click, {**exact, "text": "4"}], "Apply the count"), [])
        self.assertEqual(_rebind_generated_output(failure, "index.html", files, [click, exact], "Use #total"), [])

    def test_generated_submit_repair_removes_only_duplicate_render_bindings(self):
        from orchestration.browser_submit_repair import defer_generated_input_updates

        goal = "Build an interactive calculator. Enter price and quantity, click Calculate, and show the total."
        script = """const price = document.getElementById('price');
const quantity = document.querySelector('#quantity');
const submit = document.getElementById('submit');
price.addEventListener('input', render);
quantity.addEventListener('change', render);
price.addEventListener('input', validate);
submit.addEventListener('click', render);
function render() { output.textContent = price.value * quantity.value; }
"""
        evidence = {
            "action": {"selector": "#submit", "result_selector": "#total", "text": "12"},
            "preceding_fills": [{"selector": "#price", "text": "3"}, {"selector": "#quantity", "text": "4"}],
            "failure_reason": "text_unchanged", "observed_text": "12",
        }
        changed = defer_generated_input_updates(script, evidence, goal)
        self.assertEqual(changed, script.replace("price.addEventListener('input', render);\n", "")
                         .replace("quantity.addEventListener('change', render);\n", ""))
        self.assertIsNone(defer_generated_input_updates(script, evidence, goal + " Also update live while typing."))
        self.assertIsNone(defer_generated_input_updates(script, {**evidence, "observed_text": "11"}, goal))
        self.assertIsNone(defer_generated_input_updates(changed, evidence, goal))

    def test_compact_length_plan_uses_independent_exact_conversion(self):
        def results(goal, first, second, suffix=""):
            raw = Design.model_validate({"design": "Convert lengths", "browser": dict(BROWSER, actions=[
                ["fill", "#value", first], ["click_expect_change", "#convert", "#result", first + suffix],
                ["fill", "#value", second], ["click_expect_change", "#convert", "#result", second + suffix],
            ])}).model_dump()
            checked = EngineeringRun._check_delivery_design(
                raw, goal, require_state=False, manifest=(), entry=None, compact_browser=True,
            )
            return [step["text"] for step in checked["browser"]["actions"]
                    if step["type"] == "click_expect_change"]

        goal = "Build an interactive browser app that converts meters to centimeters."
        self.assertEqual(results(goal + " Show 125 for 1.25 and 0 for 0.", "2.5", "10"), ["250", "1000"])
        self.assertEqual(results("Build an interactive app converting inches to centimetres.", "2", "-0.5", " cm"),
                         ["5.08 cm", "-1.27 cm"])
        self.assertEqual(results("Build an interactive app that converts feet to yards.", "3", "6"), ["1", "2"])
        self.assertEqual(results(goal + " Show 150 for 1.25.", "2.5", "10"), ["2.5", "10"])
        self.assertEqual(results(goal + " Round to two decimals.", "2.5", "10"), ["2.5", "10"])
        self.assertEqual(results("Build an interactive app with meters and centimeters labels.", "2.5", "10"),
                         ["2.5", "10"])

    def test_line_transform_rejects_conflicting_results_for_same_settings(self):
        goal = "Build a browser app for cleaning a pasted column with a Match case checkbox."
        scenario = {"fields": {"#input": "Oak\noak"}, "checked": {"#case": False},
                    "button": "#process", "result": "#count", "after": "1"}
        proposal = {"design": "Clean the names", "scenarios": [scenario, {**scenario, "after": "2"}]}
        with self.assertRaisesRegex(InvalidReport, "predict conflicting results"):
            _scenario_browser_proposal(proposal, operator_goal=goal)
        proposal["scenarios"][1]["checked"] = {"#case": True}
        accepted = _scenario_browser_proposal(proposal, operator_goal=goal)
        self.assertIn(["set_checked", "#case", True], accepted["browser"]["actions"])

    def test_explicit_line_cleanup_exercises_distinct_checkbox_modes(self):
        from orchestration.browser_text_transform import explicit_line_deduplication_plan

        goal = ("Build a browser app for cleaning a pasted column of colors. "
                "Add a textarea, Strip spaces and Ignore casing checkboxes, and a Clean button. "
                "Remove blank lines and duplicate colors, keeping the first occurrence and the original order. "
                "Strip spaces controls whether surrounding spaces are removed. "
                "Ignore casing controls whether differently cased colors count as duplicates. "
                "Show the results one per line and the count.")
        plan = explicit_line_deduplication_plan(goal, {"Clean"})
        checked = EngineeringRun._check_delivery_design(
            Design.model_validate(plan).model_dump(), goal, require_state=False, manifest=(), entry=None,
            compact_browser=True,
        )
        self.assertEqual([row["text"] for row in checked["browser"]["actions"]
                          if row["type"] == "click_expect_change"], ["5", "4", "3", "0"])
        self.assertIsNone(explicit_line_deduplication_plan(goal + " Export the results.", {"Clean"}))

    def test_persistent_toggle_witness_keeps_row_identity_across_reload(self):
        from orchestration.browser_markable_list import explicit_persistent_toggle_plan

        goal = ("Build an interactive browser board. Start with two doors: East and West. "
                "Each row has a Lock button which changes to Unlock while that row is locked. "
                "Include an Open only checkbox and show the number locked even when filtered. "
                "Keep the door states after refreshing the page.")
        plan = explicit_persistent_toggle_plan(goal, {"Lock"})
        checked = EngineeringRun._check_delivery_design(
            Design.model_validate(plan).model_dump(), goal, require_state=False, manifest=(), entry=None,
            compact_browser=True,
        )
        actions = checked["browser"]["actions"]
        reload_index = next(index for index, row in enumerate(actions) if row["type"] == "navigate")
        self.assertEqual(actions[reload_index - 2]["result_selector"], actions[reload_index + 2]["selector"])
        self.assertEqual(actions[reload_index + 1]["text"], "Unlock")
        self.assertIsNone(explicit_persistent_toggle_plan(goal + " Export the doors.", {"Lock"}))

    def test_scenario_sets_checkbox_state_before_submitting(self):
        scenario = {"fields": {"#input": "On\nOff"}, "checked": {"#fold": False},
                    "button": "#submit", "result": "#summary", "after": "Two values"}
        proposal = {"design": "Submit settings", "scenarios": [scenario]}
        checked = _scenario_browser_proposal(proposal)
        self.assertEqual(checked["browser"]["actions"], [
            ["fill", "#input", "On\nOff"],
            ["set_checked", "#fold", False],
            ["click_expect_change", "#submit", "#summary", "Two values"],
        ])
        for field in ({"#fold": "false"}, {"#input": True}):
            with self.subTest(field=field), self.assertRaisesRegex(InvalidReport, "checkbox IDs"):
                _scenario_browser_proposal({**proposal, "scenarios": [{**scenario, "checked": field}]})

    def test_compact_plan_rejects_duplicate_clicks_and_freezes_the_static_entry(self):
        goal = "Build an interactive signup list"
        plan = {"design": "Register a participant", "source_files": ["register.html"], "browser": {
            "entry": "register.html",
            "actions": [["fill", "#name", "Jordan"], ["click", "#add"],
                        ["click_expect_change", "#add", "#total", "1"]],
        }}

        def check():
            return EngineeringRun._check_delivery_design(
                Design.model_validate(plan).model_dump(), goal, require_state=False,
                manifest=(), entry=None, compact_browser=True,
            )

        with self.assertRaisesRegex(InvalidReport, "both click"):
            check()
        del plan["browser"]["actions"][1]
        for invalid_selector in ("guestName", "//input[@id='name']"):
            with self.subTest(selector=invalid_selector), self.assertRaisesRegex(InvalidReport, "CSS #id"):
                plan["browser"]["actions"][0][1] = invalid_selector
                check()
        plan["browser"]["actions"][0][1] = "#name"
        checked = check()
        self.assertEqual(checked["browser"]["entry"], ".")
        self.assertEqual(checked["source_files"], ["index.html", "app.js", "app.css"])

    async def test_website_design_fits_a_local_4096_token_window(self):
        history = [{"role": "user", "content": "יחידות " * 64}]
        for goal, source_files, context, structured_schema in (
            ("תבנה אתר לטבלת המרות", ["index.html"], history, False),
            ("Build a unit converter. Use exactly index.html.", [], history, False),
            ("Build a length converter. Use exactly index.html.", [], [], True),
        ):
            with self.subTest(goal=goal):
                calls = []

                def respond(payload):
                    calls.append(payload)
                    prompt = json.loads(payload["messages"][-1]["content"])
                    self.assertEqual(prompt["requirements"], goal)
                    self.assertEqual(payload["options"]["num_ctx"], 4096)
                    self.assertGreaterEqual(payload["options"]["num_predict"], 864)
                    self.assertEqual(isinstance(payload["format"], dict), structured_schema)
                    proposal = {"design": "Convert centimeters to meters", "browser": {
                        "actions": [["fill", "#cm", "300"], ["click", "#convert"],
                                    ["expect_text_exact", "#result", "3"]],
                    }}
                    if source_files:
                        proposal["source_files"] = source_files
                        proposal["browser"].update(server="static", entry=".")
                    return httpx.Response(200, json=native(payload["model"], json.dumps(proposal)))

                broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
                runner = EngineeringRun(broker, make_gateway(respond), AgentRegistry.load())
                budget = RunBudget()
                emit = lambda *_: None
                plan = await runner.prepare(goal, context, "engineering", budget, emit, strength="medium")
                result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=context,
                                                   prior={}, budget=budget, project="fixture", run_id="fixture",
                                                   emit=emit)
                self.assertEqual(result["design"]["source_files"], ["index.html"])
                self.assertEqual(result["design"]["browser"]["actions"][-1]["text"], "3")
                self.assertEqual(len(calls), 1)

    async def test_explicit_counter_uses_trusted_steps_and_preserves_the_manifest(self):
        goal = ("Build an interactive visitor counter. Start with 0 visitors in #total (number only). "
                "#enter adds one, #exit removes one without going below zero, and #empty resets it. "
                "Use exactly index.html.")
        controls = {"#enter", "#exit", "#empty"}
        self.assertIsNone(explicit_counter_plan(goal.replace("adds one", "adds two"), controls))
        self.assertIsNone(explicit_counter_plan(goal.replace("with 0", "with 3"), controls))
        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        generate = AsyncMock(side_effect=AssertionError("Explicit counter does not need a model plan"))
        runner = EngineeringRun(broker, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="one", run_id="fixture", emit=emit)
        checked = result["design"]
        self.assertEqual(checked["source_files"], ["index.html"])
        actions = checked["browser"]["actions"]
        self.assertEqual(actions[1:3], [{"type": "click", "selector": "#exit"},
                                       {"type": "expect_text_exact", "selector": "#total", "text": "0"}])
        self.assertEqual((actions[-1]["selector"], actions[-1]["text"]), ("#empty", "0"))
        generate.side_effect = None
        generate.return_value = SimpleNamespace(text="<main>Counter</main>", provider="local", model="fixture",
                                                simulated=False, input_tokens=1, output_tokens=1,
                                                cost_usd=0, latency_ms=1)
        runner._fits = lambda *_args, **_kwargs: False
        edits = await runner._implementation(
            plan.nodes[1], goal, checked, {"files": [], "wheels": []}, budget, emit, sources=[],
        )
        request = json.loads(generate.call_args.kwargs["prompt"])
        self.assertEqual(request["selectors"], ["#total", "#exit", "#enter", "#empty"])
        self.assertNotIn("browser", request)
        self.assertEqual(edits[0]["path"], "index.html")

    async def test_declared_division_checks_precision_two_operands_and_zero_divisor(self):
        goal = ("Build an interactive unit price calculator. Clicking #calculate divides #cost by #units and "
                "shows the result with three decimals in #price. Treat 0 as an invalid divisor and show —. "
                "Use exactly index.html.")
        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        generate = AsyncMock(side_effect=AssertionError("Explicit division does not need a model plan"))
        runner = EngineeringRun(broker, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="one", run_id="fixture", emit=emit)
        checked = result["design"]
        self.assertEqual(checked["source_files"], ["index.html"])
        actions = checked["browser"]["actions"]
        self.assertEqual([action["text"] for action in actions if action["type"] == "click_expect_change"],
                         ["4.688", "5.375", "7.167", "—"])
        self.assertEqual(actions[-2], {"type": "fill", "selector": "#units", "text": "0"})
        self.assertIsNone(explicit_division_plan(goal + " Include taxes.", {"#calculate"}))
        self.assertIsNone(explicit_division_plan(goal.replace("#units", "#cost"), {"#calculate"}))
        edits = await runner.execute_step(plan.nodes[1], plan=plan, goal=goal, context=[],
                                          prior={"design": result}, budget=budget, project="one",
                                          run_id="fixture", emit=emit)
        self.assertEqual(edits["source_method"], "declared_division_compiler")
        self.assertEqual([edit["path"] for edit in edits["edits"]], ["index.html"])
        self.assertIn("quotient.toFixed(digits)", edits["edits"][0]["content"])
        self.assertIsNone(parse_division(goal + " Keep a history.", manifest=("index.html",)))

    async def test_declared_temperature_preserves_named_controls_and_negative_values(self):
        goal = ("Build an interactive temperature converter. Convert Fahrenheit to Celsius. "
                "Read #temp, click #apply, and show only the number "
                "with two decimal places in #answer. Use exactly index.html, scale.js and view.css.")
        broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
        runner = EngineeringRun(broker, SimpleNamespace(generate=AsyncMock(
            side_effect=AssertionError("Declared temperature conversion does not need a model proposal"),
        )), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        plan = await runner.prepare(goal, [], "engineering", budget, emit)
        result = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                           budget=budget, project="one", run_id="fixture", emit=emit)
        self.assertEqual(result["source_method"], "declared_temperature_compiler")
        actions = result["design"]["browser"]["actions"]
        self.assertIn({"type": "fill", "selector": "#temp", "text": "-40"}, actions)
        self.assertIn({"type": "click_expect_change", "selector": "#apply",
                       "result_selector": "#answer", "text": "-40.00"}, actions)
        created = await runner.execute_step(plan.nodes[1], plan=plan, goal=goal, context=[],
                                             prior={"design": result}, budget=budget, project="one",
                                             run_id="fixture", emit=emit)
        files = {edit["path"]: edit["content"] for edit in created["edits"]}
        self.assertEqual(set(files), {"index.html", "scale.js", "view.css"})
        self.assertIn('id="temp"', files["index.html"])
        self.assertIn('src="scale.js"', files["index.html"])
        self.assertIn('querySelector("#answer")', files["scale.js"])
        self.assertIsNone(parse_declared_temperature(goal + " Keep a history.", manifest=tuple(files)))

    def test_declared_assets_are_local_and_keep_their_repair_order(self):
        cases = (
            (parse_division, "Build an interactive reading time calculator. Enter the word count in #length and "
             "words per minute in #speed. Click #measure to show only the minutes rounded up in #duration."),
            (parse_declared_queue, "Build an interactive event queue. Enter a ticket name in #ticket. "
             "Clicking #submit appends it as an li in #waiting. Clicking #done removes the first ticket; "
             "#remaining shows the current queue length as an integer. Start with no tickets."),
            (parse_declared_temperature, "Convert Fahrenheit to Celsius. Read #temp, click #apply, and "
             "show only the number with two decimal places in #answer."),
        )
        entry, css, js = "site/index.html", "site/view.css", "site/main.js"
        for parse, request in cases:
            for manifest in ((entry,), (js, entry), (entry, css), (js, entry, css)):
                with self.subTest(recipe=parse.__name__, files=manifest):
                    goal = request + " Use exactly " + ", ".join(manifest) + "."
                    files = parse(goal, manifest=manifest).source(manifest)
                    order = (css, js, entry) if parse is parse_declared_temperature else (entry, css, js)
                    self.assertEqual(list(files), [path for path in order if path in manifest])
                    page = files[entry]
                    self.assertEqual('href="view.css"' in page, css in files)
                    self.assertEqual("<style>" in page, css not in files)
                    self.assertEqual('src="main.js"' in page, js in files)
                    self.assertEqual("<script>" in page, js not in files)
                    self.assertNotIn("site/", page)
            for invalid in ((entry, "main.js"), (entry, js, "site/other.js"), (entry, "site/extra.html")):
                with self.subTest(recipe=parse.__name__, invalid=invalid):
                    goal = request + " Use exactly " + ", ".join(invalid) + "."
                    self.assertIsNone(parse(goal, manifest=invalid))

    def test_reading_time_checks_whole_and_fractional_minutes_and_invalid_rate(self):
        goal = ("Build an interactive reading time calculator. Enter the word count in #length and words per "
                "minute in #speed. Click #measure to show only the minutes rounded up in #duration. "
                "Use exactly index.html.")
        recipe = parse_division(goal, {"#measure"}, manifest=("index.html",))
        actions = recipe.browser_plan()["browser"]["actions"]
        self.assertEqual([row[-1] for row in actions if row[0] == "click_expect_change"], ["4", "2", "3", ""])
        self.assertIn(["fill", "#speed", "0"], actions)
        self.assertIn('id="duration"', recipe.source(("index.html",))["index.html"])
        self.assertIsNone(parse_division(goal.replace("rounded up", "rounded down"), manifest=("index.html",)))
        self.assertIsNone(parse_division(goal + " Save each reading estimate.", manifest=("index.html",)))

    def test_declared_queue_checks_insertion_order_and_empty_boundary(self):
        goal = ("Build an interactive event queue. Enter a ticket name in #ticket. "
                "Clicking #submit appends it as an li in #waiting. Clicking #done removes the first ticket; "
                "#remaining shows the current queue length as an integer. Start with no tickets. "
                "Use exactly index.html, event.js and event.css.")
        manifest = ("index.html", "event.js", "event.css")
        recipe = parse_declared_queue(goal, {"#submit", "#done"}, manifest=manifest)
        checked = EngineeringRun._check_delivery_design(
            Design.model_validate(recipe.browser_plan()).model_dump(), goal,
            require_state=False, manifest=manifest, entry=".",
        )
        actions = checked["browser"]["actions"]
        self.assertEqual(actions[12]["selector"], "#waiting > li:first-child")
        self.assertEqual(actions[-2:], [{"type": "click", "selector": "#done"},
                                        {"type": "expect_text_exact", "selector": "#remaining", "text": "0"}])
        self.assertEqual(set(recipe.source(manifest)), set(manifest))
        self.assertIsNone(parse_declared_queue(goal.replace("first ticket", "last ticket"), manifest=manifest))
        self.assertIsNone(parse_declared_queue(goal + " Retain the tickets after reloading.", manifest=manifest))

    async def test_truncated_design_keeps_budget_and_can_use_compact_actions(self):
        actions = [["expect_text_exact", "#slot", "Open"], ["click", "#reserve"],
                   ["expect_text_exact", "#slot", "Reserved"]]
        calls = []

        async def generate(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise ProviderUnavailable("Truncated design", reason="output_limit")
            self.assertEqual(kwargs["max_output_tokens"], calls[0]["max_output_tokens"])
            self.assertIn("Keep all required checks", kwargs["system"])
            return SimpleNamespace(text=json.dumps({"design": "Reserve one slot",
                "browser": dict(BROWSER, actions=actions)}), provider="local", model="fixture",
                simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        goal = "Build an interactive scheduler. Visitors click #reserve."
        budget = RunBudget()
        emit = lambda *_: None
        plan = await adapter.prepare(goal, [], "engineering", budget, emit)
        result = await adapter._model(plan.nodes[0], "Design the scheduler", {}, Design, 1800, budget, emit,
                                      validate=lambda design: adapter._check_design(design, goal))
        self.assertEqual([a["type"] for a in result["browser"]["actions"]],
                         ["expect_text_exact", "click", "expect_text_exact"])
        raw = {"browser": dict(BROWSER, actions=[actions[0], actions[1], actions[0]]),
               "single_file": False, "build_outputs": []}
        with self.assertRaisesRegex(InvalidReport, "observable"):
            adapter._check_design(raw, goal)

    async def test_scenario_retry_survives_a_truncated_second_design(self):
        calls = []

        async def generate(**kwargs):
            calls.append(kwargs)
            if len(calls) == 2:
                raise ProviderUnavailable("Truncated design", reason="output_limit")
            if len(calls) == 3:
                self.assertIn("scenarios", kwargs["response_schema"]["required"])
                proposal = {"design": "Store label", "scenarios": [
                    {"button": "#add", "result": "#count", "after": "1", "fields": {"#entry": "Copper tape"}},
                ]}
            else:
                proposal = {"design": "Store label", "browser": dict(BROWSER, actions=[["click", "#add"]])}
            return SimpleNamespace(text=json.dumps(proposal), provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        goal = "Build an interactive list"
        budget, emit = RunBudget(), lambda *_: None
        plan = await adapter.prepare(goal, [], "engineering", budget, emit)
        result = await adapter._model(plan.nodes[0], "Design the page", {"requirements": goal}, Design,
                                      1800, budget, emit, validate=lambda value: adapter._check_design(value, goal),
                                      scenario_retry=True)
        self.assertEqual(result["browser"]["actions"][-1]["type"], "click_expect_change")
        self.assertEqual(len(calls), 3)

    def test_button_effect_can_start_from_a_computed_result(self):
        goal = "Clicking #apply updates #result using the value in #input."
        steps = [
            ["fill", "#input", "2"], ["click", "#apply"], ["expect_text_exact", "#result", "4"],
            ["fill", "#input", "3"], ["change_from_last", "#apply", "#result", "6"],
        ]
        raw = Design(design="Verify two computed values", browser={"actions": steps}).model_dump()
        checked = EngineeringRun._check_design(raw, goal)["browser"]["actions"]
        self.assertEqual([step["text"] for step in checked if step["type"] == "expect_text_exact"],
                         ["4", "4", "6"])
        self.assertEqual([step["type"] for step in checked[:3]], ["fill", "click", "expect_text_exact"])

    def test_static_transitions_validate_together_without_inventing_initial_output(self):
        goal = "Clicking #assign updates the roster. Clicking #release clears it."
        steps = [
            ["fill", "#name", "Morgan"],
            ["click_expect_change", "#assign", "#active", "Morgan"],
            ["click_expect_change", "#release", "#active", ""],
        ]
        raw = Design(design="Check roster changes", browser={"actions": steps}).model_dump()
        checked = EngineeringRun._check_design(raw, goal, manifest=("index.html",), entry=".")
        self.assertEqual(checked["browser"]["actions"][-1], {
            "type": "click_expect_change", "selector": "#release", "result_selector": "#active", "text": "",
        })
        raw["browser"]["actions"].append(["expect_text_exact", "#active", "Morgan"])
        with self.assertRaisesRegex(InvalidReport, "Checks 3 and 4 disagree"):
            EngineeringRun._check_design(raw, goal, manifest=("index.html",), entry=".")

    def test_static_transition_rejects_duplicate_click_and_misdirected_numeric_check(self):
        goal = "Clicking #send appends an entry. #total displays the number of entries as an integer."
        cases = (
            ([["click", "#send"], ["click_expect_change", "#send", "#total", "1"]], "both click"),
            ([["click_expect_change", "#send", "#entries", "1"],
              ["expect_text_exact", "#total", "1"]], "named numeric display"),
        )
        for actions, message in cases:
            with self.subTest(actions=actions), self.assertRaisesRegex(InvalidReport, message):
                design = Design(design="Verify entry is added", browser={"actions": actions}).model_dump()
                EngineeringRun._check_design(design, goal, manifest=("index.html",), entry=".")

    async def test_static_design_retries_duplicate_clicks_separated_by_assertions(self):
        cases = (
            ("Clicking #publish adds a postcard. #published shows the number as an integer.",
             "#message", "#publish", "#preview article", "#published", "Harbor at dawn"),
            ("Clicking #reserve submits the reservation. #seats displays reservations as an integer.",
             "#guest", "#reserve", "#confirmation", "#seats", "Rowan Vega"),
        )
        for requirements, field, control, detail, result, sample in cases:
            with self.subTest(control=control):
                goal = f"{requirements} Use exactly index.html, styles.css and app.js."
                fill = ["fill", field, sample]
                click = ["click", control]
                detail_check = ["expect_text_exact", detail, sample]
                transition = ["click_expect_change", control, "1"]
                invalid = [fill, click, detail_check, transition]
                corrected = [fill, transition, detail_check]
                calls = []
                events = []

                async def generate(**kwargs):
                    calls.append(kwargs["system"])
                    actions = invalid if len(calls) == 1 else corrected
                    return SimpleNamespace(text=json.dumps({"design": "Check one submission",
                                                            "browser": {"actions": actions}}),
                                           provider="local", model="fixture", simulated=False, input_tokens=1,
                                           output_tokens=1, cost_usd=0, latency_ms=1)

                broker = SimpleNamespace(call=AsyncMock(return_value={"base": "f" * 64, "files": [], "wheels": []}))
                runner = EngineeringRun(broker, SimpleNamespace(generate=generate), AgentRegistry.load())
                budget = RunBudget()
                emit = lambda kind, data: events.append((kind, data))
                plan = await runner.prepare(goal, [], "engineering", budget, emit)
                outcome = await runner.execute_step(plan.nodes[0], plan=plan, goal=goal, context=[], prior={},
                                                    budget=budget, project="fixture", run_id="fixture", emit=emit)
                self.assertEqual(len(calls), 2)
                self.assertIn("Actions 2 and 4 both click the same control", calls[1])
                self.assertIn(("engineering.proposal_rejected",
                               {"node_id": "design", "category": "browser_duplicate_click"}), events)
                self.assertEqual(outcome["design"]["browser"]["actions"], [
                    {"type": "fill", "selector": field, "text": sample},
                    {"type": "click_expect_change", "selector": control, "result_selector": result, "text": "1"},
                    {"type": "expect_text_exact", "selector": detail, "text": sample},
                ])

    def test_static_plan_preserves_a_second_click_with_a_distinct_intermediate_result(self):
        goal = "Clicking #mark updates #marked. #marked shows the total as a number."
        plan = Design(design="Verify two changes", browser={"actions": [
            ["click", "#mark"],
            ["expect_text_exact", "#marked", "1"],
            ["click_expect_change", "#mark", "2"],
        ]}).model_dump()
        checked = EngineeringRun._check_design(plan, goal, manifest=("index.html",), entry=".")
        self.assertEqual([action["type"] for action in checked["browser"]["actions"]],
                         ["click", "expect_text_exact", "click_expect_change"])

    def test_fixed_step_plan_keeps_user_inputs_and_rejects_invented_operand(self):
        raw = Design(design="Verify selection", browser={"actions": [
            ["fill", "#quantity", "1"], ["click_expect_change", "#add", "#selected", "1"],
        ]}).model_dump()
        goal = "#add adds one to #selected."
        with self.assertRaisesRegex(InvalidReport, "unspecified input"):
            EngineeringRun._check_design(raw, goal, manifest=("index.html",), entry=".")
        checked = EngineeringRun._check_design(raw, goal + " Enter the batch in the quantity field.",
                                               manifest=("index.html",), entry=".")
        self.assertEqual(checked["browser"]["actions"][0]["selector"], "#quantity")

    def test_short_transition_binds_the_unique_requested_numeric_display(self):
        raw = Design(design="Verify articles", browser={"actions": [
            ["click_expect_change", "#add", "1"],
            ["expect_text_exact", "#articles article", "Draft"],
        ]}).model_dump()
        goal = "Clicking #add appends an article. #total displays the collection size as a number."
        checked = EngineeringRun._check_design(raw, goal, manifest=("index.html",), entry=".")
        self.assertEqual(checked["browser"]["actions"][0]["result_selector"], "#total")
        with self.assertRaisesRegex(InvalidReport, "declared numeric output"):
            EngineeringRun._check_design(raw, goal + " #sum shows a value as an integer.",
                                         manifest=("index.html",), entry=".")

    def test_static_plan_checks_the_declared_item_as_well_as_the_count(self):
        goal = ("Enter a seed name in #seed. Clicking #plant appends it as an li in #bed. "
                "#tally displays the number of seedlings as an integer.")
        actions = [
            ["fill", "#seed", "Basil"],
            ["click_expect_change", "#plant", "1"],
        ]

        def check(actions):
            raw = Design(design="Verify the planting board", browser={"actions": actions}).model_dump()
            return EngineeringRun._check_design(
                raw, goal, manifest=("index.html",), entry=".")["browser"]["actions"]

        result = check(actions)
        self.assertEqual(result[1]["result_selector"], "#tally")
        self.assertEqual(result[2:], [
            {"type": "expect_text_exact", "selector": "#bed li:last-child", "text": "Basil"},
        ])
        self.assertEqual(check(actions + [["expect_text_exact", "#bed li:last-child", "Basil"]]), result)
        self.assertEqual(check([actions[0], ["click", "#plant"], ["expect_text_exact", "#tally", "1"]]), result)
        with self.assertRaisesRegex(InvalidReport, "Fill #seed"):
            check([["fill", "#unrelated", "Basil"], actions[1]])

    def test_static_plan_keeps_explicit_repeated_clicks(self):
        goal = "Click #unlock twice to display Ready."
        design = Design(design="Verify repeated click", browser={"actions": [
            ["click", "#unlock"], ["click_expect_change", "#unlock", "#state", "Ready"],
        ]}).model_dump()
        checked = EngineeringRun._check_design(design, goal, manifest=("index.html",), entry=".")
        self.assertEqual([action["type"] for action in checked["browser"]["actions"]],
                         ["click", "click_expect_change"])

    def test_static_plan_preserves_requested_async_state_progression(self):
        goal = "Clicking #publish shows Sending before it automatically becomes Sent."
        raw = Design(design="Verify async response", browser={"actions": [
            ["click_expect_change", "#publish", "#status", "Sending"],
            ["expect_text_exact", "#status", "Sent"],
        ]}).model_dump()
        checked = EngineeringRun._check_design(raw, goal, manifest=("index.html",), entry=".")
        self.assertEqual([action["text"] for action in checked["browser"]["actions"]], ["Sending", "Sent"])

    def test_generated_exact_check_rejects_requested_element_markup_as_text(self):
        goal = "Clicking #include adds the title as an article in #panel."
        transition = ["click_expect_change", "#include", "#panel", "<article>Memo</article>"]
        raw = Design(design="Verify new article", browser={"actions": [transition]}).model_dump()
        with self.assertRaisesRegex(InvalidReport, "expects HTML markup"):
            EngineeringRun._check_design(raw, goal, manifest=("index.html",), entry=".")
        literal = goal + " The visible literal text is <article>Memo</article>."
        self.assertEqual(EngineeringRun._check_design(raw, literal, manifest=("index.html",), entry=".")
                         ["browser"]["actions"][0]["text"], transition[-1])

    def test_change_from_last_requires_a_known_result_after_the_last_click(self):
        raw = Design(design="Verify output", browser={"actions": [
            ["expect_text_exact", "#result", "4"],
            ["click", "#other"],
            ["change_from_last", "#apply", "#result", "6"],
        ]}).model_dump()
        with self.assertRaisesRegex(InvalidReport, "Assert a different exact result"):
            EngineeringRun._check_design(raw, "Clicking #apply updates #result.")

    async def _assert_focused_page_target(self, content, actions, failure, target, *, repair_round=0):
        previous = [dict(HTML, content=content),
                    {"path": "widget.js", "content": "const active = false;", "expected_sha256": None}]
        design = {"browser": dict(BROWSER, actions=actions), "single_file": False,
                  "source_files": [row["path"] for row in previous]}
        frozen = json.dumps(design)
        adapter = EngineeringRun(None, SimpleNamespace(), AgentRegistry.load())
        adapter._fits = lambda _step, _system, data, *_args, **_kwargs: "target_file" in data
        adapter._model = AsyncMock(return_value=previous)
        budget, emit = RunBudget(), lambda *_: None
        goal = "Repair the dashboard widget"
        plan = await adapter.prepare(goal, [], "engineering", budget, emit)
        await adapter._implementation(plan.nodes[2], goal, design, {"files": [], "wheels": []}, budget, emit,
                                      previous=previous, failure=failure, repair_round=repair_round)
        adapter._model.assert_awaited_once()
        prompt = adapter._model.await_args.args[2]
        self.assertEqual(prompt["target_file"], target)
        self.assertEqual(prompt["failure_evidence"], failure)
        self.assertEqual(prompt["design"]["browser"], json.loads(frozen)["browser"])
        self.assertEqual(json.dumps(design), frozen)

    async def test_focused_preview_failure_outranks_successful_script_check_and_rotates_on_stall(self):
        from execution.delivery import preview_asset_error

        commands = [{"argv": ["node", "--check", "widget.js"], "exit_code": 0}]
        actions = BROWSER["actions"]
        valid = '<h1>Verified</h1><script src="widget.js"></script>'
        for broken in ('<link rel="stylesheet" href="/colors.css">' + valid,
                       valid.replace('src="widget.js"', 'src="/widget.js"')):
            with self.subTest(broken=broken):
                error = preview_asset_error({"index.html": broken.encode(), "widget.js": b""}, "", ["index.html"])
                self.assertTrue(error)
                failure = _repair_evidence({"commands": commands, "error": error}, actions)
                await self._assert_focused_page_target(broken, actions, failure, "index.html")
                await self._assert_focused_page_target(valid, actions, failure, "widget.js")
                setback = dict(json.loads(failure), rolled_back={"changes": [{"path": "index.html"}]})
                await self._assert_focused_page_target(broken, actions, json.dumps(setback), "widget.js", repair_round=1)

    async def test_focused_caption_failure_requires_observed_markup_and_frozen_click(self):
        markup = ('<input id="name"><button id="apply"><span>Apply</span>\n  <span>+</span></button>'
                  '<output id="result"></output><script src="widget.js"></script>')
        actions = [{"type": "fill", "selector": "#name", "text": "Green"},
                   {"type": "expect_text_exact", "selector": "#apply", "text": "Apply"},
                   {"type": "click_expect_change", "selector": "#apply", "result_selector": "#result", "text": "Green"}]
        result = {"commands": [{"argv": ["node", "--check", "widget.js"], "exit_code": 0}],
                  "browser": {"error": "browser_assertion_failed", "viewports": [
                      {"width": width, "document_width": width, "status": 200, "checks": [
                          {"type": "http_status", "passed": True}, {"type": "fill", "passed": True},
                          {"type": "expect_text_exact", "passed": False, "observed_text": "Apply\n  +",
                           "failure_reason": "text_mismatch"},
                          {"type": "click_expect_change", "passed": False, "skipped": True},
                      ]} for width in (390, 1280)]}}
        failure = _repair_evidence(result, actions)
        await self._assert_focused_page_target(markup, actions, failure, "index.html", repair_round=2)
        await self._assert_focused_page_target(markup.replace("<span>+</span>", ""), actions, failure, "widget.js")
        await self._assert_focused_page_target(markup + '<i id="apply"></i>', actions, failure, "widget.js")
        other_click = actions[:2] + [dict(actions[2], selector="#another")]
        await self._assert_focused_page_target(markup, other_click, failure, "widget.js")
        stale = _repair_evidence(result, [actions[0], dict(actions[1], text="App"), actions[2]])
        await self._assert_focused_page_target(markup, actions, stale, "widget.js")
        fault = {"path": "unresolved.js", "kind": "TypeError", "line": 3}
        conflict = json.loads(failure)
        conflict["browser"]["viewports"][0]["script_error"] = fault
        await self._assert_focused_page_target(markup, actions, json.dumps(conflict), "widget.js")
        result["browser"]["viewports"][1]["checks"][2]["observed_text"] = "Something else"
        await self._assert_focused_page_target(markup, actions, _repair_evidence(result, actions), "widget.js")

    async def test_observed_static_text_failure_starts_with_a_bounded_repair(self):
        previous = [
            HTML,
            {"path": "main.js", "content": 'const total = (count) => count + 2;',
             "expected_sha256": None},
        ]
        failure = json.dumps({
            "commands": [{"argv": ["node", "--check", "main.js"], "exit_code": 0}],
            "browser": {"error": "browser_assertion_failed"},
            "failed_actions": [{"width": 390, "action_number": 2,
                                "action": {"type": "expect_text_exact", "selector": "#total", "text": "6"},
                                "observed_text": "5"}],
        })
        calls = []

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            calls.append(data)
            self.assertEqual(data["target_file"], "main.js")
            self.assertEqual(data["failure_evidence"], failure)
            self.assertEqual(data["sibling_paths"], ["index.html"])
            return SimpleNamespace(text=json.dumps({"replacements": [{"old": "count + 2", "new": "count * 2"}]}),
                                   provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        plan = await adapter.prepare("Update the running total", [], "engineering", budget, emit)
        design = {"browser": BROWSER, "source_files": ["index.html", "main.js"], "single_file": False}
        result = await adapter._implementation(plan.nodes[2], "Update the running total", design,
                                                {"files": [], "wheels": []}, budget, emit,
                                                previous=previous, failure=failure)
        self.assertEqual(result[0], HTML)
        self.assertIn("count * 2", result[1]["content"])
        self.assertEqual(len(calls), 1)

    async def test_repair_localizes_the_observed_script_error_only_to_the_rejected_draft(self):
        from orchestration.browser_submit_repair import script_fault, script_fault_excerpt
        source = "var label = 3;\nfunction label(){return 2}\nconst x = label();"
        fault = {"path": "ui.js", "kind": "TypeError", "line": 3}
        row = {"failed_checks": ["click_expect_change"], "script_error": fault}

        def evidence(*rows):
            return json.dumps({"browser": {"error": "browser_assertion_failed", "viewports": rows}})

        self.assertIsNone(script_fault(evidence(row), {"other.js": source}))
        self.assertIsNone(script_fault(evidence(row, dict(row, script_error=dict(fault, line=2))), {"ui.js": source}))
        self.assertIsNone(script_fault(evidence(row), {"ui.js": "short"}))
        excerpt = script_fault_excerpt(source, script_fault(evidence(row), {"ui.js": source}))
        self.assertIn("const x", excerpt["near_failed_line"])

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            self.assertEqual(data["script_error"]["possible_redeclarations"], {"label": [1, 2]})
            self.assertEqual(data["script_error"]["statement"], "const x = label();")
            self.assertEqual(data["current_source"], source)
            return SimpleNamespace(text=json.dumps({"replacements": [{"old": "var label", "new": "var count"}]}),
                                   provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        plan = await adapter.prepare("Repair the widget", [], "engineering", budget, emit)
        design = {"browser": BROWSER, "source_files": ["index.html", "ui.js"], "single_file": False}
        result = await adapter._implementation(plan.nodes[2], "Repair the widget", design,
                                                {"files": [], "wheels": []}, budget, emit,
                                                previous=[HTML, {"path": "ui.js", "content": source,
                                                                 "expected_sha256": None}], failure=evidence(row))
        self.assertEqual(result[0], HTML)
        self.assertEqual(result[1]["content"], source.replace("var label", "var count"))

    async def test_rejected_focused_repair_switches_to_complete_source_edits(self):
        script = {"path": "app.js", "content": 'let status = "Pending";', "expected_sha256": None}
        failure = json.dumps({"browser": {"error": "browser_assertion_failed"}, "failed_actions": [
            {"action": {"type": "expect_text_exact", "selector": "#status", "text": "Ready"}},
        ]})
        design = {"browser": BROWSER, "source_files": ["index.html", "app.js"], "single_file": False}
        prompts = []

        async def generate(**kwargs):
            prompt = json.loads(kwargs["prompt"])
            prompts.append(prompt)
            if "target_file" in prompt:
                output = {"replacements": [{"old": "missing anchor", "new": "Ready"}]}
            else:
                output = {"edits": [{"path": "app.js", "content": 'let status = "Ready";'}]}
            return SimpleNamespace(text=json.dumps(output), provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget()
        plan = await adapter.prepare("Update the status card", [], "engineering", budget, lambda *_: None)
        edits = await adapter._implementation(plan.nodes[2], "Update the status card", design,
                                              {"files": [], "wheels": []}, budget, lambda *_: None,
                                              previous=[HTML, script], failure=failure)
        self.assertEqual([prompt.get("target_file") for prompt in prompts], ["app.js", "app.js", None])
        self.assertEqual(prompts[-1]["design"]["browser"], BROWSER)
        self.assertEqual(edits, [HTML, dict(script, content='let status = "Ready";')])

    async def test_repair_can_try_another_file_after_context_is_exhausted(self):
        script = {"path": "app.js", "content": "const saved = false;", "expected_sha256": None}
        calls = []

        async def generate(**kwargs):
            target = json.loads(kwargs["prompt"])["target_file"]
            calls.append(target)
            if target == "index.html":
                raise ProviderUnavailable("Context exhausted", reason="local_context")
            return SimpleNamespace(text='{"replacements":[{"old":"false","new":"true"}]}',
                                   provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        runner = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        runner._fits = lambda _step, _system, data, *_args, **_kwargs: "target_file" in data
        budget, emit = RunBudget(), lambda *_: None
        plan = await runner.prepare("Update the status card", [], "engineering", budget, emit)
        edits = await runner._implementation(
            plan.nodes[2], "Update the status card",
            {"browser": BROWSER, "source_files": ["index.html", "app.js"], "single_file": False},
            {"files": [], "wheels": []}, budget, emit, previous=[HTML, script],
            failure='{"error":"index.html could not render status"}',
        )
        self.assertEqual(calls, ["index.html", "app.js"])
        self.assertEqual(edits, [HTML, dict(script, content="const saved = true;")])

    async def test_truncated_browser_repair_can_use_an_exact_edit_to_a_failed_file(self):
        previous = [HTML, {"path": "main.js", "content": 'const label = "Pending";',
                           "expected_sha256": None}]
        calls = []
        truncated = True

        async def generate(**kwargs):
            prompt = json.loads(kwargs["prompt"])
            calls.append(prompt)
            if len(calls) == 1:
                self.assertNotIn("target_file", prompt)
                if truncated:
                    raise ProviderUnavailable("Truncated source rewrite", reason="output_limit")
                return SimpleNamespace(text='{"edits":[]}', provider="local", model="fixture",
                                       simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)
            self.assertEqual(prompt["target_file"], "main.js")
            self.assertIn("exact text", prompt["failure_evidence"])
            return SimpleNamespace(text=json.dumps({"replacements": [{"old": '"Pending"', "new": '"Ready"'}]}),
                                   provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget()
        emit = lambda *_: None
        plan = await adapter.prepare("Fix the status card", [], "engineering", budget, emit)
        design = {"browser": BROWSER, "source_files": ["index.html", "main.js"], "single_file": False}
        for truncated in (True, False):
            with self.subTest(truncated=truncated):
                calls.clear()
                repairs = await adapter._implementation(plan.nodes[2], "Fix the status card", design,
                                                        {"files": [], "wheels": []}, budget, emit, previous=previous,
                                                        failure="main.js: expected exact text Ready")
                self.assertEqual(repairs[0], HTML)
                self.assertEqual(repairs[1]["content"], 'const label = "Ready";')
                self.assertEqual(len(calls), 2)

    def test_exact_empty_result_is_observable_before_a_named_action(self):
        goal = 'Build an interactive display. Click "Stage".'
        empty = {"type": "expect_text_exact", "selector": "#state", "text": ""}
        click = {"type": "click", "selector": '[aria-label="Stage"]'}
        ready = dict(empty, text="Ready")
        design = {"browser": dict(BROWSER, actions=[empty, click, ready]),
                  "single_file": False, "build_outputs": []}
        self.assertEqual(EngineeringRun._check_design(design, goal)["browser"]["actions"], [empty, click, ready])
        design["browser"]["actions"] = [empty, click, empty]
        with self.assertRaisesRegex(InvalidReport, "observable"):
            EngineeringRun._check_design(design, goal)
        design["browser"]["actions"] = [dict(empty, type="expect_text"), click, ready]
        with self.assertRaisesRegex(InvalidReport, "Invalid browser design"):
            EngineeringRun._check_design(design, goal)

    def test_explicit_interactive_request_requires_post_action_evidence(self):
        def check(goal, actions):
            design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "build_outputs": []}
            return EngineeringRun._check_design(design, goal)["browser"]["actions"]

        initial = {"type": "expect_text_exact", "selector": "#preview", "text": "Waiting"}
        create = {"type": "click", "selector": "#apply"}
        clear = {"type": "click", "selector": "#clear"}
        changed = {"type": "expect_text_exact", "selector": "#preview", "text": "Updated"}
        empty = {"type": "expect_text_exact", "selector": "#preview", "text": "Empty"}
        navigation = {"type": "navigate", "path": "/"}
        for goal in ("Build an interactive stencil preview.", "בנה דף תצוגה אינטראקטיבי."):
            for actions in ([initial], [initial, create, initial], [create, navigation, changed]):
                with self.subTest(goal=goal, actions=actions):
                    with self.assertRaisesRegex(InvalidReport, "observable"):
                        check(goal, actions)
            self.assertEqual(check(goal, [initial, create, changed]), [initial, create, changed])

        goal = "Build a page for stencil previews. Users click #apply and then click #clear."
        for actions in ([initial, create, changed], [initial, create, clear, empty]):
            with self.subTest(actions=actions), self.assertRaisesRegex(InvalidReport, "observable"):
                check(goal, actions)
        good = [initial, create, changed, clear, empty]
        self.assertEqual(check(goal, good), good)
        self.assertEqual(check("Build a static stencil reference page.", [initial]), [initial])

    def test_interactive_model_plan_cannot_treat_static_heading_as_an_effect(self):
        goal = "Build an interactive occupancy display. A visitor can click #mark."
        trigger = {"type": "click", "selector": "#mark"}

        def text(selector, value, exact=True):
            return {"type": "expect_text_exact" if exact else "expect_text",
                    "selector": selector, "text": value}

        before = text("#output", "Vacant")
        after = text("#output", "Occupied")
        title = text("h1", "Room occupancy")
        for actions in (
            [trigger, title], [before, trigger, title], [trigger, before, after],
            [before, trigger, text("#output", "Vac", exact=False)],
            [text("#output", "Vacant", exact=False), trigger, text("#output", "Occupied", exact=False)],
        ):
            design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "build_outputs": []}
            with self.subTest(actions=actions), self.assertRaisesRegex(InvalidReport, "observable"):
                EngineeringRun._check_design(design, goal)

        for actions in ([before, trigger, after], [before, trigger, text("#output", "Occ", exact=False)]):
            design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "build_outputs": []}
            self.assertEqual(EngineeringRun._check_design(design, goal)["browser"]["actions"], actions)

    def test_grouped_control_ids_cannot_be_renamed_in_both_source_and_checks(self):
        from orchestration.engineering import _requested_control_selectors

        for goal in ("Use #raise and #lower buttons to update #reading.",
                     "Provide buttons: `#raise`, `#lower`. Show output in #reading.",
                     "בנה מד עם הכפתורים #raise ו־#lower ועדכן את #reading."):
            self.assertEqual(_requested_control_selectors(goal), {"#raise", "#lower"})
            for second in ("#lower", "#alias"):
                plan = Design(design="Display measurement", browser={"actions": [
                    ["click_expect_change", "#raise", "#reading", "5"],
                    ["click_expect_change", second, "#reading", "0"],
                ]}).model_dump()
                if second == "#lower":
                    EngineeringRun._check_design(plan, goal)
                else:
                    with self.assertRaisesRegex(InvalidReport, "Missing change evidence for #lower"):
                        EngineeringRun._check_design(plan, goal)
        self.assertEqual(_requested_control_selectors("Show #one and #two as output fields."), set())
        self.assertEqual(_requested_control_selectors("Use #first, #middle, and #last buttons."),
                         {"#first", "#middle", "#last"})

    def test_quoted_control_takes_precedence_over_a_title_case_descriptor(self):
        from orchestration.engineering import _requested_control_labels

        for request in ('Create a French button labeled "Valider" and a Back button.',
                        'Create a Primary control called “Valider” and a Back button.',
                        'Create a Compact button "Valider" and a Back button.'):
            with self.subTest(request=request):
                self.assertEqual(_requested_control_labels(request), {"valider", "back"})
        self.assertEqual(_requested_control_labels('A Forward button and a Back button.'), {"forward", "back"})
        self.assertEqual(_requested_control_labels('A French button. Label another button "Help".'),
                         {"french", "help"})

    def test_observed_non_latin_captions_can_bind_multiple_exact_results(self):
        from orchestration.engineering import _ground_button_checks

        goal = "בנה דף עם לחצן ״בהיר״ וכפתור ״כהה״."
        captions = [["expect_text_exact", "#lite", "בהיר"], ["expect_text_exact", "#night", "כהה"]]
        first = [["click", "#lite"], ["expect_text_exact", "#shade", "לבן"]]
        second = [["click", "#night"], ["expect_text_exact", "#shade", "שחור"]]
        def validate(actions):
            grounded = _ground_button_checks({"browser": {"actions": actions}}, goal)
            return EngineeringRun._check_design(
                {"browser": dict(BROWSER, actions=grounded["browser"]["actions"]),
                 "single_file": False, "build_outputs": []}, goal)
        result = validate(captions + first + second)
        actions = result["browser"]["actions"]
        self.assertEqual([a["text"] for a in actions if a["type"] == "click_expect_change"], ["לבן", "שחור"])
        for bad in [captions[:1] + first + second, captions + first + first,
                    captions + first + [second[0], first[1]]]:
            with self.subTest(bad=bad), self.assertRaises(InvalidReport):
                validate(bad)

    def test_multiword_button_aliases_require_the_exact_caption_and_cannot_collide(self):
        from orchestration.engineering import _ground_button_checks

        goal = 'Button "Save copy" stores a copy. Button "Read back" restores it.'
        for selector, label in (("#saveCopy", "Save copy"), ("#read_back", "Read back")):
            change = ["click_expect_change", selector, "#note", "Done"]
            raw = {"browser": {"actions": [change]}}
            checked = _ground_button_checks(raw, goal)
            self.assertEqual(checked["browser"]["actions"], [["expect_text_exact", selector, label], change])
        ambiguous = {"browser": {"actions": [["click_expect_change", "#readBack", "#text", "Restored"]]}}
        self.assertEqual(_ground_button_checks(ambiguous, goal + ' Button "Readback" checks format.'), ambiguous)

    def test_each_naturally_named_control_needs_its_own_bound_result(self):
        def expect(selector, value):
            return {"type": "expect_text_exact", "selector": selector, "text": value}

        bright = {"type": "click", "selector": "#action1"}
        dim = {"type": "click", "selector": 'button[aria-label="Dim"]'}
        other = {"type": "click", "selector": "#dim"}  # The ID alone is not the requested label.
        low = expect("#light", "Low")
        high = expect("#light", "High")
        title = expect("h1", "Light panel")
        for goal in ('Build a light panel with a "Brighten" button and a "Dim" button.',
                     'Build a light panel with a Brighten button and a Dim button.',
                     'Build a light panel with "Brighten" and "Dim" buttons.',
                     'Build a light panel. Click Brighten and click Dim.',
                     'Build a light panel. Press "Brighten", then tap "Dim".',
                     'בנה לוח תאורה. לחצו על ״Brighten״ ואז לחצו על ״Dim״.',
                     'בנה לוח תאורה עם כפתור ״Brighten״ וכפתור ״Dim״.'):
            for actions in ([expect("#action1", "Brighten"), low, bright, high],
                            [expect("#action1", "Brighten"), low, bright, high, other, low],
                            [expect("#action1", "Brighten"), low, bright, high, dim, title]):
                design = {"browser": dict(BROWSER, actions=actions), "single_file": False, "build_outputs": []}
                with self.subTest(goal=goal, actions=actions), self.assertRaisesRegex(InvalidReport, "observable"):
                    EngineeringRun._check_design(design, goal)
            good = [expect("#action1", "Brighten"), low, bright, high, dim, low]
            design = {"browser": dict(BROWSER, actions=good), "single_file": False, "build_outputs": []}
            self.assertEqual(EngineeringRun._check_design(design, goal)["browser"]["actions"], good)

    async def test_resume_does_not_verify_or_deliver_a_load_only_interactive_plan(self):
        evidence = {"ticket": "old", "ok": True, "commands": [], "browser": {"passed": True},
                    "source_sha256": "d" * 64}
        delivery = {"source_sha256": evidence["source_sha256"], "preview_url": "/preview"}
        broker = SimpleNamespace(call=AsyncMock(side_effect=[evidence, delivery]))
        adapter = EngineeringRun(broker, SimpleNamespace(generate=AsyncMock()), AgentRegistry.load())
        budget = RunBudget()
        goal = "Build an interactive stencil preview."
        plan = await adapter.prepare(goal, [], "engineering", budget, lambda *_: None)
        prior = {"design": {"design": {"browser": BROWSER}, "workspace": {"base": "c" * 64}},
                 "implementation": {"edits": [HTML]},
                 "verification": {"evidence": evidence, "edits": [HTML]}}
        for step in plan.nodes[2:]:
            with self.subTest(step=step.id):
                with self.assertRaises(ExecutionError) as rejected:
                    await adapter.execute_step(
                        step, plan=plan, goal=goal, context=[], prior=prior, budget=budget,
                        project="fixture", run_id="fixture", emit=lambda *_: None,
                    )
                self.assertEqual(rejected.exception.code, "checks_failed")
        broker.call.assert_not_awaited()
        adapter.gateway.generate.assert_not_awaited()

    async def test_resumed_ticket_cannot_certify_a_click_without_an_observed_change(self):
        goal = "Build an interactive occupancy display."
        broker = SimpleNamespace(call=AsyncMock(return_value={"source_sha256": "d" * 64}))
        adapter = EngineeringRun(broker, None, AgentRegistry.load())
        budget = RunBudget()
        plan = await adapter.prepare(goal, [], "engineering", budget, lambda *_: None)
        actions = [{"type": "click", "selector": "#mark"},
                   {"type": "expect_text_exact", "selector": "h1", "text": "Occupancy"}]
        evidence = {"ticket": "old", "ok": True, "commands": [], "browser": {"passed": True},
                    "source_sha256": "d" * 64}
        prior = {"design": {"design": {"browser": dict(BROWSER, actions=actions)}, "workspace": {"base": "c" * 64}},
                 "verification": {"evidence": evidence, "edits": [HTML]}}
        with self.assertRaises(ExecutionError) as rejected:
            await adapter.execute_step(
                plan.nodes[-1], plan=plan, goal=goal, context=[], prior=prior, budget=budget,
                project="fixture", run_id="fixture", emit=lambda *_: None,
            )
        self.assertEqual(rejected.exception.code, "checks_failed")
        broker.call.assert_not_awaited()

    def test_storage_fallback_requires_matching_proof_on_current_and_retained_checks(self):
        check = {"require_storage_fallback": True}
        request = {"test_only": True, "browser": check}
        result = {"ok": True, "source_sha256": "a" * 64,
                  "verification_sha256": verification_digest("one", request, [check])}
        verified = {"passed": True, "storage_fallback": "verified"}
        for current, retained in ((verified, {"passed": True}), ({"passed": True}, verified)):
            with self.assertRaises(ExecutionError) as error:
                EngineeringRun._check_evidence("one", request, [check],
                                               {**result, "browser": current, "browser_replays": [retained]})
            self.assertEqual(error.exception.code, "invalid_evidence")
        EngineeringRun._check_evidence("one", request, [check],
                                       {**result, "browser": verified, "browser_replays": [verified]})

    async def test_durable_backend_contract_follows_the_request_and_requires_broker_proof(self):
        goal = "שמור את הרשומות במסד נתונים גם לאחר הפעלה מחדש של השרת"
        self.assertTrue(EngineeringRun._requires_service_state(goal, None))
        self.assertFalse(EngineeringRun._requires_service_state("Keep the draft after reloading the page", None))
        checks = [
            {"method": "GET", "path": "/records", "status": 200, "expect": {"count": 0}},
            {"method": "POST", "path": "/records", "status": 200, "request": {"name": "sample"}, "expect": {}},
            {"method": "GET", "path": "/records", "status": 200, "expect": {"count": 1}},
        ]
        design = {"browser": {"server": "python", "entry": "server.py", "api_checks": checks},
                  "single_file": True, "build_outputs": []}
        plan = EngineeringRun._check_delivery_design(design, goal, require_state=True, manifest=(), entry=None)
        self.assertTrue(plan["browser"]["require_service_state"])
        self.assertTrue(EngineeringRun._requires_service_state("Add a search field", plan))
        self.assertNotIn("require_service_state", design["browser"])
        proof = {"ok": True, "commands": [], "browser": {"passed": True}, "source_sha256": "a" * 64,
                 "archive_sha256": "f" * 64, "ticket": "fixture"}
        request = EngineeringRun._verification_request("b" * 64, [], plan, None, False)
        proof["verification_sha256"] = verification_digest("proj", request, [])
        broker = SimpleNamespace(call=AsyncMock(return_value=proof))
        adapter = EngineeringRun(broker, SimpleNamespace(), AgentRegistry.load())
        with self.assertRaisesRegex(ExecutionError, "required verification evidence"):
            await adapter._verify("proj", SimpleNamespace(id="verification"), "b" * 64, [], plan, lambda *_: None)
        proof["browser"]["service_state"] = "restored"
        self.assertIs(await adapter._verify(
            "proj", SimpleNamespace(id="verification"), "b" * 64, [], plan, lambda *_: None), proof)

    def test_single_file_response_accepts_an_exact_path_envelope(self):
        edit = {"path": "./app.js", "content": "const saved = true;\n"}
        for raw in (json.dumps({"edits": [edit]}), json.dumps(edit)):
            with self.subTest(raw=raw):
                self.assertEqual(_one_source_proposal(raw, "app.js"),
                                 {"edits": [{"path": "app.js", "content": edit["content"]}]})
                with self.assertRaisesRegex(ValueError, "requested file only"):
                    _one_source_proposal(raw, "index.html")
                self.assertEqual(_one_source_proposal(raw, "data.json")["edits"][0]["content"], raw + "\n")

    def test_textual_source_actions_recover_only_the_selected_file(self):
        matching = {"action": "write_source", "path": "index.html", "content": "<p>Ready</p>"}
        sibling = {"action": "write_source", "path": "app.js", "content": "const ready = true;"}
        text = json.dumps({"actions": [sibling, matching]})
        self.assertEqual(_one_source_proposal(text, "index.html"),
                         {"edits": [{"path": "index.html", "content": "<p>Ready</p>"}]})
        for actions in ([sibling], [matching, matching], [matching, {"action": "read_source", "path": "other"}]):
            with self.subTest(actions=actions), self.assertRaises(InvalidReport):
                _one_source_proposal(json.dumps({"actions": actions}), "index.html")

    async def test_one_file_generation_retries_a_filename_placeholder(self):
        responses = iter(("`app.js`", "document.addEventListener('click', render);"))
        instructions = []

        async def generate(**kwargs):
            instructions.append(kwargs["system"])
            return SimpleNamespace(text=next(responses), provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Build a website", [], "engineering", RunBudget(), lambda *_: None)
        design = {"single_file": True, "browser": {"server": "node", "entry": "app.js"}}
        edits = await adapter._implementation(
            plan.nodes[1], "Build a website", design, {"files": [], "wheels": []}, RunBudget(), lambda *_: None,
        )
        self.assertEqual(len(instructions), 2)
        self.assertIn("filename placeholder", instructions[1])
        self.assertEqual(edits[0]["content"], "document.addEventListener('click', render);\n")
        self.assertEqual(_one_source_proposal("notes.txt", "notes.txt")["edits"][0]["content"], "notes.txt\n")

    def test_source_proposal_extracts_the_requested_file_from_a_files_envelope(self):
        html = '<input name="item">'
        envelope = {"actions": [["click", "#wrong"]], "files": [
            {"path": "index.html", "content": html}, {"path": "app.js", "content": "let count = 0;"},
        ]}
        self.assertEqual(_one_source_proposal(json.dumps(envelope), "index.html"),
                         {"edits": [{"path": "index.html", "content": html}]})
        envelope["files"].append({"path": "./index.html", "content": "<p>Duplicate</p>"})
        with self.assertRaisesRegex(InvalidReport, "exactly one source proposal"):
            _one_source_proposal(json.dumps(envelope), "index.html")
        malformed = '{"files": [{"path": "index.html", "content": "<input>"},'
        with self.assertRaisesRegex(InvalidReport, "valid file envelope"):
            _one_source_proposal(malformed, "index.html")
        single = json.dumps({"type": "file", "path": "ui.mjs", "content": "export const x = 1;"})
        self.assertEqual(_one_source_proposal(single, "ui.mjs")["edits"][0]["content"], "export const x = 1;")
        for malformed in (single + "\n" + single, single.replace("ui.mjs", "other.mjs")):
            with self.assertRaises(InvalidReport):
                _one_source_proposal(malformed, "ui.mjs")

    def test_source_proposal_selects_only_an_unambiguous_labeled_block(self):
        page = "```html\n<p>Example</p>\n```"
        script = "```javascript\nconst total = 0;\n```"
        styles = "```css\np { margin: 0 }\n```"
        for extra in ("\n```\n```\n```", "\n```\n\n```  \n"):
            self.assertEqual(_one_source_proposal(styles + extra, "theme.css")["edits"][0]["content"],
                             "p { margin: 0 }\n")
        with self.assertRaises(InvalidReport):
            _one_source_proposal(styles + "\n```\n.hidden { display:none }\n```", "theme.css")
        wrapped = {"file_path": "ui.js", "content": "let n = 1;"}
        self.assertEqual(_one_source_proposal(json.dumps(wrapped), "ui.js")["edits"][0]["content"],
                         wrapped["content"])
        for bad in (dict(wrapped, file_path="else.js"), dict(wrapped, path="ui.js"),
                    dict(wrapped, action="execute")):
            with self.assertRaises(InvalidReport):
                _one_source_proposal(json.dumps(bad), "ui.js")
        separated = "\n\n".join((page, script, styles))
        self.assertEqual(_one_source_proposal(separated, "app.js"),
                         {"edits": [{"path": "app.js", "content": "const total = 0;\n"}]})
        for ambiguous in (separated + "\n\n" + script, separated.replace("```css", "```")):
            with self.assertRaisesRegex(InvalidReport, "one complete source block"):
                _one_source_proposal(ambiguous, "app.js")
        with self.assertRaisesRegex(InvalidReport, "one complete source block"):
            _one_source_proposal(separated, "server.py")
        code = "const stop = false;\n"
        labeled = "ui/start.mjs\n" + code
        for proposed, expected in (
            ("```\n" + labeled + "```", code),
            ("```js\n" + labeled + "```", labeled),
            (labeled, labeled),
            ("```\nstart.mjs\n" + code + "```", "start.mjs\n" + code),
        ):
            with self.subTest(proposed=proposed):
                edit = _one_source_proposal(proposed, "ui/start.mjs")["edits"][0]
                self.assertEqual(edit["content"], expected)

    def test_source_proposal_rejects_an_html_document_in_a_stylesheet(self):
        html = "<!DOCTYPE html>\n<html><body>Example</body></html>"
        for proposal in (html, "```html\n" + html + "\n```",
                         json.dumps({"path": "app.css", "content": html})):
            with self.subTest(proposal=proposal), self.assertRaisesRegex(InvalidReport, "HTML document"):
                _one_source_proposal(proposal, "app.css")
        css = 'p::before { content: "<html>"; }'
        self.assertEqual(_one_source_proposal(css, "app.css")["edits"][0]["content"], css + "\n")
        for value in ("<style>h1 {color:blue}</style>", "<script>void 0</script>"):
            with self.assertRaises(InvalidReport):
                _one_source_proposal(value, "panel.js")
        script = 'const markup = "<style></style>";'
        self.assertEqual(_one_source_proposal(script, "panel.js")["edits"][0]["content"], script + "\n")

    async def test_adaptive_followup_verifier_sees_unchanged_controls_without_answers(self):
        from execution.web_builds import REACT

        goal = "Make the second press display Done. Keep the first press unchanged."
        markup = '<button id="k51" class="internal">Press</button><output id="r69">initial-secret</output>'
        for react in (False, True):
            with self.subTest(react=react):
                page = "src/App.tsx" if react else "index.html"
                target = "src/Status.tsx" if react else "app.js"
                original = 'export const status = <span id="obsolete"/>' if react else "let clicks = 0;"
                edited = ('export const status = <span id="current">Done</span>' if react
                          else 'let clicks = 0; k51.onclick = () => r69.textContent = ++clicks > 1 ? "Done" : "One";')
                source = f"export default () => <main>{markup}</main>" if react else markup
                files = [{"path": path, "sha256": digest(body.encode()), "bytes": len(body.encode()),
                          "excerpt": body[:12] if react and path == page else body}
                         for path, body in [(page, source), (target, original)]]
                files.append({"path": "stale.html", "sha256": "e" * 64, "bytes": 18, "excerpt": '<b id="stale"></b>'})
                if react:
                    files.append({"path": "package.json", "sha256": "d" * 64})
                old = {**BROWSER, "entry": REACT.entry if react else ".",
                       "actions": [{"type": "expect_text_exact", "selector": "#old", "text": "prior-secret"}]}
                workspace = {"base": "a" * 64, "files": files, "engineering_explore": 1,
                             "verification": {"browser": old}, "wheels": []}
                if react:
                    workspace.update(web_builds=[REACT.profile], development={"profile": REACT.profile})

                async def call(project, tool, args):
                    if tool == "engineering.inspect":
                        return workspace
                    self.assertEqual(tool, "engineering.explore")
                    result = {"base": workspace["base"], "action": args["action"]["name"], "ok": True}
                    if result["action"] == "read":
                        result.update(path=page, content=source, sha256=files[0]["sha256"],
                                      offset=0, end_offset=len(source), next_offset=None)
                    return result

                proposals = ([{"action": "read", "path": page}] if react else []) + [
                    {"action": "write", "path": target, "content": edited}, {"action": "submit"}]
                checks = []

                async def generate(**kwargs):
                    payload = json.loads(kwargs["prompt"])
                    if "interface" in payload:
                        checks.append(payload)
                        reply = {"design": "Verify both presses", "browser": {"actions": [
                            ["click", "#k51"], ["click_expect_change", "#k51", "#r69", "Done"]]}}
                    else:
                        reply = proposals.pop(0)
                    return SimpleNamespace(text=json.dumps(reply), provider="local", model="fixture",
                                           simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

                adapter = EngineeringRun(SimpleNamespace(call=call), SimpleNamespace(generate=generate), AgentRegistry.load())
                budget = RunBudget()
                plan = await adapter.prepare(goal, [], "engineering", budget, lambda *_: None, intent="edit")
                args = dict(plan=plan, goal=goal, context=[], budget=budget, project="fixture", run_id="run",
                            emit=lambda *_: None, conversation="chat", revision="b" * 64, intent="edit")
                design = await adapter.execute_step(plan.nodes[0], prior={}, **args)
                result = await adapter.execute_step(plan.nodes[1], prior={"design": design}, **args)
                self.assertEqual(checks[0]["interface"].get(page),
                                 [{"tag": "button", "id": "k51"}, {"tag": "output", "id": "r69"}])
                self.assertNotIn("stale.html", checks[0]["interface"])
                for secret in ("initial-secret", "internal", "obsolete", "prior-secret", "#old"):
                    self.assertNotIn(secret, json.dumps(checks))
                self.assertEqual(result["contract"]["source_files"], [target])
                self.assertTrue(result["contract"]["replay_previous_browser"])
                self.assertEqual([row["path"] for row in result["edits"]], [target])

    async def test_compact_followup_keeps_source_and_browser_checks_without_file_hashes(self):
        instructions = "Edit the current offline app"
        context_limit = 8192
        minimum_output = 1024
        requests = []
        data = {
            "target_file": "app.js",
            "requirements": "Add title filtering; keep stored records and all existing actions.",
            "design": {"browser": BROWSER},
            "siblings": [{"path": "index.html", "bindings": [{"tag": "input", "id": "query"}]}],
            "existing_source": [{"path": "app.js", "content": "function render() {}"}],
            "workspace": {"files": [{"path": filename, "sha256": "a" * 64}
                                   for filename in ("index.html", "app.js", "styles.css")],
                          "total_files": 3, "wheels": []},
        }
        # Place the real retry payload within one hash of the measured gateway boundary.
        without_hashes = json.loads(json.dumps(data))
        for row in without_hashes["workspace"]["files"]:
            row.pop("sha256")
        base_size = Gateway._input_estimate("local", len(instructions.encode()) +
            len(json.dumps(without_hashes, ensure_ascii=False, separators=(",", ":")).encode()))
        gap = context_limit - minimum_output - base_size - 32
        data["existing_source"][0]["content"] += " " * gap
        without_hashes["existing_source"] = data["existing_source"]

        async def generate(**kwargs):
            requests.append(json.loads(kwargs["prompt"]))
            estimate = Gateway._input_estimate("local",
                len(kwargs["system"].encode()) + len(kwargs["prompt"].encode()))
            if estimate + kwargs["min_output_tokens"] > context_limit:
                raise ProviderUnavailable("Requested context does not fit", reason="local_context")
            return SimpleNamespace(text="function filter() {}", provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Edit the app", [], "engineering", RunBudget(), lambda *_: None)
        await adapter._model(plan.nodes[1], instructions, data, Implementation, 3600, RunBudget(),
                             lambda *_: None, validate=lambda value: value, single_path="app.js")
        self.assertEqual(requests, [data, without_hashes])

    async def test_large_static_followup_uses_exact_edit_with_real_context_bound(self):
        paths = ("index.html", "app.js")
        current = [{"path": paths[0], "content": '<input id="query">'},
                   {"path": paths[1], "content": "function render() { showAll(); }\n/*" + " " * 6600 + "*/"}]
        workspace = {"files": [
            {"path": row["path"], "sha256": digest(row["content"].encode()), "bytes": len(row["content"])}
            for row in current
        ], "wheels": []}
        design = {"single_file": False, "browser": BROWSER, "source_files": list(paths)}
        calls = []

        async def generate(**kwargs):
            payload = json.loads(kwargs["prompt"])
            target = payload.get("target_file")
            calls.append((target, kwargs["json_object"]))
            estimate = Gateway._input_estimate("local",
                len(kwargs["system"].encode()) + len(kwargs["prompt"].encode()))
            if target is None or estimate + kwargs["min_output_tokens"] > 8192:
                raise ProviderUnavailable("Requested context does not fit", reason="local_context")
            if target == paths[0]:
                if not kwargs["json_object"]:
                    raise ProviderUnavailable("Incomplete raw source", reason="output_limit")
                self.assertEqual(payload["existing_source"], current[0]["content"])
                text = '{"replacements":[{"old":"<input","new":"<input type=search"}]}'
            else:
                self.assertTrue(kwargs["json_object"])
                self.assertEqual(kwargs["min_output_tokens"], 512)
                self.assertEqual(payload["existing_source"], current[1]["content"])
                self.assertEqual(payload["siblings"][0]["path"], paths[0])
                self.assertEqual(payload["browser"]["actions"], [["expect_text", "h1", "Verified"]])
                if calls.count((target, True)) == 1:
                    raise ProviderUnavailable("Incomplete structured output", reason="output_limit")
                self.assertIn("Previous patch exceeded output", kwargs["system"])
                text = '{"replacements":[{"old":"showAll();","new":"showMatching();"}]}'
            return SimpleNamespace(text=text, provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Edit a website", [], "engineering", RunBudget(), lambda *_: None)
        edits = await adapter._implementation(
            plan.nodes[1], "Add title filtering", design, workspace, RunBudget(), lambda *_: None,
            sources=current,
        )
        self.assertEqual(calls.count((paths[0], False)), 1)
        self.assertIn((paths[0], True), calls)
        self.assertEqual(edits[0]["content"], '<input type=search id="query">')
        self.assertIn((paths[1], False), calls)
        self.assertEqual(calls[-1], (paths[1], True))
        self.assertEqual(edits[1]["content"], current[1]["content"].replace("showAll();", "showMatching();"))
        self.assertEqual(edits[1]["expected_sha256"], workspace["files"][1]["sha256"])

    async def test_single_file_sources_are_bound_to_the_declared_entry(self):
        async def generate(**kwargs):
            self.assertFalse(kwargs["json_object"])
            self.assertIn("exact absolute database filename in RELAY_SERVICE_STATE", kwargs["system"])
            self.assertIn("Fall back to a relative filename only when the variable is unset", kwargs["system"])
            return SimpleNamespace(text="Source follows.\n```python\nprint('source')\n```\nEnd.", provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Single-file server", [], "workflow", RunBudget(), lambda *_: None)
        code = await adapter._implementation(
            plan.nodes[1], "Single-file server", {"single_file": True, "browser": {
                "server": "python", "entry": "app.py", "require_service_state": True,
            }},
            {"files": [{"path": "app.py", "sha256": "a" * 64, "bytes": 5}], "wheels": []},
            RunBudget(), lambda *_: None,
        )
        self.assertEqual(code, [{"path": "app.py", "content": "print('source')\n", "expected_sha256": "a" * 64}])

    async def test_large_repair_fits_remaining_budget_and_preserves_unedited_files(self):
        from models import Gateway
        from models.budget import BudgetExceeded

        requests = []
        prior = [
            {"path": "app.js", "content": "const fixed = false;\n" + "// unchanged details\n" * 350, "expected_sha256": None},
            {"path": "index.html", "content": "<div></div>" * 350, "expected_sha256": None},
            {"path": "styles.css", "content": "/* old */" * 1300, "expected_sha256": None},
        ]

        async def generate(**kwargs):
            if not Gateway.local_request_fits(kwargs["budget"], kwargs["system"], kwargs["prompt"], 1024):
                raise BudgetExceeded("Task model token limit reached")
            requests.append(json.loads(kwargs["prompt"]))
            self.assertTrue(kwargs["json_object"])
            self.assertLessEqual(kwargs["max_output_tokens"], 1400)
            old = "const fixed = false;" if len(requests) > 1 else "unchanged details"
            patch = {"replacements": [{"old": old, "new": "const fixed = true;"}]}
            return SimpleNamespace(text=json.dumps(patch), provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Build a website", [], "engineering", RunBudget(), lambda *_: None)
        budget = RunBudget(max_tokens=36000)
        budget.input_tokens, budget.output_tokens = 9059, 10285
        design = {"browser": BROWSER, "single_file": False, "source_files": [row["path"] for row in prior]}
        edits = await adapter._implementation(
            plan.nodes[2], "Build a shift planner", design, {"files": [], "wheels": []}, budget,
            lambda *_: None, previous=prior, failure='{"browser":{"error":"browser_assertion_failed"}}',
        )
        self.assertEqual(requests[0]["target_file"], "app.js")
        self.assertEqual(requests[0]["candidate_files"], [{"path": "app.js", "content": prior[0]["content"]}])
        self.assertEqual(requests[0]["design"]["browser"], BROWSER)
        self.assertEqual(len(requests), 2)
        self.assertEqual(edits[0]["content"], prior[0]["content"].replace("const fixed = false;", "const fixed = true;"))
        self.assertEqual(edits[1:], prior[1:])

    async def test_repairs_recheck_residency_before_rejecting_the_context(self):
        gateway = Gateway.from_env({"MODEL_PROVIDER": "mock"})
        runner = EngineeringRun(None, gateway, AgentRegistry.load())
        budget = RunBudget()
        plan = await runner.prepare("Build a site", [], "engineering", budget, lambda *_: None)
        refreshed = False

        async def refresh():
            nonlocal refreshed
            refreshed = True

        async def generate(**_):
            return SimpleNamespace(text='{"edits":[{"path":"index.html","content":"<h1>Verified</h1>"}]}',
                                   provider="local", model="fixture", simulated=False, input_tokens=1,
                                   output_tokens=1, cost_usd=0, latency_ms=1)

        with patch.object(gateway, "refresh_local_models", refresh), patch.object(gateway, "generate", generate), \
                patch.object(gateway, "request_output_limit", side_effect=lambda *_, **__: int(refreshed)):
            edits = await runner._implementation(
                plan.nodes[2], "Build a site", {"browser": BROWSER, "single_file": False, "source_files": ["index.html"]},
                {"files": [], "wheels": []}, budget, lambda *_: None,
                previous=[{"path": "index.html", "content": "<h1>Wrong</h1>", "expected_sha256": None}],
                failure='{"error":"assertion"}',
            )
        self.assertEqual(edits[0]["content"], "<h1>Verified</h1>")

    async def test_focused_click_repair_uses_current_page_bindings_only_if_they_fit(self):
        markup = dict(HTML, content=(
            '<button type="button" id="advance">Turn</button><output id="display">East</output>'
            '<p>const UnrelatedMarker = "Page text";</p><script src="./compass.js"></script>'
            f'<{"x" * 500} id="oversized">'))
        script = {"path": "compass.js", "expected_sha256": None, "content": (
            'document.querySelector("#advance").onclick = () => '
            'document.querySelector("#wrong").textContent = nextDirection();')}
        actions = [{"type": "expect_text_exact", "selector": "#display", "text": "East"},
                   {"type": "click_expect_change", "selector": "#advance",
                    "result_selector": "#display", "text": "South"}]
        design = {"browser": dict(BROWSER, actions=actions), "single_file": False,
                  "source_files": ["index.html", "compass.js"]}
        frozen = json.dumps(design)
        result = {"commands": [{"argv": ["node", "--check", "compass.js"], "exit_code": 0}],
                  "browser": {"error": "browser_assertion_failed", "viewports": [
                      {"width": width, "document_width": width, "status": 200, "checks": [
                          {"type": "http_status", "passed": True},
                          {"type": "expect_text_exact", "passed": True},
                          {"type": "click_expect_change", "passed": False,
                           "failure_reason": "text_unchanged", "observed_text": "East"},
                      ]} for width in (390, 1280)]}}
        failure = _repair_evidence(result, actions)
        stale = _repair_evidence(result, [actions[0], dict(actions[1], selector="#obsolete")])
        requests = []

        async def generate(**kwargs):
            requests.append(json.loads(kwargs["prompt"]))
            return SimpleNamespace(text='{"replacements":[{"old":"#wrong","new":"#display"}]}',
                                   provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        goal = "Make the compass turn clockwise."
        plan = await adapter.prepare(goal, [], "engineering", RunBudget(), lambda *_: None)
        for case, evidence in (("current", failure), ("constrained", failure), ("stale", stale)):
            with self.subTest(case=case):
                requests.clear()
                adapter._fits = lambda _step, _system, data, *_args, **_kwargs: (
                    case != "constrained" or "siblings" not in data)
                edits = await adapter._implementation(
                    plan.nodes[2], goal, design, {"files": [], "wheels": []}, RunBudget(), lambda *_: None,
                    previous=[markup, script], failure=evidence, sources=[dict(HTML, content='<p id="stale"></p>')])
                self.assertEqual(len(requests), 1)
                prompt = requests[0]
                self.assertEqual(prompt["target_file"], "compass.js")
                self.assertEqual(prompt["failure_evidence"], evidence)
                self.assertNotIn("UnrelatedMarker", json.dumps(prompt))
                self.assertEqual(prompt["design"]["browser"]["actions"], actions)
                self.assertEqual(json.dumps(design), frozen)
                self.assertEqual(edits, [markup, dict(script, content=script["content"].replace("#wrong", "#display"))])
                if case == "current":
                    self.assertEqual(prompt.get("siblings"), [{"path": "index.html", "bindings": [
                        {"tag": "button", "id": "advance", "type": "button"},
                        {"tag": "output", "id": "display"},
                        {"tag": "script", "src": "./compass.js"},
                    ]}])
                else:
                    self.assertNotIn("siblings", prompt)

    async def test_focused_repair_fits_without_repeating_the_frozen_browser_actions(self):
        prior = {"path": "app.js", "content": "const saved = false;", "expected_sha256": None}
        entry = {"path": "index.html", "content": "<h1>Verified</h1>", "expected_sha256": None}
        failure = '{"failed_actions":[{"action":{"selector":"#result","text":"Verified"}}]}'
        design = {"browser": BROWSER, "single_file": False, "source_files": ["app.js"]}

        async def generate(**kwargs):
            prompt = json.loads(kwargs["prompt"])
            self.assertEqual(prompt["failure_evidence"], failure)
            self.assertEqual(prompt["target_file"], "app.js")
            self.assertNotIn("actions", prompt["design"]["browser"])
            return SimpleNamespace(text='{"replacements":[{"old":"false","new":"true"}]}',
                                   provider="local", model="fixture", simulated=False, input_tokens=1,
                                   output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        adapter._fits = lambda _step, _system, data, *_args, **_kwargs: "actions" not in data["design"]["browser"]
        plan = await adapter.prepare("Build a local app", [], "engineering", RunBudget(), lambda *_: None)
        edits = await adapter._implementation(
            plan.nodes[2], "Build a local app", design, {"files": [], "wheels": []}, RunBudget(),
            lambda *_: None, previous=[prior, entry], failure=failure,
        )
        self.assertEqual(edits[0]["content"], "const saved = true;")
        self.assertEqual(edits[1], entry)
        self.assertEqual(design["browser"], BROWSER)

    async def test_control_failure_uses_only_visible_anchors_when_full_source_cannot_fit(self):
        anchor = '<input id="units" type="number">'
        update = '<input id="units" inputmode="decimal">'
        hidden = '/* unchanged layout */'
        body = '<style>' + hidden + 'x' * 5000 + '</style>' + anchor + '<script>bind("units")</script>'
        source = {"path": "index.html", "content": body, "expected_sha256": None}
        action = {"type": "fill", "selector": "#units", "text": "invalid"}
        design = {"browser": dict(BROWSER, actions=[action]), "single_file": False, "source_files": ["index.html"]}
        failure = json.dumps({"browser": {"error": "browser_assertion_failed"},
                              "failed_actions": [{"action": action, "failure_reason": "value_rejected"}]})
        runner = EngineeringRun(None, SimpleNamespace(), AgentRegistry.load())
        runner._fits = lambda _step, _system, data, *_args, **_kwargs: "source_excerpts" in data

        async def model(_step, _system, prompt, *args, validate, **kwargs):
            self.assertIn(anchor, "".join(prompt["source_excerpts"]))
            self.assertNotIn(hidden, str(prompt))
            self.assertEqual(prompt["failure_evidence"], failure)
            with self.assertRaisesRegex(InvalidReport, "anchors"):
                validate({"replacements": [{"old": hidden, "new": "x"}]})
            return validate({"replacements": [{"old": anchor, "new": update}]})

        runner._model = AsyncMock(side_effect=model)
        budget = RunBudget()
        step = (await runner.prepare("Build a local page", [], "engineering", budget, lambda *_: None)).nodes[2]
        result = await runner._implementation(step, "Validate input and reject malformed values", design,
                                              {"files": [], "wheels": []}, budget, lambda *_: None,
                                              previous=[source], failure=failure)
        self.assertEqual(result, [dict(source, content=body.replace(anchor, update))])
        self.assertEqual(design["browser"]["actions"], [action])
        runner._model.assert_awaited_once()

    async def test_rendering_channel_failure_repairs_markup_within_existing_budget(self):
        source = '<input id="estimate" readonly>'
        restored = '<output id="estimate"></output>'
        markup = {"path": "index.html", "content": source, "expected_sha256": None}
        script = {"path": "app.js", "content": "estimate.value = response;", "expected_sha256": None}
        design = {"browser": BROWSER, "single_file": False, "source_files": ["app.js", "index.html"]}
        failure = json.dumps({
            "browser": {"error": "browser_assertion_failed"},
            "commands": [{"argv": ["node", "--check", "app.js"], "exit_code": 0}],
            "failed_actions": [{"action": {"type": "expect_text_exact", "selector": "#estimate"},
                                "expected_in_control_value": True}],
        })
        for batch_fits in (True, False):
            with self.subTest(batch_fits=batch_fits):
                requests = []

                async def generate(**kwargs):
                    prompt = json.loads(kwargs["prompt"])
                    requests.append(prompt)
                    if batch_fits:
                        self.assertNotIn("target_file", prompt)
                        self.assertEqual([item["path"] for item in prompt["candidate_files"]],
                                         ["app.js", "index.html"])
                        proposal = {"edits": [{"path": "index.html", "content": restored}]}
                    else:
                        self.assertEqual(prompt["target_file"], "index.html")
                        proposal = {"replacements": [{"old": source, "new": restored}]}
                    return SimpleNamespace(text=json.dumps(proposal), provider="local", model="fixture",
                                           simulated=False, input_tokens=1, output_tokens=1,
                                           cost_usd=0, latency_ms=1)

                adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
                adapter._fits = lambda _step, _system, data, *_args, **_kwargs: batch_fits or "target_file" in data
                plan = await adapter.prepare("Build a local app", [], "engineering", RunBudget(), lambda *_: None)
                edits = await adapter._implementation(
                    plan.nodes[2], "Build a local app", design, {"files": [], "wheels": []}, RunBudget(),
                    lambda *_: None, previous=[script, markup], failure=failure,
                )
                self.assertEqual(len(requests), 1)
                self.assertEqual(edits, [script, dict(markup, content=restored)])

    def test_late_or_already_present_ids_do_not_imply_missing_markup(self):
        page = '<button id="add">Add</button>' + '<p class="label">Label</p>' * 40 + '<output id="total">0</output>'
        action = {"type": "click_expect_change", "selector": "#add", "result_selector": "#total", "text": "1"}
        failure = {"failed_actions": [{"action": action, "failure_reason": "selector_missing"}]}
        self.assertEqual(_missing_static_ids(json.dumps(failure), page), ())
        failure["failed_actions"][0]["failure_reason"] = "text_mismatch"
        self.assertEqual(_missing_static_ids(json.dumps(failure), '<button id="add">Add</button>'), ())

    def test_missing_output_is_restored_only_for_a_linked_existing_text_binding(self):
        action = {"type": "click_expect_change", "selector": "#add", "result_selector": "#total", "text": "77"}
        evidence = json.dumps({"failed_actions": [{"action": action, "failure_reason": "selector_missing"}]})
        page = '<body><button id="add">Add</button><script src="app.js"></script></body>'
        script = "const totalOutput = document.getElementById('total');\ntotalOutput.textContent = count;"
        candidate = {"index.html": page, "app.js": script}
        repaired = _restore_bound_outputs(evidence, "index.html", candidate, ("total",))
        self.assertIn('<output id="total" aria-live="polite"></output>', repaired)
        self.assertNotIn("77", repaired)
        self.assertLess(repaired.index('<output'), repaired.index('<script'))
        for unbound in ({"index.html": page.replace("app.js", "other.js"), "app.js": script},
                        {"index.html": page, "app.js": script.replace("textContent =", "textContent ==")}):
            self.assertIsNone(_restore_bound_outputs(evidence, "index.html", unbound, ("total",)))

    async def test_missing_static_result_routes_repair_to_served_markup(self):
        script = {"path": "app.js", "content": "document.querySelector('#total');", "expected_sha256": None}
        markup = {"path": "public/index.html", "content": '<button id="add">Add</button>', "expected_sha256": None}
        action = {"type": "click_expect_change", "selector": "#add", "result_selector": "#total", "text": "1"}
        design = {"browser": dict(BROWSER, entry="public", actions=[action]),
                  "single_file": False, "source_files": ["app.js", "public/index.html"]}
        failure = json.dumps({"browser": {"error": "browser_assertion_failed"},
                              "failed_actions": [{"action": action, "failure_reason": "selector_missing"}]})
        fixed = markup["content"] + '<output id="total">0</output>'

        responses = iter((markup["content"] + "<p>Updated</p>", fixed))
        events = []

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            self.assertEqual(data["target_file"], "public/index.html")
            self.assertEqual(data["missing_ids_in_served_markup"], ["total"])
            self.assertEqual(json.loads(data["failure_evidence"])["failed_actions"][0]["action"], action)
            self.assertEqual(data["browser"], {"server": "static", "entry": "public"})
            self.assertFalse(kwargs["json_object"])
            self.assertEqual(data["siblings"][0]["path"], "app.js")
            return SimpleNamespace(text=next(responses),
                                   provider="local", model="fixture", simulated=False, input_tokens=1,
                                   output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        adapter._fits = lambda *_args, **_kwargs: True
        plan = await adapter.prepare("Build a local app", [], "engineering", RunBudget(), lambda *_: None)
        edits = await adapter._implementation(
            plan.nodes[2], "Build a local app", design, {"files": [], "wheels": []}, RunBudget(),
            lambda kind, detail: events.append((kind, detail)), previous=[script, markup],
            failure=failure, repair_round=1,
        )
        self.assertEqual(edits, [script, dict(markup, content=fixed + "\n")])
        self.assertEqual(design["browser"]["actions"], [action])
        self.assertTrue(any("Include these missing HTML IDs: total" in detail.get("reason", "")
                            for kind, detail in events if kind == "run.stage"))

    async def test_generated_handler_is_rewritten_from_observed_input_and_frozen_ids(self):
        source = "const label = document.getElementById('label');"
        script = {"path": "app.js", "content": source, "expected_sha256": None}
        markup = {"path": "index.html",
                  "content": ('<input id="label"><button id="apply">Add</button><output id="count">0</output>'
                              '<script src="./app.js"></script>'),
                  "expected_sha256": None}
        action = {"type": "click_expect_change", "selector": "#apply", "result_selector": "#count", "text": "1"}
        submitted = {"selector": "#label", "text": "Shelf labels"}
        transition = {"action": action, "preceding_fills": [submitted], "observed_text": "0",
                      "failure_reason": "text_unchanged"}
        design = {"browser": dict(BROWSER, actions=[action]),
                  "single_file": False, "source_files": ["app.js", "index.html"]}
        repaired = source + ("\nlet count = 0;\ndocument.getElementById('apply').onclick = () => "
                             "document.querySelector('#count').textContent = String(++count);")

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            self.assertEqual(data["target_file"], "app.js")
            self.assertEqual(data["observed_failed_transition"], transition)
            self.assertEqual(data["siblings"][0]["path"], "index.html")
            self.assertFalse(kwargs["json_object"])
            if transition["failure_reason"] == "text_mismatch":
                self.assertEqual(data["current_source"], source)
                self.assertIn("observed output", kwargs["system"])
            elif transition["observed_text"] == action["text"]:
                self.assertEqual(data["current_source"], source)
                self.assertIn("already had the exact expected text before the click", kwargs["system"])
            else:
                self.assertNotIn("current_source", data)
            return SimpleNamespace(text=repaired, provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        adapter._fits = lambda *_args, **_kwargs: True
        plan = await adapter.prepare("Build a local app", [], "engineering", RunBudget(), lambda *_: None)
        for observed in ("0", "1", "Items 1"):
            transition["failure_reason"] = "text_mismatch" if observed == "Items 1" else "text_unchanged"
            transition["observed_text"] = observed
            failure = json.dumps({"browser": {"error": "browser_assertion_failed"}, "failed_actions": [transition]})
            edits = await adapter._implementation(
                plan.nodes[2], "Build a local app", design, {"files": [], "wheels": []}, RunBudget(),
                lambda *_: None, previous=[script, markup], failure=failure, repair_round=1,
            )
            self.assertEqual(edits, [dict(script, content=repaired + "\n"), markup])
        self.assertEqual(design["browser"]["actions"], [action])

    def test_unlinked_generated_script_is_connected_to_its_checked_control(self):
        browser = {"actions": [{"type": "click_expect_change", "selector": "#add",
                                "result_selector": "#count", "text": "1"}]}
        page = {"path": "index.html", "content": '<body><input id="value"><button id="add">Add</button>'
                                                  '<ul id="list"></ul><output id="count"></output></body>'}
        script = {"path": "app.js", "content": "document.getElementById('add').onclick = addItem;"}
        updated = _wire_generated_script([page, script], browser)
        self.assertEqual(updated, [dict(page, content=page["content"].replace(
            "</body>", '<script src="app.js"></script>\n</body>'
        )), script])
        self.assertEqual(_wire_generated_script(updated, browser), updated)
        unrelated = dict(script, content=script["content"].replace("'add'", "'close'"))
        self.assertEqual(_wire_generated_script([page, unrelated], browser), [page, unrelated])
        append_io = dict(script, content="const field = document.getElementById('value');\n"
                         "const list = document.getElementById('list');\n"
                         "const count = document.getElementById('count');")
        self.assertEqual(_wire_generated_script([page, append_io], browser), [page, append_io])
        self.assertEqual(_wire_generated_script([page, append_io], browser, append_plan=True),
                         [updated[0], append_io])

    def test_bad_selector_prefixes_in_generated_ids_preserve_the_handler(self):
        files = {"index.html": '<label for="#entry">Name</label><input id="#entry">'
                               '<button id="#apply">Apply</button><output id="result"></output>'
                               '<script src="./app.js"></script>',
                 "app.js": "const entry = document.getElementById('#entry');\n"
                           "const apply = document.getElementById('#apply');\n"
                           "apply.onclick = () => document.querySelector('#result').textContent = 'Name: ' + entry.value;"}
        actions = [{"type": "fill", "selector": "#entry", "text": "Liora"},
                   {"type": "click_expect_change", "selector": "#apply", "text": "Name: Liora",
                    "result_selector": "#result"}]
        patched = _repair_literal_selector_ids("index.html", files, actions, "Create a name card", ["entry"])
        self.assertEqual(patched, [
            {"path": "index.html", "content": files["index.html"].replace('"#entry"', '"entry"').replace('"#apply"', '"apply"')},
            {"path": "app.js", "content": files["app.js"].replace("'#entry'", "'entry'").replace("'#apply'", "'apply'")},
        ])
        self.assertEqual(_repair_literal_selector_ids("index.html", files, actions,
                                                       'Use id="#entry" literally.', ["entry"]), [])
        self.assertEqual(_repair_literal_selector_ids("index.html", files, actions, "Create a name card", ["other"]), [])
        inline = {"index.html": files["index.html"].replace('<script src="./app.js"></script>',
                                                            "<script>" + files["app.js"] + "</script>")}
        repaired, = _repair_literal_selector_ids("index.html", inline, actions, "Create a name card", ["entry"])
        self.assertIn("document.getElementById('entry')", repaired["content"])
        self.assertIn("document.getElementById('apply')", repaired["content"])
        self.assertIn("document.querySelector('#result')", repaired["content"])

    def test_generated_output_repairs_keep_the_formula_and_frozen_assertions(self):
        files = {"index.html": '<button id="convert">Convert</button><output id="result"></output>'
                               '<script src="app.js"></script>',
                 "app.js": "const answer = document.getElementById('result');\n"
                           "const computed = 37 * 9 / 5 + 32;\nanswer.textContent = computed.toFixed(2);",
                 "app.css": "#result { color: black; }"}
        action = {"type": "click_expect_change", "selector": "#convert",
                  "result_selector": "#fahrenheit", "text": "98.6"}
        goal = "Build a Fahrenheit converter."
        failure = {"browser": {"error": "browser_assertion_failed"}, "failed_actions": [
            {"action": action, "failure_reason": "selector_missing"},
        ]}
        rebound = _rebind_generated_output(json.dumps(failure), "index.html", files, [action], goal)
        new_files = {change["path"]: change["content"] for change in rebound}
        self.assertEqual(new_files["index.html"], files["index.html"].replace('id="result"', 'id="fahrenheit"'))
        self.assertEqual(new_files["app.js"], files["app.js"].replace("'result'", "'fahrenheit'"))
        self.assertEqual(new_files["app.css"], "#fahrenheit { color: black; }")
        self.assertEqual(_rebind_generated_output(json.dumps(failure), "index.html", files, [action],
                                                  goal + " Use #result."), [])
        failure["failed_actions"][0].update(failure_reason="text_mismatch", observed_text="98.60")
        repair = _align_generated_output_precision(json.dumps(failure), "index.html", new_files, [action], goal)
        self.assertEqual(repair, {"path": "app.js", "content": new_files["app.js"].replace("toFixed(2)", "toFixed(1)")})
        self.assertIsNone(_align_generated_output_precision(json.dumps(failure), "index.html", new_files, [action],
                                                            goal + " Show exactly two decimals."))
        failure["failed_actions"][0]["observed_text"] = "98.61"
        self.assertIsNone(_align_generated_output_precision(json.dumps(failure), "index.html", new_files, [action], goal))
        self.assertEqual(action["text"], "98.6")

    async def test_a_preset_result_in_new_markup_is_repaired_in_html(self):
        script = {"path": "app.js", "content": "const convert = document.getElementById('convert');"}
        markup = {"path": "index.html", "content": (
            '<input id="value"><button id="convert">Convert</button><output id="result">32&#176;F</output>'
            '<script src="./app.js"></script>')}
        click = {"type": "click_expect_change", "selector": "#convert", "result_selector": "#result", "text": "32°F"}
        transition = {"action": click, "preceding_fills": [{"selector": "#value", "text": "0"}],
                      "observed_text": "32°F", "failure_reason": "text_unchanged"}
        failure = json.dumps({"browser": {"error": "browser_assertion_failed"}, "failed_actions": [transition]})
        self.assertEqual(_initial_static_output(markup["content"], transition), "#result")
        self.assertIsNone(_initial_static_output(markup["content"], dict(transition, observed_text="33°F")))
        fixed = markup["content"].replace("32&#176;F", "")

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            self.assertEqual(data["target_file"], "index.html")
            self.assertEqual(data["preset_output_selector"], "#result")
            return SimpleNamespace(text=fixed, provider="local", model="fixture", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        design = {"browser": dict(BROWSER, actions=[click]), "single_file": False,
                  "source_files": ["app.js", "index.html"]}
        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        adapter._fits = lambda *_args, **_kwargs: True
        plan = await adapter.prepare("Build a local app", [], "engineering", RunBudget(), lambda *_: None)
        sources = [dict(row, expected_sha256=None) for row in (script, markup)]
        edits = await adapter._implementation(
            plan.nodes[2], "Build a local app", design, {"files": [], "wheels": []}, RunBudget(),
            lambda *_: None, previous=sources, failure=failure,
        )
        self.assertEqual(edits, [sources[0], dict(sources[1], content=fixed + "\n")])

    async def test_static_state_lost_on_reload_repairs_script_before_markup(self):
        actions = [
            {"type": "click_expect_change", "selector": "#add", "result_selector": "#saved", "text": "Birch"},
            {"type": "navigate", "path": "/"},
            {"type": "expect_text_exact", "selector": "#saved", "text": "Birch"},
        ]
        failure = json.dumps({"failed_actions": [{
            "action": actions[2], "verified_before_reload": {"verified_action": 1, "reload_action": 2, "path": "/"},
        }]})
        script = {"path": "app.js", "content": "let entries = [];", "expected_sha256": None}
        markup = dict(HTML, content='<output id="saved"></output><script src="app.js"></script>')
        fixed = 'let entries = JSON.parse(localStorage.getItem("entries") || "[]");'
        use_rewrite = False

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            self.assertEqual(data["target_file"], script["path"])
            self.assertEqual(data["failed_reload"]["action"], actions[2])
            if "Return only the complete JavaScript" in kwargs["system"]:
                self.assertTrue(use_rewrite)
                reply = fixed
            else:
                self.assertIn("Restore every saved entry", kwargs["system"])
                reply = json.dumps({"replacements": [] if use_rewrite else [{"old": script["content"], "new": fixed}]})
            return SimpleNamespace(
                text=reply,
                provider="local", model="fixture", simulated=False,
                input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1,
            )

        design = {"browser": dict(BROWSER, actions=actions), "single_file": False,
                  "source_files": ["app.js", "index.html"], "build_outputs": []}
        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(), lambda *_: None
        goal = "Build a local list and keep saved entries after refresh."
        plan = await adapter.prepare(goal, [], "engineering", budget, emit)
        edits = await adapter._implementation(
            plan.nodes[2], goal, design, {"files": [], "wheels": []}, budget, emit,
            previous=[markup, script], failure=failure,
        )
        self.assertEqual(edits, [markup, dict(script, content=fixed)])
        use_rewrite = True
        edits = await adapter._implementation(
            plan.nodes[2], goal, design, {"files": [], "wheels": []}, RunBudget(), emit,
            previous=[markup, script], failure=failure,
        )
        self.assertEqual(edits, [markup, dict(script, content=fixed + "\n")])

    async def test_denied_storage_keeps_large_script_in_scope_without_authorizing_unseen_edits(self):
        from orchestration.engineering import _apply_replacements

        access = "const store = window.localStorage;"
        fixed = "let store; try { store = window.localStorage; } catch {}"
        source = ("// unrelated\n" * 380 + access + "\n" + "// preserved\n" * 410
                  + "showCount();\n" + "// tail\n" * 300)
        script = {"path": "view.js", "content": source, "expected_sha256": None}
        markup = dict(HTML, content='<output id="count"></output><script src="view.js"></script>')
        actions = [
            {"type": "click_expect_change", "selector": "#next", "result_selector": "#count", "text": "1"},
            {"type": "navigate", "path": "/"},
            {"type": "expect_text_exact", "selector": "#count", "text": "1"},
        ]

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            self.assertEqual(data["target_file"], "view.js")
            self.assertEqual(data["storage_fallback"]["without_storage"], "failed")
            self.assertNotIn("current_source", data)
            visible = data["source_excerpts"]
            self.assertTrue(any(access in part for part in visible))
            with self.assertRaisesRegex(InvalidReport, "provided source"):
                _apply_replacements(source, [{"old": "showCount();", "new": "reset();"}], visible=visible)
            return SimpleNamespace(
                text=json.dumps({"replacements": [{"old": access, "new": fixed}]}),
                provider="local", model="fixture", simulated=False,
                input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1,
            )

        design = {"browser": dict(BROWSER, actions=actions, require_storage_fallback=True),
                  "single_file": False, "source_files": ["view.js", "index.html"], "build_outputs": []}
        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        budget, emit = RunBudget(max_tokens=6400), lambda *_: None
        goal = "Keep the counter after reload and working when storage is blocked."
        plan = await adapter.prepare(goal, [], "engineering", budget, emit)
        edits = await adapter._implementation(
            plan.nodes[2], goal, design, {"files": [], "wheels": []}, budget, emit,
            previous=[markup, script], failure=json.dumps({"browser": {"error": "storage_fallback_failed"}}),
        )
        self.assertEqual(edits, [markup, dict(script, content=source.replace(access, fixed))])

    async def test_missing_dynamic_output_after_a_verified_click_routes_to_its_script(self):
        script = {"path": "app.js", "content": "const add = document.getElementById('add');"}
        markup = {"path": "index.html", "content": (
            '<input id="entry"><button id="add">Add</button><output id="count">0</output>'
            '<ul id="entries"></ul><script src="./app.js"></script>')}
        click = {"type": "click_expect_change", "selector": "#add", "result_selector": "#count", "text": "1"}
        exact = {"type": "expect_text_exact", "selector": "#entry-1", "text": "Shelf"}
        browser = dict(BROWSER, actions=[click, exact])
        design = {"browser": browser, "single_file": False, "source_files": ["app.js", "index.html"]}
        viewport = {"width": 390, "status": 200, "document_width": 390, "checks": [
            {"type": "http_status", "passed": True},
            {"type": "click_expect_change", "passed": True},
            {"type": "expect_text_exact", "passed": False, "failure_reason": "selector_missing"},
        ]}
        result = {"browser": {"error": "browser_assertion_failed", "viewports": [viewport]}}
        failure = _repair_evidence(result, browser["actions"])
        self.assertEqual(json.loads(failure)["failed_actions"][0]["verified_click"], click)
        viewport["checks"][1]["passed"] = False
        self.assertNotIn("verified_click", json.loads(_repair_evidence(result, browser["actions"]))["failed_actions"][1])

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            self.assertEqual(data["target_file"], "app.js")
            self.assertEqual(data["missing_output_after_verified_click"]["action"], exact)
            self.assertEqual(data["current_source"], script["content"])
            self.assertEqual(data["browser_actions"], browser["actions"])
            return SimpleNamespace(text="const nextId = index => 'entry-' + index;", provider="local",
                                   model="fixture", simulated=False, input_tokens=1, output_tokens=1,
                                   cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        adapter._fits = lambda *_args, **_kwargs: True
        plan = await adapter.prepare("Build a local app", [], "engineering", RunBudget(), lambda *_: None)
        sources = [dict(row, expected_sha256=None) for row in (script, markup)]
        edits = await adapter._implementation(
            plan.nodes[2], "Build a local app", design, {"files": [], "wheels": []}, RunBudget(),
            lambda *_: None, previous=sources, failure=failure,
        )
        self.assertIn("nextId", edits[0]["content"])
        self.assertEqual(edits[1], sources[1])
        self.assertEqual(browser["actions"], [click, exact])

    async def test_broken_new_script_can_be_regenerated_when_the_source_will_not_fit(self):
        design = {"browser": BROWSER, "single_file": False, "source_files": ["app.js", "index.html"]}
        prior = [{"path": "app.js", "content": "function render() {", "expected_sha256": None},
                 {"path": "index.html", "content": '<h1 id="result">Verified</h1>', "expected_sha256": None}]
        failure = '{"commands":[{"argv":["node","--check","app.js"],"exit_code":1}]}'

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            self.assertFalse(kwargs["json_object"])
            self.assertEqual(data["target_file"], "app.js")
            self.assertEqual(data["failure_evidence"], failure)
            self.assertEqual(data["siblings"], [{"path": "index.html", "bindings": [{"tag": "h1", "id": "result"}]}])
            if source_fits and not retry:
                self.assertEqual(data["current_source"], prior[0]["content"])
            else:
                self.assertNotIn("current_source", data)
            return SimpleNamespace(text="function render() {}", provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Build a local app", [], "engineering", RunBudget(), lambda *_: None)
        for source_fits, retry in ((False, 0), (True, 0), (True, 1)):
            with self.subTest(source_fits=source_fits, retry=retry):
                adapter._fits = lambda *args, **kwargs: kwargs.get("structured") is False and (
                    source_fits or "current_source" not in args[2])
                edits = await adapter._implementation(
                    plan.nodes[2], "Build a local app", design, {"files": [], "wheels": []}, RunBudget(),
                    lambda *_: None, previous=prior, failure=failure, repair_round=retry,
                )
                self.assertEqual(edits[0]["content"], "function render() {}\n")
                self.assertEqual(edits[1], prior[1])

    def test_backend_startup_failure_keeps_its_log_tail_and_command_status(self):
        log = "Earlier backend output\n" * 100 + "Could not start the server"
        failure = {"commands": [{"argv": ["python", "-m", "compileall"], "exit_code": 0}],
                   "browser": {"error": "server_unavailable", "viewports": [], "backend_log_excerpt": log}}
        evidence = json.loads(_repair_evidence(failure, []))
        self.assertEqual(evidence["commands"], failure["commands"])
        self.assertEqual(evidence["browser"]["backend_log_excerpt"], log[-1500:])
        self.assertIn("127.0.0.1:4173", evidence["repair_hint"])

    async def test_debug_uses_observed_failure_and_keeps_frozen_browser_checks(self):
        messages = []
        calls = []
        material = {"base": "f" * 64, "files": [], "wheels": []}
        design = {"summary": "Fixture", "design": "Local HTML", "steps": ["Build", "Test"], "browser": BROWSER}
        proposal = {"path": "index.html", "content": HTML["content"]}
        broken = dict(proposal, path="./index.html", content="<h1>Wrong</h1>")
        replies = [design, {"edits": [dict(proposal, path="../index.html")]},
                   {"edits": [broken]}, {"edits": [broken]}, {"edits": [proposal]}]

        async def generate(**kwargs):
            self.assertFalse(kwargs["allow_external"])
            messages.append(json.loads(kwargs["prompt"]))
            return SimpleNamespace(text=json.dumps(replies.pop(0)), provider="local", model="transport-fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        async def send(project, operation, arguments=None):
            args = arguments or {}
            if operation == "engineering.inspect":
                return material
            if operation == "engineering.verify":
                calls.append(args)
                if len(calls) == 1:
                    checks = [{"type": "http_status", "passed": True},
                              {"type": "expect_text", "passed": False, "observed_text": "Wrong",
                               "failure_reason": "text_mismatch"},
                              {"type": "responsive", "passed": True}]
                    return {"ok": False, "commands": [], "browser": {"error": "browser_assertion_failed",
                            "viewports": [{"width": 390, "status": 200, "document_width": 390, "checks": checks}]}}
                return {"ok": True, "commands": [], "browser": {"passed": True}, "ticket": "fixture",
                        "verification_sha256": verification_digest(project, args, []),
                        "source_sha256": "a" * 64, "archive_sha256": "b" * 64}
            return {"source_sha256": "a" * 64, "sha256": "b" * 64}

        adapter = EngineeringRun(SimpleNamespace(call=send), SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget()
        emit = lambda *_: None
        plan = await adapter.prepare("Build a local app", [], "workflow", budget, emit)
        completed = {}
        for step in plan.nodes:
            completed[step.id] = await adapter.execute_step(
                step, plan=plan, goal="Build a local app", context=[], budget=budget, project="one",
                prior={key: completed[key] for key in step.dependencies}, run_id="fixture", emit=emit,
            )
        failure = json.loads(messages[-1]["failure_evidence"])
        self.assertEqual(failure["browser"]["error"], "browser_assertion_failed")
        self.assertEqual(failure["failed_actions"], [{"width": 390, "action_number": 1,
                          "action": BROWSER["actions"][0], "observed_text": "Wrong",
                          "failure_reason": "text_mismatch"}])
        self.assertEqual(calls[0]["browser"], calls[1]["browser"])
        self.assertEqual(calls[0]["edits"][0]["path"], "index.html")
        self.assertEqual(completed["delivery"]["verification"]["status"], "passed")


class ScopedEngineeringProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_inspection_is_blocked_and_current_scope_is_preserved(self):
        from backend.conversation_runs import _failure

        with TemporaryDirectory(dir="/tmp") as state:
            broker = Broker(Path(state), SimpleNamespace(), None)
            scope = {"conversation": "a" * 32, "preflight": True, "fresh": True}
            client = BrokerClient("/tmp/synthetic-broker.sock")
            for legacy in (True, False):
                seen = []

                async def connect():
                    reader, writer = asyncio.StreamReader(), Mock()
                    writer.drain = AsyncMock()

                    def dispatch(frame):
                        request = json.loads(frame)
                        operation, arguments = request["operation"], request["arguments"]
                        seen.append((operation, arguments))
                        reply = {"version": VERSION}
                        if legacy and operation == "probe":
                            reply["result"] = {"version": VERSION}
                        elif legacy and arguments.keys() - {"worktree"}:
                            reply["error"] = {"code": "invalid_arguments",
                                              "message": "Invalid workspace inspection request"}
                        else:
                            reply["result"] = broker.dispatch("default", operation, arguments)
                        reader.feed_data(encode(reply))

                    writer.write.side_effect = dispatch
                    return reader, writer

                with self.subTest(legacy=legacy), patch.object(client, "connect", side_effect=connect):
                    if legacy:
                        with self.assertRaises(ExecutionError) as rejected:
                            await client.call("default", "engineering.inspect", scope)
                        failure = _failure(rejected.exception)
                        self.assertEqual(failure["code"], "broker_upgrade_required")
                        self.assertFalse(failure["retryable"])
                        self.assertEqual(seen, [("probe", {})])
                        self.assertEqual((await client.call("default", "engineering.inspect"))["files"], [])
                    else:
                        self.assertEqual((await client.call("default", "engineering.inspect", scope))["files"], [])
                        self.assertEqual(seen, [("probe", {}), ("engineering.inspect", scope)])


class ComposeBrokerTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_compose_client_pins_host_and_loads_private_client_identity(self):
        with (patch("execution.client.ssl.create_default_context") as context_factory,
              patch("execution.client.asyncio.open_connection", new_callable=AsyncMock) as connect):
            directory = Path("/run/relay-broker-tls")
            client = BrokerClient.for_compose(directory, 18782)
            context_factory.assert_called_once_with(cafile=str(directory / "ca.crt"))
            context = context_factory.return_value
            context.load_cert_chain.assert_called_once_with(directory / "cert.crt", directory / "key.pem")
            await client.connect()
            self.assertEqual(connect.await_args.args, ("host.docker.internal", 18782))
            self.assertIs(connect.await_args.kwargs["ssl"], context)
        for directory, port in (("relative", 18782), ("/tls", 0), ("/tls", 65536)):
            with self.assertRaises(ValueError):
                BrokerClient.for_compose(directory, port)


class EngineeringApiTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def start(self, data_dir, broker=False):
        env = {"DATA_DIR": str(data_dir), "OPERATOR_TOKEN": "o" * 40, "ADMIN_TOKEN": "a" * 40,
               "VIEWER_TOKEN": "v" * 40}
        if broker:
            env["RELAY_EXECUTION_SOCKET"] = "/tmp/unused-fixture.sock"
        app = create_app(env)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://tests") as client:
                yield app, client

    async def test_optional_runtime_and_admin_exact_approval(self):
        author = {"Authorization": "Bearer " + "o" * 40}
        admin = {"Authorization": "Bearer " + "a" * 40}
        with TemporaryDirectory() as tmp:
            async with self.start(tmp) as (app, client):
                status = await client.post("/api/projects/default/engineering/actions", headers=author,
                                           json={"operation": "checkout.status"})
                self.assertEqual(status.json(), {"available": False, "checkout": None})
                chat = (await client.post("/api/projects/default/conversations", headers=author,
                                          json={"title": "Denied"})).json()
                path = f"/api/projects/default/conversations/{chat['id']}"
                denied = await client.post(path + "/messages", headers=author,
                                           json={"mode": "engineering", "prompt": "Build this"})
                self.assertEqual(denied.status_code, 503)
                self.assertEqual((await client.get(path, headers=author)).json()["messages"], [])
            async with self.start(tmp, broker=True) as (app, client):
                path = "/api/projects/default/engineering"
                action = {"operation": "git.commit", "arguments": {"message": "Reviewed change"}}
                issued = (await client.post(path + "/approval", headers=admin, json=action)).json()
                action["approval"] = issued["approval"]
                with patch.object(app.state.execution_broker, "call", return_value={"commit": "fixture"}) as call:
                    response = await client.post(path + "/actions", headers=author, json=action)
                    self.assertEqual(response.status_code, 403)
                    changed = dict(action, arguments={"message": "Different change"})
                    response = await client.post(path + "/actions", headers=admin, json=changed)
                    self.assertEqual(response.status_code, 403)
                    call.assert_not_called()
                    response = await client.post(path + "/actions", headers=admin, json=action)
                    self.assertEqual(response.status_code, 200)
                    call.assert_awaited_once_with("default", "git.commit", {"message": "Reviewed change"})

    async def test_pinned_checkout_admin_approval_crosses_real_unix_broker(self):
        import asyncio
        import shutil
        import subprocess
        from execution.broker import UnixBroker
        from execution.client import BrokerClient
        from execution.protocol import FRAME_LIMIT

        if not shutil.which("git"):
            self.skipTest("requires local Git")
        admin = {"Authorization": "Bearer " + "a" * 40}
        writer = {"Authorization": "Bearer " + "o" * 40}
        api = "/api/projects/default/engineering"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            def git(*args):
                return subprocess.check_output(["git", "-c", "user.name=fixture", "-c",
                    "user.email=fixture@localhost", *args], cwd=source, stderr=subprocess.DEVNULL).decode().strip()
            git("init", "--quiet")
            (source / "sample.py").write_text("def sample():\n    return 1\n")
            git("add", "sample.py")
            git("commit", "-qm", "fixture")
            commit = git("rev-parse", "HEAD")
            catalog = root / "catalog"
            mirror = catalog / "default/sample.git"
            mirror.parent.mkdir(parents=True)
            git("clone", "--bare", "--no-local", ".", str(mirror))
            endpoint = UnixBroker(Broker(root / "broker", None, None, repository_catalog=catalog))
            socket = root / "b.sock"
            server = await asyncio.start_unix_server(endpoint.handle, socket, limit=FRAME_LIMIT)
            async with server, self.start(root / "data", broker=True) as (app, client):
                app.state.execution_broker = BrokerClient(socket)
                status = {"operation": "checkout.status", "arguments": {}}
                self.assertEqual((await client.post(api + "/actions", headers=writer, json=status)).json(),
                                 {"available": True, "checkout": None})
                self.assertFalse((root / "broker/projects").exists())
                action = {"operation": "checkout.attach", "arguments": {"source": "sample", "commit": commit}}
                issued = await client.post(api + "/approval", headers=admin, json=action)
                self.assertEqual(issued.status_code, 200, issued.text)
                action["approval"] = issued.json()["approval"]
                denied = await client.post(api + "/actions", headers=writer, json=action)
                self.assertEqual(denied.status_code, 403)
                approved = await client.post(api + "/actions", headers=admin, json=action)
                self.assertEqual(approved.json()["commit"], commit)
                replay = await client.post(api + "/actions", headers=admin, json=action)
                self.assertEqual(replay.status_code, 403)
                lookup = {"operation": "checkout.list", "arguments": {"commit": commit}}
                listed = await client.post(api + "/actions", headers=writer, json=lookup)
                self.assertEqual(listed.json()["files"][0]["oid"], git("rev-parse", "HEAD:sample.py"))
                select = {"operation": "checkout.materialize", "arguments": {"commit": commit, "paths": ["sample.py"]}}
                issued = await client.post(api + "/approval", headers=admin, json=select)
                select["approval"] = issued.json()["approval"]
                active = await client.post(api + "/actions", headers=admin, json=select)
                self.assertEqual(active.json()["active_files"], 1)
                attached = (await client.post(api + "/actions", headers=writer, json=status)).json()
                self.assertTrue(attached["available"])
                self.assertEqual(attached["checkout"], {"source": "sample", "commit": commit, "files": 1,
                    "bytes": len("def sample():\n    return 1\n"), "excluded_entries": 0, "materialized": True})
                mirror.rename(mirror.with_name("removed.git"))
                self.assertEqual((await client.post(api + "/actions", headers=writer, json=status)).json(),
                                 {"available": False, "checkout": None})
            await endpoint.shutdown()

    def test_control_value_diagnostic_exposes_rendering_channel_to_repair(self):
        action = {"type": "click_expect_change", "selector": "#calculate",
                  "result_selector": "#estimate", "text": "ready"}
        result = {"browser": {"error": "browser_assertion_failed", "viewports": [{
            "width": 390, "status": 200, "document_width": 390,
            "checks": [{"type": "http_status", "passed": True},
                       {"type": "click_expect_change", "passed": False, "failure_reason": "text_unchanged",
                        "observed_text": "", "expected_in_control_value": True}],
        }]}}
        evidence = json.loads(_repair_evidence(result, [action]))
        self.assertIn("value, but not in DOM text", evidence["repair_hint"])
        self.assertEqual(evidence["failed_actions"][0]["action"], action)
        self.assertTrue(evidence["failed_actions"][0]["expected_in_control_value"])
        self.assertEqual(evidence["failed_actions"][0]["observed_text"], "")
        self.assertIn("Blank text and zero are different", evidence["exact_result_contract"])

    def test_text_failure_reports_only_successful_fills_for_the_current_click(self):
        actions = [
            {"type": "fill", "selector": "#item", "text": "Previous"},
            {"type": "click", "selector": "#add"},
            {"type": "fill", "selector": "#item", "text": "Brush handles"},
            {"type": "expect_text_exact", "selector": "#count", "text": "1"},
            {"type": "click_expect_change", "selector": "#add", "result_selector": "#count", "text": "2"},
            {"type": "fill", "selector": "#item", "text": "Unreached"},
        ]
        checks = [{"type": "http_status", "passed": True}] + [
            {"type": action["type"], "passed": True} for action in actions[:4]
        ] + [{"type": "click_expect_change", "passed": False, "failure_reason": "text_unchanged"},
             {"type": "fill", "passed": False, "skipped": True}]
        result = {"browser": {"error": "browser_assertion_failed", "viewports": [
            {"width": 390, "status": 200, "document_width": 390, "checks": checks},
        ]}}
        evidence = json.loads(_repair_evidence(result, actions))
        self.assertEqual(evidence["failed_actions"][0]["preceding_fills"],
                         [{"selector": "#item", "text": "Brush handles"}])
        self.assertEqual(evidence["failed_actions"][0]["action"], actions[4])
        self.assertEqual(len(evidence["failed_actions"]), 1)

    def test_failed_result_retains_only_an_immediate_successful_input(self):
        fill = {"type": "fill", "selector": "#measure", "text": "28"}
        check = {"type": "expect_text", "selector": "#reading > :only-child", "text": "warm"}

        def evidence(action, passed=True):
            checks = [{"type": "http_status", "passed": True},
                      {"type": action["type"], "passed": passed},
                      {"type": check["type"], "passed": False, "failure_reason": "selector_missing"}]
            result = {"browser": {"error": "browser_assertion_failed", "viewports": [
                {"width": 390, "status": 200, "document_width": 390, "checks": checks}]}}
            return json.loads(_repair_evidence(result, [action, check]))["failed_actions"][0]

        self.assertEqual(evidence(fill)["verified_input"], fill)
        self.assertNotIn("verified_input", evidence(fill, False))
        self.assertNotIn("verified_input", evidence({"type": "navigate", "path": "/"}))

    def test_browser_failure_reports_latest_verified_checkbox_in_current_page(self):
        actions = [
            {"type": "set_checked", "selector": "#old", "checked": True},
            {"type": "navigate", "path": "/"},
            {"type": "set_checked", "selector": "#filter", "checked": True},
            {"type": "set_checked", "selector": "#filter", "checked": False},
            {"type": "expect_hidden", "selector": "#row"},
        ]
        checks = [{"type": "http_status", "passed": True}] + [
            {"type": action["type"], "passed": True} for action in actions[:-1]
        ] + [{"type": "expect_hidden", "passed": False, "failure_reason": "control_visible"}]
        result = {"browser": {"error": "browser_assertion_failed", "viewports": [
            {"width": 390, "status": 200, "document_width": 390, "checks": checks},
        ]}}
        evidence = json.loads(_repair_evidence(result, actions))
        self.assertEqual(evidence["failed_actions"][0]["verified_checkbox_values"], {"#filter": False})

    def test_reload_failure_reports_the_successful_pre_reload_assertion(self):
        actions = [
            {"type": "click_expect_change", "selector": "#add", "result_selector": "#saved", "text": "Birch"},
            {"type": "navigate", "path": "/"},
            {"type": "expect_text_exact", "selector": "#saved", "text": "Birch"},
        ]
        checks = [{"type": "http_status", "passed": True}] + [
            {"type": action["type"], "passed": True} for action in actions[:2]
        ] + [{"type": "expect_text_exact", "passed": False, "failure_reason": "selector_missing"}]
        result = {"browser": {"error": "browser_assertion_failed", "viewports": [
            {"width": 390, "status": 200, "document_width": 390, "checks": checks},
        ]}}
        evidence = json.loads(_repair_evidence(result, actions))
        self.assertEqual(evidence["failed_actions"][0]["verified_before_reload"],
                         {"verified_action": 1, "reload_action": 2, "path": "/"})
        actions[0]["text"] = "Different"
        evidence = json.loads(_repair_evidence(result, actions))
        self.assertNotIn("verified_before_reload", evidence["failed_actions"][0])

    def test_v2_conversation_rows_upgrade_without_reclassifying_legacy_work(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "v2.db"
            with sqlite3.connect(path) as db:
                db.executescript(SCHEMA.read_text() + CONVERSATION_SCHEMA.read_text())
                db.execute("PRAGMA user_version=2")
                db.execute("INSERT INTO projects VALUES('default','Default','before','before')")
                db.execute("INSERT INTO conversations VALUES('chat','default','Existing','before','before')")
                db.execute("""INSERT INTO conversation_runs(id,conversation,mode,status,usage,max_tokens,
                    dispatches,created_at,updated_at) VALUES('legacy','chat','direct','completed','{}',24000,1,'before','before')""")
                db.execute("INSERT INTO conversation_messages(conversation,run_id,role,content,created_at) "
                           "VALUES('chat','legacy','user','Existing prompt','before')")
            os.chmod(path, 0o600)
            with closing(Store(path)) as store:
                legacy = store.conversations.run("default", "chat", "legacy")
                self.assertNotIn("strategy", legacy)
                self.assertEqual(store.conversations.conversation("default", "chat")["messages"][0]["content"], "Existing prompt")
                engineering = store.conversations.create_run("default", "chat", "Build", "workflow", 24000,
                                                             actor="operator", engineering=True)
                self.assertEqual(engineering["strategy"], "engineering")
                self.assertEqual(store._db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            with closing(Store(path)) as reopened:
                self.assertEqual(reopened.conversations.run("default", "chat", engineering["id"])["strategy"], "engineering")

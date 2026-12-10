"""Check the Auto cohort's independent scoring and verification boundaries."""

import ast
from collections import Counter
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import accept_relay_next as gate
from scripts.acceptance_profile import AcceptanceProfile
from scripts.fixtures.relay_next import CASES


def case(id):
    return next(case for case in CASES if case.id == id)


class RelayNextAcceptanceTests(unittest.TestCase):
    def test_hardware_blocker_stays_distinct_from_scored_model_failure(self):
        self.assertEqual(gate.resource_blocker([{"terminal_code": "local_resources"}]), "local_resources")
        self.assertIsNone(gate.resource_blocker([{"terminal_code": "verification_failed"}]))

    def test_capability_report_can_follow_real_routing_without_answer_inference(self):
        run = {"result": {"simulated": False}, "usage": {"calls": 1, "cost_usd": 0}}
        detail = {"model": "fixture", "provider": "local", "transport": "local", "simulated": False}
        events = [{"kind": "intent.classified", "detail": detail}]
        self.assertEqual(gate.local.provenance(run, events, "fixture"), {"confirmed_model_events": 1})
        detail["transport"] = "injected"
        with self.assertRaisesRegex(RuntimeError, "local_model_provenance"):
            gate.local.provenance(run, events, "fixture")

    def test_cohort_has_unique_tasks_and_valid_discriminating_browser_inputs(self):
        self.assertEqual(len({case.id for case in CASES}), 20)
        self.assertEqual(Counter(case.group for case in CASES), dict.fromkeys(gate.GROUPS, 5))
        for fixture in CASES:
            if fixture.grade == "browser":
                with self.subTest(fixture=fixture.id):
                    exam = gate.browser_exam(fixture.check, 241029)
                    self.assertEqual(exam.viewports, [390, 1280])
                    self.assertTrue(any(action.type == "click" for action in exam.actions))
                    self.assertTrue(any(action.type == "expect_text_exact" for action in exam.actions))

    def test_protected_fixture_tests_reproduce_original_repairs_and_pass_existing_projects(self):
        for fixture in CASES:
            if not fixture.source:
                continue
            with self.subTest(fixture=fixture.id):
                service, checks = ModuleType("service"), ModuleType("test_service")
                # These are evaluator-authored static fixtures. Candidate code uses OCI.
                exec(fixture.source["service.py"], service.__dict__)
                with patch.dict("sys.modules", {"service": service}):
                    exec(fixture.source["test_service.py"], checks.__dict__)
                    suite = unittest.defaultTestLoader.loadTestsFromModule(checks)
                    observed = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
                self.assertEqual(observed.testsRun, 1)
                self.assertFalse(observed.errors)
                self.assertEqual(len(observed.failures), int(fixture.group == "repair"))

    def test_repository_grader_keeps_expected_outputs_outside_execution_and_preserves_json_types(self):
        fixture = case("rate-boundary")

        class Sandbox:
            def __init__(self, answer):
                self.answer = answer

            def run(self, files, argv, *, timeout):
                program = ast.parse(files[argv[1]])
                observations = next(node.iter for node in program.body if isinstance(node, ast.For))
                inputs = ast.literal_eval(observations)
                if inputs != [args for args, _ in fixture.check[1]]:
                    raise AssertionError("Protected sample outputs reached the candidate process")
                return SimpleNamespace(exit_code=0, stdout=json.dumps(self.answer))

        expected = [{"value": value} for _, value in fixture.check[1]]
        self.assertEqual(gate.python_grade(Sandbox(expected), fixture, {"service.py": b""}), 4)
        coerced = [{"value": int(row["value"])} for row in expected]
        with self.assertRaisesRegex(gate.CriterionFailed, "independent_project_output_incorrect"):
            gate.python_grade(Sandbox(coerced), fixture, {"service.py": b""})

    def test_browser_grader_rejects_skipped_actions_and_missing_viewports(self):
        exam = gate.browser_exam("split", 241029)
        checks = [{"type": kind, "passed": True}
                  for kind in ("http_status", *(a.type for a in exam.actions), "responsive")]
        views = [{"width": width, "document_width": width, "status": 200, "checks": [dict(c) for c in checks]}
                 for width in exam.viewports]
        report = {"passed": True, "error": None, "viewports": views}
        self.assertEqual(gate.score_views(report, exam), 2 * len(checks))
        views[0]["checks"][2]["skipped"] = True
        with self.assertRaisesRegex(gate.CriterionFailed, "browser_behavior_failed"):
            gate.score_views(report, exam)
        with self.assertRaisesRegex(gate.CriterionFailed, "viewport_inventory"):
            gate.score_views({**report, "viewports": views[1:]}, exam)

    def test_discussion_does_not_pass_if_it_changed_the_project(self):
        result = {"answer": "git diff and git log"}
        run = {"status": "completed", "strategy": "adaptive", "result": result}
        gate.grade_answer(case("discussion-only"), run, [])
        with self.assertRaisesRegex(gate.CriterionFailed, "unexpected_execution"):
            gate.grade_answer(case("discussion-only"), run, [{"kind": "repository.receipt"}])
        with self.assertRaisesRegex(gate.CriterionFailed, "required_answer_evidence_missing"):
            gate.grade_answer(case("discussion-only"), {**run, "result": {"answer": "git diff"}}, [])

    def test_full_target_requires_twenty_scored_cases_and_no_false_success(self):
        rows = [
            {**gate.public_row(fixture), "status": "VERIFIED" if index < 18 else "FAILED"}
            for index, fixture in enumerate(CASES)
        ]
        self.assertTrue(gate.summarize(rows, full=True)["full_cohort_target_met"])
        self.assertFalse(gate.summarize(rows[:-1], full=True)["full_cohort_target_met"])
        rows[-1]["false_success"] = True
        self.assertFalse(gate.summarize(rows, full=True)["full_cohort_target_met"])


class RelayNextAcceptanceRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_acceptance_transports_pin_the_model_before_scoring(self):
        fixtures = [case("short-followup"), case("reading-time")]
        report = {"model": {}, "sandbox": {}, "cases": [gate.public_row(fixture) for fixture in fixtures]}
        args = SimpleNamespace(image="sha256:" + "a" * 64, engine="docker", socket=None, run_local_model=True,
                               context=8192, seed=241029)
        profile = AcceptanceProfile(model="fixture:12b")
        with (patch.object(AcceptanceProfile, "inventory", return_value=("sha256:" + "b" * 64, "installed")),
              patch.object(gate, "ContainerSandbox"), patch.object(gate.local, "ready_model", return_value={}),
              patch.object(gate.local, "chat_api") as chat_api, patch.object(gate, "services") as services,
              patch.object(gate, "exercise", return_value=1)):
            services.return_value.__aenter__.return_value = (None, None)
            await gate.measure(args, fixtures, profile, report, lambda: None)
        self.assertEqual(chat_api.call_args.kwargs["model"], profile.model)
        self.assertEqual(services.call_args.kwargs["pinned_model"], profile.model)
        self.assertTrue(all(row["status"] == "VERIFIED" for row in report["cases"]))

    async def test_authenticated_auto_transport_accepts_deterministic_math_and_reports_blocked_build(self):
        profile = AcceptanceProfile()
        settings = {"MODEL_PROVIDER": "mock", "RELAY_AUTOMATIONS_DISABLED": "1"}
        with TemporaryDirectory() as directory:
            async with gate.local.chat_api(Path(directory), settings) as api:
                for id in ("quick-arithmetic", "no-broker"):
                    with self.subTest(id=id):
                        fixture = case(id)
                        row = gate.public_row(fixture)
                        count = await gate.exercise(api, None, None, fixture, profile, row, 241029)
                        self.assertEqual(count, 1)
                        self.assertEqual(len(row["turns"]), 1)

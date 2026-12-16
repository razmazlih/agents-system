"""Synthetic inventory and HTTP responses only. These checks establish no real model quality."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from lab.__main__ import main
from lab.evaluation import evaluate_models
from lab.model_policy import CHECKLIST
from lab.model_retest import run_model_retest
from lab.model_study import run_model_study
from lab.state import LabLedger, encoded
from models import Gateway


def fixture(path, visible, heldout):
    cases = [{"id": f"{split}-{path.stem}", "category": "answer", "feature": "exact", "language": "en",
              "split": split, "input": {"prompt": prompt}, "expected": {"alternatives": ["correct"]}}
             for split, prompt in (("visible", visible), ("heldout", heldout))]
    path.write_text(json.dumps({"schema": 1, "version": "1.0.0", "cases": cases}))
    return path


class ModelRetestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.ledger = self.enterContext(LabLedger(home))
        self.pins = {"small": "sha256:" + "1" * 64, "large": "sha256:" + "2" * 64}
        self.calls = []
        self.regress = self.mismatch = False
        self.enterContext(patch("lab.model_study.installed_identities", return_value=self.pins))
        self.inventory = self.enterContext(patch("lab.model_retest.installed_identities", return_value=self.pins))
        self.arm_inventory = self.enterContext(patch("lab.evaluation.installed_identities",
                                                      side_effect=lambda url, names: {n: self.pins[n] for n in names}))
        create = Gateway.from_env
        self.enterContext(patch.object(Gateway, "from_env", side_effect=lambda env, transport: create(
            env, transport=transport or httpx.MockTransport(self.reply))))
        options = dict(model="small", alternate="large", max_tokens=12000, timeout=10)
        source = await run_model_study(self.ledger, url="http://127.0.0.1:63001/v1", **options,
                                       dataset_path=fixture(home / "old.json", "First task", "Second task"))
        self.assertEqual(source["verdict"], "qualified_for_review")
        self.run_id = source["run_id"]
        self.future = fixture(home / "new.json", "Unused task", "Fresh task")
        self.options = dict(options, source_run=self.run_id, url="http://127.0.0.1:63002/v1",
                            kind="model-routing", dataset_path=self.future)
        self.calls.clear()
        self.arm_inventory.reset_mock()

    def reply(self, request):
        body = json.loads(request.content)
        self.calls.append(body)
        improved = body["model"] == "large" or CHECKLIST["exact_answer"] in body["messages"][0]["content"]
        text = "correct" if improved != self.regress else "wrong"
        return httpx.Response(200, json={"model": "alien" if self.mismatch else body["model"],
                                        "choices": [{"message": {"content": text}}],
                                        "usage": {"prompt_tokens": 15, "completion_tokens": 1}})

    async def retest(self, **options):
        return await run_model_retest(self.ledger, **dict(self.options, **options))

    async def test_both_winners_replay_only_on_fresh_heldout_with_bounded_arms(self):
        original = self.ledger.inspect(self.run_id)
        for kind, second in (("model-routing", "large"), ("prompt", "small")):
            with self.subTest(kind=kind), patch("lab.model_retest.evaluate_models", wraps=evaluate_models) as measure:
                self.calls.clear()
                report = await self.retest(kind=kind, max_tokens=6001)
                self.assertEqual(report["verdict"], "qualified_for_review")
                self.assertEqual(report["comparison"]["gains"], ["heldout-new"])
                self.assertEqual(report["paired_outcomes"], [{
                    "id": "heldout-new", "before": False, "after": True, "lost_checks": [], "flag_delta": None}])
                self.assertNotIn("Fresh task", encoded(report))
                self.assertNotIn('"wrong"', encoded(report))
                self.assertEqual([r["model"] for r in self.calls], ["small", second])
                self.assertEqual([r["messages"][1]["content"] for r in self.calls], ["Fresh task"] * 2)
                self.assertEqual(measure.await_args.kwargs["max_tokens"], 3000)
                self.assertEqual(measure.await_args.kwargs["max_output_tokens"], 160)
                stored = self.ledger.inspect(report["run_id"])
                self.assertEqual((stored["kind"], stored["status"]), ("model-policy-retest", "completed"))
                self.assertEqual(stored["result"]["source_report_sha256"], original["result"]["report_sha256"])
                self.assertEqual([s["step"] for s in stored["checkpoints"]], ["source", "verification"])
        self.assertEqual(original, self.ledger.inspect(self.run_id))
        self.assertEqual(self.ledger.champions(), [])
        self.assertEqual(self.ledger.learning_history(), [])

    async def test_harmful_route_regresses_and_cannot_be_used_as_a_study(self):
        self.regress = True
        report = await self.retest()
        self.assertEqual(report["verdict"], "regressed")
        self.assertEqual(report["comparison"]["regressions"], ["heldout-new"])
        self.assertEqual(report["paired_outcomes"], [{
            "id": "heldout-new", "before": True, "after": False,
            "lost_checks": ["exact_answer"], "flag_delta": None}])
        with self.assertRaises(ValueError):
            await self.retest(source_run=report["run_id"])
        self.assertEqual(len(self.calls), 2)

    def test_incorrect_tie_retains_lost_criteria_and_flag_delta_without_prompt_or_answer(self):
        from lab.model_retest import _paired_outcomes

        old = {"id": "amber", "correct": False, "hallucinations": 1, "text": "old text",
               "checks": {"required_claims": True, "supporting_citations": False, "sensitive": True}}
        new = dict(old, text="new text", checks={"required_claims": False}, hallucinations=2)
        other = {"id": "other", "correct": True, "checks": {"exact_answer": True}, "hallucinations": None}
        rows = _paired_outcomes([{"cases": [old, other]}, {"cases": [other, new]}])
        self.assertEqual(rows, [
            {"id": "amber", "before": False, "after": False, "lost_checks": ["required_claims"], "flag_delta": 1},
            {"id": "other", "before": True, "after": True, "lost_checks": [], "flag_delta": None}])

    async def test_renamed_visible_or_heldout_prompt_rejected_before_inventory(self):
        for prompt in ("  FIRST\u200b    task! ", "Ｓecond TASK", "Unused task"):
            fixture(self.future, "Unused task", prompt)
            with self.assertRaisesRegex(ValueError, "disjoint"):
                await self.retest()
        self.assertEqual(self.ledger.history(1)[0]["status"], "failed")
        self.inventory.assert_not_called()
        self.assertEqual(self.calls, [])

    async def test_exact_instructions_and_classifier_are_bound_before_temporal_replay(self):
        from lab.evaluation import _PROFILES, _PROMPTS

        for table, key, kind in ((CHECKLIST, "exact_answer", "prompt"), (_PROFILES, "general", "model-routing"),
                                 (_PROMPTS, "compact", "prompt")):
            with self.subTest(component=key), patch.dict(table, {key: table[key] + " (changed)"}):
                with self.assertRaisesRegex(ValueError, "binding"):
                    await self.retest(kind=kind)
        self.inventory.assert_not_called()
        self.assertEqual(self.calls, [])

    async def test_disjoint_study_required_before_either_visible_or_heldout_inference(self):
        from lab.model_retest import _check_disjoint
        from lab.evaluation import load_dataset
        old = self.ledger.home / "duplicate.json"
        for repeated in (" Same   problem [Other]. ", "Different question"):
            fixture(old, "same problem [Old]", repeated)
            if repeated == "Different question":
                document = json.loads(old.read_text())
                document["cases"].append(dict(document["cases"][-1], id="third"))
                old.write_text(json.dumps(document))
            with patch("lab.model_study.installed_identities") as inventory:
                with self.assertRaisesRegex(ValueError, "distinct"):
                    await run_model_study(self.ledger, model="small", alternate="large", max_tokens=12000,
                                          timeout=10, url=self.options["url"], dataset_path=old)
                inventory.assert_not_called()
            with self.assertRaisesRegex(ValueError, "distinct"):
                _check_disjoint(load_dataset(old), load_dataset(self.future))
        self.assertEqual(self.calls, [])

    async def test_missing_original_bindings_stay_historical(self):
        record = self.ledger.inspect(self.run_id)
        for row in record["checkpoints"]:
            if row["step"] == "reproduce":
                row["evidence"].pop("policy_bindings", None)
        with patch.object(self.ledger, "inspect", return_value=record):
            with self.assertRaisesRegex(ValueError, "binding"):
                await self.retest()
        self.inventory.assert_not_called()
        self.assertEqual(self.calls, [])

    async def test_ledger_cannot_authorize_another_model_protocol_endpoint_or_budget(self):
        for options in ({"model": "other"}, {"alternate": None}, {"alternate": "new"}, {"native_ollama": True},
                        {"url": "https://example.org/v1"}, {"model": "small-cloud"}, {"max_tokens": 511},
                        {"timeout": 181}, {"timeout": True}, {"kind": "other"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                await self.retest(**options)
        self.inventory.assert_not_called()
        self.assertEqual(self.calls, [])

    async def test_matching_report_bytes_cannot_qualify_ineligible_or_unapproved_routes(self):
        original = self.ledger.inspect(self.run_id)["result"]
        path = self.ledger.home / "reports" / self.run_id / "report.json"
        for field, value in (("verdict", "regressed"), ("comparison", {"measured": False}),
                             ("comparison", {"evidence": "transport_fixture"}),
                             ("policy", {"checklist": [], "routes": {"plain": "large", "referenced": "large"}}),
                             ("policy", {"checklist": [], "routes": {"plain": "unauthorized"}})):
            report = json.loads(encoded(original))
            report.pop("report_sha256")
            route = next(c for c in report["candidates"] if c["kind"] == "model-routing")
            if field == "comparison":
                route[field].update(value)
            else:
                route[field] = value
            raw = (encoded(report) + "\n").encode()
            path.write_bytes(raw)
            report["report_sha256"] = sha256(raw).hexdigest()
            self.ledger.db.execute("UPDATE runs SET result=? WHERE id=?", (encoded(report), self.run_id))
            with self.subTest(field=field), self.assertRaises(ValueError):
                await self.retest()
        self.inventory.assert_not_called()
        self.assertEqual(self.calls, [])

    async def test_stored_report_and_frozen_dataset_must_match(self):
        path = self.ledger.home / "reports" / self.run_id / "report.json"
        original = path.read_bytes()
        path.write_bytes(original + b" ")
        with self.assertRaisesRegex(ValueError, "report integrity"):
            await self.retest()
        path.write_bytes(original)
        for digest in (sha256(self.future.read_bytes()).hexdigest(), self.ledger.inspect(self.run_id)["dataset"]):
            source = self.ledger.db.execute("SELECT source FROM datasets WHERE digest=?", (digest,)).fetchone()[0]
            self.ledger.db.execute("UPDATE datasets SET source=? WHERE digest=?", (b"{}", digest))
            with self.assertRaisesRegex(ValueError, "dataset integrity"):
                await self.retest()
            self.ledger.db.execute("UPDATE datasets SET source=? WHERE digest=?", (source, digest))
        self.inventory.assert_not_called()
        self.assertEqual(self.calls, [])

    async def test_identity_drift_before_during_and_after_comparison_withholds_credit(self):
        changed = dict(self.pins, large="sha256:" + "3" * 64)
        self.inventory.side_effect = [changed, self.pins, self.pins, self.pins, changed]
        self.assertEqual((await self.retest())["verdict"], "blocked")
        self.arm_inventory.side_effect = [changed, changed, self.pins, self.pins]
        self.assertEqual((await self.retest())["verdict"], "blocked")
        self.assertEqual(self.calls, [])
        report = await self.retest()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual((report["verdict"], report["reason"]), ("blocked", "model_identity_changed"))
        self.assertIsNone(report["comparison"])
        self.assert_unscored_usage(report)

    def assert_unscored_usage(self, report):
        self.assertEqual(report["arms"], [])
        self.assertEqual(report["model_identities"], {})
        self.assertIsNone(report["paired_outcomes"])
        self.assertEqual(len(report["metrics"]), 2)
        for metrics in report["metrics"]:
            self.assertEqual((metrics["calls"], metrics["input_tokens"], metrics["output_tokens"]), (1, 15, 1))
            self.assertEqual((metrics["errors"], metrics["uncertain_calls"]), ({}, 0))
            self.assertIn("provider_usage", metrics)
            self.assertGreaterEqual(metrics["median_ms"], 0)
            self.assertTrue({"accuracy", "correct", "hallucination_flags", "cases"}.isdisjoint(metrics))
        self.assertEqual(self.ledger.inspect(report["run_id"])["result"]["metrics"], report["metrics"])

    async def test_last_inventory_timeout_preserves_completed_cost_without_scores(self):
        self.inventory.side_effect = [self.pins, TimeoutError()]
        report = await self.retest()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual((report["verdict"], report["reason"]), ("blocked", "retest_deadline"))
        self.assertIsNone(report["comparison"])
        self.assert_unscored_usage(report)

    async def test_fixture_or_wrong_response_identity_cannot_qualify(self):
        report = await self.retest(transport=httpx.MockTransport(self.reply))
        self.assertEqual((report["verdict"], report["evidence"]), ("blocked", "transport_fixture"))
        self.assertIsNone(report["paired_outcomes"])
        self.assertFalse(report["comparison"]["measured"])
        self.inventory.assert_not_called()
        self.mismatch = True
        report = await self.retest()
        self.assertEqual(report["verdict"], "blocked")
        self.assertFalse(report["comparison"]["measured"])
        self.assertEqual(len(self.calls), 3)

    async def test_timeout_blocks_and_unexpected_error_records_only_failure_class(self):
        with patch("lab.model_retest.evaluate_models", side_effect=[TimeoutError(), RuntimeError("sensitive")]):
            report = await self.retest()
            self.assertEqual((report["verdict"], report["reason"]), ("blocked", "retest_deadline"))
            self.assertIsNone(report["paired_outcomes"])
            self.assertIsNone(report["metrics"])
            with self.assertRaises(RuntimeError):
                await self.retest()
        failed = self.ledger.inspect(self.ledger.history(1)[0]["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertNotIn("sensitive", str(failed))


class RetestCommandTests(unittest.TestCase):
    def test_cli_forwards_explicit_study_dataset_protocol_and_limits(self):
        with TemporaryDirectory() as home, patch("lab.model_retest.run_model_retest", return_value={}) as run:
            argv = ["lab", "--home", home, "model-retest", "--from-run", "a" * 32, "--kind", "model-routing",
                    "--model", "small", "--challenger-model", "large", "--native-ollama", "--dataset", "future.json",
                    "--model-timeout", "45", "--max-tokens", "16000", "--model-url", "http://127.0.0.1:63002/v1"]
            with patch("sys.argv", argv), redirect_stdout(StringIO()):
                self.assertEqual(main(), 0)
            self.assertEqual(run.await_args.kwargs, dict(source_run="a" * 32, kind="model-routing", model="small",
                             alternate="large", native_ollama=True, dataset_path=Path("future.json"), timeout=45,
                             max_tokens=16000, url="http://127.0.0.1:63002/v1"))

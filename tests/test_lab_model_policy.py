import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from lab.evaluation import evaluate_models, load_dataset
from lab.model_policy import derive_policies, input_class, validate_policy
from lab.model_study import _assess_candidate, run_model_study
from lab.state import LabLedger


class ModelStudyTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_study_uses_only_the_selected_chat_models_and_records_the_protocol(self):
        from models.hardware import Hardware

        calls = []
        pins = {"gemma3:4b": "1" * 64, "qwen3.6:27b": "2" * 64}

        def respond(request):
            self.assertNotIn("authorization", request.headers)
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [
                    {"name": name, "size": 3000000000, "digest": digest,
                     "capabilities": ["completion", "thinking"]} for name, digest in pins.items()
                ]})
            if request.url.path == "/api/ps":
                return httpx.Response(200, json={"models": []})
            if request.url.path == "/api/show":
                self.assertIn(json.loads(request.content)["model"], pins)
                return httpx.Response(200, json={"capabilities": ["completion", "thinking"]})
            self.assertEqual(request.url.path, "/api/chat")
            row = json.loads(request.content)
            calls.append(row)
            return httpx.Response(200, json={
                "model": row["model"], "message": {"content": "19"}, "done": True,
                "done_reason": "stop", "prompt_eval_count": 17, "eval_count": 1,
            })

        incumbent = {"checklist": [], "routes": {}}
        selective = {"checklist": [], "routes": {"referenced": "qwen3.6:27b"}}
        hardware = Hardware("Linux", "x86_64", logical_cores=16, ram_total_mib=65536, ram_available_mib=54000)
        with patch("models.gateway.inference_probe", return_value=lambda: hardware):
            outcome = await evaluate_models(
                load_dataset(), [{"model": "gemma3:4b"}] * 2, allowed_models=set(pins),
                policies=[incumbent, selective], transport=httpx.MockTransport(respond),
                url="http://127.0.0.1:63001/v1", native_ollama=True,
            )
        self.assertFalse(outcome["comparison"]["measured"])
        from lab.evaluation import compare
        old, new = outcome["reports"]
        self.assertTrue(compare(old, new)["comparable"])
        other = {k: v for k, v in new.items() if k != "model_protocol"}
        self.assertFalse(compare(old, other)["comparable"])
        self.assertEqual(len(calls), 8)
        for report, batch in zip(outcome["reports"], (calls[:4], calls[4:])):
            self.assertEqual(report["evidence"], "transport_fixture")
            self.assertEqual(report["model_protocol"], "ollama")
            self.assertEqual([c["confirmed_model"] for c in report["cases"]], [r["model"] for r in batch])
        self.assertEqual({c["model"] for c in calls[:4]}, {"gemma3:4b"})
        self.assertEqual({c["model"] for c in calls[4:]}, set(pins))
        for call in calls:
            self.assertEqual(call["options"]["num_predict"], 160)
            if call["model"] == "qwen3.6:27b":
                self.assertIs(call["think"], False)

    async def test_native_study_denies_unpinned_remote_or_mixed_protocol_inputs(self):
        with self.assertRaises(ValueError):
            await evaluate_models(load_dataset(), [{"model": "x"}], allowed_models={"x"},
                                  url="https://example.com/v1", native_ollama=True)
        with self.assertRaises(ValueError):
            await evaluate_models(load_dataset(), [{"model": "deterministic-v1", "provider": "mock"}],
                                  allowed_models={"x"}, native_ollama=True)
        with self.assertRaises(ValueError):
            await evaluate_models(load_dataset(), [{"model": "x"}], allowed_models={"x"}, native_ollama="yes")
        with (patch("lab.evaluation.installed_identities", return_value={"x": "sha256:" + "b" * 64}),
              patch("models.Gateway.generate") as dispatched):
            outcome = await evaluate_models(load_dataset(), [{"model": "x"}], allowed_models={"x"}, native_ollama=True,
                                            expected_pins={"x": "sha256:" + "a" * 64})
        dispatched.assert_not_called()
        report, = outcome["reports"]
        self.assertEqual(report["blocked_reason"], "model_identity_changed")
        self.assertEqual(report["metrics"]["calls"], 0)
        self.assertFalse(report["model_identities"])
        self.assertTrue(all(row["correct"] is None for row in report["cases"]))

    async def test_empty_cutoff_charges_the_attempt_without_releasing_scores_or_retrying(self):
        from models import Gateway

        calls = []
        model = "fixture:local"

        def respond(request):
            calls.append(request.url.path)
            return httpx.Response(200, json={
                "model": model, "choices": [{"finish_reason": "length", "message": {"content": "  "}}],
                "usage": {"prompt_tokens": 31, "completion_tokens": 160},
            })

        # Exercise the inventory and stop-on-unconfirmed path without a host service.
        create = Gateway.from_env
        with (patch("lab.evaluation.installed_identities", return_value={model: "sha256:" + "a" * 64}),
              patch.object(Gateway, "from_env", side_effect=lambda env, **kw: create(
                  env, transport=httpx.MockTransport(respond)))):
            outcome = await evaluate_models(load_dataset(), [{"model": model}] * 2, split="visible",
                                            allowed_models={model}, url="http://127.0.0.1:63001/v1")
        self.assertEqual(calls, ["/v1/chat/completions"])
        left, right = outcome["reports"]
        self.assertEqual((left["metrics"]["calls"], right["metrics"]["calls"]), (1, 0))
        failed = left["cases"][0]
        self.assertEqual((failed["status"], failed["error"]), ("failed", "output_limit"))
        self.assertEqual((failed["usage"]["input_tokens"], failed["usage"]["output_tokens"],
                          failed["usage"]["uncertain_calls"]), (31, 160, 0))
        for report in (left, right):
            self.assertEqual(report["blocked_reason"], "local_response_unconfirmed")
            self.assertEqual(report["evidence"], "unverified_local_model")
            self.assertEqual(report["model_identities"], {})
            for row in report["cases"]:
                self.assertIsNone(row["correct"])
                self.assertIsNone(row["confirmed_model"])
                self.assertNotIn("text", row)

    async def test_partial_response_cannot_supply_a_study_answer_but_keeps_attempt_usage(self):
        calls = []

        def respond(request):
            calls.append(request.url.path)
            finish = "length" if len(calls) % 2 else "stop"
            return httpx.Response(200, json={
                "model": "fixture:local", "choices": [{"finish_reason": finish, "message": {"content": "19"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3},
            })

        transport = httpx.MockTransport(respond)
        observed = await evaluate_models(load_dataset(), [{"model": "fixture:local"}], split="visible",
                                         allowed_models={"fixture:local"}, transport=transport,
                                         policies=[{"routes": {}, "checklist": []}])
        report, = observed["reports"]
        failed, complete = report["cases"]
        self.assertEqual((failed["status"], failed["error"]), ("failed", "output_limit"))
        self.assertNotIn("text", failed)
        self.assertEqual((failed["usage"]["input_tokens"], failed["usage"]["output_tokens"]), (12, 3))
        self.assertEqual((complete["status"], complete["error"], complete["text"]), ("completed", None, "19"))
        with TemporaryDirectory() as home, LabLedger(Path(home)) as ledger, patch(
                "lab.model_study.derive_policies") as derive:
            result = await run_model_study(ledger, model="fixture:local", transport=transport,
                                           max_tokens=12000, timeout=10, url="http://127.0.0.1:63001/v1")
            derive.assert_not_called()
            self.assertEqual((result["verdict"], result["reason"], result["candidates"]),
                             ("blocked", "visible_reproduction_incomplete", []))
            checkpoint, = ledger.inspect(result["run_id"])["checkpoints"]
            first, repeat = checkpoint["evidence"]["metrics"]
            for arm in (first, repeat):
                self.assertEqual((arm["cases"], arm["completed"], arm["calls"]), (2, 1, 2))
                self.assertEqual(arm["errors"], {"output_limit": 1})
                self.assertEqual((arm["input_tokens"], arm["output_tokens"]), (24, 6))
                self.assertEqual(arm["provider_usage"]["measured_calls"], 2)

    def test_only_consistently_observed_visible_failures_can_generate_policies(self):
        dataset = load_dataset()
        cases = [c for c in dataset.cases if c.split == "visible" and c.category in {"answer", "research"}]
        def repeat(extra):
            return {"split": "visible", "dataset_digest": dataset.digest, "evidence": "local_model",
                    "config": {"model": "fast"}, "simulated": False,
                    "cases": [{"id": c.id, "status": "completed", "checks": {
                        "exact_answer": c.category != "answer", "required_claims": extra}} for c in cases]}
        results = [repeat(True), repeat(False)]
        issues, candidates = derive_policies(dataset, results, "careful")
        self.assertEqual(issues, {"exact_answer": 1})
        self.assertEqual(dict(candidates)["prompt"]["checklist"], ["exact_answer"])
        self.assertEqual(dict(candidates)["model-routing"]["routes"], {"plain": "careful"})
        with self.assertRaisesRegex(ValueError, "same incumbent"):
            derive_policies(dataset, [repeat(True), dict(repeat(True), model_protocol="ollama")])
        results[0]["split"] = "heldout"
        self.assertEqual(derive_policies(dataset, results, "careful"), ({}, []))
        for invalid in ({"checklist": ["unknown"], "routes": {}}, {"checklist": [], "routes": {"plain": "other"}},
                        {"checklist": [], "routes": {}, "max_cost_usd": 1}):
            with self.assertRaises(ValueError):
                validate_policy(invalid, {"fast"})

    async def test_transport_runs_conditional_model_and_instruction_without_qualifying(self):
        dataset = load_dataset()
        calls = []
        def handler(request):
            row = json.loads(request.content)
            self.assertNotIn("authorization", request.headers)
            self.assertNotIn("expected", row)
            calls.append(row)
            return httpx.Response(200, json={"model": row["model"], "choices": [{"message": {"content": "19"}}],
                                            "usage": {"prompt_tokens": 12, "completion_tokens": 1}})
        transport = httpx.MockTransport(handler)
        incumbent = {"checklist": [], "routes": {}}
        challenger = {"checklist": ["supporting_citations"], "routes": {"referenced": "careful"}}
        options = {"allowed_models": {"fast", "careful"}, "max_tokens": 6000, "timeout": 10, "transport": transport}
        report = await evaluate_models(dataset, [{"model": "fast"}]*2, policies=[incumbent, challenger], **options)
        self.assertFalse(report["comparison"]["improved"])
        for trial, submitted in zip(report["reports"], [calls[:4], calls[4:]]):
            self.assertEqual([row["confirmed_model"] for row in trial["cases"]], [c["model"] for c in submitted])
            self.assertEqual(trial["evidence"], "transport_fixture")
        first, second = calls[:4], calls[4:]
        self.assertEqual({c["model"] for c in first}, {"fast"})
        self.assertEqual({c["model"] for c in second}, {"fast", "careful"})
        for c in second:
            expected = "careful" if input_class(c["messages"][1]["content"]) == "referenced" else "fast"
            self.assertEqual(c["model"], expected)
            self.assertIn("source identifiers", c["messages"][0]["content"])
        with TemporaryDirectory() as home, LabLedger(Path(home)) as ledger:
            result = await run_model_study(ledger, model="fast", alternate="careful", url="http://127.0.0.1:63001/v1",
                                           max_tokens=12000, timeout=10, transport=transport)
            self.assertEqual((result["verdict"],result["candidates"],result["evidence"]),
                             ("inconclusive", [], "transport_fixture"))

    def test_route_credit_requires_gain_on_different_confirmed_model_bytes(self):
        # Synthetic comparator inputs isolate attribution from any model or network.
        fast, other = "f" * 64, "a" * 64
        pins = {"fast": fast, "careful": other, "alias": fast}
        def arm(first, second):
            return {"metrics": {"completed": 2, "cases": 2}, "cases": [
                {"id": key, "confirmed_model": model, "status": "completed"}
                for key, model in (("plain", first), ("referenced", second))]}
        def grade(alternate, gained):
            return _assess_candidate("model-routing", {"routes": {"referenced": alternate}, "checklist": []},
                                     {"reports": [arm("fast", "fast"), arm("fast", alternate)],
                                      "comparison": {"measured": True, "improved": True,
                                                     "gains": [gained], "regressions": []}}, pins)
        for alternate, gained in (("careful", "plain"), ("alias", "referenced"), ("fast", "referenced")):
            with self.subTest(alternate=alternate, gained=gained):
                result = grade(alternate, gained)
                self.assertEqual(result["verdict"], "inconclusive")
                self.assertEqual(result["comparison"]["changed_model_gains"], [])
                self.assertFalse(result["comparison"]["improved"])
        result = grade("careful", "referenced")
        self.assertEqual(result["verdict"], "qualified_for_review")
        self.assertEqual(result["arms"][1]["counts"], {"fast": 1, "careful": 1})
        self.assertEqual(result["comparison"]["changed_model_gains"], ["referenced"])
        for unconfirmed in (None, "not-in-inventory"):
            self.assertEqual(grade(unconfirmed, "referenced")["verdict"], "blocked")

    async def test_missing_identity_is_not_counted_or_used_to_generate_candidates(self):
        def wrong_identity(request):
            return httpx.Response(200, json={"model": "different", "choices": [{"message": {"content": "19"}}]})
        transport = httpx.MockTransport(wrong_identity)
        study = await evaluate_models(load_dataset(), [{"model": "fast"}], allowed_models={"fast"},
                                      policies=[{"checklist": [], "routes": {}}], transport=transport)
        self.assertTrue(all(r["status"] == "failed" and r["confirmed_model"] is None
                            for r in study["reports"][0]["cases"]))
        with TemporaryDirectory() as home, LabLedger(Path(home)) as ledger:
            with patch("lab.model_study.derive_policies") as derive:
                result = await run_model_study(ledger, model="fast", alternate="careful",
                                               url="http://127.0.0.1:63001/v1", transport=transport,
                                               max_tokens=12000, timeout=10)
            derive.assert_not_called()
            self.assertEqual((result["verdict"], result["reason"]), ("blocked", "visible_reproduction_incomplete"))

    async def test_incomplete_candidate_does_not_mask_other_arm_results(self):
        policy = {"routes": {}, "checklist": []}
        async def measure(dataset, configs, *, policies, split, **kwargs):
            if split == "visible":
                return {"reports": [{"metrics": {"completed": 1, "cases": 1}, "evidence": "local_model"}]}
            if policies[1]["routes"]:
                raise TimeoutError
            case = {"id": "plain", "confirmed_model": "fast", "status": "completed"}
            return {"reports": [{"cases": [case], "metrics": {"completed": 1, "cases": 1}}] * 2,
                    "comparison": {"measured": True, "improved": True, "regressions": [], "gains": ["plain"]}}
        # Synthetic reports and inventory isolate bookkeeping. No real inference or provider calls are made.
        proposals = [("prompt", policy), ("model-routing", {"routes": {"plain": "careful"}, "checklist": []})]
        with TemporaryDirectory() as home, LabLedger(Path(home)) as ledger, patch(
                "lab.model_study.derive_policies", return_value=({}, proposals)), patch(
                "lab.model_study.evaluate_models", side_effect=measure), patch(
                "lab.model_study.installed_identities", return_value={"fast": "f" * 64, "careful": "a" * 64}):
            result = await run_model_study(ledger, model="fast", alternate="careful", max_tokens=12000, timeout=10,
                                           url="http://127.0.0.1:63001/v1")
        self.assertEqual((result["verdict"], result["reason"]), ("blocked", "incomplete_candidate_arms"))
        first, second = result["candidates"]
        self.assertEqual((first["verdict"], second["verdict"]), ("qualified_for_review", "blocked"))
        self.assertEqual(second["reason"], "study_deadline")
        self.assertTrue(first["comparison"]["measured"])
        self.assertIsNone(second["comparison"])

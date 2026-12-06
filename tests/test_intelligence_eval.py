import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import httpx

from scripts.intelligence_eval import CASES, aggregate, cohort_paths, load_cases, score, summarize
from scripts.intelligence_trial import direct_turn, host_gate, inventory, relay_turn
from models.hardware import Hardware


class IntelligenceEvaluationTests(unittest.TestCase):
    def test_grades_accept_equivalent_numbers_and_reject_distractors_and_wrong_types(self):
        calculation = load_cases(CASES)[0]["grade"]
        for answer in ("391", "17 × 23 = 391", "The answer is 391."):
            self.assertTrue(score(answer, calculation))
        for answer in ("390", "It is either 390 or 391", "18 × 23 = 391", "391/0"):
            self.assertFalse(score(answer, calculation))
        self.assertTrue(score("17/4", {"number": "4.25"}))
        self.assertFalse(score("4.25 or 17", {"number": "4.25"}))
        self.assertTrue(score('{"qty":1}', {"json": {"qty": 1}}))
        for answer in ('{"qty":true}', '{"qty":3,"qty":1}', '```json\n{"qty":1}\n```'):
            self.assertFalse(score(answer, {"json": {"qty": 1}}))

    def test_public_cohort_covers_both_languages_and_distinct_tasks(self):
        rows = load_cases(CASES)
        self.assertEqual(len(rows), 20)
        self.assertEqual(len({r["family"] for r in rows}), 10)
        self.assertTrue(any(len(r["prompts"]) > 1 for r in rows))
        self.assertTrue(any("חשב" in r["prompts"][0] for r in rows))
        with TemporaryDirectory() as td:
            bad = Path(td) / "duplicate.json"
            bad.write_text(json.dumps(rows + [rows[0]]))
            with self.assertRaises(ValueError):
                load_cases(bad)

    def test_external_regression_split_remains_distinct_from_new_acceptance(self):
        with TemporaryDirectory() as directory:
            blinded, previous = (Path(directory) / f for f in ("new.json", "old.json"))
            blinded.write_text('["different"]')
            previous.write_bytes(blinded.read_bytes())
            with self.assertRaisesRegex(ValueError, "distinct cohorts"):
                cohort_paths(blinded, previous)
            previous.write_text('["previous"]')
            self.assertEqual(cohort_paths(blinded, previous, ["regression"]), {"regression": previous})
            with self.assertRaisesRegex(ValueError, "outside"):
                cohort_paths(CASES, previous)

    def test_partial_multiturn_run_and_unknown_inference_usage_do_not_get_credit(self):
        case = {"id": "test", "family": "context", "prompts": ["first", "second"], "grade": {"exact": "x"}}
        turn = dict(answer="x", seconds=.5, ttft=.1, ttft_source="ollama_content", calls=1,
                    input_tokens=None, output_tokens=None, tool_calls=0, mode="raw", error="incomplete",
                    estimated=False)
        incomplete = aggregate(case, {"digest": "a", "residency": "warm", "turns": [turn]})
        self.assertFalse(incomplete["correct"])
        self.assertNotIn("answer", incomplete)
        summary = summarize([incomplete])
        self.assertIsNone(summary["input_tokens"])
        self.assertIsNone(summary["accounted_tokens_per_strict_success"])
        self.assertIsNone(summary["task_seconds_per_strict_success"])
        self.assertEqual(summary["errors"], 1)
        self.assertNotIn("cold", summary["by_residency"])

    def test_per_success_cost_includes_failed_tasks_and_all_counted_retries(self):
        def row(correct, seconds, tokens, retries):
            return dict(mode="direct", seconds=seconds, ttft_seconds=.1, correct=correct, error=None,
                        residency="warm", family="case", input_tokens=tokens, output_tokens=2,
                        calls=1, uncertain_calls=0, tool_calls=0, node_retries=retries, plan_fallbacks=0)
        measured = summarize([row(True, 2, 10, 0), row(False, 3, 14, 1)])
        self.assertEqual(measured["accounted_tokens_per_strict_success"], 28)
        self.assertEqual(measured["task_seconds_per_strict_success"], 5)
        self.assertEqual(measured["node_retries"], 1)
        self.assertEqual(measured["final_turn_modes"], {"direct": 2})

    def test_cold_model_requires_headroom_and_serious_thermal_blocks_warm(self):
        gpu = {"size": 4 * 1024 ** 3}
        with self.assertRaises(RuntimeError):
            host_gate(Hardware("test", "test", ram_available_mib=4096), gpu, False)
        host_gate(Hardware("test", "test", ram_available_mib=4096), gpu, True)
        with self.assertRaises(RuntimeError):
            host_gate(Hardware("test", "test", ram_available_mib=12000, thermal="serious"), gpu, True)


class TrialObservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_raw_confirms_model_and_counts_only_content_as_ttft(self):
        def handler(request):
            frames = [
                {"model": "test", "message": {"thinking": "some deliberation"}},
                {"model": "test", "message": {"content": "a"}},
                {"model": "test", "message": {}, "done": True, "done_reason": "stop",
                 "prompt_eval_count": 12, "eval_count": 2},
            ]
            return httpx.Response(200, text="\n".join(map(json.dumps, frames)))
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(handler)) as client:
            row = await direct_turn(client, "test", [{"role": "user", "content": "question"}])
            self.assertEqual((row["answer"], row["calls"], row["input_tokens"], row["output_tokens"]), ("a", 1, 12, 2))
            with self.assertRaises(ValueError):
                await direct_turn(client, "other", [])

    async def test_relay_uses_normal_submit_and_stream_without_polling_away_rate_limit(self):
        from datetime import datetime, timezone
        requests = []
        def handler(request):
            path = request.url.path
            requests.append(path.split("/")[-1])
            if path.endswith("/messages"):
                return httpx.Response(202, json={"id": "r", "status": "queued"})
            if path.endswith("/stream"):
                e = {"id": 1, "kind": "answer_delta", "detail": {"text": "a"},
                     "created_at": datetime.now(timezone.utc).isoformat()}
                return httpx.Response(200, text="data: " + json.dumps(e) + "\n\n")
            return httpx.Response(200, json={"status": "completed", "result": {"answer": "a"},
                                             "usage": {"calls": 0}, "plan": {"mode": "direct"}})
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(handler)) as client:
            row = await relay_turn(client, "c", "question")
        self.assertEqual(requests, ["messages", "stream", "r"])
        self.assertEqual((row["answer"], row["ttft_source"], row["calls"]), ("a", "relay_answer_delta", 0))

    async def test_a_required_review_is_cancelled_and_recorded_as_a_failed_task(self):
        requests = []
        def handler(request):
            endpoint = request.url.path.split("/")[-1]
            requests.append(endpoint)
            if endpoint == "events":
                return httpx.Response(200, json=[])
            if endpoint == "stream":
                self.fail("A pending operator approval cannot make progress on its own")
            job = {"id": "r", "status": "cancelled" if endpoint == "cancel" else "running",
                   "plan": {"approval": {"status": "pending"}}, "usage": {"calls": 1}}
            return httpx.Response(200, json=job)
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(handler)) as api:
            row = await relay_turn(api, "c", "question")
        self.assertEqual(row["error"], "approval_required")
        self.assertEqual(row["calls"], 1)
        self.assertIsNone(row["ttft"])
        self.assertEqual(requests, ["messages", "r", "cancel", "events"])

    async def test_alias_advertised_as_local_in_tags_is_denied_before_inference(self):
        urls = []
        def handler(request):
            urls.append(request.url.path)
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "local-label", "digest": "123"}]})
            return httpx.Response(200, json={"remote_model": "hosted", "capabilities": ["completion"]})
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(handler)) as client:
            with self.assertRaises(ValueError):
                await inventory(client, "local-label")
        self.assertEqual(urls, ["/api/tags", "/api/show"])

    async def test_remote_and_missing_models_rejected_even_if_listed_as_resident(self):
        def handler(request):
            return httpx.Response(200, json={"models": [{"name": "x", "remote_host": "cloud", "digest": "123"}]})
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(handler)) as client:
            for name in ("x", "missing"):
                with self.assertRaises(ValueError):
                    await inventory(client, name)

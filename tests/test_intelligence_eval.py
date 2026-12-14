import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from scripts.intelligence_eval import CASES, aggregate, cohort_paths, load_cases, main, run_arm, score, summarize
from scripts.intelligence_trial import direct_turn, host_gate, inventory, prepare_inputs, relay_turn
from scripts.intelligence_latency import seeded_transport
from models.hardware import Hardware


class IntelligenceEvaluationTests(unittest.TestCase):
    def test_invalid_grades_never_score_or_reserve_any_case_in_the_batch(self):
        from scripts import fresh_evaluation as fresh, measure_model_routing as routing

        valid = {"id": "first", "family": "text", "prompts": ["A synthetic request"], "strength": "medium",
                 "grade": {"exact": "value"}}
        invalid = (
            ("v", {"one_of": "violet"}), ("v", {"one_of": []}), ("v", {"one_of": ["v", " "]}),
            ("v", {"one_of": ["v", True]}), ("", {"exact": ""}), (" ", {"exact": "  "}),
            ("1", {"exact": 1}), ("1", {"number": True}), ("0", {"number": False}),
            ("0", {"number": "1/0"}), ("1", {"number": "NaN"}), ("2", {"number": []}),
            ("7 = 0", {"calculation": {"expression": "(7)", "value": "7"}}),
            ("7", {"calculation": {"expression": "(", "value": 7}}),
            ("7", {"calculation": {"expression": "", "value": 7}}),
            ("7", {"calculation": {"value": 7}}),
            ("1", {"calculation": {"expression": "one", "value": True}}),
            ("yes", {"exact": "yes", "one_of": ["yes"]}), ("yes", {"unknown": "yes"}),
        )
        with (TemporaryDirectory() as directory, patch.object(fresh, "reserve_diagnostics") as reserve,
              patch("scripts.intelligence_eval.subprocess.run") as dispatch):
            path = Path(directory) / "cases.json"
            for answer, grade in invalid:
                with self.subTest(grade=grade):
                    rows = [valid, dict(valid, id="second", grade=grade)]
                    path.write_text(json.dumps(rows))
                    self.assertFalse(score(answer, grade))
                    with self.assertRaisesRegex(ValueError, "grade"):
                        load_cases(path)
                    with self.assertRaisesRegex(ValueError, "grade"):
                        list(run_arm(directory, "relay", "test:5b", rows, revision="1"*40,
                                     plan_sha256="2"*64, config={}))
                    with self.assertRaisesRegex(ValueError, "grade"):
                        routing.compare(Path(directory), None, rows, "auto")
            reserve.assert_not_called()
            dispatch.assert_not_called()

    def test_duplicate_keys_and_nonfinite_numbers_stop_both_commands_before_dispatch(self):
        from scripts import measure_model_routing as routing

        with (TemporaryDirectory() as directory, patch("scripts.intelligence_eval.run_arm") as run,
              patch.object(routing, "compare") as compare):
            path = Path(directory) / "private.json"
            output = path.with_name("unused.json")
            for part in ('"grade":{"exact":"x","exact":"y"}', '"grade":{"json":{"x":1,"x":2}}',
                         '"grade":{"number":1},"grade":{"number":2}', '"grade":{"number":NaN}',
                         '"grade":{"number":Infinity}', '"grade":{"json":[-Infinity]}', '"grade":{"number":1e9999}',
                         '"grade":{"number":1e-9999}', '"grade":{"number":1.400000000000000000001}'):
                path.write_text('[{"id":"a","family":"b","prompts":["private-canary"],"strength":"medium",'
                                + part + '}]')
                for entry, argv in ((main, ["--holdout", str(path), "--output", str(output)]),
                                    (routing.main, ["--fresh-plan", str(path)])):
                    with (self.subTest(fragment=part, entry=entry), patch.object(sys, "argv", ["tool", *argv]),
                          redirect_stderr(StringIO()) as error, self.assertRaises(SystemExit) as exc):
                        entry()
                    self.assertEqual(exc.exception.code, 2)
                    self.assertIn("Invalid evaluation JSON", error.getvalue())
                    self.assertNotIn("private-canary", error.getvalue())
            run.assert_not_called()
            compare.assert_not_called()
            self.assertFalse(output.exists())

    def test_decimal_and_fraction_grades_preserve_typed_equivalence(self):
        self.assertTrue(score("1.4", {"number": 1.4}))
        self.assertTrue(score("7/5", {"number": 1.4}))
        self.assertTrue(score("7 ÷ 5 = 1.4", {"calculation": {"expression": r"7\s*(?:÷|/)\s*5", "value": 1.4}}))
        self.assertTrue(score("VIOLET", {"one_of": ["violet", "purple"]}))
        self.assertTrue(score("0", {"number": 0}))
        self.assertFalse(score("1.40001", {"number": 1.4}))
        self.assertFalse(score("", {"one_of": ["violet"]}))
        self.assertFalse(score(None, {"exact": "violet"}))
        self.assertFalse(score("NaN", {"json": float("nan")}))
        self.assertFalse(score('{"count":1e999}', {"json": {"count": float("inf")}}))
        self.assertFalse(score('{"count":1e-999}', {"json": {"count": 0.0}}))
        self.assertFalse(score('{"count":1.000000000000000001}', {"json": {"count": 1.0}}))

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

    def test_note_fixture_can_never_silently_omit_eligibility_or_coerce_text_to_true(self):
        with TemporaryDirectory() as td:
            path = Path(td) / "fixture.json"
            case = {"id": "one", "family": "note", "prompts": ["find it"], "grade": {"exact": "it"}}
            for row in ({"title": "a", "content": "b"}, {"title": "a", "content": "b", "eligible":"false"}):
                path.write_text(json.dumps([{**case, "notes": [row]}]))
                with self.assertRaisesRegex(ValueError, "note"):
                    load_cases(path)

    def test_evaluator_only_transcript_is_private_and_absent_from_shared_receipt(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            fixture, private, report = (folder / n for n in ("fixture.json", "evaluator.jsonl", "summary.json"))
            fixture.write_text(json.dumps([{"id": "one", "family": "sample", "prompts": ["question"], "grade": {"exact": "ok"}}]))
            row = {
                "id": "one", "family": "sample", "correct": False, "mode": "direct", "residency": "warm",
                "seconds": .4, "ttft_seconds": .2, "error": None, "input_tokens": 2, "output_tokens": 3,
                "calls": 1, "uncertain_calls": 0, "tool_calls": 0, "node_retries": 0, "plan_fallbacks": 0,
                "model_digest": "x", "observed_answer": "private-canary",
            }
            cli = ["eval", "--arms", "before", "--cohorts", "private", "--holdout", str(fixture),
                   "--evaluator-answers", str(private), "--output", str(report)]
            with patch.object(sys, "argv", cli), patch("scripts.intelligence_eval.git", return_value="test"), \
                 patch("scripts.intelligence_eval.snapshot"), patch("scripts.intelligence_eval.run_arm", return_value=[row]), \
                 redirect_stdout(StringIO()):
                main()
            self.assertNotIn("private-canary", report.read_text())
            self.assertEqual(json.loads(private.read_text())["answer"], "private-canary")
            self.assertEqual(private.stat().st_mode & 0o777, 0o600)

    def test_private_transcript_cannot_alias_a_receipt_or_its_checkpoint(self):
        with TemporaryDirectory() as directory:
            receipt = Path(directory) / "summary.json"
            for path in (receipt, receipt.with_suffix(".partial")):
                cli = ["eval", "--evaluator-answers", str(path), "--output", str(receipt)]
                with patch.object(sys, "argv", cli), patch("scripts.intelligence_eval.git", return_value="test"), \
                     redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                    main()
                self.assertFalse(path.exists())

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
    async def test_unaccounted_auto_rejection_is_unknown_even_after_a_valid_post(self):
        from scripts import fresh_evaluation as fresh, measure_model_routing as routing
        from scripts.relay_next_rounds import initialize_ledger

        for status, count in ((422, None), (503, None), (503, 0)):
            def handle(request):
                if request.url.path.endswith("/conversations"):
                    return httpx.Response(201, json={"id": "c"})
                self.assertEqual(request.method, "POST")
                self.assertTrue(request.url.path.endswith("/messages"))
                return httpx.Response(status, json={} if count is None else {"usage": {"calls": count}})

            with self.subTest(status=status, count=count), TemporaryDirectory() as directory:
                async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(handle)) as client:
                    row = await routing.measure(client, "A synthetic request", "medium", "auto", {})
                self.assertEqual(row["usage"]["calls"], count)
                path = Path(directory) / "registry"
                initialize_ledger(path)
                cases = [{"id": "first", "family": "text", "prompts": ["A synthetic request"], "strength": "medium",
                          "grade": {"exact": "answer"}}]
                with (patch.object(fresh, "DEFAULT_LEDGER", path), redirect_stdout(StringIO()) as output,
                      patch.object(routing.subprocess, "check_output", return_value="a"*40),
                      patch("scripts.accept_research_questions.runtime_digest", return_value="b"*64),
                      patch.object(routing.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(row)))):
                    routing.compare(path.parent, None, cases, "auto")
                audit = fresh.record(path, fresh.commitment(cases)[:16] + ".first")
                self.assertEqual(audit["attempts"], count)
                self.assertEqual(audit["status"], "unverified" if count is None else "failed")
                self.assertEqual(json.loads(output.getvalue())["evaluation_status"], audit["status"])

    async def test_missing_usage_stays_unknown_through_multiturn_summary(self):
        from scripts import fresh_evaluation as fresh

        def handle(request):
            return httpx.Response(202, json={"id": "r", "status": "completed", "result": {"answer": "ok"}})

        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(handle)) as client:
            turn = await relay_turn(client, "c", "question")
        case = {"id": "one", "family": "text", "prompts": ["first", "second"], "grade": {"exact": "ok"}}
        measured = dict(turn, calls=2, input_tokens=30, output_tokens=15)
        trial = {"turns": [measured, turn], "residency": "warm", "digest": "a"*64}
        summary = summarize([aggregate(case, trial)])
        for field in ("input_tokens", "output_tokens", "calls", "accounted_tokens_per_strict_success"):
            self.assertIsNone(summary[field])
        with (patch.object(fresh, "reserve_diagnostics") as reserve,
              patch("scripts.intelligence_eval.subprocess.run", return_value=SimpleNamespace(stdout=json.dumps(trial)))):
            ticket = reserve.return_value
            reserve.return_value = (ticket,)
            row, = run_arm(Path.cwd(), "relay", "test:5b", [case], revision="1"*40, plan_sha256="2"*64, config={})
        self.assertFalse(row["correct"])
        self.assertEqual(row["error"], "missing_accounting")
        self.assertEqual(ticket.finish.call_args.kwargs["status"], "unverified")
        self.assertIsNone(ticket.finish.call_args.kwargs["attempts"])

    async def test_note_evidence_is_project_scoped_and_raw_context_excludes_private_rows(self):
        task = {"prompts": ["return code"], "notes": [
            {"title": "public", "content": "eligible", "eligible": True},
            {"title": "hidden", "content": "guarded datum", "eligible": False},
        ]}
        calls = []
        def handler(request):
            calls.append((request.url.path, json.loads(request.content)))
            return httpx.Response(201, json={"id": "conversation"})
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(handler)) as client:
            project, _, history = await prepare_inputs(client, "relay", task, 7)
            self.assertEqual(project, "evaluation-7")
            self.assertEqual(history, [])
            self.assertEqual([r["model_context"] for u,r in calls if u.endswith("/memory")], [True,False])
            self.assertEqual([u for u,_ in calls], ["/api/projects", "/api/projects/evaluation-7/memory",
                             "/api/projects/evaluation-7/memory", "/api/projects/evaluation-7/conversations"])
            _, _, history = await prepare_inputs(client, "raw", task, 7)
            self.assertIn("eligible", history[0]["content"])
            self.assertNotIn("guarded datum", history[0]["content"])
            self.assertEqual(len(calls), 4)

    async def test_seeded_diagnostic_only_instruments_loopback_native_inference(self):
        requests, samples = [], []
        def handler(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={"done": True, "eval_duration": 9000, "eval_count": 4})
        with patch.object(httpx.AsyncClient, "send", seeded_transport(samples)):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as api:
                for endpoint in ("http://127.0.0.1:11434/api/chat", "http://test/api/chat"):
                    await api.post(endpoint, json={"options": {"num_predict": 32}})
        self.assertEqual(requests[0]["options"], {"num_predict": 32, "temperature": 0, "seed": 7319})
        self.assertEqual(requests[1]["options"], {"num_predict": 32})
        self.assertEqual(len(samples), 1)
        self.assertEqual(samples[0]["eval_duration"], 9000)
        self.assertEqual(samples[0]["eval_count"], 4)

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

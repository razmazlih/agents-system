"""No inference. Exercise evaluator-only commitments including cross-process races."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from scripts import fresh_evaluation as fresh
from scripts.fixtures.relay_next import CASES
from scripts.relay_next_rounds import RoundError, initialize_ledger


def digest(text):
    return sha256(text.encode()).hexdigest()


def task(name="d1", prompt="Copy the Bronze marker to the ledger after 4 checks."):
    return fresh.FreshTask(name, "editing", (prompt,), "adaptive", digest("config"), digest("scenario"))


def reserve(path, *tasks, kind="diagnostic", plan="plan", exposed=True):
    return fresh.reserve_batch(path, tasks, revision="1" * 40, kind=kind,
                               plan_sha256=digest(plan), developer_exposed=exposed)


class FreshEvaluationTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name).resolve() / "series.db"
        initialize_ledger(self.path)

    def test_public_and_imported_history_rejected_at_any_turn(self):
        browser = json.loads((fresh._ROOT / "scripts/fixtures/browser-local-chat.json").read_bytes())
        self.assertEqual(browser["evidence_class"], "public_regression")
        self.assertTrue(all(fresh.published((text,)) for text in browser["prompts"].values()))
        old = CASES[3].prompts[-1]
        with self.assertRaises(RoundError):
            reserve(self.path, replace(task(), prompts=("New short starter.", old)))
        marker = "PrivateMarker77"
        fresh.register_history(self.path, [f"Take {marker} to an empty screen."])
        with self.assertRaises(RoundError) as raised:
            reserve(self.path, task(prompt=f"TAKE {marker} TO AN EMPTY SCREEN!!!"))
        self.assertNotIn(marker, str(raised.exception))
        self.assertNotIn(marker.encode(), self.path.read_bytes())

    def test_whole_batch_atomic_and_each_turn_single_use_after_crash(self):
        original = task()
        second = replace(task("d2"), prompts=("Different beginning here.", original.prompts[0]))
        with self.assertRaises(RoundError):
            reserve(self.path, original, second)
        reservation, = reserve(self.path, original)
        self.assertIsNone(fresh.record(self.path, "d2"))
        with self.assertRaises(RoundError):
            reserve(self.path, replace(original, task_id="d3"), plan="different", kind="equivalence")
        reservation.expose()
        with self.assertRaises(RoundError):
            reservation.expose()
        with self.assertRaises(RoundError):
            reserve(self.path, task("d4", "Different wording, same plan commitment."))

    def test_parallel_processes_cannot_both_reserve(self):
        code = """
import sys
from tests.test_fresh_evaluation import task, reserve, RoundError
try:
    reserve(sys.argv[1], task(sys.argv[2]), plan=sys.argv[2])
except RoundError as error:
    if 'prompt' in str(error):
        sys.exit(2)
    raise
"""
        def run(name):
            return subprocess.run([sys.executable, "-c", code, str(self.path), name], capture_output=True,
                                  text=True, timeout=30)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, ("first", "second")))
        self.assertEqual(sorted(r.returncode for r in results), [0, 2], [r.stderr for r in results])

    def test_cosmetic_changes_do_not_create_fresh_tasks(self):
        reserve(self.path, task(), task("he", "חשב כמה כיסאות הביא דוד למחסן ביום 22"))
        for text in ("Copy the Brass marker to the ledger after 800 checks!",
                     "COPY THE BRONZE MARKER TO THE LEDGER AFTER 4 CHECKS",
                     "Copy  the  blue  marker to the ledger after 4 checks.",
                     "חַשב כמה כיסאות הביא יעקב למחסן ביום 46?",
                     "חשב כמה כיסאות הביא דו\u200fד למחסן ביום 22."):
            with self.subTest(text=text), self.assertRaisesRegex(RoundError, "prompt"):
                reserve(self.path, task("next", text), plan="another")

    def test_behavior_reuse_requires_equivalence_not_a_generalization_claim(self):
        reserve(self.path, task(), exposed=False)
        alternative = task("d2", "Only once four validations are complete, file the metallic label.")
        with self.assertRaisesRegex(RoundError, "scenario"):
            reserve(self.path, alternative, plan="held", kind="generalization")
        with self.assertRaisesRegex(RoundError, "scenario"):
            reserve(self.path, replace(alternative, scenario_sha256=None), plan="held", kind="generalization")
        reserve(self.path, alternative, plan="other", kind="equivalence")
        new = replace(task("d3", "צור דף חדש לקליטת דגימות ובדוק טווחים."), scenario_sha256=digest("new"))
        reserve(self.path, new, plan="held", kind="generalization", exposed=False)

    def test_receipts_immutable_development_taint_monotonic_and_private(self):
        canary = "private-token-canary"
        original = task(prompt="Compile the report excluding " + canary)
        ticket, = reserve(self.path, original, kind="generalization", exposed=False)
        self.assertNotIn(canary, repr(original))
        self.assertNotIn(canary, repr(ticket))
        with self.assertRaises(RoundError):
            ticket.finish(status="verified", attempts=1)
        with self.assertRaises(RoundError):
            ticket.expose(prompts=("Substituted task.",))
        ticket.expose(prompts=original.prompts)
        with self.assertRaises(RoundError):
            ticket.finish(status="failed", attempts=1, failure="Unsafe detail including the task")
        ticket.finish(status="failed", attempts=3, models=("test:2b", "test:4b"),
                      failure="checks_failed", receipt_sha256=digest("row"))
        with self.assertRaises(RoundError):
            ticket.finish(status="verified", attempts=1)
        before = fresh.record(self.path, "d1")
        self.assertEqual((before["attempts"], before["status"], before["failure"]), (3, "failed", "checks_failed"))
        self.assertEqual(before["models"], ["test:2b", "test:4b"])
        self.assertEqual(before["config_sha256"], original.config_sha256)
        self.assertTrue(before["exposed_at"] and before["finished_at"])
        self.assertFalse(before["developer_exposed"] or before["used_for_change"])
        fresh.mark_development(self.path, "d1", used_for_change=True)
        fresh.mark_development(self.path, "d1", used_for_change=False)
        after = fresh.record(self.path, "d1")
        self.assertTrue(after["used_for_change"] and after["developer_exposed"])
        self.assertEqual(after["status"], "failed")
        self.assertNotIn(canary, json.dumps(after))
        self.assertNotIn(canary.encode(), self.path.read_bytes())

    def test_preflight_block_not_a_dispatch_and_still_reserved(self):
        ticket, = reserve(self.path, task())
        ticket.finish(status="blocked", attempts=0, failure="model_unavailable")
        self.assertIsNone(fresh.record(self.path, "d1")["exposed_at"])
        with self.assertRaises(RoundError):
            ticket.expose()
        with self.assertRaises(RoundError):
            reserve(self.path, task("renamed"), plan="again")

    def test_no_silent_reinitialization_or_untrusted_ledger(self):
        other = self.path.with_name("missing")
        with self.assertRaises(RoundError):
            reserve(other, task())
        self.assertFalse(other.exists())
        other.symlink_to(self.path)
        with self.assertRaises(RoundError):
            reserve(other, task())
        self.path.chmod(0o644)
        with self.assertRaises(RoundError):
            reserve(self.path, task())
        self.path.chmod(0o600)
        reserve(self.path, task())
        with sqlite3.connect(self.path) as ledger:
            ledger.execute("DROP TABLE fresh_signatures")
        with self.assertRaises(RoundError):
            reserve(self.path, task("next"), plan="another")

    def test_invalid_metadata_cannot_silently_downgrade_a_verdict(self):
        for candidate in (replace(task(), prompts=()), replace(task(), prompts=(" ",)),
                          replace(task(), model="secret text is not a model name"),
                          replace(task(), config_sha256="missing"), replace(task(), task_id="too many words")):
            with self.subTest(candidate=candidate), self.assertRaises(RoundError):
                reserve(self.path, candidate)
        for kind in ("replay", "paired", "unknown"):
            with self.assertRaises(RoundError):
                reserve(self.path, task(), kind=kind)

    def test_actual_post_is_bound_to_order_and_does_not_replay_turns(self):
        prompts = (task().prompts[0], "Where is the current balance recorded?")
        ticket, = reserve(self.path, replace(task(), prompts=prompts))
        hook = fresh.SubmissionGuard(ticket, prompts, setup=("7 + 13",))

        def send(prompt):
            request = httpx.Request("POST", "http://test/conversations/one/messages", json={"prompt": prompt})
            asyncio.run(hook(request))

        with self.assertRaisesRegex(RoundError, "fixture"):
            send(prompts[0])
        send("7 + 13")
        self.assertIsNone(fresh.record(self.path, ticket.task_id)["exposed_at"])
        with self.assertRaisesRegex(RoundError, "Unregistered"):
            send(prompts[1])
        send(prompts[0])
        self.assertEqual(fresh.record(self.path, ticket.task_id)["status"], "exposed")
        with self.assertRaises(RoundError):
            send(prompts[0])
        send(prompts[1])
        with self.assertRaises(RoundError):
            send(prompts[1])
        self.assertEqual(hook.sent, 2)

    def test_cancelled_archive_exposure_is_bound_to_original_run(self):
        ticket, = reserve(self.path, task())
        hook = fresh.SubmissionGuard(ticket, task().prompts, resume_run_id="original")
        with self.assertRaises(RoundError):
            asyncio.run(hook(httpx.Request("POST", "http://test/runs/different/resume")))
        self.assertIsNone(fresh.record(self.path, ticket.task_id)["exposed_at"])
        for _ in range(2):  # existing recovery protocol checks a 409 on duplicate resume
            asyncio.run(hook(httpx.Request("POST", "http://test/runs/original/resume")))
        self.assertEqual(hook.sent, 1)
        self.assertEqual(fresh.record(self.path, ticket.task_id)["status"], "exposed")

    def test_protected_round_rolls_back_if_one_follow_up_was_used(self):
        from scripts.relay_next_package import load_package
        from scripts.relay_next_rounds import claim_round
        from tests.test_relay_next_acceptance import _dummy_package

        data = _dummy_package(1)
        target = self.path.with_name("round.json")
        params = dict(mode="new", arm="candidate", revision="1"*40, evaluator_digest=digest("evaluator"),
                      settings_digest=digest("settings"), dispatch_model="test:1b")

        def claim(data):
            payload = json.dumps(data)
            target.write_text(payload)
            return claim_round(self.path, load_package(target, digest(payload)), **params)

        old = data["cases"][-1]["prompts"][-1]
        data["cases"][-1]["prompts"][-1] = CASES[0].prompts[0]
        with self.assertRaisesRegex(RoundError, "public"):
            claim(data)
        data["cases"][-1]["prompts"][-1] = old
        tickets = claim(data)
        self.assertEqual(len(tickets), 20)
        self.assertFalse(fresh.record(self.path, tickets[-1].task_id)["developer_exposed"])
        with self.assertRaisesRegex(RoundError, "protected"):
            reserve(self.path, task())
        for mode in ("replay", "paired"):
            params["mode"] = mode
            with self.assertRaisesRegex(RoundError, "distinct prompts"):
                claim(data)

    def test_protected_upgrade_requires_original_archive_and_rejects_one_reused_turn(self):
        from scripts.relay_next_package import load_package
        from scripts.relay_next_rounds import check_history, claim_round
        from tests.test_relay_next_acceptance import _dummy_package

        def save(data):
            path = self.path.with_name(data["round_id"] + ".json")
            payload = json.dumps(data)
            path.write_text(payload)
            path.chmod(0o600)
            return path, load_package(path, digest(payload))

        archive, original = save(_dummy_package(1))
        settings = dict(arm="candidate", evaluator_digest=digest("evaluator"), settings_digest=digest("settings"))
        # The legacy ledger retained only round and whole-conversation commitments.
        claim_round(self.path, original, mode="new", revision="1"*40, **settings)
        history = check_history(self.path)
        prior = dict(round_id=original.round_id, history_sha256=history)
        live = dict(mode="new", revision="2"*40, history=history, dispatch_model="test:1b", **settings)
        _, clean = save(_dummy_package(2))
        mixed = _dummy_package(2)
        old_turn = original.cases[-1].prompts[-1]
        mixed["cases"][-1]["prompts"][-1] = old_turn
        _, reused = save(mixed)
        self.assertTrue(set(original.fingerprints).isdisjoint(reused.fingerprints))
        with self.assertRaisesRegex(RoundError, "per-turn"):
            claim_round(self.path, clean, **live)
        claim_round(self.path, original, mode="replay", revision="1"*40, **settings)
        with self.assertRaisesRegex(RoundError, "history"):
            fresh.backfill_protected_round(self.path, archive, **{**prior, "history_sha256": "0"*64})
        altered = archive.with_name("modified.json")
        altered.write_bytes(archive.read_bytes() + b"\n")
        altered.chmod(0o600)
        with self.assertRaisesRegex(RoundError, "original protected package"):
            fresh.backfill_protected_round(self.path, altered, **prior)
        with self.assertRaisesRegex(RoundError, "per-turn"):
            claim_round(self.path, reused, **live)
        for _ in range(2):
            fresh.backfill_protected_round(self.path, archive, **prior)
        self.assertEqual(check_history(self.path), history)
        self.assertNotIn(old_turn.encode(), self.path.read_bytes())
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM fresh_tasks").fetchone()[0], 0)
            db.execute("DELETE FROM fresh_archive_keys WHERE rowid=(SELECT MIN(rowid) FROM fresh_archive_keys)")
        with self.assertRaisesRegex(RoundError, "per-turn"):
            claim_round(self.path, clean, **live)
        fresh.backfill_protected_round(self.path, archive, **prior)
        with self.assertRaisesRegex(RoundError, "already reserved"):
            claim_round(self.path, reused, **live)
        self.assertEqual(check_history(self.path), history)
        self.assertEqual(len(claim_round(self.path, clean, **live)), 20)
        self.assertEqual(check_history(self.path, clean.round_id), history)

    def test_historical_conflicts_stop_real_dispatch_before_first_call(self):
        from scripts import accept_local_execution, accept_managed_crm, benchmark, validation_evidence

        gateway = SimpleNamespace(settings=SimpleNamespace(provider="local"), uses_injected_transport=False)
        with patch.object(benchmark, "workload") as run:
            blocked = asyncio.run(benchmark.benchmark(gateway, "tasks", [1], 1, 5))
            self.assertEqual(blocked, {"status": "BLOCKED", "reason": fresh.HISTORICAL_BLOCKER})
            run.assert_not_awaited()
        with self.assertRaisesRegex(accept_managed_crm.Blocked, fresh.HISTORICAL_BLOCKER):
            asyncio.run(accept_managed_crm.attempt(None, None, None, None, None, None))
        for lane in accept_local_execution.CAPS:
            with self.subTest(lane=lane), self.assertRaisesRegex(accept_local_execution.Blocked, fresh.HISTORICAL_BLOCKER):
                asyncio.run(accept_local_execution.run_lane(None, lane, None, None, None, {}))
        for data, expected in [(json.dumps(blocked, indent=2).encode(), "BLOCKED"),
                               (b'corrupt "fresh_prompt_required"', "FAILED")]:
            with (patch.object(validation_evidence, "installed_model_digest", return_value="sha256:" + "b"*64),
                  patch.object(validation_evidence, "run_gate", return_value=(2, data))):
                report = validation_evidence.measure("real-model", run_local_model=True)
                self.assertEqual(report["status"], expected)

    def test_intelligence_worker_receives_only_one_case_and_all_attempts_are_sealed(self):
        from scripts import intelligence_eval

        cases = [{"id": "first", "family": "one", "prompts": list(task().prompts), "grade": {"exact": "key-one"}},
                 {"id": "second", "family": "two", "prompts": ["Locate a depot in the western zone."],
                  "grade": {"exact": "key-two"}}]
        plan = fresh.commitment(cases)
        settings = dict(revision="2"*40, plan_sha256=plan, config={"slice": "a"})
        answers = iter(("key-one", "wrong"))

        def result(*args, **options):
            turn = dict(answer=next(answers), seconds=0.3, ttft=None, ttft_source=None, calls=3, error=None,
                        observed_models=["test:2b"] * 3, input_tokens=301, output_tokens=70, mode="direct",
                        estimated=False, tool_calls=0)
            return SimpleNamespace(stdout=json.dumps(dict(turns=[turn], digest=digest("test:2b"), residency="warm")))

        with (patch.object(fresh, "DEFAULT_LEDGER", self.path),
              patch.object(intelligence_eval.subprocess, "run", side_effect=result) as worker):
            rows = list(intelligence_eval.run_arm(self.path.parent, "relay", "test:2b", cases, **settings))
            with self.assertRaises(RoundError):
                list(intelligence_eval.run_arm(self.path.parent, "raw", "other", cases, **settings))
        self.assertEqual([r["correct"] for r in rows], [True, False])
        self.assertEqual(worker.call_count, 2)
        for call, case, status in zip(worker.call_args_list, cases, ("verified", "failed"), strict=True):
            self.assertEqual(json.loads(call.kwargs["input"]), [{"prompts": case["prompts"]}])
            row = fresh.record(self.path, plan[:16] + "." + case["id"])
            self.assertEqual((row["attempts"], row["models"], row["status"]), (3, ["test:2b"] * 3, status))
        self.assertNotIn(b"key-one", self.path.read_bytes())
        self.assertNotIn("key-two", json.dumps(rows))

    def test_routing_grade_and_other_tasks_stay_outside_runner(self):
        from scripts import measure_model_routing as routing

        cases = [{"id": "trial", "family": "one", "prompts": list(task().prompts), "strength": "medium",
                  "grade": {"exact": "upper"}}]
        result = {"status": "completed", "answer": "UPPER", "usage": {"calls": 1},
                  "calls": [{"model": "test:1b", "simulated": False}]}
        output = StringIO()
        with (patch.object(fresh, "DEFAULT_LEDGER", self.path), redirect_stdout(output),
              patch.object(routing.subprocess, "check_output", return_value="2"*40),
              patch("scripts.accept_research_questions.runtime_digest", return_value=digest("candidate")),
              patch.object(routing.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(result))) as run):
            routing.compare(self.path.parent, None, cases, "auto")
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), {
            "prompt": task().prompts[0], "strength": "medium", "mode": "auto", "memory": None,
        })
        row = json.loads(output.getvalue())
        self.assertTrue(row["incorrect_completion"])
        self.assertNotIn("UPPER", output.getvalue())
        self.assertEqual(fresh.record(self.path, row["plan_sha256"][:16] + ".trial")["status"], "failed")

    def test_correct_text_without_local_call_provenance_cannot_be_verified(self):
        from scripts import measure_model_routing as routing

        cases = [{"id": "missing", "family": "names", "prompts": list(task().prompts), "strength": "medium",
                  "grade": {"exact": "accepted"}}]
        row = {"status": "completed", "answer": "accepted", "usage": {"calls": 1}, "simulated": True}
        with (patch.object(fresh, "DEFAULT_LEDGER", self.path), redirect_stdout(StringIO()),
              patch.object(routing.subprocess, "check_output", return_value="2"*40),
              patch("scripts.accept_research_questions.runtime_digest", return_value=digest("candidate")),
              patch.object(routing.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(row)))):
            routing.compare(self.path.parent, None, cases, "auto")
        receipt = fresh.record(self.path, fresh.commitment(cases)[:16] + ".missing")
        self.assertEqual((receipt["status"], receipt["failure"]), ("unverified", "missing_provenance"))

    def test_historical_cli_stops_without_running_the_worker(self):
        from scripts import accept_automations, accept_engineering, accept_local_page, accept_memory, accept_research
        from scripts import evaluate, execution_pilot, intelligence_eval, intelligence_latency, measure_model_routing

        output = str(self.path.with_name("absent.json"))
        for script, options in (
            (accept_automations, ["--model-url", "http://127.0.0.1:1/v1", "--output", output]),
            (accept_engineering, ["--image", "test"]), (accept_local_page, ["--case", "import"]),
            (accept_memory, ["--image", "test", "--output", output]),
            (accept_research, ["--model", "test:3b", "--output", output]),
            (evaluate, ["--provider", "local"]),
            (execution_pilot, ["--case", execution_pilot.CASES[0].id, "--model", "test:3b", "--expected-digest",
                               "sha256:" + "1"*64, "--image", "test", "--operator-state", output, "--output", output]),
            (intelligence_eval, ["--output", output]),
            (intelligence_latency, ["--baseline-ref", "test", "--output", output]), (measure_model_routing, []),
        ):
            error = StringIO()
            with (self.subTest(script=script.__name__), patch.object(sys, "argv", [script.__name__, *options]),
                  redirect_stderr(error)):
                with self.assertRaises(SystemExit):
                    script.main()
                self.assertIn(fresh.HISTORICAL_CONFLICT, error.getvalue())
                self.assertFalse(Path(output).exists())

    def test_retired_public_fixture_remains_known_after_restart(self):
        reserve(self.path, task())
        with patch.object(fresh, "_public_signatures", return_value=frozenset()):
            with self.assertRaisesRegex(RoundError, "prompt"):
                reserve(self.path, task("next", CASES[0].prompts[0]), plan="later")

    def test_private_accounting_never_turns_missing_usage_into_zero_or_a_partial_sum(self):
        from scripts import accept_relay_next as gate

        measured = {"http_status": 202, "accounting": {"calls": 2}, "models": {"test:1b": 2}}
        cases = (
            (0, [], "BLOCKED", 0),
            (1, [], "FAILED", None),
            (1, [{"http_status": 202}], "FAILED", None),
            (1, [{"http_status": 503}], "VERIFIED", None),
            (1, [{"accounting": {"calls": 0}}], "VERIFIED", 0),
            (2, [measured, {"http_status": 202}], "FAILED", None),
            (2, [measured, {"accounting": {"calls": 1}}], "VERIFIED", 3),
        )
        for index, (submitted, turns, grade, attempts) in enumerate(cases):
            with self.subTest(submitted=submitted, turns=turns):
                path = self.path.with_name(f"synthetic-{index}.db")
                initialize_ledger(path)
                prompts = (task().prompts[0], "Which journal contains the resulting entry?")[:max(submitted, 1)]
                ticket, = reserve(path, replace(task(), prompts=prompts), exposed=False)
                if submitted:
                    ticket.expose(prompts=prompts)
                row = {"turns": turns, "status": grade}
                original = gate.receipt_sha256(row)
                gate.finish_exposure(ticket, row, submitted=submitted)
                saved = fresh.record(path, ticket.task_id)
                self.assertEqual(saved["attempts"], attempts)
                self.assertEqual(saved["status"], "unverified" if attempts is None else grade.lower())
                self.assertEqual(saved["receipt_sha256"], original)
                self.assertEqual(gate.receipt_sha256(row), original)
                if attempts is None:
                    self.assertEqual(saved["failure"], "missing_accounting")
                if measured in turns:
                    self.assertEqual(saved["models"], ["test:1b"])

    def test_private_interrupt_distinguishes_exposed_and_unreached_tasks(self):
        from scripts import accept_relay_next as gate
        from tests.test_relay_next_acceptance import _dummy_package

        package = self.path.with_name("synthetic.json")
        output = self.path.with_name("receipt.json")
        raw = json.dumps(_dummy_package(1))
        package.write_text(raw)
        arm = SimpleNamespace(history=None, revision="b"*40)
        tickets = []

        def interrupt(args, cases, *other):
            tickets.extend(args.fresh_tickets.values())
            tickets[0].expose(prompts=cases[0].prompts)
            tickets[0].finish(status="failed", attempts=1, failure="grade_failed")
            tickets[1].expose(prompts=cases[1].prompts)
            raise KeyboardInterrupt()

        argv = ["accept_relay_next", "--package", str(package), "--package-sha256", digest(raw),
                "--ledger", str(self.path), "--run-local-model", "--output", str(output),
                "--image", "sha256:" + "b"*64, "--expected-digest", "sha256:" + "c"*64,
                "--custody", str(self.path.with_name("operator.json")), "--custody-sha256", "f"*64]
        with (patch.object(sys, "argv", argv), patch.object(gate, "revision", return_value=("a"*40, False)),
              patch.object(gate.custody, "approved_arm", return_value=arm), patch.object(gate.custody, "preflight"),
              patch.object(gate, "measure", new=interrupt), redirect_stdout(StringIO())):
            self.assertEqual(gate.main(), 2)
        rows = [fresh.record(self.path, ticket.task_id) for ticket in tickets]
        self.assertEqual(len(rows), 20)
        self.assertEqual(rows[0]["status"], "failed")
        self.assertTrue(all(row["status"] == "interrupted" for row in rows[1:]))
        self.assertIsNone(rows[1]["attempts"])
        self.assertIsNotNone(rows[1]["exposed_at"])
        self.assertTrue(all(row["attempts"] == 0 and row["exposed_at"] is None for row in rows[2:]))

    def test_research_http_mock_mode_still_registers_live_inference(self):
        from scripts import accept_research_questions as research

        source = self.path.with_name("tasks.json")
        source.write_text(json.dumps({"cases": [{"id": "trial", "question": task().prompts[0]}]}))
        argv = ["research", "--mode", "MOCK", "--cases", str(source), "--output"]
        response = SimpleNamespace(returncode=0, stdout="not a report")
        with (patch.object(fresh, "DEFAULT_LEDGER", self.path), patch.object(research.os, "umask"),
              patch.object(research, "model_config", return_value={"MODEL_PROVIDER": "local"}),
              patch.object(research, "runtime_digest", return_value=digest("runtime")),
              patch.object(research.subprocess, "check_output", return_value="1"*40),
              patch.object(research.subprocess, "run", return_value=response) as send, redirect_stdout(StringIO())):
            output = self.path.with_name("evidence")
            with patch.object(sys, "argv", [*argv, str(output)]):
                research.main()
            with patch.object(sys, "argv", [*argv, str(self.path.with_name("again"))]), self.assertRaises(RoundError):
                research.main()
            send.assert_called_once()
        manifest = json.loads((output / "manifest.json").read_bytes())
        row = fresh.record(self.path, manifest["plan_sha256"][:16] + ".trial")
        self.assertEqual((row["status"], row["attempts"], row["failure"]), ("unverified", None, "worker_incomplete"))
        self.assertNotIn(task().prompts[0], (output / "trial.json").read_text())

    def test_server_readiness_does_not_submit_or_require_evaluation_assets(self):
        from scripts import check_server

        requests = []

        def handle(request):
            requests.append((request.method, request.url.path))
            return httpx.Response(200, json={"ready": True})

        with (httpx.Client(base_url="http://test", transport=httpx.MockTransport(handle)) as client,
              patch.object(fresh, "_public_signatures", side_effect=AssertionError("evaluation checkout required"))):
            self.assertEqual(check_server.check(client), {"ready": True})
            with self.assertRaisesRegex(ValueError, "RELAY_VERIFY_PLAN"):
                check_server.check(client, inference=True)
            self.assertEqual(requests, [("GET", "/api/readiness")] * 2)
        with (patch.object(sys, "argv", ["check_server", "--inference"]), redirect_stderr(StringIO()) as error,
              patch.object(check_server, "load_env") as credentials, self.assertRaises(SystemExit) as blocked):
            check_server.main()
        credentials.assert_not_called()
        self.assertEqual(blocked.exception.code, 2)
        self.assertIn(fresh.HISTORICAL_BLOCKER, error.getvalue())

    def test_historical_readiness_prompts_cannot_enter_a_new_plan(self):
        from scripts import check_server, verify_local

        initial, follow_up = verify_local.HISTORICAL_PROMPTS
        for prompt in (check_server.HISTORICAL_PROMPT, follow_up, initial.replace("000000", "AA5B1C"),
                       initial.replace("000000", "FFFAAA")):
            with self.subTest(prompt=prompt), self.assertRaisesRegex(RoundError, "public"):
                reserve(self.path, task("other", prompt))

    def test_verify_plan_is_private_cannot_give_away_the_reference_or_run_dirty(self):
        from scripts import verify_local

        path = self.path.with_name("recall.json")
        task = {"id": "one", "family": "memory", "prompts": ["A synthetic topic called MERCURY.", "Name that topic."],
                "grade": {"exact": "MERCURY"}}
        env = {"RELAY_VERIFY_PLAN": str(path), "MODEL_LOCAL_ENGINE": "ollama"}
        path.write_text(json.dumps([task]))
        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            verify_local._plan(env)
        path.chmod(0o600)
        for bad in ([], [task, task], [dict(task, grade={"exact": "other"})],
                    [dict(task, prompts=[task["prompts"][0], "Is that mercury?"])]):
            path.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                verify_local._plan(env)
        path.write_text(json.dumps([task]))
        with (patch.object(verify_local, "revision", return_value=("a"*40, True)),
              patch.object(verify_local, "model_preflight") as inventory, patch.object(verify_local, "create_app") as app):
            with self.assertRaisesRegex(ValueError, "clean, committed"):
                asyncio.run(verify_local.verify(env))
            inventory.assert_not_awaited()
            app.assert_not_called()

    def test_failed_recall_keeps_the_call_count_and_cannot_be_resubmitted(self):
        from scripts import verify_local

        path = self.path.with_name("recall.json")
        task = {"id": "one", "family": "memory", "prompts": ["Record a special label ORCHID.", "What was its name?"],
                "grade": {"exact": "ORCHID"}}
        path.write_text(json.dumps([task]))
        path.chmod(0o600)
        env = {"RELAY_VERIFY_PLAN": str(path), "MODEL_LOCAL_ENGINE": "ollama"}
        model = {"model_state": "installed", "model": "test:5b"}

        async def fail(settings, model, ticket, prompts, expected, turns):
            ticket.expose(prompts=prompts)
            turns.extend({"calls": 1, "models": [model], "passed": passed} for passed in (True, False))
            raise RuntimeError("incorrect recall")

        with (patch.object(verify_local, "revision", return_value=("a"*40, False)),
              patch.object(verify_local, "model_preflight", return_value=model),
              patch.object(fresh, "DEFAULT_LEDGER", self.path), patch.object(verify_local, "_exercise", side_effect=fail) as run):
            with self.assertRaisesRegex(RuntimeError, "incorrect recall"):
                asyncio.run(verify_local.verify(env))
            with self.assertRaisesRegex(RoundError, "already reserved"):
                asyncio.run(verify_local.verify(env))
            run.assert_awaited_once()
        receipt = fresh.record(self.path, digest(path.read_text())[:16] + ".one")
        self.assertEqual((receipt["status"], receipt["failure"], receipt["attempts"]), ("failed", "reference_mismatch", 2))

    def test_server_historical_grade_runs_only_on_mock_transport(self):
        from scripts import check_server

        with self.assertRaisesRegex(ValueError, "mock transport"):
            check_server.replay_inference(object())

        def handle(request):
            if request.method == "POST":
                self.assertEqual(json.loads(request.content)["prompt"], check_server.HISTORICAL_PROMPT)
            data = {"/api/readiness": {"ready": True}, "/api/session": {"models": {"provider": "local"}},
                    "/api/tasks": {"id": "example"},
                    "/api/tasks/example": {"status": "completed", "result": "fixture", "usage": {"calls": 1}},
                    "/api/tasks/example/events": [{"kind": "model.call", "detail": {
                        "provider": "local", "simulated": False, "model": "fixture:5b"}}]}
            return httpx.Response(200, json=data[request.url.path])

        receipt = check_server.replay_inference(httpx.MockTransport(handle))
        self.assertEqual((receipt["task"], receipt["calls"], receipt["summary"]), ("example", 1, "fixture"))

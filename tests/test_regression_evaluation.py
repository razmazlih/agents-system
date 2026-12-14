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
from scripts.regression.evaluation import evaluation_plan, verified_diagnostic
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
        reservation.expose(prompts=original.prompts)
        with self.assertRaises(RoundError):
            reservation.expose(prompts=original.prompts)
        with self.assertRaises(RoundError):
            reserve(self.path, task("d4", "Different wording, same plan commitment."))

    def test_parallel_processes_cannot_both_reserve(self):
        code = """
import sys
from tests.test_regression_evaluation import task, reserve, RoundError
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
            ticket.expose(prompts=task().prompts)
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
        # Explicit historical comparison preserves the first exposure, and
        # cannot create another fresh task or substitute a different revision.
        prior = fresh.record(self.path, tickets[-1].task_id)
        params.update(dispatch_model=None, mode="paired", arm="baseline", revision="2"*40)
        self.assertIsNone(claim(data))
        self.assertEqual(fresh.record(self.path, tickets[-1].task_id), prior)
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM fresh_archive_keys WHERE rowid=(SELECT MIN(rowid) FROM fresh_archive_keys)")
        params.update(dispatch_model="test:1b", mode="new", arm="candidate")
        with self.assertRaisesRegex(RoundError, "per-turn"):
            claim(_dummy_package(2))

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

    def test_intelligence_worker_receives_only_one_case_and_all_attempts_are_sealed(self):
        from scripts import intelligence_eval

        cases = [{"id": "first", "family": "one", "prompts": list(task().prompts), "grade": {"exact": "key-one"}},
                 {"id": "second", "family": "two", "prompts": ["Locate a depot in the western zone."],
                  "grade": {"exact": "key-two"}}]
        plan = fresh.commitment(cases)
        runtime = digest("runtime")
        settings = dict(revision="2"*40, plan_sha256=plan,
                        config=intelligence_eval.trial_settings("test:2b", "after", runtime))
        answers = iter(("key-one", "wrong"))

        def result(*args, **options):
            turn = dict(answer=next(answers), seconds=0.3, ttft=None, ttft_source=None, calls=3, error=None,
                        observed_models=["test:2b"] * 3, input_tokens=301, output_tokens=70, mode="direct",
                        estimated=False, tool_calls=0, uncertain_calls=0)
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

        # Even a perfect-looking saved aggregate cannot discard the failed case.
        report = {"candidate_head": "2"*40, "candidate_tracked_dirty": False,
                  "plan_sha256": plan, "candidate_runtime_sha256": runtime,
                  "model": "test:2b", "model_digest": digest("test:2b"),
                  "evaluation_kind": "diagnostic", "developer_exposed": True,
                  "arms": {"after": {"private": {"rows": rows, "summary": {"correct": 2},
                                                  "complete": True, "planned": 2}}}}
        pins = dict(revision="2"*40, runtime=runtime, plan=plan, model="test:2b", weights=digest("test:2b"))
        with patch.object(fresh, "DEFAULT_LEDGER", self.path):
            proof = verified_diagnostic(report, **pins)
            self.assertEqual((proof["correct"], proof["total"], proof["calls"]), (1, 2, 6))
            self.assertEqual(proof["accounted_tokens_per_strict_success"], 742)
            self.assertFalse(proof["quality_qualified"])
            for key, different in (("revision", "1"*40), ("plan", digest("altered")),
                                   ("runtime", digest("altered")), ("weights", digest("altered"))):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    verified_diagnostic(report, **{**pins, key: different})
            with patch.dict(rows[1], correct=True), self.assertRaises(ValueError):
                verified_diagnostic(report, **pins)
            fresh.mark_development(self.path, plan[:16] + ".first", used_for_change=True)
            with self.assertRaises(ValueError):
                verified_diagnostic(report, **pins)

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


    def test_invalid_or_replaced_oracles_never_reserve_or_dispatch(self):
        from scripts import intelligence_eval as evaluator

        case = {"id": "one", "family": "math", "prompts": list(task().prompts), "grade": {"exact": "ok"}}
        path = self.path.with_name("plan.json")
        with patch.object(fresh, "DEFAULT_LEDGER", self.path), patch.object(evaluator.subprocess, "run") as worker:
            for oracle in ('{"exact":"ok","exact":"wrong"}', '{"number":true}', '{"one_of":"ok"}',
                           '{"number":1e-9999}', '{"json":{"key":NaN}}', '{"exact":" "}'):
                with self.subTest(oracle=oracle), self.assertRaises(ValueError):
                    path.write_text(json.dumps([case]).replace('{"exact": "ok"}', oracle))
                    evaluator.load_cases(path)
            for args in (["--holdout", str(path), "--arms", "before", "after"], []):
                with (patch.object(sys, "argv", ["eval", *args]), redirect_stderr(StringIO()),
                      self.assertRaises(SystemExit)):
                    evaluator.main()
            with self.assertRaisesRegex(RoundError, "plan changed"):
                list(evaluator.run_arm(self.path.parent, "relay", "test:2b", [case], revision="1"*40,
                                       plan_sha256=digest("different"), config={}))
            worker.assert_not_called()

    def test_injected_transport_and_unaccounted_calls_cannot_earn_model_credit(self):
        from scripts import intelligence_eval as evaluator
        from scripts.intelligence_trial import relay_turn

        for transport, calls in (("injected", 1), ("local", None), ("local", 1)):
            with self.subTest(transport=transport, calls=calls), TemporaryDirectory() as folder:
                def response(request):
                    if request.url.path.endswith("/messages"):
                        return httpx.Response(202, json={"id": "run", "status": "running"})
                    if request.url.path.endswith("/stream"):
                        event = {"id": 1, "kind": "model.call", "detail": {
                            "model": "mock:1b", "response_model": "mock:1b", "transport": transport,
                            "provider": "local", "simulated": False, "estimated": False,
                        }}
                        return httpx.Response(200, text="data: " + json.dumps(event) + "\n\n")
                    return httpx.Response(200, json={"status": "completed", "result": {"answer": "ok", "simulated": False},
                                                     "usage": {"calls": calls, "uncertain_calls": 0}})

                async def observe():
                    async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(response)) as api:
                        return await relay_turn(api, "chat", task().prompts[0])

                path = Path(folder) / "ledger"
                initialize_ledger(path)
                plan = [{"id": "one", "family": "chat", "prompts": list(task().prompts), "grade": {"exact": "ok"}}]
                trial = dict(turns=[asyncio.run(observe())], digest=digest("fixture"), residency="warm")
                with (patch.object(fresh, "DEFAULT_LEDGER", path),
                      patch.object(evaluator.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(trial)))):
                    row, = evaluator.run_arm(folder, "relay", "mock:1b", plan, revision="1"*40,
                                             plan_sha256=fresh.commitment(plan), config={})
                saved = fresh.record(path, fresh.commitment(plan)[:16] + ".one")
                self.assertEqual(saved["attempts"], calls)
                self.assertEqual(row["correct"], transport == "local" and calls == 1)
                self.assertEqual(saved["status"], "verified" if row["correct"] else "unverified")

    def test_evaluation_scope_has_no_authority_to_spend_or_grant_acceptance(self):
        for changed, impacted, expected in (
            (["TESTING.md"], [], "software"),
            (["scripts/test_offline.py", "scripts/fresh_evaluation.py"],
             ["execution/checkout_check_driver.py", "scripts/local_runtime.py", "orchestration/engine.py"], "software"),
            (["models/providers.py"], ["models/gateway.py", "orchestration/engine.py"], "smoke"),
            (["models/routing.py"], ["orchestration/engine.py"], "integration"),
            (["shared/adapter.py"], ["models/gateway.py"], "integration"),
            (["models/new_provider.py"], [], "review"),
            (["orchestration/engine.py", "README.md"], [], "capability"),
        ):
            with self.subTest(expected=expected):
                result = evaluation_plan(changed, impacted=impacted)
                self.assertEqual(result["level"], expected)
                self.assertFalse(result["quality_qualified"] or result["allow_live_dispatch"])
                self.assertEqual(result["fresh_tasks"], expected in {"integration", "capability"})
        self.assertTrue(evaluation_plan(["scripts/fresh_evaluation.py"])["independent_review"])

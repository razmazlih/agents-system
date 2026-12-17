import copy
import json
import unittest
from unittest.mock import AsyncMock

from execution.protocol import ExecutionError, digest
from orchestration.candidate_loop import CandidateRecoveryExhausted, candidate_digest, verify_candidates


def candidate(content):
    return [{"path": "index.html", "content": content}]


def failed(passing):
    return {"ok": False, "browser": {"viewports": [{"checks": [
        *[{"passed": True} for _ in range(passing)], {"passed": False},
    ]}]}}


def compile_errors(text, *, task="build", code=2, stderr=""):
    from execution.broker import Broker
    from execution.sandbox import SandboxResult
    receipt = Broker._command_receipt(("dev-react-vite", task), SandboxResult(code, text, stderr, {}, 12))
    return {"ok": False, "commands": [receipt], "browser": None}


def failed_browser(index, reason, *, widths=(390, 1280), text="private DOM"):
    actions = ["fill", "click_expect_change", "click", "fill", "click", "expect_text_exact"]
    views = []
    for width in widths:
        checks = [{"type": "http_status", "passed": True}]
        for i, action in enumerate(actions):
            row = {"type": action, "passed": i < index}
            if i == index:
                row["failure_reason"] = reason
                if reason in {"text_mismatch", "text_unchanged"}:
                    row["observed_text"] = text
            elif i > index:
                row["skipped"] = True
            checks.append(row)
        checks.append({"type": "responsive", "passed": True})
        views.append({"width": width, "document_width": width, "checks": checks})
    return {"ok": False, "browser": {"viewports": views}}


class CandidateLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_recheck_consumes_one_existing_check_even_after_resume(self):
        from orchestration.candidate_loop import MAX_CHECKS

        verify = AsyncMock(side_effect=[failed(i) for i in range(MAX_CHECKS)])
        recheck = AsyncMock(return_value=failed(0))
        repair = AsyncMock(side_effect=[RuntimeError("interrupt")] + [candidate(str(i)) for i in range(MAX_CHECKS)])
        saved = []

        async def run():
            return await verify_candidates(
                candidate("original"), base="base", verify=verify, recheck=recheck, repair=repair, recover=AsyncMock(),
                blocker=lambda _: None, failure_text=json.dumps, emit=lambda *_: None, node_id="verification",
                state=saved[-1] if saved else None, persist=lambda cursor: saved.append(copy.deepcopy(cursor)))

        with self.assertRaisesRegex(RuntimeError, "interrupt"):
            await run()
        with self.assertRaises(CandidateRecoveryExhausted) as stopped:
            await run()
        self.assertEqual(stopped.exception.reason, "check_limit")
        self.assertEqual(recheck.await_count, 1)
        self.assertEqual(verify.await_count + recheck.await_count, MAX_CHECKS)

    async def test_rolled_back_alternative_reaches_next_worker_without_changing_the_best_source(self):
        from orchestration.engineering import _describe_setback
        repair = AsyncMock(side_effect=[candidate("regression" * 500), candidate("fixed")])
        saved = []
        result = await verify_candidates(
            candidate("original"), base="base", verify=AsyncMock(side_effect=[failed(3), failed(1), {"ok": True}]),
            repair=repair, recover=AsyncMock(), blocker=lambda _: None, emit=lambda *_: None, node_id="verification",
            failure_text=lambda result: json.dumps({"failed_actions": [
                {"action_number": len(result["browser"]["viewports"][0]["checks"])}]}),
            describe_setback=_describe_setback, persist=lambda state: saved.append(copy.deepcopy(state)))
        self.assertEqual(result["edits"], candidate("fixed"))
        source, evidence, attempt = repair.await_args_list[1].args
        self.assertEqual((source, attempt), (candidate("original"), 1))
        self.assertEqual(saved[-2]["failure"], evidence)
        detail = json.loads(evidence)
        self.assertEqual(detail["failed_actions"], [{"action_number": 4}])
        self.assertEqual(detail["rolled_back"]["failed_steps"], [2])
        self.assertLessEqual(len(detail["rolled_back"]["changes"][0]["rejected_excerpt"]), 128)

    async def run_loop(self, verify, repair, checkpoints, state=None, *, recover=None, blocker=lambda _: None):
        return await verify_candidates(
            candidate("original"), base="base", verify=verify, repair=repair, recover=recover or AsyncMock(), blocker=blocker,
            failure_text=lambda result: str(result["browser"]), emit=lambda *_: None,
            node_id="verification", state=state, persist=lambda saved: checkpoints.append(copy.deepcopy(saved)),
        )

    async def observed_loop(self, results, repair, recover, *, state=None, blocker=lambda _: None):
        self.events, self.saved = [], []
        self.verify = AsyncMock(side_effect=results)
        return await verify_candidates(
            candidate("original"), base="base", verify=self.verify, repair=repair, recover=recover,
            blocker=blocker, failure_text=json.dumps, state=state,
            emit=lambda kind, detail: self.events.append((kind, detail)), node_id="verification",
            persist=lambda cursor: self.saved.append(copy.deepcopy(cursor)),
        )

    async def test_resolving_compiler_errors_preserves_partial_repairs_across_resume(self):
        left = "src/Main.tsx(1,8): error TS2307: Cannot find module './Panel'.\n"
        right = "src/Main.tsx(2,8): error TS2307: Cannot find module './Badge'.\n"
        prop = "src/ui/Panel.tsx(4,18): error TS2322: Type 'private' is not assignable.\n  Unknown property.\n"
        for task in ("build", "typecheck"):
            with self.subTest(task=task):
                start, partial, last = [compile_errors(text, task=task)
                                        for text in (left + right + prop, prop + left, prop)]
                repair = AsyncMock(side_effect=[candidate("badge"), TimeoutError])
                recover = AsyncMock()
                with self.assertRaises(TimeoutError):
                    await self.observed_loop([start, partial], repair, recover)
                state = json.loads(json.dumps(self.saved[-1]))
                self.assertEqual(repair.await_args.args, (candidate("badge"), json.dumps(partial), 1))
                self.assertNotIn("private", json.dumps([state["best_marker"], state["observations"], self.events]))
                resumed = AsyncMock(side_effect=[candidate("both"), candidate("working")])
                result = await self.observed_loop([last, {"ok": True}], resumed, recover, state=state)
                self.assertEqual(resumed.await_args_list[0], repair.await_args)
                self.assertEqual(resumed.await_args.args, (candidate("both"), json.dumps(last), 2))
                self.assertEqual(result["edits"], candidate("working"))
                self.assertEqual(self.verify.await_count, 2)
                recover.assert_not_awaited()

    async def test_ambiguous_compiler_progress_rolls_back_to_the_original_candidate(self):
        first = "src/cache.ts(4,2): error TS2304: Cannot find name 'pending'.\n"
        second = "src/routes.ts(17,5): error TS2345: Missing argument.\n  Required by function.\n"
        original = compile_errors(first + second)
        # Even a syntactically complete tail at the broker's capture limit could have lost lines.
        tail = "src/large.ts(1,1): error TS2304: ".ljust(3999 - len(first), "x") + "\n" + first
        truncated = compile_errors("ignored\n" + tail)
        self.assertEqual(len(truncated["commands"][0]["stdout"]), 4000)
        marked = compile_errors(first)
        marked["commands"][0]["truncated"] = True
        for index, (prior, trial) in enumerate((
            (original, compile_errors(second.replace("Required", "Requested"))),
            (original, compile_errors(second.replace("17,5", "17,6"))),
            (original, compile_errors(first + first)),
            (original, compile_errors(first + "warning\n")),
            (original, compile_errors(first.rstrip())),
            (original, compile_errors(first, task="typecheck")),
            (original, compile_errors(first, code=1)),
            (original, compile_errors(first, stderr="untrusted")),
            (original, marked),
            (original, dict(compile_errors(first), error="dependency_install_failed")),
            (compile_errors(first + first + second), compile_errors(first)),
            (compile_errors(first + second, task="custom"), compile_errors(first, task="custom")),
            (truncated, compile_errors(first)),
        )):
            with self.subTest(case=index):
                repair = AsyncMock(side_effect=[candidate("trial"), candidate("fixed")])
                await self.observed_loop([prior, trial, {"ok": True}], repair, AsyncMock())
                self.assertEqual(repair.await_args.args, (candidate("original"), json.dumps(prior), 1))

    async def test_even_strictly_decreasing_compiler_errors_never_pass_or_buy_more_checks(self):
        errors = [f"src/Metric.ts({line},1): error TS2304: Cannot find name 'metric'.\n" for line in range(1, 6)]
        results = [compile_errors("".join(errors[start:])) for start in range(5)]
        repair = AsyncMock(side_effect=[candidate(str(i)) for i in range(4)])
        with self.assertRaises(CandidateRecoveryExhausted) as stopped:
            await self.observed_loop(results, repair, AsyncMock())
        self.assertEqual(stopped.exception.reason, "check_limit")
        self.assertEqual((self.verify.await_count, repair.await_count), (5, 4))

    async def test_losing_a_control_switches_before_the_final_check_from_the_best_source(self):
        first = failed_browser(0, "selector_missing")
        reached = failed_browser(1, "text_mismatch")
        best = failed_browser(5, "text_mismatch")
        lost = failed_browser(1, "selector_missing")
        repair = AsyncMock(side_effect=[candidate("fields"), candidate("working"), candidate("regressed")])
        recover = AsyncMock(return_value=candidate("fixed"))
        result = await self.observed_loop([first, reached, best, lost, {"ok": True}], repair, recover)
        self.assertEqual(result["edits"], candidate("fixed"))
        self.assertEqual(self.verify.await_count, 5)
        self.assertEqual(recover.await_args.args[:3], (candidate("working"), json.dumps(best), 3))
        evidence = recover.await_args.args[-1]
        self.assertEqual(evidence["reason"], "verification_regression")
        self.assertEqual(evidence["repeated"], [])
        self.assertEqual([row["progress"] for row in evidence["checked"]],
                         [[2, 4, 0], [2, 6, 4], [2, 14, 2], [2, 6, 0]])
        self.assertEqual([(detail["reason"], detail["attempt"]) for kind, detail in self.events
                          if kind == "run.stage" and "strategy" in detail], [("verification_regression", 4)])
        self.assertNotIn("private", json.dumps([evidence, self.events]))

    async def test_distinct_source_same_failure_resumes_one_recovery_after_serialization(self):
        first = failed_browser(1, "text_mismatch", text="private wrong a")
        second = failed_browser(1, "text_mismatch", text="private wrong b")
        repair, interrupted = AsyncMock(return_value=candidate("different")), AsyncMock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            await self.observed_loop([first, second], repair, interrupted)
        args = interrupted.await_args.args
        self.assertEqual(args[:3], (candidate("original"), json.dumps(first), 1))
        self.assertEqual(args[-1]["reason"], "repeated_failure")
        self.assertEqual(args[-1]["strategy"], "inspect_and_repair")
        cursor = json.loads(json.dumps(self.saved[-1]))
        fixed = candidate("verified")
        resumed = AsyncMock(return_value=fixed)
        await self.observed_loop([{"ok": True}], repair, resumed, state=cursor)
        resumed.assert_awaited_once_with(*args)
        self.verify.assert_awaited_once_with(fixed)
        self.assertEqual(repair.await_count, 1)
        self.assertEqual(self.events[-1][1]["strategy_switches"], 1)
        with self.assertRaises(ExecutionError) as blocked:
            await self.observed_loop([], repair, resumed, state=dict(cursor, switch_reason="private text"))
        self.assertEqual(blocked.exception.code, "conflict")
        self.assertEqual(self.events, [])

    async def test_repeated_checks_consume_the_original_stall_budget_without_leaking_outputs(self):
        retained = failed_browser(0, "selector_missing")["browser"]
        command = {"argv": ["node", "--check", "private.js"], "exit_code": 1, "stderr": "private failure"}
        for result in (
            {"ok": False, "error": "retained_browser_replay_failed", "browser_replays": [retained]},
            {"ok": False, "browser": {"api_results": [{"passed": False, "status": 404}]}},
            {"ok": False, "commands": [command]},
            {"ok": False, "cli": {"files": {"private.txt": False}, "stdout": True}},
            {"ok": False, "cli": {"stdout": False},
             "commands": [{"exit_code": 0, "stdout": "private result"}]},
        ):
            with self.subTest(outcome=list(result)):
                repair, recover = AsyncMock(return_value=candidate("new")), AsyncMock(return_value=candidate("third"))
                with self.assertRaises(CandidateRecoveryExhausted) as stopped:
                    await self.observed_loop([result] * 3, repair, recover)
                self.assertEqual(stopped.exception.reason, "no_progress")
                self.assertEqual(stopped.exception.strategy_switches, 1)
                self.assertEqual((self.verify.await_count, repair.await_count, recover.await_count), (3, 1, 1))
                info = recover.await_args.args[-1]
                self.assertEqual(info["reason"], "repeated_failure")
                self.assertNotIn("private", json.dumps([info, self.events]))

    async def test_different_failure_locations_and_symptoms_do_not_count_as_a_repeated_failure(self):
        def replay(index):
            return {"ok": False, "error": "retained_browser_replay_failed",
                    "browser_replays": [{"passed": True}] * index + [failed_browser(1, "selector_missing")["browser"]]}

        def command(message):
            return {"ok": False, "commands": [{"argv": ["npm", "run", "build"], "exit_code": 1, "stderr": message}]}

        def http(status):
            return {"ok": False, "browser": {"viewports": [{"width": 390, "status": status,
                     "checks": [{"type": "http_status", "passed": False}]}]}}

        def output(content):
            return {"ok": False, "cli": {"files": {"x": False}},
                    "commands": [{"exit_code": 0, "outputs": {"x": digest(content)}}]}

        value = failed_browser(1, "text_mismatch")
        value["browser"]["viewports"][0]["checks"][2]["expected_in_control_value"] = True
        for first, other in (
            (failed_browser(1, "selector_missing"), failed_browser(1, "control_disabled")),
            (failed_browser(1, "selector_missing", widths=[390]), failed_browser(1, "selector_missing", widths=[1280])),
            (failed_browser(1, "text_mismatch"), value),
            (replay(0), replay(1)),
            (command("Output path does not exist"), command("SyntaxError: Unexpected end of input")),
            (http(404), http(503)),
            (output(b"A"), output(b"B")),
            ({"ok": False, "cli": {"files": {"a": False}}}, {"ok": False, "cli": {"files": {"b": False}}}),
            ({"ok": False, "cli": {"stdout": False}, "commands": [{"exit_code": 0, "stdout": "12"}]},
             {"ok": False, "cli": {"stdout": False}, "commands": [{"exit_code": 0, "stdout": "13"}]}),
        ):
            with self.subTest(first=first, other=other):
                repair = AsyncMock(side_effect=[candidate("other"), candidate("fixed")])
                recover = AsyncMock()
                await self.observed_loop([first, other, {"ok": True}], repair, recover)
                recover.assert_not_awaited()

    async def test_closing_the_layout_gap_is_real_progress_with_the_same_number_of_passes(self):
        def overflow(width):
            return {"ok": False, "browser": {"viewports": [
                {"width": 390, "document_width": width, "checks": [
                    {"type": "http_status", "passed": True}, {"type": "responsive", "passed": False}]}
            ]}}

        repair = AsyncMock(side_effect=[candidate("closer"), candidate("near"), candidate("fixed")])
        recover = AsyncMock()
        await self.observed_loop([overflow(425), overflow(405), overflow(401), {"ok": True}], repair, recover)
        self.assertEqual(repair.await_args_list[2].args[:2], (candidate("near"), json.dumps(overflow(401))))
        recover.assert_not_awaited()

    async def test_equal_pass_counts_do_not_trade_a_working_control_for_a_layout_pass(self):
        missing = failed_browser(0, "selector_missing", widths=[390])
        usable = failed_browser(1, "selector_missing", widths=[390])
        view = usable["browser"]["viewports"][0]
        view["checks"][-1]["passed"] = False
        view["document_width"] = 410
        recover = AsyncMock(return_value=candidate("fixed"))
        await self.observed_loop([usable, missing, {"ok": True}], AsyncMock(return_value=candidate("narrow")), recover)
        self.assertEqual(recover.await_args.args[:2], (candidate("original"), json.dumps(usable)))
        self.assertEqual(recover.await_args.args[-1]["reason"], "verification_regression")

        repair = AsyncMock(side_effect=[candidate("usable"), candidate("fixed")])
        await self.observed_loop([missing, usable, {"ok": True}], repair, recover)
        self.assertEqual(repair.await_args_list[1].args[:2], (candidate("usable"), json.dumps(usable)))
        self.assertEqual(recover.await_count, 1)

    async def test_legacy_pending_strategy_keeps_the_bound_action_payload_after_resume(self):
        repair = AsyncMock(return_value=candidate("original"))
        interrupted = AsyncMock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            await self.observed_loop([failed(2)], repair, interrupted)
        previous = json.loads(json.dumps(self.saved[-1]))
        previous.pop("switch_reason", None)
        previous.pop("best_marker", None)
        resumed = AsyncMock(return_value=candidate("fixed"))
        await self.observed_loop([{"ok": True}], repair, resumed, state=previous)
        original_args = interrupted.await_args.args
        legacy_payload = {key: item for key, item in original_args[-1].items() if key != "reason"}
        resumed.assert_awaited_once_with(*original_args[:3], legacy_payload)
        self.assertEqual(self.events[0][1]["reason"], "repeated_candidate")

    async def test_blocker_wins_over_a_repeated_failure(self):
        blocked = ExecutionError("broker_unavailable", "stop")
        outcomes = iter([None, blocked])
        repair, recover = AsyncMock(return_value=candidate("next")), AsyncMock()
        with self.assertRaises(ExecutionError) as stopped:
            await self.observed_loop([failed_browser(1, "selector_missing")] * 2, repair, recover,
                                     blocker=lambda _: next(outcomes))
        self.assertIs(stopped.exception, blocked)
        recover.assert_not_awaited()
        self.assertEqual(self.saved[-1]["strategy_switches"], 0)

    async def test_improving_candidates_get_another_check(self):
        passed = {"ok": True, "source_sha256": "a" * 64}
        verify = AsyncMock(side_effect=[failed(0), failed(1), failed(2), passed])
        repair = AsyncMock(side_effect=[candidate("one"), candidate("two"), candidate("three")])
        result = await self.run_loop(verify, repair, [])
        self.assertEqual(result, {"evidence": passed, "edits": candidate("three")})
        self.assertEqual(verify.await_count, 4)

    async def test_distinct_non_improving_candidates_are_bounded(self):
        verify = AsyncMock(return_value=failed(1))
        repair = AsyncMock(side_effect=[candidate("one"), candidate("two")])
        with self.assertRaisesRegex(ExecutionError, "sufficient progress"):
            await self.run_loop(verify, repair, [])
        self.assertEqual(verify.await_count, 3)
        self.assertEqual(repair.await_count, 2)

    async def test_initial_pass_calls_only_the_verifier(self):
        verify, repair, recover = AsyncMock(return_value={"ok": True}), AsyncMock(), AsyncMock()
        self.assertEqual((await self.run_loop(verify, repair, [], recover=recover))["edits"], candidate("original"))
        verify.assert_awaited_once_with(candidate("original"))
        repair.assert_not_awaited()
        recover.assert_not_awaited()

    async def test_redundant_base_edit_does_not_trigger_another_verification(self):
        repeated = [*candidate("original"), {"path": "unchanged.css", "content": "base",
                                              "expected_sha256": digest(b"base")}]
        fixed = candidate("fixed")
        verify = AsyncMock(side_effect=[failed(1), {"ok": True}])
        recover = AsyncMock(return_value=fixed)
        await self.run_loop(verify, AsyncMock(return_value=repeated), [], recover=recover)
        self.assertEqual([call.args[0] for call in verify.await_args_list], [candidate("original"), fixed])
        recover.assert_awaited_once()

    async def test_repeat_switches_strategy_and_resumes_with_best_evidence_and_same_attempt(self):
        best = failed(3)
        original, rejected, fixed = map(candidate, ("original", "rejected", "fixed"))
        verify = AsyncMock(side_effect=[best, failed(1)])
        repair = AsyncMock(side_effect=[rejected, rejected])
        recover = AsyncMock(side_effect=TimeoutError)
        checkpoints = []
        with self.assertRaises(TimeoutError):
            await self.run_loop(verify, repair, checkpoints, recover=recover)
        self.assertEqual([call.args[0] for call in verify.await_args_list], [original, rejected])
        self.assertEqual(checkpoints[-1]["edits"], original)
        self.assertEqual(checkpoints[-1]["failure"], str(best["browser"]))
        self.assertEqual(checkpoints[-1]["repair_attempts"], 3)
        source, evidence, round_index, attempt = recover.await_args.args
        self.assertEqual((source, evidence, round_index), (original, str(best["browser"]), 2))
        self.assertEqual(attempt["strategy"], "inspect_and_repair")
        self.assertEqual(attempt["reason"], "repeated_candidate")
        self.assertEqual(attempt["repeated"], [{"id": candidate_digest(rejected)[:12], "repair_attempt": 2}])
        self.assertEqual(len(attempt["checked"]), 2)

        before = copy.deepcopy(checkpoints[-1])
        resumed_repair, resumed_recover = AsyncMock(), AsyncMock(return_value=fixed)
        resumed_verify = AsyncMock(return_value={"ok": True})
        result = await self.run_loop(resumed_verify, resumed_repair, [], checkpoints[-1], recover=resumed_recover)
        resumed_verify.assert_awaited_once_with(fixed)
        resumed_repair.assert_not_awaited()
        resumed_recover.assert_awaited_once_with(source, evidence, round_index, attempt)
        self.assertEqual(result["edits"], fixed)
        self.assertEqual(checkpoints[-1], before)

    async def test_repeated_candidates_exhaust_two_alternatives_without_rechecking(self):
        verify = AsyncMock(return_value=failed(1))
        repair = AsyncMock(return_value=candidate("original"))
        recover = AsyncMock(return_value=candidate("original"))
        checkpoints = []
        with self.assertRaises(CandidateRecoveryExhausted) as stopped:
            await self.run_loop(verify, repair, checkpoints, recover=recover)
        self.assertEqual(stopped.exception.reason, "repair_limit")
        self.assertEqual(stopped.exception.checked_candidates, 1)
        self.assertEqual(stopped.exception.repair_attempts, 3)
        self.assertEqual(stopped.exception.strategy_switches, 2)
        self.assertEqual([call.args[-1]["strategy"] for call in recover.await_args_list],
                         ["inspect_and_repair", "rework_behavior"])
        self.assertEqual(verify.await_count, 1)
        with self.assertRaises(CandidateRecoveryExhausted):
            await self.run_loop(verify, repair, [], checkpoints[-1], recover=recover)
        self.assertEqual((verify.await_count, repair.await_count, recover.await_count), (1, 1, 2))

    async def test_legacy_staged_duplicate_can_switch_without_rechecking(self):
        best, rejected = map(candidate, ("original", "rejected"))
        rejected.append({"path": "same.css", "content": "base", "expected_sha256": digest(b"base")})
        legacy = {"version": 1, "base": "base", "edits": rejected,
                  "checked": [candidate_digest(best), candidate_digest(rejected, include_base=True)], "best": [2, 2],
                  "non_improving": 1, "failure": None,
                  "repair_anchor": {"edits": best, "failure": "initial observed failure"}}
        fixed = candidate("fixed")
        verify, repair, recover = AsyncMock(return_value={"ok": True}), AsyncMock(), AsyncMock(return_value=fixed)
        await self.run_loop(verify, repair, [], legacy, recover=recover)
        self.assertEqual(recover.await_args.args[:3], (best, "initial observed failure", 2))
        verify.assert_awaited_once_with(fixed)
        repair.assert_not_awaited()

    async def test_infrastructure_and_authority_failures_escape_without_repair(self):
        for code in ("capability_denied", "dependency_approval_required", "broker_unavailable", "sandbox_unavailable",
                     "invalid_evidence"):
            with self.subTest(code=code):
                error = ExecutionError(code, "blocked")
                verify = (AsyncMock(return_value=failed(1)) if code == "sandbox_unavailable"
                          else AsyncMock(side_effect=error))
                repair, recover = AsyncMock(), AsyncMock()
                with self.assertRaises(ExecutionError) as blocked:
                    await self.run_loop(verify, repair, [], recover=recover, blocker=lambda _: error)
                self.assertIs(blocked.exception, error)
                repair.assert_not_awaited()
                recover.assert_not_awaited()

    async def test_observed_result_keeps_the_repair_when_pass_count_is_unchanged(self):
        missing = failed(2)
        missing["browser"]["viewports"][0]["checks"][-1]["failure_reason"] = "selector_missing"
        visible = failed(2)
        visible["browser"]["viewports"][0]["checks"][-1].update(
            failure_reason="text_unchanged", observed_text="",
        )
        verify = AsyncMock(side_effect=[missing, visible, {"ok": True}])
        repair = AsyncMock(side_effect=[candidate("restored output"), candidate("working output")])
        checkpoints = []
        result = await self.run_loop(verify, repair, checkpoints)
        self.assertEqual(result["edits"], candidate("working output"))
        self.assertEqual(repair.await_args_list[1].args,
                         (candidate("restored output"), str(visible["browser"]), 1))
        self.assertEqual(checkpoints[-2]["best"], [2, 2, 1])

    async def test_changed_result_retains_behavior_for_a_remaining_text_mismatch(self):
        unchanged = failed(2)
        changed = failed(2)
        unchanged["browser"]["viewports"][0]["checks"][-1].update(
            type="click_expect_change", failure_reason="text_unchanged", observed_text="",
        )
        changed["browser"]["viewports"][0]["checks"][-1].update(
            type="click_expect_change", failure_reason="text_mismatch", observed_text="Total items: 1",
        )
        verify = AsyncMock(side_effect=[unchanged, changed, {"ok": True}])
        repair = AsyncMock(side_effect=[candidate("working handler"), candidate("matching result")])
        await self.run_loop(verify, repair, [])
        self.assertEqual(repair.await_args_list[1].args,
                         (candidate("working handler"), str(changed["browser"]), 1))

    async def test_partial_progress_in_retained_browser_checks_keeps_the_improved_draft(self):
        def replay(passing):
            return {"ok": False, "error": "retained_browser_replay_failed", "browser": None,
                    "browser_replays": [failed(passing)["browser"]]}

        verify = AsyncMock(side_effect=[replay(1), replay(2), {"ok": True}])
        improved, fixed = map(candidate, ("improved retained page", "verified retained page"))
        repair = AsyncMock(side_effect=[improved, fixed])
        await self.run_loop(verify, repair, [])
        self.assertEqual(repair.await_args_list[1].args[0], improved)

    async def test_resumes_after_staging_a_repair_without_regenerating_or_rechecking(self):
        failure = failed(0)
        verify = AsyncMock(side_effect=[failure, ExecutionError("broker_unavailable", "interrupted")])
        repair = AsyncMock(return_value=candidate("repaired"))
        checkpoints = []
        with self.assertRaises(ExecutionError):
            await self.run_loop(verify, repair, checkpoints)
        self.assertEqual(checkpoints[0]["failure"], str(failure["browser"]))
        resumed_verify = AsyncMock(return_value={"ok": True})
        resumed_repair = AsyncMock()
        await self.run_loop(resumed_verify, resumed_repair, checkpoints, checkpoints[-1])
        resumed_verify.assert_awaited_once_with(candidate("repaired"))
        resumed_repair.assert_not_awaited()

    async def test_resumes_from_best_source_and_evidence_after_regression(self):
        best, regressed = failed(3), failed(1)
        verify = AsyncMock(side_effect=[best, regressed])
        repair = AsyncMock(side_effect=[candidate("regressed"), TimeoutError])
        checkpoints = []
        with self.assertRaises(TimeoutError):
            await self.run_loop(verify, repair, checkpoints)

        resumed_repair = AsyncMock(return_value=candidate("fixed"))
        resumed_verify = AsyncMock(return_value={"ok": True})
        await self.run_loop(resumed_verify, resumed_repair, [], checkpoints[-1])
        resumed_repair.assert_awaited_once_with(candidate("original"), str(best["browser"]), 1)
        resumed_verify.assert_awaited_once_with(candidate("fixed"))

    async def test_resumes_with_observed_failure_if_the_model_stops_before_returning_a_repair(self):
        failure = failed(1)
        verify = AsyncMock(return_value=failure)
        repair = AsyncMock(side_effect=TimeoutError)
        checkpoints = []
        with self.assertRaises(TimeoutError):
            await self.run_loop(verify, repair, checkpoints)
        verify.reset_mock(side_effect=True)
        verify.return_value = {"ok": True}
        repair.reset_mock(side_effect=True)
        repair.return_value = candidate("repaired")
        await self.run_loop(verify, repair, checkpoints, checkpoints[-1])
        repair.assert_awaited_once_with(candidate("original"), str(failure["browser"]), 0)
        verify.assert_awaited_once_with(candidate("repaired"))

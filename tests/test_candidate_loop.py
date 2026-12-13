import copy
import json
import unittest
from unittest.mock import AsyncMock

from execution.protocol import ExecutionError
from orchestration.candidate_loop import verify_candidates


def candidate(content):
    return [{"path": "index.html", "content": content}]


def failed(passing):
    return {"ok": False, "browser": {"viewports": [{"checks": [
        *[{"passed": True} for _ in range(passing)], {"passed": False},
    ]}]}}


class CandidateLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_rolled_back_alternative_reaches_next_worker_without_changing_the_best_source(self):
        from orchestration.engineering import _describe_setback
        repair = AsyncMock(side_effect=[candidate("regression" * 500), candidate("fixed")])
        saved = []
        result = await verify_candidates(
            candidate("original"), base="base", verify=AsyncMock(side_effect=[failed(3), failed(1), {"ok": True}]),
            repair=repair, blocker=lambda _: None, emit=lambda *_: None, node_id="verification",
            failure_text=lambda result: json.dumps({"failed_actions": [
                {"action_number": len(result["browser"]["viewports"][0]["checks"])}]}),
            describe_setback=_describe_setback, persist=lambda state: saved.append(copy.deepcopy(state)))
        self.assertEqual(result["edits"], candidate("fixed"))
        source, evidence, attempt = repair.await_args_list[1].args
        self.assertEqual((source, attempt), (candidate("original"), 1))
        self.assertEqual(saved[2]["failure"], evidence)
        detail = json.loads(evidence)
        self.assertEqual(detail["failed_actions"], [{"action_number": 4}])
        self.assertEqual(detail["rolled_back"]["failed_steps"], [2])
        self.assertLessEqual(len(detail["rolled_back"]["changes"][0]["rejected_excerpt"]), 128)

    async def run_loop(self, verify, repair, checkpoints, state=None):
        return await verify_candidates(
            candidate("original"), base="base", verify=verify, repair=repair, blocker=lambda _: None,
            failure_text=lambda result: str(result["browser"]), emit=lambda *_: None,
            node_id="verification", state=state, persist=lambda saved: checkpoints.append(copy.deepcopy(saved)),
        )

    async def test_improving_candidates_get_another_check(self):
        passed = {"ok": True, "source_sha256": "a" * 64}
        verify = AsyncMock(side_effect=[failed(0), failed(1), failed(2), passed])
        repair = AsyncMock(side_effect=[candidate("one"), candidate("two"), candidate("three")])
        result = await self.run_loop(verify, repair, [])
        self.assertEqual(result, {"evidence": passed, "edits": candidate("three")})
        self.assertEqual(verify.await_count, 4)

    async def test_stagnation_and_unchanged_candidates_are_bounded(self):
        verify = AsyncMock(return_value=failed(1))
        repair = AsyncMock(side_effect=[candidate("one"), candidate("two")])
        with self.assertRaisesRegex(ExecutionError, "sufficient progress"):
            await self.run_loop(verify, repair, [])
        self.assertEqual(verify.await_count, 3)
        self.assertEqual(repair.await_count, 2)
        verify.reset_mock()
        with self.assertRaisesRegex(ExecutionError, "repeated"):
            await self.run_loop(verify, AsyncMock(return_value=candidate("original")), [])
        self.assertEqual(verify.await_count, 1)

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

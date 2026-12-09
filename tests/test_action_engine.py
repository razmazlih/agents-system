import copy
import unittest
from unittest.mock import AsyncMock

from execution.protocol import ExecutionError
from orchestration.action_engine import run_actions
from orchestration.reports import InvalidReport


class ActionEngineTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def validate(action, state):
        if action not in ({"action": "change"}, {"action": "check"}):
            raise InvalidReport("Unknown action")
        return action

    async def drive(self, state, propose, execute, persist=None):
        return await run_actions(
            state=state, propose=propose, validate=self.validate, execute=execute,
            revision=lambda value: value.get("revision", 0),
            finished=lambda value: value.get("verified", False),
            persist=persist, emit=lambda *_: None, node_id="fixture", max_actions=6,
        )

    async def test_resume_dispatches_the_persisted_action_without_another_model_call(self):
        snapshots = []
        propose = AsyncMock(return_value={"action": "check"})
        interrupted = AsyncMock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            await self.drive({}, propose, interrupted, lambda state: snapshots.append(copy.deepcopy(state)))
        next_model = AsyncMock()

        async def verify(action, state):
            self.assertEqual(action, {"action": "check"})
            state["verified"] = True

        state = await self.drive(snapshots[-1], next_model, verify)
        next_model.assert_not_awaited()
        self.assertIsNone(state["action_engine"]["pending"])
        self.assertEqual(state["action_engine"]["completed"], 1)

    async def test_repeated_observation_stops_and_model_cannot_invent_authority(self):
        same = AsyncMock(return_value={"action": "change"})
        dispatch = AsyncMock()
        with self.assertRaisesRegex(ExecutionError, "Repeated actions"):
            await self.drive({}, same, dispatch)
        self.assertEqual(dispatch.await_count, 1)
        denied = AsyncMock(return_value={"action": "arbitrary"})
        dispatch.reset_mock()
        with self.assertRaises(InvalidReport):
            await self.drive({}, denied, dispatch)
        dispatch.assert_not_awaited()

    async def test_changed_evidence_allows_the_same_check_again(self):
        next_actions = AsyncMock(side_effect=[{"action": "check"}, {"action": "change"}, {"action": "check"}])

        async def apply(action, state):
            if action["action"] == "change":
                state["revision"] = 1
            else:
                state["verified"] = state.get("revision") == 1

        state = await self.drive({}, next_actions, apply)
        self.assertEqual(state["action_engine"]["completed"], 3)

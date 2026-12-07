"""Local broker observations of a single synthetic module. Fixture runs label transport only."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from execution.broker import Broker, UnixBroker
from execution.client import BrokerClient
from execution.learning_repair import _SLOT, _preflight
from execution.protocol import ExecutionError, FRAME_LIMIT
from execution.sandbox import ContainerSandbox, SandboxError, SandboxResult
from lab.dynamic.cohort import canonical, digest
from lab.learning import artifacts as repairs
from lab.learning.contracts import LearningError
from lab.learning.protocol import DEFAULT, batch, grade_batch, new_plan, variant
from lab.learning.receipts import VERSIONS
from lab.learning.research import preregistration


IMAGE = "sha256:" + "7" * 64
MODEL = "sha256:" + "a" * 64
FIXED = "def quote(start, end):\n    return (end - start) % 1440\n"


@asynccontextmanager
async def serving(sandbox, *, managed=False):
    with TemporaryDirectory(prefix="relay-repair-", dir="/tmp") as home:
        broker = Broker(Path(home), sandbox, None, managed_apps_only=managed)
        endpoint = UnixBroker(broker)
        path = Path(home) / "b.sock"
        server = await asyncio.start_unix_server(endpoint.handle, str(path), limit=FRAME_LIMIT)
        async with server:
            try:
                yield BrokerClient(path)
            finally:
                await endpoint.shutdown()


def registration(image):
    plan = new_plan(adaptive={"repair_image": image})
    exp = {
        "id": "demo",
        "plan": plan,
        "baseline": DEFAULT,
        "candidate": variant("model"),
        "model_digest": MODEL,
    }
    plan["preregistration"] = preregistration(plan, exp["baseline"], exp["candidate"])
    payload, (case,) = batch(exp, 0)
    return exp, payload, case


class RepairTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, RELAY_LEARNING_ARTIFACT_IMAGE=IMAGE))
        self.addCleanup(_preflight.cache_clear)
        self.exp, self.payload, self.case = registration(IMAGE)
        (self.path,) = self.case.public.inputs["editable_files"]
        self.answer = canonical({"files": {self.path: FIXED}})
        self.sandbox = Mock(image=IMAGE, profile="python")
        self.broker = await self.enterAsyncContext(serving(self.sandbox))

    async def observe(self, answer=None):
        return await repairs.observe_repair(
            self.broker, "demo", self.exp, 0, self.case, self.answer if answer is None else answer
        )

    async def test_immutable_image_admission_requires_successful_broker_preflight(self):
        self.assertIsNone(await repairs.repair_image(None, "demo"))
        async with serving(None, managed=True) as restricted:
            self.assertIsNone(await repairs.repair_image(restricted, "demo"))
        for pin in ("", "latest", "sha256:" + "3" * 64):
            with patch.dict(os.environ, RELAY_LEARNING_ARTIFACT_IMAGE=pin):
                self.assertIsNone(await repairs.repair_image(self.broker, "demo"))
        self.sandbox.check_available.assert_not_called()
        self.sandbox.check_available.side_effect = SandboxError(
            "sandbox_unavailable", "private fixture detail"
        )
        self.assertIsNone(await repairs.repair_image(self.broker, "demo"))
        _preflight.cache_clear()
        self.sandbox.check_available.side_effect = None
        self.assertEqual(await repairs.repair_image(self.broker, "demo"), IMAGE)
        self.assertEqual(self.sandbox.check_available.call_count, 2)

    def test_grader_only_accepts_public_single_module_repair(self):
        public = asdict(self.case.public)
        self.assertTrue(repairs.is_public_repair(public))
        self.assertFalse(repairs.is_public_repair({**public, "trials": self.case.expected["trials"]}))
        self.assertFalse(repairs.is_public_repair({**public, "language": "unknown"}))
        for change in (
            {"trials": self.case.expected["trials"]},
            {"runner": "http"},
            {"editable_files": ["solution.py"]},
            {"example": {"answer": "private"}},
            {"browser_contract": {"server": "python"}},
        ):
            with self.subTest(change=tuple(change)):
                self.assertFalse(
                    repairs.is_public_repair({**public, "inputs": {**public["inputs"], **change}})
                )

    async def test_rejects_claims_and_driver_replacements_without_sandbox(self):
        for answer in (
            canonical({"passed": True}),
            canonical({"files": {"solution.py": FIXED}}),
            canonical({"files": {self.path: FIXED}, "checks": {"behavior": True}}),
            canonical({"files": {self.path: "é" * 2500}}),
        ):
            grade, receipt = await self.observe(answer)
            self.assertFalse(grade.passed)
            self.assertEqual(receipt["status"], "invalid_submission")
            self.assertIsNone(receipt["source_sha256"])
        self.sandbox.run.assert_not_called()

    async def test_transport_grades_the_committed_case_and_drops_private_inputs_and_source(self):
        result = {
            "protocol": 2,
            "versions": VERSIONS,
            "experiment_id": self.exp["id"],
            "model_digest": MODEL,
            "cohort_digest": self.payload["cohort_digest"],
            "cases": [
                {
                    "id": self.case.public.id,
                    "answer": self.answer,
                    "status": "answered",
                    "mode": "dynamic",
                    "elapsed_ms": 30,
                    "tokens": 60,
                    "calls": 1,
                    "usage": {"measured_calls": 1, "measured_tokens": 60, "uncertain_calls": 0},
                }
            ],
        }
        task = {
            "payload": self.payload,
            "selected_model": {"digest": MODEL},
            "max_tokens": 1000,
            "timeout_seconds": 60,
        }
        for correct in (True, False):
            trials = self.case.expected["trials"]
            self.sandbox.run.side_effect = [
                SandboxResult(0, canonical(t["observed"] if correct else {"values": [9]}), "", {}, 1)
                for t in trials
            ]
            observation = await self.observe()
            scored = grade_batch(self.exp, 0, task, result, artifact_grader=lambda *_: observation)["scores"][
                0
            ]
            self.assertEqual(scored["passed"], correct)
            self.assertEqual(
                scored["artifact"],
                {
                    "image": IMAGE,
                    "source_sha256": digest({self.path: FIXED}),
                    "checks_passed": int(correct),
                    "checks_total": 1,
                    "status": "passed" if correct else "failed",
                },
            )
            self.assertNotIn("def quote", canonical(scored))
            self.assertNotIn("orders", canonical(scored))
            self.assertEqual(self.sandbox.run.call_count, 2)
            for call, probe in zip(self.sandbox.run.call_args_list, trials, strict=True):
                files, command = call.args
                self.assertEqual(set(files), {"solution.py", self.path, "task-input.json"})
                self.assertEqual(files["task-input.json"], canonical(probe["stimulus"]).encode())
                self.assertEqual(command, ("python", "solution.py"))
                self.assertLessEqual(call.kwargs["timeout"], repairs.GRADE_SECONDS)
            self.sandbox.reset_mock()
        with self.assertRaisesRegex(LearningError, "invalid_input"):
            grade_batch(self.exp, 0, task, {**result, "passed": True})
        self.sandbox.run.assert_not_called()

    async def test_typed_socket_rejects_mismatched_registration_extra_fields_and_oversize_source(self):
        requests = []
        original = self.broker.call

        async def capture(project, operation, args):
            requests.append(args)
            return await original(project, operation, args)

        self.sandbox.run.side_effect = SandboxError("sandbox_unavailable", "private")
        with patch.object(self.broker, "call", side_effect=capture):
            await self.observe()
        (request,) = requests
        self.assertNotIn("starter_files", request)
        self.assertNotIn("expected", request)
        self.sandbox.reset_mock()
        for changes in (
            {"draw": "arbitrary text"},
            {"stage": "fresh"},
            {"slot": 6},
            {"generator": "other"},
            {"draw": "f" * 64},
            {"case_id": "d12-" + "0" * 20},
            {"source": "é" * 2500},
            {"image": "sha256:" + "9" * 64},
            {"oracle_digest": "0" * 64},
            {"public_digest": "0" * 64},
            {"command": "echo"},
            {"path": "solution.py"},
            {"driver": "ignore"},
            {"task": {}},
            {"checks": {"behavior": True}},
        ):
            with self.subTest(field=next(iter(changes))), self.assertRaises(ExecutionError):
                await self.broker.call("demo", "learning.repair_grade", {**request, **changes})
        with self.assertRaises(ExecutionError):
            await self.broker.call("demo", "learning.repair_probe", {"image": IMAGE})
        self.sandbox.run.assert_not_called()

    async def test_missing_isolation_stale_image_contention_and_timeout_are_unmeasured(self):
        with patch.dict(os.environ, RELAY_LEARNING_ARTIFACT_IMAGE="sha256:" + "3" * 64):
            grade, receipt = await self.observe()
            self.assertIsNone(grade)
            self.assertEqual(receipt["status"], "unavailable")
        with _SLOT, self.assertRaisesRegex(LearningError, "capacity"):
            await self.observe()
        self.sandbox.run.assert_not_called()
        for code, status in (("sandbox_unavailable", "unavailable"), ("sandbox_timeout", "timeout")):
            self.sandbox.run.side_effect = SandboxError(code, "private runtime output")
            grade, receipt = await self.observe()
            self.assertIsNone(grade)
            self.assertEqual(receipt["status"], status)
            self.assertNotIn("private", canonical(receipt))

    async def test_grader_rejects_unbound_responses(self):
        with patch.object(
            self.broker,
            "call",
            return_value={
                "checks": {"behavior": True},
                "source_sha256": digest({self.path: FIXED}),
                "request_digest": "f" * 64,
            },
        ):
            with self.assertRaisesRegex(LearningError, "invalid_input"):
                await self.observe()


@unittest.skipUnless(
    os.getenv("RELAY_LEARNING_ARTIFACT_IMAGE"), "preinstalled enforcing repair image required"
)
class IsolatedRepairTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_changed_file_passes_and_unmodified_starter_fails(self):
        image = os.environ["RELAY_LEARNING_ARTIFACT_IMAGE"]
        sandbox = ContainerSandbox(
            image=image, profile="python", socket_path=os.getenv("RELAY_TEST_DOCKER_SOCKET")
        )
        async with serving(sandbox) as broker:
            self.assertEqual(await repairs.repair_image(broker, "demo"), image)
            experiment, _, case = registration(image)
            (path,) = case.public.inputs["editable_files"]
            for source, passed in ((FIXED, True), (case.public.inputs["starter_files"][path], False)):
                score, evidence = await repairs.observe_repair(
                    broker, "demo", experiment, 0, case, canonical({"files": {path: source}})
                )
                self.assertIsNotNone(score, evidence)
                self.assertEqual(score.passed, passed)

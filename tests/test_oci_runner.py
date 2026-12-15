"""Exercise OCI scheduling with synthetic fixtures, without starting an engine."""

from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts.regression import oci
from scripts.validation_evidence import unittest_counts


def _synthetic(mode):
    def check():
        if "RELAY_VERIFICATION_REPORT" in os.environ:
            raise RuntimeError("parent path inherited")
        # Both workers must be able to allocate an identically named fixture.
        (Path(tempfile.gettempdir()) / "fixture").touch(exist_ok=False)
        if mode == "failure":
            raise AssertionError("deliberate")
        if mode == "skip":
            raise unittest.SkipTest("deliberate")

    suite = unittest.TestSuite()
    for index in range(2):
        case = unittest.FunctionTestCase(check)
        case.id = lambda index=index: oci._PREVIEW + "test_case_" + str(index)
        suite.addTest(case)
    return suite


class OCIRunnerTests(unittest.TestCase):
    def test_module_atomic_except_independent_previews(self):
        suite = _synthetic("pass")
        suite.addTest(unittest.FunctionTestCase(lambda: None, description="first"))
        suite.addTest(unittest.FunctionTestCase(str, description="second"))
        groups = oci._groups(suite)
        self.assertEqual(sorted(map(len, groups.values())), [1, 1, 2])

    def test_two_children_and_merged_summary(self):
        spawn = subprocess.Popen
        for mode in ("pass", "failure", "skip"):
            with self.subTest(mode=mode):
                suite = _synthetic(mode)
                groups = oci._groups(suite)
                execution = SimpleNamespace(groups=groups, bins=[[key] for key in groups],
                                            started=time.monotonic(), state=None, history=None, tier="oci")
                script = ("from tests.test_oci_runner import _synthetic, oci, Path, sys; "
                          f"sys.exit(oci._child(Path(sys.argv[1]), _synthetic('{mode}')))")
                stream = io.StringIO()
                with (patch.object(oci, "plan", return_value=execution),
                      patch.object(oci, "finish", return_value=mode == "pass") as finish,
                      patch.dict(os.environ, RELAY_VERIFICATION_REPORT="must not propagate"),
                      patch.object(oci, "_COMMAND", [sys.executable, "-c", script]),
                      patch.object(subprocess, "Popen", side_effect=lambda *a, **kw: spawn(
                          *a, stderr=subprocess.DEVNULL, **kw)) as workers,
                      redirect_stderr(stream)):
                    result = oci.run(suite)
                counts, ok = unittest_counts(stream.getvalue().encode())
                self.assertEqual(ok, mode == "pass")
                self.assertEqual(counts["run"], result.testsRun)
                self.assertEqual(counts["run"], 2)
                self.assertEqual(counts["failures"], 2 if mode == "failure" else 0)
                self.assertEqual(counts["skipped"], 2 if mode == "skip" else 0)
                self.assertEqual(workers.call_count, 2)
                self.assertGreater(finish.call_args.kwargs["setup"], 0)
                self.assertEqual(set(finish.call_args.args[1]), set(groups))
                self.assertTrue(all(not Path(call.kwargs["env"]["TMPDIR"]).exists()
                                    for call in workers.call_args_list))

    def test_worker_loss_corruption_and_unexpected_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            proc = Mock()
            proc.wait.return_value = 0
            with self.assertRaises(ValueError):
                oci._collect(proc, folder, ["a"])
            passed = json.dumps([0.1, {"a": {"seconds": 0.1, "outcome": "passed"}}])
            for code, payload in ((-9, passed), (1, passed), (0, "{}"), (0, '{"a":1,"a":2}')):
                proc.wait.return_value = code
                (folder / "observed").write_text(payload)
                with self.assertRaises(ValueError):
                    oci._collect(proc, folder, ["a"])

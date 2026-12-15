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

from scripts.regression import oci, parallel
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
                script = ("from tests.test_oci_runner import _synthetic, parallel, Path, sys; "
                          f"sys.exit(parallel._child(Path(sys.argv[1]), _synthetic('{mode}')))")
                stream = io.StringIO()
                with (patch.object(oci, "plan", return_value=execution),
                      patch.object(parallel, "finish", return_value=mode == "pass") as finish,
                      patch.dict(os.environ, RELAY_VERIFICATION_REPORT="must not propagate"),
                      patch.object(subprocess, "Popen", side_effect=lambda *a, **kw: spawn(
                          [sys.executable, "-c", script, a[0][-1]], stderr=subprocess.DEVNULL, **kw)) as workers,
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
                parallel._collect(proc, folder, ["a"])
            passed = json.dumps([0.1, {"a": {"seconds": 0.1, "outcome": "passed"}}])
            for code, payload in ((-9, passed), (1, passed), (0, "{}"), (0, '{"a":1,"a":2}')):
                proc.wait.return_value = code
                (folder / "observed").write_text(payload)
                with self.assertRaises(ValueError):
                    parallel._collect(proc, folder, ["a"])


class IntegrationWorkerTests(unittest.TestCase):
    def test_only_database_owner_inherits_disposable_pair(self):
        keys = {"RELAY_SHARED_TEST_DSN": "test", "RELAY_SHARED_RESTORE_TEST_DSN": "restore"}
        with patch.dict(os.environ, keys | {"ADMIN_TOKEN": "private", "RELAY_SHADOW_REPORT": "parent"}):
            owner = parallel._environment("integration", ["tests.test_shared_postgres"], Path("/tmp/a"))
            other = parallel._environment("integration", ["tests.test_new"], Path("/tmp/b"))
        self.assertEqual({key: owner[key] for key in keys}, keys)
        self.assertTrue(keys.keys().isdisjoint(other))
        for env in (owner, other):
            self.assertEqual(env["HOME"], env["TMPDIR"])
            self.assertNotIn("ADMIN_TOKEN", env)
            self.assertNotIn("RELAY_SHADOW_REPORT", env)
        self.assertNotEqual(owner["TMPDIR"], other["TMPDIR"])

    def test_module_and_class_fixture_order_survives_scheduling(self):
        from scripts.regression import verification
        events = []

        class Fixture(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                events.append("setup")

            @classmethod
            def tearDownClass(cls):
                events.append("teardown")

            def test_a(self):
                events.append("a")

            def test_b(self):
                events.append("b")

        suite = unittest.TestSuite([Fixture("test_b"), Fixture("test_a")])
        with (patch.dict(os.environ, {}, clear=True),
              patch.object(verification, "plan", return_value=SimpleNamespace(bins=[[__name__]])) as plan,
              patch.object(verification, "finish", return_value=True), redirect_stderr(io.StringIO())):
            result = verification.run_offline(suite, "integration")
        self.assertEqual(plan.call_args.kwargs["workers"], 1)
        self.assertEqual(plan.call_args.args[1], {__name__: list(result.records)})
        self.assertEqual(events, ["setup", "b", "a", "teardown"])

    def test_shared_deadline_and_foreign_worker_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            proc = Mock()
            proc.wait.side_effect = subprocess.TimeoutExpired("fixture", 0)
            with self.assertRaises(subprocess.TimeoutExpired):
                parallel._collect(proc, folder, ["a"], deadline=0)
            proc.wait.assert_called_once_with(timeout=0)
            proc.wait.side_effect = None
            proc.wait.return_value = 0
            for results in ({}, {"b": {"seconds": 1, "outcome": "passed"}},
                            {"a": {"seconds": -1, "outcome": "passed"}}):
                (folder / "observed").write_text(json.dumps([1, results]))
                with self.assertRaises(ValueError):
                    parallel._collect(proc, folder, ["a"])

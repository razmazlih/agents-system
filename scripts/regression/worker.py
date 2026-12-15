"""Run exact unittest IDs in a credential-filtered child. Only structured results cross back."""

import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from scripts.validation_evidence import ROOT, TIMEOUTS, gate_environment


class TimedResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = {}
        self.first = None

    def startTest(self, test):
        if test.id() in self.records:
            raise ValueError("Duplicate test execution")
        self.start = time.monotonic()
        self.outcome = "error"
        super().startTest(test)

    def addSuccess(self, test):
        self.outcome = "passed"
        super().addSuccess(test)

    def addSkip(self, test, reason):
        self.outcome = "skipped"
        super().addSkip(test, reason)

    def addFailure(self, test, err):
        self.outcome = "failed"
        super().addFailure(test, err)

    def addSubTest(self, test, subtest, err):
        if err is not None:
            self.outcome = "failed"
        super().addSubTest(test, subtest, err)

    def stopTest(self, test):
        now = time.monotonic()
        if self.first is None:
            self.first = now
        self.records[test.id()] = {"outcome": self.outcome, "seconds": round(now - self.start, 6)}
        if self.outcome != "passed":
            self.records[test.id()]["finished"] = now
        super().stopTest(test)


def manifest_for(lanes):
    from scripts.test_offline import cases
    return {case.id(): lane for lane, suite in lanes.items() for case in cases(suite)}


def child(destination):
    from scripts.test_offline import discover_lanes, cases
    request = json.load(sys.stdin)
    if request is None:
        data, code = manifest_for(discover_lanes()), 0
    else:
        # Use discovery even for custom load_tests, preserving fixture order.
        lanes = discover_lanes()
        requested = set(request)
        modules = {}
        for lane in ("unit", "integration"):
            for case in cases(lanes[lane]):
                if case.id() in requested:
                    modules.setdefault(case.id().rsplit(".", 2)[0], []).append(case)
        # The supervisor chooses module priority. Preserve discovery order inside fixtures.
        ordered = dict.fromkeys(name.rsplit(".", 2)[0] for name in request)
        suite = unittest.TestSuite(case for owner in ordered for case in modules.get(owner, ()))
        if not requested or suite.countTestCases() != len(requested):
            return 2
        result = unittest.TextTestRunner(resultclass=TimedResult).run(suite)
        data = {"results": result.records, "first": result.first}
        code = int(not result.wasSuccessful() or bool(result.skipped))
    with destination.open("x") as f:
        json.dump(data, f)
    return code


def invoke(names=None, integration=False):
    with tempfile.TemporaryDirectory(prefix="relay-feedback-") as tmp:
        output = Path(tmp) / "result.json"
        cmd = [sys.executable, "-E", "-s", "-B", "-X", f"pycache_prefix={tmp}/cache",
               "-m", "scripts.regression.worker", str(output)]
        if integration:
            cmd = [sys.executable, "-E", "-s", "-B", "-m", "scripts.postgres_test_database", *cmd]
        process = subprocess.Popen(cmd, cwd=ROOT, env=gate_environment(), stdin=subprocess.PIPE,
                                   stdout=subprocess.DEVNULL, start_new_session=True)
        try:
            process.communicate(json.dumps(names).encode(), timeout=TIMEOUTS["integration" if integration else "unit"])
        except (KeyboardInterrupt, subprocess.TimeoutExpired):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise
        if output.is_symlink() or not output.is_file() or output.stat().st_size > 16_000_000:
            raise ValueError("Missing or invalid worker report")
        return process.returncode, json.loads(output.read_bytes(), object_pairs_hook=_unique)


def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("Duplicate result field")
    return dict(pairs)


def discover():
    code, manifest = invoke()
    if code or not isinstance(manifest, dict) or not manifest or any(
        not re.fullmatch(r"(?:tests|ops[.]\w+[.]tests)(?:[.]\w+){3,}", name) or lane not in ("unit", "integration", "container")
        for name, lane in manifest.items()
    ):
        raise ValueError("Incomplete discovery")
    return manifest


if __name__ == "__main__":
    raise SystemExit(child(Path(sys.argv[1])))

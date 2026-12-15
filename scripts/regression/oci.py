"""Run atomic OCI fixtures in bounded children of the existing gate process group."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from scripts.regression.engine import check_results
from scripts.regression.verification import finish, plan
from scripts.regression.worker import TimedResult, _unique
from scripts.test_offline import cases, discover_lanes
from scripts.validation_evidence import gate_environment, ROOT


_COMMAND = [sys.executable, "-m", "scripts.regression.oci"]
_PREVIEW = "tests.test_execution_delivery.PreviewBrowserOCITests."
_OCI_INPUTS = ("RELAY_TEST_DOCKER_SOCKET", "RELAY_TEST_PARSER_IMAGE", "RELAY_LAB_TEST_IMAGE",
               "RELAY_DYNAMIC_TEST_IMAGE", "RELAY_LEARNING_ARTIFACT_IMAGE",
               "RELAY_TEST_PRIVATE_SERVICE_IMAGE", "RELAY_TEST_PRIVATE_SERVICE_SOCKET")


def _groups(suite):
    groups = {}
    for case in cases(suite):
        name = case.id()
        # Only these independent preview methods can cross fixture boundaries.
        key = name if name.startswith(_PREVIEW) else case.__class__.__module__
        groups.setdefault(key, []).append(name)
    return groups


def _child(folder, suite):
    inventory = {case.id(): case for case in cases(suite)}
    started, names = json.loads((folder / "request").read_bytes())
    selected = unittest.TestSuite(inventory[name] for name in names)
    setup = time.monotonic() - started
    result = unittest.TextTestRunner(verbosity=2, resultclass=TimedResult).run(selected)
    if (result.testsRun != len(names) or result.expectedFailures or result.unexpectedSuccesses
            or len(result.records) != len(names)):
        return 2
    with (folder / "observed").open("x") as output:
        json.dump([setup, result.records], output)
    return int(not result.wasSuccessful() or bool(result.skipped))


def _collect(process, folder, names):
    code = process.wait()
    path = folder / "observed"
    if (code not in (0, 1) or path.is_symlink() or not path.is_file()
            or path.stat().st_size > 16_000_000):
        raise ValueError("OCI worker interrupted or missing results")
    setup, records = json.loads(path.read_bytes(), object_pairs_hook=_unique)
    if type(setup) not in (float, int) or not 0 <= setup <= 86400:
        raise ValueError("Invalid worker setup time")
    if check_results(names, 0, {"results": records}) != (code == 0):
        raise ValueError("Inconsistent OCI worker exit code")
    return setup, records


def _parallel(execution):
    env = gate_environment()
    env.update({k: os.environ[k] for k in _OCI_INPUTS if k in os.environ})
    with tempfile.TemporaryDirectory(prefix="oci-") as root:
        jobs, overheads = [], []
        records = {}
        try:
            for index, lane in enumerate(execution.bins):
                folder = Path(root) / str(index)
                folder.mkdir()
                names = [name for group in lane for name in execution.groups[group]]
                (folder / "request").write_text(json.dumps([time.monotonic(), names]))
                # Remain in run_gate's session so its deadline reaches descendants.
                proc = subprocess.Popen([*_COMMAND, str(folder)], cwd=ROOT, stdin=subprocess.DEVNULL,
                                        env={**env, "TMPDIR": str(folder)})
                jobs.append((proc, folder, names))
            for job in jobs:
                overhead, rows = _collect(*job)
                overheads.append(overhead)
                if records.keys() & rows.keys():
                    raise ValueError("Duplicate OCI results")
                records.update(rows)
        finally:
            for proc, _, _ in jobs:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGINT)
            for proc, _, _ in jobs:
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    return max(overheads), records


def run(suite):
    groups = _groups(suite)
    execution = plan("oci", groups, workers=2, setup=1.0)
    if len(execution.bins) == 1:
        by_id = {case.id(): case for case in cases(suite)}
        ordered = unittest.TestSuite(by_id[name] for key in execution.bins[0] for name in groups[key])
        result = unittest.TextTestRunner(verbosity=2, resultclass=TimedResult).run(ordered)
        if not finish(execution, result.records) and result.wasSuccessful() and not result.skipped:
            raise ValueError("Inconsistent serial OCI result")
        return result

    setup, records = _parallel(execution)
    passed = finish(execution, records, setup=setup)
    result = unittest.TestResult()
    result.testsRun = len(records)
    totals = []
    for label, outcome in (("failures", "failed"), ("errors", "error"), ("skipped", "skipped")):
        events = getattr(result, label)
        events.extend((name, outcome) for name, row in records.items() if row["outcome"] == outcome)
        if events:
            totals.append(f"{label}={len(events)}")
    if passed != (not totals):
        raise ValueError("Inconsistent OCI result")
    elapsed = time.monotonic() - execution.started
    print(f"\nRan {result.testsRun} tests in {elapsed:.3f}s\n", file=sys.stderr)
    print("OK" if passed else f"FAILED ({', '.join(totals)})", file=sys.stderr)
    return result


if __name__ == "__main__":
    raise SystemExit(_child(Path(sys.argv[1]), discover_lanes()["container"]))

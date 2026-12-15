"""Run atomic unittest fixture groups in bounded children of the existing gate process group."""

from contextlib import suppress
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
from scripts.regression.verification import finish
from scripts.regression.worker import TimedResult, _unique
from scripts.test_offline import cases, discover_lanes
from scripts.validation_evidence import gate_environment, ROOT, TIMEOUTS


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


def _collect(process, folder, names, deadline=None):
    remaining = None if deadline is None else max(0, deadline - time.monotonic())
    code = process.wait(timeout=remaining)
    path = folder / "observed"
    if (code not in (0, 1) or path.is_symlink() or not path.is_file()
            or path.stat().st_size > 16_000_000):
        raise ValueError("Validation worker interrupted or missing results")
    setup, records = json.loads(path.read_bytes(), object_pairs_hook=_unique)
    if type(setup) not in (float, int) or not 0 <= setup <= 86400:
        raise ValueError("Invalid worker setup time")
    if check_results(names, 0, {"results": records}) != (code == 0):
        raise ValueError("Inconsistent validation worker exit code")
    return setup, records


def _environment(tier, lane, folder):
    env = gate_environment()
    env["TMPDIR"] = str(folder)
    if tier == "oci":
        from scripts.regression.oci import _OCI_INPUTS
        env.update({k: os.environ[k] for k in _OCI_INPUTS if k in os.environ})
    elif tier == "integration":
        env["HOME"] = str(folder)
        # Only the atomic storage module owns the disposable cluster created
        # by --with-postgres. Its credentials never reach the other worker.
        if "tests.test_shared_postgres" in lane:
            for key in ("RELAY_SHARED_TEST_DSN", "RELAY_SHARED_RESTORE_TEST_DSN"):
                env[key] = os.environ[key]
    else:
        raise ValueError("Unsupported parallel lane")
    return env


def _parallel(execution):
    # The receipt supervisor owns its session and deadline. Direct invocations
    # need their own process groups to terminate fixture descendants too.
    direct = not getattr(execution, "report", None)
    with tempfile.TemporaryDirectory(prefix="rv-") as root:
        jobs, overheads = [], []
        records = {}
        try:
            for index, lane in enumerate(execution.bins):
                folder = Path(root) / str(index)
                folder.mkdir()
                names = [name for group in lane for name in execution.groups[group]]
                (folder / "request").write_text(json.dumps([time.monotonic(), names]))
                command = [sys.executable, "-m", "scripts.regression.parallel", execution.tier, str(folder)]
                proc = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                        env=_environment(execution.tier, lane, folder), start_new_session=direct)
                jobs.append((proc, folder, names))
            # Direct test_offline invocations also share one wall-time budget.
            deadline = execution.started + TIMEOUTS[execution.tier] if direct else None
            while jobs:
                overhead, rows = _collect(*jobs[0], deadline=deadline)
                jobs.pop(0)
                overheads.append(overhead)
                if records.keys() & rows.keys():
                    raise ValueError("Duplicate worker results")
                records.update(rows)
        finally:
            for proc, _, _ in jobs:
                if direct:
                    with suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGINT)
                elif proc.poll() is None:
                    proc.send_signal(signal.SIGINT)
            for proc, _, _ in jobs:
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                if direct:
                    with suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
    return max(overheads), records


def run(execution):
    setup, records = _parallel(execution)
    passed = finish(execution, records, setup=setup)
    result = unittest.TestResult()
    result.records = records
    result.testsRun = len(records)
    totals = []
    for label, outcome in (("failures", "failed"), ("errors", "error"), ("skipped", "skipped")):
        events = getattr(result, label)
        events.extend((name, outcome) for name, row in records.items() if row["outcome"] == outcome)
        if events:
            totals.append(f"{label}={len(events)}")
    if passed != (not totals):
        raise ValueError("Inconsistent validation result")
    elapsed = time.monotonic() - execution.started
    print(f"\nRan {result.testsRun} tests in {elapsed:.3f}s\n", file=sys.stderr)
    print("OK" if passed else f"FAILED ({', '.join(totals)})", file=sys.stderr)
    return result


if __name__ == "__main__":
    lane = {"oci": "container", "integration": "integration"}[sys.argv[1]]
    raise SystemExit(_child(Path(sys.argv[2]), discover_lanes()[lane]))

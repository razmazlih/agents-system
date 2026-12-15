"""Schedule full gates. History may change order and concurrency only."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time

from scripts.regression.evidence import History
from scripts.regression.inputs import digest, snapshot
from scripts.regression.schedule import forecast, schedule
from scripts.regression.engine import check_results


@dataclass
class Execution:
    tier: str
    groups: dict
    bins: list
    estimates: dict
    state: object
    started: float
    history: object
    report: str | None = None
    learned: int = 0


def _capacity(cpus, memory, root, membership):
    # The root of a host hierarchy has no cpu.max or memory.max. A namespaced
    # container can present an apparent root with real limits. Check both and
    # all systemd slice ancestors, using affinity and MemAvailable as ceilings.
    if not membership.startswith("/") or ".." in membership.split("/"):
        return 1
    folder = root / membership.lstrip("/")
    while True:
        if not (folder / "cgroup.controllers").is_file():
            return 1
        if (folder / "cpu.max").is_file():
            quota, period = (folder / "cpu.max").read_text().split()
            if quota != "max":
                cpus = min(cpus, int(quota) // int(period))
        if (folder / "memory.max").is_file():
            limit = (folder / "memory.max").read_text().strip()
            if limit != "max":
                memory = min(memory, int(limit) - int((folder / "memory.current").read_text()))
        if folder == root:
            return 2 if cpus >= 2 and memory >= 5 * 1024**3 else 1
        folder = folder.parent


def capacity():
    """Respect affinity, cgroup v2 quotas and available RAM. Unknown means serial."""
    try:
        cpus = len(os.sched_getaffinity(0))
        memory = int(Path("/proc/meminfo").read_text().split("MemAvailable:")[1].split()[0]) * 1024
        group = next(row[3:] for row in Path("/proc/self/cgroup").read_text().splitlines()
                     if row.startswith("0::"))
        return _capacity(cpus, memory, Path("/sys/fs/cgroup"), group)
    except (AttributeError, OSError, StopIteration, ValueError, IndexError, ZeroDivisionError):
        return 1


STORAGE_ERRORS = (OSError, sqlite3.Error, ValueError, subprocess.SubprocessError)


def timing_inputs(tier, files):
    # Compare Git semantics across checkout umasks. This fingerprint is for
    # time hints only. A receipt always uses the complete effective snapshot.
    prefixes = {
        "browser": ("tests/browser/",),
        "oci": ("execution/", "infrastructure/", "requirements", "scripts/regression/oci.py"),
        "integration": ("requirements", "scripts/postgres_test_database.py"),
    }[tier]
    return digest({k: [bool(mode & 0o111), content] for k, (mode, content) in files.items()
                   if k.startswith(prefixes)})


def _module_input(module, files):
    # Unittest IDs in these lanes are module.Class.method. Unknown modules
    # receive the ordinary cold estimate and are still fully discovered.
    path = module.replace(".", "/") + ".py"
    if path in files:
        mode, content = files[path]
        return digest([bool(mode & 0o111), content])


def timing_data(tier, files, seconds, observed):
    """Encode case durations for OCI and per-module mean durations for integration."""
    from statistics import mean
    samples = {}
    for case, duration in seconds.items():
        samples.setdefault(case.rsplit(".", 2)[0], []).append(duration)
    if tier == "integration":
        seconds = {key: round(mean(values), 5) for key, values in samples.items()}
    return dict(observed=observed, inputs=timing_inputs(tier, files), seconds=seconds,
                modules={key: _module_input(key, files) for key in samples})


def timing_seed(tier, files, groups=None):
    """Reviewed duration hints for fresh runners. No commands or accepted results."""
    from scripts.regression.schedule import MAX_AGE
    if tier not in {"browser", "oci", "integration"}:
        return {}
    try:
        data = json.loads(Path(__file__).with_name(f"{tier}-times.json").read_bytes())
        if (not 0 <= time.time() - data["observed"] <= MAX_AGE
                or data["inputs"] != timing_inputs(tier, files)):
            return {}
        times = data["seconds"]
        if tier != "browser":
            valid = {module for module, stamp in data["modules"].items()
                     if stamp and stamp == _module_input(module, files)}
            if tier == "integration":
                times = {case: times[module] for module, cases in groups.items()
                         if module in valid and module in times for case in cases}
            else:
                times = {case: value for case, value in times.items() if case.rsplit(".", 2)[0] in valid}
        return {key: dict(seconds=seconds, runs=1, failures=0, updated=data["observed"])
                for key, seconds in times.items()}
    except (OSError, TypeError, AttributeError, KeyError, ValueError, OverflowError):
        return {}


def plan(tier, groups, *, workers, setup, exclusive=()):
    state = snapshot('HEAD')
    try:
        history = History()
        stats = history.read()
    except STORAGE_ERRORS:
        history, stats = None, {}
    learned = {}
    if tier in {"browser", "oci", "integration"}:
        if source := os.environ.pop("RELAY_TIMING_FILE", None):
            from scripts.regression.hosted_timings import read
            now = int(time.time())
            ids = (case for members in groups.values() for case in members)
            samples = read(Path(source), tier, state.files, ids, now)
            learned = {case: dict(seconds=value, runs=1, failures=0, updated=now)
                       for case, value in samples.items() if case not in stats}
        stats = {**timing_seed(tier, state.files, groups), **learned, **stats}
    overhead = "@setup/" + tier
    if overhead in stats:
        setup = forecast({overhead: [overhead]}, stats)[overhead]
    estimates = forecast(groups, stats)
    if os.environ.get('RELAY_VERIFICATION_SERIAL') == '1':
        bins = [list(groups)]
    else:
        parallel = {key: members for key, members in groups.items() if key not in exclusive}
        bins = schedule(parallel, stats, workers=min(workers, capacity()), setup=setup) if parallel else [[]]
        bins[0][:0] = exclusive
    assigned = [group for lane in bins for group in lane]
    if (not all(bins) or len(assigned) != len(groups) or set(assigned) != groups.keys()):
        raise ValueError('Incomplete plan')
    report = os.environ.pop("RELAY_VERIFICATION_REPORT", None)
    if report:
        # Retain the attempted width even if a worker crashes before finish().
        with Path(report + ".width").open("x") as stream:
            stream.write(str(len(bins)))
    return Execution(tier, groups, bins, estimates, state, time.monotonic(), history, report, len(learned))


def finish(execution, records, *, setup=None):
    expected = {key for group in execution.groups.values() for key in group}
    passed = check_results(expected, 0, {'results': records})
    state = execution.state
    if snapshot('HEAD') != state:
        raise ValueError('Verification inputs changed')
    if getattr(execution, "report", None):
        rows = []
        for lane in execution.bins:
            members = [name for group in lane for name in execution.groups[group]]
            rows.append({"ids": members, "forecast": sum(execution.estimates[k] for k in lane)})
        with Path(execution.report).open("x") as stream:
            failures = [row["finished"] - execution.started for row in records.values()
                        if "finished" in row and row["outcome"] != "passed"]
            json.dump({"identity": identity(execution.tier, state), "bins": rows, "records": records,
                       "first_nonpass": min(failures, default=None), "setup": setup,
                       "learned_cases": execution.learned}, stream)
    if execution.history:
        try:
            rows = dict(records)
            if setup is not None and type(setup) in (int, float) and 0 <= setup <= 86400:
                rows['@setup/' + execution.tier] = {'seconds': setup, 'outcome': 'passed'}
            execution.history.record(state, rows)
        except STORAGE_ERRORS:
            pass
    return passed


def run_offline(suite, tier):
    """Preserve discovery order within each module, including class fixtures."""
    import unittest
    from scripts.regression.worker import TimedResult
    from scripts.test_offline import cases

    inventory, groups = {}, {}
    for case in cases(suite):
        key = case.id()
        inventory[key] = case
        groups.setdefault(case.__class__.__module__, []).append(key)
    disposable = tier == "integration" and all(os.environ.get(key) for key in (
        "RELAY_SHARED_TEST_DSN", "RELAY_SHARED_RESTORE_TEST_DSN"))
    execution = plan(tier, groups, workers=2 if disposable else 1, setup=1.0)
    if len(execution.bins) > 1:
        from scripts.regression import parallel
        return parallel.run(execution)
    ordered = unittest.TestSuite(inventory[key] for name in execution.bins[0] for key in groups[name])
    result = unittest.TextTestRunner(verbosity=2, resultclass=TimedResult).run(ordered)
    if not finish(execution, result.records) and result.wasSuccessful() and not result.skipped:
        raise ValueError('Unaccounted nonpass')
    return result


def identity(tier, state, env=None):
    return digest([tier, state.head, state.tree, state.environment, (os.environ if env is None else env).get("RELAY_TEST_PARSER_IMAGE")])


def required(tier):
    if tier == "browser":
        from tests.browser.run import GROUPS, check_inventory
        check_inventory()
        return {case for group in GROUPS.values() for case in group}
    from scripts.regression.worker import discover
    lane = "container" if tier == "oci" else tier
    return {case for case, owner in discover().items() if owner == lane}


def collect(path, expected, binding, code):
    """Reconcile a fresh child report with independent discovery before publishing."""
    from scripts.regression.worker import _unique
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 32_000_000:
        raise ValueError("Missing execution inventory")
    data = json.loads(path.read_bytes(), object_pairs_hook=_unique)
    records, bins = data["records"], data["bins"]
    if (data["identity"] != binding or not isinstance(bins, list) or not 1 <= len(bins) <= 2
            or any(not isinstance(lane, dict) or not isinstance(lane["ids"], list) for lane in bins)):
        raise ValueError("Foreign execution")
    assigned = [case for lane in bins for case in lane["ids"]]
    if len(assigned) != len(expected) or set(assigned) != expected:
        raise ValueError("Incorrect worker coverage")
    passed = check_results(expected, 0, {"results": records})
    if code == 0 and not passed:
        raise ValueError("Reported nonpass")
    timing = {key: data.get(key) for key in ("first_nonpass", "setup")}
    for value in timing.values():
        if value is not None and (type(value) not in (float, int) or not 0 <= value <= 86400):
            raise ValueError("Invalid timing")
    workers = []
    for lane in bins:
        estimate = lane["forecast"]
        if not lane["ids"] or type(estimate) not in (float, int) or not 0 <= estimate <= 1e10:
            raise ValueError("Invalid forecast")
        seconds = sum(records[name]["seconds"] for name in lane["ids"])
        workers.append(dict(count=len(lane["ids"]), forecast=round(estimate, 3),
                            observed=round(seconds, 3), absolute_error=round(abs(seconds-estimate), 3)))
    learned = data.get("learned_cases", 0)
    if type(learned) is not int or not 0 <= learned <= len(expected):
        raise ValueError("Invalid timing coverage")
    # Only rediscovered names and validated fields leave the private directory.
    return {**timing, "learned_cases": learned, "binding": binding, "inventory": digest(sorted(expected)), "required": len(expected),
            "workers": workers, "reused": 0,
            "cases": {key: [records[key]["outcome"], round(records[key]["seconds"], 6)]
                      for key in sorted(expected)}}

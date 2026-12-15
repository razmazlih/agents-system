"""Observe existing full lanes without running the suite a second time."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.regression.engine import check_results, compare
from scripts.regression.inputs import snapshot
from scripts.regression.planner import choose
from scripts.regression.registry import index, registry
from scripts.regression.worker import TimedResult, manifest_for, _unique


def summarize(prediction, records):
    """Method time excludes fixtures, setup and queueing. Never credit failed lanes."""
    selected = prediction["selected"]
    comparison = compare(selected, records)
    nonpasses = sum(row["outcome"] != "passed" for row in records.values())
    durations = {name: round(row["seconds"] * 1000) for name, row in records.items()}
    return {
        "observed": comparison["observed"], "selected": comparison["selected"],
        "missed": len(comparison["missed"]), "risk": prediction["risk"],
        "nonpasses": nonpasses, "uncertainties": len(prediction["uncertainty"]),
        "method_ms": sum(durations.values()),
        "potential_saved_ms": 0 if nonpasses else sum(
            ms for name, ms in durations.items() if name not in selected),
    }


def observe(lanes, names, destination, *, run=None):
    # Capture the prediction before any outcomes. On planning failure we still
    # execute every test, with an explicitly unavailable comparison.
    prediction = None
    manifest = manifest_for(lanes)
    expected = {k for k, lane in manifest.items() if lane in names}
    try:
        state = snapshot("HEAD^1")
        graph = index(state.files)
        prediction = choose(state.changed, registry(graph, manifest), graph, state.files)
    except Exception:
        pass
    suite = unittest.TestSuite(lanes[name] for name in names)
    if run is None:
        run = unittest.TextTestRunner(verbosity=2, resultclass=TimedResult).run
    result = run(suite)
    if prediction and result.testsRun == len(expected):
        try:
            passed = check_results(expected, 0, {"results": result.records})
            # Do not claim savings if a fixture failed outside the method records.
            if (not passed or result.wasSuccessful()) and state == snapshot("HEAD^1"):
                with Path(destination).open("x") as stream:
                    json.dump(summarize(prediction, result.records), stream)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError, subprocess.SubprocessError):
            pass  # Advisory only. Keep the original gate outcome.
    return result


def _summary(row):
    observed, selected, missed = counts = [row[k] for k in ("observed", "selected", "missed")]
    if (not all(type(n) is int and 0 <= n <= 1_000_000 for n in counts)
            or not observed or observed < selected + missed
            or row["risk"] not in {"docs", "broad", "focused", "full"}):
        raise ValueError("Invalid shadow counts")
    shadow = dict(status="observed", risk=row["risk"], observed=observed,
                  selected=selected, missed=missed)
    keys = ("nonpasses", "uncertainties", "method_ms", "potential_saved_ms")
    if any(key in row for key in keys):
        failed, uncertain, total, saved = values = [row[key] for key in keys]
        if (not all(type(n) is int and 0 <= n <= 86_400_000 for n in values)
                or not missed <= failed <= selected + missed or saved > total
                or (saved and (failed or observed == selected))
                or (uncertain and row["risk"] != "full")
                or (row["risk"] == "full" and selected != observed)):
            raise ValueError("Inconsistent shadow measurement")
        shadow.update(zip(keys, values))
    return shadow


def hosted_gate(tier, env, gate):
    with tempfile.TemporaryDirectory(prefix="relay-shadow-") as tmp:
        path = Path(tmp) / "summary"
        code, data = gate(tier, {**env, "RELAY_SHADOW_REPORT": str(path)})
        shadow = {"status": "unavailable"}
        try:
            if code is not None and not path.is_symlink() and path.is_file() and path.stat().st_size <= 384:
                row = json.loads(path.read_bytes(), object_pairs_hook=_unique)
                shadow = _summary(row)
                if "nonpasses" in shadow and bool(code) != bool(shadow["nonpasses"]):
                    shadow = {"status": "unavailable"}
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return code, data, shadow

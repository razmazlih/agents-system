"""Observe existing full lanes without running the suite a second time."""

import json
from pathlib import Path
import tempfile
import unittest

from scripts.regression.engine import compare
from scripts.regression.inputs import snapshot
from scripts.regression.planner import choose
from scripts.regression.registry import index, registry
from scripts.regression.worker import TimedResult, manifest_for


def observe(lanes, names, destination):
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
    result = unittest.TextTestRunner(verbosity=2, resultclass=TimedResult).run(suite)
    if prediction and expected == result.records.keys() and state == snapshot("HEAD^1"):
        comparison = compare(prediction["selected"], result.records)
        data = {"observed": comparison["observed"], "selected": comparison["selected"],
                "missed": len(comparison["missed"]), "risk": prediction["risk"]}
        with Path(destination).open("x") as stream:
            json.dump(data, stream)
    return result


def hosted_gate(tier, env, gate):
    with tempfile.TemporaryDirectory(prefix="relay-shadow-") as tmp:
        path = Path(tmp) / "summary"
        code, data = gate(tier, {**env, "RELAY_SHADOW_REPORT": str(path)})
        shadow = {"status": "unavailable"}
        try:
            if not path.is_symlink() and path.is_file() and path.stat().st_size <= 256:
                row = json.loads(path.read_bytes())
                counts = [row[k] for k in ("observed", "selected", "missed")]
                if (all(type(n) is int and 0 <= n <= 1000000 for n in counts)
                        and counts[0] > 0 and counts[0] >= counts[1] + counts[2]
                        and row["risk"] in {"docs", "broad", "focused", "full"}):
                    shadow = dict(status="observed", risk=row["risk"], observed=counts[0],
                                  selected=counts[1], missed=counts[2])
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return code, data, shadow

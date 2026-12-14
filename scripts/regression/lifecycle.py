"""Read-only review hints. Neither selection nor acceptance consumes these results."""

import ast
from collections import Counter, defaultdict
from hashlib import sha256
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def recommend(registry, contract):
    """An import is a lead. Only paired broken and repaired controls establish coverage."""
    if not contract or not contract.strip():
        raise ValueError("Specify an affected contract")
    matches = sorted(name for name, item in registry.items() if contract in item["contracts"])
    return {
        "contract": contract,
        "inspect": matches,
        "protected": [name for name in matches if registry[name]["protected"]],
        "next": ("reproduce_with_existing_cases_then_strengthen_or_parameterize" if matches
                 else "check_indirect_coverage_then_add_a_missing_behavior"),
        "required_controls": ["fail_on_fault", "pass_on_repair", "independent_review"],
    }


def _fingerprint(node):
    return sha256(ast.dump(node).encode()).digest()


def _observations(method):
    """Retain polarity, call arguments and expected values. Keep source text private."""
    implementation = ordinary = False
    observations = set()
    for node in ast.walk(method):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            name = node.func.attr
            if name.startswith(("assert_called", "assert_not_called", "assert_any_call",
                                "assert_has_calls", "assert_awaited", "assert_not_awaited")):
                implementation = True
                continue
            if not name.startswith("assert"):
                continue
            operands = node.args
        elif isinstance(node, ast.Assert):
            operands = [node.test]
        else:
            continue
        ordinary = True
        # An equal expected constant alone says nothing about the behavior under test.
        if any(isinstance(part, ast.Call) for arg in operands for part in ast.walk(arg)):
            observations.add(_fingerprint(node))
    return implementation and not ordinary, observations


def _methods(root, relative):
    path = root / relative
    resolved = path.resolve()
    component_test = resolved.is_relative_to(root / "ops") and resolved.parent.name == "tests"
    if (path.suffix != ".py" or not (resolved.is_relative_to(root / "tests") or component_test)
            or not path.is_file() or path.stat().st_size > 1_048_576):
        return {}
    tree = ast.parse(path.read_bytes())
    return {(cls.name, method.name): method
            for cls in tree.body if isinstance(cls, ast.ClassDef)
            for method in cls.body if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _mean(record):
    runs, seconds = record.get("runs"), record.get("seconds")
    if (type(runs) is int and runs >= 2 and record.get("failures") == 0 and record.get("last") == "passed"
            and type(seconds) in (int, float) and math.isfinite(seconds) and seconds >= 0):
        return seconds / runs
    return None


def audit(registry, history, *, root=ROOT):
    """Index assertions once per file on demand. Never import or execute tests."""
    by_file = defaultdict(list)
    for name, entry in registry.items():
        by_file[entry["path"]].append(name)
    groups = defaultdict(list)
    implementation_only, unknown = [], []
    for path, names in sorted(by_file.items()):
        try:
            methods = _methods(root.resolve(), path)
        except (SyntaxError, OSError, ValueError, RuntimeError):
            methods = {}
        for name in sorted(names):
            method = methods.get(tuple(name.split(".")[-2:]))
            if method is None:
                unknown.append(name)
                continue
            mock_only, assertions = _observations(method)
            if mock_only:
                implementation_only.append(name)
            # Compare only in the same fixture class and environment. Ignore the test
            # name for the full-body comparison, keeping decorators and all constants.
            scope = (registry[name]["lane"], name.rpartition(".")[0])
            method.name = ""
            groups[scope, "identical_body", _fingerprint(method)].append(name)
            for signature in assertions:
                groups[scope, "shared_assertion", signature].append(name)

    matches = defaultdict(Counter)
    for (_, signal, _), names in groups.items():
        if len(names) > 1:
            matches[tuple(names)][signal] += 1
    overlaps = []
    for names, signals in sorted(matches.items()):
        protected = any(registry[name]["protected"] for name in names)
        means = {name: _mean(history.get(name, {})) for name in names}
        slower = []
        if not protected and "identical_body" in signals and None not in means.values():
            fastest = min(means.values())
            slower = [name for name in names if means[name] > fastest]
        overlaps.append({
            "cases": list(names), "signals": sorted(signals), "protected": protected,
            "shared_assertions": signals["shared_assertion"],
            "mean_seconds": means, "higher_cost_candidates": slower,
        })
    return {"overlaps": overlaps, "implementation_only_candidates": implementation_only,
            "unassessed": unknown}

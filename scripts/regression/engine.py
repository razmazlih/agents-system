"""Run development feedback, or compare a proposed selection with every offline case."""

from concurrent.futures import ThreadPoolExecutor
import math
import sqlite3
import subprocess
import sys
import time

from scripts.regression import worker
from scripts.regression.evidence import History, Session
from scripts.regression.inputs import snapshot
from scripts.regression.planner import choose
from scripts.regression.schedule import schedule
from scripts.regression.registry import external_inventory, index, registry
from scripts.validation_evidence import ROOT, gate_environment


def check_results(expected, code, result):
    records = result["results"]
    if type(records) is not dict or not expected or set(records) != set(expected):
        raise ValueError("Incomplete execution")
    for row in records.values():
        if (row["outcome"] not in {"passed", "failed", "skipped", "error"}
                or type(row["seconds"]) not in (int, float) or not math.isfinite(row["seconds"])
                or row["seconds"] < 0):
            raise ValueError("Invalid measurement")
    return code == 0 and all(row["outcome"] == "passed" for row in records.values())


def compare(selection, results):
    return {"observed": len(results), "selected": len(set(selection) & results.keys()),
            "missed": sorted(k for k, row in results.items()
                             if k not in selection and row["outcome"] != "passed")}


def run(mode="run", base="HEAD", *, session=None, contract=None):
    """Trusted caller chooses the base, never accepts IDs, external receipts or an approval."""
    session = session or Session()
    try:
        return _measure(mode, base, session, contract)
    except BaseException:
        session.clear()
        raise


def _measure(mode, base, session, contract):
    start = time.monotonic()
    state = snapshot(base)
    identity = (state.tree, state.head, state.environment)
    if session.catalog and session.catalog[0] == identity:
        _, manifest, graph, entries = session.catalog
    else:
        # Discovery runs in a separate interpreter while the supervisor reads ASTs.
        with ThreadPoolExecutor(max_workers=1) as executor:
            task = executor.submit(worker.discover)
            try:
                graph = index(state.files)
            except Exception:
                graph = None
            manifest = task.result()
        entries = None
    offline = {name for name, lane in manifest.items() if lane != "container"}
    try:
        if graph is None:
            raise ValueError("Unable to build dependency graph")
        if entries is None:
            entries = registry(graph, manifest)
        session.catalog = identity, manifest, graph, entries
        report = choose(state.changed, entries, graph, state.files, force=mode == "full")
    except Exception as error:
        if mode in {"registry", "audit", "incident"}:
            raise
        report = {"risk": "full", "selected": dict.fromkeys(sorted(offline), "planner_fallback"),
                  "excluded": {}, "uncertainty": [type(error).__name__], "reasons": ["planner_failure"],
                  "delivery": "blocked", "evaluation": {"level": "review"}}
        entries = {}
    try:
        history = History()
        stats = history.read()
        report["history"] = "available"
    except (OSError, ValueError, sqlite3.Error):
        stats = {}
        report["history"] = "unavailable"
    if mode == "registry":
        return {"registry": entries, "external": external_inventory(state.files),
                "history": {k: v for k, v in stats.items() if k in entries}}
    if mode in {"audit", "incident"}:
        from scripts.regression.lifecycle import audit, recommend
        if mode == "audit":
            return audit(entries, stats)
        report["regression"] = recommend(entries, contract)
    selection = report["selected"]
    # Historical failures can add tests, never take tests away.
    for name in sorted(offline - selection.keys()):
        if name in stats and stats[name]["last"] != "passed":
            selection[name] = "previous_nonpass"
            report["excluded"].pop(name, None)
    if not selection or not selection.keys() <= offline:
        raise ValueError("Invalid scope")
    reuse = (session.reusable(state, entries, selection) if mode == "run"
             and report["risk"] in ("docs", "focused") and report["history"] == "available" else {})
    for name in list(reuse):
        if stats.get(name, {}).get("last") != "passed":
            reuse.pop(name)
    report["estimated_test_seconds"] = round(sum(
        stats[k]["seconds"] / stats[k]["runs"] for k in selection if k in stats and k not in reuse
        and type(stats[k]["seconds"]) in (float, int) and type(stats[k]["runs"]) is int and stats[k]["runs"] > 0
    ), 3) or None
    report["unmeasured"] = len(selection.keys() - stats.keys())
    report.update(status="blocked" if report["delivery"] == "blocked" else "planned",
                  commit=state.head, base=state.base, tree=state.tree,
                  environment=state.environment, reusable=sorted(reuse), results={},
                  seconds=round(time.monotonic() - start, 3))
    if mode in {"plan", "incident"}:
        return report
    guard = subprocess.run([sys.executable, "-E", "-s", "-B", "-m", "scripts.check_validation_inputs"],
                           cwd=ROOT, env=gate_environment(), stdout=subprocess.DEVNULL, timeout=30)
    if guard.returncode:
        raise ValueError("Private path guard failed")
    results = report["results"]
    results.update(reuse)
    pending = (offline if mode == "shadow" else set(selection)) - reuse.keys()
    first = None
    passed = True
    while pending:
        # A focused failure widens once without re-running any completed case.
        integration = any(manifest[k] == "integration" for k in pending)
        groups = {}
        for name in sorted(pending):
            groups.setdefault(name.rsplit(".", 2)[0], []).append(name)
        order, = schedule(groups, stats, workers=1, setup=0, risk=report["risk"])
        code, batch = worker.invoke([name for group in order for name in groups[group]], integration)
        ok = check_results(pending, code, batch)
        first = first or batch["first"]
        results.update(batch["results"])
        passed &= ok
        pending = set()
        if not ok:
            session.passes.clear()
            if set(results) != offline and mode == "run":
                pending = offline - results.keys()
                report["expanded"] = "nonpass"
                for name in sorted(pending):
                    selection[name] = "expanded_after_nonpass"
                    report["excluded"].pop(name, None)
    if snapshot(base) != state:
        session.passes.clear()
        raise ValueError("Revision, checkout or environment changed during run")
    if mode == "shadow":
        report["shadow"] = compare(selection, results)
    if report["history"] == "available":
        try:
            history.record(state, results)
        except (OSError, ValueError, sqlite3.Error):
            report["history"] = "write_failed"
    if not passed or report["history"] != "available" or report["risk"] == "full":
        session.passes.clear()
    elif mode in {"run", "shadow"}:
        session.remember(state, entries, results)
    # A passing fallback proves the full suite ran. It cannot clear a failed planner.
    status = "blocked" if report["delivery"] == "blocked" else "passed"
    if not passed:
        status = "failed"
    report.update(status=status, seconds=round(time.monotonic() - start, 3),
                  first_feedback_seconds=round(first - start, 3) if first else None,
                  executed=len(results) - len(reuse))
    if not passed or "planner_failure" in report["reasons"]:
        report["delivery"] = "blocked"
    report["decision"] = ("stop" if report["delivery"] == "blocked" else "submit_for_independent_gates")
    return report

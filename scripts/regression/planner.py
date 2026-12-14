"""Advisory impact analysis. The execution entry point derives inputs from Git itself."""

from scripts.regression.inputs import snapshot
from scripts.regression.registry import CRITICAL, index, registry


def choose(changed, entries, graph, files, *, force=False):
    from scripts.regression.evaluation import evaluation_plan

    reasons, selected, excluded, uncertainty = [], {}, {}, []
    changed = set(changed)
    docs = {p for p in changed if p.endswith((".md", ".rst")) and p != "AGENTS.md"
            and (p.startswith("docs/") or "/" not in p)}
    sources = changed - docs
    if force:
        reasons.append("explicit_full")
    if not changed:
        uncertainty.append("no_change_baseline")
    if any(CRITICAL.search(p) for p in sources):
        reasons.append("protected_boundary")
    if any(p not in files or not p.endswith(".py") or p.endswith("/__init__.py") for p in sources):
        uncertainty.append("deleted_or_non_python_input")
    if graph.uncertain & changed:
        uncertainty.append("dynamic_or_unreadable_source")

    mapped, impacted = set(), set(changed)
    for name, record in entries.items():
        matches = changed.intersection(record["dependencies"])
        if matches:
            if record["lane"] != "container":
                mapped.update(matches)
            if record["path"] in sources and record["confidence"] != "static":
                uncertainty.append("incomplete_dependency_path")
            if record["lane"] != "container":
                selected[name] = "changed_test" if record["path"] in matches else "dependency:" + min(matches)
    if sources - mapped or (sources and not selected):
        uncertainty.append("missing_offline_coverage")
    if docs:
        for name, record in entries.items():
            if record["path"] == "tests/test_validation_inputs.py":
                selected[name] = "documentation_input_guard"
        if not selected:
            uncertainty.append("missing_documentation_guard")

    # A changed low-level module may reach a protected runtime through adapters.
    # Preserve all reachable dependents even when their own files were untouched.
    reverse = {}
    for path, deps in graph.edges.items():
        for dep in deps:
            reverse.setdefault(dep, set()).add(path)
    pending = list(changed)
    while pending:
        for path in reverse.get(pending.pop(), ()):
            if path not in impacted:
                impacted.add(path)
                pending.append(path)
    if any(not p.startswith("tests/") for p in sources):
        # Tests with dynamically selected import targets cannot prove disjointness.
        for test_id, record in entries.items():
            if record["path"] in graph.dynamic_imports and record["lane"] != "container":
                selected.setdefault(test_id, "opaque_test")
    if sources and graph.uncertain & impacted:
        # Include every opaque reader as well as transitive consumers. Changes to
        # the dynamic loader itself or an unmapped module still require all lanes.
        for test_id, record in entries.items():
            if record["lane"] != "container" and record["confidence"] != "static":
                selected.setdefault(test_id, "dynamic_consumer")
    if sources and any(CRITICAL.search(path) for path in impacted if not path.startswith(("tests/", "scripts/"))):
        # Keep denial, integrity and acceptance controls across subsystems.
        for test_id, record in entries.items():
            if record["lane"] != "container" and record["protected"]:
                selected.setdefault(test_id, "protected_consumer_control")
    if reasons or uncertainty:
        risk = "full"
    elif not sources:
        risk = "docs"
    else:
        risk = "broad" if impacted - changed - {entries[k]["path"] for k in selected} else "focused"
    for name, record in entries.items():
        if record["lane"] == "container":
            excluded[name] = "separate_required_oci_gate"
        elif risk == "full":
            selected.setdefault(name, "full_validation")
        elif name not in selected:
            excluded[name] = "outside_static_impact" if sources else "documentation_only"
    return {
        "risk": risk, "changed": sorted(changed), "reasons": reasons or [risk + "_impact"],
        "uncertainty": sorted(set(uncertainty)), "selected": selected, "excluded": excluded,
        "expand_on": ["failure", "skip", "incomplete_execution", "invalid_inputs", "changed_snapshot"],
        "contracts": sorted({s for k in selected for s in entries[k]["contracts"]}),
        "evaluation": evaluation_plan(sorted(changed), impacted=sorted(impacted - changed) if sources else []),
        "required_ci": ["host", "unit", "integration", "browser", "container", "oci"],
        "independent_review": bool(reasons or uncertainty or any(p.startswith("tests/") for p in sources)),
        "delivery": "independent_gates_required",
    }


def plan(changed):
    """What-if API for incident analysis. Cannot supply selections to the runner."""
    from scripts.regression.worker import discover
    files = snapshot("HEAD").files
    graph = index(files)
    return choose(changed, registry(graph, discover()), graph, files)

"""Plan optional model work. Never run inference or confer release authority."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re


def evaluation_plan(changed: list[str], *, impacted=()) -> dict:
    """Map affected runtime components to the minimum useful *independent* observation."""
    policy = {
        "capability": ("agents/", "orchestration/engine", "orchestration/planning", "orchestration/roles",
                       "orchestration/engineering", "orchestration/candidate_loop", "orchestration/action_engine",
                       "orchestration/application", "orchestration/repository_agent", "orchestration/verification",
                       "orchestration/improvement_policy", "strategy_contract.py", "backend/conversation_runs"),
        "integration": ("models/routing", "models/gateway", "models/budget", "models/resources",
                        "models/tool_calls", "models/local_catalog", "models/hardware_policy", "models/settings",
                        "backend/strategy_routing", "backend/local_models", "orchestration/auto_routing",
                        "orchestration/strength", "orchestration/model_requirements", "orchestration/dynamic_workflow"),
        "smoke": ("models/providers", "models/desktop", "models/hardware", "backend/local_conversation",
                  "scripts/local_runtime", "scripts/verify_local"),
        "review": ("execution/", "models/", "orchestration/", "backend/", "memory/", "tools/",
                   "requirements", ".env.example", "scripts/config"),
    }
    checks = {
        "capability": "protected_relay_next_new_round",
        "integration": "fresh_local_diagnostic_and_route_accounting",
        "smoke": "pinned_local_transport_smoke",
        "review": "resolve_model_impact_before_spending",
        "software": "deterministic_only",
    }
    def domain(path):
        return next((key for key, prefixes in policy.items() if path.startswith(prefixes)), None)

    direct = {domain(path) for path in changed}
    level = next((key for key in policy if key in direct), "software")
    # Validation scripts may depend on one another through package imports.
    # Such paths alone cannot establish that deployed inference changed.
    controls_only = all(path.startswith(("tests/", "docs/", ".github/", "scripts/", "lab/", "ops/run_inspector/"))
                        or path.endswith((".md", ".rst")) for path in changed)
    # The runtime import graph joins most providers to the engine. A transport
    # edit still needs a transport probe first. A changed, unclassified adapter
    # reaching a model boundary requires a real integration observation.
    indirect = {domain(path) for path in impacted if not path.startswith(("tests/", "scripts/", "docs/"))}
    if level in {"review", "software"} and not controls_only:
        if indirect.intersection({"integration", "capability", "smoke"}):
            level = "integration"
        elif "review" in indirect:
            level = "review"
    reviewer = any(path.startswith(("scripts/accept_", "scripts/relay_next_", "scripts/fresh_",
                                    "scripts/intelligence_", "scripts/regression/", "lab/", ".github/"))
                   for path in changed)
    return {
        "level": level,
        "reasons": [checks[level]],
        "independent_review": reviewer or level != "software",
        "model_evidence": "not_required" if level == "software" else "pending_independent_review",
        "fresh_tasks": level in {"integration", "capability"},
        "allow_live_dispatch": False,
        "quality_qualified": False,
    }


def verified_diagnostic(report, *, revision, runtime, plan, model, weights):
    """Recompute the cost of a sealed candidate diagnostic. Never credit it as acceptance."""
    from scripts import fresh_evaluation as fresh, intelligence_eval as evaluator

    invalid = ValueError("A complete, matching evaluator-owned diagnostic is required")
    if not (re.fullmatch(r"[a-f0-9]{40}", revision)
            and all(re.fullmatch(r"[a-f0-9]{64}", pin) for pin in (runtime, plan, weights))
            and report["candidate_head"] == revision and report["candidate_tracked_dirty"] is False
            and report["candidate_runtime_sha256"] == runtime and report["plan_sha256"] == plan
            and report["evaluation_kind"] == "diagnostic" and report["developer_exposed"] is True
            and report["model"] == model and report["model_digest"].removeprefix("sha256:") == weights
            and set(report["arms"]) == {"after"} and set(report["arms"]["after"]) == {"private"}):
        raise invalid
    trial = report["arms"]["after"]["private"]
    rows = trial["rows"]
    if not (trial["complete"] is True and isinstance(rows, list)
            and 1 <= len(rows) <= 100 and len(rows) == trial["planned"]
            and len({row["id"] for row in rows}) == len(rows)):
        raise invalid
    config = fresh.commitment(evaluator.trial_settings(model, "after", runtime))
    records = fresh.diagnostic_records(plan)
    if len(records) != len(rows):
        raise invalid
    now = datetime.now(timezone.utc)
    for row in rows:
        saved = records.get(plan[:16] + "." + row["id"])
        if not (saved and saved["kind"] == "diagnostic" and saved["revision"] == revision
                and saved["size"] == len(rows) and saved["plan_sha256"] == plan
                and saved["finished_at"] and timedelta(0) <= now - datetime.fromisoformat(
                    saved["finished_at"]) <= timedelta(hours=24)
                and saved["model"] == model and saved["config_sha256"] == config
                and saved["receipt_sha256"] == fresh.commitment(row)
                and saved["status"] in {"verified", "failed"} and not saved["used_for_change"]
                and row["correct"] is (saved["status"] == "verified")
                and (not row["correct"] or row["local_inference_confirmed"] is True)
                and row["model_digest"] == report["model_digest"]
                and row["calls"] == saved["attempts"]):
            raise invalid
    # Never accept saved summary fields, including a developer-edited pass count.
    summary = evaluator.summarize(rows)
    return {"quality_qualified": False, "scope": "developer_diagnostic", **summary}


def main():
    from scripts import intelligence_eval as evaluator

    parser = argparse.ArgumentParser(description="Review a sealed internal diagnostic for this clean checkout")
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--weights-sha256", required=True)
    args = parser.parse_args()
    if evaluator.git("status", "--porcelain"):
        parser.error("Review requires a clean checkout")
    try:
        if args.receipt.stat().st_size > 8 * 1024 * 1024:
            raise ValueError
        report = evaluator._strict_json(args.receipt.read_bytes())
        revision = evaluator.git("rev-parse", "HEAD")
        summary = verified_diagnostic(report, revision=revision,
                                      runtime=evaluator.runtime_digest(), plan=args.plan_sha256,
                                      model=args.model, weights=args.weights_sha256)
        if evaluator.git("rev-parse", "HEAD") != revision or evaluator.git("status", "--porcelain"):
            parser.error("Checkout changed during review")
    except (ValueError, TypeError, AttributeError, OSError, KeyError, RecursionError):
        parser.error("No matching diagnostic evidence. Preserve the original plan and review the evaluator ledger.")
    print(json.dumps(summary, sort_keys=True))
    return int(summary["correct"] != summary["total"])


if __name__ == "__main__":
    raise SystemExit(main())

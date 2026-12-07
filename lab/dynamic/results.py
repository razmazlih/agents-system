"""Outcome aggregation and paired comparisons for Dynamic Evaluation."""

from collections import Counter, defaultdict
from math import comb, sqrt
from statistics import mean, pstdev

from lab.propose import analyze_failures

SCORED = frozenset({"pass", "fail", "timeout", "budget", "error", "interrupted"})


def _wilson(successes, count):
    if not count:
        return None
    proportion = successes / count
    z = 1.96
    scale = 1 + z**2 / count
    center = proportion + z**2 / (2 * count)
    radius = z * sqrt(proportion * (1 - proportion) / count + z**2 / (4 * count**2))
    return [round(max(0, (center - radius) / scale), 6), round(min(1, (center + radius) / scale), 6)]


def _provider_usage(rows, missing, passed):
    observed = [row["provider_usage"] for row in rows if "provider_usage" in row]
    totals = {key: sum(usage.get(key, 0) for usage in observed)
              for key in ("measured_calls", "input_tokens", "output_tokens", "elapsed_ms", "duration_calls")}
    unknown = sum(row.get("provider_usage", {}).get(
        "unmeasured_calls", max(row["calls"], row.get("uncertain_calls", 0))) for row in rows)
    complete = not (unknown or missing)
    tokens = totals["input_tokens"] + totals["output_tokens"]
    return {**totals, "unmeasured_calls": unknown, "token_usage_complete": complete,
            "tokens_per_success": round(tokens / passed, 4) if complete and passed else None}


def metrics(rows, *, assigned=None):
    assigned = len(rows) if assigned is None else assigned
    if assigned < len(rows):
        raise ValueError("More observations than assigned cases")
    outcomes = Counter(row["outcome"] for row in rows)
    scored = sum(outcomes[key] for key in SCORED)
    passed = outcomes["pass"]
    costs = sum(row["cost_usd"] for row in rows)
    durations = [row["seconds"] for row in rows if row["outcome"] in SCORED]
    attempt_durations = [row["seconds"] for row in rows if row.get("reason") != "uncertain_execution"]
    timed = len(attempt_durations)
    attempt_seconds = sum(attempt_durations)
    tokens = sum(row["tokens"] for row in rows)
    missing = assigned - len(rows)
    by_dimension = defaultdict(list)
    for row in rows:
        if row["outcome"] in SCORED:
            for dimension in row["dimensions"]:
                by_dimension[dimension].append(row["dimensions"][dimension])
    executions = [row["execution"] for row in rows if "execution" in row]
    result = {
        "sample": len(rows), "scored": scored, "passed": passed, "outcomes": dict(outcomes),
        "success_rate": round(passed / scored, 6) if scored else None, "wilson_95": _wilson(passed, scored),
        "assigned": assigned, "missing": missing, "unscored": len(rows) - scored,
        "assigned_success_rate": round(passed / assigned, 6) if assigned else None,
        "scoring_coverage": round(scored / assigned, 6) if assigned else None,
        "partial": {key: {"mean": round(mean(values), 6), "n": len(values)}
                    for key, values in by_dimension.items()},
        "seconds": round(sum(durations), 4),
        "latency_std_seconds": round(pstdev(durations), 4) if durations else None,
        "calls": sum(row["calls"] for row in rows), "tokens": tokens,
        "cost_usd": round(costs, 8), "cost_per_success_usd": round(costs / passed, 8) if passed else None,
        "all_assigned_cost_per_success_usd": round(costs / passed, 8) if passed and not missing else None,
        "attempt_seconds_observed": round(attempt_seconds, 4), "timed_rows": timed,
        "attempt_seconds_per_success": round(attempt_seconds / passed, 4) if passed and timed == assigned else None,
        "charged_tokens_per_success": round(tokens / passed, 4) if passed and not missing else None,
        "provider_usage": _provider_usage(rows, missing, passed),
    }
    if executions:
        result["execution"] = {
            "observed": len(executions), "modes": dict(Counter(row["mode"] for row in executions)),
            "agents": sum(row["agents"] for row in executions),
            "retry_attempts": sum(row["retry_attempts"] for row in executions),
            "plan_revisions": sum(row["plan_revisions"] for row in executions),
            "estimated_token_rows": sum(row["estimated_tokens"] for row in executions),
        }
    return result


def summarize(rows, *, assignments=None):
    groups = {}
    coverage = assignments or {}
    for key in ("category", "difficulty", "lane"):
        values = defaultdict(list)
        for row in rows:
            values[row[key]].append(row)
        counts = coverage.get(key, {label: len(group) for label, group in values.items()})
        groups[key] = {label: metrics(values[label], assigned=count) for label, count in counts.items()}
    assigned = sum(coverage["family"].values()) if assignments is not None else None
    return {"overall": metrics(rows, assigned=assigned), "groups": groups,
            "blockers": dict(Counter(row["reason"] for row in rows if row["outcome"] in {"blocked", "undecidable"}))}


def diagnostics(rows, *, evidence):
    # Fixture results must never feed the real improvement loop.
    if evidence not in {"local_model", "protected_offline", "live_research"}:
        return None
    categories = {"artifact": "software", "structured": "answer", "live": "research"}
    normalized = []
    for row in rows:
        category = ("security" if row["family"] in {23, 26, 27} else
                    "retrieval" if row["family"] in {21, 22} else categories.get(row["lane"], "answer"))
        normalized.append({
            "id": row["id"], "category": category, "available": row["outcome"] not in {"blocked", "undecidable"},
            "correct": row["outcome"] == "pass", "status": row["outcome"], "error": row["reason"],
            "elapsed_ms": round(row["seconds"] * 1000),
        })
    return analyze_failures(normalized)


def _index_case_rows(rows, role):
    indexed = {}
    for row in rows:
        case_id = row["id"]
        if case_id in indexed:
            raise ValueError(f"Incomparable evaluation runs: duplicate {role} case ID")
        indexed[case_id] = row
    return indexed


def paired(before, after):
    for key in ("cohort", "oracle_commitment", "generator", "evaluator", "budget", "evidence", "constraints"):
        if before["inputs"][key] != after["inputs"][key]:
            raise ValueError(f"Incomparable evaluation runs: {key}")
    baseline = _index_case_rows(before["rows"], "baseline")
    candidate = _index_case_rows(after["rows"], "candidate")
    before_ids = before["inputs"].get("case_ids")
    after_ids = after["inputs"].get("case_ids")
    case_ids = before_ids if before_ids is not None else after_ids
    if case_ids is None:
        if baseline.keys() != candidate.keys():
            raise ValueError("Incomparable evaluation runs: case IDs")
        case_ids = list(baseline)
    if ((before_ids is not None and after_ids is not None and before_ids != after_ids)
            or len(set(case_ids)) != len(case_ids) or not set(case_ids).issuperset(baseline.keys() | candidate.keys())):
        raise ValueError("Incomparable evaluation runs: case IDs")
    regressions, gains = [], []
    assigned_regressions, assigned_gains, shared_blockers = [], [], []
    baseline_missing, candidate_missing = [], []
    paired_n = baseline_passed = candidate_passed = 0
    for key in case_ids:
        incumbent, new = baseline.get(key, {}), candidate.get(key, {})
        old_outcome, new_outcome = incumbent.get("outcome"), new.get("outcome")
        if old_outcome is None:
            baseline_missing.append(key)
        if new_outcome is None:
            candidate_missing.append(key)
        if old_outcome == "pass" and new_outcome != "pass":
            assigned_regressions.append(key)
        if old_outcome != "pass" and new_outcome == "pass":
            assigned_gains.append(key)
        if (old_outcome == new_outcome == "blocked" and incumbent.get("reason")
                and incumbent["reason"] == new.get("reason")):
            shared_blockers.append(key)
        if old_outcome not in SCORED or new_outcome not in SCORED:
            continue
        paired_n += 1
        baseline_passed += old_outcome == "pass"
        candidate_passed += new_outcome == "pass"
        if old_outcome == "pass" and new_outcome != "pass":
            regressions.append(key)
        if old_outcome != "pass" and new_outcome == "pass":
            gains.append(key)
    discordant = len(regressions) + len(gains)
    probability = (min(1.0, 2 * sum(comb(discordant, k) for k in range(min(len(regressions), len(gains)) + 1))
                       / 2**discordant) if discordant else 1.0)
    return {"paired": paired_n, "unpaired": len(case_ids) - paired_n, "regressions": regressions, "gains": gains,
            "baseline_paired_passed": baseline_passed, "candidate_paired_passed": candidate_passed,
            "exact_mcnemar_p": probability if paired_n else None,
            "assignment_comparison": {"assigned": len(case_ids), "regressions": assigned_regressions,
                                      "gains": assigned_gains, "shared_blockers": shared_blockers,
                                      "baseline_missing": baseline_missing, "candidate_missing": candidate_missing},
            "baseline": metrics(before["rows"], assigned=len(case_ids)),
            "candidate": metrics(after["rows"], assigned=len(case_ids)),
            "baseline_config": before["inputs"]["config"], "candidate_config": after["inputs"]["config"]}

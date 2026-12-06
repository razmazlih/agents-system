"""Bounded project performance summaries for the operator workspace."""

import json
import math
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request

from backend.schemas import Project
from security.ingress import writer


router = APIRouter(prefix="/api/projects", dependencies=[Depends(writer)])
SAMPLE = 24
WINDOW_SAMPLE = 100
THREADS = 24
# Project only scalar counters. Historical/corrupt usage cannot cause a transcript or
# an oversized stored value to be loaded into the dashboard.
COLUMNS = "status, created_at, CASE WHEN length(usage) <= 4096 THEN usage END AS usage"
ACTIVE = frozenset({"running", "queued"})
FAILURES = frozenset({
    "model_unavailable", "model_identity_unconfirmed", "budget_exhausted", "deadline", "attempt_limit",
    "verification_failed", "workflow_stalled", "invalid_plan", "denied", "model_error", "execution_failed",
    "broker_unavailable", "sandbox_unavailable", "sandbox_timeout", "review_expired", "dependency_approval_required",
})


def _number(value):
    return type(value) in (int, float) and 0 <= value <= 2**53 and math.isfinite(value)


def _object(value):
    try:
        entry = json.loads(value) if value else None
    except (ValueError, RecursionError):
        entry = None
    return entry if isinstance(entry, dict) else {}


def _counts(states):
    return {
        "completed": states["completed"], "failed": states["failed"], "cancelled": states["cancelled"],
        "interrupted": states["interrupted"], "active": sum(states[name] for name in ACTIVE),
    }


def _summarize(rows, *, truncated=False, conversation=False):
    states = Counter(row["status"] for row in rows)
    usage = [(row["status"], _object(row["usage"])) for row in rows]

    def measures(key, *, terminal=False, integers=False):
        return [v[key] for state, v in usage if _number(v.get(key))
                and (not integers or type(v[key]) is int)
                and (not terminal or state not in ACTIVE)]

    tokens = measures("total_tokens", integers=True)
    elapsed = measures("elapsed_ms", terminal=True)
    costs = measures("cost_usd")
    uncertain = measures("uncertain_calls", integers=True)
    calls = measures("calls", integers=True)
    decided = states["completed"] + states["failed"]
    dates, modes, failures = defaultdict(Counter), defaultdict(Counter), Counter()
    resumed = []
    for row in rows:
        try:
            date = datetime.fromisoformat(row["created_at"]).date().isoformat()
        except (ValueError, TypeError):
            date = None
        if date:
            dates[date][row["status"]] += 1
        if conversation:
            modes[row["mode"]][row["status"]] += 1
            if row["dispatches"] > 1:
                resumed.append(row)
            if row["status"] == "failed":
                code = _object(row["failure"]).get("code")
                if isinstance(code, str) and code in FAILURES:
                    failures[code] += 1
    return {
        "sampled": len(rows), **_counts(states), "truncated": truncated, "decided": decided,
        "completion_rate": states["completed"] / decided if decided else None,
        "usage_records": len(tokens), "total_tokens": sum(tokens) if tokens else None,
        "cost_records": len(costs), "cost_usd": round(math.fsum(costs), 8) if costs else None,
        "uncertain_records": len(uncertain), "uncertain_calls": sum(uncertain) if uncertain else None,
        "elapsed_records": len(elapsed), "median_elapsed_ms": median(elapsed) if elapsed else None,
        "model_call_records": len(calls), "model_calls": sum(calls) if calls else None,
        "by_day": [{"date": date, **_counts(counts)} for date, counts in sorted(dates.items())],
        "failure_codes": [{"code": code, "count": count}
                          for code, count in sorted(failures.items(), key=lambda item: (-item[1], item[0]))],
        "requested_modes": [{"mode": mode, "sampled": sum(counts.values()), **_counts(counts)}
                            for mode, counts in sorted(modes.items())],
        "manual_retries": sum(row["dispatches"] - 1 for row in resumed) if conversation else None,
        "resumed_runs": len(resumed) if conversation else None,
        "completed_after_resume": sum(row["status"] == "completed" for row in resumed) if conversation else None,
    }


def _sample(store, project, limit, bounds):
    field_bounds = "AND created_at >= ? AND created_at <= ?" if bounds else ""
    tasks = store._db.execute(
        f"""SELECT {COLUMNS} FROM tasks WHERE project=? {field_bounds}
            ORDER BY created_at DESC, rowid DESC LIMIT ?""",
        (project, *bounds, limit + 1)).fetchall()
    threads = store._db.execute(
        "SELECT id FROM conversations WHERE project=? ORDER BY created_at DESC, id DESC LIMIT ?",
        (project, THREADS + 1)).fetchall()
    sequences = []
    for thread in threads[:THREADS]:
        # The inner index walk caps work even for an inactive or long-lived thread.
        sequences.extend(row[0] for row in store._db.execute(
            f"""SELECT sequence FROM (
                    SELECT sequence, created_at FROM conversation_runs
                    WHERE conversation=? ORDER BY sequence DESC LIMIT ?
                ) WHERE 1=1 {field_bounds}""",
            (thread["id"], limit + 1, *bounds)))
    latest = sorted(sequences, reverse=True)[:limit]
    runs = []
    if latest:
        slots = ",".join("?" for _ in latest)
        runs = store._db.execute(
            f"""SELECT {COLUMNS}, mode, dispatches, CASE WHEN status='failed'
                AND length(error) <= 4096 THEN error END AS failure
                FROM conversation_runs WHERE sequence IN ({slots})""", latest).fetchall()
    return tasks, threads, sequences, runs


@router.get("/{project}/insights")
def insights(project: Project, request: Request, days: Annotated[Literal["7", "30", "90"] | None, Query()] = None):
    store = request.app.state.store
    limit = WINDOW_SAMPLE if days else SAMPLE
    window, bounds = None, ()
    if days:
        end = datetime.now(UTC)
        start = end - timedelta(days=int(days))
        bounds = start.isoformat(timespec="microseconds"), end.isoformat(timespec="microseconds")
        window = {"days": int(days), "from": bounds[0], "to": bounds[1]}
    with store._lock:
        store.conversations.project(project)
        tasks, threads, sequences, runs = _sample(store, project, limit, bounds)
    return {
        "project": project, "source": "local_workbench", "window": window,
        "sample_limit": limit, "conversation_thread_limit": THREADS,
        "threads_sampled": min(len(threads), THREADS), "more_threads": len(threads) > THREADS,
        "tasks": _summarize(tasks[:limit], truncated=len(tasks) > limit),
        "conversation_runs": _summarize(runs, truncated=len(sequences) > limit, conversation=True),
    }

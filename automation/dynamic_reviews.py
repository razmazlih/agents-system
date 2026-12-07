"""Web service reader for the lab's read-only Dynamic Evaluation projection."""

import json
import math
import os
from pathlib import Path
import re
import stat

from .triggers import instant

from strategy_contract import DynamicStrategy, EVALUATION_MODES

MAX_BYTES = 196_608
MAX_RUNS = 12
_ID = r"[a-f0-9]{32}"
_CODE = r"[A-Za-z0-9_-]{1,64}"


def _match(value, pattern):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def _count(value):
    return type(value) is int and 0 <= value <= 10_000_000


def _number(value, maximum):
    return type(value) in (int, float) and 0 <= value <= maximum and math.isfinite(value)


def _score(row):
    counts = {"passed", "scored", "sample"}
    if (type(row) is not dict or not counts <= row.keys() or row.keys() - (counts | {"assigned"})
            or not all(_count(value) for value in row.values())
            or not 0 <= row["passed"] <= row["scored"] <= row["sample"] <= row.get("assigned", row["sample"]) <= 300):
        raise ValueError("Invalid dynamic score")


def _accounting(row, score):
    seconds = {"attempt_seconds_observed", "attempt_seconds_per_success", "charged_tokens_per_success"}
    if (type(row) is not dict or row.keys() != seconds | {"timed_rows", "provider_usage"}
            or not _count(row["timed_rows"]) or row["timed_rows"] > score["sample"]
            or not _number(row["attempt_seconds_observed"], 345_600)
            or any(row[key] is not None and not _number(row[key], 10_000_000)
                   for key in ("attempt_seconds_per_success", "charged_tokens_per_success"))):
        raise ValueError("Invalid dynamic accounting")
    usage = row["provider_usage"]
    counters = {"measured_calls", "unmeasured_calls", "input_tokens", "output_tokens", "duration_calls"}
    if (type(usage) is not dict or usage.keys() != counters | {"elapsed_ms", "token_usage_complete", "tokens_per_success"}
            or not all(_count(usage[key]) for key in counters)
            or type(usage["token_usage_complete"]) is not bool
            or not _number(usage["elapsed_ms"], 345_600_000)
            or usage["tokens_per_success"] is not None and not _number(usage["tokens_per_success"], 20_000_000)):
        raise ValueError("Invalid provider measurements")


def _run(run):
    fields = {"id", "profile", "evidence", "state", "seed", "revision", "model", "mode", "timestamp",
              "overall", "groups", "seconds", "calls", "tokens", "cost_usd", "issues", "paired"}
    if (type(run) is not dict or not fields <= run.keys()
            or run.keys() - (fields | {"proposal", "limits", "revision_dirty", "accounting"})
            or "proposal" in run and (run["mode"] != "dynamic" or not _match(run["proposal"], _ID))
            or not _match(run["id"], _ID) or not _match(run["seed"], _CODE)
            or not _match(run["revision"], r"[a-f0-9]{40}")
            or run["profile"] not in {"pr", "quick", "standard", "deep", "release"}
            or run["evidence"] not in {"evaluator_controls", "local_model"}
            or run["state"] not in {"finished", "paused", "identity_changed", "interrupted", "running"}
            or not _match(run["mode"], _CODE)
            or run["model"] is not None and not _match(run["model"], r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")
            or type(run["timestamp"]) is not str or len(run["timestamp"]) > 40
            or not _number(run["seconds"], 86_400) or not _number(run["cost_usd"], 0)
            or not _count(run["calls"]) or not _count(run["tokens"])):
        raise ValueError("Invalid dynamic run summary")
    instant(run["timestamp"])
    _score(run["overall"])
    if "accounting" in run:
        _accounting(run["accounting"], run["overall"])
    if "revision_dirty" in run and run["revision_dirty"] is not None and type(run["revision_dirty"]) is not bool:
        raise ValueError("Invalid revision status")
    if "limits" in run:
        limits = run["limits"]
        caps = {"seconds": 28_800, "case_seconds": 300, "tokens": 10_000_000, "case_tokens": 96_000,
                "parallel": 4, "cost_usd": 0}
        if (type(limits) is not dict or limits.keys() != caps.keys()
                or any(not _count(limits[key]) or not int(cap > 0) <= limits[key] <= cap
                       for key, cap in caps.items())):
            raise ValueError("Invalid dynamic run budget")
    groups = run["groups"]
    if type(groups) is not dict or groups.keys() - {"category", "difficulty", "lane"}:
        raise ValueError("Invalid dynamic groups")
    for group in groups.values():
        if type(group) is not dict or len(group) > 12:
            raise ValueError("Invalid dynamic group")
        for key, score in group.items():
            if not _match(key, _CODE):
                raise ValueError("Invalid dynamic group name")
            _score(score)
    if type(run["issues"]) is not list or len(run["issues"]) > 20:
        raise ValueError("Invalid dynamic run issues")
    for issue in run["issues"]:
        if (type(issue) is not dict or set(issue) != {"id", "family", "slug", "outcome", "reason"}
                or not _match(issue["id"], r"d[0-9]{2,4}-[a-f0-9]{20}") or not _count(issue["family"])
                or not _match(issue["slug"], _CODE) or not _match(issue["reason"], _CODE)
                or issue["outcome"] not in {"fail", "error", "timeout", "budget", "interrupted", "blocked", "undecidable"}):
            raise ValueError("Invalid dynamic issue")
    pair = run["paired"]
    if pair is not None:
        _pair(pair, run["overall"])


def _pair(pair, overall):
    fields = {"before", "count", "regressions", "gains"}
    if (type(pair) is not dict or not fields <= pair.keys() or pair.keys() - (fields | {"matched", "assignments"})
            or not _match(pair["before"], _ID)
            or not all(_count(pair[key]) for key in ("count", "regressions", "gains"))
            or not pair["regressions"] + pair["gains"] <= pair["count"] <= overall["scored"]):
        raise ValueError("Invalid dynamic comparison")
    assigned = overall.get("assigned", overall["sample"])
    if "assignments" in pair:
        assignments = pair["assignments"]
        if (type(assignments) is not dict or assignments.keys() != {
                "assigned", "regressions", "gains", "shared_blockers", "baseline_missing", "candidate_missing"}
                or not all(_count(value) and value <= assigned for value in assignments.values())
                or assignments["assigned"] != assigned
                or assignments["regressions"] + assignments["gains"] + assignments["shared_blockers"] > assigned):
            raise ValueError("Invalid assignment comparison")
    if "matched" not in pair:
        return
    matched = pair["matched"]
    counters = {"unpaired", "baseline_paired_passed", "candidate_paired_passed"}
    if (type(matched) is not dict or matched.keys() != counters | {"exact_mcnemar_p", "host_metadata_match"}
            or not all(_count(matched[key]) for key in counters)
            or not pair["count"] + matched["unpaired"] == assigned
            or not pair["regressions"] <= matched["baseline_paired_passed"] <= pair["count"]
            or not pair["gains"] <= matched["candidate_paired_passed"] <= min(pair["count"], overall["passed"])
            or matched["baseline_paired_passed"] + pair["gains"] > pair["count"]
            or matched["candidate_paired_passed"] - matched["baseline_paired_passed"] != pair["gains"] - pair["regressions"]
            or (not _number(matched["exact_mcnemar_p"], 1) if pair["count"] else matched["exact_mcnemar_p"] is not None)
            or matched["host_metadata_match"] is not None and type(matched["host_metadata_match"]) is not bool):
        raise ValueError("Invalid matched dynamic comparison")


def _strategy(candidate):
    fields = {"id", "digest", "source", "settings", "trials"}
    if (type(candidate) is not dict or candidate.keys() != fields or not _match(candidate["id"], _ID)
            or not _match(candidate["digest"], r"[a-f0-9]{64}")
            or candidate["source"] not in ("local_adviser", "graded_signals", "operator")
            or type(candidate["trials"]) is not list or len(candidate["trials"]) > 3):
        raise ValueError("Invalid strategy proposal summary")
    DynamicStrategy.from_data(candidate["settings"])
    for trial in candidate["trials"]:
        comparisons = {"development", "fresh", "regressions"}
        if (type(trial) is not dict or trial.keys() != {
            "id", "state", "reason", "baseline", "model", "revision", "comparisons",
        } or not _match(trial["id"], _ID) or not _match(trial["revision"], r"[a-f0-9]{40}")
                or trial["baseline"] not in EVALUATION_MODES
                or not _match(trial["model"], r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")
                or trial["state"] not in ("running", "interrupted", "blocked", "rejected", "inconclusive", "reviewable")
                or trial["reason"] is not None and not _match(trial["reason"], _CODE)
                or type(trial["comparisons"]) is not dict
                or trial["comparisons"].keys() not in (set(), comparisons)):
            raise ValueError("Invalid strategy experiment summary")
        for record in trial["comparisons"].values():
            totals = ("paired", "gains", "regressions")
            if (type(record) is not dict or record.keys() != {*totals, "baseline", "candidate"}
                    or not all(_count(record[key]) for key in totals)
                    or not record["gains"] + record["regressions"] <= record["paired"] <= 300):
                raise ValueError("Invalid strategy comparison summary")
            _score(record["baseline"])
            _score(record["candidate"])


def validate(document):
    if (type(document) is not dict or not {"version", "runs"} <= document.keys()
            or document.keys() - {"version", "runs", "strategies"}
            or type(document["version"]) is not int or document["version"] != 1
            or type(document["runs"]) is not list or len(document["runs"]) > MAX_RUNS):
        raise ValueError("Invalid dynamic evaluation projection")
    strategies = document.get("strategies", [])
    if type(strategies) is not list or len(strategies) > MAX_RUNS:
        raise ValueError("Invalid strategy summary list")
    for candidate in strategies:
        _strategy(candidate)
    for run in document["runs"]:
        _run(run)
    return document

def read_dynamic(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("Use an absolute dynamic review file path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES
                or info.st_mode & 0o027):
            raise PermissionError("Dynamic review requires a private regular file")
        data = file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Dynamic review exceeds byte limit")
    return validate(json.loads(data))

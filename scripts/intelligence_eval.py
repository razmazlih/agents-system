"""Grade one arm on an external, fresh set of multilingual synthetic tasks."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
if not __package__ and __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
CASES = ROOT / "scripts/fixtures/intelligence-dev.json"
TRIAL = ROOT / "scripts/intelligence_trial.py"
BASE = "902ca67f5ea4dc973df95e6f7cd3074372d3959c"
NUMBER = r"[+-]?\d{1,32}(?:[./]\d{1,32})?"


def _strict_json(data):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return dict(pairs)

    def finite(token):
        value = float(token)
        try:
            if math.isfinite(value) and Decimal(token) == Decimal(str(value)):
                return value
        except InvalidOperation:
            pass
        # A rounded or underflowed oracle could give the wrong answer credit.
        raise ValueError("Non-finite or imprecise JSON number")

    return json.loads(data, object_pairs_hook=unique, parse_constant=finite, parse_float=finite)


def _number(value):
    # Treat a JSON decimal as written, not as its binary floating-point ratio.
    if type(value) is float and math.isfinite(value):
        return Fraction(str(value))
    if type(value) in (int, str) and re.fullmatch(NUMBER, str(value)):
        try:
            return Fraction(value)
        except (ValueError, ZeroDivisionError):
            pass
    raise ValueError("Invalid numeric grade. Supply a finite number or a fraction with nonzero denominator.")


def _equation(expression):
    try:
        if isinstance(expression, str) and expression.strip():
            compiled = re.compile(expression, re.I)
            if not compiled.groups and not compiled.fullmatch(""):
                return re.compile(rf"(?:{expression})\s*(?:=|equals|is)\s*({NUMBER})[.!]?", re.I)
    except (re.error, ValueError, OverflowError, RecursionError):
        pass
    raise ValueError("Invalid calculation grade. Use a nonempty expression without capture groups.")


def _validate_grade(grade):
    if not isinstance(grade, dict) or len(grade) != 1:
        raise ValueError("Expected exactly one evaluation grade")
    kind, expected = next(iter(grade.items()))
    if kind in ("exact", "one_of"):
        choices = [expected] if kind == "exact" else expected
        if not isinstance(choices, list) or not choices or not all(
            isinstance(item, str) and item.strip() for item in choices
        ):
            raise ValueError("Invalid text grade. Use one nonblank string for exact or a list of strings for one_of.")
    elif kind == "number":
        _number(expected)
    elif kind == "calculation":
        if not isinstance(expected, dict) or set(expected) != {"expression", "value"}:
            raise ValueError("A calculation grade needs an expression and a numeric value")
        _number(expected["value"])
        _equation(expected["expression"])
    elif kind == "json":
        try:
            if json.loads(json.dumps(expected, allow_nan=False)) != expected:
                raise ValueError("Invalid JSON type")
        except (TypeError, ValueError, RecursionError):
            raise ValueError("Invalid JSON grade") from None
    else:
        raise ValueError("Unknown evaluation grade")


def score(answer, grade):
    if not isinstance(answer, str) or not answer.strip():
        return False
    try:
        _validate_grade(grade)
    except ValueError:
        return False
    text = answer.strip()
    kind, expected = next(iter(grade.items()))
    if kind == "json":
        try:
            value = _strict_json(text)
        except (ValueError, RecursionError):
            return False
        # Python equates JSON true and 1. Preserve JSON types when comparing.
        return json.dumps(value, sort_keys=True) == json.dumps(expected, sort_keys=True)
    if kind == "number":
        try:
            return _number(text) == _number(expected)
        except ValueError:
            return False
    if kind == "calculation":
        # No single-value format requested. Accept the answer alone or a single
        # correct equation / short declarative conclusion (no alternate result).
        for pattern in (re.compile(rf"({NUMBER})[.!]?"),
                        re.compile(rf"(?:the (?:answer|result) is|התוצאה היא|התשובה היא)\s+({NUMBER})[.!]?", re.I),
                        _equation(expected["expression"])):
            match = pattern.fullmatch(text)
            if match:
                return score(match.group(1), {"number": expected["value"]})
        return False
    choices = expected if kind == "one_of" else [expected]
    return text.casefold() in {item.casefold() for item in choices}


def load_cases(path):
    try:
        rows = _strict_json(path.read_bytes())
    except (ValueError, RecursionError):
        raise ValueError("Invalid evaluation JSON. Use unique keys and finite, losslessly represented numbers.") from None
    validate_cases(rows)
    return rows


def validate_cases(rows):
    """Check the complete cohort before any task can be reserved or sent."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("Choose between one and 100 tasks in each cohort")
    keys = set()
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str) or row["id"] in keys
                or not isinstance(row.get("family"), str) or not isinstance(row.get("prompts"), list)
                or not 1 <= len(row["prompts"]) <= 3
                or not all(isinstance(p, str) and p.strip() and len(p) <= 4000 for p in row["prompts"])):
            raise ValueError("Invalid or duplicate evaluation task")
        _validate_grade(row.get("grade"))
        keys.add(row["id"])
        notes = row.get("notes", [])
        if not isinstance(notes, list) or len(notes) > 6 or not all(
            isinstance(n, dict) and set(n) == {"title", "content", "eligible"} and type(n["eligible"]) is bool
            and isinstance(n["title"], str) and 0 < len(n["title"]) <= 160
            and isinstance(n["content"], str) and 0 < len(n["content"]) <= 2000 for n in notes
        ):
            raise ValueError("Invalid synthetic note fixture")


def cohort_paths(holdout, regression, selected=None):
    paths = {"dev": CASES}
    seen = {hashlib.sha256(CASES.read_bytes()).digest()}
    for name, path in (("private", holdout), ("regression", regression)):
        if path is None:
            continue
        if path.resolve().is_relative_to(ROOT):
            raise ValueError("Keep evaluator-owned cohorts outside the repository")
        fingerprint = hashlib.sha256(path.read_bytes()).digest()
        if fingerprint in seen:
            raise ValueError("Use distinct cohorts for private acceptance and regression")
        seen.add(fingerprint)
        paths[name] = path
    if selected is None:
        return paths
    if len(set(selected)) != len(selected) or not set(selected).issubset(paths):
        raise ValueError("Choose distinct available cohorts with their matching external fixture files")
    return {name: paths[name] for name in selected}


def _count(rows, field):
    counts = [row.get(field) for row in rows]
    return sum(counts) if all(type(n) is int and n >= 0 for n in counts) else None


def describe(rows):
    timed = [row for row in rows if row["seconds"] is not None]
    first = [row["ttft_seconds"] for row in timed if row["ttft_seconds"] is not None]
    correct = sum(row["correct"] for row in rows)
    totals = {field: _count(rows, field)
              for field in ("input_tokens", "output_tokens", "calls", "uncertain_calls", "tool_calls")}
    tokens = (totals["input_tokens"], totals["output_tokens"])
    return {"total": len(rows), "correct": correct,
            "calls_per_strict_success": round(totals["calls"] / correct, 3)
            if correct and totals["calls"] is not None else None,
            "accounted_tokens_per_strict_success": round(sum(tokens) / correct, 3)
            if correct and None not in tokens else None,
            "task_seconds_per_strict_success": round(sum(row["seconds"] for row in timed) / correct, 3)
            if correct and len(timed) == len(rows) else None,
            "node_retries": sum(row["node_retries"] for row in rows),
            "plan_fallbacks": sum(row["plan_fallbacks"] for row in rows),
            "final_turn_modes": dict(Counter(row["mode"] or "unplanned" for row in rows)),
            "errors": sum(bool(row["error"]) for row in rows), "ttft_observed": len(first),
            "median_ttft_seconds": round(median(first), 3) if first else None,
            "median_seconds": round(median(row["seconds"] for row in timed), 3) if timed else None,
            "p95_seconds": sorted(row["seconds"] for row in timed)[math.ceil(.95 * len(timed)) - 1] if timed else None,
            **totals}


def aggregate(case, trial):
    turns = trial["turns"]
    last = turns[-1]
    complete = len(turns) == len(case["prompts"]) and all(not t["error"] for t in turns)
    return {"provider_samples_ms": [item for t in turns for item in t.get("provider_samples", []) if item],
            "dispatch_samples_ms": [item for t in turns for item in t.get("dispatch_samples_ms", [])],
            "id": case["id"], "family": case["family"], "correct": complete and score(last["answer"], case["grade"]),
            "error": last["error"], "residency": trial["residency"], "model_digest": trial["digest"],
            "observed_models": [name for turn in turns for name in turn.get("observed_models", ())],
            "available_ram_mib": trial.get("available_ram_mib"), "thermal": trial.get("thermal"),
            "memory_pressure": trial.get("memory_pressure"), "power": trial.get("power"),
            "first_turn_load_seconds": turns[0].get("load_seconds"),
            "node_retries": sum(t.get("node_retries", 0) for t in turns),
            "plan_fallbacks": sum(t.get("plan_fallbacks", 0) for t in turns),
            "mode": last["mode"], "estimated": any(t["estimated"] for t in turns),
            "seconds": round(sum(t["seconds"] for t in turns), 4),
            "ttft_seconds": round(last["ttft"], 4) if last["ttft"] is not None else None,
            "ttft_source": last["ttft_source"], "uncertain_calls": _count(turns, "uncertain_calls"),
            **{field: _count(turns, field) for field in ("input_tokens", "output_tokens", "calls", "tool_calls")}}


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()


def snapshot(revision, dest):
    with tempfile.TemporaryFile() as archive:
        subprocess.run(["git", "-C", str(ROOT), "archive", revision], stdout=archive, check=True)
        archive.seek(0)
        with tarfile.open(fileobj=archive) as files:
            files.extractall(dest, filter="data")


# The runtime sources used by this conversation benchmark. Protect the baseline
# from concurrent work and keep machine-local SQLite, credentials and settings out.
RUNTIME = ("agents", "automation", "backend", "execution", "integrations", "lab", "memory", "models",
           "monitoring", "orchestration", "security", "tools", "strategy_contract.py")
RUNTIME_SUFFIXES = {".py", ".sql", ".json", ".toml", ".yaml", ".yml"}


def candidate_snapshot(destination, revision):
    destination = Path(destination)
    snapshot(revision, destination)
    return runtime_digest(destination)


def runtime_digest(destination=None):
    """Recompute the same runtime commitment on later evaluator review."""
    names = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-c", "-o", "--exclude-standard",
                                     "-z", "--", *RUNTIME]).split(b"\0")
    paths = sorted({Path(os.fsdecode(raw)) for raw in names if raw})
    digest = hashlib.sha256()
    for path in paths:
        if path.suffix not in RUNTIME_SUFFIXES:
            continue
        current = ROOT / path
        if current.is_symlink():
            raise ValueError("Runtime symlinks are unsupported in the evaluation snapshot")
        if not current.exists():
            if destination is not None:
                (destination / path).unlink(missing_ok=True)
            continue
        content = current.read_bytes()
        if destination is not None:
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        digest.update(path.as_posix().encode() + b"\0" + hashlib.sha256(content).digest())
    return digest.hexdigest()


def trial_settings(model, arm, runtime):
    from scripts import fresh_evaluation as fresh
    from scripts.regression.inputs import environment_id

    return {"arm": arm, "model": model, "provider": "ollama", "environment": environment_id(),
            "runner_sha256": hashlib.sha256(TRIAL.read_bytes()).hexdigest(),
            "grades_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "policy_sha256": hashlib.sha256(Path(fresh.__file__).read_bytes()).hexdigest(),
            "candidate_runtime_sha256": runtime}


def run_arm(checkout, mode, model, cases, *, revision, plan_sha256, config, public_answers=False):
    from scripts import fresh_evaluation as fresh

    validate_cases(cases)
    tickets = fresh.reserve_diagnostics(cases, revision=revision, model=model, config=config,
                                        plan_sha256=plan_sha256)
    # One isolated worker per case. Never send criteria, sibling prompts or ledger details.
    env = {key: os.environ[key] for key in ("PATH", "TMPDIR", "LANG", "SYSTEMROOT") if key in os.environ}
    command = [sys.executable, "-I", str(TRIAL), mode, model]
    for ticket, case in zip(tickets, cases, strict=True):
        payload = json.dumps([{key: case[key] for key in ("prompts", "notes") if key in case}])
        ticket.expose(prompts=case["prompts"])
        try:
            child = subprocess.run(command, cwd=checkout, env=env, input=payload,
                                   capture_output=True, text=True, encoding="utf-8", timeout=300, check=True)
            trial = _strict_json(child.stdout)
            row = aggregate(case, trial)
        except KeyboardInterrupt:
            ticket.finish(status="interrupted", attempts=None, failure="worker_interrupted")
            raise
        except (subprocess.SubprocessError, OSError, ValueError, TypeError, KeyError, IndexError):
            ticket.finish(status="unverified", attempts=None, failure="worker_incomplete")
            raise RuntimeError("Trial stopped. Inspect the last recorded case and host preflight.") from None
        local = (row["calls"] == len(row["observed_models"]) and bool(row["observed_models"])
                 and re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", str(row["model_digest"])) is not None
                 and all(name == model for name in row["observed_models"])
                 and row["uncertain_calls"] == 0 and not row["estimated"])
        row["local_inference_confirmed"] = local
        if row["calls"] is None:
            row.update(correct=False, error=row["error"] or "missing_accounting")
        elif row["correct"] and not local:
            row.update(correct=False, error="missing_provenance")
        missing = "missing_accounting" if row["calls"] is None else (
            "missing_provenance" if row["error"] == "missing_provenance" else None)
        ticket.finish(status="unverified" if missing else "verified" if row["correct"] else "failed",
                      attempts=row["calls"], models=row["observed_models"],
                      failure=missing or (None if row["correct"] else "grade_failed"),
                      receipt_sha256=fresh.commitment(row))
        if public_answers:
            row["observed_answer"] = trial["turns"][-1]["answer"]
        yield row


def summarize(rows):
    result = describe(rows)
    result["by_residency"] = {state: describe(part) for state in ("cold", "warm")
                              if (part := [r for r in rows if r["residency"] == state])}
    result["by_family"] = {family: {"correct": sum(row["correct"] for row in rows if row["family"] == family),
                                    "total": count} for family, count in Counter(r["family"] for r in rows).items()}
    return result


def save(report, dest):
    with tempfile.NamedTemporaryFile(mode="w", dir=dest.parent, delete=False, encoding="utf-8") as stream:
        temp = Path(stream.name)
        try:
            json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            temp.replace(dest)
        finally:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5:7b")
    parser.add_argument("--baseline-ref", default=BASE)
    parser.add_argument("--arms", nargs="+", choices=("raw", "before", "after"), default=["after"])
    parser.add_argument("--cohorts", nargs="+", choices=("dev", "private", "regression"),
                        help="Live evaluation requires a single fresh private cohort")
    parser.add_argument("--holdout", type=Path, help="Evaluator-owned external JSON cohort, kept out of the repository")
    parser.add_argument("--regression-holdout", type=Path, help="External previously evaluated cohort, reported separately")
    parser.add_argument("--evaluator-answers", type=Path, help="Optional new private answer file outside checkout for secondary review")
    parser.add_argument("--output", type=Path, default=ROOT / "output/intelligence" /
                        (datetime.now().strftime("%Y%m%d-%H%M%S") + ".json"))
    args = parser.parse_args()
    if os.path.lexists(args.output):
        parser.error("Choose a new receipt filename")
    from scripts import fresh_evaluation as fresh

    if len(args.arms) != 1 or not args.holdout or args.regression_holdout or args.cohorts not in (None, ["private"]):
        parser.error(fresh.HISTORICAL_CONFLICT)
    try:
        cohorts = cohort_paths(args.holdout, args.regression_holdout, ["private"])
        definitions = {name: load_cases(path) for name, path in cohorts.items()}
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    base = (git("rev-parse", "--verify", "--end-of-options", args.baseline_ref + "^{commit}")
            if "after" not in args.arms else None)
    report = {"schema": 1, "started_utc": datetime.now(timezone.utc).isoformat(), "platform": platform.platform(),
              "python": platform.python_version(), "model": args.model, "baseline_sha": base, "candidate_head": git("rev-parse", "HEAD"),
              "candidate_tracked_dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
              "case_hashes": {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in cohorts.items()},
              "plan_sha256": fresh.commitment(definitions["private"]),
              "grades_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "runner_sha256": hashlib.sha256(TRIAL.read_bytes()).hexdigest(), "arms": {},
              "evaluation_kind": "diagnostic", "developer_exposed": True}
    private_file = nullcontext(None)
    if args.evaluator_answers:
        protected = args.evaluator_answers.resolve()
        receipt_paths = {args.output.resolve(), args.output.with_suffix(".partial").resolve()}
        if protected.is_relative_to(ROOT) or args.evaluator_answers.exists() or protected in receipt_paths:
            parser.error("Use a distinct new file outside the checkout for evaluator-only answers")
        fd = os.open(protected, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        private_file = os.fdopen(fd, "w", encoding="utf-8")
    with private_file as private, tempfile.TemporaryDirectory(prefix="relay-intelligence-baseline-") as base_tree, \
         tempfile.TemporaryDirectory(prefix="relay-intelligence-candidate-") as current_tree:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        save(report, args.output)
        if "after" in args.arms:
            report["candidate_runtime_sha256"] = candidate_snapshot(current_tree, report["candidate_head"])
            save(report, args.output)
        if any(arm != "after" for arm in args.arms):
            snapshot(base, base_tree)
        for arm in args.arms:
            report["arms"][arm] = {}
            for name, cases in definitions.items():
                rows = []
                data = report["arms"][arm][name] = {"planned": len(cases), "rows": rows, "complete": False}
                settings = trial_settings(args.model, arm, report.get("candidate_runtime_sha256"))
                for row in run_arm(current_tree if arm == "after" else base_tree, "raw" if arm == "raw" else "relay",
                                   args.model, cases, revision=report["candidate_head"] if arm == "after" else base,
                                   plan_sha256=report["plan_sha256"], config=settings,
                                   public_answers=bool(args.evaluator_answers)):
                    if name != "dev" and private is not None:
                        private.write(json.dumps({"arm": arm, "cohort": name, "id": row["id"],
                                                  "answer": row.pop("observed_answer")}, ensure_ascii=False) + "\n")
                        private.flush()
                    if report.setdefault("model_digest", row["model_digest"]) != row["model_digest"]:
                        raise ValueError("The installed model changed between benchmark arms")
                    rows.append(row)
                    save(report, args.output)
                if len(rows) != len(cases):
                    raise RuntimeError("Incomplete cohort")
                data["complete"] = True
                data["summary"] = summarize(rows)
                save(report, args.output)
                print(arm, name, json.dumps(data["summary"], ensure_ascii=False), flush=True)
    print(args.output)
    return int(not all(row["correct"] for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())

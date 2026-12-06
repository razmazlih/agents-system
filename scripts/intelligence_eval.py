"""Compare a raw local model, baseline Relay and current Relay using identical scored tasks."""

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
from fractions import Fraction
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "scripts/fixtures/intelligence-dev.json"
TRIAL = ROOT / "scripts/intelligence_trial.py"
BASE = "902ca67f5ea4dc973df95e6f7cd3074372d3959c"


def score(answer, grade):
    text = answer.strip()
    kind, expected = next(iter(grade.items()))
    if kind == "json":
        def unique(pairs):
            if len(dict(pairs)) != len(pairs):
                raise ValueError("Duplicate key")
            return dict(pairs)
        try:
            value = json.loads(text, object_pairs_hook=unique)
        except ValueError:
            return False
        # Python equates JSON true and 1. Preserve JSON types when comparing.
        return json.dumps(value, sort_keys=True) == json.dumps(expected, sort_keys=True)
    if kind == "number":
        if not re.fullmatch(r"[+-]?\d{1,32}(?:[./]\d{1,32})?", text):
            return False
        try:
            return Fraction(text) == Fraction(expected)
        except (ValueError, ZeroDivisionError):
            return False
    if kind == "calculation":
        # No single-value format requested. Accept the answer alone or a single
        # correct equation / short declarative conclusion (no alternate result).
        numeric = r"[+-]?\d+(?:[./]\d+)?"
        for pattern in (rf"({numeric})[.!]?", rf"(?:the (?:answer|result) is|התוצאה היא|התשובה היא)\s+({numeric})[.!]?",
                        rf"{expected['expression']}\s*(?:=|equals|is)\s*({numeric})[.!]?"):
            match = re.fullmatch(pattern, text, re.I)
            if match:
                return score(match.group(1), {"number": expected["value"]})
        return False
    choices = expected if kind == "one_of" else [expected]
    return text.casefold() in {item.casefold() for item in choices}


def load_cases(path):
    rows = json.loads(path.read_bytes())
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("Choose between one and 100 tasks in each cohort")
    keys = set()
    for row in rows:
        if (not isinstance(row["id"], str) or row["id"] in keys or not isinstance(row["family"], str)
                or not isinstance(row["prompts"], list) or not 1 <= len(row["prompts"]) <= 3
                or not all(isinstance(p, str) and 0 < len(p) <= 4000 for p in row["prompts"])
                or not isinstance(row["grade"], dict) or len(row["grade"]) != 1
                or not set(row["grade"]) <= {"exact", "number", "calculation", "one_of", "json"}):
            raise ValueError("Invalid or duplicate evaluation task")
        keys.add(row["id"])
    for row in rows:
        notes = row.get("notes", [])
        if not isinstance(notes, list) or len(notes) > 6 or not all(
            isinstance(n, dict) and set(n) == {"title", "content", "eligible"} and type(n["eligible"]) is bool
            and isinstance(n["title"], str) and 0 < len(n["title"]) <= 160
            and isinstance(n["content"], str) and 0 < len(n["content"]) <= 2000 for n in notes
        ):
            raise ValueError("Invalid synthetic note fixture")
    return rows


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


def describe(rows):
    timed = [row for row in rows if row["seconds"] is not None]
    first = [row["ttft_seconds"] for row in timed if row["ttft_seconds"] is not None]
    correct = sum(row["correct"] for row in rows)
    totals = {field: sum(row[field] for row in rows) if all(row[field] is not None for row in rows) else None
              for field in ("input_tokens", "output_tokens", "calls", "uncertain_calls", "tool_calls")}
    tokens = (totals["input_tokens"], totals["output_tokens"])
    return {"total": len(rows), "correct": correct,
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
            "available_ram_mib": trial.get("available_ram_mib"), "thermal": trial.get("thermal"),
            "memory_pressure": trial.get("memory_pressure"), "power": trial.get("power"),
            "first_turn_load_seconds": turns[0].get("load_seconds"),
            "node_retries": sum(t.get("node_retries", 0) for t in turns),
            "plan_fallbacks": sum(t.get("plan_fallbacks", 0) for t in turns),
            "mode": last["mode"], "estimated": any(t["estimated"] for t in turns),
            "seconds": round(sum(t["seconds"] for t in turns), 4),
            "ttft_seconds": round(last["ttft"], 4) if last["ttft"] is not None else None,
            "ttft_source": last["ttft_source"], "uncertain_calls": sum(t.get("uncertain_calls", 0) for t in turns),
            **{field: sum(t[field] for t in turns) if all(t[field] is not None for t in turns) else None
               for field in ("input_tokens", "output_tokens", "calls", "tool_calls")}}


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
           "monitoring", "orchestration", "relay_cluster", "security", "tools", "strategy_contract.py")
RUNTIME_SUFFIXES = {".py", ".sql", ".json", ".toml", ".yaml", ".yml"}


def candidate_snapshot(destination, revision):
    destination = Path(destination)
    snapshot(revision, destination)
    names = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-c", "-o", "--exclude-standard",
                                     "-z", "--", *RUNTIME]).split(b"\0")
    paths = sorted({Path(os.fsdecode(raw)) for raw in names if raw})
    digest = hashlib.sha256()
    for path in paths:
        if path.suffix not in RUNTIME_SUFFIXES:
            continue
        current = ROOT / path
        target = destination / path
        if current.is_symlink():
            raise ValueError("Runtime symlinks are unsupported in the evaluation snapshot")
        if not current.exists():
            target.unlink(missing_ok=True)
            continue
        content = current.read_bytes()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        digest.update(path.as_posix().encode() + b"\0" + hashlib.sha256(content).digest())
    return digest.hexdigest()


def run_arm(checkout, mode, model, cases, *, public_answers=False):
    # Only the runner, selected revision and prompts cross into the candidate.
    env = {key: os.environ[key] for key in ("PATH", "TMPDIR", "LANG", "SYSTEMROOT") if key in os.environ}
    command = [sys.executable, "-I", str(TRIAL), mode, model]
    with subprocess.Popen(command, cwd=checkout, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as child:
        child.stdin.write(json.dumps([{key: row[key] for key in ("prompts", "notes") if key in row}
                                     for row in cases]))
        child.stdin.close()
        try:
            for index, line in enumerate(child.stdout):
                trial = json.loads(line)
                row = aggregate(cases[index], trial)
                if public_answers:
                    row["observed_answer"] = trial["turns"][-1]["answer"]
                yield row
            if child.wait() != 0:
                raise RuntimeError("Trial stopped. Inspect the last recorded case and host preflight.")
        finally:
            if child.poll() is None:
                child.kill()


def summarize(rows):
    result = describe(rows)
    result["by_residency"] = {state: describe(part) for state in ("cold", "warm")
                              if (part := [r for r in rows if r["residency"] == state])}
    result["by_family"] = {family: {"correct": sum(row["correct"] for row in rows if row["family"] == family),
                                    "total": count} for family, count in Counter(r["family"] for r in rows).items()}
    return result


def save(report, dest):
    temp = dest.with_suffix(".partial")
    temp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    temp.replace(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5:7b")
    parser.add_argument("--baseline-ref", default=BASE)
    parser.add_argument("--arms", nargs="+", choices=("raw", "before", "after"), default=["raw", "before", "after"])
    parser.add_argument("--cohorts", nargs="+", choices=("dev", "private", "regression"),
                        help="Select a cohort to complete after an interrupted run")
    parser.add_argument("--holdout", type=Path, help="Evaluator-owned external JSON cohort, kept out of the repository")
    parser.add_argument("--regression-holdout", type=Path, help="External previously evaluated cohort, reported separately")
    parser.add_argument("--evaluator-answers", type=Path, help="Optional new private answer file outside checkout for secondary review")
    parser.add_argument("--output", type=Path, default=ROOT / "output/intelligence" /
                        (datetime.now().strftime("%Y%m%d-%H%M%S") + ".json"))
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new receipt filename")
    if len(args.arms) != len(set(args.arms)):
        parser.error("Each arm can be selected once")
    try:
        cohorts = cohort_paths(args.holdout, args.regression_holdout, args.cohorts)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    definitions = {name: load_cases(path) for name, path in cohorts.items()}
    base = git("rev-parse", "--verify", "--end-of-options", args.baseline_ref + "^{commit}")
    report = {"schema": 1, "started_utc": datetime.now(timezone.utc).isoformat(), "platform": platform.platform(),
              "python": platform.python_version(), "model": args.model, "baseline_sha": base, "candidate_head": git("rev-parse", "HEAD"),
              "candidate_tracked_dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
              "case_hashes": {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in cohorts.items()},
              "grades_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "runner_sha256": hashlib.sha256(TRIAL.read_bytes()).hexdigest(), "arms": {}}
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
                for row in run_arm(current_tree if arm == "after" else base_tree, "raw" if arm == "raw" else "relay",
                                   args.model, cases, public_answers=name == "dev" or bool(args.evaluator_answers)):
                    if name != "dev" and private is not None:
                        private.write(json.dumps({"arm": arm, "cohort": name, "id": row["id"],
                                                  "answer": row.pop("observed_answer")}, ensure_ascii=False) + "\n")
                        private.flush()
                    if report.setdefault("model_digest", row["model_digest"]) != row["model_digest"]:
                        raise ValueError("The installed model changed between benchmark arms")
                    rows.append(row)
                    data["summary"] = summarize(rows)
                    save(report, args.output)
                if len(rows) != len(cases):
                    raise RuntimeError("Incomplete cohort")
                data["complete"] = True
                save(report, args.output)
                print(arm, name, json.dumps(data["summary"], ensure_ascii=False), flush=True)
    print(args.output)


if __name__ == "__main__":
    main()

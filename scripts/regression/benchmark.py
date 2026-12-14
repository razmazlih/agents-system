"""Replay pinned Relay regressions in a private checkout, without writing release evidence."""

import argparse
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import resource
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time


ROOT = Path(__file__).resolve().parents[2]
BASE = "a1916acac766f59102845024fd86215aea6c6d4f"
# None in the before column selects an exact historical blob. Each change is independent.
# For faults require the named failure, not merely a non-zero return code.
CASES = (
    ("local", "automation/triggers.py", "min(options, default=None)", "max(options, default=None)",
     "test_gap_and_overlap_materialize_zero_or_one_calendar_occurrence"),
    ("indirect", "memory/retrieval.py", '_HEBREW_MARKS.sub("",', '_HEBREW_MARKS.sub(" ",',
     "test_focused_passage_keeps_verbatim_bilingual_evidence_and_recency"),
    ("test", "tests/test_automation_triggers.py", "2026-12-01T22:00:00Z", "2026-12-01T23:00:00Z",
     "test_monthly_short_month_and_once_exclusive_cursor"),
    ("configuration", "requirements.txt", "", "# synthetic edit\n", None),
    ("security", "security/credentials.py", 'prefix.lower() == "bearer"', 'prefix == "bearer"',
     "test_authentication_follows_the_router_through_a_mount"),
    ("selector", "scripts/test_offline.py", "", "# synthetic edit\n", None),
    ("historical-fault", "memory/passages.py", None, "500ec46e51573757c9ce453368eae2d06d5fda9e^",
     "test_second_pass_shortening_preserves_original_unicode_message_range"),
    ("historical-control", "memory/retrieval.py", None, "2bee174870f0e05233a3683d814596061913406f^", None),
)

# Extra development control outside the original eight. Exercise a narrow dependency
# chain without the rest of Relay consuming the same low-level counters.
INDIRECT = ("narrow-indirect", "monitoring/sensors.py", "MIB = 1024 ** 2", "MIB = 1000 ** 2", "test_disk_mib")
PROBE = """import unittest
from types import SimpleNamespace
from unittest.mock import patch

from monitoring.report import system_reading


class SizeTests(unittest.TestCase):
    def test_disk_mib(self):
        disk = SimpleNamespace(total=5242880, free=1048576)
        with (patch("monitoring.host.memory_reading", return_value=(10, 5)),
              patch("monitoring.host.thermal_reading", return_value={}),
              patch("monitoring.host.shutil.disk_usage", return_value=disk)):
            self.assertEqual(system_reading()["filesystem_total_mib"], 5.0)
"""


SAMPLE = {
    "unit": {"test_bilingual_memory", "test_automation_triggers"},
    "integration": {"test_ingress", "test_validation_inputs"},
    "container": {"test_container_sentinel"},
}
FILES = (
    ".gitignore", "monitoring", "requirements.txt", "requirements-postgres.txt", ".python-version",
    "scripts/__init__.py", "scripts/check_validation_inputs.py", "scripts/test_offline.py",
    "scripts/validation_evidence.py", "scripts/postgres_test_database.py",
    "scripts/benchmark_memory.py", "scripts/fixtures/knowledge_retrieval.json", "security",
    "memory/__init__.py", "memory/bilingual.py", "memory/hybrid.py", "memory/retrieval.py",
    "memory/passages.py", "memory/embeddings.py", "automation/__init__.py", "automation/triggers.py",
    "tests/__init__.py", *(f"tests/{name}.py" for lane in ("unit", "integration") for name in SAMPLE[lane]),
)


def prepare(root, env, *, catalog=False):
    command = ["git", "archive", BASE, "--", *(() if catalog else FILES)]
    with tarfile.open(fileobj=io.BytesIO(subprocess.check_output(command, cwd=ROOT))) as archive:
        archive.extractall(root, filter="data")
    # Keep the pinned offline collector unchanged for the 1,708-test catalog.
    if not catalog:
        (root / "tests/test_sensor_probe.py").write_text(PROBE)
        groups = {**SAMPLE, "unit": SAMPLE["unit"] | {"test_sensor_probe"}}
        target = root / "scripts/test_offline.py"
        source = target.read_text()
        start = source.index("SELECTORS = {")
        end = source.index("\n}", start) + 2
        target.write_text(source[:start] + f"SELECTORS = {groups!r}" + source[end:])
        (root / "tests/test_container_sentinel.py").write_text(
            "import unittest\nclass OutsideOffline(unittest.TestCase):\n"
            "    def test_outside(self): self.fail('OCI must stay outside offline')\n")
    overlay = root / "scripts/regression"
    overlay.mkdir()
    for module in sorted(Path(__file__).parent.glob("*.py")):
        if module.is_symlink() or not module.is_file():
            raise RuntimeError("Expected regular local source files")
        if module.name != "benchmark.py":
            shutil.copyfile(module, overlay / module.name)
    for args in (["init", "-q"], ["add", "."],
                 ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "fixture"]):
        subprocess.run(["git", *args], cwd=root, env=env, check=True)


def change(root, path, before, after):
    target = root / path
    if before is None:
        target.write_bytes(subprocess.check_output(["git", "show", f"{after}:{path}"], cwd=ROOT))
    else:
        source = target.read_text()
        if before and source.count(before) != 1:
            raise RuntimeError(f"Changed fixture input in {path}")
        target.write_text(source.replace(before, after, 1) if before else source + after)


def oracle(root, env):
    from scripts.validation_evidence import unittest_counts

    process = subprocess.run([sys.executable, "-m", "scripts.test_offline", "all"],
                             cwd=root, env=env, capture_output=True, timeout=60)
    counts, passed = unittest_counts(process.stderr)
    # A single method can report multiple failed subtests.
    headings = re.findall(rb"^(?:ERROR|FAIL): test_\w+ \((tests[.][\w.]+)\)", process.stderr, re.MULTILINE)
    failures = {name.decode() for name in headings}
    if (counts["skipped"] or len(headings) != counts["errors"] + counts["failures"]
            or process.returncode != int(not passed)):
        raise RuntimeError("Incomplete reference run")
    return counts["run"], failures


def adaptive(root, env, mode, attempt):
    output = root.parent / f"result-{attempt}.json"
    command = [sys.executable, "-m", "scripts.regression", mode, "--base", "HEAD", "--output", str(output)]
    start = time.monotonic()
    cpu = os.times()
    # Normal runner owns its worker and database deadlines, including cleanup.
    process = subprocess.run(command, cwd=root, env=env, capture_output=True)
    elapsed = time.monotonic() - start
    end = os.times()
    used = end.children_user + end.children_system - cpu.children_user - cpu.children_system
    if not output.is_file():
        raise RuntimeError(f"{mode} missing report (exit {process.returncode})")
    report = json.loads(output.read_text())
    if report.get("status") not in {"passed", "failed"} or "planner_failure" in report["reasons"]:
        raise RuntimeError(f"{mode} did not finish cleanly (exit {process.returncode})")
    results = report["results"]
    failures = {name for name, row in results.items() if row["outcome"] in {"failed", "error"}}
    if (not results or process.returncode != int(bool(failures))
            or (report["status"] == "failed") != bool(failures)
            or report["executed"] != len(results)
            or any(row["outcome"] not in {"passed", "failed", "error"} for row in results.values())):
        raise RuntimeError(f"{mode} incomplete or inconsistent run")
    summary = {
        "risk": report["risk"], "selected": len(report["selected"]), "run": len(results),
        "failed_methods": len(failures), "wall_seconds": round(elapsed, 3),
        "cpu_seconds": round(used, 3), "first_seconds": report["first_feedback_seconds"],
    }
    return report, failures, summary


def experiment(home, catalog):
    root = home / "repo"
    env = {k: os.environ[k] for k in ("PATH", "LANG", "RELAY_TEST_PG_BIN") if k in os.environ}
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
    start = time.monotonic()
    prepare(root, env, catalog=catalog)
    tree = subprocess.check_output(["git", "rev-parse", "HEAD:scripts/regression"], cwd=root, env=env).decode().strip()
    print(json.dumps({"base": BASE, "engine_tree": tree, "setup_seconds": round(time.monotonic() - start, 3),
                      "cases_sha256": sha256(json.dumps(CASES).encode()).hexdigest()}), flush=True)
    if catalog:
        edits = (
            ("test", "tests/test_automation_triggers.py", '("Every Monday, review issues"',
             '("Every Tuesday at 7:25, check", "07:25", [1], "check"),\n            ("Every Monday, review issues"'),
            ("local", "scripts/compose_setup.py", '(platform.system(), platform.machine()) != ("Darwin", "arm64")',
             'platform.system() != "Darwin" or platform.machine() != "arm64"'),
            ("indirect", "scripts/server_profile.py", 'endpoint = "http://vllm:8000/v1" if profile == "vllm"',
             'vllm = profile == "vllm"\n    endpoint = "http://vllm:8000/v1" if vllm'),
        )
        for name, path, before, after in edits:
            change(root, path, before, after)
            report, failed, summary = adaptive(root, env, "run", name)
            offline = len(report["selected"]) + sum(reason != "separate_required_oci_gate"
                                                    for reason in report["excluded"].values())
            if offline != 1708 or failed or set(report["results"]) != set(report["selected"]):
                raise RuntimeError("Catalog run diverged from plan or inventory")
            print(json.dumps({"case": name, **summary}), flush=True)
            subprocess.run(["git", "restore", "--", path], cwd=root, env=env, check=True)
        # Enter once without editing, then EOF. New processes cannot inherit passes.
        line = 'self.assertEqual(arithmetic_result("Compute 10/4"), Fraction(5, 2))'
        change(root, "tests/test_exact_checks.py", line, line + '\n        ' + line.replace("10/4", "15/6"))
        watched = subprocess.run([sys.executable, "-m", "scripts.regression", "watch"], cwd=root, env=env,
                                 input=b"\n", capture_output=True, check=True)
        first, second = map(json.loads, watched.stdout.splitlines())
        if (first["status"] != "passed" or second["status"] != "passed"
                or first["reused"] or second["executed"] or not first["executed"]
                or first["executed"] != second["reused"]):
            raise RuntimeError("Repeated session did not reuse an entire eligible cohort")
        print(json.dumps({"case": "repeat", "ran": first["executed"], "reused": second["reused"],
                          "initial_seconds": first["seconds"], "repeat_seconds": second["seconds"]}))
        return

    total, unexpected = oracle(root, env)
    if total != 20 or unexpected:
        raise RuntimeError("The pinned reference no longer passes")
    fixture = root
    for name, path, before, after, expected in (*CASES, INDIRECT):
        root = shutil.copytree(fixture, home / name, ignore=shutil.ignore_patterns("__pycache__"))
        change(root, path, before, after)
        count, broken = oracle(root, env)
        expected_observed = not broken if not expected else any(key.endswith("." + expected) for key in broken)
        if count != total or not expected_observed:
            raise RuntimeError(f"Unexpected reference result in {name}")
        report, failed, summary = adaptive(root, env, "shadow", name)
        missed = broken.difference(report["selected"])
        print(json.dumps({"case": name, "missed": len(missed), **summary}), flush=True)
        if failed != broken or missed or report["shadow"]["missed"] or summary["run"] != total:
            raise RuntimeError(f"Missed failure or incomplete shadow in {name}")
        if name in {"configuration", "security", "selector"} and summary["selected"] != total:
            raise RuntimeError(f"Expected full selection in {name}")
        if name == "narrow-indirect":
            if summary["selected"] >= total:
                raise RuntimeError("Expected a strict subset on isolated dependency chain")
            active, failures, expanded = adaptive(root, env, "run", "expansion")
            if (failures != broken or active.get("expanded") != "nonpass"
                    or active["delivery"] != "blocked" or expanded["run"] != total):
                raise RuntimeError("Failed control did not expand and block delivery")
            print(json.dumps({"case": "expansion", **expanded}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", action="store_true", help="Measure three edits over the entire pinned catalog")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="relay-regression-") as directory:
        experiment(Path(directory), args.catalog)
    print(json.dumps({"peak_child_rss": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss}))


if __name__ == "__main__":
    main()

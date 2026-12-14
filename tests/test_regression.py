"""Boundary tests for the adaptive runner. No provider, production state or approval."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from scripts.regression import engine, registry, shadow
from scripts.regression.evidence import Session, History
from scripts.regression.inputs import Snapshot
from scripts.regression.planner import choose
from scripts.validation_evidence import ROOT


PRIMARY = "tests.test_widget.Widget.test_value"
OTHER = "tests.test_extra.Other.test_value"
OCI = "tests.test_container.Isolation.test_value"
LANES = {PRIMARY: "unit", OTHER: "integration", OCI: "container"}
PASS = {"outcome": "passed", "seconds": 0.1}


class RegressionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sources = {
            "pkg/__init__.py": "", "pkg/widget.py": "from .helper import value",
            "pkg/helper.py": "value = 4", "tests/__init__.py": "",
            "tests/test_widget.py": "from pkg.widget import value",
            "tests/test_extra.py": "", "tests/test_container.py": "",
        }
        for name, content in self.sources.items():
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(content)
        self.state = Snapshot("a" * 40, "b" * 40, self.sources, ("pkg/helper.py",), "py312")
        with patch.object(registry, "ROOT", self.root):
            self.graph = registry.index(self.sources)
        self.entries = registry.registry(self.graph, LANES)

    def test_transitive_contract_and_full_fallback(self):
        report = choose(self.state.changed, self.entries, self.graph, self.sources)
        self.assertEqual(set(report["selected"]), {PRIMARY})
        self.assertEqual(report["risk"], "broad")
        self.assertIn("pkg.widget.value", report["contracts"])
        self.assertIn("pkg/__init__.py", self.entries[PRIMARY]["dependencies"])
        for changed in ([], ["new.py"], ["requirements.txt"], ["scripts/regression/registry.py"],
                        ["tests/fixtures/secret.json"], ["models/routing.py"], [".github/workflows/checks.yml"],
                        ["pkg/__init__.py"], ["tests/test_container.py"]):
            with self.subTest(changed=changed):
                report = choose(changed, self.entries, self.graph, self.sources)
                self.assertEqual(report["risk"], "full")
                self.assertEqual(set(report["selected"]), {PRIMARY, OTHER})
                self.assertEqual(report["excluded"][OCI], "separate_required_oci_gate")
                self.assertFalse(report["evaluation"]["allow_live_dispatch"])

    def test_module_launch_keeps_subprocess_consumers_alongside_direct_imports(self):
        unrelated = "tests.test_other.Other.test_unrelated"
        lanes = {**LANES, unrelated: "unit"}
        for target, entry, argv in (
            ("pkg", "pkg/__main__.py", '["python", "-B", "-m", "pkg"]'),
            ("pkg.nested", "pkg/nested/__main__.py", '("python", "-m", "pkg.nested")'),
            ("standalone", "standalone.py", '["python", "-m", "standalone"]'),
        ):
            with self.subTest(target=target):
                sources = {**self.sources, entry: "def main(): pass",
                           "tests/test_widget.py": f"from {registry.module(entry)} import main",
                           "pkg/widget.py": f"def command(): return {argv}",
                           "tests/test_extra.py": "import subprocess\nfrom pkg.widget import command\nsubprocess.run(command())",
                           "tests/test_other.py": ""}
                for name, content in sources.items():
                    path = self.root / name
                    path.parent.mkdir(exist_ok=True, parents=True)
                    path.write_text(content)
                with patch.object(registry, "ROOT", self.root):
                    graph = registry.index(sources)
                entries = registry.registry(graph, lanes)
                report = choose([entry], entries, graph, sources)
                self.assertEqual(set(report["selected"]), {PRIMARY, OTHER})
                self.assertIn(entry, entries[OTHER]["dependencies"])

    def test_opaque_import_and_unmapped_inputs_cannot_narrow(self):
        (self.root / "pkg/helper.py").write_text("value = __import__(target)")
        with patch.object(registry, "ROOT", self.root):
            graph = registry.index(self.sources)
        entries = registry.registry(graph, LANES)
        self.assertEqual(entries[PRIMARY]["confidence"], "partial")
        self.assertEqual(choose(self.state.changed, entries, graph, self.sources)["risk"], "full")

    def test_only_in_process_eligible_pass_survives_equivalent_revision(self):
        session = Session()
        session.remember(self.state, self.entries, {name: PASS for name in LANES})
        next_state = replace(self.state, head="c" * 40, files={**self.sources, "docs/note.md": "v2"})
        self.assertEqual(set(session.reusable(next_state, self.entries, LANES)), {PRIMARY})
        self.assertFalse(Session().reusable(self.state, self.entries, LANES))
        (self.root / "pkg/helper.py").write_text("import time\nvalue = time.time()")
        with patch.object(registry, "ROOT", self.root):
            stateful = registry.registry(registry.index(self.sources), LANES)
        self.assertIsNone(session.key(self.state, stateful[PRIMARY]))
        for path in ("pkg/helper.py", "tests/test_widget.py", "requirements.txt",
                     "scripts/regression/engine.py", "tests/fixtures/start.json"):
            state = replace(self.state, files={**self.sources, path: "changed"})
            self.assertFalse(session.reusable(state, self.entries, LANES))
        self.assertFalse(session.reusable(replace(self.state, environment="py313"), self.entries, LANES))
        self.assertFalse(session.reusable(self.state, {PRIMARY: dict(self.entries[PRIMARY], protected=True)}, LANES))
        with patch("scripts.regression.evidence.time.monotonic", return_value=time.monotonic() + 901):
            self.assertFalse(session.reusable(self.state, self.entries, LANES))

    def test_concurrent_history_is_diagnostic_only(self):
        store = History(self.root / "data.sqlite")
        store.record(self.state, {PRIMARY: PASS})
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda _: store.record(self.state, {PRIMARY: PASS}), range(12)))
        self.assertEqual(store.read()[PRIMARY]["runs"], 13)
        store.record(self.state, {PRIMARY: {"outcome": "failed", "seconds": 0.2}})
        self.assertEqual(store.read()[PRIMARY]["failures"], 1)
        # A forged database row cannot populate the supervisor's session.
        with sqlite3.connect(store.path) as db:
            db.execute("UPDATE observations SET last='passed',failures=0")
        self.assertFalse(Session().reusable(self.state, self.entries, LANES))

    def test_partial_skip_cancellation_and_invalid_durations_never_pass(self):
        for outcome in ("skipped", "failed", "error"):
            self.assertFalse(engine.check_results([PRIMARY], 0, {"results": {PRIMARY: dict(PASS, outcome=outcome)}}))
        self.assertFalse(engine.check_results([PRIMARY], -9, {"results": {PRIMARY: PASS}}))
        for rows in ({}, {OTHER: PASS}, {PRIMARY: dict(PASS, outcome="reused")}, {PRIMARY: dict(PASS, seconds=float("nan"))}):
            with self.assertRaises(ValueError):
                engine.check_results([PRIMARY], 0, {"results": rows})

    def test_failure_expands_once_preserves_failure_and_never_runs_oci(self):
        seen = []

        def run_batch(names, integration):
            seen.append((names, integration))
            results = {k: dict(PASS, outcome="failed" if k == PRIMARY else "passed") for k in names}
            return int(PRIMARY in names), {"results": results, "first": time.monotonic()}

        with (patch.object(engine, "snapshot", return_value=self.state) as snap,
              patch.object(engine.worker, "discover", return_value=LANES),
              patch.object(engine.worker, "invoke", side_effect=run_batch),
              patch.object(engine, "index", return_value=self.graph) as index,
              patch.object(engine, "History", side_effect=sqlite3.DatabaseError)):
            result = engine.run()
            self.assertEqual(seen, [([PRIMARY], False), ([OTHER], True)])
            self.assertEqual((result["status"], result["delivery"]), ("failed", "blocked"))
            self.assertEqual(result["history"], "unavailable")
            index.side_effect = RuntimeError
            self.assertEqual(engine.run()["reasons"], ["planner_failure"])
            self.assertEqual(seen[-1], ([OTHER, PRIMARY], True))
            with patch.object(engine.worker, "invoke", return_value=(
                    0, {"results": {PRIMARY: PASS, OTHER: PASS}, "first": time.monotonic()})):
                fallback = engine.run()
                self.assertEqual((fallback["executed"], fallback["status"], fallback["decision"]),
                                 (2, "blocked", "stop"))
            snap.side_effect = [self.state, replace(self.state, base="d" * 40)]
            with self.assertRaisesRegex(ValueError, "changed during"):
                engine.run()

    def test_shadow_compares_observations_without_granting_authority(self):
        rows = {PRIMARY: PASS, OTHER: dict(PASS, outcome="failed")}
        self.assertEqual(engine.compare({PRIMARY}, rows)["missed"], [OTHER])

        def gate(tier, env):
            Path(env["RELAY_SHADOW_REPORT"]).write_text(json.dumps({
                "risk": "focused", "observed": 2, "selected": 1, "missed": 1, "payload": "private"}))
            return 1, b"failed"

        code, _, result = shadow.hosted_gate("unit", {}, gate)
        self.assertEqual((code, result["missed"]), (1, 1))
        self.assertNotIn("payload", result)

    def test_default_command_discovers_untracked_test_and_executes_only_impact(self):
        # Real discovery, CLI, worker, file status and history in a tiny local repository.
        scripts = self.root / "scripts"
        scripts.mkdir()
        for name in ("__init__.py", "validation_evidence.py", "check_validation_inputs.py", "test_offline.py"):
            shutil.copyfile(ROOT / "scripts" / name, scripts / name)
        shutil.copytree(ROOT / "scripts/regression", scripts / "regression",
                        ignore=shutil.ignore_patterns("__pycache__"))
        with (scripts / "test_offline.py").open("a") as stream:
            stream.write("\nSELECTORS = " + repr({"unit": {"test_widget"}, "integration": {"test_extra"},
                                                  "container": {"test_container"}}) + "\n")
        for key in LANES:
            module, cls, method = key.rsplit(".", 2)
            path = self.root / (module.replace(".", "/") + ".py")
            with path.open("a") as stream:
                stream.write(f"\nimport unittest\nclass {cls}(unittest.TestCase):\n    def {method}(self):\n")
                stream.write("        self.assertEqual(value, 5)\n" if key == PRIMARY else "        self.fail()\n")
        env = {"PATH": os.environ["PATH"], "HOME": str(self.root), "GIT_CONFIG_NOSYSTEM": "1"}

        def command(*args):
            return subprocess.run(args, cwd=self.root, env=env, capture_output=True, timeout=30, check=True)

        command("git", "init", "-q")
        command("git", "add", ".")
        command("git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "base")
        (self.root / "pkg/helper.py").write_text("value = 5")
        command(sys.executable, "-B", "-m", "scripts.test_offline", "--output", "result.json")
        result = json.loads((self.root / "result.json").read_text())
        self.assertEqual(list(result["results"]), [PRIMARY])
        self.assertEqual(result["status"], "passed")
        (self.root / "tests/test_new.py").write_text(
            "import unittest\nclass New(unittest.TestCase):\n    def test_auto(self): pass\n")
        data = command(sys.executable, "-B", "-m", "scripts.regression", "registry")
        self.assertEqual(json.loads(data.stdout)["registry"]["tests.test_new.New.test_auto"]["lane"], "integration")

"""Negative controls for the inventory received from a fresh gate."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.regression import verification as v


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "report"
        self.lanes = [{"ids": [key], "forecast": 1} for key in "ab"]
        self.data = {"identity": "current", "bins": self.lanes,
                     "records": {key: {"seconds": 2, "outcome": "passed"} for key in "ab"}}

    def read(self, **changes):
        self.path.write_text(json.dumps({**self.data, **changes}))
        return v.collect(self.path, {"a", "b"}, "current", 0)

    def test_exact_union_and_forecast(self):
        result = self.read()
        self.assertEqual(result["required"], 2)
        self.assertEqual(result["workers"][1]["absolute_error"], 1)
        self.assertEqual(result["reused"], 0)

    def test_foreign_missing_duplicate_and_corrupt(self):
        for change in (dict(identity="old"), dict(bins=self.lanes[:1]), dict(bins=self.lanes[:1]*2),
                       dict(records={"a": self.data["records"]["a"]}),
                       dict(records={**self.data["records"], "new": {}})):
            with self.assertRaises(ValueError):
                self.read(**change)
        self.path.write_text('{"a":1,"a":1}')
        with self.assertRaises(ValueError):
            v.collect(self.path, {"a"}, "current", 0)

    def test_nonpasses_cannot_pass(self):
        for value in ("skipped", "failed", "error", "reused", "timeout"):
            self.data["records"]["a"]["outcome"] = value
            with self.assertRaises(ValueError):
                self.read()

    def test_serial_rollback_and_changed_inputs(self):
        with patch.object(v, "snapshot", side_effect=[1, 2]), patch.object(v, "History", side_effect=OSError), \
                patch.dict(os.environ, RELAY_VERIFICATION_SERIAL="1"):
            execution = v.plan("offline", {"a": ["a"], "b": ["b"]}, workers=2, setup=0)
            self.assertEqual(execution.bins, [["a", "b"]])
            with self.assertRaisesRegex(ValueError, "inputs changed"):
                v.finish(execution, self.data["records"])

    def test_duplicate_work_is_advisory_and_environment_bound(self):
        from types import SimpleNamespace
        from scripts.regression.evidence import History, overlap
        history = History(self.path)
        state = SimpleNamespace(head="a", tree="tree", environment="one")

        def check(stage):
            return overlap(history, stage, "unit", state, ["test"], None, True)

        self.assertEqual(check("local")["same_sha"], 0)
        self.assertEqual(check("branch_tip")["same_sha"], 1)
        state.head = "b"
        self.assertEqual(check("merge_tree"), {"same_sha": 0, "same_tree_other_sha": 2,
                                               "other_stage": 2, "action": "observe_only"})
        state.environment = "two"
        self.assertEqual(check("branch_tip")["other_stage"], 0)

    def test_compare_development_tip_and_merge_without_reusing(self):
        from scripts.regression.overlap import compare_work
        dev = dict(status="passed", commit="a"*40, tree="b"*64, environment="c"*64,
                   results={"a": {"outcome": "passed"}, "b": {"outcome": "reused"}})
        details = dict(self.read(), stage="branch_tip", tree=dev["tree"], environment=dev["environment"])
        tip = dict(status="VERIFIED", executed=True, commit_sha=dev["commit"], verification=details)
        self.assertEqual(compare_work(dev, tip)["common_executed_ids"], 1)
        merge = dict(tip, commit_sha="e"*40, verification=dict(details, stage="merge_tree", environment="f"*64))
        report = compare_work(tip, merge)
        self.assertEqual(report["action"], "observe_only")
        self.assertFalse(report["same_sha"])
        self.assertFalse(report["same_environment"])
        self.assertTrue(report["same_tree"])
        details["required"] = 3
        with self.assertRaises(ValueError):
            compare_work(tip, merge)

    def test_host_root_nested_slice_container_and_missing_limits(self):
        root = self.path.parent
        ram = 8 * 1024**3
        self.assertEqual(v._capacity(4, ram, root, "/"), 1)
        for path in (root, root/"user.slice", root/"user.slice"/"runner"):
            path.mkdir(exist_ok=True)
            (path/"cgroup.controllers").touch()
        group = "/user.slice/runner"
        self.assertEqual(v._capacity(4, ram, root, group), 2)
        (root/"user.slice"/"cpu.max").write_text("150000 100000")
        self.assertEqual(v._capacity(4, ram, root, group), 1)
        (root/"memory.max").write_text(str(ram))
        (root/"memory.current").write_text(str(ram // 2))
        self.assertEqual(v._capacity(4, ram, root, "/"), 1)
        self.assertEqual(v._capacity(4, ram, root, "/../"), 1)


class HostedTimingPublicationTests(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from scripts.regression import hosted_timings as hosted
        self.hosted = hosted
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "relay-timings.json"
        self.env = dict(GITHUB_REPOSITORY="razmazlih/agents-system", GITHUB_EVENT_NAME="push",
                        GITHUB_SHA="a"*40, GITHUB_REF="refs/heads/main")
        self.state = SimpleNamespace(files={}, head=self.env["GITHUB_SHA"], tree="tree")
        self.cases = {"one.js": ["passed", 10], "two.js": ["passed", 2]}
        self.details = dict(stage="branch_tip", tree="tree", required=2, cases=self.cases,
                            inventory=v.digest(sorted(self.cases)), reused=0)
        self.receipt = dict(status="VERIFIED", executed=True, suite="browser", exit_code=0,
                            dirty_before=False, dirty_after=False, commit_sha=self.state.head,
                            verification=self.details)

    def test_main_refresh_and_later_gate_rediscovery(self):
        with patch("time.time", return_value=100):
            for value in (10, 6):
                self.cases["one.js"][1] = value
                self.assertTrue(self.hosted.publish(self.path, self.receipt, self.state, self.env))
        self.assertNotIn("one.js", self.path.read_text())
        groups = {"one": ["one.js"], "two": ["two.js"], "new": ["new.js"]}
        with (patch.object(v, "snapshot", return_value=self.state),
              patch.object(v, "History", side_effect=OSError),
              patch.object(v, "timing_seed", return_value={}),
              patch.object(v, "capacity", return_value=2),
              patch("time.time", return_value=101),
              patch.dict(os.environ, RELAY_TIMING_FILE=str(self.path))):
            plan = v.plan("browser", groups, workers=2, setup=0)
        self.assertEqual(plan.learned, 2)
        self.assertEqual(plan.estimates, {"one": 8, "two": 2, "new": 5})
        self.assertCountEqual(sum(plan.bins, []), groups.keys())

    def test_only_clean_verified_main_push_can_refresh(self):
        for change in [dict(GITHUB_EVENT_NAME="pull_request"), dict(GITHUB_REF="refs/heads/other"),
                       dict(GITHUB_REPOSITORY="other/fork"), dict(GITHUB_SHA="b"*40)]:
            self.assertFalse(self.hosted.publish(self.path, self.receipt, self.state, self.env | change))
        for change in (dict(status="FAILED"), dict(executed=False), dict(dirty_before=True),
                       dict(dirty_after=True), dict(exit_code=1), dict(suite="unit")):
            self.assertFalse(self.hosted.publish(self.path, self.receipt | change, self.state, self.env))
        for change in (dict(reused=1), dict(required=3), dict(invalid=True), dict(stage="merge_tree"),
                       dict(tree="other"), dict(inventory="wrong"), dict(first_nonpass=1),
                       dict(cases=self.cases | {"one.js": ["skipped", 0]})):
            receipt = dict(self.receipt, verification=self.details | change)
            self.assertFalse(self.hosted.publish(self.path, receipt, self.state, self.env))
        self.assertFalse(self.path.exists())

    def test_corrupt_duplicate_oversized_and_linked_inputs_are_misses(self):
        def read():
            return self.hosted.read(self.path, "browser", {}, self.cases, 100)

        self.assertEqual(read(), {})
        data = self.hosted.encode("browser", {}, {"one.js": 10}, {}, 100)
        valid = json.dumps(data)
        for text in ("{", "[]", '{"observed": 100,' + valid[1:]):
            self.path.write_text(text)
            self.assertEqual(read(), {})
        self.path.write_text(valid)
        with patch.object(self.hosted, "MAX_BYTES", 20):
            self.assertEqual(read(), {})
        target = self.path.rename(self.path.with_suffix(".other"))
        self.path.symlink_to(target)
        self.assertEqual(read(), {})
        self.assertFalse(self.hosted.publish(self.path, self.receipt, self.state, self.env))
        self.assertEqual(target.read_text(), valid)

    def test_automatic_publication_to_only_the_selected_runner_file(self):
        env = self.env | dict(RUNNER_TEMP=str(self.path.parent), GITHUB_OUTPUT=str(self.path))
        target = self.path.parent / "relay-timings-browser.json"
        with (patch.dict(os.environ, env), patch.object(v, "snapshot", return_value=self.state)):
            self.hosted.refresh(self.receipt)
            self.assertEqual(self.path.read_text(), "timings_ready=true\n")
            self.assertEqual(len(json.loads(target.read_bytes())["seconds"]), 2)
            with patch.object(self.hosted, "publish", side_effect=OSError):
                self.hosted.refresh(self.receipt)
            self.assertEqual(self.path.read_text(), "timings_ready=true\n")

    def test_integration_mean_and_browser_invalidation(self):
        files = {"tests/test_sample.py": [0o644, "source"], "tests/browser/run.py": [0o644, "runner"]}
        methods = {"tests.test_sample.Case.one": 10, "tests.test_sample.Case.two": 2}
        data = self.hosted.encode("integration", files, methods, {}, 100)
        self.assertEqual(len(data["seconds"]), 1)
        self.assertEqual(self.hosted.decode(data, "integration", files, methods, 101),
                         dict.fromkeys(methods, 6.0))
        data = self.hosted.encode("browser", files, {"one.js": 10}, {}, 100)
        files["tests/browser/run.py"][1] = "changed"
        self.assertFalse(self.hosted.decode(data, "browser", files, self.cases, 101))

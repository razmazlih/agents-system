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

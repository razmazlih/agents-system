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

"""Exercise browser scheduling without launching Chrome or a model."""

import argparse
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.regression import verification
from tests.browser import run


class BrowserScheduleTests(unittest.TestCase):
    def test_inventory_includes_new_files_or_blocks_validation(self):
        run.check_inventory()
        scripts = list(Path(run.__file__).parent.glob("*.js"))
        with patch.object(Path, "glob", return_value=[*scripts, Path("new-flow.js")]):
            with self.assertRaisesRegex(RuntimeError, "disagree"):
                run.check_inventory()

    def execute(self, bins, callback, accepted=True):
        with patch.object(verification, "plan", return_value=SimpleNamespace(bins=bins)), \
                patch.object(verification, "finish", return_value=accepted) as finish, \
                patch.object(run, "identify_runtime"), patch.object(run, "run_flow", side_effect=callback):
            run.run_all(argparse.Namespace(flow="all"), "browser", "cli")
            return finish.call_args.args[1]

    @staticmethod
    def complete(args, browser, cli, records):
        for name in run.GROUPS[args.flow]:
            records[name] = {"seconds": 1, "outcome": "passed"}

    def test_atomic_continuity_and_complete_union(self):
        groups = list(run.GROUPS)
        results = self.execute([groups[::2], groups[1::2]], self.complete)
        self.assertEqual(set(results), {case for group in run.GROUPS.values() for case in group})
        self.assertEqual(run.GROUPS["application"], ["application.js", "application-followup.js"])
        self.assertEqual(run.GROUPS["lab-sequence"], ["dynamic-evaluation.js", "laboratory.js"])
        self.assertEqual(run.GROUPS["chat-research"], ["chat-research.js", "chat-routing.js"])

    def test_duplicate_group_cannot_mask_omission(self):
        groups = list(run.GROUPS)
        with self.assertRaisesRegex(RuntimeError, "Invalid browser schedule"):
            self.execute([[groups[0], *groups[:-1]]], self.complete)

    def test_worker_interruption_or_failed_merge_does_not_pass(self):
        bins = [list(run.GROUPS)]
        with self.assertRaises(TimeoutError):
            self.execute(bins, TimeoutError())
        with self.assertRaisesRegex(RuntimeError, "Browser validation failed"):
            self.execute(bins, self.complete, accepted=False)

    def test_missing_or_reordered_callbacks_block_success(self):
        def reversed_calls(args, browser, cli, records):
            records.update(dict.fromkeys(reversed(run.GROUPS[args.flow])))

        for callback in (reversed_calls, lambda *args: None):
            with self.assertRaisesRegex(RuntimeError, "incomplete or reordered"):
                self.execute([list(run.GROUPS)], callback)

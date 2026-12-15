"""Exercise browser scheduling without launching Chrome or a model."""

import argparse
from pathlib import Path
from types import SimpleNamespace
from threading import Barrier, Lock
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

    def execute(self, bins, callback, accepted=True, flow="scheduled"):
        with patch.object(verification, "plan", return_value=SimpleNamespace(bins=bins)), \
                patch.object(verification, "finish", return_value=accepted) as finish, \
                patch.object(run, "identify_runtime"), patch.object(run, "run_flow", side_effect=callback):
            run.run_all(argparse.Namespace(flow=flow), "browser", "cli")
            return finish.call_args.args[1]

    @staticmethod
    def complete(args, browser, cli, records):
        for name in run.GROUPS[args.flow]:
            records[name] = {"seconds": 1, "outcome": "passed"}

    def test_gate_keeps_one_shared_fixture_and_original_order(self):
        expected = [case for group in run.GROUPS.values() for case in group]
        calls = []

        def shared(args, browser, cli, records):
            calls.append(args.flow)
            for case in expected:
                records[case] = {"seconds": 1, "outcome": "passed"}

        bins = [list(run.GROUPS)]
        self.assertEqual(list(self.execute(bins, shared, flow="all")), expected)
        self.assertEqual(calls, ["all"])
        with self.assertRaisesRegex(RuntimeError, "Invalid browser schedule"):
            self.execute([bins[0][::-1]], shared, flow="all")
        with self.assertRaisesRegex(RuntimeError, "incomplete or reordered"):
            self.execute(bins, lambda *args: None, flow="all")
        with self.assertRaises(TimeoutError):
            self.execute(bins, TimeoutError(), flow="all")
        with self.assertRaisesRegex(RuntimeError, "Browser validation failed"):
            self.execute(bins, shared, accepted=False, flow="all")

    def test_atomic_continuity_and_complete_union(self):
        groups = list(run.GROUPS)
        calls = []
        def complete(args, *rest):
            calls.append(args.flow)
            self.complete(args, *rest)
        results = self.execute([groups[1::2], groups[::2]], complete)
        self.assertEqual(calls[0], "chat")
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

    def test_exclusive_failure_stops_before_parallel_phase(self):
        groups = list(run.GROUPS)
        calls = []

        def fail(args, *rest):
            calls.append(args.flow)
            raise RuntimeError("saved_failure")

        with self.assertRaisesRegex(RuntimeError, "saved_failure"):
            self.execute([groups[1::2], groups[::2]], fail)
        self.assertEqual(calls, ["chat"])

    def test_adaptive_prelude_finishes_before_independent_lanes(self):
        groups = list(run.GROUPS)
        lanes = [groups[:3] + groups[3::2], groups[4::2]]
        calls, lock = [], Lock()
        rendezvous = Barrier(2, timeout=5)

        def complete(args, browser, cli, records):
            with lock:
                calls.append(args.flow)
            if args.flow == "prelude":
                for case in run.ordered_cases(groups[:3]):
                    records[case] = {"seconds": 1, "outcome": "passed"}
                return
            if args.flow in (lanes[0][3], lanes[1][0]):
                rendezvous.wait()
            self.complete(args, browser, cli, records)

        results = self.execute(lanes, complete, flow="adaptive")
        self.assertEqual(calls[0], "prelude")
        self.assertCountEqual(calls[1:], groups[3:])
        self.assertCountEqual(results, run.ordered_cases(groups))
        with self.assertRaisesRegex(RuntimeError, "exclusive"):
            self.execute([list(reversed(lanes[0])), lanes[1]], complete, flow="adaptive")

    def test_adaptive_serial_keeps_shared_fixture_even_after_priority_sort(self):
        def shared(args, browser, cli, records):
            self.assertEqual(args.flow, "all")
            for case in run.ordered_cases(run.GROUPS):
                records[case] = {"seconds": 1, "outcome": "passed"}

        self.execute([list(reversed(run.GROUPS))], shared, flow="adaptive")

    def test_adaptive_interruption_is_terminal(self):
        groups = list(run.GROUPS)
        calls = []

        def crash(args, browser, cli, records):
            calls.append(args.flow)
            if args.flow == "prelude":
                for case in run.ordered_cases(groups[:3]):
                    records[case] = {"seconds": 1, "outcome": "passed"}
            else:
                raise TimeoutError()

        with self.assertRaises(TimeoutError):
            self.execute([groups[:4], groups[4:]], crash, flow="adaptive")
        self.assertNotIn("all", calls)

    def test_first_failure_timing_is_numeric_and_bounded(self):
        from scripts.validation_evidence import browser_failure_metadata
        data = b"RELAY_BROWSER_NONPASS_MS 1234\nRELAY_BROWSER_NONPASS_MS 3000\nRELAY_BROWSER_NONPASS_MS text\n"
        self.assertEqual(browser_failure_metadata(data), {"first_nonpass_seconds": 1.234})

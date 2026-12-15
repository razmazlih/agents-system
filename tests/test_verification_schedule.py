"""Deterministic planning tests, including a synthetic 100-case inventory scaled up."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from scripts.regression.evidence import History
from scripts.regression.schedule import forecast, schedule


class ScheduleTests(unittest.TestCase):
    def test_repeated_run_rebalances_and_surfaces_failure(self):
        groups = {"a": ["a1", "a2"], "b": ["b"], "c": ["c"], "d": ["d"]}
        with tempfile.TemporaryDirectory() as tmp:
            history = History(Path(tmp) / "history")
            cold = schedule(groups, history.read(), workers=2, setup=0)
            state = SimpleNamespace(head="a", tree="b")
            results = {name: {"outcome": "failed" if name == "d" else "passed", "seconds": seconds}
                       for name, seconds in (("a1", 1), ("a2", 1), ("b", 9), ("c", 2), ("d", 1))}
            history.record(state, results)
            history.record(state, results)
            stats = history.read()
            warm = schedule(groups, stats, workers=2, setup=0)
            durations = forecast(groups, stats)
        self.assertEqual(durations["a"], 2)
        self.assertEqual(warm, [["b"], ["d", "a", "c"]])
        self.assertEqual(groups["a"], ["a1", "a2"])
        def wall(plan):
            return max(sum(durations[name] for name in lane) for lane in plan)
        self.assertLess(wall(warm), wall(cold))

    def test_resource_budget_and_break_even(self):
        groups = {name: [name] for name in "abcdefgh"}
        for setup, queue in [(4, 0), (1, 3), (0, 5)]:
            self.assertEqual(schedule(groups, {}, workers=4, setup=setup, queue=queue), [list(groups)])
        self.assertEqual(len(schedule(groups, {}, workers=1, setup=0)), 1)
        self.assertEqual(len(schedule(groups, {}, workers=99, setup=0)), 4)
        for workers, setup in [(True, 0), (0, 1), (1, float("nan")), (1, -1)]:
            with self.assertRaises(ValueError):
                schedule(groups, {}, workers=workers, setup=setup)

    def test_stale_and_corrupt_history_and_new_case(self):
        groups = {name: [name] for name in "abcd"}
        row = dict(runs=2, seconds=6, failures=0, updated=3000000)
        stats = {"a": row, "b": dict(row, seconds=20, updated=1), "c": dict(row, seconds=float("nan"))}
        self.assertEqual(forecast(groups, stats, now=3000000), dict.fromkeys(groups, 3))
        self.assertEqual(forecast(groups, stats, now=2999999), dict.fromkeys(groups, 1))
        self.assertEqual(schedule(groups, stats, workers=1, setup=0, now=3000000), [list("bcda")])
        self.assertEqual(schedule(groups, stats, workers=1, setup=0, now=3000000, risk="docs"), [list(groups)])

    def test_invalid_membership(self):
        for groups in ({}, {"a": []}, {"a": ["x", "x"]}, {"a": ["x"], "b": ["x"]}, {"a": "x"}):
            with self.assertRaises(ValueError):
                schedule(groups, {}, workers=2, setup=0)

    def test_scaled_simulation(self):
        for scale in (10, 100):
            groups = {str(n): [str(n)] for n in range(100 * scale)}
            stats = {case: dict(runs=1, failures=0, seconds=1 + int(case) % 17, updated=1)
                     for case in groups}
            plan = schedule(groups, stats, workers=4, setup=1, now=1)
            self.assertEqual(plan, schedule(groups, stats, workers=4, setup=1, now=1))
            self.assertCountEqual((case for lane in plan for case in lane), groups.keys())
            loads = [sum(stats[case]["seconds"] for case in lane) for lane in plan]
            self.assertEqual(len(loads), 4)
            self.assertLessEqual(max(loads) - min(loads), 1)

    def test_pair_swap_reduces_long_tail(self):
        groups = {name: [name] for name in "abcde"}
        stats = {name: dict(runs=1, seconds=duration, updated=1, failures=0)
                 for name, duration in zip(groups, (8, 7, 6, 5, 4))}
        bins = schedule(groups, stats, workers=2, setup=1, now=1)
        self.assertEqual([sum(stats[name]["seconds"] for name in lane) for lane in bins], [15, 15])

    def test_seed_expiry_and_changed_inputs(self):
        import json
        from unittest.mock import patch
        from scripts.regression.verification import timing_inputs, timing_seed
        files = {"tests/browser/test.js": [0o600, "a"]}
        seed = json.dumps(dict(observed=100, inputs=timing_inputs("browser", files), seconds={"test.js": 12}))
        with patch.object(Path, "read_bytes", return_value=seed), patch("time.time") as now:
            now.return_value = 101
            files["tests/browser/test.js"][0] = 0o644
            self.assertEqual(timing_seed("browser", files)["test.js"]["seconds"], 12)
            self.assertFalse(timing_seed("browser", {**files, "tests/browser/new.js": [0o644, "b"]}))
            now.return_value = 100 + 31*86400
            self.assertFalse(timing_seed("browser", files))

    def test_seed_invalidation_tracks_only_affected_modules_and_shared_inputs(self):
        import json
        from unittest.mock import patch
        from scripts.regression.verification import timing_data, timing_seed

        groups = {"tests.test_a": ["tests.test_a.A.first", "tests.test_a.A.second"],
                  "ops.b.tests.test_b": ["ops.b.tests.test_b.B.third"]}
        durations = dict(zip(sum(groups.values(), []), [10, 20, 3]))
        for tier in ("oci", "integration"):
            files = {"tests/test_a.py": [0o644, "abc"], "ops/b/tests/test_b.py": [0o600, "b"]}
            seed = json.dumps(timing_data(tier, files, durations, 100))
            with patch.object(Path, "read_bytes", return_value=seed), patch("time.time", return_value=101):
                files["tests/test_unrelated.py"] = [0o644, "new"]
                rows = timing_seed(tier, files, groups)
                self.assertCountEqual(rows, durations)
                self.assertEqual(rows["tests.test_a.A.first"]["seconds"], 15 if tier == "integration" else 10)
                files["tests/test_a.py"][1] = "changed"
                self.assertEqual(list(timing_seed(tier, files, groups)), ["ops.b.tests.test_b.B.third"])
                files["requirements.txt"] = [0o644, "changed"]
                self.assertFalse(timing_seed(tier, files, groups))


class HostedTimingTests(unittest.TestCase):
    def setUp(self):
        self.files = {f"tests/test_{key}.py": [0o644, key] for key in "abcd"}
        self.groups = {f"tests.test_{key}": [f"tests.test_{key}.Case.test_method"] for key in "abcd"}
        self.ids = [members[0] for members in self.groups.values()]
        self.times = dict(zip(self.ids, (10.0, 1.0, 9.0, 2.0)))

    def test_hosted_learning_balances_full_inventory_without_results(self):
        import json
        from scripts.regression.hosted_timings import decode, encode

        tier = "integration"
        payload = json.dumps(encode(tier, self.files, self.times, {}, 100))
        self.assertNotIn("test_method", payload)
        data = json.loads(payload)
        self.assertEqual(set(data), {"observed", "inputs", "seconds"})
        self.assertCountEqual(data["seconds"].values(), self.times.values())
        learned = decode(data, tier, self.files, self.ids, 101)
        self.assertEqual(learned, self.times)
        stats = {case: dict(runs=1, failures=0, seconds=value, updated=100)
                 for case, value in learned.items()}
        cold = schedule(self.groups, {}, workers=2, setup=0, now=101)
        warm = schedule(self.groups, stats, workers=2, setup=0, now=101)
        self.assertCountEqual([case for lane in warm for key in lane for case in self.groups[key]], self.ids)

        def wall(plan):
            return max(sum(self.times[self.groups[key][0]] for key in lane) for lane in plan)
        self.assertEqual((wall(cold), wall(warm)), (19, 11))
        changed = {self.ids[0]: 6.0}
        update = encode(tier, self.files, changed, learned, 102)
        self.assertEqual(decode(update, tier, self.files, self.ids, 103), {self.ids[0]: 8.0})

    def test_hosted_hints_follow_discovery_and_module_inputs(self):
        from scripts.regression.hosted_timings import decode, encode

        for tier in ("oci", "integration"):
            with self.subTest(tier=tier):
                data = encode(tier, self.files, self.times, {}, 100)
                files = {**self.files, "tests/test_a.py": [0o644, "edit"], "tests/test_new.py": [0o644, "new"]}
                ids = self.ids[:-1] + ["tests.test_new.Case.test_added"]
                # One edit, one removal and one new case leave two compatible estimates.
                self.assertEqual(decode(data, tier, files, ids, 101), {self.ids[1]: 1.0, self.ids[2]: 9.0})
                files["requirements.txt"] = [0o644, "changed"]
                self.assertEqual(decode(data, tier, files, ids, 101), {})

    def test_hosted_stale_future_and_invalid_timings(self):
        from scripts.regression.hosted_timings import decode, encode
        from scripts.regression.schedule import MAX_AGE

        data = encode("oci", self.files, self.times, {}, 100)
        for now in (99, 101 + MAX_AGE):
            self.assertEqual(decode(data, "oci", self.files, self.ids, now), {})
        key = next(iter(data["seconds"]))
        for bad in (True, -1, float("inf"), float("nan"), "1", None, {"outcome": "passed"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                corrupt = dict(data, seconds={**data["seconds"], key: bad})
                decode(corrupt, "oci", self.files, self.ids, 101)

"""Review hints must not grant permission to drop a behavioral control."""

import json
from pathlib import Path
import tempfile
import unittest

from scripts.regression.lifecycle import audit, recommend


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "tests").mkdir()
        self.path = self.root / "tests/test_sample.py"
        self.path.write_text('''
raise RuntimeError("never import candidate code while reviewing it")
class Guard:
    def test_one(self):
        self.assertEqual(parse("private input"), 3)
    def test_two(self):
        self.assertEqual(parse("private input"), 3)
    def test_two_more(self):
        self.assertNotEqual(parse("private input"), 3)
    def test_three(self):
        self.assertEqual(parse("private input"), 3)
        self.assertTrue(verify())
    def test_calls(self):
        sink.assert_not_called()
''')
        self.registry = {
            f"tests.test_sample.Guard.test_{suffix}": {
                "path": "tests/test_sample.py", "lane": "unit",
                "protected": suffix == "calls", "contracts": ["example.parse"],
            }
            for suffix in ["one", "two", "two_more", "three", "calls"]
        }

    def test_compare_observations_without_equating_setup_names_polarity_or_lanes(self):
        before = self.path.read_bytes()
        first, second, opposite, extra, calls = self.registry
        report = audit(self.registry, {}, root=self.root)
        self.assertNotIn("private input", json.dumps(report))
        self.assertEqual(report["implementation_only_candidates"], [calls])
        groups = {tuple(row["signals"]): row["cases"] for row in report["overlaps"]}
        self.assertEqual(groups, {
            ("identical_body",): [first, second],
            ("shared_assertion",): sorted([first, second, extra]),
        })
        self.registry[second]["lane"] = "integration"
        self.path.write_bytes(before.replace(b"def test_three", b"def dynamic"))
        current = self.path.read_bytes()
        adjusted = audit(self.registry, {}, root=self.root)
        self.assertEqual(adjusted["overlaps"], [])
        self.assertEqual(adjusted["unassessed"], [extra])
        self.assertEqual(self.path.read_bytes(), current)

    def test_only_measured_unprotected_copies_get_cost_hints(self):
        first, second, *_ = self.registry
        good = dict(runs=2, failures=0, seconds=1.0, last="passed")
        history = {first: good, second: dict(good, seconds=12.0)}

        def candidates():
            return [name for row in audit(self.registry, history, root=self.root)["overlaps"]
                    for name in row["higher_cost_candidates"]]

        self.assertEqual(candidates(), [second])
        for changes in (dict(failures=1), dict(runs=1), dict(last="skipped"), dict(seconds=float("nan"))):
            with self.subTest(changes=changes):
                history[first] = dict(good, **changes)
                self.assertEqual(candidates(), [])
        history[first] = good
        self.registry[first]["protected"] = True
        self.assertEqual(candidates(), [])

    def test_incident_lookup_keeps_review_and_paired_controls_even_for_exact_matches(self):
        result = recommend(self.registry, "example.parse")
        self.assertEqual(result["inspect"], sorted(self.registry))
        self.assertEqual(result["protected"], ["tests.test_sample.Guard.test_calls"])
        unknown = recommend(self.registry, "example.parser")
        self.assertEqual(unknown["inspect"], [])
        self.assertNotEqual(unknown["next"], result["next"])
        for row in [result, unknown]:
            self.assertEqual(row["required_controls"], ["fail_on_fault", "pass_on_repair", "independent_review"])

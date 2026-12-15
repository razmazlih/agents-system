"""Held-out changes and negative controls for hosted shadow observations."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.regression import registry, shadow
from scripts.regression.inputs import Snapshot


class ShadowTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.files = {
            "tests/test_totals.py": "from report import total",
            "tests/test_calendar.py": "import calendar",
            "report.py": "from subtotal import total",
            "subtotal.py": "total = 11",
            "plugins.py": "def load(name): return __import__(name)",
            "unmapped_new.py": "amount = 3",
            "security/check.py": "LIMIT = 1",
        }
        for path, source in self.files.items():
            file = self.root / path
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_text(source)

    def measure(self, change, *, fail=False, drift=False):
        class Totals(unittest.TestCase):
            def runTest(self):
                self.assertEqual(11, 11)

        class Calendar(unittest.TestCase):
            def runTest(self):
                self.assertFalse(fail)

        # Use real unittest outcomes with predictable IDs and simulated timings.
        Totals.__module__, Totals.__qualname__ = "tests.test_totals", "Totals"
        Calendar.__module__, Calendar.__qualname__ = "tests.test_calendar", "Calendar"
        state = Snapshot("a" * 40, "b" * 40, self.files, (change,), "linux")

        def run(suite):
            result = unittest.TextTestRunner(stream=io.StringIO(), resultclass=shadow.TimedResult).run(suite)
            self.assertEqual(result.testsRun, 2)
            result.records[Totals().id()]["seconds"] = 0.25
            result.records[Calendar().id()]["seconds"] = 1.5
            return result

        def gate(tier, env):
            lanes = {tier: unittest.TestSuite([Totals(), Calendar()])}
            result = shadow.observe(lanes, (tier,), env["RELAY_SHADOW_REPORT"], run=run)
            return int(not result.wasSuccessful()), b""

        with (patch.object(registry, "ROOT", self.root),
              patch.object(shadow, "snapshot", side_effect=[state, object() if drift else state])):
            return shadow.hosted_gate("unit", {}, gate)

    def test_transitive_change_and_omitted_failure(self):
        code, _, row = self.measure("subtotal.py")
        self.assertEqual((code, row["risk"], row["selected"]), (0, "broad", 1))
        self.assertEqual((row["method_ms"], row["potential_saved_ms"]), (1750, 1500))
        code, _, row = self.measure("subtotal.py", fail=True)
        self.assertEqual((code, row["nonpasses"], row["missed"], row["potential_saved_ms"]), (1, 1, 1, 0))

    def test_dynamic_new_and_protected_inputs(self):
        for change, source, uncertain in (
            ("plugins.py", "from plugins import load", True),
            ("unmapped_new.py", "from report import total", True),
            ("security/check.py", "from security.check import LIMIT", False),
        ):
            with self.subTest(change=change):
                (self.root / "tests/test_totals.py").write_text(source)
                code, _, row = self.measure(change, fail=True)
                self.assertEqual((code, row["risk"], row["selected"], row["missed"]), (1, "full", 2, 0))
                self.assertEqual(bool(row["uncertainties"]), uncertain)

    def test_drift_timeout_or_incompatible_measurements_do_not_claim_savings(self):
        self.assertEqual(self.measure("subtotal.py", drift=True)[2], {"status": "unavailable"})
        valid = self.measure("subtotal.py")[2]
        for code, changes in ((None, {}), (1, {}), (0, {"potential_saved_ms": 3000}),
                              (0, {"method_ms": True}), (0, {"nonpasses": -1})):
            with self.subTest(code=code, changes=changes):
                def gate(tier, env):
                    Path(env["RELAY_SHADOW_REPORT"]).write_text(json.dumps({**valid, **changes}))
                    return code, b""

                self.assertEqual(shadow.hosted_gate("unit", {}, gate), (code, b"", {"status": "unavailable"}))

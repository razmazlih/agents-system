import json
import unittest

from lab.dynamic.cohort import generate
from lab.dynamic.grading import structured_grade
from lab.learning.contracts import LearningError
from lab.learning.receipts import score_case


class LearningReceiptTests(unittest.TestCase):
    def setUp(self):
        self.case = generate("quick", "sanitized-learning-receipts", family_ids=(2,))[0]
        self.strategy = {"mode": "auto", "version": 1, "settings": None}
        self.wire = {
            "id": self.case.public.id,
            "status": "answered",
            "mode": "direct",
            "elapsed_ms": 200,
            "answer": json.dumps(self.case.expected),
            "tokens": 39,
            "calls": 1,
            "usage": {"measured_tokens": 39, "measured_calls": 1, "uncertain_calls": 0},
        }

    def score(self, wire, protocol=2):
        return score_case(self.case, wire, self.strategy, protocol=protocol, max_tokens=12000, max_seconds=60)

    def test_grade_equivalence_and_allowlisted_diagnosis_without_text(self):
        first = next(iter(self.case.expected))
        for answer, reason in (
            (self.wire["answer"], "passed"),
            ("invalid", "invalid_output"),
            ("{}", "missing_fields"),
            (json.dumps({**self.case.expected, first: "private-text"}), "incorrect_values"),
            (json.dumps({**self.case.expected, "private-text": True}), "unexpected_claims"),
        ):
            with self.subTest(reason=reason):
                row = self.score({**self.wire, "answer": answer})
                grade = structured_grade(self.case, answer)
                self.assertEqual(row["passed"], grade.passed)
                self.assertEqual(row["grader_reason"], grade.reason)
                self.assertEqual(row["dimensions"], grade.dimensions)
                self.assertEqual(row["reason"], reason)
                self.assertEqual((row["requested_mode"], row["actual_mode"]), ("auto", "direct"))
                self.assertNotIn("private-text", json.dumps(row))
                self.assertTrue(
                    {"answer", "expected", "inputs", "rubric", "queue_ms", "wall_ms"}.isdisjoint(row)
                )

    def test_unconfirmed_response_preserves_reservation_without_measured_quality(self):
        wire = {
            **self.wire,
            "answer": None,
            "mode": None,
            "status": "timeout",
            "calls": 2,
            "tokens": 400,
            "usage": {"measured_tokens": 39, "measured_calls": 1, "uncertain_calls": 1},
        }
        row = self.score(wire)
        self.assertFalse(row["token_usage_known"])
        self.assertEqual((row["measured_tokens"], row["charged_tokens"]), (39, 400))
        self.assertEqual((row["reason"], row["dimensions"], row["grader_reason"]), ("timeout", {}, None))

    def test_forged_trial_claims_and_impossible_measurements_are_rejected(self):
        for update in (
            {"grader_reason": "passed"},
            {"dimensions": {}},
            {"reason": "security"},
            {"actual_mode": "dynamic"},
            {"mode": "model"},
            {"calls": True},
            {"usage": {**self.wire["usage"], "measured_calls": False}},
            {"usage": {**self.wire["usage"], "measured_tokens": 38}},
            {"usage": {**self.wire["usage"], "raw": "private"}},
            {"usage": {"measured_calls": 0, "measured_tokens": 0, "uncertain_calls": 1}},
        ):
            with self.subTest(update=update), self.assertRaises(LearningError):
                self.score({**self.wire, **update})

    def test_old_unmeasured_receipts_cannot_be_replayed(self):
        legacy = dict(self.wire)
        del legacy["usage"]
        with self.assertRaises(LearningError):
            self.score(legacy, protocol=1)
        with self.assertRaises(LearningError):
            self.score(legacy, protocol=2)
        with self.assertRaises(LearningError):
            self.score(self.wire, protocol=1)

    def test_v2_fixed_routes_cannot_claim_a_dynamic_plan(self):
        self.strategy["mode"] = "direct"
        with self.assertRaises(LearningError):
            self.score({**self.wire, "mode": "dynamic"})

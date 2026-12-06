import unittest

from orchestration.exact_checks import arithmetic_result, has_result, missing_literals
from orchestration.goals import Criterion
from orchestration.verification import evidence_differences, verification


class VerificationTest(unittest.TestCase):
    def test_model_opinions_do_not_become_independent_verdicts(self):
        criterion = Criterion("criterion-1", "Explain the observation.")
        for verdict in ("pass", "fail", "unknown"):
            with self.subTest(verdict=verdict):
                receipt = verification("Explain.", "It froze.", [criterion],
                                       {criterion.id: verdict}, None, False, False)
                self.assertEqual(receipt["status"], "needs_review")
                row, = receipt["criteria"]
                self.assertEqual((row["status"], row["model_verdict"]), ("unverified", verdict))

    def test_anchor_overlap_checks_only_comparable_text(self):
        sources = [{"kind": "worker", "text": "Batch R12 contains 8 items."}]
        for answer, evidence, expected in (
            ("The shipment arrived.", [{"kind": "worker", "text": "It arrived."}], "unverified"),
            ("R12 contains 8 items.", sources, "passed"),
            ("R12 contains 9 items.", sources, "failed"),
        ):
            with self.subTest(expected=expected):
                differences = evidence_differences("Summarize.", [], evidence, answer)
                receipt = verification("Summarize.", answer, (), {}, differences, False, False)
                self.assertEqual(receipt["status"], "needs_review")
                self.assertEqual(receipt["criteria"][0]["status"], expected)

    def test_literal_check_cannot_verify_unchecked_parts_of_goal(self):
        for goal, answer, row_status, full_status in (
            ('Include exactly "READY".', "Status READY", "passed", "passed"),
            ('Write exactly "READY".', "READY", "passed", "passed"),
            ('כתוב בדיוק "מוכן"', "הוא מוכן כעת", "failed", "needs_review"),
            ('Explain the migration and include exactly "READY".', "READY", "passed", "needs_review"),
        ):
            with self.subTest(goal=goal):
                receipt = verification(goal, answer, (), {}, None, False, False)
                self.assertEqual(receipt["status"], full_status)
                self.assertEqual(receipt["criteria"][0]["status"], row_status)
                self.assertEqual(bool(missing_literals(goal, answer)), row_status == "failed")

    def test_arithmetic_requires_an_asserted_result_for_the_requested_calculation(self):
        goal = "Calculate 6 * 7"
        expected = arithmetic_result(goal)
        for answer in ("42%", "I ruled out 42", "6 * 7 = 43 = 42", "6 + 7 = 42",
                       "4**2", "The answer is not 42", "42?", "1 + 41 = 42"):
            with self.subTest(answer=answer):
                self.assertFalse(has_result(answer, expected, goal))
                self.assertEqual(verification(goal, answer, (), {}, None, False, False)["status"], "needs_review")
        for answer in ("42", "6 × 7 = **42**.", "The answer is 42.", "התוצאה היא 42", "`42`"):
            with self.subTest(answer=answer):
                self.assertTrue(has_result(answer, expected, goal))
                self.assertEqual(verification(goal, answer, (), {}, None, False, False)["status"], "passed")

    def test_simulation_and_fallback_cannot_earn_an_overall_pass(self):
        for simulated, fallback, expected in ((True, False, "simulated"), (False, True, "needs_review")):
            receipt = verification("Compute 3 / 2", "1.5", (), {}, None, simulated, fallback)
            self.assertEqual(receipt["status"], expected)
            self.assertEqual(receipt["criteria"][0]["status"], "unverified" if simulated else "passed")

import unittest

from orchestration.exact_checks import arithmetic_result, has_result, missing_literals, response_format
from orchestration.goals import Criterion
from orchestration.verification import evidence_differences, verification


class VerificationTest(unittest.TestCase):
    def test_explicit_scalar_formats_check_the_entire_candidate(self):
        for goal, kind, raw, expected in (
            ("What is printed? Give only the number.", "number", "The answer is **-3.5**.", "-3.5"),
            ("ענה במספר שלם בלבד.", "integer", "-9", "-9"),
            ("כמה הגיעו? ענה בספרה בלבד.", "digit", "3", "3"),
            ("Classify the signal in one word.", "word", "`stable`", "stable"),
            ("סווג את הצבע. ענה במילה אחת.", "word", "כָּחוֹל", "כָּחוֹל"),
            ("Choose a location. Give just the chosen name.", "name", "New York", "New York"),
            ("שם הקובץ השתנה. מהו השם העדכני? ענה בשם בלבד.", "name",
             "שם הקובץ העדכני הוא גפן.", "גפן"),
            ("Source [D2] observed rain. Return only its ID.", "identifier", "[D2]", "D2"),
            ("מהי שעת ההגעה? ענה בשעה בלבד בפורמט HH:MM.", "time", "**08:04**", "08:04"),
        ):
            with self.subTest(goal=goal):
                contract = response_format(goal)
                self.assertEqual(contract.kind, kind)
                self.assertTrue(contract.guidance)
                self.assertEqual(contract.check(raw), (expected, None))
        for goal, invalid in (
            ("Give one number only.", "It was 7, but might be 9."),
            ("Give one number only.", "42%"),
            ("Return only the integer.", "4.5"),
            ("ענה בספרה בלבד.", "10"),
            ("Reply with one word.", "may be"),
            ("Return only the name.", "It may be Alice."),
            ("Return only its ID.", "[R1] or [R2]"),
            ("Return the time only in HH:MM.", "25:35"),
        ):
            with self.subTest(goal=goal, invalid=invalid):
                answer, issue = response_format(goal).check(invalid)
                self.assertEqual(answer, invalid)
                self.assertTrue(issue)

    def test_format_detection_abstains_on_examples_conditional_or_open_prose(self):
        for goal in ('Translate "Please reply with one word." into Hebrew.',
                     'Write exactly "Give only the number."',
                     "Explain how to give a number only when the field is populated.",
                     "Give a number and explain your reasoning.", "What is JSON?",
                     "Give an explanation of why a single word can be ambiguous.",
                     "Return only the number if known, otherwise explain.", "Answer in one word or explain if uncertain.",
                     "If it fails, return only the name. Otherwise explain the result.",
                     "Return only the number and its units.", "הסבר איך לכתוב שם בלבד."):
            with self.subTest(goal=goal):
                self.assertIsNone(response_format(goal))

    def test_json_keeps_original_data_and_checks_explicit_keys_and_types(self):
        goal = "החזר אובייקט JSON בלבד עם השדות town בעברית ו־count כמספר."
        contract = response_format(goal)
        payload = '{"town":"יפו", "count":3}'
        self.assertEqual(contract.kind, "json_object")
        self.assertIn("town", contract.guidance)
        self.assertEqual(contract.check("```json\n" + payload + "\n```"), (payload, None))
        for invalid in ('{"עיר":"יפו","count":3}', '{"town":"יפו","count":true}',
                        '{"town":"יפו","count":3,"count":4}', '{"town":"יפו","count":NaN}',
                        "Here is the JSON: " + payload, "[3]"):
            with self.subTest(invalid=invalid):
                answer, issue = contract.check(invalid)
                self.assertEqual(answer, invalid)
                self.assertTrue(issue)

        schema = ('{"type":"object","properties":{"item":{"type":"string"},"qty":{"type":"integer"}},'
                  '"required":["item"],"additionalProperties":false}')
        structured = response_format("Return only JSON matching this schema: " + schema)
        self.assertEqual(structured.check('{"item":"salt"}'), ('{"item":"salt"}', None))
        for invalid in ('{"item":1}', '{"qty":3}', '{"item":"salt","qty":"1"}', '{"item":"salt","extra":0}'):
            self.assertTrue(structured.check(invalid)[1])
        array = response_format("Return a JSON array of the codes, without prose.")
        self.assertEqual(array.check('["Q", "R"]'), ('["Q", "R"]', None))
        self.assertTrue(array.check('{"code":"Q"}')[1])
        for goal in ("Return only a JSON object with the field name in Hebrew.",
                     "Return only JSON with the field name in Hebrew.",
                     "החזר אובייקט JSON בלבד עם השדה name בעברית."):
            contract = response_format(goal)
            self.assertTrue(contract.check('{"שם":"רות"}')[1])
            self.assertEqual(contract.check('{"name":"רות"}'), ('{"name":"רות"}', None))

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

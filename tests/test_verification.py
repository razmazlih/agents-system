import unittest

from orchestration.evidence_values import bind_evidence_value, evidence_lookup_query

from orchestration.exact_checks import (
    arithmetic_result, contradictory_equation, has_result, missing_literals, response_format,
)
from orchestration.goals import Criterion
from orchestration.verification import evidence_differences, verification


class BoundValueTest(unittest.TestCase):
    goal = "Search the shared notes for the Orion calibration label. Return only the identifier."

    def bind(self, goal, sources=()):
        return bind_evidence_value(goal, response_format(goal), sources)

    def test_note_body_binds_requested_field_and_sources(self):
        note = {"kind": "note", "id": "note-1", "title": "Old code ORI-7", "text": "The Orion calibration label is ORI-32."}
        corroboration = {"kind": "memory", "id": "memory-1", "text": "Orion calibration label: ORI-32"}
        self.assertEqual(evidence_lookup_query(self.goal, response_format(self.goal)), "Orion calibration label")
        bound = self.bind(self.goal, [note, corroboration, note])
        self.assertEqual((bound.value, bound.field, bound.origin, bound.source_ids),
                         ("ORI-32", "Orion calibration label", "recorded_evidence", ("note-1", "memory-1")))
        conflict = self.bind(self.goal, [note, {**corroboration, "text": "Orion calibration label: ORI-89"}])
        self.assertEqual((conflict.value, conflict.origin, conflict.source_ids),
                         (None, "conflicting_evidence", ("note-1", "memory-1")))
        self.assertIsNone(self.bind(self.goal, [note, {**corroboration, "text": "The Orion calibration label is not ORI-32."}]))

    def test_occurrence_metadata_instructions_and_worker_opinions_are_not_bindings(self):
        note = {"kind": "note", "id": "ORI-32", "title": "The Orion calibration label is ORI-32.",
                "text": "The Orion calibration label is ORI-32."}
        for wrong in (
            {**note, "text": ""}, {**note, "id": ""},
            {**note, "kind": "worker"}, {**note, "simulated": True}, {**note, "truncated": True},
            {**note, "kind": "memory", "trust": "model_assumption"},
            {**note, "kind": "memory", "trust": "untrusted"},
            {**note, "text": "The Vega calibration label is ORI-32."},
            {**note, "text": "The Orion transport label is ORI-32."},
            {**note, "text": "For the Orion calibration label return ORI-32."},
            {**note, "text": "Old example: The Orion calibration label is ORI-32."},
            {**note, "text": "The Orion calibration label is ORI-32 or ORI-81."},
            {**note, "text": "Orion calibration label: unknown."},
        ):
            with self.subTest(wrong=wrong):
                self.assertIsNone(self.bind(self.goal, [wrong]))
        for goal in ("Search the shared notes for a possible Orion issue. Return only the identifier.",
                     "Quote this text: '" + self.goal + "'",
                     self.goal + " Then explain the provenance."):
            self.assertIsNone(evidence_lookup_query(goal, response_format(goal)))

    def test_explicit_current_user_correction_has_scope_and_precedence(self):
        goal = "תיקון: שם הקובץ הוא גפן. מהו השם העדכני? ענה בשם בלבד."
        stale = {"kind": "note", "id": "old", "text": "שם הקובץ הוא ברוש."}
        result = self.bind(goal, [stale])
        self.assertEqual((result.value, result.origin, result.source_ids), ("גפן", "current_user", ()))
        english = "Correction: the project name is Willow. What is the current project name? Give only the name."
        self.assertEqual(self.bind(english).value, "Willow")
        for wrong in (goal.replace("השם העדכני", "שם הפרויקט"), goal.replace("הוא גפן", "אינו גפן"),
                      goal.replace("שם הקובץ הוא", "שם הקובץ הקודם הוא"),
                      goal.replace("הוא גפן", "הוא גפן או ברוש"), "בדוק את הציטוט הזה: " + goal):
            self.assertIsNone(self.bind(wrong, [stale]))
        self.assertIsNone(self.bind("מהו השם העדכני? ענה בשם בלבד.", [{**stale, "text": goal}]))

    def test_dates_and_units_do_not_receive_an_identifier_binding(self):
        for goal, text in (
            ("Search the shared notes for the Orion shipment date. Return only the identifier.",
             "The Orion shipment date is 2025-11-14."),
            ("Search the shared notes for the Orion shipment weight. Return only the number.",
             "The Orion shipment weight is 19 kg."),
            (self.goal, "The Orion calibration label is 19 kg."),
        ):
            with self.subTest(goal=goal, text=text):
                self.assertIsNone(self.bind(goal, [{"kind": "note", "id": "record-3", "text": text}]))

    def test_scoped_numeric_and_time_assignments_preserve_values_and_abstain_on_ambiguity(self):
        for field, suffix, value in (
            ("Orion deviation", "Return only the number.", "-2.75"),
            ("Orion balance", "Return one integer only.", "-19"),
            ("Orion phase", "Return only the digit.", "3"),
            ("Orion opening time", "Return only the time in HH:MM.", "09:27"),
        ):
            goal = f"Search the shared notes for the {field}. {suffix}"
            with self.subTest(goal=goal):
                source = {"kind": "note", "id": "receipt", "text": f"The {field} is {value}."}
                self.assertEqual(self.bind(goal, [source]).value, value)
                self.assertIsNone(self.bind(goal, [{**source, "text": f"The {field} is not {value}."}]))
        goal = "Search the project notes for the audit total. Give only the number."
        source = {"kind": "note", "id": "first", "text": "Audit total: 0.50"}
        second = {**source, "id": "second", "text": "Audit total: 1/2"}
        self.assertEqual(self.bind(goal, [source, second]).value, "0.50")
        self.assertEqual(self.bind(goal, [source, {**second, "text": "Audit total: 5"}]).origin, "conflicting_evidence")
        self.assertIsNone(self.bind(goal, [{**source, "text": "Audit total: 1e9000000000000"}]))


class VerificationTest(unittest.TestCase):
    def test_assistant_claim_cannot_validate_a_new_number_in_synthesis(self):
        claim = {"role": "assistant", "content": "Budget 5700"}
        guess = {"kind": "memory", "trust": "model_assumption", "text": "Budget 5700"}
        self.assertEqual(evidence_differences("Summarize", [claim], [guess], "5700")["added"], ["5700"])
        self.assertEqual(evidence_differences("Summarize", [{**claim, "role": "user"}], [], "5700")["added"], [])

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
            ("### 1. Contents\n**2)** R12 contains 8 items.", sources, "passed"),
            ("**1. Contents**\n2) R12 contains 8 items.", sources, "passed"),
            ("**1.** R12 contains 8 items and 9 samples.", sources, "failed"),
            ("### 11.5 packages\nR12 contains 8 items.", sources, "failed"),
            ("**17** samples. R12 contains 8 items.", sources, "failed"),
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

    def test_checked_derivations_are_bound_to_the_entire_answer_and_expression(self):
        from orchestration.conversation_math import math_request

        request = math_request("Show me how you calculated that", ["Compute 2(3+5)^2"])
        self.assertEqual(request.calculation.value, 128)
        answer = request.message()
        self.assertIn("8 ^ 2 = 64", answer)
        for goal, output, expected in (
            (request.expression, answer, "passed"),
            (request.expression, answer.replace("= 64", "= 32"), "failed"),
            (request.expression, answer.replace("128", "127"), "failed"),
            ("Calculate 2^7", answer, "failed"),
        ):
            result = verification(goal, output, (), {}, None, False, False, math_request=request)
            self.assertEqual(result["criteria"][0]["status"], expected)
            self.assertEqual(result["status"], "passed" if expected == "passed" else "needs_review")
        self.assertTrue(has_result("20 * 80^10 = 214748364800000000000", 20 * 80**10, "20 × 80¹⁰"))
        self.assertFalse(has_result("2^7 = 128", 128, "2(3+5)^2"))
        self.assertIsNone(math_request("Show the steps", ["2^7", "Explain mountains."]))
        self.assertIsNone(math_request("2+3!", []))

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

    def test_wrong_standalone_equation_preserves_claim_and_exact_result(self):
        for expression, reported, expected in (
            ("39 divided by 3", "11", "13"), ("16 ועוד 29", "44", "45"),
            ("2.5  ×  3", "7.0", "15/2"), ("14 ÷ 4", "3/2", "7/2"),
            ("−7 − 3", "−4", "-10"), ("4*0", "4", "0"),
        ):
            with self.subTest(expression=expression):
                self.assertEqual(contradictory_equation(f"{expression} = {reported}"), {
                    "expression": expression, "reported": reported, "expected": expected,
                })

    def test_equation_check_abstains_on_correct_or_ambiguous_answers(self):
        for answer in (
            "39 divided by 3 = 13", "16 ועוד 29 = 45", "0.1 + 0.2 = 0.30", "14 ÷ 4 = 7/2",
            "4*0=0", "−7 − 3 = -10", "3 = 4", "3 = 2 + 2", "3 + 2 = 4 = 5",
            "3 + 2 - 1 = 5", "3**2=6", "2 ^ 8 = 16", "2023-12-04=5", "12/03=5",
            "2 / 0 = 3", "1 + 4 = 2/0", "5 ÷ 3 = 1.67", "1.7 כפול 2 = 3",
            "5 / 2 ≈ 3", "9 + 4 = about 12", "3 + 2 = 4 בקירוב", "3 + 2 = 4%",
            "3 kg + 2 kg = 4 kg", "3 + 2 = 4 ש״ח", "3 + 2 = $4", "3 + 2 = 4?",
            "If 3 + 2 = 4", "3 + 2 = 4 is wrong", "אם 3 + 2 = 4", "3 + 2 = 4 זו טעות",
            "Incorrect example:\n3 + 2 = 4", "3 + 2 = 4\nזו טעות", "3 + 2 = 4\n3 + 2 = 5",
            "“3 + 2 = 4”", "> 3 + 2 = 4", "**3 + 2 = 4**", "3 + 2 = *4*", "`3 + 2 = 4`",
            "Compute 3 + 2 = 4", "3 then add 2 = 4", "3 ואז הוסף 2 = 4", "3 + 2\n= 4",
            "1. 3 + 2 = 4", "- 3 + 2 = 4", "\t3 + 2 = 4", "    3 + 2 = 4",
            "~~~\n3 + 2 = 4\n~~~", "3 + 2 = 4" + " " * 1000, "1" * 500 + "+2=4",
        ):
            with self.subTest(answer=answer):
                self.assertIsNone(contradictory_equation(answer))

    def test_simulation_and_fallback_cannot_earn_an_overall_pass(self):
        for simulated, fallback, expected in ((True, False, "simulated"), (False, True, "needs_review")):
            receipt = verification("Compute 3 / 2", "1.5", (), {}, None, simulated, fallback)
            self.assertEqual(receipt["status"], expected)
            self.assertEqual(receipt["criteria"][0]["status"], "unverified" if simulated else "passed")

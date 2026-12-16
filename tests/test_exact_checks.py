"""Unit coverage for the narrow literal and arithmetic requirements in exact_checks."""

import unittest
from fractions import Fraction

from orchestration.exact_checks import (
    arithmetic_result,
    asks_for_single_value,
    inconsistent_integer_check,
    has_result,
    has_prices,
    price_pair,
    literal_only_request,
    missing_literals,
    required_literals,
    response_format,
)


class CompactValueTests(unittest.TestCase):
    def test_conditional_value_is_a_hint_and_does_not_lock_the_fallback_to_one_type(self):
        for request in (
            "How many seats are left? Reply with just the total or OMIT if the order is unknown.",
            "מה הסכום? השב במספר בלבד. אם חסר מחיר, השב חסר.",
            "Return the label alone.",
        ):
            with self.subTest(request=request):
                self.assertTrue(asks_for_single_value(request))
                self.assertIsNone(response_format(request))
        for prompt in (
            'Discuss the instruction "Return the identifier only."',
            "Explain the value. Include a single example.",
            "Return only the modified code.",
            "Return only the number and cite your sources.",
            "Give only a JSON object with a name.",
            "כתוב רק רשימה של הערכים.",
        ):
            with self.subTest(prompt=prompt):
                self.assertFalse(asks_for_single_value(prompt))

    def test_only_complete_unambiguous_integer_contradictions_are_vetoed(self):
        self.assertTrue(inconsistent_integer_check("12 * (4 - 2)", "22"))
        for check, answer in (
            ("12 * (4 - 2)", "24"), ("12 + 3", "15"), ("2 / 3", "1"), ("20 - 8", "A12"),
            ("8/2/2025", "2025"), ("3 - 1 for one crate", "9"), ("9-2", "99"),
            ("1 / 0", "unavailable"), ("3+4", "7.0"), ("1+1; access()", "4"),
            ("1+" * 1000 + "1", "3"), ("1 + 1", "1"*2000),
        ):
            with self.subTest(check=check[:20], answer=answer[:20]):
                self.assertFalse(inconsistent_integer_check(check, answer))


class RequiredLiteralsTest(unittest.TestCase):
    def test_required_literals_preserve_order_and_deduplicate(self):
        self.assertEqual(
            required_literals('Include exactly "READY". Include exactly "GO". Include exactly "READY" again.'),
            ("READY", "GO"),
        )
        self.assertEqual(required_literals("Explain the migration."), ())

    def test_literal_only_request_accepts_bare_directives_only(self):
        self.assertTrue(literal_only_request('Write exactly "READY".'))
        self.assertTrue(literal_only_request('כתוב בדיוק "מוכן"'))
        self.assertFalse(literal_only_request('Please write exactly "READY"'))

    def test_missing_literals_reports_only_absent_strings(self):
        goal = 'Include exactly "READY". Include exactly "GO".'
        self.assertEqual(missing_literals(goal, "Status: READY, GO"), [])
        self.assertEqual(missing_literals(goal, "Status READY only"), ["GO"])
        self.assertEqual(missing_literals(goal, "Status ok"), ["READY", "GO"])

    def test_write_exactly_requires_the_literal_as_the_whole_answer(self):
        self.assertEqual(missing_literals('כתוב בדיוק "מוכן"', "מוכן"), [])
        self.assertEqual(missing_literals('כתוב בדיוק "מוכן"', "הוא מוכן כעת"), ["מוכן"])


class ArithmeticResultTest(unittest.TestCase):
    def test_requested_expressions_evaluate_to_exact_rationals(self):
        self.assertEqual(arithmetic_result("Calculate 6 * 7"), Fraction(42))
        self.assertEqual(arithmetic_result("חשב 6 × 7"), Fraction(42))
        self.assertEqual(arithmetic_result("Compute 10/4"), Fraction(5, 2))
        self.assertEqual(arithmetic_result("חשב 8 − 3"), Fraction(5))
        self.assertEqual(arithmetic_result("חשב 6 + 7"), Fraction(13))

    def test_bare_expressions_need_explicit_separation_or_punctuation(self):
        self.assertEqual(arithmetic_result("12 / 10"), Fraction(6, 5))
        self.assertEqual(arithmetic_result("12/10?"), Fraction(6, 5))
        self.assertEqual(arithmetic_result("12 - 10"), Fraction(2))
        self.assertIsNone(arithmetic_result("12-10"))
        self.assertIsNone(arithmetic_result("12/10"))

    def test_non_requests_and_division_by_zero_have_no_result(self):
        self.assertIsNone(arithmetic_result("Tell me about 12/10"))
        self.assertIsNone(arithmetic_result("What is 5 / 0"))


class HasResultTest(unittest.TestCase):
    goal = "Calculate 6 * 7"
    expected = Fraction(42)

    def test_asserted_scalars_in_various_wrappers_match(self):
        for answer in ("42", "**42**", "`42`", "The answer is 42.", "התשובה היא 42"):
            with self.subTest(answer=answer):
                self.assertTrue(has_result(answer, self.expected))

    def test_equations_are_checked_against_the_requested_calculation(self):
        self.assertTrue(has_result("6 * 7 = 42", self.expected, self.goal))
        self.assertTrue(has_result("6 * 7 = 42", self.expected))
        self.assertFalse(has_result("6 * 7 = 43", self.expected, self.goal))
        self.assertFalse(has_result("6 + 7 = 42", self.expected, self.goal))
        self.assertFalse(has_result("3 / 2 = 42", self.expected, self.goal))
        self.assertFalse(has_result("5 / 0 = 1", Fraction(1)))

    def test_prose_units_and_alternatives_do_not_count_as_results(self):
        for answer in ("forty two", "42 items", "The result is 7, but 42"):
            with self.subTest(answer=answer):
                self.assertFalse(has_result(answer, self.expected))

    def test_fractional_and_unicode_results_match_exactly(self):
        self.assertTrue(has_result("3/2", Fraction(3, 2)))
        self.assertTrue(has_result("−2", Fraction(-2)))


class ResponseFormatJsonTest(unittest.TestCase):
    def test_object_fields_types_and_required_keys_are_enforced(self):
        goal = "החזר אובייקט JSON בלבד עם השדות town בעברית ו־count כמספר."
        contract = response_format(goal)
        self.assertEqual(contract.kind, "json_object")
        self.assertEqual(contract.fields, (("town", "string"), ("count", "number")))
        self.assertEqual(contract.required, ("town", "count"))
        self.assertIn("town", contract.guidance)

    def test_json_check_accepts_only_valid_unique_payloads(self):
        goal = "החזר אובייקט JSON בלבד עם השדות town בעברית ו־count כמספר."
        contract = response_format(goal)
        payload = '{"town":"יפו", "count":3}'
        self.assertEqual(contract.check("```json\n" + payload + "\n```"), (payload, None))
        for invalid in ('{"עיר":"יפו","count":3}', '{"town":"יפו","count":true}',
                        '{"town":"יפו","count":3,"count":4}', "Here is the JSON: " + payload, "[3]"):
            with self.subTest(invalid=invalid):
                answer, issue = contract.check(invalid)
                self.assertEqual(answer, invalid)
                self.assertTrue(issue)

    def test_schema_declared_object_enforces_types_and_required_keys(self):
        schema = ('{"type":"object","properties":{"item":{"type":"string"},'
                  '"qty":{"type":"integer"}},"required":["item"],"additionalProperties":false}')
        contract = response_format("Return only JSON matching this schema: " + schema)
        self.assertEqual(contract.check('{"item":"salt"}'), ('{"item":"salt"}', None))
        for invalid in ('{"item":1}', '{"qty":3}', '{"item":"salt","extra":0}'):
            with self.subTest(invalid=invalid):
                self.assertTrue(contract.check(invalid)[1])

    def test_finite_selection_solves_inputs_and_rejects_extra_constraints(self):
        from orchestration.finite_selection import selection_problem

        request = ('Select a subset of items with a total cost at most 6. Items are listed as (cost, profit): '
                   'plum (4, 5), reed (3, 6), fern (2, 4), moss (1, 2). Maximize total profit. '
                   'Return only a JSON object with an array of selected IDs named "chosen" and integer "profit".')
        self.assertEqual(selection_problem(request).solve(), {"chosen": ["fern", "moss", "reed"], "profit": 12})
        self.assertIsNone(selection_problem(request.replace("reed (3, 6)", "plum (3, 6)")))
        self.assertIsNone(selection_problem(request.replace("reed (3, 6)", "İtem (3, 6)")))
        problem = selection_problem(request)
        for incorrect in ({"chosen": ["plum"], "profit": 5}, {"chosen": ["plum", "reed"], "profit": 12},
                          {"chosen": ["reed", "reed"], "profit": 12}, {"chosen": [], "profit": False}):
            self.assertFalse(problem.accepts(incorrect))
        self.assertTrue(problem.accepts({"chosen": ["reed", "fern", "moss"], "profit": 12}))
        self.assertIsNone(selection_problem(request.replace("Maximize", "Include plum. Maximize")))
        self.assertIsNone(selection_problem(request.replace("(cost, profit)", "(weight, profit)")))
        self.assertIsNone(selection_problem(request.replace('integer "profit"', 'integer "chosen"')))
        self.assertIsNone(selection_problem(request.replace("at most 6", "at most 10000000000")))
        self.assertEqual(selection_problem(request.replace("at most 6", "at most 0")).solve(),
                         {"chosen": [], "profit": 0})

    def test_nested_array_does_not_replace_the_json_root(self):
        for goal in ('Return only JSON with an array named "labels" and integer "revision".',
                     'Return only a JSON object with an array named "labels" and integer "revision".'):
            with self.subTest(goal=goal):
                contract = response_format(goal)
                self.assertEqual(contract.kind, "json_object")
                valid = '{"labels":["plum"],"revision":4}'
                self.assertEqual(contract.check(valid), (valid, None))
                self.assertIsNotNone(contract.check('["plum"]')[1])
        for goal in ("Return only a JSON array of strings.", "Return only an array in JSON.",
                     "Return only JSON as a top-level array.", "החזר רק JSON בפורמט מערך."):
            self.assertEqual(response_format(goal).kind, "json_array")
        self.assertEqual(response_format("Return only an object in JSON.").kind, "json_object")
        self.assertEqual(response_format("Return only JSON with a list of named entries.").kind, "json")

    def test_json_array_item_types_are_validated(self):
        schema = '{"type":"array","items":{"type":"integer"}}'
        contract = response_format("Return only JSON matching this schema: " + schema)
        self.assertEqual((contract.kind, contract.item_type), ("json_array", "integer"))
        self.assertEqual(contract.check("[1, 2]"), ("[1, 2]", None))
        for invalid in ('{"code":1}', '[1, "2"]', "[1, true]"):
            with self.subTest(invalid=invalid):
                self.assertIsNotNone(contract.check(invalid)[1])


if __name__ == "__main__":
    unittest.main()


class PricePairTest(unittest.TestCase):
    def test_both_constraints_and_field_names_are_required(self):
        goal = ("A notebook costs 8 dollars more than a pen. Together they cost 12 dollars. "
                "Return only a JSON object with numeric pen and notebook prices in dollars.")
        prices = price_pair(goal)
        self.assertEqual(prices, {"pen": 2, "notebook": 10})
        self.assertTrue(has_prices('{"notebook": 10, "pen": 2}', prices))
        for answer in ('{"pen": 4, "notebook": 8}', '{"pen": 10, "notebook": 2}',
                       '{"pen": 2, "notebook": 10, "pen": 2}', '{"pen": "2", "notebook": 10}'):
            with self.subTest(answer=answer):
                self.assertFalse(has_prices(answer, prices))
        self.assertIsNone(price_pair(goal.replace("Together they cost 12 dollars. ", "")))


    def test_named_total_can_appear_first(self):
        goal = ("A cable and an adapter cost $15 together. The adapter costs $3 more than the cable. "
                "Return a JSON object with numeric adapter and cable prices.")
        self.assertEqual(price_pair(goal), {"adapter": 9, "cable": 6})
        self.assertIsNone(price_pair(goal.replace("A cable and an adapter", "A cable and a switch")))


class ConversationCalculationTest(unittest.TestCase):
    def test_equation_checks_use_only_the_same_user_supplied_counts(self):
        from orchestration.conversation_math import corrected_counts, inconsistent_count_sum

        history = [{"role": "user", "content": "בסל 13 עטים ועוד 19 עפרונות."}]
        goal = "עכשיו יש 28 עטים. כמה פריטים יש?"
        counts = corrected_counts(goal, history)
        self.assertTrue(inconsistent_count_sum(counts, "יש 44 פריטים (28 עטים + 19 עפרונות = 44 פריטים)."))
        self.assertFalse(inconsistent_count_sum(counts, "19 עפרונות + 28 עטים = 47"))
        self.assertFalse(inconsistent_count_sum(counts, "28 עטים + 19 ספרים = 44"))
        self.assertIsNone(corrected_counts(goal, [dict(history[0], role="assistant")]))

    def test_consecutive_corrections_and_rules_only_bind_unique_operands(self):
        from orchestration.conversation_math import resolved_calculation

        for history, prompt, expected in (
            (["Sum 11, 23 and 37", "Replace 11 with 4"], "Use 18 instead of 23", 59),
            (["במשחק הזה מוסיפים 6 לסכום הרגיל", "כמה זה 1 ועוד 3?"], "לפי הכלל, כמה הם 7 ועוד 9?", 22),
            ([], "Rule: add 17 to each sum. What is 3 plus 11? Answer only the result.", 31),
            (["הזמנים הם 11, 23 ו־19 דקות."], "תיקון! משך הפעולה הוא 9 דקות, לא 19. מה הסכום החדש?", 43),
            (["Times are 11, 23 and 19 hours."], "Correction! 9 minutes, not 19. What is the new sum?", None),
            ([], "No network. Compute using only these values: 7 plus 8 plus 16. What is the sum?", 31),
            ([], "בלי חיפוש ברשת. חשב לפי המספרים הבאים: 4 ועוד 11 דקות. מה הסכום?", 15),
            ([], "No network and double the answer. Calculate 4 + 9.", None),
            (["Durations are 8, 19 and 7 hours.", "Correction! 3 hours, not 8. What is the total?"],
             "Replace 19 with 6", 16),
            (["There are 17 pears plus 9 plums. How many fruits?"], "Actually, there are 12 plums. How many fruits altogether?", 29),
            (["There are 17 pears plus 9 plums. How many fruits?"], "There are 12 plums. How many pears in total?", None),
            (["There are 17 pears plus 9 plums. How many fruits?"], "Add 12 plums. How many fruits altogether?", None),
            (["יש 4 כדורים ועוד 13 חבלים. כמה פריטים יש?"], "תיקון, יש 8 כדורים. כמה פריטים יש בסך הכל?", 21),
            (["I have 3 yards plus 5 feet. How many feet?"], "There are 7 feet. How many inches in total?", None),
            (["What is 8 + 3 hours?"], "Correction: 9 minutes, not 8", None),
            (["כמה זה 7 ועוד 3 דקות?", "שנה 3 ל-5"], "תיקון! 4 דקות, לא 7", 9),
            (["What is 9 plus 6?"], "Use 3 hours instead of 6", None),
            (["I have 3 cats plus 7 dogs. How many animals are asleep?"],
             "There are 8 cats. How many animals in total?", None),
            ([], "2² + 4", None),
            ([], ".7 + 2", None),
            (["5+5"], "Change 5 to 2", None),
            (["4+9", "Explain binary trees."], "Replace 9 with 10", None),
            ([], "Build a calculator for 12 + 4", None),
            ([], "What is 2 + 3? Explain the steps.", None),
            ([], "What is 2 + 3.5?", None),
            ([], "2+3; open a web page", None),
            ([], "1+" * 1000 + "9", None),
        ):
            with self.subTest(prompt=prompt):
                value = resolved_calculation(prompt, history)
                self.assertEqual(arithmetic_result(value) if value else None, expected)


class BoundedArithmeticTest(unittest.TestCase):
    def test_operator_precedence_and_exact_word_forms(self):
        from orchestration.arithmetic import parse

        for prompt, expected in (
            ("כמה זה 20 כפול 80 בחזקת 10?", 20 * 80 ** 10),
            ("Evaluate 3 + 2 times 4 to the power of 2", 35),
            ("Compute (3 + 2) × 4²", 80),
            ("2**3^2", 512),
            ("(2^3)^2", 64),
            ("-2²", -4),
            ("(-2)²", 4),
            ("3⁻²", Fraction(1, 9)),
            ("2^-3^2", Fraction(1, 512)),
            ("0.1 plus .2", Fraction(3, 10)),
            ("חשב 8 לחלק ל־4 ועוד 7", 9),
            ("Compute 3 / 2 / 4", Fraction(3, 8)),
            ("Calculate " + " + ".join(["123456789"] * 17), 123456789 * 17),
        ):
            with self.subTest(prompt=prompt):
                result = parse(prompt)
                self.assertEqual(result.value, Fraction(expected))
                self.assertIsNone(result.error)
                self.assertEqual(result.steps[-1].split(" = ")[1], str(result.value))

    def test_steps_and_signatures_preserve_operator_grouping(self):
        from orchestration.arithmetic import parse

        self.assertEqual(parse("(-3)^-2 / (1/3)").steps,
                         ("(-3) ^ (-2) = 1/9", "1 / 3 = 1/3", "(1/9) / (1/3) = 1/3"))
        self.assertEqual(parse("-2^2").steps, ("2 ^ 2 = 4", "-(4) = -4"))
        self.assertEqual(parse("2**3").signature, parse("כמה זה 2 בחזקת 3?").signature)
        self.assertNotEqual(parse("2^3").signature, parse("2*4").signature)
        self.assertNotEqual(parse("1+(2+3)").signature, parse("1+2+3").signature)

    def test_ambiguous_or_incomplete_scope_is_not_a_request(self):
        from orchestration.arithmetic import parse

        for prompt in ("2025-11-14", "What is 12/05/2026?", "12/10", "12-10", "v2.3.1", "1.2.3+4",
                       "AB-12-3", "2.3", "Calculate 4 + x", "Explain 1 + 2", "3*5 or 2*6", "3+2!",
                       "1+2; write the result", "2**3 = 8", "2+__import__('os')", "Translate 5 times 3"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(parse(prompt))

    def test_safe_explicit_failures_without_partial_answers(self):
        from orchestration.arithmetic import parse

        for prompt, error in (
            ("2/(3-3)", "zero_division"), ("0^-1", "zero_division"), ("0^0", "undefined"),
            ("2^(1/2)", "non_integer_power"), ("4 + (2^3", "syntax"), ("2 + * 3", "syntax"),
            ("2^2^100", "limit"), ("10^500", "limit"), ("1^1025", "limit"),
            ("(" * 30 + "2+2" + ")" * 30, "limit"), ("2+" * 35 + "2", "limit"),
            ("9" * 129 + "+2", "limit"), ("2^1000" + "+1" * 15, "limit"),
        ):
            with self.subTest(prompt=prompt):
                result = parse(prompt)
                self.assertEqual(result.error, error)
                self.assertIsNone(result.value)
                self.assertEqual(result.steps, ())
                self.assertEqual(result.signature, ())


class SequentialArithmeticTest(unittest.TestCase):
    def test_temporal_transforms_use_the_running_result(self):
        from orchestration.arithmetic import parse

        for request, expression in (
            ("כמה זה 60 אחרי שמוסיפים 40 פחות 20?", "(60 + 40) - 20"),
            ("התחל עם 5, הוסף 3 ואז הכפל את התוצאה ב־2", "(5 + 3) * 2"),
            ("כמה זה 18 לאחר שמחסרים 3 ואחר כך מחלקים ב-4?", "(18 - 3) / 4"),
            ("What is 14 after adding 3 and then multiplying by 2?", "(14 + 3) * 2"),
            ("Start with 9.5, subtract 1.5, then divide the result by 4.", "(9.5 - 1.5) / 4"),
            ("5 plus 2 then multiply by 3", "(5 + 2) * 3"),
            ("5 plus 2 times 3", "5 + (2 * 3)"),
            ("20 + 4 then divide by 3", "(20 + 4) / 3"),
            ("Begin with -4, add 6, multiply by -3, then divide by 5.", "((-4 + 6) * -3) / 5"),
        ):
            with self.subTest(request=request):
                self.assertEqual(parse(request), parse(expression))
        self.assertEqual(parse("Start with 8, add 4 then divide by 0").error, "zero_division")

    def test_incomplete_ambiguous_or_external_actions_are_out_of_scope(self):
        from orchestration.arithmetic import parse

        for text in (
            "What is 60 after adding 40 times 2?",
            "Start with 11, add 5 or subtract 3",
            "What is 6 after adding 7 then multiplying by",
            "כמה זה 10 אחרי שמוסיפים 3 ואז שולחים את התוצאה?",
            "Build a program that starts with 3, then add 8",
            "Start with 4, add 5 then divide by 2 and round down.",
            "Start with 4, subtract 5 minus 2",
        ):
            with self.subTest(text=text):
                self.assertIsNone(parse(text))

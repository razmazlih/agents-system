import unittest

from orchestration.local_page_intent import local_page_intent
from orchestration.delivery_intent import delivery_intent


class LocalPageIntentTests(unittest.TestCase):
    request = (
        "On index.html, set #quantity to 13, leave #price unchanged, click #calculate once, "
        "and report the number shown in #signal."
    )
    action = {
        "selector": "#quantity", "text": "13", "unchanged_selector": "#price",
        "control_selector": "#calculate", "result_selector": "#signal",
    }

    def test_binds_four_distinct_controls_and_an_optional_assertion(self):
        self.assertEqual(local_page_intent(self.request), self.action)
        self.assertEqual(local_page_intent(self.request + " I expect #signal to be 123."),
                         dict(self.action, expected="123"))
        self.assertEqual(local_page_intent(
            "ב-index.html, שנה את #quantity ל-13, השאר את #price ללא שינוי, "
            "לחץ על #calculate פעם אחת, ודווח על המספר שמופיע ב-#signal."
        ), self.action)

    def test_binds_exact_quoted_dom_labels(self):
        self.assertEqual(local_page_intent(
            'In the preview page, set the "Quantity" field to 13, leave "Rate" unchanged, '
            'click the "Calculate" button once, and report the number shown in "Total".'
        ), {"selector": "label:Quantity", "text": "13", "unchanged_selector": "label:Rate",
            "control_selector": "label:Calculate", "result_selector": "label:Total", "source": "preview"})

    def test_keeps_an_explicit_imported_target(self):
        self.assertEqual(local_page_intent(self.request.replace("On index.html,", "On the imported page index.html,")),
                         dict(self.action, source="import"))

    def test_requests_a_target_only_for_a_clear_unscoped_interaction(self):
        self.assertEqual(local_page_intent(self.request.removeprefix("On index.html, ")),
                         {"target_required": True})
        self.assertEqual(local_page_intent(self.request.replace("On index.html,", "On this page,")),
                         {"target_required": True})
        self.assertIsNone(local_page_intent("How do I click a button with my keyboard?"))

    def test_refuses_to_infer_ambiguous_or_extra_actions(self):
        for prompt in [
            self.request.replace("#quantity", "the field"),
            self.request.replace("#price", "#quantity"),
            self.request.replace("once", "twice"),
            self.request.replace("click", "if the light is blue, click"),
            self.request.replace("On index.html", "On another/index.html in the local preview page"),
            self.request + " Then reset the form.",
            self.request + " I expect #signal to be unknown.",
            self.request + " I expect #price to be 123.",
        ]:
            with self.subTest(prompt=prompt):
                self.assertEqual(local_page_intent(prompt), {})

    def test_keeps_explanation_and_quoted_examples_in_conversation(self):
        self.assertIsNone(local_page_intent(
            "In `index.html`, explain how to set #quantity to 13 and click #calculate."
        ))
        self.assertIsNone(local_page_intent('Summarize this example: "' + self.request + '"'))
        self.assertIsNone(local_page_intent('"' + self.request + '"'))

    def test_build_instructions_are_distinct_from_page_actions(self):
        self.assertEqual(local_page_intent(self.request.removeprefix("On index.html, ").replace("set", "Change")),
                         {"target_required": True})
        for prompt in (
            "Fix index.html in this repository. Click every button.",
            "We need a working dashboard in index.html. Click to select. Provide a preview with index.html and a.js.",
            "I want an offline browser game. On a click, move the player in index.html.",
        ):
            self.assertIsNone(local_page_intent(prompt))
        for prompt in (
            "Build an interactive temperature converter. Convert Fahrenheit to Celsius. "
            "Read #temp, click #apply, and show only the number with two decimal places in #answer. "
            "Use exactly index.html, scale.js and view.css.",
            "Create a map of the hall. Provide an archive with only index.html and hall.js. Click a room to zoom.",
            "בנה לוח שעות למשמרות. מסור ארכיון שמכיל רק את index.html. לחץ על יום כדי להציג אותו.",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(delivery_intent(prompt).mode, "engineering")
                self.assertIsNone(local_page_intent(prompt))
        for prompt in (
            "On index.html, click an unspecified control.",
            "Create a CRM contact on the imported page. Click #save.",
            "Create a contact on the imported page. Click #save.\n```\nProvide an archive with only index.html.\n```",
            "Make sure to click #apply on the imported page.",
            "פתח את index.html, לחץ על #apply.",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(local_page_intent(prompt), {})
        self.assertEqual(local_page_intent(self.request), self.action)

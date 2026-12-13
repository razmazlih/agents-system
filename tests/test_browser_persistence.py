from unittest import TestCase

from orchestration.browser_persistence import asks_for_page_replay


class PersistenceRequestTests(TestCase):
    def test_declared_persistence_requires_a_replay(self):
        for goal in (
            "הנתונים יישמרו גם לאחר רענון הדף.",
            "הבחירה תישמר אחרי טעינה מחדש.",
            "בנה אתר שבו הערכים נשמרים גם אחרי רענון.",
            "The selected color should persist across page reloads.",
            "Entries must be retained even after refreshing the page.",
            "The draft survives a page refresh.",
            "Do not send anything. The contents should be saved after a reload.",
        ):
            with self.subTest(goal=goal):
                self.assertTrue(asks_for_page_replay(goal))

    def test_negations_and_other_reload_behaviors_do_not_request_storage(self):
        for goal in (
            "הנתונים לא יישמרו גם לאחר רענון הדף.",
            "ודא שההגדרות לא נשמרות אחרי רענון.",
            "אין צורך שהבחירה תישמר לאחר רענון.",
            "הנתונים יישמרו עד רענון הדף.",
            "הצג עמוד ריק לאחר רענון.",
            "The selection should not persist across page reloads.",
            "No records should be saved after a refresh.",
            "The draft shouldn't survive a reload.",
            "Show the saved entries after a refresh.",
            "Keep the values until resetting the form after a reload.",
            "The selection is saved. Reset it after reloading the page.",
        ):
            with self.subTest(goal=goal):
                self.assertFalse(asks_for_page_replay(goal))

    def test_declaration_enforces_a_changed_value_and_exact_same_page_replay(self):
        from execution.browser import observes_page_reload
        from orchestration.engineering import Design, EngineeringRun
        from orchestration.reports import InvalidReport

        goal = "הנתונים יישמרו גם לאחר רענון הדף."

        def check(actions):
            proposal = Design(design="Remember a label", browser={"actions": actions})
            return EngineeringRun._check_design(proposal.model_dump(), goal)["browser"]

        with self.assertRaisesRegex(InvalidReport, "reload"):
            check([["expect_text_exact", "#saved", "Starting label"]])
        browser = check([["fill", "#label", "Apricot"], ["click_expect_change", "#save", "#saved", "Apricot"]])
        self.assertTrue(observes_page_reload(browser))
        self.assertEqual(browser["actions"][-2:], [
            {"type": "navigate", "path": "/"},
            {"type": "expect_text_exact", "selector": "#saved", "text": "Apricot"},
        ])
        # Submitting a form does not depend on the order of its fields.
        fields = [["fill", "#label", "Apricot"], ["fill", "#units", "12"]]
        submit = [["click", "#save"], ["expect_text_exact", "#saved", "Apricot"]]
        for order in (fields, fields[::-1]):
            saved = check(order + submit)
            self.assertTrue(observes_page_reload(saved))
            self.assertEqual(saved["actions"][-3:], browser["actions"][-3:])
        for intervening in (["fill", "#label", "Pear"], ["click", "#reset"], ["navigate", "/"]):
            with self.assertRaisesRegex(InvalidReport, "reload"):
                check(fields + [intervening] + submit)

    def test_computed_value_replayed_after_click_requires_observed_change(self):
        from orchestration.browser_persistence import add_page_replay
        result = {"type": "expect_text_exact", "selector": "#distance", "text": "12"}
        plan = {"path": "/", "actions": [
            {"type": "fill", "selector": "#steps", "text": "6"},
            {"type": "click", "selector": "#convert"}, result, {"type": "navigate", "path": "/"}, result,
        ]}
        strengthened = add_page_replay(plan, limit=20)["actions"]
        self.assertEqual(strengthened[1], {"type": "click_expect_change", "selector": "#convert",
                                          "result_selector": "#distance", "text": "12"})
        self.assertEqual(strengthened[-2:], plan["actions"][-2:])
        plan["actions"][-1] = dict(result, text="13")
        self.assertEqual(add_page_replay(plan, limit=20), plan)

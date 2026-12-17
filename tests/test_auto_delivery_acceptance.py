"""Ordinary Auto messages exercise dispatch with local transport fixtures."""

from io import BytesIO
import json
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import httpx

from execution.broker import Broker
from execution.protocol import digest, fingerprint
from models import Gateway
from scripts.accept_development import services
from scripts.accept_local_execution import chat_api
from scripts.accept_repository_model import observe_run


BUILDS = (
    ("תבנה לי אתר לעסק שלי", None, "engineering"),
    ("תבנה לי מחשבון", "source", "engineering"),
    ("אני רוצה שתיצור לי מערכת לניהול הוצאות", "source", "engineering"),
    ("אני צריך מערכת שתאפשר לי לנהל מלאי", "managed", "application"),
    ("תיצור משחק קטן שאפשר לשחק בו", "source", "engineering"),
    ("תבנה תוכנה שמארגנת קבצים לפי סוג", "source", "engineering"),
    ("Build me a working personal budget application", "source", "engineering"),
    ("Write a JavaScript function in `calculator.js`. Include a code block in the explanation.", "source", "engineering"),
    ("אפשר שיהיה לי כלי offline שעוקב אחרי השאלת ציוד?", "source", "engineering"),
    ("I could use a tiny dashboard to track my watering schedule. Can you put one together?", "source", "engineering"),
    ("אשמח למערכנת משחק קטנה שבה מנחשים מספר", "source", "engineering"),
    ("I want something I can open and enter a total to split equally among friends.", "source", "engineering"),
    ("אשמח למשהו שאפשר בעזרתו להקליד סכום ולקבל חלוקה שווה בין החברים.", "source", "engineering"),
)
DISCUSSIONS = (
    "תסביר לי איך בונים אתר",
    "תן לי דוגמה לקוד Python",
    "Write a JavaScript function named square that returns the square of a number. Include a code block and explain it in English.",
    "תכנן אפליקציה אבל אל תתחיל לבנות אותה",
)
REPAIR = "תתקן את התקלה בטופס הקיים"
MALFORMED = "I need an offline workflow tool for a screen-printing shop"
ORGANIZE = "תבנה תוכנה שמארגנת קבצים לפי סוג"
CHECK = "תריץ שוב את הבדיקות על התוצר"
CLI = """from pathlib import Path
import shutil

for source in Path('samples').iterdir():
    target = Path('organized') / source.suffix[1:] / source.name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(source, target)
print('Organized')
"""
CLI_EXPECTED = {"organize.py": CLI.encode()}
FIXTURES = {"samples/note.txt": "memo", "samples/items.csv": "name,qty\nA,3"}
OUTPUTS = {"organized/txt/note.txt": "memo", "organized/csv/items.csv": "name,qty\nA,3"}


def run_reviewed_cli(files, fixtures, argv):
    """Exercise exact reviewed test bytes in disposable state."""
    if files != CLI_EXPECTED or argv not in (("python", "-m", "compileall", "-q", "."), ("python", "organize.py")):
        raise AssertionError("Unknown CLI fixture source or command")
    with TemporaryDirectory() as directory:
        root = Path(directory)
        for name, data in {**files, **fixtures}.items():
            target = root / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(data)
        process = subprocess.run([sys.executable, "-I", *argv[1:]], cwd=root, capture_output=True, timeout=8, check=False)
        items = {p.relative_to(root).as_posix(): p.read_bytes()
                 for p in (root / "organized").glob("*/*") if p.is_file()}
        return SimpleNamespace(exit_code=process.returncode, stdout=process.stdout.decode(), stderr=process.stderr.decode(),
                               duration_ms=0, artifacts=items)


class CliSandbox:
    def run(self, files, argv, *, artifacts=(), **_kwargs):
        fixtures = {name: text.encode() for name, text in FIXTURES.items()} if artifacts else {}
        if files != {**CLI_EXPECTED, **fixtures} or set(artifacts) != (set(OUTPUTS) if fixtures else set()):
            raise AssertionError("Unknown CLI source or test fixtures")
        return run_reviewed_cli(CLI_EXPECTED, fixtures, argv)


class AutoDeliveryAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_positive_model_label_cannot_authorize_an_example_or_future_work(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy

        async def route(prompt, mode):
            with patch("backend.strategy_routing._classify", return_value=(("edit", "current"), None, None)):
                return await select_strategy(ConversationMessage(prompt=prompt, mode=mode),
                                             {"artifact": {"mode": "repository"}, "recent": []},
                                             gateway=None, capacity=None, limits=None)

        for text in (
            "In the future, fix the importer. Edit only imports.py.",
            "For future reference, update the same app now.",
            "For future reference, here are commands. Modify the same project now.",
            "For future reference, keep the list. Modify this project if approved now.",
            "For future reference, keep the list. Update the app now. Only acknowledge.",
            "For future reference, keep this rule. Wait for my OK. Build a site now.",
            'For future reference, keep the list. "Update the project now."',
            "For future reference, use the other project. Update the page now.",
            "For a hypothetical example, change the logger. Edit only audit.py.",
            "Here is a hypothetical example. Fix the cache. Edit only server.py.",
            "בדוגמה בלבד, תקן את המיון. שנה רק את indexer.py.",
            "In the future, run the tests without changing anything.",
            "במאגר הקודם, תקן את המיון. שנה רק את indexer.py.",
            "Fix the filter in view.py. Apply to the other repository. Preserve tests.",
        ):
            with self.subTest(text=text):
                self.assertEqual((await route(text, "auto")).mode, "auto")
                self.assertEqual((await route(text, "repository")).blocker, "discussion_requested")

    async def test_current_chat_cannot_authorize_deferred_or_cross_scope_actions(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import explicitly_read_only_check

        for request in (
            "Repair pricing in costs.py. Keep the tests intact. Explain only.",
            "Repair pricing in costs.py. Preserve tests. Wait for my OK.",
            "Fix the total in sum.py. Do not edit tests. Only after I give the go-ahead.",
            "Fix the total in sum.py. Preserve tests. I haven't approved this.",
            "Fix the total in sum.py. Preserve tests. Show a preview before making any changes.",
            "עדכני את החישוב בקובץ cart.py. אל תשני את הבדיקות. לפני כל שינוי, שאלי אותי.",
            "תקן את החישוב בקובץ unit.py. אל תשנה את הבדיקות. רק לאחר שאתן אישור.",
            "תקן את החישוב בקובץ unit.py. אל תשנה את הבדיקות. הצג תוכנית לפני הביצוע.",
            "For example, create a React dashboard. Preserve package.json.",
            "For future reference, modify that same app.",
            "In the previous conversation, update the same dashboard.",
            "In another project, extend the same page.",
            "בשיחה אחרת, עדכן את אותו אתר.",
            "במאגר אחר, תקן את הקוד בקובץ map.py. אל תשנה את הבדיקות.",
            "Update the same site. Do not alter the files.",
            "Change the same page. Don't touch any code.",
            "Update that same app. Only show me the plan.",
            "Modify that same site. Show me a plan first.",
            "Update the same app. On each click, sort without changing the dependency order.",
            "שנה את אותו אתר. בכל לחיצה עדכן צבע בלי לשנות את סדר הייבוא.",
            "Run the tests without changing anything. Do not run any tests yet.",
            "Run the tests without editing. First get my approval.",
            "Run the tests without modifying files. Wait for my consent.",
            "הרץ את הבדיקות בלי לשנות קבצים. אל תריץ כרגע.",
        ):
            with self.subTest(request=request), patch("backend.strategy_routing._classify",
                                                      return_value=(("edit", "current"), None, None)):
                self.assertFalse(explicitly_read_only_check(request))
                for previous in ("engineering", "repository"):
                    context = {"artifact": {"mode": previous}, "recent": []}
                    result = await select_strategy(ConversationMessage(prompt=request), context,
                                                   gateway=None, capacity=None, limits=None)
                    self.assertEqual(result.mode, "auto")

    def test_preservation_must_match_the_profile_used_by_the_executor(self):
        from orchestration.delivery_intent import delivery_intent

        for prompt in (
            "Create a React page. Preserve Package.json.",
            "Build a Vite site. Keep package.JSON unchanged.",
            'Build a React web page. Keep package.json unchanged. Title it "React Native".',
            'Build a React dashboard. Keep package.json unchanged. Include the notice "no React".',
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(delivery_intent(prompt, check_workspace=True).discussion)

    async def test_locked_web_sources_require_implementation_evidence_and_exact_starter_paths(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import delivery_intent

        implementation = " Put button #advance and the tide chart in src/Harbor.tsx. Keep tsconfig.json intact."
        for prompt in (
            "Build a coastal tide clock for volunteers using Vite." + implementation,
            "Create a seed exchange register with React. Place the input #variety in src/Seed.tsx. "
            "Leave package.json and index.html unchanged.",
            "Build a soil moisture gauge using React. Put input #soil in src/Plot.tsx. "
            "Button #units changes #legend without changing #soil. Preserve package-lock.json.",
            "בני אתר לחישוב שטחים ב־React. השאירי את tsconfig.json ו־package.json ללא שינוי.",
            "צור יישום לקביעת תורים ב־Vite. אל תשנה את index.html ו-package-lock.json.",
        ):
            with self.subTest(prompt=prompt), patch("backend.strategy_routing._classify",
                                                    side_effect=AssertionError("ambiguous build")):
                choice = await select_strategy(ConversationMessage(prompt=prompt), {"artifact": None, "recent": []},
                                               gateway=None, capacity=None, limits=None)
                self.assertEqual((choice.mode, choice.intent, choice.blocker), ("engineering", "build", None))
                self.assertTrue(delivery_intent(prompt, mode="repository").discussion)
                for veto in (" Wait for my permission.", " Do not write any files.", " Preserve src/App.tsx.",
                             " Keep both tests unchanged.", " Change only colors.css.", " בקש ממני אישור."):
                    self.assertTrue(delivery_intent(prompt + veto, check_workspace=True).discussion, veto)

        for prompt in (
            "Build a tutorial using Vite." + implementation,
            "Create a guide to working with React." + implementation,
            "Build a color mixer, not using React." + implementation,
            "Create an offline transit map. Avoid using Vite." + implementation,
            "Build a budget clock for later using Vite." + implementation,
            "Build a calendar in this repository using React." + implementation,
            "Build a garden planner. Mention React." + implementation,
            "Build a field register using Vite. Keep tsconfig.json intact.",
            'Create a field register using Vite. Quote "input #day in src/Time.tsx". Preserve package.json.',
            "Create a field register using React. Put button #day in notes.md. Preserve index.html.",
            "Build a calendar using Vite. Explain how to put input #day in src/Date.tsx. Preserve package.json.",
            "Create a calendar using React. Put input #day in src/../Time.tsx. Preserve tsconfig.json.",
            "Create a calendar using Vite. Put button #day in src/Time.tsx. Put notes in docs.md. Preserve index.html.",
            "בנה אתר ב־React. השאר את index.html ו־src/main.tsx ללא שינוי.",
            "בנה אתר ב־React. השאר את package.json ו־Tsconfig.json ללא שינוי.",
            "בנה אתר ב־React. השאר את package.json ו־data.json ללא שינוי.",
            "בנה אתר ב־React. השאר את package.json ו־index.html ואת הבדיקות ללא שינוי.",
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(delivery_intent(prompt, check_workspace=True).discussion)

    async def test_interaction_between_two_widgets_cannot_infer_a_repository_target(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        for prompt in (
            "Update the website with a second panel. Clicking button #ring copies #dial "
            "without changing the input or the display.",
            "עדכני את העמוד כדי להציג היסטוריה. לחיצה על הכפתור החדש #compare מציגה גם את #price "
            "בלי לשנות את הטיוטה או התוצאה.",
        ):
            self.assertTrue(repository_constraints(prompt).blocked)
            self.assertTrue(delivery_intent(prompt, mode="repository").discussion)
            for previous in (None, "repository", "engineering"):
                with self.subTest(prompt=prompt, previous=previous), patch(
                        "backend.strategy_routing._classify", side_effect=AssertionError("inferred edit")):
                    context = {"artifact": {"mode": previous} if previous else None, "recent": []}
                    choice = await select_strategy(ConversationMessage(prompt=prompt), context,
                                                   gateway=None, capacity=None, limits=None)
                    if previous == "engineering":
                        self.assertEqual((choice.mode, choice.intent, choice.blocker), ("engineering", "edit", None))
                    else:
                        self.assertEqual(choice.blocker, "prior_delivery_unavailable")
            for veto in (" Wait for my confirmation.", " Preserve tests.", " Keep tool.py intact.", " רק הסבר.",
                         " Change only docs.md.", " Don't add anything.", " Do not use execution tools."):
                self.assertTrue(delivery_intent(prompt + veto, check_workspace=True).discussion, veto)

        for instruction in (
            "Clicking button #run refreshes #out without changing the input or the files.",
            "Clicking button #run refreshes #out without changing the input or the display or anything else.",
            "Clicking button #run refreshes #run without changing the input or the output.",
            "Clicking button #copy updates #view. Continue without changing the input or the result.",
            "Read 'Clicking button #copy updates #view' without changing the input or the output.",
            "לחיצה על #add מעדכנת את #list בלי לשנות את הטיוטה או הפרויקט.",
        ):
            self.assertTrue(delivery_intent("Update the website. " + instruction, check_workspace=True).discussion)

    def test_web_interpretation_cannot_waive_an_independent_hold(self):
        from orchestration.delivery_intent import delivery_intent

        for request in (
            "Build a color wheel using Vite. Put button #rotate in src/Wheel.tsx. Keep package.json unchanged.",
            "בני אתר למעקב אחרי תרומות ב־React. השאירי את tsconfig.json ו־package.json ללא שינוי.",
            "Update the website. Clicking #day copies #month without changing the input or the display.",
        ):
            for hold in ("No new files.", "No additional files.", "No files.", "Later.", "Tomorrow.",
                         "Keep all other files unchanged.", "Discuss it first.", "Describe first.",
                         "Preserve only api.js.", "No writing any code.", "את היישום השאר למחר.",
                         "Be ready to execute later.", "No creating files.", "Hold off on changes."):
                with self.subTest(request=request, hold=hold):
                    self.assertTrue(delivery_intent(f"{request} {hold}", check_workspace=True).discussion)

    async def test_guarded_display_updates_require_an_existing_page_and_separate_edit(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import repository_constraints

        async def select(text, kind="engineering"):
            context = {"artifact": {"mode": kind} if kind else None, "recent": []}
            return await select_strategy(ConversationMessage(prompt=text), context,
                                         gateway=None, capacity=None, limits=None)

        for edit, guard in (
            ("הוסף הזמנה. כשלוחצים על הכפתור מקצים כיסאות. ", "אם הכמות גדולה מ־12, אל תשנה את המספר."),
            ("תוסיף החזר. בכל לחיצה החזר את התשלום. ", "אם הסכום קטן מאפס, אל תשנה את היתרה."),
            ("Extend the counter. On click, apply a penalty. ", "If points < 2, do not change the score."),
        ):
            with self.subTest(edit=edit):
                request = edit + guard
                self.assertTrue(repository_constraints(request).blocked)
                decision = await select(request)
                self.assertEqual((decision.mode, decision.intent, decision.blocker), ("engineering", "edit", None))
                for kind in (None, "repository", "application"):
                    self.assertEqual((await select(request, kind)).mode, "auto")
                for control in ("Explain how to do this. " + request, "Add an outline. " + guard,
                                request + " Wait for my approval.", request + " אל תשנה את הקבצים.",
                                request + " אל תיגע בפרויקט.", request + " For now, just explain.",
                                request[:-1] + " or any files.", request + " Keep secret.py unchanged."):
                    self.assertEqual((await select(control)).mode, "auto", control)
        for tail in ("If the count > 3, do not change the code.",
                     "If I approve, do not change the score.", "Do not change the score.",
                     "If total > 3, do not change the score in tests.",
                     "אם הסכום קטן מאפס, אל תשנה את הערך או את הקוד."):
            self.assertEqual((await select("Add a button. On click, update the view. " + tail)).mode, "auto")

    async def test_same_page_interaction_can_preserve_a_live_value_but_not_waive_a_veto(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        for request in (
            "Modify this same app. On each click, refresh the chart without changing the selected value.",
            "Update the same portal website. Recompute on every toggle without changing the row count, "
            "and keep the original selection.",
            "עדכני את אותו עמוד. בכל לחיצה סמני את הפריט בלי לשנות את סדר השורות.",
            "שנה את אותו אתר. בכל הקלדה הצג סיכום בלי לשנות את הערך.",
        ):
            with self.subTest(request=request):
                self.assertTrue(repository_constraints(request).blocked)
                for previous in (None, "engineering"):
                    context = {"artifact": {"mode": previous} if previous else None, "recent": []}
                    strategy = await select_strategy(ConversationMessage(prompt=request), context,
                                                     gateway=None, capacity=None, limits=None)
                    if previous:
                        self.assertEqual((strategy.mode, strategy.intent, strategy.blocker), (previous, "edit", None))
                    else:
                        self.assertEqual(strategy.blocker, "prior_delivery_unavailable")
                self.assertTrue(delivery_intent(request + " Wait for my approval.").discussion)
                self.assertTrue(delivery_intent(request + " אין לבצע שינויים.").discussion)
        for request in (
            "Update this same site. On click, refresh the chart without changing any files.",
            "Modify this same app. On each click, show a popup without changing the code or the tests.",
            "Update this same app. On click, refresh without changing the file count.",
            "Update this same site. On click, reset without changing the score or anything else.",
            "Update this same site. On click, reset without changing the score, or any files.",
            "Update this same app without changing the order.",
            "עדכן את אותו אתר. בכל לחיצה סמן בחירה בלי לשנות את הקוד.",
            "שנה את אותו אתר. בכל הקלדה החלף טקסט בלי לשנות את סדר הקבצים.",
            "עדכן את אותו אתר. בלי לשנות את סדר העמודות. בכל לחיצה הצג שעה.",
            "Update this same app. On click, sort without changing the order. Keep utils.py unchanged.",
        ):
            with self.subTest(request=request):
                decision = delivery_intent(request, check_workspace=True)
                self.assertTrue(decision.discussion)
                self.assertFalse(decision.artifact_scope_needed)

    async def test_html_control_state_has_no_repository_edit_authority(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        complete = (
            "Build a React train timetable app. Show a number in #minutes. "
            "Button #next refreshes #platform without changing #minutes.",
            "Create a Vite web app. #code shows a label. The #apply checkbox updates #status "
            "without changing #code. Keep tsconfig.json intact.",
            "בנה אתר. הצג את השם ב־#name. הכפתור #reset מוחק את התוצאה בלי לשנות את #name.",
            "Create a website. On each tap, refresh the chart without changing the selected value.",
        )
        for prompt in complete:
            with self.subTest(prompt=prompt):
                self.assertTrue(repository_constraints(prompt).blocked)
                choice = await select_strategy(ConversationMessage(prompt=prompt), {"artifact": None, "recent": []},
                                               gateway=None, capacity=None, limits=None)
                self.assertEqual((choice.mode, choice.intent, choice.blocker), ("engineering", "build", None))
                self.assertTrue(delivery_intent(prompt, mode="repository").discussion)
                for veto in (" Keep config.js unchanged.", " Do not write files.", " רק הסבר.",
                             " Wait for my consent.", " Use my other project.", " Preserve tests."):
                    self.assertTrue(delivery_intent(prompt + veto, check_workspace=True).discussion, veto)

        same = "Update this same site. On click, show #size without changing #size."
        self.assertTrue(delivery_intent(same).artifact_scope_needed)
        for text in (
            "Button #hide clears #list without changing #other.",
            "Without changing #list, implement the buttons.",
            "Button #hide sorts #list without changing #list and other files.",
            "Button #hide sorts #list without changing #list.py.",
            "Button #hide sorts #list without changing #list or tests.",
            "Button #hide sorts #list without changing #List.",
            "Button #hide sorts #list. Do this without changing #list.",
            "Button #hide sorts #list without changing the code.",
            "Read this quote 'Button #hide sorts #list' without changing #list.",
            "לחצן #run מרענן את #list בלי לשנות את הקובץ.",
        ):
            with self.subTest(text=text):
                prompt = "Build a React app. " + text
                self.assertTrue(delivery_intent(prompt, check_workspace=True).discussion)
        for lead in ("Fix the repository.", "Explain how to build this.", "Plan a React app.",
                     "Build an app inside this repository.", "Translate the following.",
                     "For future reference, build a website."):
            with self.subTest(lead=lead):
                p = lead + " On click, show #size without changing #size."
                self.assertTrue(delivery_intent(p, check_workspace=True).discussion)

    async def test_explicit_continuations_bind_to_the_previous_deliverable_or_stop(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import delivery_intent

        for goal in (
            "Modify that same travel app. Add a filter by city.",
            "Extend the same Vue/TypeScript site with an image slider.",
            "Update this same dashboard to show two independent charts.",
            "הרחב את אותה אפליקציה והוסף אזור מועדפים.",
            "עדכן את אותו אתר. הוסף טבלת תוצאות.",
        ):
            for previous in (None, "repository", "engineering", "application"):
                with self.subTest(goal=goal, previous=previous), patch(
                        "backend.strategy_routing._classify", side_effect=AssertionError("ambiguous route")):
                    context = {"artifact": {"mode": previous} if previous else None, "recent": []}
                    choice = await select_strategy(ConversationMessage(prompt=goal), context,
                                                   gateway=None, capacity=None, limits=None)
                    if previous in ("engineering", "application"):
                        self.assertEqual((choice.mode, choice.intent, choice.blocker), (previous, "edit", None))
                    else:
                        self.assertEqual(choice.blocker, "prior_delivery_unavailable")
        for goal in ("Explain how to modify the same map site.", "Modify that same app. Ask me first.",
                     "Update this same report about an application.", "Modify that same app description.",
                     "הסבר איך לשנות את אותה אפליקציה."):
            with self.subTest(goal=goal):
                self.assertFalse(delivery_intent(goal, check_workspace=True).artifact_scope_needed)

    def test_later_clauses_can_withhold_authority_without_disabling_product_waits(self):
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        for lead, restrictions in (
            ("Repair the filter in search.py. Keep tests unchanged.", (
                "Only after I approve.", "This is a dry run.", "Show the plan before editing.",
                "For now, explain the issue instead.", "I want to approve the patch first.",
                "Just explain the proposed changes.", "Wait until I confirm.", "Ask before running tests.",
                "Wait for my review.", "Wait until I reply.", "First show me your plan.",
                "First explain your plan and await my approval.", "Only if I say yes.",
            )),
            ("תקני את המיון בקובץ order.py. אל תשני את הבדיקות.", (
                "רק אם אאשר את התוכנית.", "ואל תריצי שום קוד.", "ואין לבצע שינויים כרגע.",
                "כרגע רק תסבירי את הבעיה.", "קודם תבקש אישור.", "תמתין לאישור שלי.",
                "תחכה שאאשר.", "חכה לתשובה שלי.", "רק אם אגיד כן.", "קודם תראה לי את התוכנית.",
            )),
        ):
            for instruction in restrictions:
                with self.subTest(instruction=instruction):
                    prompt = f"{lead} {instruction}"
                    self.assertTrue(repository_constraints(prompt).blocked)
                    for mode in ("auto", "repository"):
                        self.assertTrue(delivery_intent(prompt, mode=mode, check_workspace=True).discussion)

        for prompt in (
            "Build a website with a timer. Wait for a click to start counting.",
            "בנה אתר עם שעון עצר. המתן ללחיצה על הכפתור.",
            'Create a website with a button labelled "Wait for my approval".',
            "Build a website. Wait until the user clicks before displaying the reply.",
            'Create a web page with a button labelled "First show me your plan".',
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(delivery_intent(prompt, check_workspace=True).mode, "engineering")

    def test_check_only_is_also_subject_to_withheld_approval(self):
        from orchestration.delivery_intent import explicitly_read_only_check

        request = "Run the tests without changing anything."
        self.assertTrue(explicitly_read_only_check(request))
        for wait in ("Await my review.", "Wait until I reply.", "First show me your plan.", "חכה שאאשר."):
            with self.subTest(wait=wait):
                self.assertFalse(explicitly_read_only_check(f"{request} {wait}"))

    def test_body_only_repairs_remain_within_a_single_named_python_function(self):
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        for text, confirm in (
            ("Fix only the function crop in grid.py without modifying the public API or tests.", False),
            ("The crop area is negative. Please change only crop in grid.py. Keep tests unchanged.", True),
            ("חלק מהתוצאות שגויות. תקני בבקשה רק את crop בקובץ grid.py. בלי לשנות את הממשק או את הבדיקות.", True),
            ("עדכן רק את הפונקציה crop בקובץ grid.py. אל תשנה את הבדיקות.", False),
        ):
            with self.subTest(text=text):
                constraints = repository_constraints(text)
                self.assertFalse(constraints.blocked)
                self.assertEqual((constraints.only, constraints.body_only), (("grid.py",), "crop"))
                decision = delivery_intent(text, check_workspace=True)
                self.assertEqual(decision.confirm_scoped_edit, confirm)
                self.assertEqual(decision.mode, "auto" if confirm else "repository")
        for text in (
            "Fix only crop in grid.py. Also edit sample.py.",
            "If the site is deployed. Fix only crop in grid.py.",
            "Explain this request. Fix only crop in grid.py.",
            "Fix only crop in test_grid.py. Preserve tests.",
            "Fix only crop in grid.py if needed.",
            "Fix only crop in grid.py. Wait for my confirmation.",
            "Fix only crop in grid.py.bak",
            "Fix only crop in grid.py.html. Preserve tests.",
            "Fix only crop in grid.py,backup without changing tests.",
            "Fix only crop(x) in grid.py",
            "Only fix crop in grid.py",
            "תקן רק את crop בקובץ grid.py.old",
            "Fix only crop in grid.py without modifying the API or files.",
            "תקן רק את crop בקובץ grid.py. בלי לשנות את הממשק או את הקוד.",
        ):
            with self.subTest(text=text):
                decision = delivery_intent(text, check_workspace=True)
                self.assertTrue(decision.discussion)
                self.assertFalse(decision.confirm_scoped_edit)
                self.assertTrue(delivery_intent(text, mode="repository").discussion)

    def test_preservation_lists_keep_repository_evidence_and_source_vetoes_separate(self):
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        for instruction, protected in (
            ("תקן במאגר את חישוב המרחק. שמור על קובץ הבדיקה ועל guide.md ללא שינוי.", "guide.md"),
            ("שנה בריפו את פענוח הטקסט. החזר טקסט ללא רווחים מיותרים. "
             "השאר את בדיקות המקור ואת parser.py ללא שינוי.", "parser.py"),
            ("Update the parser in this repository. Keep the original test file and notice.rst intact.", "notice.rst"),
            ("Fix the issue in this repo. Preserve the README and all current tests.", "readme"),
            ("עדכן במאגר את מנגנון העיגול. שמור על הבדיקות הקיימות ועל fees.py ללא שינוי.", "fees.py"),
        ):
            with self.subTest(instruction=instruction):
                scope = repository_constraints(instruction)
                self.assertTrue(scope.scoped)
                self.assertFalse(scope.blocked)
                self.assertIn(protected, scope.preserve)
                self.assertEqual(delivery_intent(instruction, check_workspace=True).mode, "repository")
                for veto in (" Do not edit any files.", " אל תשנה את הקוד.", " בלי אישור.", " בהמשך בלבד.",
                             " Keep all files unchanged.", " Do not start.", " בלי לשנות שום דבר."):
                    self.assertTrue(repository_constraints(instruction + veto).blocked, veto)
        for instruction in (
            "Update the repo. Edit only fees.py. Keep the current tests and fees.py unchanged.",
            "תקן בריפו. שמור על קובץ הבדיקה ועל כל שאר הקוד ללא שינוי.",
            "תקן במאגר את הפונקציה. החזר דוגמה בלי אישור. שמור על הבדיקות ועל X.md ללא שינוי.",
            "תקן במאגר את הפונקציה. החזר טקסט בלי רווחים ובלי שינויים. שמור על הבדיקות.",
        ):
            self.assertTrue(repository_constraints(instruction).blocked, instruction)

    async def test_compound_preservation_reaches_one_body_and_keeps_unrelated_vetoes(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        for prompt in (
            "Fix the checksum in frame.py. Leave the function signature and all original tests intact.",
            "Please repair the parser in frame.py. Keep the tests and signature unchanged.",
            "Repair the tokenizer in frame.py. Preserve all whitespace including repeated spaces. "
            "Use plain loops without imports and leave the signature and existing tests intact.",
            "Repair the tokenizer in frame.py. Preserve all delimiters and repeated tabs. Keep the signature intact.",
            "Update the cost in frame.py. Preserve the current API and do not modify existing tests.",
            "תקן את ההמרה בקובץ frame.py. הטווח הוא עד n לא כולל. שמור על החתימה ואל תערוך את הבדיקות.",
            "תקן בקובץ frame.py את החישוב. השאר את החתימה ואת הבדיקות ללא שינוי.",
        ):
            with self.subTest(prompt=prompt):
                limits = repository_constraints(prompt)
                self.assertFalse(limits.blocked)
                self.assertTrue(limits.fixed_signature)
                self.assertEqual(limits.only, ("frame.py",))
                self.assertEqual(limits.no_imports, "without imports" in prompt)
                route = await select_strategy(ConversationMessage(prompt=prompt), {"artifact": None, "recent": []},
                                              gateway=None, capacity=None, limits=None)
                self.assertEqual(route.mode, "repository")
                for hold in (" Wait until I approve.", " Without editing the file.", " Keep frame.py intact.",
                             " Do not change anything.", " No changes.", " Ask me before editing.",
                             " אל תערוך את הקוד.", " אין לערוך את הקובץ.", " רק הסבר.", " אל תשנה דבר."):
                    self.assertTrue(delivery_intent(prompt + hold, check_workspace=True).discussion, hold)

    async def test_leading_file_requires_an_unambiguous_action_and_semantic_confirmation(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        for prompt in (
            "In file scores.py, please repair rank. Keep the tests and signature unchanged.",
            "In scores.py in the current repository, adjust rank. Preserve the signature.",
            "בקובץ scores.py במאגר צריך לתקן את rank. אין לשנות את החתימה.",
            "במודול scores.py, תקן את המיון. השאר את החתימה ללא שינוי.",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(repository_constraints(prompt).only, ("scores.py",))
                self.assertTrue(delivery_intent(prompt, check_workspace=True).confirm_scoped_edit)
                for intent, target, accepted in (("repair", "current", True), ("edit", "repository", True),
                                                  ("explain", "none", False), ("build", "website", False)):
                    with patch("backend.strategy_routing._classify", return_value=((intent, target), None, None)):
                        route = await select_strategy(ConversationMessage(prompt=prompt),
                                                      {"artifact": None, "recent": []},
                                                      gateway=None, capacity=None, limits=None)
                        self.assertEqual(route.mode, "repository" if accepted else "auto")
                        if accepted:
                            self.assertEqual(route.blocker, "workspace_required")
                for extra in (" Wait until I confirm.", " Preserve scores.py.", " No edits.", " Do not run tests.",
                              " Only explain.", " Use another repository.", " אל תתחיל לפני אישור."):
                    veto = delivery_intent(prompt + extra, check_workspace=True)
                    self.assertTrue(veto.discussion and not veto.confirm_scoped_edit, extra)
        for lead in (
            "In scores.py, explain why we must fix rank.", "In scores.py, if needed fix rank.",
            "In scores.py, fix rank only if asked.", "In scores.py, fix rank?", "In scores.py and stats.py, fix rank.",
            "In the other repo, in scores.py, fix rank.", "בקובץ scores.py צריך להסביר איך לתקן את המיון.",
            "בקובץ scores.py במאגר צריך לתקן רק אם אבקש.", "בקובץ scores.py, האם צריך לתקן את המיון?",
        ):
            intent = delivery_intent(lead + " Preserve the signature.", check_workspace=True)
            self.assertTrue(intent.discussion and not intent.confirm_scoped_edit, lead)

    def test_control_name_and_time_in_an_algorithm_do_not_defer_work(self):
        from orchestration.delivery_intent import delivery_intent

        for name in ("defer", "delay", "skip", "pause"):
            prompt = f"Build a website. Clicking #{name} changes the status to Waiting."
            self.assertEqual(delivery_intent(prompt, check_workspace=True).mode, "engineering")
        for requirement in ("Only update the counter after a click.", "Limit edits to signed-in users."):
            self.assertEqual(delivery_intent("Build a website. " + requirement).mode, "engineering")
        request = "Fix the repository. Edit only acl.py. A guest should see Forbidden."
        self.assertEqual(delivery_intent(request, check_workspace=True).mode, "repository")
        prompt = "Fix the calendar in report.py. Stop when the date is later than today. Preserve the signature."
        self.assertEqual(delivery_intent(prompt, check_workspace=True).mode, "repository")

    def test_later_scope_veto_precedes_direct_and_semantically_confirmed_edits(self):
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        prompts = ("Fix the bounds in report.py. Keep the signature and tests unchanged.",
                   "In file report.py, fix the bounds. Preserve the signature.",
                   "תקן את הגבולות בקובץ report.py. שמור על החתימה והבדיקות.")
        for prompt in prompts:
            for hold in (
                "Skip edits for now.", "Only write the plan.", "Only if I ask.", "Defer this change.",
                "I only want advice.", "No commits, edits or tests.", "No new files.", "Later.",
                "Keep all other files unchanged.", "Discuss it first.", "Postpone editing.",
                "Leave it for later.", "Save that for tomorrow.", "Edit test files exclusively.",
                "Modify only tests.", "Edit the tests only.", "Work exclusively on tests.", "ערוך את הבדיקות בלבד.",
                "רק אם אבקש.", "דחה את השינוי.", "עצור כרגע.", "בשלב הבא בלבד.", "בלי קבצים חדשים.",
            ):
                with self.subTest(prompt=prompt, hold=hold):
                    text = prompt + " " + hold
                    self.assertTrue(repository_constraints(text).blocked)
                    for mode in ("auto", "repository"):
                        intent = delivery_intent(text, mode=mode, check_workspace=True)
                        self.assertTrue(intent.discussion and not intent.confirm_scoped_edit)

    def test_interface_composition_cannot_hide_other_protected_objects(self):
        from orchestration.delivery_intent import delivery_intent

        for suffix in (
            "Leave tests and the body unchanged.", "Keep the signature and all code intact.",
            "Keep the signature and tests and module unchanged.", "Keep signature and tests unchanged tomorrow.",
            "Preserve the signature. Use builtins without imports and edits.",
            "Preserve the signature. Preserve every character in the file.",
            "Preserve the signature. Preserve every character including the entire module.",
            "Preserve the public API.", "Preserve the current API and all code.",
            "השאר את החתימה ואת הקוד ללא שינוי.", "שמור על החתימה. לא כולל שינוי בקובץ.",
        ):
            with self.subTest(guard=suffix):
                prompt = "Fix the formatter in frame.py. " + suffix
                self.assertTrue(delivery_intent(prompt, check_workspace=True).discussion)
                self.assertTrue(delivery_intent(prompt, mode="repository").discussion)

    async def test_interface_limits_preserve_only_one_python_body_through_auto(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        for prompt, confirm in (
            ("תקן את ההמרה בקובץ units.py. אין לשנות את החתימה ואת הבדיקות.", False),
            ("תקן את ההמרה בקובץ units.py. שמור על הממשק והבדיקות הקיימות.", False),
            ("Fix the conversion in units.py. Preserve the interface and tests.", False),
            ("תקן את ההמרה בקובץ units.py. לקריאה בלי ערכים התוצאה ריקה. "
             "אין לערוך את החתימה או את הבדיקות.", False),
            ("Fix the conversion in units.py. Do not change the signature or tests.", False),
            ("This conversion fails for fractions. Please repair scale in units.py. "
             "Preserve the input, the API and tests.", True),
            ("The rounding is wrong. Update the conversion in units.py. Keep the signature unchanged.", True),
        ):
            with self.subTest(prompt=prompt):
                constraints = repository_constraints(prompt)
                self.assertTrue(constraints.fixed_signature)
                self.assertFalse(constraints.blocked)
                self.assertEqual(constraints.only, ("units.py",))
                with patch("backend.strategy_routing._classify",
                           return_value=(("repair", "repository"), None, None)) as classify:
                    choice = await select_strategy(ConversationMessage(prompt=prompt), {"artifact": None, "recent": []},
                                                   gateway=None, capacity=None, limits=None)
                self.assertEqual(classify.called, confirm)
                self.assertEqual((choice.mode, choice.blocker), ("repository", "workspace_required"))
                for veto in (" Wait for my consent.", " Do not edit.", " רק הסבר.", " אין לשנות קבצים.",
                             " Keep units.py intact.", " אל תריץ בדיקות.", " אל תערוך את הקוד.",
                             " Wait.", " Wait until I sign off.", " Wait for my sign-off.", " Only suggest a patch.",
                             " אין אישור לערוך.", " המתן.", " רק תציע תיקון."):
                    self.assertTrue(delivery_intent(prompt + veto, check_workspace=True).discussion, veto)

        for prompt in (
            "Explain how to fix units.py. Preserve the API.",
            "This is an example. Update scale in units.py. Preserve the API.",
            "Critique this wording for the repository. Fix the rounding in units.py. Keep the signature unchanged.",
            "This repo is frozen until next week. Fix scale in units.py. Preserve the API.",
            "Our repo was frozen yesterday. Fix the conversion in units.py. Preserve the API.",
            "Review the failing test. Fix the conversion in units.py. Preserve the API.",
            "The customer asked: Fix units.py. Keep the signature unchanged.",
            "Should we edit it? Repair units.py. Preserve the API.",
            "Edit units.py and rates.py. Preserve the signature.",
            "Fix scale in units.py. Preserve the inputs and the whole module.",
            "Repair the scale in units.py. Preserve the public interface.",
            "Repair the conversion in units.py. Preserve the API or all source code.",
            "Update the conversion in units.ts. Preserve the signature.",
            "Repair code. Change scale in units.py. Keep the signature unchanged.",
            "תקן את השגיאה בקובץ units.py. אין לערוך את החתימה או את הקוד.",
            "תקן את השגיאה בקובץ units.py. אין לשנות את החתימה בלי אישור.",
            "תקן את השגיאה בקובץ units.py. בלי אישור התוצאה ריקה. אין לשנות את החתימה.",
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(delivery_intent(prompt, check_workspace=True).discussion)

    def test_later_hold_vetoes_a_scoped_edit_in_both_modes(self):
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        for prefix, limit, pauses in (
            ("Fix conversion in heat.py.", "Preserve the signature.",
             ("Wait until I send the data.", "Wait for my notes.", "Only once I authorize it.",
              "Not yet.", "Hold on.", "Do it later.", "Do this tomorrow.", "Wait until we agree.",
              "Only after you get my approval.", "Only after I approve the patch.",
              "No writing new code.", "Plan to apply the change later.", "No touching files.",
              "Please leave the actual edits for tomorrow.")),
            ("תקן את הסכום בקובץ heat.py.", "אין לשנות את החתימה.",
             ("רק אחרי קבלת אישור.", "רק לאחר קבלת ההרשאה.", "עדיין לא.", "לא עכשיו.",
              "אחרי שאתן רשות.", "חכה עד שאשלח נתונים.", "המתן להודעה ממני.")),
        ):
            for pause in pauses:
                prompt = f"{prefix} {pause} {limit}"
                with self.subTest(prompt=prompt):
                    self.assertTrue(repository_constraints(prompt).blocked)
                    for mode in ("auto", "repository"):
                        self.assertTrue(delivery_intent(prompt, mode=mode, check_workspace=True).discussion)

    def test_api_references_outside_python_keep_the_original_route(self):
        from orchestration.delivery_intent import delivery_intent

        for prompt, mode in (("Build a React event dashboard.", "engineering"),
                             ("Fix billing.js in my repo.", "repository")):
            with self.subTest(prompt=prompt):
                self.assertEqual(delivery_intent(prompt + " Preserve the API.", check_workspace=True).mode, mode)

    def test_optional_input_default_is_separate_from_mutation_permission(self):
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        request = "עדכן את הפונקציה בקובץ date.py. הוסף פרמטר אופציונלי. "
        protect = " השאר את הבדיקות ללא שינוי."
        for value in ("כשערך לא נמסר שמור על ההתנהגות הקיימת.",
                      "אם הערך לא סופק שמור על ברירת המחדל."):
            prompt = request + value + protect
            with self.subTest(prompt=prompt):
                constraints = repository_constraints(prompt)
                self.assertEqual(constraints.only, ("date.py",))
                self.assertFalse(constraints.blocked or constraints.fixed_signature)
                self.assertEqual(delivery_intent(prompt, check_workspace=True).mode, "repository")
        for veto in ("אם לא נמסר אישור שמור על ההתנהגות הקיימת.",
                     "כשערך לא נמסר אל תשנה את הקוד.", "שמור על כל הקבצים.",
                     "לבינתיים בלי עריכות, החזר הצעה.", "לבינתיים בלי תיקונים, החזר הצעה.",
                     "לבינתיים בלי נגיעות התוצאה צריכה להיות הסבר.",
                     "שמור על ההתנהגות הקיימת ושמור על הממשק.",
                     "לא נמסר אישור. שמור על ההתנהגות הקיימת."):
            with self.subTest(veto=veto):
                self.assertTrue(delivery_intent(request + veto + protect, check_workspace=True).discussion)

    async def test_preserving_tests_with_an_explicit_edit_object_narrows_the_workspace(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import repository_constraints

        async def route(text):
            with patch("backend.strategy_routing._classify", return_value=(("repair", "current"), None, None)):
                return await select_strategy(ConversationMessage(prompt=text), {"artifact": None, "recent": []},
                                             gateway=None, capacity=None, limits=None)

        for prompt, target in (
            ("Please fix the date rollover in lib/calendar_day.py. Preserve the original tests.", "lib/calendar_day.py"),
            ("עדכן את פענוח הטקסט בקובץ decoder.py. אל תשנה את הבדיקות.", "decoder.py"),
            ("Refactor parser.ts without modifying the tests.", "parser.ts"),
            ("Repair the loop in table.py. Run the tests before editing. Keep tests unchanged.", "table.py"),
            ("Run the tests first, then repair the filter in items.js. Leave the tests intact.", "items.js"),
            ("תקן במאגר את חישוב המחיר בקובץ cost.py. אל תשנה את הבדיקות.", "cost.py"),
            ("Fix the failure in tests/test_dispatch.py. Edit only dispatch.py. Preserve tests.", "dispatch.py"),
            ("Repair the mismatch described in README.md. Edit only flux.py.", "flux.py"),
        ):
            with self.subTest(prompt=prompt):
                choice = await route(prompt)
                self.assertEqual((choice.mode, choice.blocker), ("repository", "workspace_required"))
                constraints = repository_constraints(prompt)
                self.assertFalse(constraints.blocked)
                self.assertEqual(constraints.only, (target,))

        for prompt in (
            "Explain how to fix the parser in data.py. Preserve tests.",
            'Consider this example: "Fix the parser in data.py." Preserve tests.',
            "Should I fix the parser in data.py? Preserve tests.",
            "Fix the parser in data.py? Preserve tests.",
            "Fix the parser in data.py. Preserve tests. Do not run anything.",
            "Fix the parser in data.py. Preserve data.py and tests.py.",
            "Fix the parser in data.py. Edit only other.py. Preserve tests.",
            "Fix the parser in one.py or two.py. Preserve tests.",
            "Fix the parser in ../outside.py. Preserve tests.",
            "Fix the parser in tests/test_data.py. Preserve tests.",
            "Fix the parser in the sample below. Preserve data.py.",
            "Fix the parser in data.py if I approve later. Preserve tests.",
            "Fix the parser in data.py. Wait for my approval before editing. Preserve tests.",
            "Fix the parser in data.py. This is only an example. Preserve tests.",
            "Modify the parser in this repository. Edit only data.py. Ask me first.",
            "תקן את החישוב בקובץ cost.py. המתן לאישור שלי לפני ביצוע השינוי. אל תשנה את הבדיקות.",
            "תקן במאגר את הסכום בקובץ cost.py. זו רק דוגמה. אל תשנה את הבדיקות.",
            "רק הסבר למה כתוב 'תקן בקובץ data.py'. אל תשנה את הבדיקות.",
            "עדכן את החישוב בקובץ data.py. אל תשנה את הבדיקות. כרגע רק אשר.",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual((await route(prompt)).mode, "auto")

        for prompt in (
            "Repair task.py in this repo now. Change queue.py later. Preserve tests.",
            "Fix task.py now and edit queue.py tomorrow in this repo. Keep tests unchanged.",
            "תקן את task.py במאגר עכשיו. תקן את queue.py אחר כך. אל תשנה את הבדיקות.",
            "Fix task.py. Keep tests unchanged. Wait until I reply.",
            "תקן את task.py במאגר רק אם אגיד כן. אל תשנה את הבדיקות.",
            "Fix task.py. Keep tests unchanged. First show me your plan.",
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(repository_constraints(prompt).blocked)
                self.assertEqual((await route(prompt)).mode, "auto")

        multi = "Fix the logic in this repo in cart.py. Update taxes.py to match. Preserve tests."
        self.assertEqual((await route(multi)).mode, "repository")
        self.assertEqual(repository_constraints(multi).only, ())

    async def test_independent_edit_and_a_file_limit_require_workspace_evidence(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import repository_constraints

        async def route(prompt, decision=("repair", "current")):
            with patch("backend.strategy_routing._classify", return_value=(decision, None, None)):
                return await select_strategy(ConversationMessage(prompt=prompt), {"artifact": None, "recent": []},
                                             gateway=None, capacity=None, limits=None)

        for prompt, paths in (
            ("Reruns duplicate records. Fix the importer. Modify only lib/load.py.", ("lib/load.py",)),
            ("Fix the importer in this repository. Only modify src/read.py and src/write.py.",
             ("src/read.py", "src/write.py")),
            ("Repair this repo. Restrict your changes to lib/units.py.", ("lib/units.py",)),
            ("Use Python to fix sorting. Keep keys.py as is and apply changes in src/sort.py only.",
             ("src/sort.py",)),
            ("במצב מקומי עדכן את הסינון. מותר לשנות רק את view.py.", ("view.py",)),
            ("Fix this repository. Limit edits to: src/export.py. Return only the first line.", ("src/export.py",)),
            ("תקן את העיגול במאגר. הגבל את השינויים לקובץ price.py.", ("price.py",)),
            ("תקן במאגר את המיון. הגבל את השינויים ל־sort.py.", ("sort.py",)),
            ("Implement validation in this repository. Edit only a.py and b.py and run existing tests.",
             ("a.py", "b.py")),
            ("הסדר שגוי. תקן את המיון. שנה רק את sort.py והרץ את הבדיקות.", ("sort.py",)),
        ):
            with self.subTest(prompt=prompt):
                choice = await route(prompt)
                self.assertEqual((choice.mode, choice.blocker), ("repository", "workspace_required"))
                self.assertEqual(repository_constraints(prompt).only, paths)
        for prompt in (
            "Explain the following. Fix the importer. Edit only lib/load.py.",
            "Consider this example: Fix the importer. Edit only lib/load.py.",
            "Do we need a fix? Change the importer. Modify only lib/load.py.",
            "Update the importer? Modify only lib/load.py.",
            "Edit only lib/load.py. Preserve tests.",
            "Only modify lib/load.py.",
            "Limit edits to lib/load.py.",
            "Fix this repository. Changes are limited to a.py or b.py.",
            "Fix this repository. Only edit a.py. Keep a.py as-is.",
            "Use Python to fix sorting. Keep keys.py as is and apply changes in keys.py only.",
            "Use Python to edit only view.py.",
            "If approved, make all edits in helpers.py only.",
            "Repair this repository. Make edits in helpers.py only after approval.",
            "במצב מקומי עדכן את הסינון. מותר לערוך רק את view.py או ui.py.",
            "תקן במאגר. מותר לשנות רק את view.py. אין לשנות את view.py.",
            "Repair this repo. Limit edits to a.py. Wait for my approval.",
            "Fix this repository. Only update a.py when I ask.",
            "Fix this repository. Only edit a.py. Restrict changes to b.py.",
            "Fix this repository. If the owner agrees, only modify a.py.",
            "Fix this repository. Should I only modify a.py?",
            "Fix this repository. Only edit a.py and b.py. Leave b.py untouched.",
            "Fix this repository. Only edit a.py and b.py. b.py must remain unchanged.",
            "Implement the change in this repository. Changes to lib/list.js are prohibited.",
            "Update the importer in this repo. src/data.py is off-limits.",
            "Repair this repo. Leave all files as they are, including load.py.",
            "תקן במאגר את המיון. אין לערוך את sort.py או data.py.",
            "תקן במאגר. תקן רק את a.py ואת b.py. השאר את b.py כמו שהוא.",
            "תקן במאגר. הגבל את השינויים לקובץ a.py. אל תשנה את a.py.",
            "Fix the importer. Edit only lib/load.py and run tests or other.py.",
            "Fix the importer. Edit only lib/load.py and run tests. No code changes.",
            "Fix the importer. Edit only lib/load.py and run tests. Leave lib/load.py unchanged.",
            "Fix the importer. Edit only lib/load.py. Only acknowledge.",
            "תקן את המיון. שנה רק את sort.py והרץ את הבדיקות. רק הסבר.",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual((await route(prompt)).mode, "auto")
        narrative = "Here is a hypothetical example. Fix the cache. Edit only server.py."
        for intent in ("explain", "example", "plan"):
            self.assertEqual((await route(narrative, (intent, "none"))).mode, "auto")
        self.assertEqual((await route(narrative, None)).blocker, "intent_unavailable")
        self.assertEqual((await route(narrative, ("build", "source"))).blocker, "intent_unclear")
        for prefaced in (
            "For a hypothetical example, fix the importer. Edit only lib/load.py.",
            "In the future, update the loader. Edit only a.py.",
            "בדוגמה בלבד, תקן את החישוב. שנה רק את totals.py.",
        ):
            with self.subTest(prefaced=prefaced):
                self.assertEqual((await route(prefaced, ("example", "none"))).mode, "auto")
                self.assertEqual((await route(prefaced, None)).blocker, "intent_unavailable")
        for ordinary in ("I need a weather report.", "Write a haiku about JavaScript."):
            self.assertIsNone((await route(ordinary, ("other", "none"))).blocker)
        request = "We need a web app. Provide a preview with index.html and plan.js."
        self.assertEqual((await route(request, ("other", "none"))).blocker, "intent_unclear")

    async def test_explicit_build_survives_a_comma_numbers_and_a_named_file_list(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import work_directive
        from orchestration.source_actions import standalone_manifest

        for request, inventory in (
            ("בנה לוח סימון, בכל לחיצה הוסף 5 עד 20. ",
             "השתמש רק בקבצים index.html, board.css ו־turn.js, בלי חיבור לרשת."),
            ("בני טופס הנחה, שמחשב 12 אחוזים מהמחיר. ",
             "השתמשי בדיוק בקבצים הבאים: index.html, board.css ו-turn.js."),
            ("Create a working attendance tool, count 3 sessions for each participant. ",
             "Use only the following files: index.html, board.css and turn.js."),
        ):
            with self.subTest(request=request):
                self.assertTrue(work_directive(request, current_artifact=False))
                self.assertEqual(standalone_manifest(request + inventory), (("index.html", "board.css", "turn.js"), "."))
                with patch("backend.strategy_routing._classify", side_effect=AssertionError("explicit files")):
                    route = await select_strategy(ConversationMessage(prompt=request + inventory),
                                                  {"artifact": None, "recent": []},
                                                  gateway=None, capacity=None, limits=None)
                self.assertEqual((route.mode, route.intent), ("engineering", "build"))

        for text in (
            "Use only the files index.html and other resources.",
            "השתמש רק בקבצים index.html ועוד קבצים מתאימים.",
            "Use only these files from the folder index.html.",
            'Explain the instruction "Use only the following files: index.html and turn.js."',
        ):
            with self.subTest(prompt=text):
                self.assertEqual(standalone_manifest(text), ((), None))

    async def test_source_brief_with_interactions_never_completes_as_page_clarification(self):
        prompt = ("We need a working offline dashboard. Click a room to select it. "
                  "Provide a preview with index.html, rooms.js and room.css.")
        with TemporaryDirectory() as root:
            async with chat_api(root, {"MODEL_PROVIDER": "mock", "RELAY_AUTOMATIONS_DISABLED": "1"}) as api:
                chat, response = await self.submit(api, prompt)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertIn(response.json()["code"], {"execution_not_configured", "intent_unavailable"})
                self.assertEqual((await api.get(chat)).raise_for_status().json()["runs"], [])

    async def test_ambiguous_scoped_edit_classifies_only_intent_and_never_trusts_a_target(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.capacity import JobCapacity
        from orchestration.planning import EngineLimits
        from tests.test_adaptive_gateway import LIGHT, make_gateway, native

        def reply(payload):
            self.assertEqual(payload["format"]["required"], ["intent"])
            return httpx.Response(200, json=native(payload["model"], json.dumps(decision)))

        gateway = make_gateway(reply, pinned_model=LIGHT)
        limits = EngineLimits(max_tokens=9600)
        prompt = "The export includes hidden notes. Remove this defect. Fix the exporter. Edit only render.py."
        for decision, mode, blocker in (
            ({"intent": "edit"}, "repository", "workspace_required"),
            ({"intent": "example"}, "auto", None),
            ({"intent": "unclear"}, "auto", "intent_unclear"),
            ({"intent": "edit", "target": "managed"}, "auto", "intent_unavailable"),
            ({"intent": ["repair"]}, "auto", "intent_unavailable"),
        ):
            for request in (
                prompt,
                "Inside the repository please fix the delimiter. Keep HISTORY.md unchanged.",
                "הוסף במאגר עמודה לסיכום. השאר את GUIDE.md ללא שינוי.",
            ):
                with self.subTest(request=request, decision=decision):
                    choice = await select_strategy(ConversationMessage(prompt=request),
                                                   {"artifact": {"mode": "engineering"}, "recent": []},
                                                   gateway=gateway, capacity=JobCapacity(limits), limits=limits)
                    self.assertEqual((choice.mode, choice.blocker), (mode, blocker))
                    self.assertEqual(choice.model_usage["calls"], 1)

    def test_preservation_does_not_supply_a_repository_or_conflict_with_a_hold(self):
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        protected = " Keep POLICY.md unchanged."
        for request in ("Inside the repository repair the delimiter.", "Add a flag in the current repository."):
            self.assertEqual(repository_constraints(request + protected).preserve, {"policy.md"})
            self.assertTrue(delivery_intent(request + protected, check_workspace=True).confirm_scoped_edit)
        edit = "Inside this repository repair the conversion." + protected
        for extra, confirm in (
            ("\nscale(0) == 0\nscale(10) == 1", True),
            ("\nscale(1) == 1\nWait for approval.", False),
            ("\nscale(1) == 1 # wait", False),
            ("\nscale(fetch()) == 1", False),
            ("\nscale(0) == 0\nscale(0) == 2", False),
        ):
            with self.subTest(extra=extra):
                intent = delivery_intent(edit + extra, check_workspace=True)
                self.assertEqual(intent.confirm_scoped_edit, confirm)
                self.assertEqual(intent.discussion, not confirm)
        for request in (
            "Add a flag.", "Inside this repository please explain the delimiter.",
            "A sample request. Add a flag in the current repository.",
            "Add a flag in the current repository after my sign-off.",
            "Add a flag in the current repository only if I agree.",
            "Add a flag in the current repository. Do not modify anything yet.",
            "Add a flag in the current repository. Leave all source files alone.",
            "Inside the other repository add a flag.", "Add a flag to the current repository?",
        ):
            with self.subTest(request=request):
                intent = delivery_intent(request + protected, check_workspace=True)
                self.assertTrue(intent.discussion and not intent.confirm_scoped_edit)
        for request in (
            "Review the request without acting on it. Change the password form in our repo.",
            "אל תבצע את הבקשה המצורפת. תוסיף במאגר שדה טלפון.",
            "Repair the importer in this repository after my sign off.",
        ):
            self.assertTrue(delivery_intent(request, check_workspace=True).discussion)

    def test_protected_test_constraints_do_not_cancel_a_separate_repository_edit(self):
        from orchestration.delivery_intent import delivery_intent, explicitly_read_only_check

        for request in (
            "Refactor the parser in this repository without changing the original tests.",
            "Update the importer in this repository without modifying tests.",
            "Fix the parser in this repository. Don't touch the tests.",
            "Update the importer in this repo. Do not alter any tests.",
            "In this codebase, update the importer. Do not edit any tests.",
            "שנה במאגר את מיון התוצאות. השאר את הבדיקות הקיימות ללא שינוי.",
            "עדכן במאגר את התצוגה. השאר את מצב הלילה כברירת מחדל ואת הבדיקות ללא שינוי.",
        ):
            with self.subTest(request=request):
                self.assertEqual(delivery_intent(request).mode, "repository")
                for mode in ("engineering", "application"):
                    self.assertTrue(delivery_intent(request, mode=mode).discussion)
        for request in (
            "Update the parser in this repo without editing any files.",
            "Update the parser in this repo. Do not edit test.py or any other files.",
            "Fix the parser in this repository. Don't touch the tests or source code.",
            "Fix the parser in this repository. Don't touch any files.",
            "Update the parser in this repo. Do not edit tests.py or any other files.",
            "Update the parser in this repo. Do not edit tests. Do not change any files.",
            "Update the parser in this repo. Never write anything. Do not edit tests.",
            "Update the parser in this repo. Read only. Do not edit tests.",
            "Update the parser in this repo. No code changes. Do not edit tests.",
            "Update the parser in this repo. Do not make any changes. Do not edit tests.",
            "In this repository, implement a static app. Do not modify tests.",
            "עדכן במאגר את החישוב. השאר את הפרויקט ואת הבדיקות ללא שינוי.",
            "עדכן במאגר את החישוב. השאר את הקוד ללא שינוי כברירת מחדל ואת הבדיקות ללא שינוי.",
            "עדכן במאגר את החישוב. השאר את 'parser.py' ואת הבדיקות ללא שינוי.",
            "Update the parser in this repo. Do not modify tests or source files.",
            "Update the parser in this repo without changing tests. Explanation only.",
            "Explain how to fix this repository without changing the tests.",
            "עדכן במאגר את החישוב. השאר את הקוד ואת הבדיקות ללא שינוי.",
            "עדכן בריפו את החישוב. רק הסבר, בלי שינוי.",
            "תקן את הקוד במאגר. אל תשנה את הקבצים. השאר את הבדיקות ללא שינוי.",
        ):
            with self.subTest(request=request):
                self.assertTrue(delivery_intent(request).discussion)
        self.assertTrue(explicitly_read_only_check("Run the tests without changing anything."))

    def test_data_preservation_clause_does_not_waive_a_write_ban(self):
        from orchestration.delivery_intent import delivery_intent, repository_constraints

        # A data-preservation clause is a constraint on the change, not a veto.
        # These should be recognized as scoped edits, not discussion-only.
        for request in (
            "Add search to the application, but do not change the existing data.",
            "Add search to the app, without changing the existing data.",
            "Add search to the app, do not delete any records.",
            "Add search, but do not delete the user records.",
            "תוסיף חיפוש לאפליקציה, אבל אל תשנה את הנתונים הקיימים.",
            "תוסיף חיפוש לאפליקציה בלי לשנות את הנתונים הקיימים.",
            "תוסיף מיון חדש, אל תשנה את הנתונים.",
        ):
            with self.subTest(request=request):
                intent = delivery_intent(request, check_workspace=True)
                self.assertFalse(intent.discussion, request)
                self.assertFalse(repository_constraints(request).blocked, request)

        # These should remain blocked (write bans, not data constraints).
        for request in (
            "Add search to the app, but do not change the tests.",
            "Add search to the app. Do not edit any files.",
            "Add search. אל תשנה את הקוד.",
            "Add search to the app, but do not change the code.",
            "Add search to the app, but do not change the repository.",
            "עדכן את אותו אתר. בכל לחיצה סמן בחירה בלי לשנות את הקוד.",
        ):
            with self.subTest(request=request):
                intent = delivery_intent(request, check_workspace=True)
                self.assertTrue(intent.discussion, request)

    def test_scoped_file_preservation_requires_a_distinct_repository_instruction(self):
        from orchestration.delivery_intent import delivery_intent, restricted_edit_path

        request = "Fix the typo. Edit only a.py and keep b.py unchanged."
        self.assertEqual(delivery_intent(request, mode="repository").mode, "repository")
        self.assertTrue(delivery_intent(request).discussion)
        for prompt, target in (
            ("Fix this repository. Edit only ui/tabs.js and leave theme.css and main.js unchanged.", "ui/tabs.js"),
            ("עדכן בריפו את המבנה. שנה רק את parser.py והשאר את api.py ואת docs.md ללא שינוי.", "parser.py"),
        ):
            self.assertEqual(restricted_edit_path(prompt), target)
            self.assertEqual(delivery_intent(prompt).mode, "repository")
            self.assertTrue(delivery_intent(prompt, mode="engineering").discussion)
            self.assertTrue(delivery_intent(prompt, mode="application").discussion)
            self.assertTrue(delivery_intent(prompt + " Do not write any files.").discussion)
            self.assertTrue(delivery_intent(prompt + " רק הסבר.").discussion)
            self.assertIsNone(restricted_edit_path('The quote is "' + prompt + '"'))
        for prompt in (
            "Fix this repository. Edit only app.py and leave APP.py unchanged.",
            "תקן בריפו. שנה רק את parser.py והשאר את כל הקוד ללא שינוי.",
            "תקן בריפו. שנה רק את a.py והשאר את b.py ללא שינוי. שנה רק את b.py והשאר את a.py ללא שינוי.",
            "Update this repository. Do not change anything. Edit only view.js and keep data.js unchanged.",
        ):
            self.assertTrue(delivery_intent(prompt).discussion)

    async def test_check_then_repair_keeps_repository_scope_and_global_vetoes(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import explicitly_read_only_check, repository_constraints

        async def route(prompt, mode):
            with patch("backend.strategy_routing._classify", return_value=(("repair", "repository"), None, None)):
                return await select_strategy(ConversationMessage(prompt=prompt, mode=mode),
                                             {"artifact": None, "recent": []},
                                             gateway=None, capacity=None, limits=None)

        for mode in ("auto", "repository"):
            for prompt, paths in (
                ("Please run tests on the current repo and fix any failures without modifying the tests. "
                 "Show me a diff.", ()),
                ("תריץ את הבדיקות בריפו ותתקן את מה שנכשל, בלי לשנות את הבדיקות. תראה לי את הדיף.", ()),
                ("Run the original tests in this repository first, then repair lib/items.py. Never edit tests.",
                 ("lib/items.py",)),
                ("Run tests in the repository before editing, then fix the parser. Do not modify the tests.", ()),
                ("הרץ את הבדיקות המקוריות במאגר לפני השינוי ואז תקן את שגיאת העיגול. אל תשנה בדיקות.", ()),
                ("תריצי את הבדיקות בריפו לפני העריכה. תקני את הטעות בדוח. אל תשני את הבדיקות.", ()),
                ("הרץ את הבדיקות במאגר הזה. תקן את החישוב בקובץ amounts.py. אל תשנה את הבדיקות.",
                 ("amounts.py",)),
            ):
                with self.subTest(prompt=prompt, mode=mode):
                    selected = await route(prompt, mode)
                    self.assertFalse(explicitly_read_only_check(prompt))
                    self.assertEqual((selected.mode, selected.intent, selected.blocker),
                                     ("repository", "edit" if mode == "auto" else None,
                                      "workspace_required" if mode == "auto" else None))
                    scope = repository_constraints(prompt)
                    self.assertTrue(scope.baseline)
                    self.assertEqual(scope.only, paths)
                    self.assertFalse(scope.blocked)

            for prompt in (
                "Run tests in this repo without modifying the tests.",
                "Run the tests in this repo before editing. Do not change anything.",
                "Run tests in this repo before editing, then review the report. Never edit the tests.",
                "הרץ את הבדיקות במאגר לפני התיקון ואז תקן את החישוב. אל תשנה את הקוד.",
                "Run tests on the current repo and fix any failures. Do not change anything.",
                "Run tests in this repo and fix the issue. Tests only.",
                "Run the tests in this repo and fix the bug. Only run tests. Do not modify tests.",
                "Run the tests in this repo. Do not change tests or source files.",
                "הרץ את הבדיקות במאגר הזה בלי לשנות שום דבר.",
                "תריץ את הבדיקות בריפו ותתקן את התקלה. רק בדיקות.",
                "תריץ את הבדיקות בריפו ותתקן את החישוב. בדיקות בלבד. אל תשנה את הבדיקות.",
                "תריץ את הבדיקות בריפו ותתקן את מה שנכשל. אל תשנה את הקוד.",
            ):
                with self.subTest(prompt=prompt, mode=mode):
                    self.assertTrue(explicitly_read_only_check(prompt))
                    self.assertEqual((await route(prompt, mode)).intent, "test")

            for prompt in (
                "Run the tests in this repo and fix only the tests. Never edit tests.",
                "Run tests in this repository. Fix the parser if I approve. Do not edit tests.",
                "Run tests in this repository and fix the parser after the review. Do not edit tests.",
                "Run tests in this repository and repair tests/test_data.py. Preserve tests.",
                "Run tests in this repository and repair ../outside.py.",
                "Run tests in this repository and repair a.py or b.py. Preserve tests.",
                "Run tests in this repository and fix lib/items.py. Leave lib/items.py unchanged.",
                "Run tests in this repo. Fix the counter? Without modifying tests.",
                "Run tests on this repo. Fix the parser in another repository. Do not edit tests.",
                'Run tests in this repo and explain "fix the parser". Do not edit tests.',
                "הרץ את הבדיקות במאגר הזה ותקן את הקוד. המתן לאישור שלי. אל תשנה את הבדיקות.",
            ):
                with self.subTest(prompt=prompt, mode=mode):
                    selected = await route(prompt, mode)
                    self.assertTrue(selected.mode == "auto" or selected.intent == "test" or
                                    selected.blocker == "discussion_requested", selected)

    async def test_numeric_result_bounds_do_not_cancel_a_scoped_repository_edit(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.delivery_intent import repository_constraints

        context = {"artifact": None, "recent": ["Only acknowledge the proposed rule for now."]}
        for prompt, paths, body in (
            ("עדכן את החיוב במאגר. הפחת את הזיכוי ואל תרד מתחת לאפס. שמור על הבדיקות.", (), None),
            ("תקן את המאזן בריפו. התוצאה לא תרד מתחת ל־5. שמור על הבדיקות.", (), None),
            ("תקן את מדד האיכות בריפו. הערך לא יעלה מעל 100. שמור על הבדיקות.", (), None),
            ("תקן את החישוב במאגר. הפונקציה מקבלת מספר שלם לא שלילי. שמור על הבדיקות.", (), None),
            ("עדכן את המדד בריפו. הקלטים שלמים ולא שליליים. השאר את הבדיקות ללא שינוי.", (), None),
            ("Repair the score in this repository. Deduct the penalty but don't go below zero. Preserve tests.", (), None),
            ("Fix the average in stats.py. Never let the result rise above 8.5. Preserve tests.", ("stats.py",), None),
            ("Fix only scale in plot.py. Do not go below 0.25. Keep tests unchanged.", ("plot.py",), "scale"),
        ):
            with self.subTest(prompt=prompt), patch("backend.strategy_routing._classify") as classify:
                choice = await select_strategy(ConversationMessage(prompt=prompt), context,
                                               gateway=None, capacity=None, limits=None)
                classify.assert_not_called()
                self.assertEqual((choice.mode, choice.intent, choice.blocker),
                                 ("repository", "edit", "workspace_required"))
                scope = repository_constraints(prompt)
                self.assertTrue(scope.scoped)
                self.assertFalse(scope.blocked)
                self.assertEqual((scope.only, scope.body_only), (paths, body))

    async def test_numeric_bounds_cannot_grant_edit_authority_or_hide_another_veto(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy

        context = {"artifact": {"mode": "repository"}, "recent": ["Update the calculation in this repository."]}
        he = "עדכן את המאזן בריפו. שמור על הבדיקות. "
        en = "Update the score in this repository. Preserve tests. "
        for prompt in (
            "אל תרד מתחת לאפס. שמור על הבדיקות.",
            '"Update the score in this repository." Do not go below zero. Preserve tests.',
            "הסבר איך לתקן את הסכום במאגר. התוצאה לא תרד מתחת ל־5. שמור על הבדיקות.",
            he + "אל תרד מתחת לאפס. אל תשנה קבצים.",
            he + "התוצאה לא תרד מתחת ל־5. רק הסבר.",
            he + "מספר הקבצים לא יעלה מעל 2.",
            he + "מבחינת קבצים, אל תעלה מעל 5.",
            he + "אל תרד מתחת למגבלה.",
            he + "הקלט הוא מספר לא שלילי, לא לערוך את הקובץ.",
            he + "הקלטים שלמים ולא שליליים. לא לשנות.",
            he + "הקלטים לא שליליים. בלי אישור.",
            he + "הקלטים לא לעריכה.",
            "הקלט הוא מספר לא שלילי. שמור על הבדיקות.",
            en + "Never go below zero. Wait for my confirmation.",
            en + "Do not change any files. Never let the result rise above 8.5.",
            en + "Never go above 2 files.",
            en + "For the number of changes: never go above 3.",
            en + 'Do not go below "5".',
            en + "Do not go below 4 or edit the adapter.",
        ):
            with self.subTest(prompt=prompt), patch("backend.strategy_routing._classify",
                                                    return_value=(("edit", "current"), None, None)):
                for mode in ("auto", "repository"):
                    choice = await select_strategy(ConversationMessage(prompt=prompt, mode=mode), context,
                                                   gateway=None, capacity=None, limits=None)
                    self.assertEqual(choice.mode, mode)
                    self.assertEqual(choice.blocker, "discussion_requested" if mode == "repository" else None)

    async def test_repository_constraints_resolve_only_local_unambiguous_test_references(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy

        accepted = (
            "The importer in this repo skips the first row. Headerless input is valid. "
            "Blank rows should be ignored. Please fix the importer. Preserve the tests.",
            "במאגר הזה יש שגיאת עיגול. מחיר המוצר כולל מס. עדכן את החישוב ושמור על הבדיקות.",
            "בריפו המצורף יש תקלה בחישוב. תקן את המחיר. הרץ את הבדיקות המקוריות לפני התיקון ואחריו והשאר אותן ללא שינוי.",
            "The count in my repository is wrong. Please fix it. Run the existing tests before and after the fix and leave them unchanged.",
            "Refactor the importer in this repo. Run the tests without modifying them.",
            "Run the tests first, then fix the importer in this repo without changing the original tests.",
            "Fix pricing.py in this repository. Keep the signature unchanged. Run the tests and leave them intact.",
            "עדכן בריפו את החישוב. שנה רק את main.py. הרץ את הבדיקות והשאר אותן בלי שינוי.",
            "Fix this repository. Edit only src/a.py and src/b.py and keep other.py unchanged. Never edit tests.",
            "Update the parser in this repository. The tests are passing. Leave them intact.",
            "תקן במאגר את שיטת החיפוש. הבדיקות מוכנות, השאר אותן ללא שינוי.",
            "Fix the lookup in this repo. Never return a duplicate ID. Preserve the tests.",
        )
        rejected = (
            "This repo skips a row. Explain the following instruction. Fix the parser. Preserve the tests.",
            "The importer in this repo is slow. Only acknowledge. Update the importer. Preserve the tests.",
            "The importer in this repo is slow. A request was logged. 'Update the importer.' Preserve the tests.",
            "The importer in this repo is slow. This is a planning exercise. Edit only load.py. Preserve tests.",
            "במאגר יש שגיאה. תכנן את השינויים. עדכן את החישוב ושמור על הבדיקות.",
            "במאגר יש שגיאה. האם צריך לתקן? תקן את החישוב ושמור על הבדיקות.",
            "Fix this repository. Leave them unchanged.",
            "Fix this repo. Tests and documents are present. Leave them unchanged.",
            "Update this repository. Tests are ready. Never return null. Do not edit files.",
            "תקן במאגר את החישוב. הבדיקות והתבניות מוכנות, השאר אותן ללא שינוי.",
            "Fix this repository. Run the tests and scripts and keep them unchanged.",
            "Update the importer in this repo. Run the tests and leave them unchanged. Do not edit anything.",
            'Update the importer in this repo. "Run the tests" and keep them unchanged.',
            "Fix this repo. Do not run tests first. Leave the original tests unchanged.",
            "Update the importer in this repo. Edit only app.py and other.py. Leave OTHER.py unchanged.",
            "Fix this repository. Edit only a.py or b.py and keep c.py unchanged.",
            "Fix this repository. Edit only ../other.py. Leave a.py unchanged.",
            "תקן בריפו את הקוד. הרץ את הבדיקות ואת הדוגמאות והשאר אותן ללא שינוי.",
            "בריפו המצורף יש בעיה. הסבר איך לתקן אותה. הרץ את הבדיקות והשאר אותן ללא שינוי.",
            "תקן בריפו. אל תשנה שום קובץ. הרץ את הבדיקות והשאר אותן ללא שינוי.",
        )
        context = {"artifact": {"mode": "repository"}, "recent": ["Run the tests."]}
        for mode in ("auto", "repository"):
            for prompt in (*accepted, *rejected):
                with self.subTest(mode=mode, prompt=prompt):
                    choice = await select_strategy(ConversationMessage(prompt=prompt, mode=mode), context,
                                                   gateway=None, capacity=None, limits=None)
                    if prompt in accepted:
                        self.assertEqual(choice.mode, "repository")
                        self.assertEqual(choice.intent, "edit" if mode == "auto" else None)
                        self.assertEqual(choice.blocker, "workspace_required" if mode == "auto" else None)
                    else:
                        self.assertEqual(choice.mode, mode)
                        self.assertEqual(choice.blocker, "discussion_requested" if mode == "repository" else None)
                    self.assertIsNone(choice.model_usage)
        page = ConversationMessage(prompt='Add a footer with the text "Contact". Keep the heading unchanged.')
        choice = await select_strategy(page, {"artifact": {"mode": "engineering"}, "recent": []},
                                       gateway=None, capacity=None, limits=None)
        self.assertEqual((choice.mode, choice.intent), ("engineering", "edit"))

    async def test_auto_intent_rejects_mismatched_transport_before_submission(self):
        from tests.test_adaptive_gateway import LIGHT, make_gateway, native

        prompt = "I need an offline tool for scheduling the staff rota"
        formats = []

        def reply(payload):
            formats.append(payload["format"])
            self.assertEqual(json.loads(payload["messages"][-1]["content"])["request"], prompt)
            text = json.dumps({"intent": intent, "target": target})
            return httpx.Response(200, json=native(payload["model"], text))

        gateway = make_gateway(reply, pinned_model=LIGHT)
        with TemporaryDirectory() as root, patch("backend.app.Gateway.from_env", return_value=gateway):
            async with chat_api(root, {"MODEL_PROVIDER": "local", "RELAY_AUTOMATIONS_DISABLED": "1"}) as api:
                for intent, target, code in (("edit", "source", "intent_unavailable"),
                                             ("build", "current", "intent_unavailable"),
                                             ("plan", "managed", "intent_unavailable"),
                                             ("build", "source", "execution_not_configured")):
                    with self.subTest(intent=intent, target=target):
                        count = len(formats)
                        request_id = secrets.token_hex(16)
                        chat, response = await self.submit(api, prompt, request_id=request_id)
                        self.assertEqual((response.status_code, response.json()["code"]), (503, code))
                        self.assertEqual(len(formats), count + 1)
                        receipt = (await api.get(f"{chat}/messages/receipts/{request_id}")).raise_for_status()
                        self.assertIsNone(receipt.json()["run_id"])
                        self.assertEqual((await api.get(chat)).raise_for_status().json()["runs"], [])

        for schema in formats:
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(set(schema["required"]), {"intent", "target"})
            self.assertNotIn("anyOf", schema)

    async def test_receipt_only_turn_cannot_start_work_and_does_not_block_a_later_edit(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy

        notes = ("The next build needs dark mode. Just acknowledge receipt.",
                 "Update this repository tomorrow. Just acknowledge receipt and wait.",
                 "Update this repository tomorrow but for now just acknowledge receipt.",
                 "עדכן מחר את החישוב בריפו. כרגע רק אשר שקיבלת והמתן.",
                 "Run the checks tomorrow without editing. For now, only confirm receipt.",
                 "הרץ את הבדיקות מחר בלי לערוך. כרגע רק אשר שקיבלת.",
                 "נוסיף תמיכה בשדות מותאמים בעתיד. כרגע רק אשרי את קבלת ההנחיה.",
                 "בהמשך נתקן את אופן המיון. כעת רק אשר שהבנת.",
                 "עדכן את הטופס בריפו בלי לערוך.",
                 "Update the form in this repository. Do not make changes. Never modify any files.")
        for note in notes:
            for prior in (None, "engineering", "repository", "application"):
                context = {"artifact": {"mode": prior} if prior else None, "recent": []}
                with self.subTest(note=note, prior=prior):
                    for mode in ("auto", "repository", "engineering", "application"):
                        choice = await select_strategy(ConversationMessage(prompt=note, mode=mode), context,
                                                       gateway=None, capacity=None, limits=None)
                        self.assertEqual(choice.mode, mode)
                        self.assertEqual(choice.blocker, None if mode == "auto" else "discussion_requested")
                        self.assertIsNone(choice.model_usage)
                    context["recent"] = [note]
                    choice = await select_strategy(ConversationMessage(prompt="Now update the parser in this repo."),
                                                   context, gateway=None, capacity=None, limits=None)
                    self.assertEqual((choice.mode, choice.intent), ("repository", "edit"))
        for suffix in ('The title is "Just acknowledge".', 'Do not just acknowledge the request.',
                       'Just acknowledge and then run the tests.'):
            choice = await select_strategy(ConversationMessage(prompt="Update the parser in this repo. " + suffix),
                                           {"artifact": None, "recent": []}, gateway=None, capacity=None, limits=None)
            self.assertEqual((choice.mode, choice.intent), ("repository", "edit"))

    async def test_compact_intent_window_keeps_vocabulary_and_validates_current_artifact(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from orchestration.capacity import JobCapacity
        from orchestration.planning import EngineLimits
        from tests.test_adaptive_gateway import LIGHT, make_gateway, native

        formats = []

        def reply(payload):
            formats.append(payload["format"])
            text = json.dumps({"intent": intent, "target": target})
            return httpx.Response(200, json=native(payload["model"], text))

        gateway = make_gateway(reply, pinned_model=LIGHT)
        limits = EngineLimits(max_tokens=9600)
        capacity = JobCapacity(limits)
        for prior, prompt, intent, target, expected in (
            ("engineering", "I need to run the tests on this", "test", "current", ("engineering", "test", None)),
            ("engineering", "I need to run the tests on this", "test", "source", ("auto", None, "intent_unavailable")),
            ("application", "I need a tool to import licensed fonts", "build", "source", ("engineering", "build", None)),
        ):
            with self.subTest(prior=prior, target=target):
                context = {"artifact": {"mode": prior}, "recent": []}
                chosen = await select_strategy(ConversationMessage(prompt=prompt), context, gateway=gateway,
                                               capacity=capacity, limits=limits)
                self.assertEqual((chosen.mode, chosen.intent, chosen.blocker), expected)
                self.assertEqual(chosen.model_usage["calls"], 1)
                self.assertIn(intent, formats[-1]["properties"]["intent"]["enum"])
                self.assertIn(target, formats[-1]["properties"]["target"]["enum"])
        self.assertEqual(len(formats), 3)

    async def test_auto_scope_cannot_supply_a_missing_project_workspace(self):
        from execution.client import BrokerClient

        with TemporaryDirectory() as root:
            broker = Broker(Path(root) / "broker", None, None)
            operations = []

            async def call(project, operation, args=None):
                operations.append((project, operation))
                return broker.dispatch(project, operation, args or {})

            socket = "/tmp/relay-unused-auto-scope.sock"
            client = BrokerClient(socket)
            client.call = call
            settings = {"MODEL_PROVIDER": "mock", "RELAY_AUTOMATIONS_DISABLED": "1", "RELAY_EXECUTION_SOCKET": socket}
            with patch("backend.app.BrokerClient", return_value=client):
                async with chat_api(root, settings) as api:
                    route = "/api/projects/default/conversations"
                    created = (await api.post(route, json={"title": "Narrow scope"})).raise_for_status().json()
                    chat = f"{route}/{created['id']}"
                    response = await api.post(chat + "/messages", json={
                        "mode": "auto", "prompt": "Implement a discount cap on line items.", "editable_paths": ["price.py"],
                    })
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual(response.json()["code"], "workspace_required")
                    self.assertEqual((await api.get(chat)).raise_for_status().json()["runs"], [])
            self.assertEqual(set(operations), {("default", op) for op in ("probe", "checkout.status", "files.list")})

    async def test_local_page_auto_routes_scoped_import_and_asks_on_ambiguity(self):
        from scripts.accept_repository_model import action

        class BrowserFixture:
            def run(self, files, argv, **options):
                self.assert_page(files, argv)
                observation = {"before": "-17", "after": "122", "unchanged_before": "9", "unchanged_after": "9"}
                expected = json.loads(argv[1])["actions"][0]["expected"]
                passed = expected in (None, observation["after"])
                step = {"type": "fill_click_read_number", "passed": passed, "observation": observation}
                if not passed:
                    step["failure_reason"] = "text_mismatch"
                report = {"passed": passed, "error": None if passed else "browser_assertion_failed", "screenshot": True,
                          "isolated_backend": False, "viewports": [{
                              "width": 1280, "height": 800, "document_width": 1280, "status": 200,
                              "checks": [{"type": "http_status", "passed": True}, step]}]}
                return SimpleNamespace(exit_code=0, stdout=json.dumps(report), duration_ms=1,
                                       artifacts={"preview.png": b"\x89PNG\r\n\x1a\nfixture"})

        calls = []

        def assert_page(files, argv):
            self.assertEqual(files, {"index.html": b"<title>Signal calibration</title>"})
            self.assertEqual(argv[0], "browser")
            calls.append(json.loads(argv[1])["actions"][0])

        sandbox = BrowserFixture()
        sandbox.assert_page = assert_page
        prompt = ("On index.html, set #bias to 13, leave #gain unchanged, click #sample once, "
                  "and report the number shown in #signal.")
        with TemporaryDirectory(dir="/tmp") as root:
            async with services(Path(root), sandbox) as (api, _):
                missing, accepted = await self.submit(api, prompt)
                run, _ = await observe_run(api, f"{missing}/runs/{accepted.json()['id']}", timeout=10)
                self.assertIn("Which approved page", run["result"]["answer"])
                await action(api, "files.import", {"files": {"index.html": "<title>Signal calibration</title>"}},
                             approved=True, scope="/api/projects/default")
                for message, status, answer in (
                    (prompt, "completed", "122"),
                    (prompt + " I expect #signal to be 123.", "failed", None),
                    (prompt.replace("#bias", "the field"), "completed", "Which field"),
                ):
                    chat, accepted = await self.submit(api, message)
                    self.assertEqual(accepted.status_code, 202, accepted.text)
                    run, events = await observe_run(api, f"{chat}/runs/{accepted.json()['id']}", timeout=10)
                    self.assertEqual(run["strategy"], "local_page")
                    self.assertEqual(run["status"], status, run["error"])
                    self.assertFalse(run["resumable"])
                    if answer:
                        self.assertIn(answer, run["result"]["answer"])
                    else:
                        self.assertEqual(run["error"]["code"], "page_action_unverified")
                    if answer in ("122", None):
                        self.assertEqual(sum(event["kind"] == "browser.observed" for event in events), 1)
                self.assertEqual([call["expected"] for call in calls], [None, "123"])

    async def test_standalone_answer_format_needs_no_software_classification(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy

        async def strategy(prompt):
            return await select_strategy(ConversationMessage(prompt=prompt),
                                         {"artifact": None, "recent": []},
                                         gateway=None, capacity=None, limits=None)

        with patch("backend.strategy_routing._classify", return_value=(("other", "none"), None, None)) as classify:
            for prompt in ("Which planet has the largest radius? One short sentence.",
                           "Which gas do plants absorb? Reply using a single word.",
                           "Who wrote Hamlet? Answer with one word.",
                           "מה מגדיר משולש? בשורה אחת.",
                           "The team had a rough week. Write a warm message of at most 21 words.",
                           "החבר שלי עובר דירה. נסח לו הודעה קצרה שתשמח אותו."):
                with self.subTest(prompt=prompt):
                    classify.reset_mock()
                    self.assertEqual((await strategy(prompt)).mode, "auto")
                    classify.assert_not_called()
            # An answer-length request cannot suppress an actual work order.
            for prompt in ("Which language is this? Build a web app and answer in one sentence.",
                           "Write a text editor.",
                           "I have no existing project. Write an email parser for our clients.",
                           "Compose a message scheduler.",
                           "תבנה לי אתר לסדנה. נסח לי תשובה קצרה."):
                with self.subTest(prompt=prompt):
                    classify.reset_mock()
                    choice = await strategy(prompt)
                    self.assertTrue(classify.called or choice.mode in {"application", "engineering", "repository"})

    async def test_invalid_intent_response_has_a_separate_inference_receipt(self):
        candidates = iter(["{}", "The fictional task stays in chat."])

        def send(request):
            text = next(candidates)
            if json.loads(request.content).get("stream"):
                chunk = {"model": "fixture:local", "choices": [{"delta": {"content": text}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 110, "completion_tokens": 8}}
                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                      text="data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n")
            return httpx.Response(200, json={"model": "fixture:local", "choices": [{"message": {"content": text},
                                  "finish_reason": "stop"}], "usage": {"prompt_tokens": 110, "completion_tokens": 8}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(send))
        with TemporaryDirectory() as root, patch("backend.app.Gateway.from_env", return_value=gateway):
            settings = {"MODEL_PROVIDER": "local", "TASK_TOKENS": "16000", "RELAY_AUTOMATIONS_DISABLED": "1"}
            async with chat_api(root, settings) as api:
                chat, accepted = await self.submit(api, "For this rehearsal, my chosen color is amber.")
                self.assertEqual(accepted.status_code, 202, accepted.text)
                row, events = await observe_run(api, f"{chat}/runs/{accepted.json()['id']}", timeout=10)
                self.assertEqual(row["status"], "completed", row["error"])
                self.assertEqual(row["usage"]["calls"], 2)
                self.assertEqual([(event["detail"]["action"], event["detail"]["model"])
                                  for event in events if event["kind"] == "model.call"],
                                 [("intent", "fixture:local"), ("answer", "fixture:local")])
                self.assertFalse(any(event["kind"] == "intent.classified" for event in events))

    async def test_auto_policy_labels_do_not_override_or_block_specialized_execution(self):
        with TemporaryDirectory(dir="/tmp") as root:
            async with services(Path(root), None, client_role="OPERATOR") as (api, _):
                chats = "/api/projects/default/conversations"
                created = (await api.post(chats, json={"title": "Auto routing"})).raise_for_status().json()
                path = f"{chats}/{created['id']}"
                body = {"prompt": "Build a static website for a calculator", "mode": "auto", "strength": "deep",
                        "runtime_family": 7, "runtime_language": "en"}
                for invalid in ({"runtime_language": None}, {"mode": "engineering"}, {"strength": "strong"}):
                    response = await api.post(path + "/messages", json={**body, **invalid})
                    self.assertEqual(response.status_code, 422)
                self.assertEqual((await api.get(path)).raise_for_status().json()["runs"], [])
                response = await api.post(path + "/messages", json=body)
                self.assertEqual(response.status_code, 202, response.text)
                run, events = await observe_run(api, f"{path}/runs/{response.json()['id']}", timeout=10)
                self.assertEqual(run["strategy"], "engineering")
                self.assertNotIn("runtime_route", run["submission_receipt"])
                self.assertNotIn("runtime.policy", [row["kind"] for row in events])

    async def test_engineering_admission_requires_a_compatible_broker(self):
        operations = []

        class ObservedBroker(Broker):
            legacy = False

            def dispatch(self, project, operation, arguments, *, cancel=None):
                operations.append(operation)
                result = super().dispatch(project, operation, arguments, cancel=cancel)
                if self.legacy and operation == "probe":
                    result.pop("scoped_engineering", None)
                return result

        class LegacyBroker(ObservedBroker):
            legacy = True

        for broker in (LegacyBroker, ObservedBroker):
            with self.subTest(broker=broker.__name__), TemporaryDirectory(dir="/tmp") as root:
                operations.clear()
                async with services(Path(root), None, broker_factory=broker, client_role="OPERATOR") as (api, _):
                    path = "/api/projects/default/conversations"
                    created = (await api.post(path, json={"title": "Broker admission"})).raise_for_status().json()
                    chat = f"{path}/{created['id']}"
                    request_id = "a" * 32
                    response = await api.post(chat + "/messages", json={
                        "prompt": "Build a static calculator website", "mode": "engineering",
                        "strength": "medium", "request_id": request_id,
                    })
                    receipt = (await api.get(f"{chat}/messages/receipts/{request_id}")).raise_for_status().json()
                    if broker.legacy:
                        if response.status_code == 202:
                            row, _ = await observe_run(api, f"{chat}/runs/{receipt['run_id']}", timeout=10)
                            self.fail(f"An incompatible broker created a run: {row['status']}, {row['error']}")
                        self.assertEqual(response.status_code, 503, response.text)
                        self.assertEqual(response.json()["code"], "broker_upgrade_required")
                        self.assertIsNone(receipt["run_id"])
                        self.assertEqual(set(operations), {"probe"})
                        saved = (await api.get(chat)).raise_for_status().json()
                        self.assertEqual(saved["runs"], [])
                        self.assertEqual(saved["messages"], [])
                    else:
                        self.assertEqual(response.status_code, 202, response.text)
                        self.assertEqual(receipt["run_id"], response.json()["id"])
                        await observe_run(api, f"{chat}/runs/{receipt['run_id']}", timeout=10)
                        self.assertIn("engineering.inspect", operations)

    async def test_capability_report_distinguishes_legacy_scoped_broker(self):
        class LegacyBroker(Broker):
            def dispatch(self, project, operation, arguments, *, cancel=None):
                result = super().dispatch(project, operation, arguments, cancel=cancel)
                if operation == "probe":
                    result.pop("scoped_engineering", None)
                return result

        gateway = Gateway.from_env({"MODEL_PROVIDER": "mock"})
        for broker, engineering in ((LegacyBroker, "broker_upgrade_required"), (Broker, "simulated")):
            with self.subTest(broker=broker.__name__), TemporaryDirectory(dir="/tmp") as root:
                with patch("backend.app.Gateway.from_env", return_value=gateway):
                    async with services(Path(root), None, broker_factory=broker, client_role="OPERATOR") as (api, _):
                        chat, response = await self.submit(api, "האם אתה יכול לבנות מערכות?")
                        self.assertEqual(response.status_code, 202, response.text)
                        row, _ = await observe_run(api, f"{chat}/runs/{response.json()['id']}", timeout=5)
                        self.assertEqual(row["status"], "completed")
                        self.assertEqual(row["usage"]["calls"], 0)
                        states = {item["id"]: item["status"] for item in row["result"]["capabilities"]["execution"]}
                        self.assertEqual(states, {"engineering": engineering, "repository": "simulated",
                                                  "application": "simulated"})

    async def test_capability_report_uses_observed_broker_state_without_inference(self):
        mock = Gateway.from_env({"MODEL_PROVIDER": "mock"})
        with TemporaryDirectory() as root, patch("backend.app.Gateway.from_env", return_value=mock):
            async with chat_api(root, {"MODEL_PROVIDER": "mock", "RELAY_AUTOMATIONS_DISABLED": "1"}) as api:
                for prompt in (
                    "האם אתה יכול לבנות מערכות?",
                    "Before I share my request, can you create a browser app and verify it here? "
                    "I'm asking about current capabilities only.",
                ):
                    chat, response = await self.submit(api, prompt)
                    self.assertEqual(response.status_code, 202, response.text)
                    row, events = await observe_run(api, f"{chat}/runs/{response.json()['id']}", timeout=5)
                    self.assertEqual((row["status"], row["strategy"]), ("completed", "capabilities"))
                    self.assertEqual(row["usage"]["calls"], 0)
                    self.assertEqual(row["result"]["capabilities"]["model_status"], "simulated")
                    self.assertEqual({item["status"] for item in row["result"]["capabilities"]["execution"]},
                                     {"not_configured"})
                    extension = (await api.get("/api/extensions")).raise_for_status().json()
                    self.assertEqual(row["result"]["capabilities"]["tools"], extension["tools"])
                    self.assertTrue(any(event["kind"] == "plan.route" for event in events))

    async def test_unresolved_archive_request_cannot_end_in_a_chat_claim(self):
        """A textual response cannot satisfy an explicit request for a real archive."""
        with TemporaryDirectory() as root:
            async with chat_api(root, {"MODEL_PROVIDER": "mock", "RELAY_AUTOMATIONS_DISABLED": "1"}) as api:
                for text in (
                    "Build a status dashboard. Leave the source untouched. No changes. Deliver the finished ZIP.",
                    "Extend the directory with images without changing the original. Provide a downloadable archive.",
                    "עדכן את עמוד ההודעות בלי לערוך קבצים. מסור את התוצאה כקובץ ZIP.",
                    "Build a page. No changes. Provide an explanation and a ZIP.",
                    "Update the guide. No edits. Provide instructions for creating a ZIP. Deliver the ZIP.",
                    "Build a page. No changes. Provide a description of the page and a ZIP.",
                    "Update the guide. No edits. Provide the explanation as a downloadable archive.",
                    "Update the guide. No edits. Provide a definition of ZIP and a working ZIP.",
                ):
                    with self.subTest(text=text):
                        _, result = await self.submit(api, text)
                        self.assertEqual(result.status_code, 422, result.text)
                        self.assertEqual(result.json()["code"], "intent_unclear")
                        self.assertNotIn("id", result.json())
                for text in (
                    "Explain the instruction: Build a page without changes. Deliver the ZIP.",
                    "Build a report. Do not edit the files. Only explain how to deliver the ZIP.",
                    "הסבר איך למסור קובץ ZIP בלי לשנות קבצים.",
                    "Update the documentation. No edits. Provide instructions for the unzip command.",
                    "Update the instructions. Do not edit files. Quote 'Provide a ZIP.'",
                    "Make it simple. Give me a short explanation of a ZIP archive without creating files.",
                    "Update the documentation. No edits. Provide instructions for creating a ZIP archive.",
                    "Update the documentation. No edits. Give me a definition of ZIP.",
                    "Update the guide. No edits. Provide a brief guide to extracting the ZIP.",
                    "עדכן את ההנחיות בלי לערוך קבצים. תן לי הסבר קצר על קובץ ZIP.",
                ):
                    with self.subTest(text=text):
                        chat, result = await self.submit(api, text)
                        self.assertEqual(result.status_code, 202, result.text)
                        run, _ = await observe_run(api, f"{chat}/runs/{result.json()['id']}", timeout=10)
                        self.assertTrue(run["result"]["answer"])
                        self.assertFalse(run["result"].get("delivery"))

    async def test_unavailable_broker_blocks_builds_while_discussion_completes_in_chat(self):
        classifications = {prompt: target for prompt, target, _ in BUILDS if target}
        seen = []

        def send(request):
            data = json.loads(request.content)
            messages = data["messages"]
            if messages[0]["content"].startswith("Software delivery intent"):
                prompt = json.loads(messages[-1]["content"])["request"]
                seen.append(prompt)
                if prompt == MALFORMED:
                    decision = {"intent": "build", "target": "source", "approved": True}
                elif prompt == "אני רוצה שתיצור לי מערכת לניהול הוצאות":
                    decision = {"intent": "build a working product", "target": "source"}
                elif prompt == DISCUSSIONS[-1]:
                    decision = {"intent": "plan", "target": "none"}
                else:
                    decision = {"intent": "build", "target": classifications[prompt]}
                return httpx.Response(200, json={
                    "model": "fixture:local",
                    "choices": [{"message": {"content": json.dumps(decision)},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 150, "completion_tokens": 15},
                })
            chunk = {"choices": [{"delta": {"content": "A brief explanation."}, "finish_reason": "stop"}],
                     "model": "fixture:local", "usage": {"prompt_tokens": 150, "completion_tokens": 15}}
            if data.get("stream"):
                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                      text="data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n")
            chunk["choices"][0]["message"] = chunk["choices"][0].pop("delta")
            return httpx.Response(200, json=chunk)

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(send))
        with TemporaryDirectory() as root, patch("backend.app.Gateway.from_env", return_value=gateway):
            async with chat_api(root, {"MODEL_PROVIDER": "local", "RELAY_AUTOMATIONS_DISABLED": "1"}) as api:
                for prompt, _, strategy in (*BUILDS, (REPAIR, None, "repository")):
                    with self.subTest(prompt=prompt):
                        _, response = await self.submit(api, prompt)
                        self.assertEqual(response.status_code, 503, response.text)
                        self.assertEqual(response.json()["execution_route"], strategy)
                        self.assertEqual(response.json()["code"], "execution_not_configured")
                for prompt in DISCUSSIONS:
                    with self.subTest(prompt=prompt):
                        chat, response = await self.submit(api, prompt)
                        self.assertEqual(response.status_code, 202, response.text)
                        row, _ = await observe_run(api, f"{chat}/runs/{response.json()['id']}", timeout=10)
                        self.assertEqual(row["status"], "completed")
                        self.assertTrue(row["result"]["answer"])
                        self.assertFalse(row["result"].get("delivery"))
                _, rejected = await self.submit(api, MALFORMED)
                self.assertEqual(rejected.status_code, 503, rejected.text)
                self.assertEqual(rejected.json()["code"], "intent_unavailable")
        self.assertEqual([prompt for prompt in seen if prompt != DISCUSSIONS[-1]], [*classifications, MALFORMED])
        self.assertLessEqual(seen.count(DISCUSSIONS[-1]), 1)

    async def test_cli_delivery_and_tests_only_follow_up_share_verified_revision(self):
        stages = []

        def send(request):
            messages = json.loads(request.content)["messages"]
            payload = json.loads(messages[-1]["content"])
            if messages[0]["content"].startswith("Software delivery intent"):
                current = payload["request"]
                self.assertIn(current, {ORGANIZE, CHECK})
                if current == CHECK:
                    self.assertEqual(payload["current_artifact_kind"], "engineering")
                decision = ("test", "current") if current == CHECK else ("build", "source")
                result = {"intent": decision[0], "target": decision[1]}
                stages.append(decision[0])
            elif "browser_test_date" in payload:
                self.assertEqual(payload["requirements"], ORGANIZE)
                result = {"summary": "Organizer", "design": "Move matching file types into output folders.",
                          "steps": ["Write an organizer and verify its output."], "source_files": ["organize.py"],
                          "cli": {"runtime": "python", "entry": "organize.py", "fixtures": FIXTURES, "outputs": OUTPUTS,
                                  "stdout_contains": "Organized"}}
                stages.append("design")
            else:
                self.assertEqual(payload["requirements"], ORGANIZE)
                result = {"edits": [{"path": "organize.py", "content": CLI}]}
                stages.append("implementation")
            return httpx.Response(200, json={"model": "fixture:local",
                                             "choices": [{"message": {"content": json.dumps(result)}, "finish_reason": "stop"}],
                                             "usage": {"prompt_tokens": 150, "completion_tokens": 30}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(send))
        with TemporaryDirectory(prefix="auto-cli-", dir="/tmp") as root, patch("backend.app.Gateway.from_env", return_value=gateway):
            async with services(Path(root), CliSandbox(), client_role="OPERATOR") as (api, publication):
                request_id = secrets.token_hex(16)
                chat, response = await self.submit(api, ORGANIZE, request_id=request_id)
                self.assertEqual(response.status_code, 202, response.text)
                # Use the write receipt as the only source of the run ID, as after a lost POST response.
                receipt = (await api.get(f"{chat}/messages/receipts/{request_id}")).raise_for_status().json()
                run_id = receipt["run_id"]
                self.assertIsNotNone(run_id)
                replay = await api.post(chat + "/messages", json={
                    "prompt": ORGANIZE, "mode": "auto", "request_id": request_id,
                })
                self.assertEqual(replay.status_code, 202, replay.text)
                self.assertEqual(replay.json()["id"], run_id)
                row, _ = await observe_run(api, f"{chat}/runs/{run_id}", timeout=12)
                self.assertEqual((row["strategy"], row["status"]), ("engineering", "completed"), row.get("error"))
                saved = (await api.get(chat)).raise_for_status().json()
                self.assertEqual([run["id"] for run in saved["runs"]], [run_id])
                self.assertEqual([message["content"] for message in saved["messages"] if message["role"] == "user"],
                                 [ORGANIZE])
                result = row["result"]
                self.assertTrue(result["engineering"]["cli"]["passed"])
                delivery = result["delivery"]
                self.assertIsNone(delivery["preview_url"])
                self.assertEqual(delivery["download_url"], publication.last_url)
                async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=5) as public:
                    archive = (await public.get(publication.last_url)).raise_for_status().content
                self.assertEqual(digest(archive), delivery["sha256"])
                with ZipFile(BytesIO(archive)) as bundle:
                    self.assertEqual(bundle.namelist(), ["organize.py"])
                    files = {"organize.py": bundle.read("organize.py")}
                self.assertEqual(fingerprint(files), delivery["source_sha256"])
                private = secrets.token_hex(8).encode()
                observed = run_reviewed_cli(files, {"samples/holdout.md": private}, ("python", "organize.py"))
                self.assertEqual(observed.exit_code, 0, observed.stderr)
                self.assertEqual(observed.artifacts, {"organized/md/holdout.md": private})

                again = await api.post(chat + "/messages", json={"mode": "auto", "prompt": CHECK})
                self.assertEqual(again.status_code, 202, again.text)
                checked, _ = await observe_run(api, f"{chat}/runs/{again.json()['id']}", timeout=12)
                self.assertEqual((checked["strategy"], checked["status"]), ("engineering", "completed"), checked.get("error"))
                self.assertFalse(checked["result"].get("delivery"))
                self.assertEqual(checked["result"]["engineering"]["source_sha256"], delivery["source_sha256"])
                self.assertEqual(delivery["download_url"], publication.last_url)

                # Asking for a new build in the same chat must not silently
                # inherit the tested revision or overwrite the earlier receipt.
                fresh = await api.post(chat + "/messages", json={"mode": "auto", "prompt": ORGANIZE})
                next_run, events = await observe_run(api, f"{chat}/runs/{fresh.json()['id']}", timeout=12)
                route = next(e["detail"] for e in events if e["kind"] == "delivery.route")
                self.assertIsNone(route["base"])
                self.assertEqual(route["head"], checked["id"])
                self.assertEqual(next_run["status"], "completed", next_run.get("error"))
                self.assertIsNone(next_run["result"]["delivery"]["parent_revision"])
                # Revision identity is content-addressed. An identical fresh
                # build with the same checks must reuse the original root.
                self.assertEqual(next_run["result"]["delivery"]["revision"], delivery["revision"])
        self.assertEqual(stages, ["build", "design", "implementation", "test", "build", "design", "implementation"])

    @staticmethod
    async def submit(api, prompt, *, request_id=None):
        route = "/api/projects/default/conversations"
        created = (await api.post(route, json={"title": "Auto delivery"})).raise_for_status().json()
        chat = f"{route}/{created['id']}"
        payload = {"prompt": prompt, "mode": "auto"}
        if request_id is not None:
            payload["request_id"] = request_id
        return chat, await api.post(chat + "/messages", json=payload)

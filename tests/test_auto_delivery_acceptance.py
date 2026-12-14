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
            choice = await select_strategy(ConversationMessage(prompt=prompt),
                                           {"artifact": {"mode": "engineering"}, "recent": []},
                                           gateway=gateway, capacity=JobCapacity(limits), limits=limits)
            self.assertEqual((choice.mode, choice.blocker), (mode, blocker))
            self.assertEqual(choice.model_usage["calls"], 1)

    def test_protected_test_constraints_do_not_cancel_a_separate_repository_edit(self):
        from orchestration.delivery_intent import delivery_intent, explicitly_read_only_check

        for request in (
            "Refactor the parser in this repository without changing the original tests.",
            "Update the importer in this repository without modifying tests.",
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

"""Front-end sources, import hints and fresh static project structure."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from agents import AgentRegistry
from execution.broker import Broker
from execution.protocol import ExecutionError
from execution.sandbox import SandboxResult
from execution.web_builds import REACT
from models import RunBudget
from orchestration.draft_imports import unresolved_imports
from orchestration.engineering import EngineeringPlan, EngineeringRun


APP = "src/App.tsx"
SOURCE = """import { useState } from 'react';
import Tag from './cards/Tag';
import { total } from "./score"
import "./theme.css"
export default function App() {return <Tag label={String(total())}/>;}"""


class DraftImportsTests(unittest.TestCase):
    def test_split_contract_is_only_for_fresh_unnamed_static_web_projects(self):
        from orchestration.engineering import _static_components
        goal = "Build a website. Use separate files for reusable components."
        fresh, empty, static = {"fresh": True}, {"files": []}, {"browser": {"server": "static"}}
        self.assertTrue(_static_components(goal, fresh, empty, static))
        self.assertFalse(_static_components(goal, {"revision": "saved"}, empty, static))
        self.assertFalse(_static_components(goal, fresh, {"files": [{"path": "existing.js"}]}, static))
        self.assertFalse(_static_components(goal, fresh, empty, {"browser": {"server": "python"}}))
        self.assertFalse(_static_components(goal, fresh, empty, {**static, "build_outputs": ["dist/index.html"]}))
        self.assertFalse(_static_components("Build a website with several components.", fresh, empty, static))

    def test_only_separate_scripts_reachable_from_checked_html_count(self):
        from orchestration.draft_imports import linked_components
        browser = {"entry": "site", "path": "/views/start.html"}
        main = '<script type="module" src="../main.js"></script>'
        files = {"site/views/start.html": main, "site/main.js": "function menu() {}",
                 "site/card.js": "function card() {}", "site/index.html": '<script src="card.js"></script>'}
        for extra in ('', '<script src="../main.js?b"></script>', '<script type="text/plain" src="../card.js"></script>',
                      '<template><script src="../card.js"></script></template>', '<script src="../../card.js"></script>',
                      '<!-- <script src="../card.js"></script> -->', '<script src="../main.js" src="../card.js"></script>'):
            with self.subTest(extra=extra):
                sample = {**files, "site/views/start.html": main + extra, "card.js": "outside()"}
                self.assertFalse(linked_components(sample, browser))
        for header in ("// import './card.js';\n", "const s = \"import './card.js'\";", "import('card.js');"):
            self.assertFalse(linked_components({**files, "site/main.js": header + "menu()"}, browser))
        linked = {**files, "site/views/start.html": main + '<script src="../card.js"></script>'}
        self.assertTrue(linked_components(linked, browser))
        for content in ("", " // placeholder", "/* pending */", files["site/main.js"], '"use strict";'):
            self.assertFalse(linked_components({**linked, "site/card.js": content}, browser))
        modules = {**files, "site/main.js": "import './card.js'; menu();",
                   "site/card.js": "import './main.js'; function card() {}"}
        self.assertTrue(linked_components(modules, browser))
        self.assertTrue(linked_components({**files, "site/main.js": "import'./card.js';menu()"}, browser))
        self.assertFalse(linked_components({**modules, "site/main.js": "import './card.js';"}, browser))
        self.assertFalse(linked_components({**modules, "site/main.js": "import './gone.js'; " + modules["site/main.js"]}, browser))
        self.assertFalse(linked_components({**modules, "site/card.js": "export {};"}, browser))
        self.assertFalse(linked_components({**modules, "site/views/start.html": '<script src="../main.js"></script>'}, browser))
        self.assertTrue(linked_components({**files, "site/views/start.html":
            """<script type="module">import '../card.js'; import '../main.js';</script>"""}, browser))

    def test_latest_files_determine_missing_references(self):
        files = {APP: SOURCE}
        self.assertEqual(unresolved_imports(files, REACT), {APP: ["./cards/Tag", "./score", "./theme.css"]})
        for extra in ("src/cards/Tag.tsx", "src/cards/Tag.ts", "src/cards/Tag/index.tsx"):
            with self.subTest(extra=extra):
                updated = {**files, extra: "", "src/theme.css": "", "src/score.ts": ""}
                self.assertEqual(unresolved_imports(updated, REACT), {})
        self.assertEqual(unresolved_imports({APP: 'export default function App(){return null}'}, REACT), {})

    def test_nothing_outside_the_editable_root_or_from_an_example(self):
        for target in ("../server", "lodash", "https://example.invalid/x", "#client", "./.env", "./x.json",
                       "/tmp/data", "./a/../../b", "./x.js", "./vendor/token.pem", "./path?raw", "./a#id"):
            with self.subTest(target=target):
                self.assertEqual(unresolved_imports({APP: f'import x from "{target}";'}, REACT), {})
        for source in ("// import './not-a-module';", "/*\nimport a from './example';\n*/",
                       "const s = `\nimport './untrusted';\n`;", "import('./demo')",
                       "export const text = \"import a from './demo'\";"):
            self.assertEqual(unresolved_imports({APP: source}, REACT), {})
        self.assertEqual(unresolved_imports({"src/theme.css": "import './a';", "app.tsx": SOURCE}, REACT), {})

    def test_advice_is_bounded_and_deduplicated(self):
        body = 'import "./local.css";\n' * 5 + "".join(f"import C{i} from './item{i}';\n" for i in range(30))
        hints = unresolved_imports({APP: body, "src/Widget.tsx": body}, REACT)
        self.assertEqual(hints, {APP: ["./local.css", "./item0", "./item1", "./item2"]})


class DraftPlanningTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_static_component_contract_survives_repair_and_ticket_resume(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy

        for lang, goal in enumerate((
            "Build a website for a clock and a calendar. Store reusable components in separate files. No external services.",
            "בנה אתר עם שעון ולוח שנה. כתוב את הרכיבים בקבצים נפרדים. בלי שירותים חיצוניים.",
        )):
            with self.subTest(lang=lang), TemporaryDirectory() as root:
                route = await select_strategy(ConversationMessage(mode="auto", prompt=goal),
                    {"artifact": None, "recent": []}, gateway=None, capacity=None, limits=None)
                self.assertEqual((route.mode, route.intent, route.blocker), ("engineering", "build", None))
                browser = Mock(return_value=({"passed": True, "viewports": []}, None))
                sandbox = SimpleNamespace(image="sha256:" + "5" * 64, run=Mock(return_value=SandboxResult(0, "", "", {}, 1)))
                broker = Broker(Path(root), sandbox, None, browser=browser)
                scope = {"conversation": "f" * 32, "fresh": True}
                workspace = broker.dispatch("home", "engineering.inspect", scope)
                html = '<span id="clock"></span><span id="calendar"></span><script src="app.js"></script>'
                clock = 'document.getElementById("clock").textContent = "Now";'
                calendar = 'document.getElementById("calendar").textContent = "Week";'
                files = {"index.html": html, "app.js": clock + calendar, "app.css": "body{margin:1em}"}
                if lang:
                    files["calendar.js"] = calendar  # An orphan is insufficient.
                edits = [{"path": path, "content": body, "expected_sha256": None} for path, body in files.items()]
                check = {"entry": ".", "server": "static", "actions": [
                    {"type": "expect_text_exact", "selector": "#clock", "text": "Now"},
                    {"type": "expect_text_exact", "selector": "#calendar", "text": "Week"}]}
                contract = {"browser": check, "build_outputs": [], "single_file": False}
                prior = {"design": {"workspace": workspace, "design": {}, "adaptive": True},
                         "implementation": {"edits": edits, "contract": contract}}
                if lang:  # A checked design can also precede the first implementation.
                    prior = {"design": {"workspace": workspace, "design": contract}, "implementation": {"edits": edits}}

                async def call(project, operation, args):
                    self.assertNotEqual(operation, "engineering.deliver")
                    return broker.dispatch(project, operation, args)

                runner = EngineeringRun(SimpleNamespace(call=call), SimpleNamespace(), AgentRegistry.load())
                repair = [("app.js", clock)] + ([] if lang else [("calendar.js", calendar)]) + [
                    ("index.html", html + '<script src="calendar.js"></script>')]
                runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps({
                    "action": "write", "path": p, "content": body, "continue": p != "index.html"
                }), model="fixture") for p, body in repair])
                plan = EngineeringPlan(adaptive=True)

                async def execute(i, prompt):
                    return await runner.execute_step(
                        plan.nodes[i], plan=plan, goal=prompt, context=[], prior=prior,
                        budget=RunBudget(36000), project="home", run_id="run", emit=lambda *_: None,
                        conversation=scope["conversation"], intent=route.intent)
                # A named-file contract keeps its existing behavior. The same receipt
                # cannot be reused as proof for an open, explicitly split project.
                prior["verification"] = await execute(2, goal + " Use app.js.")
                self.assertTrue(prior["verification"]["evidence"]["ok"])
                before = browser.call_count
                result = await execute(2, goal)
                self.assertTrue(result["evidence"]["ok"])
                self.assertEqual([a.selector for a in browser.call_args.args[2].actions], ["#clock", "#calendar"])
                self.assertEqual(runner._generate.await_count, len(repair))
                self.assertEqual(browser.call_count - before, 1)
                self.assertEqual(browser.call_args.args[1]["app.js"], clock.encode())
                self.assertIn(b'calendar.js', browser.call_args.args[1]["index.html"])
                with self.assertRaises(ExecutionError) as stale:
                    await execute(3, goal)
                self.assertEqual(stale.exception.code, "checks_failed")

    async def draft(self, actions, *, room=True):
        async def inspect(project, operation, args):
            self.assertEqual(operation, "engineering.explore")
            self.assertEqual(args["action"], {"name": "inspect"})
            return {"ok": True, "base": "a" * 64, "action": "inspect", "candidate_revision": "c" * 64}

        broker = SimpleNamespace(call=AsyncMock(side_effect=inspect))
        runner = EngineeringRun(broker, SimpleNamespace(), AgentRegistry.load())
        runner._fits = lambda step, instructions, data, *args: room or "unresolved_local_imports" not in data
        runner._advice = AsyncMock(return_value=[])
        runner._model = AsyncMock(return_value={"steps": []})
        runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(a), model="fixture") for a in actions])
        workspace = {"files": [], "base": "a" * 64, "selected_web_build": REACT.profile}
        result = await runner._work(EngineeringPlan().nodes[1], "Build a React scoreboard", workspace,
                                    {"conversation": "f" * 32, "fresh": True}, "home", "run", RunBudget(24000),
                                    lambda *_: None, context=[], replies=None, memory=None, state=None, persist=None)
        self.assertEqual([row["content"] for row in result["edits"] if row["path"] == APP],
                         [next(a["content"] for a in reversed(actions) if a.get("path") == APP)])
        self.assertEqual(broker.call.await_count, len(actions) - 1)
        return [json.loads(c.args[2]) for c in runner._generate.await_args_list]

    async def test_intermediate_imports_are_hints_only_and_recomputed_after_each_edit(self):
        write = {"action": "write", "path": APP, "content": SOURCE}
        tag = {"action": "write", "path": "src/cards/Tag.tsx", "content": "export default () => null"}
        clean = {**write, "content": 'import Tag from "./cards/Tag"; export default () => <Tag/>'}
        submit = {"action": "submit"}
        initial, first, second, complete = await self.draft([write, tag, clean, submit])
        self.assertNotIn("unresolved_local_imports", initial)
        self.assertEqual(first["current_source"][APP], SOURCE)
        self.assertNotIn("package-lock.json", first["current_source"])
        self.assertEqual(first["unresolved_local_imports"], {APP: ["./cards/Tag", "./score", "./theme.css"]})
        self.assertEqual(second["unresolved_local_imports"], {APP: ["./score", "./theme.css"]})
        self.assertNotIn("unresolved_local_imports", complete)
        # A speculative import cannot force file creation or block independent verification.
        for room in (False, True):
            _, last = await self.draft([write, submit], room=room)
            self.assertEqual("unresolved_local_imports" in last, room)

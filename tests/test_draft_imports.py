"""Fresh React drafts can surface unresolved local imports without granting writes."""

import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from agents import AgentRegistry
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

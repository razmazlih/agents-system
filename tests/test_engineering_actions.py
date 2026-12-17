"""Adaptive construction, scope, interruption and end-to-end Auto conversation controls."""

import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx

from agents import AgentRegistry
from execution.broker import Broker
from execution.engineering_checks import verification_digest
from execution.protocol import ExecutionError, digest, fingerprint
from execution.sandbox import SandboxResult
from execution.source_index import source_excerpt
from models import Gateway, RunBudget
from orchestration.engineering import Design, EngineeringRun, EngineeringPlan
from orchestration.engineering_actions import InspectedEdit, develop, draft_environment
from orchestration.model_requirements import engineering_memory
from orchestration.reports import InvalidReport
from scripts.accept_development import services
from scripts.accept_repository_model import observe_run


BASE = "c" * 64
SCOPE = {"conversation": "f" * 32, "fresh": True}


class WorkTests(unittest.IsolatedAsyncioTestCase):
    def test_explicit_web_stack_is_compatible_even_when_resuming_a_draft(self):
        from execution.web_builds import REACT
        from orchestration.source_actions import check_web_stack, requested_web_stack

        for goal in ('Build a website titled "A React app".', "Build a site. Do not use React.",
                     "בנה אתר בלי React.", "Build a site without Vite."):
            self.assertIsNone(requested_web_stack(goal))
            check_web_stack(goal, None)
        for goal in ("Use React or Vue components.", "Use Vue or React.", "Use React for a hands-free site.",
                     "Build with React and Vite. No external services.", "Build with React and no third-party services.",
                     "Use React 18 and TypeScript 5.", "Use Vite@6.4.6."):
            self.assertEqual(requested_web_stack(goal), REACT.profile)
            check_web_stack(goal, REACT.profile)
        for goal in ("Do not use React.", "Framework-free.", "Use Vite without TypeScript."):
            with self.assertRaisesRegex(ExecutionError, "toolchain"):
                check_web_stack(goal, REACT.profile)
        for goal in ("Use React 19 only.", "Use React@18.2.", "Use Vite v5.", "Use TypeScript 4.1.0."):
            with self.assertRaisesRegex(ExecutionError, "approved lock"):
                check_web_stack(goal, REACT.profile)
        self.assertEqual(requested_web_stack("Build a site in TypeScript.", browser=True), REACT.profile)
        self.assertIsNone(requested_web_stack("Create a CLI in TypeScript."))
        self.assertIsNone(requested_web_stack("Make a page about TypeScript.", browser=True))

    def test_draft_proposals_keep_read_fields_and_permissions_separate(self):
        from orchestration.engineering_actions import _EDITS, _PROBES, edit_schema

        def grammar(**options):
            branches = edit_schema(**options)["anyOf"]
            self.assertTrue(all(not row["additionalProperties"] for row in branches))
            return {row["properties"]["action"]["enum"][0]: row for row in branches}

        normal = grammar()
        self.assertEqual(normal.keys(), {*_EDITS, *_PROBES, "submit"})
        for name, fields in _EDITS.items():
            self.assertEqual(normal[name]["properties"].keys(), {"action", *fields})
            self.assertEqual(set(normal[name]["required"]), {"action", *fields})
        self.assertEqual(normal["read"]["properties"].keys(), {"action", "path", "offset", "limit"})
        repair = grammar(development={"actions": ["build", "invalid"]}, coordinated=True)
        self.assertEqual(repair.keys() - {"read", "search", "inspect", "submit", "browser", "cli", *_EDITS},
                         {"build"})
        for name in _EDITS:
            self.assertEqual(repair[name]["properties"]["continue"], {"type": "boolean"})
            self.assertNotIn("continue", repair[name]["required"])
        self.assertEqual(grammar(investigate=True).keys(), {"search", "inspect", "read", "write", "submit"})

    def test_window_edits_are_exact_and_do_not_span_an_omitted_middle(self):
        from orchestration.engineering_actions import (
            Correction, _checked, patch_excerpt, referenced_position, visible_patch,
        )
        source = "a" * 1500 + "\nlet label = '#balance';\n" + "b" * 4400 + "\n// #balance\n"
        position = referenced_position(source, "Update #balance without changing the header")
        self.assertEqual(position, source.index("balance"))
        self.assertIsNone(referenced_position(source, "Update #bal"))
        parts = patch_excerpt(source, 1800, position)
        self.assertEqual(len(parts), 2)
        self.assertIn("let label", parts[0])
        self.assertTrue(source.endswith(parts[1]))
        windows = {"panel.js": parts}
        edit = {"action": "patch", "path": "panel.js", "old": "let label", "new": "const label"}
        self.assertTrue(visible_patch(edit, windows))
        self.assertFalse(visible_patch(dict(edit, path="another.js"), windows))
        self.assertFalse(visible_patch(dict(edit, old=parts[0] + parts[1]), windows))
        self.assertFalse(visible_patch(dict(edit, old=""), windows))
        self.assertFalse(visible_patch({"action": "write", "path": "panel.js", "content": "excerpt"}, windows))
        self.assertTrue(visible_patch({"action": "inspect"}, windows))
        # A model can quote a cut through an identifier exactly and still
        # splice a complete replacement onto an invisible suffix.
        body = "const header = '#slot';\n" + "// section\n" * 91 + "\nfunction getPanel() {\n  return targetElement;\n}\n"
        body += "// second\n" * 400 + "load();\n"
        end = body.index("targetElement") + 6
        old = body[body.index("function"):end]
        cut = {"panel.js": [body[:end], body[-90:]]}
        request = dict(edit, old=old, new="function getPanel() { return mount; }")
        focused = patch_excerpt(body, end * 4 // 3, body.index("#slot"))
        self.assertTrue(focused[0].endswith("\n"))
        self.assertFalse(visible_patch(request, {"panel.js": focused}))
        self.assertFalse(visible_patch(request, cut, sources={"panel.js": body}))
        self.assertFalse(visible_patch(dict(edit, old="Element;"), {"panel.js": body[end:]},
                                       sources={"panel.js": body}))
        self.assertTrue(visible_patch(dict(edit, old="target"), {"panel.js": body}, sources={"panel.js": body}))
        self.assertTrue(visible_patch(dict(edit, old="load();"), cut, sources={"panel.js": body}))
        self.assertEqual(patch_excerpt(body, len(body), None), body)
        self.assertEqual(len(patch_excerpt("x" * 7000, 1000, None)), 1000)
        state = {"read": {"panel.js": source}, "files": {}}
        with self.assertRaisesRegex(Correction, "use_unique_existing_anchor"):
            _checked(dict(edit, old="#balance"), state, {"panel.js": digest(source.encode())}, (), set())

    def test_fresh_edits_preserve_one_complete_document_and_never_trim_uncertain_source(self):
        from orchestration.engineering_actions import Correction, _checked
        path = "index.html"
        start = '<html><body><textarea>example </html></textarea><script>const tag="</html>"; const id='
        tail = 'document.querySelector("button").id;</script></body></html>'
        original = start + tail
        fix = start.replace("const id=", "const value=")
        draft = {"files": {path: original}, "read": {}}
        action = {"action": "patch", "path": path, "old": start, "new": fix + tail}
        self.assertEqual(_checked(action, draft, {}, (), set())["content"], fix + tail)
        self.assertEqual(draft["files"][path], original)
        for extra in ("", "\n<!-- example </html> -->", "\n"):
            raw = {"action": "write", "path": path, "content": fix + tail + extra}
            self.assertEqual(_checked(raw, draft, {}, (), set()), raw)
        for new in (fix + tail + "another change", fix + tail + tail):
            with self.assertRaisesRegex(Correction, "document"):
                _checked(dict(action, new=new), draft, {}, (), set())
        existing = {"files": {}, "read": {path: original}}
        with self.assertRaisesRegex(Correction, "document"):
            _checked(action, existing, {path: digest(original.encode())}, (), set())
        self.assertEqual(existing["read"][path], original)

    def test_paging_counts_bytes_without_overrunning_read_budget_or_advancing_a_gap(self):
        from orchestration.engineering_actions import MAX_READ_CHARS, Correction, _bound_draft_read, _checked, next_read_page
        read = {"action": "read", "path": "story.py", "ok": True}
        state = {"partial": {"story.py": "עבר"}, "read": {}, "files": {},
                 "action_engine": {"feedback": None, "decisions": 2},
                 "observation": dict(read, next_offset=3), "history": [read]}
        self.assertEqual(next_read_page(state, {"story.py": 10}),
                         {"action": "read", "path": "story.py", "offset": 3, "limit": 4})
        self.assertEqual(next_read_page(state, {"story.py": 9001})["limit"], 4000)
        self.assertIsNone(next_read_page(state, {"story.py": 60001}))
        self.assertIsNone(next_read_page(dict(state, history=[read] * 8), {"story.py": 10}))
        low = dict(state, action_engine={"feedback": None, "decisions": 45})
        self.assertIsNone(next_read_page(low, {"story.py": 10}))
        self.assertIsNone(next_read_page(dict(state, observation=dict(read, next_offset=4)), {"story.py": 10}))
        self.assertIsNone(next_read_page(dict(state, files={"story.py": "edited"}), {"story.py": 10}))

        source = "עבר" + "א" * 6000
        window = {**read, **source_excerpt("story.py", source, 0, 3)}
        draft = dict(state, files={"story.py": source}, observation=window, action_engine={"pending": None},
                     draft_inspections={"story.py": {"through": 3}})
        large = {"action": "read", "path": "story.py", "limit": MAX_READ_CHARS + 1}
        unnamed = {"action": "read", "path": "story.py"}
        self.assertEqual(_checked(unnamed, draft, {}, (), set())["limit"], MAX_READ_CHARS)
        self.assertEqual(_checked(dict(unnamed, limit=71), draft, {}, (), set())["limit"], 71)
        self.assertEqual(_checked(unnamed, state, {"story.py": "a" * 64}, (), set())["limit"], 1000)
        # Neither the raw validator nor the broker accepts an oversized window.
        with self.assertRaisesRegex(Correction, "invalid_read_range"):
            _checked(large, draft, {}, (), set())
        self.assertEqual(_bound_draft_read(draft, large), dict(large, offset=3, limit=MAX_READ_CHARS - 2))
        self.assertEqual(_bound_draft_read(draft, dict(large, offset=3)), dict(large, offset=3, limit=MAX_READ_CHARS))
        for invalid in (dict(offset=-1), dict(offset=4), dict(offset=True), dict(limit="9000"),
                        dict(limit=-1), dict(path="other.py")):
            self.assertIsNone(_bound_draft_read(draft, {**large, **invalid}))
        for invalid in (dict(action_engine={"pending": large}),
                        dict(draft_inspections={}), dict(files={"story.py": source + "!"}),
                        dict(observation=dict(window, offset=1)), dict(observation=dict(window, ok=False))):
            self.assertIsNone(_bound_draft_read({**draft, **invalid}, large))

    def test_budgeted_windows_never_displace_search_or_anchors_from_a_failed_patch(self):
        from orchestration.engineering_actions import inspected_patch_plan
        sizes = {"view.js": 5000, "index.html": 4}
        source = "//" + "x" * 4998
        state = {"read": {"view.js": source, "index.html": "form"}, "files": {},
                 "action_engine": {"feedback": None}}
        inputs = {"requirements": "Fix the calculation", "replies": ["Keep my UI"]}
        def choose(observation, limit=2000):
            return inspected_patch_plan(dict(state, observation=observation), inputs, sizes, typed=True,
                                        fits=lambda _, data, schema: len(json.dumps(data)) < limit)
        read = {"action": "read", "ok": True, "path": "view.js", "offset": 4000, "content": source[4000:]}
        _, data, schema = choose(read)
        self.assertEqual(data["source_windows"], {"index.html": "form", "view.js": source[-1800:]})
        self.assertEqual(data["replies"], inputs["replies"])
        self.assertEqual({v["properties"]["action"]["enum"][0] for v in schema["anyOf"]},
                         {"patch", "read", "submit", "search", "inspect"})
        for action in schema["anyOf"]:
            fields = action["properties"]
            self.assertFalse(action["additionalProperties"])
            self.assertEqual(set(fields), set(action["required"]))
            self.assertEqual("query" in fields, fields["action"]["enum"] == ["search"])
        self.assertIsNone(choose(read, limit=5))
        self.assertIsNone(choose(dict(read, content="a mismatched tail")))
        self.assertIsNone(choose({"action": "search", "ok": True, "matches": []}))
        self.assertIsNone(choose(dict(read, next_offset=5000)))
        state["action_engine"]["feedback"] = "use_unique_existing_anchor"
        self.assertIsNone(choose(read))

    def test_input_repair_can_trace_a_large_script_without_granting_whole_file_replacement(self):
        from orchestration.engineering_actions import input_repair_plan, visible_patch

        control = "const scale = document.getElementById('scale');"
        handler = "scale.oninput = refresh;"
        script = control + "\n" + "/* unrelated */\n" * 400 + handler
        observed = {"verified_input": {"type": "fill", "selector": "#scale", "text": "7"},
                    "action": {"type": "expect_text_exact", "selector": "#result", "text": "14"}}
        failure = {"failed_actions": [observed, deepcopy(observed)]}
        inputs = {"requirements": "Update the output on input", "earlier_user_turns": ["Keep undo."]}

        def plan(files, fits=True):
            return input_repair_plan(files, inputs, failure, {p: len(s) for p, s in files.items()},
                                     fits=lambda *_: fits, typed=True)

        files = {"events.js": script}
        _, trial, _ = plan(files)
        self.assertEqual(trial["earlier_user_turns"], inputs["earlier_user_turns"])
        self.assertEqual(trial["failure_evidence"], failure)
        windows = trial["source_windows"]
        patch = {"action": "patch", "path": "events.js", "old": handler, "new": "scale.oninput = recalc;"}
        self.assertTrue(visible_patch(patch, windows))
        self.assertTrue(visible_patch(dict(patch, old=control), windows))
        self.assertFalse(visible_patch(dict(patch, old=script), windows))
        self.assertFalse(visible_patch(dict(patch, action="write"), windows))
        self.assertIsNone(plan(files, False))
        self.assertIsNone(plan({**files, "other.js": control}))
        self.assertIsNone(plan({"events.js": control + handler}))
        failure["failed_actions"][1]["verified_input"]["selector"] = "#different"
        self.assertIsNone(plan(files))

    def test_restored_edit_is_only_a_locator_for_the_current_draft(self):
        from orchestration.engineering_actions import rollback_patch_plan, visible_patch

        line = "if (visible) showBadge();"
        prefix = "/* טקסט */\n" * 412
        script = prefix + line + "\n" + "// preserve\n" * 200
        rejected = {"path": "views.js", "offset": len(prefix), "rejected_excerpt": "showBadge(true);"}
        current = {"files": {"views.js": script, "index.html": "unrelated"},
                   "observation": {"action": "inspect", "ok": True}}
        inputs = {"requirements": "Hide the badge", "earlier_user_turns": ["Keep keyboard navigation."]}

        def plan(changes, room=2000):
            return rollback_patch_plan(current, inputs, {"rolled_back": {"changes": changes}}, {},
                                       fits=lambda _, d, __: len(d["source_windows"]["views.js"]) < room, typed=True)

        _, data, schema = plan([rejected])
        self.assertEqual(data["earlier_user_turns"], inputs["earlier_user_turns"])
        windows = data["source_windows"]
        self.assertEqual(list(windows), ["views.js"])
        window = windows["views.js"]
        self.assertTrue(script.startswith(window, data["read_offset"]))
        self.assertIn(line, window)
        self.assertLess(len(window), 2000)
        self.assertIn("index.html", str(schema))
        patch = {"action": "patch", "path": "views.js", "old": line, "new": "hideBadge();"}
        self.assertTrue(visible_patch(patch, windows))
        self.assertFalse(visible_patch(dict(patch, old=rejected["rejected_excerpt"]), windows))
        self.assertFalse(visible_patch(dict(patch, action="write"), windows))
        self.assertIsNone(plan([rejected], room=400))
        for changes in ([], [rejected, rejected], [dict(rejected, path="index.html")],
                        [dict(rejected, offset=-1)], [dict(rejected, offset=len(script) + 1)]):
            self.assertIsNone(plan(changes))
        current["observation"] = {"action": "read", "ok": True}
        self.assertIsNone(plan([rejected]))

    def test_large_first_read_can_be_followed_by_a_different_file_without_mixing_actions(self):
        from orchestration.engineering_actions import inspected_patch_plan
        script = "x" * 6300
        state = {"read": {"core.ts": script}, "files": {}, "action_engine": {"feedback": None},
                 "observation": {"action": "read", "ok": True, "path": "core.ts", "offset": 4000,
                                 "content": script[4000:]}}
        _, data, schema = inspected_patch_plan(
            state, {"requirements": "Adjust the rendering"}, {"core.ts": 6300, "page.htm": 900},
            fits=lambda *args: True, typed=True)
        self.assertEqual(data["unread"], ["page.htm"])
        for variant in schema["anyOf"]:
            fields = variant["properties"]
            self.assertFalse(variant["additionalProperties"])
            self.assertEqual(set(variant["required"]), set(fields))
            if "query" in fields:
                self.assertEqual(set(fields), {"action", "query"})
            if "old" in fields or "offset" in fields:
                self.assertEqual(fields["path"]["enum"], ["core.ts"])
        self.assertTrue(any(v["properties"].get("path", {}).get("enum") == ["core.ts", "page.htm"]
                            and v["properties"]["action"]["enum"] == ["read"] for v in schema["anyOf"]))

    def test_revisit_large_draft_keeps_current_symbols_and_the_requested_range(self):
        from orchestration.engineering_actions import inspected_patch_plan, visible_patch

        recent = "const format = value => String(value);"
        locals_ = "".join(f"    const item{n} = {n};\n" for n in range(50))
        prefix = "// נתון\n" + recent + "\n" + locals_ + "/* omitted */\n" * 360
        body = prefix + "function headline() { return 'draft' }\n" + "// footnote\n" * 300
        files = {"summary.js": body, "notes.txt": "current notes"}
        state = {"files": files, "read": {"summary.js": "older"}, "action_engine": {"feedback": None},
                 "observation": {"written": "summary.js"}, "changes": {"summary.js": recent, "notes.txt": "notes"}}
        def plan():
            return inspected_patch_plan(state, {"requirements": "Format the headline"},
                                        {p: len(s) for p, s in files.items()}, typed=True, fits=lambda *args: True)

        _, data, schema = plan()
        self.assertIn(["headline", len(prefix)], data["symbol_offsets"]["summary.js"])
        self.assertEqual(len(data["symbol_offsets"]["summary.js"]), 40)
        for variant in schema["anyOf"]:
            if variant["properties"]["action"]["enum"] == ["read"]:
                self.assertNotIn("query", variant["properties"])
        state["observation"] = read = {"action": "read", "path": "summary.js", "ok": True, "offset": len(prefix),
                                       "content": body[len(prefix):len(prefix) + 500], "next_offset": len(prefix) + 500}
        _, data, _ = plan()
        self.assertEqual(data["next_offset"], read["next_offset"])
        self.assertNotIn("symbol_offsets", data)
        def can_patch(anchor):
            return visible_patch({"action": "patch", "path": "summary.js", "old": anchor}, data["source_windows"])
        self.assertEqual(data["changed_files"]["summary.js"], recent)
        self.assertFalse(can_patch(recent))
        self.assertTrue(can_patch("return 'draft'"))
        self.assertFalse(can_patch("/* omitted */\n" * 25))
        state["observation"] = dict(read, content="obsolete")
        self.assertIsNone(plan())

    def test_refocusing_a_verified_source_does_not_return_to_unscoped_reads(self):
        from orchestration.engineering_actions import inspected_patch_plan, visible_patch

        body = "// כותרת\n" * 40 + "const root = document.body;\n" + "// body\n" * 660 + "start(render);\n"
        offset = body.index("const")
        end = body.index(";", offset)
        read = dict(action="read", ok=True, path="lib.js", offset=offset, end_offset=end, next_offset=end,
                    sha256=digest(body.encode()), content=body[offset:end])

        def plan(confirmed=body, feedback=None, files=None, **change):
            state = {"observation": dict(read, **change), "read": {"lib.js": confirmed} if confirmed else {},
                     "files": files or {}, "action_engine": {"feedback": feedback}}
            return inspected_patch_plan(state, {"requirements": "Mount the control"},
                                        {"lib.js": len(body.encode()), "menu.html": 22}, typed=True,
                                        fits=lambda _, data, schema: len(json.dumps(data)) <= 2000)

        for feedback in (None, "repeated_action"):
            _, data, _ = plan(feedback=feedback)
            self.assertEqual(data["read_offset"], offset)
            self.assertEqual(data["next_offset"], end)
            self.assertEqual(data["unread"], ["menu.html"])
            windows = data["source_windows"]
            self.assertEqual(set(windows), {"lib.js"})
            a = dict(action="patch", path="lib.js", old="const root = document.body;")
            self.assertTrue(visible_patch(a, windows))
            self.assertFalse(visible_patch(dict(a, old="כותרת"), windows))
        for stale in (dict(confirmed=""), dict(confirmed=body + " "), dict(sha256="0" * 64),
                      dict(files={"lib.js": body + " "}), dict(end_offset=end + 1),
                      dict(ok=False), dict(next_offset=end - 1), dict(content="not current")):
            with self.subTest(stale=tuple(stale)):
                self.assertIsNone(plan(**stale))

    def test_partial_draft_lines_and_separate_tail_do_not_create_synthetic_anchors(self):
        from orchestration.engineering_actions import inspected_patch_plan, visible_patch

        first = "function show() {\n  return labels[current];\n}\n"
        middle = "// לא בטווח\n" + "// body\n" * 610
        tail = "start.addEventListener('click', show);\n"
        script = first + middle + tail
        files = {"ui.js": script, "page.htm": "keep"}
        stop = first.index("current") + 3
        observation = {"action": "read", "path": "ui.js", "ok": True, "offset": 0,
                       "content": script[:stop], "next_offset": stop}
        state = {"files": files, "changes": {"ui.js": "show", "page.htm": "keep"}, "read": {},
                 "action_engine": {"feedback": None}, "observation": observation}

        def plan(limit):
            return inspected_patch_plan(state, {"requirements": "Connect the other button"},
                                        {p: len(body) for p, body in files.items()}, typed=True,
                                        fits=lambda _, data, schema: len(json.dumps(data)) <= limit)

        _, data, _ = plan(1600)
        windows = data["source_windows"]
        start, end = windows["ui.js"]
        self.assertTrue(start.endswith("return labels[current];\n"))
        self.assertTrue(script.startswith(start) and script.endswith(end))
        self.assertLessEqual(len(end), 800)
        self.assertEqual(data["next_offset"], stop)
        action = {"action": "patch", "path": "ui.js", "old": tail}
        self.assertTrue(visible_patch(action, windows))
        self.assertFalse(visible_patch(dict(action, old="לא בטווח"), windows))
        self.assertFalse(visible_patch(dict(action, old=start + end), windows))
        _, small, _ = plan(400)
        self.assertEqual(small["source_windows"], {"ui.js": start})
        self.assertIsNone(plan(10))
        # A local continuation near EOF must still leave room for a smaller context.
        files["ui.js"] = "// head\n" * 600 + first + "/*" + "x" * 570 + "*/"
        observation.update(offset=4800, next_offset=4800 + stop)
        self.assertEqual(plan(400)[1]["source_windows"]["ui.js"], start)
        observation.update(offset=0, next_offset=stop)
        # A single long line must never force unbounded extra source into the request.
        files["ui.js"] = observation["content"] + "x" * 6700
        self.assertEqual(plan(400)[1]["source_windows"]["ui.js"], observation["content"])
        files["ui.js"] = script.replace("current", "changed")
        self.assertIsNone(plan(1600))

    def test_revisiting_edits_shares_the_window_and_does_not_offer_clipped_change_logs_as_source(self):
        from orchestration.engineering_actions import inspected_patch_plan, visible_patch
        files = {path: "a" * 3000 + symbol + "value += 1" + "b" * 2900
                 for path, symbol in (("first.js", "gross"), ("second.js", "net"))}
        state = {"files": files, "read": {}, "action_engine": {"feedback": None},
                 "observation": {"written": "second.js"}, "changes": {"first.js": "grossval", "second.js": "netval"}}
        def plan():
            return inspected_patch_plan(state, {"requirements": "Update both views"},
                                        {p: len(body) for p, body in files.items()}, typed=False,
                                        fits=lambda _, data, schema: len(json.dumps(data)) <= 2100)

        _, data, schema = plan()
        self.assertIsNone(schema)
        self.assertEqual(set(data["changed_files"]), set(files))
        for path in files:
            self.assertTrue(visible_patch({"action": "patch", "path": path, "old": "value += 1"},
                                          data["source_windows"]))
        state["changes"]["first.js"] = "stale"
        self.assertIsNone(plan())
        state["changes"]["first.js"] = "aaa"
        self.assertIsNone(plan())

    async def asyncSetUp(self):
        self.records, self.events, self.calls = [], [], []

        async def probe(project, op, args):
            self.assertEqual((project, op), ("home", "engineering.explore"))
            self.assertEqual(args["base"], BASE)
            self.calls.append(args)
            return {"ok": True, "base": BASE, "action": args["action"]["name"], "candidate_revision": "b" * 64}

        self.probe = probe
        self.broker = SimpleNamespace(call=AsyncMock(side_effect=probe))

    async def work(self, *actions, state=None, **options):
        async def propose(_):
            return next(iterator)
        iterator = iter(actions)
        return await develop(
            workspace=options.pop("workspace", {"base": BASE, "files": []}), scope=SCOPE, project="home",
            goal="Synthetic editor", broker=self.broker, propose=propose, emit=lambda *args: self.events.append(args),
            node_id="implementation", persist=lambda row: self.records.append(deepcopy(row)), state=state, **options)

    async def test_rejected_overlap_reads_the_unseen_suffix_of_the_same_new_document(self):
        path = "index.html"
        prefix = "<html><body><output id='sum'>מחיר"
        page = prefix + "</output></body></html>"

        async def browse(project, op, args):
            reply = await self.probe(project, op, args)
            action = args["action"]
            if action["name"] == "read":
                reply.update(source_excerpt(path, page, action["offset"], action["limit"]))
            return reply

        self.broker.call.side_effect = browse
        for fresh in (True, False):
            self.calls.clear()
            edits = await self.work(
                dict(action="write", path=path, content=page),
                dict(action="read", path=path, offset=0, limit=len(prefix)),
                dict(action="patch", path=path, old="מחיר", new="עלות</output><p>עוד</p></body></html>"),
                dict(action="submit"), inspect_page=fresh,
            )
            self.assertEqual([row["content"] for row in edits], [page])
            reads = [op["action"]["offset"] for op in self.calls if op["action"]["name"] == "read"]
            self.assertEqual(reads, [0, len(prefix)] if fresh else [0])
            self.assertEqual(sum(op["action"]["name"] == "inspect" for op in self.calls), 1)

    async def test_new_draft_pages_advance_inside_oversized_range_without_submitting(self):
        body = "x = 0\n" * 310 + "# סוף"
        path = "worker.py"

        async def browse(project, op, args):
            reply = await self.probe(project, op, args)
            action = args["action"]
            if action["name"] == "read":
                reply.update(source_excerpt(path, body, action["offset"], action["limit"]))
            return reply

        self.broker.call.side_effect = browse
        result = await self.work(
            {"action": "write", "path": path, "content": body},
            {"action": "read", "path": path, "limit": 560},
            {"action": "read", "path": path, "limit": 9000},
            {"action": "patch", "path": path, "old": "# סוף", "new": "y = 1"},
            {"action": "submit"},
        )
        reads = [a["action"] for a in self.calls if a["action"]["name"] == "read"]
        self.assertEqual([(a["offset"], a["limit"]) for a in reads], [(0, 560), (560, len(body) - 560)])
        self.assertTrue(result[0]["content"].endswith("y = 1"))

    async def test_interruption_restores_revised_candidate(self):
        put = {"action": "write", "path": "main.js", "content": "let n=1;"}
        change = {"action": "patch", "path": "main.js", "old": "n=1", "new": "n=2"}

        async def interrupt(project, op, args):
            if args["action"]["name"] == "build":
                raise asyncio.CancelledError
            return await self.probe(project, op, args)

        self.broker.call.side_effect = interrupt
        with self.assertRaises(asyncio.CancelledError):
            await self.work(put, change, {"action": "build"})
        checkpoint = self.records[-1]
        self.assertEqual(checkpoint["action_engine"]["pending"], {"action": "build"})
        self.broker.call.side_effect = self.probe
        with self.assertRaisesRegex(ExecutionError, "contract"):
            await self.work(state=deepcopy(checkpoint), contract={"changed": True})
        result = await self.work({"action": "submit"}, state=checkpoint)
        self.assertEqual([args["action"]["name"] for args in self.calls], ["inspect", "inspect", "build"])
        self.assertEqual(result, [{"path": "main.js", "expected_sha256": None, "content": "let n=2;"}])

    async def test_partial_read_cannot_authorize_replacement(self):
        content = "א" * 1888 + "tail"
        sha = digest(content.encode())
        workspace = {"base": BASE, "files": [{"path": "a.js", "sha256": sha}]}

        async def paged(project, op, args):
            row = await self.probe(project, op, args)
            if row["action"] == "read":
                row.update(source_excerpt("a.js", content, args["action"]["offset"], 1000))
            return row

        self.broker.call.side_effect = paged
        read = {"action": "read", "path": "a.js"}
        result = await self.work(read, {"action": "write", "path": "a.js", "content": "invalid"},
                                 dict(read, offset=1000),
                                 {"action": "patch", "path": "a.js", "old": "tail", "new": "done"},
                                 {"action": "submit"}, workspace=workspace)
        self.assertEqual(result[0]["content"], content[:-4] + "done")
        self.assertEqual(result[0]["expected_sha256"], sha)
        self.assertEqual(len(self.calls), 3)
        self.assertIn("read_entire_file_before_edit", [row.get("reason") for _, row in self.events])

        self.calls.clear()
        revised = await self.work(
            read, dict(read, offset=500), dict(read, offset=1000), dict(read, offset=1446),
            {"action": "patch", "path": "a.js", "old": "tail", "new": "updated"},
            {"action": "submit"}, workspace=workspace, read_fits=lambda row, _: len(row["content"]) <= 500)
        self.assertEqual(revised[0]["content"], content[:-4] + "updated")
        self.assertEqual(len(self.calls), 5)

        # A duplicate request still goes through the broker for the next page.
        # It cannot authorize an overwrite from a clipped prefix.
        self.calls.clear()
        revised = await self.work(
            read, read, {"action": "write", "path": "a.js", "content": "invalid"}, read, read,
            {"action": "patch", "path": "a.js", "old": "tail", "new": "valid"},
            {"action": "submit"}, workspace=workspace, read_fits=lambda row, _: len(row["content"]) <= 500)
        self.assertEqual(revised[0]["content"], content[:-4] + "valid")
        self.assertEqual([call["action"]["offset"] for call in self.calls if call["action"]["name"] == "read"],
                         [0, 500, 1000, 1446])
        self.assertEqual(sum(row.get("reason") == "continue_observed_read" for _, row in self.events), 3)

        self.calls.clear()
        repair = dict(failure="failed checks", contract={"browser": {}},
                      previous=[{"path": "a.js", "content": content, "expected_sha256": None}])
        with self.assertRaisesRegex(ExecutionError, "Repeated actions"):
            await self.work(read, read, read, read, **repair)
        self.assertEqual([call["action"]["offset"] for call in self.calls], [0, 1000])
        self.assertFalse(self.records[-1]["submitted"])
        self.calls.clear()
        # A non-contiguous first window cannot be promoted to a complete read.
        middle = dict(read, offset=100)
        with self.assertRaisesRegex(ExecutionError, "Repeated actions"):
            await self.work(middle, middle, middle, **repair)
        self.assertEqual(len(self.calls), 1)

    async def test_new_read_evidence_allows_recovery_without_repeating_identical_dispatches(self):
        source = "export const label = 'start';"
        workspace = {"base": BASE, "files": [{"path": "label.js", "sha256": digest(source.encode())}]}

        async def observe(project, op, args):
            result = await self.probe(project, op, args)
            if result["action"] == "read":
                read = args["action"]
                result.update(source_excerpt("label.js", source, read["offset"], read["limit"]))
            return result

        self.broker.call.side_effect = observe
        bad = {"action": "patch", "path": "label.js"}
        read = {"action": "read", "path": "label.js"}
        edit = {"action": "patch", "path": "label.js", "old": "start", "new": "end"}
        result = await self.work(bad, read, bad, edit, {"action": "submit"}, workspace=workspace)
        self.assertEqual(result[0]["content"], source.replace("start", "end"))
        with self.assertRaisesRegex(InvalidReport, "invalid_edit_fields"):
            await self.work(dict(read, limit=10), bad, dict(read, limit=5), bad, workspace=workspace)
        self.assertEqual(self.records[-1]["partial"]["label.js"], source[:10])

    async def test_cannot_invent_approval_scope_or_ticket(self):
        for forged in ({"action": "deliver"}, {"action": "build", "fresh": True},
                       {"action": "write", "path": "x", "content": "z", "approved": True}):
            with self.assertRaises(InvalidReport):
                await self.work(forged, forged)
        with self.assertRaises(ExecutionError):
            await self.work({"action": "write", "path": "extra.js", "content": "x"}, manifest=["index.html"])
        self.broker.call.assert_not_awaited()

    async def test_mismatched_observation_and_legacy_plan(self):
        self.broker.call.side_effect = None
        self.broker.call.return_value = {"action": "build", "base": "a" * 64, "ok": True}
        with self.assertRaisesRegex(ExecutionError, "Mismatched"):
            await self.work({"action": "build"})
        for strength in (None, "deep"):
            plan = EngineeringPlan(strength)
            self.assertEqual(EngineeringPlan.parse(plan.as_data(), strength=strength).as_data(), plan.as_data())

    async def test_only_inspection_source_delivered_in_full_can_authorize_a_direct_edit(self):
        source = 'print("ראשון")'
        path = "intro.py"
        sha = digest(source.encode())
        edit = {"action": "patch", "path": path, "old": "ראשון", "new": "שני"}
        for excerpt, fits, inspect_first, direct in (
            (source, True, False, True), (source[:-1], True, False, False),
            (source.replace("א", "ב"), True, False, False), (source, False, False, False),
            (source, True, True, False),
        ):
            with self.subTest(excerpt=excerpt, fits=fits, inspect_first=inspect_first):
                self.calls.clear()
                manifest = [dict(path=path, bytes=len(source.encode()), sha256=sha, excerpt=excerpt)]
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                runner._fits = lambda step, system, data, *args: (
                    "inspected_source" not in data or (fits and not (inspect_first and self.calls)))
                choices = [edit, {"action": "submit"}] if direct else [edit, edit, {"action": "submit"}]
                if inspect_first:
                    choices.insert(0, {"action": "inspect"})
                runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(row), model="fixture")
                                                          for row in choices])

                async def observe(project, op, args):
                    result = await self.probe(project, op, args)
                    if result["action"] == "read":
                        result.update(source_excerpt(path, source, 0, 1000))
                    return result

                self.broker.call.side_effect = observe
                result = await runner._work(EngineeringPlan().nodes[1], "Update a greeting",
                                            {"base": BASE, "files": manifest}, SCOPE, "home", "run",
                                            RunBudget(24000), lambda *args: None, context=[], replies=None,
                                            memory=None, state=None, persist=None)
                self.assertEqual(result["edits"][0]["expected_sha256"], sha)
                self.assertEqual(self.calls[int(inspect_first)]["action"]["name"], "inspect" if direct else "read")
                first = json.loads(runner._generate.await_args_list[0].args[2])
                self.assertEqual(first.get("inspected_source"), {path: source} if direct or inspect_first else None)
                if inspect_first:
                    self.assertNotIn("inspected_source", json.loads(runner._generate.await_args_list[1].args[2]))

    async def test_draft_environment_reaches_each_decision_and_changes_with_the_source(self):
        with TemporaryDirectory() as root:
            broker = Broker(Path(root), SimpleNamespace(image="sha256:" + "7" * 64), None)
            broker.dispatch("home", "files.import", {"files": {"util.py": "def count(): return 1"}})
            workspace = broker.dispatch("home", "engineering.inspect", {})

            async def call(project, operation, args):
                return broker.dispatch(project, operation, args)

            runner = EngineeringRun(SimpleNamespace(call=call), SimpleNamespace(), AgentRegistry.load())
            runner._advice = AsyncMock(return_value=[])
            runner._model = AsyncMock(return_value={"steps": []})
            decisions = [{"action": "read", "path": "util.py"},
                         {"action": "write", "path": "util.py", "content": "from flask import Flask"},
                         {"action": "search", "query": "Flask"},
                         {"action": "write", "path": "util.py", "content": "def count(): return 2"},
                         {"action": "submit"}]
            runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(a), model="fixture")
                                                      for a in decisions])
            await runner._work(EngineeringPlan().nodes[1], "Update the existing counter", workspace, {}, "home", "run",
                               RunBudget(24000), lambda *_: None, context=[], replies=None,
                               memory=None, state=None, persist=None)
            prompts = [json.loads(row.args[2]) for row in runner._generate.await_args_list]
            for i, data in enumerate(prompts):
                info = data.get("development") or (data.get("observation") or {}).get("development", {})
                self.assertEqual(info["languages"], ["Python"])
                self.assertEqual(info["frameworks"], ["Flask"] if i in (2, 3) else [])
                self.assertEqual(info["actions"], [] if i in (2, 3) else ["build", "lint"])
                self.assertNotIn("lock_id", info)
                self.assertNotIn("image_id", info)

    async def test_operator_wheel_is_visible_for_python_probe_and_bound_to_verification(self):
        bundle = {"time_shapes-1.3.5-py3-none-any.whl": b"synthetic fixture"}
        job = Mock(return_value=SandboxResult(0, "sample", "", {}, 1))
        sandbox = SimpleNamespace(image="sha256:" + "7" * 64, run=job)
        with TemporaryDirectory() as root:
            broker = Broker(Path(root), sandbox, None, dependencies=lambda _: SimpleNamespace(wheels=bundle.copy))
            broker.dispatch("home", "files.import", {"files": {"summary.py": "print(0)"}})

            async def call(project, operation, args):
                return broker.dispatch(project, operation, args)

            runner = EngineeringRun(SimpleNamespace(call=call), SimpleNamespace(), AgentRegistry.load())
            proposals = [
                {"action": "write", "path": "summary.py", "content": "import time_shapes\nprint(time_shapes.label())"},
                {"action": "cli", "runtime": "python", "entry": "summary.py"}, {"action": "submit"},
                {"design": "Check the sample label", "cli": {
                    "runtime": "python", "entry": "summary.py", "stdout_contains": "sample"}},
            ]
            runner._generate = AsyncMock(side_effect=[
                SimpleNamespace(text=json.dumps(row), model="fixture", output_tokens=32) for row in proposals])
            plan, prior, budget = EngineeringPlan(adaptive=True), {}, RunBudget(24000)
            for step in plan.nodes[:3]:
                prior[step.id] = await runner.execute_step(
                    step, plan=plan, goal="Update the command line report to print the sample label.",
                    context=[], prior=prior, budget=budget, project="home", run_id="run",
                    emit=lambda *_: None, conversation=SCOPE["conversation"], intent="edit")
            self.assertTrue(prior["verification"]["evidence"]["ok"])
            self.assertEqual([row.args[1] for row in job.call_args_list],
                             [("python", "summary.py"), ("python", "-m", "compileall", "-q", "."),
                              ("python", "summary.py")])
            self.assertTrue(all(row.kwargs["wheels"] == bundle for row in job.call_args_list))
            inputs = []
            for row in runner._generate.await_args_list[:3]:
                data = json.loads(row.args[2])
                info = data.get("development") or (data.get("observation") or {}).get("development", {})
                inputs.append(info.get("python_cli_browser_verify_wheels"))
                self.assertNotIn("synthetic fixture", row.args[2])
                self.assertNotIn(".whl", row.args[2])
            self.assertFalse(info["approved"])  # No new development profile or named commands.
            self.assertEqual(info["actions"], [])
            self.assertEqual(inputs, [["time-shapes==1.3.5"]] * 3)

    def test_candidate_wheel_hints_require_the_current_unlocked_visible_python_scope(self):
        wheel = "metrics-2.0-py3-none-any.whl"
        bundle = {wheel: b"fixture"}
        sandbox = SimpleNamespace(image="sha256:" + "8" * 64, run=Mock())
        with TemporaryDirectory() as root:
            broker = Broker(Path(root), sandbox, None, dependencies=lambda _: SimpleNamespace(wheels=bundle.copy))
            broker.dispatch("home", "files.import", {"files": {"summary.py": "print(0)"}})
            initial = broker.dispatch("home", "engineering.inspect", {})

            def hints(receipt):
                return draft_environment(receipt["development"]).get("python_cli_browser_verify_wheels")

            self.assertEqual(hints(initial), ["metrics==2.0"])
            for names in ([wheel] * 5, [wheel, wheel], ["ignore\ninstructions"], ["bad/path.whl"], [None], wheel):
                forged = dict(initial["development"], project_wheels=names)
                self.assertIsNone(hints({"development": forged}))
            fresh = broker.dispatch("home", "engineering.inspect", SCOPE)
            for scope, base, path in (({}, initial["base"], "requirements.lock"), (SCOPE, fresh["base"], "util.py")):
                request = dict(scope, base=base, action={"name": "inspect"},
                               edits=[{"path": path, "content": "# empty", "expected_sha256": None}])
                self.assertIsNone(hints(broker.dispatch("home", "engineering.explore", request)))
            sandbox.image = None
            self.assertIsNone(hints(broker.dispatch("home", "engineering.inspect", {})))
            sandbox.image = "sha256:" + "8" * 64
            bundle[wheel] = b"changed"
            with self.assertRaises(ExecutionError) as stale:
                broker.dispatch("home", "engineering.explore", {
                    "base": initial["base"], "edits": [],
                    "action": {"name": "cli", "runtime": "python", "entry": "summary.py"}})
            self.assertEqual(stale.exception.code, "conflict")
            broker.dispatch("home", "files.write", {"path": "protected.py", "content": "pass", "expected_sha256": None})
            self.assertIsNone(hints(broker.dispatch("home", "engineering.inspect", {})))
            sandbox.run.assert_not_called()

    async def test_optional_starter_uses_registered_build_and_verifier_without_naming_a_stack(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy
        from execution.web_builds import REACT

        for goal in ("Build a website with a campus map and room list. Put the components in separate files.",
                     "Build a website with interactive controls. Put components in separate files. No outside communication.",
                     "בנה אתר שמציג מפת קמפוס ורשימת חדרים. כתוב את הרכיבים בקבצים נפרדים."):
            with self.subTest(goal=goal), TemporaryDirectory() as root:
                route = await select_strategy(ConversationMessage(mode="auto", prompt=goal),
                                              {"artifact": None, "recent": []}, gateway=None, capacity=None, limits=None)
                self.assertEqual((route.mode, route.intent, route.blocker), ("engineering", "build", None))
                build = Mock(side_effect=[SandboxResult(0, "", "", {}, 1), SandboxResult(
                    0, "", "", dict.fromkeys(REACT.outputs, b"compiled fixture"), 1)])
                sandbox = SimpleNamespace(image="sha256:" + "9" * 64, run_development=build)
                browser = Mock(return_value=({"passed": True, "viewports": []}, None))
                broker = Broker(Path(root), sandbox, None, browser=browser)

                async def call(project, operation, args):
                    return broker.dispatch(project, operation, args)

                gateway = SimpleNamespace(supports_native_tools=True, uses_ollama=True)
                runner = EngineeringRun(SimpleNamespace(call=call), gateway, AgentRegistry.load())
                proposals = [
                    {"action": "starter", "profile": REACT.profile},
                    {"action": "write", "path": "src/App.tsx", "content": (
                        'import Rooms from "./Rooms"; export default function App(){return '
                        '<main><h1 id="site">Map</h1><Rooms/></main>}')},
                    {"action": "write", "path": "src/Rooms.tsx", "content": (
                        'export default function Rooms(){return <p id="room">A12</p>}')},
                    {"action": "typecheck"}, {"action": "submit"},
                    {"design": "Check both sections", "browser": {"actions": [
                        ["expect_text_exact", "#site", "Map"], ["expect_text_exact", "#room", "A12"]]}},
                ]
                if "interactive" in goal:
                    proposals[2]["content"] = (
                        'import {useState} from "react"; export default function Rooms(){'
                        'const [room, set] = useState("A12"); return <><p id="room">{room}</p>'
                        '<button id="next" onClick={() => set("C13")}>Next</button></>}')
                    proposals[-1]["browser"]["actions"].extend([
                        ["click", "#next"], ["expect_text_exact", "#room", "C13"]])
                runner._generate = AsyncMock(side_effect=[
                    SimpleNamespace(text=json.dumps(row), model="fixture", output_tokens=32) for row in proposals])
                prior, budget = {}, RunBudget(36000)
                prepared = await runner.prepare(goal, [], "workflow", budget, lambda *_: None, intent=route.intent)
                plan = runner.parse_plan(prepared.as_data())
                for step in plan.nodes[:3]:
                    prior[step.id] = await runner.execute_step(
                        step, plan=plan, goal=goal, context=[], prior=prior, budget=budget, project="home", run_id="run",
                        emit=lambda *_: None, conversation=SCOPE["conversation"], intent=route.intent)
                    if step.id == "design":
                        self.assertEqual(prior["design"]["workspace"].get("selected_web_build"), REACT.profile)
                offer = json.loads(runner._generate.await_args_list[0].args[2])["web_starters"][REACT.profile]
                self.assertEqual(offer["frameworks"], list(REACT.frameworks))
                self.assertEqual(offer["packages"], json.loads(REACT.starter()["package.json"])["dependencies"])
                self.assertNotIn("https:", json.dumps(offer))
                self.assertTrue(prior["verification"]["evidence"]["ok"])
                self.assertEqual([row.args[1] for row in build.call_args_list], [REACT.typecheck, REACT.build])
                for path, content in REACT.starter().items():
                    self.assertEqual(build.call_args.args[0][path], content)
                self.assertEqual(set(browser.call_args.args[1]), set(REACT.outputs))

    async def test_web_starter_choice_cannot_change_scope_or_supply_install_actions(self):
        from execution.web_builds import REACT

        goal = "Build a website with a timetable. Use separate files for components."
        gateway = SimpleNamespace(supports_native_tools=True, uses_ollama=True)
        plan = EngineeringPlan(adaptive=True)

        async def inspect(instruction, advertised, *, intent="build", proposal=None, named_file=False, budget=None,
                          preflight=1, unsupported=False):
            workspace = {"base": BASE, "files": [], "wheels": [], "web_builds": advertised, "engineering_explore": 1,
                         "web_build_preflight": preflight}
            broker = SimpleNamespace(call=AsyncMock(return_value=workspace))
            runner = EngineeringRun(broker, gateway, AgentRegistry.load())
            runner._generate = AsyncMock(return_value=SimpleNamespace(
                text=json.dumps(proposal), model="fixture", output_tokens=24))
            try:
                outcome = await runner.execute_step(
                    plan.nodes[0], plan=plan, goal=instruction, context=[], prior={}, budget=budget or RunBudget(24000),
                    project="home", run_id="run", emit=lambda *_: None, conversation=SCOPE["conversation"], intent=intent)
                self.assertFalse(unsupported, "A conflicting environment was accepted")
                self.assertNotIn("selected_web_build", outcome["workspace"])
                if proposal is None:
                    self.assertEqual(runner._generate.await_count, int(named_file), instruction)
                    if named_file:
                        self.assertNotIn("web_starters", json.loads(runner._generate.await_args.args[2]))
            except ExecutionError as exc:
                if not unsupported:
                    raise
                self.assertEqual(exc.code, "unsupported_environment")
                runner._generate.assert_not_awaited()
            finally:
                broker.call.assert_awaited_once()
                self.assertEqual(broker.call.await_args.args[1], "engineering.inspect")

        profiles = [REACT.profile]
        for extra in (" Do not use libraries.", " Use HTML and CSS.", " בלי ספריות.",
                      " Use exactly two files.", " Add an API.", " No external packages.", " No frameworks.",
                      " Framework-free.", " Use vanilla JS only.", " ללא תלות חיצונית.", " בלי שום ספרייה חיצונית."):
            await inspect(goal + extra, profiles)
        for extra in (" Use Vue.", " With Vue 3 only.", " Use React, no TypeScript.",
                      " Use Vite. Do not use React.", " בנה באמצעות Svelte בלבד."):
            await inspect(goal + extra, profiles, unsupported=True)
        for legacy in (None, True, 2):
            await inspect(goal, profiles, preflight=legacy)
        small = RunBudget(24000)
        small.limit_calls(4)
        await inspect(goal, profiles, budget=small)
        await inspect(goal, profiles, budget=RunBudget(8000))
        await inspect(goal + " Include data.js.", profiles, named_file=True)
        await inspect(goal, profiles, intent="edit")
        await inspect(goal, ["unregistered"])
        await inspect(goal, REACT.profile)
        for fields in ({"profile": "unknown"}, {"profile": []}, {"profile": REACT.profile, "argv": ["install"]}):
            with self.assertRaises(ExecutionError) as denied:
                await inspect(goal, profiles, proposal={"action": "starter", **fields})
            self.assertEqual(denied.exception.code, "unsupported_environment")

    async def test_static_receipt_cannot_certify_new_unavailable_dependencies(self):
        for name, source, repaired, error in (
            ("package.json", '{"dependencies":{"chart_spans":"1.2.3"}}', '{"private":true}', "unsupported_npm_dependencies"),
            ("requirements.txt", "chart_spans==1.2.3", "# standard library only", "unstaged_python_requirements"),
        ):
            with self.subTest(name=name), TemporaryDirectory() as root:
                sandbox = SimpleNamespace(image="sha256:" + "4" * 64, run=Mock())
                browser = Mock(return_value=({"passed": True, "viewports": []}, None))
                broker = Broker(Path(root), sandbox, None, browser=browser)
                workspace = broker.dispatch("home", "engineering.inspect", SCOPE)
                files = {"index.html": '<h1 id="heading">Cycles</h1>', name: source}
                edits = [{"path": p, "content": body, "expected_sha256": None} for p, body in files.items()]
                check = {"entry": ".", "server": "static", "actions": [
                    {"type": "expect_text_exact", "selector": "#heading", "text": "Cycles"}]}
                contract = {"browser": check, "build_outputs": [], "single_file": False}
                prior = {"design": {"workspace": workspace, "design": {}, "adaptive": True},
                         "implementation": {"edits": edits, "contract": contract}}
                receipts = []

                async def call(project, operation, args):
                    result = broker.dispatch(project, operation, args)
                    if operation == "engineering.verify":
                        receipts.append(result)
                    return result

                runner = EngineeringRun(SimpleNamespace(call=call), SimpleNamespace(), AgentRegistry.load())
                repair = {"action": "write", "path": name, "content": repaired}
                runner._generate = AsyncMock(return_value=SimpleNamespace(text=json.dumps(repair), model="fixture"))
                plan = EngineeringPlan(adaptive=True)
                result = await runner.execute_step(
                    plan.nodes[2], plan=plan, goal="Build a website titled Cycles.", context=[], prior=prior,
                    budget=RunBudget(24000), project="home", run_id="run", emit=lambda *_: None,
                    conversation=SCOPE["conversation"], intent="build")
                self.assertEqual([row["ok"] for row in receipts], [False, True])
                self.assertNotIn("ticket", receipts[0])
                self.assertEqual(receipts[0]["error"], error)
                self.assertIn(error, runner._generate.await_args.args[2])
                self.assertEqual(result["contract"], contract)
                self.assertEqual(browser.call_args.args[1][name], repaired.encode())
                browser.assert_called_once()
                sandbox.run.assert_not_called()

    def test_changed_requirements_match_actual_project_wheels_before_any_job(self):
        staged = {"units_core-1.6-py3-none-any.whl": b"fixture"}
        job = Mock(return_value=SandboxResult(0, "sample", "", {}, 1))
        with TemporaryDirectory() as root:
            broker = Broker(Path(root), SimpleNamespace(image="sha256:" + "5" * 64, run=job), None,
                            dependencies=lambda _: SimpleNamespace(wheels=staged.copy))
            broker.dispatch("home", "files.import", {"files": {"example.py": 'print("sample")'}})
            base = broker.dispatch("home", "engineering.inspect", {})["base"]

            def verify(pin):
                return broker.dispatch("home", "engineering.verify", {
                    "base": base, "edits": [{"path": "requirements.txt", "content": pin, "expected_sha256": None}],
                    "cli": {"entry": "example.py", "runtime": "python", "stdout_contains": "sample"}})

            for pin in ("units_core==1.7", "other==1.6", "units_core==1.6\nextra==2", "units_core>=1.6"):
                with self.subTest(pin=pin):
                    receipt = verify(pin)
                    self.assertFalse(receipt["ok"])
                    self.assertNotIn("ticket", receipt)
            job.assert_not_called()
            self.assertTrue(verify("Units-Core==1.6\n")["ok"])
            self.assertEqual(job.call_count, 2)
            self.assertTrue(all(row.kwargs["wheels"] == staged for row in job.call_args_list))

    async def test_open_native_work_begins_after_inspection_without_a_team_or_plan_call(self):
        plan = EngineeringPlan(adaptive=True)
        broker = SimpleNamespace(call=AsyncMock(return_value={
            "base": BASE, "files": [], "wheels": [], "engineering_explore": 1,
        }))
        runner = EngineeringRun(broker, SimpleNamespace(supports_native_tools=True), AgentRegistry.load())
        runner._generate = AsyncMock()
        with patch("orchestration.engineering.route_goal") as route:
            result = await runner.execute_step(
                plan.nodes[0], plan=plan, goal="Create a local command line program to parse sensor readings.",
                context=[], prior={}, budget=RunBudget(24000), project="home", run_id="run",
                emit=lambda *args: self.events.append(args), conversation=SCOPE["conversation"], intent="build")
        self.assertTrue(result["adaptive"])
        self.assertEqual(broker.call.await_args.args[1], "engineering.inspect")
        runner._generate.assert_not_awaited()
        route.assert_not_called()

    async def test_team_route_uses_available_schema_then_can_start_an_incremental_draft(self):
        plan = EngineeringPlan(adaptive=True)
        broker = SimpleNamespace(call=AsyncMock(return_value={
            "base": BASE, "files": [], "wheels": [], "engineering_explore": 1,
        }))
        gateway = SimpleNamespace(uses_ollama=True)
        runner = EngineeringRun(broker, gateway, AgentRegistry.load())
        goal = "Build a portfolio website. Use exactly public/index.html, public/palette.css and scripts/main.js."

        async def start():
            with patch("orchestration.engineering.route_goal", return_value=SimpleNamespace(mode="workflow")):
                return await runner.execute_step(
                    plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=RunBudget(24000),
                    project="home", run_id="run", emit=lambda *args: self.events.append(args),
                    conversation=SCOPE["conversation"], intent="build")

        runner._generate = AsyncMock(return_value=SimpleNamespace(
            text='{"design": "missing checks"}', model="local", output_tokens=10))
        fallback = await start()
        self.assertTrue(fallback["adaptive"])
        self.assertEqual(fallback["design"], {})
        self.assertEqual(runner._generate.await_count, 2)
        self.assertIn("browser", runner._generate.await_args_list[0].kwargs["response_schema"]["required"])
        runner._generate = AsyncMock(return_value=SimpleNamespace(
            text=json.dumps({"design": "Show the title", "browser": {
                "actions": [["expect_text_exact", "h1", "Gallery"]]}}), model="local", output_tokens=20))
        accepted = await start()
        self.assertEqual(accepted["design"]["browser"]["entry"], "public")
        runner._generate.assert_awaited_once()
        self.assertTrue(all(c.args[1] == "engineering.inspect" for c in broker.call.await_args_list))

    async def test_adaptive_layout_only_failure_uses_checked_write_and_replays_same_contract(self):
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        runner._generate = AsyncMock(side_effect=AssertionError("layout correction should reuse the existing helper"))
        plan = EngineeringPlan(adaptive=True)
        workspace = {"base": BASE, "files": [], "wheels": [], "engineering_explore": 1}
        contract = {"browser": {"server": "static", "entry": ".", "actions": [
            {"type": "expect_text", "selector": "h1", "text": "Atlas"}]}, "build_outputs": [], "single_file": False}
        edits = [{"path": path, "content": content, "expected_sha256": None} for path, content in (
            ("index.html", "<h1>Atlas</h1>"), ("theme.css", "main { width:100%; padding:1rem; }"))]
        prior = {"design": {"design": contract, "workspace": workspace},
                 "implementation": {"edits": edits, "contract": contract}}
        failure = {"ok": False, "browser": {"passed": False, "error": "browser_assertion_failed",
                   "viewports": [{"width": 360, "status": 200, "document_width": 392, "checks": [
                       {"type": "http_status", "passed": True}, {"type": "expect_text", "passed": True},
                       {"type": "responsive", "passed": False}]}]}}
        runner._verify = AsyncMock(side_effect=[failure, {"ok": True}])
        result = await runner.execute_step(
            plan.nodes[2], plan=plan, goal="Build a page.", context=[], prior=prior, budget=RunBudget(24000),
            project="home", run_id="run", emit=lambda *args: self.events.append(args),
            conversation=SCOPE["conversation"], intent="build")
        self.assertEqual(result["edits"][0], edits[0])
        self.assertIn("box-sizing: border-box", result["edits"][1]["content"])
        self.assertNotIn("overflow: hidden", result["edits"][1]["content"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual([call.args[4] for call in runner._verify.await_args_list], [contract, contract])
        self.assertEqual(runner._verify.await_args.args[3], result["edits"])
        runner._generate.assert_not_awaited()

    async def test_static_interaction_can_replan_missing_effect_without_extra_attempts(self):
        plan = EngineeringPlan(adaptive=True)
        broker = SimpleNamespace(call=AsyncMock(return_value={
            "base": BASE, "files": [], "wheels": [], "engineering_explore": 1,
        }))
        runner = EngineeringRun(broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        goal = ("Build an interactive timer. Initially #state shows Running. Click #pause to show Paused in #state. "
                "Use exactly public/index.html and timer.js.")
        prefix = [["navigate", "/"], ["expect_text_exact", "#state", "Running"],
                  ["fill", "#minutes", "3"], ["expect_text_exact", "#state", "Paused"]]
        for button, first, second, accepted in (
                ("#pause", prefix, {}, True),
                ("#other", prefix, {}, False),
                ("#pause", [["click", "#pause"]], {"initial": {"#state": "Running"}}, True),
                ("#pause", [["click", "#pause"]], {"initial": {"#state": "Invented"}}, False),
                ("#pause", prefix, {"initial": {"#state": "Paused"}}, False)):
            runner._generate = AsyncMock(side_effect=[SimpleNamespace(
                text=json.dumps(proposal), model="local", output_tokens=40) for proposal in (
                    {"design": "Timer", "browser": {"actions": first}},
                    {"design": "Timer", **second, "scenarios": [
                        {"button": button, "result": "#state", "after": "Paused", "fields": {}}]},
                )])
            result = await runner.execute_step(
                plan.nodes[0], plan=plan, goal=goal, context=[], prior={}, budget=RunBudget(24000),
                project="home", run_id="run", emit=lambda *args: self.events.append(args),
                conversation=SCOPE["conversation"], intent="build")
            self.assertEqual(runner._generate.await_count, 2)
            self.assertIn("scenarios", runner._generate.await_args.kwargs["response_schema"]["required"])
            if accepted:
                browser = result["design"]["browser"]
                self.assertEqual(browser["entry"], "public")
                self.assertEqual(browser["actions"][0], {
                    "type": "expect_text_exact", "selector": "#state", "text": "Running"})
                self.assertEqual(browser["actions"][-1]["type"], "click_expect_change")
                self.assertEqual(browser["actions"][-1]["selector"], "#pause")
            else:
                self.assertTrue(result["adaptive"])
                self.assertEqual(result["design"], {})

    async def test_initial_assertions_survive_both_retry_formats_without_a_file_manifest(self):
        goal = "Initially #signal shows Low. Click #calibrate to show High in #signal."
        opening = ["expect_text_exact", "#signal", "Low"]
        click = ["click_expect_change", "#calibrate", "#signal", "High"]
        scenario = {"design": "Inspect signal", "initial": {"#signal": "Low"}, "scenarios": [
            {"button": "#calibrate", "result": "#signal", "after": "High", "fields": {}}]}
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        for first, second, attempts in (
                ([opening], {"design": "Inspect signal", "browser": {"actions": [click]}}, 3),
                ([["click", "#calibrate"]], scenario, 2)):
            runner._generate = AsyncMock(side_effect=[SimpleNamespace(
                text=json.dumps(proposal), model="local", output_tokens=40) for proposal in (
                    {"design": "Inspect signal", "browser": {"actions": first}}, second,
                )])
            result = await runner._model(
                EngineeringPlan().nodes[0], "Design", {"requirements": goal}, Design, 1200, RunBudget(24000),
                lambda *_: None, validate=lambda value: runner._check_design(value, goal),
                scenario_retry=True, attempts=attempts,
            )
            self.assertEqual([action["text"] for action in result["browser"]["actions"]], ["Low", "High"])
            self.assertEqual(runner._generate.await_count, 2)

    async def test_action_limit_retry_preserves_opening_and_refuses_an_impossible_first_change(self):
        from orchestration.engineering import _ground_button_checks, _static_plan_schema

        goal = "Build a weather page. #forecast starts at Hazy. A Cycle button #cycle changes it to Rain."
        long_plan = [["expect_text_exact", "#forecast", "Hazy"]] + [
            ["click_expect_change", "#cycle", "#forecast", f"Sample {i}"] for i in range(11)]
        first = {"design": "Weather", "browser": {"actions": long_plan}}
        run = EngineeringRun(self.broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())

        async def retry(value):
            second = {"design": "Weather", "scenarios": [
                {"fields": {}, "button": "#cycle", "result": "#forecast", "after": value}]}
            run._generate = AsyncMock(side_effect=[SimpleNamespace(
                text=json.dumps(proposal), model="local", output_tokens=120) for proposal in (first, second)])
            return await run._model(
                EngineeringPlan().nodes[0], "Design", {"requirements": goal}, Design, 1200,
                RunBudget(24000), lambda *_: None, scenario_retry=True, attempts=2,
                response_schema=_static_plan_schema(4),
                validate=lambda v: run._check_design(_ground_button_checks(v, goal), goal))

        result = await retry("Rain")
        self.assertEqual([a["text"] for a in result["browser"]["actions"]], ["Hazy", "Cycle", "Rain"])
        request = run._generate.await_args
        self.assertEqual(json.loads(request.args[2])["retained_opening"],
                         [{"selector": "#forecast", "text": "Hazy"}])
        self.assertNotIn("Sample", request.args[2])
        self.assertIn("before the first", request.args[1])
        with self.assertRaises(InvalidReport):
            await retry("Hazy")
        self.assertEqual(run._generate.await_count, 2)

    async def test_revision_retry_can_express_an_unchanged_boundary_and_a_separate_real_effect(self):
        from orchestration.engineering import _static_plan_schema

        goal = "Extend the dashboard. Click #limit to switch #rate to Low. More clicks leave it unchanged."
        run = EngineeringRun(self.broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        initial = [["expect_text_exact", "#rate", "High"], ["click_expect_change", "#limit", "#rate", "Low"]]
        rejected = initial + [initial[-1]]
        corrected = initial + [["click", "#limit"], ["expect_text_exact", "#rate", "Low"]]
        def reply(actions):
            return SimpleNamespace(text=json.dumps({"design": "Check boundary", "browser": {"actions": actions}}),
                                   model="local", output_tokens=71)
        async def retry(next_actions):
            run._generate = AsyncMock(side_effect=[reply(rejected), reply(next_actions)])
            return await run._model(
                EngineeringPlan().nodes[0], "Design", {"requirements": goal, "previous_browser_entry": "."},
                Design, 1200, RunBudget(24000), lambda *_: None,
                validate=lambda value: run._check_design(value, goal, check_static_plan=True),
                response_schema=_static_plan_schema(4), scenario_retry=True, attempts=2,
            )
        result = await retry(corrected)
        correction = run._generate.await_args
        self.assertEqual(json.loads(correction.args[2])["rejected_actions"], rejected)
        self.assertIn("browser", correction.kwargs["response_schema"]["required"])
        self.assertIn("plain click", correction.args[1])
        self.assertEqual([a["type"] for a in result["browser"]["actions"]],
                         ["expect_text_exact", "click_expect_change", "click", "expect_text_exact"])
        for invalid in (rejected, [["expect_text_exact", "#rate", "Low"], *corrected[2:]]):
            with self.subTest(invalid=invalid), self.assertRaises(InvalidReport):
                await retry(invalid)

    async def test_compact_checks_inherit_a_retained_entry_and_reject_a_different_one(self):
        plan = EngineeringPlan(adaptive=True)
        runner = EngineeringRun(self.broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        source = {"path": "public/index.html", "content": "<h1>Library</h1>"}
        workspace = {"base": BASE, "files": [{"path": source["path"], "sha256": "a" * 64}],
                     "verification": {"browser": {"server": "static", "entry": "public"}}}

        async def revise(**options):
            response = {"design": "Check heading", "browser": {
                "actions": [["expect_text_exact", "h1", "Library"]], **options}}
            runner._generate = AsyncMock(return_value=SimpleNamespace(
                text=json.dumps(response), model="local", output_tokens=30))
            with patch("orchestration.engineering.develop", AsyncMock(return_value=[source])):
                return await runner._work(plan.nodes[1], "Revise the title", workspace, SCOPE, "home", "run",
                                          RunBudget(24000), lambda *args: None, context=[], replies=None,
                                          memory=None, state=None, persist=None)

        contract = (await revise())["contract"]
        self.assertEqual(contract["browser"]["entry"], "public")
        self.assertTrue(contract["replay_previous_browser"])
        self.assertIn("browser", runner._generate.await_args.kwargs["response_schema"]["required"])
        with self.assertRaises(InvalidReport):
            await revise(entry=".")

    async def test_revision_verifier_can_set_real_checkbox_state_without_replacing_prior_checks(self):
        plan = EngineeringPlan(adaptive=True)
        runner = EngineeringRun(self.broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        workspace = {"base": BASE, "files": [{"path": "index.html", "sha256": "a" * 64}],
                     "verification": {"browser": {"server": "static", "entry": ".", "actions": [
                         {"type": "expect_text_exact", "selector": "#status", "text": "Closed"}]}}}
        goal = "Extend the site to show Open on activation. Show Closed on deactivation."
        actions = [["expect_text_exact", "#status", "Closed"], ["set_checked", "#enable", True],
                   ["expect_text_exact", "#status", "Open"], ["set_checked", "#enable", False],
                   ["expect_text_exact", "#status", "Closed"]]
        source = {"path": "index.html", "content": '<input type="checkbox" id="enable"><output id="status">private</output>'}
        runner._generate = AsyncMock(return_value=SimpleNamespace(
            text=json.dumps({"design": "Check both states", "browser": {"actions": actions}}),
            model="local", output_tokens=100))
        with patch("orchestration.engineering.develop", AsyncMock(return_value=[source])):
            result = await runner._work(plan.nodes[1], goal, workspace, SCOPE, "home", "run",
                                        RunBudget(24000), lambda *args: None, context=[], replies=None,
                                        memory=None, state=None, persist=None)
        request = runner._generate.await_args
        schema = request.kwargs["response_schema"]["properties"]["browser"]["properties"]["actions"]
        supported = {entry["prefixItems"][0]["const"]: entry for entry in schema["items"]["anyOf"]}
        self.assertIn("set_checked", supported)
        self.assertEqual(supported["set_checked"]["prefixItems"][2], {"type": "boolean"})
        self.assertIn("set_checked", request.args[1])
        self.assertIn("replays", request.args[1])
        self.assertIn("immediate effect", request.args[1])
        self.assertNotIn("private", request.args[2])
        self.assertTrue(result["contract"]["replay_previous_browser"])
        self.assertEqual([a["checked"] for a in result["contract"]["browser"]["actions"]
                          if a["type"] == "set_checked"], [True, False])

    async def test_revision_verifier_gets_only_safe_prior_control_ids_as_setup_hints(self):
        runner = EngineeringRun(self.broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        previous = [
            {"type": "click_expect_change", "selector": "#advance", "result_selector": "#reading", "text": "old-result"},
            {"type": "fill", "selector": "#name", "text": "private-input"},
            {"type": "click", "selector": "#advance"},
            {"type": "click", "selector": "[aria-label='untrusted-instruction']"},
            {"type": "expect_text_exact", "selector": "#reading", "text": "old-comment"}]
        workspace = {"base": BASE, "files": [{"path": "index.html", "sha256": "a" * 64}],
                     "verification": {"browser": {"server": "static", "entry": ".", "actions": previous}}}
        proposal = {"design": "Check the new control", "browser": {"actions": [
            ["click", "#advance"], ["click_expect_change", "#clear", "#reading", "Idle"]]}}
        source = {"path": "index.html", "content": '<button id="clear">draft-answer</button>'}
        plan = EngineeringPlan(adaptive=True)

        async def design(fits, memory=None):
            runner._generate = AsyncMock(return_value=SimpleNamespace(
                text=json.dumps(proposal), model="local", output_tokens=60))
            with (patch("orchestration.engineering.develop", AsyncMock(return_value=[source])),
                  patch.object(runner, "_fits", return_value=fits)):
                result = await runner._work(plan.nodes[1], "Add a control returning the display to Idle",
                                            workspace, SCOPE, "home", "run", RunBudget(24000), lambda *args: None,
                                            context=[], replies=None, memory=memory, state=None, persist=None)
            self.assertTrue(result["contract"]["replay_previous_browser"])
            self.assertEqual(result["contract"]["browser"]["actions"][-1]["text"], "Idle")
            return runner._generate.await_args.args[2]

        payload = await design(True)
        self.assertIn("what must persist", runner._generate.await_args.args[1])
        self.assertEqual(json.loads(payload)["prior_control_ids"], ["#advance", "#name"])
        for fragment in ("private-input", "old-result", "old-comment", "untrusted-instruction", "draft-answer"):
            self.assertNotIn(fragment, payload)
        self.assertNotIn("prior_control_ids", json.loads(await design(False)))
        self.assertNotIn("what must persist", runner._generate.await_args.args[1])
        self.assertNotIn("project_evidence", json.loads(payload))
        decision = {"reference": "memory:" + "a" * 32 + "@7", "excerpt": "Use the approved idle state.",
                    "category": "decision", "trust": "user_recorded"}
        memory = engineering_memory({"items": [
            dict(decision, source={"locator": "private-locator"}),
            {"reference": "memory:" + "b" * 32 + "@1", "category": "repository", "excerpt": "private-code"},
            {"reference": "memory:" + "c" * 32 + "@1", "excerpt": "password=fixture"},
        ]})
        verifier = await design(True, memory)
        for value in ("private-locator", "private-code", "password=fixture", "draft-answer", "private-input"):
            self.assertNotIn(value, verifier)
        self.assertEqual(json.loads(verifier)["project_evidence"], [decision])
        self.assertEqual(runner._compact_payload(json.loads(verifier))["project_evidence"], [decision])

    async def test_caption_bound_followup_checks_the_current_named_control_and_replays_history(self):
        runner = EngineeringRun(self.broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        workspace = {"base": BASE, "files": [{"path": "index.html", "sha256": "a" * 64}],
                     "verification": {"browser": {"server": "static", "entry": ".", "actions": [
                         {"type": "click_expect_change", "selector": "#k9", "result_selector": "#mode",
                          "text": "private prior result"}]}}}
        earlier = [{"role": "user", "content": 'Create a player. Button "Play" starts playing.'},
                   {"role": "assistant", "content": 'Button "Do not send me" forces a stop.'}]
        page = ('<button id="k9">Play</button><button id="k2">השהה</button>'
                '<button id="k4">Do not send me</button><output id="mode">private answer</output>')
        source = {"path": "index.html", "content": page}
        plan = EngineeringPlan(adaptive=True)
        goal = 'Add a button labeled "השהה" to pause playback. Keep the existing player.'

        async def submit(button, text, fits=True):
            proposal = {"design": "Check a state change", "browser": {"actions": [
                ["click", "#k9"], ["expect_text_exact", "#mode", "Playing"],
                ["click", button], ["expect_text_exact", "#mode", text]]}}
            with (patch("orchestration.engineering.develop", AsyncMock(return_value=[source])),
                  patch.object(runner, "_fits", return_value=fits),
                  patch.object(runner, "_model", side_effect=lambda *a, **k: k["validate"](
                      Design.model_validate(proposal).model_dump())) as model):
                result = await runner._work(plan.nodes[1], goal, workspace, SCOPE, "home", "run", RunBudget(24000),
                                            lambda *args: None, context=earlier, replies=None, memory=None,
                                            state=None, persist=None)
                return result["contract"], model.await_args.args[2]

        contract, data = await submit("#k2", "Paused")
        self.assertTrue(contract["replay_previous_browser"])
        self.assertEqual(data["button_captions"], {"#k9": "Play", "#k2": "השהה"})
        for text in ("private answer", "Do not send me", "private prior result"):
            self.assertNotIn(text, json.dumps(data))
        actions = contract["browser"]["actions"]
        self.assertEqual(actions[-2:], [
            {"type": "expect_text_exact", "selector": "#k2", "text": "השהה"},
            {"type": "click_expect_change", "selector": "#k2", "result_selector": "#mode", "text": "Paused"}])
        limited, data = await submit("#k2", "Paused", fits=False)
        self.assertNotIn("button_captions", data)
        self.assertEqual(limited["browser"]["actions"], actions)
        for button, text in (("#k9", "Paused"), ("#k4", "Paused"), ("#k2", "Playing")):
            with self.subTest(button=button, text=text), self.assertRaises(InvalidReport):
                await submit(button, text)
        source["content"] += '<button id="k7">השהה</button>'
        with self.assertRaises(InvalidReport):
            await submit("#k2", "Paused")

    async def test_pinned_panel_distinguishes_one_unchecked_button_from_editable_inputs(self):
        runner = EngineeringRun(self.broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        scope = {"conversation": "e" * 32, "revision": "b" * 32}
        workspace = {"base": BASE, "files": [{"path": "index.html", "sha256": "a" * 64}],
                     "revision": scope["revision"], "verification": {"browser": {
                         "server": "static", "entry": ".", "actions": [
                             {"type": "expect_text_exact", "selector": "#out", "text": "private opening"},
                             {"type": "click_expect_change", "selector": "#old", "result_selector": "#out",
                              "text": "private result"}]}}}
        markup = ('<button id="next">דילוג</button><button id="old">Go</button>'
                  '<output id="out">untrusted result</output><script>init()</script>')
        goal = 'Add a button labeled "דילוג" to skip a frame. Keep all previous behavior.'
        proposal = {"design": "Check the new action", "browser": {"actions": [
            ["click_expect_change", "#next", "#out", "Skipped"]]}}

        async def submit(extra="", pinned=True):
            source = {"path": "index.html", "content": markup + extra}
            with (patch("orchestration.engineering.develop", AsyncMock(return_value=[source])),
                  patch.object(runner, "_fits", return_value=True),
                  patch.object(runner, "_model", side_effect=lambda *a, **k: k["validate"](
                      Design.model_validate(proposal).model_dump())) as model):
                result = await runner._work(
                    EngineeringPlan(adaptive=True).nodes[1], goal, workspace,
                    scope if pinned else dict(scope, revision="c" * 32), "home", "run", RunBudget(24000),
                    lambda *args: None, context=[], replies=None, memory=None, state=None, persist=None)
                return result["contract"], model.await_args

        contract, call = await submit()
        self.assertTrue(contract["replay_previous_browser"])
        self.assertEqual(contract["browser"]["actions"][0],
                         {"type": "expect_text_exact", "selector": "#next", "text": "דילוג"})
        self.assertEqual(call.args[2]["button_captions"], {"#next": "דילוג"})
        self.assertFalse(call.kwargs["scenario_retry"])
        self.assertNotIn("private", json.dumps(call.args[2]))
        self.assertNotIn("untrusted result", json.dumps(call.args[2]))
        schema = json.dumps(call.kwargs["response_schema"])
        self.assertNotIn('"fill"', schema)
        self.assertNotIn('"type_text"', schema)
        for extra in ('<button id="next">Another</button>', '<button id="other">More</button>',
                      '<input id="field">', '<div id="out">Shadow</div>'):
            with self.subTest(extra=extra), self.assertRaises(InvalidReport):
                await submit(extra)
        with self.assertRaises(InvalidReport):
            await submit(pinned=False)

    async def test_initial_draft_checks_bind_user_captions_but_keep_outcomes_independent(self):
        runner = EngineeringRun(self.broker, SimpleNamespace(uses_ollama=True), AgentRegistry.load())
        goal = 'בנה אתר לתור המתנה. כפתור ״הבא״ מקדם את התור. לחצן ״חזרה״ חוזר לאחור.'
        markup = ('<button id="n5">חזרה</button><output id="now">private answer</output>'
                  '<button id="d2">הבא</button><button id="h3">Unrequested</button>'
                  '<button id="b4">Discard</button>')
        source = {"path": "index.html", "content": markup}
        proposal = {"design": "Step both ways", "browser": {"actions": [
            ["click_expect_change", "#d2", "#now", "2"], ["click_expect_change", "#n5", "#now", "1"]]}}
        unrelated = [{"role": "user", "content": 'In another project the button "Discard" clears the page.'}]

        async def check():
            with (patch("orchestration.engineering.develop", AsyncMock(return_value=[source])),
                  patch.object(runner, "_fits", return_value=True),
                  patch.object(runner, "_model", side_effect=lambda *a, **k: k["validate"](
                      Design.model_validate(proposal).model_dump())) as model):
                result = await runner._work(EngineeringPlan(adaptive=True).nodes[1], goal,
                                            {"base": BASE, "files": []}, SCOPE, "home", "run", RunBudget(24000),
                                            lambda *_: None, context=unrelated, replies=None, memory=None, state=None,
                                            persist=None)
                return result["contract"]["browser"]["actions"], model.await_args.args[2]

        actions, data = await check()
        self.assertEqual(data["button_captions"], {"#n5": "חזרה", "#d2": "הבא"})
        for text in ("private answer", "Unrequested"):
            self.assertNotIn(text, json.dumps(data))
        self.assertEqual([(a["type"], a["selector"], a["text"]) for a in actions], [
            ("expect_text_exact", "#d2", "הבא"), ("click_expect_change", "#d2", "2"),
            ("expect_text_exact", "#n5", "חזרה"), ("click_expect_change", "#n5", "1")])
        for bad in (markup.replace("הבא", "Next"), markup + '<button id="j1">חזרה</button>',
                    markup.replace('id="n5"', 'id="d2"')):
            source["content"] = bad
            with self.subTest(markup=bad), self.assertRaises(InvalidReport):
                await check()
        # Embedded code makes the HTML ineligible as a source of captions.
        # Only a previously assigned ID has an independent expected label.
        source["content"] = markup + "<script>render()</script>"
        with self.assertRaises(InvalidReport):
            await check()
        proposal["browser"]["actions"][0][1] = "#control-1"
        proposal["browser"]["actions"][1][1] = "#control-2"
        with self.assertRaises(InvalidReport):
            await check()
        source["content"] = source["content"].replace("d2", "control-1").replace("n5", "control-2")
        actions, data = await check()
        self.assertEqual(data["button_captions"], {"#control-1": "הבא", "#control-2": "חזרה"})
        self.assertEqual([(a["selector"], a["text"]) for a in actions if a["type"] == "expect_text_exact"],
                         [("#control-1", "הבא"), ("#control-2", "חזרה")])
        source["content"] += '<p id="control-1"></p>'
        with self.assertRaises(InvalidReport):
            await check()

    async def test_small_retained_source_finishes_its_read_before_the_next_decision(self):
        await self._finish_source("// " + "x" * 1060 + "\nlet value = 1;")

    async def test_complete_a_larger_source_with_multibyte_characters_before_trying_a_patch(self):
        await self._finish_source("// " + "א" * 1050 + "t" * 1450 + "\nlet value = 1;")

    async def _finish_source(self, content):
        workspace = {"base": BASE, "files": [{"path": "a.js", "sha256": digest(content.encode()),
                                             "bytes": len(content.encode())}]}

        async def paged(project, op, args):
            row = await self.probe(project, op, args)
            if row["action"] == "read":
                read = args["action"]
                row.update(source_excerpt("a.js", content, read["offset"], read["limit"]))
            return row

        self.broker.call.side_effect = paged
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        runner._fits = lambda *args: True
        runner._model = AsyncMock(return_value={"steps": []})
        choices = [{"action": "read", "path": "a.js"},
                   {"action": "patch", "path": "a.js", "old": "value = 1", "new": "value = 2"},
                   {"action": "submit"}]
        runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(row), model="fixture")
                                                 for row in choices])
        await runner._work(EngineeringPlan().nodes[1], "Revise the value", workspace, SCOPE, "home", "run",
                           RunBudget(24000), lambda *args: None, context=[], replies=None,
                           memory=None, state=None, persist=None)
        data = json.loads(runner._generate.await_args_list[1].args[2])
        self.assertEqual(data["observation"]["content"], content)
        self.assertNotIn("current_source", data)
        self.assertEqual([row["action"].get("offset") for row in self.calls], [0, 1000, None])
        self.assertEqual(self.calls[1]["action"]["limit"], len(content[1000:].encode()))

    async def test_anchor_recovery_sends_one_verified_source_and_omits_unrelated_bodies(self):
        original, other = "let score = 12;", "let unrelated = 42;"
        files = [dict(path=name, bytes=len(body), sha256=digest(body.encode()), excerpt=body)
                 for name, body in (("score.js", original), ("other.js", other))]
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        runner._fits = lambda *args: True
        runner._advice = AsyncMock(return_value=[])
        runner._model = AsyncMock(return_value={"steps": []})
        choices = [{"action": "patch", "path": "score.js", "old": "absent", "new": "14"},
                   {"action": "write", "path": "score.js", "content": "let score = 14;"}, {"action": "submit"}]
        runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(row), model="fixture")
                                                  for row in choices])
        await runner._work(EngineeringPlan().nodes[1], "Update the score", {"base": BASE, "files": files},
                           SCOPE, "home", "run", RunBudget(24000), lambda *args: None,
                           context=[], replies=None, memory=None, state=None, persist=None)
        correction = runner._generate.await_args_list[1].args[2]
        self.assertEqual(correction.count(original), 1)
        self.assertNotIn(other, correction)
        self.assertEqual([call["action"]["name"] for call in self.calls], ["inspect"])

    async def test_inspection_after_rollback_can_patch_from_the_restored_window(self):
        before, edit = "// notes\n" * 460, "row.hidden = hasItems;"
        source = before + edit + "\n" + "// footer\n" * 150
        previous = [{"path": "display.js", "content": source, "expected_sha256": None},
                    {"path": "index.html", "content": '<script src="display.js"></script>', "expected_sha256": None}]
        diagnosis = {"rolled_back": {"changes": [{"path": "display.js", "offset": len(before),
                                                   "rejected_excerpt": "row.hidden = true;"}]},
                     "candidate_recovery": {"strategy": "inspect_and_repair", "reason": "repeated_failure"},
                     "browser": {"error": "browser_assertion_failed"},
                     "failed_actions": [{"action": {"type": "expect_text", "selector": "#list", "text": "New"}}]}
        contract = {"browser": {"server": "static", "entry": ".", "actions": []},
                    "source_files": ["display.js"]}
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        runner._fits = lambda *args, **kwargs: True
        change = {"action": "patch", "path": "display.js", "old": edit, "new": "row.hidden = !hasItems;"}
        runner._generate = AsyncMock(return_value=SimpleNamespace(text=json.dumps(change), model="fixture"))
        result = await runner._work(EngineeringPlan().nodes[2], "Display the list", {"base": BASE, "files": []},
                                    SCOPE, "home", "run", RunBudget(24000), lambda *args: None, context=[],
                                    replies=None, memory=None, state=None, persist=None, contract=contract,
                                    previous=previous, failure=json.dumps(diagnosis), initial={"action": "inspect"})
        runner._generate.assert_awaited_once()
        data = json.loads(runner._generate.await_args.args[2])
        self.assertIn(edit, data["source_windows"]["display.js"])
        self.assertEqual(data["failure_evidence"], diagnosis)
        self.assertEqual(result["edits"][0]["content"], source.replace(edit, change["new"]))
        self.assertEqual(result["edits"][1], previous[1])
        self.assertEqual([row["action"]["name"] for row in self.calls], ["inspect", "inspect"])

    async def test_constrained_repair_keeps_user_requirements_and_one_complete_relevant_file(self):
        target = "def display(x):\n    return str(x)\n" + "# notes\n" * 310
        previous = [{"path": path, "content": content, "expected_sha256": None}
                    for path, content in (("helper.py", "tag = 1"), ("run.py", target))]
        diagnosis = {"rolled_back": {"changes": [{"path": "run.py"}]},
                     "candidate_recovery": {"strategy": "inspect_and_repair", "reason": "repeated_failure"}}
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        runner._fits = lambda step, system, data, *args: len(data.get("current_source", {})) <= 1
        edit = {"action": "patch", "path": "run.py", "old": "str(x)", "new": "str(x).upper()"}
        runner._generate = AsyncMock(return_value=SimpleNamespace(text=json.dumps(edit), model="fixture"))
        goal = "Fix the output"
        contract = {"cli": {"entry": "run.py", "runtime": "python", "stdout_contains": "ABC"}}
        result = await runner._work(EngineeringPlan().nodes[2], goal, {"base": BASE, "files": []},
                                    SCOPE, "home", "run", RunBudget(24000), lambda *args: None,
                                    context=[{"role": "user", "content": "Keep the spaces."}],
                                    replies=None, memory=None, state=None, persist=None, contract=contract,
                                    previous=previous, failure=json.dumps(diagnosis))
        _, system, payload = runner._generate.await_args.args[:3]
        self.assertIn("failed the same check", system)
        data = json.loads(payload)
        self.assertEqual(data["requirements"], goal)
        self.assertEqual(data["earlier_user_turns"], ["Keep the spaces."])
        self.assertEqual(data["current_source"], {"run.py": target})
        self.assertEqual(data["frozen_checks"], contract["cli"])
        self.assertEqual(result["edits"][0], previous[0])
        self.assertEqual(result["edits"][1]["content"], target.replace("str(x)", "str(x).upper()"))

        # A deferred submission is still the same repair. The diagnostic
        # belongs to the failed bytes, not the draft just staged.
        runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(choice), model="fixture")
            for choice in (dict(edit, **{"continue": True}), {"action": "submit"})])
        staged = await runner._work(EngineeringPlan().nodes[2], goal, {"base": BASE, "files": []},
                                    SCOPE, "home", "run", RunBudget(24000), lambda *_: None,
                                    context=[], replies=None, memory=None, state=None, persist=None,
                                    contract=contract, previous=previous, failure=json.dumps({"error": "output"}))
        first, second = [json.loads(call.args[2]) for call in runner._generate.await_args_list]
        self.assertEqual(second["current_source"], {"run.py": result["edits"][1]["content"]})
        self.assertEqual(second["frozen_checks"], contract["cli"])
        self.assertEqual(first["failure_evidence"], second["failure_evidence"])
        self.assertNotIn("unverified_edits", first)
        self.assertEqual(second["unverified_edits"], ["run.py"])
        self.assertIn("Repair it before submitting", runner._generate.await_args_list[0].args[1])
        self.assertNotIn("Repair it before submitting", runner._generate.await_args_list[1].args[1])
        self.assertEqual(staged["edits"], result["edits"])

    async def test_rejected_inspection_edit_leaves_no_coverage_for_a_different_decision(self):
        original = "export const size = 12;"
        workspace = {"base": BASE, "files": [{"path": "unit.js", "sha256": digest(original.encode())}]}
        patch = {"action": "patch", "path": "unit.js"}
        replace = {"action": "write", "path": "unit.js", "content": "export const size = 16;"}
        for rejected in (patch, dict(patch, old="absent", new="replacement")):
            with self.subTest(rejected=rejected):
                self.records.clear()
                with self.assertRaisesRegex(InvalidReport, "read_entire_file_before_edit"):
                    await self.work(InspectedEdit(rejected, original), replace, replace, workspace=workspace)
                self.assertTrue(all(not s["read"] for s in self.records))
                self.assertEqual(self.calls, [])
        with self.assertRaisesRegex(ExecutionError, "does not match"):
            await self.work(InspectedEdit(replace, "stale"), workspace=workspace)

    async def test_rewrites_without_a_probe_advance_to_check_design_only_for_an_idle_draft(self):
        for mode in ("repeat", "continue", "probe", "other_source", "repair"):
            with self.subTest(mode=mode):
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args: True
                runner._model = AsyncMock(return_value={"steps": []})
                edits = [dict(action="write", path="export.py", content=f"print({i})") for i in range(3)]
                if mode == "continue":
                    edits[-1]["continue"] = True
                if mode == "probe":
                    edits.insert(1, {"action": "lint"})
                if mode == "other_source":
                    edits[1]["path"] = "stats.py"
                follow = [] if mode == "repeat" else [{"action": "submit"}]
                runner._generate = AsyncMock(side_effect=[
                    SimpleNamespace(text=json.dumps(row), model="fixture") for row in edits + follow])
                events = []
                result = await runner._work(
                    EngineeringPlan().nodes[1], "Build a local export CLI", {"base": BASE, "files": []},
                    SCOPE, "home", "run", RunBudget(24000), lambda _, e: events.append(e), context=[],
                    replies=None, memory=None, state=None, persist=None,
                    **({"failure": json.dumps({"error": "failed"})} if mode == "repair" else {}))
                self.assertEqual(result["edits"][0]["content"], "print(2)")
                self.assertEqual(sum(e.get("reason") == "verify_revised_draft" for e in events), int(mode == "repeat"))
                self.assertEqual(runner._generate.await_count, len(edits + follow))
                runner._model.assert_awaited_once()

    async def test_budget_reserves_checks_after_full_draft_reread_but_not_partial_evidence(self):
        source = 'print("sample")'
        for complete in (True, False):
            with self.subTest(complete=complete):
                budget = RunBudget(24000, timeout_seconds=60)
                budget.limit_calls(5)
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args: True
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                decisions = iter([{"action": "write", "path": "report.py", "content": source},
                                  {"action": "read", "path": "report.py"}, {"action": "submit"}])

                async def decide(*args, **kwargs):
                    budget.calls += 1
                    return SimpleNamespace(text=json.dumps(next(decisions)), model="fixture")

                async def observe(project, op, args):
                    result = await self.probe(project, op, args)
                    if result["action"] == "read":
                        result.update(path="report.py", offset=0, content=source if complete else source[:4],
                                      next_offset=None if complete else 4)
                    return result

                self.broker.call.side_effect = observe
                runner._generate = decide
                await runner._work(EngineeringPlan().nodes[1], "Produce a short report", {"base": BASE, "files": []},
                                   SCOPE, "home", "run", budget, lambda *args: None, context=[], replies=None,
                                   memory=None, state=None, persist=None)
                self.assertEqual(budget.calls, 2 if complete else 3)
                runner._model.assert_awaited_once()

    async def test_low_call_reserve_recognizes_a_verified_multi_window_draft(self):
        source = "<main>" + "אב" * 2200 + "</main>"
        path = "index.html"
        read = {"action": "read", "path": path, "limit": 2400}
        for mode in ("complete", "gap", "stale", "partial", "continue", "ample"):
            with self.subTest(mode=mode):
                budget = RunBudget(30000)
                budget.limit_calls(9 if mode == "ample" else 6)
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args: True
                runner._model = AsyncMock(return_value={"steps": []})
                write = {"action": "write", "path": path, "content": source, "continue": mode == "continue"}
                tail = dict(read, offset=2401 if mode == "gap" else 2400, limit=99 if mode == "partial" else 2400)
                choices = iter([write, read, tail, {"action": "submit"}])

                async def decide(*args, **kwargs):
                    budget.calls += 1
                    return SimpleNamespace(text=json.dumps(next(choices)), model="fixture")

                async def observe(project, op, args):
                    result = await self.probe(project, op, args)
                    if result["action"] == "read":
                        action = args["action"]
                        result.update(source_excerpt(path, source, action["offset"], action["limit"]))
                        if mode == "stale" and action["offset"]:
                            result["sha256"] = "a" * 64
                    return result

                self.broker.call.side_effect = observe
                runner._generate = decide
                candidate = await runner._work(
                    EngineeringPlan().nodes[1], "Create a static page", {"base": BASE, "files": []},
                    SCOPE, "home", "run", budget, lambda *args: None, context=[], replies=None,
                    memory=None, state=None, persist=None)
                self.assertEqual(budget.calls, 3 if mode == "complete" else 4)
                self.assertEqual(candidate["edits"][0]["content"], source)
                runner._model.assert_awaited_once()

    async def test_long_authored_file_keeps_broker_coverage_without_repeating_model_calls(self):
        path = "index.html"
        source = "<main>" + "אa" * 6400 + "</main>"
        read = {"action": "read", "path": path}
        for mode in ("sequential", "stale", "continue", "probe", "gap"):
            with self.subTest(mode=mode):
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args: True
                runner._model = AsyncMock(return_value={"steps": []})
                write = {"action": "write", "path": path, "content": source, "continue": mode == "continue"}
                first = dict(read, offset=3 if mode == "gap" else 0, limit=32 if mode == "probe" else 4000)
                choices = [write, first, read if mode == "sequential" else {"action": "submit"}]
                runner._generate = AsyncMock(side_effect=[
                    SimpleNamespace(text=json.dumps(action), model="fixture") for action in choices])
                offsets = []

                async def observe(project, op, args):
                    result = await self.probe(project, op, args)
                    if result["action"] == "read":
                        action = args["action"]
                        offsets.append(action["offset"])
                        result.update(source_excerpt(path, source, action["offset"], action["limit"]))
                        if mode == "stale":
                            result["sha256"] = "a" * 64
                    return result

                self.broker.call.side_effect = observe
                events = []
                candidate = await runner._work(
                    EngineeringPlan().nodes[1], "Build a static website", {"base": BASE, "files": []},
                    SCOPE, "home", "run", RunBudget(75000), lambda _, row: events.append(row),
                    context=[], replies=None, memory=None, state=None, persist=None)
                self.assertEqual(offsets, [0, 4000, 8000, 12000] if mode == "sequential" else [first["offset"]])
                self.assertEqual(runner._generate.await_count, 3)
                self.assertEqual(candidate["edits"][0]["content"], source)
                self.assertEqual(any(row.get("reason") == "verify_inspected_draft" for row in events),
                                 mode == "sequential")
                runner._model.assert_awaited_once()

    async def test_oversized_page_of_unfinished_draft_is_bounded_without_submitting(self):
        path = "index.html"
        source = "<main>" + "אb" * 4800 + "</main>"
        read = {"action": "read", "path": path}
        for mode in ("valid", "stale", "gap"):
            with self.subTest(mode=mode):
                self.calls.clear()
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args: True
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                large = dict(read, offset=4001 if mode == "gap" else 4000, limit=10000)
                finish = {"action": "submit"} if mode == "valid" else large
                choices = [{"action": "write", "path": path, "content": source, "continue": True},
                           read, large, finish]
                runner._generate = AsyncMock(side_effect=[
                    SimpleNamespace(text=json.dumps(action), model="fixture") for action in choices])

                async def observe(project, op, args):
                    result = await self.probe(project, op, args)
                    action = args["action"]
                    if action["name"] == "read":
                        result.update(source_excerpt(path, source, action["offset"], action["limit"]))
                        if mode == "stale":
                            result["sha256"] = "a" * 64
                    return result

                self.broker.call.side_effect = observe
                events = []
                call = runner._work(
                    EngineeringPlan().nodes[1], "Build a static website", {"base": BASE, "files": []},
                    SCOPE, "home", "run", RunBudget(75000), lambda _, row: events.append(row),
                    context=[], replies=None, memory=None, state=None, persist=None)
                if mode == "valid":
                    candidate = await call
                    self.assertEqual(candidate["edits"][0]["content"], source)
                    runner._model.assert_awaited_once()
                else:
                    with self.assertRaisesRegex(InvalidReport, "invalid_read_range"):
                        await call
                    runner._model.assert_not_awaited()
                self.assertEqual(runner._generate.await_count, 4)
                self.assertEqual(sum(row.get("reason") == "bound_observed_read" for row in events),
                                 int(mode == "valid"))
                self.assertEqual([(r["action"]["offset"], r["action"]["limit"]) for r in self.calls
                                  if r["action"]["name"] == "read"],
                                 [(0, 4000), (4000, 4000)] if mode == "valid" else [(0, 4000)])
                self.assertEqual(sum(r["action"]["name"] == "inspect" for r in self.calls), 1)

    async def test_invalid_optional_reread_can_only_hand_a_fully_observed_page_to_check_design(self):
        path = "index.html"
        source = "<main>" + "אב" * 2200 + "</main>"
        read = dict(action="read", path=path, limit=2400)
        for mode in ("complete", "gap", "digest", "missing", "continue", "other"):
            with self.subTest(mode=mode):
                self.calls.clear()
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args: True
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                goal = "Build a static website." + (" Use terrain.js." if mode == "missing" else "")
                write = {"action": "write", "path": path, "content": source, "continue": mode == "continue"}
                tail = dict(read, offset=2401 if mode == "gap" else 2400)
                bad = dict(read, limit=8000) if mode != "other" else dict(read, path="absent.js")
                runner._generate = AsyncMock(side_effect=[
                    SimpleNamespace(text=json.dumps(row), model="fixture") for row in (write, read, tail, bad, bad)])

                async def observe(project, op, args):
                    result = await self.probe(project, op, args)
                    cmd = args["action"]
                    if cmd["name"] == "read":
                        result.update(source_excerpt(path, source, cmd["offset"], cmd["limit"]))
                        if mode == "digest" and cmd["offset"]:
                            result["sha256"] = "b" * 64
                    return result

                self.broker.call.side_effect = observe
                call = runner._work(EngineeringPlan().nodes[1], goal, {"base": BASE, "files": []},
                                    SCOPE, "home", "run", RunBudget(30000), lambda *_: None,
                                    context=[], replies=None, memory=None, state=None, persist=None)
                if mode == "complete":
                    candidate = await call
                    self.assertEqual(candidate["edits"][0]["content"], source)
                    self.assertEqual(runner._generate.await_count, 4)
                    runner._model.assert_awaited_once()
                else:
                    with self.assertRaises(InvalidReport):
                        await call
                    runner._model.assert_not_awaited()
                self.assertEqual([r["action"]["limit"] for r in self.calls if r["action"]["name"] == "read"],
                                 [2400, 2400])

    async def test_low_call_reserve_can_check_two_written_files_after_one_full_read(self):
        from execution.web_builds import REACT
        app, badge = "src/App.tsx", "src/Badge.tsx"
        sources = {app: 'import Badge from "./Badge"; export default function App(){return <Badge/>}',
                   badge: 'export default function Badge(){return <p>Open</p>}'}
        workspace = {"base": BASE, "files": [], "selected_web_build": REACT.profile}
        for more in (False, True):
            with self.subTest(more=more):
                self.calls.clear()
                budget = RunBudget(24000)
                budget.limit_calls(6)
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args: True
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                actions = [{"action": "write", "path": p, "content": v} for p, v in sources.items()]
                if more:
                    actions[-1]["continue"] = True
                actions.extend([{"action": "read", "path": app}, {"action": "submit"}])

                async def decide(*args, **kwargs):
                    action = actions[budget.calls]
                    budget.calls += 1
                    return SimpleNamespace(text=json.dumps(action), model="fixture")

                async def observe(project, op, args):
                    row = await self.probe(project, op, args)
                    if row["action"] == "read":
                        self.assertEqual(args["action"]["path"], app)
                        row.update(path=app, offset=0, content=sources[app], next_offset=None)
                    return row

                runner._generate = decide
                self.broker.call.side_effect = observe
                events = []
                result = await runner._work(EngineeringPlan().nodes[1],
                    "Create a React app. Put components in separate files.", workspace, SCOPE, "home", "run",
                    budget, lambda _, detail: events.append(detail), context=[], replies=None,
                    memory=None, state=None, persist=None)
                self.assertEqual(budget.calls, 4 if more else 3)
                self.assertEqual([r["action"]["name"] for r in self.calls], ["inspect", "inspect", "read"])
                self.assertFalse(any(x.get("reason") == "verify_inspected_draft" for x in events))
                self.assertEqual({e["path"]: e["content"] for e in result["edits"] if e["path"] in sources},
                                 sources)
                runner._model.assert_awaited_once()

    async def test_repeated_starter_probe_exposes_only_authored_source_within_reserve(self):
        from execution.web_builds import REACT

        for scenario in ("complete", "partial", "continue", "missing", "low", "stalled"):
            with self.subTest(scenario=scenario):
                self.calls.clear()
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args: True
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                main, bootstrap = "src/App.tsx", "src/main.tsx"
                code = 'export default function Pane(){return <h2>Day</h2>}'
                if scenario == "missing":
                    code = 'import Pane from "./Pane"; export default Pane'
                immutable = REACT.starter()[bootstrap].decode()
                put = {"action": "write", "path": main, "content": code, "continue": scenario == "continue"}
                read = {"action": "read", "path": bootstrap}
                actions = [put, read, read, read if scenario == "stalled" else {"action": "submit"}]
                runner._generate = AsyncMock(side_effect=[
                    SimpleNamespace(text=json.dumps(action), model="fixture") for action in actions])

                async def observe(project, op, args):
                    row = await self.probe(project, op, args)
                    if row["action"] == "read":
                        end = 24 if scenario == "partial" else None
                        row.update(path=bootstrap, content=immutable[:end], offset=0, next_offset=end)
                    return row

                self.broker.call.side_effect = observe
                events = []
                result = runner._work(
                    EngineeringPlan().nodes[1], "Build a React app.",
                    {"base": BASE, "files": [], "selected_web_build": REACT.profile}, SCOPE, "home", "run",
                    RunBudget(5000 if scenario == "low" else 24000), lambda _, detail: events.append(detail),
                    context=[], replies=None, memory=None, state=None, persist=None)
                if scenario == "stalled":
                    with self.assertRaises(ExecutionError) as stalled:
                        await result
                    self.assertEqual(stalled.exception.code, "stalled")
                else:
                    self.assertEqual(next(e["content"] for e in (await result)["edits"] if e["path"] == main), code)
                self.assertEqual([r["action"]["name"] for r in self.calls], ["inspect", "read"])
                self.assertEqual(runner._generate.await_count, 4)
                first, retry = [json.loads(c.args[2]) for c in runner._generate.await_args_list[-2:]]
                # An unresolved import already supplies its own targeted evidence before a stall.
                if scenario == "missing":
                    self.assertEqual(first["current_source"], {main: code})
                else:
                    self.assertNotIn("current_source", first)
                self.assertEqual(retry["feedback"], "repeated_action")
                self.assertEqual(retry["observation"], first["observation"])
                self.assertNotIn("verified", retry)
                if scenario == "low":
                    self.assertNotIn("current_source", retry)
                else:
                    self.assertEqual(retry["current_source"], {main: code})
                    self.assertIn("not dispatched", retry["next"])
                    self.assertEqual("submit" in retry["next"], scenario not in ("continue", "missing"))
                    if scenario == "missing":
                        self.assertEqual(retry["unresolved_local_imports"], {main: ["./Pane"]})
                    if scenario == "partial":
                        self.assertIn("next_offset", retry["next"])
                self.assertFalse(any(x.get("reason") == "verify_inspected_draft" for x in events))

    async def test_fresh_page_repeated_reads_use_current_broker_windows_before_check_design(self):
        plan = EngineeringPlan(adaptive=True)
        page = ('<link rel="stylesheet" href="sea.css"><h1 id="month">September</h1>'
                """<button id="next" onclick="document.querySelector('#month').textContent='October'">Advance</button>""")
        style = "/* גוון */ h1 { color: #024; }"
        show = {"action": "write", "path": "index.html", "content": page}
        theme = {"action": "write", "path": "sea.css", "content": style}
        read = {"action": "read", "path": "index.html"}
        inspect = {"action": "read", "path": "sea.css", "limit": 18}
        opening = ["expect_text_exact", "#month", "September"]
        check = {"design": "Confirm the month", "source_files": ["index.html", "sea.css"],
                 "browser": {"server": "static", "entry": ".", "actions": [opening,
                     ["expect_text_exact", "#next", "Advance"], ["click_expect_change", "#next", "#month", "October"]]}}
        incomplete = dict(check, browser=dict(check["browser"], actions=[opening]))
        for mode in ("paged", "sibling", "full", "observed", "overlap", "oversized"):
            with self.subTest(mode=mode), TemporaryDirectory() as root:
                sandbox = SimpleNamespace(image="sha256:" + "e" * 64, run=Mock())
                broker = Broker(Path(root), sandbox, None)
                reads, events = [], []

                async def call(project, operation, arguments):
                    result = broker.dispatch(project, operation, arguments)
                    if result.get("action") == "read":
                        reads.append((result["path"], result["offset"]))
                    return result

                runner = EngineeringRun(SimpleNamespace(call=call), SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args, **kwargs: True
                runner._advice = AsyncMock(return_value=[])
                narrow = dict(inspect, limit=14)
                review = {"paged": [inspect] * 3, "sibling": [read, read],
                          "observed": [dict(inspect, limit=7), inspect, inspect, inspect],
                          "overlap": [narrow, inspect, narrow, narrow],
                          "oversized": [inspect, dict(inspect, limit=8000), inspect],
                          "full": [dict(inspect, limit=1000)] * 2}[mode]
                designs = iter([incomplete, check])
                decisions = iter([show, read, theme, read, *review, review[-1]])

                async def reply(step, *args, **kwargs):
                    row = next(designs if step.id == "design" else decisions)
                    if mode == "oversized" and step.id != "design" and row == inspect and reads[-1] == ("sea.css", 0):
                        row = dict(inspect, limit=8000)
                    return SimpleNamespace(text=json.dumps(row), model="fixture", output_tokens=32)

                runner._generate = AsyncMock(side_effect=reply)
                goal = "Build an interactive calendar website with an Advance button. Show October when I click it."
                if mode in ("observed", "overlap"):
                    goal = "Make a calendar for our club. The Advance button should take us from September to October."
                args = dict(plan=plan, goal=goal,
                            context=[], budget=RunBudget(30000), project="home", run_id="run",
                            emit=lambda _, detail: events.append(detail), conversation=SCOPE["conversation"], intent="build")
                first = await runner.execute_step(plan.nodes[0], prior={}, **args)
                self.assertTrue(first["adaptive"])
                self.assertIn("browser_effect_missing", [e.get("category") for e in events])
                result = await runner.execute_step(plan.nodes[1], prior={"design": first}, **args)
                # The first read belongs to an older draft and cannot cover this revision.
                extra = {"paged": [18], "observed": [0, 18], "overlap": [0, 18], "oversized": [18]}.get(mode, [])
                self.assertEqual(reads, [("index.html", 0), ("index.html", 0), ("sea.css", 0)]
                                 + [("sea.css", offset) for offset in extra])
                reasons = [e.get("reason") for e in events]
                self.assertEqual(reasons.count("verify_inspected_draft"), 1)
                self.assertEqual(reasons.count("inspect_next_source"), int(mode == "sibling"))
                self.assertEqual(reasons.count("continue_observed_read"), int(18 in extra and mode != "oversized"))
                self.assertEqual(reasons.count("bound_observed_read"), int(mode == "oversized"))
                self.assertEqual(runner._generate.await_count, 6 + len(review))
                self.assertEqual(set(result), {"edits", "contract"})
                self.assertEqual(result["contract"]["browser"]["actions"][-1]["type"], "click_expect_change")
                self.assertEqual({e["path"]: e["content"] for e in result["edits"]},
                                 {"index.html": page, "sea.css": style})
                sandbox.run.assert_not_called()

    async def test_pinned_static_revision_advances_duplicate_draft_reads_only_after_a_complete_edit(self):
        path = "index.html"
        parent = "<h1>Tools</h1>"
        body = parent + '<output id="value">12</output>'
        read = dict(action="read", path=path)
        write = dict(action="write", path=path, content=body)
        probe = dict(read, limit=15)
        scope = {"conversation": "e" * 32, "revision": "b" * 32}
        workspace = {"base": BASE, "files": [{"path": path, "sha256": digest(parent.encode()), "bytes": len(parent)}],
                     "revision": scope["revision"], "verification": {"browser": {
                         "server": "static", "entry": ".", "actions": [
                             {"type": "expect_text_exact", "selector": "h1", "text": "Tools"}]}}}

        async def observe(project, op, args):
            reply = await self.probe(project, op, args)
            action = args["action"]
            if action["name"] == "read":
                source = body if args["edits"] else parent
                reply.update(source_excerpt(path, source, action["offset"], action["limit"]))
            return reply

        self.broker.call.side_effect = observe
        for pinned in (False, True):
            self.calls.clear()
            runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
            runner._fits = lambda *args, **kwargs: True
            runner._advice = AsyncMock(return_value=[])
            runner._generate = AsyncMock(side_effect=[
                SimpleNamespace(text=json.dumps(item), model="fixture")
                for item in [read, write, *([probe] * 5)]])
            runner._model = AsyncMock(return_value={"steps": []})
            call = runner._work(EngineeringPlan(adaptive=True).nodes[1], "Add a reading to the page",
                                workspace, scope if pinned else dict(scope, revision="a" * 32),
                                "home", "run", RunBudget(24000), lambda *args: None,
                                context=[], replies=None, memory=None, state=None, persist=None)
            if pinned:
                candidate = await call
                self.assertEqual(candidate["edits"][0]["content"], body)
                runner._model.assert_awaited_once()
            else:
                with self.assertRaises(ExecutionError):
                    await call
                runner._model.assert_not_awaited()
            self.assertEqual([op["action"]["offset"] for op in self.calls if op["action"]["name"] == "read"],
                             [0, 0, 15, 30] if pinned else [0, 0])

    async def test_fresh_page_repeat_cannot_submit_incomplete_or_unbound_source(self):
        for mode in ("continue", "missing_asset", "missing_module", "component", "named", "mismatch",
                     "revision", "digest", "gap", "rewind", "cli", "service", "other", "existing"):
            with self.subTest(mode=mode):
                self.calls.clear()
                page = "<h1>Spring</h1>"
                if mode == "missing_asset":
                    page += '<link rel="stylesheet" href="absent.css">'
                if mode == "missing_module":
                    page += '<script type="module">import "./absent.js"</script>'
                goal = {
                    "component": "Build a website. Put components in separate files.",
                    "named": "Build a website. Use sea.css.",
                    "cli": "Write a CLI to export a website.",
                    "service": "Make a booking service with a backend.",
                    "other": "Make a calendar for our club.",
                }.get(mode, "Build a website.")
                path = "notes.md" if mode == "other" else "index.html"
                put = {"action": "write", "path": path, "content": page, "continue": mode == "continue"}
                read = {"action": "read", "path": path, "offset": int(mode == "gap")}
                if mode in ("cli", "service", "other"):
                    read["limit"] = 8

                async def observe(project, op, args):
                    row = await self.probe(project, op, args)
                    if row["action"] == "read":
                        cmd = args["action"]
                        row.update(source_excerpt(path, page, cmd["offset"], cmd["limit"]))
                        if mode == "mismatch":
                            row["content"] = page.replace("Spring", "Autumn")
                        if mode == "revision":
                            row["candidate_revision"] = "f" * 64
                        if mode == "digest":
                            row["sha256"] = digest(b"different bytes")
                    return row

                self.broker.call.side_effect = observe
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args, **kwargs: True
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                # After a shorter prefix, the earlier full read is no
                # longer an exact repeat of a request in current coverage.
                rewind = [dict(read, limit=5)] if mode == "rewind" else []
                runner._generate = AsyncMock(side_effect=[
                    SimpleNamespace(text=json.dumps(row), model="fixture") for row in (put, read, *rewind, read, read)])
                scope = {} if mode == "existing" else SCOPE
                with self.assertRaises(ExecutionError) as stalled:
                    await runner._work(EngineeringPlan().nodes[1], goal, {"base": BASE, "files": []},
                                       scope, "home", "run", RunBudget(24000), lambda *_: None,
                                       context=[], replies=None, memory=None, state=None, persist=None)
                self.assertEqual(stalled.exception.code, "stalled")
                self.assertEqual([row["action"]["name"] for row in self.calls],
                                 ["inspect", "read"] + ["read"] * len(rewind))
                runner._model.assert_not_awaited()

    async def test_duplicate_framework_read_can_inspect_another_authored_file_before_design(self):
        from execution.web_builds import REACT
        for scenario in ("complete", "unresolved", "continue", "partial", "changed", "different", "low"):
            with self.subTest(scenario=scenario):
                self.calls.clear()
                main, item, style = "src/App.tsx", "src/Row.tsx", "src/list.css"
                sources = {
                    main: 'import Row from "./Row"; import "./list.css"; export default () => <Row/>',
                    item: 'export default function Row(){return <p>Open</p>}',
                    style: 'p { line-height: 1.4; }',
                }
                if scenario == "unresolved":
                    sources[main] = 'import More from "./More";' + sources[main]
                actions = [{"action": "write", "path": p, "content": text} for p, text in sources.items()]
                if scenario == "continue":
                    actions[-1]["continue"] = True
                read = {"action": "read", "path": main}
                actions.append(read)
                if scenario == "changed":
                    actions.append({"action": "write", "path": style, "content": sources[style] + "\n"})
                actions.append(dict(read, limit=1200) if scenario == "different" else read)
                if scenario == "complete":
                    actions.extend([read, read])
                actions.append({"action": "submit"})
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args: True
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                runner._generate = AsyncMock(side_effect=[
                    SimpleNamespace(text=json.dumps(action), model="fixture") for action in actions])

                async def observe(project, op, args):
                    row = await self.probe(project, op, args)
                    if row["action"] == "read":
                        cmd = args["action"]
                        path = cmd["path"]
                        end = 8 if scenario == "partial" else None
                        row.update(path=path, content=sources[path][:end], offset=0, next_offset=end)
                    return row

                self.broker.call.side_effect = observe
                events = []
                result = await runner._work(
                    EngineeringPlan().nodes[1], "Create a React app with separate components.",
                    {"base": BASE, "files": [], "selected_web_build": REACT.profile}, SCOPE, "home", "run",
                    RunBudget(5000 if scenario == "low" else 24000),
                    lambda _, detail: events.append(detail), context=[], replies=None, memory=None, state=None,
                    persist=None,
                )
                paths = [row["action"]["path"] for row in self.calls if row["action"]["name"] == "read"]
                self.assertEqual(paths[0], main)
                self.assertEqual(paths.count(main), 2 if scenario in ("different", "changed") else 1)
                expected = scenario == "complete"
                self.assertEqual(set(paths[1:]) - {main}, {item, style} if expected else set())
                self.assertEqual(sum(x.get("reason") == "inspect_next_source" for x in events), 2 if expected else 0)
                self.assertEqual(sum(x.get("reason") == "verify_inspected_draft" for x in events), int(expected))
                self.assertEqual(runner._generate.await_count, len(actions) - int(expected))
                if expected:
                    self.assertEqual(len(paths), 3)
                    self.assertEqual({e["path"]: e["content"] for e in result["edits"] if e["path"] in sources},
                                     sources)

    async def test_full_framework_reinspection_goes_to_design_once_without_redispatch(self):
        from execution.web_builds import REACT
        app, badge = "src/App.tsx", "src/Badge.tsx"
        sources = {app: 'import Badge from "./Badge"; export default function App(){return <Badge/>}',
                   badge: 'export default function Badge(){return <p>Open</p>}'}
        workspace = {"base": BASE, "files": [], "selected_web_build": REACT.profile}
        for scenario in ("complete", "paged", "partial", "gap", "overlap", "mismatch", "edited", "missing_read",
                         "continue", "different_range", "failed_probe"):
            with self.subTest(scenario=scenario):
                self.calls.clear()
                edits = [{"action": "write", "path": p, "content": s} for p, s in sources.items()]
                if scenario == "continue":
                    edits[-1]["continue"] = True
                paged = scenario in {"paged", "gap", "overlap", "mismatch"}
                actions = edits + [{"action": "read", "path": app, "limit": 4 if paged else 1000}]
                if paged:
                    offset = {"gap": 5, "overlap": 3}.get(scenario, 4)
                    actions.append({"action": "read", "path": app, "offset": offset})
                if scenario != "missing_read":
                    actions.append({"action": "read", "path": badge})
                if scenario == "failed_probe":
                    actions.append({"action": "typecheck"})
                if scenario == "edited":
                    actions.append({"action": "write", "path": badge, "content": sources[badge] + "\n"})
                again = {"action": "read", "path": app}
                if paged:
                    again["limit"] = 4
                if scenario == "different_range":
                    again["limit"] = 2000
                actions.extend([again, {"action": "submit"}])
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._fits = lambda *args: True
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                runner._generate = AsyncMock(side_effect=[
                    SimpleNamespace(text=json.dumps(action), model="fixture") for action in actions])

                async def observe(project, op, args):
                    row = await self.probe(project, op, args)
                    if row["action"] == "read":
                        path = args["action"]["path"]
                        offset = args["action"]["offset"]
                        end = 4 if (scenario == "partial" or paged) and path == app and offset == 0 else None
                        text = sources[path][offset:end]
                        if scenario == "mismatch" and offset:
                            text = "x" * len(text)
                        row.update(path=path, content=text, offset=offset, next_offset=end)
                    elif row["action"] == "typecheck":
                        row["ok"] = False
                    return row

                self.broker.call.side_effect = observe
                events = []
                result = await runner._work(EngineeringPlan().nodes[1],
                    "Create a React app. Put components in separate files.", workspace, SCOPE, "home", "run",
                    RunBudget(24000), lambda _, detail: events.append(detail), context=[], replies=None,
                    memory=None, state=None, persist=None)
                eligible = scenario in {"complete", "paged"}
                self.assertEqual(runner._generate.await_count, len(actions) - int(eligible))
                self.assertEqual(sum(x.get("reason") == "verify_inspected_draft" for x in events), int(eligible))
                self.assertEqual(sum(r["action"].get("path") == app for r in self.calls),
                                 2 if paged or scenario in {"different_range", "edited"} else 1)
                expected = sources | ({badge: sources[badge] + "\n"} if scenario == "edited" else {})
                self.assertEqual({e["path"]: e["content"] for e in result["edits"] if e["path"] in sources},
                                 expected)
                runner._model.assert_awaited_once()

    async def test_explicit_component_files_cannot_be_satisfied_by_the_locked_bootstrap(self):
        from execution.web_builds import REACT
        from orchestration.source_actions import separate_component_files
        for text in (
            "Split the logic into independent components.",
            "Use one file for all the components.",
            'Display "separate components in different files".',
            "Do not split components into multiple files.",
            "Use separate CSS files for styling.",
        ):
            self.assertFalse(separate_component_files(text))
        for goal in (
            "Build a React app. Store the components in separate files.",
            "Create a Vite site. Use different TSX files for the components.",
            "בנה אתר React. פצל את הרכיבים לקבצים נפרדים.",
        ):
            with self.subTest(goal=goal):
                self.assertTrue(separate_component_files(goal))
                workspace = {"base": BASE, "files": [], "selected_web_build": REACT.profile}
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                actions = iter([
                    {"action": "write", "path": "src/App.tsx", "content":
                        'import Help from "./Help"; export default function App(){return <Help />} '},
                    {"action": "submit"},
                    {"action": "write", "path": "src/Help.tsx",
                     "content": "export default function Help(){ return <p>Help</p> }"},
                    {"action": "submit"},
                ])
                payloads = []

                async def decide(_step, _instructions, payload, *_args, **_kwargs):
                    payloads.append(json.loads(payload))
                    return SimpleNamespace(text=json.dumps(next(actions)), model="fixture")

                runner._generate = decide
                result = await runner._work(
                    EngineeringPlan().nodes[1], goal, workspace, SCOPE, "home", "run", RunBudget(24000),
                    lambda *_: None, context=[], replies=None, memory=None, state=None, persist=None,
                )
                self.assertEqual(payloads[2]["feedback"], "missing_component_file")
                self.assertIn("component", payloads[2]["next"])
                self.assertEqual({e["path"] for e in result["edits"]} - REACT.starter().keys(),
                                 {"src/Help.tsx", "src/App.tsx"})
                runner._model.assert_awaited_once()

    async def test_revised_draft_preserves_verification_tokens_after_a_stalled_edit(self):
        source, first, revised = "let a = 0;", "let a = 1;", "let a = 2;"
        workspace = {"base": BASE, "files": [
            {"path": "main.js", "sha256": digest(source.encode()), "bytes": len(source), "excerpt": source},
        ]}
        for remaining, more, unread, expected_calls in (
            (8500, False, False, 3), (8500, True, False, 4), (8500, False, True, 4), (20000, False, False, 4),
        ):
            with self.subTest(remaining=remaining, more=more, unread=unread):
                project = workspace
                if unread:
                    extra = {"path": "other.js", "sha256": digest(b"let b = 1;")}
                    project = dict(workspace, files=[*workspace["files"], extra])
                budget = RunBudget(24000)
                budget.limit_calls(14)
                runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
                runner._advice = AsyncMock(return_value=[])
                runner._model = AsyncMock(return_value={"steps": []})
                put = {"action": "write", "path": "main.js", "content": first}
                edit = {**put, "content": revised, "continue": more}
                choices = iter([put, put, edit, {"action": "submit"}])

                async def decide(*args, **kwargs):
                    budget.calls += 1
                    if budget.calls == 3:
                        budget.input_tokens = budget.max_tokens - remaining
                    return SimpleNamespace(text=json.dumps(next(choices)), model="fixture")

                runner._generate = decide
                result = await runner._work(
                    EngineeringPlan().nodes[1], "Adjust a constant", project, SCOPE, "home", "run", budget,
                    lambda *_: None, context=[], replies=None, memory=None, state=None, persist=None,
                )
                self.assertEqual(budget.calls, expected_calls)
                self.assertEqual(result["edits"][0]["content"], revised)
                runner._model.assert_awaited_once()

    async def test_failed_and_repeated_probe_return_the_last_draft_for_a_different_action(self):
        async def probe(project, op, args):
            observation = await self.probe(project, op, args)
            if observation["action"] == "test":
                raise ExecutionError("checks_unavailable", "No test command")
            return observation

        self.broker.call.side_effect = probe
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        runner._advice = AsyncMock(return_value=[])
        runner._fits = lambda *_: True
        runner._model = AsyncMock(return_value={"steps": []})
        source = "def length(value): return len(value)"
        choices = [{"action": "write", "path": "sizes.py", "content": source}, {"action": "test"},
                   {"action": "test"}, {"action": "inspect"}, {"action": "submit"}]
        runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(row), model="fixture")
                                                  for row in choices])
        goal = "Create a helper that returns the length. Preserve the input."
        result = await runner._work(EngineeringPlan().nodes[1], goal, {"base": BASE, "files": []},
                                    SCOPE, "home", "run", RunBudget(24000), lambda *_: None,
                                    context=[], replies=None, memory=None, state=None, persist=None)
        steps = [json.loads(c.args[2]) for c in runner._generate.await_args_list]
        for decision in steps[2:4]:
            self.assertEqual(decision["requirements"], goal)
            self.assertEqual(decision["observation"]["error"], "checks_unavailable")
            self.assertEqual(decision["current_source"], {"sizes.py": source})
            self.assertIn("different", decision["next"])
        self.assertEqual(steps[3]["feedback"], "repeated_action")
        self.assertEqual([r["action"]["name"] for r in self.calls], ["inspect", "test", "inspect"])
        self.assertEqual(result["edits"][0]["content"], source)
        runner._model.assert_awaited_once()

    async def test_unchanged_proposal_asks_for_a_decision_without_repeating_the_file(self):
        initial = "export const subtotal = count => count"
        updated = initial + " * 2"
        workspace = {"base": BASE, "files": [
            {"path": "cost.js", "sha256": digest(initial.encode()), "bytes": len(initial), "excerpt": initial},
        ]}
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        runner._advice = AsyncMock(return_value=[])
        runner._fits = lambda *_: True
        runner._model = AsyncMock(return_value={"steps": []})
        choices = [{"action": "write", "path": "cost.js", "content": updated},
                   {"action": "patch", "path": "cost.js", "old": updated, "new": updated},
                   {"action": "submit"}]
        runner._generate = AsyncMock(side_effect=[SimpleNamespace(text=json.dumps(row), model="fixture")
                                                  for row in choices])
        await runner._work(EngineeringPlan().nodes[1], "Double the subtotal", workspace,
                           SCOPE, "home", "run", RunBudget(24000), lambda *_: None,
                           context=[], replies=None, memory=None, state=None, persist=None)
        first, repeated, decision = [json.loads(c.args[2]) for c in runner._generate.await_args_list]
        self.assertEqual(first["inspected_source"]["cost.js"], initial)
        self.assertEqual(repeated["current_source"]["cost.js"], updated)
        self.assertEqual(decision["feedback"], "unchanged_source")
        self.assertEqual(decision["draft"], ["cost.js"])
        self.assertNotIn(updated, json.dumps(decision))
        self.assertIn("submit", decision["next"])
        self.assertEqual(len(self.calls), 1)
        runner._model.assert_awaited_once()

    async def test_closed_inventory_moves_to_verification_only_after_last_confirmed_write(self):
        manifest = ["index.html", "theme.css"]
        first = {"action": "write", "path": manifest[0], "content": "<p>Draft</p>"}
        last = {"action": "write", "path": manifest[1], "content": "p {color: red}"}
        result = await self.work(first, last, manifest=manifest, required=manifest)
        self.assertEqual([row["path"] for row in result], manifest)
        self.assertEqual(self.records[-1]["action_engine"]["decisions"], 2)
        self.assertTrue(self.records[-1]["submitted"])
        self.assertEqual([row["action"]["name"] for row in self.calls], ["inspect", "inspect"])
        # A model can still probe or coordinate further edits before verification.
        revised = await self.work(first, {**last, "continue": True}, {"action": "lint"},
                                  {**first, "content": "<p>Complete</p>"}, manifest=manifest)
        self.assertEqual(revised[0]["content"], "<p>Complete</p>")
        self.assertEqual(self.calls[-2]["action"]["name"], "lint")
        self.broker.call.side_effect = ExecutionError("scope_denied", "No authority")
        with self.assertRaisesRegex(ExecutionError, "No authority"):
            await self.work(first, manifest=[first["path"]])
        self.assertFalse(self.records[-1]["submitted"])

    async def test_frozen_inventory_cannot_be_dropped_by_submitting_or_repairing(self):
        put = {"action": "write", "path": "entry.js", "content": "let x = 1"}
        submit = {"action": "submit"}
        with self.assertRaises(InvalidReport):
            await self.work(put, submit, submit, required=["entry.js", "helper.js"])
        with self.assertRaises(ExecutionError):
            await self.work(dict(put, path="second.js"), manifest=["entry.js"],
                            previous=[{"path": "entry.js", "content": "let x = 0"}])
        self.assertEqual(len(await self.work(
            {**put, "continue": True}, dict(put, path="helper.js"),
            contract={"source_files": ["entry.js", "helper.js"]}, failure="diagnostic",
            previous=[{"path": "entry.js", "content": "let x = 0"}],
        )), 2)
        repaired = await self.work(submit, put, contract={"source_files": ["entry.js"]},
                                   failure="original failed", previous=[{"path": "entry.js", "content": "let x = 0"}])
        self.assertEqual(repaired[0]["content"], "let x = 1")
        self.assertIn("repair_before_resubmitting", [row.get("reason") for _, row in self.events])

        # An auto-submitting patch must not bypass the same guard. Declining
        # the reversion keeps the in-progress edit intact for verification.
        retry = {"contract": {"source_files": ["entry.js"]}, "failure": "diagnostic",
                 "previous": [{"path": "entry.js", "content": "let x = 0"}]}
        undo = {"action": "patch", "path": "entry.js", "old": "1", "new": "0"}
        before = len(self.calls)
        result = await self.work({**put, "continue": True}, undo, **retry)
        self.assertEqual(result, repaired)
        self.assertIn("verify_staged_repair", [row.get("reason") for _, row in self.events])
        self.assertEqual(len(self.calls), before + 1)
        # A deliberate intermediate undo to try a different fix remains legal.
        again = await self.work({**put, "continue": True}, {**undo, "continue": True},
                                dict(put, content="let x = -1"), **retry)
        self.assertEqual(again[0]["content"], "let x = -1")
        self.assertEqual(len(self.calls), before + 4)

    async def test_no_missing_or_failed_browser_replays_and_large_evidence(self):
        runner = EngineeringRun(self.broker, SimpleNamespace(), AgentRegistry.load())
        receipts = [{"id": str(i).zfill(32), "argv": ["node", "--check", f"file{i}.js"],
                     "duration_ms": 2, "exit_code": 0} for i in range(160)]
        self.broker.call.side_effect = None
        plan = {"browser": {"entry": "."}, "replay_previous_browser": True}
        request = runner._verification_request(BASE, [], plan, None, False)
        expected = [{"actions": [["expect_text_exact", "h1", title]]} for title in ("Start", "Next")]

        async def verify(replays, contracts=expected):
            self.broker.call.return_value = {
                "ok": True, "browser": {"passed": True}, "browser_replays": replays, "commands": receipts,
                "verification_sha256": verification_digest("home", request, contracts), "archive_sha256": "b" * 64,
                "source_sha256": BASE, "ticket": "a" * 32}
            return await runner._verify("home", EngineeringPlan().nodes[2], BASE, [], plan,
                                        lambda _, d: self.events.append(d), expected_replays=expected)

        passed = {"passed": True}
        for missing in ([], [passed], [passed, {"passed": False}]):
            with self.assertRaises(ExecutionError):
                await verify(missing)
        with self.assertRaisesRegex(ExecutionError, "required verification evidence"):
            await verify([passed, passed], contracts=[expected[0], expected[0]])
        result = await verify([passed, passed])
        self.assertEqual(result["commands"], receipts)
        self.assertEqual(self.events[-1]["command_count"], len(receipts))
        self.assertLess(len(json.dumps(self.events[-1]).encode()), 16384)

    def test_an_older_replay_does_not_prove_the_immediate_parent_was_checked(self):
        def contract(title):
            return {"browser": {"actions": [{"type": "expect_text_exact", "selector": "h1", "text": title}]}}

        evidence = {"commands": [], "browser": {"passed": True}, "source_sha256": BASE,
                    "archive_sha256": "b" * 64, "browser_replays": [{"passed": True}]}
        parent = dict(contract("Second"), browser_replays=[contract("First")["browser"]])
        delivery = {"source_sha256": BASE, "download_url": "/d/fixture"}
        result = EngineeringRun._result(EngineeringPlan(), "Revise", contract("Third"), evidence,
                                        delivery=delivery, earlier_checks=parent)
        self.assertEqual(result["engineering"]["coverage"]["previous"], "not_run")
        self.assertIn("not rerun", result["answer"])

    def test_attribution_excludes_repository_mirrors_and_credentials(self):
        memory = engineering_memory({"method": "lexical", "items": [
            {"reference": "memory:" + "a" * 32 + "@1", "category": "repository", "excerpt": "mirror"},
            {"reference": "memory:" + "b" * 32 + "@1", "excerpt": "token=internal"},
            {"reference": "memory:" + "c" * 32 + "@3", "excerpt": "safe", "source": "not public"},
        ]})
        self.assertEqual(memory["items"], [{"id": "c" * 32, "revision": 3, "excerpt": "safe",
                                            "reference": "memory:" + "c" * 32 + "@3",
                                            "title": "memory:" + "c" * 32 + "@3"}])
        live = dict(revision=3, status="active", conflict=False, model_context=True, category="decision", content="safe")
        self.assertEqual(engineering_memory(memory, lookup=lambda _: live), memory)
        for change in (dict(model_context=False), dict(revision=4), dict(conflict=True), dict(status="stale")):
            self.assertFalse(engineering_memory(memory, lookup=lambda _: live | change)["items"])
        self.assertFalse(engineering_memory(memory, lookup={}.__getitem__)["items"])
        for marker in ("סיסמה", "Cookie", "API key"):
            current = dict(live, content=marker + ": fixture\n" + "." * 4096 + "safe")
            self.assertFalse(engineering_memory(memory, lookup=lambda _: current)["items"])

    async def test_light_work_skips_advice_and_specialists_cannot_call_tools(self):
        runner = EngineeringRun(self.broker, SimpleNamespace(resources=SimpleNamespace(parallelism=2)),
                                AgentRegistry.load())
        runner._generate = AsyncMock(return_value=SimpleNamespace(text="Inspect the boundary"))
        for strength in ("weak", "deep"):
            step = replace(EngineeringPlan().nodes[1], strength=strength)
            advice = await runner._advice(step, "1. Build a server\n2. Test a database", RunBudget(), lambda *_: None)
            self.assertEqual(len(advice), 2 if strength == "deep" else 0)
        self.broker.call.assert_not_awaited()


class AdaptiveChatTests(unittest.IsolatedAsyncioTestCase):
    async def test_auto_medium_changes_strategy_when_a_failed_candidate_returns(self):
        await self._exercise_candidate_recovery(can_fix=True)

    async def test_auto_medium_exhausts_repeated_repairs_without_delivery_or_resume(self):
        await self._exercise_candidate_recovery(can_fix=False)

    async def test_auto_medium_resumes_the_same_recovery_without_rechecking_failed_drafts(self):
        await self._exercise_candidate_recovery(can_fix=True, interrupt=True)

    async def test_recovery_checks_the_consulted_project_revision_before_continuing(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                await self._exercise_candidate_recovery(can_fix=True, interrupt=True, memory_changed=changed)

        await self._exercise_candidate_recovery(can_fix=True, revoke_during_edit=True)

    async def _exercise_candidate_recovery(self, *, can_fix, interrupt=False, memory_changed=None,
                                           revoke_during_edit=False):
        goal = "Build a Python CLI script named answer.py that prints the number 81."
        original, repeated, fixed = "print(9*2)", "print(9+2)", "print(9**2)"
        dispatched = []
        observed, corrections = [], []
        interrupted = False

        class ObservedBroker(Broker):
            def dispatch(self, project, operation, args, **options):
                nonlocal interrupted
                if operation in {"engineering.explore", "engineering.verify"}:
                    action = args.get("action", {}).get("name", "verify")
                    edits = [edit["content"] for edit in args.get("edits", [])]
                    if (interrupt and not interrupted and action == "inspect" and edits == [original]
                            and ("verify", [repeated]) in observed):
                        interrupted = True
                        raise ExecutionError("broker_unavailable", "Synthetic interruption during recovery")
                    observed.append((action, edits))
                return super().dispatch(project, operation, args, **options)

        class Commands:
            def run(self, files, argv, **options):
                source = files["answer.py"].decode()
                if set(files) != {"answer.py"} or source not in {original, repeated, fixed}:
                    raise AssertionError("Unexpected fixture source")
                if argv == ("python", "-m", "compileall", "-q", "."):
                    compile(source, "answer.py", "exec")
                    return SimpleNamespace(exit_code=0, stderr="", stdout="", duration_ms=1, artifacts={})
                if argv != ("python", "answer.py"):
                    raise AssertionError("Unexpected fixture command")
                result = subprocess.run([sys.executable, "-I", "-c", source], capture_output=True, text=True,
                                        check=False, timeout=3)
                return SimpleNamespace(exit_code=result.returncode, stderr=result.stderr, stdout=result.stdout,
                                       duration_ms=1, artifacts={})

        async def send(request):
            messages = json.loads(request.content)["messages"]
            payload = json.loads(messages[-1]["content"])
            if revoke_during_edit:
                dispatched.append(payload)
                if "failure_evidence" in payload and not corrections:
                    self.assertTrue(payload["project_evidence"])
                    (await api.put("/api/projects/default/memory/" + decision["id"], json=dict(
                        record, status="active", expected_revision=decision["revision"],
                        model_context=False))).raise_for_status()
            if messages[0]["content"].startswith("Software delivery intent"):
                answer = {"intent": "build", "target": "source"}
            elif "browser_test_date" in payload:
                answer = {"design": "Check the requested stdout", "cli": {
                    "runtime": "python", "entry": "answer.py", "stdout_contains": "81"}}
            elif "failure_evidence" in payload:
                corrections.append(payload)
                self.assertEqual(payload["frozen_checks"]["stdout_contains"], "81")
                changed_strategy = len(corrections) > 2
                if changed_strategy:
                    evidence = json.loads(payload["failure_evidence"])
                    self.assertEqual(evidence["error"], "cli_assertion_failed")
                    self.assertIn("candidate_recovery", evidence)
                    self.assertEqual(payload["current_source"]["answer.py"], original)
                replacement = "9**2" if changed_strategy and can_fix else "9+2"
                answer = {"action": "patch", "path": "answer.py", "old": "9*2", "new": replacement}
            elif payload.get("draft"):
                answer = {"action": "submit"}
            else:
                answer = {"action": "write", "path": "answer.py", "content": original}
            return httpx.Response(200, json={"model": "fixture:local", "choices": [
                {"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 150, "completion_tokens": 30}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(send))
        with TemporaryDirectory(dir="/tmp") as root, patch("backend.app.Gateway.from_env", return_value=gateway):
            async with services(Path(root), Commands(), broker_factory=ObservedBroker,
                                client_role="OPERATOR") as (api, publication):
                route = "/api/projects/default/conversations"
                if memory_changed is not None or revoke_during_edit:
                    record = {"title": "Python CLI output", "content": "The Python CLI script answer.py prints 81.",
                              "model_context": True}
                    decision = (await api.post("/api/projects/default/memory", json=dict(
                        record, category="decision"))).raise_for_status().json()
                created = (await api.post(route, json={"title": "Adaptive recovery"})).raise_for_status().json()
                chat = f"{route}/{created['id']}"
                response = await api.post(chat + "/messages", json={"prompt": goal, "mode": "auto", "strength": "medium"})
                run_path = f"{chat}/runs/{response.raise_for_status().json()['id']}"
                row, events = await observe_run(api, run_path, timeout=12)
                if revoke_during_edit:
                    revoked = next(i for i, item in enumerate(dispatched) if "failure_evidence" in item)
                    self.assertEqual(len(dispatched), revoked + 1)
                    self.assertEqual(row["usage"]["calls"], len(dispatched))
                    self.assertEqual(row["error"]["code"], "conflict")
                    self.assertEqual(publication.publish_count, 0)
                    return
                if interrupt:
                    self.assertTrue(interrupted)
                    self.assertEqual(row["error"]["code"], "broker_unavailable")
                    self.assertTrue(row["resumable"])
                    self.assertEqual(publication.publish_count, 0)
                    if memory_changed is not None:
                        self.assertEqual(corrections[0]["project_evidence"][0]["excerpt"], record["content"])
                        self.assertEqual(corrections[0]["project_evidence"][0]["category"], "decision")
                        before = list(observed)
                        if memory_changed:
                            (await api.put("/api/projects/default/memory/" + decision["id"], json=dict(
                                record, status="stale", expected_revision=decision["revision"]))).raise_for_status()
                    (await api.post(run_path + "/resume", json={})).raise_for_status()
                    row, events = await observe_run(api, run_path, timeout=12)
                    if memory_changed:
                        self.assertEqual(row["error"]["code"], "conflict")
                        self.assertFalse(row["resumable"])
                        self.assertEqual(observed, before)
                        self.assertEqual(publication.publish_count, 0)
                        return
                checked = [edits for action, edits in observed if action == "verify"]
                strategies = [(event["detail"]["strategy"], event["detail"]["attempt"]) for event in events
                              if event["kind"] == "run.stage" and event["detail"].get("reason") == "repeated_candidate"]
                self.assertEqual((row["strategy"], row["status"]),
                                 ("engineering", "completed" if can_fix else "failed"), row.get("error"))
                self.assertIn(("inspect", [original]), observed[observed.index(("verify", [repeated])) + 1:])
                if can_fix:
                    self.assertEqual(checked, [[original], [repeated], [fixed]])
                    self.assertEqual(len(corrections), 3)
                    self.assertEqual(strategies, [("inspect_and_repair", 3)] * (2 if interrupt else 1))
                    delivery = row["result"]["delivery"]
                    self.assertEqual(delivery["source_sha256"], fingerprint({"answer.py": fixed.encode()}))
                    self.assertEqual(delivery["download_url"], publication.last_url)
                    self.assertEqual(publication.publish_count, 1)
                    self.assertTrue(row["result"]["simulated"])
                else:
                    self.assertEqual(checked, [[original], [repeated]])
                    self.assertEqual(len(corrections), 4)
                    self.assertEqual(strategies, [("inspect_and_repair", 3), ("rework_behavior", 4)])
                    self.assertEqual(row["error"]["code"], "checks_failed")
                    self.assertEqual(row["error"]["recovery"], {
                        "checked_candidates": 2, "repair_attempts": 4, "strategy_switches": 2})
                    self.assertFalse(row["resumable"])
                    self.assertFalse(row["result"])
                    self.assertEqual(publication.publish_count, 0)
                    self.assertEqual((await api.post(run_path + "/resume")).status_code, 409)

    async def test_incomplete_design_can_probe_revise_and_verify_without_leaking_observations(self):
        goal = "Build a Python CLI script named answer.py that prints the number 81."
        source = "print(9**2)"
        observed = []
        checks = []

        class Commands:
            def run(self, files, argv, **options):
                if files == {"answer.py": b"print(missing)"} and argv == ("python", "answer.py"):
                    return SimpleNamespace(exit_code=1, stderr="NameError: missing", stdout="", duration_ms=1)
                if files["answer.py"] not in (source.encode(), b"print(9*2)") or argv not in (
                    ("python", "answer.py"), ("python", "-m", "compileall", "-q", ".")
                ):
                    raise AssertionError("Unexpected source or command")
                stdout = "81" if files["answer.py"] == source.encode() else "18"
                return SimpleNamespace(exit_code=0, stderr="", stdout=stdout, duration_ms=1, artifacts={})

        proposals = iter([
            {"action": "write", "path": "answer.py", "content": "print(missing)"},
            {"action": "cli", "runtime": "python", "entry": "answer.py"},
            {"action": "patch", "path": "answer.py", "old": "missing", "new": "9*2"},
            {"action": "submit"},
            {"action": "patch", "path": "answer.py", "old": "9*2", "new": "9**2"},
        ])

        def send(request):
            messages = json.loads(request.content)["messages"]
            payload = json.loads(messages[-1]["content"])
            if messages[0]["content"].startswith("Software delivery intent"):
                answer = {"intent": "build", "target": "source"}
            elif "browser_test_date" in payload:
                if "interface" in payload:
                    checks.append(payload)
                    self.assertNotIn("missing", str(payload))
                    self.assertNotIn(source, str(payload))
                    answer = {"design": "Check the requested stdout", "cli": {
                        "runtime": "python", "entry": "answer.py", "stdout_contains": "81"}}
                else:
                    answer = {"design": "An incomplete proposal"}
            else:
                observed.append(payload["observation"])
                if "failure_evidence" in payload:
                    self.assertIn("cli_assertion_failed", payload["failure_evidence"])
                    self.assertEqual(payload["frozen_checks"]["stdout_contains"], "81")
                answer = next(proposals)
            return httpx.Response(200, json={"model": "fixture:local", "choices": [
                {"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 150, "completion_tokens": 30}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(send))
        with TemporaryDirectory(dir="/tmp") as root, patch("backend.app.Gateway.from_env", return_value=gateway):
            async with services(Path(root), Commands(), client_role="OPERATOR") as (api, publication):
                route = "/api/projects/default/conversations"
                created = (await api.post(route, json={"title": "Adaptive"})).raise_for_status().json()
                chat = f"{route}/{created['id']}"
                response = await api.post(chat + "/messages", json={"prompt": goal, "mode": "auto"})
                row, events = await observe_run(api, f"{chat}/runs/{response.raise_for_status().json()['id']}",
                                                timeout=12)
                self.assertEqual(row["status"], "completed", (row.get("error"), observed))
                self.assertEqual(observed[2]["stderr"], "NameError: missing")
                self.assertEqual(row["result"]["delivery"]["source_sha256"], fingerprint({"answer.py": source.encode()}))
                self.assertEqual(row["result"]["delivery"]["download_url"], publication.last_url)
                self.assertTrue(row["result"]["simulated"])
                self.assertEqual([e["detail"]["action"] for e in events if e["kind"] == "engineering.observed"],
                                 ["write", "cli", "write", "write"])
                self.assertEqual(len(checks), 1)
                self.assertEqual([e["detail"]["ok"] for e in events if e["kind"] == "engineering.checked"],
                                 [False, True])

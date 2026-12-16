"""Public, scripted Auto requests. Only the OCI lane uses the enforcing runtime."""

from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import httpx

from execution.broker import Broker
from execution.development_profiles import detect
from execution.protocol import ExecutionError, digest, fingerprint
from execution.sandbox import ContainerSandbox, SandboxResult, SandboxError
from execution.web_builds import REACT, ROOT, starter
from models import Gateway
from orchestration.delivery_intent import delivery_intent
from scripts.accept_development import services
from scripts.accept_repository_model import observe_run


APP = '''import { useState } from "react";
import { Vote } from "./Vote";
import "./theme.css";

export default function App() {
  const [votes, setVotes] = useState<number>(0);
  return <main><output id="score">{votes}</output>
    <Vote onVote={() => setVotes(votes + 1)} />
  </main>;
}
'''
VOTE = '''export function Vote({onVote}: {onVote: () => void}) {
  return <button id="vote" onClick={onVote}>Vote</button>;
}
'''
CSS = "main { display: grid; padding: 1rem; }"
RESET = '<button id="reset" onClick={() => setVotes(0)}>Reset</button>'
FILES = {"src/App.tsx": APP, "src/Vote.tsx": VOTE, "src/theme.css": CSS}
GOAL = "Build a React/Vite TypeScript voting app. Start at zero and increment the score by one on each vote."
FOLLOW = "Add a reset button to the previous app that returns the score to zero. Preserve voting."
VOTING = [["click_expect_change", "#vote", "#score", "1"], ["click_expect_change", "#vote", "#score", "2"]]
RESETTING = [VOTING[0], ["click_expect_change", "#reset", "#score", "0"]]


def candidate():
    return {**starter(), **{p: t.encode() for p, t in FILES.items()}}


def edits(files):
    return [{"path": p, "content": t.decode(), "expected_sha256": None} for p, t in files.items()]


class WebPolicyTests(unittest.TestCase):
    def test_profile_protection_only_routes_for_files_the_agent_cannot_edit(self):
        from orchestration.delivery_intent import delivery_intent

        for instruction in (
            "Build a React site. Leave tsconfig.json intact.",
            "Build a React bus timetable app. Preserve package-lock.json and index.html.",
            "Create a React tutorial site. Preserve package.json.",
            "Build a small Vite TypeScript city bike rental dashboard. Leave package.json intact.",
            "Create a Vite dashboard. Preserve package-lock.json and index.html.",
            "בנה אתר ב־React. אל תשנה את package.json.",
        ):
            with self.subTest(instruction=instruction):
                self.assertEqual(delivery_intent(instruction, check_workspace=True).mode, "engineering")
                for veto in (" Wait for my confirmation.", " Keep the original tests unchanged.",
                             " Do not edit src/main.tsx.", " Read-only.", " Keep app.py intact.",
                             " Wait until I sign off.", " For now please only discuss the design."):
                    self.assertTrue(delivery_intent(instruction + veto, check_workspace=True).discussion, veto)
        for instruction in (
            "Build a React page. Keep src/main.tsx unchanged.",
            "Build a React site. Leave settings.json intact.",
            "Build a React page. Keep package.json unchanged. Change only src/App.tsx.",
            "Create a Vite app in my repository. Preserve package.json.",
            "Build a site without React. Keep index.html unchanged.",
            "Build a React app. Keep package.json and src/helpers.ts unchanged.",
            "Create a React app. Keep test files unchanged.",
            "Build a tutorial about React. Keep package.json unchanged.",
            "Build a React tutorial on web apps. Preserve package.json.",
            "Build a React guide to deployment app. Preserve package.json.",
            "Build an offline React project in another app. Preserve package.json.",
            "Build a React proposal only app. Preserve package.json.",
            "Build a React guide about the dashboard. Preserve package.json.",
            "Explain how to build a React app. Keep package.json unchanged.",
        ):
            with self.subTest(instruction=instruction):
                decision = delivery_intent(instruction, check_workspace=True)
                self.assertTrue(decision.discussion)
                self.assertEqual(decision.mode, "auto")

    def test_registry_and_locked_closure(self):
        files = candidate()
        self.assertEqual(detect(files)["profile"], REACT.profile)
        self.assertEqual(delivery_intent("בנה אפליקציה ב־React עם TypeScript").mode, "engineering")
        self.assertTrue(delivery_intent("Explain how to build React apps").discussion)
        packages = json.loads(files["package-lock.json"])["packages"]
        self.assertEqual(packages, json.loads((ROOT / "package-lock.json").read_bytes())["packages"])
        for name, package in packages.items():
            if name:
                self.assertTrue(package["resolved"].startswith("https://registry.npmjs.org/"))
                self.assertRegex(package["integrity"], r"^sha512-[a-zA-Z0-9+/]{86}==$")

    def test_existing_identity_and_entry_do_not_control_the_build(self):
        files = candidate()
        for path in ("package.json", "package-lock.json"):
            files[path] = files[path].replace(b"relay-react-app", b"my-application")
        files["index.html"] = files["index.html"].replace(b"<html>", b'<html lang="en">').replace(
            b"React App", b"My Application")
        self.assertEqual(detect(files)["profile"], REACT.profile)
        files["index.html"] += b"<script>extra()</script>"
        self.assertEqual(detect(files)["actions"], [])
        files["index.html"] = starter()["index.html"]
        files["package.json"] = starter()["package.json"]
        self.assertEqual(detect(files)["actions"], [])

    def test_policy_denials_precede_any_process_or_ticket(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        sandbox = Mock(image="sha256:" + "a" * 64)
        broker = Broker(root, sandbox, Mock())
        files = candidate()
        package = json.loads(files["package.json"])
        base = broker.dispatch("demo", "engineering.inspect", {})["base"]
        check = {"entry": "dist", "actions": [{"type": "expect_text", "selector": "body", "text": "Vote"}]}
        args = dict(base=base, edits=edits(files), browser=check, build_outputs=list(REACT.outputs))
        for path, body in (
            ("package.json", json.dumps(dict(package, scripts={"postinstall": "other"})).encode()),
            ("package.json", files["package.json"].replace(b"18.3.1", b"^18.3.1")),
            ("package.json", b'{"dependencies":{"unreviewed":"1.0.0"}}'),
            ("package-lock.json", files["package-lock.json"].replace(b"sha512-", b"sha511-", 1)),
            ("package-lock.json", files["package-lock.json"].replace(b"registry.npmjs.org", b"example.invalid")),
            ("vite.config.ts", b"export default {}"),
            ("src/package.json", b"{}"), ("dist/app.js", b"supplied"),
            ("tsconfig.json", b'{"compilerOptions":{"strict":false}}'),
        ):
            with self.subTest(path=path), self.assertRaises(ExecutionError):
                broker.dispatch("demo", "engineering.verify", dict(args, edits=edits({**files, path: body})))
        for change in ({"browser": dict(check, entry=".")}, {"build_outputs": ["dist/other"]}):
            with self.assertRaises(ExecutionError):
                broker.dispatch("demo", "engineering.verify", {**args, **change})
        self.assertFalse(sandbox.mock_calls)
        self.assertFalse(broker._tickets)
        with patch("execution.sandbox.shutil.which", return_value="/usr/bin/docker"):
            runner = ContainerSandbox(image=sandbox.image)
        for command in (("dev-react-vite", "install"), (*REACT.build, "anything"), ("npm", "run", "build")):
            with self.assertRaises(SandboxError):
                runner._development_command(command)

    def test_import_and_disposable_probes_obey_workspace_pins(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        sandbox = Mock(image="sha256:" + "a" * 64)
        sandbox.run_development.return_value = SandboxResult(0, "", "", {}, 9)
        browser = Mock(return_value=({"passed": True, "viewports": []}, None))
        broker = Broker(root, sandbox, None, browser=browser)
        files = candidate()
        source = {p: v.decode() for p, v in files.items()}
        broker.dispatch("demo", "files.import", {"files": source})
        plan = broker.dispatch("demo", "environment.inspect", {})
        pins = {k: plan[k] for k in ("revision", "lock_id")}
        self.assertEqual(set(plan["actions"]), {"build", "typecheck", "test", "serve"})
        self.assertFalse(plan["authorization_request"])
        checked = broker.dispatch("demo", "environment.run", {**pins, "action": "typecheck"})
        self.assertTrue(checked["ok"])
        self.assertEqual(sandbox.run_development.call_args.args, (files, REACT.typecheck))
        with self.assertRaises(ExecutionError):
            broker.dispatch("demo", "terminal.run", {"argv": ["npm", "run", "build"]})
        with self.assertRaises(ExecutionError):
            broker.dispatch("demo", "environment.acquire", pins)
        outputs = {path: b"fixture" for path in REACT.outputs}
        sandbox.run_development.return_value = SandboxResult(0, "", "", outputs, 11)
        receipt = broker.dispatch("demo", "environment.run", {**pins, "action": "build"})
        self.assertEqual(receipt["artifact"]["files"], len(files) + len(outputs))
        base = broker.dispatch("demo", "engineering.inspect", {})["base"]
        probe = {"base": base, "edits": [], "action": {"name": "browser", "check": {"entry": "."}}}
        self.assertTrue(broker.dispatch("demo", "engineering.explore", probe)["ok"])
        self.assertEqual(browser.call_args.args[1], outputs)
        self.assertEqual(browser.call_args.args[2].entry, "dist")
        self.assertFalse(broker._tickets)
        broker.dispatch("demo", "files.write", dict(path="src/theme.css", content="body{}", expected_sha256=digest(CSS.encode())))
        for op, args in (("environment.run", dict(pins, action="test")), ("engineering.explore", probe)):
            with self.assertRaises(ExecutionError) as conflict:
                broker.dispatch("demo", op, args)
            self.assertEqual(conflict.exception.code, "conflict")
        self.assertEqual(sandbox.run_development.call_count, 3)

    def test_retained_web_delivery_requires_parent_replay_and_identical_rebuild(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        browser = Mock(return_value=({"passed": True, "viewports": []}, None))
        jobs = Mock(image="sha256:" + "a" * 64)
        outputs = {k: b"built" for k in REACT.outputs}
        jobs.run_development.return_value = SandboxResult(0, "", "", outputs, 1)
        delivery = Mock()
        delivery.publish.return_value = {"preview_url": "fixture"}
        broker = Broker(root, jobs, delivery, browser=browser)
        chat = "c" * 32
        fresh = {"conversation": chat, "fresh": True}
        check = {"entry": "dist", "actions": [{"type": "expect_text", "selector": "body", "text": "Vote"}]}
        args = {**fresh, "base": broker.dispatch("demo", "engineering.inspect", fresh)["base"],
                "edits": edits(candidate()), "browser": check, "build_outputs": list(REACT.outputs)}
        proof = broker.dispatch("demo", "engineering.verify", args)
        issued = broker.dispatch("demo", "engineering.deliver", {"conversation": chat, "ticket": proof["ticket"]})
        retained = {"conversation": chat, "revision": issued["revision"]}
        snapshot = broker.dispatch("demo", "engineering.inspect", retained)
        scope = dict(retained, base=snapshot["base"])
        changed = dict(scope, browser=check, build_outputs=list(REACT.outputs), edits=[
            dict(path="src/theme.css", expected_sha256=digest(CSS.encode()), content="main {color: black}")])
        with self.assertRaises(ExecutionError):
            broker.dispatch("demo", "engineering.verify", changed)
        self.assertEqual(jobs.run_development.call_count, 1)
        browser.return_value = ({"passed": False, "viewports": []}, None)
        failed = broker.dispatch("demo", "engineering.verify", dict(changed, replay_previous_browser=True))
        self.assertEqual(failed["error"], "retained_browser_replay_failed")
        self.assertNotIn("ticket", failed)
        jobs.run_development.return_value = SandboxResult(0, "", "", dict.fromkeys(outputs, b"changed"), 1)
        failed = broker.dispatch("demo", "engineering.verify", dict(scope, edits=[], test_only=True))
        self.assertEqual(failed["error"], "rebuilt_digest_mismatch")
        self.assertNotIn("ticket", failed)
        delivery.publish.assert_called_once()
        action = {"type": "fill_click_read_number", "selector": "#input", "unchanged_selector": "#other",
                  "control_selector": "#add", "result_selector": "#out", "text": "2"}
        broker.dispatch("demo", "browser.check", dict(retained, check={"viewports": [1280], "actions": [action]}))
        self.assertEqual(browser.call_args.args[1], outputs)
        self.assertEqual(browser.call_args.args[2].entry, "dist")


class ScriptedTools:
    image = "sha256:" + "a" * 64

    def run_development(self, files, argv, *, artifacts, **kwargs):
        assert argv == REACT.build and artifacts == REACT.outputs
        if b'useState<number>("bad")' in files["src/App.tsx"]:
            return SandboxResult(2, "src/App.tsx error TS2345", "", {}, 1)
        return SandboxResult(0, "", "", {k: b"fixture" for k in artifacts}, 1)


def scripted_browser(sandbox, files, check, **kwargs):
    assert check.entry == "dist" and set(files) == set(REACT.outputs)
    assert check.actions[0].selector == "#vote"
    return {"passed": True, "viewports": []}, None


async def exercise(case, sandbox, factory, *, initial=GOAL):
    proposals = iter([
        {"action": "write", "path": "src/App.tsx", "content": APP.replace("(0)", '("bad")')},
        {"action": "write", "path": "src/Vote.tsx", "content": VOTE},
        {"action": "write", "path": "src/theme.css", "content": CSS},
        {"action": "submit"},
        {"action": "patch", "path": "src/App.tsx", "old": '("bad")', "new": "(0)"},
        {"action": "search", "query": "setVotes"},
        {"action": "read", "path": "src/App.tsx"},
        {"action": "patch", "path": "src/App.tsx", "old": "</main>", "new": RESET + "</main>"},
        {"action": "submit"},
    ])
    plans = iter([VOTING, RESETTING])
    errors = []

    def send(request):
        messages = json.loads(request.content)["messages"]
        payload = json.loads(messages[-1]["content"])
        if messages[0]["content"].startswith("Software delivery intent"):
            answer = {"intent": "edit", "target": "current"}
        elif "browser_test_date" in payload:
            case.assertNotIn("useState", str(payload))
            answer = {"design": "Check score transitions", "browser": {"actions": next(plans)}}
        else:
            case.assertIn("import", messages[0]["content"].lower())
            case.assertIn("React.", messages[0]["content"])
            case.assertIn("global", messages[0]["content"])
            if "failure_evidence" in payload:
                errors.append(payload["failure_evidence"])
            answer = next(proposals)
        return httpx.Response(200, json={"model": "fixture:local", "choices": [
            {"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 150, "completion_tokens": 30}})

    gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                               transport=httpx.MockTransport(send))
    with TemporaryDirectory(dir="/tmp") as root, patch("backend.app.Gateway.from_env", return_value=gateway):
        async with services(Path(root), sandbox, broker_factory=factory, client_role="OPERATOR") as (api, delivery):
            route = "/api/projects/default/conversations"
            created = (await api.post(route, json={"title": "Votes"})).raise_for_status().json()
            chat = f"{route}/{created['id']}"
            parent = None
            for goal in (initial, FOLLOW):
                response = await api.post(chat + "/messages", json={"prompt": goal, "mode": "auto"})
                row, events = await observe_run(api, f"{chat}/runs/{response.raise_for_status().json()['id']}",
                                                timeout=90)
                case.assertEqual(row["status"], "completed", (row.get("error"), [e["kind"] for e in events], errors))
                case.assertTrue(row["result"]["simulated"])
                case.assertEqual([e["detail"]["ok"] for e in events if e["kind"] == "engineering.checked"],
                                 [True] if parent else [False, True])
                proof = row["result"]["delivery"]
                case.assertEqual(proof["parent_revision"], parent)
                case.assertTrue(proof["preview_url"])
                async with httpx.AsyncClient(trust_env=False) as public:
                    archive = (await public.get(proof["download_url"])).raise_for_status().content
                    frame = await public.get(proof["preview_url"])
                    case.assertIn("content/dist/index.html", frame.raise_for_status().text)
                    hidden = await public.get(proof["preview_url"] + "content/src/App.tsx")
                    case.assertEqual(hidden.status_code, 404)
                case.assertEqual(digest(archive), proof["sha256"])
                with ZipFile(BytesIO(archive)) as z:
                    files = {p: z.read(p) for p in z.namelist()}
                case.assertEqual(fingerprint(files), proof["source_sha256"])
                expected = candidate()
                if parent:
                    expected["src/App.tsx"] = APP.replace("</main>", RESET + "</main>").encode()
                    case.assertEqual(row["result"]["engineering"]["coverage"]["previous"], "same")
                case.assertEqual({p: data for p, data in files.items() if p not in REACT.outputs}, expected)
                case.assertTrue(set(REACT.outputs) <= files.keys())
                parent = proof["revision"]
            response = await api.post(chat + "/messages", json={
                "prompt": "Run the tests without changing anything.", "mode": "auto"})
            row, _ = await observe_run(api, f"{chat}/runs/{response.raise_for_status().json()['id']}", timeout=90)
            case.assertEqual(row["status"], "completed", row.get("error"))
            case.assertEqual(row["result"]["engineering"]["source_sha256"], proof["source_sha256"])
            case.assertEqual(row["result"]["engineering"]["revision"], parent)
            case.assertEqual(delivery.publish_count, 2)
            case.assertIn("TS2345", str(errors))


class AutoTests(unittest.IsolatedAsyncioTestCase):
    async def test_reviewed_setup_survives_repair_follow_up_and_recheck(self):
        instruction = GOAL + " Keep package.json and tsconfig.json unchanged. Preserve the entry point."
        await exercise(self, ScriptedTools(), lambda *args: Broker(*args, browser=scripted_browser),
                       initial=instruction)

    async def test_create_repair_and_continue(self):
        await exercise(self, ScriptedTools(), lambda *args: Broker(*args, browser=scripted_browser))

    async def test_imported_auto_edit_preserves_owner_files(self):
        turns = iter([
            {"intent": "edit", "target": "current"},
            {"action": "read", "path": "src/App.tsx"},
            {"action": "patch", "path": "src/App.tsx", "old": "</main>", "new": RESET + "</main>"},
            {"action": "submit"},
            {"design": "Verify reset", "browser": {"actions": RESETTING}},
        ])

        def send(request):
            return httpx.Response(200, json={"model": "fixture:local", "choices": [
                {"message": {"content": json.dumps(next(turns))}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 30}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(send))
        with TemporaryDirectory(dir="/tmp") as root, patch("backend.app.Gateway.from_env", return_value=gateway):
            def factory(*args):
                return Broker(*args, browser=scripted_browser)

            async with services(Path(root), ScriptedTools(), broker_factory=factory) as (api, delivery):
                endpoint = "/api/projects/default/engineering/"
                body = {"operation": "files.import", "arguments": {"files": {p: v.decode() for p, v in candidate().items()}}}
                approval = (await api.post(endpoint + "approval", json=body)).raise_for_status().json()
                (await api.post(endpoint + "actions", json=dict(body, approval=approval["approval"]))).raise_for_status()

                async def inspect():
                    return (await api.post(endpoint + "actions", json={
                        "operation": "environment.inspect", "arguments": {},
                    })).raise_for_status().json()

                before = await inspect()
                route = "/api/projects/default/conversations"
                chat = (await api.post(route, json={"title": "Imported"})).raise_for_status().json()
                url = f"{route}/{chat['id']}"
                request = {"prompt": "Update the imported React app. Add a reset button setting the score to zero.",
                           "mode": "auto"}
                run = (await api.post(url + "/messages", json=request)).raise_for_status().json()
                row, events = await observe_run(api, f"{url}/runs/{run['id']}", timeout=15)
                self.assertEqual(row["status"], "completed", row.get("error"))
                self.assertEqual(delivery.publish_count, 1)
                self.assertEqual(await inspect(), before)


@unittest.skipUnless(os.environ.get("RELAY_TEST_PRIVATE_SERVICE_IMAGE"), "Requires an enforcing OCI engine")
class WebOCITests(unittest.IsolatedAsyncioTestCase):
    async def test_two_missing_modules_are_repaired_cumulatively_under_real_typecheck(self):
        import asyncio
        from orchestration.candidate_loop import verify_candidates

        sandbox = ContainerSandbox(image=os.environ["RELAY_TEST_PRIVATE_SERVICE_IMAGE"],
                                   socket_path=os.environ["RELAY_TEST_PRIVATE_SERVICE_SOCKET"])
        with TemporaryDirectory(dir="/tmp") as root:
            broker = Broker(Path(root), sandbox, Mock())
            base = broker.dispatch("demo", "engineering.inspect", {})["base"]
            app = 'import { display } from "./format";\n' + APP.replace("{votes}", "{display(votes)}")
            files = {**starter(), "src/App.tsx": app.encode(), "src/theme.css": CSS.encode()}
            missing = [("src/format.ts", b"export const display = String;"), ("src/Vote.tsx", VOTE.encode())]
            browser = {"entry": "dist", "actions": [{"type": "click_expect_change", "selector": "#vote",
                                                      "result_selector": "#score", "text": "1"}]}
            outcomes = []

            async def verify(draft):
                result = await asyncio.to_thread(broker.dispatch, "demo", "engineering.verify", {
                    "base": base, "edits": draft, "browser": browser, "build_outputs": list(REACT.outputs),
                })
                outcomes.append((result["ok"], result["commands"][0]["stdout"].count("TS2307")))
                return result

            async def repair(draft, failure, attempt):
                self.assertEqual(draft, edits(files))
                path, body = missing[attempt]
                files[path] = body
                return edits(files)

            result = await verify_candidates(
                edits(files), base=base, verify=verify, repair=repair, recover=None, blocker=lambda _: None,
                failure_text=lambda _: "compiler", emit=lambda *_: None, node_id="verification")
            self.assertEqual(outcomes, [(False, 2), (False, 1), (True, 0)])
            self.assertTrue(result["evidence"]["browser"]["passed"])
            self.assertEqual(result["edits"], edits(files))

    async def test_create_repair_and_continue(self):
        sandbox = ContainerSandbox(image=os.environ["RELAY_TEST_PRIVATE_SERVICE_IMAGE"],
                                   socket_path=os.environ["RELAY_TEST_PRIVATE_SERVICE_SOCKET"])
        await exercise(self, sandbox, Broker)

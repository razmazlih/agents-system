"""Probe actions run against a disposable candidate and cannot grant verification."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from pydantic import ValidationError

from execution.broker import Broker
from execution.browser_driver import BROWSER_DRIVER
from execution.client import BrokerClient
from execution.development_lock import CATALOG
from execution.engineering_revisions import EngineeringRevision
from execution.protocol import ExecutionError, digest, source_revision
from execution.sandbox import ContainerSandbox, SandboxResult


CHAT = "1" * 32
FRESH = {"conversation": CHAT, "fresh": True}


def edit(path, content, original=None):
    return {"path": path, "content": content,
            "expected_sha256": digest(original.encode()) if original is not None else None}


class ProbeTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.jobs = Mock(return_value=SandboxResult(0, "output", "", {}, 1))
        self.sandbox = SimpleNamespace(image="sha256:" + "1" * 64, run=self.jobs, run_development=self.jobs)
        self.delivery = Mock()
        self.broker = Broker(self.root, self.sandbox, self.delivery)
        self.base = self.inspect(**FRESH)["base"]

    def inspect(self, **scope):
        return self.broker.dispatch("one", "engineering.inspect", scope)

    def probe(self, name, edits=(), *, scope=FRESH, base=None, project="one", cancel=None, **fields):
        return self.broker.dispatch(project, "engineering.explore", {
            **scope, "base": base or self.base, "edits": list(edits), "action": {"name": name, **fields},
        }, cancel=cancel)

    def tearDown(self):
        self.assertFalse(self.delivery.mock_calls)
        self.assertEqual(self.broker._tickets, {})

    def test_inspect_and_probe_agree_and_legacy_clients_fail_closed(self):
        self.assertEqual(self.inspect(**FRESH)["engineering_explore"], 1)
        self.assertEqual(self.broker.dispatch("one", "probe", {})["engineering_explore"], 1)
        managed = Broker(self.root / "managed", None, None, managed_apps_only=True)
        self.assertNotIn("engineering_explore", managed.dispatch("one", "probe", {}))
        with self.assertRaises(ExecutionError) as denied:
            managed.dispatch("one", "engineering.explore", {})
        self.assertEqual(denied.exception.code, "capability_denied")
        client = BrokerClient("/tmp/unused-broker.sock")
        client.probe = AsyncMock(return_value={"scoped_engineering": 1})
        client.connect = AsyncMock()
        with self.assertRaises(ExecutionError) as legacy:
            asyncio.run(client.call("one", "engineering.explore", {}))
        self.assertEqual(legacy.exception.code, "broker_upgrade_required")
        client.connect.assert_not_called()

    def test_environment_hints_separate_visible_detection_from_runnable_checks(self):
        fields = self.probe("inspect", [edit("main.go", "package main"), edit("go.mod", "module demo")])
        self.assertEqual(fields["development"]["languages"], ["Go"])
        self.assertEqual(fields["development"]["status"], "unsupported")
        self.assertEqual(fields["development"]["actions"], [])
        sources = {"tools.py": "def count(): return 1", "protected.py": "import flask", "protected.go": "package x"}
        self.broker.dispatch("one", "files.import", {"files": sources})
        for receipt in (self.inspect(), self.probe("inspect", scope={}, base=self.inspect()["base"]),
                        self.broker.dispatch("one", "repository.inspect", {})):
            info = receipt["development"]
            self.assertEqual(info["languages"], ["Python"])
            self.assertEqual(info["frameworks"], [])
            self.assertEqual(info["actions"], [])
            self.assertNotIn("image_id", info)
        self.sandbox.image = None
        data = self.probe("inspect", [edit("util.py", "pass")])["development"]
        self.assertEqual(data["status"], "supported")
        self.assertEqual(data["actions"], [])
        self.jobs.assert_not_called()

    def test_available_checks_respect_the_configured_command_policy_before_dispatch(self):
        from execution.web_builds import REACT

        # Exercise only the real argument validator, without opening an engine.
        sandbox = object.__new__(ContainerSandbox)
        sandbox.image = self.sandbox.image
        sandbox._cli = Mock(side_effect=AssertionError("Inspection must not launch a command"))
        self.broker.sandbox = sandbox
        self.broker.dependencies = lambda _: SimpleNamespace(wheels=lambda: {"charts-3-py3-none-any.whl": b"fixture"})
        self.broker.dispatch("one", "files.write", edit("util.py", "pass"))
        web = [edit(path, body.decode()) for path, body in REACT.starter().items()]
        web.append(edit("src/App.tsx", "export default function Panel(){return null}"))
        for profile, py, app in (
            ("web", ["build", "lint"], ["build", "test", "typecheck", "serve"]),
            ("python", ["build", "lint"], []),
            ("node", [], ["build", "typecheck"]),
            ("browser", [], []),
        ):
            with self.subTest(profile=profile):
                sandbox.profile = profile
                self.assertEqual(REACT.profile in self.inspect(**FRESH)["web_builds"], "serve" in app)
                self.assertEqual(self.probe("inspect", web)["development"]["actions"], app)
                self.assertEqual(self.probe("inspect", [edit("sample.py", "pass")])["development"]["actions"], py)
                self.assertEqual("project_wheels" in self.inspect()["development"], bool(py))
                if "test" not in app:
                    with self.assertRaises(ExecutionError) as blocked:
                        self.probe("test", web)
                    self.assertEqual(blocked.exception.code, "checks_unavailable")
        sandbox.profile = "node"
        static = [edit("index.html", "<main></main>"), edit("ui.js", "void 0")]
        self.assertEqual(self.probe("inspect", static)["development"]["actions"], ["lint"])
        sandbox.image = None
        self.assertEqual(self.inspect(**FRESH)["web_builds"], [])
        sandbox._cli.assert_not_called()

    def test_toolchain_preflight_is_lazy_and_distinct_from_static_policy(self):
        from execution.web_builds import REACT

        sandbox = object.__new__(ContainerSandbox)
        sandbox.profile = "web"
        sandbox.image = self.sandbox.image
        sandbox.check_available = Mock()
        sandbox.has_web_lock = Mock(return_value=False)
        self.broker.sandbox = sandbox
        policy = self.inspect(**FRESH)
        self.assertIn(REACT.profile, policy["web_builds"])
        self.assertNotIn("web_build_preflight", policy)
        self.assertEqual(self.inspect(**FRESH, preflight=True)["web_builds"], [])
        sandbox.has_web_lock.assert_not_called()
        unavailable = self.inspect(**FRESH, preflight=True, check_web_builds=True)
        self.assertEqual(unavailable["web_builds"], [])
        self.assertEqual(unavailable["web_build_preflight"], 1)
        sandbox.has_web_lock.assert_called_once_with(REACT.profile, None)
        sandbox.has_web_lock.return_value = True
        ready = self.inspect(**FRESH, preflight=True, check_web_builds=True)
        self.assertEqual(ready["web_builds"], [REACT.profile])
        self.assertEqual(ready["web_build_preflight"], 1)

    def test_scoped_inspection_does_not_offer_advertised_but_unverified_legacy_builds(self):
        from execution.protocol import VERSION, WEB_BUILD_PREFLIGHT, encode

        async def inspect(feature):
            client = BrokerClient("/tmp/unused-broker.sock")
            client.probe = AsyncMock(return_value={"scoped_engineering": 1, "web_build_preflight": feature})
            reader, writer = asyncio.StreamReader(), Mock()
            writer.drain = AsyncMock()
            client.connect = AsyncMock(return_value=(reader, writer))
            arguments = dict(FRESH, preflight=True, check_web_builds=True)
            reader.feed_data(encode({"version": VERSION, "result": {
                "files": [], "web_builds": ["advertised"], "web_build_preflight": WEB_BUILD_PREFLIGHT}}))
            result = await client.call("one", "engineering.inspect", arguments)
            sent = json.loads(writer.write.call_args.args[0])["arguments"]
            self.assertTrue(arguments["check_web_builds"])
            self.assertEqual(client.probe.await_count, 1)
            if type(feature) is int and feature == WEB_BUILD_PREFLIGHT:
                self.assertEqual(sent, arguments)
                self.assertIn("web_builds", result)
            else:
                self.assertEqual(sent, dict(FRESH, preflight=True))
                self.assertEqual(result, {"files": []})

        for feature in (None, True, WEB_BUILD_PREFLIGHT + 1, WEB_BUILD_PREFLIGHT):
            asyncio.run(inspect(feature))

    def test_candidate_reads_are_paged_searchable_and_not_persistent(self):
        source = "א" * 1300 + "\nreturn 123"
        edits = [edit("feature.py", source)]
        info = self.probe("inspect", edits)
        self.assertIn("build", info["development"]["actions"])
        self.assertEqual(info["candidate_revision"], source_revision({"feature.py": source.encode()}, {}))
        page = self.probe("read", edits, path="feature.py", limit=1000)
        end = self.probe("read", edits, path="feature.py", offset=page["next_offset"])
        self.assertEqual(page["content"] + end["content"], source)
        self.assertIsNone(end["next_offset"])
        self.assertEqual(end["sha256"], digest(source.encode()))
        hits = self.probe("search", edits, query="123")
        self.assertEqual(hits["matches"], [{"path": "feature.py", "line": 2, "text": "return 123"}])
        self.assertFalse(hits["truncated"])
        self.assertEqual(self.inspect()["files"], [])
        self.jobs.assert_not_called()

    def test_fresh_retained_and_owner_snapshots_stay_distinct(self):
        self.broker.dispatch("one", "files.write", edit("notes.txt", "manual"))
        base = self.inspect()["base"]
        with self.assertRaises(ExecutionError):
            self.probe("read", path="notes.txt")
        scope = {"conversation": CHAT}
        change = edit("notes.txt", "new", "manual")
        self.assertEqual(self.probe("read", [change], path="notes.txt", base=base, scope=scope)["content"], "new")
        self.assertEqual(self.probe("read", path="notes.txt", base=base, scope=scope)["content"], "manual")
        for updates in ({"scope": {**scope, "worktree": "other"}}, {"base": "2" * 64},
                        {"edits": [edit("notes.txt", "new", "wrong")]}, {"project": "two"}):
            args = {"scope": scope, "base": base, **updates}
            with self.subTest(updates=updates), self.assertRaises((ExecutionError, ValidationError)):
                self.probe("read", path="notes.txt", **args)
        files = {"notes.txt": b"retained"}
        retained = EngineeringRevision(files, files, None, None, {"build_outputs": []}, None)
        revision = self.broker._engineering_revisions.retain("one", CHAT, retained)
        scoped = {**scope, "revision": revision}
        old = self.inspect(**scoped)["base"]
        self.assertEqual(self.probe("read", path="notes.txt", base=old, scope=scoped)["content"], "retained")
        for project, chat in (("other", CHAT), ("one", "2" * 32)):
            with self.assertRaises(ExecutionError) as error:
                self.probe("read", path="notes.txt", base=old, scope=dict(scoped, conversation=chat), project=project)
            self.assertEqual(error.exception.code, "revision_unavailable")

    def test_invalid_or_sensitive_actions_never_launch_a_process(self):
        changes = [edit("main.py", "print(1)")]
        for name, fields in (
            ("build", {"argv": ["sh"]}), ("test", {}), ("environment.acquire", {}),
            ("cli", {"runtime": "python", "entry": "/etc/passwd"}),
            ("cli", {"runtime": "node", "entry": "main.py"}),
            ("browser", {"check": {"path": "https://example.invalid"}}),
            ("browser", {"check": {"actions": [{"type": "evaluate", "text": "1"}]}}),
            ("read", {"path": "../other"}), ("read", {"path": "main.py", "limit": 4001}),
        ):
            with self.subTest(name=name, fields=fields), self.assertRaises((ExecutionError, ValidationError)):
                self.probe(name, changes, **fields)
        self.broker.dispatch("one", "files.write", edit("credentials.txt", "sensitive"))
        self.broker.dispatch("one", "files.write", edit("bad.py", 'API_KEY="sensitive"'))
        base = self.inspect()["base"]
        self.assertEqual(self.inspect()["files"], [])
        with self.assertRaises(ExecutionError):
            self.broker.dispatch("one", "engineering.source", {"base": base, "paths": ["bad.py"]})
        self.assertFalse(self.probe("search", query="sensitive", scope={}, base=base)["matches"])
        with self.assertRaises(ExecutionError):
            self.probe("read", path="credentials.txt", scope={}, base=base)
        with self.assertRaises(ExecutionError):
            self.probe("cli", changes, scope={}, base=base, runtime="python", entry="main.py")
        self.jobs.assert_not_called()

    def test_hidden_sources_cannot_reach_verification_by_skipping_probes(self):
        self.broker.dispatch("one", "files.write", edit("credentials.txt", "sensitive"))
        self.broker.dispatch("one", "files.write", edit("notes.txt", "visible"))
        base = self.inspect()["base"]
        self.assertEqual([item["path"] for item in self.inspect()["files"]], ["notes.txt"])
        main = edit("main.py", "print(42)")
        with self.assertRaises(ExecutionError):
            self.probe("inspect", [main], scope={}, base=base)
        for scope, revision, edits in [
            ({}, base, [main]), ({}, base, [main, edit("credentials.txt", "x", "sensitive")]),
            (FRESH, self.base, [main, edit("config.txt", 'API_KEY="sensitive"')]),
        ]:
            with self.assertRaises(ExecutionError) as denied:
                self.broker.dispatch("one", "engineering.verify", {
                    **scope, "base": revision, "edits": edits,
                    "cli": {"runtime": "python", "entry": "main.py", "stdout_contains": "42"},
                })
            self.assertEqual(denied.exception.code, "scope_denied")
        self.jobs.assert_not_called()

    def test_cli_and_development_keep_real_diagnostics_bounded_and_inert(self):
        stage = [edit("main.py", "print(1)")]
        self.jobs.return_value = SandboxResult(1, "x" * 10000, "bad type\nAuthorization: Bearer private-example", {}, 11)
        for name, fields, command in (
            ("cli", {"runtime": "python", "entry": "main.py"}, ("python", "main.py")),
            ("build", {}, ("python", "-m", "compileall", "-q", ".")), ("lint", {}, ("dev-lint-py",)),
        ):
            result = self.probe(name, stage, **fields)
            self.assertFalse(result["ok"])
            self.assertEqual(self.jobs.call_args.args, ({"main.py": b"print(1)"}, command))
            step = result if name == "cli" else result["steps"][0]
            self.assertEqual(step["exit_code"], 1)
            self.assertIn("bad type", step["stderr"])
            self.assertNotIn("private-example", str(result))
            self.assertLessEqual(len(step["stdout"]), 1200)
            self.assertNotIn("ticket", result)
            self.assertNotIn("delivery", result)
        self.jobs.return_value = SandboxResult(0, "", "", {}, 1)
        tests = [edit("test_main.py", "def test_value(): pass")]
        self.assertFalse(self.probe("test", tests)["ok"])
        self.assertEqual(self.jobs.call_args.args[1], ("python", "-m", "unittest", "discover"))

    def test_cancel_before_and_during_job_yields_no_result(self):
        cancel = Event()
        def interrupted(*args, **kwargs):
            self.assertIs(kwargs["cancel"], cancel)
            cancel.set()
            return SandboxResult(0, "completed", "", {}, 1)
        self.jobs.side_effect = interrupted
        for _ in range(2):
            with self.assertRaises(ExecutionError) as cancelled:
                self.probe("build", [edit("main.py", "print(1)")], cancel=cancel)
            self.assertEqual(cancelled.exception.code, "cancelled")
        self.assertEqual(self.jobs.call_count, 1)

    def test_approval_is_never_acquired_and_a_changed_lock_blocks_dispatch(self):
        wheel = CATALOG["bottle", "0.13.4"]
        changes = [edit("requirements.txt", "bottle==0.13.4\n"),
                   edit("requirements.lock", f"bottle==0.13.4 --hash=sha256:{wheel.sha256}\n"),
                   edit("app.py", "from bottle import Bottle\n"), edit("app.js", "void 0"),
                   edit("index.html", "<h1>Ready</h1>")]
        approved = set()
        def bundle(lock, packages):
            if not packages:
                return {}
            if lock not in approved:
                raise ExecutionError("approval_required", "No operator approval")
            return {wheel.filename: b"synthetic"}
        cache = SimpleNamespace(bundle=bundle, acquire=Mock())
        self.broker.development_cache = lambda _: cache
        info = self.probe("inspect", changes)["development"]
        self.assertFalse(info["approved"])
        self.assertEqual(info["actions"], [])
        with self.assertRaises(ExecutionError) as blocked:
            self.probe("build", changes)
        self.assertEqual(blocked.exception.code, "approval_required")
        self.jobs.assert_not_called()
        approved.add(info["lock_id"])
        self.assertTrue(self.probe("build", changes)["ok"])
        self.assertEqual(self.jobs.call_args_list[0].kwargs["wheels"], {wheel.filename: b"synthetic"})
        self.jobs.reset_mock()
        changes[0]["content"] += "\n"
        with self.assertRaises(ExecutionError) as blocked:
            self.probe("cli", changes, entry="app.py", runtime="python")
        self.assertEqual(blocked.exception.code, "approval_required")
        self.jobs.assert_not_called()
        cache.acquire.assert_not_called()

    def test_snapshot_changed_while_running_discards_probe_output(self):
        original = {"main.py": b"print(1)"}
        workspace = SimpleNamespace(snapshot=Mock(side_effect=[original, {"main.py": b"changed"}]))
        self.broker.workspace_factory = lambda _: workspace
        with self.assertRaises(ExecutionError) as stale:
            self.probe("build", scope={}, base=source_revision(original, {}))
        self.assertEqual(stale.exception.code, "conflict")
        self.jobs.assert_called_once()

    def test_driver_observes_after_click_only_on_successful_local_document(self):
        driver = {"__name__": "driver_fixture"}
        exec(BROWSER_DRIVER, driver)
        chrome = Mock()
        chrome.navigate.return_value = 200
        chrome.action.return_value = True
        chrome.evaluate.return_value = 300
        chrome.probe_text.return_value = "New"
        driver["Chrome"] = Mock(return_value=chrome)
        spec = {"path": "/", "actions": [{"type": "click", "selector": "#add"}],
                "require_responsive": True, "observe_selector": "#status"}
        row = driver["run_viewport"]("chrome", 390, spec, 999, screenshot=False)
        self.assertEqual(row["probe_text"], "New")
        chrome.action.assert_called_once_with(spec["actions"][0])
        chrome.probe_text.assert_called_once_with("#status")
        chrome.navigate.return_value = 404
        row = driver["run_viewport"]("chrome", 390, spec, 999, screenshot=False)
        self.assertNotIn("probe_text", row)
        self.assertEqual(chrome.probe_text.call_count, 1)

    def test_probe_observes_visible_text_without_publishing_or_forging_assertions(self):
        files = [edit("index.html", "<h1>Stock</h1>")]
        def browser(files, argv, **options):
            self.assertEqual(argv[0], "browser")
            request = ContainerSandbox._browser_spec(argv[1])
            self.assertEqual(request.actions, [])
            self.assertEqual(options["artifacts"], ("preview.png",))
            rows = [{"width": width, "height": 800, "document_width": width, "status": 200,
                     "checks": [{"type": "http_status", "passed": True}, {"type": "responsive", "passed": True}],
                     **({"probe_text": "Stock"} if getattr(request, "observe_selector", None) else {})}
                    for width in request.viewports]
            body = {"passed": True, "viewports": rows, "screenshot": True, "error": None, "isolated_backend": False}
            return SandboxResult(0, json.dumps(body), "", {"preview.png": b"\x89PNG\r\n\x1a\nfixture"}, 10)
        self.jobs.side_effect = browser
        result = self.probe("browser", files, check={"viewports": [390]}, selector="h1")
        self.assertTrue(result["ok"])
        self.assertEqual(result["observed_text"], "Stock")
        self.assertTrue(self.probe("serve", files)["ok"])
        with self.assertRaises(ValidationError):
            self.broker.dispatch("one", "engineering.verify", {
                **FRESH, "base": self.base, "edits": files, "browser": {"observe_selector": "h1"},
            })

    def test_backend_browser_merges_draft_observations_without_changing_verification(self):
        sandbox = ContainerSandbox(image=self.sandbox.image)
        self.broker.sandbox = sandbox
        views = []

        def job(files, argv, command, **kwargs):
            spec = json.loads(argv[1])
            width, = spec["viewports"]
            views.append(width)
            row = {"width": width, "height": 800, "document_width": width, "status": 200,
                   "checks": [{"type": "http_status", "passed": True}, {"type": "responsive", "passed": True}]}
            if "observe_selector" in spec:
                row["probe_text"] = "Rendered"
            body = {"passed": True, "viewports": [row], "screenshot": True, "error": None, "isolated_backend": True}
            return SandboxResult(0, json.dumps(body), "", {"preview.png": b"\x89PNG\r\n\x1a\nfixture"}, 10)

        sandbox._run = job
        for extra in ({}, {"selector": "h1"}):
            observed = self.probe("browser", [edit("server.py", "pass")],
                                  check={"server": "python", "entry": "server.py"}, **extra)
            self.assertTrue(observed["ok"], observed)
            self.assertEqual(observed.get("observed_text"), "Rendered" if extra else None)
            self.assertNotIn("probe_text", str(observed["browser"]))
        self.assertEqual(views, [390, 1280, 390, 1280])

    def test_missing_visible_observation_fails_and_browser_secrets_are_omitted(self):
        stage = [edit("index.html", "<h1>Example</h1>")]
        report = {"passed": True, "backend_log_excerpt": "sensitive", "viewports": [{"checks": [{
            "observed_text": "Bearer sensitive", "observation": {"unchanged_before": "sensitive"},
        }]}]}
        self.broker.browser = Mock(return_value=(report, None))
        result = self.probe("browser", stage, check={}, selector="#status")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "observation_unavailable")
        self.assertNotIn("sensitive", str(result))

    def test_ninth_javascript_file_is_checked_and_can_block_verification(self):
        changes = [edit(f"script{i}.js", "void 0") for i in range(9)]
        self.jobs.side_effect = [SandboxResult(0, "", "", {}, 1)] * 8 + [SandboxResult(1, "", "syntax", {}, 1)]
        result = self.broker.dispatch("one", "engineering.verify", {
            **FRESH, "base": self.base, "edits": changes, "cli": {"runtime": "node", "entry": "script0.js",
                                                                  "stdout_contains": "running"},
        })
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["commands"]), 9)
        self.assertEqual(self.jobs.call_args.args[1], ("node", "--check", "script8.js"))
        self.assertNotIn("ticket", result)

    def test_three_small_replays_are_retained_and_last_failure_still_blocks_delivery(self):
        def check(selector):
            return {"server": "static", "actions": [{"type": "expect_text", "selector": selector, "text": "old"}]}
        files = {"index.html": b"old"}
        checks = {"build_outputs": [], "browser": check("h3"), "browser_replays": [check("h1"), check("h2")]}
        revision = self.broker._engineering_revisions.retain(
            "one", CHAT, EngineeringRevision(files, files, "index.html", None, checks, None))
        self.broker.browser = Mock(side_effect=[({"passed": good}, None) for good in (True, True, False)])
        result = self.broker.dispatch("one", "engineering.verify", {
            "conversation": CHAT, "revision": revision, "base": source_revision(files, {}),
            "edits": [edit("index.html", "new", "old")], "browser": check("h4"), "replay_previous_browser": True,
        })
        self.assertEqual(result["error"], "retained_browser_replay_failed")
        self.assertEqual([call.args[2].actions[0].selector for call in self.broker.browser.call_args_list],
                         ["h1", "h2", "h3"])
        self.assertNotIn("ticket", result)

    def test_replay_budget_exhaustion_never_discards_previous_checks(self):
        check = {"server": "static", "viewports": [390, 800, 1280],
                 "actions": [{"type": "expect_text", "selector": "p", "text": "past"}] * 20}
        files = {"index.html": b"old"}
        checks = {"build_outputs": [], "browser": check, "browser_replays": [check, check]}
        revision = self.broker._engineering_revisions.retain(
            "one", CHAT, EngineeringRevision(files, files, "index.html", None, checks, None))
        with self.assertRaises(ExecutionError) as blocked:
            self.broker.dispatch("one", "engineering.verify", {
                "conversation": CHAT, "revision": revision, "base": source_revision(files, {}),
                "edits": [edit("index.html", "updated", "old")], "browser": check, "replay_previous_browser": True,
            })
        self.assertEqual(blocked.exception.code, "limit")
        self.jobs.assert_not_called()

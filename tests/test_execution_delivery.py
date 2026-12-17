from email.message import Message
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, call, patch
from urllib.parse import urlsplit
from zipfile import ZipFile
import json
import re
import socket
from pathlib import Path
import os

from pydantic import ValidationError

from execution import delivery
from execution.broker import Broker
from execution.browser import MAX_BROWSER_ACTIONS, BrowserCheck, check_browser
from execution.browser_driver import BROWSER_DRIVER
from execution.protocol import ExecutionError
from execution.sandbox import ContainerSandbox


class DeliveryTests(TestCase):
    def setUp(self):
        listener = Mock(server_port=45431)
        patcher = patch.object(delivery, "_Listener", return_value=listener)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service = delivery.DeliveryService()
        self.addCleanup(self.service.close)

    def response(self, url, *, host="127.0.0.1:45431", dest=None):
        headers = Message()
        headers["Host"] = host
        if dest:
            headers["Sec-Fetch-Dest"] = dest
        return self.service.response(headers, urlsplit(url).path)

    def test_source_receipt_and_preview_have_separate_safe_responses(self):
        source = {"index.html": b"<h1>Notes</h1>", "app.js": b"void 0", "app.py": b"print(1)"}
        result = self.service.publish("project", source)
        self.assertEqual(result["files"], 3)
        status, body, headers = self.response(result["download_url"])
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/zip")
        self.assertIn("attachment;", headers["Content-Disposition"])
        self.assertEqual(sha256(body).hexdigest(), result["sha256"])
        with ZipFile(BytesIO(body)) as archive:
            self.assertEqual({name: archive.read(name) for name in archive.namelist()}, source)

        base = result["preview_url"]
        status, body, headers = self.response(base)
        self.assertEqual(status, 200)
        self.assertIn(b'<iframe title="Generated project preview" sandbox="allow-scripts"', body)
        self.assertNotIn(b"<h1>Notes</h1>", body)
        self.assertIn("frame-src http://127.0.0.1:", headers["Content-Security-Policy"])
        self.assertEqual(self.response(base + "content/index.html")[0], 404)
        status, body, headers = self.response(base + "content/index.html", dest="iframe")
        self.assertEqual((status, body), (200, source["index.html"]))
        self.assertIn("sandbox allow-scripts", headers["Content-Security-Policy"])
        self.assertIn("connect-src 'none'", headers["Content-Security-Policy"])
        self.assertNotIn("allow-same-origin", headers["Content-Security-Policy"])
        self.assertEqual(self.response(base + "content/app.js")[2]["Access-Control-Allow-Origin"], "null")
        self.assertEqual(self.response(base + "content/app.py")[0], 404)

    def test_retained_preview_follows_the_checked_page_on_delivery_reopen_and_interaction(self):
        with TemporaryDirectory() as root:
            conversation = "7" * 32
            browser = Mock(return_value=({"passed": True, "viewports": []}, None))
            broker = Broker(Path(root), SimpleNamespace(), self.service, browser=browser)

            def deliver(scope, filename, text, path):
                base = broker.dispatch("demo", "engineering.inspect", scope)["base"]
                edit = dict(path=filename, content=f"<h1>{text}</h1>", expected_sha256=None)
                action = dict(type="expect_text_exact", selector="h1", text=text)
                proof = broker.dispatch("demo", "engineering.verify", dict(
                    scope, base=base, edits=[edit], browser=dict(path=path, actions=[action]),
                    replay_previous_browser="revision" in scope))
                result = broker.dispatch("demo", "engineering.deliver", dict(
                    conversation=conversation, ticket=proof["ticket"]))
                archive = self.response(result["download_url"])[1]
                self.assertEqual(sha256(archive).hexdigest(), proof["archive_sha256"])
                with ZipFile(BytesIO(archive)) as files:
                    self.assertEqual(files.read(filename), edit["content"].encode())
                return result

            old = deliver(dict(conversation=conversation, fresh=True), "index.html", "Prior", "/")
            path = "/reports/current.html?view=totals&unit=kg"
            updated = deliver(dict(conversation=conversation, revision=old["revision"]),
                              "reports/current.html", "Current", path)
            self.assertEqual([c.args[2].path for c in browser.call_args_list], ["/", "/", path])
            retained = dict(conversation=conversation, revision=updated["revision"])
            broker = Broker(Path(root), SimpleNamespace(), self.service, browser=browser)
            reopened = broker.dispatch("demo", "engineering.reopen", retained)
            self.assertEqual(reopened["sha256"], updated["sha256"])
            self.assertIn(b'src="content/index.html"', self.response(old["preview_url"])[1])
            for receipt in (updated, reopened):
                wrapper = self.response(receipt["preview_url"])[1]
                self.assertIn(b'src="content/reports/current.html?view=totals&amp;unit=kg"', wrapper)
                self.assertEqual(self.response(receipt["preview_url"] + "content" + path,
                                               dest="iframe")[:2], (200, b"<h1>Current</h1>"))
            action = dict(type="fill_click_read_number", selector="#count", unchanged_selector="#limit",
                          control_selector="#sum", result_selector="#result", text="3")
            broker.dispatch("demo", "browser.check", dict(retained, check=dict(viewports=[1280], actions=[action])))
            self.assertEqual(browser.call_args.args[2].path, path)
            browser.reset_mock()
            with self.assertRaises(ExecutionError) as denied:
                broker.dispatch("demo", "browser.check", dict(
                    retained, check=dict(path="/index.html", viewports=[1280], actions=[action])))
            self.assertEqual(denied.exception.code, "page_target_required")
            browser.assert_not_called()

    def test_reverified_revision_keeps_each_tickets_own_browser_evidence(self):
        with TemporaryDirectory() as root:
            conversation = "9" * 32
            browser = Mock()
            broker = Broker(Path(root), SimpleNamespace(), self.service, browser=browser)
            scope = dict(conversation=conversation, fresh=True)
            base = broker.dispatch("demo", "engineering.inspect", scope)["base"]
            edits = [dict(path="ui/index.html", content="<h1>Live</h1>", expected_sha256=None)]
            action = dict(type="expect_text", selector="h1", text="Live")
            args = dict(scope, base=base, edits=edits, browser=dict(entry="ui", actions=[action]))
            first = None
            for suffix in (b"first", b"second", None):
                image = b"\x89PNG\r\n\x1a\n" + suffix if suffix else None
                browser.return_value = ({"passed": True, "viewports": []}, image)
                verified = broker.dispatch("demo", "engineering.verify", args)
                delivery_args = dict(conversation=conversation, ticket=verified["ticket"])
                result = broker.dispatch("demo", "engineering.deliver", delivery_args)
                self.assertEqual(result, broker.dispatch("demo", "engineering.deliver", delivery_args))
                first = first or result
                self.assertEqual(first["revision"], result["revision"])
                if image:
                    self.assertEqual(self.response(result["screenshot"]["screenshot_url"])[1], image)
                else:
                    self.assertNotIn("screenshot", result)
            retained = dict(conversation=conversation, revision=first["revision"])
            self.assertEqual(broker.dispatch("demo", "engineering.reopen", retained), first)
            interaction = dict(type="fill_click_read_number", selector="#n", unchanged_selector="#x",
                               control_selector="#button", result_selector="#out", text="8")
            check = dict(viewports=[390], actions=[interaction])
            broker.dispatch("demo", "browser.check", dict(retained, check=check))
            self.assertEqual(browser.call_args.args[2].entry, "ui")
            with self.assertRaises(ExecutionError):
                broker.dispatch("demo", "browser.check", dict(retained, check=dict(check, entry="other")))

    def test_passing_browser_on_non_html_never_issues_a_ticket_for_another_page(self):
        with TemporaryDirectory() as root:
            browser = Mock(return_value=({"passed": True, "viewports": []}, None))
            broker = Broker(Path(root), SimpleNamespace(), self.service, browser=browser)
            base = broker.dispatch("demo", "engineering.inspect", {})["base"]
            edits = [dict(path=name, content=body, expected_sha256=None)
                     for name, body in (("index.html", "Other"), ("status.txt", "Ready"))]
            action = dict(type="expect_text", selector="body", text="Ready")
            proof = broker.dispatch("demo", "engineering.verify", dict(
                base=base, edits=edits, browser=dict(path="/status.txt", actions=[action])))
            self.assertTrue(proof["browser"]["passed"])
            self.assertFalse(proof["ok"])
            self.assertEqual(proof["error"], "preview_entry_unavailable")
            self.assertNotIn("ticket", proof)

    def test_checked_directory_entry_keeps_build_scope_in_storage_and_rejects_missing_html(self):
        source = {"index.html": b"unbuilt", "dist/index.html": b"other", "dist/views/index.htm": b"checked",
                  "dist/app.js": b"script", "dist/debug.txt": b"not a document"}
        result = self.service.publish("project", source, entry="dist/index.html", checked_path="/views/?filter=%22&title=<note>",
                                      isolated_storage=True)
        wrapper = self.response(result["preview_url"])[1]
        child = re.search(rb'src="([^"]+)"', wrapper)[1].decode()
        host = urlsplit(child).netloc
        self.assertTrue(child.endswith("/content/dist/views/index.htm?filter=%22&amp;title=&lt;note&gt;"))
        self.assertEqual(self.response(child, host=host, dest="iframe")[:2], (200, b"checked"))
        prefix = child.partition("?")[0].removesuffix("dist/views/index.htm")
        self.assertEqual(self.response(prefix + "dist/app.js", host=host)[0], 200)
        self.assertEqual(self.response(prefix + "index.html", host=host, dest="iframe")[0], 404)
        for path in ("/missing/", "/debug.txt", "/%2e%2e/index.html", "//example.org/index.html"):
            with self.subTest(path=path):
                receipt = self.service.publish("project", source, entry="dist/index.html", checked_path=path)
                self.assertIsNone(receipt["preview_url"])

    def test_checked_local_assets_match_the_document_directory_and_type_before_browser(self):
        browser = Mock(return_value=({"passed": True, "viewports": []}, None))
        job = SimpleNamespace(exit_code=0, stdout="", stderr="", duration_ms=1, artifacts={})
        with TemporaryDirectory() as root:
            def verify(markup):
                broker = Broker(Path(root), SimpleNamespace(run=Mock(return_value=job)), self.service, browser=browser)
                scope = dict(conversation="8" * 32, fresh=True)
                base = broker.dispatch("demo", "engineering.inspect", scope)["base"]
                source = {"public/index.html": '<h1>Summary</h1>', "outside.js": "void 0",
                          "public/views/report.html": '<h1>Report</h1>\n' + markup,
                          "public/lib/view.mjs": "void 0", "public/views/ui/theme.css": "h1{color:navy}"}
                actions = [dict(type="navigate", path="/views/report.html"),
                           dict(type="expect_text", selector="h1", text="Report")]
                edits = [dict(path=name, content=value, expected_sha256=None) for name, value in source.items()]
                proof = broker.dispatch("demo", "engineering.verify", dict(
                    scope, base=base, edits=edits, browser=dict(entry="public", actions=actions)))
                return broker, proof

            for tag, kind in (
                ('<script src="/lib/view.mjs"></script>', "script"),
                ('<script src="../lib/missing.js?cache=redacted"></script>', "script"),
                ('<script src="../../outside.js"></script>', "script"),
                ('<script src="bad.js" src="../lib/view.mjs"></script>', "script"),
                ('<script src="../lib%2f..%2flib%2fview.mjs"></script>', "script"),
                ('<script src="%2e%2e/%2e%2e/outside.js"></script>', "script"),
                ('<script src="ui/theme.css"></script>', "script"),
                ('<script src="https://example.invalid/a.js?cache=redacted"></script>', "script"),
                ('<link rel="StyleSheet" href="/views/ui/theme.css">', "stylesheet"),
                ('<link rel="stylesheet" href="theme.css">', "stylesheet"),
                ('<link rel="stylesheet" href="../lib/view.mjs">', "stylesheet"),
            ):
                with self.subTest(tag=tag):
                    _, proof = verify(tag)
                    self.assertFalse(proof["ok"])
                    self.assertNotIn("ticket", proof)
                    self.assertIn("public/views/report.html", proof["error"])
                    self.assertIn("line 2", proof["error"])
                    self.assertIn(kind, proof["error"])
                    self.assertNotIn("redacted", str(proof))
            browser.assert_not_called()
            broker, proof = verify('<script type="module" src="../lib/view.mjs?v=2"></script>'
                           '<link href="./ui/%74heme.css#main" rel="StyleSheet">'
                           '<script type="application/json" src="/ignored.json"></script>'
                           '<script nomodule src="legacy.js"></script>'
                           '<template><script src="/unused.js"></script></template>')
            self.assertTrue(proof["ok"])
            self.assertIn("ticket", proof)
            browser.assert_called_once()

            old = broker.dispatch("demo", "engineering.deliver", dict(conversation="8" * 32, ticket=proof["ticket"]))
            scope = dict(conversation="8" * 32, revision=old["revision"])
            retained = broker.dispatch("demo", "engineering.inspect", scope)
            prior = next(row for row in retained["files"] if row["path"] == "public/views/report.html")
            broken = dict(path=prior["path"], content='<script src="/missing.js"></script>',
                          expected_sha256=prior["sha256"])
            action = dict(type="expect_text", selector="h1", text="Summary")
            result = broker.dispatch("demo", "engineering.verify", dict(
                scope, base=retained["base"], edits=[broken], replay_previous_browser=True,
                browser=dict(entry="public", actions=[action])))
            self.assertFalse(result["ok"])
            self.assertIn(prior["path"], result["error"])
            self.assertNotIn("ticket", result)
            browser.assert_called_once()
            self.assertEqual(self.response(old["preview_url"])[0], 200)

    def test_static_assets_use_built_output_and_withhold_broken_legacy_preview(self):
        built = {"dist/index.html": b'<script src="./app.js"></script><link rel="stylesheet" href="./app.css">',
                 "dist/app.js": b"void 0", "dist/app.css": b"body{}"}
        job = SimpleNamespace(exit_code=0, stdout="", stderr="", duration_ms=1, artifacts=built)
        with TemporaryDirectory() as root:
            browser = Mock(return_value=({"passed": True, "viewports": []}, None))
            broker = Broker(Path(root), SimpleNamespace(run=Mock(return_value=job)), self.service, browser=browser)
            source = {"index.html": '<script src="/source.js"></script>',
                      "package.json": '{"scripts":{"build":"fixture"}}'}
            proof = broker.dispatch("demo", "engineering.verify", dict(
                base=broker.dispatch("demo", "engineering.inspect", {})["base"],
                edits=[dict(path=name, content=value, expected_sha256=None) for name, value in source.items()],
                browser=dict(entry="dist", actions=[dict(type="expect_text", selector="body", text="App")]),
                build_outputs=list(built)))
            receipt = broker.dispatch("demo", "engineering.deliver", dict(ticket=proof["ticket"]))
            self.assertEqual(self.response(receipt["preview_url"] + "content/dist/app.js")[:2], (200, b"void 0"))
            legacy = dict(built)
            del legacy["dist/app.js"]
            old = self.service.publish("demo", legacy, entry="dist/index.html")
            self.assertIsNone(old["preview_url"])
            self.assertEqual(self.response(old["download_url"])[0], 200)

    def test_browser_storage_preview_has_its_own_origin_and_no_network_or_downloads(self):
        files = {"index.html": b"<h1>Stored notes</h1>", "app.js": b"void 0", "server.py": b"print(1)"}
        first = self.service.publish("project", files, isolated_storage=True)
        second = self.service.publish("project", files, isolated_storage=True)
        urls = []
        for publication in (first, second):
            status, wrapper, headers = self.response(publication["preview_url"])
            self.assertEqual(status, 200)
            self.assertIn(b'sandbox="allow-scripts allow-same-origin"', wrapper)
            child = re.search(rb'src="([^"]+)"', wrapper)[1].decode()
            host = urlsplit(child).netloc
            self.assertTrue(host.endswith(".localhost:45431"), host)
            urls.append(child)
            self.assertEqual(self.response(child, host=host)[0], 404)
            status, html, receipt = self.response(child, host=host, dest="iframe")
            self.assertEqual((status, html), (200, files["index.html"]))
            self.assertIn("connect-src 'none'", receipt["Content-Security-Policy"])
            self.assertIn("form-action 'none'", receipt["Content-Security-Policy"])
            self.assertIn("worker-src 'none'", receipt["Content-Security-Policy"])
            self.assertIn("frame-ancestors http://127.0.0.1:45431", receipt["Content-Security-Policy"])
            self.assertEqual(self.response(publication["download_url"], host=host)[0], 404)
            self.assertEqual(self.response("/content/server.py", host=host)[0], 404)
            self.assertEqual(self.response("/content/index.html", dest="iframe")[0], 404)
        self.assertNotEqual(urlsplit(urls[0]).netloc, urlsplit(urls[1]).netloc)

    def test_retained_storage_origin_survives_renewal_but_old_asset_token_does_not(self):
        files = {"index.html": b"<h1>Verified app</h1>"}

        def open_preview(scope):
            result = self.service.publish("project", files, isolated_storage=True, storage_scope=scope)
            wrapper = self.response(result["preview_url"])[1]
            return result["preview_url"], re.search(rb'src="([^"]+)"', wrapper)[1].decode()

        old_wrapper, old_asset = open_preview("retained-project-chat-revision")
        old_token = urlsplit(old_wrapper).path.split("/")[2]
        deadline = self.service._publications[old_token].expires
        with patch.object(delivery.time, "monotonic", return_value=deadline + 1):
            fresh_wrapper, fresh_asset = open_preview("retained-project-chat-revision")
            _, other_asset = open_preview("other-project-chat-revision")
            host = urlsplit(fresh_asset).netloc
            self.assertEqual(host, urlsplit(old_asset).netloc)
            self.assertNotEqual(host, urlsplit(other_asset).netloc)
            self.assertNotEqual(old_wrapper, fresh_wrapper)
            self.assertEqual(self.response(old_wrapper)[0], 404)
            self.assertEqual(self.response(old_asset, host=host, dest="iframe")[0], 404)
            self.assertEqual(self.response(fresh_asset, host=host, dest="iframe")[0], 200)
            self.assertEqual(self.response(other_asset, host=host, dest="iframe")[0], 404)
            self.assertEqual(self.response(fresh_asset, host=urlsplit(other_asset).netloc, dest="iframe")[0], 404)

    def test_denies_wrong_host_invalid_paths_and_expired_links(self):
        result = self.service.publish("project", {"index.html": b"test"})
        base = result["preview_url"]
        self.assertEqual(self.response(base, host="untrusted.local:45431")[0], 404)
        self.assertEqual(self.response(base + "content/%2e%2e/index.html", dest="iframe")[0], 404)
        self.assertEqual(self.response(base + "content/.env", dest="iframe")[0], 404)
        child_token = next(iter(self.service._publications))
        deadline = self.service._publications[child_token].expires
        with patch.object(delivery.time, "monotonic", return_value=deadline + 1):
            self.assertEqual(self.response(base)[0], 404)
            self.assertEqual(self.response(result["download_url"])[0], 404)

    def test_zip_refuses_unsafe_names_and_preview_stays_inside_build_directory(self):
        for path in ("../file", "/absolute.html", "nested/.env", ".git/config", "a\\b.html", "a/./b", "server.key"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.service.publish("project", {path: b"data"})
        result = self.service.publish("project", {"app.js": b"source", "dist/index.html": b"generated"},
                                      entry="dist/index.html")
        self.assertEqual(self.response(result["preview_url"] + "content/dist/index.html", dest="iframe")[0], 200)
        self.assertEqual(self.response(result["preview_url"] + "content/app.js")[0], 404)
        self.assertIsNone(self.service.publish("project", {"api.py": b"body"})["preview_url"])

    def test_screen_receipt_requires_png_and_stays_attachment_only(self):
        with self.assertRaises(ValueError):
            self.service.publish_screenshot("project", b"not a PNG")
        png = b"\x89PNG\r\n\x1a\nfixture"
        result = self.service.publish_screenshot("project", png)
        status, body, headers = self.response(result["screenshot_url"])
        self.assertEqual((status, body, headers["Content-Type"]), (200, png, "image/png"))
        self.assertIn("attachment;", headers["Content-Disposition"])
        self.assertEqual(result["sha256"], sha256(png).hexdigest())

    def test_project_and_screenshot_share_capacity_without_sharing_permissions(self):
        source = {"index.html": b"<h1>Notes</h1>"}
        png = b"\x89PNG\r\n\x1a\npaired fixture"
        with patch.object(delivery, "MAX_PUBLICATIONS", 1):
            with self.assertRaises(ValueError):
                self.service.publish("project", source, screenshot=b"invalid")
            paired = self.service.publish("project", source, screenshot=png)
            with self.assertRaisesRegex(delivery.DeliveryCapacityError, "delivery limit"):
                self.service.publish("project", source)
            with self.assertRaises(delivery.DeliveryCapacityError):
                self.service.publish_screenshot("project", png)
        screenshot = paired["screenshot"]["screenshot_url"]
        self.assertEqual(self.response(paired["preview_url"])[0], 200)
        self.assertEqual(self.response(paired["download_url"])[0], 200)
        self.assertEqual(self.response(screenshot)[1], png)
        self.assertEqual(self.response(screenshot.replace("/s/", "/d/").replace("preview.png", "project.zip"))[0], 404)
        expiry = max(item.expires for item in self.service._publications.values())
        with patch.object(delivery.time, "monotonic", return_value=expiry + 1):
            with patch.object(delivery, "MAX_PUBLICATIONS", 1):
                self.service.publish_screenshot("project", png)
            self.assertEqual(self.response(paired["preview_url"])[0], 404)
            self.assertEqual(self.response(screenshot)[0], 404)
            self.assertEqual(len(self.service._publications), 1)

    def test_paired_publication_charges_all_retained_bytes_atomically(self):
        source = {"index.html": b"<h1>Notes</h1>"}
        png = b"\x89PNG\r\n\x1a\npaired fixture"
        retained_bytes = len(delivery._zip(source)) + len(source["index.html"])
        with patch.object(delivery, "MAX_PUBLICATION_BYTES", retained_bytes):
            with self.assertRaisesRegex(delivery.DeliveryCapacityError, "byte limit"):
                self.service.publish("project", source, screenshot=png)
            accepted = self.service.publish("project", source)
            with self.assertRaises(delivery.DeliveryCapacityError):
                self.service.publish("project", source)
            self.assertEqual(self.response(accepted["preview_url"])[0], 200)
        self.assertEqual(len(self.service._publications), 1)


class DeliveryPortTests(TestCase):
    def test_retained_preview_port_survives_listener_restart_and_never_silently_moves(self):
        files = {"index.html": b"<h1>Stored work</h1>"}
        with TemporaryDirectory() as folder:
            port_file = Path(folder) / "preview-port"
            service = delivery.DeliveryService(port_file=port_file)
            try:
                first = service.publish("project", files, isolated_storage=True, storage_scope="app")
                port = urlsplit(first["preview_url"]).port
                self.assertEqual(int(port_file.read_text()), port)
            finally:
                service.close()

            with socket.socket() as occupied:
                occupied.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                occupied.bind(("127.0.0.1", port))
                occupied.listen()
                service = delivery.DeliveryService(port_file=port_file)
                try:
                    with self.assertRaisesRegex(RuntimeError, "bind the retained"):
                        service.publish("project", files)
                finally:
                    service.close()

            service = delivery.DeliveryService(port_file=port_file)
            try:
                reopened = service.publish("project", files, isolated_storage=True, storage_scope="app")
                self.assertEqual(urlsplit(reopened["preview_url"]).port, port)
                self.assertNotEqual(reopened["preview_url"], first["preview_url"])
            finally:
                service.close()


class BrowserProtocolTests(TestCase):
    def test_expect_checked_requires_a_boolean_and_cannot_replace_behavior(self):
        from execution.broker import Broker
        from execution.protocol import ExecutionError

        action = {"type": "expect_checked", "selector": "#delivery", "checked": False}
        for value in (True, False):
            step = dict(action, checked=value)
            self.assertEqual(BrowserCheck(actions=[step]).actions[0].model_dump(), step)
        for update in ({"checked": 0}, {"checked": 1}, {"checked": "false"}, {"checked": None}, {"text": "true"},
                       {"selector": "#a\n"}, {"selector": "x" * 161}, {"script": "run()"}):
            with self.subTest(update=update), self.assertRaises(ValidationError):
                BrowserCheck(actions=[dict(action, **update)])
        with self.assertRaises(ValidationError):
            BrowserCheck(actions=[{"type": "expect_checked", "selector": "#delivery"}])
        with self.assertRaises(ValidationError):
            BrowserCheck(actions=[action] * (MAX_BROWSER_ACTIONS + 1))

        with TemporaryDirectory() as root:
            broker = Broker(Path(root), Mock(), Mock())
            scope = {"conversation": "a" * 32, "fresh": True}
            base = broker.dispatch("preview", "engineering.inspect", scope)["base"]
            with self.assertRaises(ExecutionError) as denied:
                broker.dispatch("preview", "engineering.verify", {
                    **scope, "base": base, "browser": {"actions": [action]},
                    "edits": [{"path": "index.html", "content": "<input>", "expected_sha256": None}],
                })
            self.assertEqual(denied.exception.code, "checks_unavailable")
            broker.sandbox.run.assert_not_called()

    def test_checked_receipts_cannot_report_values_or_substitute_a_write(self):
        action = {"type": "expect_checked", "selector": "#delivery", "checked": True}
        check = BrowserCheck(server="node", entry="app.js", viewports=[390],
                             actions=[action, dict(action, type="set_checked")])
        namespace = {"__name__": "browser_driver_fixture"}
        exec(BROWSER_DRIVER, namespace)
        chrome = Mock()
        chrome.action.return_value = "checked_mismatch"
        chrome.navigate.return_value = 200
        chrome.evaluate.return_value = 390
        namespace["Chrome"] = Mock(return_value=chrome)
        row = namespace["run_viewport"]("chrome", 390, check.model_dump(), 999, screenshot=True)
        failure = {"type": "expect_checked", "passed": False, "failure_reason": "checked_mismatch"}
        self.assertEqual(row["checks"][1:3], [failure, {"type": "set_checked", "passed": False, "skipped": True}])
        chrome.action.assert_called_once_with(action)
        chrome.observed_text.assert_not_called()
        chrome.screenshot.assert_not_called()

        report = {"passed": False, "error": "browser_assertion_failed", "screenshot": True,
                  "isolated_backend": True, "viewports": [row]}
        sandbox = Mock()
        result = Mock(exit_code=0, duration_ms=1, artifacts={"preview.png": b"\x89PNG\r\n\x1a\nprivate"},
                      stdout=json.dumps(report), stderr="private")
        sandbox.run.return_value = result
        receipt, screenshot = check_browser(sandbox, {}, check)
        self.assertEqual(receipt["viewports"][0]["checks"][1], failure)
        self.assertIsNone(screenshot)
        self.assertIsNone(receipt["screenshot_sha256"])
        self.assertNotIn("backend_log_excerpt", receipt)
        for update in ({"observed_text": "false"}, {"checked": False}, {"expected_in_control_value": True},
                       {"passed": True}, {"failure_reason": "value_mismatch"}, {"failure_reason": "text_mismatch"},
                       {"failure_reason": None}, {"type": "set_checked", "failure_reason": "value_rejected"}):
            with self.subTest(update=update):
                row["checks"][1] = dict(failure, **update)
                result.stdout = json.dumps(report)
                self.assertEqual(check_browser(sandbox, {}, check)[0]["error"], "invalid_browser_receipt")
        row["checks"][1] = dict(failure, type="set_checked")
        result.stdout = json.dumps(report)
        write = BrowserCheck(server="node", entry="app.js", viewports=[390], actions=[dict(action, type="set_checked")] * 2)
        self.assertEqual(check_browser(sandbox, {}, write)[0]["error"], "invalid_browser_receipt")

    def test_exact_value_is_bounded_and_cannot_replace_behavior_or_reload_evidence(self):
        from execution.broker import Broker
        from execution.browser import observes_page_reload
        from execution.protocol import ExecutionError

        action = {"type": "expect_value_exact", "selector": "#amount", "text": "0"}
        for text in ("", " ", " 007 ", '"; throw new Error(); //', "x" * 256):
            step = dict(action, text=text)
            self.assertEqual(BrowserCheck(actions=[step]).actions[0].model_dump(), step)
        for update in ({"text": 0}, {"text": "\0"}, {"text": "a\nb"}, {"text": "a\rb"}, {"text": "x" * 257},
                       {"selector": ""}, {"selector": "#a\n"}, {"script": "1"}, {"type": "expect_value"}):
            with self.subTest(update=update), self.assertRaises(ValidationError):
                BrowserCheck(actions=[dict(action, **update)])
        with self.assertRaises(ValidationError):
            BrowserCheck(actions=[action] * (MAX_BROWSER_ACTIONS + 1))
        changing = dict(action, require_change=True)
        for prefix in ([], [{"type": "click", "selector": "#amount"}], [action]):
            with self.assertRaises(ValidationError):
                BrowserCheck(actions=[*prefix, changing])
        BrowserCheck(actions=[{"type": "click", "selector": "#restore"}, changing])
        plan = {"server": "static", "actions": [
            {"type": "click_expect_change", "selector": "button", "result_selector": "#amount", "text": "0"},
            {"type": "navigate", "path": "/"}, action,
        ]}
        self.assertFalse(observes_page_reload(plan))
        plan["actions"][-1] = dict(action, type="expect_text_exact")
        self.assertTrue(observes_page_reload(plan))

        with TemporaryDirectory() as root:
            broker = Broker(Path(root), Mock(), Mock())
            scope = {"conversation": "a" * 32, "fresh": True}
            base = broker.dispatch("preview", "engineering.inspect", scope)["base"]
            with self.assertRaises(ExecutionError) as denied:
                broker.dispatch("preview", "engineering.verify", {
                    **scope, "base": base, "browser": {"actions": [action]},
                    "edits": [{"path": "index.html", "content": "<input>", "expected_sha256": None}],
                })
            self.assertEqual(denied.exception.code, "checks_unavailable")
            broker.sandbox.run.assert_not_called()
            self.assertFalse(broker._tickets)

    def test_repeated_click_requires_reconfirmation_before_disposable_reload(self):
        from execution.browser import needs_disposable_storage, observes_page_reload

        def sample(text):
            return {"type": "expect_text_exact", "selector": "#level", "text": text}

        step = {"type": "click", "selector": "#step"}
        reload_page = {"type": "navigate", "path": "/"}
        changed = [sample("high"), step, sample("low")]
        repeat = [step, sample("low")]
        replay = [reload_page, sample("low")]
        for count in (1, 2):
            plan = BrowserCheck(actions=changed + repeat * count + replay).model_dump()
            self.assertTrue(needs_disposable_storage(plan))
            self.assertFalse(observes_page_reload(plan))
        for steps in ([sample("low")] + repeat * 2 + replay,
                      changed + [step] + replay,
                      changed + repeat + [sample("high")] + replay,
                      changed + repeat + [reload_page, sample("high")],
                      changed + [step, dict(sample("low"), selector="#other")] + replay,
                      changed + [dict(step, type="fill", text="low"), sample("low")] + replay,
                      changed + repeat + [dict(reload_page, path="/other"), sample("low")]):
            with self.subTest(steps=steps):
                self.assertFalse(needs_disposable_storage(BrowserCheck(actions=steps).model_dump()))

    def test_exact_value_failure_is_private_and_stops_dependent_actions(self):
        namespace = {"__name__": "browser_driver_fixture"}
        exec(BROWSER_DRIVER, namespace)
        chrome = Mock()
        chrome.action.return_value = "value_mismatch"
        chrome.navigate.return_value = 200
        chrome.evaluate.return_value = 390
        namespace["Chrome"] = Mock(return_value=chrome)
        action = {"type": "expect_value_exact", "selector": "#amount", "text": "0"}
        check = BrowserCheck(server="python", entry="app.py", viewports=[390],
                             actions=[action, {"type": "click", "selector": "button"}])
        row = namespace["run_viewport"]("chrome", 390, check.model_dump(), 999, screenshot=True)
        failure = {"type": "expect_value_exact", "passed": False, "failure_reason": "value_mismatch"}
        self.assertEqual(row["checks"][1:3], [failure, {"type": "click", "passed": False, "skipped": True}])
        chrome.action.assert_called_once_with(action)
        chrome.observed_text.assert_not_called()
        chrome.expected_in_control_value.assert_not_called()
        chrome.screenshot.assert_not_called()

        report = {"passed": False, "error": "browser_assertion_failed", "screenshot": True,
                  "isolated_backend": True, "viewports": [row]}
        sandbox = Mock()
        result = Mock(exit_code=0, duration_ms=1, artifacts={"preview.png": b"\x89PNG\r\n\x1a\nprivate"},
                      stdout=json.dumps(report), stderr="private")
        sandbox.run.return_value = result
        receipt, screenshot = check_browser(sandbox, {}, check)
        self.assertEqual(receipt["viewports"][0]["checks"][1], failure)
        self.assertIsNone(screenshot)
        self.assertIsNone(receipt["screenshot_sha256"])
        self.assertNotIn("backend_log_excerpt", receipt)
        for update in ({"observed_text": "private"}, {"expected_in_control_value": True}, {"passed": True},
                       {"failure_reason": "text_mismatch"}, {"failure_reason": None}, {"type": "expect_text_exact"}):
            with self.subTest(update=update):
                row["checks"][1] = dict(failure, **update)
                result.stdout = json.dumps(report)
                receipt, screenshot = check_browser(sandbox, {}, check)
                self.assertEqual(receipt["error"], "invalid_browser_receipt")
                self.assertIsNone(screenshot)

    def test_background_color_requires_canonical_hex_and_sanitized_receipt(self):
        action = {"type": "expect_background_color", "selector": "#swatch", "color": "#155eef"}
        check = BrowserCheck.model_validate({"viewports": [390], "actions": [action]})
        self.assertEqual(check.actions[0].model_dump(), action)
        for update in ({"color": "#155EeF"}, {"color": "#15e"}, {"color": "rgba(21,94,239,1)"},
                       {"color": "#155eef\n"}, {"color": "#155eef00"}, {"script": "doSomething()"}):
            with self.subTest(update=update), self.assertRaises(ValidationError):
                BrowserCheck.model_validate({"actions": [{**action, **update}]})

        assertion = {"type": "expect_background_color", "passed": False, "failure_reason": "color_mismatch"}
        report = {"passed": False, "error": "browser_assertion_failed", "screenshot": False,
                  "isolated_backend": False, "viewports": [{
                      "width": 390, "height": 800, "document_width": 390, "status": 200,
                      "checks": [{"type": "http_status", "passed": True}, assertion,
                                 {"type": "responsive", "passed": True}],
                  }]}
        run = Mock(exit_code=0, duration_ms=1, artifacts={}, stdout=json.dumps(report))
        sandbox = Mock()
        sandbox.run.return_value = run
        receipt, _ = check_browser(sandbox, {"index.html": b"fixture"}, check)
        self.assertEqual(receipt["viewports"][0]["checks"][1], assertion)
        assertion["observed_text"] = "arbitrary CSS"
        run.stdout = json.dumps(report)
        receipt, _ = check_browser(sandbox, {"index.html": b"fixture"}, check)
        self.assertEqual(receipt["error"], "invalid_browser_receipt")

    def test_local_action_rejects_unproven_success(self):
        action = {"type": "fill_click_read_number", "selector": "#bias", "text": "13",
                  "unchanged_selector": "#gain", "control_selector": "#sample",
                  "result_selector": "#signal", "expected": "122"}
        with self.assertRaises(ValidationError):
            BrowserCheck(actions=[action])
        check = BrowserCheck(viewports=[1280], actions=[action], require_responsive=False)
        observation = {"before": "-17", "after": "122", "unchanged_before": "9", "unchanged_after": "9"}
        step = {"type": action["type"], "passed": True}
        bitmap = b"\x89PNG\r\n\x1a\nfixture"
        report = {"passed": True, "error": None, "screenshot": True, "isolated_backend": False,
                  "viewports": [{"width": 1280, "height": 800, "document_width": 1280, "status": 200,
                                 "checks": [{"type": "http_status", "passed": True}, step]}]}
        sandbox = Mock()
        for observed, passed in ((observation, True), (None, False),
                                 (dict(observation, after="123"), False),
                                 (dict(observation, unchanged_after="10"), False),
                                 (dict(observation, after="-17"), False)):
            with self.subTest(observed=observed):
                step["observation"] = observed
                sandbox.run.return_value = SimpleNamespace(
                    exit_code=0, stdout=json.dumps(report), duration_ms=17, artifacts={"preview.png": bitmap},
                )
                receipt, _ = check_browser(sandbox, {}, check)
                self.assertIs(receipt["passed"], passed)

    def test_api_checks_require_a_dynamic_backend_and_bounded_local_json(self):
        check = {"method": "POST", "path": "/records", "status": 200,
                 "request": {"name": "sample"}, "expect": {"saved": True}}
        profile = {"server": "python", "entry": "server.py"}
        self.assertEqual(BrowserCheck(**profile, api_checks=[check]).api_checks[0].path, "/records")
        self.assertNotIn("api_checks", BrowserCheck().model_dump())
        with self.assertRaises(ValidationError):
            BrowserCheck(api_checks=[check])
        for update in ({"path": "//other.example/records"}, {"path": "/records%2F.."},
                       {"method": "GET"}, {"status": 302}, {"method": "DELETE"},
                       {"request": {"oversized": "x" * 4096}}, {"expect": float("nan")}):
            with self.subTest(update=update.keys()), self.assertRaises(ValidationError):
                BrowserCheck(**profile, api_checks=[{**check, **update}])

    def test_stateful_workflow_fits_the_action_and_receipt_bounds(self):
        actions = [
            {"type": "fill", "selector": "#date", "text": "2024-01-15"},
            {"type": "fill", "selector": "#start", "text": "22:00"},
            {"type": "fill", "selector": "#end", "text": "06:00"},
            {"type": "click", "selector": "#save"},
            {"type": "fill", "selector": "#month", "text": "2024-01"},
            {"type": "expect_text_exact", "selector": "#hours", "text": "8"},
            {"type": "navigate", "path": "/"},
            {"type": "fill", "selector": "#month", "text": "2024-01"},
            {"type": "expect_text_exact", "selector": "#hours", "text": "8"},
            {"type": "click", "selector": "#edit"},
            {"type": "fill", "selector": "#end", "text": "07:00"},
            {"type": "click", "selector": "#save"},
            {"type": "expect_text_exact", "selector": "#hours", "text": "9"},
            {"type": "click", "selector": "#delete"},
            {"type": "expect_text_exact", "selector": "#hours", "text": "0"},
        ]
        check = BrowserCheck.model_validate({"viewports": [390], "actions": actions})
        with self.assertRaises(ValidationError):
            BrowserCheck.model_validate({"actions": [actions[0]] * (MAX_BROWSER_ACTIONS + 1)})
        result = {"passed": True, "error": None, "screenshot": True, "isolated_backend": False, "viewports": [{
            "width": 390, "height": 800, "document_width": 390, "status": 200,
            "checks": [{"type": action, "passed": True} for action in
                       ("http_status", *(item["type"] for item in actions), "responsive")],
        }]}
        bitmap = b"\x89PNG\r\n\x1a\nfixture"
        response = SimpleNamespace(exit_code=0, stdout=json.dumps(result), duration_ms=17,
                                   artifacts={"preview.png": bitmap})
        sandbox = Mock()
        sandbox.run.return_value = response
        receipt, screenshot = check_browser(sandbox, {}, check)
        self.assertTrue(receipt["passed"])
        self.assertEqual(screenshot, bitmap)

    def test_input_previews_wait_for_all_viewports_and_api_checks(self):
        from base64 import b64encode
        from functools import partial

        for failure in ("mobile", "desktop", "api", "ordinary", None):
            with self.subTest(failure=failure), TemporaryDirectory() as root:
                namespace = {"__name__": "browser_driver_fixture"}
                exec(BROWSER_DRIVER, namespace)
                driver = namespace["Chrome"]
                mobile, desktop = Mock(), Mock()
                evidence = Path(root) / "evidence"
                preview = evidence / "preview.png"
                bitmap = b"\x89PNG\r\n\x1a\nfixture"
                for location, chrome in (("mobile", mobile), ("desktop", desktop)):
                    chrome.navigate.return_value = 200
                    chrome.evaluate.return_value = 380
                    chrome.action.return_value = "value_mismatch" if location == failure else True
                    if failure == "ordinary" and location == "mobile":
                        chrome.action.return_value = "text_mismatch"
                    chrome.call.return_value = {"data": b64encode(bitmap).decode("ascii")}
                    chrome.screenshot.side_effect = partial(driver.screenshot, chrome)
                chrome_lib = Mock()
                chrome_lib.CDLL.return_value.prctl.return_value = 0
                namespace.update(EVIDENCE=evidence, CHROMIUM=(__file__,), ctypes=chrome_lib,
                                 Chrome=Mock(side_effect=[mobile, desktop]), wait_for_server=Mock())

                def api_request(*_):
                    self.assertFalse(preview.exists())
                    return {"status": 200, "passed": failure != "api"}

                namespace["check_api"] = api_request
                action = "expect_text_exact" if failure == "ordinary" else "expect_value_exact"
                check = BrowserCheck(server="python", entry="app.py",
                                     actions=[{"type": action, "selector": "#amount", "text": "1"}],
                                     api_checks=[{"method": "GET", "path": "/v", "status": 200, "expect": 1}])
                report = namespace["run"](check.model_dump(), True)
                self.assertEqual(report["passed"], failure is None)
                expected_image = failure in (None, "ordinary")
                self.assertEqual(report["screenshot"], expected_image)
                self.assertEqual(preview.exists(), expected_image)
                if failure:
                    expected = "api_assertion_failed" if failure == "api" else "browser_assertion_failed"
                    self.assertEqual(report["error"], expected)
                    if failure != "api":
                        self.assertNotIn("api_results", report)
                if expected_image:
                    self.assertEqual(preview.read_bytes(), bitmap)

    def test_viewports_use_distinct_browser_profiles(self):
        namespace = {"__name__": "browser_driver_fixture"}
        exec(BROWSER_DRIVER, namespace)
        mobile, desktop = Mock(), Mock()
        for chrome in (mobile, desktop):
            chrome.navigate.return_value = 200
            chrome.evaluate.return_value = 380
        launch = Mock(side_effect=[mobile, desktop])
        namespace["Chrome"] = launch
        spec = {"path": "/", "actions": [], "require_responsive": True}
        self.assertEqual(namespace["run_viewport"]("chrome", 390, spec, 999, screenshot=False)["width"], 390)
        self.assertEqual(namespace["run_viewport"]("chrome", 1280, spec, 999, screenshot=True)["width"], 1280)
        self.assertNotEqual(launch.call_args_list[0].args[1], launch.call_args_list[1].args[1])
        mobile.screenshot.assert_not_called()
        desktop.screenshot.assert_called_once()
        mobile.close.assert_called_once()
        desktop.close.assert_called_once()

    def test_browser_awaits_the_expected_committed_document(self):
        namespace = {"__name__": "browser_driver_fixture"}
        exec(BROWSER_DRIVER, namespace)
        chrome = object.__new__(namespace["Chrome"])
        chrome.deadline = float("inf")
        chrome.documents = {}

        def command(method, _params=None):
            if method == "Page.navigate":
                chrome.documents["page", "new"] = 200
                return {"frameId": "page", "loaderId": "new"}
            self.assertEqual(method, "Page.getFrameTree")
            loader = "old" if chrome.call.call_count == 2 else "new"
            return {"frameTree": {"frame": {"id": "page", "loaderId": loader}}}

        chrome.call = Mock(side_effect=command)
        chrome.evaluate = Mock(return_value=True)
        namespace["time"] = Mock()
        namespace["time"].monotonic.return_value = 0
        self.assertEqual(chrome.navigate("/"), 200)
        self.assertEqual([entry.args[0] for entry in chrome.call.call_args_list],
                         ["Page.navigate", "Page.getFrameTree", "Page.getFrameTree"])
        chrome.evaluate.assert_called_once()

    def test_live_change_requires_new_exact_text_and_clicks_once(self):
        step = {"type": "click_expect_change", "selector": "#action",
                "result_selector": "#selection", "text": "ready"}
        self.assertEqual(BrowserCheck(actions=[step]).actions[0].result_selector, "#selection")
        for before, after, expected in (("waiting", "ready", True),
                                        ("ready", "ready", "text_unchanged"),
                                        (False, "ready", True),
                                        ("waiting", False, "control_hidden"),
                                        ("waiting", "other", "text_mismatch")):
            with self.subTest(before=before, after=after):
                namespace = {"__name__": "browser_driver_fixture"}
                exec(BROWSER_DRIVER, namespace)
                chrome = object.__new__(namespace["Chrome"])
                chrome.deadline = float("inf")
                chrome.evaluate = Mock(side_effect=[[before], [after]])
                namespace["time"] = Mock()
                namespace["time"].monotonic.side_effect = [0, 0.1, 2]
                self.assertEqual(chrome.action(step), expected)
                self.assertEqual(chrome.evaluate.call_count, 2)
                self.assertIn("control.click()", chrome.evaluate.call_args_list[0].args[0])
                self.assertNotIn(".click()", chrome.evaluate.call_args_list[1].args[0])

    def test_browser_reaps_adopted_children_between_viewports(self):
        namespace = {"__name__": "browser_driver_fixture"}
        exec(BROWSER_DRIVER, namespace)
        chrome = object.__new__(namespace["Chrome"])
        chrome.pid, chrome.reader, chrome.writer = 42, 10, 11
        process = Mock()
        process.waitpid.side_effect = [(42, 0), (43, 0), ChildProcessError]
        namespace["os"] = process

        chrome.close()

        self.assertEqual(process.waitpid.call_args_list, [call(42, 0), call(-42, 0), call(-42, 0)])

    def test_dependent_checks_stop_after_first_failure_without_losing_evidence(self):
        namespace = {"__name__": "browser_driver_fixture"}
        exec(BROWSER_DRIVER, namespace)
        run_actions = namespace["run_actions"]
        actions = [{"type": "click"}, {"type": "expect_text", "selector": "#total"}, {"type": "click"}]
        chrome = Mock()
        chrome.observed_text.return_value = "16 hours"
        chrome.action.side_effect = [True, "text_mismatch", AssertionError("must not run after failed assertion")]
        self.assertEqual(run_actions(chrome, actions), [
            {"type": "click", "passed": True},
            {"type": "expect_text", "passed": False, "failure_reason": "text_mismatch",
             "observed_text": "16 hours"},
            {"type": "click", "passed": False, "skipped": True},
        ])
        self.assertEqual(chrome.action.call_count, 2)
        chrome.observed_text.assert_called_once_with("#total")
        chrome.reset_mock()
        chrome.action.side_effect = ["selector_missing", AssertionError("must skip dependent actions")]
        self.assertEqual(run_actions(chrome, actions)[0], {
            "type": "click", "passed": False, "failure_reason": "selector_missing",
        })
        self.assertEqual(chrome.action.call_count, 1)
        chrome.observed_text.assert_not_called()
        chrome.reset_mock()
        chrome.action.side_effect = [True, True, True]
        self.assertTrue(all(item["passed"] for item in run_actions(chrome, actions)))
        self.assertEqual(chrome.action.call_count, 3)

        label = {"type": "expect_text_exact", "selector": "#status", "text": "Ready"}
        style = {"type": "expect_font_size", "selector": "#status", "pixels": 16}
        for next_step, measured in (
                (style, True), (dict(style, selector="#other"), False),
                ({"type": "expect_value_exact", "selector": "#status", "text": "x"}, False),
                ({"type": "click", "selector": "#status"}, False)):
            with self.subTest(next_step=next_step):
                chrome = Mock()
                chrome.action.side_effect = ["control_hidden", True]
                rows = run_actions(chrome, [label, next_step, style, {"type": "click"}])
                self.assertEqual(rows[0]["failure_reason"], "control_hidden")
                self.assertIs(rows[1]["passed"], measured)
                self.assertTrue(all(row["skipped"] for row in rows[1 + int(measured):]))
                self.assertEqual(chrome.action.call_count, 1 + int(measured))
                chrome.observed_text.assert_not_called()

    def test_readonly_control_value_is_diagnostic_only_for_an_unchanged_result(self):
        namespace = {"__name__": "browser_driver_fixture"}
        exec(BROWSER_DRIVER, namespace)
        chrome = Mock()
        chrome.action.side_effect = ["text_unchanged", AssertionError("do not run dependent actions")]
        chrome.observed_text.return_value = ""
        chrome.expected_in_control_value.return_value = True
        action = {"type": "click_expect_change", "selector": "#calculate",
                  "result_selector": "#estimate", "text": "ready"}

        self.assertEqual(namespace["run_actions"](chrome, [action, {"type": "click"}]), [
            {"type": "click_expect_change", "passed": False, "failure_reason": "text_unchanged",
             "observed_text": "", "expected_in_control_value": True},
            {"type": "click", "passed": False, "skipped": True},
        ])
        chrome.observed_text.assert_called_once_with("#estimate")
        chrome.expected_in_control_value.assert_called_once_with(action)

    def test_browser_denies_external_navigation_and_untyped_actions(self):
        for record in (
            {"path": "https://example.invalid/"}, {"path": "//example.invalid"},
            {"path": "/%5c%5cexample.invalid"}, {"path": "/%2e%2e/secret"},
            {"server": "python", "entry": "../../host.py"}, {"entry": "/tmp"},
            {"actions": [{"type": "evaluate", "script": "console.log(1)"}]},
            {"actions": [{"type": "click", "selector": "button", "text": "extra field"}]},
            {"actions": [{"type": "expect_text", "selector": "button", "text": " "}]},
            {"actions": [{"type": "navigate", "path": "file:///etc/passwd"}]},
            {"viewports": [390, 390]}, {"viewports": [100000]},
        ):
            with self.subTest(record=record), self.assertRaises(ValidationError):
                BrowserCheck.model_validate(record)
        compile(BROWSER_DRIVER, "<sandbox browser driver>", "exec")

    def test_typed_click_fill_and_result_require_real_receipt_fields(self):
        check = BrowserCheck.model_validate({"viewports": [390], "actions": [
            {"type": "fill", "selector": "input", "text": "note"}, {"type": "click", "selector": "button"},
            {"type": "expect_text", "selector": "p", "text": "note"},
        ]})
        result = {"passed": True, "error": None, "screenshot": True, "isolated_backend": False, "viewports": [{
            "width": 390, "height": 800, "document_width": 390, "status": 200,
            "checks": [{"type": action, "passed": True} for action in
                       ("http_status", "fill", "click", "expect_text", "responsive")],
        }]}
        bitmap = b"\x89PNG\r\n\x1a\nfixture"
        response = SimpleNamespace(exit_code=0, stdout=json.dumps(result), duration_ms=17,
                                   artifacts={"preview.png": bitmap})
        sandbox = Mock()
        sandbox.run.return_value = response
        receipt, screenshot = check_browser(sandbox, {"index.html": b"data"}, check)
        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["screenshot_sha256"], sha256(bitmap).hexdigest())
        self.assertEqual(screenshot, bitmap)
        self.assertEqual(sandbox.run.call_args.args[1][0], "browser")
        self.assertEqual(json.loads(sandbox.run.call_args.args[1][1])["actions"][0]["type"], "fill")

        result["viewports"][0]["checks"][1]["passed"] = False
        response.stdout = json.dumps(result)
        receipt, screenshot = check_browser(sandbox, {}, check)
        self.assertEqual(receipt["error"], "invalid_browser_receipt")
        self.assertIsNone(screenshot)

        checks = result["viewports"][0]["checks"]
        result.update(passed=False, error="browser_assertion_failed")
        checks[1]["failure_reason"] = "selector_missing"
        checks[2].update(passed=False, skipped=True)
        checks[3].update(passed=False, skipped=True)
        response.stdout = json.dumps(result)
        receipt, _ = check_browser(sandbox, {}, check)
        self.assertEqual(receipt["viewports"][0]["checks"][1]["failure_reason"], "selector_missing")
        self.assertNotIn("failure_reason", receipt["viewports"][0]["checks"][2])

        checks[2]["failure_reason"] = "control_disabled"
        response.stdout = json.dumps(result)
        receipt, _ = check_browser(sandbox, {}, check)
        self.assertEqual(receipt["error"], "invalid_browser_receipt")
        response.stdout = json.dumps({"passed": False, "error": "chromium_unavailable", "screenshot": False,
                                      "viewports": [], "isolated_backend": False})
        response.artifacts = {}
        receipt, screenshot = check_browser(sandbox, {}, check)
        self.assertEqual(receipt["error"], "chromium_unavailable")
        self.assertIsNone(screenshot)

    def test_broker_accepts_control_value_diagnostic_only_for_failed_text(self):
        check = BrowserCheck(viewports=[390], require_responsive=False, actions=[
            {"type": "expect_text_exact", "selector": "#estimate", "text": "ready"},
        ])
        row = {"type": "expect_text_exact", "passed": False, "failure_reason": "text_mismatch",
               "expected_in_control_value": True}
        report = {"passed": False, "error": "browser_assertion_failed", "screenshot": False,
                  "isolated_backend": False, "viewports": [{
                      "width": 390, "height": 800, "document_width": 390, "status": 200,
                      "checks": [{"type": "http_status", "passed": True}, row],
                  }]}
        sandbox = Mock()
        outcome = SimpleNamespace(exit_code=0, duration_ms=1, artifacts={}, stdout=json.dumps(report))
        sandbox.run.return_value = outcome

        receipt, _ = check_browser(sandbox, {}, check)
        self.assertFalse(receipt["passed"])
        self.assertTrue(receipt["viewports"][0]["checks"][1]["expected_in_control_value"])
        for fields in ({"passed": True}, {"failure_reason": "selector_missing"}, {"skipped": True}):
            with self.subTest(fields=fields):
                report["viewports"][0]["checks"][1] = dict(row, **fields)
                outcome.stdout = json.dumps(report)
                receipt, _ = check_browser(sandbox, {}, check)
                self.assertEqual(receipt["error"], "invalid_browser_receipt")

    def test_dynamic_browser_requires_attested_backend_split(self):
        check = BrowserCheck(server="python", entry="app.py", viewports=[390])
        bitmap = b"\x89PNG\r\n\x1a\nfixture"
        report = {"passed": True, "error": None, "screenshot": True, "isolated_backend": False, "viewports": [{
            "width": 390, "height": 800, "document_width": 390, "status": 200,
            "checks": [{"type": "http_status", "passed": True}, {"type": "responsive", "passed": True}],
        }]}
        sandbox = Mock()
        outcome = SimpleNamespace(exit_code=0, stdout=json.dumps(report), duration_ms=10,
                                  artifacts={"preview.png": bitmap})
        sandbox.run.return_value = outcome
        receipt, png = check_browser(sandbox, {}, check)
        self.assertFalse(receipt["passed"])
        self.assertIsNone(png)

        report["isolated_backend"] = True
        outcome.stdout = json.dumps(report)
        receipt, png = check_browser(sandbox, {}, check, wheels={"example.whl": b"trusted fixture"})
        self.assertTrue(receipt["passed"])
        self.assertTrue(receipt["isolated_backend"])
        self.assertEqual(png, bitmap)
        self.assertEqual(sandbox.run.call_args.kwargs["wheels"], {"example.whl": b"trusted fixture"})
        with self.assertRaises(ValueError):
            check_browser(sandbox, {}, BrowserCheck(), wheels={"example.whl": b"trusted fixture"})


_PREVIEW_TEST_IMAGE = os.environ.get("RELAY_TEST_PRIVATE_SERVICE_IMAGE")


@skipUnless(_PREVIEW_TEST_IMAGE, "set the preinstalled OCI image to test the preview policy")
class PreviewBrowserOCITests(TestCase):
    def test_text_proof_needs_rendered_output_and_reachable_controls(self):
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        button = '<button id="pick">Pick</button>'
        click = {"type": "click_expect_change", "selector": "#pick", "result_selector": "#out", "text": "Blue"}
        exact = {"type": "expect_text_exact", "selector": "#out", "text": "Blue"}
        script = (b"document.querySelector('#pick').onclick=()=>{const out=document.querySelector('#out');"
                  b"out.hidden=false;out.textContent='Blue'}")
        for source, actions, failure in (
            ('<p id="out" hidden>Blue</p>', [exact], "control_hidden"),
            ('<p id="out">Red<span hidden>Blue</span></p>', [dict(exact, type="expect_text")], "text_mismatch"),
            ('<p id="out" style="height:0;overflow:hidden">Blue</p>', [exact], "text_mismatch"),
            ('<p id="out">Bl<span style="display:contents">ue</span></p>', [exact], None),
            ('<p id="out" style="position:fixed;inset:0;z-index:3;margin:0">Red</p>', [click], "control_hidden"),
            ('<div inert><input id="out"></div>', [dict(exact, type="fill")], "control_hidden"),
            ('<style>#pick{margin-top:1600px}</style><p id="out">Red</p>', [click], None),
            ('<p id="out" style="visibility:hidden">Red</p>', [click], "control_hidden"),
            ('<input id="out" hidden>', [dict(exact, type="fill")], "control_hidden"),
            ('<p id="out" hidden>Blue</p>', [click, exact], None),
            ('<p id="out"></p>', [dict(exact, text=""), click], None),
        ):
            with self.subTest(source=source, actions=actions):
                files = {"index.html": (button + source + '<script src="ui.js"></script>').encode(),
                         "ui.js": script}
                report, _ = check_browser(sandbox, files, BrowserCheck(viewports=[390], actions=actions))
                self.assertEqual(report["passed"], failure is None, report)
                self.assertEqual(report["viewports"][0]["checks"][1].get("failure_reason"), failure)

        # The browser can identify a throwing script even when syntax is valid.
        # A thrown value, message or sourceURL must never enter the receipt.
        for script_mode, annotation, found in (
                (b' crossorigin="anonymous"', b"", True),
                (b' crossorigin="anonymous"', b"\n//# sourceURL=https://example.org/decoy.js", False),
                (b"", b"", False)):
            # Chromium redacts cross-origin script errors in opaque documents.
            files = {"nested/index.html": (b'<button id="pick">Go</button><p id="out"></p>'
                                           b'<script src="ui.js"' + script_mode + b'></script>')}
            files["nested/ui.js"] = (b'document.getElementById("pick").onclick = function() {\n'
                                     b'  throw new TypeError("private-throw-value");\n};') + annotation
            report, _ = check_browser(sandbox, files, BrowserCheck(entry="nested", viewports=[390], actions=[click]))
            self.assertFalse(report["passed"])
            diagnostic = report["viewports"][0].get("script_error")
            self.assertEqual(diagnostic, {"kind": "TypeError", "path": "nested/ui.js", "line": 2} if found else None)
            self.assertNotIn("private-throw-value", json.dumps(report))
            self.assertNotIn("decoy", json.dumps(report))

    def test_expect_checked_reads_live_state_without_clicking_or_dispatching_events(self):
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        page = (b'<input id="flag" type="checkbox" checked><output id="events">0</output>'
                b'<button id="clear">Clear</button><script src="app.js"></script>')
        script = b"""const flag = document.querySelector('#flag');
        const events = document.querySelector('#events');
        for (const name of ['click', 'input', 'change']) {
            flag.addEventListener(name, () => events.textContent = String(Number(events.textContent) + 1));
        }
        document.querySelector('#clear').onclick = () => { flag.checked = false; };"""
        expect = {"type": "expect_checked", "selector": "#flag", "checked": True}
        count = {"type": "expect_text_exact", "selector": "#events", "text": "0"}
        check = BrowserCheck(actions=[
            expect, {"type": "click", "selector": "#clear"}, dict(expect, checked=False), count,
            dict(expect, type="set_checked"), expect, expect, dict(count, text="3"),
        ])
        report, png = check_browser(sandbox, {"index.html": page, "app.js": script}, check)
        self.assertTrue(report["passed"], report)
        self.assertIsNotNone(png)
        for row in report["viewports"]:
            self.assertEqual(row["checks"][3], {"type": "expect_checked", "passed": True})

    def test_expect_checked_denies_ambiguous_hidden_disabled_wrong_and_mixed_controls(self):
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        step = {"type": "expect_checked", "selector": "#flag", "checked": True}
        box = '<input id="flag" type="checkbox" checked>'
        for markup, action, reason in (
            (box, dict(step, checked=False), "checked_mismatch"),
            (box, dict(step, selector="#absent"), "selector_missing"),
            (box + box, step, "selector_ambiguous"),
            ('<div hidden>' + box + '</div>', step, "control_hidden"),
            ('<fieldset disabled>' + box + '</fieldset>', step, "control_disabled"),
            ('<input id="flag" type="radio" checked>', step, "control_not_fillable"),
            (box + '<script src="mixed.js"></script>', step, "checked_mismatch"),
            (box, {"type": "expect_text_exact", "selector": "#flag", "text": "true"}, "text_mismatch"),
        ):
            with self.subTest(markup=markup, action=action):
                plan = BrowserCheck(viewports=[390], actions=[action])
                source = {"index.html": markup.encode(), "mixed.js": b"document.querySelector('#flag').indeterminate = true;"}
                receipt, png = check_browser(sandbox, source, plan)
                self.assertFalse(receipt["passed"], receipt)
                result = receipt["viewports"][0]["checks"][1]
                self.assertEqual(result["failure_reason"], reason)
                if action["type"] == "expect_checked":
                    self.assertEqual(result, {"type": "expect_checked", "passed": False, "failure_reason": reason})
                    self.assertIsNone(png)

    def test_exact_value_reads_live_input_and_blocks_regressed_replay(self):
        from execution.broker import Broker
        from execution.engineering_checks import verification_digest

        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        with TemporaryDirectory() as root:
            publication = Mock()
            publication.publish.return_value = {}
            broker = Broker(Path(root), sandbox, publication)
            scope = {"conversation": "a" * 32, "fresh": True}
            html = ('<h1>Meter</h1><input id="amount" type="number" value="0">'
                    '<input id="query" type="search"><input id="label" value=" 007 ">')
            amount = {"type": "expect_value_exact", "selector": "#amount", "text": "0"}
            literal = '"; document.querySelector("h1").textContent="changed"; //'
            heading = {"type": "expect_text_exact", "selector": "h1", "text": "Meter"}
            actions = [amount, dict(amount, selector="#label", text=" 007 "), dict(amount, selector="#query", text=""),
                       dict(amount, type="fill", selector="#query", text=literal),
                       dict(amount, selector="#query", text=literal), dict(amount, type="fill", text="7"),
                       dict(amount, text="7"), heading]
            request = {**scope, "base": broker.dispatch("preview", "engineering.inspect", scope)["base"],
                       "edits": [{"path": "index.html", "content": html, "expected_sha256": None}],
                       "browser": {"actions": actions, "viewports": [390, 1280]}}
            proof = broker.dispatch("preview", "engineering.verify", request)
            self.assertTrue(proof["ok"], proof)
            self.assertEqual(proof["verification_sha256"], verification_digest("preview", request, []))
            self.assertTrue(proof["browser"]["screenshot_sha256"])
            delivered = broker.dispatch("preview", "engineering.deliver",
                                        {"ticket": proof["ticket"], "conversation": scope["conversation"]})
            retained = {"conversation": scope["conversation"], "revision": delivered["revision"]}
            replay = broker.dispatch("preview", "engineering.verify", {
                **retained, "base": broker.dispatch("preview", "engineering.inspect", retained)["base"],
                "edits": [{"path": "index.html", "content": html.replace('value="0"', 'value="87654321"'),
                           "expected_sha256": sha256(html.encode()).hexdigest()}],
                "replay_previous_browser": True, "browser": {"actions": [heading]},
            })
            self.assertFalse(replay["ok"])
            self.assertEqual(replay["error"], "retained_browser_replay_failed")
            self.assertNotIn("ticket", replay)
            self.assertNotIn("87654321", json.dumps(replay))
            failed = replay["browser_replays"][0]
            self.assertIsNone(failed["screenshot_sha256"])
            self.assertEqual(failed["viewports"][0]["checks"][1]["failure_reason"], "value_mismatch")
            publication.publish.assert_called_once()

    def test_input_failure_on_a_single_viewport_keeps_the_reason_and_no_preview(self):
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        files = {"index.html": b"""<!doctype html><meta name="viewport" content="width=device-width">
                 <input id="amount" value="0"><script src="screen.js"></script>""",
                 "screen.js": b"if (innerWidth < 600) document.querySelector('#amount').value = '451029';"}
        action = {"type": "expect_value_exact", "selector": "#amount", "text": "0"}
        for widths in ([390, 1280], [1280, 390], [1280]):
            with self.subTest(widths=widths):
                check = BrowserCheck(viewports=widths, actions=[action])
                receipt, png = check_browser(sandbox, files, check)
                self.assertEqual(receipt["passed"], 390 not in widths, receipt)
                self.assertEqual([v["width"] for v in receipt["viewports"]], widths, receipt)
                if len(widths) == 1:
                    self.assertTrue(png)
                    self.assertEqual(receipt["screenshot_sha256"], sha256(png).hexdigest())
                else:
                    self.assertEqual(receipt["error"], "browser_assertion_failed")
                    self.assertIsNone(png)
                    self.assertIsNone(receipt["screenshot_sha256"])
                    self.assertNotIn("451029", json.dumps(receipt))
                    steps = {v["width"]: v["checks"][1] for v in receipt["viewports"]}
                    self.assertEqual(steps[390]["failure_reason"], "value_mismatch")
                    self.assertTrue(steps[1280]["passed"])

        change = BrowserCheck(viewports=[390], actions=[
            {"type": "click", "selector": ".restore"},
            {"type": "expect_value_exact", "selector": "#saved", "text": "ready", "require_change": True},
            {"type": "expect_text_exact", "selector": "#count", "text": "1"},
        ])
        for initial, result, reason in (("other", "ready", None), ("ready", "ready", "value_unchanged"),
                                        ("other", "private-decoy", "value_mismatch")):
            page = (f'<input id="saved" value="{initial}"><div id="count">0</div>'
                    f'<button class="restore" onclick="count.textContent++;saved.value=\'{result}\'">Load</button>'
                    '<button class="restore" onclick="count.textContent=99">Other</button>')
            receipt, png = check_browser(sandbox, {"index.html": page.encode()}, change)
            self.assertIs(receipt["passed"], reason is None, receipt)
            if reason:
                steps = receipt["viewports"][0]["checks"]
                self.assertIn(reason, [row.get("failure_reason") for row in steps])
                self.assertEqual(steps[3], {"type": "expect_text_exact", "passed": False, "skipped": True})
                self.assertIsNone(png)
                self.assertNotIn("private-decoy", json.dumps(receipt))

    def test_input_preview_with_a_failed_backend_api_check_stays_private(self):
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        source = b"""from http.server import BaseHTTPRequestHandler, HTTPServer
class Server(BaseHTTPRequestHandler):
    def do_GET(self):
        api = self.path == "/state"
        self.send_response(200)
        self.send_header("Content-Type", "application/json" if api else "text/html")
        self.end_headers()
        self.wfile.write(b'{"count":3}' if api else b'<input id="amount" value="3">')
HTTPServer(("127.0.0.1",4173), Server).serve_forever()
"""
        check = BrowserCheck(server="python", entry="app.py", viewports=[390],
                             actions=[{"type": "expect_value_exact", "selector": "#amount", "text": "3"}],
                             api_checks=[{"method": "GET", "path": "/state", "status": 200, "expect": {"count": 4}}])
        report, png = check_browser(sandbox, {"app.py": source}, check)
        self.assertFalse(report["passed"])
        self.assertEqual(report["error"], "api_assertion_failed", report)
        self.assertTrue(report["viewports"][0]["checks"][1]["passed"])
        self.assertIsNone(png)
        self.assertIsNone(report["screenshot_sha256"])
        self.assertNotIn("backend_log_excerpt", report)

    def test_exact_value_denies_unsafe_inputs_and_preserves_text_semantics(self):
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        action = {"type": "expect_value_exact", "selector": "input", "text": "7"}
        for markup, step, reason in (
            ('<input type="password" value="7">', action, "control_not_fillable"),
            ('<input type="file">', dict(action, text=""), "control_not_fillable"),
            ('<input type="unknown" value="7">', action, "control_not_fillable"),
            ('<input type="hidden" value="7">', action, "control_hidden"),
            ('<input readonly value="7">', action, "control_disabled"),
            ('<fieldset disabled><input value="7"></fieldset>', action, "control_disabled"),
            ('<input value="7"><input value="7">', action, "selector_ambiguous"),
            ('<input value=" 7 ">', action, "value_mismatch"),
            ('<input value="7">', dict(action, type="expect_text_exact"), "text_mismatch"),
        ):
            with self.subTest(markup=markup):
                plan = BrowserCheck(viewports=[390], actions=[step])
                receipt, png = check_browser(sandbox, {"index.html": markup.encode()}, plan)
                self.assertFalse(receipt["passed"], receipt)
                self.assertEqual(receipt["viewports"][0]["checks"][1]["failure_reason"], reason)
                if step["type"] == "expect_value_exact":
                    self.assertIsNone(png)

    def test_draft_probe_reads_visible_effect_without_publication(self):
        from execution.broker import Broker

        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        with TemporaryDirectory() as root:
            publication = Mock()
            broker = Broker(Path(root), sandbox, publication)
            scope = {"conversation": "a" * 32, "fresh": True}
            base = broker.dispatch("preview", "engineering.inspect", scope)["base"]
            files = {"index.html": '<button id="run">Run</button><output id="value">idle</output>'
                                   '<script src="page.js"></script>',
                     "page.js": "document.querySelector('#run').onclick = () => "
                                "document.querySelector('#value').textContent = 'updated';"}
            report = broker.dispatch("preview", "engineering.explore", {
                **scope, "base": base,
                "edits": [{"path": path, "content": text, "expected_sha256": None} for path, text in files.items()],
                "action": {"name": "browser", "selector": "#value", "check": {
                    "viewports": [390], "actions": [{"type": "click", "selector": "#run"}]}},
            })
            self.assertTrue(report["ok"], report)
            self.assertEqual(report["observed_text"], "updated")
            self.assertFalse(publication.mock_calls)
            self.assertFalse(broker._tickets)

    def test_hidden_expectation_rejects_any_visible_match(self):
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        plan = BrowserCheck.model_validate({
            "viewports": [390], "actions": [{"type": "expect_hidden", "selector": ".filtered"}],
        })
        source = b'<p class="filtered" hidden>First</p><p class="filtered" hidden>Second</p>'
        good, _ = check_browser(sandbox, {"index.html": source}, plan)
        self.assertTrue(good["passed"], good)
        bad, _ = check_browser(sandbox, {"index.html": source.removesuffix(b" hidden>Second</p>") + b">Second</p>"}, plan)
        self.assertFalse(bad["passed"], bad)
        self.assertEqual(bad["viewports"][0]["checks"][1]["failure_reason"], "control_visible")

    def test_checkbox_state_is_idempotent_and_does_not_fill_text(self):
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        page = b'<input type="checkbox" id="option"><output id="state">off</output><script src="app.js"></script>'
        script = b"""document.querySelector('#option').onchange = event => {
            document.querySelector('#state').textContent = event.target.checked ? 'on' : 'off';
        };"""
        actions = []
        for state in (True, True, False):
            actions.extend([
                {"type": "set_checked", "selector": "#option", "checked": state},
                {"type": "expect_text_exact", "selector": "#state", "text": "on" if state else "off"},
            ])
        check = BrowserCheck.model_validate({"viewports": [390], "actions": actions})
        report, _ = check_browser(sandbox, {"index.html": page, "app.js": script}, check)
        self.assertTrue(report["passed"], report)
        invalid, _ = check_browser(sandbox, {"index.html": page.replace(b'type="checkbox"', b'type="text"'),
                                             "app.js": script}, check)
        self.assertFalse(invalid["passed"], invalid)
        self.assertEqual(invalid["viewports"][0]["checks"][1]["failure_reason"], "control_not_fillable")

    def test_reload_checks_saved_list_entries_in_order_before_clearing(self):
        from orchestration.engineering import Design, EngineeringRun

        goal = ("Build a browser recipe box with Add and Clear buttons. "
                "Keep saved recipes after refreshing the page.")
        draft = Design(design="Recipe list", browser={"actions": [
            ["fill", "#name", "Lemon"], ["click", "#add"], ["expect_text_exact", "#items", "Lemon"],
            ["fill", "#name", "Orange"], ["click_expect_change", "#add", "#items", "Lemon\nOrange"],
            ["click_expect_change", "#clear", "#items", ""],
        ]})
        plan = EngineeringRun._check_delivery_design(
            draft.model_dump(), goal, require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        check = BrowserCheck.model_validate({**plan["browser"], "viewports": [390]})
        self.assertFalse(check.require_storage_fallback)
        extended = EngineeringRun._check_delivery_design(
            draft.model_dump(), goal + " Work in memory without access to localStorage.",
            require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        fallback = BrowserCheck.model_validate({**extended["browser"], "viewports": [390]})
        self.assertTrue(fallback.require_storage_fallback)
        self.assertTrue(fallback.transient_prefix)
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        page = b"""<input id="name"><button id="add">Add</button><button id="clear">Clear</button>
        <ul id="items"></ul><script src="app.js"></script>"""
        script = b"""
        const get = id => document.getElementById(id);
        let names = JSON.parse(localStorage.getItem("recipes") || "[]");
        function render() {
            const rows = names.map(name => {
                const item = document.createElement("li");
                item.textContent = name;
                return item;
            });
            get("items").replaceChildren(...rows);
        }
        function save() {
            localStorage.setItem("recipes", JSON.stringify(names));
            render();
        }
        get("add").onclick = () => { names.push(get("name").value); save(); };
        get("clear").onclick = () => { names = []; save(); };
        render();
        """
        for source, expected in (
            (script, None),
            (script.replace(b'localStorage.setItem("recipes", JSON.stringify(names));', b""), 4),
            (script.replace(b"replaceChildren(...rows)", b"replaceChildren(...rows.reverse())"), 6),
        ):
            with self.subTest(failure_at=expected):
                report, _ = check_browser(sandbox, {"index.html": page, "app.js": source}, check)
                self.assertEqual(report["passed"], expected is None, report)
                if expected is not None:
                    self.assertEqual(report["viewports"][0]["checks"][expected]["failure_reason"],
                                     "text_mismatch", report)

        from execution.browser import needs_disposable_storage, observes_page_reload
        first = {"type": "expect_text_exact", "selector": "#items", "text": "Lemon"}
        second = dict(first, text="Lemon\nOrange")
        sequence = [{"type": "fill", "selector": "#name", "text": "Lemon"},
                    {"type": "click", "selector": "#add"}, first, {"type": "fill", "selector": "#name", "text": "Orange"},
                    {"type": "click", "selector": "#add"}, second, {"type": "navigate", "path": "/"}, second]
        plain = BrowserCheck(actions=sequence, viewports=[390])
        self.assertFalse(observes_page_reload(plain.model_dump()))
        self.assertTrue(needs_disposable_storage(plain.model_dump()))
        for steps in (sequence[:3] + sequence[5:], sequence[:5] + [first, sequence[6], first],
                      sequence[:6] + [dict(sequence[6], path="/elsewhere"), second],
                      sequence[:6] + [first] + sequence[6:]):
            self.assertFalse(needs_disposable_storage(BrowserCheck(actions=steps).model_dump()))
        for suffix in ([first], [dict(second, type="expect_text")], [dict(second, selector="#different")],
                       [{"type": "click", "selector": "#add"}, second]):
            self.assertFalse(needs_disposable_storage(BrowserCheck(actions=sequence[:-1] + suffix).model_dump()))
        for body, passed in ((script, True), (script.replace(b'localStorage.setItem("recipes", JSON.stringify(names));',
                                                            b""), False)):
            report, _ = check_browser(sandbox, {"index.html": page, "app.js": body}, plain)
            self.assertIs(report["passed"], passed, report)

        # Both versions support persistence. Only the guarded version can also
        # interact when even the initial storage property access throws.
        guarded = (script.replace(b"let names = JSON.parse", b"let names = []; try { names = JSON.parse")
                   .replace(b'|| "[]");', b'|| "[]"); } catch {}')
                   .replace(b"localStorage.setItem(", b"try { localStorage.setItem(")
                   .replace(b"stringify(names));", b"stringify(names)); } catch {}"))
        for source, passed in ((script, False), (guarded, True)):
            report, png = check_browser(sandbox, {"index.html": page, "app.js": source}, fallback)
            self.assertIs(report["passed"], passed, report)
            if passed:
                self.assertEqual(report.get("storage_fallback"), "verified")
            else:
                self.assertIsNone(png)
                self.assertEqual(report["error"], "storage_fallback_failed")

    def test_sqlite_list_rejects_a_store_that_only_survives_page_reload(self):
        from orchestration.browser_server_form import parse_server_append_form
        from orchestration.engineering import Design, EngineeringRun

        goal = ("Build a browser app with a Python backend using SQLite. Start with no bookmarks. "
                "Let me enter a bookmark name and click Save. "
                "List the saved names and keep them after the server restarts.")
        recipe = parse_server_append_form(goal)
        design = EngineeringRun._check_delivery_design(
            Design.model_validate(recipe.browser_plan()).model_dump(), goal,
            require_state=True, manifest=(), entry=None,
        )
        check = BrowserCheck.model_validate({**design["browser"], "viewports": [390]})
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        source = recipe.source()
        verified, _ = check_browser(sandbox, {recipe.entry: source.encode()}, check)
        self.assertTrue(verified["passed"], verified)
        self.assertEqual(verified["service_state"], "restored")
        temporary = source.replace('os.environ.get("RELAY_SERVICE_STATE", "entries.sqlite3")', '":memory:"')
        rejected, _ = check_browser(sandbox, {recipe.entry: temporary.encode()}, check)
        self.assertFalse(rejected["passed"], rejected)
        self.assertEqual(rejected["error"], "service_state_checkpoint_failed")

    def test_sqlite_rename_rejects_updating_the_wrong_row(self):
        from orchestration.browser_server_form import parse_server_append_form
        from orchestration.engineering import Design, EngineeringRun

        goal = ("Build a browser app with a Python backend using SQLite. Start with no bookmarks. "
                "Let me enter a bookmark name and click Save. List the saved names. "
                "Provide a Rename button beside each bookmark so I can change just that bookmark. "
                "Keep the renamed bookmarks after the server restarts.")
        form = parse_server_append_form(goal)
        design = EngineeringRun._check_delivery_design(
            Design.model_validate(form.browser_plan()).model_dump(), goal,
            require_state=True, manifest=(), entry=None,
        )
        check = BrowserCheck.model_validate({**design["browser"], "viewports": [390]})
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        source = form.source()
        good, _ = check_browser(sandbox, {form.entry: source.encode()}, check)
        self.assertTrue(good["passed"], good)
        self.assertEqual(good["service_state"], "restored")
        wrong = source.replace("(json.dumps(entry), row_id)", "(json.dumps(entry), 1)")
        bad, _ = check_browser(sandbox, {form.entry: wrong.encode()}, check)
        self.assertFalse(bad["passed"], bad)
        failed = [row for row in bad["viewports"][0]["checks"] if not row["passed"] and not row.get("skipped")]
        self.assertEqual([(row["type"], row.get("observed_text")) for row in failed],
                         [("click_expect_change", "Evening collection")])

    def test_row_removal_rejects_wrong_row_and_undo_on_refresh(self):
        from orchestration.browser_row_removal import parse_row_removal
        from orchestration.engineering import Design, EngineeringRun

        goal = ("Build an interactive browser app for a recipe list. Start with no recipes. "
                "Enter a recipe name and click Add. Show the name in the list and a Remove button "
                "beside each recipe. Each Remove button removes only its own recipe. "
                "Keep the remaining recipes after refreshing the page.")
        recipe = parse_row_removal(goal)
        plan = EngineeringRun._check_delivery_design(
            Design.model_validate(recipe.browser_plan()).model_dump(), goal,
            require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        check = BrowserCheck.model_validate({**plan["browser"], "viewports": [390]})
        files = {path: source.encode() for path, source in recipe.source().items()}
        script = files["app.js"]
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        good, _ = check_browser(sandbox, files, check)
        self.assertTrue(good["passed"], good)
        for source, after_reload in (
            (script.replace(b"position !== index", b"position !== 0"), False),
            (script.replace(b"localStorage.setItem", b"if (updated.length > entries.length) localStorage.setItem"), True),
        ):
            with self.subTest(after_reload=after_reload):
                bad, _ = check_browser(sandbox, {**files, "app.js": source}, check)
                self.assertFalse(bad["passed"], bad)
                self.assertTrue(any(row["type"] == "navigate" and row["passed"]
                                    for row in bad["viewports"][0]["checks"]) == after_reload)

    def test_seeded_numeric_sort_rejects_a_wrong_middle_row(self):
        from orchestration.browser_sorted_records import parse_sorted_records
        from orchestration.engineering import Design, EngineeringRun

        goal = ("Build an interactive browser app for a score board. Start with "
                "Quartz (20), Flint (2), Granite (11), and Marble (4.5). "
                "Provide a text box that filters the rows by name as I type, and a Sort by score button "
                "that toggles between ascending and descending. Display the matching names and scores.")
        recipe = parse_sorted_records(goal)
        plan = EngineeringRun._check_delivery_design(
            Design.model_validate(recipe.browser_plan()).model_dump(), goal,
            require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        check = BrowserCheck.model_validate({**plan["browser"], "viewports": [390]})
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        sources = {path: content.encode() for path, content in recipe.source().items()}
        good, _ = check_browser(sandbox, sources, check)
        self.assertTrue(good["passed"], good)
        sources["app.js"] = sources["app.js"].replace(
            b"  const list =",
            b"  if (order === 1) [matches[1], matches[2]] = [matches[2], matches[1]];\n  const list =",
        )
        bad, _ = check_browser(sandbox, sources, check)
        self.assertFalse(bad["passed"], bad)
        report = bad["viewports"][0]["checks"]
        self.assertTrue(report[9]["passed"], report)
        self.assertEqual(report[10]["failure_reason"], "text_mismatch")

    def test_input_only_typing_rejects_a_change_only_listener(self):
        check = BrowserCheck(viewports=[390], actions=[
            {"type": "type_text", "selector": "#query", "text": "lamp"},
            {"type": "expect_text_exact", "selector": "#result", "text": "LAMP"},
        ])
        page = (b'<input id="query"><output id="result"></output><script src="app.js"></script>')
        script = (b'const input = document.querySelector("#query");'
                  b'input.addEventListener("input", () => {'
                  b'document.querySelector("#result").textContent = input.value.toUpperCase();'
                  b'});')
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        good, _ = check_browser(sandbox, {"index.html": page, "app.js": script}, check)
        self.assertTrue(good["passed"], good)
        wrong = script.replace(b'addEventListener("input"', b'addEventListener("change"')
        bad, _ = check_browser(sandbox, {"index.html": page, "app.js": wrong}, check)
        self.assertFalse(bad["passed"], bad)
        self.assertEqual(bad["viewports"][0]["checks"][2]["failure_reason"], "text_mismatch")

    def test_named_form_choice_rejects_output_based_on_name_instead_of_selection(self):
        from orchestration.browser_selections import ground_named_choice_scenarios
        from orchestration.engineering import Design, EngineeringRun, _scenario_browser_proposal

        goal = ("Build an interactive browser app for a sign preview. Enter a title, choose Small or Wide, "
                "then click Preview. Show the title and chosen size. Start with no preview.")
        fragments = {"design": "Preview a sign", "scenarios": [
            {"button": "#Preview", "result": target, "after": value, "fields": {field: value}}
            for field, value, target in (
                ("#name", "Studio", "#title"), ("#width", "Wide", "#size"),
                ("#name", "Workshop", "#title"), ("#width", "Small", "#size"),
            )
        ]}
        design = EngineeringRun._check_delivery_design(
            Design.model_validate(_scenario_browser_proposal(
                ground_named_choice_scenarios(fragments, goal), goal, control_labels={"Preview"},
            )).model_dump(), goal, require_state=False, manifest=(), entry=None, compact_browser=True,
        )
        check = BrowserCheck.model_validate({**design["browser"], "viewports": [390]})
        page = (b'<input id="name"><select id="width"><option value="small">Small</option>'
                b'<option value="wide">Wide</option></select><button id="preview">Preview</button>'
                b'<p id="title"></p><p id="size"></p><script src="app.js"></script>')
        script = (b'const name = document.querySelector("#name");'
                  b'document.querySelector("#preview").addEventListener("click", () => {'
                  b'document.querySelector("#title").textContent = name.value;'
                  b'document.querySelector("#size").textContent = document.querySelector("#width").selectedOptions[0].text;'
                  b'});')
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        good, _ = check_browser(sandbox, {"index.html": page, "app.js": script}, check)
        self.assertTrue(good["passed"], good)
        wrong = script.replace(b'document.querySelector("#width").selectedOptions[0].text',
                               b'name.value === "Studio" ? "Small" : "Wide"')
        bad, _ = check_browser(sandbox, {"index.html": page, "app.js": wrong}, check)
        self.assertFalse(bad["passed"], bad)
        failed = [step for step, row in zip(check.actions, bad["viewports"][0]["checks"][1:])
                  if not row["passed"] and not row.get("skipped")]
        self.assertEqual([(step.type, step.result_selector, step.text) for step in failed],
                         [("click_expect_change", "#size", "Wide")])

    def test_category_prices_reject_updates_to_the_wrong_total(self):
        from orchestration.browser_entry_totals import parse_entry_totals
        from orchestration.engineering import _design_actions

        brief = parse_entry_totals(
            "Build an interactive website for a theatre supply budget. "
            "Enter a supply name and a price, choose Costumes or Props, and click Add. "
            "Show each supply with its price and show a separate total for each category."
        )
        check = BrowserCheck.model_validate({"viewports": [390],
            "actions": _design_actions(brief.browser_plan()["browser"]["actions"])})
        files = {path: text.encode() for path, text in brief.source().items()}
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        good, _ = check_browser(sandbox, files, check)
        self.assertTrue(good["passed"], good)
        edited = files["app.js"].replace(b'totals.get(category?.value || "")', b'totals.get("1")')
        self.assertNotEqual(edited, files["app.js"])
        bad, _ = check_browser(sandbox, {**files, "app.js": edited}, check)
        self.assertFalse(bad["passed"], bad)
        failures = [(a.result_selector, row.get("failure_reason"))
                    for a, row in zip(check.actions, bad["viewports"][0]["checks"][1:])
                    if not row["passed"] and not row.get("skipped")]
        self.assertEqual(failures, [("#total-2", "text_unchanged")])

    def test_entry_totals_reject_reset_sum_and_overwritten_earlier_rows(self):
        from orchestration.browser_entry_totals import parse_entry_totals
        from orchestration.engineering import _design_actions

        brief = parse_entry_totals(
            "Build an interactive web app for tracking session points. Enter a session name and points, and click Record. "
            "Show each session and its points in the list, and show the total points."
        )
        check = BrowserCheck.model_validate({"viewports": [390],
            "actions": _design_actions(brief.browser_plan()["browser"]["actions"])})
        files = {path: text.encode() for path, text in brief.source().items()}
        js = files["app.js"]
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        for script, expected_reason in (
            (js, None),
            (js.replace(b"const next = target.sum + quantity;", b"const next = quantity;"), "text_mismatch"),
            (js.replace(b"entries.append(row);", b"entries.prepend(row);"), "text_mismatch"),
        ):
            with self.subTest(expected_reason=expected_reason):
                report, _ = check_browser(sandbox, {**files, "app.js": script}, check)
                self.assertIs(report["passed"], expected_reason is None, report)
                if expected_reason:
                    self.assertIn(expected_reason, [row.get("failure_reason")
                                                    for row in report["viewports"][0]["checks"]])

    def test_filtered_list_rejects_filter_that_only_changes_its_own_button_state(self):
        from orchestration.browser_markable_list import parse_filtered_list
        from orchestration.engineering import _design_actions

        brief = parse_filtered_list(
            "Build an interactive browser app for a reading shelf. Let me add a book title, "
            "filter between all books and unread books, and mark a book as read. Show how many unread books remain."
        )
        check = BrowserCheck.model_validate({"viewports": [390], "actions": _design_actions(
            brief.browser_plan()["browser"]["actions"],
        )})
        sources = {path: text.encode() for path, text in brief.source().items()}
        script = sources["app.js"]
        broken = script.replace(b'    renderRows();\n  });\n}', b'  });\n}', 1)
        self.assertNotEqual(script, broken)
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        good, _ = check_browser(sandbox, sources, check)
        self.assertTrue(good["passed"], good)
        bad, _ = check_browser(sandbox, {**sources, "app.js": broken}, check)
        self.assertFalse(bad["passed"], bad)
        failed = [action for action, result in zip(check.actions, bad["viewports"][0]["checks"][1:])
                  if not result["passed"] and not result.get("skipped")]
        self.assertEqual([action.selector for action in failed], ["#show-unmarked"])

    def test_font_size_checks_computed_rendering_instead_of_the_number_label(self):
        from orchestration.browser_font_size import parse_font_size_app
        from orchestration.engineering import Design

        brief = parse_font_size_app(
            'Build an interactive browser app to change text size. Show "Preview text". '
            'Click "Expand" to enlarge the text to 30px, and click "Shrink" to shrink it to 14px.'
        )
        plan = Design.model_validate(brief.browser_plan())
        from orchestration.engineering import _design_actions

        check = BrowserCheck.model_validate({"viewports": [390], "actions": _design_actions(plan.browser["actions"])})
        sources = {path: text.encode() for path, text in brief.source().items()}
        script = sources["app.js"]
        no_style = script.replace(b'    sample.style.fontSize = button.dataset.size + "px";\n', b"")
        variants = (
            (sources, True),
            ({**sources, "app.js": no_style}, False),
            ({**sources, "app.css": sources["app.css"] + b" main { opacity: 0 }"}, False),
        )
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        for candidate, passed in variants:
            with self.subTest(passed=passed, changed=sorted(k for k in sources if candidate[k] != sources[k])):
                report, _ = check_browser(sandbox, candidate, check)
                self.assertIs(report["passed"], passed, report)
                if not passed:
                    self.assertTrue(any(check.get("failure_reason") in {"font_size_mismatch", "control_hidden"}
                                        for check in report["viewports"][0]["checks"]), report)

    def test_background_color_checks_live_rendering_and_rejects_label_only_or_hidden_matches(self):
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        styles = b"div { width: 32px; height: 32px; background-color: #155eef; }"
        markup = b'<link rel="stylesheet" href="style.css"><div id="swatch">#155eef</div>'
        check = BrowserCheck.model_validate({"viewports": [390], "actions": [
            {"type": "expect_text_exact", "selector": "#swatch", "text": "#155eef"},
            {"type": "expect_background_color", "selector": "#swatch", "color": "#155eef"},
        ]})
        cases = [
            (markup, styles, None),
            (markup, styles.replace(b"#155eef", b"#155eee"), "color_mismatch"),
            (markup, styles.replace(b"#155eef", b"rgba(21, 94, 239, .5)"), "color_mismatch"),
            (markup, styles + b" body { opacity: 0; }", "control_hidden"),
            (markup, styles + b" #swatch { width: 0; }", "control_hidden"),
            (markup + b'<div id="swatch"></div>', styles, "selector_ambiguous"),
        ]
        for html, css, reason in cases:
            with self.subTest(reason=reason):
                report, _ = check_browser(sandbox, {"index.html": html, "style.css": css}, check)
                self.assertIs(report["passed"], reason is None, report)
                assertion = report["viewports"][0]["checks"][2]
                self.assertEqual(assertion.get("failure_reason"), reason)
                self.assertNotIn("observed_text", assertion)

    def test_preview_rejects_missing_declared_list_item_even_when_count_changes(self):
        from orchestration.engineering import Design, EngineeringRun

        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        goal = ("Enter a variety in #variety. Clicking #sow appends it as an li in #tray. "
                "Clicking #harvest removes the first seedling. #total shows the tray size as an integer.")
        actions = [
            {"type": "fill", "selector": "#variety", "text": "Mint"},
            {"type": "click_expect_change", "selector": "#sow", "result_selector": "#total", "text": "1"},
            {"type": "fill", "selector": "#variety", "text": "Thyme"},
            {"type": "click_expect_change", "selector": "#sow", "result_selector": "#total", "text": "2"},
            {"type": "click_expect_change", "selector": "#harvest", "result_selector": "#total", "text": "1"},
        ]
        plan = EngineeringRun._check_design(
            Design(design="Verify planting and harvesting", browser={"actions": actions}).model_dump(),
            goal, manifest=("index.html", "app.js"), entry=".")
        markup = (b'<input id="variety"><button id="sow">Sow</button><button id="harvest">Harvest</button>'
                  b'<ul id="tray"></ul><output id="total">0</output><script type="module" src="app.js"></script>')
        script = b"""
const tray = document.querySelector('#tray');
const total = document.querySelector('#total');
document.querySelector('#sow').onclick = () => {
    const item = document.createElement('ITEM_TAG');
    item.textContent = document.querySelector('#variety').value;
    tray.append(item);
    total.textContent = tray.children.length;
};
document.querySelector('#harvest').onclick = () => {
    tray.firstElementChild?.remove();
    total.textContent = tray.children.length;
};
"""
        for tag, passed in ((b"span", False), (b"li", True)):
            with self.subTest(tag=tag):
                report, _ = check_browser(sandbox, {"index.html": markup, "app.js": script.replace(b"ITEM_TAG", tag)},
                                          BrowserCheck.model_validate(plan["browser"]))
                self.assertIs(report["passed"], passed, report)
                for viewport in report["viewports"]:
                    self.assertTrue(viewport["checks"][2]["passed"])
                    if not passed:
                        self.assertEqual(viewport["checks"][3]["failure_reason"], "selector_missing")

    def test_preview_rejects_wrong_conditional_output(self):
        from orchestration.engineering import EngineeringRun

        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        goal = 'Clicking #apply updates #result. If #quantity equals 0, show only "Unavailable" in #result.'
        browser = {"actions": [
            {"type": "fill", "selector": "#quantity", "text": "5"},
            {"type": "click_expect_change", "selector": "#apply", "result_selector": "#result", "text": "10"},
            {"type": "fill", "selector": "#quantity", "text": "0"},
            {"type": "click", "selector": "#apply"},
            {"type": "expect_text_exact", "selector": "#result", "text": "Unavailable"},
        ]}
        plan = EngineeringRun._check_design(
            {"browser": browser, "single_file": False, "build_outputs": []}, goal)
        check = BrowserCheck.model_validate(plan["browser"])
        markup = (b'<input id="quantity" type="number"><button id="apply">Apply</button>'
                  b'<output id="result"></output><script type="module" src="app.js"></script>')
        for zero_text, passed in (("0", False), ("Unavailable", True)):
            script = (b'document.querySelector("#apply").onclick = () => {'
                      b'const quantity = Number(document.querySelector("#quantity").value);'
                      b'document.querySelector("#result").textContent = quantity ? quantity * 2 : '
                      + repr(zero_text).encode() + b'; };')
            with self.subTest(zero_text=zero_text):
                report, _ = check_browser(sandbox, {"index.html": markup, "app.js": script}, check)
                self.assertIs(report["passed"], passed, report)
                for viewport in report["viewports"]:
                    self.assertTrue(viewport["checks"][2]["passed"])
                    self.assertIs(viewport["checks"][5]["passed"], passed)

    def test_preview_denies_storage_while_guarded_module_updates_once(self):
        sandbox = ContainerSandbox(image=_PREVIEW_TEST_IMAGE,
                                   socket_path=os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET"))
        markup = (b'<button id="record">Record</button><output id="total">0</output>'
                  b'<script type="module" src="app.js"></script>')
        behavior = (b'let count = 0; document.querySelector("#record").onclick = () => '
                    b'{ document.querySelector("#total").textContent = ++count; };')
        check = BrowserCheck(viewports=[390], actions=[{
            "type": "click_expect_change", "selector": "#record", "result_selector": "#total", "text": "1",
        }])
        for storage, passed in ((b'localStorage.getItem("demo");', False),
                                (b'try { localStorage.getItem("demo"); } catch (error) {}', True)):
            with self.subTest(passed=passed):
                report, _ = check_browser(sandbox, {"index.html": markup, "app.js": storage + behavior}, check)
                self.assertIs(report["passed"], passed, report)
                if not passed:
                    self.assertEqual(report["viewports"][0]["checks"][1]["failure_reason"], "text_unchanged")

"""Trust-boundary checks and opt-in enforcing OCI qualification for live API delivery."""

from email.message import Message
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from execution.broker import Broker
from execution.browser import BrowserCheck, check_browser
from execution.delivery import PREVIEW_SECONDS, DeferredService, DeliveryService
from execution.engineering_revisions import EngineeringRevision, EngineeringRevisions
from execution.private_service import PrivateService, local_target
from execution.protocol import ExecutionError, fingerprint
from execution.sandbox import ContainerSandbox
from orchestration.browser_server_form import parse_server_append_form
from orchestration.engineering import Design, EngineeringRun


IMAGE = os.environ.get("RELAY_TEST_PRIVATE_SERVICE_IMAGE")
SOCKET = os.environ.get("RELAY_TEST_PRIVATE_SERVICE_SOCKET")
PROJECT = "private-service-gate"
CONVERSATION = "a" * 32
FILES = {
    "service.py": b'''
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sqlite3

state = os.environ["RELAY_SERVICE_STATE"]
keeper = sqlite3.connect(state)
keeper.execute("PRAGMA journal_mode=WAL")
keeper.execute("CREATE TABLE IF NOT EXISTS records(value TEXT)")
keeper.commit()

def database():
    return sqlite3.connect(state)

class Handler(BaseHTTPRequestHandler):
    def send(self, value):
        data = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Set-Cookie", "forbidden=1")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/api/count":
            self.send_error(404)
            return
        with database() as conn:
            count = conn.execute("SELECT count(*) FROM records").fetchone()[0]
        self.send({"records": count})

    def do_POST(self):
        if self.path != "/api/count":
            self.send_error(404)
            return
        record = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if record["entry"] == "reject":
            self.send_error(422)
            return
        with database() as conn:
            conn.execute("INSERT INTO records VALUES(?)", (record["entry"],))
        if record["entry"] == "write then reject":
            self.send_error(422)
            return
        self.send({"saved": True})

ThreadingHTTPServer(("127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
'''
}
CHECK = {"server": "python", "entry": "service.py", "path": "/api/count", "viewports": [390],
         "actions": [{"type": "expect_text", "selector": "body", "text": '"records": 0'}]}
API_CHECKS = [
    {"method": "GET", "path": "/api/count", "status": 200, "expect": {"records": 0}},
    {"method": "POST", "path": "/api/count", "status": 200, "request": {"entry": "verification only"},
     "expect": {"saved": True}},
    {"method": "GET", "path": "/api/count", "status": 200, "expect": {"records": 1}},
]
NODE_FILES = {"service.js": b'''
const http = require("node:http");
let requests = 0;
http.createServer((request, response) => {
  response.setHeader("Content-Type", "application/json");
  if (request.method === "POST") {
    request.resume();
    request.on("end", () => response.end(JSON.stringify({requests: ++requests})));
    return;
  }
  response.end(JSON.stringify({requests}));
}).listen(4173, "127.0.0.1");
'''}
NODE_CHECK = {"server": "node", "entry": "service.js", "path": "/", "viewports": [390],
              "actions": [{"type": "expect_text", "selector": "body", "text": '"requests":0'}]}


class PrivateServicePolicyTests(unittest.TestCase):
    def setUp(self):
        self.service = DeliveryService()
        self.service._listener = MagicMock(server_port=12345)
        self.service._thread = Mock()
        self.upstream = Mock(start_path="/api/count", deadline=time.monotonic() + 60, state_mode="lease")
        self.upstream.request.return_value = (200, b'{"records":0}', "application/json")
        self.record = self.service.publish(PROJECT, FILES, entry=None, service=self.upstream)
        self.target = urlsplit(self.record["preview_url"]).path
        self.addCleanup(self.service.close)

    def request(self, target=None, *, method="GET", body=b"", **override):
        headers = Message()
        options = {"Host": "127.0.0.1:12345", **override}
        for name, value in options.items():
            headers.add_header(name, value)
        return self.service.response(headers, target or self.target, method=method, body=body)

    def test_only_bearer_path_on_exact_loopback_host_reaches_service(self):
        self.assertEqual(self.request()[0], 200)
        self.upstream.request.assert_called_once_with("GET", "/api/count", b"")
        self.upstream.request.reset_mock()
        self.assertEqual(self.request(Host="localhost:12345")[0], 404)
        self.assertEqual(self.request(self.target.replace(self.target.split("/")[2], "x" * 43))[0], 404)
        self.assertEqual(self.request(**{"Sec-Fetch-Site": "cross-site"})[0], 404)
        self.assertEqual(self.request(Origin="http://elsewhere.test")[0], 404)
        self.assertEqual(self.request(self.target + "%2fapi/count")[0], 400)
        self.assertEqual(self.request(self.target + "api/%2e%2e")[0], 400)
        self.assertEqual(self.request(method="HEAD")[0], 405)
        self.upstream.request.assert_not_called()

    def test_deferred_service_keeps_bundle_and_retries_only_from_its_preview(self):
        active = Mock(start_path="/", deadline=time.monotonic() + 60, state_mode="lease",
                      available=True, browser_page=True)
        start = Mock(side_effect=[ExecutionError("service_capacity", "Busy"), active])
        pending = DeferredService(start)
        result = self.service.publish(PROJECT, FILES, entry=None, service=pending)
        target = urlsplit(result["preview_url"]).path
        self.assertEqual(result["service"]["status"], "waiting_for_capacity")
        self.assertGreater(result["service"]["expires_seconds"], PREVIEW_SECONDS)
        self.assertEqual(self.request(urlsplit(result["download_url"]).path)[0], 200)
        self.assertEqual(self.request(target, method="POST", body=b"{}")[0], 404)
        self.assertEqual(self.request(target, **{"Sec-Fetch-Site": "cross-site"})[0], 404)
        self.assertEqual(self.request(target, **{"Sec-Fetch-Site": "same-site", "Sec-Fetch-Dest": "empty"})[0], 404)
        start.assert_not_called()
        status, body, headers = self.request(target, **{
            "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "document", "Sec-Fetch-User": "?1",
        })
        self.assertEqual((status, headers["Retry-After"]), (503, "5"))
        self.assertIn(b"passed verification", body)
        self.assertEqual(self.service.private_link_status(result["preview_url"])["status"], "waiting_for_capacity")
        status, body, _ = self.request(target)
        self.assertEqual(status, 200)
        self.assertIn(b"Generated project preview", body)
        self.assertEqual(self.service.private_link_status(result["preview_url"])["transport"], "browser_loopback")
        self.assertEqual(self.request(target)[0], 200)
        self.assertEqual(start.call_count, 2)
        start.assert_called_with(PREVIEW_SECONDS, pending.deadline)
        self.service.close()
        active.close.assert_called_once_with(save=True)

    def test_post_passes_valid_json_only_to_token_bound_api(self):
        media = {"Content-Type": "application/json"}
        self.assertEqual(self.request(method="POST", body=b'{"entry":"sample"}', **media)[0], 200)
        self.upstream.request.assert_called_once_with("POST", "/api/count", b'{"entry":"sample"}')
        self.upstream.request.reset_mock()
        self.assertEqual(self.request(method="POST", body=b"not json", **media)[0], 400)
        for invalid in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e10000}', '{"a":"b"}'.encode("utf-16")):
            self.assertEqual(self.request(method="POST", body=invalid, **media)[0], 400)
        self.assertEqual(self.request(method="POST", body=b'"' + b"x" * (17 * 1024) + b'"', **media)[0], 400)
        self.assertEqual(self.request(method="POST", body=b'{}', Origin="http://remote.test", **media)[0], 404)
        self.assertEqual(self.request(urlsplit(self.record["download_url"]).path,
                                      method="POST", body=b'{}', **media)[0], 404)
        self.upstream.request.assert_not_called()

    def test_path_rejects_absolute_destinations_and_encoded_controls(self):
        for value in ("http://127.0.0.1:4173/", "//localhost/", "///localhost/", "/x%0A", "/%5cfoo", "/x?x=%0d",
                      "/x?x=y\n", "/%2e%2e/secret"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                local_target(value)
        self.assertEqual(local_target("/api/count?query=before%20after"), "/api/count?query=before%20after")

    def test_delivery_close_revokes_token_and_stops_the_service(self):
        self.service.close()
        self.upstream.close.assert_called_once()
        self.assertEqual(self.request()[0], 404)

    def test_browser_delivery_is_isolated_from_other_publications_and_direct_navigation(self):
        rendered = Mock(start_path="/board", deadline=time.monotonic() + 60, state_mode="lease", available=True)
        rendered.request.return_value = (200, b"<h1>Board</h1>", "text/html")
        published = self.service.publish(PROJECT, FILES, entry=None, service=rendered, service_browser=True)
        target = urlsplit(published["preview_url"]).path
        self.assertEqual(published["service"]["transport"], "browser_loopback")
        status, wrapper, policy = self.request(target)
        self.assertEqual(status, 200)
        self.assertIn(b'sandbox="allow-scripts allow-same-origin allow-forms"', wrapper)
        host = policy["Content-Security-Policy"].split("frame-src http://", 1)[1].split(";", 1)[0]
        self.assertTrue(host.endswith(".localhost:12345"))
        self.assertEqual(self.request("/board", Host=host, **{"Sec-Fetch-Dest": "document"})[0], 404)
        self.assertEqual(self.request("/board", Host=host, **{"Sec-Fetch-Dest": "empty",
                                                            "Sec-Fetch-Site": "cross-site"})[0], 404)
        rendered.request.assert_not_called()
        frame = {"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "cross-site", "Referer": "http://127.0.0.1:12345/"}
        self.assertEqual(self.request("/board", Host=host, **{**frame, "Referer": "http://elsewhere.test/"})[0], 404)
        self.assertEqual(self.request("/elsewhere", Host=host, **frame)[0], 404)
        status, page, policy = self.request("/board", Host=host, **frame)
        self.assertEqual((status, page, policy["Content-Type"]), (200, b"<h1>Board</h1>", "text/html; charset=utf-8"))
        self.assertIn("connect-src 'self'", policy["Content-Security-Policy"])
        self.assertIn("frame-ancestors http://127.0.0.1:12345", policy["Content-Security-Policy"])
        rendered.request.assert_called_once_with("GET", "/board", b"", browser=True)
        self.upstream.request.assert_not_called()
        rendered.request.reset_mock()
        rendered.request.return_value = (303, b"", "/board")
        form = {"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "same-origin",
                "Content-Type": "application/x-www-form-urlencoded", "Origin": f"http://{host}"}
        self.assertEqual(self.request("/save", Host=host, method="POST", body=b"note=hello",
                                      **{**form, "Origin": "http://elsewhere.test"})[0], 404)
        rendered.request.assert_not_called()
        status, _, headers = self.request("/save", Host=host, method="POST", body=b"note=hello", **form)
        self.assertEqual((status, headers["Location"]), (303, "/board"))
        rendered.request.assert_called_once_with("POST", "/save", b"note=hello", browser=True, form=True)
        self.service.close()
        self.assertEqual(self.request("/board", Host=host, **{"Sec-Fetch-Dest": "iframe",
                                                            "Sec-Fetch-Site": "cross-site"})[0], 404)

    def test_reopen_refuses_a_different_image_or_dependency_bundle(self):
        with TemporaryDirectory() as directory:
            sandbox = SimpleNamespace(image="sha256:" + "b" * 64, start_private_service=Mock())
            broker = Broker(Path(directory) / "broker", sandbox, self.service)
            checks = {"browser": CHECK, "service": {"image": "sha256:" + "a" * 64,
                                                   "wheels_sha256": fingerprint({})}}
            record = EngineeringRevision(FILES, FILES, None, None, checks, None)
            with self.assertRaisesRegex(ExecutionError, "verified image"):
                broker._start_verified_service(PROJECT, record, None)
            sandbox.image = checks["service"]["image"]
            with patch("execution.development.selected_wheels", return_value={"changed.whl": b"changed"}):
                with self.assertRaisesRegex(ExecutionError, "verified bundle"):
                    broker._start_verified_service(PROJECT, record, None)
            sandbox.start_private_service.assert_not_called()

    def test_checkpoint_integrity_quota_and_exact_revision_scope(self):
        with TemporaryDirectory() as directory, sqlite3.connect(":memory:") as data:
            data.execute("CREATE TABLE record(value TEXT)")
            baseline = data.serialize()
            revisions = EngineeringRevisions(Path(directory))
            record = EngineeringRevision(FILES, FILES, None, None, {"browser": CHECK, "build_outputs": []}, None)
            revision = revisions.retain(PROJECT, CONVERSATION, record)
            identity = (PROJECT, CONVERSATION, revision)
            lease = revisions.claim_service(*identity)
            try:
                with self.assertRaisesRegex(ExecutionError, "already has a live service"):
                    revisions.claim_service(*identity)
                revisions.save_service_state(*identity, baseline)
                self.assertEqual(revisions.read_service_state(*identity), baseline)
                self.assertIsNone(revisions.read_service_state("other-project", CONVERSATION, revision))
                self.assertIsNone(revisions.read_service_state(PROJECT, "b" * 32, revision))
                with self.assertRaisesRegex(ExecutionError, "Invalid private service checkpoint"):
                    revisions.save_service_state(*identity, b"not a database")
                with patch("execution.engineering_revisions.MAX_SERVICE_STATE_BYTES", 1):
                    with self.assertRaisesRegex(ExecutionError, "reached its capacity"):
                        revisions.save_service_state(*identity, baseline)
                self.assertEqual(revisions.read_service_state(*identity), baseline)
            finally:
                os.close(lease)

    def test_uncertain_cleanup_keeps_capacity_reserved_through_watchdog(self):
        sandbox = Mock()
        sandbox._cleanup.side_effect = RuntimeError("sensitive engine text")
        release = Mock()
        deadline = time.monotonic() + 60
        handle = PrivateService(sandbox, "isolated", "/api/count", deadline, release)
        with patch("execution.private_service.deferred_release") as deferred:
            handle.close()
            handle.close()
        release.assert_not_called()
        deferred.assert_called_once_with(deadline + 20, release)

    def test_stateful_contract_requires_observed_change_and_host_restore_result(self):
        contract = {**CHECK, "api_checks": API_CHECKS, "require_service_state": True}
        for checks in (API_CHECKS[1:], API_CHECKS[:2], [*API_CHECKS[:2], API_CHECKS[0]]):
            with self.subTest(checks=checks), self.assertRaises(ValidationError):
                BrowserCheck.model_validate({**contract, "api_checks": checks})
        check = BrowserCheck.model_validate(contract)
        self.assertEqual(check.restore_probe.expect, {"records": 1})
        report = {
            "passed": True, "viewports": [{
                "width": 390, "height": 800, "document_width": 390, "status": 200,
                "checks": [{"type": kind, "passed": True} for kind in ("http_status", "expect_text", "responsive")],
            }],
            "error": None, "screenshot": True, "isolated_backend": True,
            "api_results": [{"status": 200, "passed": True}] * 3,
        }
        result = SimpleNamespace(exit_code=0, duration_ms=20, stdout=json.dumps(report), stderr="",
                                 artifacts={"preview.png": b"\x89PNG\r\n\x1a\n"})
        sandbox = Mock()
        sandbox.run.return_value = result
        self.assertEqual(check_browser(sandbox, FILES, check)[0]["error"], "invalid_browser_receipt")
        result.stdout = json.dumps({**report, "service_state": "restored"})
        self.assertEqual(check_browser(sandbox, FILES, check)[0]["error"], "invalid_browser_receipt")
        result.stdout = json.dumps(report)
        result.service_state = "restored"
        self.assertTrue(check_browser(sandbox, FILES, check)[0]["passed"])

    def test_durable_write_never_acknowledges_failed_checkpoint_or_resends_post(self):
        sandbox = Mock()
        sandbox._cli.return_value = (0, b'[200,"application/json","e30="]', b"")
        release = Mock()
        checkpoint = Mock(side_effect=RuntimeError("revision storage unavailable"))
        handle = PrivateService(sandbox, "isolated", "/api/count", time.monotonic() + 60,
                                release, checkpoint, durable_writes=True)
        with patch("execution.private_service.read_service_state", side_effect=[b"before", b"after"]):
            with self.assertRaisesRegex(RuntimeError, "revision storage unavailable"):
                handle.request("POST", "/api/count", b"{}")
        self.assertFalse(handle.available)
        checkpoint.assert_called_once_with(b"after")
        sandbox._cli.assert_called_once()
        release.assert_called_once()


@unittest.skipUnless(IMAGE, "set a full preinstalled image ID to qualify the enforcing OCI lifecycle")
class PrivateServiceOCITests(unittest.TestCase):
    def test_third_verified_service_reuses_its_link_when_capacity_frees(self):
        sandbox = ContainerSandbox(image=IMAGE, socket_path=SOCKET)
        with TemporaryDirectory(prefix="relay-private-capacity-") as directory:
            delivery = DeliveryService()
            self.addCleanup(delivery.close)
            broker = Broker(Path(directory), sandbox, delivery)
            records = []
            for letter in "abc":
                scope = {"conversation": letter * 32, "fresh": True}
                source = broker.dispatch(PROJECT, "engineering.inspect", scope)
                checked = broker.dispatch(PROJECT, "engineering.verify", {
                    **scope, "base": source["base"], "browser": NODE_CHECK,
                    "edits": [{"path": name, "content": data.decode(), "expected_sha256": None}
                              for name, data in NODE_FILES.items()],
                })
                self.assertTrue(checked["ok"], checked.get("browser"))
                records.append(broker.dispatch(PROJECT, "engineering.deliver", {
                    "conversation": scope["conversation"], "ticket": checked["ticket"],
                }))
            first, second, third = records
            self.assertEqual([row["service"]["status"] for row in records],
                             ["running", "running", "waiting_for_capacity"])
            with httpx.Client(trust_env=False, timeout=8) as http:
                self.assertEqual(http.get(third["download_url"]).status_code, 200)
                self.assertEqual(http.get(third["preview_url"]).status_code, 503)
                self.assertEqual(http.get(second["preview_url"]).json(), {"requests": 0})
                # Release our own test fixture, leaving the other live service intact.
                first_token = urlsplit(first["preview_url"]).path.split("/")[2]
                delivery._publications[first_token].service.close()
                self.assertEqual(http.get(third["preview_url"]).json(), {"requests": 0})
                self.assertEqual(http.get(second["preview_url"]).json(), {"requests": 0})
            reopened = broker.dispatch(PROJECT, "engineering.reopen", {
                "conversation": "c" * 32, "revision": third["revision"],
            })
            self.assertEqual(reopened["preview_url"], third["preview_url"])
            self.assertEqual(reopened["service"]["status"], "running")

    def test_unopened_interactive_previews_leave_runtime_slots_available(self):
        sandbox = ContainerSandbox(image=IMAGE, socket_path=SOCKET)
        goal = ("Build a browser app with a Python backend using SQLite. Start with no bookmarks. "
                "Let me enter a bookmark name and click Save. "
                "List the saved names and keep them after the server restarts.")
        form = parse_server_append_form(goal)
        design = EngineeringRun._check_delivery_design(
            Design.model_validate(form.browser_plan()).model_dump(), goal, require_state=True,
            manifest=(), entry=None,
        )
        with TemporaryDirectory(prefix="relay-interactive-capacity-") as directory:
            delivery = DeliveryService()
            self.addCleanup(delivery.close)
            broker = Broker(Path(directory), sandbox, delivery)
            records = []
            with patch.object(sandbox, "start_private_service", wraps=sandbox.start_private_service) as launch:
                for letter in "abc":
                    scope = {"conversation": letter * 32, "fresh": True}
                    workspace = broker.dispatch(PROJECT, "engineering.inspect", scope)
                    checked = broker.dispatch(PROJECT, "engineering.verify", {
                        **scope, "base": workspace["base"], "browser": {**design["browser"], "viewports": [390]},
                        "edits": [{"path": form.entry, "content": form.source(), "expected_sha256": None}],
                    })
                    self.assertTrue(checked["ok"], checked.get("browser"))
                    records.append(broker.dispatch(PROJECT, "engineering.deliver", {
                        "conversation": scope["conversation"], "ticket": checked["ticket"],
                    }))
                first, second, third = records
                self.assertEqual([record["service"]["status"] for record in records], ["ready_to_start"] * 3)
                self.assertEqual(launch.call_count, 0)
                self.assertEqual(third["service"]["transport"], "browser_loopback")
                with httpx.Client(trust_env=False, timeout=10) as http:
                    self.assertEqual(http.get(third["download_url"]).status_code, 200)
                    self.assertEqual(http.head(third["preview_url"]).status_code, 404)
                    self.assertEqual(launch.call_count, 0)
                    for record in (first, second):
                        self.assertIn("<iframe", http.get(record["preview_url"]).raise_for_status().text)
                    self.assertEqual(http.get(third["preview_url"]).status_code, 503)
                    self.assertEqual(delivery.private_link_status(third["preview_url"])["status"],
                                     "waiting_for_capacity")
                    token = urlsplit(first["preview_url"]).path.split("/")[2]
                    delivery._publications[token].service.close()
                    self.assertIn("<iframe", http.get(third["preview_url"]).raise_for_status().text)
                    self.assertEqual(delivery.private_link_status(third["preview_url"])["status"], "running")
                    self.assertEqual(http.get(second["preview_url"]).status_code, 200)

    def test_compiled_server_forms_render_two_submissions_after_reload(self):
        sandbox = ContainerSandbox(image=IMAGE, socket_path=SOCKET)
        for goal in (
            "Build a guestbook with a Python HTTP server. Visitors enter their name and a message, "
            "click Sign, and see the new entry. The server must retain entries after the page reloads.",
            "Build a notes board with a Node.js web server. Enter a note, click Save, and show the new note. "
            "Keep it visible after reload.",
        ):
            with self.subTest(goal=goal):
                form = parse_server_append_form(goal)
                design = EngineeringRun._check_delivery_design(
                    Design.model_validate(form.browser_plan()).model_dump(), goal,
                    require_state=False, manifest=(), entry=None,
                )
                proof, _ = check_browser(sandbox, {form.entry: form.source().encode()},
                                         BrowserCheck.model_validate(design["browser"]))
                self.assertTrue(proof["passed"], proof)
                self.assertTrue(proof["isolated_backend"])
                self.assertEqual([row["width"] for row in proof["viewports"]], [390, 1280])

    def test_verified_revision_serves_private_api_and_reopens_the_same_source(self):
        sandbox = ContainerSandbox(image=IMAGE, socket_path=SOCKET)
        with TemporaryDirectory(prefix="relay-private-service-") as directory:
            root = Path(directory) / "broker"
            with httpx.Client(follow_redirects=False, trust_env=False, timeout=6) as http:
                delivery = DeliveryService()
                try:
                    broker = Broker(root, sandbox, delivery)
                    scope = {"conversation": CONVERSATION, "fresh": True}
                    source = broker.dispatch(PROJECT, "engineering.inspect", scope)
                    request = {
                        **scope, "base": source["base"],
                        "edits": [{"path": name, "content": data.decode(), "expected_sha256": None}
                                  for name, data in FILES.items()],
                        "browser": {**CHECK, "api_checks": API_CHECKS, "require_service_state": True},
                    }
                    rejected = broker.dispatch(PROJECT, "engineering.verify", {
                        **request, "browser": {**CHECK, "api_checks": [
                            *API_CHECKS[:2], {**API_CHECKS[2], "expect": {"records": 2}},
                        ]},
                    })
                    self.assertFalse(rejected["ok"])
                    self.assertNotIn("ticket", rejected)
                    self.assertEqual(rejected["browser"]["error"], "api_assertion_failed")
                    wrong_file = request["edits"][0].copy()
                    wrong_file["content"] = wrong_file["content"].replace(
                        'state = os.environ["RELAY_SERVICE_STATE"]', 'state = "records.db"',
                    )
                    checkpoint_failure = broker.dispatch(PROJECT, "engineering.verify", {
                        **request, "edits": [wrong_file],
                    })
                    self.assertFalse(checkpoint_failure["ok"])
                    self.assertNotIn("ticket", checkpoint_failure)
                    self.assertEqual(checkpoint_failure["browser"]["api_results"], [{"status": 200, "passed": True}] * 3)
                    self.assertEqual(checkpoint_failure["browser"]["error"], "service_state_checkpoint_failed")
                    wrong_file["content"] = wrong_file["content"].replace(
                        'state = "records.db"',
                        'state = "records.db"\nwith sqlite3.connect(os.environ["RELAY_SERVICE_STATE"]) as unrelated:\n'
                        '    unrelated.execute("CREATE TABLE IF NOT EXISTS unrelated(value TEXT)")',
                    )
                    restore_failure = broker.dispatch(PROJECT, "engineering.verify", {
                        **request, "edits": [wrong_file],
                    })
                    self.assertFalse(restore_failure["ok"])
                    self.assertNotIn("ticket", restore_failure)
                    self.assertEqual(restore_failure["browser"]["error"], "service_state_restore_failed")
                    verification = broker.dispatch(PROJECT, "engineering.verify", request)
                    self.assertTrue(verification["ok"], verification.get("browser"))
                    self.assertEqual(verification["browser"]["api_results"], [{"status": 200, "passed": True}] * 3)
                    self.assertEqual(verification["browser"]["service_state"], "restored")
                    record = broker.dispatch(PROJECT, "engineering.deliver", {
                        "conversation": CONVERSATION, "ticket": verification["ticket"],
                    })
                    self.assertEqual(record["service"]["status"], "running")
                    self.assertEqual(record["service"]["runtime_state"], "same_revision_sqlite")
                    self.assertEqual(record["source_sha256"], fingerprint(FILES))
                    url = record["preview_url"]
                    self.assertEqual(http.get(url).raise_for_status().json(), {"records": 0})
                    self.assertEqual(http.head(url).status_code, 405)
                    refused = http.post(url, json={"entry": "wrong origin"}, headers={"Origin": "http://elsewhere.test"})
                    self.assertEqual(refused.status_code, 404)
                    result = http.post(url, json={"entry": "synthetic"})
                    self.assertEqual(result.raise_for_status().json(), {"saved": True})
                    self.assertNotIn("set-cookie", result.headers)
                    self.assertEqual(http.get(url).raise_for_status().json(), {"records": 1})
                    self.assertEqual(http.post(url, json={"entry": "reject"}).status_code, 422)
                    self.assertEqual(broker.dispatch(PROJECT, "engineering.reopen", {
                        "conversation": CONVERSATION, "revision": record["revision"],
                    })["preview_url"], url)
                    self.assertEqual(http.post(url, json={"entry": "write then reject"}).status_code, 422)
                    self.assertEqual(http.get(url).status_code, 404)
                    replacement = broker.dispatch(PROJECT, "engineering.reopen", {
                        "conversation": CONVERSATION, "revision": record["revision"],
                    })
                    self.assertNotEqual(replacement["preview_url"], url)
                    url = replacement["preview_url"]
                    self.assertEqual(http.get(url).raise_for_status().json(), {"records": 1})
                    self.assertEqual(http.get(url.replace(url.split("/")[-2], "x" * 43)).status_code, 404)
                    original_archive = http.get(record["download_url"]).raise_for_status().content
                    # Force-stop the exact test workload before the service can
                    # take any graceful shutdown checkpoint.
                    service = delivery._publications[url.split("/")[-2]].service
                    with TemporaryDirectory(prefix="relay-forced-oci-stop-") as config:
                        sandbox._cleanup(sandbox._engine_env(config), service._name)
                    service.close(save=False)
                finally:
                    delivery.close()
                reopened_delivery = DeliveryService()
                try:
                    reopened_broker = Broker(root, sandbox, reopened_delivery)
                    reopened = reopened_broker.dispatch(PROJECT, "engineering.reopen", {
                        "conversation": CONVERSATION, "revision": record["revision"],
                    })
                    self.assertEqual(reopened["revision"], record["revision"])
                    self.assertEqual(reopened["sha256"], record["sha256"])
                    self.assertNotEqual(reopened["preview_url"], url)
                    with self.assertRaises(httpx.ConnectError):
                        http.get(url)
                    self.assertEqual(http.get(reopened["download_url"]).raise_for_status().content, original_archive)
                    self.assertEqual(http.get(reopened["preview_url"]).raise_for_status().json(), {"records": 1})
                finally:
                    reopened_delivery.close()

    def test_node_entry_passes_chromium_and_lives_across_http_requests(self):
        sandbox = ContainerSandbox(image=IMAGE, socket_path=SOCKET)
        delivery = DeliveryService()
        try:
            with TemporaryDirectory(prefix="relay-private-node-") as directory:
                broker = Broker(Path(directory) / "broker", sandbox, delivery)
                scope = {"conversation": CONVERSATION, "fresh": True}
                source = broker.dispatch(PROJECT, "engineering.inspect", scope)
                checked = broker.dispatch(PROJECT, "engineering.verify", {
                    **scope, "base": source["base"],
                    "edits": [{"path": name, "content": data.decode(), "expected_sha256": None}
                              for name, data in NODE_FILES.items()], "browser": NODE_CHECK,
                })
                self.assertTrue(checked["ok"], checked.get("browser"))
                record = broker.dispatch(PROJECT, "engineering.deliver", {
                    "conversation": CONVERSATION, "ticket": checked["ticket"],
                })
                self.assertEqual(record["source_sha256"], fingerprint(NODE_FILES))
                url = record["preview_url"]
                with httpx.Client(follow_redirects=False, trust_env=False, timeout=6) as client:
                    self.assertEqual(client.get(url).raise_for_status().json(), {"requests": 0})
                    self.assertEqual(client.post(url, json={}).raise_for_status().json(), {"requests": 1})
                    self.assertEqual(client.get(url).raise_for_status().json(), {"requests": 1})
        finally:
            delivery.close()

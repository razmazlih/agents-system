"""Exercise the website grader's provenance, immutable delivered bytes, policies and deny paths."""

import asyncio
from contextlib import closing
from copy import deepcopy
from http.client import HTTPConnection
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from execution.delivery import DeliveryService
from orchestration.engineering import _has_operator_sequence
from scripts import accept_website as gate
from scripts.accept_repository_model import observe_run
from tests.website_delivery_replay import MODEL as SCRIPTED_MODEL, provider
from tests.website_fixture import SOURCE, fixture_bytes


def real_result():
    row = {"status": "completed", "usage": {"calls": 2, "uncertain_calls": 0, "input_tokens": 100, "output_tokens": 100, "cost_usd": 0},
           "result": {"simulated": False}}
    calls = [{"kind": "model.call", "detail": {"provider": "local", "transport": "local", "simulated": False,
              "input_tokens": 50, "output_tokens": 50, "cost_usd": 0, "model": gate.MODEL, "node_id": s}}
             for s in ("design", "implementation")]
    return row, calls


def rendered():
    checks = [{"type": kind, "passed": True} for kind in ("http_status", *gate.CHECKS, "responsive")]
    return {"passed": True, "error": None, "viewports": [
        {"width": w, "status": 200, "document_width": w, "checks": deepcopy(checks)} for w in (390, 1280)]}


class WebsiteRunTests(unittest.IsolatedAsyncioTestCase):
    async def test_checked_click_reaches_source_generation_but_empty_source_never_delivers(self):
        prompt = ('Build an offline website with a Save button. Use index.html, styles.css and app.js. '
                  'Fill #note with "Cloud note", click #save, and expect "Cloud note" in #entries.')
        design = {
            "design": "Save the entered note in the visible list.",
            "source_files": ["index.html", "styles.css", "app.js"],
            "browser": {"server": "static", "entry": ".", "actions": [
                ["fill", "#note", "Cloud note"], ["expect_text_exact", "#save", "Save"],
                ["click_expect_change", "#save", "#entries", "Cloud note"],
            ]},
        }
        responses = []
        with patch("tests.website_delivery_replay.plan", return_value=design), TemporaryDirectory(dir="/tmp") as tmp:
            # The scripted provider proposes a design, then returns no file edits.
            with provider("journal", prompt, {}, responses) as url:
                settings = {"MODEL_PROVIDER": "local", "MODEL_LOCAL_URL": url, "MODEL_LOCAL_NAME": SCRIPTED_MODEL}
                async with gate.services(Path(tmp), None, model_settings=settings, client_role="OPERATOR") as (api, publisher):
                    base = "/api/projects/default/conversations"
                    conversation = (await api.post(base, json={"title": "Empty source"})).raise_for_status().json()
                    chat = f"{base}/{conversation['id']}"
                    start = (await api.post(chat + "/messages", json={"prompt": prompt})).raise_for_status().json()
                    self.assertEqual(start["strategy"], "engineering")
                    run, events = await observe_run(api, f"{chat}/runs/{start['id']}", timeout=15)
                    stages = {event["kind"] for event in events}
                    self.assertIn("engineering.designed", stages)
                    self.assertTrue(any(row["stage"] == "generate" for row in responses))
                    self.assertEqual(run["status"], "failed")
                    self.assertFalse((run.get("result") or {}).get("delivery"))
                    self.assertNotIn("engineering.proposed", stages)
                    self.assertNotIn("engineering.delivered", stages)
                    self.assertEqual(publisher.publish_count, 0)


class WebsiteAcceptanceTests(unittest.TestCase):
    def test_checked_click_preserves_the_requested_control_result_and_order(self):
        click = {"type": "click", "selector": "#save"}
        result = {"type": "expect_text", "selector": "#entries", "text": "Cloud note"}
        required = [click, result]
        checked = {"type": "click_expect_change", "selector": "#save",
                   "result_selector": "#entries", "text": "Cloud note"}
        self.assertTrue(_has_operator_sequence([checked], required))
        count_change = dict(checked, result_selector="#count", text="1")
        self.assertTrue(_has_operator_sequence([count_change, result], required))
        for actions in ([dict(checked, selector="#other")], [count_change], [dict(checked, text="Rain note")],
                        [dict(checked, text_parts=["Cloud", "note"])],
                        [count_change, {"type": "click", "selector": "#clear"}, result],
                        [{"type": "click", "selector": "#clear"}, checked]):
            with self.subTest(actions=actions):
                self.assertFalse(_has_operator_sequence(actions, required))

    def test_model_stage_proof_rejects_simulated_wrong_and_unsettled_calls(self):
        row, events = real_result()
        self.assertEqual(gate.model_proof(row, events, gate.MODEL)["model_calls"], 2)
        for mutate in (lambda r, e:e.pop(), lambda r, e:e[1]["detail"].update(node_id="design"),
                       lambda r, e:e[1]["detail"].update(model="other"), lambda r, e:e[0]["detail"].update(simulated=True),
                       lambda r, e:r["usage"].update(uncertain_calls=1), lambda r, e:r["usage"].update(cost_usd=1),
                       lambda r, e:e[1]["detail"].update(provider="external"), lambda r, e:e[0]["detail"].update(transport="injected"),
                       lambda r, e:e[1]["detail"].update(input_tokens=0), lambda r, e:r["usage"].update(output_tokens=99),
                       lambda r, e:e[0]["detail"].update(cost_usd=False)):
            changed, calls = real_result()
            mutate(changed, calls)
            with self.assertRaises(gate.Failed):
                gate.model_proof(changed, calls, gate.MODEL)

    def test_independent_grade_requires_every_action_at_both_sizes(self):
        gate.grade_views(rendered())
        for mutate in (lambda r:r["viewports"].pop(), lambda r:r["viewports"][0]["checks"].pop(3),
                       lambda r:r["viewports"][0].update(document_width=1000),
                       lambda r:r["viewports"][1]["checks"][3].update(passed=False)):
            data = rendered()
            mutate(data)
            with self.assertRaises(gate.Failed):
                gate.grade_views(data)
        first, second = gate.challenge(), gate.challenge()
        self.assertNotEqual(first.actions[1].text, second.actions[1].text)
        self.assertNotIn(first.actions[1].text, gate.GOAL)

    def test_real_http_export_assets_and_delivery_policy_share_identity(self):
        service = DeliveryService()
        self.addCleanup(service.close)
        files = {name: data.encode() for name, data in SOURCE.items()}
        artifact = {**service.publish("website", files), "source_sha256": gate.fingerprint(files)}
        actual, headers = asyncio.run(gate.fetch_delivery(artifact, artifact["download_url"]))
        self.assertEqual(actual, files)
        self.assertIn("sandbox allow-scripts;", headers["index.html"]["content-security-policy"])
        self.assertIn("http://127.0.0.1:4173/", headers["app.js"]["content-security-policy"])
        self.assertNotIn(artifact["preview_url"], str(headers))
        for change in ({"source_sha256": "0"*64}, {"sha256": "0"*64}, {"preview_url": "http://example.invalid/"}):
            with self.assertRaises(gate.Failed):
                asyncio.run(gate.fetch_delivery({**artifact, **change}, artifact["download_url"]))
        with self.assertRaises(gate.Failed):
            fixture_bytes({**files, "app.js": b"unexpected"})
        expanded = {**files, "other.txt": b"unrequested"}
        extra = {**service.publish("website", expanded), "source_sha256": gate.fingerprint(expanded)}
        with self.assertRaisesRegex(gate.Failed, "standalone_source_inventory"):
            asyncio.run(gate.fetch_delivery(extra, extra["download_url"]))

    def test_independent_grade_also_requires_separate_delivery_policy_browser(self):
        exam = gate.challenge()
        files = {name: data.encode() for name, data in SOURCE.items()}
        headers = {name: {"content-type": "text/plain"} for name in files}
        protected = {**rendered(), "isolated_backend": True}
        with patch.object(gate, "check_browser", side_effect=[(rendered(), None), (protected, None)]) as invoke:
            gate.grade_export(object(), files, exam, headers)
        self.assertEqual(invoke.call_args_list[0].args[1], files)
        self.assertIn("site_grade.py", invoke.call_args_list[1].args[1])
        self.assertEqual(invoke.call_args_list[1].args[2].server, "python")
        with patch.object(gate, "check_browser", side_effect=[(rendered(), None), (rendered(), None)]):
            with self.assertRaisesRegex(gate.Failed, "isolated_delivery_policy_check"):
                gate.grade_export(object(), files, exam, headers)

    def test_policy_server_serves_assets_while_another_connection_waits(self):
        scope = {"__name__": "policy_fixture"}
        exec(gate.POLICY_SERVER, scope)
        with TemporaryDirectory() as temporary, scope["Server"](("127.0.0.1", 0), scope["Serve"]) as server:
            root = Path(temporary)
            scope["Path"] = root.joinpath
            scope["headers"] = {"app.js": {"Content-Type": "text/javascript"}}
            (root / "app.js").write_bytes(b"void 0")
            listener = Thread(target=server.serve_forever)
            listener.start()
            try:
                with socket.create_connection(server.server_address, timeout=1):
                    with closing(HTTPConnection(*server.server_address, timeout=1)) as client:
                        client.request("GET", "/app.js")
                        response = client.getresponse()
                        self.assertEqual((response.status, response.read()), (200, b"void 0"))
            finally:
                server.shutdown()
                listener.join()

    def test_blocked_preflight_never_submits_and_refuses_unpinned_images(self):
        with patch.object(gate.AcceptanceProfile, "inventory", return_value=(None, "model_missing")), patch.object(gate, "attempt") as submit:
            receipt = gate.measure(enabled=True)
            self.assertEqual(receipt["status"], "BLOCKED")
            self.assertEqual(receipt["attempts"], [])
            self.assertIn("pinned_loopback_model_unavailable", receipt["blockers"])
            submit.assert_not_called()
            with self.assertRaises(ValueError):
                gate.measure("relay:latest", True)

    def test_probe_cli_returns_blocked_receipt_without_opt_in(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"result.json"
            result = subprocess.run([sys.executable, "-m", "scripts.accept_website", "--output", str(path)],
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 2)
            self.assertTrue(path.is_file())
            import json
            receipt = json.loads(path.read_bytes())
            self.assertEqual((receipt["status"], receipt["attempts"]), ("BLOCKED", []))
            self.assertIn("inference_not_requested", receipt["blockers"])

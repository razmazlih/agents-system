"""Local acceptance preflight, attributed results and chat call limits."""

import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.runtime import INSTANCE_LOCK, InstanceLock
from execution.protocol import fingerprint
from models import Gateway
from scripts import accept_expenses, accept_website
from scripts.accept_development import ObservedDelivery
from scripts.static_preview import fetch_static_preview, project_preview_scope
from scripts import accept_local_execution as gate
from scripts.acceptance_profile import AcceptanceProfile


SHA = "a" * 40
PIN = "sha256:" + "b" * 64


class LocalExecutionAcceptanceTests(unittest.TestCase):
    def measure(self, directory, **overrides):
        args = dict(context=8192, image=None, engine="docker", socket=None,
                    run=True, development=True, operator_state=directory)
        return gate.measure(AcceptanceProfile(), **{**args, **overrides})

    def test_missing_provider_blocks_before_relay_dispatch(self):
        with (TemporaryDirectory() as directory,
              patch.object(gate, "revision", return_value=(SHA, False)),
              patch.object(AcceptanceProfile, "inventory", return_value=(None, "endpoint_unavailable")),
              patch.object(gate, "run_lane") as dispatch):
            report = self.measure(directory)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["blockers"], ["endpoint_unavailable"])
        self.assertEqual(report["lanes"]["website"]["blocker"], "preinstalled_execution_image_unselected")
        self.assertTrue(all(not lane["attempts"] for lane in report["lanes"].values()))
        dispatch.assert_not_called()

    def test_active_workbench_blocks_without_modifying_lock(self):
        with TemporaryDirectory() as directory, InstanceLock(directory):
            lock = Path(directory) / INSTANCE_LOCK
            before = lock.stat()
            with patch.object(gate, "revision", return_value=(SHA, False)), \
                    patch.object(AcceptanceProfile, "inventory", return_value=(PIN, "installed")), \
                    patch.object(gate, "ready_model", new_callable=AsyncMock) as readiness:
                report = self.measure(directory, development=False)
            self.assertEqual(report["blockers"], ["workbench_active"])
            self.assertEqual(lock.stat().st_mtime_ns, before.st_mtime_ns)
            readiness.assert_not_called()

    def test_preflight_ready_does_not_run_and_light_mode_never_checks_development(self):
        with (TemporaryDirectory() as directory,
              patch.object(gate, "revision", return_value=(SHA, False)),
              patch.object(AcceptanceProfile, "inventory", return_value=(PIN, "installed")),
              patch.object(gate, "ready_model", new_callable=AsyncMock, return_value={"effective_context_tokens": 4096}),
              patch.object(gate, "ContainerSandbox") as sandbox, patch.object(gate, "run_lane") as dispatch):
            report = self.measure(directory, run=False, development=False)
        self.assertEqual(report["status"], "READY")
        self.assertEqual(report["lanes"]["chat"]["effective_context_tokens"], 4096)
        self.assertEqual(report["lanes"]["repository"]["status"], "NOT_REQUESTED")
        self.assertEqual(report["lanes"]["website"]["status"], "NOT_REQUESTED")
        sandbox.assert_not_called()
        dispatch.assert_not_called()

    def test_software_preflight_reports_missing_detected_model(self):
        with TemporaryDirectory() as root, patch.object(gate, "revision", return_value=(SHA, False)):
            report = gate.measure(None, context=8192, image=None, engine="docker", socket=None, run=False,
                                  development=False, operator_state=root, software=True,
                                  model_endpoint="http://127.0.0.1:11434/v1", model_detection="model_missing")
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["model"]["inventory"], "model_missing")
        self.assertEqual(report["lanes"]["repository"]["status"], "NOT_REQUESTED")
        for lane in ("website", "expenses"):
            self.assertEqual(report["lanes"][lane]["blocker"], "preinstalled_execution_image_unselected")
            self.assertEqual(report["lanes"][lane]["attempts"], [])

    def test_real_attempt_preserves_failed_usage_and_runs_lanes_in_sequence(self):
        attempted = []

        async def exercise(directory, lane, sandbox, profile, context, attempt):
            self.assertTrue(directory.is_dir())
            attempted.append(directory)
            attempt["accounting"] = {"calls": 2, "uncertain_calls": 1}
            if lane == "repository":
                raise gate.repository.CriterionFailed("independent_oci_driver_failed")
            return {"verified_checks": 1}

        with (TemporaryDirectory() as directory,
              patch.object(gate, "revision", return_value=(SHA, False)),
              patch.object(AcceptanceProfile, "inventory", return_value=(PIN, "installed")),
              patch.object(gate, "ready_model", new_callable=AsyncMock, return_value={}),
              patch.object(gate, "ContainerSandbox"),
              patch.object(gate, "run_lane", side_effect=exercise)):
            report = self.measure(directory, image=PIN)
        self.assertEqual([item.name for item in attempted], ["chat", "repository", "website"])
        self.assertFalse(any(path.exists() for path in attempted))
        self.assertEqual(report["status"], "FAILED")
        failed = report["lanes"]["repository"]["attempts"][0]
        self.assertEqual((failed["reason"], failed["accounting"]["calls"]), ("independent_oci_driver_failed", 2))

    def test_provenance_uses_attribution_without_fixed_stage_or_ignoring_unknown_calls(self):
        row = {"result": {"simulated": False}, "usage": {"calls": 2, "cost_usd": 0, "uncertain_calls": 1}}
        result = {"kind": "model.call", "detail": {"model": "local:tag", "provider": "local",
                                                  "transport": "local", "simulated": False}}
        self.assertEqual(gate.provenance(row, [result], "local:tag"), {"confirmed_model_events": 1})
        result["detail"]["transport"] = "injected"
        with self.assertRaisesRegex(gate.repository.CriterionFailed, "local_model_provenance"):
            gate.provenance(row, [result], "local:tag")


class ExpensePreviewTests(unittest.IsolatedAsyncioTestCase):
    def test_random_challenge_proves_a_real_update_and_changes_the_filter_match(self):
        with patch("scripts.accept_expenses.secrets.randbelow", side_effect=[45, 0, 0]):
            persistent, search = accept_expenses.challenge(search=True)
        amounts = [a.text for a in persistent.actions if getattr(a, "selector", None) == "#amount"]
        self.assertNotEqual(amounts[0], amounts[-1])
        matches = [a.text for a in search.actions if getattr(a, "selector", None) == "#expenses > :only-child"]
        self.assertEqual(len(matches), 3)
        self.assertEqual(matches[0], matches[2])
        self.assertNotEqual(matches[0], matches[1])
        terms = [a.text for a in search.actions if getattr(a, "selector", None) == "#search"]
        for term, match in zip(terms[1:3], matches[1:3]):
            self.assertNotIn(term, match)
            self.assertIn(term.lower(), match.lower())

    def setUp(self):
        self.service = ObservedDelivery()
        self.addCleanup(self.service.close)
        self.files = {"index.html": b"<p>Calendar</p>", "app.js": b"void 0", "styles.css": b"p {color: red}"}

    def issue(self, storage):
        revision = "3" * 32
        binding = json.dumps(["one", "chat", revision], separators=(",", ":"))
        scope = sha256(binding.encode()).hexdigest() if storage else None
        delivery = self.service.publish("one", self.files, isolated_storage=storage, storage_scope=scope)
        delivery.update(revision=revision, source_sha256=fingerprint(self.files))
        return delivery, self.service.last_preview

    def test_preview_scope_comes_from_the_admitted_run_and_matching_project_head(self):
        chat, scope, revision, parent = (digit * 32 for digit in "1234")
        head = {"revision": revision, "parent_revision": parent, "source_sha256": "a" * 64, "sha256": "b" * 64}
        route = {"mode": "engineering", "project_scope": scope, "base": {"revision": parent}}
        evidence = {"revision": revision, "source_sha256": head["source_sha256"], "archive_sha256": head["sha256"]}
        result = {"verification": {"status": "passed"}, "simulated": False, "delivery": head, "engineering": evidence}
        run = {"id": "run", "strategy": "engineering", "project": "one", "status": "completed",
               "conversation": chat, "result": result, "delivery_route": route}

        def checked(*, prior=None, pinned=route, copies=1, current=head, **changes):
            events = [{"kind": "delivery.route", "detail": pinned}] * copies
            return project_preview_scope("one", chat, "run", {**run, "delivery_route": pinned, **changes},
                                         events, [current], prior=prior)

        self.assertEqual(checked(prior=scope), scope)
        for change in (dict(project="two"), dict(id="other"), dict(conversation="other"),
                       dict(copies=0), dict(copies=2), dict(prior="5" * 32), dict(pinned=dict(route, base=None)),
                       dict(pinned=dict(route, project_scope=chat)), dict(pinned=dict(route, project_scope=None)),
                       dict(delivery_route=dict(route, project_scope="5" * 32)),
                       dict(current=dict(head, revision=parent)), dict(current=dict(head, parent_revision=None)),
                       dict(current=dict(head, sha256="c" * 64)), dict(current=dict(head, source_sha256="c" * 64)),
                       dict(result=dict(result, simulated=True)),
                       dict(result=dict(result, engineering=dict(evidence, revision=parent)))):
            with self.subTest(keys=list(change)), self.assertRaises(accept_website.Failed):
                checked(**change)

    async def test_bound_storage_and_opaque_policies_cannot_substitute_for_each_other(self):
        delivery, observed = self.issue(True)
        files, policies = await fetch_static_preview(delivery, observed, "one", "chat")
        self.assertEqual(files, self.files)
        self.assertEqual(set(policies), set(files))
        with self.assertRaisesRegex(accept_website.Failed, "preview_isolation"):
            await accept_website.fetch_delivery(delivery, observed[0])
        for change, project, chat, code in (
                ({}, "two", "chat", "expense_publication_binding"),
                ({}, "one", "next", "expense_publication_binding"),
                ({"revision": "4" * 32}, "one", "chat", "expense_publication_binding"),
                ({"parent_revision": delivery["revision"]}, "one", "chat", "expense_revision_identity"),
                ({"preview_url": "http://wrong.invalid/"}, "one", "chat", "preview_origin"),
                ({"sha256": "0" * 64}, "one", "chat", "archive_digest"),
                ({"source_sha256": "0" * 64}, "one", "chat", "project_fingerprint")):
            with self.subTest(change=change, project=project, chat=chat), self.assertRaisesRegex(accept_website.Failed, code):
                await fetch_static_preview({**delivery, **change}, observed, project, chat)
        opaque, other = self.issue(False)
        self.assertEqual(await fetch_static_preview(opaque, other, "one", "chat"), (self.files, None))
        with self.assertRaisesRegex(accept_website.Failed, "expense_publication_binding"):
            await fetch_static_preview(opaque, observed, "one", "chat")
        with self.assertRaisesRegex(accept_website.Failed, "issued_local_delivery"):
            await fetch_static_preview(delivery, other, "one", "chat")

    async def test_expense_preview_checks_the_actual_wrapper_assets_and_denials(self):
        delivery, observed = self.issue(True)
        real = self.service.response

        def altered(headers, target, **kwargs):
            status, content, policy = real(headers, target, **kwargs)
            if code == "preview_isolation" and target.startswith("/p/") and status == 200:
                content = content.replace(b"<iframe ", b"<iframe hidden ")
            host = headers.get("Host", "").partition(".")[0]
            dest = headers.get("Sec-Fetch-Dest")
            if status == 404 and ((case == "navigation" and dest == "document")
                                  or (case == "host" and dest == "iframe" and len(host) == 52
                                      and target.endswith("/index.html") and target.split("/")[1] in observed[0])
                                  or (case == "zip" and target.endswith(".zip") and len(host) == 52)):
                return 200, b"unexpected", policy
            if status == 200 and dest == "script" and code == "preview_archive_divergence":
                content += b"\n"
            if status == 200 and dest == "style" and code == "delivered_document_policy":
                policy = {**policy, "Access-Control-Allow-Origin": "*"}
            return status, content, policy

        with patch.object(self.service, "response", side_effect=altered):
            for case in ("preview_isolation", "navigation", "host", "zip", "preview_archive_divergence",
                         "delivered_document_policy"):
                code = "expense_origin_escape" if case in {"navigation", "host", "zip"} else case
                with self.subTest(case=case), self.assertRaisesRegex(accept_website.Failed, code):
                    await fetch_static_preview(delivery, observed, "one", "chat")


class ChatCallLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_acceptance_model_detection_uses_native_inventory_at_loopback(self):
        endpoint = "http://127.0.0.1:11434/v1"
        with patch.object(gate, "model_preflight", new_callable=AsyncMock,
                          return_value={"model": "local:chat", "model_state": "installed"}) as preflight:
            selected, state = await gate.detect_profile({"DATA_DIR": "disposable"}, endpoint, PIN)
            self.assertEqual((selected.model, selected.expected_digest, state), ("local:chat", PIN, "installed"))
            preflight.assert_awaited_once_with({"DATA_DIR": "disposable", "MODEL_LOCAL_URL": endpoint})
        with patch.object(gate, "model_preflight") as preflight, self.assertRaises(ValueError):
            await gate.detect_profile({}, "http://remote.example/v1", None)
        preflight.assert_not_called()

    async def test_normal_chat_charges_incomplete_response_and_limits_retry(self):
        for cap in (1, 2):
            seen = []

            def answer(request):
                seen.append(request)
                choice = {"delta": {"content": "Beginning" if len(seen) == 1 else "A complete short answer."},
                          "finish_reason": "length" if len(seen) == 1 else "stop"}
                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                      text="data: " + json.dumps({"choices": [choice]}) + "\n\ndata: [DONE]\n\n")

            gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                       transport=httpx.MockTransport(answer))
            with TemporaryDirectory() as directory, patch("backend.app.Gateway.from_env", return_value=gateway):
                async with gate.chat_api(directory, {"MODEL_PROVIDER": "local", "RELAY_CHAT_MODEL_CALL_LIMIT": str(cap)}) as api:
                    base = "/api/projects/default/conversations"
                    chat = (await api.post(base, json={"title": "Limited calls"})).raise_for_status().json()["id"]
                    endpoint = f"{base}/{chat}"
                    job = (await api.post(endpoint + "/messages", json={"prompt": "Write a short greeting.",
                                                                       "mode": "direct"})).raise_for_status().json()
                    receipt = {}
                    run, events = await gate.repository.observe_run(api, f"{endpoint}/runs/{job['id']}",
                                                                    timeout=5, receipt=receipt)
            self.assertEqual(len(seen), cap)
            self.assertEqual(run["usage"]["calls"], cap)
            self.assertEqual(receipt["run_id"], job["id"])
            self.assertEqual(receipt["first_failure"]["kind"], "node.retry")
            self.assertNotIn("Beginning", json.dumps(receipt))
            if cap == 1:
                self.assertEqual((run["status"], run["error"]["code"]), ("failed", "budget_exhausted"))
                self.assertEqual(run["error"]["reason"], "task_calls")
            else:
                self.assertEqual(run["status"], "completed")
                self.assertEqual(run["result"]["answer"], "A complete short answer.")
                model_calls = [event["detail"] for event in events if event["kind"] == "model.call"]
                self.assertEqual(len(model_calls), cap)
                for call in model_calls:
                    self.assertEqual(call["provider"], "local")
                    self.assertEqual(call["model"], "fixture:local")
                    self.assertEqual(call["transport"], "injected")
                    self.assertIs(call["simulated"], True)

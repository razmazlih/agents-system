"""Local acceptance preflight, attributed results and chat call limits."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.runtime import INSTANCE_LOCK, InstanceLock
from models import Gateway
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

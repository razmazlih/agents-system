"""Unit controls for the public CI smoke gate; these do not run inference."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from scripts import ci_real_model_smoke as smoke


class ReceiptGrading(unittest.TestCase):
    def test_historical_smoke_stops_ci_before_provisioning(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/real-model-smoke.yml").read_text()
        self.assertLess(workflow.index("--preflight-only"), workflow.index("docker pull"))
        with TemporaryDirectory() as root, patch.object(smoke, "revision", return_value=("a" * 40, False)), \
                patch.object(smoke, "measure") as measure:
            receipt = Path(root) / "receipt.json"
            with patch("sys.argv", ["smoke", "--preflight-only", "--output", str(receipt)]):
                self.assertEqual(smoke.main(), 2)
            measure.assert_not_called()
            value = json.loads(receipt.read_text())
            self.assertEqual((value["status"], value["reason"], value["cases"]),
                             ("blocked", "fresh_prompt_required", []))

    def test_exact_single_object_extraction(self):
        target = {"status": "awaiting payment"}
        self.assertTrue(smoke.grade('{"status":"awaiting payment"}', target))
        for output in (
            '{"status":"shipped"}',
            '{"status":"awaiting payment","other":"additional"}',
            '{"status":"shipped","status":"awaiting payment"}',
            'prefix {"status":"awaiting payment"}',
            '[{"status":"awaiting payment"}]',
            ' ' * 1024 + '{"status":"awaiting payment"}',
        ):
            with self.subTest(output=output[:75]):
                self.assertFalse(smoke.grade(output, target))

    def test_model_event_receipt_rejects_mock_and_ambiguous_usage(self):
        record = {
            "status": "completed", "result": {"simulated": False},
            "usage": {"calls": 1, "uncertain_calls": 0, "cost_usd": 0, "input_tokens": 38, "output_tokens": 10},
        }
        detail = {
            "provider": "local", "model": smoke.MODEL, "simulated": False, "estimated": False,
            "input_tokens": 38, "output_tokens": 10, "cost_usd": 0,
        }
        events = [{"kind": "model.call", "detail": detail}]
        self.assertTrue(smoke.attributed(record, events))
        self.assertFalse(smoke.attributed(record, []))
        self.assertFalse(smoke.attributed(record, events + events))
        for key, value in (("provider", "mock"), ("model", "another:tag"), ("estimated", True),
                           ("simulated", True), ("cost_usd", 0.01), ("input_tokens", True)):
            changed = [{"kind": "model.call", "detail": {**detail, key: value}}]
            with self.subTest(key=key):
                self.assertFalse(smoke.attributed(record, changed))
        changed = deepcopy(record)
        changed["usage"]["uncertain_calls"] = 1
        self.assertFalse(smoke.attributed(changed, events))


class PinnedIdentity(unittest.IsolatedAsyncioTestCase):
    async def test_fixed_smoke_protocol_remains_blocked_before_any_request(self):
        from scripts.fresh_evaluation import published

        self.assertEqual(len(smoke.historical_prompts()), 4)
        self.assertTrue(all(published([prompt]) for prompt in smoke.historical_prompts()))
        with patch.object(smoke.httpx, "AsyncClient") as client:
            with self.assertRaisesRegex(smoke.Blocked, "fresh_prompt_required"):
                await smoke.measure({})
            client.assert_not_called()

    async def test_provider_identity_needs_one_exact_manifest(self):
        model = {"name": smoke.MODEL, "digest": "sha256:" + smoke.MODEL_DIGEST}
        models = [model]

        def handler(request):
            if request.url.path == "/api/version":
                return httpx.Response(200, json={"version": smoke.ENGINE})
            self.assertEqual(request.url.path, "/api/tags")
            return httpx.Response(200, json={"models": models})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client:
            await smoke.identity(client)
            models.append(model)
            with self.assertRaisesRegex(smoke.Blocked, "model_digest_mismatch"):
                await smoke.identity(client)
            models[:] = [{**model, "digest": "f" * 64}]
            with self.assertRaisesRegex(smoke.Blocked, "model_digest_mismatch"):
                await smoke.identity(client)
            models[:] = [{**model, "remote_model": "remote:latest"}]
            with self.assertRaisesRegex(smoke.Blocked, "model_digest_mismatch"):
                await smoke.identity(client)


class ExplicitStructuredGate(unittest.IsolatedAsyncioTestCase):
    async def test_strict_grader_does_not_credit_fenced_json(self):
        from types import SimpleNamespace

        class Gateway:
            async def generate(self, **kwargs):
                assert kwargs["json_object"] is True
                assert kwargs["allow_external"] is False
                assert kwargs["budget"].max_calls == 1
                kwargs["budget"].calls = 1
                return SimpleNamespace(
                    model=smoke.MODEL, provider="local", simulated=False, estimated=False, cost_usd=0,
                    input_tokens=12, output_tokens=7,
                    text='{"reference":"ZX-614"}' if '"reference"' in kwargs["prompt"]
                    else '```json\n{"status":"awaiting payment"}\n```',
                )

        receipt = {"structured_cases": []}
        await smoke.exercise_structured(Gateway(), receipt)
        self.assertEqual([r["exact_json_pass"] for r in receipt["structured_cases"]], [True, False])
        self.assertTrue(all(r["real_local_call"] for r in receipt["structured_cases"]))

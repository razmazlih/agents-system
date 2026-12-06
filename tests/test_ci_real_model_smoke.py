"""Unit controls for the public CI smoke gate; these do not run inference."""

from copy import deepcopy
import unittest

import httpx

from scripts import ci_real_model_smoke as smoke


class ReceiptGrading(unittest.TestCase):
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

"""Synthetic developer checks. These tests never contact Ollama."""

import argparse
from contextlib import redirect_stderr
from io import StringIO
import sys
import unittest
from unittest.mock import patch

from scripts.accept_automations import check_native_summary
from scripts.accept_memory import KEY, check_auto_recall
from scripts.acceptance_profile import parse_acceptance_args


MODEL = "selected:7b"
URL = "http://127.0.0.1:27183/v1"
PIN = "sha256:" + "a" * 64
FLAGS = ["--native-ollama", "--model-digest", PIN, "--model", MODEL, "--model-url", URL]


def parse(*flags):
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="qwen2.5:7b")
    parser.add_argument("--model-url")
    parser.add_argument("--embed-url")
    with patch.object(sys, "argv", ["fixture", *flags]), redirect_stderr(StringIO()):
        return parse_acceptance_args(parser)


class NativeAcceptanceTests(unittest.TestCase):
    @patch("lab.local_inventory.http.client.HTTPConnection")
    def test_opt_in_and_invalid_arguments_never_connect(self, connect):
        self.assertIsNone(parse().native)
        self.assertIsNone(parse("--model-url", URL).native)
        for flags in (["--native-ollama", "--model-url", URL], ["--model-digest", PIN],
                      ["--context-tokens", "16384"], FLAGS[:-2],
                      [*FLAGS, "--model-digest", "a" * 64], [*FLAGS, "--context-tokens", "0"],
                      [*FLAGS, "--model", "fixture:cloud"], [*FLAGS, "--model-url", "http://localhost/v1"],
                      [*FLAGS, "--embed-url", "http://remote.invalid/api/embed"]):
            with self.subTest(flags=flags), self.assertRaises(SystemExit):
                parse(*flags)
        connect.assert_not_called()

    @patch("scripts.acceptance_profile.inspect_inventory")
    def test_manifest_rechecked_before_sanitized_receipt(self, inventory):
        inventory.return_value = ({MODEL: PIN}, "installed")
        native = parse(*FLAGS, "--context-tokens", "16384").native
        inventory.assert_called_once_with(URL, (MODEL,))
        settings = native.settings()
        self.assertEqual(settings["MODEL_LOCAL_ENGINE"], "ollama")
        self.assertEqual(settings["MODEL_ENGINE_PARALLEL"], "1")
        self.assertEqual(settings["MODEL_CONTEXT_TOKENS"], "16384")
        self.assertEqual(settings["MODEL_LOCAL_REQUIRE_RESPONSE_MODEL"], "1")
        self.assertEqual(settings["MODEL_LOCAL_URL"], URL)
        self.assertEqual(native.receipt(), {"protocol": "ollama/api/chat", "digest": PIN, "context_tokens": 16384})
        self.assertEqual(inventory.call_count, 2)
        inventory.return_value = ({MODEL: "sha256:" + "b" * 64}, "installed")
        with self.assertRaises(RuntimeError):
            native.receipt()
        with self.assertRaises(RuntimeError):
            parse(*FLAGS)

    def test_scheduled_model_requires_confirmed_pinned_response(self):
        response = {"model": MODEL, "simulated": False, "usage": {"calls": 1, "uncertain_calls": 0}}
        check_native_summary(response, MODEL)
        for change in ({"model": "different"}, {"simulated": True}, {"usage": {"calls": 1, "uncertain_calls": 1}}):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                check_native_summary({**response, **change}, MODEL)

    def test_auto_recall_requires_real_scoped_read_only_evidence(self):
        result = {"answer": f"We chose `{KEY}`.", "simulated": False,
                  "memory": {"items": [{"id": "original", "revision": 1}]}}
        row = {"status": "completed", "strategy": "direct", "result": result,
               "usage": {"calls": 1, "cost_usd": 0, "uncertain_calls": 0}}
        call = {"kind": "model.call", "detail": {"provider": "local", "transport": "local",
                                                 "model": MODEL, "simulated": False}}

        def check(run, events):
            return check_auto_recall(run, events, MODEL, "original", "foreign")

        self.assertEqual(check(row, [call])["confirmed_model_events"], 1)
        for change in ({"answer": KEY + "-suffix"}, {"answer": KEY + " other-project-only-key"},
                       {"simulated": True}, {"delivery": {"id": 1}}, {"memory": {}},
                       {"memory": {"items": [{"id": "original", "revision": 2}]}},
                       {"memory": {"items": [*result["memory"]["items"], {"id": "foreign"}]}}):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                check({**row, "result": {**result, **change}}, [call])
        for change in ({"model": "other"}, {"transport": "injected"}, {"simulated": True}, {"node_id": "intent"}):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                check(row, [{**call, "detail": {**call["detail"], **change}}])
        for events in ([], [{**call, "kind": "intent.classified"}], [call, {"kind": "engineering.checked"}]):
            with self.subTest(events=events), self.assertRaises(RuntimeError):
                check(row, events)
        with self.assertRaises(RuntimeError):
            check({**row, "usage": {**row["usage"], "uncertain_calls": 1}}, [call])

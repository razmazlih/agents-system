"""Retained engineering revisions survive a new broker and stay conversation-scoped."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.request import urlopen
from unittest.mock import patch
from zipfile import ZipFile
import unittest

from execution.broker import Broker
from execution.delivery import DeliveryService
from execution.protocol import ExecutionError, digest


CHAT = "1" * 32
OTHER_CHAT = "2" * 32
CHECK = {"server": "static", "entry": "dist", "actions": [
    {"type": "expect_text", "selector": "h1", "text": "Stock"},
]}


class EngineeringRevisionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.broker = self.restart_broker()

    def restart_broker(self):
        delivery = DeliveryService()
        self.addCleanup(delivery.close)
        sandbox = SimpleNamespace(run=self.command)
        return Broker(self.root, sandbox, delivery, browser=self.browser)

    @staticmethod
    def command(files, argv, **kwargs):
        return SimpleNamespace(exit_code=0, duration_ms=1, stdout="", stderr="", artifacts={
            name: files["index.html"] + b"<!-- built -->" for name in kwargs["artifacts"]
        })

    @staticmethod
    def browser(sandbox, files, check, **kwargs):
        assert b"<h1>Stock</h1>" in files["dist/index.html"]
        return {"passed": True, "viewports": []}, None

    def call(self, operation, arguments=None, *, project="inventory"):
        return self.broker.dispatch(project, "engineering." + operation, arguments or {})

    def build(self, scope, edits):
        base = self.call("inspect", scope)["base"]
        verified = self.call("verify", dict(scope, base=base, edits=edits,
                             browser=CHECK, build_outputs=["dist/index.html"]))
        self.assertTrue(verified["ok"])
        return verified

    def initial_build(self):
        return self.build({"conversation": CHAT}, [
            {"path": "index.html", "content": "<h1>Stock</h1>", "expected_sha256": None},
            {"path": "README.md", "content": "Inventory instructions", "expected_sha256": None},
        ])

    def deliver(self, evidence, conversation=CHAT):
        delivered = self.call("deliver", {"ticket": evidence["ticket"], "conversation": conversation})
        self.assertEqual(delivered["source_sha256"], evidence["source_sha256"])
        return delivered

    def package(self, delivery):
        with urlopen(delivery["download_url"], timeout=3) as response:
            raw = response.read()
        self.assertEqual(digest(raw), delivery["sha256"])
        with ZipFile(BytesIO(raw)) as archive:
            return {name: archive.read(name) for name in archive.namelist()}

    def test_followup_keeps_exact_parent_and_rebuilds_without_stale_dist(self):
        first = self.deliver(self.initial_build())
        original = self.package(first)
        self.broker.delivery.close()
        self.broker = self.restart_broker()
        scoped = {"conversation": CHAT, "revision": first["revision"]}
        reopened = self.call("reopen", scoped)
        self.assertEqual(reopened, self.call("reopen", scoped))
        self.assertNotEqual(first["download_url"], reopened["download_url"])
        self.assertEqual(self.package(reopened), original)

        first_source = self.call("source", dict(scoped, paths=["index.html"]))["files"][0]
        self.assertEqual(first_source["content"], "<h1>Stock</h1>")
        self.assertEqual(self.call("inspect", scoped)["verification"]["build_outputs"], ["dist/index.html"])
        self.broker.dispatch("inventory", "files.write", {
            "path": "index.html", "content": "Manually managed source", "expected_sha256": None,
        })
        edited = self.deliver(self.build(scoped, [{"path": "index.html", "content": '<h1>Stock</h1><input type="search">',
                                                 "expected_sha256": first_source["sha256"]}]))
        self.assertEqual(edited["parent_revision"], first["revision"])
        self.assertNotEqual(edited["revision"], first["revision"])
        package = self.package(edited)
        self.assertEqual(package["README.md"], original["README.md"])
        self.assertIn(b'type="search"', package["dist/index.html"])
        self.assertEqual(self.package(reopened), original)
        live = self.broker.dispatch("inventory", "files.read", {"path": "index.html"})
        self.assertEqual(live["content"], "Manually managed source")

    def test_foreign_ticket_revision_and_stale_edit_are_denied(self):
        verified = self.initial_build()
        with self.assertRaisesRegex(ExecutionError, "fresh sandbox verification"):
            self.deliver(verified, OTHER_CHAT)
        delivered = self.deliver(verified)
        foreign = {"conversation": OTHER_CHAT, "revision": delivered["revision"]}
        for operation in ("inspect", "source", "reopen"):
            with self.subTest(operation=operation), self.assertRaises(ExecutionError) as error:
                self.call(operation, foreign)
            self.assertEqual(error.exception.code, "revision_unavailable")
        scoped = dict(foreign, conversation=CHAT)
        with self.assertRaises(ExecutionError) as error:
            self.call("source", scoped, project="foreign")
        self.assertEqual(error.exception.code, "revision_unavailable")
        with self.assertRaisesRegex(ExecutionError, "current source revision"):
            self.build(scoped, [{"path": "index.html", "content": "<h1>Stock</h1><!-- changed -->", "expected_sha256": "a" * 64}])

    def test_test_only_cannot_edit_or_issue_delivery_and_quota_preserves_existing_receipt(self):
        first = self.deliver(self.initial_build())
        scope = {"conversation": CHAT, "revision": first["revision"]}
        base = self.call("inspect", scope)["base"]
        arguments = dict(scope, base=base, edits=[], browser=CHECK, build_outputs=["dist/index.html"])
        with self.assertRaises(ExecutionError) as error:
            self.call("verify", arguments)
        self.assertEqual(error.exception.code, "unchanged_source")
        checked = self.call("verify", dict(arguments, test_only=True))
        self.assertTrue(checked["ok"])
        self.assertNotIn("ticket", checked)
        edits = [{"path": "notes.txt", "content": "new", "expected_sha256": None}]
        with self.assertRaises(ExecutionError) as error:
            self.call("verify", dict(arguments, test_only=True, edits=edits))
        self.assertEqual(error.exception.code, "invalid_arguments")
        candidate = self.build(scope, edits)
        with patch("execution.engineering_revisions.MAX_REVISIONS", 1), self.assertRaises(ExecutionError) as error:
            self.deliver(candidate)
        self.assertEqual(error.exception.code, "revision_capacity")
        self.assertEqual(self.package(self.call("reopen", scope)), self.package(first))

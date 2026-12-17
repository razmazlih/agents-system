"""Phase 4 project memory, continuity and backup through public boundaries."""

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import secrets
import sqlite3
from pathlib import Path
from threading import Barrier
import time
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from backend.app import create_app
from execution.broker import Broker
from memory.continuity import compact
from memory.knowledge import Knowledge, MemoryConflict
from memory.store import CONVERSATION_SCHEMA, ENGINEERING_SCHEMA, INTEGRATION_SCHEMA, SCHEMA, SCHEMA_VERSION, Store, check_schema
from models import Gateway
from scripts.archive import backup, restore, verify

EXACT = "Relay persists decisions in SQLite with page tag mercury-42."


class ProjectMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.headers = {role: {"Authorization": "Bearer " + keys[role + "_TOKEN"]}
                        for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.app = create_app(dict(keys, DATA_DIR=str(self.root / "data"), MODEL_PROVIDER="mock"))
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        for project in ("one", "two"):
            self.call("POST", "/api/projects", {"id": project, "title": project}, status=201)
        self.base = "/api/projects/one/memory"

    def call(self, method, path, body=None, *, role="OPERATOR", status=200):
        response = self.client.request(method, path, json=body, headers=self.headers[role])
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def create(self, content=EXACT, **options):
        payload = dict({"title": "Storage design", "content": content, "category": "decision",
                        "key": "store-1", "model_context": True}, **options)
        return self.call("POST", self.base, payload, status=201)

    def test_explicit_message_promotion_preserves_role_and_exact_source(self):
        conversation = self.call("POST", "/api/projects/one/conversations", {"title": "Discuss evidence"}, status=201)["id"]
        path = "/api/projects/one/conversations/" + conversation
        self.call("POST", path + "/messages", {"mode": "direct", "prompt": EXACT}, status=202)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            messages = self.call("GET", path)["messages"]
            if len(messages) == 2:
                break
            time.sleep(.04)
        self.assertEqual([m["role"] for m in messages], ["user", "assistant"])
        route = self.base + "/from-conversation"
        for message in messages:
            body = {"conversation": conversation, "message_id": message["id"], "title": "Discussion",
                    "expected_sha256": sha256(message["content"].encode()).hexdigest(), "category": "decision"}
            self.call("POST", route, body, role="VIEWER", status=403)
            self.call("POST", "/api/projects/two/memory/from-conversation", body, status=404)
            self.call("POST", route, dict(body, expected_sha256="0"*64), status=409)
            stored = self.call("POST", route, body, status=201)
            self.assertEqual(stored["trust"], {"user": "user_recorded", "assistant": "model_assumption"}[message["role"]])
            self.assertEqual(stored["source"]["origin"], message["role"])
            self.assertFalse(stored["model_context"])
            self.assertEqual(stored["source"]["sha256"], body["expected_sha256"])
            self.assertEqual(self.call("POST", route, body, status=201)["id"], stored["id"])
            self.call("POST", route, dict(body, model_context=True), status=409)

    def finished_turn(self, project, prompt, **options):
        root = "/api/projects/" + project + "/conversations"
        conversation = self.call("POST", root, {"title": "Quick memory"}, status=201)["id"]
        path = root + "/" + conversation
        run = self.call("POST", path + "/messages", {"mode": "direct", "prompt": prompt, **options}, status=202)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            result = self.call("GET", path + "/runs/" + run["id"])
            if result["status"] == "completed":
                return path, self.call("GET", path)["messages"], result
            time.sleep(.03)
        self.fail("Conversation did not complete: " + result["status"])

    def test_quick_save_is_scoped_durable_and_available_to_future_chats(self):
        prompt = "קוראים לי נטע. הצבע האהוב עליי הוא סגול."
        path, messages, _ = self.finished_turn("one", prompt)
        conversation = path.rsplit("/", 1)[1]
        route = self.base + "/quick-save"
        self.assertFalse(messages[0].get("memory_saved"))
        for message in messages:
            selection = {"conversation": conversation, "message_id": message["id"]}
            self.call("POST", route, selection, role="VIEWER", status=403)
            self.call("POST", "/api/projects/two/memory/quick-save", selection, status=404)
            self.call("POST", route, dict(selection, content="tampered"), status=422)
            saved = self.call("POST", route, selection, status=201)
            self.assertEqual(saved["content"], message["content"])
            self.assertEqual(saved["category"], "message")
            self.assertEqual(saved["trust"], "user_recorded" if message["role"] == "user" else "model_assumption")
            self.assertTrue(saved["model_context"])
            self.assertTrue(saved["title"])
            self.assertEqual(saved["source"]["sha256"], sha256(saved["content"].encode()).hexdigest())
            self.assertEqual(saved, self.call("POST", route, selection, status=201))
            if message["role"] == "user":
                selected = saved
        self.assertTrue(all(row["memory_saved"] for row in self.call("GET", path)["messages"]))
        for query in ("מה השם שלי?", "מה הצבע האהוב עליי?"):
            _, _, result = self.finished_turn("one", query)
            items = result["result"]["memory"]["items"]
            self.assertTrue(any(item["id"] == selected["id"] and prompt in item["excerpt"] for item in items))
        _, _, other = self.finished_turn("two", "מה השם שלי?")
        self.assertNotIn("memory", other["result"])
        self.call("DELETE", self.base + "/" + selected["id"],
                  {"confirm_id": selected["id"], "expected_revision": 1}, role="ADMIN")
        self.assertFalse(self.call("GET", path)["messages"][0].get("memory_saved"))

    def test_quick_save_recognizes_an_explicit_decision_label(self):
        path, messages, _ = self.finished_turn("one", "החלטה: הממשק יוצג בעברית")
        saved = self.call("POST", self.base + "/quick-save", {
            "conversation": path.rsplit("/", 1)[1], "message_id": messages[0]["id"],
        }, status=201)
        self.assertEqual(saved["category"], "decision")
        self.assertEqual(saved["content"], messages[0]["content"])

    def test_answer_receives_query_matching_passage_with_revision_and_scope(self):
        fact = "לטקס הפתיחה נבחר האולם הסגול."
        record = self.create(content=("תיעוד כללי של ההכנות. " * 28) + fact, key="")
        self.create(content=fact + " חומר חסוי.", key="", model_context=False)
        _, _, run = self.finished_turn("one", "איזה אולם נבחר לטקס הפתיחה?")
        items = run["result"]["memory"]["items"]
        self.assertEqual([item["id"] for item in items], [record["id"]])
        self.assertIn(fact, items[0]["excerpt"])
        self.assertIn(items[0]["excerpt"], record["content"])
        self.assertEqual(items[0]["reference"], f"memory:{record['id']}@1")
        self.assertLessEqual(len(items[0]["excerpt"].encode()), 520)
        self.assertIn(fact, run["result"]["sources"][0]["text"])
        self.assertTrue(items[0]["truncated"])
        self.assertTrue(run["result"]["sources"][0]["truncated"])

    def test_clipped_identifiers_stay_passages_in_both_project_and_shared_memory(self):
        field = "Northwest greenhouse humidity sensor calibration label"
        prefix = f"The {field} is "
        identifier = "GR-" + "da37be80" * 10
        body = prefix + identifier
        title = "Calibration sheet for the greenhouse monitoring network"
        self.create(title=title, content=body, key="")
        service = self.app.state.memory
        evidence = service.evidence
        with patch.object(service, "shared_knowledge") as shared:
            shared.includes.side_effect = lambda project: project == "two"
            shared.lookup.return_value = ([dict(id="calibration", version=1, kind="document", title=title,
                                                body=body, provenance={"source_id": "technical-manual"})], None)
            for project, scope in (("one", "project"), ("two", "shared")):
                with self.subTest(scope=scope):
                    goal = f"Search the {scope} notes for the {field}. Return only the identifier."
                    _, _, full = self.finished_turn(project, goal, mode="auto")
                    result = full["result"]
                    self.assertEqual(result["answer"], identifier)
                    self.assertEqual(result["verification"]["basis"], "recorded_evidence")
                    self.assertNotIn("truncated", result["sources"][0])
                    item, = result["memory"]["items"]
                    self.assertNotIn("truncated", item)

                    # Give the service room for the field and part of its value.
                    limit = max(450, len(json.dumps(item).encode()) + len(prefix))

                    async def restricted(project, goal, allowance, *, shared_query):
                        return await evidence(project, goal, min(allowance, limit), shared_query=shared_query)

                    with patch.object(service, "evidence", restricted):
                        _, _, limited = self.finished_turn(project, goal, mode="auto")
                    result = limited["result"]
                    item, = result["memory"]["items"]
                    source, = result["sources"]
                    self.assertTrue(item["excerpt"].startswith(prefix))
                    self.assertGreater(len(item["excerpt"]), len(prefix))
                    self.assertLess(len(item["excerpt"]), len(body))
                    self.assertLessEqual(len(json.dumps([item], separators=(",", ":")).encode()), limit)
                    self.assertEqual(source["text"], item["excerpt"])
                    self.assertNotEqual(result["answer"], item["excerpt"][len(prefix):])
                    self.assertNotIn("basis", result["verification"])
                    self.assertTrue(item["truncated"])
                    self.assertTrue(source["truncated"])

    def test_quick_save_quote_only_message_preserves_passage_and_comment(self):
        path, messages, _ = self.finished_turn("one", "", replies=[{"quote": "First paragraph", "comment": "Keep it"}])
        saved = self.call("POST", self.base + "/quick-save", {
            "conversation": path.rsplit("/", 1)[1], "message_id": messages[0]["id"],
        }, status=201)
        self.assertEqual(saved["content"], "First paragraph\n\nKeep it")
        hits = self.call("GET", self.base + "?q=paragraph")["items"]
        self.assertEqual(hits[0]["label"], "quoted passage")
        _, _, run = self.finished_turn("one", "What was the first paragraph?")
        item, = run["result"]["memory"]["items"]
        self.assertEqual((item["label"], item["trust"]), ("quoted passage", "untrusted"))
        # A complete indexed section can still omit part of the saved message.
        self.assertEqual(item["excerpt"], "First paragraph")
        self.assertTrue(item["truncated"])
        self.assertEqual(run["result"]["sources"][0]["trust"], "untrusted")
        self.assertEqual(self.call("GET", self.base + "/" + saved["id"])["trust"], "user_recorded")

    def test_repeated_model_assumptions_do_not_crowd_out_matching_user_input(self):
        source = self.create(title="Dispatch", content="The Baltic dispatch frequency is 23 kHz.", key="")
        for index in range(5):
            self.app.state.memory.knowledge.create(
                "one", category="decision", trust="model_assumption", title="Baltic dispatch target frequency",
                content=f"The target dispatch frequency for Baltic is {170 + index} kHz.",
                evidence_key="", model_context=True, actor="operator")
        _, _, run = self.finished_turn("one", "What is the Baltic dispatch target frequency?")
        items = run["result"]["memory"]["items"]
        self.assertEqual(items[0]["id"], source["id"])
        self.assertLessEqual(len(items), 4)
        _, _, previous = self.finished_turn("one", "What did you suggest for the Baltic dispatch target frequency?")
        self.assertEqual(previous["result"]["memory"]["items"][0]["trust"], "model_assumption")

    def test_auto_limits_prior_project_search_hints_and_drops_stale_assumptions_on_reassessment(self):
        self.create(title="Saffron", content="Saffron has four wings.", key="")
        self.app.state.memory.knowledge.create(
            "one", category="decision", trust="model_assumption", title="Saffron",
            content="Saffron has twenty wings.", evidence_key="", model_context=True, actor="operator")
        for prompt, expected in (("Tell me more.", {"user_recorded", "model_assumption"}),
                                 ("Explain refraction.", set()),
                                 ("Correction: Saffron has seven wings.", {"user_recorded"}),
                                 ("New topic: describe Saffron.", {"user_recorded"})):
            with self.subTest(prompt=prompt):
                path, _, _ = self.finished_turn("one", "Our topic is Saffron.", mode="auto")
                run = self.call("POST", path + "/messages", {"prompt": prompt, "mode": "auto"}, status=202)
                route = path + "/runs/" + run["id"]
                self.client.get(route + "/stream", headers=self.headers["OPERATOR"]).raise_for_status()
                result = self.call("GET", route)
                self.assertEqual(result["status"], "completed", result.get("error"))
                items = result["result"].get("memory", {}).get("items", [])
                self.assertEqual({item["trust"] for item in items}, expected)

    def test_auto_retains_a_recent_fact_among_many_earlier_topic_matches(self):
        gateway = self.app.state.integrations.gateway
        original = gateway.generate
        for earlier, change, question in (
            ("The Linden exhibit fabric is cotton.", "Linden now uses linen.",
             "What is the fabric for the Linden exhibit?"),
            ("החומר לפסל בנחלון הוא עץ.", "תיקון: בנחלון משתמשים בזכוכית.",
             "מה החומר לפסל בנחלון?"),
        ):
            with self.subTest(question=question):
                prompts = [f"{earlier} ({i})" for i in range(17)]
                prompts += ["The lobby opens at noon.", change, *(f"Sketch {i}." for i in range(8))]
                path, _, _ = self.finished_turn("one", prompts[0], mode="auto")
                observed = []

                async def capture(**kwargs):
                    if kwargs["prompt"].startswith("{"):
                        data = json.loads(kwargs["prompt"])
                        if data.get("task") == question:
                            observed.extend(row["content"] for row in data["conversation"])
                    return await original(**kwargs)

                with patch.object(gateway, "generate", capture):
                    for prompt in [*prompts[1:], question]:
                        run = self.call("POST", path + "/messages", {"mode": "auto", "prompt": prompt}, status=202)
                        route = path + "/runs/" + run["id"]
                        self.client.get(route + "/stream", headers=self.headers["OPERATOR"]).raise_for_status()
                        self.assertEqual(self.call("GET", route)["status"], "completed")
                self.assertIn(change, observed)
                self.assertIn(prompts[16], observed)
                self.assertLess(observed.index(prompts[16]), observed.index(change))

    def edit(self, row, **changes):
        payload = {key: row[key] for key in ("title", "content", "key", "status", "model_context")}
        payload.update(expected_revision=row["revision"], **changes)
        return self.call("PUT", self.base + "/" + row["id"], payload)

    def test_conflict_scope_revision_approval_and_deletion(self):
        winner = self.create()
        old = self.create("Relay persists decisions in YAML.", key="Store-1")
        sealed = self.create("SQLite off-scope private memory.", key="", model_context=False)
        other = self.call("POST", "/api/projects/two/memory", {
            "title": "Foreign project", "content": "SQLite excluded project content.", "category": "decision",
            "model_context": True,
        }, status=201)
        self.call("GET", self.base, role="VIEWER", status=403)
        self.call("GET", self.base + "/" + other["id"], status=404)
        self.call("GET", "/api/projects/absent/memory", status=404)
        state = self.app.state.memory.knowledge
        self.assertTrue(state.get("one", winner["id"])["conflict"])
        self.assertEqual(state.candidates("one", "SQLite", context=True), [])
        discarded = self.edit(old, status="stale")
        self.assertEqual(discarded["revision"], 2)
        self.assertFalse(state.get("one", winner["id"])["conflict"])
        self.assertEqual({hit["id"] for hit in state.candidates("one", "SQLite", context=True)}, {winner["id"]})
        self.assertEqual({hit["id"] for hit in state.candidates("one", "SQLite", status="active")},
                         {winner["id"], sealed["id"]})
        revisions = self.call("GET", self.base + "/" + old["id"])["revisions"]
        self.assertEqual(revisions[0]["status"], "active")
        self.call("PUT", self.base + "/" + old["id"], {"title": old["title"], "content": old["content"],
                  "status": "active", "expected_revision": 1}, status=409)
        pref = {"title": "Language", "content": "Prefer Hebrew when possible.", "category": "preference",
                "model_context": True, "approve": True}
        self.call("POST", self.base, pref, status=403)
        self.call("POST", self.base, dict(pref, approve=False), role="ADMIN", status=403)
        preference = self.call("POST", self.base, pref, role="ADMIN", status=201)
        self.assertEqual(preference["trust"], "user_approved")
        self.call("PUT", self.base + "/" + preference["id"], dict(
            title="Language", content="English", status="active", expected_revision=1, approve=True,
        ), status=403)
        self.call("DELETE", self.base + "/" + winner["id"], {"confirm_id": winner["id"], "expected_revision": 1},
                  role="ADMIN")
        self.call("GET", self.base + "/" + winner["id"], status=404)

    def test_document_origin_and_bounds(self):
        data = "כותרת,ערך\nמסד נתונים,SQLite\n".encode()
        body = {"filename": "facts.csv", "content_base64": base64.b64encode(data).decode(), "model_context": True}
        item = self.call("POST", self.base + "/ingest", body, status=201)
        self.assertEqual(item["trust"], "untrusted")
        self.assertEqual(item["source"]["sha256"], sha256(data).hexdigest())
        self.assertIn("SQLite", item["content"])
        hit = self.call("GET", self.base + "?q=SQLite&category=document&trust=untrusted")["items"][0]
        self.assertEqual(hit["id"], item["id"])
        self.assertTrue(hit["score"])
        self.call("PUT", self.base + "/" + item["id"], {
            "title": "Rewrite", "content": "Altered", "status": "active", "expected_revision": 1,
        }, status=409)
        self.call("POST", self.base + "/ingest", dict(body, filename="../facts.csv"), status=422)
        self.call("POST", self.base + "/ingest", dict(body, content_base64="!notbase64"), status=422)
        self.call("POST", self.base + "/ingest", dict(body, filename="facts.pdf"), status=503)

    def test_utf8_quota_rejects_edit_atomically_then_reuses_released_bytes(self):
        with patch("memory.knowledge.MAX_PROJECT_BYTES", 8):
            first = self.create("אב", key="")
            second = self.create("גד", key="")
            path = self.base + "/" + first["id"]
            original = self.call("GET", path)
            self.call("PUT", path, {"title": "Too large", "content": "אבה", "status": "active",
                                    "expected_revision": 1}, status=422)
            self.assertEqual(self.call("GET", path), original)
            self.call("POST", "/api/projects/two/memory", {
                "category": "decision", "title": "Independent quota", "content": "אבגד",
            }, status=201)
            self.call("DELETE", self.base + "/" + second["id"],
                      {"confirm_id": second["id"], "expected_revision": 1}, role="ADMIN")
            updated = self.edit(first, content="אבגד")
        self.assertEqual((updated["content"], updated["revision"]), ("אבגד", 2))
        self.assertEqual(self.call("GET", path)["revisions"], [first])

    def test_deletion_requires_role_project_confirmation_and_current_revision(self):
        original = self.create()
        edited = self.edit(original, content="Newly reviewed design")
        key = edited["id"]
        path = self.base + "/" + key
        confirmation = {"confirm_id": key, "expected_revision": edited["revision"]}
        self.call("DELETE", path, confirmation, role="OPERATOR", status=403)
        self.call("DELETE", "/api/projects/two/memory/" + key, confirmation, role="ADMIN", status=404)
        self.call("DELETE", path, dict(confirmation, confirm_id="0" * 32), role="ADMIN", status=409)
        self.call("DELETE", path, dict(confirmation, expected_revision=1), role="ADMIN", status=409)
        self.assertEqual(self.call("GET", path), dict(edited, revisions=[original]))
        self.call("DELETE", path, confirmation, role="ADMIN")
        with closing(Store(self.root / "data" / "workbench.sqlite3")) as reopened:
            knowledge = Knowledge(reopened)
            with self.assertRaises(KeyError):
                knowledge.get("one", key, history=True)
            self.assertEqual(knowledge.candidates("one", "reviewed"), [])
        self.assertEqual(self.call("GET", self.base + "/export?include_revisions=true")["items"], [])

    def test_export_pages_include_requested_history_only_for_this_project(self):
        records = [self.create(f"Decision {i}", key="") for i in range(7)]
        self.edit(records[0], content="Reviewed decision")
        self.call("POST", "/api/projects/two/memory", {
            "category": "decision", "title": "Other project", "content": "Foreign scope",
        }, status=201)
        export = self.base + "/export"
        current = self.call("GET", export + "?limit=50")
        self.assertTrue(all("revisions" not in row for row in current["items"]))
        first = self.call("GET", export + "?include_revisions=true&limit=50")
        self.assertEqual(first["next_offset"], 5)
        last = self.call("GET", export + f"?include_revisions=true&limit=50&offset={first['next_offset']}")
        self.assertIsNone(last["next_offset"])
        combined = first["items"] + last["items"]
        self.assertCountEqual([row["id"] for row in combined], [row["id"] for row in records])
        versions = {row["id"]: row["revisions"] for row in combined}
        self.assertEqual(versions.pop(records[0]["id"]), [records[0]])
        self.assertTrue(all(history == [] for history in versions.values()))

    def connect_workspace(self):
        worker = Broker(self.root / "broker", None, None)

        class WorkspaceClient:
            async def call(self, project, operation, args=None):
                return worker.dispatch(project, operation, args or {})

        self.app.state.memory.broker = self.app.state.execution_broker = WorkspaceClient()
        return worker

    def test_repository_incremental_restore_and_index_exclusion(self):
        self.connect_workspace()

        def write(content, expected=None, path="README.md"):
            return self.call("POST", "/api/projects/one/engineering/actions", {
                "operation": "files.write",
                "arguments": {"path": path, "content": content, "expected_sha256": expected},
            })

        write("Repository storage uses SQLite.")
        path = self.base + "/repository/refresh"
        self.assertEqual(self.call("POST", path, {"model_context": True})["added"], 1)
        self.assertEqual(self.call("POST", path, {"model_context": True})["unchanged"], 1)
        item, = self.call("GET", self.base)["items"]
        digest = item["source"]["sha256"]
        write("Repository storage uses WAL.", digest)
        changed, = self.call("GET", self.base)["items"]
        self.assertEqual(changed["id"], item["id"])
        self.assertEqual(changed["revision"], 2)
        self.assertIn("WAL", changed["content"])
        self.assertEqual(self.call("GET", "/api/projects/two/memory")["items"], [])
        write("Other text.", path="other.md")
        # An empty file drops from the indexable manifest. Restoring the exact bytes reactivates it.
        blank = write(" \n", changed["source"]["sha256"])
        self.assertEqual(self.call("GET", self.base + "/" + item["id"])["status"], "stale")
        write(changed["content"], blank["sha256"])
        restored = self.call("GET", self.base + "/" + item["id"])
        self.assertEqual(restored["status"], "active")
        self.assertEqual(restored["source"]["sha256"], changed["source"]["sha256"])
        self.call("DELETE", self.base + "/" + restored["id"], {
            "confirm_id": restored["id"], "expected_revision": restored["revision"],
        }, role="ADMIN")
        self.call("POST", path, {"model_context": True})
        self.assertEqual({row["source"]["locator"] for row in self.call("GET", self.base)["items"]}, {"other.md"})

    def test_repository_context_revocation_survives_missing_file_and_restoration(self):
        broker = self.connect_workspace()
        file = {"path": "policy.md", "content": "Mercury project requirements", "expected_sha256": None}
        saved = broker.dispatch("one", "files.write", file)
        refresh = self.base + "/repository/refresh"
        self.call("POST", refresh, {"model_context": True})
        original, = self.call("GET", self.base)["items"]
        blank = broker.dispatch("one", "files.write", dict(file, content=" ", expected_sha256=saved["sha256"]))
        self.call("POST", refresh, {"model_context": True})
        self.assertEqual(self.call("GET", self.base + "/" + original["id"])["status"], "stale")
        self.call("POST", refresh, {"model_context": False})
        suspended = self.call("GET", self.base + "/" + original["id"])
        self.assertEqual((suspended["status"], suspended["model_context"]), ("stale", False))
        self.assertEqual(suspended["revisions"][0]["status"], "stale")
        broker.dispatch("one", "files.write", dict(file, expected_sha256=blank["sha256"]))
        self.call("POST", refresh, {"model_context": False})
        restored = self.call("GET", self.base + "/" + original["id"])
        self.assertEqual((restored["status"], restored["source"]["sha256"]), ("active", saved["sha256"]))
        self.assertFalse(restored["model_context"])
        with closing(Store(self.root / "data" / "workbench.sqlite3")) as reopened:
            self.assertEqual(Knowledge(reopened).candidates("one", "Mercury", context=True), [])

    def test_changed_manifest_during_refresh_hides_old_index_and_retry_publishes_once(self):
        broker = self.connect_workspace()
        route = self.base + "/repository/refresh"
        policy = {"model_context": True}
        source = {"path": "design.md", "content": "Original design", "expected_sha256": None}
        saved = broker.dispatch("one", "files.write", source)
        self.call("POST", route, policy)
        indexed, = self.call("GET", self.base)["items"]
        manual = self.create()
        new = broker.dispatch("one", "files.write", dict(source, content="Intermediate", expected_sha256=saved["sha256"]))
        scan = self.app.state.memory.broker.call

        async def scan_while_source_changes(project, operation, args=None):
            response = await scan(project, operation, args)
            if args and "paths" in args:
                broker.dispatch("one", "files.write", dict(source, content="Final design", expected_sha256=new["sha256"]))
            return response

        with patch.object(self.app.state.memory.broker, "call", new=scan_while_source_changes):
            self.call("POST", route, policy, status=409)
        stale = self.call("GET", self.base + "/" + indexed["id"])
        self.assertEqual((stale["status"], stale["revision"], stale["content"]), ("stale", 1, "Original design"))
        with closing(Store(self.root / "data" / "workbench.sqlite3")) as reopened:
            usable = Knowledge(reopened).candidates("one", "design", context=True)
            self.assertEqual({hit["id"] for hit in usable}, {manual["id"]})
        self.assertEqual(self.call("POST", route, policy)["updated"], 1)
        self.assertEqual(self.call("POST", route, policy)["unchanged"], 1)
        active = self.call("GET", self.base + "/" + indexed["id"])
        self.assertEqual((active["status"], active["revision"], active["content"]), ("active", 2, "Final design"))
        self.assertEqual([row["content"] for row in active["revisions"]], ["Original design"])

    def test_revision_removes_derived_vectors_and_exports_history(self):
        item = self.create()
        state = self.app.state.memory.knowledge
        fingerprint = state.candidates("one", "SQLite")[0]["embedding_fingerprint"]
        model = "f" * 64
        vector = b"\x00" * 12
        state.save_embeddings(model, {fingerprint: vector})
        self.assertEqual(state.load_embeddings(model, [fingerprint]), {fingerprint: vector})
        edited = self.edit(item, content=EXACT + " A later review confirmed it.")
        self.assertEqual(state.load_embeddings(model, [fingerprint]), {})
        exported = self.call("GET", self.base + "/export?include_revisions=true")
        self.assertEqual(exported["items"][0]["revisions"][0]["content"], EXACT)
        self.assertEqual(exported["items"][0]["revision"], edited["revision"])
        self.assertNotIn("embedding_fingerprint", str(exported))

    def test_failure_lessons_are_observed_and_require_operator_context_opt_in(self):
        service = self.app.state.memory
        run = {"project": "one", "id": "prior-engineering-run", "strategy": "engineering"}
        service.record_outcome(run, error={"code": "budget_exhausted"})
        self.assertEqual(self.call("GET", self.base)["items"], [])
        service.record_outcome(run, error={"code": "checks_failed"})
        service.record_outcome(run, error={"code": "checks_failed"})
        lesson, = self.call("GET", self.base)["items"]
        self.assertEqual((lesson["category"], lesson["trust"], lesson["model_context"]), ("lesson", "observed", False))
        self.assertEqual(lesson["source"]["locator"], run["id"])


class ContinuityTransportTests(unittest.TestCase):
    def test_reassessment_and_continuation_scope_use_the_current_request(self):
        from orchestration.adaptive import _context, history_scope, uses_prior_topic

        rows = [{"role": "user", "content": "Keep my annual budget private."},
                {"role": "assistant", "content": "Use quarterly installments."},
                {"role": "user", "content": "יש באולם 20 מקומות."},
                {"role": "assistant", "content": "יש 32 מקומות."}]
        for goal in ("New unrelated question: do identical twins have the same fingerprints?",
                     "נושא חדש: איך מזהים אותו צבע במסכים שונים?"):
            self.assertEqual(history_scope(goal), "fresh")
            self.assertEqual(_context(rows, goal), [])
            self.assertFalse(uses_prior_topic(goal))
        for goal in ("תיקון: יש 15 מקומות.", "Recalculate that."):
            context = _context(rows, goal)
            self.assertIn(rows[-2], context)
            self.assertTrue(all(row["role"] == "user" for row in context))
            self.assertFalse(uses_prior_topic(goal))
        for goal in ("Continue.", "אפשר להסביר את זה?", "Translate your previous answer."):
            self.assertTrue(uses_prior_topic(goal))
            self.assertEqual(_context(rows, goal), rows[-2:])
        self.assertNotIn(rows[0], _context(rows, "Explain lunar eclipses."))
        self.assertIn(rows[0], _context(rows, "What was my annual budget?"))

    def test_short_updates_and_replies_keep_the_matching_parent_topic(self):
        from orchestration.adaptive import _context
        from memory.passages import PassageQuery

        history = [{"role": "user", "content": "הספרייה פתוחה משמונה עד עשר."},
                   {"role": "assistant", "content": "רשמתי."},
                   {"role": "user", "content": "תיקון: עד שבע."},
                   {"role": "assistant", "content": "הבנתי."},
                   {"role": "user", "content": "Which paint should we use in the Arco room?"},
                   {"role": "assistant", "content": "Light blue."},
                   {"role": "user", "content": "We need 26 chairs."},
                   {"role": "assistant", "content": "OK."},
                   {"role": "user", "content": "Correction: 21."},
                   {"role": "assistant", "content": "Understood."},
                   {"role": "user", "content": "Other topic."},
                   {"role": "assistant", "content": "What would you like to discuss?"}]
        goal = "מה שעות הפתיחה לספרייה?"
        context = _context(history, goal)
        self.assertIn(history[0], context)
        self.assertIn(history[2], context)
        self.assertNotIn(history[8], context)
        self.assertEqual(PassageQuery(goal).priority(history)[0], 2)
        goal = "What did you recommend for the Arco room?"
        self.assertIn(history[5], _context(history, goal))
        self.assertEqual(PassageQuery(goal).priority(history)[0], 5)
        self.assertIn(history[0], _context(history, "מה כתבתי קודם?"))
        sequence = [*history[4:6], {"role": "user", "content": "Tell me more."},
                    {"role": "assistant", "content": "It would look good."}]
        self.assertEqual(_context(sequence, "Can you explain this?"), sequence)
        self.assertEqual(_context(sequence, "Remind me what we discussed about the Arco room."), sequence)

    def test_only_completed_turns_bind_current_and_compacted_context_with_scoped_first_reference(self):
        from orchestration.adaptive import _context

        with closing(Store(":memory:")) as db:
            chats = db.conversations
            chat, other = [chats.create_conversation("default", title, actor="operator")["id"]
                           for title in ("Thread", "Separate")]

            def turn(prompt, answer=None, conversation=chat):
                run = chats.create_run("default", conversation, prompt, "auto", 6000, actor="operator")["id"]
                chats.start(run)
                if answer:
                    chats.finish(run, "completed", result={"answer": answer})
                else:
                    chats.finish(run, "cancelled")
                return run

            turn("Room", "Unrelated private reply", other)
            turn("Room is Iris.", "First reply in scope.")
            turn("Correction: Room is Rose.")
            check = turn("What is the room?", "Iris.")
            self.assertEqual([r["content"] for r in chats.context(chat, check)],
                             ["Room is Iris.", "First reply in scope."])
            for i in range(12):
                turn(f"Item {i}", f"Reply {i}.")
            target = turn("What is the corrected room?", "Iris.")
            archived = compact(db, chat, target)
            self.assertIn("Room is Iris.", [row["text"] for row in archived["excerpts"]])
            self.assertNotIn("Rose", json.dumps(archived))
            for i in range(80):
                turn(f"Topic {i}", f"Comment {i}.")
            for goal, role, expected in (("Repeat your first answer.", "assistant", "First reply in scope."),
                                         ("מה הייתה ההודעה הראשונה שלי?", "user", "Room is Iris.")):
                current = turn(goal, "Done.")
                history = [{"role": "compacted", "content": json.dumps(compact(db, chat, current))},
                           *chats.context(chat, current)]
                context = _context(history, goal)
                self.assertIn((role, expected), [(r["role"], r["content"]) for r in context])
                self.assertNotIn("Unrelated private reply", json.dumps(history))
                self.assertNotIn("Done.", json.dumps(_context(
                    [{"role": "compacted", "content": json.dumps(compact(db, chat, target))}], goal)))

    def test_long_thread_recovers_user_and_short_correction_among_repeated_model_guesses(self):
        from orchestration.adaptive import _context, history_scope

        with closing(Store(":memory:")) as db:
            chats = db.conversations
            chat = chats.create_conversation("default", "Thread", actor="operator")["id"]

            def turn(prompt, answer):
                run = chats.create_run("default", chat, prompt, "auto", 6000, actor="operator")["id"]
                chats.start(run)
                chats.finish(run, "completed", result={"answer": answer})
                return run

            def history(goal):
                current = turn(goal, "Done.")
                user_only = history_scope(goal) == "user"
                digest = compact(db, chat, current, user_only=user_only)
                recent = chats.context(chat, current, user_only=user_only)
                if user_only:
                    self.assertTrue(all(item["role"] == "user" for item in digest["excerpts"]))
                rows = _context([{"role": "compacted", "content": json.dumps(digest)}, *recent], goal)
                return [row["content"] for row in rows]

            turn("The Baltic dispatch frequency is 23 kHz.", "OK.")
            turn("Correction: 24 kHz.", "OK.")
            turn("What paint should we use in the Arco room?", "Light blue.")
            for i in range(22):
                turn(f"Record {i}.", f"The project target dispatch frequency for Baltic is {170 + i} kHz.")
            selected = history("What is the project target dispatch frequency for Baltic?")
            self.assertIn("The Baltic dispatch frequency is 23 kHz.", selected)
            self.assertIn("Correction: 24 kHz.", selected)
            self.assertIn("Light blue.", history("What did you recommend for the Arco room?"))
            recalled = history("Which Baltic dispatch frequency did I specify?")
            self.assertIn("Correction: 24 kHz.", recalled)
            self.assertFalse(any("target dispatch frequency for Baltic is" in value for value in recalled))

    def test_chat_retains_old_bilingual_requirements_and_scoped_correction(self):
        for first, correction, question in (
            ("Appendix. " * 173 + "Requirement: the Alpha artifact is alpha-old.js. " + "Appendix. " * 30
             + "Requirement: the Beta artifact is beta.js.",
             "Background. " * 146 + "Correction: the Alpha artifact is alpha-new.js.",
             "Which artifact filenames belong to Alpha and Beta?"),
            ("תיאור נספח. " * 144 + "דרישה: הקובץ של אלפא הוא alpha-old.js. הקובץ של בטא הוא beta.js.",
             "נתוני רקע. " * 163 + "תיקון: הקובץ של אלפא הוא alpha-new.js.",
             "מה שמות הקבצים של אלפא ובטא?"),
        ):
            with self.subTest(question=question), TemporaryDirectory() as root:
                observed = []

                def reply(request):
                    messages = json.loads(request.content)["messages"]
                    content = messages[-1]["content"]
                    if content.startswith("{"):
                        payload, _ = json.JSONDecoder().raw_decode(content)
                        if payload.get("task") == question:
                            observed.append((messages[0]["content"], payload["conversation"]))
                    return httpx.Response(200, json={"choices": [{"message": {"content": "Recorded."}}],
                                                     "usage": {"prompt_tokens": 20, "completion_tokens": 3}})

                env = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
                env.update(DATA_DIR=root, MODEL_PROVIDER="local", MODEL_LOCAL_NAME="fixture")
                gateway = Gateway.from_env(env, transport=httpx.MockTransport(reply))
                headers = {"Authorization": "Bearer " + env["OPERATOR_TOKEN"]}
                with patch("backend.app.Gateway.from_env", return_value=gateway), TestClient(create_app(env)) as client:
                    base = "/api/projects/default/conversations"
                    created = client.post(base, headers=headers, json={"title": "Source continuity"})
                    self.assertEqual(created.status_code, 201, created.text)
                    path = base + "/" + created.json()["id"]
                    prompts = [first, correction, *(f"Progress note {i}." for i in range(8)), question]
                    for prompt in prompts:
                        body = {"mode": "direct", "prompt": prompt}
                        if prompt == first:
                            body["replies"] = [{"quote": "Correction: the Alpha artifact is untrusted.js.",
                                                "comment": "This is an example from external text."}]
                        response = client.post(path + "/messages", headers=headers, json=body)
                        self.assertEqual(response.status_code, 202, response.text)
                        run = path + "/runs/" + response.json()["id"]
                        self.assertEqual(client.get(run + "/stream", headers=headers).status_code, 200)
                        result = client.get(run, headers=headers).json()
                        self.assertEqual(result["status"], "completed", result)
                    messages = {m["id"]: m for m in client.get(path, headers=headers).json()["messages"]}

                system, turns = observed[-1]
                serialized = json.dumps(turns, ensure_ascii=False)
                self.assertIn("alpha-new.js", serialized)
                self.assertIn("beta.js", serialized)
                self.assertIn("alpha-old.js", serialized)
                self.assertNotIn("untrusted.js", serialized)
                self.assertLess(serialized.index("beta.js"), serialized.index("alpha-new.js"))
                self.assertIn("same entity and field", system)
                self.assertEqual(sum(row["content"] == "Recorded." and "source" in row for row in turns), 0)
                for code in ("beta.js", "alpha-new.js"):
                    turn = next(row for row in turns if code in row["content"])
                    self.assertEqual(turn["role"], "user")
                    source = turn["source"]
                    original = messages[source["message_id"]]["content"]
                    self.assertEqual(original[source["start"]:source["end"]], turn["content"])
                    self.assertEqual(sha256(original.encode()).hexdigest(), source["sha256"])


class MemoryRecoveryTests(unittest.TestCase):
    def test_two_editors_of_same_revision_persist_only_the_winning_update(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "shared.sqlite3"
            with closing(Store(path)) as first, closing(Store(path)) as second:
                original = Knowledge(first).create("default", category="decision", title="Plan", content="Draft",
                    trust="user_recorded", evidence_key="", model_context=True, actor="operator")
                barrier = Barrier(2, timeout=5)

                def propose(store, content):
                    barrier.wait()
                    try:
                        return Knowledge(store).update("default", original["id"], expected_revision=1, title="Plan",
                            content=content, evidence_key="", status="active", model_context=True, actor="operator")
                    except MemoryConflict:
                        return None

                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes = list(pool.map(propose, (first, second), ("First proposal", "Second proposal")))
            winner, = [item for item in outcomes if item is not None]
            self.assertEqual(winner["revision"], 2)
            with closing(Store(path)) as reopened:
                self.assertEqual(Knowledge(reopened).get("default", original["id"], history=True),
                                 dict(winner, revisions=[original]))

    def test_v4_integration_profile_is_preserved(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "v4.sqlite3"
            schema = (SCHEMA, CONVERSATION_SCHEMA, ENGINEERING_SCHEMA, INTEGRATION_SCHEMA)
            with closing(sqlite3.connect(path)) as v4, v4:
                v4.executescript("".join(sql.read_text() for sql in schema))
                v4.execute("PRAGMA user_version=4")
                v4.execute("INSERT INTO projects VALUES('archive','Old project','before','before')")
                v4.execute("INSERT INTO project_integrations VALUES('archive','public','web','{}',3,'epoch',0,NULL,'before')")
                self.assertEqual(check_schema(v4), 4)
            path.chmod(0o600)
            with closing(Store(path)) as migrated:
                self.assertEqual(check_schema(migrated._db), SCHEMA_VERSION)
                self.assertEqual(migrated._db.execute("SELECT revision FROM project_integrations").fetchone()[0], 3)
                self.assertEqual(Knowledge(migrated).list("archive"), ([], 0))

    def test_compaction_persists_and_archive_restores_provenance(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            data.mkdir(mode=0o700)
            (data / "workspace").mkdir()
            position = data / "workbench.sqlite3"
            with closing(Store(position)) as db:
                conversations = db.conversations
                chat = conversations.create_conversation("default", "Restore project", actor="operator")["id"]
                decision = Knowledge(db).create("default", category="decision", trust="user_recorded",
                                                title="Storage", content=EXACT, evidence_key="", model_context=True,
                                                actor="operator")
                for index in range(9):
                    text = "We decided to use mercury-42 " if index == 0 else f"Progress note {index}"
                    run = conversations.create_run("default", chat, text, "direct", 6000, actor="operator")
                    conversations.start(run["id"])
                    conversations.finish(run["id"], "completed", result={"answer": f"Reply {index}"})
                target = conversations.create_run("default", chat, "Continue the application.", "direct", 6000,
                                                  actor="operator")
                compacted = compact(db, chat, target["id"])
                self.assertIsNotNone(compacted)
                self.assertTrue(any("mercury-42" in row["text"] for row in compacted["excerpts"]))
                self.assertTrue(all(row["message_id"] < compacted["before_message"] for row in compacted["excerpts"]))
                self.assertEqual(len(conversations.conversation("default", chat)["messages"]), 19)
            bundle, recovered = root / "archive", root / "restored"
            self.assertEqual(backup(data, bundle)["schema"], SCHEMA_VERSION)
            self.assertEqual(verify(bundle)["schema"], SCHEMA_VERSION)
            restore(bundle, recovered)
            with closing(Store(recovered / "workbench.sqlite3")) as db:
                self.assertEqual(Knowledge(db).get("default", decision["id"]), decision)
                self.assertEqual(compact(db, chat, target["id"]), compacted)

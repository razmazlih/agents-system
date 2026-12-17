import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.app import create_app
from backend.build_info import source_checkout
from backend.conversation_runs import DurableBudget
from backend.runtime import InstanceLock
from memory.store import Store
from models import Gateway, Generation
from models.budget import Usage


class APITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.keys = {
            role: secrets.token_urlsafe(32) for role in ("admin", "operator", "viewer")
        }
        self.env = {k.upper() + "_TOKEN": v for k, v in self.keys.items()}
        self.env.update(DATA_DIR=self.directory.name, MODEL_PROVIDER="mock", MODEL_MOCK_DELAY_MS="8")

    @asynccontextmanager
    async def server(self):
        app = create_app(self.env)
        async with app.router.lifespan_context(app):
            self.app = app
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                yield client

    def auth(self, role="operator"):
        return {"Authorization": "Bearer " + self.keys[role]}

    async def finish(self, client, key):
        async with asyncio.timeout(4):
            while True:
                row = (
                    await client.get("/api/tasks/" + key, headers=self.auth())
                ).json()
                if row["status"] not in {"running", "queued"}:
                    return row
                await asyncio.sleep(0.01)

    async def test_auto_computes_a_fully_specified_finite_selection_at_both_depths(self):
        request = ('Select a subset of items with a total cost at most 7. Items are listed as (cost, score): '
                   'oak (5, 9), pine (4, 8), ash (3, 7), elm (2, 3). Maximize total score. '
                   'Return only a JSON object with an array of selected IDs named "pick" and integer "total".')
        model_prompts = []

        async def answer(_gateway, **kwargs):
            model_prompts.append(kwargs["system"])
            content = ('{"pick":["oak"],"total":9}' if len(model_prompts) % 2
                       else '{"pick":["ash","pine"],"total":15}')
            return Generation(content, "local", "fixture", 10, 10, 0, 1, False, False)

        with patch.object(Gateway, "generate", answer):
            async with self.server() as client:
                base = "/api/projects/default/conversations"
                for depth in ("instant", "deep"):
                    chat = (await client.post(base, headers=self.auth(), json={"title": "Workshop"})).raise_for_status().json()
                    path = f"{base}/{chat['id']}"
                    response = await client.post(path + "/messages", headers=self.auth(),
                                                 json={"prompt": request, "mode": "auto", "strength": depth})
                    self.assertEqual(response.status_code, 202)
                    run_path = path + "/runs/" + response.json()["id"]
                    async with asyncio.timeout(5):
                        (await client.get(run_path + "/stream", headers=self.auth())).raise_for_status()
                    run = (await client.get(run_path, headers=self.auth())).raise_for_status().json()
                    self.assertEqual(run["status"], "completed", run.get("error"))
                    self.assertFalse(run["result"]["simulated"])
                    self.assertEqual(run["result"]["verification"]["status"], "passed")
                    self.assertEqual(json.loads(run["result"]["answer"]), {"pick": ["ash", "pine"], "total": 15})
        self.assertEqual(len(model_prompts), 4)
        self.assertTrue(all('{"pick":["ash","pine"],"total":15}' in prompt for prompt in model_prompts))

    async def test_direct_hebrew_clarification_after_cancellation_uses_no_model(self):
        cancelled_prompt = ("List 80 unrelated household objects. "
                            "For each object write a complete English sentence about how it is used.")
        clarification = ("בבדיקה מקומית מדומה צריך לתאם פגישה. לא נתתי זמן או תאריך. "
                         "שאל אותי בעברית שאלה קצרה כדי להשלים את הפרט החסר.")
        followup = "Which ocean is the largest on Earth? Answer in one sentence."
        expected = "מה התאריך והשעה המתאימים?"
        started = asyncio.Event()
        calls = []

        async def generate(_gateway, **kwargs):
            prompt = kwargs["prompt"]
            calls.append(kwargs["requirements"].action)
            budget = kwargs["budget"]
            usage = Usage(10, 10, 0)
            budget.reserve(usage)
            actual = None
            try:
                if len(calls) == 1:
                    self.assertIn(cancelled_prompt, prompt)
                    started.set()
                    await asyncio.Future()
                answer = "The Pacific Ocean is the largest." if followup in prompt else expected
                actual = usage
                return Generation(answer, "local", "fixture", 10, 10, 0, 1, False, False)
            finally:
                budget.settle(usage, actual)

        with patch.object(Gateway, "generate", generate):
            async with self.server() as client:
                base = "/api/projects/default/conversations"
                chat = (await client.post(base, headers=self.auth(), json={"title": "Workshop"})).raise_for_status().json()
                path = f"{base}/{chat['id']}"

                async def submit(prompt):
                    response = await client.post(path + "/messages", headers=self.auth(),
                                                 json={"prompt": prompt, "mode": "direct"})
                    self.assertEqual(response.status_code, 202, response.text)
                    return path + "/runs/" + response.json()["id"]

                async def finish(run_path):
                    async with asyncio.timeout(5):
                        (await client.get(run_path + "/stream", headers=self.auth())).raise_for_status()
                    return (await client.get(run_path, headers=self.auth())).raise_for_status().json()

                cancelled = await submit(cancelled_prompt)
                await asyncio.wait_for(started.wait(), 3)
                response = await client.post(cancelled + "/cancel", headers=self.auth())
                self.assertEqual(response.raise_for_status().json()["status"], "cancelled")
                clarification_run = await submit(clarification)
                run = await finish(clarification_run)
                self.assertEqual(run["status"], "completed", run.get("error"))
                self.assertEqual(run["mode"], "direct")
                self.assertEqual(calls, ["answer"])
                self.assertEqual(run["usage"]["calls"], 0)
                events = (await client.get(clarification_run + "/events", headers=self.auth())).raise_for_status().json()
                self.assertNotIn("model.call", [event["kind"] for event in events])
                self.assertEqual(run["result"]["answer"], expected)

                run = await finish(await submit(followup))
                self.assertEqual(run["status"], "completed", run.get("error"))
                self.assertEqual(run["result"]["answer"], "The Pacific Ocean is the largest.")
                self.assertEqual(run["usage"]["calls"], 1)
                self.assertEqual(calls, ["answer", "answer"])

                transcript = (await client.get(path, headers=self.auth())).raise_for_status().json()
                answers = [message["content"] for message in transcript["messages"] if message["role"] == "assistant"]
                self.assertEqual(answers, [expected, "The Pacific Ocean is the largest."])

    async def test_preloaded_openapi_includes_the_runtime_bearer_requirement(self):
        app = create_app(self.env)
        app.openapi()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            self.assertEqual((await c.get("/api/schema")).status_code, 401)
            spec = (await c.get("/api/schema", headers=self.auth())).json()
            self.assertEqual(spec["security"], [{"roleKey": []}])
            self.assertEqual(
                spec["components"]["securitySchemes"]["roleKey"]["scheme"], "bearer"
            )
            self.assertEqual(spec["paths"]["/healthz"]["get"]["security"], [])

    async def test_checkout_diagnostics_are_available_only_in_the_authenticated_session(self):
        commit = "f" * 40
        self.assertEqual(source_checkout(Path(self.directory.name)), {})
        async with self.server() as client:
            for checkout in ({}, {"commit": commit, "tracked_changes": True}):
                with patch("backend.app.source_checkout", return_value=checkout) as lookup:
                    denied = await client.get("/api/session")
                    self.assertEqual(denied.status_code, 401)
                    self.assertNotIn("report_build", denied.json())
                    lookup.assert_not_called()
                    session = await client.get("/api/session", headers=self.auth())
                    self.assertEqual(session.status_code, 200)
                    self.assertEqual(session.json()["report_build"], {"version": "0.1.0", **checkout})

    async def new_conversation(self, client, project="lab"):
        response = await client.post("/api/projects", json={"id": project, "title": "מעבדה"}, headers=self.auth())
        self.assertEqual(response.status_code, 201, response.text)
        prefix = f"/api/projects/{project}/conversations"
        response = await client.post(prefix, json={"title": "סיכום שבועי"}, headers=self.auth())
        self.assertEqual(response.status_code, 201, response.text)
        return prefix + "/" + response.json()["id"]

    async def test_delete_conversation_requires_confirmation_and_project_scope(self):
        async with self.server() as client:
            path = await self.new_conversation(client)
            await self.new_conversation(client, "other")
            prefix, chat_id = path.rsplit("/", 1)
            sibling = (await client.post(prefix, json={"title": "סיכום שבועי"},
                                         headers=self.auth())).raise_for_status().json()
            for target, confirmation, role, status in (
                (path, sibling["id"], "operator", 409),
                (path, chat_id, "viewer", 403),
                (path.replace("/lab/", "/other/"), chat_id, "operator", 404),
            ):
                response = await client.post(target + "/delete", json={"confirm_id": confirmation},
                                             headers=self.auth(role))
                self.assertEqual(response.status_code, status, response.text)
            (await client.get(path, headers=self.auth())).raise_for_status()
            deleted = await client.post(path + "/delete", json={"confirm_id": chat_id}, headers=self.auth())
            self.assertEqual(deleted.raise_for_status().json(), {"deleted": chat_id})
        async with self.server() as client:
            self.assertEqual((await client.get(path, headers=self.auth())).status_code, 404)
            remaining = (await client.get(prefix, headers=self.auth())).raise_for_status().json()
            self.assertEqual([item["id"] for item in remaining], [sibling["id"]])

    async def test_message_retry_reuses_the_saved_run_across_restart(self):
        credentials = self.auth()
        request = {"prompt": "A durable turn", "mode": "direct", "request_id": "a" * 32}
        async with self.server() as client:
            path = await self.new_conversation(client)
            endpoint = path + "/messages"
            receipt = endpoint + "/receipts/" + request["request_id"]
            self.assertEqual((await client.get(receipt, headers=credentials)).raise_for_status().json(),
                             {"run_id": None})
            trace_ids = ("c" * 32, "d" * 32)
            with self.assertLogs("uvicorn.error", level="INFO") as submitted_logs:
                outcomes = await asyncio.gather(*(client.post(
                    endpoint, json=request, headers={**credentials, "X-Relay-Request-ID": trace_id})
                    for trace_id in trace_ids))
            self.assertEqual([response.status_code for response in outcomes], [202, 202])
            self.assertTrue(all(any(trace_id in line and "status=202" in line for line in submitted_logs.output)
                                for trace_id in trace_ids))
            run_id = outcomes[0].json()["id"]
            self.assertEqual(run_id, outcomes[1].json()["id"])
            original = outcomes[0].json()["submission_receipt"]
            self.assertIn(original["request_id"], trace_ids)
            self.assertEqual(outcomes[1].json()["submission_receipt"], original)
            self.assertEqual(original["prompt_chars"], len(request["prompt"]))
            self.assertNotIn(request["prompt"], json.dumps(original))
        async with self.server() as client:
            self.assertEqual((await client.get(receipt, headers=credentials)).raise_for_status().json(),
                             {"run_id": run_id})
            self.assertEqual((await client.get(receipt, headers=self.auth("viewer"))).status_code, 403)
            for other, headers in (
                (receipt, self.auth("admin")),
                (receipt.replace("/lab/", "/other/"), credentials),
            ):
                self.assertEqual((await client.get(other, headers=headers)).raise_for_status().json(),
                                 {"run_id": None})
            retry = await client.post(endpoint, json=request, headers=credentials)
            self.assertEqual(retry.status_code, 202, retry.text)
            self.assertEqual(retry.json()["id"], run_id)
            status_path = path + "/runs/" + run_id
            load_id = "e" * 32
            with self.assertLogs("uvicorn.error", level="INFO") as loaded_logs:
                loaded = await client.get(status_path, headers={**credentials, "X-Relay-Request-ID": load_id})
            self.assertEqual(loaded.raise_for_status().json()["submission_receipt"], original)
            self.assertEqual(loaded.headers["X-Relay-Request-ID"], load_id)
            self.assertTrue(any(load_id in line and "status=200" in line for line in loaded_logs.output))
            conflict = await client.post(endpoint, json={**request, "prompt": "A different turn"},
                                         headers=credentials)
            self.assertEqual(conflict.status_code, 409)
            transcript = (await client.get(path, headers=credentials)).raise_for_status().json()
            self.assertEqual(len(transcript["runs"]), 1)
            self.assertEqual([msg["content"] for msg in transcript["messages"] if msg["role"] == "user"],
                             ["A durable turn"])

    async def test_first_auto_build_names_a_managed_project_once_and_keeps_both_receipts(self):
        from execution.broker import Broker
        from execution.protocol import digest

        headers = self.auth()
        chats = "/api/projects/default/conversations"
        key = secrets.token_hex(16)
        create = {"request_id": key, "title": "First chat"}
        message = {"request_id": key, "quick_start": True, "prompt": "תבנה לי אתר למעקב הוצאות"}
        root = Path(self.directory.name) / "broker"
        broker = Broker(root, None, None)
        async with self.server() as client:
            state = self.app.state
            api = state.execution_broker = AsyncMock()
            api.strategies.return_value = {"engineering"}
            api.call.side_effect = lambda project, op: broker.dispatch(project, op, {})
            state.conversation_runs.engineering = object()
            chat = (await client.post(chats, headers=headers, json=create)).raise_for_status().json()["id"]
            url = f"{chats}/{chat}/messages"
            # Exercise the actual admission transaction without launching a worker.
            with patch.object(state.conversation_runs, "_dispatch", side_effect=lambda run: run) as dispatch:
                results = await asyncio.gather(*(client.post(url, headers=headers, json=message) for _ in range(2)))
                first, second = (result.raise_for_status().json() for result in results)
                self.assertEqual(first, second)
                dispatch.assert_called_once()
            project = first["project"]
            self.assertNotEqual(project, "default")
            self.assertEqual(first["strategy"], "engineering")
            api.call.assert_awaited_once_with(project, "files.list")
            directory = root / "projects" / digest(project.encode()) / "source"
            self.assertEqual(list(directory.iterdir()), [])
            self.assertEqual((await client.get(chats, headers=headers)).json(), [])
            base = "/api/projects/" + project
            rename = {"expected_title": "אתר למעקב הוצאות", "title": "חשבון נסיעות"}
            denied = await client.post(base + "/rename", json=rename, headers=self.auth("viewer"))
            self.assertEqual(denied.status_code, 403)
            for _ in range(2):
                result = (await client.post(base + "/rename", json=rename, headers=headers)).raise_for_status()
                self.assertEqual(result.json()["id"], project)
            stale = await client.post(base + "/rename", json=dict(rename, title="Stale"), headers=headers)
            self.assertEqual(stale.status_code, 409)
        async with self.server() as client:
            self.assertEqual((await client.get(base, headers=headers)).json()["title"], rename["title"])
            self.assertTrue(directory.is_dir())
            recovered = (await client.post(chats, headers=headers, json=create)).raise_for_status().json()
            self.assertEqual((recovered["id"], recovered["project"]), (chat, project))
            receipt = f"{chats}/receipts/{key}"
            self.assertEqual((await client.get(receipt, headers=headers)).json(), {"conversation": recovered})
            self.assertEqual((await client.get(receipt, headers=self.auth("admin"))).json(), {"conversation": None})
            retry = (await client.post(url, headers=headers, json=message)).raise_for_status().json()
            self.assertEqual(retry["id"], first["id"])
            changed = await client.post(url, headers=headers, json=dict(message, prompt="Another build"))
            self.assertEqual(changed.status_code, 409)
            receipt = f"{url}/receipts/{key}"
            self.assertEqual((await client.get(receipt, headers=headers)).json(),
                             {"run_id": first["id"], "project": project})
            self.assertEqual((await client.get(receipt, headers=self.auth("admin"))).json(), {"run_id": None})
            self.assertEqual((await client.get(chats + "/" + chat, headers=headers)).status_code, 404)
            loaded = (await client.get(f"{base}/conversations/{chat}", headers=headers)).raise_for_status().json()
            self.assertEqual([row["content"] for row in loaded["messages"]], [message["prompt"]])

    async def test_stopped_quick_start_allows_a_fresh_attempt_in_the_same_draft(self):
        headers = self.auth()
        chats = "/api/projects/default/conversations"
        key, attempt = secrets.token_hex(16), secrets.token_hex(16)
        async with self.server() as client:
            state = self.app.state
            broker = state.execution_broker = AsyncMock()
            broker.strategies.return_value = {"engineering"}
            broker.call.return_value = {"files": []}
            state.conversation_runs.engineering = object()
            created = await client.post(chats, headers=headers, json={"title": "Draft", "request_id": key})
            chat = created.raise_for_status().json()["id"]
            path = f"{chats}/{chat}/messages"
            message = {"prompt": "Build an orchard website.", "request_id": key, "quick_start": True}
            started = asyncio.Event()

            async def pending(*args, **kwargs):
                started.set()
                await asyncio.Event().wait()

            with patch("backend.conversations.select_strategy", side_effect=pending):
                first = asyncio.create_task(client.post(path, headers=headers, json=message))
                await asyncio.wait_for(started.wait(), 3)
                cancelled = await client.post(f"{path}/receipts/{key}/cancel", headers=headers)
                self.assertEqual(cancelled.json(), {"status": "cancelled", "run_id": None})
                self.assertEqual((await first).json()["code"], "submission_cancelled")
            replay = await client.post(path, headers=headers, json=message)
            self.assertEqual(replay.json()["code"], "submission_cancelled")
            retry = dict(message, request_id=attempt, creation_id=key, prompt="Build a website for a bookstore.")
            for invalid in (dict(retry, creation_id=attempt), dict(retry, request_id=None),
                            dict(retry, quick_start=False)):
                self.assertEqual((await client.post(path, headers=headers, json=invalid)).status_code, 422)
            self.assertEqual((await client.post(path, headers=self.auth("admin"), json=retry)).status_code, 422)
            broker.strategies.assert_not_awaited()
            with patch.object(state.conversation_runs, "_drive", side_effect=pending) as worker:
                result = (await client.post(path, headers=headers, json=retry)).raise_for_status().json()
                self.assertEqual(result["project"], "quick-" + chat)
                self.assertEqual((await client.post(path, headers=headers, json=retry)).json(), result)
                worker.assert_awaited_once()
            receipt = f"{path}/receipts/{attempt}"
            self.assertEqual((await client.get(receipt, headers=headers)).json(), {"run_id": None})
            recovered = await client.get(receipt, headers=headers, params={"creation_id": key})
            self.assertEqual(recovered.json(), {"run_id": result["id"], "project": result["project"]})
            self.assertEqual((await client.get(chats, headers=headers)).json(), [])
            # A delayed stop for the old attempt must not cancel the new writer.
            old = await client.post(f"{path}/receipts/{key}/cancel", headers=headers)
            self.assertIsNone(old.json()["run_id"])
            stop = await client.post(receipt + "/cancel", headers=headers, params={"creation_id": key})
            self.assertEqual(stop.json(), {"run_id": result["id"], "status": "cancelled", "project": result["project"]})

    async def test_quick_start_does_not_promote_questions_or_claim_existing_work(self):
        headers = self.auth()
        chats = "/api/projects/default/conversations"
        async with self.server() as client:
            state = self.app.state
            broker = state.execution_broker = AsyncMock()
            broker.strategies.return_value = {"engineering"}
            state.conversation_runs.engineering = object()

            async def draft():
                key = secrets.token_hex(16)
                result = await client.post(chats, headers=headers, json={"request_id": key, "title": "Draft"})
                return key, result.raise_for_status().json()["id"]

            key, chat = await draft()
            path = f"{chats}/{chat}/messages"
            start = {"request_id": key, "quick_start": True}
            build = dict(start, prompt="Build a website for an orchard.")
            for invalid in (dict(build, request_id=secrets.token_hex(16)), dict(build, mode="engineering"),
                            dict(build, replies=[{"quote": "Build", "comment": "Please explain"}])):
                self.assertEqual((await client.post(path, headers=headers, json=invalid)).status_code, 422)
            with patch.object(state.conversation_runs, "_dispatch", side_effect=lambda run: run):
                query = dict(start, prompt="What is the difference between creating a website and a web app?")
                reply = (await client.post(path, headers=headers, json=query)).raise_for_status().json()
                self.assertEqual(reply["project"], "default")
            broker.call.assert_not_awaited()
            key, chat = await draft()
            path = f"{chats}/{chat}/messages"
            build["request_id"] = key
            state.execution_broker = None
            unavailable = await client.post(path, headers=headers, json=build)
            self.assertEqual(unavailable.status_code, 503)
            self.assertEqual(unavailable.json()["code"], "execution_not_configured")
            self.assertEqual([p["id"] for p in (await client.get("/api/projects", headers=headers)).json()], ["default"])
            state.execution_broker = broker
            broker.call.return_value = {"files": [{"path": "existing"}]}
            self.assertEqual((await client.post(path, headers=headers, json=build)).status_code, 409)
            broker.call.return_value = {"files": []}
            existing = {"id": "quick-" + chat, "title": "Pre-existing"}
            (await client.post("/api/projects", headers=headers, json=existing)).raise_for_status()
            self.assertEqual((await client.post(path, headers=headers, json=build)).status_code, 409)
            projects = (await client.get("/api/projects", headers=headers)).json()
            self.assertEqual([p["id"] for p in projects], ["default", existing["id"]])
            self.assertEqual((await client.get(f"{chats}/{chat}", headers=headers)).json()["messages"], [])

    async def test_quick_start_disambiguates_page_behavior_without_authorizing_existing_actions(self):
        headers = self.auth()
        chats = "/api/projects/default/conversations"
        briefs = (
            "A keyboard practice tool would help. Save it as index.html. Press a key to start.",
            "חסר לי כלי לתרגול. בקובץ index.html יהיה אפשר ללחוץ על כרטיס כדי להפוך אותו.",
            "Build an interactive notebook as index.html. Click a row to expand.",
            "תבנה לי אפליקציה ב-index.html. אפשר ללחוץ על מספר.",
        )
        async with self.server() as client:
            state = self.app.state
            broker = state.execution_broker = AsyncMock()
            broker.strategies.return_value = {"engineering"}
            broker.call.return_value = {"files": []}
            state.conversation_runs.engineering = object()

            async def submit(prompt, decision, *, classify=True):
                key = secrets.token_hex(16)
                created = await client.post(chats, headers=headers, json={"request_id": key, "title": "Draft"})
                chat = created.raise_for_status().json()["id"]
                path = f"{chats}/{chat}/messages"
                message = {"request_id": key, "quick_start": True, "prompt": prompt}
                with patch.object(state.conversation_runs, "_dispatch", side_effect=lambda run: run), \
                        patch("backend.strategy_routing._classify", return_value=(decision, {"calls": 1}, None)) as infer:
                    response = await client.post(path, headers=headers, json=message)
                    result = response.raise_for_status().json()
                self.assertEqual(infer.await_count, int(classify))
                if classify:
                    self.assertTrue(infer.await_args.kwargs["complete"])
                    self.assertEqual(infer.await_args.args[4], prompt)
                if classify and decision == ("build", "source"):
                    self.assertEqual((result["strategy"], result["project"]), ("engineering", "quick-" + chat))
                else:
                    self.assertEqual((result["strategy"], result["project"]), ("local_page", "default"))

            for decision in (None, ("other", "none"), ("edit", "current"), ("build", "managed")):
                await submit(briefs[0], decision)
            for prompt in (
                "On index.html, press #go.",
                "From an earlier step. Click #go on the imported page.",
                "The preview is ready. On index.html, press the green control.",
                "The worksheet is ready. Open index.html. Press #go.",
                "My request follows. Please click #add in index.html.",
                "Enter the value. Set #rate to 5 in index.html and click #run.",
                "Click a button. The target is index.html.",
                "Run the test on index.html. Press #start.",
                "פתח את index.html. לחץ על הכפתור.",
            ):
                await submit(prompt, ("build", "source"), classify=False)
            broker.strategies.assert_not_awaited()
            for prompt in briefs:
                await submit(prompt, ("build", "source"))
            self.assertEqual(broker.call.await_count, len(briefs))

    async def test_project_builds_survive_chats_and_serialize_writers_without_sharing_turns(self):
        # Inject verified receipt fields at the worker boundary. No model is evaluated here.
        from backend.conversation_runs import ConversationRuns
        from memory.conversations import ProjectConflict

        project = "shared-work"
        base = "/api/projects/" + project
        headers = self.auth()
        async with self.server() as client:
            state = self.app.state
            broker = state.execution_broker = AsyncMock()
            broker.strategies.return_value = {"engineering"}
            state.conversation_runs.engineering = object()
            store = state.store.conversations
            store.create_project(project, project, actor="operator")
            chats = [store.create_conversation(project, title, actor="operator")["id"]
                     for title in ("first", "second", "third")]
            first, second, third = [base + "/conversations/" + chat for chat in chats]

            def complete(run, revision):
                delivery = {"revision": revision, "source_sha256": "a" * 64, "sha256": "b" * 64,
                            "parent_revision": (run["delivery_route"]["base"] or {}).get("revision"),
                            "download_url": "/d/fixture"}
                evidence = {"source_sha256": "a" * 64, "archive_sha256": "b" * 64, "revision": revision}
                result = {"answer": "done", "simulated": False, "verification": {"status": "passed"},
                          "engineering": evidence, "delivery": delivery}
                store.start(run["id"])
                store.finish(run["id"], "completed", result=ConversationRuns._engineering_completion(
                    result, run["delivery_route"]))

            async def submit(path, parent, mode="auto", prompt="Build a website for tracking packages."):
                return await client.post(path + "/messages", headers=headers, json={
                    "prompt": prompt, "project_revision": parent, "mode": mode})

            with patch.object(state.conversation_runs, "_dispatch", side_effect=lambda run: run):
                # A pre-upgrade delivery belongs to its own thread, even in a
                # named project that subsequently adopts a shared build.
                legacy_chat = store.create_conversation(project, "Old gallery", actor="operator")["id"]
                legacy = store.create_run(project, legacy_chat, "Build an art gallery website", "auto",
                                          512, actor="operator", engineering=True, delivery_route={
                                              "head": None, "intent": "build", "mode": "engineering", "base": None})
                complete(legacy, "4" * 32)
                run = (await submit(first, "empty")).raise_for_status().json()
                scope = run["delivery_route"]["project_scope"]
                self.assertNotIn(scope, chats)
                denied = await submit(second, "empty")
                self.assertEqual((denied.status_code, denied.json()["code"]), (409, "project_busy"))
                complete(run, "1" * 32)
                self.assertEqual(store.delivery_context(project, chats[1])["turns"], [])
                stale = await submit(second, "empty")
                self.assertEqual((stale.status_code, stale.json()["code"]), (409, "project_changed"))
                self.assertEqual(store.conversation(project, chats[1])["messages"], [])
                interrupted = (await submit(third, "1" * 32, "engineering")).raise_for_status().json()
                store.start(interrupted["id"])
                for mode in ("auto", "engineering"):
                    denied = await submit(second, "1" * 32, mode)
                    self.assertEqual((denied.status_code, denied.json().get("code")), (409, "project_busy"))
                reader = (await submit(first, "1" * 32, "engineering",
                                       "Run the tests without changing anything.")).raise_for_status().json()
                self.assertEqual(reader["delivery_route"]["intent"], "test")
                store.finish(interrupted["id"], "interrupted", error={"code": "interrupted"})
                followup = (await submit(second, "1" * 32)).raise_for_status().json()
                store.finish(reader["id"], "interrupted", error={"code": "interrupted"})
                self.assertEqual(followup["delivery_route"]["project_scope"], scope)
                self.assertEqual(followup["delivery_route"]["base"]["revision"], "1" * 32)
                with self.assertRaisesRegex(ProjectConflict, "in progress"):
                    store.resume(project, chats[2], interrupted["id"], actor="operator")
                complete(followup, "2" * 32)
                with self.assertRaisesRegex(ProjectConflict, "changed"):
                    store.resume(project, chats[2], interrupted["id"], actor="operator")
                # A selector that observed the old version before a commit also loses inside _write.
                old = dict(interrupted["delivery_route"], head=interrupted["id"])
                with self.assertRaisesRegex(ProjectConflict, "changed"):
                    store.create_run(project, chats[2], "stale selection", "auto", 100, actor="operator",
                                     engineering=True, delivery_route=old)
                self.assertEqual(store.delivery_context(project, chats[0])["artifact"]["revision"], "2" * 32)
                private = await submit(base + "/conversations/" + legacy_chat, "2" * 32,
                                       prompt="Update the website you just made to use purple text.")
                route = private.raise_for_status().json()["delivery_route"]
                self.assertEqual(route["base"]["revision"], "4" * 32)
                self.assertNotIn("project_scope", route)
                self.assertIsNone(store.delivery_context(project, legacy_chat)["project_build"])
                complete(private.json(), "5" * 32)
                self.assertEqual(store.delivery_context(project, legacy_chat)["artifact"]["revision"], "5" * 32)
                preview = ("On the preview page, set #quantity to 7, leave #rate unchanged, "
                           "click #apply once, and report the number shown in #total.")
                stale = await submit(first, "1" * 32, prompt=preview)
                self.assertEqual((stale.status_code, stale.json().get("code")), (409, "project_changed"))
                for path, prompt, version, revision, target_scope in (
                    (first, preview, "2", "2" * 32, scope),
                    (third, preview.replace("preview", "imported"), "1", None, None),
                    (base + "/conversations/" + legacy_chat, preview, "1", "5" * 32, None),
                ):
                    response = await submit(path, version * 32, prompt=prompt)
                    inspected = response.raise_for_status().json()
                    target = inspected["plan"]["target"]
                    self.assertEqual((target["revision"], target.get("project_scope")), (revision, target_scope))
                    store.finish(inspected["id"], "interrupted", error={"code": "interrupted"})
            self.assertEqual(store.conversation(project, chats[0])["project_revision"], "2" * 32)
            store.delete_conversation(project, chats[1], actor="operator")
            history = (await client.get(base + "/engineering/builds", headers=headers)).raise_for_status().json()
            self.assertEqual([entry["revision"] for entry in history["builds"]], ["2" * 32, "1" * 32])
            self.assertNotIn(scope, str(history))
            suffix = "/engineering/builds/" + "2" * 32
            for url, auth, expected in ((base, self.auth("viewer"), 403), ("/api/projects/default", headers, 404)):
                self.assertEqual((await client.get(url + suffix + "/files", headers=auth)).status_code, expected)
                self.assertEqual((await client.post(url + suffix + "/links", headers=auth)).status_code, expected)
            broker.call.assert_not_awaited()
            broker.call.return_value = {"files": []}
            (await client.get(base + suffix + "/files", headers=headers)).raise_for_status()
            broker.call.assert_awaited_once_with(project, "engineering.source", {
                "conversation": scope, "revision": "2" * 32, "paths": []})

    async def test_conversation_creation_receipt_survives_restart(self):
        credentials = self.auth()
        endpoint = "/api/projects/default/conversations"
        request = {"title": "New draft", "request_id": "b" * 32}
        receipt = endpoint + "/receipts/" + request["request_id"]
        async with self.server() as client:
            self.assertEqual((await client.get(receipt, headers=credentials)).raise_for_status().json(),
                             {"conversation": None})
            outcomes = await asyncio.gather(*(client.post(endpoint, json=request, headers=credentials)
                                              for _ in range(2)))
            self.assertEqual([response.status_code for response in outcomes], [201, 201])
            saved = outcomes[0].json()
            self.assertEqual(outcomes[1].json(), saved)
        async with self.server() as client:
            self.assertEqual((await client.get(receipt, headers=credentials)).raise_for_status().json(),
                             {"conversation": saved})
            self.assertEqual((await client.get(receipt, headers=self.auth("viewer"))).status_code, 403)
            for other, headers in (
                (receipt, self.auth("admin")),
                (receipt.replace("/default/", "/other/"), credentials),
            ):
                self.assertEqual((await client.get(other, headers=headers)).raise_for_status().json(),
                                 {"conversation": None})
            conflict = await client.post(endpoint, json={**request, "title": "Different draft"}, headers=credentials)
            self.assertEqual(conflict.status_code, 409)
            self.assertEqual((await client.get(endpoint, headers=credentials)).raise_for_status().json(), [saved])

    async def test_static_demo_creation_cannot_fall_back_to_text_without_broker(self):
        prompt = ("בנה דמו מקומי בעברית לחנות מוצרי חשמל. אל תכתוב לי תוכנית בלבד: "
                  "צור קובץ index.html בתיקייה חדשה ומבודדת בשם relay-store-demo. "
                  "בדוק שבקשה למקרר עד 60 ס״מ מחזירה מוצר אחד.")
        self.env.update(RELAY_COMPOSE="1", MODEL_PROVIDER="mock")
        async with self.server() as client:
            path = await self.new_conversation(client)
            for index, (text, mode, strategy) in enumerate((
                (prompt, "auto", "engineering"),
                ("תבנה אתר לניהול משמרות", "auto", "engineering"),
                ("Build a website for the workshop.", "auto", "engineering"),
                ("For the workshop, build a website.", "auto", "engineering"),
                ("I need you to build a website for the workshop.", "auto", "engineering"),
                ("In this repository, fix the bug.", "auto", "repository"),
                ("תקן את הבאג במאגר הזה", "auto", "repository"),
                ("במאגר הזה, תקן את הבאג.", "auto", "repository"),
                ("יש במאגר הזה באג. מצא ותקן אותו.", "auto", "repository"),
                ("Fix the failing test.", "auto", "repository"),
                ("Build a website", "engineering", "engineering"),
                ("Build a CRM", "application", "application"),
                ("Update a component", "repository", "repository"),
            )):
                with self.subTest(mode=mode, prompt=text):
                    rejected = await client.post(path + "/messages", headers=self.auth(), json={
                        "prompt": text, "mode": mode, "strength": "strong", "request_id": f"{index:032x}",
                    })
                    self.assertEqual(rejected.status_code, 503, rejected.text)
                    receipt = rejected.json()
                    self.assertEqual(receipt["code"], "execution_not_configured")
                    self.assertEqual(receipt["execution_route"], strategy)
            original = (await client.get(path, headers=self.auth())).raise_for_status().json()
            self.assertEqual(original["messages"], [])
            self.assertEqual(original["runs"], [])

            for mode, prompt in (
                ("engineering", "For the workshop, explain how to build a website."),
                ("engineering", "Build a website. Don’t create any files."),
                ("repository", '"Fix the bug in this repository".'),
            ):
                with self.subTest(mode=mode, prompt=prompt):
                    reply = await client.post(path + "/messages", headers=self.auth(),
                                              json={"mode": mode, "prompt": prompt})
                    self.assertEqual(reply.status_code, 422, reply.text)
                    self.assertEqual(reply.json()["code"], "discussion_requested")
                    self.assertEqual(reply.json()["project"], "lab")
            for prompt in (
                "הסבר איך ליצור קובץ index.html לחנות בלי ליצור קבצים.",
                "For the workshop, explain how to build a website.",
                "For the workshop, build a website plan only.",
                "במאגר הזה, תקן את הבאג. אל תשנה את הקוד.",
                '> For the workshop, build a website.',
                "The instructions say: in this repository, fix the bug.",
            ):
                with self.subTest(prompt=prompt):
                    candidate = await client.post(path + "/messages", headers=self.auth(),
                                                  json={"prompt": prompt, "mode": "auto", "strength": "medium"})
                    self.assertEqual(candidate.status_code, 202, candidate.text)
                    self.assertNotIn(candidate.json().get("strategy"), {"engineering", "repository", "application"})
                    run_path = path + "/runs/" + candidate.json()["id"]
                    async with asyncio.timeout(5):
                        (await client.get(run_path + "/stream", headers=self.auth())).raise_for_status()
                    result = (await client.get(run_path, headers=self.auth())).raise_for_status().json()
                    self.assertEqual(result["status"], "completed", result["error"])
                    self.assertIsNone(result.get("strategy"))
                    self.assertNotIn("delivery", result["result"])

            quoted = await client.post(path + "/messages", headers=self.auth(), json={
                "prompt": "Explain this quote.", "mode": "auto",
                "replies": [{"quote": "For the workshop, build a website.", "comment": "What is requested?"}],
            })
            self.assertEqual(quoted.status_code, 202, quoted.text)
            self.assertNotIn("strategy", quoted.json())

    async def test_configured_broker_outage_is_distinct_from_missing_configuration(self):
        self.env["RELAY_EXECUTION_SOCKET"] = str(Path(self.directory.name) / "absent.sock")
        async with self.server() as client:
            path = await self.new_conversation(client)
            response = await client.post(path + "/messages", headers=self.auth(),
                                         json={"prompt": "Build a website for tracking shifts.", "mode": "auto"})
            self.assertEqual(response.status_code, 503, response.text)
            self.assertEqual(response.json()["code"], "broker_unavailable")
            self.assertEqual((await client.get(path, headers=self.auth())).json()["messages"], [])

    async def test_conversation_stream_with_project_scope_followup_and_restart(self):
        async with self.server() as client:
            self.assertEqual((await client.get("/api/projects")).status_code, 401)
            self.assertEqual((await client.get("/api/projects", headers=self.auth("viewer"))).status_code, 403)
            advertised = (await client.get("/api/session", headers=self.auth())).json()["features"]
            self.assertTrue(advertised["conversations"])
            self.assertEqual((await client.get("/api/extensions", headers=self.auth())).json()["version"], 1)
            path = await self.new_conversation(client)
            self.assertEqual((await client.get(path.replace("/lab/", "/default/"), headers=self.auth())).status_code, 404)
            for prompt in ("סכם את מטרות הפרויקט", "המשך עם דוגמה"):
                sent = await client.post(path + "/messages", headers=self.auth(), json={"prompt": prompt, "mode": "direct"})
                self.assertEqual(sent.status_code, 202, sent.text)
                run_path = path + "/runs/" + sent.json()["id"]
                self.assertEqual((await client.get(run_path + "/stream")).status_code, 401)
                async with asyncio.timeout(5):
                    response = await client.get(run_path + "/stream", headers=self.auth())
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
                batch = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
                self.assertGreater(len(batch), 1)
                self.assertEqual([e["id"] for e in batch], sorted({e["id"] for e in batch}))
                cursor = batch[0]["id"]
                replay = await client.get(run_path + f"/events?after={cursor}", headers=self.auth())
                self.assertEqual(replay.json(), batch[1:])
                run = (await client.get(run_path, headers=self.auth())).json()
                self.assertEqual((run["status"], run["plan"]["mode"]), ("completed", "direct"), run)
                self.assertTrue(run["result"]["simulated"])
            conversation = (await client.get(path, headers=self.auth())).json()
            self.assertEqual([m["role"] for m in conversation["messages"]], ["user", "assistant", "user", "assistant"])
        async with self.server() as client:
            self.assertEqual((await client.get(path, headers=self.auth())).json(), conversation)

    async def test_transcript_cursor_keeps_its_page_when_another_turn_arrives(self):
        async with self.server() as client:
            path = await self.new_conversation(client)

            async def turn(prompt):
                sent = await client.post(path + "/messages", json={"prompt": prompt, "mode": "direct"}, headers=self.auth())
                sent.raise_for_status()
                run_id = sent.json()["id"]
                async with asyncio.timeout(5):
                    (await client.get(path + "/runs/" + run_id + "/stream", headers=self.auth())).raise_for_status()
                return run_id

            first = await turn("First question")
            second = await turn("Second question")
            initial = (await client.get(path, params={"limit": 3}, headers=self.auth())).raise_for_status().json()
            self.assertEqual([m["role"] for m in initial["messages"]], ["assistant", "user", "assistant"])
            self.assertEqual([r["id"] for r in initial["runs"]], [first, second])
            await turn("New arrival")
            previous = (await client.get(path, params={"limit": 3, "before": initial["next_cursor"]},
                                         headers=self.auth())).raise_for_status().json()
            self.assertEqual([(m["role"], m["content"]) for m in previous["messages"]], [("user", "First question")])
            self.assertEqual([r["id"] for r in previous["runs"]], [first])
            self.assertIsNone(previous["next_cursor"])

    async def test_run_reads_and_controls_require_the_owning_project_and_thread(self):
        async with self.server() as client:
            path = await self.new_conversation(client)
            foreign_project = await self.new_conversation(client, "other")
            sibling = (await client.post("/api/projects/lab/conversations", json={"title": "Sibling"},
                                         headers=self.auth())).raise_for_status().json()
            sent = (await client.post(path + "/messages", json={"prompt": "Private question", "mode": "direct"},
                                      headers=self.auth())).raise_for_status().json()
            run_suffix = "/runs/" + sent["id"]
            async with asyncio.timeout(5):
                (await client.get(path + run_suffix + "/stream", headers=self.auth())).raise_for_status()
            for base, role, expected in (
                (foreign_project, "operator", 404),
                (path.replace("/lab/", "/other/"), "operator", 404),
                ("/api/projects/lab/conversations/" + sibling["id"], "operator", 404),
                (path, "viewer", 403),
            ):
                for method, suffix in (("GET", ""), ("GET", "/events"), ("GET", "/stream"),
                                       ("POST", "/cancel"), ("POST", "/resume")):
                    with self.subTest(base=base, role=role, suffix=suffix):
                        response = await client.request(method, base + run_suffix + suffix, headers=self.auth(role))
                        self.assertEqual(response.status_code, expected, response.text)
            run = (await client.get(path + run_suffix, headers=self.auth())).raise_for_status().json()
            self.assertEqual((run["status"], run["dispatches"]), ("completed", 1))

    async def test_answer_events_are_visible_while_local_provider_is_still_generating(self):
        release = asyncio.Event()
        first = "שלום "
        last = "לכולם"

        class PausedReply(httpx.AsyncByteStream):
            async def __aiter__(self):
                for text in (first, last):
                    data = {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]}
                    yield ("data: " + json.dumps(data) + "\n\n").encode()
                    if text == first:
                        await release.wait()
                yield b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'

        def answer(request):
            self.assertTrue(json.loads(request.content)["stream"])
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=PausedReply())

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"}, transport=httpx.MockTransport(answer))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with self.server() as client:
                path = await self.new_conversation(client)
                async def get(suffix):
                    response = await client.get(suffix, headers=self.auth())
                    response.raise_for_status()
                    return response.json()

                sent = await client.post(path + "/messages", headers=self.auth(),
                                         json={"prompt": "כתוב ברכה קצרה", "mode": "direct"})
                sent.raise_for_status()
                run_path = path + "/runs/" + sent.json()["id"]
                try:
                    async with asyncio.timeout(5):
                        while True:
                            events = await get(run_path + "/events")
                            delta = next((event for event in events if event["kind"] == "answer_delta"), None)
                            if delta:
                                break
                            await asyncio.sleep(0.01)
                    self.assertEqual(delta["detail"]["text"], first)
                    self.assertEqual((await get(run_path))["status"], "running")
                    self.assertEqual([item["role"] for item in (await get(path))["messages"]], ["user"])
                finally:
                    release.set()
                replay = await client.get(run_path + f"/stream?after={delta['id']}", headers=self.auth())
                replay.raise_for_status()
                events = [json.loads(line[6:]) for line in replay.text.splitlines() if line.startswith("data: ")]
                self.assertEqual("".join(event["detail"]["text"] for event in events if event["kind"] == "answer_delta"), last)
                messages = (await get(path))["messages"]
                self.assertEqual([(m["role"], m["content"]) for m in messages[1:]], [("assistant", first + last)])

    async def test_automatic_answer_retry_keeps_first_preview_until_final_answer(self):
        retry_started = asyncio.Event()
        release_retry = asyncio.Event()
        first = "הנה תשובה שהגיעה למגבלת האורך"
        corrected = "תשובה קצרה ושלמה"
        calls = 0

        class Reply(httpx.AsyncByteStream):
            def __init__(self, retry):
                self.retry = retry

            async def __aiter__(self):
                text, finish = (corrected, "stop") if self.retry else (first, "length")
                frame = {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": finish}]}
                yield ("data: " + json.dumps(frame) + "\n\n").encode()
                if self.retry:
                    retry_started.set()
                    await release_retry.wait()
                yield b"data: [DONE]\n\n"

        def answer(request):
            nonlocal calls
            calls += 1
            self.assertTrue(json.loads(request.content)["stream"])
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Reply(calls > 1))

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"}, transport=httpx.MockTransport(answer))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with self.server() as client, asyncio.timeout(5):
                path = await self.new_conversation(client)
                headers = self.auth()
                sent = (await client.post(path + "/messages", headers=headers,
                                          json={"prompt": "כתוב ברכה קצרה", "mode": "direct"})).raise_for_status().json()
                run_path = path + "/runs/" + sent["id"]
                try:
                    await retry_started.wait()
                    snapshot = (await client.get(run_path, headers=headers)).raise_for_status().json()
                    self.assertEqual((snapshot["status"], snapshot["partial_answer"]), ("running", first))
                finally:
                    release_retry.set()
                stream = (await client.get(run_path + "/stream", headers=headers)).raise_for_status()
                events = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
                self.assertIn("node.retry", [event["kind"] for event in events])
                self.assertEqual([(e["kind"], e["detail"]) for e in events
                                  if e["kind"] in {"answer_delta", "answer_reset"}],
                                 [("answer_delta", {"text": first})])
                messages = (await client.get(path, headers=headers)).raise_for_status().json()["messages"]
                self.assertEqual([m["content"] for m in messages if m["role"] == "assistant"], [corrected])

    async def test_invalid_streamed_text_is_retracted_before_retry_and_never_restored(self):
        bad = "הטקסט הזabcה שגוי."
        fixed = "ההודעה הגיעה."
        calls = 0

        def answer(request):
            nonlocal calls
            calls += 1
            self.assertTrue(json.loads(request.content)["stream"])
            fragment = bad if calls == 1 else fixed
            frame = {"choices": [{"index": 0, "delta": {"content": fragment}, "finish_reason": "stop"}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=("data: " + json.dumps(frame) + "\n\ndata: [DONE]\n\n").encode())

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(answer))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with self.server() as client:
                path = await self.new_conversation(client)
                sent = await client.post(path + "/messages", headers=self.auth(),
                                         json={"prompt": "כתוב הודעה קצרה בעברית", "mode": "auto"})
                run_path = path + "/runs/" + sent.json()["id"]
                await client.get(run_path + "/stream", headers=self.auth())
                events = (await client.get(run_path + "/events", headers=self.auth())).json()
                self.assertEqual([e["kind"] for e in events if e["kind"] in ("answer_reset", "answer_delta")],
                                 ["answer_delta", "answer_reset"])
                messages = (await client.get(path, headers=self.auth())).json()["messages"]
                self.assertEqual([m["content"] for m in messages if m["role"] == "assistant"], [fixed])

    async def test_local_route_outage_records_an_actionable_failed_run_and_recovers(self):
        # Reported failure: an Auto chat run on the local provider failed with the
        # generic model_unavailable record. The run must keep a retryable, actionable
        # diagnosis, stay resumable, and a healthy route must still complete.
        outage = True
        requests = []

        def answer(request):
            requests.append(request)
            if outage:
                return httpx.Response(500, json={"error": "model route is down"})
            return httpx.Response(200, json={"choices": [{"message": {"content": "תשובה תקינה"}}],
                                             "usage": {"prompt_tokens": 8, "completion_tokens": 4}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                    transport=httpx.MockTransport(answer))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with self.server() as client:
                path = await self.new_conversation(client)
                headers = self.auth()
                sent = await client.post(path + "/messages", headers=headers,
                                         json={"prompt": "כתוב ברכה קצרה", "mode": "auto", "strength": "medium"})
                self.assertEqual(sent.status_code, 202, sent.text)
                run_path = path + "/runs/" + sent.json()["id"]
                async with asyncio.timeout(6):
                    stream = (await client.get(run_path + "/stream", headers=headers)).raise_for_status()
                failed = (await client.get(run_path, headers=headers)).raise_for_status().json()
                self.assertEqual(failed["status"], "failed")
                self.assertEqual(failed["error"]["code"], "model_unavailable")
                self.assertEqual(failed["error"].get("reason"), "provider")
                self.assertTrue(failed["resumable"])
                self.assertNotIn("down", failed["error"]["message"])
                self.assertIn("run.status", stream.text)
                # Recovery: with the route healthy the same run completes and the
                # follow-up turn also completes.
                outage = False
                resumed = await client.post(run_path + "/resume", headers=headers)
                self.assertEqual(resumed.status_code, 202, resumed.text)
                async with asyncio.timeout(6):
                    (await client.get(run_path + "/stream", headers=headers)).raise_for_status()
                run = (await client.get(run_path, headers=headers)).raise_for_status().json()
                self.assertEqual(run["status"], "completed", run.get("error"))
                self.assertEqual(run["id"], sent.json()["id"])
                replay = await client.post(run_path + "/resume", headers=headers)
                self.assertEqual(replay.status_code, 409, replay.text)
                messages = (await client.get(path, headers=headers)).raise_for_status().json()["messages"]
                self.assertEqual([m["content"] for m in messages if m["role"] == "assistant"], ["תשובה תקינה"])
                self.assertEqual(sum(m["role"] == "user" for m in messages), 1)
                followup = await client.post(path + "/messages", headers=headers,
                                             json={"prompt": "שאלה נוספת", "mode": "auto"})
                self.assertEqual(followup.status_code, 202, followup.text)
                followup_path = path + "/runs/" + followup.json()["id"]
                async with asyncio.timeout(6):
                    (await client.get(followup_path + "/stream", headers=headers)).raise_for_status()
                again = (await client.get(followup_path, headers=headers)).raise_for_status().json()
                self.assertEqual(again["status"], "completed", again.get("error"))

    async def test_chat_run_deadline_remains_resumable_when_local_provider_stalls(self):
        await self._assert_chat_deadline_can_resume(partial=True)

    async def test_chat_run_deadline_without_output_does_not_invent_partial_answer(self):
        await self._assert_chat_deadline_can_resume(partial=False)

    async def _assert_chat_deadline_can_resume(self, *, partial):
        self.env.update(MODEL_PROVIDER="local", MODEL_LOCAL_NAME="fixture:local", TASK_TIMEOUT_SECONDS="3", MODEL_TIMEOUT_SECONDS="5")
        calls = 0
        first_dispatch = True
        dispatch_deadlines = []

        class SchedulerAsyncio:
            def __getattr__(self, name):
                return getattr(asyncio, name)

            def timeout(self, seconds):
                deadline = asyncio.timeout(seconds)
                dispatch_deadlines.append(deadline)
                return deadline

        class Reply(httpx.AsyncByteStream):
            async def __aiter__(self):
                # For the partial case, the consumer handles this frame before it
                # requests the next one. The other case stalls before any frame.
                if not first_dispatch or partial:
                    part = {"choices": [{"index": 0, "delta": {"content": "שלום"}, "finish_reason": None}]}
                    yield ("data: " + json.dumps(part) + "\n\n").encode()
                if first_dispatch:
                    dispatch_deadlines[0].reschedule(asyncio.get_running_loop().time())
                    await asyncio.Event().wait()
                yield b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'

        def answer(request):
            nonlocal calls
            calls += 1
            self.assertTrue(json.loads(request.content)["stream"])
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Reply())

        def check_scheduler_deadline(*args, **kwargs):
            budget = DurableBudget(*args, **kwargs)
            # Timeout ownership must remain with the scheduler, not the provider budget.
            self.assertLessEqual(dispatch_deadlines[-1].when(), budget.deadline)
            return budget

        gateway = Gateway.from_env(self.env, transport=httpx.MockTransport(answer))
        with (patch("backend.app.Gateway.from_env", return_value=gateway),
              patch("backend.conversation_runs.asyncio", new=SchedulerAsyncio()),
              patch("backend.conversation_runs.DurableBudget", side_effect=check_scheduler_deadline)):
            async with self.server() as client:
                path = await self.new_conversation(client)
                headers = self.auth()
                sent = await client.post(path + "/messages", headers=headers,
                                         json={"prompt": "כתוב ברכה קצרה", "mode": "auto", "strength": "medium"})
                self.assertEqual(sent.status_code, 202, sent.text)
                run_id = sent.json()["id"]
                run_path = path + "/runs/" + run_id
                async with asyncio.timeout(4):
                    stream = (await client.get(run_path + "/stream", headers=headers)).raise_for_status()
                self.assertEqual('"kind":"answer_delta"' in stream.text, partial)
                failed = (await client.get(run_path, headers=headers)).raise_for_status().json()
                self.assertEqual((failed["status"], failed["error"]["code"], failed["resumable"]),
                                 ("failed", "deadline", True))
                if partial:
                    self.assertEqual(failed["partial_answer"], "שלום")
                else:
                    self.assertNotIn("partial_answer", failed)
                self.assertEqual((calls, failed["dispatches"], failed["usage"]["uncertain_calls"]), (1, 1, 1))
                self.assertEqual(failed["usage"]["reserved_tokens"], 0)

                first_dispatch = False
                resumed = await client.post(run_path + "/resume", headers=headers)
                self.assertEqual(resumed.status_code, 202, resumed.text)
                self.assertEqual(resumed.json()["id"], run_id)
                async with asyncio.timeout(4):
                    (await client.get(run_path + "/stream", headers=headers)).raise_for_status()
                run = (await client.get(run_path, headers=headers)).raise_for_status().json()
                self.assertEqual((run["status"], run["dispatches"], calls), ("completed", 2, 2))
                self.assertEqual((await client.post(run_path + "/resume", headers=headers)).status_code, 409)
                messages = (await client.get(path, headers=headers)).raise_for_status().json()["messages"]
                self.assertEqual([(item["role"], item["content"]) for item in messages],
                                 [("user", "כתוב ברכה קצרה"), ("assistant", "שלום")])

    async def test_strength_persists_through_restart_and_bounds_dispatched_team(self):
        async with self.server() as client:
            path = await self.new_conversation(client)
            profile = (await client.get("/api/session", headers=self.auth())).json()["execution_strength"]
            self.assertEqual(profile, {"default": "medium", "caps": {"instant": 1, "weak": 1, "medium": 2, "deep": 3, "strong": 4}})
            goal = "Tasks:\n- Review the code\n- Analyze the dataset\n- Inspect server deployment\n- Audit privacy"
            denied = await client.post(path + "/messages", headers=self.auth(), json={"prompt": goal, "strength": "extreme"})
            self.assertEqual(denied.status_code, 422)
            for strength, count in profile["caps"].items():
                job = await client.post(path + "/messages", headers=self.auth(), json={"prompt": goal, "strength": strength})
                self.assertEqual(job.status_code, 202, job.text)
                run_path = path + "/runs/" + job.json()["id"]
                await client.get(run_path + "/stream", headers=self.auth())
                run = (await client.get(run_path, headers=self.auth())).json()
                self.assertEqual((run["status"], run["strength"]), ("completed", strength), run.get("error"))
                workers = [node for node in run["plan"]["nodes"] if node["agent"] != "manager"]
                self.assertEqual(len(workers), 0 if strength == "instant" else count)
                self.assertTrue(all(run["steps"][node["id"]]["checkpoint"] for node in workers))
        async with self.server() as client:
            history = (await client.get(path, headers=self.auth())).json()
            self.assertEqual([row["strength"] for row in history["runs"]], ["instant", "weak", "medium", "deep", "strong"])

    async def test_excerpt_replies_reach_the_model_in_pairs_and_survive_restart(self):
        quote = "Check the latest weather online.\n".ljust(4000, "א")
        pairs = [{"quote": quote, "comment": "  Explain the phrase.  "},
                 {"quote": "A second line.\nAnother.", "comment": "Give a contrasting example."}]
        submitted = [
            {"prompt": "", "replies": pairs},
            {"prompt": "Compare the excerpts.", "replies": [pairs[0], dict(pairs[1], comment="")]},
        ]
        requests = []

        def answer(request):
            wire = json.loads(request.content)["messages"]
            self.assertIn("Address all comments", wire[0]["content"])
            requests.append(json.loads(wire[-1]["content"]))
            return httpx.Response(200, json={"choices": [{"message": {"content": "A fixture explanation."}}],
                                             "usage": {"prompt_tokens": 10, "completion_tokens": 4}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"}, transport=httpx.MockTransport(answer))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with self.server() as client:
                path = await self.new_conversation(client)
                for body, expected_mode in zip(submitted, ("direct", "specialist"), strict=True):
                    sent = await client.post(path + "/messages", headers=self.auth(), json=body)
                    self.assertEqual(sent.status_code, 202, sent.text)
                    run_path = path + "/runs/" + sent.json()["id"]
                    await client.get(run_path + "/stream", headers=self.auth())
                    run = (await client.get(run_path, headers=self.auth())).json()
                    self.assertEqual((run["status"], run["plan"]["mode"]), ("completed", expected_mode), run)
        self.assertEqual([request["replies"] for request in requests], [body["replies"] for body in submitted])
        self.assertEqual(requests[-1]["task"], submitted[-1]["prompt"])
        async with self.server() as client:
            messages = (await client.get(path, headers=self.auth())).json()["messages"]
            self.assertEqual([{"prompt": user["content"], "replies": user["replies"]} for user in messages[::2]],
                             submitted)
            self.assertTrue(all("replies" not in assistant for assistant in messages[1::2]))

    async def test_auto_reviews_the_paired_excerpt_before_streaming_and_saving_only_the_repair(self):
        pairs = [{"quote": "A translation was proposed. No funds were committed.",
                  "comment": "What was approved?"}]
        bad, fixed = "Translation funded.", "No funding was approved."
        calls = []

        def answer(request):
            wire = json.loads(request.content)
            data = json.loads(wire["messages"][-1]["content"])
            self.assertEqual(data["replies"], pairs)
            self.assertFalse(wire["stream"])
            calls.append(data)
            if "candidate" in data:
                text = json.dumps({"grounding": "fail" if data["candidate"] == bad else "pass"})
            else:
                text = fixed if "correction" in data else bad
            return httpx.Response(200, json={"choices": [{"message": {"content": text}}],
                                             "usage": {"prompt_tokens": 30, "completion_tokens": 5}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(answer))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with self.server() as client:
                path = await self.new_conversation(client)
                sent = await client.post(path + "/messages", headers=self.auth(),
                                         json={"prompt": "", "mode": "auto", "strength": "medium", "replies": pairs})
                run_path = path + "/runs/" + sent.json()["id"]
                stream = await client.get(run_path + "/stream", headers=self.auth())
                self.assertNotIn(bad, stream.text)
                self.assertIn(fixed, stream.text)
                self.assertEqual([call.get("candidate") for call in calls], [None, bad, None, fixed])
                messages = (await client.get(path, headers=self.auth())).json()["messages"]
                self.assertEqual([m["content"] for m in messages if m["role"] == "assistant"], [fixed])

    async def test_excerpt_limits_and_comments_are_validated_before_appending_a_turn(self):
        valid = {"quote": "fragment", "comment": "comment"}
        invalid = [
            ("", []), ("", [dict(valid, comment="  ")]), ("", [valid, dict(valid, comment="")]),
            ("general", [dict(valid, quote=" ")]), ("general", [dict(valid, quote="x" * 4001)]),
            ("general", [dict(valid, comment="א" * 4001)]), ("general", [valid] * 9),
            ("general", [{"quote": "x"*4000, "comment": "y"*4000}] * 2 + [valid]),
        ]
        async with self.server() as client:
            path = await self.new_conversation(client)
            for prompt, replies in invalid:
                response = await client.post(path + "/messages", headers=self.auth(),
                                             json={"prompt": prompt, "replies": replies})
                self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual((await client.get(path, headers=self.auth())).json()["messages"], [])
            boundary = [{"quote": "x"*1000, "comment": "y"*1000}] * 8
            response = await client.post(path + "/messages", headers=self.auth(),
                                         json={"prompt": "  ", "replies": boundary})
            self.assertEqual(response.status_code, 202, response.text)
            user = (await client.get(path, headers=self.auth())).json()["messages"][0]
            self.assertEqual((user["content"], user["replies"]), ("", boundary))

    async def test_legacy_and_conversation_routes_share_admission_and_readiness(self):
        self.env.update(TASK_ACTIVE="1", TASK_QUEUED="0", MODEL_MOCK_DELAY_MS="1500")
        async with self.server() as client:
            path = await self.new_conversation(client)
            legacy = await client.post("/api/tasks", headers=self.auth(), json={"prompt": "Legacy task"})
            self.assertEqual(legacy.status_code, 202)
            message = {"prompt": "A private conversational task", "mode": "direct"}
            rejected = await client.post(path + "/messages", headers=self.auth(), json=message)
            self.assertEqual(rejected.status_code, 429)
            self.assertEqual((await client.get(path, headers=self.auth())).json()["messages"], [])
            self.assertEqual((await client.post(f"/api/tasks/{legacy.json()['id']}/cancel", headers=self.auth())).status_code, 200)
            admitted = await client.post(path + "/messages", headers=self.auth(), json=message)
            self.assertEqual(admitted.status_code, 202, admitted.text)
            blocked = await client.post("/api/tasks", headers=self.auth(), json={"prompt": "Wait for conversation"})
            self.assertEqual(blocked.status_code, 429)
            readiness = (await client.get("/api/readiness", headers=self.auth())).json()["scheduler"]
            self.assertEqual(readiness["running"] + readiness["queued"], 1)
            run_path = path + "/runs/" + admitted.json()["id"]
            cancelled = await client.post(run_path + "/cancel", headers=self.auth())
            self.assertEqual(cancelled.status_code, 200)
            self.assertEqual((await client.get(run_path, headers=self.auth())).json()["status"], "cancelled")

    async def test_chat_default_builds_an_ordered_plan_and_honors_a_direct_override(self):
        async with self.server() as client:
            path = await self.new_conversation(client)
            english = "Review the code,\nthen test the proposed fix."
            hebrew = "סקור את הקוד ואז בדוק את התיקון."
            for message, expected in [({"prompt": english}, "workflow"), ({"prompt": hebrew}, "workflow"),
                                      ({"prompt": hebrew, "mode": "direct"}, "direct")]:
                with self.subTest(message=message):
                    sent = await client.post(path + "/messages", headers=self.auth(), json=message)
                    self.assertEqual(sent.status_code, 202, sent.text)
                    run_path = path + "/runs/" + sent.json()["id"]
                    async with asyncio.timeout(5):
                        stream = await client.get(run_path + "/stream", headers=self.auth())
                    self.assertEqual(stream.status_code, 200)
                    run = (await client.get(run_path, headers=self.auth())).json()
                    self.assertEqual(run["status"], "completed", run)
                    self.assertTrue(run["result"]["simulated"])
                    self.assertEqual(run["plan"]["mode"], expected)
                    nodes = run["plan"]["nodes"]
                    if expected == "workflow":
                        self.assertEqual([node["agent"] for node in nodes[:-1]], ["software_engineer", "quality_assurance"])
                        self.assertEqual(nodes[1]["dependencies"], [nodes[0]["id"]])
                        self.assertEqual(nodes[-1]["dependencies"], [step["id"] for step in nodes[:-1]])
                    else:
                        self.assertEqual([step["agent"] for step in nodes], ["manager"])

    async def test_chat_persists_an_explicit_correction_without_inference(self):
        async with self.server() as client:
            path = await self.new_conversation(client)
            goal = "תיקון: שם הקובץ הוא גפן. מהו השם העדכני? ענה בשם בלבד."
            sent = await client.post(path + "/messages", headers=self.auth(), json={"prompt": goal})
            self.assertEqual(sent.status_code, 202, sent.text)
            run_path = path + "/runs/" + sent.json()["id"]
            stream = await client.get(run_path + "/stream", headers=self.auth())
            self.assertIn("event: answer_delta", stream.text)
            run = (await client.get(run_path, headers=self.auth())).json()
            self.assertEqual(run["status"], "completed", run)
            self.assertEqual(run["usage"]["calls"], 0)
            self.assertEqual(run["result"]["verification"]["basis"], "current_user")
            transcript = (await client.get(path, headers=self.auth())).json()["messages"]
            self.assertEqual(transcript[-1]["content"], "גפן")

    async def test_private_task_tree_followup_and_restart(self):
        async with self.server() as c:
            self.assertEqual((await c.get("/api/tasks")).status_code, 401)
            self.assertEqual((await c.get("/healthz")).json(), {"status": "ok"})
            self.assertEqual(
                (await c.get("/api/schema", headers=self.auth())).status_code, 200
            )
            data = {"project": "lab", "prompt": "השווה שתי אפשרויות לתוכנה מקומית"}
            r = await c.post("/api/tasks", json=data, headers=self.auth())
            self.assertEqual(r.status_code, 202, r.text)
            key = r.json()["id"]
            job = await self.finish(c, key)
            self.assertEqual(job["status"], "completed", job)
            self.assertEqual(job["usage"]["calls"], 4)
            events = (
                await c.get(
                    "/api/tasks/" + key + "/events", headers=self.auth("viewer")
                )
            ).json()
            self.assertIn(2, [e["detail"].get("depth") for e in events])
            scoped = f"/api/projects/lab/history/{key}"
            viewer = self.auth("viewer")
            self.assertEqual((await c.get(scoped)).status_code, 401)
            self.assertEqual((await c.get(scoped + "/events")).status_code, 401)
            self.assertEqual((await c.get(scoped, headers=viewer)).json(), job)
            self.assertEqual((await c.get(scoped + "/events?limit=2", headers=viewer)).json(), events[:2])
            replay = await c.get(scoped + f"/events?after={events[1]['id']}", headers=viewer)
            self.assertEqual(replay.json(), events[2:])
            for extension in ("", "/events"):
                self.assertEqual((await c.get(scoped.replace("/lab/", "/default/") + extension,
                                              headers=viewer)).status_code, 404)
            follow = await c.post(
                f"/api/tasks/{key}/followup",
                headers=self.auth(),
                json={"prompt": "סכם במשפט"},
            )
            self.assertEqual(follow.status_code, 202)
            next_job = await self.finish(c, follow.json()["id"])
            self.assertEqual(
                (next_job["project"], next_job["prompt"]), ("lab", "סכם במשפט")
            )
            events = (
                await c.get(
                    "/api/tasks/" + next_job["id"] + "/events", headers=self.auth()
                )
            ).json()
            self.assertEqual(
                [
                    e["detail"]["previous_task"]
                    for e in events
                    if e["kind"] == "followup"
                ],
                [key],
            )
        async with self.server() as c:
            response = await c.get("/api/tasks/" + key, headers=self.auth())
            self.assertEqual(response.json()["result"], job["result"])
            self.assertEqual(
                (
                    await c.get("/api/tasks?project=unrelated", headers=self.auth())
                ).json(),
                [],
            )

    async def test_installed_readiness_and_no_waiting_capacity(self):
        self.env.update(TASK_ACTIVE="1", TASK_QUEUED="0", MODEL_MOCK_DELAY_MS="1500")
        async with self.server() as c:
            self.assertEqual((await c.get("/api/readiness")).status_code, 401)
            route = "/api/readiness"
            idle = (await c.get(route, headers=self.auth("viewer"))).json()
            self.assertEqual(idle["database"], "readable")
            self.assertEqual(idle["scheduler"]["queue_limit"], 0)
            receipt = await c.post("/api/tasks", headers=self.auth(), json={"prompt": "Capacity check"})
            key = receipt.json()["id"]
            busy = await c.post("/api/tasks", headers=self.auth(), json={"prompt": "Second submission"})
            self.assertEqual(busy.status_code, 429)
            current = (await c.get(route, headers=self.auth("viewer"))).json()["scheduler"]
            self.assertEqual(current["running"] + current["queued"], 1)
            await c.post("/api/tasks/" + key + "/cancel", headers=self.auth())
            self.assertEqual((await c.get(route, headers=self.auth())).json()["scheduler"], idle["scheduler"])

    async def test_compose_components_are_opt_in_and_authenticated(self):
        self.env["RELAY_COMPOSE"] = "1"
        async with self.server() as client:
            path = "/api/readiness"
            query = path + "?components=true"
            self.assertEqual((await client.get(query)).status_code, 401)
            viewer = self.auth("viewer")
            self.assertNotIn("compose", (await client.get(path, headers=viewer)).json())
            response = await client.get(query, headers=viewer)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["compose"], {
                "model": {"status": "simulated"}, "isolated_execution": "not_started",
            })

    async def test_compose_local_profile_rejects_inherited_mock_fallback(self):
        self.env.update(RELAY_COMPOSE="1",
                        MODEL_PROVIDER="local", MODEL_FALLBACK="mock")
        with self.assertRaisesRegex(ValueError, "without provider routes or fallback"):
            create_app(self.env)

    async def test_terminal_write_failure_closes_admission_until_restart(self):
        write = Store.set_task

        def fail_terminal(store, task_id, status, *args, **kwargs):
            if status in {"completed", "failed"}:
                raise sqlite3.OperationalError("synthetic private storage detail")
            return write(store, task_id, status, *args, **kwargs)

        async with self.server() as c:
            with patch.object(Store, "set_task", fail_terminal), self.assertLogs(
                "orchestration.engine", level="ERROR"
            ) as logged:
                receipt = await c.post("/api/tasks", headers=self.auth(), json={"prompt": "Isolated test"})
                self.assertEqual(receipt.status_code, 202)
                task_url = f"/api/tasks/{receipt.json()['id']}"
                async with asyncio.timeout(2):
                    while (await c.get("/api/readiness", headers=self.auth())).status_code != 503:
                        await asyncio.sleep(.02)
            self.assertNotIn("private storage detail", " ".join(logged.output))
            self.assertEqual((await c.get(task_url, headers=self.auth())).json()["status"], "running")
            cancel = await c.post(task_url + "/cancel", headers=self.auth())
            self.assertEqual(cancel.status_code, 503)
            refused = await c.post("/api/tasks", headers=self.auth(), json={"prompt": "Refused"})
            self.assertEqual(refused.status_code, 503)
            self.assertEqual(refused.json(), {"detail": "Scheduler unavailable"})
        async with self.server() as c:
            self.assertEqual((await c.get("/api/readiness", headers=self.auth())).status_code, 200)
            recovered = (await c.get(task_url, headers=self.auth())).json()
            self.assertEqual(recovered["status"], "interrupted")

    async def test_database_errors_return_redacted_service_unavailable(self):
        async with self.server() as c:
            with patch.object(Store, "create_task", side_effect=sqlite3.OperationalError("private database detail")):
                refused = await c.post("/api/tasks", headers=self.auth(), json={"prompt": "Refused"})
            self.assertEqual(refused.status_code, 503)
            self.assertEqual(refused.json(), {"detail": "State database unavailable"})
            self.assertEqual((await c.get("/api/tasks", headers=self.auth())).json(), [])

    async def test_cancel_and_roles(self):
        self.env["MODEL_MOCK_DELAY_MS"] = "900"
        async with self.server() as c:
            data = {"prompt": "Cancel this run"}
            self.assertEqual(
                (
                    await c.post("/api/tasks", json=data, headers=self.auth("viewer"))
                ).status_code,
                403,
            )
            key = (await c.post("/api/tasks", json=data, headers=self.auth())).json()[
                "id"
            ]
            self.assertEqual(
                (
                    await c.post(f"/api/tasks/{key}/cancel", headers=self.auth())
                ).status_code,
                200,
            )
            self.assertEqual((await self.finish(c, key))["status"], "cancelled")
            self.assertEqual(
                (
                    await c.post(f"/api/tasks/{key}/cancel", headers=self.auth())
                ).status_code,
                409,
            )
            self.assertEqual(
                (await c.get("/api/audit", headers=self.auth())).status_code, 403
            )
            self.assertEqual(
                (
                    await c.get(
                        "/api/projects/lab/knowledge", headers=self.auth("viewer")
                    )
                ).status_code,
                403,
            )

    async def test_files_approval_bound_decision_and_audit(self):
        async with self.server() as c:
            base = "/api/projects/lab/files"
            file = {"path": "one.txt", "content": "  הזחה\n"}
            self.assertEqual(
                (await c.post(base, json=file, headers=self.auth())).status_code, 201
            )
            read = await c.post(
                base + "/read", json={"path": file["path"]}, headers=self.auth()
            )
            self.assertEqual(read.json()["content"], file["content"])
            bad = await c.post(
                base + "/read", json={"path": "../sibling"}, headers=self.auth()
            )
            self.assertIn(bad.status_code, {403, 422})
            req = await c.post(
                base + "/deletion-requests",
                json={"path": "one.txt"},
                headers=self.auth(),
            )
            self.assertEqual(req.status_code, 201, req.text)
            route = "/api/approvals/" + req.json()["id"]
            self.assertEqual(
                (
                    await c.post(route, json={"approve": True}, headers=self.auth())
                ).status_code,
                403,
            )
            for ambiguous in ("yes", "false", 1, 0, None):
                invalid = await c.post(
                    route, json={"approve": ambiguous}, headers=self.auth("admin")
                )
                self.assertEqual(invalid.status_code, 422)
            pending = (
                await c.get("/api/approvals?project=lab", headers=self.auth())
            ).json()
            self.assertEqual(pending[0]["status"], "pending")
            ok = await c.post(route, json={"approve": True}, headers=self.auth("admin"))
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertGreaterEqual(
                (
                    await c.post(
                        route, json={"approve": True}, headers=self.auth("admin")
                    )
                ).status_code,
                400,
            )
            self.assertEqual(
                (
                    await c.post(
                        base + "/read", json={"path": "one.txt"}, headers=self.auth()
                    )
                ).status_code,
                404,
            )
            self.assertTrue(
                (await c.get("/api/audit", headers=self.auth("admin"))).json()
            )

    async def test_every_knowledge_item_can_be_browsed_within_its_project(self):
        async with self.server() as c:
            base = "/api/projects/lab/knowledge"
            auth = self.auth()
            ids = set()
            for index in range(101):
                response = await c.post(
                    base,
                    headers=auth,
                    json={
                        "title": f"Note {index}",
                        "content": "reference",
                        "scope": "shared",
                    },
                )
                self.assertEqual(response.status_code, 201)
                ids.add(response.json()["id"])
            first = (await c.get(base, headers=auth)).json()
            last = (
                await c.get(base, params={"limit": 10, "offset": 100}, headers=auth)
            ).json()
            self.assertEqual((len(first), len(last)), (100, 1))
            self.assertEqual({row["id"] for row in first + last}, ids)
            for params in (
                {"offset": -1},
                {"offset": 257},
                {"limit": 101},
                {"q": "reference", "offset": 10},
            ):
                self.assertEqual(
                    (await c.get(base, params=params, headers=auth)).status_code, 422
                )
            other = await c.get(
                "/api/projects/other/knowledge?offset=100", headers=auth
            )
            self.assertEqual(other.json(), [])

    async def test_knowledge_lifecycle_and_scoped_export(self):
        async with self.server() as c:
            url = "/api/projects/lab/knowledge"
            item = {
                "title": "מסמך",
                "content": "  שורה\n",
                "scope": "shared",
                "kind": "document",
            }
            key = (await c.post(url, headers=self.auth(), json=item)).json()["id"]
            self.assertEqual(
                (await c.get(url + "?q=שורה", headers=self.auth())).json()[0]["id"], key
            )
            update = {"title": "עדכון", "content": "תוכן חלופי"}
            self.assertEqual(
                (await c.put(url + "/" + key, headers=self.auth(), json=update)).json()[
                    "content"
                ],
                update["content"],
            )
            self.assertEqual(
                (await c.get("/api/projects/lab/export", headers=self.auth())).json()[
                    "documents"
                ][0]["id"],
                key,
            )
            self.assertEqual(
                (
                    await c.post(
                        url + "/" + key + "/delete",
                        headers=self.auth("admin"),
                        json={"confirm_id": "other"},
                    )
                ).status_code,
                409,
            )
            self.assertEqual(
                (
                    await c.post(
                        url + "/" + key + "/delete",
                        headers=self.auth("admin"),
                        json={"confirm_id": key},
                    )
                ).status_code,
                200,
            )

    async def test_application_uses_its_supplied_profile_configuration(self):
        profile = Path(self.directory.name) / "extra.json"
        profile.write_text(
            json.dumps(
                [{"id": "editor", "label": "Editor", "role": "Edit supplied prose"}]
            )
        )
        self.env["WORKBENCH_AGENT_PROFILES"] = str(profile)
        async with self.server() as client:
            agents = (await client.get("/api/agents", headers=self.auth())).json()
            self.assertIn("editor", [agent["id"] for agent in agents])

    async def test_ingress_fails_closed(self):
        async with self.server() as c:
            self.assertEqual(
                (
                    await c.post(
                        "/api/tasks",
                        headers=self.auth(),
                        json={"prompt": "hello", "allow_external": True},
                    )
                ).status_code,
                422,
            )
            self.assertEqual(
                (
                    await c.post(
                        "/api/tasks",
                        headers={**self.auth(), "origin": "https://other.test"},
                        json={"prompt": "hello"},
                    )
                ).status_code,
                403,
            )
            self.assertEqual(
                (
                    await c.post(
                        "/api/tasks", headers=self.auth(), content=b"x" * (400 * 1024)
                    )
                ).status_code,
                413,
            )
            for _ in range(20):
                self.assertEqual((await c.get("/api/session")).status_code, 401)
            self.assertEqual((await c.get("/api/session")).status_code, 429)
            self.assertEqual(
                (await c.get("/api/session", headers=self.auth())).status_code, 200
            )
            with self.assertRaises(RuntimeError), InstanceLock(
                Path(self.directory.name)
            ):
                pass
        with self.assertRaises(ValueError):
            create_app({**self.env, "ADMIN_TOKEN": self.keys["viewer"]})

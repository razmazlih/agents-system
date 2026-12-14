"""Exercise application generation and guarded review through Relay and its actual Unix broker."""

from contextlib import asynccontextmanager
from functools import partial
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from execution.broker import Broker
from models import Gateway
from models.settings import Settings
from scripts.accept_repository_model import action, repository_api, run_events, wait_finished
from tests.browser.application_fixture import SPEC


ROOT = "/api/projects/default"
API = ROOT + "/engineering"
CHAT = ROOT + "/conversations"


class ApplicationWorkflowTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def system(self, responses, *, managed_only=False, repository_catalog=None, gateway=None):
        config = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        config.update(MODEL_PROVIDER="local", MODEL_LOCAL_NAME="fixture-model",
                      MODEL_LOCAL_URL="http://127.0.0.1:11434/v1", MODEL_FALLBACK="",
                      TASK_TOKENS="32000", RELAY_AUTOMATIONS_DISABLED="1")
        observed = []
        def reply(request):
            observed.append(json.loads(json.loads(request.content)["messages"][-1]["content"]))
            spec = responses[len(observed) - 1]
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(spec)}}],
                                             "usage": {"prompt_tokens": 50, "completion_tokens": 300}})
        gateway = gateway or Gateway(Settings.from_env(config), transport=httpx.MockTransport(reply))
        with TemporaryDirectory() as temp, patch("backend.app.Gateway.from_env", return_value=gateway):
            factory = partial(Broker, managed_apps_only=managed_only, repository_catalog=repository_catalog)
            async with repository_api(Path(temp), None, config, broker_factory=factory) as client:
                yield client, observed, {k: {"Authorization": "Bearer " + config[k + "_TOKEN"]}
                                         for k in ("ADMIN", "OPERATOR", "VIEWER")}

    async def submit(self, client, chat, goal):
        job = (await client.post(chat + "/messages", json={"mode": "application", "prompt": goal})).raise_for_status().json()
        run = await wait_finished(client, chat + "/runs/" + job["id"], timeout=15)
        self.assertEqual(run["strategy"], "application")
        return run

    async def test_invalid_design_repair_followup_and_exact_admin_approval(self):
        next_spec = dict(SPEC, fields=[*SPEC["fields"], {"key": "location", "label": "מיקום", "type": "text", "required": False}])
        async with self.system([{"bad": True}, SPEC, dict(SPEC, resource="different_name"), next_spec]) as (client, observed, roles):
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Equipment"})).raise_for_status().json()["id"]
            row = await self.submit(client, chat, "Create the equipment inventory.")
            self.assertEqual(row["status"], "completed", row["error"])
            proposal = row["result"]["application"]
            self.assertTrue(row["result"]["simulated"])
            self.assertEqual(len(proposal["provenance"]), 2)
            self.assertTrue(all(p["simulated"] for p in proposal["provenance"]))
            events = await run_events(client, chat + "/runs/" + row["id"])
            calls = [e["detail"] for e in events if e["kind"] == "model.call"]
            self.assertEqual([(c["transport"], c["simulated"]) for c in calls], [("injected", True)] * 2)
            self.assertEqual(observed[1]["validation_error"], "invalid_spec")
            args = {k: proposal[k] for k in ("base_revision", "candidate_revision")}
            body = {"operation": "application.adopt", "arguments": args}
            self.assertEqual((await client.post(API + "/approval", json=body, headers=roles["OPERATOR"])).status_code, 403)
            self.assertEqual((await client.post(API + "/actions", json=body)).status_code, 403)
            review = (await client.post(API + "/approval", json=body)).raise_for_status().json()
            self.assertEqual(review["review"]["spec"]["resource"], SPEC["resource"])
            body["approval"] = review["approval"]
            adopted = (await client.post(API + "/actions", json=body)).raise_for_status().json()["revision"]
            self.assertEqual(adopted, args["candidate_revision"])
            self.assertEqual((await client.post(API + "/actions", json=body)).status_code, 403)
            self.assertEqual((await client.post(API + "/actions", json={"operation": "application.propose",
                                                                        "arguments": {}})).status_code, 422)
            row = await self.submit(client, chat, "Add an optional equipment location.")
            self.assertEqual(row["status"], "completed", row["error"])
            self.assertEqual(observed[2]["approved_application"], review["review"]["spec"])
            self.assertEqual(observed[3]["validation_error"], "incompatible_migration")
            result = row["result"]["application"]
            self.assertEqual(result["base_revision"], adopted)
            self.assertNotEqual(result["candidate_revision"], adopted)
            detail = (await client.post(API + "/actions", json={"operation": "application.inspect",
                                                                "arguments": {}})).raise_for_status().json()
            self.assertEqual(detail["revision"], adopted)
            self.assertNotIn("credentials", detail)

    def test_broker_intent_recognizes_action_without_executing_advice_or_quoted_examples(self):
        from orchestration.delivery_intent import delivery_intent
        for prompt, expected in (("Create a private inventory tracker", "application"),
                                 ("Build a static website for the workshop", "engineering"),
                                 ("Build a responsive standalone recipe-scaling website", "engineering"),
                                 ("Build a responsive standalone recipe-scaling website plan", None),
                                 ("Build a responsive standalone recipe-scaling website. Don't write any files.", None),
                                 ("Build a website. Do not create any files.", None),
                                 ("Fix the import bug in this repository", "repository"),
                                 ("The label in my repository comes out blank. Please fix the label formatter.", "repository"),
                                 ("התווית בריפו נעלמת. תקן את פונקציית העיצוב.", "repository"),
                                 ("The label in my repository comes out blank. Explain the cause.", None),
                                 ('The label in my repository comes out blank. "Fix the formatter" is an example.', None),
                                 ("The label in my repository comes out blank. Fix it, but do not edit files.", None),
                                 ("תקן את הבדיקה במאגר הקוד הזה", "repository"),
                                 ("Explain how to create a website", None),
                                 ("Create a website plan", None),
                                 ("Build a Node.js script that prints a summary.", "engineering"),
                                 ("צור תוכנית בפייתון שמחשבת את הממוצע.", "engineering"),
                                 ("בנה תכנית עבודה ללימוד Python.", None),
                                 ("Explain how to build a Python program that lists dates.", None),
                                 ("Create a Python program that sorts text. Do not write any files.", None),
                                 ("Build a local demo. Create an index.html file for it.", "engineering"),
                                 ("צור קובץ `index.html` לחנות מקומית.", "engineering"),
                                 ("בנה דמו קטן של חנות חשמל בעברית. צור קובץ index.html", "engineering"),
                                 ("Create index.html but don't create a file.", None),
                                 ("צור קובץ index.html, אבל אל תיצור את הקובץ.", None),
                                 ("בנה דמו חנות בעברית. כתוב דוגמה ל-index.html.", None),
                                 ("Build a local demo. Do not create any files. Create index.html as an example.", None),
                                 ("Give me advice. Create index.html is the request I received.", None),
                                 ('Build a local demo. The note says "Create index.html".', None),
                                 ("Build a local demo. Create ../../index.html.", None),
                                 ("Please summarize: Build a static website", None),
                                 ("Fix the bug in this repo, but do not edit any files", None)):
            self.assertEqual(delivery_intent(prompt).mode, expected or "auto", prompt)
        self.assertTrue(delivery_intent("Add an equipment field").follows_project_work)
        self.assertFalse(delivery_intent("Add 12 and 24").follows_project_work)
        future = "For future reference, show weights in kilograms. Please acknowledge the display rule."
        self.assertTrue(delivery_intent(future).discussion)
        self.assertFalse(delivery_intent(future + " Update the formatter in this repository now.").discussion)
        self.assertFalse(delivery_intent("The formatter is broken. Fix it. " + future).discussion)
        self.assertFalse(delivery_intent("For future reference, show weights in kilograms. "
                                         "Build a simple website now. Please acknowledge the display rule.").discussion)

    async def test_automatic_managed_request_uses_discovered_strategy_and_keeps_adoption_pending(self):
        revised = dict(SPEC, fields=[*SPEC["fields"], {"key": "location", "label": "מיקום", "type": "text", "required": False}])
        without_predecessor = dict(revised, fields=[field for field in revised["fields"] if field["key"] != "location"])
        final = dict(revised, fields=[*revised["fields"], {"key": "note", "label": "הערה", "type": "text", "required": False}])
        async with self.system([revised, without_predecessor, final], managed_only=True) as (client, observed, _):
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Inventory"})).json()["id"]
            job = (await client.post(chat + "/messages", json={"prompt": "בנה לי מערכת ניהול מלאי", "strength": "weak"})).raise_for_status().json()
            run = await wait_finished(client, chat + "/runs/" + job["id"], timeout=15)
            self.assertEqual((run["strategy"], run["status"], run["strength"]), ("application", "completed", "weak"))
            self.assertEqual(len(observed), 1)
            inspected = (await client.post(API + "/actions", json={"operation":"application.inspect","arguments":{}})).json()
            self.assertIsNone(inspected["revision"])
            self.assertEqual(len(inspected["candidates"]), 1)
            more = (await client.post(chat + "/messages", json={"prompt": "Add an equipment field"})).raise_for_status().json()
            followup = await wait_finished(client, chat + "/runs/" + more["id"], timeout=15)
            self.assertEqual((followup["strategy"], followup["status"]), ("application", "completed"))
            self.assertEqual(followup["result"]["completion"]["status"], "review_required")
            self.assertEqual(observed[1]["approved_application"], observed[2]["approved_application"])
            self.assertEqual(observed[2]["validation_error"], "incompatible_migration")
            self.assertNotEqual(followup["result"]["application"]["candidate_revision"],
                                run["result"]["application"]["candidate_revision"])

    async def test_failed_generation_never_stages_or_activates_a_candidate(self):
        async with self.system([{}, {}]) as (client, observed, _):
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Incomplete design"})).json()["id"]
            run = await self.submit(client, chat, "Create a typed equipment application.")
            self.assertEqual(run["status"], "failed")
            self.assertEqual(len(observed), 2)
            result = (await client.post(API + "/actions", json={"operation": "application.inspect", "arguments": {}})).json()
            self.assertIsNone(result["revision"])
            self.assertEqual(result["candidates"], [])
            self.assertEqual(result["status"], "stopped")

    async def test_changed_failure_allows_targeted_repair_on_small_pinned_context(self):
        from tests.test_adaptive_gateway import LIGHT, make_gateway, native

        observed = []
        responses = iter(("[]", '{"bad":true}', json.dumps(SPEC, ensure_ascii=False)))

        def respond(payload):
            observed.append(payload)
            return httpx.Response(200, json=native(payload["model"], next(responses)))

        gateway = make_gateway(respond, pinned_model=LIGHT)
        async with self.system([], gateway=gateway) as (client, _, _):
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Bounded"})).json()["id"]
            run = await self.submit(client, chat, "צור יישום לניהול מלאי הציוד.")
            self.assertEqual(run["status"], "completed", run.get("error"))
            self.assertEqual(run["result"]["completion"]["status"], "review_required")
            self.assertTrue(run["result"]["simulated"])
            self.assertEqual(run["usage"]["calls"], 3)
            self.assertEqual([json.loads(row["messages"][-1]["content"])["validation_error"]
                              for row in observed], [None, "invalid_json", "invalid_spec"])
            self.assertTrue(all(row["model"] == LIGHT and 512 <= row["options"]["num_predict"] < 4096
                                for row in observed))
            self.assertNotIn('"bad":true', str(observed))

    async def test_restricted_broker_advertises_only_supported_engine_before_generation(self):
        async with self.system([SPEC], managed_only=True) as (client, observed, _):
            features = (await client.get("/api/session")).raise_for_status().json()["features"]
            self.assertTrue(features["application"])
            self.assertTrue(all(not features[name] for name in ("engineering", "repository", "development")))
            catalog = (await client.get("/api/extensions")).raise_for_status().json()["execution_strategies"]
            self.assertEqual({s["id"] for s in catalog}, {"task_graph", "conversation_plan", "application"})
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Restricted broker"})).json()["id"]
            for mode in ("engineering", "repository"):
                denied = await client.post(chat + "/messages", json={"prompt": "Inspect this project.", "mode": mode})
                self.assertEqual(denied.status_code, 403)
            with patch("backend.extensions.model_status", return_value={"status": "listed"}):
                job = (await client.post(chat + "/messages", json={"prompt": "What can Relay build?"})).raise_for_status().json()
                capabilities = await wait_finished(client, chat + "/runs/" + job["id"], timeout=5)
            self.assertEqual(capabilities["status"], "completed")
            self.assertEqual({item["id"]: item["status"]
                              for item in capabilities["result"]["capabilities"]["execution"]},
                             {"application": "configured", "engineering": "unsupported", "repository": "unsupported"})
            self.assertEqual(observed, [])
            run = await self.submit(client, chat, "Create an equipment inventory.")
            self.assertEqual(run["status"], "completed", run["error"])

    async def test_goal_chooses_managed_workflow_under_same_project_permissions(self):
        async with self.system([SPEC], managed_only=True) as (client, observed, roles):
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Goals"})).raise_for_status().json()["id"]
            for goal in ("Please build a responsive website for a cafe", "For the cafe, build a responsive website.",
                         "תקן באג במאגר", "במאגר הזה, תקן את הבאג."):
                denied = await client.post(chat + "/messages", json={"prompt": goal})
                self.assertEqual(denied.status_code, 403)
            goal = {"prompt": "לצוות השטח, בנה אפליקציה לניהול ציוד."}
            self.assertEqual((await client.post(chat + "/messages", headers=roles["VIEWER"], json=goal)).status_code, 403)
            self.assertEqual(observed, [])
            job = (await client.post(chat + "/messages", json=goal)).raise_for_status().json()
            run = await wait_finished(client, chat + "/runs/" + job["id"], timeout=15)
            self.assertEqual((run["strategy"], run["status"]), ("application", "completed"))
            self.assertTrue(run["result"]["simulated"])
            self.assertIn("candidate_revision", run["result"]["application"])
            self.assertEqual(len(observed), 1)

    async def test_repair_asks_for_repository_scope_without_inference(self):
        async with self.system([]) as (client, observed, _):
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Choose repository"})).raise_for_status().json()["id"]
            reply = await client.post(chat + "/messages", json={"prompt": "Fix the failing test."})
            self.assertEqual(reply.status_code, 422)
            self.assertEqual(reply.json()["code"], "workspace_required")
            self.assertEqual(reply.json()["execution_route"], "repository")
            self.assertEqual(observed, [])
            self.assertEqual((await client.get(chat)).raise_for_status().json()["runs"], [])

    async def test_auto_repair_uses_a_pin_in_the_selected_project_only(self):
        from tests.browser.repository_fixture import seed_checkout

        with TemporaryDirectory() as temp:
            root = Path(temp)
            commit = seed_checkout(root)
            async with self.system([], repository_catalog=root / "catalog") as (client, _, _):
                async def open_chat(project):
                    await client.post("/api/projects", json={"id": project, "title": project})
                    scope = f"/api/projects/{project}"
                    chat = (await client.post(scope + "/conversations", json={"title": "Repair"})).raise_for_status().json()
                    return f"{scope}/conversations/{chat['id']}"

                own = await open_chat("catalog-demo")
                other = await open_chat("catalog-other")
                prompt = {"prompt": "The test fails in my repository. Please fix the failing test."}
                before = await client.post(own + "/messages", json=prompt)
                self.assertEqual(before.json()["code"], "workspace_required")
                await action(client, "checkout.attach", {"commit": commit, "source": "sample"},
                             approved=True, scope="/api/projects/catalog-demo")
                submitted = await client.post(own + "/messages", json=prompt)
                self.assertEqual(submitted.status_code, 202, submitted.text)
                self.assertEqual(submitted.json()["strategy"], "repository")
                sibling = await client.post(other + "/messages", json=prompt)
                self.assertEqual(sibling.status_code, 422, sibling.text)
                self.assertEqual(sibling.json()["code"], "workspace_required")

    async def test_read_only_auto_checks_can_target_imported_source_without_a_pin(self):
        from scripts.accept_repository_model import seed

        async with self.system([]) as (client, _, _):
            chat = await seed(client)
            submitted = await client.post(chat + "/messages", json={"prompt": "Run the tests without editing files."})
            self.assertEqual(submitted.status_code, 202, submitted.text)
            self.assertEqual(submitted.json()["strategy"], "repository")
            self.assertEqual(submitted.json()["delivery_route"]["intent"], "test")

    def test_explicit_delivery_intent_keeps_discussion_and_overrides_in_chat(self):
        from orchestration.delivery_intent import delivery_mode

        for goal, mode in [
                ("Create a database-backed CRM application", "application"),
                ("Add a field to the existing app", "application"), ("צור לי אתר קטן", "engineering"),
                ("Build an offline website", "engineering"), ("Fix a bug in the repository", "repository"),
                ("Create an application that converts Celsius to Fahrenheit", "auto"),
                ("Create a full-stack application", "engineering"),
                ("How can I build a website?", "auto"), ("Explain this: build an app", "auto"),
                ("The document says: fix a bug in the repository", "auto"), ("Please build a websiteplan", "auto")]:
            self.assertEqual(delivery_mode("auto", goal), mode)
            self.assertEqual(delivery_mode("direct", goal), "direct")

    async def test_generic_app_followup_uses_conversation_source_and_explicit_crm_uses_managed(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy

        context = {"artifact": {"mode": "engineering"}, "recent": []}
        for prompt, expected in (("Add search to the existing app", "engineering"),
                                 ('באותו עמוד, הוסף כותרת תחתונה עם הטקסט "להתראות בשוק ביום חמישי". '
                                  'שמור על הכותרות, התוכן וכיוון העברית הקיימים.', "engineering"),
                                 ("Add a field to the CRM", "application")):
            decision = await select_strategy(ConversationMessage(prompt=prompt), context,
                                             gateway=None, capacity=None, limits=None)
            self.assertEqual((decision.mode, decision.intent), (expected, "edit"), prompt)
        unbound = await select_strategy(
            ConversationMessage(prompt='Add a footer with the text "See you soon".'),
            {"artifact": None, "recent": []}, gateway=None, capacity=None, limits=None,
        )
        self.assertEqual(unbound.blocker, "prior_delivery_unavailable")

    async def test_auto_and_manual_checks_preserve_a_no_edit_instruction(self):
        from backend.schemas import ConversationMessage
        from backend.strategy_routing import select_strategy

        context = {"artifact": {"mode": "engineering"}, "recent": []}
        for mode in ("auto", "engineering", "repository"):
            message = ConversationMessage(prompt="Run the existing tests without editing any files.", mode=mode)
            decision = await select_strategy(message, context, gateway=None, capacity=None, limits=None)
            self.assertEqual((decision.mode, decision.intent), ("engineering" if mode == "auto" else mode, "test"))

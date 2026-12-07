"""Local synthetic scheduler tests exercise the normal admin API with disposable state."""

import asyncio
from contextlib import asynccontextmanager
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.app import create_app
from lab.learning import research
from lab.learning.contracts import LearningError


REVISION = "a" * 40
MODEL = {"name": "fixture:local", "digest": "sha256:" + "1" * 64}
HARDWARE = {
    "cpu_cores": 8,
    "ram_mib": 16384,
    "vram_mib": 0,
    "os": "Linux",
    "arch": "x86_64",
    "device_digest": "2" * 64,
}
ROUTE = "/api/projects/default/learning"


class LocalAPI(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data = self.enterContext(TemporaryDirectory())
        self.keys = {role: secrets.token_urlsafe(32) for role in ("admin", "operator", "viewer")}
        self.env = {
            **{role.upper() + "_TOKEN": key for role, key in self.keys.items()},
            "DATA_DIR": self.data,
            "MODEL_PROVIDER": "mock",
            "TASK_TOKENS": "12000",
            "TASK_TIMEOUT_SECONDS": "60",
        }
        self.enterContext(patch("backend.runtime_policy.clean_revision", return_value=REVISION))
        self.enterContext(patch("lab.learning.host.clean_revision", return_value=REVISION))

    @asynccontextmanager
    async def server(self):
        app = create_app(self.env)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                yield app, client

    def auth(self, role="admin"):
        return {"Authorization": "Bearer " + self.keys[role]}

    def mock_scope(self, service):
        self.enterContext(
            patch.object(
                service.gateway,
                "verify_runtime_model",
                new_callable=AsyncMock,
                return_value=(MODEL["name"], 8192),
            )
        )
        self.enterContext(patch("lab.learning.host.hardware_scope", return_value=HARDWARE))
        service.quiet_seconds = 0
        scope = research.scope(REVISION, HARDWARE, "balanced", MODEL)
        scope["limits"].update(tokens=12000, seconds=60, context_tokens=8192, unit_seconds=60)
        return scope


class SchedulerTests(LocalAPI):
    async def test_disabled_by_default_permissions_and_unavailable_model(self):
        async with self.server() as (app, client):
            self.assertEqual((await client.get(ROUTE)).status_code, 401)
            self.assertEqual((await client.get(ROUTE, headers=self.auth("viewer"))).status_code, 403)
            self.assertEqual((await client.get(ROUTE, headers=self.auth())).json()["status"], "disabled")
            config = {"enabled": True, "daily_tokens": 12000}
            self.assertEqual(
                (await client.patch(ROUTE, json=config, headers=self.auth("operator"))).status_code, 403
            )
            (await client.patch(ROUTE, json=config, headers=self.auth())).raise_for_status()
            service = app.state.learning
            service.quiet_seconds = 0
            await service.tick()
            status = (await client.get(ROUTE, headers=self.auth())).json()
            self.assertEqual(status["reason"], "verified_local_model_required")
            self.assertEqual((status["reserved_tokens"], status["experiments"]), (0, []))

    async def test_foreground_drains_active_case_and_restart_keeps_evidence_and_daily_ceiling(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def delayed(case, *args):
            started.set()
            await release.wait()
            return {
                "id": case.id,
                "answer": "{}",
                "tokens": 10,
                "calls": 1,
                "elapsed_ms": 1,
                "status": "answered",
                "mode": "dynamic",
                "usage": {"measured_tokens": 10, "measured_calls": 1, "uncertain_calls": 0},
            }

        async with self.server() as (app, client):
            service = app.state.learning
            await service.close()  # Drive the production scheduler clock deterministically.
            config = {"enabled": True, "daily_tokens": 24000}
            (await client.patch(ROUTE, json=config, headers=self.auth())).raise_for_status()
            scope = self.mock_scope(service)
            with (
                patch.object(service, "_scope", AsyncMock(return_value=(scope, None))),
                patch("lab.learning.host.model_digest", return_value=MODEL["digest"]),
                patch("lab.learning.solver.solve", side_effect=delayed),
            ):
                case = asyncio.create_task(service.tick())
                try:
                    await asyncio.wait_for(started.wait(), 4)
                    chats = "/api/projects/default/conversations"
                    chat = (
                        (await client.post(chats, json={"title": "chat"}, headers=self.auth()))
                        .raise_for_status()
                        .json()["id"]
                    )
                    chat_url = f"{chats}/{chat}"
                    sent = (
                        (
                            await client.post(
                                chat_url + "/messages", json={"prompt": "Hello"}, headers=self.auth()
                            )
                        )
                        .raise_for_status()
                        .json()["id"]
                    )
                    self.assertEqual(
                        (await client.get(f"{chat_url}/runs/{sent}", headers=self.auth())).json()["status"],
                        "queued",
                    )
                    foreground = (
                        await client.post(
                            "/api/tasks",
                            json={"prompt": "Summarise the schedule"},
                            headers=self.auth("operator"),
                        )
                    ).json()["id"]
                    queued = (await client.get("/api/tasks/" + foreground, headers=self.auth())).json()
                    self.assertEqual(queued["status"], "queued")
                    self.assertEqual(
                        (await client.get(ROUTE, headers=self.auth())).json()["reason"], "finishing_unit"
                    )
                    await service.tick()
                    self.assertEqual(service.state.settings("default")["reserved_tokens"], 12000)
                    held = (
                        (await client.patch(ROUTE, json={**config, "enabled": False}, headers=self.auth()))
                        .raise_for_status()
                        .json()
                    )
                    self.assertEqual((held["enabled"], held["reason"]), (False, "finishing_unit"))
                finally:
                    release.set()
                    await case
                progress = service.status("default")["experiments"][0]
                self.assertEqual(progress["completed_steps"], 1)
                async with asyncio.timeout(5):
                    while (await client.get(f"{chat_url}/runs/{sent}", headers=self.auth())).json()[
                        "status"
                    ] in {"queued", "running"}:
                        await asyncio.sleep(0.01)
                self.assertEqual(
                    (await client.get(f"{chat_url}/runs/{sent}", headers=self.auth())).json()["status"],
                    "completed",
                )
                await service.tick()
                self.assertEqual(service.state.settings("default")["reserved_tokens"], 12000)
                (await client.patch(ROUTE, json=config, headers=self.auth())).raise_for_status()
        async with self.server() as (app, client):
            service = app.state.learning
            await service.close()
            self.assertEqual(service.status("default")["experiments"][0]["id"], progress["id"])
            scope = self.mock_scope(service)

            async def continuation(case, *args):
                return {
                    "id": case.id,
                    "answer": "{}",
                    "tokens": 10,
                    "calls": 1,
                    "elapsed_ms": 2,
                    "status": "answered",
                    "mode": "model",
                    "usage": {"measured_tokens": 10, "measured_calls": 1, "uncertain_calls": 0},
                }

            with (
                patch.object(service, "_scope", AsyncMock(return_value=(scope, None))),
                patch("lab.learning.host.model_digest", return_value=MODEL["digest"]),
                patch("lab.learning.solver.solve", side_effect=continuation),
            ):
                await service.tick()
                await service.tick()
            status = service.status("default")
            self.assertEqual(
                (
                    len(status["experiments"]),
                    status["experiments"][0]["completed_steps"],
                    status["reserved_tokens"],
                ),
                (1, 2, 24000),
            )
            self.assertEqual(status["reason"], "daily_budget")
            self.assertEqual(status["experiments"][0]["metrics"]["diagnostic"]["paired"], 1)

    async def test_opted_in_repair_checkpoints_the_broker_observation_through_admin_api(self):
        import json
        import os
        from unittest.mock import Mock

        from execution.sandbox import SandboxResult
        from lab.dynamic.cohort import canonical
        from lab.learning.artifacts import repair_image
        from tests.test_learning_artifacts import FIXED, IMAGE, serving

        # The synthetic solver submits one file. The fixture adapter independently
        # simulates the fixed driver output for each held-out input on the wire.
        async def solve(case, *_):
            path, = case.inputs["editable_files"]
            return {"id": case.id, "answer": canonical({"files": {path: FIXED}}),
                    "tokens": 10, "calls": 1, "elapsed_ms": 2, "status": "answered", "mode": "dynamic",
                    "usage": {"measured_tokens": 10, "measured_calls": 1, "uncertain_calls": 0}}

        def observe(files, command, **limits):
            self.assertEqual(command, ("python", "solution.py"))
            orders = json.loads(files["task-input.json"])["orders"]
            values = [(order["end"] - order["start"]) % 1440 for order in orders]
            return SandboxResult(0, canonical({"values": values}), "", {}, 1)

        self.enterContext(patch.dict(os.environ, RELAY_LEARNING_ARTIFACT_IMAGE=IMAGE))
        sandbox = Mock(image=IMAGE, profile="python")
        sandbox.run.side_effect = observe
        async with serving(sandbox) as broker:
            self.env["RELAY_EXECUTION_SOCKET"] = broker.socket
            async with self.server() as (app, client):
                service = app.state.learning
                await service.close()
                response = await client.patch(ROUTE, headers=self.auth(), json={"enabled": True, "daily_tokens": 12000})
                response.raise_for_status()
                scope = self.mock_scope(service)
                scope["repair_image"] = await repair_image(service.broker, "default")
                self.assertEqual(scope["repair_image"], IMAGE)
                with (
                    patch.object(service, "_scope", AsyncMock(return_value=(scope, None))),
                    patch("lab.learning.host.model_digest", return_value=MODEL["digest"]),
                    patch("lab.learning.solver.solve", side_effect=solve),
                ):
                    await service.tick()
                study, = (await client.get(ROUTE, headers=self.auth())).raise_for_status().json()["experiments"]
                self.assertEqual(study["completed_steps"], 1)
                receipt, = service.state.receipts(study["id"])
                score, = receipt["result"]["scores"]
                self.assertTrue(score["passed"])
                self.assertEqual((score["family"], score["artifact"]["image"]), (12, IMAGE))
                self.assertEqual(sandbox.run.call_count, 2)

    async def test_uncertain_dispatch_remains_charged_and_retry_is_bounded(self):
        async with self.server() as (app, client):
            service = app.state.learning
            await service.close()
            (
                await client.patch(ROUTE, json={"enabled": True, "daily_tokens": 48000}, headers=self.auth())
            ).raise_for_status()
            scope = self.mock_scope(service)
            with (
                patch.object(service, "_scope", AsyncMock(return_value=(scope, None))),
                patch.object(service, "_unit", AsyncMock(side_effect=LearningError("identity_changed"))),
            ):
                for _ in range(2):
                    with self.assertRaisesRegex(LearningError, "identity_changed"):
                        await service.tick()
                await service.tick()
                self.assertEqual(service.status("default")["reserved_tokens"], 24000)
                self.assertEqual(service.status("default")["experiments"][0]["state"], "inconclusive")
                self.assertEqual(
                    len(service.state.receipts(service.status("default")["experiments"][0]["id"])), 0
                )

    async def test_shutdown_cancels_solver_joins_cleanup_and_retains_charge_for_restart(self):
        entered, cleaned = asyncio.Event(), asyncio.Event()

        async def outstanding(*args):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0)
                cleaned.set()

        async with self.server() as (app, client):
            service = app.state.learning
            scope = self.mock_scope(service)
            with (
                patch.object(service, "_scope", AsyncMock(return_value=(scope, None))),
                patch("lab.learning.solver.solve", side_effect=outstanding),
            ):
                (
                    await client.patch(
                        ROUTE, json={"enabled": True, "daily_tokens": 24000}, headers=self.auth()
                    )
                ).raise_for_status()
                await asyncio.wait_for(entered.wait(), 3)
                await asyncio.wait_for(service.close(), 3)
            self.assertTrue(cleaned.is_set())
            status = service.status("default")
            exp = status["experiments"][0]
            self.assertEqual((exp["completed_steps"], status["reserved_tokens"]), (0, 12000))
        async with self.server() as (app, client):
            service = app.state.learning
            await service.close()
            scope = self.mock_scope(service)
            with (
                patch.object(service, "_scope", AsyncMock(return_value=(scope, None))),
                patch.object(service, "_unit", AsyncMock(side_effect=LearningError("identity_changed"))),
            ):
                with self.assertRaisesRegex(LearningError, "identity_changed"):
                    await service.tick()
            self.assertEqual(service.status("default")["reserved_tokens"], 24000)
            self.assertEqual(service.status("default")["experiments"][0]["id"], exp["id"])

    async def test_waiting_sqlite_writer_leaves_health_and_event_loop_responsive(self):
        import sqlite3
        from pathlib import Path
        async with self.server() as (app, client):
            service = app.state.learning
            writer = sqlite3.connect(Path(self.data) / "workbench.sqlite3")
            self.addCleanup(writer.close)
            writer.execute('BEGIN IMMEDIATE')
            entered = asyncio.Event()
            loop = asyncio.get_running_loop()
            configure = service.state.configure

            def waiting(*args):
                loop.call_soon_threadsafe(entered.set)
                return configure(*args)

            with patch.object(service.state, "configure", side_effect=waiting):
                request = asyncio.create_task(client.patch(ROUTE, json={"enabled":True,"daily_tokens":5000}, headers=self.auth()))
                try:
                    await asyncio.wait_for(entered.wait(), 2)
                    response = await asyncio.wait_for(client.get('/healthz'), 1)
                    self.assertEqual(response.json(), {"status":"ok"})
                    self.assertFalse(request.done())
                finally:
                    writer.rollback()
                    response = await request
                self.assertEqual(response.status_code, 200, response.text)

import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.compose_readiness import model_status
from models import Gateway
from models.settings import Settings
from scripts.compose_setup import configure
from scripts.config import ROOT, ROLES, initialize, read_env


class ComposeSetupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / ".env.example").write_text((ROOT / ".env.example").read_text())

    def test_profiles_preserve_existing_keys_and_choice(self):
        initialize(self.root)
        old = read_env(self.root / ".env")
        configure(self.root, "cpu", "fixture:2")
        configure(self.root, "cpu", None)
        saved = read_env(self.root / ".env")
        self.assertEqual([old[key] for key in ROLES], [saved[key] for key in ROLES])
        self.assertEqual(saved["MODEL_LOCAL_NAME"], "fixture:2")
        self.assertEqual(saved["COMPOSE_PROFILES"], "cpu")
        self.assertEqual(saved["MODEL_FALLBACK"], "")
        self.assertNotIn("RELAY_SHARED_CLUSTER_ID", saved)
        self.assertEqual((self.root / ".env").stat().st_mode & 0o777, 0o600)

    def test_invalid_config_does_not_replace_profile(self):
        initialize(self.root)
        original = (self.root / ".env").read_bytes()
        with self.assertRaisesRegex(ValueError, "exact installed model"):
            configure(self.root, "cpu", None)
        self.assertEqual((self.root / ".env").read_bytes(), original)

    def test_native_shared_settings_are_not_forwarded_by_compose(self):
        from scripts.config import update_env
        initialize(self.root)
        private_env = self.root / ".env"
        update_env(private_env, {"RELAY_SHARED_URL": "https://test.invalid", "RELAY_SHARED_CLUSTER_ID": "c" * 32})
        configure(self.root, "cpu", "fixture")
        self.assertEqual(read_env(private_env)["RELAY_SHARED_URL"], "https://test.invalid")
        compose = (ROOT / "compose.yaml").read_text()
        for name in ("RELAY_SHARED_", "DATABASE_URL", "DOCKER_HOST", "docker.sock"):
            self.assertNotIn(name, compose)

    def test_docker_desktop_local_provider_is_exact(self):
        configure(self.root, "mac", "fixture")
        saved = read_env(self.root / ".env")
        self.assertEqual(saved["COMPOSE_PROFILES"], "")
        self.assertEqual(saved["COMPOSE_MODEL_URL"], "http://host.docker.internal:11434/v1")
        for url in ("http://host.docker.internal:80/v1", "http://example.invalid:11434/v1"):
            with self.assertRaises(ValueError):
                Settings.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_SERVICE": "docker-desktop",
                                   "MODEL_LOCAL_URL": url})


class ComposeBrowserAccessTests(unittest.TestCase):
    def test_tls_broker_is_restricted_to_local_compose_without_unix_socket(self):
        keys = {role: secrets.token_urlsafe(32) for role in ROLES}
        for settings in ({}, {"RELAY_COMPOSE": "1", "MODEL_PROVIDER": "mock"}, {
            "RELAY_COMPOSE": "1", "MODEL_PROVIDER": "local",
            "RELAY_EXECUTION_SOCKET": "/private/relay/broker.sock",
        }):
            with self.subTest(settings=settings), self.assertRaisesRegex(ValueError, "local-only Compose"):
                create_app({**keys, **settings, "RELAY_COMPOSE_BROKER_TLS_DIR": "/client"})

    def test_component_readiness_probes_the_configured_broker(self):
        keys = {role: secrets.token_urlsafe(32) for role in ROLES}
        with TemporaryDirectory() as data, patch("backend.app.BrokerClient.for_compose") as factory:
            strategies = AsyncMock(side_effect=[{"engineering"}, set()])
            factory.return_value.strategies = strategies
            app = create_app({**keys, "DATA_DIR": data, "MODEL_PROVIDER": "local",
                              "RELAY_COMPOSE": "1", "RELAY_COMPOSE_BROKER_TLS_DIR": "/client"})
            with TestClient(app, headers={"Authorization": "Bearer " + keys["VIEWER_TOKEN"]}) as client:
                self.assertEqual(client.get("/api/readiness").status_code, 200)
                strategies.assert_not_awaited()
                for expected in ("available", "unavailable"):
                    with patch("backend.app.model_status", return_value={"status": "listed"}):
                        response = client.get("/api/readiness", params={"components": "true"})
                    self.assertEqual(response.json()["compose"]["isolated_execution"], expected)

    def test_direct_browser_session_and_key_requirement(self):
        origin = "http://127.0.0.1:18780"
        headers = {"Sec-Fetch-Site": "same-origin", "X-Relay-Local": "1"}
        keys = {role: secrets.token_urlsafe(32) for role in ROLES}
        for setting, expected in (("0", 200), ("1", 401)):
            with self.subTest(require_key=setting), TemporaryDirectory() as data:
                app = create_app({**keys, "DATA_DIR": data, "MODEL_PROVIDER": "mock",
                                  "RELAY_COMPOSE": "1", "RELAY_COMPOSE_PORT": "18780",
                                  "RELAY_COMPOSE_REQUIRE_KEY": setting})
                with TestClient(app, base_url=origin, client=("172.19.0.1", 54321)) as client:
                    config = client.get("/login-key-limit.js").text
                    self.assertEqual("localAccess = true" in config, setting == "0")
                    session = client.get("/api/session", headers=headers)
                    self.assertEqual(session.status_code, expected)
                    if setting == "0":
                        self.assertEqual(session.json()["role"], "operator")
                        for extra in ({"Host": "relay.example"}, {"X-Forwarded-Host": "relay.example"},
                                      {"Sec-Fetch-Site": "cross-site"}, {"Origin": "https://relay.example"}):
                            self.assertEqual(client.get("/api/session", headers={**headers, **extra}).status_code, 403)
                        self.assertEqual(client.get("/api/lab/dashboard", headers=headers).status_code, 403)
                    self.assertEqual(client.get("/api/session").status_code, 401)
                    admin = client.get("/api/session", headers={"Authorization": "Bearer " + keys["ADMIN_TOKEN"]})
                    self.assertEqual(admin.json()["role"], "admin")


class ComposeReadinessTests(unittest.IsolatedAsyncioTestCase):
    async def test_catalog_is_read_only_and_not_inference(self):
        settings = Settings.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture"})
        for listing, expected in [([{"id": "fixture:latest"}], "listed"), ([{"id": "other"}], "missing")]:
            def respond(request):
                self.assertEqual((request.method, request.url.path), ("GET", "/v1/models"))
                self.assertNotIn("authorization", request.headers)
                return httpx.Response(200, stream=httpx.ByteStream(httpx.Response(200, json={"data": listing}).content))

            self.assertEqual(await model_status(settings, httpx.MockTransport(respond)),
                             {"status": expected, "name": "fixture"})

    async def test_does_not_follow_redirect_or_call_fallback(self):
        settings = Settings.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture"})
        def respond(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            return httpx.Response(302, headers={"Location": "https://fixture.invalid"})
        self.assertEqual((await model_status(settings, httpx.MockTransport(respond)))["status"], "unreachable")
        with self.assertRaisesRegex(ValueError, "fallback"):
            Settings.from_env({"MODEL_PROVIDER": "local", "MODEL_FALLBACK": "mock"})

    async def test_local_ollama_pick_is_persisted_and_used_by_chat(self):
        with TemporaryDirectory() as data:
            env = {role: secrets.token_urlsafe(32) for role in ROLES}
            env.update(
                DATA_DIR=data, RELAY_COMPOSE="1",
                MODEL_PROVIDER="local", MODEL_LOCAL_SERVICE="docker-desktop",
                MODEL_LOCAL_URL="http://host.docker.internal:11434/v1", MODEL_LOCAL_NAME="fixture-a:latest",
            )
            calls = []

            def respond(request):
                self.assertEqual(request.url.host, "host.docker.internal")
                if request.url.path == "/api/tags":
                    return httpx.Response(200, json={"models": [
                        {"name": "fixture-a:latest", "size": 1024, "capabilities": ["completion"]},
                        {"name": "fixture-b:latest", "size": 1024, "capabilities": ["completion"]},
                        {"name": "embed:latest", "size": 1024, "capabilities": ["embedding"]},
                        {"name": "remote:latest", "size": 1024, "remote_host": "fixture.invalid"},
                    ]})
                if request.url.path == "/api/ps":
                    return httpx.Response(200, json={"models": []})
                self.assertEqual(request.url.path, "/v1/chat/completions")
                calls.append(json.loads(request.content)["model"])
                return httpx.Response(200, json={
                    "choices": [{"message": {"content": "Africa"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 1},
                })

            gateway = Gateway.from_env(env, transport=httpx.MockTransport(respond), selection_path=data)
            with patch("backend.app.Gateway.from_env", return_value=gateway):
                app = create_app(env)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                             headers={"Authorization": "Bearer " + env["OPERATOR_TOKEN"]}) as client:
                    first = (await client.get("/api/session")).json()["models"]["ollama"]
                    self.assertEqual(first["installed"], ["fixture-a:latest", "fixture-b:latest"])
                    self.assertEqual(first["selected_model"], "fixture-a:latest")
                    for name in ("remote:latest", "embed:latest", "missing:latest"):
                        response = await client.put("/api/local-models", json={"model": name})
                        self.assertEqual(response.status_code, 422)
                    choice = await client.put("/api/local-models", json={"model": "fixture-b:latest"})
                    self.assertEqual(choice.status_code, 200, choice.text)
                    self.assertEqual(Gateway.from_env(env, selection_path=data).selected_model, "fixture-b:latest")
                    base = "/api/projects/default/conversations"
                    conversation = await client.post(base, json={"title": "Model selection"})
                    self.assertEqual(conversation.status_code, 201, conversation.text)
                    path = f"{base}/{conversation.json()['id']}"
                    accepted = await client.post(path + "/messages", json={
                        "mode": "direct", "prompt": "Which continent is Kenya in?"
                    })
                    self.assertEqual(accepted.status_code, 202, accepted.text)
                    run = path + "/runs/" + accepted.json()["id"]
                    await client.get(run + "/stream")
                    self.assertEqual((await client.get(run)).json()["status"], "completed")
                    self.assertEqual(calls, ["fixture-b:latest"])

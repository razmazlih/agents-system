from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
import secrets
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.compose_readiness import model_status
from models import Gateway
from models.settings import Settings
from scripts.compose_setup import configure, main
from scripts.config import ROOT, ROLES, initialize, read_env, update_env


class ComposeSetupTests(unittest.TestCase):
    def test_desktop_telemetry_requires_a_trusted_ollama_scope_and_an_explicit_flag(self):
        for bad in ({}, {"RELAY_COMPOSE": "1", "MODEL_LOCAL_SERVICE": "ollama",
                         "MODEL_LOCAL_URL": "http://ollama:11434/v1"}):
            with self.assertRaisesRegex(ValueError, "Desktop telemetry"):
                Settings.from_env(bad | {"RELAY_DESKTOP_TELEMETRY": "1"})
        desktop = {"RELAY_COMPOSE": "1", "MODEL_LOCAL_SERVICE": "docker-desktop",
                   "MODEL_LOCAL_URL": "http://host.docker.internal:11434/v1", "MODEL_CONTEXT_TOKENS": "16384"}
        with self.assertRaisesRegex(ValueError, "Desktop telemetry"):
            Settings.from_env(desktop | {"RELAY_DESKTOP_TELEMETRY": "true"})
        legacy = Settings.from_env(desktop)
        self.assertFalse(legacy.desktop_telemetry)
        self.assertEqual(legacy.hardware_policy.context_limit, 4096)
        capped = Settings.from_env(desktop | {"RELAY_DESKTOP_TELEMETRY": "1",
                                              "COMPOSE_OLLAMA_HOST_MEMORY_MIB": "8192"})
        self.assertEqual((capped.inference_memory_mib, capped.hardware_policy.context_limit), (8192, 4096))

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / ".env.example").write_text((ROOT / ".env.example").read_text())

    def test_native_ollama_setup_preserves_keys_and_leaves_managed_models_disabled(self):
        initialize(self.root)
        old = read_env(self.root / ".env")
        update_env(self.root / ".env", {"COMPOSE_PROFILES": "vllm", "VLLM_SERVED_MODEL_NAME": "fixture:2"})
        configure(self.root)
        saved = read_env(self.root / ".env")
        self.assertEqual([old[key] for key in ROLES], [saved[key] for key in ROLES])
        self.assertEqual(saved["MODEL_LOCAL_NAME"], "")
        self.assertEqual(saved["COMPOSE_PROFILES"], "")
        self.assertEqual(saved["COMPOSE_OLLAMA_EXECUTION"], "")
        self.assertEqual(saved["VLLM_SERVED_MODEL_NAME"], "fixture:2")
        self.assertEqual(saved["MODEL_FALLBACK"], "")
        self.assertNotIn("RELAY_SHARED_CLUSTER_ID", saved)
        self.assertEqual((self.root / ".env").stat().st_mode & 0o777, 0o600)

    def test_removed_profile_arguments_are_rejected_by_the_cli(self):
        for args in (("cpu",), ("gpu",), ("vllm", "--model", "fixture:2")):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, "-m", "scripts.compose_setup", *args], cwd=ROOT,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("unrecognized arguments", result.stderr)

    def test_setup_rejects_unsupported_hosts_before_writing_configuration(self):
        with (patch("sys.argv", ["compose_setup"]),
              patch("scripts.compose_setup.platform.system", return_value="Linux"),
              patch("scripts.compose_setup.ROOT", self.root),
              redirect_stderr(StringIO()) as stderr,
              self.assertRaises(SystemExit) as stopped):
            main()
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("macOS on Apple Silicon", stderr.getvalue())
        self.assertFalse((self.root / ".env").exists())

    def test_native_shared_settings_are_not_forwarded_by_compose(self):
        initialize(self.root)
        private_env = self.root / ".env"
        update_env(private_env, {"RELAY_SHARED_URL": "https://test.invalid", "RELAY_SHARED_CLUSTER_ID": "c" * 32})
        configure(self.root)
        self.assertEqual(read_env(private_env)["RELAY_SHARED_URL"], "https://test.invalid")
        compose = (ROOT / "compose.yaml").read_text()
        for name in ("RELAY_SHARED_", "DATABASE_URL", "DOCKER_HOST", "docker.sock"):
            self.assertNotIn(name, compose)

    def test_docker_desktop_local_provider_is_exact(self):
        configure(self.root)
        saved = read_env(self.root / ".env")
        self.assertEqual(saved["COMPOSE_PROFILES"], "")
        self.assertEqual(saved["COMPOSE_MODEL_URL"], "http://host.docker.internal:11434/v1")
        for url in ("http://host.docker.internal:80/v1", "http://example.invalid:11434/v1"):
            with self.assertRaises(ValueError):
                Settings.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_SERVICE": "docker-desktop",
                                   "MODEL_LOCAL_URL": url})


class ComposeBrowserAccessTests(unittest.TestCase):
    def test_compose_session_does_not_infer_an_image_revision_from_a_checkout_or_environment(self):
        keys = {role: secrets.token_urlsafe(32) for role in ROLES}
        with TemporaryDirectory() as data, patch("backend.app.source_checkout", return_value={"commit": "a" * 40}) as git:
            app = create_app({**keys, "DATA_DIR": data, "MODEL_PROVIDER": "mock", "RELAY_COMPOSE": "1",
                              "GIT_COMMIT": "b" * 40, "RELAY_BUILD_SHA256": "e" * 64})
            with TestClient(app) as client:
                response = client.get("/api/session", headers={"Authorization": "Bearer " + keys["OPERATOR_TOKEN"]})
                build = response.raise_for_status().json()["report_build"]
                self.assertEqual(build, {"version": app.version, "bundle_state": "unknown"})
                git.assert_not_called()

    def test_compose_session_identifies_the_complete_installed_bundle_only_for_operators(self):
        from backend.build_info import BUNDLE_STAMP, bundle_sha256

        keys = {role: secrets.token_urlsafe(32) for role in ROLES}
        with TemporaryDirectory() as data:
            root = Path(data) / "app"
            for path in ("frontend/index.html", "backend/app.py", "memory/schema.sql"):
                (root / path).parent.mkdir(parents=True)
                (root / path).write_text("original contents")
            digest = bundle_sha256(root)
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
            stamp = root / BUNDLE_STAMP
            stamp.write_text(digest + "\n")
            stamp.chmod(0o444)

            def session():
                with patch("backend.app.ROOT", root):
                    app = create_app({**keys, "DATA_DIR": str(Path(data) / "state"),
                                      "MODEL_PROVIDER": "mock", "RELAY_COMPOSE": "1"})
                    with TestClient(app) as client:
                        self.assertEqual(client.get("/healthz").json(), {"status": "ok"})
                        self.assertEqual(client.get("/api/session").status_code, 401)
                        builds = {k: client.get("/api/session", headers={"Authorization": "Bearer " + v})
                                  .raise_for_status().json()["report_build"] for k, v in keys.items()}
                        self.assertEqual(builds["VIEWER_TOKEN"], {"version": app.version})
                        self.assertEqual(builds["OPERATOR_TOKEN"], builds["ADMIN_TOKEN"])
                        return builds["ADMIN_TOKEN"]

            original = session()
            self.assertEqual(original, {"version": "0.1.0", "bundle_state": "matched", "bundle_sha256": digest})
            (root / "backend/app.py").touch()
            self.assertEqual(session(), original)
            (root / "memory/schema.sql").write_text("modified contents")
            self.assertEqual(session(), {"version": "0.1.0", "bundle_state": "mismatch"})
            stamp.unlink()
            stamp.symlink_to(root / "backend/app.py")
            self.assertEqual(session(), {"version": "0.1.0", "bundle_state": "unknown"})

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
                    with patch("backend.app.local_model_status", return_value={"status": "listed"}):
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
    async def test_desktop_telemetry_unlocks_the_wire_context_and_expires_before_the_next_call(self):
        from models import RunBudget
        from models.routing import RouteRequest

        env = {role: secrets.token_urlsafe(32) for role in ROLES}
        env.update(RELAY_COMPOSE="1", MODEL_LOCAL_SERVICE="docker-desktop",
                   MODEL_LOCAL_URL="http://host.docker.internal:11434/v1", MODEL_CONTEXT_TOKENS="16384",
                   RELAY_DESKTOP_TELEMETRY="1", RELAY_COMPOSE_BROKER_TLS_DIR="/client")
        sent = []
        large, small = "fixture:large", "fixture:small"

        def respond(request):
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [
                    {"name": name, "size": mib * 1024**2, "capabilities": ["completion"]}
                    for name, mib in ((large, 19400), (small, 3200))
                ]})
            if request.url.path == "/api/ps":
                return httpx.Response(200, json={"models": []})
            self.assertEqual(request.url.path, "/api/chat")
            payload = json.loads(request.content)
            sent.append((payload["model"], payload["options"]["num_ctx"]))
            return httpx.Response(200, json={"model": payload["model"], "message": {"content": "ok"},
                                            "done": True, "done_reason": "stop",
                                            "prompt_eval_count": 3, "eval_count": 1})

        with TemporaryDirectory() as data, patch("backend.app.BrokerClient.for_compose") as factory:
            env["DATA_DIR"] = data
            age_ms = 0
            hardware = {"version": "mac_unified_v1", "total_mib": 65536, "available_mib": 38000,
                        "cores": 16, "power": "ac",
                        "thermal": "nominal", "pressure": "normal", "swapout_mib": 0}
            factory.return_value.desktop_resources = AsyncMock(
                side_effect=lambda: hardware | {"sampled_at_ms": time.time_ns() // 1_000_000 - age_ms})
            factory.return_value.strategies = AsyncMock(return_value={"engineering"})
            gateway = Gateway.from_env(env, transport=httpx.MockTransport(respond), selection_path=data)
            with patch("backend.app.Gateway.from_env", return_value=gateway):
                app = create_app(env)
            async with app.router.lifespan_context(app):
                headers = {"Authorization": "Bearer " + env["OPERATOR_TOKEN"]}
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                             headers=headers) as client:
                    async def available():
                        models = (await client.get("/api/session")).json()["models"]
                        return set(models["ollama"]["available"]), models["hardware"]["context_limit"]

                    async def generate(model):
                        with gateway.pin_runtime_model(model):
                            await gateway.generate(agent="manager", system="Synthetic", prompt="Fixture",
                                                   budget=RunBudget(), requirements=RouteRequest("conversation"))

                    self.assertEqual(await available(), ({large, small}, 16384))
                    await generate(large)
                    # A slow preceding generation expires the sample. Prompt
                    # shaping must see fresh headroom *before* discarding source.
                    from agents import AgentRegistry
                    from orchestration.engineering import EngineeringRun, EngineeringPlan

                    gateway.resources._desktop._valid_until = time.monotonic() - 1
                    build = EngineeringRun(None, gateway, AgentRegistry.load())
                    goal = "Preserve the source and update its label"
                    sources = [{"path": "main.py", "content": "# " + "x" * 5000}]
                    design = {"single_file": True, "cli": {"entry": "main.py"}}
                    self.assertEqual(gateway.resources.context_limit, 4096)
                    with patch.object(build, "_model", new_callable=AsyncMock) as proposal:
                        await build._implementation(EngineeringPlan().nodes[1], goal, design,
                                                    {"files": [], "wheels": []}, RunBudget(max_tokens=20000),
                                                    lambda *a: None, sources=sources)
                        data = proposal.await_args.args[2]
                        self.assertEqual(gateway.resources.context_limit, 16384)
                        self.assertEqual(data["existing_source"], sources)
                        self.assertEqual(data["requirements"], goal)
                        self.assertEqual(len(sent), 1)
                    # 768 MiB for KV at 128 MiB per 1024 tokens. The smaller
                    # model still fits the entire configured window.
                    hardware["available_mib"] = 8192 + 19400 + 256 + 768
                    await generate(large)
                    await generate(small)
                    age_ms = 10000
                    self.assertEqual(await available(), ({small}, 4096))
                    # No fallback can silently drop the required evidence or minimum output.
                    from models import ProviderUnavailable
                    with self.assertRaises(ProviderUnavailable) as blocked:
                        await gateway.generate(agent="manager", system=goal, prompt=json.dumps(data),
                                               budget=RunBudget(max_tokens=20000), min_output_tokens=512,
                                               max_output_tokens=1024, requirements=RouteRequest("conversation"))
                    self.assertEqual(blocked.exception.reason, "local_context")
                    self.assertEqual(len(sent), 3)
                    await generate(small)
                    self.assertEqual(sent, [(large, 16384), (large, 6144), (small, 16384), (small, 4096)])
                    self.assertGreaterEqual(factory.return_value.desktop_resources.await_count, 4)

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

    async def test_vllm_inventory_identifies_the_served_model_limit(self):
        settings = Settings.from_env({"RELAY_COMPOSE": "1", "MODEL_LOCAL_SERVICE": "vllm",
                                      "MODEL_LOCAL_URL": "http://vllm:8000/v1", "MODEL_LOCAL_NAME": "served"})

        def respond(request):
            self.assertEqual((request.method, request.url.path), ("GET", "/v1/models"))
            return httpx.Response(200, stream=httpx.ByteStream(b'{"data":[{"id":"served"}]}'))

        result = await model_status(settings, httpx.MockTransport(respond), include_inventory=True)
        self.assertEqual(result["limitation"], "engine_single_model")
        self.assertEqual(result["selection_mode"], "fixed_engine")
        self.assertEqual(result["available"], ["served"])
        self.assertFalse(result["inference_verified"])

    async def test_compose_ollama_is_automatic_through_dispatch_and_restart(self):
        await self._compose_chat("direct")

    async def test_auto_chat_distinguishes_unreachable_compose_service_from_desktop_ollama(self):
        for offline in (True, False):
            with self.subTest(offline=offline):
                await self._compose_chat("auto", offline=offline)

    async def _compose_chat(self, mode, *, offline=False):
        with TemporaryDirectory() as data:
            env = {role: secrets.token_urlsafe(32) for role in ROLES}
            env.update(
                DATA_DIR=data, RELAY_COMPOSE="1",
                MODEL_PROVIDER="local", MODEL_LOCAL_SERVICE="docker-desktop",
                MODEL_LOCAL_URL="http://host.docker.internal:11434/v1", MODEL_LOCAL_NAME="fixture-a:latest",
            )
            if offline:
                env.update(MODEL_LOCAL_SERVICE="ollama", MODEL_LOCAL_URL="http://ollama:11434/v1")
            old_preference = Path(data) / "selected-ollama-model"
            old_preference.write_text("fixture-a:latest\n")
            old_preference.chmod(0o600)
            calls = []

            def respond(request):
                if offline:
                    self.assertEqual(request.url.host, "ollama")
                    raise httpx.ConnectError("name resolution failed", request=request)
                self.assertEqual(request.url.host, "host.docker.internal")
                if request.url.path == "/api/tags":
                    return httpx.Response(200, json={"models": [
                        {"name": "fixture-a:latest", "size": 1024, "capabilities": ["embedding"]},
                        {"name": "fixture-b:latest", "size": 1024, "capabilities": ["completion"]},
                        {"name": "embed:latest", "size": 1024, "capabilities": ["embedding"]},
                        {"name": "remote:latest", "size": 1024, "remote_host": "fixture.invalid"},
                    ]})
                if request.url.path == "/api/ps":
                    return httpx.Response(200, json={"models": []})
                if request.url.path == "/api/show":
                    return httpx.Response(200, json={"capabilities": ["completion"]})
                self.assertEqual(request.url.path, "/api/chat")
                calls.append(json.loads(request.content)["model"])
                return httpx.Response(200, json={
                    "model": "fixture-b:latest", "message": {"content": "Africa"}, "done": True,
                    "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 1,
                })

            gateway = Gateway.from_env(env, transport=httpx.MockTransport(respond), selection_path=data)
            with patch("backend.app.Gateway.from_env", return_value=gateway):
                app = create_app(env)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                             headers={"Authorization": "Bearer " + env["OPERATOR_TOKEN"]}) as client:
                    if not offline:
                        first = (await client.get("/api/session")).json()["models"]["ollama"]
                        self.assertEqual(first["available"], ["fixture-b:latest"])
                        self.assertEqual(first["selection_mode"], "auto")
                        self.assertIsNone(first.get("selected_model"))
                        self.assertEqual((await client.get("/api/local-models")).json()["selection_mode"], "auto")
                        choice = await client.put("/api/local-models", json={"model": "fixture-a:latest"})
                        self.assertEqual(choice.status_code, 405)
                    base = "/api/projects/default/conversations"
                    conversation = await client.post(base, json={"title": "Model selection"})
                    self.assertEqual(conversation.status_code, 201, conversation.text)
                    path = f"{base}/{conversation.json()['id']}"
                    accepted = await client.post(path + "/messages", json={
                        "mode": mode, "prompt": "איך הולך?" if mode == "auto" else "Which continent is Kenya in?"
                    })
                    self.assertEqual(accepted.status_code, 202, accepted.text)
                    run = path + "/runs/" + accepted.json()["id"]
                    await client.get(run + "/stream")
                    response = await client.get(run)
                    self.assertEqual(response.status_code, 200)
                    row = response.json()
                    if offline:
                        self.assertEqual(row["status"], "failed")
                        self.assertTrue(row["resumable"])
                        self.assertEqual(row["error"]["code"], "ollama_offline")
                        self.assertEqual(calls, [])
                        return
                    self.assertEqual(row["status"], "completed", row)
                    self.assertEqual(calls, ["fixture-b:latest"])
            restarted = Gateway.from_env(env, transport=httpx.MockTransport(respond), selection_path=data)
            await restarted.refresh_local_models()
            self.assertEqual(restarted.ollama_status()["available"], ["fixture-b:latest"])
            self.assertEqual(restarted.ollama_status()["selection_mode"], "auto")
            self.assertEqual(old_preference.read_text(), "fixture-a:latest\n")


class LocalComposeTokens(unittest.TestCase):
    def test_local_only_private_rotating_fallback(self):
        from scripts.config import ROLES, compose_access_env
        with TemporaryDirectory() as directory:
            path = Path(directory) / "viewer"
            env = {"RELAY_COMPOSE": "1", "ADMIN_TOKEN": secrets.token_urlsafe(32), "VIEWER_TOKEN": ""}
            for strict in ({}, env, dict(env, RELAY_COMPOSE_REQUIRE_KEY="1")):
                self.assertIs(compose_access_env(strict, path), strict)
                self.assertFalse(path.exists())
            env["RELAY_COMPOSE_REQUIRE_KEY"] = "0"
            first = compose_access_env(env, path)
            self.assertEqual(first["ADMIN_TOKEN"], env["ADMIN_TOKEN"])
            self.assertEqual(len({first[name] for name in ROLES}), 3)
            self.assertEqual(path.read_text(), first["VIEWER_TOKEN"])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertIs(compose_access_env(first, path), first)
            self.assertNotEqual(compose_access_env(env, path)["VIEWER_TOKEN"], first["VIEWER_TOKEN"])
            with self.assertRaises(ValueError):
                compose_access_env(dict(env, ADMIN_TOKEN="bad"), path)

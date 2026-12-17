import asyncio
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from threading import Thread
from time import monotonic, sleep
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from models.hardware import Inventory
from models.settings import Settings
from scripts.config import ROOT
from scripts.local_runtime import control_home, runtime_environment


# Exercise the public launcher on the supported host and its lifecycle module in Linux CI.
LAUNCHER = ([str(ROOT / "scripts/start")] if sys.platform == "darwin"
            else [sys.executable, "-m", "scripts.local_runtime"])


class OllamaFixture(BaseHTTPRequestHandler):
    def do_GET(self):
        payload = {
            "/v1/models": {"data": [{"id": "fixture:7b"}]},
            "/api/tags": {"models": [{"name": "fixture:7b", "size": 32_000_000,
                                      "capabilities": ["completion"]}]},
            "/api/ps": {"models": []},
        }.get(self.path)
        self.send_response(200 if payload is not None else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def do_POST(self):
        if self.path != "/api/chat":
            self.send_error(404)
            return
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.prompts.append(data["messages"][-1]["content"])
        reference = re.search(r"RELAY-[A-F0-9]{6}", self.server.prompts[-1])
        answer = reference.group(0) if reference else "missing"
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        self.wfile.write(json.dumps({
            "model": data["model"], "message": {"content": answer}, "done": True,
            "done_reason": "stop", "prompt_eval_count": 65, "eval_count": 4,
        }).encode() + b"\n")

    def log_message(self, *args):
        pass


class RuntimeConfigurationTests(unittest.TestCase):
    def test_local_pilot_is_private_reusable_and_cannot_inherit_production_settings(self):
        from scripts import try_local

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "pilot"
            self.assertEqual(try_local.workspace(root), root)
            keys = (root / ".env").read_bytes()
            self.assertEqual(try_local.workspace(root), root)
            self.assertEqual((root / ".env").read_bytes(), keys)
            for path in (root, root / "state", root / "broker", root / ".env"):
                self.assertFalse(path.stat().st_mode & 0o077)
            overrides = {"MODEL_PROVIDER": "remote", "MODEL_LOCAL_URL": "https://example.invalid",
                         "RELAY_ENV_FILE": "unrelated", "DATA_DIR": "elsewhere", "ADMIN_TOKEN": "other",
                         "RELAY_LOCAL_REQUIRE_KEY": "0", "RELAY_AUTOMATIONS_DISABLED": "0"}
            with patch.dict(os.environ, overrides):
                env = try_local.environment(root, root / "socket")
                self.assertFalse(set(env) & {"ADMIN_TOKEN", "MODEL_LOCAL_URL", "MODEL_PROVIDER"})
                config, _ = runtime_environment(environ=env)
                self.assertEqual(config["DATA_DIR"], str((root / "state").resolve()))
                self.assertEqual(config["MODEL_PROVIDER"], "local")
                self.assertEqual(config["RELAY_LOCAL_REQUIRE_KEY"], "1")
                self.assertEqual(config["RELAY_AUTOMATIONS_DISABLED"], "1")
                self.assertNotIn("MODEL_EDIT_OUTPUT_TOKENS", env)
                large = try_local.environment(root, root / "socket", large_projects=True)
                self.assertEqual({k for k in env.keys() | large if env.get(k) != large.get(k)}, {
                    "MODEL_HARDWARE_MODE", "MODEL_EDIT_OUTPUT_TOKENS", "MODEL_TIMEOUT_SECONDS",
                    "TASK_TIMEOUT_SECONDS", "TASK_TOKENS", "RELAY_CHAT_MODEL_CALL_LIMIT",
                })
                self.assertEqual(large["MODEL_EDIT_OUTPUT_TOKENS"], "24576")
                self.assertEqual(env["MODEL_CONTEXT_TOKENS"], "262144")
                self.assertEqual(large["RELAY_CHAT_MODEL_CALL_LIMIT"], "48")
                from orchestration.planning import EngineLimits
                EngineLimits(max_tokens=int(large["TASK_TOKENS"]), timeout_seconds=float(large["TASK_TIMEOUT_SECONDS"]))
            with self.assertRaises(ValueError):
                try_local.workspace(ROOT)
            with self.assertRaises(ValueError):
                try_local.workspace(Path(directory))
            alias = Path(directory) / "alias"
            alias.symlink_to(root)
            with self.assertRaises(OSError):
                try_local.workspace(alias)
            (root / ".env").write_bytes(keys + b"MODEL_LOCAL_URL=https://example.invalid\n")
            with self.assertRaises(ValueError):
                try_local.workspace(root)

    def test_restart_rejects_invalid_configuration_before_stopping_and_redacts_values(self):
        from scripts import local_runtime as runtime

        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.addCleanup(os.umask, os.umask(0o077))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for overrides in ({"OPERATOR_TOKEN": "private-sentinel"}, {"MODEL_LOCAL_MAX_MEMORY_MIB": "private-sentinel"},
                          {"TASK_ACTIVE": "private-sentinel"}, {"RELAY_CHAT_MODEL_CALL_LIMIT": "0"},
                          {"RELAY_PORT": "private-sentinel"}, {}):
            env = {**keys, "DATA_DIR": str(root), "RELAY_PORT": "8780", **overrides}
            with (self.subTest(fields=list(overrides)), patch.object(runtime, "runtime_environment", return_value=(env, None)),
                  patch.object(runtime, "control_home", return_value=root),
                  patch.object(runtime, "stop") as stop, patch.object(runtime, "start") as start,
                  redirect_stderr(StringIO()) as error, redirect_stdout(StringIO())):
                if overrides:
                    with self.assertRaises(SystemExit) as stopped:
                        runtime.main(["restart"])
                    self.assertEqual(stopped.exception.code, 1)
                    self.assertNotIn("private-sentinel", error.getvalue())
                    stop.assert_not_called()
                    start.assert_not_called()
                else:
                    self.assertEqual(runtime.main(["restart"]), 0)
                    stop.assert_called_once()
                    start.assert_called_once()

    def test_status_distinguishes_control_socket_readiness_and_model_admission(self):
        from scripts import local_runtime as runtime

        env = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        running = {"port": 8780, "ready": True, "stopping": False}
        ready = {"database": "readable", "scheduler": {"ready": True}}
        model = {"selection_mode": "auto", "installed": ["fixture"], "service_ready": True, "inference_verified": False}
        for code, body, state in (
            (503, {"detail": "private-sentinel"}, None), (200, {}, None),
            (200, {**ready, "models": {**model, "available": []}}, "unavailable"),
            (200, {**ready, "models": {**model, "installed": [], "available": []}}, "missing"),
            (200, {**ready, "models": {**model, "service_ready": False, "available": []}}, "unknown"),
            (200, {**ready, "models": {**model, "available": ["fixture"]}}, "installed"),
        ):
            with (self.subTest(code=code, state=state), patch.object(runtime, "control", return_value=running),
                  patch.object(httpx, "Client") as client, redirect_stdout(StringIO()) as output):
                client.return_value.__enter__.return_value.get.return_value = httpx.Response(code, json=body)
                if state is None:
                    with self.assertRaises(RuntimeError) as failed:
                        runtime.status(env, Path("fixture"))
                    self.assertNotIn("launcher: ready", output.getvalue())
                    self.assertNotIn("private-sentinel", str(failed.exception))
                else:
                    self.assertEqual(runtime.status(env, Path("fixture")), 0 if state == "installed" else 1)
                    self.assertIn("launcher: ready", output.getvalue())
                    self.assertIn(f"Routing: automatic ({state})", output.getvalue())

    def test_automatic_preflight_supplies_an_installed_candidate_for_verification(self):
        from scripts import local_runtime

        chat = "local:chat"
        observed = Inventory(("local:embed", chat), capabilities=(("local:embed", ("embedding",)),
                                                                  (chat, ("completion",))))
        with tempfile.TemporaryDirectory() as directory:
            env = {"DATA_DIR": directory, "MODEL_LOCAL_NAME": "missing:configured"}
            (Path(directory) / "selected-ollama-model").write_text("missing:old-preference\n")
            with patch.object(local_runtime, "OllamaInventory", return_value=AsyncMock(return_value=observed)):
                preflight = asyncio.run(local_runtime.model_preflight(env))
            self.assertEqual(preflight["selection_mode"], "auto")
            self.assertEqual((preflight["model"], preflight["model_state"]), (chat, "installed"))

    def test_stop_waits_for_a_learning_checkpoint_and_refuses_to_take_an_occupied_lock(self):
        from scripts import local_runtime

        for released_at, will_stop in ((24, True), (float("inf"), False)):
            elapsed = 0
            def advance(seconds):
                nonlocal elapsed
                elapsed += seconds

            def acquire(_root):
                if elapsed < released_at:
                    raise RuntimeError("Workbench is still shutting down")
                return nullcontext()

            with (self.subTest(released_at=released_at),
                  patch.object(local_runtime, "monotonic", side_effect=lambda: elapsed),
                  patch.object(local_runtime, "sleep", side_effect=advance),
                  patch.object(local_runtime, "control", return_value={"stopping": True}) as command,
                  patch.object(local_runtime, "InstanceLock", side_effect=acquire)):
                root = Path("/test-control")
                if will_stop:
                    self.assertTrue(local_runtime.stop(root))
                else:
                    with self.assertRaisesRegex(RuntimeError, "did not finish graceful shutdown"):
                        local_runtime.stop(root)
                    self.assertAlmostEqual(elapsed, local_runtime.SHUTDOWN_GRACE_SECONDS, delta=0.11)
                command.assert_called_once_with(root / "control.sock", b"stop")

    def test_native_defaults_preserve_existing_state_and_require_local_routing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "runtime.env"
            config.write_text(
                "DATA_DIR=previous-workbench\nRELAY_PROFILE=mock\nMODEL_PROVIDER=mock\n"
                "MODEL_FALLBACK=external\nMODEL_ROUTES={\"manager\":\"external\"}\n"
                "MODEL_TIMEOUT_SECONDS=60\nTASK_TIMEOUT_SECONDS=90\n"
                "RELAY_DESKTOP_TELEMETRY=1\n"
                "DATABASE_URL=postgresql://example.invalid/project\n"
            )
            config.chmod(0o600)
            original = config.read_bytes()
            shell = {"RELAY_ENV_FILE": str(config), "MODEL_TIMEOUT_SECONDS": "73"}
            env, mac_path = runtime_environment(environ=shell)

            self.assertEqual(env["MODEL_PROVIDER"], "local")
            self.assertNotIn("RELAY_DESKTOP_TELEMETRY", env)
            self.assertEqual(env["MODEL_FALLBACK"], "")
            self.assertEqual(env["MODEL_ROUTES"], "{}")
            self.assertTrue(Settings.from_env(env).require_local_response_model)
            self.assertEqual(env["MODEL_TIMEOUT_SECONDS"], "73")
            self.assertNotIn("TASK_TIMEOUT_SECONDS", env)
            self.assertEqual(env["DATA_DIR"], str((root / "previous-workbench").resolve()))
            self.assertEqual(env["DATABASE_URL"], "postgresql://example.invalid/project")
            if sys.platform == "darwin":
                self.assertEqual(mac_path, root / ".env.mac-login.sqlite3")
            self.assertEqual(config.read_bytes(), original)

            env, _ = runtime_environment(environ={**shell, "RELAY_RUN_MODE": "configured",
                                                  "MODEL_LOCAL_MODELS": '{"planner":"fixture:2"}'})
            self.assertEqual(Settings.from_env(env).local_models, {})
            self.assertEqual(env["MODEL_LOCAL_MODELS"], '{"planner":"fixture:2"}')
            self.assertEqual(env["MODEL_PROVIDER"], "local")
            self.assertEqual(env["RELAY_LOCAL_REQUIRE_KEY"], "1")
            removed = subprocess.run([sys.executable, "-m", "scripts.local_runtime", "--mode", "configured"],
                                     capture_output=True, text=True, cwd=ROOT)
            self.assertEqual(removed.returncode, 2)



class RuntimeLifecycleTests(unittest.TestCase):
    def test_verify_uses_two_local_transports_and_disposable_workbench(self):
        with tempfile.TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), OllamaFixture) as fixture:
            folder = Path(directory)
            config = folder / "existing.env"
            config.touch(mode=0o600)
            state = folder / "existing-state"
            state.mkdir()
            config.write_text(f"DATA_DIR={state}\nMODEL_LOCAL_URL=http://127.0.0.1:{fixture.server_port}/v1\n"
                              "MODEL_LOCAL_NAME=fixture:7b\nMODEL_CONTEXT_TOKENS=4096\n"
                              "DATABASE_URL=postgresql://forbidden.invalid/protected\n")
            fixture.prompts = []
            thread = Thread(target=fixture.serve_forever, daemon=True)
            thread.start()
            try:
                result = subprocess.run([*LAUNCHER, "verify"], cwd=ROOT,
                                        env={"PATH": os.environ["PATH"], "RELAY_PYTHON": sys.executable,
                                             "RELAY_ENV_FILE": str(config)}, capture_output=True, text=True, timeout=40)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(fixture.prompts), 2)
                self.assertIn("מה היה קוד", fixture.prompts[1])
                self.assertEqual(list(state.iterdir()), [])
            finally:
                fixture.shutdown()
                thread.join(timeout=5)

    def test_foreground_launcher_owns_shutdown_restart_and_port(self):
        with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), OllamaFixture) as ollama:
            state = Path(folder) / "state"
            args = LAUNCHER
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            env = {
                "PATH": os.environ["PATH"],
                "RELAY_PYTHON": sys.executable,
                "RELAY_ENV_FILE": str(Path(folder) / ".env"),
            }
            config = Path(env["RELAY_ENV_FILE"])
            config.touch(mode=0o600)
            config.write_text(
                f"DATA_DIR={state}\nMODEL_LOCAL_URL=http://127.0.0.1:{ollama.server_port}/v1\n"
                "MODEL_LOCAL_NAME=fixture:7b\nRELAY_AUTOMATIONS_DISABLED=1\n"
                + "".join(f"{role}_TOKEN={secrets.token_urlsafe(24)}\n" for role in ("ADMIN", "OPERATOR", "VIEWER"))
            )
            worker = Thread(target=ollama.serve_forever, daemon=True)
            worker.start()

            def action(name, **overrides):
                return subprocess.run(args + [name], cwd=ROOT, env={**env, **overrides}, capture_output=True,
                                      text=True, timeout=20)

            def wait_ready(process, log_path):
                deadline = monotonic() + 12
                while process.poll() is None and monotonic() < deadline:
                    if "Shared database:" in log_path.read_text():
                        return
                    sleep(0.06)
                self.fail("Relay did not reach readiness:\n" + log_path.read_text())

            server_log = Path(folder) / "server.log"
            processes = []
            try:
                with server_log.open("w") as logfile:
                    processes.append(subprocess.Popen(args + ["--port", str(port)], cwd=ROOT, env=env, stdout=logfile,
                                                      stderr=subprocess.STDOUT))
                wait_ready(processes[0], server_log)
                report = action("status")
                self.assertEqual(report.returncode, 0, report.stderr)
                self.assertIn(f"http://127.0.0.1:{port}/", report.stdout)
                self.assertIn("Shared database: disabled", report.stdout)
                self.assertIn("Installed chat models: fixture:7b", report.stdout)
                self.assertIn("Routing: automatic (installed)", report.stdout)
                self.assertIn("Inference: not verified", report.stdout)

                origin = f"http://127.0.0.1:{port}"
                browser = {"X-Relay-Local": "1", "Sec-Fetch-Site": "same-origin"}
                with httpx.Client(base_url=origin, headers=browser, trust_env=False, timeout=4) as client:
                    self.assertIn("localAccess = true", client.get("/login-key-limit.js").text)
                    self.assertEqual(client.get("/api/session").raise_for_status().json()["role"], "operator")
                    project = client.post("/api/projects", headers={"Origin": origin},
                                          json={"id": "keyless", "title": "Local browser"})
                    self.assertEqual(project.status_code, 201, project.text)

                duplicate = action("start")
                self.assertNotEqual(duplicate.returncode, 0)
                self.assertIn("in use", duplicate.stderr)
                conflict = action("start", DATA_DIR=str(Path(folder) / "other-state"), RELAY_PORT=str(port))
                self.assertNotEqual(conflict.returncode, 0)
                self.assertIn("Cannot bind", conflict.stderr)
                self.assertIsNone(processes[0].poll())

                # A local OpenAI-compatible engine exposes its inventory through /v1/models.
                restart_log = Path(folder) / "restart.log"
                with restart_log.open("w") as logfile:
                    processes.append(subprocess.Popen(args + ["restart"], cwd=ROOT,
                                                      env={**env, "RELAY_LOCAL_REQUIRE_KEY": "1", "MODEL_LOCAL_ENGINE": "compatible"},
                                                      stdout=logfile, stderr=subprocess.STDOUT))
                wait_ready(processes[1], restart_log)
                report = action("status")
                self.assertEqual(report.returncode, 0, report.stderr)
                self.assertIn("Local model catalog: listed (fixture:7b)", report.stdout)
                with httpx.Client(base_url=origin, headers=browser, trust_env=False, timeout=4) as client:
                    self.assertNotIn("localAccess", client.get("/login-key-limit.js").text)
                    self.assertEqual(client.get("/api/session").status_code, 401)
                self.assertEqual(processes[0].wait(timeout=5), 0)
                self.assertTrue((state / "workbench.sqlite3").is_file())
                stopped = action("stop")
                self.assertEqual(stopped.returncode, 0, stopped.stderr)
                self.assertIn("Relay stopped.", stopped.stdout)
                self.assertEqual(processes[1].wait(timeout=5), 0)
                report = action("status")
                self.assertEqual(report.returncode, 1, report.stderr)
                self.assertIn("stopped", report.stdout)
            finally:
                for process in reversed(processes):
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=5)
                ollama.shutdown()
                worker.join(timeout=5)
                for directory in (state, Path(folder) / "other-state"):
                    shutil.rmtree(control_home(str(directory.resolve())))

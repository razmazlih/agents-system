import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from threading import Thread
from time import monotonic, sleep
import unittest

import httpx

from models.settings import Settings
from scripts.config import ROOT
from scripts.local_runtime import control_home, runtime_environment


class OllamaFixture(BaseHTTPRequestHandler):
    def do_GET(self):
        payload = {
            "/api/tags": {"models": [{"name": "fixture:7b", "size": 4_000_000_000,
                                      "capabilities": ["completion"]}]},
            "/api/ps": {"models": []},
        }.get(self.path)
        self.send_response(200 if payload is not None else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def log_message(self, *args):
        pass


class RuntimeConfigurationTests(unittest.TestCase):
    def test_native_defaults_preserve_existing_state_and_require_local_routing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "runtime.env"
            config.write_text(
                "DATA_DIR=previous-workbench\nRELAY_PROFILE=mock\nMODEL_PROVIDER=mock\n"
                "MODEL_FALLBACK=external\nMODEL_ROUTES={\"manager\":\"external\"}\n"
                "MODEL_TIMEOUT_SECONDS=60\nTASK_TIMEOUT_SECONDS=90\n"
                "DATABASE_URL=postgresql://example.invalid/project\n"
            )
            config.chmod(0o600)
            original = config.read_bytes()
            shell = {"RELAY_ENV_FILE": str(config), "MODEL_TIMEOUT_SECONDS": "73"}
            env, mode, mac_path = runtime_environment(environ=shell)

            self.assertEqual(mode, "single-machine")
            self.assertEqual(env["RELAY_SINGLE_MACHINE"], "1")
            self.assertEqual(env["MODEL_PROVIDER"], "local")
            self.assertEqual(env["MODEL_FALLBACK"], "")
            self.assertEqual(env["MODEL_ROUTES"], "{}")
            self.assertEqual(Settings.from_env(env).cloud_mode, "local-only")
            self.assertEqual(env["MODEL_TIMEOUT_SECONDS"], "73")
            self.assertNotIn("TASK_TIMEOUT_SECONDS", env)
            self.assertEqual(env["DATA_DIR"], str((root / "previous-workbench").resolve()))
            self.assertEqual(env["DATABASE_URL"], "postgresql://example.invalid/project")
            if sys.platform == "darwin":
                self.assertEqual(mac_path, root / ".env.mac-login.sqlite3")
            self.assertEqual(config.read_bytes(), original)

            env, mode, _ = runtime_environment("configured", environ=shell)
            self.assertEqual(mode, "configured")
            self.assertEqual(env["MODEL_PROVIDER"], "mock")
            self.assertEqual(env["MODEL_FALLBACK"], "external")


class RuntimeLifecycleTests(unittest.TestCase):
    def test_foreground_launcher_owns_shutdown_restart_and_port(self):
        with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), OllamaFixture) as ollama:
            state = Path(folder) / "state"
            args = [str(ROOT / "scripts/start")]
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
                self.assertIn("Selected model: fixture:7b (installed)", report.stdout)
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

                restart_log = Path(folder) / "restart.log"
                with restart_log.open("w") as logfile:
                    processes.append(subprocess.Popen(args + ["restart"], cwd=ROOT,
                                                      env={**env, "RELAY_LOCAL_REQUIRE_KEY": "1"},
                                                      stdout=logfile, stderr=subprocess.STDOUT))
                wait_ready(processes[1], restart_log)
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

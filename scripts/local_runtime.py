"""Run the native loopback workbench and control its lifecycle from another terminal."""

import argparse
import asyncio
from contextlib import suppress
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic, sleep

import httpx
import uvicorn

from backend.runtime import InstanceLock, SHUTDOWN_GRACE_SECONDS
from lab.state import private_directory
from models.hardware import OllamaInventory
from models.settings import Settings
from scripts.config import ROOT, read_env
from security.credentials import Access


DEFAULT_OLLAMA = "http://127.0.0.1:11434/v1"


def runtime_environment(*, environ=None, root=ROOT):
    shell = os.environ if environ is None else environ
    alternate = shell.get("RELAY_ENV_FILE")
    config_path = Path(alternate).expanduser().absolute() if alternate else root / ".env"
    try:
        file_env = read_env(config_path)
    except FileNotFoundError:
        if alternate:
            raise ValueError("RELAY_ENV_FILE does not exist") from None
        file_env = {}
    env = {**file_env, **shell}
    data_base = Path.cwd() if "DATA_DIR" in shell else config_path.parent
    env["DATA_DIR"] = str((data_base / env.get("DATA_DIR", ".data")).resolve())
    # The former configured launcher always required a key, even on loopback.
    if env.get("RELAY_RUN_MODE") == "configured":
        env["RELAY_LOCAL_REQUIRE_KEY"] = "1"
    env.pop("RELAY_COMPOSE", None)
    env.pop("RELAY_DESKTOP_TELEMETRY", None)
    env.update(MODEL_PROVIDER="local", MODEL_ROUTES="{}", MODEL_FALLBACK="",
               MODEL_LOCAL_SERVICE="", MODEL_LOCAL_REQUIRE_RESPONSE_MODEL="1")
    for name, default in (("MODEL_LOCAL_ENGINE", "ollama"), ("MODEL_HARDWARE_MODE", "auto"),
                          ("MODEL_CONTEXT_TOKENS", "8192")):
        env[name] = env.get(name) or default
    if file_env.get("RELAY_PROFILE") == "mock":
        # Older setup templates used deadlines intended for a simulated reply.
        for key, legacy in (("MODEL_TIMEOUT_SECONDS", "60"), ("TASK_TIMEOUT_SECONDS", "90")):
            if key not in shell and file_env.get(key) == legacy:
                env.pop(key, None)
    mac_path = config_path.parent / ".env.mac-login.sqlite3" if sys.platform == "darwin" else None
    return env, mac_path


async def model_preflight(env, *, start_ollama=False):
    settings = Settings.from_env(env)
    inventory = OllamaInventory(settings.local_url)

    async def query():
        async with asyncio.timeout(3):
            return await inventory()

    try:
        found = await query()
        if (found.installed is None and start_ollama and sys.platform == "darwin"
                and settings.local_url == DEFAULT_OLLAMA and Path("/Applications/Ollama.app").is_dir()):
            with suppress(OSError, subprocess.SubprocessError):
                await asyncio.to_thread(subprocess.run, ["/usr/bin/open", "-g", "-j", "-a", "Ollama"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=True)
            deadline = monotonic() + 5
            while found.installed is None and monotonic() < deadline:
                await asyncio.sleep(0.25)
                found = await query()
    except TimeoutError:
        found = None
    if found is None or found.installed is None:
        return {"service": "unreachable", "model": None,
                "selection_mode": "auto", "model_state": "unknown", "installed": []}
    installed = found.chat_models()
    # The verification commands pin one specific model for repeatable proof.
    requested = next(iter(installed), None)
    return {"service": "available", "model": requested,
            "selection_mode": "auto", "model_state": "installed" if requested else "missing",
            "installed": list(installed)}


async def print_local_preflight(env, *, start_ollama=False):
    if env["MODEL_LOCAL_ENGINE"] == "ollama":
        print_models(await model_preflight(env, start_ollama=start_ollama))
        return
    from backend.compose_readiness import model_status

    print_catalog(await model_status(Settings.from_env(env)))


def print_catalog(result):
    print(f"Local model catalog: {result['status']} ({result.get('name') or 'no selected model'})")
    print("Inference: not verified")


def print_models(result, inference="not verified"):
    print(f'Ollama: {result["service"]}')
    print("Installed chat models: " + (", ".join(result["installed"]) or "none detected"))
    print(f'Routing: automatic ({result["model_state"]})')
    print(f"Inference: {inference}")
    if result["service"] != "available":
        print("Open the installed Ollama application or start its native service and check MODEL_LOCAL_URL.")
    elif result["model_state"] == "unavailable":
        print("No installed chat model is currently eligible. Check model compatibility and resource limits.")
    elif result["model_state"] != "installed":
        print("Ollama has no available chat model. Check its installed model inventory.")


def control_home(data):
    # Darwin limits UNIX socket paths to 103 bytes. The control socket belongs
    # to this user and this resolved data directory even across checkouts.
    identity = sha256(os.fsencode(data)).hexdigest()[:24]
    return private_directory(Path("/tmp") / f"relay-{os.geteuid()}-{identity}")


def control(path, command):
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(1)
        try:
            connection.connect(str(path))
        except (FileNotFoundError, ConnectionRefusedError):
            return None
        connection.sendall(command + b"\n")
        with connection.makefile("rb") as response:
            return json.loads(response.readline(4096))


async def report_when_ready(server, env, port):
    while not server.started:
        await asyncio.sleep(0.05)
    print(f"Relay: http://127.0.0.1:{port}/", flush=True)
    async with httpx.AsyncClient(timeout=6, trust_env=False) as client:
        try:
            response = await client.get(f"http://127.0.0.1:{port}/api/readiness",
                                        params={"components": "true"},
                                        headers={"Authorization": "Bearer " + env["VIEWER_TOKEN"]})
            print_shared(response.raise_for_status().json().get("shared_database"))
        except (httpx.HTTPError, ValueError):
            print("Shared knowledge: readiness could not be checked. Run ./scripts/start status.")


def print_shared(value):
    if not value:
        return
    state = value.get("state", "unknown")
    code = value.get("code")
    print(f"Shared database: {state}" + (f" ({code})" if code else ""), flush=True)
    if state == "disabled":
        print("Set the existing DATABASE_URL and allowed projects to enable shared knowledge.", flush=True)
    elif code == "driver_unavailable":
        print("Install the optional PostgreSQL driver with ./scripts/setup --with-postgres.", flush=True)
    if "tls" in value:
        tls = "TLS" if value["tls"] else "no TLS"
        schema = value.get("schema") if value.get("schema") is not None else "unverified"
        reads = ", ".join(f"{name}={'allowed' if allowed else 'denied'}"
                          for name, allowed in value.get("permissions", {}).items())
        print(f"PostgreSQL: schema {schema}, {tls}, read access {reads}", flush=True)


async def serve(env, app, port, path, listener):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, workers=1,
                                          limit_concurrency=64, timeout_graceful_shutdown=5,
                                          access_log=False, proxy_headers=False))

    async def handle(reader, writer):
        try:
            command = await asyncio.wait_for(reader.readline(), timeout=1)
            if command == b"stop\n":
                server.should_exit = True
            if command in {b"status\n", b"stop\n"}:
                payload = {"ready": server.started, "port": port, "stopping": server.should_exit}
                writer.write(json.dumps(payload).encode() + b"\n")
                await writer.drain()
        except (TimeoutError, OSError, ValueError):
            pass
        finally:
            writer.close()

    path.unlink(missing_ok=True)
    channel = await asyncio.start_unix_server(handle, path=str(path), limit=32)
    try:
        async with channel:
            await print_local_preflight(env, start_ollama=True)
            if server.should_exit:
                return
            report = asyncio.create_task(report_when_ready(server, env, port))
            try:
                await server.serve(sockets=[listener])
                if not server.started:
                    raise RuntimeError("Relay failed to start. See the startup error above.")
            finally:
                report.cancel()
                await asyncio.gather(report, return_exceptions=True)
    finally:
        path.unlink(missing_ok=True)


def start(env, app, port, home):
    path = home / "control.sock"
    with InstanceLock(home), socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind(("127.0.0.1", port))
        except OSError as error:
            raise RuntimeError(f"Cannot bind 127.0.0.1:{port}: {error.strerror}. Stop the conflicting service or choose --port.") from None
        listener.listen()
        asyncio.run(serve(env, app, port, path, listener))


def stop(home):
    if control(home / "control.sock", b"stop") is None:
        # A held lock without a control channel means startup is in progress.
        with InstanceLock(home):
            return False
    deadline = monotonic() + SHUTDOWN_GRACE_SECONDS
    while monotonic() < deadline:
        try:
            with InstanceLock(home):
                return True
        except RuntimeError:
            sleep(0.1)
    raise RuntimeError(f"Relay did not finish graceful shutdown within {SHUTDOWN_GRACE_SECONDS} seconds.")


def status(env, home):
    running = control(home / "control.sock", b"status")
    if running is None:
        print("Relay native launcher: stopped")
        asyncio.run(print_local_preflight(env))
        return 1
    url = f'http://127.0.0.1:{running["port"]}'
    stage = "stopping" if running["stopping"] else "ready" if running["ready"] else "starting"
    if stage != "ready":
        print(f'Relay native launcher: {stage} {url}/')
        return 1
    Access(env)
    with httpx.Client(base_url=url, timeout=6, trust_env=False,
                      headers={"Authorization": "Bearer " + env["VIEWER_TOKEN"]}) as client:
        response = client.get("/api/readiness", params={"components": "true"})
        if response.status_code == 503:
            raise RuntimeError("Relay readiness unavailable (HTTP 503). Check the server console.")
        if not response.is_success:
            raise RuntimeError(f"Local readiness failed (HTTP {response.status_code}). Check the server console and local viewer key.")
        result = response.json()
        if (not isinstance(result, dict) or result.get("database") != "readable"
                or not isinstance(result.get("scheduler"), dict) or result["scheduler"].get("ready") is not True):
            raise RuntimeError("Relay has not confirmed database and scheduler readiness.")
        models = result.get("models")
        if not isinstance(models, dict) or not (models.get("selection_mode") == "auto" or models.get("status")):
            raise RuntimeError("Relay did not report model availability.")
        print(f'Relay native launcher: {stage} {url}/')
        print("SQLite and schedulers: ready")
        print_shared(result.get("shared_database"))
        if models.get("selection_mode") == "auto":
            available = models.get("service_ready") is True
            selected = available and bool(models.get("available"))
            state = "unavailable" if models.get("installed") else "missing"
            print_models({
                "service": "available" if available else "unreachable",
                "model": models.get("selected_model"),
                "selection_mode": models.get("selection_mode"),
                "model_state": "installed" if selected else state if available else "unknown",
                "installed": models.get("installed") or [],
            }, inference="verified" if models.get("inference_verified") is True else "not verified")
            return 0 if selected else 1
        print_catalog(models)
        return 0 if models["status"] == "listed" else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "restart", "status", "verify"), nargs="?", default="start")
    parser.add_argument("--port", type=int, help="Loopback port for start or restart (default 8780).")
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        env, mac_path = runtime_environment()
        if args.action == "verify":
            from scripts.verify_local import verify

            asyncio.run(verify(env))
            return 0
        home = control_home(env["DATA_DIR"])
        if args.action == "status":
            return status(env, home)
        if args.action == "restart" and args.port is None and "RELAY_PORT" not in env:
            current = control(home / "control.sock", b"status")
            if current is not None:
                args.port = current["port"]
        if args.action != "stop":
            from backend.app import create_app

            try:
                port = args.port if args.port is not None else int(env.get("RELAY_PORT", "8780"))
            except ValueError:
                raise ValueError("Relay port must be between 1 and 65535") from None
            if not 1 <= port <= 65535:
                raise ValueError("Relay port must be between 1 and 65535")
            # Validate the same app we will serve before stopping an existing instance.
            # Opening state, migrating and starting workers still belong to the locked lifespan.
            try:
                app = create_app(env, mac_login_path=mac_path, local_port=port)
            except ValueError:
                reason = "Restart cancelled before stopping" if args.action == "restart" else "Startup cancelled"
                raise RuntimeError(f"{reason}. Check the configured role keys and server settings.") from None
        if args.action in {"stop", "restart"}:
            print("Relay stopped." if stop(home) else "Relay was already stopped.", flush=True)
            if args.action == "stop":
                return 0
        start(env, app, port, home)
        return 0
    except (OSError, ValueError, RuntimeError, httpx.HTTPError) as error:
        parser.exit(1, f"Relay: {error}\n")


if __name__ == "__main__":
    sys.exit(main())

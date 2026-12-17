"""Run an isolated, persistent Relay pilot with an installed local engine and OCI image."""

import argparse
import asyncio
from contextlib import contextmanager
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from execution.sandbox import ContainerSandbox, SandboxError
from lab.state import private_directory
from scripts.config import ROOT, ROLES, initialize, read_env
from scripts.local_runtime import model_preflight, print_models, runtime_environment
from security.credentials import Access


def workspace(path):
    """Never initialize inside a checkout or reuse an ordinary workbench."""
    root = path.expanduser().absolute()
    if root.resolve().is_relative_to(ROOT):
        raise ValueError("Choose a separate directory outside the checkout")
    marker = root / ".env.example"
    try:
        root.mkdir(mode=0o700)
    except FileExistsError:
        private_directory(root)
        if not marker.is_file() or read_env(marker) != {"RELAY_LOCAL_PILOT": "1"} or not (root / ".env").is_file():
            raise ValueError("Choose a new directory or a previously created Relay pilot")
    else:
        with marker.open("x", encoding="utf-8") as f:
            marker.chmod(0o600)
            f.write("RELAY_LOCAL_PILOT=1\n")
        initialize(root)
    values = read_env(root / ".env")
    if values.pop("RELAY_LOCAL_PILOT", None) != "1" or set(values) != set(ROLES):
        raise ValueError("Refusing to reuse settings outside a Relay pilot")
    Access(values)
    private_directory(root / "state")
    private_directory(root / "broker")
    return root


def environment(root, endpoint, *, large_projects=False):
    # Do not import the user's .env, providers, automation keys or production database.
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "PATH", "LANG", "TMPDIR") if k in os.environ}
    env.update(RELAY_PYTHON=sys.executable, RELAY_ENV_FILE=str(root / ".env"), DATA_DIR=str(root / "state"),
                RELAY_EXECUTION_SOCKET=str(endpoint), RELAY_LOCAL_REQUIRE_KEY="1", RELAY_AUTOMATIONS_DISABLED="1",
                MODEL_HARDWARE_MODE="eco", MODEL_CONTEXT_TOKENS="8192", MODEL_LOCAL_MAX_PARALLEL="1",
                MODEL_LOCAL_MAX_DISTINCT_MODELS="1", MODEL_ENGINE_PARALLEL="1", MODEL_TIMEOUT_SECONDS="120",
                TASK_ACTIVE="1", TASK_QUEUED="1", TASK_TIMEOUT_SECONDS="240", TASK_TOKENS="36000",
                RELAY_CHAT_MODEL_CALL_LIMIT="12")
    if large_projects:
        env.update(MODEL_CONTEXT_TOKENS="24576", MODEL_EDIT_OUTPUT_TOKENS="16384",
                   MODEL_TIMEOUT_SECONDS="360", TASK_TIMEOUT_SECONDS="720",
                   TASK_TOKENS="128000", RELAY_CHAT_MODEL_CALL_LIMIT="24")
    return env


@contextmanager
def child(env, *command):
    process = subprocess.Popen(command, env=env, cwd=ROOT, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait()


def run(args):
    root = workspace(args.directory)
    with TemporaryDirectory(prefix="relay-pilot-", dir="/tmp") as temp:
        endpoint = Path(temp) / "relay.sock"
        env = environment(root, endpoint, large_projects=args.large_projects)
        report = asyncio.run(model_preflight(runtime_environment(environ=env)[0]))
        print_models(report)
        if report["model_state"] != "installed":
            return 1
        try:
            ContainerSandbox(image=args.image).check_available()
        except SandboxError as error:
            raise RuntimeError(f"{error}. Check Docker Desktop and the installed execution image ID.") from None
        print("Local execution image available.", flush=True)
        if args.check:
            return 0
        with child(env, sys.executable, "-B", "-m", "execution.broker", "--engine", "docker", "--image", args.image,
                   "--socket", str(endpoint), "--root", str(root / "broker")) as broker:
            deadline = time.monotonic() + 25
            while not endpoint.is_socket():
                if broker.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Local broker failed to start. Check Docker and other pilot processes.")
                time.sleep(0.2)
            print(f"Use OPERATOR_TOKEN from {root / '.env'}. Press Ctrl+C to stop this pilot.", flush=True)
            with child(env, "./scripts/start", "--port", str(args.port)) as app:
                while app.poll() is None:
                    if broker.poll() is not None:
                        raise RuntimeError("The local broker stopped. Restart the pilot to resume.")
                    time.sleep(0.4)
                return app.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="Immutable ID of the trusted, preinstalled Relay image")
    parser.add_argument("--directory", type=Path, default=Path.home() / ".relay-pilot")
    parser.add_argument("--port", type=int, default=8796)
    parser.add_argument("--large-projects", action="store_true",
                        help="Allow a wider context and longer bounded sessions for local software projects")
    parser.add_argument("--check", action="store_true", help="Initialize the pilot and check prerequisites only")
    args = parser.parse_args()
    os.umask(0o077)

    def stop(*_):
        raise KeyboardInterrupt

    if sys.platform != "darwin":
        parser.error("Run the local pilot on a Mac with Apple Silicon")
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    try:
        return run(args)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Relay pilot failed. {error}\n")


if __name__ == "__main__":
    sys.exit(main())

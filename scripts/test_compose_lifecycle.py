"""Verify one local Workbench against disposable Docker Compose state."""

from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from scripts.config import ROOT, initialize, read_env, update_env


def main():
    project = "relay-local-qa-" + secrets.token_hex(6)
    with TemporaryDirectory(prefix="relay-compose-local-") as directory:
        root = Path(directory)
        (root / ".env.example").write_bytes((ROOT / ".env.example").read_bytes())
        initialize(root)
        with closing(socket.socket()) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        path = root / ".env"
        update_env(path, {"RELAY_PORT": str(port), "RELAY_AUTOMATIONS_DISABLED": "1"})
        role_keys = {role: read_env(path)[setting] for role, setting in (
            ("admin", "ADMIN_TOKEN"), ("operator", "OPERATOR_TOKEN"), ("viewer", "VIEWER_TOKEN")
        )}
        key = role_keys["admin"]
        compose = ["docker", "compose", "--project-name", project, "--env-file", str(path),
                   "--file", str(ROOT / "compose.yaml"), "--file", str(ROOT / "tests/fixtures/compose-mock.yaml")]
        proxy_keys = {"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy"}
        keep = {"PATH", "HOME", "LANG", "DOCKER_HOST", "DOCKER_CONFIG", "XDG_RUNTIME_DIR"} | proxy_keys
        env = {key: value for key, value in os.environ.items() if key in keep}
        env["BUILDX_CONFIG"] = str(root / "buildx")
        # Compose builds with BuildKit directly so its CA secret needs no Bake filesystem entitlement.
        env["COMPOSE_BAKE"] = "false"
        # Build-only configuration. Keep proxy values out of files and the running app.
        build = {"args": sorted(proxy_keys.intersection(env))}
        override = {"services": {"app": {"build": build}}}
        ca = Path("/etc/ssl/certs/ca-certificates.crt")
        if ca.is_file():
            override["secrets"] = {"build_ca": {"file": str(ca)}}
            build["secrets"] = ["build_ca"]
        build_file = root / "build.json"
        build_file.write_text(json.dumps(override))
        compose.extend(["--file", str(build_file)])
        origin = f"http://127.0.0.1:{port}"

        def run(*args, capture=False):
            result = subprocess.run([*compose, *args], cwd=ROOT, env=env, check=True,
                                    stdout=subprocess.PIPE if capture else None, text=True)
            return result.stdout.strip() if capture else None

        def request(route, *, body=None, key=key):
            data = json.dumps(body).encode() if body is not None else None
            headers = {"Content-Type": "application/json"}
            if key is None:
                headers.update({"X-Relay-Local": "1", "Sec-Fetch-Site": "same-origin"})
            else:
                headers["Authorization"] = f"Bearer {key}"
            req = Request(origin + route, data=data, headers=headers)
            try:
                with urlopen(req, timeout=3) as response:
                    return response.status, json.load(response)
            except HTTPError as error:
                return error.code, None

        def verify_roles():
            for role, token in [*role_keys.items(), ("operator", None)]:
                status, session = request("/api/session", key=token)
                if status != 200 or session.get("role") != role:
                    raise RuntimeError(f"Session did not grant the expected {role} role")

        def ready():
            deadline = monotonic() + 80
            while monotonic() < deadline:
                try:
                    status, body = request("/api/readiness?components=true")
                    if status == 200:
                        if body.get("compose", {}).get("model", {}).get("status") != "simulated":
                            raise RuntimeError("Expected the explicitly simulated profile")
                        return
                except (URLError, ConnectionError, TimeoutError):
                    pass
                sleep(0.5)
            raise RuntimeError("Local Workbench readiness did not arrive")

        try:
            run("up", "-d", "--build", "app")
            ready()
            verify_roles()
            with urlopen(origin + "/relay.svg", timeout=3) as logo:
                if (logo.headers.get_content_type() != "image/svg+xml"
                        or logo.read() != (ROOT / "frontend" / "relay.svg").read_bytes()):
                    raise RuntimeError("The app image does not serve the bundled Relay SVG")
            before = run("ps", "-q", "app", capture=True)
            created, _ = request("/api/projects", body={"id": "compose-fixture", "title": "Synthetic fixture"})
            if created not in {200, 201}:
                raise RuntimeError(f"Synthetic project could not be created: HTTP {created}")
            if request("/api/readiness", key="wrong-fixture-key")[0] != 401:
                raise RuntimeError("Wrong local key was not rejected")
            run("down")
            if run("ps", "-q", "app", capture=True):
                raise RuntimeError("App still running after Compose down")
            run("up", "-d", "app")
            ready()
            verify_roles()
            after = run("ps", "-q", "app", capture=True)
            if not before or not after or before == after:
                raise RuntimeError("Compose did not create a new container")
            status, restored = request("/api/projects/compose-fixture")
            if status != 200 or restored.get("title") != "Synthetic fixture":
                raise RuntimeError("Synthetic project was not retained across restart")
            if request("/api/readiness", key="wrong-fixture-key")[0] != 401:
                raise RuntimeError("Wrong local key was not rejected after restart")
            print("PASS: simulated local model, Compose restart, preserved project and keys, automatic operator access, wrong key rejected")
        finally:
            # Only this uniquely named disposable test project is ever removed.
            run("down", "--volumes")


if __name__ == "__main__":
    main()

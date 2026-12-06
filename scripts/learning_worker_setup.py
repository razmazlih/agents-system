"""Install or operate only a Docker learning Worker, never a Coordinator."""

import argparse
import getpass
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "relay-learning-worker:local"
PROJECT = "relay-learning"
ARCHITECTURES = {"amd64", "x86_64", "arm64", "aarch64"}
WORKER_MEMORY_MIB = 768


def run(args, **options):
    return subprocess.run(args, check=True, **options)


def git(root, *args):
    return run(["git", "-c", "core.fsmonitor=false", "-C", str(root), *args],
               capture_output=True, text=True, timeout=15).stdout.strip()


def docker_budget(info):
    if info.get("OSType") != "linux" or info.get("Architecture") not in ARCHITECTURES:
        raise ValueError("Enable Docker Linux containers on x86-64 or ARM64; no emulation was selected.")
    memory, cores = info.get("MemTotal"), info.get("NCPU")
    if type(memory) is not int or type(cores) is not int or cores < 2:
        raise ValueError("Docker needs measured engine RAM and at least two CPUs for shared learning.")
    # Keep separate Worker overhead and at least 2 GiB for Docker/the host VM.
    # An 8 GiB model cap allows a small model within Relay's existing shared
    # research limits. Lower engines must not boot an unusable Worker.
    total = memory // (1024**2)
    model_mib = min(16_384, total * 2 // 3, total - WORKER_MEMORY_MIB - 2048)
    if model_mib < 8192:
        raise ValueError("This learning profile needs at least 12 GiB allocated to Docker; no services were started.")
    return model_mib


def docker_resources(info):
    model_mib = docker_budget(info)
    cores = info["NCPU"]
    worker_cpus = 0.5 if cores < 4 else 1.0
    model_cpus = min(4.0, cores - worker_cpus)
    return {"RELAY_LEARNING_RESOURCE_LIMIT_MIB": str(model_mib),
            "RELAY_LEARNING_WATCHDOG_MEMORY_MIB": str(WORKER_MEMORY_MIB),
            "RELAY_LEARNING_WORKER_CPUS": str(worker_cpus),
            "RELAY_LEARNING_MODEL_CPUS": str(model_cpus)}


def local_docker(environment):
    endpoint = run(["docker", "context", "inspect", "--format", "{{(index .Endpoints \"docker\").Host}}"],
                   env=environment, capture_output=True, text=True, timeout=12).stdout.strip()
    local_prefixes = ("unix:///", "npipe:////./")
    if (not endpoint.startswith(local_prefixes)
            or (environment.get("DOCKER_HOST") and not environment["DOCKER_HOST"].startswith(local_prefixes))):
        raise ValueError("Connect Docker to the local Unix socket or Windows pipe before running setup.")
    info = json.loads(run(["docker", "info", "--format", "{{json .}}"], env=environment,
                          capture_output=True, text=True, timeout=20).stdout)
    return info


def enrollment_volume_exists(environment):
    name = PROJECT + "_enrollment"
    volumes = run(["docker", "volume", "ls", "--filter", "name=" + name, "--format", "{{.Name}}"],
                  env=environment, capture_output=True, text=True, timeout=15).stdout
    return name in volumes.splitlines()


def clean_archive(root, target):
    revision = git(root, "rev-parse", "HEAD")
    if not re.fullmatch(r"[a-f0-9]{40}", revision) or git(root, "status", "--porcelain"):
        raise ValueError("Use a clean, identifiable Relay checkout.")
    archive = target / "source.tar"
    run(["git", "-C", str(root), "archive", "--format=tar", "-o", str(archive), revision], timeout=40)
    source = target / "source"
    source.mkdir()
    with tarfile.open(archive, "r:") as handle:
        handle.extractall(source, filter="data")
    if (source / "compose.learning.yaml").read_bytes() != (root / "compose.learning.yaml").read_bytes():
        raise ValueError("The learning Compose manifest changed during setup. Start from a stable checkout.")
    return revision, source


def build(root, environment):
    with TemporaryDirectory(prefix="relay-learning-build-") as directory:
        revision, source = clean_archive(root, Path(directory))
        run(["docker", "build", "--file", str(source / "infrastructure/Dockerfile"), "--build-arg",
             f"RELAY_SOURCE_REVISION={revision}", "--tag", IMAGE, str(source)], env=environment)
    print("Local learning Worker image built from " + revision)


def _metadata(path):
    if path is None:
        return {}
    with path.open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("Connection details are too large.")
    data = json.loads(raw)
    if type(data) is not dict or set(data) != {"origin", "worker_id", "cluster_id"}:
        raise ValueError("Connection details must contain only origin, worker_id, and cluster_id.")
    if any(type(value) is not str for value in data.values()):
        raise ValueError("Connection details must contain text.")
    return data


def enrollment(args):
    if not sys.stdin.isatty():
        raise ValueError("Open a local terminal for private Worker key entry.")
    metadata = _metadata(args.connection_details)
    origin = args.origin or metadata.get("origin") or input("Coordinator HTTPS origin: ").strip()
    worker = args.worker_id or metadata.get("worker_id") or input("Learning Worker ID: ").strip()
    cluster = args.cluster_id or metadata.get("cluster_id") or input("Coordinator cluster ID: ").strip()
    url = urlsplit(origin)
    if (not origin.isascii() or not origin.startswith("https://") or not url.hostname
            or url.username is not None or url.password is not None or url.path not in {"", "/"}
            or url.port == 0 or any(ord(c) < 33 or c in "\\%?#" for c in origin)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", worker)
            or not re.fullmatch(r"[a-f0-9]{32}", cluster)):
        raise ValueError("Use the HTTPS origin, Worker ID, and cluster ID supplied by the Coordinator.")
    token = getpass.getpass("One-time-disclosed Worker key: ").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise ValueError("The Worker key is not in the expected format.")
    return json.dumps({"origin": origin, "worker_id": worker, "cluster_id": cluster, "token": token}).encode()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    install = sub.add_parser("install", help="Build once, enter a learning-only key, and start")
    for key in ("origin", "worker-id", "cluster-id"):
        install.add_argument("--" + key)
    install.add_argument("--connection-details", type=Path, help="Optional JSON with the three non-secret connection fields")
    for name in ("start", "status", "logs", "stop", "update"):
        sub.add_parser(name)
    remove = sub.add_parser("remove", help="Remove only the Worker and its companion, retaining saved volumes")
    remove.add_argument("--forget", action="store_true", help="Also delete the local private credential; revoke it on the site first")
    args = parser.parse_args(argv)
    try:
        environment = {k: v for k, v in os.environ.items()
                       if not k.startswith(("COMPOSE_", "RELAY_")) and k not in {"DATABASE_URL", "ADMIN_TOKEN",
                                                                                 "OPERATOR_TOKEN", "VIEWER_TOKEN"}}
        info = local_docker(environment)
        if args.action == "install" and enrollment_volume_exists(environment):
            raise ValueError("Saved enrollment exists or setup was interrupted. Use start or update; "
                             "install will not replace the existing image or registration.")
        if args.action in {"install", "start", "update"}:
            resources = docker_resources(info)
            environment.update(resources)
        else:
            # Stop and remove must remain available if the Docker allocation
            # has dropped below admission; they do not create new containers.
            resources = {}
        # Exclude a Workbench .env even though this command runs in its checkout.
        with TemporaryDirectory(prefix="relay-learning-compose-") as directory:
            envfile = Path(directory) / "empty.env"
            envfile.touch()
            base = ["docker", "compose", "--env-file", str(envfile), "-f", str(ROOT / "compose.learning.yaml"),
                    "--project-name", PROJECT, "--profile", "learning"]

            def compose(*parts, secret=None):
                return run([*base, *parts], env=environment, input=secret)

            if args.action in {"install", "update"}:
                print(f"Host: {platform.system()} {platform.machine()}; Docker: {info['Architecture']}, "
                      f"{info['NCPU']} CPUs, model memory ceiling {resources['RELAY_LEARNING_RESOURCE_LIMIT_MIB']} MiB. "
                      "Container route: CPU.",
                      flush=True)
                build(ROOT, environment)
            if args.action == "install":
                compose("run", "--rm", "--no-deps", "-T", "learning-config", secret=enrollment(args))
            if args.action in {"start", "install", "update"}:
                compose("run", "--rm", "--no-deps", "-T", "learning-config", "python", "-m",
                        "relay_cluster.docker_learning_worker", "check")
                compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "100", "learning-worker")
                print("Worker service started. Check the Coordinator for a fresh heartbeat and model readiness.")
            elif args.action == "status":
                compose("ps", "-a")
            elif args.action == "logs":
                compose("logs", "-f", "learning-worker")
            elif args.action == "stop":
                compose("stop", "learning-worker", "learning-model")
            elif args.action == "remove":
                compose("down")
                if args.forget:
                    run(["docker", "volume", "rm", PROJECT + "_enrollment"], env=environment)
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired, subprocess.CalledProcessError):
        print("Docker or Git could not complete the operation. Check Docker Desktop/Engine and the local checkout.",
              file=sys.stderr)
        return 1
    except (ValueError, EOFError) as error:
        # Avoid echoing a file or untrusted response if its contents are malformed.
        if isinstance(error, json.JSONDecodeError):
            print("Invalid Docker response or connection details.", file=sys.stderr)
        else:
            print(str(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

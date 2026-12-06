"""Worker-only image entry point; enroll without publishing credentials in Docker metadata."""

import argparse
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import NamedTemporaryFile
from time import monotonic

import httpx

from models.hardware import NativeHardwareProbe, OllamaInventory, _linux_meminfo, _pressure

from .client import CoordinatorDenied, CoordinatorUnavailable, LeaseLost, WORKER_ID, _bad_number, _pairs, coordinator_origin
from .learning_worker import PROFILES, _CONTEXT_TOKENS, model_fits
from .worker import Settings, Worker, _integer, _run
from .worker_tasks import eligible_model_name, hardware_summary

CONFIG = Path("/worker-state/connection.json")
IMAGE_REVISION = Path("/app/.relay-source-revision")
MODEL_ENDPOINT = "http://127.0.0.1:11434/v1"
_CONFIG_LIMIT = 4096
_WATCHDOG_MIN_FREE_MIB = 512


def connection(raw):
    try:
        if not raw or len(raw) > _CONFIG_LIMIT:
            raise ValueError
        data = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_bad_number)
        if type(data) is not dict or set(data) != {"origin", "worker_id", "cluster_id", "token"}:
            raise ValueError
        data["origin"] = coordinator_origin(data["origin"])
        if (not data["origin"].startswith("https://")
                or not WORKER_ID.fullmatch(data["worker_id"])
                or not re.fullmatch(r"[a-f0-9]{32}", data["cluster_id"])
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", data["token"])):
            raise ValueError
        return data
    except (ValueError, TypeError, RecursionError):
        raise ValueError("Invalid private learning Worker connection") from None


def read_connection(path=CONFIG):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > _CONFIG_LIMIT):
            raise ValueError("Connection file is not private")
        return connection(stream.read(_CONFIG_LIMIT + 1))


def configure(raw, path=CONFIG):
    data = connection(raw)
    parent = path.parent
    info = parent.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("Connection directory is not private")
    temporary = None
    try:
        with NamedTemporaryFile(dir=parent, prefix=".connection-", delete=False) as stream:
            temporary = Path(stream.name)
            os.fchmod(stream.fileno(), 0o600)
            stream.write(json.dumps(data, separators=(",", ":")).encode())
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path, follow_symlinks=False)
        except FileExistsError:
            raise ValueError("Already configured; use start or update. Revoke the old Worker before explicit removal.") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def source_revision(path=IMAGE_REVISION):
    if path.is_symlink():
        raise ValueError("An immutable Worker image revision is required")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o222 or info.st_size != 41:
        raise ValueError("An immutable Worker image revision is required")
    value = path.read_bytes()
    if not re.fullmatch(rb"[a-f0-9]{40}\n", value):
        raise ValueError("An immutable Worker image revision is required")
    # This is local packaged provenance, not remote attestation.
    return {"sha": value[:-1].decode("ascii"), "dirty": False}


def effective_hardware(observed, model_ceiling, engine_available, model_cores):
    # The control process has its own small cgroup. It must not claim that
    # cgroup's capacity for Ollama, which runs in a separate sibling cgroup.
    # Respect measured engine/VM headroom and the model's hard cap; no fallback
    # assumes memory when the VM does not report it.
    available = None if engine_available is None else max(0, min(engine_available - 768, model_ceiling))
    pressure, source = observed.pressure, observed.pressure_source
    # Preserve measured system PSI and actual control-process scarcity. Only
    # reinterpret the generic host headroom heuristic: it was evaluating a
    # 768 MiB watchdog as if that same cgroup also hosted the inference engine.
    if source == "memory_headroom_estimate" and observed.memory_limit_mib is not None:
        if observed.ram_available_mib is None or observed.ram_available_mib < _WATCHDOG_MIN_FREE_MIB:
            pressure, source = "critical", "watchdog_headroom_estimate"
        elif available is not None:
            pressure = _pressure(model_ceiling, available)
            source = "docker_engine_headroom_estimate"
    cores = observed.available_cores or observed.logical_cores
    cores = min(cores, model_cores) if cores else model_cores
    # This topology is CPU only; it must never claim GPUs visible to its VM.
    return replace(observed, ram_available_mib=available, available_cores=cores, gpus=(),
                   unified_memory=None, memory_limit_mib=model_ceiling, pressure=pressure, pressure_source=source)


def docker_hardware():
    model_ceiling = _integer(os.environ.get("RELAY_LEARNING_RESOURCE_LIMIT_MIB", "8192"), 8192, 16384,
                             "model engine memory ceiling")
    model_quota = os.environ.get("RELAY_LEARNING_MODEL_CPUS", "1.5")
    if not re.fullmatch(r"[1-4](?:[.]0|[.]5)?", model_quota) or not 1 <= float(model_quota) <= 4:
        raise ValueError("Invalid model CPU ceiling")
    engine_available = None
    try:
        _, engine_available = _linux_meminfo(Path("/proc/meminfo").read_text())
    except (OSError, ValueError):
        pass
    return effective_hardware(NativeHardwareProbe()(), model_ceiling, engine_available, int(float(model_quota)))


def candidate_models(inventory, observed):
    """Select only measurements within the existing runtime fit gate; pin in Worker."""
    profile = PROFILES["balanced"]
    summary = hardware_summary(observed)
    weights = dict(inventory.weights)
    fitting = [
        name for name in inventory.installed or ()
        if eligible_model_name(name) and model_fits(inventory, name, profile, _CONTEXT_TOKENS, observed, summary)
    ]
    return tuple(sorted(set(fitting), key=lambda name: (weights[name], name))[:8])


class DockerLearningWorker(Worker):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **{**kwargs, "hardware_probe": docker_hardware})
        self._last_model_state = None
        self._last_coordinator_state = None

    async def _heartbeat(self, *, refresh=True, negotiate=True):
        if refresh and (self._inventory_stamp is None or monotonic() - self._inventory_stamp >= 30):
            installed, observed = await asyncio.gather(OllamaInventory(MODEL_ENDPOINT)(), asyncio.to_thread(self.hardware_probe))
            names = candidate_models(installed, observed)
            self.settings = replace(self.settings, models=names)
            state = ("local_inventory_unavailable" if installed.installed is None else
                     "installed_models_require_checks" if names else
                     "no_fitting_model" if installed.installed else "waiting_for_installed_model")
            if state != self._last_model_state:
                print(f"Local model status: {state}", flush=True)
                self._last_model_state = state
        receipt = await super()._heartbeat(refresh=refresh, negotiate=negotiate)
        if receipt["active"] != self._last_coordinator_state:
            print("Coordinator Worker status: " + ("active" if receipt["active"] else "paused"), flush=True)
            self._last_coordinator_state = receipt["active"]
        return receipt


async def verify_coordinator(origin, expected_cluster, *, transport=None):
    """Check the existing public identity endpoint without sending any credentials."""
    size_limit = 4096
    try:
        async with asyncio.timeout(6), httpx.AsyncClient(
                base_url=origin, timeout=4, trust_env=False, verify=True, follow_redirects=False,
                transport=transport, headers={"Accept": "application/json", "Accept-Encoding": "identity"}) as client:
            async with client.stream("GET", "/api/cluster/join/state") as response:
                if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                    raise CoordinatorUnavailable("Could not verify the Coordinator identity")
                content = bytearray()
                async for chunk in response.aiter_raw(chunk_size=4096):
                    content.extend(chunk)
                    if len(content) > size_limit:
                        raise CoordinatorUnavailable("Could not verify the Coordinator identity")
                data = json.loads(content, object_pairs_hook=_pairs, parse_constant=_bad_number)
    except (ValueError, httpx.HTTPError, TimeoutError, RecursionError):
        raise CoordinatorUnavailable("Could not verify the Coordinator identity") from None
    if type(data) is not dict or data.get("cluster_id") != expected_cluster or data.get("protocol") != 1:
        raise CoordinatorDenied("Coordinator identity does not match the invitation")


async def serve(data, once):
    await verify_coordinator(data["origin"], data["cluster_id"])
    settings = Settings(data["origin"], data["worker_id"], data["token"], model_url=MODEL_ENDPOINT,
                        learning_profile="balanced", learning_only=True, context_tokens=_CONTEXT_TOKENS,
                        max_tokens=12000, case_seconds=60)
    await _run(settings, once, cluster_id=data["cluster_id"], revision_probe=source_revision,
               worker_class=DockerLearningWorker)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", choices=("serve", "configure", "check"), default="serve")
    parser.add_argument("--once", action="store_true", help="Check one bounded Worker poll")
    args = parser.parse_args(argv)
    try:
        if args.action == "configure":
            configure(sys.stdin.buffer.read(_CONFIG_LIMIT + 1))
            print("Private learning Worker connection saved.")
        else:
            data = read_connection()
            source_revision()
            if args.action == "serve":
                asyncio.run(serve(data, args.once))
            else:
                print("Worker is configured; this is not a live readiness check.")
    except (FileNotFoundError, PermissionError, OSError):
        print("Private Worker configuration or image revision unavailable.", file=sys.stderr)
        return 1
    except (ValueError, CoordinatorDenied, CoordinatorUnavailable, LeaseLost) as error:
        print(str(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Measured host and checkout identity for single-host experiments and policies."""

import re
import subprocess

from lab.local_inventory import inspect_inventory
from lab.learning.contracts import identity


def clean_revision(root):
    if not (root / ".git").exists():
        return None
    git = ["git", "-c", "core.fsmonitor=false", "-C", str(root)]
    try:
        sha = subprocess.run(
            [*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=4
        ).stdout.strip()
        dirty = subprocess.run(
            [*git, "status", "--porcelain"], capture_output=True, check=True, timeout=4
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return sha if re.fullmatch(r"[a-f0-9]{40}", sha) and not dirty else None


def model_digest(gateway, model):
    try:
        pins, _ = inspect_inventory(gateway.settings.local_url, (model,))
        return pins.get(model)
    except ValueError:
        return None


def hardware_scope(resources):
    hardware = resources.describe()["hardware"] if resources else None
    if not hardware or not all(hardware[k] for k in ("cpu", "logical_cores", "ram_total_mib", "arch", "os")):
        return None
    devices = [
        {key: gpu[key] for key in ("name", "backend", "total_mib", "cores")} for gpu in hardware["gpus"]
    ]
    device = {key: hardware[key] for key in ("cpu", "logical_cores", "physical_cores", "unified_memory")}
    device.update(installed_ram_mib=hardware["ram_total_mib"], gpus=devices)
    return {
        "cpu_cores": hardware["available_cores"] or hardware["logical_cores"],
        "ram_mib": hardware["memory_limit_mib"] or hardware["ram_total_mib"],
        "vram_mib": max((gpu["total_mib"] or 0 for gpu in devices), default=0),
        "os": hardware["os"],
        "arch": hardware["arch"],
        "device_digest": identity(device),
    }

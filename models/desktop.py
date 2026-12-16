"""Minimal, opt-in Mac observations for a Desktop process behind the private broker."""

import asyncio
from collections import deque
import os
import platform
import re
import threading
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .hardware import (
    Hardware, MIB, _command, _mac_available, _mac_power, _mac_pressure, _mac_thermal, _sysctl,
)


ENVELOPE = "configured_inference_envelope"
MEASURED = "private_broker_mac_unified_memory"
FALLBACK_MIB = 8192
FALLBACK_CONTEXT = 4096
MAX_AGE_MS = 5000


def envelope(memory_mib):
    return Hardware("Darwin", "unknown", ram_total_mib=memory_mib, ram_available_mib=memory_mib,
                    memory_limit_mib=memory_mib, unified_memory=True, pressure_source=ENVELOPE)


class _Sample(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: Literal["mac_unified_v1"]
    sampled_at_ms: int = Field(gt=0)
    total_mib: int = Field(ge=1024, le=1_000_000)
    available_mib: int = Field(ge=0, le=1_000_000)
    cores: int = Field(ge=1, le=1024)
    power: Literal["ac", "battery"]
    pressure: Literal["normal", "constrained", "critical"]
    thermal: Literal["nominal", "fair", "serious", "critical"]
    swapout_mib: int = Field(ge=0)


class MacDesktopSampler:
    """Runs on the full Mac broker. Takes no paths, commands or project inputs."""

    def __init__(self):
        self._lock = threading.Lock()
        self._swaps = deque(maxlen=62)

    def _swapout_mib(self, stats):
        page = re.search(r"page size of (\d+) bytes", stats)
        pages = re.search(r"^Swapouts:\s+(\d+)\.", stats, re.MULTILINE)
        if not page or not pages:
            return None
        value = int(page[1]) * int(pages[1])
        now = int(time.monotonic())
        # Keep one starting count per second and one preceding the window.
        # A gap in observations can overcount, never hide intervening swaps.
        while len(self._swaps) > 1 and self._swaps[1][0] <= now - 60:
            self._swaps.popleft()
        if self._swaps and value < self._swaps[-1][1]:
            self._swaps.clear()
            return None
        if not self._swaps or self._swaps[-1][0] != now:
            self._swaps.append((now, value))
        return (value - self._swaps[0][1] + MIB - 1) // MIB

    def __call__(self):
        if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
            return None
        with self._lock:
            measured = time.time_ns() // 1_000_000
            total = (_sysctl("hw.memsize", numeric=True) or 0) // MIB
            stats = _command("/usr/bin/vm_stat")
            available = _mac_available(stats)
            pressure, _ = _mac_pressure(total, available, require_kernel=True)
            power, _ = _mac_power(_command("/usr/bin/pmset", "-g", "batt"))
            try:
                return _Sample(version="mac_unified_v1", sampled_at_ms=measured, total_mib=total,
                               available_mib=available, cores=os.cpu_count(), power=power,
                               thermal=_mac_thermal(), pressure=pressure,
                               swapout_mib=self._swapout_mib(stats)).model_dump()
            except ValidationError:
                return None


class DesktopProbe:
    """Use only a fresh, typed reply from the application-bound private broker."""

    def __init__(self, ceiling_mib):
        self.ceiling_mib = ceiling_mib
        self.fallback = envelope(min(ceiling_mib or FALLBACK_MIB, FALLBACK_MIB))
        self.fetch = None
        self.state = "not_sampled"
        self.no_recent_swap = False
        self._valid_until = None

    @property
    def stale(self):
        return self._valid_until is not None and time.monotonic() >= self._valid_until

    @property
    def needs_sample(self):
        # Leave time for synchronous prompt shaping. Dispatch still obtains
        # a separate, fresh observation under the resource lease.
        return self._valid_until is None or time.monotonic() + 1 >= self._valid_until

    def _unavailable(self, reason):
        self.state = reason
        self.no_recent_swap = False
        self._valid_until = None
        return self.fallback

    async def read(self):
        if self.fetch is None:
            return self._unavailable("no_broker")
        try:
            async with asyncio.timeout(2):
                raw = await self.fetch()
        except (OSError, RuntimeError):
            return self._unavailable("unavailable")
        if raw is None:
            return self._unavailable("unavailable")
        try:
            sample = _Sample.model_validate(raw)
        except ValidationError:
            return self._unavailable("invalid")
        if sample.available_mib > sample.total_mib:
            return self._unavailable("invalid")
        age_ms = time.time_ns() // 1_000_000 - sample.sampled_at_ms
        if not -1000 <= age_ms < MAX_AGE_MS:
            return self._unavailable("stale")
        self._valid_until = time.monotonic() + (MAX_AGE_MS - max(0, age_ms)) / 1000
        limit = min(sample.total_mib, self.ceiling_mib or sample.total_mib)
        self.state = "measured"
        self.no_recent_swap = sample.swapout_mib == 0
        if sample.pressure != "normal":
            self.state = "pressure"
        elif sample.thermal in {"serious", "critical"}:
            self.state = "thermal"
        elif sample.swapout_mib > 512:
            self.state = "swap_activity"
        elif sample.power == "battery":
            self.state = "battery"
            limit = min(limit, FALLBACK_MIB)
        return Hardware("Darwin", "arm64", ram_total_mib=sample.total_mib, ram_available_mib=sample.available_mib,
                        logical_cores=sample.cores, memory_limit_mib=limit, unified_memory=True, power=sample.power,
                        pressure=sample.pressure, thermal=sample.thermal, pressure_source=MEASURED)

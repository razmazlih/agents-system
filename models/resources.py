"""Host policy and event-loop-local admission for shared inference resources."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, replace

from .budget import ModelError
from .desktop import DesktopProbe, ENVELOPE, FALLBACK_CONTEXT, FALLBACK_MIB, MEASURED, envelope
from .hardware import GPU, Hardware, Inventory, NativeHardwareProbe, OllamaInventory


GIB_MIB = 1024
MODES = ("auto", "eco", "balanced", "performance", "maximum-intelligence")
ENGINES = ("auto", "ollama", "vllm", "llama.cpp", "mlx", "compatible")


@dataclass(frozen=True)
class Profile:
    label: str
    reference_mib: int
    calls: int


PROFILES = {
    "T0": Profile("Low memory", 0, 1),
    "T1": Profile("Lightweight", 16 * GIB_MIB, 1),
    "T2": Profile("Balanced", 24 * GIB_MIB, 2),
    "T3": Profile("Advanced", 48 * GIB_MIB, 3),
    "T4": Profile("Professional", 96 * GIB_MIB, 4),
    "T5": Profile("AI Server", 192 * GIB_MIB, 8),
}


def _minimum_known(values):
    values = tuple(value for value in values if value is not None)
    return min(values) if values else None


def _accelerator(hardware, engine):
    compatible = {
        "ollama": {"metal", "cuda", "rocm"}, "vllm": {"cuda", "rocm"},
        "mlx": {"metal"}, "llama.cpp": {"metal", "cuda", "rocm"},
        "auto": set(), "compatible": set(),
    }
    cards = tuple(gpu for gpu in hardware.gpus if gpu.backend in compatible[engine])
    if hardware.unified_memory and engine in {"ollama", "mlx", "llama.cpp"}:
        # Apple Silicon has one memory pool. A missing display probe does not
        # turn that pool into a dedicated GPU allocation.
        return "host", None
    with_vram = tuple(gpu for gpu in cards if gpu.total_mib is not None)
    gpu = max(with_vram, key=lambda card: (card.total_mib, card.available_mib or 0), default=None)
    return ("gpu", gpu) if gpu else (None, None)


def choose_profile(hardware, engine):
    """Account for accessible accelerator memory, host/cgroup headroom and CPU-only execution."""
    total = _minimum_known((hardware.ram_total_mib, hardware.memory_limit_mib))
    pool, gpu = _accelerator(hardware, engine)
    if pool == "gpu":
        total = _minimum_known((total, gpu.total_mib))
    if total is None:
        return "T0"
    if pool is None:
        # CPU-only default: a large RAM allocation cannot establish GPU-class
        # latency. CPU models may still use RAM within the live memory budget.
        total = min(total, PROFILES["T2"].reference_mib)
    if (hardware.available_cores or hardware.logical_cores or 1) < 4:
        total = min(total, PROFILES["T1"].reference_mib)
    return next(name for name, profile in reversed(PROFILES.items()) if total >= profile.reference_mib)


_DESKTOP_SOURCES = (ENVELOPE, MEASURED)


def inference_probe(scope, memory_mib, execution, *, desktop_telemetry=False):
    if scope == "process_host":
        return NativeHardwareProbe()
    if scope == "desktop_host":
        # Linux cgroups describe the VM, not native Ollama on the Mac.
        if desktop_telemetry:
            return DesktopProbe(memory_mib)
        return lambda: envelope(memory_mib)
    native = NativeHardwareProbe(ignore_process_limits=True)

    def probe():
        hardware = native()
        gpus = hardware.gpus
        if execution == "gpu" and not gpus:
            # Compose attaches the accelerator to Ollama, not to the backend.
            gpus = (GPU("Configured inference device", "cuda", memory_mib, memory_mib),)
        elif execution == "cpu":
            gpus = ()
        return replace(hardware, gpus=gpus, memory_limit_mib=memory_mib,
                       pressure_source="vm_headroom_and_configured_inference_envelope")

    return probe


class ResourceUnavailable(ModelError):
    """A local model request cannot safely start within its limits."""


# A bounded set of resumable bookmarks. Evicting an entry here drops a waiting
# bookmark, never a resident model of another process.
MAX_RECOVERY_POINTS = 32


@dataclass(frozen=True)
class RecoveryPoint:
    """A resumable bookmark for a local call blocked by resource pressure.

    It records the exact request and the caller's original deadline so a later
    resume can re-measure without silently extending the budget. It is a hint
    to wait, never a lease and never authority to unload another process's model.
    """

    model: str
    weight_mib: int
    context_tokens: int
    kv_mib_per_1k: int
    execution: str
    context_limit: int | None
    deadline: float
    reason: str
    token: str

    @property
    def expired(self):
        return time.monotonic() >= self.deadline


@dataclass(frozen=True, eq=False)
class _Reservation:
    model: str
    pool: str
    weight: int
    extra_weight: int
    workspace: int
    retain: bool
    context_tokens: int
    context_limit: int
    kv_mib_per_1k: int
    execution: str


class ResourceManager:
    """One manager per serving gateway. Every local request reserves before dispatch."""

    def __init__(self, *, mode="auto", profile=None, memory_limit_mib=1_000_000,
                 engine="ollama", endpoint=None, parallel_limit=None, context_limit=None,
                 loaded_limit=1, engine_parallel=None, probe=None, inventory=None,
                 refresh_seconds=5, recovery_seconds=25):
        if mode not in MODES or profile is not None and profile not in PROFILES or engine not in ENGINES:
            raise ValueError("Invalid adaptive model mode, hardware profile or inference engine")
        if (type(memory_limit_mib) is not int or not 1 <= memory_limit_mib <= 1_000_000
                or parallel_limit is not None and (type(parallel_limit) is not int or not 1 <= parallel_limit <= 128)
                or context_limit is not None and (type(context_limit) is not int or not 256 <= context_limit <= 2_000_000)
                or engine_parallel is not None and (type(engine_parallel) is not int or not 1 <= engine_parallel <= 128)
                or type(loaded_limit) is not int or not 1 <= loaded_limit <= 128):
            raise ValueError("Invalid adaptive model resource limit")
        self.mode = mode
        self.profile_override = profile
        self.memory_limit_mib = memory_limit_mib
        self.engine = engine
        self.parallel_limit = parallel_limit
        self._context_limit = context_limit
        self.loaded_limit = loaded_limit
        self.engine_parallel = engine_parallel
        self._probe = probe or NativeHardwareProbe()
        self._desktop = probe if isinstance(probe, DesktopProbe) else None
        self._last_measured_headroom = None
        self._inventory = inventory
        if inventory is None and endpoint and engine == "ollama":
            self._inventory = OllamaInventory(endpoint)
        self._refresh_seconds = refresh_seconds
        self._recovery_seconds = recovery_seconds
        self._hardware: Hardware | None = None
        self._models = Inventory()
        self._refreshed_at = float("-inf")
        self._health = "normal"
        self._recovery_since: float | None = None
        self._leases: dict[_Reservation, _Reservation] = {}
        self._changed = asyncio.Event()
        self._refresh_lock = asyncio.Lock()
        self._queued = 0
        self._recovery_points: dict[str, RecoveryPoint] = {}
        self._recovery_seq = 0

    def bind_desktop_telemetry(self, fetch):
        if self._desktop is None or self._hardware is not None or self._desktop.fetch is not None:
            raise ValueError("Desktop telemetry must be enabled and bound once at startup")
        self._desktop.fetch = fetch

    @property
    def planning_refresh_due(self):
        if self._desktop is not None:
            return self._desktop.needs_sample
        # After a long generation the native inventory may have expired.
        # Reobserve it before sizing, never extend a stale residency credit.
        return time.monotonic() - self._refreshed_at >= self._refresh_seconds

    @property
    def context_limit(self):
        if self._desktop and (self._hardware is None or self._desktop.stale
                              or self._hardware.memory_limit_mib <= FALLBACK_MIB):
            return min(self._context_limit or FALLBACK_CONTEXT, FALLBACK_CONTEXT)
        return self._context_limit

    @context_limit.setter
    def context_limit(self, value):
        self._context_limit = value

    @property
    def detected_profile(self):
        return choose_profile(self._hardware, self.engine) if self._hardware is not None else None

    @property
    def profile(self):
        detected = self.detected_profile
        override = self.profile_override
        if detected is None or override is None:
            return detected
        return min(detected, override)

    def _notify(self):
        self._changed.set()
        self._changed = asyncio.Event()

    async def refresh(self):
        async with self._refresh_lock:
            # Recheck desktop residency and headroom even between short calls
            # and when a queued request acquires a slot.
            if (time.monotonic() - self._refreshed_at < self._refresh_seconds
                    and self._hardware.pressure_source not in _DESKTOP_SOURCES):
                return
            previous = self._hardware, self._models, self._health
            models = self._models
            if self._inventory:
                # Inventory may be absent or slow. Its absence cannot erase a
                # recent critical local reading or permit a cloud-only tag.
                try:
                    async with asyncio.timeout(2):
                        models = await self._inventory()
                except TimeoutError:
                    models = Inventory()
            # Publish a complete pair. A partial refresh must never pair a new
            # capacity with stale residency while another coroutine is routing.
            self._hardware = await self._desktop.read() if self._desktop else await asyncio.to_thread(self._probe)
            if self._desktop and self._hardware.pressure_source == MEASURED:
                physical_reserve = max(GIB_MIB, self._hardware.ram_total_mib // 8)
                self._last_measured_headroom = max(0, self._hardware.ram_available_mib - physical_reserve)
            self._models = models
            now = time.monotonic()
            self._refreshed_at = now
            self._update_health(now)
            # Small changes to the sampled RAM must not wake all queued calls
            # in a loop. A desktop lease release always wakes the next waiter.
            if (previous != (self._hardware, self._models, self._health)
                    and not (self._desktop and self._leases and self.parallelism == 1)):
                self._notify()

    def _update_health(self, now):
        hw = self._hardware
        if self._desktop and self._desktop.state in {"pressure", "thermal", "swap_activity"}:
            observed = "critical"
        elif self._desktop and hw.pressure_source == ENVELOPE and self._health == "critical":
            # Losing the sensor cannot establish recovery from a known hazard.
            observed = "critical"
        elif hw.pressure == "critical" or hw.thermal == "critical":
            observed = "critical"
        elif hw.pressure == "constrained" or hw.thermal in {"fair", "serious"}:
            observed = "constrained"
        else:
            observed = "normal"
        severity = {"normal": 0, "constrained": 1, "critical": 2}
        if severity[observed] >= severity[self._health]:
            self._health = observed
            self._recovery_since = None
        elif self._recovery_since is None:
            self._recovery_since = now
        elif now - self._recovery_since >= self._recovery_seconds:
            self._health = observed
            self._recovery_since = None

    @property
    def parallelism(self):
        if self.profile is None or self._health == "critical" or self._desktop and self._desktop.stale:
            return 0
        count = PROFILES[self.profile].calls
        on_battery = self._hardware.power == "battery"
        if self._desktop or self.mode == "eco" or self._health == "constrained" or on_battery and self.mode == "auto":
            count = 1
        if self.mode in {"auto", "balanced"}:
            count = max(1, (count + 1) // 2)
        if self._hardware.thermal == "serious":
            count = min(count, 1)
        return min(count, self.parallel_limit or count, self.engine_parallel or count)

    @property
    def inventory(self):
        return self._models

    def installed(self, model):
        return None if self._models.installed is None else model in self._models.installed

    def loaded(self, model):
        return self._resident(model) is not None

    def _resident(self, model):
        return next((item for item in self._models.loaded or () if item.name == model), None)

    def _is_local(self, model):
        if self._inventory is None:
            # Compatible engines without an inventory API use operator-supplied names.
            return True
        return self.installed(model) is True

    def _pool(self, execution):
        hardware = self._hardware
        pool, gpu = _accelerator(hardware, self.engine)
        if execution == "gpu" and pool is None:
            return None, None, None
        if pool == "gpu" and execution != "cpu":
            # A single GPU's memory is a bounded allocator. Concurrent CPU
            # inference cannot gain additional memory from this pool.
            return pool, gpu.total_mib, gpu.available_mib
        return "host", _minimum_known((hardware.ram_total_mib, hardware.memory_limit_mib)), hardware.ram_available_mib

    def _configured_cap(self, total, reserve):
        ratio = {"auto": 85, "eco": 65, "balanced": 85, "performance": 90,
                 "maximum-intelligence": 90}[self.mode]
        cap = min(total - reserve, total * ratio // 100, self.memory_limit_mib)
        if self.profile_override and self.profile_override < self.detected_profile:
            # An override can only constrain the automatic result.
            next_tier = f"T{int(self.profile_override[1]) + 1}"
            cap = min(cap, PROFILES[next_tier].reference_mib * ratio // 100)
        return cap

    def _limits(self, execution):
        if self._hardware is None or self.parallelism <= 0:
            return None, 0, 0
        pool, total, available = self._pool(execution)
        if not total or available is None:
            # An unmeasured pool cannot demonstrate safe admission in adaptive mode.
            return pool, 0, 0
        if pool == "gpu":
            reserve = min(2 * GIB_MIB, max(512, total // 20))
        else:
            reserve = max(GIB_MIB, total // 8)
        cap = self._configured_cap(total, reserve)
        if self._health == "constrained":
            cap = min(cap, total // 2)
        headroom = max(0, available - reserve)
        # Neither a small operator cap nor losing telemetry may erase a
        # tighter physical headroom observation. Only a fresh sample clears it.
        if self._last_measured_headroom is not None:
            headroom = min(headroom, self._last_measured_headroom)
        if pool == "gpu" and self._hardware.ram_available_mib is not None:
            # GPU serving still has a host process, so avoid new starts with no
            # host workspace even if the card is mostly empty.
            headroom = min(headroom, max(0, self._hardware.ram_available_mib - 1024) * 4)
        return pool, max(0, cap), headroom

    def thermal_observation(self, profile, context, *, lease=None):
        """A hint to wait, never a lease. Only a confirmed, single warm desktop runner qualifies."""
        hw, desk = self._hardware, self._desktop
        if (not desk or not hw or desk.state != "measured" or desk.stale or not desk.no_recent_swap
                or hw.power != "ac" or hw.pressure != "normal" or hw.thermal not in {"nominal", "fair"}
                or self._health == "critical" or any(active is not lease for active in self._leases)
                or self._queued or self.engine_parallel != 1
                or self.engine != "ollama" or not hw.unified_memory or not profile.digest
                or self._models.loaded_digests != ((profile.name, profile.digest),)
                or len(self._models.loaded or ()) != 1):
            return None
        runner = self._resident(profile.name)
        if (not runner or runner.runner != "mlx" or runner.context_tokens != context
                or runner.vram_mib != runner.size_mib or not dict(self._models.weights).get(profile.name)):
            return None
        pool, total, _ = self._pool(profile.execution)
        if pool != "host" or not total or runner.size_mib <= total // 2:
            return None
        # Only wait for a cap that can recover. Account for a full unchanged
        # wire window and the fresh workspace even when residency earns credit.
        weight = max(runner.size_mib, profile.memory_mib, dict(self._models.weights)[profile.name])
        required = 256 + (context * profile.kv_mib_per_ktoken + 1023) // 1024
        _, _, headroom = self._limits(profile.execution)
        if (weight + required > self._configured_cap(total, max(GIB_MIB, total // 8))
                or weight - runner.size_mib + required > headroom):
            return None
        return self._health

    def _reservation(self, model, weight_mib, context_tokens, kv_mib_per_1k, execution, context_limit=None):
        if (type(weight_mib) is not int or weight_mib <= 0 or type(context_tokens) is not int
                or context_tokens < 1 or type(kv_mib_per_1k) is not int or not 0 <= kv_mib_per_1k <= 32768
                or context_limit is not None and (type(context_limit) is not int or context_limit < 1)):
            return None
        window = _minimum_known((self.context_limit, context_limit)) or context_tokens
        if context_tokens > window:
            return None
        pool, cap, headroom = self._limits(execution)
        if pool is None:
            return None
        desktop = self._hardware.pressure_source in _DESKTOP_SOURCES
        if desktop:
            # The aggregate inference cap includes idle runners. Measured
            # headroom already excludes their allocated bytes.
            if self._models.loaded is None:
                return None
            cap -= sum(item.size_mib for item in self._models.loaded if item.name != model)
        resident = self._resident(model)
        observed_weights = dict(self._models.weights).get(model, 0)
        # Disk inventory is an observed lower bound, useful if a configured tag
        # has grown or points to a heavier quantization.
        weight = max(weight_mib, observed_weights)
        # Ollama MLX reports maximum model context in /api/ps. Its KV cache
        # grows as tokens are processed, so reserve for the requested envelope.
        resident_context = resident.context_tokens if resident and resident.runner != "mlx" else None
        if resident:
            weight = max(weight, resident.size_mib)
        credit = 0
        if resident and time.monotonic() - self._refreshed_at < self._refresh_seconds:
            if pool == "host" and self._hardware.unified_memory:
                credit = observed_weights
                if (self.engine == "ollama" and resident.runner == "mlx" and observed_weights
                        and resident.vram_mib == resident.size_mib
                        and window == resident.context_tokens):
                    # Reported MLX residency is already reflected in unified-memory
                    # headroom. Still reserve new workspace and charge the full cap.
                    credit = resident.size_mib
            elif pool == "gpu" and len(self._hardware.gpus) == 1 and resident.vram_mib == resident.size_mib:
                credit = observed_weights
            elif pool == "host" and resident.vram_mib == 0:
                credit = observed_weights
            credit = min(credit, resident.size_mib)
        parallel = self.engine_parallel or 1
        if self._desktop and self._hardware.pressure_source == MEASURED and kv_mib_per_1k:
            # Invert the same workspace bound used below. The full prompt
            # and minimum output still have to fit the selected wire window.
            free_kv = min(cap - weight, headroom - (weight - credit)) - 256
            window = min(window, free_kv * 1024 // (parallel * kv_mib_per_1k))
            if resident and credit > observed_weights and window != resident.context_tokens:
                # Full MLX credit requires the actual wire window to match.
                # Shrinking after a queue refresh invalidates that assumption.
                credit = observed_weights
                free_kv = min(cap - weight, headroom - (weight - credit)) - 256
                window = min(window, free_kv * 1024 // (parallel * kv_mib_per_1k))
            if window < max(512, context_tokens):
                return None
            if resident and resident.runner != "mlx" and not resident_context:
                # With no preallocation reading, retain the configured floor.
                resident_context = (self.context_limit or window) * parallel
        # Preallocated runners can retain a larger workspace after downsizing.
        context = max(window * parallel, resident_context or 0)
        workspace = 256 + (context * kv_mib_per_1k + 1023) // 1024
        # A desktop runner can retain its entire workspace. At the next
        # admission its reported size becomes the weight floor, and the next
        # call still needs its own workspace. Avoid stranding a cold runner.
        retain = not desktop or (weight + 2 * workspace <= cap and weight - credit + 2 * workspace <= headroom)
        lease = _Reservation(model, pool, weight, max(0, weight - credit), workspace, retain,
                             context_tokens, window, kv_mib_per_1k, execution)
        if weight + workspace > cap or lease.extra_weight + workspace > headroom:
            return None
        return lease

    def context_window(self, model, weight_mib, maximum, kv_mib_per_1k=128, *, execution="auto"):
        """Preview a smaller feasible Ollama window. No fit still needs an admission denial."""
        if self._desktop is None:
            return maximum
        maximum = min(maximum, self.context_limit or maximum)
        lease = self._reservation(model, weight_mib, min(maximum, 512), kv_mib_per_1k, execution, maximum)
        return lease.context_limit if lease else maximum

    def fits(self, model, weight_mib, context_tokens, kv_mib_per_1k=128, *, execution="auto", context_limit=None):
        """Suitability independent of the current queue. A lease still runs the atomic check."""
        if not self._is_local(model):
            return False
        return self._reservation(model, weight_mib, context_tokens, kv_mib_per_1k, execution, context_limit) is not None

    def _has_capacity(self, requested, execution, *, replacing=None):
        active = [value for ticket, value in self._leases.items() if ticket is not replacing]
        if len(active) >= self.parallelism:
            return False
        if any(lease.pool != requested.pool for lease in active):
            return False
        distinct = {(item.model, item.pool) for item in active}
        if (requested.model, requested.pool) not in distinct and len(distinct) >= self.loaded_limit:
            return False
        _, cap, headroom = self._limits(execution)
        weights, pending = {}, {}
        if self._hardware.pressure_source in _DESKTOP_SOURCES:
            # Include idle runners and merge active ones by name with their leases.
            if self._models.loaded is None:
                return False
            weights.update((item.name, item.size_mib) for item in self._models.loaded)
        workspace = 0
        for lease in [*active, requested]:
            weights[lease.model] = max(weights.get(lease.model, 0), lease.weight)
            pending[lease.model] = max(pending.get(lease.model, 0), lease.extra_weight)
            workspace += lease.workspace
        return sum(weights.values()) + workspace <= cap and sum(pending.values()) + workspace <= headroom

    def recheck(self, lease):
        """Renew a ticket after refresh and return the admitted retry window."""
        if lease not in self._leases or not self._is_local(lease.model):
            return None
        current = self._reservation(lease.model, lease.weight, lease.context_tokens,
                                    lease.kv_mib_per_1k, lease.execution, self._leases[lease].context_limit)
        if current is None or not self._has_capacity(current, lease.execution, replacing=lease):
            return None
        self._leases[lease] = current
        return current

    @asynccontextmanager
    async def reserve(self, model, weight_mib, context_tokens, kv_mib_per_1k=128, *, deadline, execution="auto",
                      context_limit=None):
        self._queued += 1
        try:
            try:
                async with asyncio.timeout(max(0, deadline - time.monotonic())):
                    while True:
                        await self.refresh()
                        if time.monotonic() >= deadline:
                            raise ResourceUnavailable("Local model resource queue deadline reached")
                        lease = self._reservation(model, weight_mib, context_tokens, kv_mib_per_1k, execution,
                                                  context_limit)
                        if not self._is_local(model) or lease is None:
                            raise ResourceUnavailable("Local model does not fit current resources")
                        if self._has_capacity(lease, execution):
                            self._leases[lease] = lease
                            break
                        await self._changed.wait()
            except TimeoutError:
                raise ResourceUnavailable("Local model resource queue deadline reached") from None
        finally:
            self._queued -= 1
        try:
            yield lease
        finally:
            del self._leases[lease]
            self._notify()

    def _purge_recoveries(self):
        """Drop expired bookmarks. This never touches a resident model."""
        now = time.monotonic()
        for token in [token for token, point in self._recovery_points.items() if now >= point.deadline]:
            del self._recovery_points[token]

    def capture_recovery(self, model, weight_mib, context_tokens, kv_mib_per_1k, execution, context_limit,
                         deadline, reason):
        """Hold a resumable bookmark while a blocked call waits for capacity."""
        self._purge_recoveries()
        while len(self._recovery_points) >= MAX_RECOVERY_POINTS:
            # Evict the oldest bookmark, never another process's resident model.
            del self._recovery_points[next(iter(self._recovery_points))]
        self._recovery_seq += 1
        point = RecoveryPoint(model, weight_mib, context_tokens, kv_mib_per_1k, execution, context_limit,
                              deadline, reason, f"rp-{self._recovery_seq}")
        self._recovery_points[point.token] = point
        return point

    def recovery_point(self, token):
        return self._recovery_points.get(token)

    def discard_recovery(self, token):
        self._recovery_points.pop(token, None)

    @property
    def pending_recoveries(self):
        """Resumable bookmarks held by blocked calls. Never resident models."""
        return tuple(self._recovery_points.values())

    @asynccontextmanager
    async def reserve_with_recovery(self, model, weight_mib, context_tokens, kv_mib_per_1k=128, *, deadline,
                                    execution="auto", context_limit=None):
        """Measure before dispatch and hold a recovery point while blocked.

        A request that can never fit is rejected without a bookmark. A request
        blocked by another process's active lease keeps a RecoveryPoint and
        waits for that lease to release. Waiting never unloads the other
        process's resident model and never extends the caller's deadline; the
        bookmark carries the original deadline unchanged. When the blocking
        lease is released the held request resumes from its bookmark.
        """
        self._queued += 1
        point = None
        try:
            try:
                async with asyncio.timeout(max(0, deadline - time.monotonic())):
                    while True:
                        await self.refresh()
                        if time.monotonic() >= deadline:
                            raise ResourceUnavailable("Local model resource queue deadline reached")
                        lease = self._reservation(model, weight_mib, context_tokens, kv_mib_per_1k, execution,
                                                  context_limit)
                        if not self._is_local(model) or lease is None:
                            raise ResourceUnavailable("Local model does not fit current resources")
                        if self._has_capacity(lease, execution):
                            self._leases[lease] = lease
                            if point is not None:
                                self.discard_recovery(point.token)
                            break
                        if point is None:
                            point = self.capture_recovery(model, weight_mib, context_tokens, kv_mib_per_1k,
                                                          execution, context_limit, deadline, "resource_pressure")
                        await self._changed.wait()
            except TimeoutError:
                raise ResourceUnavailable("Local model resource queue deadline reached") from None
        finally:
            self._queued -= 1
        try:
            yield lease
        finally:
            del self._leases[lease]
            self._notify()

    def describe(self):
        if self._hardware:
            pool, cap, headroom = self._limits("auto")
        else:
            pool, cap, headroom = None, 0, 0
        return {
            "hardware": asdict(self._hardware) if self._hardware is not None else None,
            **({"desktop_telemetry": "stale" if self._desktop.stale else self._desktop.state,
                "requested_context_limit": self._context_limit} if self._desktop else {}),
            "detected_profile": self.detected_profile, "profile": self.profile,
            "profile_label": PROFILES[self.profile].label if self.profile else None,
            "profile_override": self.profile_override, "mode": self.mode,
            "health": self._health if self._hardware else None,
            "engine": self.engine, "context_limit": self.context_limit, "engine_parallel": self.engine_parallel,
            "parallelism": self.parallelism, "parallel_limit": self.parallel_limit,
            "loaded_limit": self.loaded_limit, "active": len(self._leases), "queued": self._queued,
            "memory_pool": pool, "model_limit_mib": cap, "current_headroom_mib": headroom,
            "installed": self._models.installed,
            "loaded": None if self._models.loaded is None else [asdict(item) for item in self._models.loaded],
            "inventory_weights_mib": dict(self._models.weights),
            "inventory_quantizations": dict(self._models.quantizations),
        }

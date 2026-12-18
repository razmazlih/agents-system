"""Fixture and transport validation for hardware-adaptive model admission."""

import asyncio
from dataclasses import replace
import time
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from models.hardware import (GPU, Hardware, Inventory, MIB, OllamaInventory, ResidentModel,
                             _linux_meminfo, _mac_available, _mac_gpu_backend, _mac_pressure)
from models.desktop import MacDesktopSampler
from models.resources import ResourceManager, ResourceUnavailable, choose_profile, inference_probe


def mac(total=65536, available=44000, **overrides):
    fields = dict(os="Darwin", arch="arm64", cpu="fixture", logical_cores=16,
                  ram_total_mib=total, ram_available_mib=available, unified_memory=True,
                  gpus=(GPU("Fixture GPU", "metal"),), thermal="nominal", pressure="normal", power="ac")
    return Hardware(**(fields | overrides))


class ProfileFixtures(unittest.TestCase):
    def test_kernel_pressure_can_tighten_but_never_loosen_native_memory_policy(self):
        for code, available, expected in ((1, 40000, "normal"), (2, 40000, "constrained"),
                                          (4, 40000, "critical"), (1, 1000, "critical")):
            with patch("models.hardware._sysctl", return_value=code):
                self.assertEqual(_mac_pressure(65536, available)[0], expected)
        with patch("models.hardware._sysctl", return_value=None):
            self.assertEqual(_mac_pressure(65536, 30000, require_kernel=True), (None, None))
            self.assertEqual(_mac_pressure(65536, 30000), ("normal", "vm_stat_headroom_estimate"))

    def test_desktop_sampler_reports_bounded_swap_activity_without_raw_host_fields(self):
        sampler = MacDesktopSampler()
        stats = ("Statistics: (page size of 16384 bytes)\n"
                 "Pages free: 1048576.\nPages inactive: 1048576.\nPages speculative: 64.\nSwapouts: {}.\n")
        with (patch("models.desktop.platform.system", return_value="Darwin"),
              patch("models.desktop.platform.machine", return_value="arm64"),
              patch("models.desktop._sysctl", return_value=65536 * MIB),
              patch("models.hardware._sysctl", return_value=1),
              patch("models.desktop._mac_thermal", return_value="nominal"),
              patch("models.desktop._command") as read):
            read.side_effect = [stats.format(1_000_000), "'AC Power' private-host-name",
                                stats.format(1_032_769), "'AC Power'", stats.format(0), "'AC Power'"]
            sample = sampler()
            self.assertEqual(set(sample), {"version", "sampled_at_ms", "total_mib", "available_mib", "cores",
                                           "power", "thermal", "pressure", "swapout_mib"})
            self.assertEqual((sample["swapout_mib"], sample["power"]), (0, "ac"))
            self.assertEqual(sampler()["swapout_mib"], 513)
            self.assertIsNone(sampler())

    def test_metal_capability_when_profiler_omits_apple_silicon_field(self):
        row = {"spdisplays_vendor": "sppci_vendor_Apple"}
        self.assertEqual(_mac_gpu_backend(row, True), "metal")
        self.assertEqual(_mac_gpu_backend(row, False), "unknown")
        self.assertEqual(_mac_gpu_backend(row | {"spdisplays_metal": "unsupported"}, True), "unknown")

    def test_every_reference_tier_on_unified_memory(self):
        for gib, expected in [(8, "T0"), (16, "T1"), (24, "T2"), (48, "T3"), (96, "T4"), (192, "T5")]:
            with self.subTest(gib=gib):
                self.assertEqual(choose_profile(mac(total=gib * 1024), "ollama"), expected)

    def test_discrete_cards_do_not_pool_vram(self):
        host = Hardware("Linux", "x86_64", logical_cores=48, ram_total_mib=256 * 1024,
                        ram_available_mib=200 * 1024, gpus=(GPU("GPU A", "cuda", 12 * 1024, 10 * 1024),
                                                           GPU("GPU B", "cuda", 12 * 1024, 10 * 1024)))
        self.assertEqual(choose_profile(host, "ollama"), "T0")
        self.assertEqual(choose_profile(host, "compatible"), "T2")

    def test_cgroup_and_cpu_limit_count_towards_profile(self):
        self.assertEqual(choose_profile(mac(memory_limit_mib=32 * 1024), "ollama"), "T2")
        self.assertEqual(choose_profile(mac(available_cores=2), "ollama"), "T1")

    def test_missing_sensors_and_probe_parsing(self):
        self.assertEqual(choose_profile(Hardware("Darwin", "arm64"), "ollama"), "T0")
        self.assertEqual(_linux_meminfo("MemTotal: 16384 kB\nMemAvailable: 8192 kB\n"), (16, 8))
        self.assertEqual(_linux_meminfo("MemTotal: 16384 kB\n"), (16, None))
        self.assertEqual(_mac_available("unexpected output"), None)
        self.assertEqual(_mac_available("Statistics: (page size of 16384 bytes)\n"
                                        "Pages free: 64.\nPages inactive: 192.\nPages speculative: 64."), 5)


class DesktopTelemetryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sample = dict(version="mac_unified_v1", sampled_at_ms=time.time_ns() // 1_000_000,
                           total_mib=65536, available_mib=38000, cores=16, power="ac",
                           pressure="normal", thermal="nominal", swapout_mib=0)
        self.residents = ()
        self.fetch = AsyncMock(return_value=self.sample)

    def manager(self, ceiling=None, *, bind=True, **limits):
        async def inventory():
            return Inventory(("small", "large", "idle"), self.residents, (("small", 3000), ("large", 17915)))
        manager = ResourceManager(probe=inference_probe("desktop_host", ceiling, "gpu", desktop_telemetry=True),
                                  inventory=inventory, context_limit=16384, recovery_seconds=0, **limits)
        if bind:
            manager.bind_desktop_telemetry(self.fetch)
        return manager

    async def test_fallback_must_not_expand_the_last_measured_tight_headroom(self):
        manager = self.manager()
        self.sample.update(available_mib=10240)
        await manager.refresh()
        for value in (self.sample, None, None):
            self.fetch.return_value = value
            await manager.refresh()
            self.assertEqual(manager.describe()["current_headroom_mib"], 2048)
            self.assertFalse(manager.fits("small", 3200, 512))
        self.fetch.return_value = dict(self.sample, available_mib=38000)
        await manager.refresh()
        self.assertTrue(manager.fits("small", 3200, 512))

    async def test_mlx_credit_tracks_the_window_after_desktop_resizing(self):
        self.sample.update(thermal="fair", available_mib=20000)
        manager = self.manager()
        self.residents = (ResidentModel("large", 29000, 29000, 16384, "mlx"),)
        await manager.refresh()
        request = ("large", 21500, 2400, 192)
        planned = manager.context_window("large", 21500, 16384, 192)
        self.assertEqual(planned, 16384)
        self.assertTrue(manager.fits(*request, context_limit=planned))
        # A warm runner grows while the request waits. The constrained cap now
        # forces a smaller wire context and incremental headroom is insufficient.
        self.residents = (ResidentModel("large", 30000, 30000, 16384, "mlx"),)
        with self.assertRaises(ResourceUnavailable):
            async with manager.reserve(*request, deadline=time.monotonic() + 1, context_limit=planned):
                self.fail("Resized wire window retained same-context credit")
        self.sample.update(available_mib=22000)
        await manager.refresh()
        # 22000 - 8192 reserve - (30000 - 17915) pending - 256 workspace.
        expected = 1467 * 1024 // 192
        self.assertEqual(manager.context_window("large", 21500, 16384, 192), expected)
        async with manager.reserve(*request, deadline=time.monotonic() + 1, context_limit=planned) as lease:
            self.assertEqual(lease.context_limit, expected)
        self.assertFalse(manager.fits("large", 21500, expected + 1, 192, context_limit=planned))

    async def test_engine_preallocation_is_not_the_number_of_client_requests(self):
        from models.settings import Settings

        settings = Settings.from_env({
            "RELAY_COMPOSE": "1", "MODEL_LOCAL_SERVICE": "docker-desktop",
            "MODEL_LOCAL_URL": "http://host.docker.internal:11434/v1", "RELAY_DESKTOP_TELEMETRY": "1",
            "MODEL_ENGINE_PARALLEL": "4", "MODEL_LOCAL_MAX_PARALLEL": "2",
        })
        policy = settings.hardware_policy
        self.sample["available_mib"] = 32000
        manager = self.manager(engine_parallel=policy.engine_parallel, parallel_limit=policy.parallel_limit)
        await manager.refresh()
        self.assertEqual(manager.parallelism, 1)
        self.assertFalse(manager.fits("large", 21500, 4096, 192))
        self.assertEqual(manager.context_window("large", 21500, 16384, 192), 2736)
        self.assertTrue(manager.fits("large", 21500, 2736, 192))
        self.assertEqual(policy.engine_parallel, 4)

    async def test_missing_broker_unknown_residency_and_invalid_readings_cannot_raise_limits(self):
        absent = self.manager(30720, bind=False)
        await absent.refresh()
        self.assertEqual(absent.describe()["desktop_telemetry"], "no_broker")
        self.assertEqual(absent.context_limit, 4096)
        for bad, reason in (
            (None, "unavailable"), (OSError(), "unavailable"), (TimeoutError(), "unavailable"),
            ({"version": "future"}, "invalid"), ({"pressure": "unknown"}, "invalid"),
            ({"available_mib": 65537}, "invalid"), ({"available_mib": True}, "invalid"),
            ({"private": "never-echo-this"}, "invalid"), ({"swapout_mib": -1}, "invalid"),
            ({"sampled_at_ms": self.sample["sampled_at_ms"] + 30000}, "stale"),
            ({"sampled_at_ms": self.sample["sampled_at_ms"] - 6000}, "stale"),
        ):
            with self.subTest(bad=bad):
                self.fetch.side_effect = [self.sample, self.sample | bad if isinstance(bad, dict) else bad]
                manager = self.manager(30720)
                await manager.refresh()
                self.assertTrue(manager.fits("large", 21500, 4096, 192))
                await manager.refresh()
                self.assertEqual(manager.describe()["desktop_telemetry"], reason)
                self.assertNotIn("never-echo-this", str(manager.describe()))
                self.assertEqual(manager.describe()["model_limit_mib"], 6963)
                self.assertEqual(manager.context_limit, 4096)
                self.assertTrue(manager.fits("small", 3200, 4096))
                self.assertFalse(manager.fits("small", 3200, 4097))
                self.assertFalse(manager.fits("large", 21500, 2048))
        self.fetch.side_effect = None
        self.residents = None
        manager = self.manager()
        await manager.refresh()
        self.assertFalse(manager.fits("small", 3200, 1024))

    async def test_hazard_stops_all_new_starts_and_sensor_loss_does_not_reset_it(self):
        for hazard in ({"pressure": "constrained"}, {"pressure": "critical"},
                       {"thermal": "serious"}, {"thermal": "critical"}, {"swapout_mib": 513}):
            with self.subTest(hazard=hazard):
                manager = self.manager()
                self.fetch.side_effect = [self.sample | hazard, None, self.sample, self.sample]
                for _ in range(3):
                    await manager.refresh()
                    self.assertEqual(manager.parallelism, 0)
                    self.assertFalse(manager.fits("small", 3200, 512))
                await manager.refresh()
                self.assertEqual(manager.parallelism, 1)
        self.fetch.side_effect = [self.sample | {"power": "battery"}]
        await manager.refresh()
        self.assertEqual(manager.context_limit, 4096)
        self.assertFalse(manager.fits("large", 21500, 1024))

    async def test_window_tracks_physical_headroom_with_operator_and_resident_floors(self):
        # 8192 MiB physical reserve + weight + 256 fixed + 768 KV = 4096 tokens.
        self.sample["available_mib"] = 8192 + 21500 + 256 + 768
        manager = self.manager(30720)
        await manager.refresh()
        self.assertEqual(manager.describe()["current_headroom_mib"], 22524)
        self.assertEqual(manager.context_window("large", 21500, 16384, 192), 4096)
        self.assertEqual(manager.context_window("large", 21500, 2048, 192), 2048)
        self.assertTrue(manager.fits("large", 21500, 4096, 192))
        self.assertFalse(manager.fits("large", 21500, 4097, 192))
        self.assertFalse(manager.fits("large", 21500, 2049, 192, context_limit=2048))
        async with manager.reserve("large", 21500, 3500, 192, deadline=time.monotonic() + 2) as lease:
            self.assertEqual((lease.context_limit, lease.workspace), (4096, 1024))
            self.assertTrue(manager.recheck(lease))
            self.assertFalse(lease.retain)
        self.assertFalse(manager.recheck(lease))
        self.sample["available_mib"] -= 17915
        # MLX reports its maximum context. Unknown and preallocated runners
        # cannot claim the same reduction if their larger workspace may persist.
        for runner, tokens, accepted in (("mlx", 262144, True), (None, 16384, False), (None, None, False)):
            with self.subTest(runner=runner, tokens=tokens):
                self.residents = (ResidentModel("large", 17915, 17915, tokens, runner),)
                await manager.refresh()
                self.assertEqual(manager.fits("large", 21500, 4096, 192), accepted)
        # Only the model's actual resident bytes can be credited.
        self.residents = (ResidentModel("large", 2100, 2100, 262144, "mlx"),)
        await manager.refresh()
        self.assertFalse(manager.fits("large", 21500, 512, 192))

    async def test_active_lease_rechecks_pressure_queue_and_other_resident_bytes(self):
        manager = self.manager(30720)
        deadline = time.monotonic() + 5
        async with manager.reserve("large", 21500, 7000, 192, deadline=deadline) as lease:
            self.assertEqual(lease.context_limit, 16384)
            self.assertTrue(manager.recheck(lease))
            self.residents = (ResidentModel("idle", 5000, 5000, 4096),)
            await manager.refresh()
            self.assertFalse(manager.recheck(lease))
            self.residents = ()
            self.sample["available_mib"] -= 1
            waiting = manager._changed
            await manager.refresh()
            self.assertFalse(waiting.is_set())
            self.assertTrue(manager.recheck(lease))
            self.sample["thermal"] = "serious"
            await manager.refresh()
            self.assertFalse(manager.recheck(lease))
        self.assertEqual(manager.describe()["active"], 0)

    async def test_queued_request_cannot_reuse_a_disappeared_context(self):
        manager = self.manager()
        deadline = time.monotonic() + 5
        waiting = asyncio.Event()
        async def sample():
            if self.fetch.await_count == 2:
                waiting.set()
            return self.sample
        self.fetch.side_effect = sample
        async def queued():
            async with manager.reserve("large", 21500, 6500, 192, deadline=deadline):
                self.fail("Queued operation used an expired measurement")

        async with manager.reserve("small", 3200, 512, deadline=deadline):
            task = asyncio.create_task(queued())
            await asyncio.wait_for(waiting.wait(), timeout=2)
            self.sample["sampled_at_ms"] -= 6000
        with self.assertRaisesRegex(ResourceUnavailable, "does not fit"):
            await task
        self.assertEqual(manager.context_limit, 4096)
        self.assertEqual(manager.describe()["queued"], 0)


class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_pressure_downshift_and_hysteresis(self):
        readings = [mac(), mac(available=512, pressure="critical"), mac(), mac()]
        manager = ResourceManager(probe=lambda: readings.pop(0), refresh_seconds=0, recovery_seconds=0)
        await manager.refresh()
        self.assertEqual(manager.profile, "T3")
        self.assertTrue(manager.fits("medium", 12_000, 4096))
        await manager.refresh()
        self.assertEqual(manager.parallelism, 0)
        self.assertFalse(manager.fits("small", 2048, 4096))
        await manager.refresh()
        self.assertEqual(manager.parallelism, 0)
        await manager.refresh()
        self.assertGreater(manager.parallelism, 0)

    async def test_unknown_sensors_keep_measured_memory_usable(self):
        manager = ResourceManager(probe=lambda: mac(thermal=None, power=None, pressure=None))
        await manager.refresh()
        self.assertTrue(manager.fits("small", 2048, 4096))
        unknown = ResourceManager(probe=lambda: mac(available=None, thermal=None, pressure=None))
        await unknown.refresh()
        self.assertFalse(unknown.fits("small", 2048, 4096))

    async def test_overrides_reduce_admission_and_engine_context_is_reserved(self):
        manager = ResourceManager(probe=mac, profile="T1", memory_limit_mib=8_000, context_limit=16_384)
        await manager.refresh()
        self.assertEqual(manager.detected_profile, "T3")
        self.assertEqual(manager.profile, "T1")
        self.assertEqual(manager.describe()["model_limit_mib"], 8_000)
        self.assertTrue(manager.fits("small", 4_000, 1024))
        self.assertFalse(manager.fits("medium", 6_000, 1024))
        self.assertFalse(manager.fits("small", 4_000, 16_385))
        upgrade = ResourceManager(probe=mac, profile="T5")
        await upgrade.refresh()
        self.assertEqual(upgrade.profile, "T3")

    async def test_live_memory_is_independent_of_installed_capacity(self):
        manager = ResourceManager(probe=lambda: mac(available=11264))
        await manager.refresh()
        self.assertTrue(manager.fits("small", 2_000, 2048))
        self.assertFalse(manager.fits("medium", 8_000, 2048))

    async def test_declared_engine_parallelism_sets_a_kv_memory_floor(self):
        manager = ResourceManager(probe=mac, memory_limit_mib=6_500,
                                  context_limit=4096, engine_parallel=4)
        await manager.refresh()
        self.assertEqual(manager.describe()["engine_parallel"], 4)
        self.assertTrue(manager.fits("small", 4000, 1024))
        self.assertFalse(manager.fits("slightly-bigger", 4500, 1024))

    async def test_shared_reservations_bound_memory_and_cancel_cleanly(self):
        manager = ResourceManager(mode="performance", probe=lambda: mac(available=19_500),
                                  parallel_limit=3, loaded_limit=3)
        deadline = time.monotonic() + 5
        entered = asyncio.Event()
        release = asyncio.Event()
        queued_entered = asyncio.Event()

        async def occupy():
            async with manager.reserve("first", 7_000, 4096, deadline=deadline):
                entered.set()
                await release.wait()

        async def wait_for_space(model):
            async with manager.reserve(model, 7_000, 4096, deadline=deadline):
                queued_entered.set()

        current = asyncio.create_task(occupy())
        await entered.wait()
        waiters = []
        try:
            waiter = asyncio.create_task(wait_for_space("second"))
            waiters.append(waiter)
            await asyncio.sleep(0)
            self.assertFalse(queued_entered.is_set())
            self.assertEqual(manager.describe()["queued"], 1)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            self.assertEqual(manager.describe()["queued"], 0)
            waiter = asyncio.create_task(wait_for_space("third"))
            waiters.append(waiter)
            await asyncio.sleep(0)
            current.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await current
            await waiter
            self.assertTrue(queued_entered.is_set())
            self.assertEqual(manager.describe()["active"], 0)
        finally:
            release.set()
            await asyncio.gather(current, *waiters, return_exceptions=True)

    async def test_queue_limit_deadline_precedes_dispatch(self):
        manager = ResourceManager(mode="eco", probe=mac)
        deadline = time.monotonic() + 5
        async with manager.reserve("small", 4000, 4096, deadline=deadline):
            with self.assertRaisesRegex(ResourceUnavailable, "queue deadline"):
                async with manager.reserve("small", 4000, 4096, deadline=time.monotonic() + 0.01):
                    self.fail("Over-parallel request entered")
        with self.assertRaisesRegex(ResourceUnavailable, "queue deadline"):
            async with manager.reserve("small", 4000, 4096, deadline=time.monotonic() - 0.01):
                self.fail("Expired request entered")

    async def test_desktop_refresh_does_not_wake_waiters_for_unchanged_inventory(self):
        async def inventory():
            return Inventory(("first",), ())
        manager = ResourceManager(probe=inference_probe("desktop_host", 8192, "gpu"), inventory=inventory)
        await manager.refresh()
        async with manager.reserve("first", 3200, 512, deadline=time.monotonic()+5):
            waiting = manager._changed
            await manager.refresh()
            self.assertFalse(waiting.is_set())
        self.assertTrue(waiting.is_set())

    async def test_desktop_envelope_includes_idle_models_between_serial_requests(self):
        # Unlike native macOS, the container cannot measure real host headroom.
        loaded = ()
        async def inventory():
            return Inventory(("first", "second", "small"), loaded)

        manager = ResourceManager(probe=inference_probe("desktop_host", 30720, "gpu"),
                                  inventory=inventory, context_limit=16384, engine_parallel=1)
        await manager.refresh()
        self.assertTrue(manager.fits("second", 17333, 2048))
        deadline = time.monotonic() + 10
        async with manager.reserve("first", 21500, 2048, 192, deadline=deadline) as lease:
            self.assertFalse(lease.retain)
            loaded = (ResidentModel("first", 18746, 18746, 16384),)
        await manager.refresh()
        self.assertFalse(manager.fits("second", 17333, 2048))
        self.assertTrue(manager.fits("first", 21500, 2048, 192))
        self.assertTrue(manager.fits("small", 3100, 2048))
        with self.assertRaises(ResourceUnavailable):
            async with manager.reserve("second", 17333, 2048, deadline=deadline):
                self.fail("The other idle runner still consumes the desktop budget")
        loaded = ()
        await manager.refresh()
        self.assertTrue(manager.fits("second", 17333, 2048))
        async with manager.reserve("second", 17333, 2048, deadline=deadline) as lease:
            self.assertTrue(lease.retain)
            loaded = (ResidentModel("first", 24682, 24682, 16384),)
        await manager.refresh()
        self.assertFalse(manager.fits("first", 21500, 2048, 192))

    async def test_desktop_counts_idle_and_inflight_runners_once_across_leases(self):
        hardware = replace(inference_probe("desktop_host", 30720, "gpu")(), logical_cores=12)
        loaded = (ResidentModel("idle", 8000, 8000, 2048),)

        async def inventory():
            return Inventory(("first", "second", "idle"), loaded)

        manager = ResourceManager(mode="performance", probe=lambda: hardware, inventory=inventory,
                                  context_limit=2048, engine_parallel=2, loaded_limit=2)
        deadline = time.monotonic() + 5
        async with manager.reserve("first", 10500, 512, deadline=deadline):
            # The first call is still loading. Either fits beside the idle
            # runner, but the combined 30,536 MiB exceeds the 26,880 MiB cap.
            second = manager._reservation("second", 10500, 512, 128, "auto")
            self.assertIsNotNone(second)
            self.assertFalse(manager._has_capacity(second, "auto"))
            loaded = (ResidentModel("first", 10500, 10500, 2048),)
            async with manager.reserve("second", 10500, 512, deadline=deadline):
                self.assertEqual(manager.describe()["active"], 2)

    async def test_desktop_cannot_admit_a_cold_model_with_unknown_residency(self):
        async def inventory():
            return Inventory(("model",), None)
        manager = ResourceManager(probe=inference_probe("desktop_host", 8192, "gpu"), inventory=inventory)
        await manager.refresh()
        self.assertFalse(manager.fits("model", 3196, 4096))

    async def test_residency_is_not_shared_across_different_models(self):
        async def inventory():
            return Inventory(("loaded", "small"), (ResidentModel("loaded", 14_000, 14_000, 4096),),
                             (("loaded", 14_000), ("small", 2_000)))

        manager = ResourceManager(probe=lambda: mac(available=11264), inventory=inventory)
        await manager.refresh()
        self.assertTrue(manager.loaded("loaded"))
        self.assertTrue(manager.fits("loaded", 14_000, 4096))
        self.assertFalse(manager.fits("small", 5_000, 4096))
        self.assertFalse(manager.fits("missing", 1500, 4096))

    async def test_mlx_resident_max_context_does_not_inflate_requested_kv_reservation(self):
        async def inventory():
            return Inventory(("mlx:27b", "prealloc:27b"),
                             (ResidentModel("mlx:27b", 18263, 18263, 262144, "mlx"),
                              ResidentModel("prealloc:27b", 18263, 18263, 262144)),
                             (("mlx:27b", 17915), ("prealloc:27b", 17915)))

        manager = ResourceManager(probe=lambda: mac(available=32797), inventory=inventory,
                                  context_limit=4096)
        await manager.refresh()
        self.assertTrue(manager.fits("mlx:27b", 21500, 2800, 192, execution="gpu"))
        self.assertFalse(manager.fits("mlx:27b", 21500, 4097, 192, execution="gpu"))
        self.assertFalse(manager.fits("prealloc:27b", 21500, 2800, 192, execution="gpu"))

    async def test_mlx_warm_context_does_not_charge_resident_memory_twice(self):
        async def inventory():
            return Inventory(("mlx:27b", "cold:27b"),
                             (ResidentModel("mlx:27b", 30800, 30800, 8192, "mlx"),),
                             (("mlx:27b", 17300), ("cold:27b", 17300)))

        settings = dict(mode="eco", inventory=inventory, context_limit=8192, refresh_seconds=60)
        manager = ResourceManager(probe=lambda: mac(available=21000), **settings)
        await manager.refresh()
        self.assertTrue(manager.fits("mlx:27b", 21500, 7200, 192, execution="gpu"))
        self.assertFalse(manager.fits("cold:27b", 21500, 7200, 192, execution="gpu"))
        manager._refreshed_at -= 61
        self.assertFalse(manager.fits("mlx:27b", 21500, 7200, 192, execution="gpu"))

        for options in ({"memory_limit_mib": 30000}, {"context_limit": 16384}):
            constrained = ResourceManager(probe=lambda: mac(available=21000), **(settings | options))
            await constrained.refresh()
            self.assertFalse(constrained.fits("mlx:27b", 21500, 7200, 192, execution="gpu"))

    async def test_inventory_error_disallows_unverified_ollama_names(self):
        async def unavailable():
            return Inventory()

        manager = ResourceManager(probe=mac, inventory=unavailable)
        await manager.refresh()
        self.assertIsNone(manager.installed("small"))
        self.assertFalse(manager.fits("small", 2000, 4096))


class ResourceRecoveryTests(unittest.IsolatedAsyncioTestCase):
    """Phase B: a blocked call keeps a recovery point instead of falling over."""

    async def _await_recovery(self, manager, timeout=2.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if manager.pending_recoveries:
                return manager.pending_recoveries[0]
            await asyncio.sleep(0.005)
        self.fail("No recovery point was held for the blocked call")

    async def test_rejected_request_holds_no_recovery_point(self):
        # A request that can never fit is a denial, not a recoverable block.
        manager = ResourceManager(mode="eco", probe=mac)
        deadline = time.monotonic() + 5
        with self.assertRaisesRegex(ResourceUnavailable, "does not fit"):
            async with manager.reserve_with_recovery("oversized", 50_000, 4096, deadline=deadline):
                self.fail("An oversized request was admitted")
        self.assertEqual(manager.pending_recoveries, ())

    async def test_blocked_call_holds_recovery_point_and_resumes_after_release(self):
        manager = ResourceManager(mode="eco", probe=mac)
        deadline = time.monotonic() + 10
        entered = asyncio.Event()
        release = asyncio.Event()
        resumed = asyncio.Event()

        async def occupy():
            async with manager.reserve_with_recovery("small", 4000, 4096, deadline=deadline):
                entered.set()
                await release.wait()

        async def blocked():
            async with manager.reserve_with_recovery("small", 4000, 4096, deadline=deadline):
                # Admitted only after the holder released its lease.
                resumed.set()

        holder = asyncio.create_task(occupy())
        await entered.wait()
        waiter = asyncio.create_task(blocked())
        point = await self._await_recovery(manager)
        self.assertEqual(point.model, "small")
        self.assertEqual(point.reason, "resource_pressure")
        # The bookmark carries the original deadline; waiting never extends it.
        self.assertEqual(point.deadline, deadline)
        self.assertFalse(point.expired)
        # Blocking without eviction: the holder keeps its lease and is not forced out.
        self.assertEqual(manager.describe()["active"], 1)
        self.assertFalse(holder.done())
        self.assertFalse(resumed.is_set())
        release.set()
        await asyncio.gather(holder, waiter)
        self.assertTrue(resumed.is_set())
        # The held call resumed and dropped its bookmark.
        self.assertEqual(manager.pending_recoveries, ())

    async def test_deadline_expiry_retains_the_bookmark_without_extending_it(self):
        manager = ResourceManager(mode="eco", probe=mac)
        short = time.monotonic() + 0.5
        entered = asyncio.Event()
        release = asyncio.Event()

        async def occupy():
            async with manager.reserve_with_recovery("small", 4000, 4096, deadline=time.monotonic() + 30):
                entered.set()
                await release.wait()

        holder = asyncio.create_task(occupy())
        await entered.wait()
        with self.assertRaisesRegex(ResourceUnavailable, "queue deadline"):
            async with manager.reserve_with_recovery("small", 4000, 4096, deadline=short):
                self.fail("A deadline-expired request was admitted")
        # The bookmark survives and still carries the original, unextended deadline.
        points = manager.pending_recoveries
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0].deadline, short)
        self.assertTrue(points[0].expired)
        release.set()
        await holder


class EngineInventoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_resident_stale_tag_cannot_supply_warm_credit_or_identity(self):
        tag = {"name": "example:large", "size": 17900 * MIB, "digest": "a" * 64}
        resident = dict(tag, digest="sha256:" + "b" * 64)

        def dispatch(request):
            return httpx.Response(200, json={"models": [tag if request.url.path == "/api/tags" else resident]})

        inventory = OllamaInventory("http://127.0.0.1:11434/v1", transport=httpx.MockTransport(dispatch))
        manager = ResourceManager(probe=inference_probe("desktop_host", None, "gpu", desktop_telemetry=True),
                                  inventory=inventory, context_limit=4096)
        manager.bind_desktop_telemetry(AsyncMock(return_value=dict(
            version="mac_unified_v1", sampled_at_ms=time.time_ns() // 1_000_000,
            total_mib=65536, available_mib=16000, cores=16, power="ac",
            pressure="normal", thermal="nominal", swapout_mib=0)))
        for reported in ("sha256:" + "b" * 64, "short", "sha256:" + "a" * 64, "a" * 64):
            with self.subTest(digest=reported[:8]):
                resident["digest"] = reported
                await manager.refresh()
                matches = reported.endswith(tag["digest"])
                self.assertEqual(manager.loaded(tag["name"]), matches)
                self.assertEqual(manager.fits(tag["name"], 21500, 4096), matches)
        for unsupported in (True, "1", 1, -1):
            resident["context_length"] = unsupported
            self.assertIsNone((await inventory()).loaded[0].context_tokens)

    async def test_ambiguous_runners_do_not_look_like_safe_desktop_capacity(self):
        runner = {"name": "light:1b", "size": 1000 * MIB}
        rows = []

        def dispatch(request):
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [runner]})
            self.assertEqual(request.url.path, "/api/ps")
            return httpx.Response(200, json={"models": rows})

        inventory = OllamaInventory("http://127.0.0.1:11434/v1", transport=httpx.MockTransport(dispatch))
        manager = ResourceManager(probe=inference_probe("desktop_host", 8192, "gpu"), inventory=inventory)
        for invalid in (
            None, {"size": MIB}, {"name": "bad name", "size": MIB},
            {"name": "unknown"}, {"name": "unknown", "size": "?"}, {"name": "unknown", "size": 0},
            {"model": "light:1b", "size": 6500 * MIB},
        ):
            with self.subTest(invalid=invalid):
                rows = [runner, invalid]
                await manager.refresh()
                self.assertTrue(manager.installed("light:1b"))
                self.assertIsNone(manager.inventory.loaded)
                self.assertFalse(manager.fits("light:1b", 1000, 512))
        for rows in ([], [runner], [runner, {"name": "extra:1b", "size": MIB}]):
            with self.subTest(valid=rows):
                await manager.refresh()
                self.assertEqual(len(manager.inventory.loaded), len(rows))
                self.assertTrue(manager.fits("light:1b", 1000, 512))

    async def test_inventory_reads_local_observations_only(self):
        routes = []

        def dispatch(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "127.0.0.1")
            routes.append(request.url.path)
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [
                    {"name": "local:7b", "size": 4500 * MIB, "details": {"quantization_level": "Q4_K_M"}},
                    {"name": "remote:latest", "size": MIB, "remote_host": "https://example.com"},
                    {"name": "serving:cloud", "size": MIB},
                    {"name": "empty:latest", "size": 0},
                ]})
            return httpx.Response(200, json={"models": [
                {"name": "local:7b", "size": 6500 * MIB, "size_vram": 6500 * MIB,
                 "context_length": 8192, "runner": "mlx"},
                {"name": "another:latest", "size": MIB, "remote_model": "foreign"},
            ]})

        inventory = OllamaInventory("http://127.0.0.1:11434/v1", transport=httpx.MockTransport(dispatch))
        result = await inventory()
        self.assertEqual(routes, ["/api/tags", "/api/ps"])
        self.assertEqual(result.installed, ("local:7b",))
        self.assertEqual(result.loaded, (ResidentModel("local:7b", 6500, 6500, 8192, "mlx"),))
        self.assertEqual(result.weights, (("local:7b", 4500),))
        self.assertEqual(result.quantizations, (("local:7b", "Q4_K_M"),))

    async def test_refuses_redirects(self):
        def redirect(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            return httpx.Response(307, headers={"Location": "https://example.com/api/tags"})

        inventory = OllamaInventory("http://127.0.0.1:11434/v1", transport=httpx.MockTransport(redirect))
        self.assertEqual(await inventory(), Inventory())

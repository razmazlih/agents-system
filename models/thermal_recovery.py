"""One foreground opportunity to wait for fresh desktop admission, before any dispatch."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import time

from .routing import LocalModelProfile


@dataclass
class ThermalRecovery:
    has_room: Callable[[], bool]
    previous: LocalModelProfile | None = None
    context: int | None = None
    used: bool = False
    elapsed_ms: int | None = None

    def observed(self, profile, result):
        if (profile and profile.digest and result.response_model == profile.name
                and result.inventory_digest == profile.digest and result.context_tokens and not result.truncated):
            self.previous, self.context = profile, result.context_tokens
        else:
            self.previous = self.context = None

    async def wait(self, gateway, budget, on_route):
        """Never reserve a model or extend the original deadline while observing recovery."""
        profile = self.previous
        seconds = min(75, budget.deadline - time.monotonic() - 65)
        if (self.used or not profile or seconds < 35 or not self.has_room() or not budget.calls
                or budget.uncertain_calls or budget.reserved_tokens or not gateway.resources
                or gateway._pin() not in {None, profile.name}
                or gateway._installed_profile(profile.name) != profile
                or gateway.resources.thermal_observation(profile, self.context) != "constrained"):
            return False
        self.used = True
        started = time.monotonic()
        if on_route:
            on_route({"provider": "local", "phase": "queued", "reason": "thermal_recovery",
                      "action": "implementation", "model": profile.name, "dispatched": False,
                      "simulated": gateway.uses_injected_transport})
        try:
            async with asyncio.timeout(seconds):
                for _ in range(15):
                    await asyncio.sleep(5)
                    if not self.has_room():
                        return False
                    await gateway.refresh_local_models()
                    if (not self.has_room() or gateway._installed_profile(profile.name) != profile
                            or budget.deadline - time.monotonic() < 65):
                        return False
                    health = gateway.resources.thermal_observation(profile, self.context)
                    if health != "constrained":
                        return health == "normal"
        except TimeoutError:
            pass
        finally:
            self.elapsed_ms = round((time.monotonic() - started) * 1000)
        return False

"""Event-loop-local admission and execution limits shared by all task entry points."""

import asyncio
from contextlib import asynccontextmanager, contextmanager
from time import monotonic


class EngineBusy(RuntimeError):
    pass


class EngineUnavailable(RuntimeError):
    pass


class JobCapacity:
    def __init__(self, limits):
        self.last_foreground = monotonic()
        self._active_limit = limits.max_active
        self.slots = asyncio.Semaphore(limits.max_active)
        self.maximum = limits.max_active + limits.max_queued
        self.ready = True
        self._population = 0
        self._independent_foreground = 0

    def require_space(self):
        if not self.ready:
            raise EngineUnavailable("Scheduler unavailable")
        if self._population >= self.maximum:
            raise EngineBusy("Task queue is full")

    def admitted(self):
        self.last_foreground = monotonic()
        self._population += 1

    def finished(self, *, lost_state=False):
        self.last_foreground = monotonic()
        self._population -= 1
        if lost_state:
            self.ready = False

    @contextmanager
    def foreground_activity(self):
        """Mark work that has its own bounded queue, including gaps between inference calls."""
        self._independent_foreground += 1
        try:
            yield
        finally:
            self._independent_foreground -= 1
            self.last_foreground = monotonic()

    def idle(self, quiet_seconds):
        return (self.ready and not self._population and not self._independent_foreground
                and monotonic() - self.last_foreground >= quiet_seconds)

    def spare_foreground_slot(self):
        return (self.ready and self._population == 1 and not self._independent_foreground
                and not self.slots.locked())

    @asynccontextmanager
    async def background_slot(self, quiet_seconds):
        """Drain one bounded unit before queued foreground jobs enter. Never queue background work."""
        if not self.idle(quiet_seconds):
            yield False
            return
        acquired = 0
        try:
            # All ordinary holders are included in _population. Empty semaphore slots
            # are acquired without yielding the event loop on the idle path.
            for _ in range(self._active_limit):
                if self.slots.locked():
                    yield False
                    return
                await self.slots.acquire()
                acquired += 1
            yield True
        finally:
            for _ in range(acquired):
                self.slots.release()

"""Bounded process-local observations. Call success is separate from task quality."""

from collections import OrderedDict, deque
from dataclasses import dataclass, field
from statistics import median


@dataclass
class _Samples:
    costs: deque = field(default_factory=lambda: deque(maxlen=24))
    outcomes: deque = field(default_factory=lambda: deque(maxlen=24))


class RouteEvidence:
    """A Gateway belongs to one inference environment and contains no prompt data."""

    def __init__(self):
        self._rows = OrderedDict()

    def _samples(self, key):
        if key not in self._rows:
            if len(self._rows) >= 256:
                self._rows.popitem(last=False)
            self._rows[key] = _Samples()
        self._rows.move_to_end(key)
        return self._rows[key]

    def observe(self, key, generation):
        durations = generation.provider_ms or {}
        if key is None or generation.estimated or generation.truncated or not durations:
            return
        # Compare at a common output size to avoid preferring shorter answers.
        if "eval" in durations and generation.output_tokens > 0:
            normalized = 128 * durations["eval"] / generation.output_tokens
            self._samples(key).costs.append((normalized, durations.get("load")))

    def verify(self, key, passed):
        if key is not None:
            self._samples(key).outcomes.append(passed)

    def cost(self, key, loaded):
        samples = self._rows.get(key)
        if samples is None or len(samples.costs) < 3:
            return None
        eval_ms = median(eval_ms for eval_ms, _ in samples.costs)
        cold = [load for _, load in samples.costs if load and load >= 250]
        return eval_ms if loaded else (eval_ms + median(cold) if len(cold) >= 3 else None)

    def quality(self, key):
        samples = self._rows.get(key)
        if samples is None or len(samples.outcomes) < 5:
            return None
        return sum(samples.outcomes) / len(samples.outcomes)

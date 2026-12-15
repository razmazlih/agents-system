"""Schedule independent fixture groups. The caller owns isolation and resource limits."""

from bisect import bisect_left
import heapq
import statistics
import time


MAX_WORKERS = 4
MAX_AGE = 30 * 86400


def _duration(value):
    return type(value) in (float, int) and 0 <= value <= 86400


def _sample(row, now):
    """An untrusted history row can change timing estimates, never membership."""
    if not isinstance(row, dict):
        return None
    runs, failures = row.get("runs"), row.get("failures")
    total, updated = row.get("seconds"), row.get("updated")
    if (type(runs) is not int or not 1 <= runs <= 10**9
            or type(failures) is not int or not 0 <= failures <= runs
            or type(total) not in (int, float) or not 0 <= total <= runs * 86400
            or type(updated) not in (int, float) or not now - MAX_AGE <= updated <= now):
        return None
    # Shrink failure rates from small samples and prioritize the last observed nonpass.
    urgency = failures / (runs + 1) + int(row.get("last") in ("failed", "error", "skipped"))
    return max(0.000001, total / runs), urgency


def _estimates(groups, stats, now):
    if not isinstance(groups, dict) or not groups:
        raise ValueError("Expected a nonempty inventory")
    samples = {}
    for name, members in groups.items():
        if not isinstance(name, str) or not name or not isinstance(members, (list, tuple)) or not members:
            raise ValueError("Invalid fixture group")
        for case in members:
            if not isinstance(case, str) or not case or case in samples:
                raise ValueError("Empty or duplicate case")
            samples[case] = _sample(stats.get(case), now) if isinstance(stats, dict) else None
    known = [sample[0] for sample in samples.values() if sample]
    default = statistics.median(known) if known else 1.0
    durations, priorities = {}, {}
    for name, members in groups.items():
        seconds = urgency = 0
        uncertain = False
        for case in members:
            sample = samples[case]
            if sample is None:
                uncertain = True
                seconds += default
            else:
                seconds += sample[0]
                urgency = max(urgency, sample[1])
        durations[name] = seconds
        priorities[name] = urgency, uncertain
    return durations, priorities


def forecast(groups, stats, *, now=None):
    """Estimated seconds by group, excluding worker setup and queue time."""
    return _estimates(groups, stats, time.time() if now is None else now)[0]


def _balance_pair(plan, durations):
    """One deterministic swap can remove a long tail after greedy assignment."""
    left, right = plan
    delta = sum(map(durations.get, left)) - sum(map(durations.get, right))
    if delta < 0:
        left, right, delta = right, left, -delta
    if not delta:
        return
    candidates = sorted((durations[name], i) for i, name in enumerate(right))
    best, swap = delta, None
    for i, name in enumerate(left):
        target = durations[name] - delta / 2
        at = bisect_left(candidates, (target,))
        for seconds, j in candidates[max(0, at-1):at+1]:
            gap = abs(delta - 2 * (durations[name] - seconds))
            if gap < best:
                best, swap = gap, (i, j)
    if swap:
        i, j = swap
        left[i], right[j] = right[j], left[i]


def schedule(groups, stats, *, workers, setup, queue=0, risk="full", now=None):
    """Return lists of group names. Keep dependent cases in one ordered group.

    Compare longest-processing-time assignments against serial. Charge one second
    per second of additional setup compute and expected queue delay. The first
    worker is already allocated. Ties favor fewer workers and discovery order.
    """
    if type(workers) is not int or workers < 1 or not _duration(setup) or not _duration(queue):
        raise ValueError("Invalid resource budget")
    durations, priorities = _estimates(groups, stats, time.time() if now is None else now)
    best = [list(groups)]
    cost = sum(durations.values())
    ordered = sorted(groups, key=durations.get, reverse=True)
    for count in range(2, min(MAX_WORKERS, workers, len(groups)) + 1):
        loads = [(0, i) for i in range(count)]
        plan = [[] for _ in loads]
        for name in ordered:
            load, worker = loads[0]
            plan[worker].append(name)
            heapq.heapreplace(loads, (load + durations[name], worker))
        if count == 2:
            _balance_pair(plan, durations)
        score = max(sum(map(durations.get, lane)) for lane in plan) + (count - 1) * (setup + queue)
        if score < cost:
            best, cost = plan, score

    def priority(name):
        urgency, uncertain = priorities[name]
        return urgency, uncertain and risk in ("full", "broad")

    # Reorder within a worker only, preserving the selected load balance.
    for lane in best:
        lane.sort(key=priority, reverse=True)
    return best

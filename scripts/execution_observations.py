"""Development diagnostics for Auto. None means unobserved, never a verified outcome.

The event projections overlap. In particular a single draft action can produce both
execution.action and engineering.observed. Only the broker counts actual dispatches.
"""

from collections import Counter
import re
from threading import Lock
from time import monotonic

from execution.broker import Broker
from execution.protocol import ExecutionError


_RECEIPTS = {"engineering.checked", "repository.receipt", "application.receipt", "tool.receipt"}
_ACTIONS = {"dispatch": "dispatched_actions", "observed": "observed_actions",
            "invalid_action": "invalid_actions", "repeated_action": "repeated_actions"}
_EVENTS = {"repository.dispatch": "repository_dispatches", "engineering.checked": "engineering_checks",
           "engineering.observed": "engineering_observations", "browser.observed": "browser_observations",
           "engineering.delivered": "deliveries", "engineering.proposal_rejected": "rejected_proposals"}
_COUNTERS = ("events", "tool_receipts", "successful_receipts", "failed_receipts", "denied_receipts",
             "interrupted_receipts", "returned_receipts", "unknown_receipts", "submitted_actions",
             "engineering_passed", "engineering_failed", "browser_passed", "browser_failed",
             *_EVENTS.values(), *_ACTIONS.values())


def _receipt_outcome(detail):
    outcome = detail.get("outcome") or detail.get("status")
    if outcome == "denied":
        return "denied_receipts"
    if outcome in ("interrupted", "cancelled"):
        return "interrupted_receipts"
    if (outcome in ("error", "failed") or detail.get("check_status") == "failed"
            or detail.get("ok") is False):
        return "failed_receipts"
    if (outcome in ("ok", "completed") or detail.get("check_status") == "passed"
            or detail.get("ok") is True):
        return "successful_receipts"
    # A returned repository read or an observation need not include a successful check.
    return "returned_receipts" if outcome in ("returned", "observed") else "unknown_receipts"


def summarize_events(events):
    """Project a complete event stream or None when collection was unavailable."""
    if events is None:
        return dict.fromkeys(_COUNTERS)
    counts = dict.fromkeys(_COUNTERS, 0)
    for event in events:
        kind = event.get("kind") if isinstance(event, dict) else None
        if not isinstance(kind, str):
            return dict.fromkeys(_COUNTERS)
        detail = event["detail"] if isinstance(event.get("detail"), dict) else {}
        counts["events"] += 1
        if kind in _RECEIPTS:
            counts["tool_receipts"] += 1
            counts[_receipt_outcome(detail)] += 1
        if kind in _EVENTS:
            counts[_EVENTS[kind]] += 1
        if kind == "execution.action":
            status = detail.get("status")
            if isinstance(status, str) and status in _ACTIONS:
                counts[_ACTIONS[status]] += 1
            if status == "observed" and detail.get("action") == "submit":
                counts["submitted_actions"] += 1
        if kind == "engineering.observed" and type(detail.get("ok")) is bool:
            counts["engineering_passed" if detail["ok"] else "engineering_failed"] += 1
        if kind == "browser.observed" and type(detail.get("passed")) is bool:
            counts["browser_passed" if detail["passed"] else "browser_failed"] += 1
    return counts


# Inventory and readiness calls alone do not establish work on a draft. Productive
# counts attempts beyond inventory, including unsuccessful reads, checks and edits.
_PREFLIGHT = {"probe", "checkout.status", "files.list", "application.inspect", "application.status",
              "environment.inspect", "repository.inspect", "engineering.inspect"}
_WORK = set("""
    engineering.source engineering.explore engineering.verify engineering.deliver engineering.reopen
    repository.explore repository.verify repository.pinned_lookup repository.review repository.adopt
    repository.rollback application.propose application.review application.test application.adopt
    application.export application.start application.stop application.restart application.logs application.access
    browser.check browser.snapshot artifact.export terminal.run files.read files.diff files.write
    files.patch files.import code.search code.dependencies git.status git.diff git.branch git.commit git.worktree
    checkout.list checkout.read checkout.search checkout.run checkout.attach checkout.materialize
    checkout.export_adopted environment.acquire environment.run dependency.fetch knowledge.scan knowledge.parse
""".split())
_DENIED = {"scope_denied", "capability_denied", "policy_denied"}


def _result_outcome(result):
    if not isinstance(result, dict):
        return "unknown"
    flags = [result[key] for key in ("ok", "passed") if type(result.get(key)) is bool]
    if type(result.get("exit_code")) is int:
        flags.append(result["exit_code"] == 0)
    if not flags:
        return "returned"
    return "passed" if all(flags) else "failed"


class BrokerObservations:
    """One project and one turn per window. Call reset just before Auto submission."""

    def __init__(self):
        self._lock = Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self._start = monotonic()
            self._trace = []
            self._revisions = {}

    def begin(self, operation):
        if not isinstance(operation, str) or operation not in _PREFLIGHT and operation not in _WORK:
            operation = "other"
        with self._lock:
            record = {"operation": operation, "at_ms": round((monotonic() - self._start) * 1000, 3),
                      "outcome": "pending", "revision_changed": None}
            self._trace.append(record)
            return record, self._revisions

    def finish(self, handle, outcome, result=None):
        record, revisions = handle
        with self._lock:
            record["outcome"] = outcome
            if not isinstance(result, dict) or record["operation"] == "other":
                return
            # Compare only like identities. A delivered source hash and a broker
            # candidate revision can differ without an intervening edit.
            family = record["operation"].partition(".")[0]
            for field in ("candidate_revision", "revision", "source_sha256"):
                value = result.get(field)
                if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}(?:[0-9a-f]{32})?", value):
                    continue
                base = (result.get("base") or result.get("base_revision")) if field == "candidate_revision" else None
                previous = revisions.get((family, field), base)
                if (isinstance(previous, str) and len(previous) == len(value)
                        and re.fullmatch(r"[0-9a-f]+", previous)):
                    record["revision_changed"] = value != previous
                revisions[family, field] = value
                break

    def summary(self):
        with self._lock:
            trace = [dict(row) for row in self._trace]
        return summarize_broker(trace)


def summarize_broker(trace):
    """Use the same operation taxonomy for fresh traces and historical pilot captures."""
    operations = Counter(row["operation"] for row in trace)
    outcomes = Counter(row["outcome"] for row in trace)
    work = [row for row in trace if row["operation"] in _WORK]
    return {
        "calls": len(trace), "preflight_calls": sum(operations[op] for op in _PREFLIGHT),
        "productive_calls": len(work), "other_calls": operations["other"],
        "first_call_ms": trace[0]["at_ms"] if trace else None,
        "first_productive_call_ms": work[0]["at_ms"] if work else None,
        "errors": outcomes["failed"] + outcomes["error"] + outcomes["denied"],
        "revision_changes": sum(row["revision_changed"] is True for row in trace),
        "revision_comparisons": sum(row["revision_changed"] is not None for row in trace),
        "operations": dict(operations), "outcomes": dict(outcomes), "trace": trace,
    }


class ObservedBroker(Broker):
    """Pass as services(..., broker_factory=ObservedBroker), then use delivery.observations."""

    def __init__(self, root, sandbox, delivery):
        super().__init__(root, sandbox, delivery)
        self.observations = delivery.observations = BrokerObservations()

    def dispatch(self, project, operation, args, *, cancel=None):
        observation = self.observations.begin(operation)
        try:
            result = super().dispatch(project, operation, args, cancel=cancel)
        except Exception as exc:
            denied = isinstance(exc, ExecutionError) and exc.code in _DENIED
            self.observations.finish(observation, "denied" if denied else "error")
            raise
        self.observations.finish(observation, _result_outcome(result), result)
        return result

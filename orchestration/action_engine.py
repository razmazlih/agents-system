"""Bounded model decisions over application-owned, replay-safe actions."""

import hashlib
import json
import re

from execution.protocol import ExecutionError
from models.providers import ProviderUnavailable
from orchestration.reports import InvalidReport


_ACTION_LABEL = re.compile(r"[a-zA-Z][a-zA-Z0-9_.-]{0,63}\Z")


def action_key(revision, action):
    try:
        value = json.dumps([revision, action], sort_keys=True, ensure_ascii=False, allow_nan=False,
                           separators=(",", ":")).encode()
    except (TypeError, ValueError, UnicodeError) as error:
        raise InvalidReport("Action is not valid JSON data") from error
    return hashlib.sha256(value).hexdigest()


def stage_action(journal, revision, action):
    """Admit a canonical action once per revision and retain it before dispatch."""
    fingerprint = action_key(revision, action)
    if fingerprint in journal["seen"]:
        journal["stalls"] += 1
        return False
    journal["seen"].append(fingerprint)
    journal["pending"] = action
    return True


async def run_actions(*, state, propose, validate, execute, revision, finished, persist, emit, node_id, max_actions,
                      recover=None, recovery_evidence=None):
    """Drive an adapter until its acceptance condition or the action budget is reached.

    The adapter owns authorization, state transitions and completion evidence.
    Dispatches must be read-only or idempotent on their pinned revision. The
    cursor records a pending dispatch across an interruption.
    """
    journal = state.setdefault("action_engine", {
        "version": 1, "decisions": 0, "completed": 0, "seen": [], "pending": None,
        "feedback": None, "stalls": 0,
    })
    if journal["version"] != 1:
        raise InvalidReport("Unsupported action cursor")

    def checkpoint():
        if persist is not None:
            persist(state)

    while not finished(state):
        if journal["pending"] is None:
            if journal["decisions"] >= max_actions:
                raise ExecutionError("action_limit", "The task reached its action budget")
            journal["decisions"] += 1
            checkpoint()
            try:
                action = validate(await propose(state), state)
                admitted = stage_action(journal, revision(state), action)
            except (InvalidReport, ProviderUnavailable) as error:
                if isinstance(error, ProviderUnavailable) and error.reason != "invalid_output":
                    raise
                reason = recover(error, state) if recover else "invalid_action"
                if not isinstance(reason, str) or not _ACTION_LABEL.fullmatch(reason):
                    raise InvalidReport("Invalid recovery category") from None
                # Do not reset the decision budget on a format repair. A changed
                # diagnostic can justify another correction, a cycle cannot.
                if recover:
                    # New evidence may make a failed proposal repairable.
                    # It never grants a second dispatch of an identical action.
                    evidence = recovery_evidence(state) if recovery_evidence else None
                    key = action_key(revision(state), [reason, evidence] if evidence else reason)
                    rejected = journal.setdefault("rejected", [])
                    if key in rejected:
                        raise
                    rejected.append(key)
                elif journal["feedback"] == reason:
                    raise
                journal["feedback"] = reason
                checkpoint()
                emit("execution.action", {"node_id": node_id, "status": "invalid_action", "reason": reason})
                continue
            if not admitted:
                journal["feedback"] = "repeated_action"
                checkpoint()
                emit("execution.action", {"node_id": node_id, "status": "repeated_action"})
                if journal["stalls"] >= 2:
                    raise ExecutionError("stalled", "Repeated actions produced no new observations")
                continue
            journal["feedback"] = None
            checkpoint()
        action = validate(journal["pending"], state)
        label = action.get("action", action.get("name", "action"))
        if not isinstance(label, str) or not _ACTION_LABEL.fullmatch(label):
            label = "action"
        current = action_key(revision(state), action)
        emit("execution.action", {"node_id": node_id, "status": "dispatch", "action": label, "digest": current})
        await execute(action, state)
        journal.update(pending=None, completed=journal["completed"] + 1)
        if action_key(revision(state), action) != current:
            journal["stalls"] = 0
        checkpoint()
        emit("execution.action", {"node_id": node_id, "status": "observed", "action": label, "digest": current})

    return state

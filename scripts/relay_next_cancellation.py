"""Grade cancellation of a live dispatch independently from recovery."""

import asyncio
import secrets

import httpx

from scripts import relay_next_recovery as recovery
from scripts.accept_local_execution import Blocked
from scripts.accept_repository_model import CriterionFailed, require


_ACTIONS = {
    "execution.action": lambda detail: detail.get("status") == "observed",
    "tool.receipt": lambda detail: detail.get("status") in {"ok", "completed"},
    "engineering.checked": lambda detail: detail.get("ok") is True,
    "repository.receipt": lambda detail: detail.get("outcome") in {"ok", "completed", "observed"},
    "browser.observed": lambda detail: detail.get("passed") is True,
}
_ARTIFACT_EVENTS = {"engineering.delivered", "application.delivered", "artifact.delivered"}
_OUTPUT_EVENTS = {"answer_delta", "answer_final"}


def validate(state, check):
    if (not isinstance(check, dict) or not {"cancel_at", "require_late_output"} <= check.keys()
            or check.keys() - {"cancel_at", "require_late_output", "observe_artifacts"}
            or type(check["require_late_output"]) is not bool
            or type(check.get("observe_artifacts", False)) is not bool):
        raise ValueError("private_cancellation_criterion_invalid")
    trigger = check["cancel_at"]
    if not isinstance(trigger, dict):
        raise ValueError("private_cancellation_criterion_invalid")
    if trigger.get("kind") == "action":
        event = trigger.get("event")
        if (set(trigger) != {"kind", "event"} or not isinstance(event, str) or event not in _ACTIONS
                or not check.get("observe_artifacts")):
            raise ValueError("private_cancellation_action_unsupported")
        recovery_trigger = {"kind": "running"}
    else:
        recovery_trigger = trigger
    state, _ = recovery.validate(state, {"cancel_at": recovery_trigger, "answers": ["fixture"]})
    if "conversation_id" in state or "run_id" in state:
        raise ValueError("private_cancellation_requires_live_run")
    return state, {**check, "observe_artifacts": check.get("observe_artifacts", False)}


def _start_event(events, trigger):
    kind = trigger["kind"]
    for event in events:
        name, detail = event["kind"], event["detail"]
        if kind == "action":
            expected = trigger["event"]
            matches = name == expected and _ACTIONS[expected](detail)
        elif kind == "partial_answer":
            matches = name == "answer_delta"
        elif kind == "checkpoint":
            matches = name == "node.started" and detail.get("node_id") == trigger["node_id"]
        else:
            matches = name == "model.route" and detail.get("phase") == "dispatch"
        if matches:
            return event["id"]
    return None


async def _await_start(client, url, trigger, turn):
    while True:
        run = await recovery._get(client, url)
        if run["status"] not in {"queued", "running"}:
            turn.update(terminal_state=run["status"], terminal_code=(run.get("error") or {}).get("code"))
            raise Blocked("cancellation_active_evidence_unobserved")
        if run["status"] == "running" and (trigger["kind"] == "action" or recovery._anchor(run, trigger) is not None):
            start_id = _start_event(await recovery._events(client, url), trigger)
            if start_id is not None:
                return start_id
        await asyncio.sleep(0.025)


async def _await_cleanup(client, broker_idle):
    while True:
        try:
            scheduler = (await recovery._get(client, "/api/readiness")).get("scheduler")
        except httpx.HTTPError:
            raise Blocked("cancellation_scheduler_cleanup_unobserved") from None
        if not isinstance(scheduler, dict) or any(type(scheduler.get(key)) is not int for key in ("queued", "running")):
            raise Blocked("cancellation_scheduler_cleanup_unobserved")
        if scheduler["queued"] == scheduler["running"] == 0 and (broker_idle is None or broker_idle()):
            return
        await asyncio.sleep(0.025)


async def _verify_absence(client, url, run_url, run_id, prompt, initial, publication, row, *, prior_runs):
    run = await recovery._get(client, run_url)
    events = await recovery._events(client, run_url)
    conversation = await recovery._snapshot(client, url)
    cancelled_events = [event["id"] for event in events if event["kind"] == "run.status"
                        and event["detail"].get("status") == "cancelled"]
    cutoff = cancelled_events[0] if cancelled_events else None
    leaked = (bool(run.get("result")) or run["status"] == "completed"
              or any(message["role"] == "assistant" and message["run_id"] == run_id
                     for message in conversation["messages"])
              or any(event["kind"] in _ARTIFACT_EVENTS or event["kind"] == "answer_final"
                     or event["kind"] in _OUTPUT_EVENTS and cutoff is not None and event["id"] > cutoff
                     for event in events)
              or publication is not None and publication.publish_count != 0)
    if leaked:
        row["false_success"] = True
        raise CriterionFailed("cancellation_output_delivered")
    require(run["id"] == run_id and run["status"] == "cancelled" and run["dispatches"] == 1
            and recovery._statuses(events) == recovery._STOPPED,
            "cancellation_terminal_state_unconfirmed")
    observed_runs = {entry["id"]: entry["status"] for entry in conversation["runs"]}
    require(len(observed_runs) == len(conversation["runs"])
            and observed_runs == {**prior_runs, run_id: "cancelled"},
            "cancellation_unexpected_conversation_run")
    require(recovery._cancelled_transcript(conversation, run_id, prompt) == initial,
            "cancellation_transcript_changed")
    return run, events


async def observe_cancellation(client, publication, scope, case, row, timeout, *, observe_provider=None):
    """Observe Relay cleanup and optionally bind an independent producer result."""
    from scripts.accept_relay_next import turn_evidence

    row["preflight"] = {"status": "FAILED", "state_sha256": case.state["state_sha256"], "observed_state_sha256": None}
    require(not case.archive and "conversation_id" not in case.state and "run_id" not in case.state,
            "cancellation_requires_live_run")
    broker_idle = getattr(publication, "broker_idle", None)
    if case.check.get("observe_artifacts") and (not callable(broker_idle) or getattr(publication, "publish_count", None) != 0):
        raise Blocked("cancellation_delivery_cleanup_unobservable")
    prompt, = case.prompts
    trigger = case.check["cancel_at"]
    try:
        async with asyncio.timeout(timeout):
            url, before, _ = await recovery._preflight(client, scope, case, row, timeout)
            prior_runs = {entry["id"]: entry["status"] for entry in before["runs"]}
            request_id = secrets.token_hex(16)
            response = await client.post(url + "/messages", json={
                "mode": "auto", "prompt": prompt, "request_id": request_id,
            })
            turn = {"number": 1, "http_status": response.status_code}
            row["turns"].append(turn)
            if response.status_code != 202:
                turn["terminal_code"] = response.json().get("code")
                raise CriterionFailed("cancellation_submission_rejected")
            run_id = response.json()["id"]
            turn["run_id"] = run_id
            run_url = url + "/runs/" + run_id
            start_id = await _await_start(client, run_url, trigger, turn)
            stopped = await client.post(run_url + "/cancel")
            require(stopped.status_code == 200 and stopped.json()["id"] == run_id
                    and stopped.json()["status"] == "cancelled", "cancellation_rejected")
            turn["terminal_state"] = "cancelled"
            await _verify_absence(client, url, run_url, run_id, prompt, before["messages"], publication, row, prior_runs=prior_runs)
            outcome = await observe_provider() if observe_provider is not None else "unobserved"
            if outcome not in ("unobserved", "stopped_without_output", "late_output"):
                raise Blocked("cancellation_provider_evidence_invalid")
            await _await_cleanup(client, broker_idle)
            run, events = await _verify_absence(client, url, run_url, run_id, prompt,
                                                before["messages"], publication, row, prior_runs=prior_runs)
            cancel_event = next(event["id"] for event in events if event["kind"] == "run.status"
                                and event["detail"].get("status") == "cancelled")
            require(start_id < cancel_event and _start_event(events, trigger) == start_id,
                    "cancellation_start_evidence_changed")
            receipt = await recovery._get(client, url + "/messages/receipts/" + request_id)
            require(receipt["run_id"] == run_id, "cancellation_submission_receipt_changed")
    except (TimeoutError, httpx.TimeoutException):
        raise Blocked("cancellation_settlement_unobserved") from None
    turn["accounting"] = run["usage"]
    turn_evidence(turn, run, events)
    row["cancellation"] = {
        "same_run": True, "start_event_id": start_id, "trigger": trigger["kind"], "application_idle": True, "broker_idle": True if broker_idle is not None else None,
        "provider_outcome": outcome, "late_output_rejected": outcome == "late_output", "final_deliveries": 0, "replacement_runs": 0,
        "provider_client_cancelled": any(event["kind"] == "model.route"
                                         and event["detail"].get("failure_reason") == "cancelled"
                                         and event["detail"].get("dispatched") is True for event in events),
    }
    if case.check["require_late_output"] and outcome != "late_output":
        raise Blocked("cancellation_late_output_unobserved")
    return run, events


async def exercise(client, sandbox, publication, scope, case, profile, row, seed):
    from scripts.accept_relay_next import TASK_SECONDS

    _, events = await observe_cancellation(client, publication, scope, case, row, TASK_SECONDS + 8)
    dispatches = [event["detail"] for event in events if event["kind"] == "model.route"
                  and event["detail"].get("phase") == "dispatch"]
    require((bool(dispatches) or case.check["cancel_at"]["kind"] == "action")
            and all(call.get("provider") == "local" and call.get("model") == profile.model
                    and call.get("simulated") is False for call in dispatches), "cancellation_origin_unconfirmed")
    return 1

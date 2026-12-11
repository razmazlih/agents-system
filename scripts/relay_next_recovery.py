"""Observe, interrupt and recover the same durable Relay conversation run."""

import asyncio
from dataclasses import replace
from hashlib import sha256
import json
import re
import secrets

from orchestration.exact_checks import arithmetic_result
from scripts.accept_repository_model import CriterionFailed, observe_run, require


_HEX = re.compile(r"[a-f0-9]{64}")
_ID = re.compile(r"[a-f0-9]{32}")
_NODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_STOPPED = [("queued", False), ("running", False), ("cancelled", False)]
_RESUMED = [("queued", True), ("running", False), ("completed", False)]


def _string(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def validate(state, check):
    """Describe a temporary conversation or a trusted, separately restored archive."""
    if (not isinstance(state, dict) or state.get("kind") != "conversation"
            or not _string(state.get("state_sha256"), _HEX)
            or state.keys() - {"kind", "state_sha256", "history", "conversation_id", "run_id"}):
        raise ValueError("private_recovery_state_unsupported")
    conversation = state.get("conversation_id")
    if ("conversation_id" in state and not _string(conversation, _ID)
            or "run_id" in state and (not conversation or not _string(state["run_id"], _ID))
            or conversation and "history" in state):
        raise ValueError("private_recovery_state_unsupported")

    history = state.get("history", [])
    if not isinstance(history, list) or len(history) > 4:
        raise ValueError("private_recovery_history_unsupported")
    for pair in history:
        if (not isinstance(pair, dict) or pair.keys() != {"prompt", "answer"}
                or not isinstance(pair["prompt"], str) or not isinstance(pair["answer"], str)
                or len(pair["prompt"]) > 100):
            raise ValueError("private_recovery_history_unsupported")
        exact = arithmetic_result(pair["prompt"])
        if exact is None or pair["answer"] != str(exact):
            raise ValueError("private_recovery_history_unsupported")

    if not isinstance(check, dict) or set(check) not in ({"cancel_at", "answers"}, {"cancel_at", "delivery"}):
        raise ValueError("private_recovery_criterion_invalid")
    trigger = check["cancel_at"]
    if not isinstance(trigger, dict) or trigger.get("kind") not in ("running", "partial_answer", "checkpoint"):
        raise ValueError("private_recovery_criterion_invalid")
    if trigger["kind"] == "checkpoint":
        if (trigger.keys() - {"kind", "node_id", "checkpoint_sha256"}
                or not _string(trigger.get("node_id"), _NODE)
                or ("checkpoint_sha256" in trigger and not _string(trigger["checkpoint_sha256"], _HEX))):
            raise ValueError("private_recovery_criterion_invalid")
    elif trigger.keys() != {"kind"}:
        raise ValueError("private_recovery_criterion_invalid")

    if "delivery" in check:
        from scripts.relay_next_package import _browser

        return dict(state), dict(check, delivery=_browser(check["delivery"]))
    answers = check["answers"]
    if (not isinstance(answers, list) or not 1 <= len(answers) <= 8
            or any(not isinstance(answer, str) or len(answer) > 256 or "\x00" in answer
                   or not _answer_key(answer) for answer in answers)):
        raise ValueError("private_recovery_criterion_invalid")
    return dict(state), dict(check, answers=tuple(_answer_key(answer) for answer in answers))


def _answer_key(answer):
    return answer.strip().casefold().rstrip(".")


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def _run_checkpoint(run):
    return {key: run[key] for key in ("id", "status", "dispatches", "resumable", "steps")} | {
        "partial_answer": run.get("partial_answer")
    }


def state_digest(messages, run=None):
    """Hash only stable, observed fields; never place transcript contents in receipts."""
    transcript = [{key: message[key] for key in ("role", "content")} for message in messages]
    return _digest({"messages": transcript, "run": _run_checkpoint(run)} if run else transcript)


async def _get(client, url):
    return (await client.get(url)).raise_for_status().json()


async def _snapshot(client, url):
    snapshot = await _get(client, url)
    require(snapshot["next_cursor"] is None, "recovery_conversation_inventory_incomplete")
    return snapshot


async def _events(client, url):
    events = []
    for _ in range(5):
        batch = (await client.get(url + "/events", params={"after": events[-1]["id"] if events else 0,
                                                          "limit": 100})).raise_for_status().json()
        events.extend(batch)
        if len(batch) < 100:
            return events
    raise CriterionFailed("observation_event_limit")


async def _preflight(client, scope, case, row, timeout):
    from scripts.accept_relay_next import read_only_answer

    state = case.state
    expected = state["state_sha256"]
    row["preflight"] = {"status": "FAILED", "state_sha256": expected, "observed_state_sha256": None}
    conversation = state.get("conversation_id")
    require(bool(conversation) == bool(case.archive), "recovery_archive_scope_mismatch")
    base = scope + "/conversations"
    if conversation is None:
        created = (await client.post(base, json={"title": "Synthetic recovery evaluation"})).raise_for_status().json()
        conversation = created["id"]
    url = f"{base}/{conversation}"
    snapshot = await _snapshot(client, url)
    if not case.archive:
        require(not snapshot["messages"] and not snapshot["runs"], "recovery_initial_conversation_not_empty")
        for item in state.get("history", []):
            setup = (await client.post(url + "/messages", json={"mode": "auto", "prompt": item["prompt"]}))
            require(setup.status_code == 202, "recovery_seed_rejected")
            run, events = await observe_run(client, url + "/runs/" + setup.json()["id"], timeout=timeout)
            require(not run["usage"]["calls"] and not any(
                event["kind"] in {"model.call", "intent.classified"} for event in events),
                "recovery_seed_not_deterministic")
            require(read_only_answer(run, events) == item["answer"], "recovery_seed_incorrect")
        snapshot = await _snapshot(client, url)
    run = await _get(client, url + "/runs/" + state["run_id"]) if "run_id" in state else None
    observed = state_digest(snapshot["messages"], run)
    row["preflight"]["observed_state_sha256"] = observed
    require(observed == expected, "recovery_state_digest_mismatch")
    if run:
        require(run["id"] == state["run_id"] and run["status"] == "cancelled" and run["resumable"] is True
                and run["dispatches"] == 1 and not run.get("result"), "recovery_archived_cancellation_unsupported")
        _cancelled_transcript(snapshot, run["id"], case.prompts[0])
    else:
        require(all(item["status"] == "completed" for item in snapshot["runs"]),
                "recovery_archived_active_run_unsupported")
    row["preflight"]["status"] = "VERIFIED"
    return url, snapshot, run


def _anchor(run, trigger):
    kind = trigger["kind"]
    if kind == "running":
        return True
    if kind == "partial_answer":
        partial = run.get("partial_answer")
        return partial if isinstance(partial, str) and partial else None
    step = run["steps"].get(trigger["node_id"])
    if step is None or step["checkpoint"] is None:
        return None
    expected = trigger.get("checkpoint_sha256")
    require(not expected or expected == _digest(step["checkpoint"]), "recovery_checkpoint_digest_mismatch")
    return step


async def _await_running(client, url, trigger, timeout, *, receipt=None):
    async with asyncio.timeout(timeout):
        while True:
            run = await _get(client, url)
            if run["status"] not in {"queued", "running"}:
                if receipt is not None:
                    receipt.update(terminal_state=run["status"], terminal_code=(run.get("error") or {}).get("code"))
                raise CriterionFailed("recovery_finished_before_cancellation")
            if run["status"] == "running" and (anchor := _anchor(run, trigger)) is not None:
                return anchor
            await asyncio.sleep(0.025)


def _cancelled_transcript(snapshot, run_id, prompt):
    messages = snapshot["messages"]
    matching = [message for message in messages if message["run_id"] == run_id]
    require(len(matching) == 1 and matching[0] == messages[-1] and matching[0]["role"] == "user"
            and matching[0]["content"] == prompt
            and [(run["id"], run["status"]) for run in snapshot["runs"] if run["id"] == run_id]
            == [(run_id, "cancelled")], "recovery_cancelled_transcript_mismatch")
    return messages[:-1]


def _statuses(events):
    return [(event["detail"]["status"], event["detail"].get("resumed") is True)
            for event in events if event["kind"] == "run.status"]


def _finish_evidence(events, trigger, run, anchor, *, artifact):
    require(_statuses(events) == _STOPPED + _RESUMED,
            "recovery_status_sequence_incorrect")
    cancelled = next(event["id"] for event in events if event["kind"] == "run.status"
                     and event["detail"]["status"] == "cancelled")
    resumed = next(event["id"] for event in events if event["kind"] == "run.status"
                   and event["detail"].get("resumed") is True)
    if trigger["kind"] == "partial_answer":
        require(any(event["kind"] == "answer_delta" and event["id"] < cancelled for event in events)
                and any(event["kind"] == "answer_reset" and cancelled < event["id"] < resumed for event in events),
                "recovery_partial_reset_unconfirmed")
    if trigger["kind"] == "checkpoint":
        require(_anchor(run, trigger) == anchor
                and not any(event["kind"] == "node.started" and event["id"] > resumed
                            and event["detail"].get("node_id") == trigger["node_id"] for event in events),
                "recovery_checkpoint_reexecuted")
    deliveries = [event for event in events if event["kind"] == "engineering.delivered"]
    if artifact:
        require(len(deliveries) == 1 and deliveries[0]["id"] > resumed
                and deliveries[0]["detail"]["source_sha256"] == run["result"]["delivery"]["source_sha256"],
                "recovery_duplicate_delivery")
    else:
        require(not deliveries and not run["result"].get("delivery"), "recovery_unexpected_delivery")


async def observe_recovery(client, publication, scope, case, row, timeout):
    """Return observed product evidence before applying independent result criteria."""
    from scripts.accept_relay_next import turn_evidence

    artifact = "delivery" in case.check
    if artifact:
        row["preflight"] = {"status": "FAILED", "state_sha256": case.state["state_sha256"],
                            "observed_state_sha256": None}
        require(publication is not None and getattr(publication, "publish_count", None) == 0,
                "recovery_delivery_observer_unavailable")
    url, before, cancelled = await _preflight(client, scope, case, row, timeout)
    prompt, = case.prompts
    trigger = case.check["cancel_at"]
    turn = {"number": 1}
    row["turns"].append(turn)
    receipt_url = None
    if cancelled is None:
        request_id = secrets.token_hex(16)
        receipt_url = f"{url}/messages/receipts/{request_id}"
        admitted = await client.post(url + "/messages", json={
            "mode": "auto", "prompt": prompt, "request_id": request_id,
        })
        turn["http_status"] = admitted.status_code
        if admitted.status_code != 202:
            turn["terminal_code"] = admitted.json().get("code")
            raise CriterionFailed("recovery_submission_rejected")
        run_id = admitted.json()["id"]
        run_url = url + "/runs/" + run_id
        anchor = await _await_running(client, run_url, trigger, timeout, receipt=turn)
        response = await client.post(run_url + "/cancel")
        require(response.status_code == 200 and response.json()["id"] == run_id, "recovery_cancel_rejected")
        cancelled = await _get(client, run_url)
        original = before["messages"]
    else:
        run_id = cancelled["id"]
        run_url = url + "/runs/" + run_id
        anchor = _anchor(cancelled, trigger)
        original = before["messages"][:-1]
    retained = _anchor(cancelled, trigger)
    require(cancelled["id"] == run_id and cancelled["status"] == "cancelled" and cancelled["resumable"] is True
            and cancelled["dispatches"] == 1 and not cancelled.get("result")
            and anchor is not None and retained is not None, "recovery_cancelled_state_unconfirmed")
    require(retained.startswith(anchor) if trigger["kind"] == "partial_answer" else retained == anchor,
            "recovery_checkpoint_not_retained")
    require(_cancelled_transcript(await _snapshot(client, url), run_id, prompt) == original,
            "recovery_conversation_changed_on_cancel")
    preceding = await _events(client, run_url)
    require(_statuses(preceding) == _STOPPED and preceding[-1]["kind"] == "run.status",
            "recovery_cancellation_event_unconfirmed")
    if trigger["kind"] == "partial_answer":
        require(any(event["kind"] == "answer_delta" for event in preceding),
                "recovery_partial_not_observed")
    require(not any(event["kind"] == "engineering.delivered" for event in preceding)
            and (not artifact or publication is not None and publication.publish_count == 0),
            "recovery_delivery_before_resume")

    resumed = await client.post(run_url + "/resume")
    require(resumed.status_code == 202 and resumed.json()["id"] == run_id
            and resumed.json()["dispatches"] == 2, "recovery_resume_identity_unconfirmed")
    run, events = await observe_run(client, run_url, timeout=timeout, receipt=turn)
    turn_evidence(turn, run, events)
    require(run["id"] == run_id and run["status"] == "completed" and run["dispatches"] == 2
            and run["resumable"] is False, "recovery_completion_unconfirmed")
    require((await client.post(run_url + "/resume")).status_code == 409, "recovery_duplicate_resume_accepted")
    if receipt_url:
        require((await _get(client, receipt_url))["run_id"] == run_id, "recovery_submission_receipt_changed")

    complete = await _snapshot(client, url)
    messages = complete["messages"]
    require(messages[:-2] == original and len(messages) == len(original) + 2
            and [(message["role"], message["run_id"], message["content"]) for message in messages[-2:]]
            == [("user", run_id, prompt), ("assistant", run_id, run["result"]["answer"])]
            and sum(message["run_id"] == run_id for message in messages) == 2
            and [(item["id"], item["status"], item["dispatches"]) for item in complete["runs"]
                 if item["id"] == run_id] == [(run_id, "completed", 2)],
            "recovery_duplicate_or_missing_transcript")
    _finish_evidence(events, trigger, run, anchor, artifact=artifact)
    require(not artifact or publication.publish_count == 1, "recovery_duplicate_delivery")
    row["recovery"] = {"same_run": True, "dispatches": 2, "completed_deliveries": 1, "cancelled": True,
                       "kind": "artifact" if artifact else "reply"}
    if trigger["kind"] == "checkpoint":
        row["recovery"]["checkpoint_sha256"] = _digest(anchor["checkpoint"])
    return run, events


async def exercise(client, sandbox, publication, scope, case, profile, row, seed):
    from scripts import accept_relay_next as gate

    run, events = await observe_recovery(client, publication, scope, case, row, gate.TASK_SECONDS + 8)
    if "delivery" in case.check:
        gate.local.provenance(run, events, profile.model)
        return await gate.grade_browser(sandbox, replace(case, check=case.check["delivery"]),
                                        run, publication, row, seed)
    answer = gate.read_only_answer(run, events)
    require(_answer_key(answer) in case.check["answers"], "recovery_answer_incorrect")
    gate.verify_turn_origin(run, events, profile)
    return 1

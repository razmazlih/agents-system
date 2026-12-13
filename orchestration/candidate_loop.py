"""Resume bounded candidate verification from recorded broker observations."""

import json
import re

from execution.protocol import ExecutionError, digest


MAX_CHECKS = 5
MAX_NON_IMPROVING_CHECKS = 2


def candidate_digest(edits):
    return digest(json.dumps(sorted(
        (row["path"], digest(row["content"].encode("utf-8"))) for row in edits
    ), separators=(",", ":")).encode())


def check_progress(result):
    """Count passing observations from the frozen contract, not model reports."""
    browser = result.get("browser") or {}
    cli = result.get("cli") or {}
    behavioral = sum(
        check.get("passed") is True and not check.get("skipped")
        for viewport in browser.get("viewports", ())
        for check in viewport.get("checks", ())
    ) + sum(check.get("passed") is True for check in browser.get("api_results", ()))
    behavioral += sum(passed is True for passed in cli.get("files", {}).values()) + (cli.get("stdout") is True)
    commands = result.get("commands", ())
    if browser or cli:
        # A check can reach the target and observe its text without matching.
        # Preserve that repair when equally many checks pass, so a later
        # attempt can address the behavior instead of recreating the control.
        observed_failures = sum(
            1 + (check.get("type") == "click_expect_change" and check["failure_reason"] == "text_mismatch")
            for viewport in browser.get("viewports", ())
            for check in viewport.get("checks", ())
            if check.get("passed") is False and not check.get("skipped")
            and check.get("failure_reason") in {"text_mismatch", "text_unchanged"}
            and isinstance(check.get("observed_text"), str)
        )
        return 2, behavioral, observed_failures
    if commands:
        return 1, sum(command["exit_code"] == 0 for command in commands), 0
    return 0, 0, 0


async def verify_candidates(edits, *, base, verify, repair, blocker, failure_text, emit, node_id,
                            state=None, persist=None, describe_setback=None):
    """Keep the staged source and failure evidence across a transient interruption."""
    if state is None:
        state = {"version": 1, "base": base, "edits": edits, "checked": [], "best": [-1, -1, 0],
                 "non_improving": 0, "failure": None}
    elif (state.get("version") != 1 or state.get("base") != base
          or not all(isinstance(item, str) and re.fullmatch(r"[a-f0-9]{64}", item)
                     for item in state.get("checked", ()))):
        raise ExecutionError("conflict", "The saved candidate does not match the current source base")
    # Persisted state belongs to the caller. Update it only after the operation settles.
    state = dict(state, checked=list(state["checked"]))
    if len(state["best"]) == 2:
        state["best"] = [*state["best"], 0]

    def save():
        if persist is not None:
            persist(state)

    while True:
        if state["failure"] is not None:
            if len(state["checked"]) >= MAX_CHECKS or state["non_improving"] >= MAX_NON_IMPROVING_CHECKS:
                raise ExecutionError("checks_failed", "Sandbox checks failed without sufficient progress toward verification")
            emit("run.stage", {"stage": "correct", "node_id": node_id,
                               "attempt": len(state["checked"]), "progress": state["best"][1]})
            # A regression can discard passing behavior. Resume from the best
            # observed source and its matching evidence, even after restart.
            repaired = await repair(state["edits"], state["failure"], len(state["checked"]) - 1)
            state.update(repair_anchor={"edits": state["edits"], "failure": state["failure"]},
                         edits=repaired, failure=None)
            save()

        fingerprint = candidate_digest(state["edits"])
        if fingerprint in state["checked"]:
            raise ExecutionError("checks_failed", "The proposed repair repeated an already failing candidate")
        emit("run.stage", {"stage": "verify", "node_id": node_id, "attempt": len(state["checked"]) + 1})
        result = await verify(state["edits"])
        if result["ok"]:
            return {"evidence": result, "edits": state["edits"]}
        if error := blocker(result):
            raise error
        progress = list(check_progress(result))
        failure = failure_text(result)
        anchor = state.pop("repair_anchor", None)
        if progress > state["best"]:
            state.update(best=progress, non_improving=0, failure=failure)
        else:
            state["non_improving"] += 1
            if anchor and describe_setback:
                # Roll back the source, but do not ask for the same repair
                # again without telling the worker which alternative failed.
                anchor = dict(anchor, failure=describe_setback(anchor, state["edits"], failure))
            state.update(anchor or {"failure": failure})
        state["checked"].append(fingerprint)
        save()

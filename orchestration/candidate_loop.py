"""Resume bounded candidate verification from recorded broker observations."""

import json
import re

from execution.protocol import ExecutionError, digest


MAX_CHECKS = 5
MAX_NON_IMPROVING_CHECKS = 2
RECOVERY_STRATEGIES = ("inspect_and_repair", "rework_behavior")
MAX_REPAIR_ATTEMPTS = MAX_CHECKS - 1 + len(RECOVERY_STRATEGIES)


class CandidateRecoveryExhausted(ExecutionError):
    def __init__(self, reason, state):
        super().__init__("checks_failed", "Sandbox checks failed without sufficient progress toward verification")
        self.reason = reason
        self.checked_candidates = len(state["checked"])
        self.repair_attempts = state["repair_attempts"]
        self.strategy_switches = state["strategy_switches"]


def candidate_digest(edits, *, include_base=False):
    changes = []
    for row in edits:
        content = digest(row["content"].encode("utf-8"))
        # Reverting one draft file to its base bytes does not change the
        # effective candidate. Retain the original edits for broker validation.
        if include_base or content != row.get("expected_sha256"):
            changes.append((row["path"], content))
    return digest(json.dumps(sorted(changes), separators=(",", ":")).encode())


def check_progress(result):
    """Count passing observations from the frozen contract, not model reports."""
    browser = result.get("browser") or {}
    browsers = [*result.get("browser_replays", ()), *([browser] if browser else [])]
    cli = result.get("cli") or {}
    behavioral = sum(
        check.get("passed") is True and not check.get("skipped")
        for page in browsers for viewport in page.get("viewports", ())
        for check in viewport.get("checks", ())
    ) + sum(check.get("passed") is True for page in browsers for check in page.get("api_results", ()))
    behavioral += sum(passed is True for passed in cli.get("files", {}).values()) + (cli.get("stdout") is True)
    commands = result.get("commands", ())
    if browsers or cli:
        # A check can reach the target and observe its text without matching.
        # Preserve that repair when equally many checks pass, so a later
        # attempt can address the behavior instead of recreating the control.
        observed_failures = sum(
            1 + (check.get("type") == "click_expect_change" and check["failure_reason"] == "text_mismatch")
            for page in browsers for viewport in page.get("viewports", ())
            for check in viewport.get("checks", ())
            if check.get("passed") is False and not check.get("skipped")
            and check.get("failure_reason") in {"text_mismatch", "text_unchanged"}
            and isinstance(check.get("observed_text"), str)
        )
        return 2, behavioral, observed_failures
    if commands:
        return 1, sum(command["exit_code"] == 0 for command in commands), 0
    return 0, 0, 0


def _observation(result, progress):
    if result.get("error") == "retained_browser_replay_failed":
        profile = "retained_browser"
    elif result.get("browser"):
        profile = "browser"
    elif result.get("cli"):
        profile = "cli"
    else:
        profile = "commands" if result.get("commands") else "verification"
    return {"profile": profile, "progress": progress}


async def verify_candidates(edits, *, base, verify, repair, recover, blocker, failure_text, emit, node_id,
                            state=None, persist=None, describe_setback=None):
    """Keep the staged source and failure evidence across a transient interruption."""
    if state is None:
        state = {"version": 2, "base": base, "edits": edits, "checked": [], "best": [-1, -1, 0],
                 "non_improving": 0, "failure": None}
    elif (state.get("version") not in {1, 2} or state.get("base") != base
          or not all(isinstance(item, str) and re.fullmatch(r"[a-f0-9]{64}", item)
                     for item in state.get("checked", ()))):
        raise ExecutionError("conflict", "The saved candidate does not match the current source base")
    legacy = state.get("legacy_fingerprints", state["version"] == 1)
    # Persisted state belongs to the caller. Update it only after the operation settles.
    state = dict(state, version=2, checked=list(state["checked"]),
                 repeats=list(state.get("repeats", ())), observations=list(state.get("observations", ())))
    # Older cursors consumed a repair for every verified candidate after the
    # initial one, plus any staged proposal awaiting its check.
    state.setdefault("repair_attempts", max(0, len(state["checked"]) - 1) + int("repair_anchor" in state))
    state.setdefault("repair_pending", False)
    state.setdefault("strategy_switches", 0)
    if legacy:
        state["legacy_fingerprints"] = True
        anchor = state.get("repair_anchor", state)["edits"]
        old_fingerprint = candidate_digest(anchor, include_base=True)
        if old_fingerprint in state["checked"]:
            state["checked"][state["checked"].index(old_fingerprint)] = candidate_digest(anchor)
    if len(state["best"]) == 2:
        state["best"] = [*state["best"], 0]

    def save():
        if persist is not None:
            persist(state)

    def report(status, *, reason=None):
        switches = state["strategy_switches"]
        if switches:
            observations = state["observations"]
            emit("engineering.recovery", {
                "node_id": node_id, "status": status, "strategy": RECOVERY_STRATEGIES[switches - 1],
                "checked_candidates": len(state["checked"]) + (status == "verified"),
                "repair_attempts": state["repair_attempts"], "strategy_switches": switches,
                **({"failure_profile": observations[0][1]["profile"]} if observations else {}),
                **({"stop_reason": reason} if reason else {}),
            })

    def exhausted(reason):
        report("exhausted", reason=reason)
        return CandidateRecoveryExhausted(reason, state)

    while True:
        staged = False
        if state["failure"] is not None:
            if len(state["checked"]) >= MAX_CHECKS:
                raise exhausted("check_limit")
            if state["non_improving"] >= MAX_NON_IMPROVING_CHECKS:
                raise exhausted("no_progress")
            if state.get("recovery_exhausted"):
                raise exhausted("repair_limit")
            if not state["repair_pending"]:
                if state["repair_attempts"] >= MAX_REPAIR_ATTEMPTS:
                    raise exhausted("repair_limit")
                state.update(repair_attempts=state["repair_attempts"] + 1, repair_pending=True)
                save()
            attempt = state["repair_attempts"]
            strategy = state["strategy_switches"]
            detail = {"stage": "correct", "node_id": node_id, "attempt": attempt, "progress": state["best"][1]}
            if strategy:
                detail.update(strategy=RECOVERY_STRATEGIES[strategy - 1], reason="repeated_candidate")
            emit("run.stage", detail)
            # A regression can discard passing behavior. Resume from the best
            # observed source and its matching evidence, even after restart.
            args = state["edits"], state["failure"], attempt - 1
            if strategy:
                observations = dict(state["observations"])
                repaired = await recover(*args, {
                    "strategy": detail["strategy"], "repeated": state["repeats"],
                    "checked": [{"id": fp[:12], **observations.get(fp, {})}
                                for fp in state["checked"]],
                })
            else:
                repaired = await repair(*args)
            state.update(repair_anchor={"edits": state["edits"], "failure": state["failure"]},
                         edits=repaired, failure=None, repair_pending=False)
            staged = True

        fingerprint = candidate_digest(state["edits"])
        if legacy and fingerprint not in state["checked"]:
            stored_fingerprint = candidate_digest(state["edits"], include_base=True)
            if stored_fingerprint in state["checked"]:
                fingerprint = stored_fingerprint
        if fingerprint in state["checked"]:
            anchor = state.pop("repair_anchor", None)
            if anchor is None:
                raise ExecutionError("conflict", "The saved repeated candidate has no repair starting point")
            state.update(anchor)
            state["repeats"].append({"id": fingerprint[:12], "repair_attempt": state["repair_attempts"]})
            if state["strategy_switches"] == len(RECOVERY_STRATEGIES):
                state["recovery_exhausted"] = True
            else:
                state["strategy_switches"] += 1
            save()
            continue
        if staged:
            save()
        emit("run.stage", {"stage": "verify", "node_id": node_id, "attempt": len(state["checked"]) + 1})
        result = await verify(state["edits"])
        if type(result.get("ok")) is not bool:
            raise ExecutionError("invalid_evidence", "The broker did not report whether verification passed")
        if result["ok"] is True:
            report("verified")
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
        state["observations"].append((fingerprint, _observation(result, progress)))
        save()

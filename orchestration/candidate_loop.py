"""Resume bounded candidate verification from recorded broker observations."""

import json
import re

from execution.protocol import ExecutionError, digest
from execution.web_builds import REACT


MAX_CHECKS = 5
MAX_NON_IMPROVING_CHECKS = 2
RECOVERY_STRATEGIES = ("inspect_and_repair", "rework_behavior")
RECOVERY_REASONS = {
    "repeated_candidate": "A repair reproduced already rejected source.",
    "repeated_failure": "Different drafts failed the same check without progress.",
    "verification_regression": "The last change lost verification progress. The best draft was restored.",
}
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


_TS_ERROR = re.compile(r"src/(?:[\w-]+/)*[\w.-]+\.tsx?\([1-9][0-9]*,[1-9][0-9]*\): error TS[0-9]{3,5}: \S")


def _compiler_diagnostics(command):
    """Fingerprint complete, distinct plain tsc diagnostics from the registered driver."""
    text = command.get("stdout")
    # Broker._command_receipt retains only the last 4000 characters per stream.
    # A tail can start with an apparently valid source location.
    if (set(command) != {"id", "argv", "exit_code", "duration_ms", "stdout", "stderr", "outputs"}
            or command["argv"] not in (list(REACT.build), list(REACT.typecheck))
            or command["exit_code"] != 2 or command["stderr"] != "" or command["outputs"] != {}
            or not isinstance(text, str) or len(text) >= 4000
            or not text.endswith("\n") or "\ufffd" in text):
        return None
    blocks = []
    for line in text[:-1].split("\n"):
        if not line.isprintable():
            return None
        if _TS_ERROR.match(line):
            blocks.append(line)
        elif blocks and line.startswith("  ") and line.strip():
            blocks[-1] += "\n" + line
        else:
            return None
    # Keep the command and complete location, code, message and continuation
    # together. Keep these fingerprints private to the repair cursor.
    keys = {digest(json.dumps([command["argv"], block]).encode()) for block in blocks}
    return sorted(keys) if len(keys) == len(blocks) else None


def _failure_marker(result, profile):
    """Identify a failed check independently of the candidate's source bytes.

    This marker stays in the cursor. It adds no diagnostic text or output
    hashes to events or to the worker's existing bounded failure evidence.
    """
    def marker(*identity, interactions=0, overflow=()):
        key = digest(json.dumps([profile, *identity], separators=(",", ":")).encode())
        return {"key": key, "interactions": interactions, "overflow": list(overflow)}

    if profile in {"browser", "retained_browser"}:
        replays = result.get("browser_replays", ())
        pages = replays if profile == "retained_browser" else [*replays, result["browser"]]
        if not pages:
            return None
        page = pages[-1]
        failed, gaps = [], []
        for view in page.get("viewports", ()):
            width, document = view.get("width"), view.get("document_width")
            for position, check in enumerate(view.get("checks", ())):
                if check.get("passed") is not False or check.get("skipped") or not check.get("type"):
                    continue
                # The frozen action sequence includes the initial HTTP check.
                status = view.get("status") if check["type"] == "http_status" else None
                failed.append((width, position, check["type"], status, check.get("failure_reason"),
                               check.get("expected_in_control_value", False)))
                if (check["type"] == "responsive" and type(width) is int and type(document) is int
                        and 0 < width < document <= 2**31 - 1):
                    gaps.append(document - width)
        for index, check in enumerate(page.get("api_results", ())):
            if check.get("passed") is False:
                failed.append(("api", index, check.get("status")))
        if failed:
            interactions = sum(
                check.get("passed") is True and not check.get("skipped")
                for row in pages for view in row.get("viewports", ()) for check in view.get("checks", ())
                if check.get("type") not in {None, "http_status", "responsive"}
            ) + sum(check.get("passed") is True for row in pages for check in row.get("api_results", ()))
            return marker(len(replays), failed, interactions=interactions,
                          overflow=gaps if len(gaps) == len(failed) else ())
        return None

    commands = result.get("commands", ())
    if commands and commands[-1].get("exit_code"):
        command = commands[-1]
        # The same command may exit at two unrelated errors. Use the broker's
        # bounded diagnostic, excluding volatile receipt IDs and elapsed time.
        diagnostic = command.get("stderr") or command.get("error_excerpt") or command.get("stdout")
        failed = marker("exit", len(commands), command.get("argv"), command["exit_code"], diagnostic)
        if profile == "commands" and len(commands) == 1 and set(result) <= {"ok", "commands", "browser"}:
            if errors := _compiler_diagnostics(command):
                failed["compiler_errors"] = errors
        return failed
    if profile == "cli":
        cli = result["cli"]
        mismatches = sorted(path for path, match in cli.get("files", {}).items() if match is False)
        if mismatches or cli.get("stdout") is False:
            # Two distinct, wrong CLI answers are different observations.
            # Include only mismatching file digests and bounded stdout in the hash.
            stdout = commands[-1].get("stdout") if commands and cli.get("stdout") is False else None
            outputs = commands[-1].get("outputs", {}) if commands else {}
            return marker("cli", [(path, outputs.get(path)) for path in mismatches], cli.get("stdout"), stdout)
    if result.get("error") in {"cli_outputs_missing_or_unsafe", "cli_entry_missing", "cli_fixture_conflict",
                                "missing_build_outputs", "test_count_unverified"}:
        return marker(result["error"])
    return None


def _progress_change(best, progress, previous, current):
    if progress != best:
        return 1 if progress > best else -1
    if not (previous and current):
        return 0
    # Keep a partial repair only if it removed errors without introducing or
    # changing another. Older checkpoints lack this optional comparison.
    if (previous.get("compiler_errors") and current.get("compiler_errors")
            and set(current["compiler_errors"]) < set(previous["compiler_errors"])):
        return 1
    # On a tie, do not trade away an interaction for a layout pass. For
    # layout-only failures require monotone improvement at the same widths.
    if previous["interactions"] != current["interactions"]:
        return current["interactions"] - previous["interactions"]
    before, after = previous["overflow"], current["overflow"]
    if previous["key"] == current["key"] and len(before) == len(after) and before != after:
        if all(new <= old for new, old in zip(after, before)):
            return 1
        if all(new >= old for new, old in zip(after, before)):
            return -1
    return 0


async def verify_candidates(edits, *, base, verify, repair, recover, blocker, failure_text, emit, node_id,
                            state=None, persist=None, describe_setback=None, recheck=None):
    """Keep the staged source and failure evidence across a transient interruption."""
    if state is None:
        state = {"version": 2, "base": base, "edits": edits, "checked": [], "best": [-1, -1, 0],
                 "non_improving": 0, "failure": None}
    elif (state.get("version") not in {1, 2} or state.get("base") != base
          or state.get("switch_reason", "repeated_candidate") not in RECOVERY_REASONS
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

    def switch(reason):
        state["strategy_switches"] += 1
        state["switch_reason"] = reason

    def checks():
        return len(state["checked"]) + int(bool(state.get("rechecked")))

    while True:
        staged = False
        if state["failure"] is not None:
            if checks() >= MAX_CHECKS:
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
                detail.update(strategy=RECOVERY_STRATEGIES[strategy - 1],
                              reason=state.get("switch_reason", "repeated_candidate"))
            emit("run.stage", detail)
            # A regression can discard passing behavior. Resume from the best
            # observed source and its matching evidence, even after restart.
            args = state["edits"], state["failure"], attempt - 1
            if strategy:
                observations = dict(state["observations"])
                # The action cursor binds the exact diagnostic. A legacy
                # recovery resumed mid-inspection predates the reason field.
                repaired = await recover(*args, {
                    "strategy": detail["strategy"],
                    **({"reason": detail["reason"]} if "switch_reason" in state else {}),
                    "repeated": state["repeats"],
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
                switch("repeated_candidate")
            save()
            continue
        if staged:
            save()
        emit("run.stage", {"stage": "verify", "node_id": node_id, "attempt": checks() + 1})
        result = await verify(state["edits"])
        if type(result.get("ok")) is not bool:
            raise ExecutionError("invalid_evidence", "The broker did not report whether verification passed")
        if result["ok"] is True:
            report("verified")
            return {"evidence": result, "edits": state["edits"]}
        if error := blocker(result):
            raise error
        failure = failure_text(result)
        if recheck and checks() == 0 and MAX_CHECKS > 1:
            # One corroborating run of the unchanged first draft. A failed
            # alternative cannot replace the original diagnostic or its score.
            proof = await recheck(state["edits"], failure)
            if proof is not None:
                state["rechecked"] = True
                if type(proof.get("ok")) is not bool:
                    raise ExecutionError("invalid_evidence", "Missing corroborating verification result")
                if proof["ok"]:
                    return {"evidence": proof, "edits": state["edits"]}
                if error := blocker(proof):
                    raise error
        progress = list(check_progress(result))
        observation = _observation(result, progress)
        marker = _failure_marker(result, observation["profile"])
        best_marker = state.get("best_marker")
        anchor = state.pop("repair_anchor", None)
        change = _progress_change(state["best"], progress, best_marker, marker)
        if change > 0:
            state.update(best=progress, best_marker=marker, non_improving=0, failure=failure)
        else:
            state["non_improving"] += 1
            # Spend the next existing repair differently, before the second
            # setback exhausts the budget. Never count a switch we cannot use.
            if (anchor and marker and best_marker and state["strategy_switches"] < len(RECOVERY_STRATEGIES)
                    and checks() + 1 < MAX_CHECKS and state["repair_attempts"] < MAX_REPAIR_ATTEMPTS
                    and state["non_improving"] < MAX_NON_IMPROVING_CHECKS):
                if change < 0:
                    switch("verification_regression")
                elif marker["key"] == best_marker["key"]:
                    switch("repeated_failure")
            if anchor and describe_setback:
                # Roll back the source, but do not ask for the same repair
                # again without telling the worker which alternative failed.
                anchor = dict(anchor, failure=describe_setback(anchor, state["edits"], failure))
            state.update(anchor or {"failure": failure})
        state["checked"].append(fingerprint)
        state["observations"].append((fingerprint, observation))
        save()

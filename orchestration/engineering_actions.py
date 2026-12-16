"""Iterative, disposable engineering work. Only the verifier can authorize a delivery."""

import json
from dataclasses import dataclass

from pydantic import ValidationError

from execution.protocol import Candidate, ExecutionError, SourceEdit, digest, source_path
from orchestration.action_engine import action_key, run_actions
from orchestration.reports import InvalidReport

# This is the entire model-facing vocabulary. Binding fields are supplied separately.
_PROBES = {
    "inspect": (set(), set()), "read": ({"path"}, {"offset", "limit"}),
    "search": ({"query"}, set()), "build": (set(), set()), "test": (set(), set()),
    "typecheck": (set(), set()), "lint": (set(), set()), "serve": (set(), set()),
    "browser": ({"check"}, {"selector"}), "cli": ({"runtime", "entry"}, set()),
}
_EDITS = {"write": {"path", "content"}, "patch": {"path", "old", "new"}}
MAX_DECISIONS = 48
MAX_READ_CHARS = 4000


@dataclass(frozen=True)
class InspectedEdit:
    """One proposal with full broker source from that model invocation only."""
    action: dict
    source: str


class Correction(InvalidReport):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def _checked(raw, state, existing, manifest, required):
    offered = None
    if isinstance(raw, InspectedEdit):
        offered, raw = raw.source, raw.action
    if not isinstance(raw, dict) or not isinstance(raw.get("action"), str):
        raise Correction("choose_one_action")
    name = raw["action"]
    if name == "submit" and raw.keys() == {"action"}:
        if (not state["files"] or required - state["files"].keys()
                or manifest and set(state["files"]) != set(manifest)):
            raise Correction("complete_required_files")
        return raw
    if name in _PROBES:
        required, optional = _PROBES[name]
        keys = raw.keys() - {"action"}
        if not required <= keys <= required | optional:
            raise Correction("invalid_probe_fields")
        if name == "read":
            source_path(raw["path"])
            if raw["path"] not in existing and raw["path"] not in state["files"]:
                raise Correction("read_listed_paths")
            if (type(raw.get("offset", 0)) is not int or not 0 <= raw.get("offset", 0) <= 262144
                    or type(raw.get("limit", 1000)) is not int or not 1 <= raw.get("limit", 1000) <= MAX_READ_CHARS):
                raise Correction("invalid_read_range")
            return {"offset": 0, "limit": 1000, **raw}
        return raw
    if name not in _EDITS:
        raise Correction("choose_registered_action")
    keep_editing = raw.get("continue", False)
    if type(keep_editing) is not bool:
        raise Correction("invalid_edit_fields")
    raw = {key: value for key, value in raw.items() if key != "continue"}
    keys = _EDITS[name]
    if raw.keys() - {"action"} != keys or any(type(raw[k]) is not str for k in keys):
        raise Correction("invalid_edit_fields")
    path = source_path(raw["path"])
    if manifest and path not in manifest:
        raise ExecutionError("scope_denied", "The edit is outside the requested source inventory")
    if offered is not None and (path in state["files"] or path in state["read"]
                                or digest(offered.encode()) != existing.get(path)):
        raise ExecutionError("conflict", "Inspected source does not match the candidate")
    original = state["files"].get(path, state["read"].get(path, offered))
    if path in existing and original is None:
        state["needs_read"] = path
        raise Correction("read_entire_file_before_edit")
    if name == "patch":
        if original is None or not raw["old"] or original.count(raw["old"]) != 1:
            state["failed_patch"] = path
            raise Correction("use_unique_existing_anchor")
        content = original.replace(raw["old"], raw["new"], 1)
    else:
        content = raw["content"]
    if not content.strip() or "\0" in content or len(content) > 32000:
        raise Correction("invalid_source_size")
    if content == original:
        raise Correction("unchanged_source")
    files = {**state["files"], path: content}
    if len(files) > 24 or sum(len(v.encode()) for v in files.values()) > 60000:
        raise ExecutionError("limit", "Source changes exceed the engineering limit")
    if offered is not None:
        # Only the validated pending write needs this source across a restart.
        state["read"][path] = offered
    return {"action": "write", "path": path, "content": content, **({"continue": True} if keep_editing else {})}


def inspected_sources(workspace, state):
    """Reuse only complete, visible source already returned by the broker."""
    complete = {}
    cached = sum(len(t.encode()) for field in ("partial", "read") for t in state[field].values())
    remaining = min(3000, 60000 - cached)
    for row in workspace["files"]:
        if any(row["path"] in state[key] for key in ("files", "read", "partial")):
            continue
        excerpt = row.get("excerpt")
        if not isinstance(excerpt, str):
            continue
        raw = excerpt.encode()
        if len(raw) <= remaining and len(raw) == row.get("bytes") and digest(raw) == row["sha256"]:
            complete[row["path"]] = excerpt
            remaining -= len(raw)
    return complete


def fit_work_sources(data, sources, *, preferred, fits):
    """Keep whole source bodies, never partial edit authority, in the admitted window."""
    visible = data.get("observation") or {}
    inspected = data.pop("inspected_source", {})
    ordered = sorted({**inspected, **sources}.items(), key=lambda pair: (
        pair[0] not in preferred, pair[0] not in sources, len(pair[1].encode()), pair[0]))
    for path, text in ordered:
        if visible.get("path") == path and visible.get("content") == text:
            continue
        key = "current_source" if path in sources else "inspected_source"
        proposed = {**data.get(key, {}), path: text}
        # Try the target before expendable advice. Keep the user turns, live
        # observation, failed checks and exact edit constraints in every trial.
        trial = {**data, key: proposed}
        if key == "current_source":
            trial.pop("draft_interfaces", None)
        if fits(trial):
            data = trial
        elif path in preferred:
            reduced = {k: v for k, v in trial.items() if k not in ("history", "advice", "project_evidence")}
            if fits(reduced):
                data = reduced
    return data


def reconsider_probe(data, current, starter, web, *, gaps, incomplete, fits):
    """Refocus on the same confirmed revision without turning a diagnostic into proof."""
    authored = {p: text for p, text in current["files"].items()
                if starter.get(p) != text and (web is None or web.editable(p))}
    observation = current.get("observation") or {}
    failed = observation.get("ok") is False
    hint = "That duplicate was not dispatched. " if data.get("feedback") == "repeated_action" else ""
    if failed:
        hint += "The last probe failed. "
    hint += "Choose a different action using the draft and last observation. "
    if observation.get("next_offset") is not None:
        hint += "For a partial read continue at next_offset. "
    trial = dict(data)
    if incomplete:
        hint += "Finish missing files and separate components first."
    elif gaps:
        trial["unresolved_local_imports"] = gaps
        hint += "Check the unresolved imports and complete the missing work."
    elif current.get("continue_editing"):
        hint += "Continue your unfinished edits."
    elif failed:
        if observation.get("error") in {"checks_unavailable", "unsupported_environment", "sandbox_timeout"}:
            hint += "Inspect the available checks or select another supported probe. Keep the existing requirements."
        else:
            hint += "Inspect the failing source or correct the probe arguments. Preserve unrelated work."
    else:
        hint += 'If complete, return {"action":"submit"} to run checks. Otherwise edit or try a new probe.'
    trial["next"] = hint
    if not fits(trial):
        return data
    visible = authored if starter else {**current["read"], **authored}
    preferred = set(gaps) | {observation.get("path")}
    return fit_work_sources(trial, visible, preferred=preferred, fits=fits)


def confirmed_draft(state, observation):
    """Only a confirmed write or a complete reread can trigger early verification."""
    last = observation or {}
    if state.get("continue_editing"):
        return False
    if set(last) == {"written", "development"}:
        return isinstance(last["written"], str) and last["written"] in state["files"]
    # A partial read, a different file or a fresh diagnostic still needs a decision.
    return bool(last.get("action") == "read" and last.get("ok") is True
                and last.get("offset") == 0 and last.get("next_offset") is None
                and isinstance(last.get("path"), str)
                and last.get("content") and state["files"].get(last["path"]) == last["content"])


def _track_draft_read(state, action, observation):
    """Track only contiguous, byte-for-byte matching windows on an unchanged draft."""
    path = action.get("path")
    if (action["action"] != "read" or path not in state["files"] or state.get("continue_editing")
            or observation.get("ok") is not True or not observation.get("content")):
        state.pop("draft_inspections", None)
        return
    rows = state.setdefault("draft_inspections", {})
    record = rows.get(path) if action["offset"] else None
    if not isinstance(record, dict):
        record = {"through": 0, "requests": []}
    source, text, offset = state["files"][path], observation["content"], action["offset"]
    end = offset + len(text)
    if (offset != record["through"] or source[offset:end] != text
            or observation.get("next_offset") != (end if end < len(source) else None)):
        state.pop("draft_inspections", None)
        return
    record["requests"].append(action_key(state["files"], action))
    record["through"] = end
    rows[path] = record


def inspection_followup(state, raw, starter):
    """Use an exact repeat to inspect the next authored file, or verify a fully read draft."""
    inspected = state.get("draft_inspections", {})
    if (not inspected or state.get("continue_editing") or not isinstance(raw, dict)
            or raw.get("action") != "read" or not isinstance(raw.get("path"), str)):
        return None
    files = state["files"]
    authored = {p for p, text in files.items() if starter.get(p) != text}
    if raw["path"] not in authored.intersection(inspected) or any(
            not isinstance(row, dict) or p not in files or row.get("through") != len(files[p])
            for p, row in inspected.items()):
        return None
    try:
        action = _checked(raw, state, {}, (), set())
    except Correction:
        return None
    if action_key(files, action) not in inspected[action["path"]]["requests"]:
        return None
    remaining = authored.difference(inspected)
    if not remaining:
        return {"action": "submit"}
    # Do not infer coverage. The broker must still observe this exact source,
    # and the normal persisted action journal checks for duplicate dispatch.
    path = min(remaining, key=lambda p: (len(files[p]), p))
    if len(files[path]) <= MAX_READ_CHARS:
        return {"action": "read", "path": path, "limit": MAX_READ_CHARS}
    return None


def _record_read(state, observation, existing):
    path = observation["path"]
    if path not in existing or path in state["files"]:
        return
    if observation["sha256"] != existing[path]:
        raise ExecutionError("conflict", "The source changed during the read")
    if path in state["read"]:
        return
    prefix = state["partial"].get(path, "")
    if observation["offset"] == 0:
        prefix = ""
    if len(prefix) != observation["offset"]:
        return
    text = prefix + observation["content"]
    if observation["next_offset"] is not None and len(text) <= len(state["partial"].get(path, "")):
        return
    total = sum(len(v.encode()) for part in ("partial", "read") for k, v in state[part].items() if k != path)
    if total + len(text.encode()) > 60000:
        # Never treat a truncated window as permission to replace an existing file.
        state["partial"].pop(path, None)
        observation["edit_limit"] = True
    elif observation["next_offset"] is not None:
        state["partial"][path] = text
    elif digest(text.encode()) == existing[path]:
        state["partial"].pop(path, None)
        state["read"][path] = text
    else:
        raise ExecutionError("invalid_evidence", "The source windows did not match the inspected file")


async def develop(*, workspace, scope, project, goal, broker, propose, emit, node_id, persist, state,
                  manifest=(), contract=None, initial=None, previous=(), failure=None, binding=None, required=(),
                  read_fits=None, prepare_read=None, investigation_only=False):
    """Collect model-selected actions until a draft is submitted. No verification authority here."""
    base = workspace["base"]
    existing = {row["path"]: row["sha256"] for row in workspace["files"]}
    required = set(required)
    signature = action_key([project, scope, base, goal, binding, list(manifest), sorted(required)],
                           [contract, previous, failure])
    if state is None:
        state = {"version": 2, "signature": signature, "files": {e["path"]: e["content"] for e in previous},
                 "partial": {}, "read": {}, "observation": None, "history": [], "submitted": False}
    elif state.get("version") != 2 or state.get("signature") != signature:
        raise ExecutionError("conflict", "The saved draft belongs to another execution or check contract")

    def edits(files):
        return [SourceEdit(path=path, content=content, expected_sha256=existing.get(path)).model_dump()
                for path, content in files.items()]

    async def choose(current):
        if current["action_engine"]["decisions"] == 1 and initial:
            return initial
        return await propose(current)

    def validate(raw, current):
        try:
            if failure and raw == {"action": "submit"} and current["files"] == {
                    edit["path"]: edit["content"] for edit in previous}:
                raise Correction("repair_before_resubmitting")
            action = _checked(raw, current, existing, manifest, required)
            if investigation_only and action["action"] not in {"inspect", "read", "search", "write", "submit"}:
                raise Correction("investigate_source_before_verification")
            return action
        except (ValidationError, UnicodeError):
            raise Correction("invalid_action_format") from None

    async def apply(action, current):
        name = action["action"]
        if name == "submit":
            current["submitted"] = True
            return
        files = current["files"]
        if name == "write":
            files = {**files, action["path"]: action["content"]}
            probe = {"name": "inspect"}
        else:
            probe = {"name": name, **{k: v for k, v in action.items() if k != "action"}}
        args = Candidate(base=base, edits=edits(files)).model_dump(exclude={"worktree"})
        try:
            result = await broker.call(project, "engineering.explore", {**scope, **args, "action": probe})
        except ExecutionError as error:
            # A development diagnostic can change the next action. Authority and
            # infrastructure failures must escape to the supervisor unchanged.
            if name == "write" or error.code not in {"invalid_arguments", "unsupported_environment", "cli_entry_missing",
                                                     "checks_unavailable", "invalid_command", "sandbox_timeout"}:
                raise
            result = {"base": base, "action": name, "ok": False, "error": error.code}
        if (result.get("base") != base or result.get("action") != probe["name"]
                or type(result.get("ok")) is not bool):
            raise ExecutionError("invalid_evidence", "Mismatched development observation")
        if name == "write":
            if not result["ok"]:
                raise ExecutionError("invalid_source", "The broker rejected the source draft")
            current["files"] = files
            current["continue_editing"] = action.get("continue", False)
            current["read"].pop(action["path"], None)
            # Only a closed inventory or a repair has a known end. Hand the
            # exact draft to the verifier without spending another decision on
            # a submit envelope. Open projects can still grow incrementally.
            complete = manifest and set(files) == set(manifest) and required <= files.keys()
            if (complete or failure and contract) and not action.get("continue"):
                _checked({"action": "submit"}, current, existing, manifest, required)
                current["submitted"] = True
        if name == "read" and result["ok"]:
            if result.get("path") != action["path"] or result.get("offset") != action["offset"]:
                raise ExecutionError("invalid_evidence", "The read returned a different source window")
            # Limit the window before recording coverage. Never authorize a
            # replacement with text which was removed to fit model context.
            if prepare_read is not None:
                await prepare_read()
            while read_fits and len(result["content"]) > 1 and not read_fits(result, current):
                content = result["content"][:len(result["content"]) // 2]
                end = result["offset"] + len(content)
                result = dict(result, content=content, end_offset=end, next_offset=end)
            _record_read(current, result, existing)
        observation = {key: value for key, value in result.items() if key not in {"base", "candidate_revision"}}
        if name == "write":
            observation = {"written": action["path"], "development": result.get("development", {})}
        if len(json.dumps(observation, ensure_ascii=False).encode()) > 24000:
            observation = {"action": name, "ok": result["ok"], "truncated": True,
                           "excerpt": json.dumps(observation, ensure_ascii=False)[:3000]}
        current["observation"] = observation
        if not existing and not failure and contract is None and workspace.get("selected_web_build"):
            _track_draft_read(current, action, observation)
        current.pop("failed_patch", None)
        current.pop("needs_read", None)
        current["history"] = (current["history"] + [
            {"action": name, "ok": result["ok"], **({"path": action["path"]} if "path" in action else {})}
        ])[-8:]
        emit("engineering.observed", {"node_id": node_id, "action": name, "ok": result["ok"],
                                      "files": len(files)})

    def coverage(current):
        # Only contiguous, broker-bound progress counts. Reading the same
        # prefix or changing the wording of a proposal does not extend it.
        return {**{p: len(text) for p, text in current["partial"].items()},
                **{p: "complete" for p in current["read"]}}

    await run_actions(
        state=state, propose=choose, validate=validate, execute=apply,
        revision=lambda s: action_key(base, s["files"]), finished=lambda s: s["submitted"],
        emit=emit, node_id=node_id, persist=persist, max_actions=MAX_DECISIONS,
        recover=lambda error, _: getattr(error, "reason", "invalid_action"), recovery_evidence=coverage,
    )
    return edits(state["files"])

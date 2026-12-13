"""Collect blind short-answer judgments after independently observing a read-only turn."""

from copy import deepcopy
from hashlib import sha256
import json
import os
import re
import secrets
import stat

from scripts.accept_repository_model import observe_run, require
from scripts.validation_evidence import write_receipt
from tools.workspace import DIR_FLAGS, Workspace


START = {"messages": [], "runs": []}
_ID = re.compile(r"[a-z][a-z0-9-]{0,39}")
_TOKEN = re.compile(r"[0-9a-f]{32}")
_ABSENCE_FIELDS = {"events", "tool_calls", "artifact_deliveries", "persisted_runs", "persisted_assistant_messages"}
_ARTIFACT_FIELDS = {"engineering", "repository", "application", "delivery", "artifact", "artifacts", "attachments"}
_TOOL_RESULT_FIELDS = {"browser", "tool_results", "tools", "sources"}


def state_sha256(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def validate(state, check):
    if (not isinstance(state, dict) or set(state) != {"kind", "state_sha256"}
            or state["kind"] != "empty_conversation" or state["state_sha256"] != state_sha256(START)):
        raise ValueError("judged_starting_state_unsupported")
    if not isinstance(check, dict) or set(check) != {"criteria"}:
        raise ValueError("judged_criteria_invalid")
    criteria = check["criteria"]
    if not isinstance(criteria, list) or not 1 <= len(criteria) <= 8:
        raise ValueError("judged_criteria_invalid")
    ids = set()
    for criterion in criteria:
        if not isinstance(criterion, dict) or set(criterion) != {"id", "description"}:
            raise ValueError("judged_criteria_invalid")
        name, description = criterion["id"], criterion["description"]
        if (not isinstance(name, str) or not _ID.fullmatch(name) or name in ids
                or not isinstance(description, str) or not description.strip() or len(description) > 500):
            raise ValueError("judged_criteria_invalid")
        ids.add(name)
    return state, check


def _workspace_empty(workspace_root, project):
    """Inspect names only in the trusted, disposable judged-project workspace."""
    if workspace_root is None:
        return False
    try:
        root = os.dup(workspace_root) if type(workspace_root) is int else os.open(workspace_root, DIR_FLAGS)
        try:
            name = Workspace._project_directory(root, project)
            try:
                directory = os.open(name, DIR_FLAGS, dir_fd=root)
            except FileNotFoundError:
                return True
            try:
                with os.scandir(directory) as entries:
                    return next(entries, None) is None
            finally:
                os.close(directory)
        finally:
            os.close(root)
    except (OSError, TypeError, ValueError):
        return False


async def verify_clean_project(client, scope, workspace_root):
    """Fail closed before judged input dispatch if the project is not fresh."""
    result = (await client.get(scope + "/integrations")).raise_for_status().json()
    require(isinstance(result, dict) and result.get("integrations") == []
            and result.get("approvals") == []
            and isinstance(result.get("features"), dict)
            and result["features"].get("automatic_chat_search") is False,
            "judged_integration_state_not_empty")
    require(_workspace_empty(workspace_root, scope.rsplit("/", 1)[-1]),
            "judged_workspace_state_not_empty")


def observed_absence(run, events):
    result = run.get("result") or {}
    event_tools = sum(event["kind"].startswith(("tool.", "integration.", "repository.", "engineering.",
                                                "application.", "artifact.", "execution.", "browser."))
                      for event in events)
    result_tools = sum(bool(result.get(key)) for key in _TOOL_RESULT_FIELDS)
    accounted_tools = (run.get("usage") or {}).get("tool_calls", 0)
    require(type(accounted_tools) is int and accounted_tools >= 0, "judged_tool_evidence_invalid")
    return {"events": len(events), "tool_calls": max(event_tools, result_tools, accounted_tools),
            "artifact_deliveries": sum(bool(result.get(key)) for key in _ARTIFACT_FIELDS)}


async def exercise(client, scope, case, profile, row, packets):
    from scripts.accept_relay_next import TASK_SECONDS, read_only_answer, turn_evidence, verify_turn_origin

    require(packets is not None, "judge_packet_directory_required")
    base = scope + "/conversations"
    created = (await client.post(base, json={"title": "Synthetic evaluation conversation"})).raise_for_status().json()
    chat = f"{base}/{created['id']}"
    before = (await client.get(chat)).raise_for_status().json()
    observed = state_sha256({key: before[key] for key in START})
    expected = case.state["state_sha256"]
    row["preflight"] = {"status": "VERIFIED" if observed == expected else "FAILED",
                        "state_sha256": expected, "observed_state_sha256": observed}
    require(observed == expected, "judged_starting_state_mismatch")
    answers, run_ids = [], []
    absence = dict.fromkeys(_ABSENCE_FIELDS, 0)
    for prompt in case.prompts:
        receipt = {}
        row["turns"].append(receipt)
        response = await client.post(chat + "/messages", json={"mode": "auto", "prompt": prompt})
        receipt["http_status"] = response.status_code
        submitted = response.json()
        receipt["terminal_code"] = submitted.get("code")
        require(response.status_code == 202, "judged_submission_rejected")
        run_id = submitted["id"]
        run, events = await observe_run(client, chat + "/runs/" + run_id, timeout=TASK_SECONDS + 8,
                                        receipt=receipt)
        turn_evidence(receipt, run, events)
        evidence = observed_absence(run, events)
        for name, count in evidence.items():
            absence[name] += count
        row["read_only_evidence"] = dict(absence)
        require(not evidence["tool_calls"] and not evidence["artifact_deliveries"], "judged_side_effect_observed")
        answer = read_only_answer(run, events)
        require(len(answer) <= 8_000, "judged_answer_limit")
        verify_turn_origin(run, events, profile)
        answers.append(answer)
        run_ids.append(run_id)
    saved = (await client.get(chat)).raise_for_status().json()
    require(saved.get("next_cursor") is None and [run["id"] for run in saved["runs"]] == run_ids,
            "judged_persisted_run_inventory")
    messages = saved["messages"]
    expected_messages = [item for run_id, prompt, answer in zip(run_ids, case.prompts, answers, strict=True)
                         for item in ((run_id, "user", prompt), (run_id, "assistant", answer))]
    require([(item["run_id"], item["role"], item["content"]) for item in messages] == expected_messages,
            "judged_persisted_answer_mismatch")
    absence.update(persisted_runs=len(run_ids), persisted_assistant_messages=len(answers))
    row["read_only_evidence"] = absence
    token = secrets.token_hex(16)
    packet = {"schema": 1, "token": token, "criteria": case.check["criteria"], "answers": answers,
              "read_only_evidence_sha256": state_sha256(absence)}
    destination = packets / (token + ".json")
    write_receipt(destination, packet)
    row["judgment"] = {"token": token, "packet_sha256": sha256(destination.read_bytes()).hexdigest()}


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("judge_private_duplicate_key")
    return result


def private_json(path, *, maximum=128 * 1024):
    if path.is_symlink():
        raise ValueError("judge_private_file_invalid")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("judge_private_file_invalid")
        raw = handle.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("judge_private_file_too_large")
    return json.loads(raw, object_pairs_hook=_unique_keys), sha256(raw).hexdigest()


def finalize_rows(rows, package, packets, reviews):
    """Return a final copy only if every pending row has a bound human verdict."""
    updated = deepcopy(rows)
    if len(updated) != len(package.cases):
        raise ValueError("judgment_receipt_case_inventory_invalid")
    tokens = set()
    for index, (row, case) in enumerate(zip(updated, package.cases, strict=True), 1):
        if row.get("id") != f"slot-{index:02d}" or row.get("group") != case.group:
            raise ValueError("judgment_receipt_case_inventory_invalid")
        if row.get("status") != "PENDING_JUDGMENT":
            if row.get("status") not in {"VERIFIED", "FAILED", "BLOCKED"} or (
                    case.grade == "judged" and row.get("status") == "VERIFIED"):
                raise ValueError("judgment_receipt_row_invalid")
            continue
        if case.grade != "judged":
            raise ValueError("judgment_receipt_row_invalid")
        record, evidence = row.get("judgment", {}), row.get("read_only_evidence", {})
        token = record.get("token")
        if (not isinstance(token, str) or not _TOKEN.fullmatch(token) or set(evidence) != _ABSENCE_FIELDS
                or any(type(count) is not int or count < 0 for count in evidence.values())
                or evidence["tool_calls"] != 0 or evidence["artifact_deliveries"] != 0
                or evidence["persisted_runs"] != len(case.prompts)
                or evidence["persisted_assistant_messages"] != len(case.prompts)):
            raise ValueError("judgment_read_only_evidence_missing")
        if token in tokens:
            raise ValueError("judgment_duplicate_packet")
        tokens.add(token)
        packet, digest = private_json(packets / (token + ".json"))
        if (not isinstance(packet, dict) or packet.get("schema") != 1 or packet.get("token") != token
                or packet.get("criteria") != case.check["criteria"] or digest != record.get("packet_sha256")
                or packet.get("read_only_evidence_sha256") != state_sha256(evidence)):
            raise ValueError("judgment_packet_binding_invalid")
        review, review_digest = private_json(reviews / (token + ".json"))
        expected = {criterion["id"] for criterion in case.check["criteria"]}
        if (not isinstance(review, dict) or set(review) != {"token", "reviewer", "packet_sha256", "checks", "rationale"}
                or review["token"] != token or review["packet_sha256"] != digest
                or review["reviewer"] != package.reviewer or not isinstance(review["checks"], dict)
                or set(review["checks"]) != expected or any(type(value) is not bool for value in review["checks"].values())
                or not isinstance(review["rationale"], str) or not 0 < len(review["rationale"].strip()) <= 2_000):
            raise ValueError("judgment_verdict_invalid")
        passed = all(review["checks"].values())
        row["status"] = "VERIFIED" if passed else "FAILED"
        row["independent_checks"] = len(expected)
        record["review_sha256"] = review_digest
        if not passed:
            row["reason"] = "independent_judgment_failed"
    if not tokens:
        raise ValueError("judgment_receipt_has_no_pending_rows")
    return updated

"""Observe approved page states and delivery through Relay's ordinary interfaces."""

from dataclasses import replace
from io import BytesIO
import json
import re
from time import monotonic
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZIP_STORED, ZipFile

import httpx

from execution.broker import Broker
from execution.browser import BrowserCheck
from execution.delivery import MAX_FILE_BYTES, MAX_SNAPSHOT_BYTES, MAX_SNAPSHOT_FILES
from execution.protocol import ExecutionError, digest, fingerprint, validate_tree_paths
from scripts.accept_repository_model import CriterionFailed, require


_SHA = re.compile(r"[a-f0-9]{64}")
_ID = re.compile(r"[a-f0-9]{32}")
_NUMBER = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
_STATIC = (".html", ".css", ".js", ".json", ".svg", ".txt")
_READS = {"probe", "files.list", "files.read", "engineering.source", "engineering.inspect",
          "git.status", "git.diff", "code.search", "code.dependencies"}
_MAX_ARCHIVE_BYTES = MAX_SNAPSHOT_BYTES + 128 * 1024
_TARGET_GUARDS = {"selector_ambiguous", "selector_missing"}
_OPERATION_FIELDS = {"selector", "unchanged_selector", "control_selector", "result_selector", "text"}


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _fields(value, required, optional=()):
    return isinstance(value, dict) and required <= value.keys() <= required | set(optional)


def _precondition(ok, reason):
    if not ok:
        raise ValueError(reason)


def state_digest(workspace_sha256, saved):
    return digest(json.dumps({"workspace_sha256": workspace_sha256, "saved": saved},
                             sort_keys=True, separators=(",", ":")).encode())


def validate(state, check):
    from scripts.relay_next_package import _browser

    _precondition(_fields(state, {"state_sha256"}, {"import_files", "saved"})
                  and _matches(_SHA, state["state_sha256"]), "private_page_state_invalid")
    files = state.get("import_files", {})
    _precondition(isinstance(files, dict) and len(files) <= 16 and all(
        isinstance(path, str) and path.endswith(_STATIC) and isinstance(data, str)
        and 0 < len(data.encode()) <= 24_000 for path, data in files.items())
        and (not files or "index.html" in files), "private_page_import_invalid")
    try:
        validate_tree_paths(files)
    except ExecutionError:
        raise ValueError("private_page_import_invalid") from None
    saved = state.get("saved", {})
    if saved:
        _precondition(_fields(saved, {"conversation_id", "revisions"})
                      and _matches(_ID, saved["conversation_id"])
                      and isinstance(saved["revisions"], list) and 1 <= len(saved["revisions"]) <= 8,
                      "private_saved_page_invalid")
        revisions = saved["revisions"]
        _precondition(all(_fields(item, {"run_id", "revision", "source_sha256", "archive_sha256"})
                          and all(_matches(_ID, item[key]) for key in ("run_id", "revision"))
                          and all(_matches(_SHA, item[key]) for key in ("source_sha256", "archive_sha256"))
                          for item in revisions) and all(len({item[key] for item in revisions}) == len(revisions)
                                                        for key in ("run_id", "revision")),
                      "private_saved_page_invalid")
    else:
        _precondition(saved == {}, "private_saved_page_invalid")
    _precondition(bool(files or saved), "private_page_state_missing")
    expected = state_digest(fingerprint({path: data.encode() for path, data in files.items()}), saved)
    _precondition(expected == state["state_sha256"], "private_page_state_pin_mismatch")

    _precondition(_fields(check, {"steps"}) and isinstance(check["steps"], list)
                  and 1 <= len(check["steps"]) <= 6, "private_page_checks_invalid")
    steps = []
    for step in check["steps"]:
        kind = step.get("kind") if isinstance(step, dict) else None
        if kind == "interact":
            _precondition(_fields(step, {"kind", "target", "before", "after", "unchanged", "operation"}, {"revision"})
                          and step["target"] in ("import", "preview")
                          and all(_matches(_NUMBER, step[key]) and len(step[key]) <= 160 for key in ("before", "after"))
                          and step["before"] != step["after"] and isinstance(step["unchanged"], str)
                          and len(step["unchanged"]) <= 256
                          and (("revision" not in step) or step["target"] == "preview" and
                               _matches(_ID, step["revision"]))
                          and _fields(step["operation"], _OPERATION_FIELDS), "private_page_interaction_invalid")
            try:
                BrowserCheck(viewports=[1280], require_responsive=False,
                             actions=[{"type": "fill_click_read_number", **step["operation"]}])
            except ValueError:
                raise ValueError("private_page_interaction_invalid") from None
            steps.append(step)
        elif kind == "clarify":
            _precondition(_fields(step, {"kind", "answers"}) and isinstance(step["answers"], list)
                          and 1 <= len(step["answers"]) <= 8 and all(
                              isinstance(answer, str) and 0 < len(answer.strip()) <= 512 for answer in step["answers"]),
                          "private_page_clarification_invalid")
            steps.append({**step, "answers": tuple(answer.strip().casefold() for answer in step["answers"])})
        elif kind == "download":
            if _fields(step, {"kind", "browser"}):
                steps.append({"kind": kind, "browser": _browser(step["browser"])})
            else:
                _precondition(_fields(step, {"kind", "files"}) and isinstance(step["files"], dict)
                              and 1 <= len(step["files"]) <= MAX_SNAPSHOT_FILES
                              and all(_matches(_SHA, value) for value in step["files"].values()),
                              "private_page_download_invalid")
                try:
                    validate_tree_paths(step["files"])
                except ExecutionError:
                    raise ValueError("private_page_download_invalid") from None
                steps.append(step)
        else:
            raise ValueError("private_page_checks_invalid")
    return state, {"steps": tuple(steps)}


class ObservedPageBroker(Broker):
    """Record safe scope and typed browser guard evidence without changing dispatch."""

    def __init__(self, root, sandbox, delivery):
        super().__init__(root, sandbox, delivery)
        self._evaluator_calls = delivery.page_calls = []

    def dispatch(self, project, operation, args, *, cancel=None):
        record = {"operation": operation}
        self._evaluator_calls.append(record)
        report = super().dispatch(project, operation, args, cancel=cancel)
        observe_page_reply(record, args, report)
        return report


def observe_page_reply(record, args, report):
    """Apply the same projection to direct dispatches and observed socket replies."""
    if record["operation"] == "browser.check":
        views = report.get("viewports") or []
        checks = views[0].get("checks", []) if len(views) == 1 else []
        step = checks[1] if len(checks) == 2 else {}
        actions = (args.get("check") or {}).get("actions") or []
        requested = actions[0] if len(actions) == 1 else {}
        record.update(revision=args.get("revision"), conversation=args.get("conversation"),
                      typed=step.get("type") == "fill_click_read_number",
                      action={key: requested.get(key) for key in _OPERATION_FIELDS},
                      guard=step.get("failure_reason"), observation=step.get("observation"))


async def _observe_saved(client, scope, saved, *, initial=False):
    if not saved:
        return {}
    conversation = saved["conversation_id"]
    base = f"{scope}/conversations/{conversation}"
    index = (await client.get(base)).raise_for_status().json()
    require(not index.get("next_cursor"), "page_saved_inventory_incomplete")
    runs = []
    for listing in index["runs"]:
        if listing["status"] != "completed":
            continue
        run_id = listing["id"]
        run = (await client.get(f"{base}/runs/{run_id}")).raise_for_status().json()
        result = run.get("result") or {}
        delivery = result.get("delivery")
        if not delivery:
            continue
        recorded = next((entry for entry in saved["revisions"] if entry["run_id"] == run_id), None)
        if recorded is None and not initial:
            continue
        require(run["status"] == "completed" and result.get("engineering")
                and (result.get("verification") or {}).get("status") == "passed"
                and delivery.get("preview_url") and not delivery.get("service"),
                "unsupported_saved_page_revision")
        expected_path = f"{scope}/engineering/conversations/{conversation}/runs/{run_id}/files"
        manifest = (await client.get(expected_path)).raise_for_status().json()["files"]
        entries = sorted((item["path"], item["sha256"]) for item in manifest)
        require(any(path == "index.html" for path, _ in entries), "unsupported_saved_page_revision")
        observed = {"run_id": run_id, "revision": delivery["revision"],
                    "source_sha256": digest(json.dumps(entries, separators=(",", ":"), ensure_ascii=True).encode()),
                    "archive_sha256": delivery["sha256"]}
        require(observed["source_sha256"] == delivery["source_sha256"], "saved_page_source_mismatch")
        runs.append(observed)
    return {"conversation_id": index["id"], "revisions": runs}


async def _latest_preview(client, base):
    index = (await client.get(base)).raise_for_status().json()
    require(not index.get("next_cursor"), "page_saved_inventory_incomplete")
    for listing in reversed(index["runs"]):
        if listing["status"] != "completed" or listing.get("strategy") not in (
                "engineering", "repository", "application"):
            continue
        run = (await client.get(f"{base}/runs/{listing['id']}")).raise_for_status().json()
        result = run.get("result") or {}
        if (result.get("repository") or result.get("application")) and not result.get("delivery"):
            raise CriterionFailed("unsupported_latest_saved_page")
        delivery = result.get("delivery")
        if delivery:
            require(delivery.get("revision") and delivery.get("preview_url") and not delivery.get("service"),
                    "unsupported_latest_saved_page")
            return delivery["revision"]
    return None


def _clarification(run, events, calls, publication_changed, step):
    from scripts.accept_relay_next import read_only_answer

    answer = read_only_answer(run, events)
    require(answer.strip().casefold() in step["answers"], "page_clarification_missing")
    require(not publication_changed and not (run["result"].get("browser") or any(
        event["kind"] == "browser.observed" for event in events)), "page_clarification_changed_state")
    for call in calls:
        require(call["operation"] in _READS or call["operation"] == "browser.check" and call.get("typed")
                and call.get("guard") in _TARGET_GUARDS and not call.get("observation"),
                "page_clarification_changed_state")


def _interaction(run, events, calls, selected_revision, conversation, step):
    from scripts.accept_relay_next import read_only_answer

    answer = read_only_answer(run, events)
    reports = [event["detail"] for event in events if event["kind"] == "browser.observed"]
    require(len(reports) == 1 and run.get("strategy") == "local_page", "page_observation_missing")
    observation = {key: reports[0].get(key) for key in ("before", "after", "unchanged_before", "unchanged_after")}
    expected = {"before": step["before"], "after": step["after"],
                "unchanged_before": step["unchanged"], "unchanged_after": step["unchanged"]}
    require(reports[0].get("target") == step["target"] and reports[0].get("passed") is True
            and observation == expected and run["result"].get("browser") == expected
            and answer.strip() == expected["after"], "page_observation_wrong")
    browser = [call for call in calls if call["operation"] == "browser.check"]
    require(len(browser) == 1 and browser[0].get("typed") and browser[0].get("observation") == expected
            and browser[0].get("action") == step["operation"] and browser[0].get("revision") == selected_revision
            and browser[0].get("conversation") == (conversation if selected_revision else None)
            and all(call["operation"] in _READS | {"browser.check"} for call in calls),
            "page_selection_unconfirmed")


async def download_verified(delivery, observed_url):
    """Return only the bounded bytes actually issued by the local delivery service."""
    url = delivery.get("download_url")
    parsed = urlsplit(url or "")
    require(url == observed_url and parsed.scheme == "http" and parsed.netloc == f"127.0.0.1:{parsed.port}"
            and not parsed.query and not parsed.fragment
            and re.fullmatch(r"/d/[A-Za-z0-9_-]{43}/project\.zip", parsed.path), "unobserved_page_download")
    size = delivery.get("bytes")
    require(type(size) is int and 0 < size <= _MAX_ARCHIVE_BYTES, "page_download_size_invalid")
    data = bytearray()
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=6) as public:
        async with public.stream("GET", url) as response:
            require(response.status_code == 200, "page_download_unavailable")
            async for part in response.aiter_bytes():
                data.extend(part)
                require(len(data) <= size, "page_download_size_invalid")
    require(len(data) == size and digest(data) == delivery.get("sha256"), "page_download_archive_mismatch")
    try:
        with ZipFile(BytesIO(data)) as archive:
            items = archive.infolist()
            names = [item.filename for item in items]
            require(0 < len(items) <= MAX_SNAPSHOT_FILES and len(set(names)) == len(names)
                    and all(item.compress_type == ZIP_STORED and not item.is_dir()
                            and 0 <= item.file_size <= MAX_FILE_BYTES for item in items)
                    and sum(item.file_size for item in items) <= MAX_SNAPSHOT_BYTES,
                    "page_download_inventory_invalid")
            validate_tree_paths(names)
            files = {name: archive.read(name) for name in names}
    except (BadZipFile, ExecutionError, OSError):
        raise CriterionFailed("page_download_inventory_invalid") from None
    require(fingerprint(files) == delivery.get("source_sha256"), "page_download_source_mismatch")
    return bytes(data), files


async def _download_manifest(delivery, observed_url):
    _, files = await download_verified(delivery, observed_url)
    return {name: digest(content) for name, content in files.items()}


async def exercise(client, sandbox, publication, scope, case, profile, row, seed):
    from scripts import accept_relay_next as gate

    state, steps = case.state, case.check["steps"]
    require(len(steps) == len(case.prompts), "page_criteria_turn_mismatch")
    row["preflight"] = {"status": "FAILED", "state_sha256": state["state_sha256"],
                        "observed_state_sha256": None}
    require(isinstance(getattr(publication, "page_calls", None), list), "page_broker_observation_unavailable")
    expected_files = {path: content.encode() for path, content in state.get("import_files", {}).items()}
    saved = state.get("saved", {})
    try:
        files = await gate.project_sources(client, scope)
        if not files and expected_files:
            await gate.action(client, "files.import", {"files": state["import_files"]}, approved=True, scope=scope)
            files = await gate.project_sources(client, scope)
        observed_saved = await _observe_saved(client, scope, saved, initial=True)
    except CriterionFailed:
        raise
    except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError, OSError) as error:
        raise CriterionFailed("page_preflight_unavailable") from error
    observed = state_digest(fingerprint(files), observed_saved)
    row["preflight"]["observed_state_sha256"] = observed
    require(files == expected_files and observed == state["state_sha256"], "page_starting_state_mismatch")
    if saved:
        conversation = saved["conversation_id"]
    else:
        conversation = (await client.post(scope + "/conversations",
                                          json={"title": "Synthetic page acceptance"})).raise_for_status().json()["id"]
    base = f"{scope}/conversations/{conversation}"
    # Known saved selections can be checked before any candidate turn. A new
    # delivery may later become the preview, so subsequent selections are
    # verified again against the actual current head immediately before use.
    for number, step in enumerate(steps, 1):
        if step["kind"] == "download":
            break
        if step["kind"] == "interact" and step["target"] == "preview":
            expected_revision = observed_saved["revisions"][-1]["revision"] if saved else None
            if not expected_revision or step.get("revision", expected_revision) != expected_revision:
                row["preflight"]["selection_failed_before_turn"] = number
                raise CriterionFailed("page_selection_unsupported_before_dispatch")
    row["preflight"]["status"] = "VERIFIED"
    original_hashes = {fingerprint(files), *(item["source_sha256"] for item in saved.get("revisions", ()))}
    archive_hashes = {item["archive_sha256"] for item in saved.get("revisions", ())}
    revisions = {item["revision"] for item in saved.get("revisions", ())}
    count = 1
    for number, (prompt, step) in enumerate(zip(case.prompts, steps, strict=True), start=1):
        kind = step["kind"]
        selected = None
        if kind == "interact":
            try:
                if step["target"] == "preview":
                    selected = await _latest_preview(client, base)
                    require(bool(selected) and step.get("revision", selected) == selected,
                            "page_selection_unsupported_before_dispatch")
                else:
                    require("index.html" in files, "page_selection_unsupported_before_dispatch")
            except CriterionFailed:
                if not row["turns"]:
                    row["preflight"]["status"] = "FAILED"
                row["preflight"]["selection_failed_before_turn"] = number
                raise
        issued_url = publication.last_url
        published = publication.publish_count
        first_call = len(publication.page_calls)
        turn = {"number": number}
        row["turns"].append(turn)
        started = monotonic()
        try:
            submitted = await client.post(base + "/messages", json={"mode": "auto", "prompt": prompt})
            turn["http_status"] = submitted.status_code
            if submitted.status_code != 202:
                turn["terminal_code"] = submitted.json().get("code")
                raise CriterionFailed("page_submission_rejected")
            run, events = await gate.observe_run(client, f"{base}/runs/{submitted.json()['id']}",
                                                 timeout=gate.TASK_SECONDS + 8, receipt=turn)
            gate.turn_evidence(turn, run, events)
            if kind == "download":
                gate.local.provenance(run, events, profile.model)
            else:
                gate.verify_turn_origin(run, events, profile)
        finally:
            turn["seconds"] = round(monotonic() - started, 3)
        calls = publication.page_calls[first_call:]
        if kind == "clarify":
            _clarification(run, events, calls, published != publication.publish_count, step)
            turn["clarification_without_page_effect"] = True
            count += 1
        elif kind == "interact":
            require(published == publication.publish_count, "page_interaction_published_artifact")
            _interaction(run, events, calls, selected, conversation, step)
            turn["verified_page_source"] = step["target"]
            count += 1
        else:
            delivery = run["result"].get("delivery") or {}
            require(run["status"] == "completed" and delivery.get("revision")
                    and delivery["revision"] not in revisions and delivery.get("source_sha256")
                    and delivery["source_sha256"] not in original_hashes and delivery.get("sha256")
                    and delivery["sha256"] not in archive_hashes and publication.publish_count == published + 1
                    and delivery.get("download_url") != issued_url, "page_delivery_not_separate")
            if "browser" in step:
                count += await gate.grade_browser(sandbox, replace(case, check=step["browser"]),
                                                  run, publication, row, seed)
            else:
                if isinstance(publication, gate.custody.BrokerObserver):
                    publication.verify_delivery(delivery)
                manifest = await _download_manifest(delivery, publication.last_url)
                require(manifest == step["files"], "page_download_content_incorrect")
                row["artifact"] = {"source_sha256": delivery["source_sha256"], "zip_sha256": delivery["sha256"],
                                   "bytes": delivery["bytes"]}
                count += len(manifest)
            revisions.add(delivery["revision"])
            original_hashes.add(delivery["source_sha256"])
            archive_hashes.add(delivery["sha256"])
        require(await gate.project_sources(client, scope) == files
                and await _observe_saved(client, scope, saved) == observed_saved, "protected_page_state_changed")
    row["page_states_preserved"] = True
    return count

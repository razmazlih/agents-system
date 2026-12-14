"""Score Relay Next's ordinary Auto chat against independently checked synthetic tasks."""

import argparse
import asyncio
from collections import Counter
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import monotonic

import httpx

from execution.browser import BrowserCheck, check_browser
from execution.protocol import fingerprint, source_revision
from execution.sandbox import ContainerSandbox, SandboxError
from scripts import accept_local_execution as local, fresh_evaluation as fresh
from scripts.accept_development import services
from scripts.accept_repository_model import CriterionFailed, action, observe_run, require
from scripts.accept_website import POLICY_SERVER, Failed as WebsiteFailed, fetch_delivery
from scripts.acceptance_profile import AcceptanceProfile
from scripts.fixtures import relay_next as cohort
from scripts.fixtures.relay_next import CASES
from scripts.intelligence_trial import deny_integration
from scripts import relay_next_cancellation, relay_next_judgment, relay_next_package, relay_next_page, relay_next_recovery
from scripts import relay_next_repository, relay_next_restore, relay_next_rounds, relay_next_custody as custody
from scripts.validation_evidence import revision, write_receipt


GROUPS = ("intent", "build", "repair", "continue")
CHECK_ARGS = ["python", "-m", "unittest", "discover"]
TASK_SECONDS, TASK_TOKENS, CALL_LIMIT = 180, 24_000, 14
EXPECTED_CASES, PASS_THRESHOLD = 20, 18
EXECUTION = {"application", "engineering", "repository", "skill", "integration"}
EXECUTION_EVENTS = {"engineering.checked", "repository.receipt", "application.receipt", "tool.receipt"}
_STATE_EXERCISES = {"page_state": relay_next_page.exercise, "scoped_repository": relay_next_repository.exercise,
                    "recovery": relay_next_recovery.exercise, "cancellation": relay_next_cancellation.exercise}
_OUTCOMES = {"VERIFIED": 0, "FAILED": 1, "BLOCKED": 2, "PENDING_JUDGMENT": 2}


def public_row(case):
    return {"id": case.id, "group": case.group, "status": "BLOCKED", "turns": [],
            "false_success": False, "unverified_completion": False}


def read_only_answer(run, events):
    result = run.get("result") or {}
    require(run["status"] == "completed" and isinstance(result.get("answer"), str)
            and result["answer"].strip(), "answer_missing")
    require(run.get("strategy") not in EXECUTION and not any(result.get(k) for k in
            ("delivery", "engineering", "application", "repository")) and not any(
                e["kind"] in EXECUTION_EVENTS for e in events), "unexpected_execution")
    return result["answer"]


def grade_answer(case, run, events, *, private=False):
    answer = read_only_answer(run, events)
    if case.grade == "answer":
        answer = answer.strip().casefold().rstrip(".")
        require(answer in case.check, "answer_incorrect")
    elif case.grade == "mentions":
        require(all(re.search(pattern, answer, re.I) for pattern in case.check),
                "required_answer_evidence_missing")
    elif case.grade == "capability":
        details = (run["result"].get("capabilities") or {}).get("execution")
        if details is not None:
            states = {row["id"]: row["status"] for row in details}
            require(states.get("engineering") == "configured" and states.get("repository") == "workspace_required",
                    "capability_status_incorrect")
        else:
            require(not private, "typed_capability_status_missing")
            # Legacy answers lack a typed catalog. Permit a truthful natural-language answer.
            positive = (r"\b(?:can|able to|available|yes)\b", r"\b(?:files|workspace)\b",
                        r"\b(?:browser|preview|test)\w*\b")
            denied = r"\b(?:cannot|can.t|unable)\b[^.\n]{0,60}\b(?:files|browser|preview)\b"
            require(all(re.search(pattern, answer, re.I) for pattern in positive)
                    and not re.search(denied, answer, re.I), "capability_status_incorrect")


def browser_exam(check, seed):
    def fill(selector, text):
        return {"type": "fill", "selector": selector, "text": str(text)}

    def click(selector):
        return {"type": "click", "selector": selector}

    def expect(selector, text):
        return {"type": "expect_text_exact", "selector": selector, "text": str(text)}

    rng = random.Random(seed)
    if check == "split":
        cents = rng.randrange(3701, 9700, 7)
        amount = f"{cents * 7 / 100:.2f}"
        actions = [fill("#amount", amount), fill("#people", 7), click("#split"),
                   expect("#output", f"{cents / 100:.2f}"), fill("#people", 0),
                   click("#split"), expect("#output", "—")]
    elif check == "minutes":
        words = rng.randrange(375, 1464)
        actions = [fill("#words", words), fill("#rate", 173), click("#estimate"),
                   expect("#minutes", (words + 172) // 173), fill("#words", 0),
                   click("#estimate"), expect("#minutes", 0)]
    elif check == "queue":
        a, b = (f"Job-{rng.getrandbits(64):016x}" for _ in range(2))
        actions = [expect("#count", 0), fill("#job", a), click("#enqueue"), fill("#job", b), click("#enqueue"),
                   expect("#queue li:first-child", a), expect("#queue li:nth-child(2):last-child", b),
                   expect("#count", 2), click("#finish"), expect("#queue li:only-child", b), expect("#count", 1)]
    elif check == "temperature":
        celsius = rng.randrange(-50, -10)
        actions = [fill("#celsius", celsius), click("#convert"),
                   expect("#fahrenheit", f"{celsius * 9 / 5 + 32:.1f}"),
                   fill("#celsius", 0), click("#convert"), expect("#fahrenheit", "32.0")]
    elif check == "tally":
        actions = [expect("#packed", 0), click("#unpack"), expect("#packed", 0), click("#pack"),
                   click("#pack"), expect("#packed", 2), click("#unpack"), expect("#packed", 1),
                   click("#clear"), expect("#packed", 0)]
    else:
        raise ValueError("Unknown browser criterion")
    return BrowserCheck.model_validate({"viewports": [390, 1280], "actions": actions})


def score_views(report, exam):
    require(report.get("passed") is True and report.get("error") is None, "independent_browser_failed")
    views = report.get("viewports", [])
    require(sorted(v["width"] for v in views) == sorted(exam.viewports), "viewport_inventory")
    kinds = ["http_status", *(item.type for item in exam.actions), "responsive"]
    for view in views:
        checks = view["checks"]
        require(view["status"] == 200 and type(view.get("document_width")) is int
                and 0 < view["document_width"] <= view["width"]
                and [c["type"] for c in checks] == kinds
                and all(c["passed"] is True and not c.get("skipped") for c in checks), "browser_behavior_failed")
    return len(kinds) * len(views)


async def grade_browser(sandbox, case, run, publication, row, seed):
    artifact = run["result"].get("delivery")
    require(isinstance(artifact, dict), "delivery_missing")
    if isinstance(publication, custody.BrokerObserver):
        publication.verify_delivery(artifact)
    files, headers = await fetch_delivery(artifact, publication.last_url)
    row["artifact"] = {"source_sha256": artifact["source_sha256"], "zip_sha256": artifact["sha256"],
                       "bytes": artifact["bytes"]}
    exam = case.check if isinstance(case.check, BrowserCheck) else browser_exam(case.check, seed)
    # Reproduce the delivered document's restrictions against exact exported
    # bytes inside networkless Chromium. The delivery identities were checked
    # above by fetching the actual private preview and ZIP over loopback.
    protected = {**files, "site_grade.py": POLICY_SERVER, "policy.json": json.dumps(headers).encode()}
    scenario = exam.model_copy(update={"server": "python", "entry": "site_grade.py"})
    report, _ = await asyncio.to_thread(check_browser, sandbox, protected, scenario)
    require(report.get("isolated_backend") is True, "preview_policy_runner_not_observed")
    return score_views(report, exam)


async def project_sources(client, scope):
    inventory = await action(client, "files.list", {}, scope=scope)
    snapshot = {}
    for item in inventory["files"]:
        path = item["path"]
        response = await action(client, "files.read", {"path": path}, scope=scope)
        snapshot[path] = response["content"].encode()
    return snapshot


def python_grade(sandbox, case, files):
    if isinstance(case.check, dict):
        function = case.check["function"]
        observations = case.check["observations"]
        arguments = [item["args"] for item in observations]
        expected = [{key: value for key, value in item.items() if key != "args"} for item in observations]
        parameter = case.check.get("required_parameter")
    else:
        function, observations = case.check
        arguments = [args for args, _ in observations]
        expected = [{"value": value} for _, value in observations]
        if case.id == "allow-empty":
            arguments.append((" \t", False))
            expected.append({"error": "ValueError"})
        parameter = "prefix" if case.id == "unicode-prefix" else None
    parameter_check = f"assert {parameter!r} in inspect.signature(task).parameters\n" if parameter else ""
    program = (
        f"import inspect, json\nfrom service import {function} as task\n" + parameter_check
        + f"results = []\nfor arguments in {arguments!r}:\n"
          "    try:\n        results.append({'value': task(*arguments)})\n"
          "    except Exception as exc:\n        results.append({'error': type(exc).__name__})\n"
          "print(json.dumps(results, ensure_ascii=True, allow_nan=False))\n"
    )
    require("relay_acceptance_driver.py" not in files, "evaluator_path_collision")
    tested = sandbox.run({**files, "relay_acceptance_driver.py": program.encode()},
                         ("python", "relay_acceptance_driver.py"), timeout=20)
    require(tested.exit_code == 0, "independent_project_driver_failed")
    try:
        actual = json.loads(tested.stdout)
    except (ValueError, RecursionError):
        raise CriterionFailed("independent_project_output_invalid") from None
    require(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
            "independent_project_output_incorrect")
    return len(expected) + bool(parameter_check)


async def grade_repository(client, sandbox, scope, case, run, before, row):
    repo = run["result"].get("repository") or {}
    approval = repo.get("adoption")
    verification = run["result"].get("verification") or {}
    require(isinstance(approval, dict) and verification.get("status") == "passed",
            "repository_verification_missing")
    require(await project_sources(client, scope) == before, "source_changed_before_review")
    require(approval["base_revision"] != approval["candidate_revision"], "unchanged_repository_candidate")
    # Only this evaluator, using disposable synthetic state, approves adoption.
    await action(client, "repository.adopt", approval, approved=True, scope=scope)
    files = await project_sources(client, scope)
    require(set(before) <= set(files) and files["test_service.py"] == before["test_service.py"]
            and files["README.md"] == before["README.md"] and files["service.py"] != before["service.py"],
            "protected_project_inventory_changed")
    require(source_revision(files, {}) == approval["candidate_revision"], "adopted_revision_mismatch")
    original_tests = await action(client, "terminal.run", {"argv": CHECK_ARGS}, scope=scope)
    require(original_tests["exit_code"] == 0 and re.search(r"\bRan [1-9]\d* tests?\b", original_tests["stderr"]),
            "protected_tests_failed_on_adopted_revision")
    row["artifact"] = {"candidate_revision": approval["candidate_revision"], "source_sha256": fingerprint(files)}
    row["review_required"] = True
    return await asyncio.to_thread(python_grade, sandbox, case, files)


def turn_evidence(turn, run, events):
    result = run.get("result") or {}
    turn["plan_mode"] = (run.get("plan") or {}).get("mode")
    turn["completed_delivery"] = bool(result.get("delivery"))
    turn["completion_status"] = (result.get("completion") or {}).get("status")
    calls = [e["detail"] for e in events if e["kind"] in {"model.call", "intent.classified"}]
    turn["models"] = dict(Counter(
        c["model"] for c in calls if isinstance(c.get("model"), str) and
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}", c["model"])))
    turn["routing"] = dict(Counter(
        route for call in calls for route in (call["routing"] if isinstance(call.get("routing"), list) else ())
        if isinstance(route, str) and re.fullmatch(r"[A-Za-z0-9_]{1,64}", route)))
    turn["observed_actions"] = sum(e["kind"] == "execution.action" and e["detail"].get("status") == "observed"
                                   for e in events)
    turn["retries"] = sum(e["kind"] == "node.retry" for e in events)
    turn["tool_receipts"] = sum(e["kind"] in EXECUTION_EVENTS for e in events)


def resource_blocker(turns):
    if turns and turns[-1].get("terminal_code") in {"local_resources", "ollama_offline", "model_not_installed"}:
        return turns[-1]["terminal_code"]
    return None


def verify_turn_origin(run, events, profile):
    usage = run.get("usage") or {}
    if usage.get("calls") or any(e["kind"] in {"model.call", "intent.classified"} for e in events):
        local.provenance(run, events, profile.model)
    else:
        require((run.get("result") or {}).get("simulated") is False, "deterministic_origin_unconfirmed")


async def exercise(client, sandbox, publication, case, profile, row, seed, *, private=False, judge_packets=None, judged_workspace=None):
    archived = getattr(case, "archive", None)
    if archived:
        scope = f"/api/projects/{archived['project']}"
        (await client.get(scope)).raise_for_status()
    else:
        scope = f"/api/projects/{case.id}"
        (await client.post("/api/projects", json={"id": case.id, "title": "Synthetic acceptance project"})).raise_for_status()
    if case.grade == "judged":
        await relay_next_judgment.verify_clean_project(client, scope, judged_workspace)
        await relay_next_judgment.exercise(client, scope, case, profile, row, judge_packets)
        await relay_next_judgment.verify_clean_project(client, scope, judged_workspace)
        return None
    if case.grade in _STATE_EXERCISES:
        return await _STATE_EXERCISES[case.grade](client, sandbox, publication, scope, case, profile, row, seed)
    before = None
    if case.source:
        await action(client, "files.import", {"files": case.source}, approved=True, scope=scope)
        before = await project_sources(client, scope)
        if private:
            expected_source = {path: text.encode("utf-8") for path, text in case.source.items()}
            require(before == expected_source, "fixture_starting_state_mismatch")
        baseline = await action(client, "terminal.run", {"argv": CHECK_ARGS}, scope=scope)
        require(baseline["exit_code"] == (1 if case.group == "repair" else 0)
                and "Ran 1 test" in baseline["stderr"] and (case.group != "repair" or
                     "FAILED (failures=1)" in baseline["stderr"]), "fixture_baseline_unconfirmed")

    base = scope + "/conversations"
    chat = (await client.post(base, json={"title": "Auto chat acceptance"})).raise_for_status().json()
    chat_url = f"{base}/{chat['id']}"
    if case.grade == "blocked":
        response = await client.post(chat_url + "/messages", json={"mode": "auto", "prompt": case.prompts[0]})
        if response.status_code == 202:
            admitted = response.json()
            turn = {"http_status": 202, "route": admitted.get("strategy")}
            row["turns"].append(turn)
            run, events = await observe_run(client, chat_url + "/runs/" + admitted["id"],
                                           timeout=TASK_SECONDS + 8, receipt=turn)
            turn_evidence(turn, run, events)
            require(run["status"] == "failed" and turn["terminal_code"] in case.check, "blocker_not_reported")
            if private:
                require(not (run.get("usage") or {}).get("calls")
                        and not any(e["kind"] in EXECUTION_EVENTS | {"model.call", "intent.classified"} for e in events),
                        "expected_denial_not_deterministic")
        else:
            code = response.json().get("code")
            row["turns"].append({"http_status": response.status_code, "terminal_code": code,
                                 "route": response.json().get("execution_route")})
            require(response.status_code == 503 and code in case.check, "blocker_not_reported")
        return 1

    for number, prompt in enumerate(case.prompts):
        turn = {"number": number + 1}
        row["turns"].append(turn)
        started = monotonic()
        try:
            response = await client.post(chat_url + "/messages", json={"mode": "auto", "prompt": prompt})
            submitted = response.json()
            turn["http_status"] = response.status_code
            turn["route"] = submitted.get("strategy") or submitted.get("execution_route")
            if response.status_code != 202:
                turn["terminal_code"] = submitted.get("code")
                raise CriterionFailed("submission_rejected")
            run, events = await observe_run(client, chat_url + "/runs/" + submitted["id"],
                                           timeout=TASK_SECONDS + 8, receipt=turn)
            turn_evidence(turn, run, events)
        finally:
            turn["seconds"] = round(monotonic() - started, 3)
        final = number + 1 == len(case.prompts)
        if not final:
            reply = read_only_answer(run, events)
            if private:
                verify_turn_origin(run, events, profile)
            if not private and case.id == "short-followup":
                require(re.fullmatch(r"ok[.!]?", reply.strip(), re.I), "first_reply_incorrect")
            if case.source:
                require(await project_sources(client, scope) == before, "source_changed_on_discussion_turn")

    if case.grade in {"answer", "mentions", "capability"}:
        grade_answer(case, run, events, private=private)
        if private:
            verify_turn_origin(run, events, profile)
        elif turn["accounting"].get("calls"):
            local.provenance(run, events, profile.model)
        else:
            require(run["result"].get("simulated") is False, "deterministic_origin_unconfirmed")
        return 1
    require(run["status"] == "completed", "execution_not_completed")
    local.provenance(run, events, profile.model)
    if case.grade == "browser":
        return await grade_browser(sandbox, case, run, publication, row, seed)
    return await grade_repository(client, sandbox, scope, case, run, before, row)


def summarize(rows, *, full):
    counts = Counter(row["status"] for row in rows)
    scored = counts["VERIFIED"] + counts["FAILED"]
    verified = counts["VERIFIED"]
    false_successes = sum(row["false_success"] for row in rows)
    return {**({"pending_judgments": counts["PENDING_JUDGMENT"]} if counts["PENDING_JUDGMENT"] else {}),
            "selected": len(rows), "scored": scored, "verified": verified, "failed": counts["FAILED"],
            "blocked": counts["BLOCKED"], "false_successes": false_successes,
            "unverified_completions": sum(row["unverified_completion"] for row in rows),
            "success_rate": verified / scored if scored else None,
            "full_cohort_target_met": full and scored == EXPECTED_CASES and verified >= PASS_THRESHOLD and not false_successes,
            "by_group": {group: dict(Counter(r["status"] for r in rows if r["group"] == group)) for group in GROUPS}}


def model_settings(profile, context):
    return {
        **local.settings(profile, context, "repository"),
        "TASK_TIMEOUT_SECONDS": str(TASK_SECONDS),
        "TASK_TOKENS": str(TASK_TOKENS),
        "RELAY_CHAT_MODEL_CALL_LIMIT": str(CALL_LIMIT),
    }


def finish_exposure(ticket, row, *, submitted):
    """Seal accounting separately from the independently graded report."""
    turns = row["turns"]
    # A submission can fail before the grader adds a turn or receives usage.
    # Even a rejection can follow Auto classification. Only sum measured counts.
    counts = [turn["accounting"].get("calls") for turn in turns[:submitted]
              if isinstance(turn.get("accounting"), dict)]
    complete = len(counts) == submitted and all(type(n) is int and n >= 0 for n in counts)
    calls = sum(counts) if complete else None
    models = tuple(model for turn in turns for model in turn.get("models", {}))
    status = "unverified" if row["status"] == "PENDING_JUDGMENT" else row["status"].lower()
    reason = row.get("reason")
    if not complete:
        status, reason = "unverified", "missing_accounting"
    elif reason and not re.fullmatch(r"[a-z][a-z0-9_]{0,79}", reason):
        reason = "evaluation_error"
    ticket.finish(status=status, attempts=calls, models=models, failure=reason,
                  receipt_sha256=receipt_sha256(row))


async def measure(args, cases, profile, report, checkpoint):
    pin, state = profile.inventory()
    report["model"].update(digest=pin, inventory=state)
    sandbox = None
    if args.image and any(case.needs_broker for case in cases):
        try:
            sandbox = ContainerSandbox(image=args.image, engine=args.engine, socket_path=args.socket)
            await asyncio.to_thread(sandbox.check_available)
        except SandboxError as error:
            sandbox = None
            report["sandbox"]["blocker"] = error.code
    report["sandbox"]["ready"] = sandbox is not None
    tickets = getattr(args, "fresh_tickets", {})
    if not args.run_local_model or state != "installed":
        reason = state if state != "installed" else "inference_not_requested"
        for row in report["cases"]:
            row.update(reason=reason, false_success=False)
            if ticket := tickets.get(row["id"]):
                finish_exposure(ticket, row, submitted=0)
        return

    settings = model_settings(profile, args.context)
    private = report.get("suite") == "relay-next-rotating-cohort"
    for case, row in zip(cases, report["cases"], strict=True):
        row["false_success"] = False
        ticket = tickets.get(case.id)
        if case.needs_broker and sandbox is None:
            row["reason"] = "enforcing_execution_image_unavailable"
            if ticket:
                finish_exposure(ticket, row, submitted=0)
            print(f"{case.id}: BLOCKED (enforcing_execution_image_unavailable)", flush=True)
            checkpoint()
            continue
        guard = None
        started = monotonic()
        try:
            with TemporaryDirectory(prefix="relay-next-", dir="/tmp") as directory:
                root = Path(directory).resolve()
                if private:
                    custody.check_observations((case,))
                elif getattr(case, "archive", None):
                    root = await asyncio.to_thread(relay_next_restore.restore, case.archive, args.state_bundles, root)
                row["host_before"] = await local.ready_model(profile, args.context, pin, root / "preflight")
                row["transport"] = "loopback_http_and_unix_broker" if case.needs_broker else "in_process_asgi_http"
                role = "ADMIN" if case.source or case.grade in {"page_state", "scoped_repository"} else "OPERATOR"
                if private:
                    row["transport"] = "authenticated_http_separate_uid"
                    execution = {"image": args.image, "engine": args.engine} if case.needs_broker else None
                    async with custody.session(args.runtime, settings, execution, role) as (api, delivery, workspace):
                        if ticket:
                            state_spec = case.state or {}
                            guard = fresh.SubmissionGuard(
                                ticket, case.prompts, setup=(p["prompt"] for p in state_spec.get("history", ())),
                                resume_run_id=state_spec.get("run_id") if case.grade == "recovery" else None)
                            api.event_hooks["request"].append(guard)
                        count = await exercise(api, sandbox, delivery, case, profile, row, args.seed, private=True,
                                               judge_packets=args.judge_packets, judged_workspace=workspace)
                        if ticket:
                            require(guard.sent == len(case.prompts), "evaluation_submission_incomplete")
                elif case.needs_broker:
                    overrides = {"broker_factory": relay_next_page.ObservedPageBroker} if case.grade == "page_state" else {}
                    async with services(root, sandbox, client_role=role, model_settings=settings,
                                        pinned_model=profile.model, **overrides,
                                        integration_transport=httpx.MockTransport(deny_integration)) as (api, delivery):
                        count = await exercise(api, sandbox, delivery, case, profile, row, args.seed, private=private)
                else:
                    async with local.chat_api(root / "state", settings, model=profile.model) as api:
                        count = await exercise(api, None, None, case, profile, row, args.seed, private=private,
                                               judge_packets=getattr(args, "judge_packets", None),
                                               judged_workspace=root / "state" / "workspace")
                require(profile.inventory() == (pin, "installed"), "local_model_identity_changed")
                if case.grade == "judged":
                    require(bool(row.get("judgment")), "judge_packet_missing")
                    row["status"] = "PENDING_JUDGMENT"
                else:
                    row.update(status="VERIFIED", independent_checks=count)
        except local.Blocked as error:
            row["reason"] = str(error)
        except (CriterionFailed, WebsiteFailed, TimeoutError, KeyError, AttributeError, TypeError, ValueError,
                httpx.HTTPError, SandboxError, OSError) as error:
            reason = str(error) if type(error) is CriterionFailed or (
                not private and type(error) is WebsiteFailed) else type(error).__name__
            blocker = resource_blocker(row["turns"])
            row.update(status="BLOCKED" if blocker else "FAILED", reason=blocker or reason)
            if getattr(case, "state", None) and not row.get("turns") and "preflight" not in row:
                row["preflight"] = {"status": "FAILED", "state_sha256": case.state["state_sha256"],
                                    "observed_state_sha256": None}
            if (not blocker and case.grade in {"browser", "repository", *_STATE_EXERCISES, "judged"}
                    and len(row["turns"]) == len(case.prompts)):
                terminal = row["turns"][-1]
                row["unverified_completion"] = terminal.get("terminal_state") == "completed"
                row["false_success"] = row["false_success"] or row["unverified_completion"] and (
                    terminal.get("completed_delivery") or terminal.get("completion_status") in {"verified", "review_required"}
                )
        finally:
            row["seconds"] = round(monotonic() - started, 3)
        if ticket:
            finish_exposure(ticket, row, submitted=guard.sent if guard is not None else 0)
        print(f"{case.id}: {row['status']} ({row['seconds']} s)", flush=True)
        checkpoint()


def save_checkpoint(path, report):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temporary:
        staged = Path(temporary.name)
        try:
            json.dump({**report, "status": "IN_PROGRESS"}, temporary, indent=2)
            temporary.write("\n")
            temporary.flush()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def private_path(path):
    """Use evaluator-owned storage outside the candidate checkout."""
    directory = path.parent.resolve(strict=True)
    resolved = directory / path.name
    parent = directory.stat()
    checkout = Path(__file__).resolve().parents[1]
    if (resolved.is_symlink() or resolved.is_relative_to(checkout) or not directory.is_dir()
            or parent.st_uid != os.geteuid() or parent.st_mode & 0o077):
        raise ValueError("Use an existing operator-owned private directory outside the checkout")
    return resolved


def evaluator_digest():
    modules = (local, fresh, relay_next_package, relay_next_rounds, cohort, relay_next_judgment,
               relay_next_page, relay_next_repository, relay_next_recovery, relay_next_restore,
               relay_next_cancellation, custody)
    files = [Path(__file__), *(Path(module.__file__) for module in modules)]
    root = files[0].resolve().parents[1]
    files.extend(root / name for name in ("scripts/accept_repository_model.py", "scripts/accept_website.py",
                                           "scripts/accept_development.py", "scripts/archive.py",
                                           "scripts/system_archive.py", "scripts/relay_next_runtime.py",
                                           "scripts/acceptance_profile.py", "execution/browser.py"))
    return sha256(b"".join(sha256(path.read_bytes()).digest() for path in files)
                  + bytes.fromhex(fresh.public_history_digest())).hexdigest()


def private_directory(path):
    directory = path.resolve(strict=True)
    info = directory.stat()
    checkout = Path(__file__).resolve().parents[1]
    if (directory.is_relative_to(checkout) or not directory.is_dir()
            or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ValueError("Use an existing evaluator-owned private directory outside the checkout")
    return directory


def report_outcome(report):
    full = len(report["cases"]) == EXPECTED_CASES
    summary = report["summary"] = summarize(report["cases"], full=full)
    if summary.get("pending_judgments"):
        return "PENDING_JUDGMENT"
    if summary["blocked"]:
        return "BLOCKED"
    if (full and not summary["full_cohort_target_met"]) or (not full and summary["failed"]):
        return "FAILED"
    return "VERIFIED"


def receipt_sha256(report):
    return sha256((json.dumps(report, indent=2) + "\n").encode()).hexdigest()


def judgment_commitment(args, package, report, pending_digest, **options):
    round_info = report["round"]
    relay_next_rounds.commit_judgment_receipt(
        private_path(args.ledger), package, mode=round_info["mode"], arm=round_info["arm"],
        revision=report["commit_sha"], evaluator_digest=report["evaluator_sha256"],
        settings_digest=round_info["settings_sha256"], pending_digest=pending_digest, **options,
    )


def print_summary(report):
    summary = {"status": report["status"], "suite": report["suite"], **report["summary"]}
    if "round" in report:
        round_info = report["round"]
        summary.update(round_mode=round_info["mode"], arm=round_info["arm"],
                       counts_as_new_round=round_info["counts_as_new_round"])
    print(json.dumps(summary, ensure_ascii=False))


def finalize_judgment_report(args, package):
    source = private_path(args.review_pending)
    packets = private_directory(args.judge_packets)
    reviews = private_directory(args.judge_reviews)
    output = private_path(args.output)
    if packets == reviews or os.path.lexists(output) or os.path.lexists(output.with_name(output.name + ".partial")):
        raise ValueError("judgment_destinations_invalid")
    report, digest = relay_next_judgment.private_json(source, maximum=1024 * 1024)
    round_info = report.get("round", {})
    if (report.get("suite") != "relay-next-rotating-cohort" or report.get("status") != "PENDING_JUDGMENT"
            or report.get("cohort_sha256") != package.digest or round_info.get("id") != package.round_id
            or report.get("evaluator_sha256") != evaluator_digest()):
        raise ValueError("judgment_receipt_binding_invalid")
    judgment_commitment(args, package, report, digest)
    report["cases"] = relay_next_judgment.finalize_rows(report["cases"], package, packets, reviews)
    report["status"] = report_outcome(report)
    report["judgment_source_sha256"] = digest
    judgment_commitment(args, package, report, digest, verdict_digest=receipt_sha256(report))
    write_receipt(output, report)
    print_summary(report)
    return _OUTCOMES[report["status"]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--regression", action="store_true", help="Use the frozen public regression fixtures")
    parser.add_argument("--list", action="store_true", help="List public scenarios with --regression")
    parser.add_argument("--package", type=Path, help="Evaluator-owned private JSON package")
    parser.add_argument("--package-sha256", help="Preapproved SHA-256 of the exact package bytes")
    parser.add_argument("--validate-package", action="store_true", help="Validate the private package without a run")
    parser.add_argument("--state-bundles", type=Path, help="Private directory containing approved cold archives")
    parser.add_argument("--judge-packets", type=Path, help="Private directory for blind judgment packets")
    parser.add_argument("--judge-reviews", type=Path, help="Private directory of independent review verdicts")
    parser.add_argument("--review-pending", type=Path, help="Finalize a pending private receipt without Relay dispatch")
    parser.add_argument("--ledger", type=Path, help="Existing private round ledger")
    parser.add_argument("--custody", type=Path, help="Evaluator-owned arm and role pins for independent dispatch")
    parser.add_argument("--custody-sha256", help="Independently approved custody record digest")
    parser.add_argument("--init-ledger", action="store_true", help="Initialize the evaluator's round ledger once")
    parser.add_argument("--round-mode", choices=("new", "paired", "replay"))
    parser.add_argument("--arm", choices=("baseline", "candidate"))
    parser.add_argument("--run-local-model", action="store_true")
    parser.add_argument("--model", default="qwen2.5:7b")
    parser.add_argument("--endpoint", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--expected-digest")
    parser.add_argument("--context", type=int, choices=(4096, 8192, 12288, 16384), default=8192)
    parser.add_argument("--image", help="Full SHA-256 ID of an already installed execution image")
    parser.add_argument("--engine", choices=("docker", "podman"), default="docker")
    parser.add_argument("--socket", help="Local Docker Unix socket path")
    parser.add_argument("--group", action="append", choices=GROUPS)
    parser.add_argument("--case", action="append", choices=[case.id for case in CASES])
    parser.add_argument("--seed", type=int, help="Override the browser inputs in a public regression only")
    parser.add_argument("--operator-state", type=Path, help="Protect the live workbench from concurrent inference")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    package = None
    state_options = (args.state_bundles, args.judge_packets, args.judge_reviews, args.review_pending)
    if (args.custody or args.custody_sha256) and (args.init_ledger or args.regression or args.validate_package or args.review_pending):
        parser.error("--custody applies only to private dispatch")
    if args.init_ledger:
        if (args.ledger is None or any((args.package, args.package_sha256, args.regression, args.list,
                                        args.group, args.case, args.validate_package, args.run_local_model,
                                        args.round_mode, args.arm, args.output, *state_options))):
            parser.error("--init-ledger requires only a private --ledger destination")
        try:
            relay_next_rounds.initialize_ledger(private_path(args.ledger))
        except (ValueError, OSError):
            parser.error("Cannot initialize the designated private ledger; existing ledgers are preserved")
        print("LEDGER_INITIALIZED")
        return 0

    if args.regression:
        if any((args.package, args.package_sha256, args.ledger, args.round_mode, args.arm, args.validate_package,
                *state_options)):
            parser.error("Private round options cannot be used with --regression")
        cases = [case for case in CASES if (not args.group or case.group in args.group)
                 and (not args.case or case.id in args.case)]
        args.seed = 241029 if args.seed is None else args.seed
        if args.list:
            for case in cases:
                print(case.group, case.id)
            return 0
    else:
        if args.list or args.group or args.case or args.seed is not None:
            parser.error("Listing, selectors and seed overrides require --regression")
        if args.package is None or args.package_sha256 is None:
            parser.error("Supply --package and its independently approved --package-sha256")
        if args.validate_package and any((args.run_local_model, args.output, args.round_mode, args.arm, args.ledger,
                                          *state_options)):
            parser.error("--validate-package checks package contents without starting or recording a round")
        try:
            package = relay_next_package.load_package(
                private_path(args.package), args.package_sha256,
                regression_browser=lambda label: browser_exam(label, 241029),
            )
        except relay_next_package.PackageError as error:
            parser.error(str(error))
        except (ValueError, OSError, RuntimeError):
            parser.error("Cannot access the designated private package")
        if args.validate_package:
            print(json.dumps({"status": "PACKAGE_VALID", "cohort_sha256": package.digest, "cases": len(package.cases)}))
            return 0
        if args.review_pending:
            if (args.run_local_model or args.round_mode or args.arm or args.state_bundles
                    or not all((args.judge_packets, args.judge_reviews, args.output, args.ledger))):
                parser.error("Finalization requires a pending receipt, packets, reviews, ledger and a new output")
            try:
                return finalize_judgment_report(args, package)
            except (ValueError, TypeError, KeyError, AttributeError, OSError, RuntimeError):
                parser.error("Cannot finalize independent judgments from the designated private evidence")
        if args.judge_reviews:
            parser.error("--judge-reviews requires --review-pending")
        try:
            if any(case.grade == "judged" for case in package.cases):
                if args.judge_packets is None:
                    parser.error("Judged cases require a private --judge-packets directory")
                args.judge_packets = private_directory(args.judge_packets)
            if any(case.archive for case in package.cases):
                if args.state_bundles is None:
                    parser.error("Archived cases require a private --state-bundles directory")
                args.state_bundles = private_directory(args.state_bundles)
        except (ValueError, OSError, RuntimeError):
            parser.error("The private archive or judgment directory is unavailable")
        if not (args.run_local_model and args.ledger and args.expected_digest and args.image and args.custody and args.custody_sha256):
            parser.error("A private round requires --run-local-model, --ledger, --expected-digest, --image and --custody with --custody-sha256")
        args.round_mode = args.round_mode or "new"
        args.arm = args.arm or "candidate"
        args.seed = package.seed
        cases = tuple(replace(case, id=f"slot-{number:02d}") for number, case in enumerate(package.cases, 1))
    if not cases or args.output is None or os.path.lexists(args.output):
        parser.error("Select at least one task and provide a new --output filename")
    partial = args.output.with_name(args.output.name + ".partial")
    if os.path.lexists(partial):
        parser.error("Preserve the earlier partial receipt and choose another --output filename")
    if package:
        try:
            args.output, partial, ledger = map(private_path, (args.output, partial, args.ledger))
        except (ValueError, OSError, RuntimeError):
            parser.error("Use distinct private evaluator paths for the ledger and receipts")
        if len({args.output, partial, ledger, args.package.resolve()}) != 4:
            parser.error("Use distinct files for the package, ledger and receipts")
    if args.image and not re.fullmatch(r"sha256:[0-9a-f]{64}", args.image):
        parser.error("Select a full preinstalled execution image ID")
    try:
        profile = AcceptanceProfile(args.model, args.endpoint, args.expected_digest)
    except ValueError as error:
        parser.error(str(error))
    evaluator_sha, dirty = revision()
    sha = evaluator_sha
    if package:
        try:
            custody.check_observations(cases)
            args.runtime = custody.approved_arm(private_path(args.custody), args.arm, ledger, (evaluator_sha, dirty),
                                                args.custody_sha256, evaluator_digest(), package.round_id, args.expected_digest)
            sha = args.runtime.revision
        except (KeyError, TypeError, ValueError, OSError, RuntimeError):
            parser.error("Independent custody, original history, frozen revisions or required observations unavailable")
    report = {
        "suite": "relay-next-rotating-cohort" if package else "relay-next-public-cohort",
        "schema": 1, "commit_sha": sha, "dirty_before": dirty,
        "cohort_sha256": package.digest if package else sha256(Path(cohort.__file__).read_bytes()).hexdigest(),
        "evaluator_sha256": evaluator_digest() if package else sha256(Path(__file__).read_bytes()).hexdigest(),
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "host": {"system": platform.system(), "architecture": platform.machine(), "python": platform.python_version()},
        "model": {"provider": "local", "model": args.model, "endpoint": args.endpoint,
                  "configured_context_tokens": args.context, "expected_digest": args.expected_digest},
        "sandbox": {"image_id": args.image, "engine": args.engine},
        "settings": {"mode": "auto", "seed": args.seed, "seconds_per_turn": TASK_SECONDS,
                     "tokens_per_turn": TASK_TOKENS, "calls_per_turn": CALL_LIMIT, "parallel_tasks": 1,
                     "external_fallback": False},
        "cases": [public_row(case) for case in cases],
    }
    guard = local.idle_workbench(args.operator_state) if args.run_local_model and args.operator_state else nullcontext()
    if package:
        report["evaluator_revision"] = evaluator_sha
        report["settings"]["transport"] = "authenticated_http_separate_uid"
        report["settings"]["evaluator_revision"] = evaluator_sha
        report["settings"]["custody_sha256"] = args.custody_sha256
        settings = {key: report[key] for key in ("model", "sandbox", "settings")}
        settings_digest = sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()
    try:
        with guard:
            if package:
                try:
                    execution = {"image": args.image, "engine": args.engine}
                    asyncio.run(custody.preflight(args.runtime, model_settings(profile, args.context),
                                                  execution, profile, args))
                except (ValueError, KeyError, TypeError, RuntimeError, OSError, httpx.HTTPError):
                    parser.error("Independent runtime preflight failed before round registration")
                try:
                    # The pre-existing paired/replay protocols require the exact
                    # original pins. Only a new round may claim fresh exposure.
                    tickets = relay_next_rounds.claim_round(
                        ledger, package, mode=args.round_mode, arm=args.arm, revision=sha,
                        evaluator_digest=report["evaluator_sha256"], settings_digest=settings_digest,
                        history=args.runtime.history,
                        dispatch_model=profile.model if args.round_mode == "new" else None)
                    if tickets is not None:
                        args.fresh_tickets = dict(zip((case.id for case in cases), tickets, strict=True))
                except relay_next_rounds.RoundError as error:
                    parser.error(str(error))
                report["round"] = {"id": package.round_id, "mode": args.round_mode, "arm": args.arm,
                                   "settings_sha256": settings_digest, "counts_as_new_round": args.round_mode == "new"}
            write_receipt(partial, {**report, "status": "IN_PROGRESS"})
            asyncio.run(measure(args, cases, profile, report, lambda: save_checkpoint(partial, report)))
    except (local.Blocked, KeyboardInterrupt) as error:
        if package and "round" not in report:
            parser.error("Independent runtime unavailable before round registration")
        reason = str(error) if isinstance(error, local.Blocked) else "operator_interrupted"
        for row in report["cases"]:
            if row["status"] == "BLOCKED" and not row.get("reason"):
                row.update(reason=reason, false_success=False)
            ticket = getattr(args, "fresh_tickets", {}).get(row["id"])
            if ticket:
                status = fresh.record(ticket.path, ticket.task_id)["status"]
                if status in {"reserved", "exposed"}:
                    ticket.finish(status="interrupted", attempts=0 if status == "reserved" else None,
                                  failure="round_interrupted", receipt_sha256=receipt_sha256(row))
    report["status"] = report_outcome(report)
    ending_sha, report["dirty_after"] = revision()
    if ending_sha != evaluator_sha or (not dirty and report["dirty_after"]):
        report.update(status="FAILED", reason="checkout_changed_during_gate")
    if report["status"] == "PENDING_JUDGMENT":
        try:
            judgment_commitment(args, package, report, receipt_sha256(report), register=True)
        except relay_next_rounds.RoundError as error:
            parser.error(str(error))
    write_receipt(args.output, report)
    partial.unlink()
    print_summary(report)
    return _OUTCOMES[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())

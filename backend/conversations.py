"""Authenticated project conversations and cursor-based run progress."""

import asyncio
import json
import sqlite3
from hashlib import sha256
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import Field

from backend.extensions import repository_workspace
from backend.schemas import Confirm, ConversationCreate, ConversationMessage, Project, ProjectCreate, ProjectRename
from backend.strategy_routing import EXECUTION_MODES, select_strategy
from execution.protocol import ExecutionError
from integrations.public_data import carries_private_data
from memory.conversations import ConversationConflict, ProjectConflict, build_project
from orchestration.delivery_intent import build_subject
from orchestration.local_page_intent import ambiguous_source_brief, local_page_intent
from orchestration.web_intent import conversation_web_exclusion, explicit_web_lookup, web_intent
from security.ingress import writer


RunID = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Cursor = Annotated[int, Query(ge=0, le=2**63 - 1)]
router = APIRouter(prefix="/api/projects", dependencies=[Depends(writer)])
_RUN = "/{project}/conversations/{conversation}/runs/{run_id}"
_MESSAGE_RECEIPT = "/{project}/conversations/{conversation}/messages/receipts/{request_id}"
_ACTIVE = {"queued", "running"}
_STREAM_LIMIT = 8
_STREAM_SECONDS = 25


@router.get("")
def projects(request: Request, limit: int = Query(100, ge=1, le=100), after: Project | None = None):
    return request.app.state.store.conversations.projects(limit=limit, after=after)


@router.post("", status_code=201)
def create_project(request: Request, value: ProjectCreate):
    return request.app.state.store.conversations.create_project(value.id, value.title, actor=request.state.role)


@router.get("/{project}")
def project_details(request: Request, project: Project):
    return request.app.state.store.conversations.project(project)


@router.post("/{project}/rename")
def rename_project(request: Request, project: Project, value: ProjectRename):
    return request.app.state.store.conversations.rename_project(
        project, value.title, expected_title=value.expected_title, actor=request.state.role)


@router.get("/{project}/conversations")
def conversations(request: Request, project: Project, limit: int = Query(100, ge=1, le=100), before: RunID | None = None):
    return request.app.state.store.conversations.conversations(project, limit=limit, before=before)


def _conversation_id(project, role, request_id):
    return sha256(f"{project}:{role}:conversation:{request_id}".encode()).hexdigest()[:32]


@router.get("/{project}/conversations/receipts/{request_id}")
def conversation_receipt(request: Request, project: Project, request_id: RunID):
    conversation = _conversation_id(project, request.state.role, request_id)
    return {"conversation": request.app.state.store.conversations.created_conversation(project, conversation)}


@router.post("/{project}/conversations", status_code=201)
def create_conversation(request: Request, project: Project, value: ConversationCreate):
    role = request.state.role
    conversation = _conversation_id(project, role, value.request_id) if value.request_id else None
    return request.app.state.store.conversations.create_conversation(
        project, value.title, actor=role, conversation=conversation)


@router.get("/{project}/conversations/{conversation}")
def conversation(request: Request, project: Project, conversation: RunID,
                 before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
                 limit: int = Query(100, ge=1, le=100)):
    return request.app.state.store.conversations.conversation(project, conversation, before=before, limit=limit)


@router.post("/{project}/conversations/{conversation}/delete")
def delete_conversation(request: Request, project: Project, conversation: RunID, confirmation: Confirm):
    if confirmation.confirm_id != conversation:
        raise HTTPException(409, "Confirmation must match the displayed conversation")
    request.app.state.store.conversations.delete_conversation(project, conversation, actor=request.state.role)
    return {"deleted": conversation}


def _message_run_id(conversation, role, request_id):
    return sha256(f"{conversation}:{role}:{request_id}".encode()).hexdigest()[:32]


def _start_key(project, conversation, role, creation_id):
    # The creator proves ownership of the draft even if a cancelled POST
    # forced a new message key. Existing clients reuse the creation key.
    return (project == "default" and creation_id is not None
            and conversation == _conversation_id(project, role, creation_id))


def _submitted(store, project, conversation, actor, creation_id, submission):
    saved = store.submitted_run(project, conversation, submission)
    if saved is None and _start_key(project, conversation, actor, creation_id):
        saved = store.submitted_run(build_project(conversation), conversation, submission)
    return saved


@router.get(_MESSAGE_RECEIPT)
def message_receipt(request: Request, project: Project, conversation: RunID, request_id: RunID,
                    creation_id: RunID | None = None):
    run_id = _message_run_id(conversation, request.state.role, request_id)
    saved = _submitted(request.app.state.store.conversations, project, conversation, request.state.role,
                       creation_id or request_id, (run_id, None))
    if saved and saved["project"] != project:
        return {"run_id": saved["id"], "project": saved["project"]}
    return {"run_id": saved["id"] if saved else None}


@router.post("/{project}/conversations/{conversation}/messages", status_code=202)
async def send_message(request: Request, project: Project, conversation: RunID, message: ConversationMessage):
    store = request.app.state.store.conversations
    creation_id = message.creation_id or message.request_id
    if message.creation_id and not message.quick_start:
        raise HTTPException(422, "A draft creation key is only valid for Quick Start")
    if message.quick_start and (
            not message.request_id or not _start_key(project, conversation, request.state.role, creation_id)
            or message.mode != "auto" or message.replies or message.editable_paths):
        raise HTTPException(422, "Quick Start requires the creation key of a new default Auto chat")
    submission_diagnostic = {
        "request_id": request.state.relay_request_id,
        "mode": message.mode,
        "prompt_chars": len(message.prompt),
        "reply_count": len(message.replies),
        "editable_path_count": len(message.editable_paths or ()),
    }
    submission = None
    if message.request_id:
        # The scoped key is stable across a browser retry and process restart.
        run_id = _message_run_id(conversation, request.state.role, message.request_id)
        digest = sha256(message.model_dump_json().encode()).hexdigest()
        submission = (run_id, digest)
        saved = _submitted(store, project, conversation, request.state.role, creation_id, submission)
        if saved is not None:
            return saved
        supervisor = request.app.state.conversation_runs
        pending = supervisor.submissions
        key = project, conversation, run_id
        if key in supervisor.cancelled_submissions:
            return JSONResponse({"code": "submission_cancelled", "detail": "Message routing stopped"}, 409)
        if key in pending:
            original_digest, task = pending[key]
            if original_digest != digest:
                raise ConversationConflict("This request key belongs to a different message")
        else:
            task = asyncio.create_task(_route_message(
                request, project, conversation, message, submission, submission_diagnostic))
            pending[key] = digest, task
            task.add_done_callback(lambda _: pending.pop(key, None))
        try:
            # A disconnected retry must not cancel the original submission.
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            if key not in supervisor.cancelled_submissions:
                return JSONResponse({"code": "submission_interrupted", "detail": "Message routing interrupted"}, 503)
            return JSONResponse({"code": "submission_cancelled", "detail": "Message routing stopped"}, 409)
    return await _route_message(request, project, conversation, message, submission, submission_diagnostic)


@router.post(_MESSAGE_RECEIPT + "/cancel")
async def cancel_submission(request: Request, project: Project, conversation: RunID, request_id: RunID,
                            creation_id: RunID | None = None):
    supervisor = request.app.state.conversation_runs
    actor = request.state.role
    run_id = _message_run_id(conversation, actor, request_id)
    saved = _submitted(supervisor.store, project, conversation, actor, creation_id or request_id, (run_id, None))
    if saved is None:
        key = project, conversation, run_id
        _, task = supervisor.submissions.get(key, (None, None))
        if task is None and key in supervisor.cancelled_submissions:
            return {"status": "cancelled", "run_id": None}
        if task is None or task.done():
            return JSONResponse({"code": "submission_missing", "detail": "Message not in progress"}, 409)
        if not task.cancelling():
            supervisor.cancelled_submissions.append(key)
            task.cancel()
        await asyncio.wait((task,))
        # A provider may have completed at the cancellation boundary.
        saved = _submitted(supervisor.store, project, conversation, actor, creation_id or request_id, (run_id, None))
        if saved is None:
            return {"status": "cancelled", "run_id": None}
    if saved["status"] in _ACTIVE:
        saved = await supervisor.cancel(saved["project"], conversation, run_id, actor=actor)
    return {"status": saved["status"], "run_id": run_id,
            **({"project": saved["project"]} if saved["project"] != project else {})}


async def _route_message(request, project, conversation, message, submission, submission_diagnostic):
    store = request.app.state.store.conversations

    def routing_error(status, code, detail):
        return JSONResponse({"code": code, "detail": detail, "execution_route": mode, "project": project}, status)

    supervisor = request.app.state.conversation_runs
    context = store.delivery_context(project, conversation)
    if message.quick_start and context["head"]:
        raise ConversationConflict("Quick Start requires an empty draft")
    if context["active"]:
        raise ConversationConflict("Finish or cancel the active conversation run before sending another message")
    exclude_web = context.get("exclude_chat_web", False) and not explicit_web_lookup(message.prompt)
    if conversation_web_exclusion(message.prompt):
        submission_diagnostic["exclude_chat_web"] = True
        exclude_web = True
    page_action = local_page_intent(message.prompt) if (
        message.mode == "auto" and not message.replies and message.editable_paths is None
    ) else None
    selected = None
    if page_action is None or (page_action == {} and message.quick_start and ambiguous_source_brief(message.prompt)):
        selected = await select_strategy(
            message, context, gateway=getattr(supervisor.orchestrator, "gateway", None), capacity=supervisor.capacity,
            limits=supervisor.limits, model_call_limit=supervisor.model_call_limit,
            ambiguous_page=page_action is not None)
        if asyncio.current_task().cancelling():
            raise asyncio.CancelledError
    if selected is None or selected.mode == "local_page":
        source = page_action.pop("source", None)
        artifact = context["artifact"] or {}
        revision = (artifact.get("revision") if source != "import" and artifact.get("mode") == "engineering"
                    else None)
        if (revision and context.get("project_build") and message.project_revision
                and message.project_revision != revision):
            raise ProjectConflict("project_changed")
        return await supervisor.submit(
            project, conversation, message.prompt, actor=request.state.role, strength=message.strength,
            local_page={"action": page_action, "revision": revision, "source": source,
                        **({"project_scope": context["project_build"]["project_scope"]}
                           if revision and context.get("project_build") else {})},
            delivery_route={"head": context["head"], "mode": "local_page", "intent": "interact"},
            routing_usage=selected.model_usage if selected else None,
            submission=submission, submission_diagnostic=submission_diagnostic,
        )
    mode, blocker = selected.mode, selected.blocker
    if selected.local_answer:
        submission_diagnostic["answer_policy"] = selected.intent
    elif exclude_web and selected.intent == "lookup" and web_intent(message.prompt) == "current":
        submission_diagnostic["answer_policy"] = "web_excluded"
    if blocker == "discussion_requested":
        return routing_error(422, blocker, "The request asks for discussion or excludes edits. Choose a conversation mode to continue.")
    if blocker == "intent_unavailable":
        return routing_error(503, blocker, selected.detail)
    if blocker == "intent_unclear":
        return routing_error(422, blocker, "Specify whether Relay should build, edit or test software, or only describe it.")
    if blocker == "prior_delivery_unavailable":
        return routing_error(422, blocker, "Open the conversation that contains the page you want to edit.")
    route = None
    new_title = None
    if mode in EXECUTION_MODES:
        start = (message.quick_start and selected.intent == "build" and not blocker
                 and mode in {"engineering", "application"})
        if start:
            project = build_project(conversation)
        broker = request.app.state.execution_broker
        if broker is None:
            return routing_error(503, "execution_not_configured",
                                 "Project execution requires a configured broker and a real local model")
        strategies = await broker.strategies(project)
        if asyncio.current_task().cancelling():
            raise asyncio.CancelledError
        if not strategies:
            return routing_error(503, "broker_unavailable", "The execution broker is unavailable")
        if mode not in strategies:
            return routing_error(403, "capability_denied", "The configured broker does not support this conversation mode")
        if mode == "engineering":
            try:
                await broker.require_scoped_engineering(project)
                if asyncio.current_task().cancelling():
                    raise asyncio.CancelledError
            except ExecutionError as error:
                if error.code == "broker_upgrade_required":
                    return routing_error(503, error.code, str(error))
                return routing_error(503, "broker_unavailable", "Could not verify the execution broker.")
        if blocker == "workspace_required":
            try:
                workspace = await repository_workspace(broker, project)
            except (TimeoutError, ExecutionError):
                return routing_error(503, "broker_unavailable", "Could not verify the project workspace.")
            if not workspace:
                return routing_error(
                    422, blocker,
                    "Which repository should Relay use? Attach it or import source files into this project.",
                )
        if start:
            # The broker derives its managed directory from the opaque ID.
            # No user text, path or credentials are sent to the filesystem.
            try:
                inventory = await asyncio.wait_for(broker.call(project, "files.list"), timeout=6)
            except (ExecutionError, TimeoutError):
                return routing_error(503, "broker_unavailable", "Could not prepare a project workspace.")
            if inventory != {"files": []}:
                raise ConversationConflict("This workspace is not empty")
            new_title = build_subject(message.prompt)
            if not new_title or carries_private_data(message.prompt):
                hebrew = any("\u0590" <= c <= "\u05ff" for c in message.prompt)
                new_title = ("פרויקט " if hebrew else "Project ") + project[-6:]
        artifact = context["artifact"]
        # One lineage per named project. The general inbox and pre-upgrade
        # private revisions keep their existing conversation boundaries.
        current = context.get("project_build") if mode == "engineering" else None
        # Keep a named project's legacy build in its original chat. Fresh
        # conversations use the project head, and the inbox can start anew.
        private_build = project != "default" and artifact and artifact["mode"] == "engineering" and not current
        new_source = mode == "engineering" and selected.intent == "build" and not current and not private_build
        base = artifact if artifact and artifact["mode"] == mode and not new_source else None
        if current:
            base = {"mode": "engineering", "revision": current["revision"], "base": None}
        if base is not None and mode == "engineering" and not base["revision"]:
            return routing_error(422, "prior_delivery_unavailable",
                                 "This older delivery has no retained source. Import its downloaded source into the project to continue.")
        route = {"head": context["head"], "mode": mode, "intent": selected.intent, "base": base,
                 "explicit": message.mode != "auto", "semantic": selected.model_usage is not None}
        if mode == "engineering" and project != "default" and (current or base is None):
            if message.project_revision and message.project_revision != (current or {}).get("revision", "empty"):
                raise ProjectConflict("project_changed")
            route["project_scope"] = current["project_scope"] if current else uuid4().hex
            if current and selected.intent == "build":
                route["intent"] = "edit"
    return await supervisor.submit(
        project, conversation, message.prompt, mode=mode, strength=message.strength, actor=request.state.role,
        editable_paths=message.editable_paths, replies=[reply.model_dump() for reply in message.replies],
        delivery_route=route, routing_usage=selected.model_usage, submission_diagnostic=submission_diagnostic,
        **({"new_project_title": new_title} if new_title else {}),
        **({"local_answer": True} if selected.local_answer or (exclude_web and mode == "auto") else {}),
        **({"capability_report": True} if selected.intent == "capabilities" else {}),
        **({"submission": submission} if submission else {}),
        # When Auto chooses a dedicated executor, no graph settings apply.
        **({"runtime_route": (message.runtime_family, message.runtime_language)}
           if mode == message.mode and message.runtime_family is not None else {}))


@router.get(_RUN)
def run(request: Request, project: Project, conversation: RunID, run_id: RunID):
    return request.app.state.store.conversations.run(project, conversation, run_id)


@router.post(_RUN + "/resume", status_code=202)
async def resume(request: Request, project: Project, conversation: RunID, run_id: RunID):
    return await request.app.state.conversation_runs.resume(project, conversation, run_id, actor=request.state.role)


@router.post(_RUN + "/cancel")
async def cancel(request: Request, project: Project, conversation: RunID, run_id: RunID):
    return await request.app.state.conversation_runs.cancel(project, conversation, run_id, actor=request.state.role)


@router.get(_RUN + "/events")
def events(request: Request, project: Project, conversation: RunID, run_id: RunID,
           after: Cursor = 0, limit: int = Query(100, ge=1, le=100)):
    return request.app.state.store.conversations.events(project, conversation, run_id, after=after, limit=limit)


@router.get(_RUN + "/stream")
async def stream(request: Request, project: Project, conversation: RunID, run_id: RunID, after: Cursor = 0):
    store = request.app.state.store.conversations
    key = (project, conversation, run_id)
    streams = request.app.state.progress_streams
    if len(streams) >= _STREAM_LIMIT:
        raise HTTPException(429, "Progress stream limit reached")
    store.status(*key)

    async def progress():
        if len(streams) >= _STREAM_LIMIT:
            return
        cursor = after
        entry = object()
        loop = asyncio.get_running_loop()
        streams.add(entry)
        deadline = loop.time() + _STREAM_SECONDS
        heartbeat = loop.time() + 8
        try:
            while loop.time() < deadline:
                # Check status first so an outcome committed between reads still gets streamed.
                signal = request.app.state.conversation_runs.progress_signal(run_id)
                active = store.status(*key) in _ACTIVE
                batch = store.events(*key, after=cursor)
                for event in batch:
                    cursor = event["id"]
                    encoded = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                    yield f"id: {cursor}\nevent: {event['kind']}\ndata: {encoded}\n\n"
                if batch:
                    continue
                if not active:
                    return
                if loop.time() >= heartbeat:
                    yield ": heartbeat\n\n"
                    heartbeat = loop.time() + 8
                if signal is None:
                    await asyncio.sleep(0.25)
                else:
                    try:
                        await asyncio.wait_for(signal.wait(), timeout=0.25)
                    except TimeoutError:
                        pass
        except (KeyError, sqlite3.Error):
            # The authenticated snapshot endpoint exposes the sanitized underlying failure.
            return
        finally:
            streams.discard(entry)

    return StreamingResponse(progress(), media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store, no-transform"})

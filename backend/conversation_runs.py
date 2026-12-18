"""Shared-capacity scheduling, bounded retries and durable DAG checkpoints."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass, field
from decimal import Decimal

from backend import math_interpretation
from backend.chat_research import select_research_query, submit_research
from backend.extensions import execution_capabilities, github_status
from orchestration.delivery_intent import github_status_question
from backend.local_page import run_local_page
from backend.pending_delivery import publish_pending_deliveries
from backend.schemas import valid_runtime_route
from memory.conversation_research import cancel_review
from execution.protocol import ExecutionError, source_path
from memory.conversations import ACTIVE, INTERRUPTED, MAX_NODE_ATTEMPTS, AttemptLimit, ConversationConflict, ProjectConflict
from memory.continuity import compact
from memory.store import packed
from models import BudgetExceeded, ModelError, ProviderIdentityError, ProviderUnavailable, RunBudget
from models.thermal_recovery import ThermalRecovery
from orchestration.capacity import EngineUnavailable, JobCapacity
from orchestration.adaptive import DYNAMIC_MODEL_CALLS, TruncatedAnswer, auto_graph_requested, history_scope, uses_prior_topic
from orchestration.candidate_loop import CandidateRecoveryExhausted
from orchestration.dynamic_workflow import DynamicGoalPlan, checkpoint_outcome, terminal_checkpoint
from orchestration.exact_checks import arithmetic_result
from orchestration.conversation_math import math_request
from orchestration.web_intent import network_excluded
from orchestration.finite_selection import selection_problem
from orchestration.goals import GoalPlan, build_plan
from orchestration.model_requirements import SHARED_MODEL_FAILURES, engineering_memory
from orchestration.strength import STRENGTH_CAPS
from orchestration.planning import InvalidTask
from orchestration.reports import AnswerLanguageError, InvalidReport
from orchestration.verification import verification
from strategy_contract import DynamicStrategy


logger = logging.getLogger(__name__)
_LOCAL_UNAVAILABLE = {
    "ollama_offline": "Ollama is unavailable. Start the local Ollama service and retry.",
    "model_not_installed": "No compatible local chat model is installed in the configured inference engine.",
    "model_not_configured": "Configure the model served by the local inference engine.",
    "provider_authorization": "The local inference engine rejected Relay's credentials.",
    "local_context": "",
    "local_resources": "The available models could not start under the current local resource policy.",
    "local_capability": "No available local model supports the requested capability.",
    "local_deadline": "The available models' declared latency exceeds the remaining time.",
}
# Transient local conditions that a bounded retry can recover from. They keep
# the actionable model_unavailable code but receive a specific operator message
# instead of the generic route notice.
_TRANSIENT_UNAVAILABLE = {
    "provider": "",
    "timeout": "The local model did not answer before the deadline. Retry shortly.",
    "invalid_output": "The local model returned an incomplete answer. Retry shortly.",
    "out_of_memory": "The local model ran out of memory. Retry with a shorter request.",
    "output_limit": "The local model reached its response limit. Retry with a shorter request.",
    "thinking_exhausted": "The local model used its reasoning budget before answering. Retry with a simpler request.",
}


class DurableBudget(RunBudget):
    """Save reservations before dispatch so even a lost response consumes its allowance."""

    def __init__(self, record, limits, persist, *, token_ceiling=None, timeout_seconds=None):
        super().__init__(max_tokens=min(record["max_tokens"], limits.max_tokens,
                                        token_ceiling if token_ceiling is not None else limits.max_tokens),
                         max_cost_usd=0, timeout_seconds=timeout_seconds or limits.timeout_seconds)
        usage = record["usage"]
        self.calls = usage.get("calls", 0)
        observed = usage.get("provider_usage", {})
        self.provider_usage.update({key: observed[key] for key in self.provider_usage if key in observed})
        self.uncertain_calls = usage.get("uncertain_calls", 0)
        self.input_tokens = usage.get("input_tokens", 0)
        self.output_tokens = usage.get("output_tokens", 0)
        self.cost = Decimal(str(usage.get("cost_usd", 0)))
        self.previous_elapsed_ms = usage.get("elapsed_ms", 0)
        self.pending_calls = self.reserved_input_tokens = self.reserved_output_tokens = 0
        self.persist = persist
        self.check_project_context = None

    def reserve(self, estimate):
        # Every provider attempt reserves after queueing, including retries
        # within one node. Revocation must take effect before that dispatch.
        if self.check_project_context:
            self.check_project_context()
        super().reserve(estimate)
        self.pending_calls += 1
        self.reserved_input_tokens += estimate.input_tokens
        self.reserved_output_tokens += estimate.output_tokens
        self.persist(self.snapshot())

    def settle(self, estimate, actual, **observation):
        super().settle(estimate, actual, **observation)
        self.pending_calls -= 1
        self.reserved_input_tokens -= estimate.input_tokens
        self.reserved_output_tokens -= estimate.output_tokens
        self.persist(self.snapshot())

    def snapshot(self):
        result = super().snapshot()
        result["elapsed_ms"] += self.previous_elapsed_ms
        return {**result, "pending_calls": self.pending_calls,
                "reserved_input_tokens": self.reserved_input_tokens,
                "reserved_output_tokens": self.reserved_output_tokens}


@dataclass
class _Dispatch:
    task: asyncio.Task
    progress: asyncio.Event = field(default_factory=asyncio.Event)
    running: bool = False
    stop_status: str | None = None
    cancel_actor: str | None = None
    token_ceiling: int | None = None
    timeout_seconds: float | None = None


class WorkflowStalled(InvalidTask):
    pass


class InactiveRuntimePolicy(Exception):
    """A revoked dispatch must never be treated as a repairable plan error."""


def _failure(error):
    if isinstance(error, BaseExceptionGroup):
        # TaskGroup can interrupt siblings on a hard failure. Prefer the hard cause if present.
        details = [_failure(item) for item in error.exceptions]
        return next((item for item in details if not item["retryable"]), details[0])
    if isinstance(error, CandidateRecoveryExhausted):
        return {"code": error.code, "reason": error.reason, "message": str(error), "retryable": False,
                "recovery": {"checked_candidates": error.checked_candidates, "repair_attempts": error.repair_attempts,
                             "strategy_switches": error.strategy_switches}}
    if isinstance(error, ProjectConflict):
        return {"code": "conflict", "message": str(error), "retryable": False}
    if isinstance(error, ExecutionError):
        return {"code": error.code, "message": str(error),
                "retryable": error.code in {"broker_unavailable", "sandbox_unavailable", "sandbox_timeout", "review_expired",
                                              "dependency_approval_required", "delivery_capacity"}}
    if isinstance(error, ProviderUnavailable):
        if error.reason in _LOCAL_UNAVAILABLE:
            return {"code": error.reason, "message": _LOCAL_UNAVAILABLE[error.reason] or str(error),
                    "retryable": error.reason not in {"provider_authorization", "model_not_configured"}}
        if error.reason in _TRANSIENT_UNAVAILABLE:
            # Never leak provider diagnostics; every reason here is retryable.
            return {"code": "model_unavailable", "reason": error.reason,
                    "message": _TRANSIENT_UNAVAILABLE[error.reason]
                    or "Requested model route is unavailable",
                    "retryable": True}
    if isinstance(error, TruncatedAnswer):
        return {"code": "verification_failed", "reason": "output_limit", "retryable": True,
                "message": _TRANSIENT_UNAVAILABLE["output_limit"]}
    if isinstance(error, AnswerLanguageError):
        return {"code": "verification_failed", "reason": "response_language", "retryable": True,
                "message": "The model could not answer in the requested language"}
    if isinstance(error, BudgetExceeded):
        detail = {"code": "budget_exhausted", "message": "Run reached its model budget or deadline",
                  "retryable": False}
        if error.reason in ("task_calls", "task_tokens", "task_cost", "task_time", "context_fit",
                            "decision_limit", "usage_reservation"):
            detail["reason"] = error.reason
        return detail
    failures = (
        (ProviderUnavailable, "model_unavailable", "Requested model route is unavailable", True),
        (ProviderIdentityError, "model_identity_unconfirmed", "The local provider did not confirm the requested model", False),
        (TimeoutError, "deadline", "Run reached its execution deadline", True),
        (AttemptLimit, "attempt_limit", "A step reached its lifetime attempt limit", False),
        (InvalidReport, "verification_failed", "The model response could not be verified", True),
        (WorkflowStalled, "workflow_stalled", "The adaptive workflow could not resolve a required dependency", False),
        ((InvalidTask, InactiveRuntimePolicy), "invalid_plan", "The saved plan is incompatible with current execution policy", False),
        (PermissionError, "denied", "Run capability denied", False),
        (ModelError, "model_error", "The local model route could not complete the request", False),
    )
    for error_type, code, message, retryable in failures:
        if isinstance(error, error_type):
            return {"code": code, "message": message, "retryable": retryable}
    return {"code": "execution_failed", "message": "Run execution failed", "retryable": False}


_VERIFIED_COMPLETION = frozenset({"verified", "waiting_for_delivery", "review_required", "verified_checks"})
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
# Model prose is untrusted data. A first-person or passive claim that software
# work was built, changed or delivered must be backed by bound verification.
_COMPLETION_CLAIM = re.compile(
    r"(?i)"
    r"(?:\b(?:i|we)(?:\s+have\s+|\s*'ve\s+|\s+)(?:updated|modified|edited|changed|created|built|fixed|implemented|"
    r"added|removed|deleted|patched|delivered|shipped|saved|wrote|generated|prepared|completed)\b"
    r"[^.!?\n]{0,60}?\b(?:files?|code|source|apps?|applications?|websites?|sites?|projects?|repositor(?:y|ies)|"
    r"modules?|functions?|components?|pages?|scripts?|patch(?:es)?|changesets?|deliverables?|archives?|tests?|"
    r"software|fix|build)\b"
    r"|(?:^|[.!?]\s+|\n)(?:the\s+|your\s+)?(?:deliverable|build|app|application|website|project|patch|change|changes|fix)\s+"
    r"(?:passed|passes|is ready|is available|was saved|is saved|was verified|is verified|is complete|"
    r"is ready to download|can be downloaded|was delivered|has been delivered)\b"
    r"|(?:^|[.!?]\s+|\n)(?:the\s+)?tests\s+(?:passed|pass|are passing)\b"
    r"|\b(?:הכנתי|יצרתי|בניתי|עדכנתי|שיניתי|ערכתי|תיקנתי|הוספתי|מחקתי|שמרתי|פיתחתי|מימשתי|העליתי)\b"
    r"[^.!?\n]{0,60}?(?:קובץ|קבצים|קוד|אפליקציה|אתר|פרויקט|מאגר|בדיקות|מסך|דף|שינוי|תיקון|תוצר|חבילה|מערכת)"
    r"|(?:^|[.!?]\s+|\n)(?:התוצר|השינוי|האפליקציה|האתר|הקוד|החבילה|הפרויקט)\s+(?:נבדק|נבדקו|מוכן|מוכנה|"
    r"נשמר|נשמרה|זמין|זמינה|עבר|עברה|זמין להורדה)"
    r"|(?:^|[.!?]\s+|\n)(?:הבדיקות\s+עברו|כל\s+הבדיקות\s+עברו|עברו\s+הבדיקות))"
)


def _verified_completion(result):
    """Completion statuses count only when bound to verified evidence.

    The evidence check is structural, never textual: a `verified` or
    `waiting_for_delivery` completion must match the engineering digest,
    archive and revision fields; a review or checks completion needs a broker
    receipt with a positive check count or a valid engineering source digest.
    """
    if type(result) is not dict:
        return False
    completion = result.get("completion")
    status = completion.get("status") if isinstance(completion, dict) else None
    verification = result.get("verification")
    if status not in _VERIFIED_COMPLETION or not isinstance(verification, dict):
        return False
    if verification.get("status") != "passed":
        return False
    evidence = result.get("engineering") if isinstance(result.get("engineering"), dict) else {}
    if status in {"verified", "waiting_for_delivery"}:
        proof = result.get("delivery")
        if not isinstance(proof, dict):
            return False
        source = evidence.get("source_sha256")
        archive = evidence.get("archive_sha256")
        revision = evidence.get("revision")
        if not (isinstance(source, str) and _HEX64.fullmatch(source)
                and isinstance(archive, str) and _HEX64.fullmatch(archive)
                and isinstance(revision, str) and _HEX32.fullmatch(revision)
                and proof.get("source_sha256") == source and proof.get("sha256") == archive
                and proof.get("revision") == revision):
            return False
        if status == "verified":
            return isinstance(proof.get("download_url"), str) and bool(proof["download_url"])
        return proof.get("status") == "waiting_for_delivery"
    tests = verification.get("tests")
    passed = tests.get("passed") if isinstance(tests, dict) else None
    ran = tests.get("run") if isinstance(tests, dict) else None
    if type(passed) is int and passed > 0:
        broker_checks = passed > 0 and tests.get("failed", 0) == 0
    elif type(ran) is int and ran > 0:
        broker_checks = tests.get("failures", 0) == 0 and tests.get("errors", 0) == 0
    else:
        broker_checks = False
    broker = verification.get("method") == "broker" and broker_checks
    engineering = (isinstance(evidence.get("source_sha256"), str)
                   and _HEX64.fullmatch(evidence["source_sha256"]) is not None)
    if status == "verified_checks" and engineering:
        return True
    return broker


def require_verified_completion(result):
    """Treat a completion claim without bound verification as a failed case."""
    if type(result) is not dict:
        return
    completion = result.get("completion")
    status = completion.get("status") if isinstance(completion, dict) else None
    if status in _VERIFIED_COMPLETION and not _verified_completion(result):
        raise ExecutionError("verification_failed",
                             "A completion status requires verification bound to the delivered revision.")
    answer = result.get("answer")
    if isinstance(answer, str) and _COMPLETION_CLAIM.search(answer) and not _verified_completion(result):
        raise ExecutionError("verification_failed",
                             "A completion claim requires verification bound to the delivered revision.")


class ConversationRuns:
    def __init__(self, store, orchestrator, limits, capacity=None, *, engineering=None, repository=None, application=None,
                 memory=None, skills=None, integrations=None, runtime_policies=None, model_call_limit=None,
                 execution_broker=None):
        self.database = store
        self.store = store.conversations
        self.orchestrator = orchestrator
        gateway = getattr(orchestrator, "gateway", None)
        self.native_selection = getattr(gateway, "native_selection", False)
        self.engineering = engineering
        self.repository = repository
        self.application = application
        self.integrations = integrations
        self.skills = skills
        self.memory = memory
        self.runtime_policies = runtime_policies
        self.limits = limits
        self.model_call_limit = model_call_limit
        self.execution_broker = execution_broker
        self.capacity = capacity or JobCapacity(limits)
        self._jobs = {}
        self.submissions = {}
        # No durable run exists yet. Keep only scoped IDs, not prompts or HTTP requests,
        # to reject late retries of recently stopped messages in this server process.
        self.cancelled_submissions = deque(maxlen=1024)
        self._delivery_worker = None
        self._started = False

    async def start(self):
        if not self.capacity.ready:
            raise EngineUnavailable("Restart the service to recover unfinished runs")
        if not self._started:
            self.store.recover()
            self._started = True
            if self.execution_broker is not None:
                self._delivery_worker = asyncio.create_task(
                    publish_pending_deliveries(self.execution_broker, self.store, memory=self.memory), name="relay-delivery"
                )

    async def close(self):
        self._started = False
        # Shielded receipt tasks outlive disconnected HTTP callers. Drain them
        # while their gateway and durable store are still available.
        routing = [task for _, task in self.submissions.values()]
        for task in routing:
            if not task.cancelling():
                task.cancel()
        await asyncio.gather(*routing, return_exceptions=True)
        if self._delivery_worker is not None:
            self._delivery_worker.cancel()
            await asyncio.gather(self._delivery_worker, return_exceptions=True)
            self._delivery_worker = None
        outcomes = await asyncio.gather(*(
            self._stop(run_id, job, "interrupted") for run_id, job in tuple(self._jobs.items())
        ), return_exceptions=True)
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                raise outcome

    def progress_signal(self, run_id):
        job = self._jobs.get(run_id)
        return job.progress if job else None

    async def queue_status(self):
        counts = await asyncio.to_thread(self.store.counts, tuple(self._jobs))
        return {"ready": self._started and self.capacity.ready, "queued": counts.get("queued", 0),
                "running": counts.get("running", 0)}

    def _admit(self):
        if not self._started:
            raise EngineUnavailable("Scheduler unavailable")
        self.capacity.require_space()

    def _dispatch(self, record, *, token_ceiling=None, timeout_seconds=None):
        run_id = record["id"]
        self.capacity.admitted()
        task = asyncio.create_task(self._drive(record), name=run_id)
        self._jobs[run_id] = _Dispatch(task, token_ceiling=token_ceiling, timeout_seconds=timeout_seconds)
        task.add_done_callback(self._finished)
        return record

    def _finished(self, task):
        run_id = task.get_name()
        self._jobs.pop(run_id, None)
        lost_state = not task.cancelled() and task.exception() is not None
        self.capacity.finished(lost_state=lost_state)
        if lost_state:
            logger.error("Scheduler lost durable conversation state for %s. Restart required.", run_id)

    async def submit(self, project, conversation, prompt, *, mode="auto", actor, editable_paths=None, replies=None,
                     strength=None, runtime_route=None, submission=None, delivery_route=None, routing_usage=None,
                     capability_report=False, local_page=None, submission_diagnostic=None, local_answer=False,
                     new_project_title=None):
        if asyncio.current_task().cancelling():
            raise asyncio.CancelledError
        if not isinstance(prompt, str) or len(prompt) > self.limits.max_prompt_chars:
            raise InvalidTask("Task text is invalid or too long")
        if replies and not prompt.strip():
            prompt = ""
        if strength is not None and strength not in STRENGTH_CAPS:
            raise InvalidTask("Unknown execution strength")
        if runtime_route is not None:
            family, language = runtime_route
            if not valid_runtime_route(mode, strength, replies, family, language):
                raise InvalidTask("A runtime family and language require Dynamic/Medium or Auto/Deep without quotes")
            submission_diagnostic = {**(submission_diagnostic or {}), "runtime_route": [family, language]}
        engineering = mode == "engineering"
        repository = mode == "repository"
        plan = None
        if editable_paths is not None:
            if not repository or not isinstance(editable_paths, list) or not 1 <= len(editable_paths) <= 24:
                raise InvalidTask("Select up to 24 editable paths in repository mode")
            if len({source_path(path).casefold() for path in editable_paths}) != len(editable_paths):
                raise InvalidTask("Editable paths must be distinct")
        if capability_report:
            plan = {"strategy": "capabilities", "version": 1, "mode": "direct",
                    "rationale": "Inspect the registered tools and the project execution broker.",
                    "nodes": [{"id": "capabilities", "kind": "inspect", "agent": "workflow", "objective": prompt,
                               "dependencies": [], "capabilities": []}],
                    "acceptance_criteria": [{"id": "live-status", "description": "Report observed readiness."}]}
        if local_page is not None:
            plan = {"strategy": "local_page", "version": 1, "mode": "workflow", "target": local_page,
                    "acceptance_criteria": [],
                    "nodes": [{"id": "local-page", "kind": "inspect", "agent": "workflow",
                               "objective": prompt, "dependencies": [], "capabilities": []}]}
        if (mode == "auto" and plan is None and not replies and self.integrations
                and not local_answer and not network_excluded(prompt)
                and arithmetic_result(prompt) is None and selection_problem(prompt) is None):
            if not self._started or not self.capacity.ready:
                raise EngineUnavailable("Scheduler unavailable")
            query = await select_research_query(self.store, self.integrations.gateway, self.capacity,
                                                project, conversation, prompt,
                                                strength=strength, allow_model_classifier=not self.native_selection)
            if asyncio.current_task().cancelling():
                raise asyncio.CancelledError
            if query:
                return await submit_research(self.store, self.integrations, project, conversation, prompt,
                                             self.limits.max_tokens, actor, query=query, strength=strength,
                                             capacity=self.capacity, submission=submission, routing_usage=routing_usage,
                                             submission_diagnostic=submission_diagnostic)
        if repository:
            if self.repository is None:
                raise ExecutionError("broker_unavailable", "Repository tasks require the local execution broker")
            plan = {
                "strategy": "repository", "version": 1, "mode": "workflow",
                "rationale": "Select the next repository action from observed evidence.",
                "scope": {"editable_paths": editable_paths},
                "timeout_seconds": self.limits.timeout_seconds,
                "nodes": [{"id": "repository", "agent": "software_engineer", "kind": "repository",
                           "objective": prompt, "dependencies": [], "capabilities": []}],
                "acceptance_criteria": [{"id": "original-checks", "description": "Pass the protected project tests."}],
            }
        matched_skill = (self.skills.match(project, prompt, automatic=True)
                         if mode == "auto" and not local_answer and not capability_report and self.skills and not replies else None)
        if mode == "skill" or matched_skill:
            if self.skills is None:
                raise InvalidTask("Reviewed skills are unavailable")
            if matched_skill:
                pin, inputs = matched_skill
            elif replies:
                request = prompt or next((item["comment"] for item in replies if item["comment"].strip()), "")
                pin, inputs = self.skills.match(project, request, text_input=packed({"task": prompt, "replies": replies}, 131_072))
            else:
                pin, inputs = self.skills.match(project, prompt)
            plan = {"strategy": "skill", "version": 1, "mode": "workflow", "skill": pin, "inputs": inputs,
                    "rationale": "Execute the enabled local workflow selected for this request.",
                    "nodes": [{"id": "skill", "kind": "skill", "agent": "workflow", "dependencies": [],
                               "objective": prompt, "capabilities": pin["capabilities"]}],
                    "acceptance_criteria": [{"id": "reviewed-steps", "description": "Complete the pinned workflow."}]}
        if mode == "application":
            if self.application is None:
                raise ExecutionError("broker_unavailable", "Application engineering requires the private broker")
            plan = {"strategy": "application", "version": 1, "mode": "workflow",
                    "rationale": "Design and verify a managed application for administrator review.",
                    "timeout_seconds": self.limits.timeout_seconds,
                    "nodes": [{"id": "application", "agent": "software_engineer", "kind": "application",
                               "objective": prompt, "dependencies": [], "capabilities": []}],
                    "acceptance_criteria": [{"id": "application-checks", "description": "Pass the declared application cases."}]}
        if engineering and self.engineering is None:
            raise ExecutionError("broker_unavailable", "Software engineering requires the local execution broker")
        saved = self.store.submitted_run(project, conversation, submission) if submission else None
        if saved is not None:
            return saved
        self._admit()
        return self._dispatch(self.store.create_run(
            project, conversation, prompt, "workflow" if engineering or plan and not capability_report else mode,
            self.limits.max_tokens,
            actor=actor, engineering=engineering, plan=plan, replies=replies, strength=strength,
            delivery_route=delivery_route, routing_usage=routing_usage, submission_diagnostic=submission_diagnostic,
            **({"new_project_title": new_project_title} if new_project_title else {}),
            **({"submission": submission} if submission else {})))

    async def resume(self, project, conversation, run_id, *, actor, max_additional_tokens=None, timeout_seconds=None):
        record = self.store.run(project, conversation, run_id)
        if record.get("strategy") == "application" and self.application is None:
            raise ExecutionError("broker_unavailable", "Application engineering requires the private broker")
        if record.get("strategy") == "repository" and self.repository is None:
            raise ExecutionError("broker_unavailable", "Repository tasks require the local execution broker")
        if record.get("strategy") == "engineering" and self.engineering is None:
            raise ExecutionError("broker_unavailable", "Software engineering requires the local execution broker")
        ceiling = None
        if max_additional_tokens is not None:
            if type(max_additional_tokens) is not int or max_additional_tokens <= 0:
                raise ValueError("A positive continuation token budget is required")
            used = record["usage"].get("input_tokens", 0) + record["usage"].get("output_tokens", 0)
            ceiling = used + max_additional_tokens
        if timeout_seconds is not None:
            timeout_seconds = min(timeout_seconds, self.limits.timeout_seconds)
        self._admit()
        return self._dispatch(self.store.resume(project, conversation, run_id, actor=actor),
                              token_ceiling=ceiling, timeout_seconds=timeout_seconds)

    async def cancel(self, project, conversation, run_id, *, actor):
        if self.store.status(project, conversation, run_id) not in ACTIVE:
            raise ConversationConflict("Run is already terminal")
        job = self._jobs.get(run_id)
        if job is None and cancel_review(self.store, project, conversation, run_id, actor):
            if self.integrations is not None:
                await self.integrations.stop_chat_research(project, run_id)
            return self.store.run(project, conversation, run_id)
        if job is None or job.task.done():
            raise EngineUnavailable("Scheduler cannot stop this run")
        if job.stop_status is not None:
            raise ConversationConflict("Run is stopping")
        await self._stop(run_id, job, "cancelled", actor=actor)
        return self.store.run(project, conversation, run_id)

    async def _stop(self, run_id, job, status, *, actor=None):
        if job.task.done():
            return
        if job.stop_status is None:
            # A task still waiting for a slot, or cancelled before its first turn, cannot settle itself.
            if not job.running:
                self.store.finish(run_id, status, error=INTERRUPTED if status == "interrupted" else None,
                                  actor=actor)
            job.stop_status = status
            job.cancel_actor = actor
            job.task.cancel()
        outcome, = await asyncio.shield(asyncio.gather(job.task, return_exceptions=True))
        if isinstance(outcome, BaseException) and not isinstance(outcome, asyncio.CancelledError):
            raise outcome

    async def _drive(self, record):
        run_id = record["id"]
        job = self._jobs[run_id]
        budget = None
        engineering_lifetime_timeout = None
        try:
            async with self.capacity.slots:
                self.store.start(run_id)
                job.running = True
                timeout = job.timeout_seconds or self.limits.timeout_seconds
                strategy = record.get("strategy")
                lifetime = self.limits.timeout_seconds
                if strategy in {"repository", "application"}:
                    lifetime = min(lifetime, record["plan"]["timeout_seconds"])
                dynamic = record["mode"] == "dynamic" or (record.get("plan") or {}).get("mode") == "dynamic"
                tagged = (record.get("submission_receipt") or {}).get("runtime_route")
                # The initial dispatch inherits intent-routing time. Execution and
                # tagged requests keep their deadline even before a graph exists.
                if (record["dispatches"] == 1 or strategy in {"repository", "application", "engineering"}
                        or dynamic or tagged):
                    remaining = lifetime - record["usage"].get("elapsed_ms", 0) / 1000
                    if remaining <= 0:
                        raise BudgetExceeded("The run used its cumulative execution time", reason="task_time")
                    timeout = min(timeout, remaining)
                # Give the scheduler priority when the shared time limit expires,
                # even if a provider call also uses the remaining budget as its timeout.
                dispatch_timeout = asyncio.timeout(timeout)
                if strategy == "engineering" and timeout == remaining:
                    engineering_lifetime_timeout = dispatch_timeout
                async with dispatch_timeout:
                    budget = DurableBudget(record, self.limits, lambda usage: self.store.set_usage(run_id, usage),
                                           token_ceiling=job.token_ceiling, timeout_seconds=timeout)
                    if self.model_call_limit is not None:
                        budget.limit_calls(self.model_call_limit)
                    if record["mode"] == "dynamic":
                        budget.limit_calls(DYNAMIC_MODEL_CALLS)
                    if strategy == "engineering" and record["dispatches"] == 1 and job.token_ceiling is None:
                        budget.thermal_recovery = ThermalRecovery(self.capacity.spare_foreground_slot)
                    result = await self._execute(record, budget, retrieve_memory=job.token_ceiling is None)
                if job.stop_status is not None:
                    raise asyncio.CancelledError
                try:
                    require_verified_completion(result)
                except ExecutionError:
                    # Retract a streamed preview before the run turns into a failure.
                    self.store.event(run_id, "answer_reset", {})
                    raise
                self.store.finish(run_id, "completed", result=result, usage=budget.snapshot())
                if (result.get("completion") or {}).get("status") != "project_conflict":
                    self._learn(record, result=result)
        except asyncio.CancelledError:
            if job.running:
                status = job.stop_status or "interrupted"
                self.store.finish(run_id, status, error=INTERRUPTED if status == "interrupted" else None,
                                  usage=budget.snapshot() if budget else None, actor=job.cancel_actor)
            raise
        except Exception as error:
            # Transports may translate cancellation into a connection error.
            if job.stop_status is not None:
                self.store.finish(run_id, job.stop_status,
                                  error=INTERRUPTED if job.stop_status == "interrupted" else None,
                                  usage=budget.snapshot() if budget else None, actor=job.cancel_actor)
                return
            failure = _failure(error)
            if (isinstance(error, TimeoutError) and engineering_lifetime_timeout is not None
                    and engineering_lifetime_timeout.expired()):
                failure["retryable"] = False
            if record.get("strategy") == "engineering" and failure["code"] in {"budget_exhausted", "deadline"}:
                cursor = self.store.engineering_progress(run_id, "engineering") or {}
                checked = cursor.get("checked")
                attempts, switches = cursor.get("repair_attempts"), cursor.get("strategy_switches")
                if (cursor.get("version") == 2 and isinstance(checked, list) and checked
                        and type(attempts) is int and type(switches) is int and 0 < switches <= attempts):
                    failure["recovery"] = {"checked_candidates": len(checked), "repair_attempts": attempts,
                                           "strategy_switches": switches}
            self.store.finish(run_id, "failed", error=failure,
                              usage=budget.snapshot() if budget else None)
            self._learn(record, error=failure)

    def _learn(self, record, **outcome):
        if self.memory:
            try:
                self.memory.record_outcome(record, **outcome)
            except (sqlite3.Error, ValueError, TypeError, KeyError):
                logger.warning("Could not record optional verified outcome for %s", record["id"])

    async def _execute(self, record, budget, *, retrieve_memory=True):
        run_id, conversation = record["id"], record["conversation"]
        message = self.store.run_message(conversation, run_id)
        replies = message["replies"]
        goal = message["content"] or "Respond to each comment in its language, using the paired quote as context."
        reference = {"replies": replies} if replies else {}
        plan = record.get("plan") or {}
        if (record.get("submission_receipt") or {}).get("answer_policy") == "web_excluded":
            # A previous number or a model guess cannot establish a current public fact.
            self.store.event(run_id, "plan.route", {"method": "web_excluded"})
            answer = ("החיפוש ברשת כבוי בשיחה הזו. כדי לאמת מידע עדכני, אפשר לצרף מקור או לבקש חיפוש מפורש ברשת."
                      if re.search("[א-ת]", goal) else
                      "Web search is off for this conversation. To verify current information, "
                      "please provide a source or explicitly request a web search.")
            return {"answer": answer, "sources": [], "simulated": False}
        if plan.get("strategy") == "local_page":
            if plan.get("version") != 1:
                raise InvalidTask("Unsupported local page plan")
            self.store.event(run_id, "plan.route", {"method": "local_page"})
            return await run_local_page(self.execution_broker, record, plan["target"], goal,
                                        lambda detail: self.store.event(run_id, "browser.observed", detail))
        if plan.get("strategy") == "capabilities":
            if plan.get("version") != 1:
                raise InvalidTask("Unsupported capability report plan")
            self.store.event(run_id, "run.stage", {"stage": "understand"})
            if github_status_question(goal):
                result = github_status(self.integrations, record["project"], goal)
            else:
                result = await execution_capabilities(self.orchestrator.tools, self.execution_broker,
                                                      self.orchestrator.gateway, record["project"], goal)
            self.store.event(run_id, "plan.route", {"method": "capability_discovery"})
            return result
        delivery = record.get("delivery_route") or {}
        base = delivery.get("base") or {}
        if delivery and record.get("strategy") != "engineering":
            self.store.event(run_id, "run.stage", {"stage": "understand"})
        if record.get("strategy") == "skill":
            plan = record["plan"]
            if self.skills is None or plan.get("version") != 1:
                raise InvalidTask("Unsupported saved skill plan")
            pin = plan["skill"]
            result = self.skills.execute(record["project"], pin["scope"], pin["slug"], pin["version"],
                                         plan["inputs"], expected=pin, actor="workflow",
                                         conversation_run=(conversation, run_id))
            return {"answer": json.dumps(result["output"], ensure_ascii=False, indent=2),
                    "skill": result, "execution": {"engine": "reviewed_skill", "model_calls": 0},
                    "sources": [], "simulated": False}
        if (record.get("strategy") in {"application", "repository"} and retrieve_memory and self.memory
                and delivery.get("intent") != "test" and not (plan.get("scope") or {}).get("test_only")):
            evidence = await self.memory.evidence(record["project"], goal[:390],
                                                  (budget.remaining_tokens - len(goal)) // 5)
            if evidence.get("items"):
                reference["memory"] = engineering_memory(
                    evidence, lookup=lambda key: self.memory.knowledge.get(record["project"], key))
        if record.get("strategy") == "application":
            if record["plan"].get("version") != 1:
                raise InvalidTask("Unsupported saved application plan")
            return await self.application.run(
                record["project"], goal, budget, lambda kind, detail: self.store.event(run_id, kind, detail),
                lambda cursor: self.store.save_engineering_progress(run_id, "application", cursor, budget.snapshot()),
                record["steps"].get("application", {}).get("checkpoint"), **reference,
                **({"strength": record["strength"]} if record.get("strength") else {}),
                **({"delivery": delivery} if delivery else {}))
        if record.get("strategy") == "repository":
            plan = record["plan"]
            if plan.get("version") != 1:
                raise InvalidTask("Unsupported saved repository plan")
            state = record["steps"].get("repository", {}).get("checkpoint")
            scope = plan["scope"]
            if delivery:
                bind_previous = base.get("revision") and not delivery["explicit"]
                scope = dict(scope, **({"expected_base": base["revision"]} if bind_previous else {}),
                             **({"test_only": True} if delivery.get("intent") == "test" else {}))
            user_context = [] if scope.get("test_only") else [
                row["content"] for row in self.store.context(
                    conversation, run_id, max_chars=1400, max_messages=6, user_only=True)
            ]
            return await self.repository.run(
                project=record["project"], goal=goal, scope=scope, budget=budget, state=state, **reference,
                user_context=user_context, **({"strength": record["strength"]} if record.get("strength") else {}),
                emit=lambda kind, detail: self.store.event(run_id, kind, detail),
                persist=lambda cursor: self.store.save_engineering_progress(run_id, "repository", cursor, budget.snapshot()))
        engineering = record.get("strategy") == "engineering"
        read_only = engineering and delivery.get("intent") == "test"
        # Resolve from user operands only. Revalidate saved interpretations on replay.
        exact = None
        saved_plan = record["plan"]
        if (not engineering and record["mode"] == "auto" and not replies
                and (saved_plan is None or (saved_plan["mode"] == "direct" and
                     [criterion["id"] for criterion in saved_plan["acceptance_criteria"]] == ["arithmetic"]))):
            turns = self.store.routing_turns(conversation, run_id)
            history = [item["content"] for item in turns if item["role"] == "user"]
            exact = math_request(goal, history)
            if exact is None and (record.get("submission_receipt") or {}).get("answer_policy") == "answer":
                exact = await math_interpretation.resolve(
                    self.store, record, goal, history, self.orchestrator.gateway, budget)
            if exact is not None:
                if exact.calculation.error:
                    emit_error = {"method": "arithmetic", "reason": exact.calculation.error}
                    self.store.event(run_id, "plan.route", emit_error)
                    return {"answer": exact.message(), "sources": [], "simulated": False,
                            "verification": {"status": "needs_review", "criteria": [], "fallback": False}}
                goal = exact.expression
        history_policy = "thread" if engineering or replies else history_scope(goal)
        context = []
        if exact is None and not read_only and history_policy != "fresh":
            context = self.store.context(conversation, run_id, user_only=history_policy == "user")
        runner = self.engineering if engineering else self.orchestrator
        if runner is None:
            raise ExecutionError("broker_unavailable", "Software engineering requires the local execution broker")

        def parse_plan(raw):
            options = {"strength": record["strength"]} if record.get("strength") else {}
            return runner.parse_plan(raw, **options) if engineering else GoalPlan.from_data(
                raw, runner.registry, self.limits, **options)

        job = self._jobs[run_id]
        visible_partial = False
        correcting_answer = False

        def emit(kind, detail):
            nonlocal correcting_answer, visible_partial
            if kind == "answer.rejected" and visible_partial:
                # Retract a known-invalid preview, even if repair fails or is
                # cancelled. A length retry may keep its incomplete preview.
                self.store.event(run_id, "answer_reset", {})
                visible_partial = False
                correcting_answer = True
            if kind == "node.retry" and visible_partial:
                correcting_answer = True
            self.store.event(run_id, kind, detail)
            job.progress.set()
            job.progress = asyncio.Event()

        async def publish(fragment):
            nonlocal visible_partial
            # A governed call can finish after withdrawal. Publish its answer
            # only through the final transcript after approval is rechecked.
            if assignment:
                return
            # Keep the visible draft in place while retries produce the final transcript answer.
            if correcting_answer:
                return
            # Bound escaped JSON size even for a provider delivering a large single frame.
            for start in range(0, len(fragment), 2048):
                emit("answer_delta", {"text": fragment[start:start + 2048]})
                visible_partial = True

        emit("run.stage", {"stage": "understand"})
        checkpoints = {node: data["checkpoint"] for node, data in record["steps"].items()
                       if data["checkpoint"] is not None}
        memory = None
        compaction = None

        def project_context(evidence, *, pinned):
            selected = engineering_memory(evidence, lookup=lambda key: self.memory.knowledge.get(record["project"], key))
            if pinned and selected["items"] != evidence["items"]:
                raise ExecutionError("conflict", "The project context changed. Start again with the current records.")
            return selected

        if self.memory and exact is None and not read_only:
            if history_policy != "fresh":
                compaction = compact(self.database, conversation, run_id, user_only=history_policy == "user")
            if compaction:
                context.insert(0, {"role": "compacted", "content": packed(compaction, 8192)})
                emit("context.compacted", {"before_message": compaction["before_message"],
                                           "excerpts": len(compaction["excerpts"])})
            if engineering and "design" in checkpoints:
                memory = checkpoints["design"].get("consulted_memory")
            elif retrieve_memory:
                previous = next((row["content"] for row in reversed(context) if row["role"] == "user"), "")
                # Prior text is a search hint for a continuing thread only.
                prior_hint = engineering or replies or uses_prior_topic(goal)
                query = goal[:390] + (" " + previous[:100] if previous and prior_hint else "")
                remaining = budget.max_tokens - budget.input_tokens - budget.output_tokens
                memory = await self.memory.evidence(
                    record["project"], query, (remaining - len(goal)) // 5, shared_query=goal[:390],
                )
                if history_policy in {"user", "fresh"}:
                    memory = {**memory, "items": [item for item in memory["items"]
                                                 if item.get("trust") != "model_assumption"]}
            if engineering and memory:
                memory = project_context(memory, pinned="design" in checkpoints)
                if memory["items"]:
                    budget.check_project_context = lambda: project_context(memory, pinned=True)
            if memory and memory["items"]:
                emit("memory.retrieved", {"method": memory["method"], "sources": [
                    {"id": row["id"], "revision": row["revision"]} for row in memory["items"]
                ]})
        assignment = None
        previous = (self.store.planned_runtime_policy(run_id)
                    if record["plan"] and record["mode"] in ("dynamic", "auto") else None)
        if (previous and record["mode"] == "auto" and previous.get("applied") is False
                and record["plan"].get("mode") != "dynamic"):
            # A saved Auto fallback used the default strategy. Its fixed work
            # remains resumable after withdrawal of the abandoned graph policy.
            previous = None
        policy_route = None
        if previous:
            policy_route = (previous["scope"]["family"], previous["scope"]["language"])
        elif record["plan"] is None:
            # The validated submission survives cancellation before plan publication.
            policy_route = tuple((record.get("submission_receipt") or {}).get("runtime_route", ()))
        if record["mode"] == "auto" and policy_route and not previous:
            if (exact is not None or record["strength"] != "deep" or replies or selection_problem(goal) is not None
                    or not auto_graph_requested(goal, runner.registry, record["strength"])):
                policy_route = None
        if self.runtime_policies and policy_route:
            seconds = job.timeout_seconds or self.limits.timeout_seconds
            if int(seconds) == seconds:
                assignment = await self.runtime_policies.select(record["project"], policy_route, runner,
                                                                budget.max_tokens, int(seconds), mode=record["mode"])
        if previous and (not assignment or previous["id"] != assignment["id"]):
            raise InvalidTask("The saved runtime policy is no longer active or compatible")

        async def check_approval():
            if not await asyncio.to_thread(
                    self.runtime_policies.still_active, record["project"], assignment, runner.strategy):
                raise InactiveRuntimePolicy()

        async def check_assignment():
            if engineering and memory and memory["items"]:
                # Changes to a consulted record can invalidate the draft or its
                # checks. A different project's records never join this run.
                project_context(memory, pinned=True)
            if not assignment:
                return
            if not await asyncio.to_thread(self.runtime_policies.identity_current, runner.gateway, assignment):
                raise ProviderIdentityError("Runtime policy model or source identity changed")
            await check_approval()

        with ExitStack() as pins:
            if assignment:
                scope = assignment["scope"]
                pins.enter_context(runner.gateway.pin_runtime_model(
                    scope["model"], digest=scope["model_digest"], before_dispatch=check_approval))
            if record["plan"] is None:
                emit("run.stage", {"stage": "plan"})
                options = {"strength": record["strength"]} if record.get("strength") else {}
                if not engineering and reference:
                    options["has_replies"] = True
                if engineering and delivery:
                    options["intent"] = delivery.get("intent")
                if assignment:
                    options["strategy"] = DynamicStrategy.from_data(assignment["settings"])
                if exact is not None:
                    proposed = build_plan(goal, "auto", "direct", None, runner.registry, self.limits, [], 0)
                else:
                    proposed = await runner.prepare(goal, context, record["mode"], budget, emit, **options)
                raw_plan = proposed.as_data()
                plan = parse_plan(raw_plan)
                runtime_trace = None
                if assignment:
                    # Dynamic retains the strategy's worker cap in a fixed
                    # fallback. Auto abandons the strategy with its graph.
                    applied = record["mode"] == "dynamic" or isinstance(plan, DynamicGoalPlan)
                    runtime_trace = {"id": assignment["id"], "version": assignment["version"],
                                     "applied": applied,
                                     "mode": plan.mode, "scope": assignment["scope"]}
                    if not applied:
                        pins.close()
                        assignment = None
                    await check_assignment()
                self.store.set_plan(run_id, raw_plan, runtime_policy=runtime_trace)
            else:
                plan = parse_plan(record["plan"])
            if exact is not None:
                emit("plan.route", {"method": "arithmetic"})
            emit("run.stage", {"stage": "act"})

            async def execute(step, active_plan):
                await self._execute_node(runner, record, active_plan, step, goal, context, budget, checkpoints,
                                         emit, memory, reference, publish, check_assignment, exact=exact)

            if isinstance(plan, DynamicGoalPlan):
                budget.limit_calls(DYNAMIC_MODEL_CALLS)
                plan = await self._execute_graph(record, plan, goal, budget, checkpoints, emit, execute,
                                                 check_assignment)
            else:
                resources = getattr(getattr(runner, "gateway", None), "resources", None)
                await self._execute_fixed(plan, checkpoints, execute, resources=resources)
            await check_assignment()
        result = checkpoints[plan.nodes[-1].id]
        if not isinstance(result.get("answer"), str) or not result["answer"].strip():
            raise InvalidReport("Final step did not provide a verified answer")
        if engineering:
            result = self._engineering_completion(result, delivery)
        if memory and (memory["items"] or memory.get("shared_status")):
            result = dict(result, memory={**memory, "items": [
                dict(item, referenced=f"[{item['reference']}]" in result["answer"]) for item in memory["items"]
            ]})
        if compaction:
            result = dict(result, compacted={"before_message": compaction["before_message"],
                                              "excerpts": len(compaction["excerpts"])})
        return result

    @staticmethod
    def _engineering_completion(result, route):
        evidence = result.get("engineering") or {}
        proof = result.get("delivery") or {}
        read_only = route.get("intent") == "test"
        source = evidence.get("source_sha256")
        if ((result.get("verification") or {}).get("status") != "passed"
                or not isinstance(source, str) or not re.fullmatch(r"[a-f0-9]{64}", source)):
            raise ExecutionError("verification_failed", "No passing verification receipt matched the software source.")
        prior = (route.get("base") or {}).get("revision")
        if read_only:
            if proof or prior and evidence.get("revision") != prior:
                raise ExecutionError("digest_mismatch", "The checks did not match the selected source revision.")
            return dict(result, completion={"status": "verified_checks"})
        archive = evidence.get("archive_sha256")
        bound = (proof.get("source_sha256") == source and isinstance(archive, str)
                 and re.fullmatch(r"[a-f0-9]{64}", archive) and proof.get("sha256") == archive
                 and proof.get("parent_revision") == prior and proof.get("revision") == evidence.get("revision")
                 and (not route or re.fullmatch(r"[a-f0-9]{32}", str(proof.get("revision")))))
        if proof.get("status") == "waiting_for_delivery":
            if not bound or proof.get("download_url") is not None or proof.get("preview_url") is not None or not route:
                raise ExecutionError("digest_mismatch", "The pending deliverable does not match the verified revision.")
            return dict(result, completion={"status": "waiting_for_delivery"})
        if not bound or not proof.get("download_url"):
            raise ExecutionError("digest_mismatch", "The deliverable does not match the verified source revision.")
        return dict(result, completion={"status": "verified"})

    @staticmethod
    async def _execute_fixed(plan, checkpoints, execute, *, resources=None):
        pending = [step for step in plan.nodes if step.id not in checkpoints]
        while pending:
            ready = [step for step in pending if all(key in checkpoints for key in step.dependencies)]
            if not ready:
                raise InvalidTask("No actionable step in the saved execution plan")
            parallel = max(1, resources.parallelism) if resources else len(ready)
            async with asyncio.TaskGroup() as group:
                for step in ready[:parallel]:
                    group.create_task(execute(step, plan))
            pending = [step for step in pending if step.id not in checkpoints]

    async def _execute_graph(self, record, plan, goal, budget, checkpoints, emit, execute, check_assignment):
        run_id = record["id"]

        async def run_step(step, active_plan):
            try:
                await execute(step, active_plan)
            except (AttemptLimit, ProviderUnavailable, InvalidReport) as error:
                shared_failure = isinstance(error, ProviderUnavailable) and error.reason in SHARED_MODEL_FAILURES
                if step.kind != "specialist" or shared_failure:
                    raise
                marker = terminal_checkpoint("failed")
                self.store.checkpoint(run_id, step.id, step.agent, marker, event=None)
                checkpoints[step.id] = marker

        while plan.nodes[-1].id not in checkpoints:
            can_replan = (plan.revision < min(plan.strategy.max_replans, self.limits.max_retries)
                          and 1 < len(plan.nodes) < self.limits.max_nodes)
            if can_replan:
                covered = {step.trigger.dependency for step in plan.nodes if step.trigger
                           and step.trigger.outcome == "failure"}
                failures = [step for step in plan.nodes if step.purpose != "repair" and step.id not in covered
                            and step.id in checkpoints and checkpoint_outcome(checkpoints[step.id]) == "failed"]
                if failures and self.store.claim_replan(run_id, failures[0].id):
                    await check_assignment()
                    previous = plan
                    failed = failures[0]
                    revised = await self.orchestrator.replan(
                        plan, failed, goal, checkpoints, budget, emit, strength=record.get("strength"))
                    if revised is not None:
                        await check_assignment()
                        self.store.revise_plan(run_id, previous.as_data(), revised.as_data(),
                                               {"revision": revised.revision, "node_id": failed.id,
                                                "reason": "A required contribution failed."})
                        plan = revised
                        emit("run.stage", {"stage": "correct", "node_id": failed.id})
                    else:
                        emit("run.replan_rejected", {"node_id": failed.id})
            ready = []
            skipped = False
            for step in plan.nodes:
                if step.id in checkpoints:
                    continue
                action = plan.action(step, checkpoints)
                if action == "run":
                    ready.append(step)
                elif action == "skip":
                    marker = terminal_checkpoint("skipped")
                    self.store.skip_node(run_id, step.id, step.agent, marker)
                    checkpoints[step.id] = marker
                    skipped = True
            if not ready and not skipped:
                emit("run.stalled", {"reason": "No admissible step can advance the workflow."})
                raise WorkflowStalled("No admissible step can advance the workflow")
            resources = self.orchestrator.gateway.resources
            parallel = min(plan.strategy.max_parallel, max(1, resources.parallelism)) if resources else plan.strategy.max_parallel
            if ready:
                async with asyncio.TaskGroup() as group:
                    for step in ready[:parallel]:
                        group.create_task(run_step(step, plan))
        return plan

    async def _execute_node(self, runner, record, plan, step, goal, context, budget, checkpoints, emit, memory,
                            reference, publish, check_assignment, *, exact=None):
        run_id = record["id"]
        meta = {"node_id": step.id, "agent": step.agent}
        prior = {key: checkpoints[key] for key in step.dependencies}
        try:
            for retry in range(self.limits.max_retries + 1):
                await check_assignment()
                attempt = self.store.begin_node(run_id, step.id, step.agent)
                try:
                    retrieved = {"memory": memory} if memory and memory["items"] else {}
                    delivery = record.get("delivery_route")
                    if runner is self.engineering and delivery:
                        retrieved.update(conversation=delivery.get("project_scope") or record["conversation"],
                                         intent=delivery.get("intent"),
                                         revision=(delivery.get("base") or {}).get("revision"))
                    if runner is self.engineering and step.id == "implementation":
                        retrieved["construction_state"] = self.store.engineering_progress(run_id, "engineering_build")
                        retrieved["persist_construction"] = lambda state: self.store.save_engineering_progress(
                            run_id, "engineering", state, budget.snapshot(), slot="engineering_build")
                    if runner is self.engineering and step.id == "verification" and not plan.test_only:
                        retrieved["draft_repair"] = self.store.engineering_progress(run_id, "engineering_repair")
                        retrieved["persist_draft_repair"] = lambda state: self.store.save_engineering_progress(
                            run_id, "engineering", state, budget.snapshot(), slot="engineering_repair")
                        retrieved["repair_state"] = self.store.engineering_progress(run_id, "engineering")
                        retrieved["persist_repair"] = lambda state: self.store.save_engineering_progress(
                            run_id, "engineering", state, budget.snapshot())
                    if runner is self.orchestrator:
                        if record.get("strength"):
                            retrieved["strength"] = record["strength"]
                        if step.id == plan.nodes[-1].id:
                            retrieved["on_delta"] = publish
                    if exact is None:
                        result = await runner.execute_step(
                            step, plan=plan, goal=goal, context=context, prior=prior, budget=budget,
                            project=record["project"], run_id=run_id, emit=emit, **retrieved, **reference)
                    else:
                        answer = exact.message()
                        emit("run.stage", {"stage": "verify", **meta})
                        review = verification(goal, answer, plan.acceptance_criteria, {}, None, False, False,
                                              math_request=exact)
                        if review["status"] != "passed":
                            raise InvalidReport("The exact calculation did not pass verification.")
                        if exact.interpreted:
                            review["status"] = "needs_review"
                            review["criteria"].append({"id": "interpretation", "method": "model",
                                "description": "Check whether the expression reflects the question.",
                                "status": "unverified", "detail": "The arithmetic passed. The interpretation needs review."})
                        await publish(answer)
                        result = {"answer": answer, "verification": review, "sources": [], "simulated": False}
                    if type(result) is not dict or (step.id == plan.nodes[-1].id and (
                        not isinstance(result.get("answer"), str) or not result["answer"].strip()
                    )):
                        raise InvalidReport("Execution step did not return a valid checkpoint")
                    await check_assignment()
                    self.store.checkpoint(run_id, step.id, step.agent, result)
                    checkpoints[step.id] = result
                    return
                except ProviderUnavailable as error:
                    if error.reason in _LOCAL_UNAVAILABLE:
                        # Operator-action reasons must not consume bounded retries.
                        raise
                    if attempt >= MAX_NODE_ATTEMPTS:
                        raise AttemptLimit("This step reached its lifetime attempt limit") from None
                    if retry == self.limits.max_retries:
                        raise
                    emit("run.stage", {"stage": "correct", **meta})
                    emit("node.retry", {**meta, "attempt": attempt + 1, "error": _failure(error)})
                    await asyncio.sleep(0.1 * 2**retry)
        except asyncio.CancelledError:
            emit("node.cancelled", meta)
            raise
        except Exception as error:
            emit("node.failed", {**meta, "error": _failure(error)})
            raise

"""One opt-in idle scheduler on the serving event loop. Every model call uses the serving gateway."""

import asyncio
import os
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from backend.api_types import Input, Project
from backend.runtime_policy import LocalRuntimePolicies
from lab.dynamic.contract import PublicTask
from lab.learning import artifacts, host, protocol, research, solver
from lab.learning.contracts import LearningError
from lab.learning.policies import research_eligibility
from lab.learning.state import Studies
from models import ModelError, RunBudget
from security.ingress import administrator
from strategy_contract import DynamicStrategy


router = APIRouter(prefix="/api/projects/{project}/learning", dependencies=[Depends(administrator)])


class Configuration(Input):
    enabled: Annotated[bool, Field(strict=True)]
    daily_tokens: Annotated[int, Field(strict=True, ge=1, le=10_000_000)]


@router.get("")
def status(request: Request, project: Project):
    return request.app.state.learning.status(project)


@router.patch("")
async def configure(request: Request, project: Project, body: Configuration):
    service = request.app.state.learning
    await asyncio.to_thread(service.state.configure, project, body.enabled, body.daily_tokens)
    service.wake.set()
    return await asyncio.to_thread(service.status, project)


class LocalLearning:
    quiet_seconds = 30
    poll_seconds = 5

    def __init__(
        self, store, gateway, capacity, limits, root, *, restore_hold=False, strategy=None, broker=None
    ):
        self.broker = broker
        self.solver_task = None
        self.state = Studies(store)
        self.gateway, self.capacity, self.limits = gateway, capacity, limits
        self.strategy = strategy or DynamicStrategy()
        self.policies = LocalRuntimePolicies(store, root, self.strategy)
        self.root = root
        self.wake = asyncio.Event()
        self.task = self.active = self.previous = None
        self.reasons = {}
        self.stopping = False
        if restore_hold:
            with store._write():
                store._db.execute("UPDATE local_learning_settings SET enabled=0")
                store._db.execute(
                    "UPDATE local_runtime_policies SET state='held' WHERE state IN ('active','superseded')"
                )
                store._audit("restore", "learning_held", {})

    def status(self, project):
        settings = self.state.settings(project)
        reason = self.reasons.get(project)
        if self.active == project:
            status = "running"
            reason = "finishing_unit" if not settings["enabled"] or not self.capacity.idle(0) else None
        elif not settings["enabled"]:
            status, reason = "disabled", None
        else:
            status = (
                "waiting"
                if reason in (None, "foreground", "daily_budget", "research_cooldown")
                else "blocked"
            )
        experiments = []
        for exp in self.state.experiments(project):
            public = {
                k: exp[k]
                for k in (
                    "id",
                    "model",
                    "revision",
                    "model_digest",
                    "state",
                    "reason",
                    "completed_steps",
                    "metrics",
                    "area",
                    "hypothesis",
                    "baseline",
                    "candidate",
                )
            }
            public.update(
                total_steps=len(protocol.STEPS),
                eligibility=research_eligibility(exp),
                scope=exp["plan"]["scope"],
                preregistration=exp["plan"]["preregistration"],
            )
            experiments.append(public)
        return {
            **settings,
            "status": status,
            "reason": reason,
            "experiments": experiments,
            "policies": self.policies.list(project),
        }

    async def start(self):
        self.stopping = False
        self.task = asyncio.create_task(self._run(), name="local-learning")

    async def close(self):
        if self.task:
            # Cancel only the detached model coroutine. Join any off-loop transaction or
            # bounded broker grading before the application closes its SQLite connection.
            self.stopping = True
            self.wake.set()
            if self.solver_task:
                self.solver_task.cancel()
            await self.task
            self.task = None
            self.stopping = False

    async def _run(self):
        while not self.stopping:
            try:
                await self.tick()
            except asyncio.CancelledError:
                if self.stopping:
                    return
                raise
            except (OSError, sqlite3.Error, ModelError, ValueError, LearningError) as exc:
                self.reasons[self.previous] = (
                    exc.code if isinstance(exc, LearningError) else "learning_unavailable"
                )
            try:
                await asyncio.wait_for(self.wake.wait(), self.poll_seconds)
            except TimeoutError:
                pass
            self.wake.clear()

    async def _scope(self, project):
        pin = await self.gateway.verify_runtime_model()
        if not pin or self.gateway.uses_injected_transport:
            return None, "verified_local_model_required"
        resources = self.gateway.resources
        summary = resources.describe()
        hardware = host.hardware_scope(resources)
        if not hardware or not hardware["device_digest"]:
            return None, "hardware_identity_required"
        measured = summary["hardware"]
        if (
            summary["health"] != "normal"
            or summary["parallelism"] < 1
            or measured["power"] == "battery"
            or summary["active"]
            or summary["queued"]
            or not measured["ram_available_mib"]
        ):
            return None, "resource_pressure"
        try:
            if os.getloadavg()[0] > hardware["cpu_cores"] * 0.60:
                return None, "host_busy"
        except (OSError, AttributeError):
            pass
        revision = await asyncio.to_thread(host.clean_revision, self.root)
        if not revision or revision != self.policies.startup_revision:
            return None, "clean_revision_required"
        model, context = pin
        with self.gateway.pin_runtime_model(model):
            # Reuse the serving manager's fit and memory checks before charging a trial.
            budget = RunBudget(max_tokens=self.limits.max_tokens, timeout_seconds=protocol.SECONDS)
            if not self.gateway.local_route_available("evaluation", None, 64, 1, budget):
                return None, "resource_pressure"
        digest = await asyncio.to_thread(host.model_digest, self.gateway, model)
        if not digest:
            return None, "model_identity_required"
        seconds = self.limits.timeout_seconds
        if (
            int(seconds) != seconds
            or not 5 <= seconds <= 900
            or not 1 <= self.limits.max_tokens <= 96000
            or not 512 <= context <= 2_000_000
        ):
            return None, "unsupported_limits"
        scope = research.scope(
            revision,
            hardware,
            summary["profile_label"] or "local",
            {"name": model, "digest": digest},
            repair_image=await artifacts.repair_image(self.broker, project) if self.broker else None,
        )
        scope["limits"].update(
            tokens=self.limits.max_tokens,
            seconds=int(seconds),
            context_tokens=context,
            unit_seconds=min(int(seconds), protocol.SECONDS),
        )
        return scope, None

    async def tick(self):
        project = await asyncio.to_thread(self.state.next_project, self.previous)
        if not project:
            return
        self.previous = project
        if not self.capacity.idle(self.quiet_seconds):
            self.reasons[project] = "foreground"
            return
        settings = await asyncio.to_thread(self.state.settings, project)
        if settings["reserved_tokens"] + self.limits.max_tokens > settings["daily_tokens"]:
            self.reasons[project] = "daily_budget"
            return
        scope, reason = await self._scope(project)
        if scope is None:
            self.reasons[project] = reason
            return
        baseline = protocol.variant("dynamic", self.strategy)
        experiment, reason = await asyncio.to_thread(self.state.current, project, scope, baseline)
        if not experiment:
            self.reasons[project] = reason
            return
        async with self.capacity.background_slot(self.quiet_seconds) as available:
            if self.stopping:
                return
            if not available:
                self.reasons[project] = "foreground"
                return
            step = experiment.get("completed_steps", 0)
            reason = await asyncio.to_thread(self.state.reserve, experiment, step)
            if reason:
                self.reasons[project] = reason
                return
            self.active = project
            try:
                graded = await self._unit(experiment, step)
            finally:
                self.active = None
        await asyncio.to_thread(self.state.checkpoint, experiment, step, graded)
        self.reasons[project] = None

    async def _unit(self, exp, step):
        payload, (case_to_grade,) = protocol.batch(exp, step)
        (case,) = payload["cases"]
        limits = exp["plan"]["scope"]["limits"]
        with self.gateway.pin_runtime_model(exp["model"]):
            self.solver_task = asyncio.create_task(
                solver.solve(
                    PublicTask(**case),
                    self.gateway,
                    payload["strategy"],
                    exp["model"],
                    limits["tokens"],
                    limits["unit_seconds"],
                ),
                name="learning-model-unit",
            )
            try:
                result = await self.solver_task
            finally:
                self.solver_task = None
        # A provider switch, checkout change or restart cannot produce an eligible receipt.
        if (
            await self.gateway.verify_runtime_model(exp["model"]) != (exp["model"], limits["context_tokens"])
            or host.hardware_scope(self.gateway.resources) != exp["plan"]["scope"]["hardware"]
            or await asyncio.to_thread(host.model_digest, self.gateway, exp["model"]) != exp["model_digest"]
            or await asyncio.to_thread(host.clean_revision, self.root) != exp["revision"]
        ):
            raise LearningError("identity_changed")
        task = {
            "payload": payload,
            "selected_model": {"digest": exp["model_digest"]},
            "max_tokens": limits["tokens"],
            "timeout_seconds": limits["unit_seconds"],
        }
        receipt = {k: payload[k] for k in ("protocol", "experiment_id", "cohort_digest", "versions")}
        receipt.update(model_digest=exp["model_digest"], cases=[result])
        artifact_grader = None
        if case_to_grade.public.lane == "artifact" and result["status"] == "answered":
            observed = await artifacts.observe_repair(
                self.broker, exp["project"], exp, step, case_to_grade, result["answer"]
            )

            def artifact_grader(case, answer):
                if case.public != case_to_grade.public or answer != result["answer"]:
                    raise LearningError("conflict")
                return observed

        return await asyncio.to_thread(
            protocol.grade_batch, exp, step, task, receipt, artifact_grader=artifact_grader
        )

"""Approve a pinned strategy and resolve it for an explicitly scoped local conversation."""

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from backend.api_types import Input, Project
from lab.learning.host import clean_revision, hardware_scope, model_digest
from lab.learning.policies import AUTO_GRAPH_PATH, RuntimePolicies
from security.ingress import administrator, writer


router = APIRouter(
    prefix="/api/projects/{project}/learning/runtime-policies", dependencies=[Depends(administrator)]
)
PolicyID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class RuntimeProposal(Input):
    experiment_id: PolicyID
    scope: Annotated[dict, Field(max_length=8)]
    evidence: Annotated[dict, Field(max_length=14)]


class RuntimeReview(Input):
    review_digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


@router.get("")
def list_policies(request: Request, project: Project):
    return {"policies": request.app.state.learning.policies.list(project)}


@router.post("", status_code=201)
def stage(request: Request, project: Project, body: RuntimeProposal):
    return request.app.state.learning.policies.stage(project, **body.model_dump())


@router.post("/{policy_id}/{action}")
def review(
    request: Request,
    project: Project,
    policy_id: PolicyID,
    action: Literal["approve", "revoke", "rollback"],
    body: RuntimeReview,
):
    return request.app.state.learning.policies.review(project, policy_id, body.review_digest, action)


strategies = APIRouter(prefix="/api/projects/{project}/learning", dependencies=[Depends(writer)])


@strategies.get("/strategies")
def conversation_strategies(request: Request, project: Project,
                            path: Literal["conversation", "auto_deep_graph"] = "conversation"):
    request.app.state.store.conversations.project(project)
    # Operators choose a task family. The resolver checks the complete scope again at execution.
    policies = request.app.state.learning.policies.list(project)
    routes = {
        (row["scope"]["family"], row["scope"]["language"])
        for row in policies
        if row["state"] == "active"
        and row["scope"]["path"] == path
        and row["scope"]["default_strategy"] == request.app.state.learning.policies.default_strategy
    }
    return {"strategies": [{"family": family, "language": language} for family, language in sorted(routes)]}


class LocalRuntimePolicies(RuntimePolicies):
    def __init__(self, store, root, strategy):
        super().__init__(store, strategy)
        self.root = root
        self.startup_revision = clean_revision(root)

    async def select(self, project, route, runner, max_tokens, timeout_seconds, *, mode="dynamic"):
        path = AUTO_GRAPH_PATH if mode == "auto" else "conversation"
        if mode not in ("auto", "dynamic") or not await asyncio.to_thread(self.has_active, project, path, route):
            return None
        pin = await runner.gateway.verify_runtime_model()
        if not pin:
            return None
        # The study's preferred model need not match ordinary role routing.
        if mode == "auto" and not runner.gateway.runtime_model_fixed(pin[0]):
            return None
        return await asyncio.to_thread(
            self._resolve, project, route, runner, pin, max_tokens, timeout_seconds, path
        )

    def has_active(self, project, path, route):
        return any(
            row["state"] == "active" and row["scope"]["path"] == path
            and (row["scope"]["family"], row["scope"]["language"]) == route
            for row in self.list(project)
        )

    def _resolve(self, project, route, runner, pin, max_tokens, timeout_seconds, path):
        model, context = pin
        if self.startup_revision is None or clean_revision(self.root) != self.startup_revision:
            return None
        digest = model_digest(runner.gateway, model)
        hardware = hardware_scope(runner.gateway.resources)
        if not digest or not hardware:
            return None
        family, language = route
        return self.resolve(
            project,
            {
                "path": path,
                "family": family,
                "language": language,
                "context_tokens": context,
                "max_tokens": max_tokens,
                "timeout_seconds": timeout_seconds,
                "hardware": hardware,
                "model": model,
                "model_digest": digest,
                "revision": self.startup_revision,
            },
            runner.strategy,
        )

    def still_active(self, project, assignment, default):
        """Recheck the same approval after an asynchronous planning or execution step."""
        scope = {key: value for key, value in assignment["scope"].items() if key != "default_strategy"}
        return self.resolve(project, scope, default) == assignment

    def identity_current(self, gateway, assignment):
        scope = assignment["scope"]
        return (
            clean_revision(self.root) == scope["revision"]
            and hardware_scope(gateway.resources) == scope["hardware"]
            and model_digest(gateway, scope["model"]) == scope["model_digest"]
        )

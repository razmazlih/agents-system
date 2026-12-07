"""Administrator review of immutable, project-scoped diagnostic inputs."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from backend.api_types import Input, Project
from lab.learning.proposals import proposals, propose, review
from security.ingress import administrator

router = APIRouter(prefix="/api/projects/{project}/learning/cases", dependencies=[Depends(administrator)])
CaseID = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class Proposal(Input):
    descriptor: dict


@router.get("")
def list_cases(request: Request, project: Project):
    request.app.state.store.conversations.project(project)
    return {"proposals": proposals(request.app.state.store, project)}


@router.post("")
def propose_case(request: Request, project: Project, body: Proposal):
    request.app.state.store.conversations.project(project)
    return propose(request.app.state.store, project, body.descriptor, "admin")


@router.post("/{case_id}/{action}")
def review_case(
    request: Request, project: Project, case_id: CaseID, action: Literal["validate", "approve", "reject"]
):
    return review(request.app.state.store, project, case_id, action)

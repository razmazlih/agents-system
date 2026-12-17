from typing import Annotated, Literal
from pydantic import Field, StrictBool, model_validator

from backend.api_types import Input, Project
from orchestration.strength import STRENGTH_CAPS, Strength

Short = Annotated[str, Field(min_length=1, max_length=160)]
WorkerIDs = Annotated[list[Short], Field(min_length=1, max_length=STRENGTH_CAPS["strong"])]
Content = Annotated[str, Field(min_length=1, max_length=64000)]


class Job(Input):
    project: Project = "default"
    prompt: Annotated[str, Field(min_length=1, max_length=4000)]
    strength: Strength | None = None
    workers: WorkerIDs | None = None


class NoteEdit(Input):
    title: Short
    content: Content


class Note(NoteEdit):
    scope: Literal["private", "shared", "agent"] = "private"
    owner: Short = "user"
    kind: Literal["note", "document"] = "note"


class FilePath(Input):
    path: Annotated[str, Field(min_length=1, max_length=240)]


class FileWrite(FilePath):
    content: Content


class Decision(Input):
    approve: StrictBool


class Confirm(Input):
    confirm_id: Short


class Followup(Input):
    strength: Strength | None = None
    prompt: Annotated[str, Field(min_length=1, max_length=1800)]


ConversationTitle = Annotated[str, Field(min_length=1, max_length=100)]


class ProjectCreate(Input):
    id: Project
    title: ConversationTitle


class ProjectRename(Input):
    expected_title: ConversationTitle
    title: ConversationTitle


class ConversationCreate(Input):
    title: ConversationTitle
    request_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None = None


class ExcerptReply(Input):
    quote: Annotated[str, Field(min_length=1, max_length=4000)]
    comment: Annotated[str, Field(max_length=4000)]


def valid_runtime_route(mode, strength, replies, family, language):
    """Validate operator tags against the requested mode before any tool routing."""
    return ((mode, strength) in (("dynamic", "medium"), ("auto", "deep")) and not replies
            and type(family) is int and 1 <= family <= 10 and language in ("en", "he"))


class ConversationMessage(Input):
    request_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None = None
    # Existing receipts hash the serialized request, including field defaults.
    quick_start: StrictBool = Field(default=False, exclude_if=lambda enabled: not enabled)
    creation_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$",
                                    exclude_if=lambda value: value is None)
    project_revision: str | None = Field(default=None, pattern=r"^(empty|[a-f0-9]{32})$",
                                         exclude_if=lambda value: value is None)
    strength: Strength = "medium"
    prompt: Annotated[str, Field(max_length=4000)]
    replies: list[ExcerptReply] = Field(default_factory=list, max_length=8)
    mode: Literal["auto", "direct", "specialist", "multi_agent", "workflow", "dynamic", "engineering", "repository", "application", "skill"] = "auto"
    editable_paths: list[Annotated[str, Field(min_length=1, max_length=180)]] | None = Field(
        default=None, min_length=1, max_length=24)
    runtime_family: Annotated[int, Field(strict=True, ge=1, le=10)] | None = None
    runtime_language: Literal["he", "en"] | None = None

    @model_validator(mode="after")
    def check_runtime_route(self):
        if (self.runtime_family is not None or self.runtime_language is not None) and not valid_runtime_route(
            self.mode, self.strength, self.replies, self.runtime_family, self.runtime_language
        ):
            raise ValueError("Runtime labels require Dynamic/Medium or Auto/Deep without quotes")
        return self

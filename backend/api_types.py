"""Shared request types for the local Relay API."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from memory.scope import PROJECT_ID


Project = Annotated[str, Field(pattern="^" + PROJECT_ID.pattern + "$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")

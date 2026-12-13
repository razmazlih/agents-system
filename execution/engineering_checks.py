"""Engineering verification identities and typed command-line behavior checks."""

import json
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .protocol import ExecutionError, Strict, digest, validate_tree_paths


def verification_digest(project, request, replays):
    """Bind the exact edits, scope, behavioral checks and ordered inherited checks."""
    return digest(json.dumps([project, request, replays], sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, allow_nan=False).encode())


_Text = Annotated[str, Field(max_length=512)]
_SUFFIXES = {"python": (".py",), "node": (".js", ".cjs", ".mjs")}


class CliCheck(Strict):
    runtime: Literal["python", "node"]
    entry: Annotated[str, Field(min_length=1, max_length=180)]
    fixtures: dict[str, _Text] = Field(default_factory=dict, max_length=8)
    outputs: dict[str, _Text] = Field(default_factory=dict, max_length=8)
    stdout_contains: Annotated[str, Field(min_length=1, max_length=160)] | None = None

    @model_validator(mode="after")
    def valid_case(self):
        paths = [*self.fixtures, *self.outputs, self.entry]
        try:
            validate_tree_paths(paths)
            for value in [*self.fixtures.values(), *self.outputs.values(), self.stdout_contains or ""]:
                value.encode("utf-8")
                if "\0" in value:
                    raise ValueError("CLI verification requires text fixtures and assertions")
        except (ExecutionError, UnicodeError) as error:
            raise ValueError("Invalid project path or text in CLI verification") from error
        if (len(set(paths)) != len(paths) or not self.entry.endswith(_SUFFIXES[self.runtime])
                or not self.outputs and not (self.stdout_contains or "").strip()):
            raise ValueError("Use a matching CLI source entry and at least one output assertion")
        return self

    def stage(self, files):
        if self.entry not in files:
            raise ExecutionError("cli_entry_missing", "The CLI entry is missing from the candidate")
        if set(files) & (self.fixtures.keys() | self.outputs.keys()):
            raise ExecutionError("cli_fixture_conflict", "CLI test fixtures and outputs must be separate from source files")
        fixture = {path: text.encode("utf-8") for path, text in self.fixtures.items()}
        validate_tree_paths([*files, *fixture, *self.outputs])
        return {**files, **fixture}

    def evaluate(self, result):
        paths = {path: result.artifacts.get(path) == expected.encode("utf-8")
                 for path, expected in self.outputs.items()}
        stdout = None if self.stdout_contains is None else self.stdout_contains in result.stdout
        return {"passed": result.exit_code == 0 and stdout is not False and all(paths.values()),
                "files": paths, "stdout": stdout}

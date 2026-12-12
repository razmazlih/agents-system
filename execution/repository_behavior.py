"""Compile bounded behavior examples into disposable, literal-only Python checks."""

import json
import re
from typing import Annotated

from pydantic import Field, JsonValue, model_validator

from .protocol import ExecutionError, Strict
from .repository_edits import validate_added_python_test, visible_sources


class BehaviorExample(Strict):
    arguments: list[JsonValue] = Field(max_length=8)
    expected: JsonValue

    @model_validator(mode="after")
    def bounded_example(self):
        try:
            size = len(json.dumps([self.arguments, self.expected], allow_nan=False).encode())
        except (ValueError, RecursionError):
            raise ValueError("Behavior examples require finite literal data") from None
        if size > 1024:
            raise ValueError("Behavior example exceeds its size limit")
        return self


class PythonBehaviorCheck(Strict):
    path: Annotated[str, Field(min_length=1, max_length=180)]
    function: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,79}$")]
    examples: list[BehaviorExample] = Field(min_length=2, max_length=6)

    @model_validator(mode="after")
    def independent_inputs(self):
        inputs = {json.dumps(example.arguments, sort_keys=True) for example in self.examples}
        if len(inputs) != len(self.examples):
            raise ValueError("Use distinct behavior inputs")
        return self


def behavior_snapshots(check, original, candidate, edited_paths):
    """Build identical trusted tests for the old and candidate source snapshots."""
    parts = check.path.removesuffix(".py").split("/")
    if (check.path not in edited_paths or check.path not in original or not check.path.endswith(".py")
            or not all(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", part) for part in parts)):
        raise ExecutionError("scope_denied", "Behavior checks must target an edited public Python module")
    module = ".".join(parts)
    lines = ["import unittest", f"from {module} import {check.function}", "",
             "class RepositoryBehavior(unittest.TestCase):"]
    for number, example in enumerate(check.examples):
        arguments = ", ".join(repr(value) for value in example.arguments)
        lines.extend([f"    def test_example_{number}(self):",
                      f"        self.assertEqual({check.function}({arguments}), {example.expected!r})"])
    test = ("\n".join(lines) + "\n").encode()
    validate_added_python_test(test, candidate)
    path = "test_relay_behavior_probe.py"
    return ({**visible_sources(original), path: test}, {**visible_sources(candidate), path: test})

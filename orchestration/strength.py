"""Operator-selected reasoning guidance and delegated-agent ceilings."""

from typing import Literal

Strength = Literal["instant", "weak", "medium", "deep", "strong"]
STRENGTH_CAPS: dict[Strength, int] = {"instant": 1, "weak": 1, "medium": 2, "deep": 3, "strong": 4}

DEPTH_GUIDANCE = {
    "instant": "Give the most useful complete answer directly.",
    "weak": "Focus on the main conclusion and the reasoning necessary to support it.",
    "medium": "Resolve relevant assumptions and explain the main reasons for the conclusion.",
    "deep": "Test important assumptions and explain the trade-offs or edge cases that affect the conclusion.",
    "strong": "Cross-check the conclusion against plausible alternatives and counterexamples. Resolve conflicts "
              "in the evidence and state any uncertainty that could change the result.",
}

"""Compile behavior checks for a simple counter with increment and reset."""

import re


_COUNTER_REQUEST = re.compile(
    r"\s*(?:build|make|create)\s+(?:a|an)\s+(?:simple\s+)?(?:interactive\s+)?"
    r"(?:[a-z]+[ -])?counter\s+with\s+(?P<increment>increase|increment|add one)\s+and\s+"
    r"(?P<reset>reset|reset to zero)\s+buttons?[.!]?\s*"
    r"(?:(?:start|begin)\s+at\s+(?:zero|0)[.!]?)?\s*",
    re.I,
)


def simple_counter_plan(goal):
    match = _COUNTER_REQUEST.fullmatch(goal)
    if not match:
        return None
    actions = [["expect_text_exact", "#count", "0"]]
    for control, value in (("increment", "1"), ("increment", "2"), ("reset", "0"), ("increment", "1")):
        actions.extend([
            ["expect_text_exact", "#" + control, match[control]],
            ["click_expect_change", "#" + control, "#count", value],
        ])
    return {
        "design": (
            f"Show a counter starting at zero. Clicking {match['increment']} adds one. "
            f"Clicking {match['reset']} sets the count to zero. The two buttons require no input fields."
        ),
        "browser": {"actions": actions},
    }

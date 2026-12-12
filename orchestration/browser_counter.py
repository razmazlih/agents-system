"""Compile behavior checks for a simple counter with increment and reset."""

import re


_COUNTER_REQUEST = re.compile(
    r"\s*(?:build|make|create)\s+(?:a|an)\s+(?:simple\s+)?(?:interactive\s+)?"
    r"(?:[a-z]+[ -])?counter\s+with\s+(?P<increment>increase|increment|add one)\s+and\s+"
    r"(?P<reset>reset|reset to zero)\s+buttons?[.!]?\s*"
    r"(?:(?:start|begin)\s+at\s+(?:zero|0)[.!]?)?\s*",
    re.I,
)
_ZERO_DISPLAY = re.compile(
    r"\bstart\s+(?:with|at)\s+0\s+(?:[a-z]+\s+){0,4}in\s+(#[\w-]+)"
    r"\s*\((?:just the number|number only)\)", re.I,
)
_COUNT_CONTROL = re.compile(
    r"(#[\w-]+)\s+(adds? one|removes? one without going below zero|resets? it(?: to zero)?)"
    r"(?=\s*[,.;!?]|\s*$)", re.I,
)


def explicit_counter_plan(goal, controls):
    """Compile checks for a zero-start counter whose controls are all explicitly defined."""
    display = _ZERO_DISPLAY.search(goal)
    if not display or not 2 <= len(controls) <= 3:
        return None
    operations = {}
    for selector, rule in _COUNT_CONTROL.findall(goal):
        kind = rule.split()[0].lower().rstrip("s")
        if kind in operations:
            return None
        operations[kind] = selector
    if set(operations.values()) != set(controls) or "add" not in operations or display[1] in controls:
        return None
    result = display[1]
    add = operations["add"]
    remove = operations.get("remove")
    reset = operations.get("reset")
    actions = [["expect_text_exact", result, "0"]]
    if remove:
        actions.extend([["click", remove], ["expect_text_exact", result, "0"]])
    actions.append(["click_expect_change", add, result, "1"])
    if remove:
        actions.append(["click_expect_change", remove, result, "0"])
    if reset:
        if remove:
            actions.append(["click_expect_change", add, result, "1"])
        actions.append(["click_expect_change", reset, result, "0"])
    return {"design": "Implement the declared integer counter and exercise every control.",
            "browser": {"actions": actions}}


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

"""Bind generated text-display assertions to the value actually submitted."""

import re
from itertools import combinations


_NAME_ECHO = re.compile(
    r"\b(?:enter|type|submit)\s+(?:a|the|your)\s+name\s*(?:,\s*)?(?:and\s+)?"
    r"(?:display|show|render)\s+(?:it|(?:the\s+)?(?:entered\s+)?name)\b",
    re.I,
)
_NAME = re.compile(r"[A-Z][a-z]+(?:[ '-][A-Z][a-z]+){0,3}")
_FORMAT_REQUEST = re.compile(r"""['"`“”]|\b(?:upper\w*|lower\w*|format\w*|prefix|suffix|initials|reverse\w*)\b""", re.I)
_BOTH_INPUT_VALUES = re.compile(
    r"\b(?:display|show|render)\s+both\s+(?:entered\s+|input\s+|submitted\s+)?values\b",
    re.I,
)
_NAMED_INPUT_PAIR = re.compile(
    r"\b(?:enter|type|fill in)\s+(?:a|an|the|your)\s+(\w[\w -]*?)"
    r"\s+and\s+(?:a|an|the|your)\s+(\w[\w -]*?)\s*[,.;]",
    re.I,
)


def needs_both_input_values(goal):
    return bool(_BOTH_INPUT_VALUES.search(goal))


def permits_free_echo_format(goal):
    return needs_both_input_values(goal) and not (
        _FORMAT_REQUEST.search(goal)
        or re.search(r"\b(?:separat\w*|delimit\w*|exact\w*|order|followed by|before|after)\b", goal, re.I)
    )


def ground_shared_echo_result(goal, scenarios):
    """Replace a repeated result placeholder with the inputs it was meant to display."""
    if not permits_free_echo_format(goal) or len(scenarios) < 2:
        return scenarios
    first = scenarios[0]
    if first[4] or any(case[0:3] != first[0:3] or case[4] or len(case[3]) != 2 for case in scenarios):
        return scenarios
    if not first[2] or first[2].casefold() in goal.casefold():
        return scenarios
    if any(not value.strip() or value in first[2] for case in scenarios for value in case[3].values()):
        return scenarios
    return [(button, result, " / ".join(fields.values()), fields, also)
            for button, result, _, fields, also in scenarios]


def checks_both_input_values(goal, actions):
    """Require a submission to display two distinct values entered for that submission."""
    pair = _NAMED_INPUT_PAIR.search(goal)
    labels = tuple(label.casefold().split()[-1] for label in pair.groups()) if pair else ()

    def observes_labels(left, right):
        if not labels:
            return True
        left, right = left.casefold(), right.casefold()
        first, second = labels
        return (first in left and second in right) or (first in right and second in left)

    def observes_submission():
        return any(
            observes_labels(left_field, right_field)
            and left not in right and right not in left
            and any(left in output for output in outputs)
            and any(right in output for output in outputs)
            for (left_field, left), (right_field, right) in combinations(fields.items(), 2)
            if left and right
        )

    fields = {}
    outputs = []
    for action in actions:
        kind = action["type"]
        if kind in {"fill", "click", "click_expect_change", "navigate"}:
            if observes_submission():
                return True
            if outputs or kind == "navigate":
                fields.clear()
                outputs.clear()
        if kind == "fill":
            fields[action["selector"]] = action["text"]
        elif kind in {"click", "click_expect_change"}:
            outputs.extend(action.get("text_parts") or [action.get("text") or ""])
        elif outputs and kind in {"expect_text", "expect_text_exact"}:
            outputs.append(action["text"])
    return observes_submission()


def ground_name_echo_actions(goal, actions):
    if not _NAME_ECHO.search(goal) or _FORMAT_REQUEST.search(goal):
        return actions
    fills = {}
    cases = []
    for index, action in enumerate(actions):
        kind = action["type"]
        if kind == "fill":
            fills[action["selector"]] = action["text"]
        elif kind in {"click", "click_expect_change", "navigate"}:
            if kind == "click_expect_change" and len(fills) == 1:
                (field, value), = fills.items()
                if _NAME.fullmatch(value) and _NAME.fullmatch(action["text"]):
                    cases.append((index, field, action["selector"], action["result_selector"], value))
            fills.clear()
    all_clicks = sum(action["type"] in {"click", "click_expect_change"} for action in actions)
    if (len(cases) < 2 or len(cases) != all_clicks or len({case[1:4] for case in cases}) != 1
            or len({case[4] for case in cases}) < 2
            or any(re.search(r"(?<!\w)" + re.escape(actions[index]["text"]) + r"(?!\w)", goal, re.I)
                   for index, *_ in cases)):
        return actions
    grounded = list(actions)
    for index, _, _, _, value in cases:
        grounded[index] = {**actions[index], "text": value}
    return grounded

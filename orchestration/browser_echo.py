"""Bind generated text-display assertions to the value actually submitted."""

import re


_NAME_ECHO = re.compile(
    r"\b(?:enter|type|submit)\s+(?:a|the|your)\s+name\s*(?:,\s*)?(?:and\s+)?"
    r"(?:display|show|render)\s+(?:it|(?:the\s+)?(?:entered\s+)?name)\b",
    re.I,
)
_NAME = re.compile(r"[A-Z][a-z]+(?:[ '-][A-Z][a-z]+){0,3}")
_FORMAT_REQUEST = re.compile(r"""['"`“”]|\b(?:upper\w*|lower\w*|format\w*|prefix|suffix|initials|reverse\w*)\b""", re.I)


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

"""Derive browser witnesses for explicitly requested text transformations."""

import re


_TEXT = re.compile(r"\b(?:text|characters|letters)\b", re.I)
_EXTRA_BEHAVIOR = re.compile(
    r"\b(?:words? in reverse|palindrome|clipboard|copy|trim|count|persist\w*|history|download|upload|"
    r"replace|remove|filter|sort|toggle|reset|clear|live|as (?:I|you) type)\b", re.I,
)
_TRANSFORMS = (
    (re.compile(r"\b(?:reverse (?:each |the )?(?:characters|text)|characters in reverse order)\b", re.I),
     lambda value: value[::-1]),
    (re.compile(r"\b(?:uppercase|upper case)\b", re.I), str.upper),
    (re.compile(r"\b(?:lowercase|lower case)\b", re.I), str.lower),
)


def explicit_text_transform_plan(goal, labels):
    if not _TEXT.search(goal) or _EXTRA_BEHAVIOR.search(goal) or len(labels) != 1:
        return None
    operations = [operation for pattern, operation in _TRANSFORMS if pattern.search(goal)]
    if len(operations) != 1:
        return None
    operation, = operations
    label, = labels
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
    button = "#" + (slug if slug and slug[0].isalpha() and slug not in {"text", "result"} else "transform")
    actions = []
    for value in ("Moon 42!", "Blue-cat?"):
        actions.extend([
            ["fill", "#text", value], ["expect_text_exact", button, label],
            ["click_expect_change", button, "#result", operation(value)],
        ])
    return {"design": "Transform the entered text and display the result.", "browser": {"actions": actions}}

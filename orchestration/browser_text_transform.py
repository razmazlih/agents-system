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


def explicit_line_deduplication_plan(goal, labels):
    """Ground browser witnesses for explicitly scoped stable line deduplication."""
    requirements = (
        r"\b(?:pasted column|line[- ]separated (?:input|values|entries))\b",
        r"\b(?:remove|skip|discard) blank lines\b",
        r"\b(?:repeated|duplicate) \w+\b",
        r"\bkeep(?:ing)? the first occurrence\b",
        r"\boriginal order\b",
        r"\bone per line and (?:the )?count\b",
        r"\b(?:textarea|text area)\b",
    )
    if len(labels) != 1 or not all(re.search(pattern, goal, re.I) for pattern in requirements):
        return None
    trim = re.search(r"\b([A-Z][\w -]{0,25}?) controls whether (?:outside|surrounding|leading and trailing) spaces are removed\b", goal)
    fold = re.search(r"\b([A-Z][\w -]{0,25}?) controls whether differently cased \w+ count as (?:repeats|duplicates)\b", goal)
    if (not trim or not fold or trim[1] == fold[1]
            or re.search(r"\b(?:sort|reorder|export|upload|reverse|persist|history|casefolding)\b", goal, re.I)):
        return None
    declaration = re.search(r"\b" + re.escape(trim[1]) + r"\s+(?:and|,)\s+"
                            + re.escape(fold[1]) + r"\s+checkboxes\b", goal)
    if not declaration:
        return None

    source = "Rose\n  Sage  \nSage\nsage\n\n \nLime\nLime"
    label, = labels
    actions = [["fill", "#entries", source]]
    for strip, ignore_case in ((False, False), (True, False), (True, True)):
        values = (line.strip() if strip else line for line in source.splitlines() if line.strip())
        seen = set()
        result = []
        for value in values:
            key = value.lower() if ignore_case else value
            if key not in seen:
                seen.add(key)
                result.append(value)
        actions.extend([
            ["set_checked", "#trim", strip], ["set_checked", "#ignore-case", ignore_case],
            ["expect_text_exact", "#process", label],
            ["click_expect_change", "#process", "#count", str(len(result))],
            ["expect_text_exact", "#result", "\n".join(result)],
        ])
    actions.extend([["fill", "#entries", ""], ["click_expect_change", "#process", "#count", "0"],
                    ["expect_text_exact", "#result", ""]])
    return {
        "design": (
            f"Process lines from textarea #entries using checkbox #trim labeled {trim[1]} and checkbox "
            f"#ignore-case labeled {fold[1]}. Remove blank lines and stable duplicates. Keep whitespace "
            "when trimming is off. Treat whitespace-only input lines as blank in both modes. Show full output as literal whitespace-preserving text in a pre element "
            "#result. Give #count a visible descriptive label next to its integer value."
        ),
        "browser": {"actions": actions},
    }

"""Repair a generated submit handler that also rendered during input."""

import re


_ID = re.compile(r"#[A-Za-z][A-Za-z0-9_-]{0,63}")
_IDENTIFIER = r"[A-Za-z_$][\w$]*"
_CLICK = re.compile(r"\b(?:click|press|tap)\b|לחץ|לחצו", re.I)
_LIVE = re.compile(
    r"\b(?:live|instant(?:ly)?|real[- ]time|automatically|while\s+typing|as\s+(?:you|users?)\s+(?:type|enter|change))\b"
    r"|בזמן אמת|אוטומטי|תוך כדי הקלדה",
    re.I,
)


def defer_generated_input_updates(script, transition, goal):
    """Keep the observed click handler and remove its direct input registrations."""
    action = transition["action"]
    fills = transition["preceding_fills"]
    control = action["selector"]
    expected = action["text"]
    selectors = {control, *(fill["selector"] for fill in fills)}
    if (transition.get("failure_reason") != "text_unchanged" or transition.get("observed_text") != expected
            or not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", expected)
            or not _CLICK.search(goal) or _LIVE.search(goal)
            or len(selectors) < 2 or not all(_ID.fullmatch(selector) for selector in selectors)):
        return None

    bindings = {}
    for selector in selectors:
        name = re.escape(selector[1:])
        matches = re.findall(
            rf"""\b(?:const|let|var)\s+({_IDENTIFIER})\s*=\s*document\.
            (?:getElementById\(\s*['"]{name}['"]\s*\)|querySelector\(\s*['"]\#{name}['"]\s*\))""",
            script, re.X,
        )
        if len(matches) != 1:
            return None
        bindings[selector] = matches[0]
    if len(set(bindings.values())) != len(bindings):
        return None

    click = re.escape(bindings.pop(control))
    handles = re.findall(
        rf"""^[ \t]*{click}\.addEventListener\(\s*['"]click['"]\s*,\s*({_IDENTIFIER})\s*\)[ \t]*;?[ \t]*$""",
        script, re.M,
    )
    if len(handles) != 1:
        return None

    handler = re.escape(handles[0])
    fields = "|".join(re.escape(variable) for variable in bindings.values())
    pattern = (
        rf"""^[ \t]*(?:{fields})\.addEventListener\(\s*['"](?:input|change)['"]\s*,\s*"""
        rf"""{handler}\s*\)[ \t]*;?[ \t]*(?:\r?\n|$)"""
    )
    updated, removed = re.subn(pattern, "", script, flags=re.M)
    return updated if removed else None

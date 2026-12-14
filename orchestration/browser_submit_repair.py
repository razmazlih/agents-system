"""Repair generated results that appeared before the observed submission."""

import re


_ID = re.compile(r"#[A-Za-z][A-Za-z0-9_-]{0,63}")
_IDENTIFIER = r"[A-Za-z_$][\w$]*"
_CLICK = re.compile(r"\b(?:click|press|tap)\b|לחץ|לחצו|לחיצה", re.I)
_LIVE = re.compile(
    r"\b(?:live|instant(?:ly)?|real[- ]time|automatically|while\s+typing|as\s+(?:you|users?)\s+(?:type|enter|change))\b"
    r"|בזמן אמת|אוטומטי|תוך כדי הקלדה",
    re.I,
)
_INITIAL = re.compile(
    r"\b(?:initial\w*|default\w*|starts?|starting|on load|before|at first|counter|running total)\b"
    r"|בתחילה|התחלתי|ברירת מחדל|בטעינה|מראש|לפני|מתחיל|מונה|מצטבר", re.I,
)


def defer_generated_result(markup, script, transition, actions, goal):
    """Remove a generated placeholder only when a linked submit handler writes that output."""
    action = transition["action"]
    result = action["result_selector"]
    if (_INITIAL.search(goal) or _LIVE.search(goal) or not _ID.fullmatch(result) or not _ID.fullmatch(action["selector"])
            or not transition.get("preceding_fills") or transition.get("failure_reason") != "text_unchanged"
            or transition.get("observed_text") != action["text"]
            or not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", transition.get("observed_text") or "")
            or action not in actions or any(a.get("selector") == result or a.get("result_selector") == result
                                             for a in actions[:actions.index(action)])):
        return None
    name = re.escape(result[1:])
    binding = re.search(rf"""\b(?:const|let|var)\s+({_IDENTIFIER})\s*=\s*document\.getElementById\(\s*['"]{name}['"]\s*\)""", script)
    control = re.escape(action["selector"][1:])
    lookup = rf"""document\.getElementById\(\s*['"]{control}['"]\s*\)"""
    button = re.search(rf"\b(?:const|let|var)\s+({_IDENTIFIER})\s*=\s*{lookup}", script)
    target = rf"\b{re.escape(button[1])}" if button else lookup
    handler = re.search(rf"""{target}\.(?:addEventListener\(\s*["']click["']\s*,|onclick\s*=)""", script)
    if not binding or not handler:
        return None
    # Stay within the first block of the registered handler. Do not
    # attribute a write in some other listener to this button.
    callback = script[handler.end():]
    inline = re.match(r"\s*(?:function\s*\(\s*\)|\(\s*\)\s*=>)\s*\{", callback)
    if inline:
        body = callback[inline.end():]
    elif named := re.match(rf"\s*({_IDENTIFIER})\s*[);]", callback):
        declaration = rf"^[ \t]*function\s+{re.escape(named[1])}\s*\(\s*\)\s*\{{"
        definitions = list(re.finditer(declaration, script, re.M))
        if len(definitions) != 1:
            return None
        body = script[definitions[0].end():]
    else:
        return None
    prefix = body.partition("}")[0]
    writer = re.search(rf"\b{re.escape(binding[1])}\.textContent\s*=(?!=)", prefix)
    if not writer or re.search(r"""[\x60'"/]|=>|\bfunction\b""", prefix[:writer.start()]):
        return None
    # Preserve the element, bindings, surrounding text and every frozen check.
    pattern = rf"""<(output|span|div|p)\b[^<>]*?\s+id\s*=\s*['"]{name}['"][^<>]*>([^<>]+)</\1\s*>"""
    matches = list(re.finditer(pattern, markup))
    if len(matches) != 1 or matches[0][2].strip() != transition["observed_text"]:
        return None
    start, end = matches[0].span(2)
    return markup[:start] + markup[end:]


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
    # A generated page may inline the same short callback twice. Only
    # consider identical, parameterless blocks without nested syntax.
    handler = rf"(?:{_IDENTIFIER}|\(\s*\)\s*=>\s*\{{[^{{}}'\x22\x60/\\]{{1,512}}\}})"
    handles = re.findall(
        rf"""^[ \t]*{click}\.addEventListener\(\s*['"]click['"]\s*,\s*({handler})\s*\)[ \t]*;?[ \t]*$""",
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

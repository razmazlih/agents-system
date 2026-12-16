"""Recognize explicit interaction with Relay's scoped local index.html."""

import re

from orchestration.delivery_intent import (
    _BUILD_DIRECTIVE, _directive, delivery_intent, likely_delivery_request, requested_source_inventory,
)


_REF = r"""(?:the\s+)?(`?#[A-Za-z_][A-Za-z0-9_-]{0,79}`?|"[^"\r\n]{1,120}"|“[^”\r\n]{1,120}”|'[^'\r\n]{1,120}'|‘[^’\r\n]{1,120}’)(?![\w-])"""
_FIELD = rf"{_REF}(?:\s+field)?"
_MISSING_SCOPE = re.compile(
    r"(?:(?:please|can you|could you|בבקשה|אנא)\s*,?\s*)?"
    r"(?:(?:on|in) (?:this|the) (?:page|form)[\s,:.]+|ב(?:דף|עמוד|טופס)(?: הזה)?[\s,:.]+)?", re.I,
)
_LITERAL = r'("[^"\r\n]{0,160}"|“[^”\r\n]{0,160}”|‘[^’\r\n]{0,160}’|\x27[^\x27\r\n]{0,160}\x27|`[^`\r\n]{0,160}`|[-+]?\d+(?:\.\d+)?(?!\w|\.\d))'
_PAGE = re.compile(
    r"(?:(?<![\w./:-])|(?<=[בל]-)|(?<=[בל]־))index\.html(?![\w/:-])|\b(?:local|imported|preview) (?:page|file)\b"
    r"|(?:ה|[בל])(?:דף|עמוד|קובץ) (?:המקומי|המיובא)|(?:התצוגה|בתצוגה) המקדימה",
    re.I,
)
_DISCUSS = re.compile(
    r"^(?:how\b|why\b|what (?:if|would|happens)\b|explain\b|describe\b|summari[sz]e\b|show (?:me )?how\b"
    r"|(?:איך|כיצד|למה|מדוע|הסבר|הסבירי|תסביר|תסבירי|תאר|תארי|סכם|סכמי|מה יקרה)\b)",
    re.I,
)
_NO_ACTION = re.compile(
    r"\b(?:don['’]t|do not|never)\s+(?:click|press|interact|run|act)\b"
    r"|\b(?:without (?:clicking|pressing|interacting)|explanation only)\b"
    r"|(?:אל|בלי|ללא) (?:תלחץ|תלחצי|לחיצה|ללחוץ|ביצוע|תבצע|תבצעי)|הסבר בלבד",
    re.I,
)
_CLICK_REQUEST = re.compile(r"\b(?:click|press|לחץ|לחצי|תלחץ|תלחצי|ללחוץ)\b", re.I)
_FILL = re.compile(
    rf"\b(?:(?:set|change|update)\s+{_FIELD}\s+to\s+{_LITERAL}"
    rf"|(?:fill|enter)\s+{_FIELD}\s+with\s+{_LITERAL}"
    rf"|(?:שנה|שני|תשנה|תשני|עדכן|עדכני|קבע|קבעי|מלא|מלאי)\s+(?:את\s+)?{_FIELD}\s+ל\s*[-־]?\s*{_LITERAL})",
    re.I,
)
_KEEP = re.compile(
    rf"\b(?:(?:leave|keep)\s+{_FIELD}\s+(?:unchanged|as is)"
    rf"|(?:do not change|don['’]t change|without changing)\s+{_FIELD}"
    rf"|(?:השאר|השאירי|תשאיר|תשאירי)\s+(?:את\s+)?{_FIELD}\s+(?:ללא שינוי|בלי שינוי|כפי שהוא|כמו שהוא)"
    rf"|(?:אל תשנה|אל תשני|בלי לשנות|ללא שינוי של)\s+(?:את\s+)?{_FIELD})",
    re.I,
)
_CLICK = re.compile(
    rf"\b(?:(?:click|press)\s+(?:(?:on|the|button)\s+){{0,3}}"
    rf"|(?:לחץ|לחצי|תלחץ|תלחצי|ללחוץ)\s+(?:על\s+)?(?:הכפתור\s+)?)"
    rf"{_REF}(?![\w-])"
    r"(?:\s+button)?(?:\s+(?:once|one time|פעם אחת))?(?!\s+(?:twice\b|\d+\s+times\b|פעמיים\b))",
    re.I,
)
_REPORT = re.compile(
    rf"\b(?:(?:report|read|return|tell me)\s+(?:me\s+)?(?:the\s+)?(?:number|numeric (?:result|value))"
    rf"(?:\s+(?:shown|displayed|appearing))?\s+(?:in|at|from)\s+{_REF}"
    rf"|ו?(?:דווח|דווחי|תדווח|תדווחי|החזר|החזירי|תגיד|תגידי|קרא|קראי)\s+"
    rf"(?:לי\s+)?(?:(?:על|את)\s+)?המספר\s+(?:(?:שמופיע|שהופיע|שמוצג|המוצג)\s+)?ב\s*[-־]?\s*{_REF})",
    re.I,
)
_EXPECT_LABEL = (
    r"\b(?:expect(?:ed)?|should\s+(?:show|display|be)|(?:התוצאה|המספר) (?:הצפוי|הצפויה)|"
    r"צפה|צפי|אמור(?:ה)? להיות)\b"
)
_EXPECTATION = re.compile(
    rf"{_EXPECT_LABEL}(?:\s+(?:result|value|number)|\s+{_REF})?"
    r"(?:\s+(?:is|to be))?\s*[:=]?\s*([-+]?\d+(?:\.\d+)?)(?!\w|[.,]\d)", re.I,
)
_SCOPE_PREFIX = re.compile(
    r"(?:(?:please|can you|could you|בבקשה|אנא)\s*,?\s*)?"
    r"(?:(?:(?:on|in|using|open)\s+)?(?:the\s+)?"
    r"(?:`?index\.html`?|(?:local|imported|preview) (?:page|file)(?:\s+`?index\.html`?)?)"
    r"|(?:[בל][-־]?)?`?index\.html`?|(?:[בל](?:דף|עמוד|קובץ) (?:המקומי|המיובא)|בתצוגה המקדימה))"
    r"[\s,:.]+(?:(?:and|then|ואז)\s+)?(?:(?:please|בבקשה|אנא)\s*,?\s*)?", re.I,
)
_JOIN = re.compile(r"[\s,.;]+(?:(?:and then|and|then|ואז|ולאחר מכן|לאחר מכן|ו)\s*)?", re.I)
_EXPECT_JOIN = re.compile(r"[\s,.;]+(?:(?:and\s+)?(?:i\s+)?|ו)?", re.I)
_TRAILING = re.compile(r"[\s.!?]*")


def ambiguous_source_brief(prompt):
    """Only a loose filename and a behavior, with no explicit page target or field operation."""
    text = prompt.strip()
    clauses = re.split(r"[.!?;](?=\s|$)\s*|\n\s*", text)
    if (len(text) > 4096 or _SCOPE_PREFIX.match(text) or _CLICK_REQUEST.search(clauses[0])
            or any(p.search(text) for p in (_FILL, _KEEP, _REPORT))):
        return False
    if first := _PAGE.search(clauses[0]):
        before = text[:first.start()]
        if (not _BUILD_DIRECTIVE.match(_directive(before)[0])
                or not likely_delivery_request(before, current_artifact=False)):
            return False
    for clause in clauses[1:]:
        # Splitting consumed the delimiter after a standalone page target.
        if (_SCOPE_PREFIX.match(clause + " ") or
                _PAGE.search(clause) and _CLICK_REQUEST.match(_directive(clause)[0])):
            return False
    pages = [match[0].casefold() for match in _PAGE.finditer(text)]
    return bool(pages) and all(page == "index.html" for page in pages)


def local_page_intent(prompt):
    """Return a supported action, an unresolved request, or no page-action intent."""
    text = prompt.strip()
    if text.startswith(('>', '"', "'", '“', '‘', '```', '~~~')):
        return None
    scope = _SCOPE_PREFIX.match(text)
    directive, _ = _directive(text[scope.end():] if scope else text)
    if (_DISCUSS.match(directive) or _NO_ACTION.search(text)
            or not _CLICK_REQUEST.search(text)):
        return None
    if scope is None and not _FILL.match(directive):
        intent = delivery_intent(text)
        # A click can describe requested behavior. A filename later in a
        # software brief does not identify a page to operate on.
        leading = re.split(r"[.!?;](?=\s|$)|\n", text, maxsplit=1)[0]
        if (intent.mode in {"engineering", "repository"} or intent.discussion or
                likely_delivery_request(text, current_artifact=False) and
                (not _PAGE.search(leading) or requested_source_inventory(text))):
            return None
    has_page = bool(_PAGE.search(text))
    if len(text) > 4096:
        return {} if has_page else None
    parts = [_single(pattern, text) for pattern in (_FILL, _KEEP, _CLICK, _REPORT)]
    if not all(parts) or any(first.start() >= second.start() for first, second in zip(parts, parts[1:])):
        return {} if has_page else None
    prefix = text[:parts[0].start()]
    authorized = _SCOPE_PREFIX.fullmatch(prefix)
    if (not authorized and not _MISSING_SCOPE.fullmatch(prefix)
            or any(not _JOIN.fullmatch(text[first.end():second.start()])
                   for first, second in zip(parts, parts[1:]))):
        return {} if has_page else None
    fill, keep, click, report = parts
    field, value = _captures(fill)
    fields = [_reference(ref) for ref in (field, *(_captures(match)[0] for match in (keep, click, report)))]
    if not all(fields) or len(set(fields)) != len(fields):
        return {}
    action = dict(zip(("selector", "unchanged_selector", "control_selector", "result_selector"), fields))
    action["text"] = value[1:-1] if value[0] in {'"', "'", "`", "“", "‘"} else value
    tail = text[report.end():]
    if not _TRAILING.fullmatch(tail):
        expected = _single(_EXPECTATION, tail)
        if (expected is None or not _EXPECT_JOIN.fullmatch(tail[:expected.start()])
                or not _TRAILING.fullmatch(tail[expected.end():])
                or expected[1] is not None and _reference(expected[1]) != action["result_selector"]):
            return {}
        action["expected"] = expected[2]
    if not authorized:
        return {"target_required": True}
    if re.search(r"\bpreview\b|תצוגה המקדימה", prefix, re.I):
        action["source"] = "preview"
    elif re.search(r"\bimported\b|המיובא", prefix, re.I):
        action["source"] = "import"
    return action


def _reference(raw):
    if raw[0] in {'"', "'", "“", "‘"}:
        label = " ".join(raw[1:-1].split())
        return f"label:{label}" if label else None
    return raw.strip("`")


def _single(pattern, text):
    matches = list(pattern.finditer(text))
    return matches[0] if len(matches) == 1 else None


def _captures(match):
    return tuple(value for value in match.groups() if value is not None)

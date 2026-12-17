"""Read one explicitly requested field from a current correction or an authorized lookup result."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from orchestration.exact_checks import ResponseFormat


@dataclass(frozen=True)
class BoundValue:
    value: str | None
    field: str
    origin: str
    source_ids: tuple[str, ...]


_TERM = r"[^\W_][\w־-]{0,31}"
_FIELD = rf"{_TERM}(?: {_TERM}){{0,7}}"
_VALUE = r"[\w\u0591-\u05C7־’'-]{1,100}"
_TAIL = re.compile(
    r"[.?!]\s+(?:(?:please )?(?:return|give|reply|answer|respond)(?: with)? (?:only |just )?"
    r"(?:(?:a|an|one|the|its) )?(?:(?:exact|current|updated) )?(?:name|identifier|id|number|integer|digit|time)"
    r"(?: alone| only)?(?: in HH:MM)?|(?:ענה|עני|החזר|השב|השיבי)(?: רק)? (?:את )?"
    r"(?:בשם|השם|שם|במזהה|המזהה|מזהה|ב?מספר(?: שלם)?|ב?ספרה|בשעה)(?: בלבד)?(?: בפורמט HH:MM)?)\.?$",
    re.I,
)
_LOOKUPS = (
    re.compile(rf"(?:search|check) (?:the )?(?:shared|project) notes for (?:the )?({_FIELD})", re.I),
    re.compile(rf"what is (?:the )?({_FIELD}) (?:in|according to) (?:the )?(?:shared|project) notes", re.I),
    re.compile(rf"(?:חפש|חפשי|בדוק|בדקי) (?:בהערות המשותפות|בהערות הפרויקט) את ({_FIELD})"),
)
_CORRECTION = re.compile(
    rf"(?:correction|תיקון):\s*(?:the )?(?P<field>{_FIELD})\s+(?:is|הוא|היא)\s+(?P<value>{_VALUE})"
    rf"\.\s*(?:what is (?:the )?|מהו |מהי |מה )(?P<asked>{_FIELD})", re.I,
)
_UNRESOLVED = frozenset("unknown missing pending none null not unavailable unassigned tbd unspecified חסר חסרה אינו אינה לא".split())
_NUMERIC = {"number", "integer", "digit"}


def _field_kind(field: str) -> str | None:
    terms = field.casefold().split()
    if terms[-1] in {"name", "filename"} or terms[0] == "שם":
        return "name"
    if terms[-1] in {"code", "label", "identifier", "id"} or terms[0] in {"מזהה", "קוד", "תווית"}:
        return "identifier"
    return None


def _request_body(goal: str, contract: ResponseFormat | None) -> str | None:
    if contract is None or contract.kind not in {"identifier", "name", "number", "integer", "digit", "time"}:
        return None
    goal = goal.strip()
    tail = _TAIL.search(goal)
    return goal[:tail.start()] if tail else None


def evidence_lookup_query(goal: str, contract: ResponseFormat | None) -> str | None:
    """Expose a search phrase only for a complete, explicit shared/project-note request."""
    body = _request_body(goal, contract)
    if body:
        for pattern in _LOOKUPS:
            match = pattern.fullmatch(body)
            if match and (contract.kind in _NUMERIC or contract.kind == "time" or _field_kind(match[1]) == contract.kind):
                return match[1]
    return None


def _canonical_value(value: str, contract: ResponseFormat) -> bool:
    # An actual assignment must contain the value already. Never extract it from surrounding prose.
    return value.casefold() not in _UNRESOLVED and contract.check(value) == (value, None)


def _current_correction(body: str, contract: ResponseFormat) -> BoundValue | None:
    match = _CORRECTION.fullmatch(body)
    if not match or _field_kind(match["field"]) != contract.kind or not _canonical_value(match["value"], contract):
        return None
    field, asked = match["field"].casefold(), match["asked"].casefold()
    if re.search(r"\b(?:old|former|previous|original|proposed|candidate|wrong|הקודם|הישן|המקורי|המוצע)\b", field):
        return None
    asked = re.sub(r"^(?:current|updated|corrected) | (?:העדכני|המעודכן|המתוקן)$", "", asked)
    generic = {"name", "השם"} if contract.kind == "name" else {"identifier", "id", "המזהה"}
    if asked != field and asked not in generic:
        return None
    return BoundValue(match["value"], match["field"], "current_user", ())


def bind_evidence_value(goal: str, contract: ResponseFormat | None, sources: Sequence[dict]) -> BoundValue | None:
    """Return a textual binding, never a claim that a note describes the outside world correctly."""
    body = _request_body(goal, contract)
    if not body:
        return None
    field = evidence_lookup_query(goal, contract)
    if not field:
        return _current_correction(body, contract)
    subject = re.compile(r"(?<![\w-])" + re.escape(field) + r"(?![\w-])", re.I)
    value_pattern = r"[+−0-9-][0-9.+/:Ee−-]{0,99}?" if contract.kind in _NUMERIC or contract.kind == "time" else _VALUE
    assignment = re.compile(
        rf"(?:the )?{re.escape(field)}(?:\s+(?:is|הוא|היא)\s+|\s*[:=]\s*)({value_pattern})\.?", re.I)
    values = {}
    ambiguous = False
    ids = []
    for source in sources:
        if (source.get("kind") not in {"note", "memory"} or source.get("simulated")
                or source.get("trust") in {"untrusted", "model_assumption"}):
            continue
        text, source_id = source.get("text"), source.get("id")
        if not isinstance(text, str) or not subject.search(text):
            continue
        # A truncated, quoted, conditional or conflicting mention cannot establish a unique value.
        match = assignment.fullmatch(text.strip())
        if (not match or source.get("truncated") or not isinstance(source_id, str) or not source_id.strip()
                or not _canonical_value(match[1], contract)):
            ambiguous = True
            continue
        value = match[1]
        key = value
        if contract.kind in _NUMERIC:
            # Bound rational conversion even when an untrusted exponent has many digits.
            exponent = re.search(r"[Ee]([+-]?[0-9]+)$", value)
            if exponent and abs(int(exponent[1])) > 128:
                ambiguous = True
                continue
            key = Fraction(value.replace("−", "-"))
        values.setdefault(key, value)
        if source_id not in ids:
            ids.append(source_id)
    if len(values) > 1:
        return BoundValue(None, field, "conflicting_evidence", tuple(ids))
    if ambiguous or not values:
        return None
    return BoundValue(next(iter(values.values())), field, "recorded_evidence", tuple(ids))

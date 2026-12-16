"""Deterministic evidence checks and abstaining model assessments."""

from __future__ import annotations

import re
from decimal import Decimal

from orchestration.arithmetic import parse
from orchestration.conversation_math import MathRequest
from orchestration.reports import InvalidReport
from orchestration.goals import read_object
from orchestration.exact_checks import arithmetic_result, has_prices, has_result, price_pair, literal_only_request, missing_literals, required_literals
from orchestration.finite_selection import selection_problem


_REFERENCE = re.compile(r"(?<![\w-])(?:https?://[^\s<>()]+|[A-Z][A-Z0-9]{0,15}[-‑]?[0-9]+(?:-[A-Z0-9]+)*)(?![\w-])")
_NUMBER = re.compile(
    r"(?<![\w.])([-−]?[0-9]+(?:\.[0-9]+)?)(\s*(?:%|percent|אחוז(?:ים)?))?(?!\w|\.\d)", re.I,
)
# Only line-initial list markers. Markdown headings and emphasis may wrap
# the marker. A heading containing a quantity or decimal remains a claim.
_ENUMERATOR = re.compile(r"^([ \t]*)(?:#{1,6}[ \t]+)?(?:\*\*|__)?\d{1,3}[.)](?:\*\*|__)?[ \t]+", re.M)


def anchors(text: str) -> set[str]:
    references = {match.rstrip(".,;:") for match in _REFERENCE.findall(text)}
    text = _REFERENCE.sub("", text)
    text = _ENUMERATOR.sub(r"\1", text)
    numbers = set()
    for number, percent in _NUMBER.findall(text):
        if len(number) <= 40:
            normalized = format(Decimal(number.replace("−", "-")), "f")
            if "." in normalized:
                normalized = normalized.rstrip("0").rstrip(".")
            numbers.add(f"{normalized}{'%' if percent else ''}")
    return references | numbers


def evidence_differences(goal: str, context: list[dict], sources: list[dict], answer: str) -> dict:
    # Preserve typed numeric claims (e.g. 15 and 15% are distinct), reference IDs and literal URLs.
    # A shared reference anchor is more robust than enforcing an irrelevant claim from one worker.
    worker_sets = [anchors(item["text"]) for item in sources if item["kind"] == "worker"]
    shared = set.intersection(*worker_sets) if worker_sets else set()
    support = anchors(goal) | set().union(*worker_sets)
    arithmetic = arithmetic_result(goal)
    if arithmetic is not None and has_result(answer, arithmetic, goal):
        support.update(anchors(str(arithmetic)))
    for item in (*context, *sources):
        # Prior model text may be the object of discussion. It cannot by itself
        # substantiate a number absent from the task and the current records.
        if item.get("role") == "assistant" or item.get("trust") in {"model_assumption", "untrusted"}:
            continue
        support.update(anchors(item.get("content", item.get("text", ""))))
    present = anchors(answer)
    return {"added": sorted(present - support)[:12], "omitted": sorted(shared - present)[:12]}


def model_criterion(criterion) -> bool:
    return criterion.id == "grounding" or criterion.id.startswith(("criterion-", "outcome-"))


def parse_assessment(raw: str | dict, criterion_ids: list[str]) -> dict[str, str]:
    data = raw if isinstance(raw, dict) else read_object(raw, 2_000)
    if set(data) != set(criterion_ids) or any(value not in ("pass", "fail", "unknown") for value in data.values()):
        raise InvalidReport("Invalid acceptance assessment")
    return data


def bound_value_verification(bound) -> dict:
    """Certify a scoped extraction, keeping source-backed values distinct from independent facts."""
    current = bound.origin == "current_user"
    conflict = bound.value is None
    return {"status": "passed" if current else "needs_review", "fallback": False,
            "basis": bound.origin,
            "criteria": [{"id": "bound-value", "status": "failed" if conflict else "passed", "method": "evidence_value",
                          "description": "Match the requested field to its explicit value.",
                          "detail": ("Retrieved records disagree on this field." if conflict else
                                     "Used the current user correction." if current else
                                     "Used the matching value in retrieved evidence."),
                          "source_ids": list(bound.source_ids)}]}


def verification(goal: str, answer: str, criteria, assessment: dict, differences: dict | None,
                 simulated: bool, fallback: bool, *, math_request: MathRequest | None = None) -> dict:
    evaluations = []
    for criterion in criteria:
        if not model_criterion(criterion):
            continue
        verdict = assessment.get(criterion.id, "unknown")
        detail = {"pass": "The model found no material issue in the supplied records.",
                  "fail": "A model review rejected the draft.",
                  "unknown": "This criterion still needs review."}[verdict]
        evaluations.append({"id": criterion.id, "description": criterion.description,
                            "status": "unverified", "detail": detail, "method": "model", "model_verdict": verdict})
    missing = missing_literals(goal, answer)
    for index, literal in enumerate(required_literals(goal), 1):
        present = literal not in missing
        evaluations.append({"id": f"literal-{index}", "description": f"Preserve exact text: {literal}",
                            "status": "passed" if present else "failed", "method": "exact_text",
                            "detail": "Exact text present." if present else "Exact text requirement failed."})
    arithmetic = arithmetic_result(goal)
    if arithmetic is not None:
        if math_request is None:
            present = has_result(answer, arithmetic, goal)
        else:
            # Only the deterministic renderer may attest a multi-line derivation.
            present = (math_request.calculation == parse(goal) and math_request.verified_steps()
                       and answer == math_request.message())
        evaluations.append({"id": "arithmetic", "description": "Check the result of the stated arithmetic expression.",
                            "status": "passed" if present else "failed", "method": "arithmetic",
                            "detail": "The exact rational result appears in the answer." if present else
                                      "The answer did not match the requested calculation."})
    prices = price_pair(goal)
    if prices is not None:
        present = has_prices(answer, prices)
        evaluations.append({"id": "arithmetic", "method": "arithmetic",
                            "description": "Check named prices against both the total and difference.",
                            "status": "passed" if present else "failed",
                            "detail": "Both named prices match." if present else
                                      "The named prices do not satisfy the requested total and difference."})
    finite_selection = (selection_problem(goal)
                        if any(criterion.id == "finite-selection" for criterion in criteria) else None)
    if finite_selection is not None:
        try:
            ok = finite_selection.accepts(read_object(answer, 5_000))
        except InvalidReport:
            ok = False
        evaluations.append({"id": "finite-selection", "method": "finite_selection",
                            "description": "Check feasibility and maximum total score.",
                            "status": "passed" if ok else "failed",
                            "detail": "Verified against the feasible subsets." if ok else "Selection failed exact verification."})
    if differences is not None:
        clean = not differences["added"] and not differences["omitted"]
        comparable = not clean or bool(anchors(answer))
        evaluations.append({"id": "synthesis-anchors", "description": "Check delegated numeric claims and references.",
                            "status": ("passed" if clean else "failed") if comparable else "unverified",
                            "method": "exact_anchors",
                            "detail": ("Compared numbers and references with the recorded text." if comparable
                                       else "No numbers or references were available for comparison."), **differences})
    if simulated:
        for item in evaluations:
            item["status"] = "unverified"
    # Model assessments and anchor overlap can pass while an answer misstates or omits a fact.
    independently_checked = (arithmetic is not None or prices is not None or literal_only_request(goal) or finite_selection is not None) and all(
        item["status"] == "passed" and item["method"] in {"exact_text", "arithmetic", "finite_selection"}
        for item in evaluations
    )
    status = "simulated" if simulated else "passed" if independently_checked and not fallback else "needs_review"
    return {"status": status, "criteria": evaluations, "fallback": fallback}

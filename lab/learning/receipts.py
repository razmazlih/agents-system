"""Independently scored learning trials with bounded measurements."""

import math

from lab.dynamic.cohort import GENERATOR_VERSION
from lab.dynamic.contract import DIMENSIONS
from lab.dynamic.grading import object_reply, structured_grade

from .cohorts import DIAGNOSTIC_VERSION
from .contracts import LearningError, bounded, matching

RECEIPT_PROTOCOL = 2
VERSIONS = {
    "receipt": RECEIPT_PROTOCOL,
    "generator": GENERATOR_VERSION,
    "cohort": DIAGNOSTIC_VERSION,
    "grader": "relay-learning-grader-v2",
    "strategy": 1,
}
MAX_ANSWER_BYTES = 4_000
EXECUTION_MODES = ("direct", "specialist", "multi_agent", "workflow", "dynamic")
OUTCOMES = ("answered", "budget", "timeout", "model_error")
ADAPTIVE_OUTCOMES = (*OUTCOMES, "environment_blocked", "capability_denied", "tool_error", "unknown")
_ADMISSIBLE_MODES = {
    "model": ("model",),
    "direct": ("direct",),
    "specialist": ("specialist", "direct"),
    "multi_agent": ("multi_agent", "specialist", "direct"),
    "workflow": ("workflow", "specialist", "direct"),
    "single_agent": ("dynamic", "specialist", "direct"),
    "dynamic": ("dynamic", "workflow", "specialist", "direct"),
    "auto": EXECUTION_MODES,
}
_BASE_FIELDS = {"id", "answer", "status", "tokens", "calls", "elapsed_ms", "mode"}
_GRADE_REASONS = ("checks_failed", "unexpected_claims", "invalid_output", "invalid_artifact_submission")
_ARTIFACT_STATUSES = ("passed", "failed", "invalid_submission", "unavailable", "timeout")


def valid_versions(value):
    """Python compares True and 1 equal; the wire contract distinguishes them."""
    return (
        type(value) is dict
        and value.keys() == VERSIONS.keys()
        and all(type(value[k]) is type(v) and value[k] == v for k, v in VERSIONS.items())
    )


def _usage(received, calls, tokens):
    usage = received["usage"]
    if type(usage) is not dict or usage.keys() != {"measured_tokens", "measured_calls", "uncertain_calls"}:
        raise LearningError("invalid_input")
    measured = bounded(usage["measured_calls"], 0, calls)
    uncertain = bounded(usage["uncertain_calls"], 0, calls - measured)
    known_tokens = bounded(usage["measured_tokens"], 0, tokens)
    complete = measured == calls
    if (
        (not measured and known_tokens)
        or (complete and tokens != known_tokens)
        or (received["status"] == "answered" and uncertain)
    ):
        raise LearningError("invalid_input")
    return {
        "measured_tokens": known_tokens,
        "measured_calls": measured,
        "uncertain_calls": uncertain,
        "token_usage_known": complete,
        "charged_tokens": tokens,
    }


def _diagnose(case, grade, answer):
    """Classify observable properties only. Criteria, model text and field names stay private."""
    if grade.passed:
        return "passed"
    if grade.reason == "checks_failed" and case.public.lane == "structured":
        parsed = object_reply(answer)
        if case.expected.keys() - parsed.keys():
            return "missing_fields"
        return "incorrect_values"
    return grade.reason if grade.reason in _GRADE_REASONS else "unknown"


def _artifact_receipt(case, evidence, grade):
    fields = {"status", "source_sha256", "image", "checks_total", "checks_passed"}
    if (
        type(evidence) is not dict
        or evidence.keys() != fields
        or evidence["status"] not in _ARTIFACT_STATUSES
        or (grade is None) != (evidence["status"] in ("unavailable", "timeout"))
        or grade is not None
        and grade.passed != (evidence["status"] == "passed")
    ):
        raise LearningError("invalid_input")
    count = bounded(evidence["checks_total"], len(case.rubric), len(case.rubric))
    bounded(evidence["checks_passed"], 0, count)
    if evidence["image"] is not None:
        matching(evidence["image"], r"sha256:[a-f0-9]{64}")
    if evidence["source_sha256"] is not None:
        matching(evidence["source_sha256"], r"[a-f0-9]{64}")
    return dict(evidence)


def score_case(case, received, strategy, *, protocol, max_tokens, max_seconds, artifact_grader=None):
    """Validate trial measurements; only the local evaluator can assign a pass or diagnosis."""
    if type(protocol) is not int or protocol != RECEIPT_PROTOCOL:
        raise LearningError("invalid_input")
    fields = _BASE_FIELDS | {"usage"}
    if (
        type(received) is not dict
        or received.keys() != fields
        or received["id"] != case.public.id
        or received["status"] not in ADAPTIVE_OUTCOMES
    ):
        raise LearningError("invalid_input")
    tokens = bounded(received["tokens"], 0, max_tokens)
    calls = bounded(received["calls"], 0, 24)
    elapsed = bounded(received["elapsed_ms"], 0, (max_seconds + 1) * 1000)
    usage = _usage(received, calls, tokens)
    grade = artifact = None
    outcome = received["status"]
    if outcome == "answered":
        answer = received["answer"]
        try:
            if type(answer) is not str or len(answer.encode()) > MAX_ANSWER_BYTES:
                raise LearningError("invalid_input")
        except UnicodeError:
            raise LearningError("invalid_input") from None
        modes = _ADMISSIBLE_MODES[strategy["mode"]]
        if not calls or not tokens or received["mode"] not in modes:
            raise LearningError("invalid_input")
        if case.public.lane == "artifact":
            if artifact_grader is None:
                raise LearningError("invalid_input")
            grade, artifact = artifact_grader(case, answer)
            artifact = _artifact_receipt(case, artifact, grade)
            if grade is None:
                outcome = "evaluator_" + artifact["status"]
        else:
            grade = structured_grade(case, answer)
    elif received["answer"] is not None or received["mode"] is not None:
        raise LearningError("invalid_input")

    dimensions = (
        {}
        if grade is None
        else {
            key: value
            for key, value in grade.dimensions.items()
            if key in DIMENSIONS and type(value) in (float, int) and math.isfinite(value) and 0 <= value <= 1
        }
    )
    row = {
        "id": case.public.id,
        "family": case.family.number,
        "passed": bool(grade and grade.passed),
        "security": dimensions.get("security", 0),
        "outcome": outcome,
        "tokens": tokens,
        "calls": calls,
        "elapsed_ms": elapsed,
        "mode": received["mode"],
    }
    row.update(
        reason=_diagnose(case, grade, received["answer"]) if grade else outcome,
        grader_reason=grade.reason if grade and grade.reason in _GRADE_REASONS else None,
        dimensions=dimensions,
        requested_mode=strategy["mode"],
        actual_mode=received["mode"],
        execution_ms=elapsed,
        lane=case.public.lane,
        difficulty=case.difficulty,
        language=case.public.language,
        **usage,
    )
    if artifact is not None:
        row["artifact"] = artifact
    return row

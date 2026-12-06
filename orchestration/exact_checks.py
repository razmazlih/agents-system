"""Narrow literal and arithmetic requirements expressed directly by the operator."""

from __future__ import annotations

import re
from fractions import Fraction
from operator import add, mul, sub, truediv


_LITERAL = re.compile(r'(?:include exactly|quote exactly|write exactly|כלול בדיוק|צטט בדיוק|כתוב בדיוק)\s*["“]([^"”\n]{1,100})["”]', re.I)
_EXPRESSION = r"([0-9]{1,9})\s*([+\-−*×/÷])\s*([0-9]{1,9})"
_ARITHMETIC = re.compile(
    rf"^\s*(?:calculate|compute|what is|חשב(?:י)?|כמה (?:זה|הם))\s+{_EXPRESSION}\s*[?.!]?\s*$", re.I,
)
_OPERATIONS = {"+": add, "-": sub, "−": sub, "*": mul, "×": mul, "/": truediv, "÷": truediv}
_RESULT = re.compile(r"[-−]?[0-9]{1,18}(?:\.[0-9]{1,18}|/[0-9]{1,18})?")
_ANSWER_PREFIX = re.compile(r"^(?:the (?:answer|result) is|(?:התוצאה|התשובה) היא)\s+", re.I)


def required_literals(goal: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_LITERAL.findall(goal)))[:5]


def literal_only_request(goal: str) -> bool:
    return _LITERAL.fullmatch(goal.strip().removesuffix(".")) is not None


def missing_literals(goal: str, answer: str) -> list[str]:
    if literal_only_request(goal) and goal.lstrip().casefold().startswith(("write exactly", "כתוב בדיוק")):
        return [literal for literal in required_literals(goal) if literal != answer]
    return [literal for literal in required_literals(goal) if literal not in answer]


def _operation(match):
    left, symbol, right = match.groups()
    return Fraction(left), _OPERATIONS[symbol], Fraction(right)


def arithmetic_result(goal: str) -> Fraction | None:
    match = _ARITHMETIC.fullmatch(goal)
    if match is None:
        return None
    left, operation, right = _operation(match)
    try:
        return operation(left, right)
    except ZeroDivisionError:
        return None


def _math_text(text: str) -> str:
    text = text.strip()
    for marker in ("**", "`"):
        if text.startswith(marker) and text.endswith(marker):
            return text[len(marker):-len(marker)].strip()
    return text


def has_result(answer: str, expected: Fraction, goal: str | None = None) -> bool:
    """Accept an asserted scalar or the requested equation, with exact rational equality."""
    text = _math_text(answer.strip().removesuffix("."))
    text = _ANSWER_PREFIX.sub("", text)
    if "=" in text:
        left, text = text.split("=", 1)
        expression = re.fullmatch(_EXPRESSION, _math_text(left))
        if not expression:
            return False
        operands = _operation(expression)
        if goal is not None:
            asked = _ARITHMETIC.fullmatch(goal)
            if not asked or operands != _operation(asked):
                return False
        left_value, operation, right_value = operands
        try:
            if operation(left_value, right_value) != expected:
                return False
        except ZeroDivisionError:
            return False
    scalar = _math_text(text)
    if not _RESULT.fullmatch(scalar):
        return False
    try:
        return Fraction(scalar.replace("−", "-")) == expected
    except ZeroDivisionError:
        return False

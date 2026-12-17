"""Bounded exact-arithmetic hints for a changed integer expression. No project code runs here."""

import ast
from fractions import Fraction
import operator
import re


ROUNDING_REVIEW = (
    " The arithmetic_contrast is an exact comparison for integer inputs to one changed expression, not a test "
    "or a requirement. First classify which result the request calls for at those inputs. Set rounding to "
    "final_result if fractional intermediate values must be retained, intermediate if the task requires a whole "
    "count before later operations, or unclear if neither is established or the inputs are not applicable. "
    "When final_result is required, the different as_written result is a counterexample. Reject it and report "
    "the input and both values. Intentional intermediate rounding is not a bug."
)
ROUNDING_CHOICES = ["final_result", "intermediate", "unclear"]


def _value(node, inputs, *, defer):
    if isinstance(node, ast.Name):
        return Fraction(inputs[node.id])
    if isinstance(node, ast.Constant) and type(node.value) is int and node.value.bit_length() <= 32:
        return Fraction(node.value)
    if not isinstance(node, ast.BinOp):
        raise ValueError
    op = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
          ast.FloorDiv: operator.truediv if defer else operator.floordiv}.get(type(node.op))
    if op is None:
        raise ValueError
    return op(_value(node.left, inputs, defer=defer), _value(node.right, inputs, defer=defer))


def _contrast(expression):
    tree = ast.parse(expression, mode="eval").body
    nodes = list(ast.walk(tree))
    if len(nodes) > 32:
        return None
    names = sorted({n.id for n in nodes if isinstance(n, ast.Name)})
    if not 1 <= len(names) <= 4:
        return None
    for seed in (1, 3, 11):
        inputs = {name: seed + i for i, name in enumerate(names)}
        try:
            as_written = _value(tree, inputs, defer=False)
            final = _value(tree, inputs, defer=True) // 1
        except ZeroDivisionError:
            continue
        if as_written != final and max(abs(as_written), abs(final)) < 2**53:
            return {"expression": expression, "integer_inputs": inputs,
                    "as_written": int(as_written), "if_floor_only_at_end": final,
                    "scope": "Expression only. Check which rounding order the task requires. Neither is a verdict."}


def rounding_contrast(changes):
    """An optional comparison, never an expected value, test result or adoption signal."""
    for change in changes:
        if change.get("truncated") or not change["path"].endswith(".py") or "//" not in change["diff"]:
            continue
        for line in change["diff"].splitlines():
            if (not line.startswith("+") or "//" not in line or len(line) > 220
                    or not (match := re.fullmatch(r"\+\s*return\s+([a-zA-Z0-9_ ()*/+-]+)", line))):
                continue
            try:
                if result := _contrast(match[1]):
                    return result
            except (ValueError, SyntaxError, RecursionError):
                continue
    return None

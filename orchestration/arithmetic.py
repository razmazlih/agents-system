"""Exact arithmetic for complete requests. No evaluation of user code or partial expressions."""

from dataclasses import dataclass
from fractions import Fraction
import re

_PREFIX = re.compile(
    r"(?:(?:please )?(?:calculate|compute|evaluate|what is|what's|how much is)|"
    r"(?:בבקשה )?(?:ת?חשבי?|כמה (?:זה|הם|שווה)|מה (?:זה|הערך של)|מהי? התוצאה של))(?:: *| +)"
)
_WORDS = {
    "plus": "+", "ועוד": "+", "פלוס": "+", "minus": "-", "פחות": "-", "מינוס": "-",
    "times": "*", "multiplied by": "*", "כפול": "*", "divided by": "/", "חלקי": "/",
    "לחלק ל-": "/", "לחלק ל": "/", "מחולק ב-": "/", "מחולק ב": "/",
    "בחזקת": "^", "to the power of": "^", "raised to the power of": "^",
    "raised to": "^", "to the power": "^",
}
_SUPER = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_SYMBOLS = str.maketrans("−×÷’־", "-*/'-")
_NORMAL = str.maketrans(_SUPER + "⁺⁻", "0123456789+-")
_TOKEN = re.compile(
    rf"[0-9]*\.[0-9]+|[0-9]+|\*\*|[()+*/^-]|[⁺⁻]?[{_SUPER}]+|"
    rf"(?<![a-zא-ת])(?:{'|'.join(_WORDS)})(?![a-zא-ת])"
)
_PRECEDENCE = {"+": 1, "-": 1, "*": 2, "/": 2, "^": 4}
_MAX_BITS = 1024


@dataclass(frozen=True)
class Calculation:
    value: Fraction | None
    steps: tuple[str, ...]
    error: str | None
    signature: tuple


class _Invalid(Exception):
    pass


def _tokens(text):
    result = []
    pos = 0
    while pos < len(text):
        if text[pos] == " ":
            pos += 1
            continue
        match = _TOKEN.match(text, pos)
        if not match:
            return None
        word = match[0]
        if word[-1] in _SUPER:
            if not pos or text[pos - 1] not in "0123456789)":
                return None
            result.append("^")
            if word[0] in "⁺⁻":
                result.append(word[0].translate(_NORMAL))
                word = word[1:]
            word = word.translate(_NORMAL)
        # Juxtaposition of parenthesized factors is ordinary multiplication.
        if word == "(" and result and (result[-1] == ")" or result[-1][0] in "0123456789."):
            result.append("*")
        result.append(_WORDS.get(word, "^" if word == "**" else word))
        pos = match.end()
    return result


class _Parser:
    """Precedence climbing. Powers bind tighter than unary signs and associate right."""

    def __init__(self, tokens):
        self.tokens = tokens
        self.index = 0
        self.operations = 0

    def take(self):
        if self.index == len(self.tokens):
            raise _Invalid("syntax")
        self.index += 1
        return self.tokens[self.index - 1]

    def expression(self, minimum=1, depth=0):
        if depth > 24:
            raise _Invalid("limit")
        token = self.take()
        if token == "(":
            left = self.expression(1, depth + 1)
            if self.take() != ")":
                raise _Invalid("syntax")
        elif token in ("+", "-"):
            child = self.expression(3, depth + 1)
            left = ("neg", child) if token == "-" else child
        elif token[0] in "0123456789.":
            if len(token) > 128:
                raise _Invalid("limit")
            left = ("number", Fraction(token))
        else:
            raise _Invalid("syntax")
        while self.index < len(self.tokens):
            op = self.tokens[self.index]
            precedence = _PRECEDENCE.get(op, 0)
            if precedence < minimum:
                break
            self.take()
            self.operations += 1
            if self.operations > 32:
                raise _Invalid("limit")
            right = self.expression(precedence if op == "^" else precedence + 1, depth + 1)
            left = (op, left, right)
        return left


def _power(base, exponent):
    if exponent.denominator != 1:
        raise _Invalid("non_integer_power")
    n = exponent.numerator
    if base == 0 and n <= 0:
        raise _Invalid("undefined" if n == 0 else "zero_division")
    # Check a lower bound on output bits before allocating either power.
    width = max(base.numerator.bit_length(), base.denominator.bit_length())
    if abs(n) > 1024 or (width - 1) * abs(n) >= _MAX_BITS:
        raise _Invalid("limit")
    return base ** n


def _operand(value):
    return f"({value})" if value < 0 or value.denominator != 1 else str(value)


def _evaluate(tree, steps):
    op = tree[0]
    if op == "number":
        return tree[1]
    left = _evaluate(tree[1], steps)
    if op == "neg":
        if tree[1][0] != "number":
            steps.append(f"-({left}) = {-left}")
        return -left
    right = _evaluate(tree[2], steps)
    if op == "+":
        result = left + right
    elif op == "-":
        result = left - right
    elif op == "*":
        result = left * right
    elif op == "/":
        if not right:
            raise _Invalid("zero_division")
        result = left / right
    else:
        result = _power(left, right)
    if max(result.numerator.bit_length(), result.denominator.bit_length()) > _MAX_BITS:
        raise _Invalid("limit")
    steps.append(f"{_operand(left)} {op} {_operand(right)} = {result}")
    return result


def parse(text: str) -> Calculation | None:
    """Return None outside the grammar, or a result/error for an arithmetic request."""
    if len(text) > 2048:
        return None
    text = " ".join(text.lower().split()).translate(_SYMBOLS)
    prefix = _PREFIX.match(text)
    if prefix:
        text = text[prefix.end():]
    punctuated = text.endswith(("?", "="))
    if punctuated or (prefix and text.endswith(".")):
        text = text[:-1].rstrip()
    if not re.search("[0-9]", text):
        return None
    # Compact calendar dates and segmented identifiers are not standalone math.
    if re.fullmatch(r"(?:[0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2}|[0-9]{1,2}[-/][0-9]{1,2}[-/][0-9]{4})", text):
        return None
    if not prefix and re.fullmatch(r"[+]?[0-9]+(?:[-/][0-9]+){2,}", text):
        return None
    if not prefix and not punctuated and re.fullmatch(r"[0-9]+ *[-/] *[0-9]+", text):
        if not re.search(r" [-/] ", text):
            return None
    if re.search(r"[0-9]\.[0-9]+\.", text):
        return None
    tokens = _tokens(text)
    if tokens is None or not any(t in _PRECEDENCE for t in tokens):
        return None
    try:
        if len(tokens) > 96:
            raise _Invalid("limit")
        parser = _Parser(tokens)
        tree = parser.expression()
        if parser.index != len(tokens):
            raise _Invalid("syntax")
        if not parser.operations:
            return None
        steps = []
        value = _evaluate(tree, steps)
        if sum(map(len, steps)) > 7000:
            raise _Invalid("limit")
        return Calculation(value, tuple(steps), None, tree)
    except _Invalid as exc:
        return Calculation(None, (), str(exc), ())

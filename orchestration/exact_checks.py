"""Narrow literal and arithmetic requirements expressed directly by the operator."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction

from orchestration.arithmetic import parse


_LITERAL = re.compile(r'(?:include exactly|quote exactly|write exactly|כלול בדיוק|צטט בדיוק|כתוב בדיוק)\s*["“]([^"”\n]{1,100})["”]', re.I)
_RESULT = re.compile(r"[-−]?[0-9]{1,310}(?:\.[0-9]{1,310}|/[0-9]{1,310})?")
_ANSWER_PREFIX = re.compile(r"^(?:the (?:answer|result) is|(?:התוצאה|התשובה) היא)\s+", re.I)


def required_literals(goal: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_LITERAL.findall(goal)))[:5]


def literal_only_request(goal: str) -> bool:
    return _LITERAL.fullmatch(goal.strip().removesuffix(".")) is not None


def missing_literals(goal: str, answer: str) -> list[str]:
    if literal_only_request(goal) and goal.lstrip().casefold().startswith(("write exactly", "כתוב בדיוק")):
        return [literal for literal in required_literals(goal) if literal != answer]
    return [literal for literal in required_literals(goal) if literal not in answer]


def arithmetic_result(goal: str) -> Fraction | None:
    calculation = parse(goal)
    return calculation.value if calculation else None


_OPERAND = r"[-−]?[0-9]+(?:\.[0-9]+)?"
_PLAIN_BINARY = re.compile(
    rf"{_OPERAND}(?: *[+−*/×÷-] *| +(?:plus|minus|times|multiplied by|divided by|"
    rf"ועוד|פלוס|פחות|מינוס|כפול|חלקי) +){_OPERAND}",
    re.I,
)


def contradictory_equation(answer: str) -> dict[str, str] | None:
    """Report an internal mismatch only. Neither operand is evidence for the user's question."""
    if len(answer) > 256:
        return None
    # Require the entire answer so quoted examples, conditions and corrections
    # cannot be mistaken for assertions. Keep the parser's date/identifier guards.
    left, _, right = answer.rstrip(" \r\n").partition("=")
    expression, reported = left.rstrip(" "), right.lstrip(" ")
    if not _PLAIN_BINARY.fullmatch(expression) or not _RESULT.fullmatch(reported):
        return None
    expected = arithmetic_result(expression)
    if expected is None:
        return None
    try:
        actual = Fraction(reported.replace("−", "-"))
    except ZeroDivisionError:
        return None
    if actual == expected:
        return None
    # A decimal or integer may be rounded. Only compare it when the exact result
    # fits its displayed precision. An explicit fraction already states an exact ratio.
    if "/" not in reported and (expected * 10 ** len(reported.partition(".")[2])).denominator != 1:
        return None
    return {"expression": expression, "reported": reported, "expected": str(expected)}


_PRICE = r"(?:\$(?P<{name}_symbol>[0-9]{{1,7}}(?:\.[0-9]{{1,2}})?)|(?P<{name}_words>[0-9]{{1,7}}(?:\.[0-9]{{1,2}})?) dollars?)"
_ITEM = r"(?:an? |the )?(?P<{name}>[a-z][a-z0-9_]{{0,39}})"
_PRICE_DIFFERENCE = re.compile(
    rf"{_ITEM.format(name='high')} costs {_PRICE.format(name='gap')} more than {_ITEM.format(name='low')}", re.I,
)
_PRICE_TOTAL = re.compile(rf"(?:together they cost|their total is) {_PRICE.format(name='total')}", re.I)
_NAMED_PRICE_TOTAL = re.compile(
    rf"{_ITEM.format(name='first')} and {_ITEM.format(name='second')} cost {_PRICE.format(name='total')} together",
    re.I,
)
_PRICE_FIELDS = re.compile(r"return (?:only )?(?:a )?json object with numeric ([a-z][a-z0-9_]*) and "
                           r"([a-z][a-z0-9_]*) prices(?: in dollars)?", re.I)


def price_pair(goal: str) -> dict[str, Fraction] | None:
    """Solve a fully specified two-item price request with named JSON fields."""
    clauses = re.split(r"\.\s+", goal.strip().removesuffix("."))
    if len(clauses) != 3 or not (fields := _PRICE_FIELDS.fullmatch(clauses[-1])):
        return None
    difference = _PRICE_DIFFERENCE.fullmatch(clauses[0])
    total_clause = clauses[1]
    if difference is None:
        difference = _PRICE_DIFFERENCE.fullmatch(clauses[1])
        total_clause = clauses[0]
    if difference is None:
        return None
    high, low = difference["high"].lower(), difference["low"].lower()
    names = {high, low}
    if len(names) != 2 or {field.lower() for field in fields.groups()} != names:
        return None
    total_match = _NAMED_PRICE_TOTAL.fullmatch(total_clause)
    if total_match is not None:
        if {total_match["first"].lower(), total_match["second"].lower()} != names:
            return None
    elif total_clause == clauses[1]:
        total_match = _PRICE_TOTAL.fullmatch(total_clause)
    if total_match is None:
        return None
    total = Fraction(total_match["total_symbol"] or total_match["total_words"])
    gap = Fraction(difference["gap_symbol"] or difference["gap_words"])
    if gap > total:
        return None
    prices = {high: (total + gap) / 2, low: (total - gap) / 2}
    return {field: prices[field.lower()] for field in fields.groups()}


def has_prices(answer: str, expected: dict[str, Fraction]) -> bool:
    try:
        fields = _parse_json(answer)
    except (ValueError, RecursionError, InvalidOperation):
        return False
    return type(fields) is dict and fields.keys() == expected.keys() and all(
        type(fields[key]) in (int, Decimal) and fields[key] == value
        for key, value in expected.items()
    )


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
        expression = parse("Calculate " + _math_text(left))
        if expression is None or expression.value != expected:
            return False
        if goal is not None:
            asked = parse(goal)
            if not asked or asked.signature != expression.signature:
                return False
    scalar = _math_text(text)
    if not _RESULT.fullmatch(scalar):
        return False
    try:
        return Fraction(scalar.replace("−", "-")) == expected
    except ZeroDivisionError:
        return False


_FORMAT_HINT = {
    "number": "Return one numeric value only. Omit units and explanation.",
    "integer": "Return one integer only, without a decimal point or units.",
    "digit": "Return exactly one digit from 0 to 9.",
    "word": "Return exactly one word without surrounding prose.",
    "name": "Return just the requested name, with its original spelling.",
    "identifier": "Return just the requested identifier.",
    "time": "Return one 24-hour time in HH:MM format.",
    "json": "Return one valid JSON value without Markdown or prose.",
    "json_object": "Return one valid JSON object without Markdown or prose.",
    "json_array": "Return one valid JSON array without Markdown or prose.",
}
_FIELD_NAME = r"[A-Za-z_][A-Za-z0-9_]{0,39}"
_JSON_TYPES = {"array": list, "object": dict, "string": str, "boolean": bool,
               "null": type(None), "integer": int, "number": (int, Decimal)}


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _invalid_constant(value):
    raise ValueError("invalid JSON constant")


def _parse_json(text):
    return json.loads(text, object_pairs_hook=_unique_object, parse_constant=_invalid_constant, parse_float=Decimal)


def _matches_type(value, kind):
    if kind == "integer" and type(value) is Decimal:
        return value == value.to_integral_value()
    return not (kind in {"number", "integer"} and type(value) is bool) and isinstance(value, _JSON_TYPES[kind])


@dataclass(frozen=True)
class ResponseFormat:
    """A check of the requested presentation, independent of factual correctness."""
    kind: str
    fields: tuple[tuple[str, str], ...] = ()
    required: tuple[str, ...] = ()
    closed: bool = False
    item_type: str = ""
    filename: bool = False
    references: tuple[str, ...] = ()

    @property
    def guidance(self) -> str:
        parts = [_FORMAT_HINT[self.kind]]
        if self.fields:
            parts.append("Field names and types: " + ", ".join(
                f"{key} ({kind})" if kind else key for key, kind in self.fields) + ".")
        if self.required:
            parts.append("Required keys: " + ", ".join(self.required) + ".")
        if self.closed:
            parts.append("Omit other keys.")
        if self.item_type:
            parts.append(f"Each array item must have type {self.item_type}.")
        return " ".join(parts)

    def check(self, text: str) -> tuple[str, str | None]:
        candidate = text.strip()
        if self.kind.startswith("json"):
            fence = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```", candidate, re.I | re.S)
            if fence:
                candidate = fence[1]
            try:
                value = _parse_json(candidate)
            except (ValueError, RecursionError, InvalidOperation):
                return text, "Return valid JSON with unique keys and no surrounding prose."
            if self.kind == "json_array":
                if not isinstance(value, list) or (self.item_type and any(
                        not _matches_type(item, self.item_type) for item in value)):
                    return text, self.guidance
            if self.kind == "json_object":
                if not isinstance(value, dict) or set(self.required).difference(value):
                    return text, self.guidance
                if self.closed and set(value).difference(dict(self.fields)):
                    return text, self.guidance
                for key, kind in self.fields:
                    if key in value and kind and not _matches_type(value[key], kind):
                        return text, f"JSON field {key} must have type {kind}."
            return candidate, None

        # Unwrap one whole assertion; never select one value out of an explanation or alternatives.
        label = r"(?:the (?:answer|result|name) is|(?:התשובה|התוצאה) היא|השם הוא)"
        if self.filename:
            label = rf"(?:{label}|the (?:current |updated )?file\s?name is|שם הקובץ(?: העדכני| המעודכן)? הוא)"
        statement = re.fullmatch(label + r"[ \t]+(.+?)\.?", candidate, re.I)
        if statement:
            candidate = statement[1]
        candidate = _math_text(candidate)
        if self.kind == "identifier" and candidate in self.references:
            candidate = candidate[1:-1]
        if self.kind == "name" and statement and " " in candidate:
            # A prose clause after "the name is" can negate, qualify or compare several names.
            return text, self.guidance
        return (candidate, None) if _valid_scalar(self.kind, candidate) else (text, self.guidance)


def _valid_scalar(kind: str, value: str) -> bool:
    if kind == "word" or kind == "name":
        words = value.split(" ") if kind == "name" else [value]
        return bool(words) and all(
            word and word[0].isalpha() and all(
                char.isalpha() or unicodedata.category(char).startswith("M") or char in "'’׳״-־"
                for char in word) for word in words)
    patterns = {
        "number": r"[+−-]?(?:[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?|[0-9]+/[1-9][0-9]*)",
        "integer": r"[+−-]?[0-9]+",
        "digit": r"[0-9]",
        "identifier": r"[\w][\w.:-]{0,127}",
        "time": r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",
    }
    return bool(re.fullmatch(patterns[kind], value))


_COMMAND = re.compile(r"(?:^|(?<=[.!?,;\n]))[ \t]*(?:please\s+)?"
                      r"(give|return|reply|answer|respond|output|express|classify|"
                      r"ענה|עני|החזר|החזירי|כתוב|כתבי|השב|השיבי|סווג)\b", re.I)
_QUOTED = re.compile(
    r'```[\s\S]*?(?:```|$)|`[^`\n]*`|(?m:^[ \t]*>.*$)|“[^”]*”|‘[^’]*’|'
    r'(?<!\w)(?:"[^"]*"|\'[^\']*\'|״[^״]*״|«[^»]*»)(?!\w)')
_EXCLUSIVE = re.compile(r"\b(?:only|alone|just|exactly|without (?:any )?(?:prose|explanation))\b|"
                        r"\b(?:one|a single) word\b|בלבד|(?:^|\s)רק\s|במילה אחת|ללא (?:הסבר|מלל)", re.I)
_SHAPES = {
    "time": r"\bHH:MM\b",
    "digit": r"\bdigit\b|(?:ב|ה)?ספרה\b",
    "integer": r"\binteger\b|(?:ב|ה)?מספר שלם\b",
    "number": r"\b(?:number|numeric value)\b|(?:ב|ה)?מספר\b",
    "identifier": r"\b(?:ID|identifier)\b|(?:ב|ה)?מזהה\b",
    "name": r"\bname\b|(?:בשם|השם|שם)\b",
    "word": r"\bword\b|(?:ב|ה)?מילה\b",
}
_FIELD_LIST = re.compile(r"(?:\bwith (?:exactly )?(?:the )?(?:keys?|fields?)|עם (?:בדיוק )?ה?(?:שדה|שדות|מפתח|מפתחות))"
                         r"\s*:?\s+(.+)$", re.I)
_SPOKEN_TYPE = {"כמספר": "number", "כמחרוזת": "string", "בעברית": "string", "כמספר שלם": "integer",
                "in hebrew": "string", "as a string": "string", "as a number": "number", "as an integer": "integer",
                "as a boolean": "boolean"}


def _json_format(clause: str, kind: str) -> ResponseFormat:
    schema_match = re.search(r"(?:schema|סכמה)\s*:\s*(\{.*\})\s*\.?$", clause, re.I | re.S)
    if schema_match:
        try:
            schema = _parse_json(schema_match[1])
        except (ValueError, RecursionError, InvalidOperation):
            return ResponseFormat(kind)
        if isinstance(schema, dict):
            if schema.get("type") == "array":
                item = schema.get("items")
                if isinstance(item, dict) and isinstance(item.get("type"), str) and item["type"] in _JSON_TYPES:
                    return ResponseFormat("json_array", item_type=item["type"])
            if schema.get("type") == "object":
                fields = schema.get("properties", {})
                required = schema.get("required", [])
                if (isinstance(fields, dict) and len(fields) <= 16 and isinstance(required, list)
                        and all(isinstance(k, str) and k in fields for k in required)
                        and all(re.fullmatch(_FIELD_NAME, k) and isinstance(v, dict)
                                and isinstance(v.get("type"), str) and v["type"] in _JSON_TYPES for k, v in fields.items())):
                    return ResponseFormat("json_object", tuple((k, v["type"]) for k, v in fields.items()),
                                          tuple(required), schema.get("additionalProperties") is False)
        return ResponseFormat(kind)
    declared = _FIELD_LIST.search(clause.rstrip(" ."))
    if kind in {"json", "json_object"} and declared:
        kind = "json_object"
        fields = []
        for term in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+|\s+ו[־-]?", declared[1], flags=re.I):
            match = re.fullmatch(rf'["`]?({_FIELD_NAME})["`]?(?:\s+(.+))?', term)
            if not match:
                return ResponseFormat(kind)
            annotation = (match[2] or "").casefold()
            if annotation and annotation not in _SPOKEN_TYPE:
                return ResponseFormat(kind)
            fields.append((match[1], _SPOKEN_TYPE.get(annotation, "")))
        if len(fields) <= 16:
            return ResponseFormat(kind, tuple(fields), tuple(k for k, _ in fields),
                                  bool(re.search(r"\bexactly\b|בדיוק", declared[0], re.I)))
    return ResponseFormat(kind)


def asks_for_single_value(goal: str) -> bool:
    """A prompt hint only. A conditional fallback can preclude a fixed response format."""
    text = _QUOTED.sub(lambda m: " " * len(m[0]), goal)
    for request in _COMMAND.finditer(text):
        clause = re.split(r"[.!?;\n]|\b(?:if|unless|otherwise|אם|אחרת)\b",
                          text[request.end():], maxsplit=1, flags=re.I)[0]
        if len(clause) > 120 or not _EXCLUSIVE.search(clause):
            continue
        if re.search(r"\b(?:JSON|explanations?|describe|reasons?|list|paragraph|and|cite|citations?|sources?|"
                     r"ו?הסבר|ו?נימוק|רשימה|ו?מקורות|ו?ציין)\b", clause, re.I):
            continue
        if (any(re.search(pattern, clause, re.I) for pattern in _SHAPES.values())
                or re.search(r"\b(?:label|total|amount|value|result|ה?(?:תווית|סכום|כמות|ערך|תוצאה))\b",
                             clause, re.I)):
            return True
    return False


def instruction_text(goal: str) -> str:
    """Exclude quoted examples, Markdown blockquotes and code from output directives."""
    return _QUOTED.sub(" ", goal)


_WORD_LIMIT = re.compile(
    r"\b(?:(?:at most|up to|no more than|עד|לכל היותר)\s+([1-9]\d{0,2})\s+(?:words|מילים)"
    r"|([1-9]\d{0,2})\s+words (?:or (?:fewer|less)|maximum|max))\b", re.I)
_OUTPUT_REQUEST = re.compile(
    r"^(?:please\s+)?(?:write|summari[sz]e|reply|answer|respond|explain|describe|give|use|"
    r"ת?כתוב|ת?כתבי|ת?סכ(?:ם|מי)|ת?ענה|עני|השב|השיבי|הסבר|[תה]סביר\w*|נסח\w*|נמק\w*|תן|תני)\b", re.I)


def response_word_limit(goal: str) -> int | None:
    """Recognize a single, unconditional upper bound on the entire reply."""
    text = instruction_text(goal)
    bounds = list(_WORD_LIMIT.finditer(text))
    if len(bounds) != 1:
        return None
    match = bounds[0]
    clause = re.split(r"[.!?;\n]", text[:match.start()])[-1].strip()
    # Stop at a separate data block. A multi-part assignment may impose
    # different bounds on individual sections.
    tail = re.split(r"\n(?=\s*(?:[^:\n]{1,50}:|[-•*]\s))", text[match.end():], maxsplit=1)[0].strip()
    if (clause and not _OUTPUT_REQUEST.match(clause) and clause.casefold() != "in"
            or clause.isascii() and clause and not _OUTPUT_REQUEST.fullmatch(clause)
            and not re.search(r"(?:\b(?:in|using|of)|,)$", clause, re.I)
            or re.search(r"\b(?:if|unless|otherwise|each|per|אם|אחרת|לכל|בכל)\b", clause + " " + tail, re.I)
            or re.search(r"[.!?;]\s*\w|\b(?:and then|followed by|then|also|אחר כך|ולאחר מכן|וגם)\b", tail, re.I)
            or any(_OUTPUT_REQUEST.match(part.strip()) for part in re.split(r",|\band\b", tail, flags=re.I)[1:])
            or tail and tail[0] not in ".,;!?-–—"):
        return None
    return int(match[1] or match[2])


def response_word_count(answer: str) -> int:
    """Count written tokens separated by whitespace. Ignore bullets and standalone punctuation."""
    return sum(bool(re.search(r"\w", token)) for token in answer.split())


def inconsistent_integer_check(check: str, answer: str) -> bool:
    """Flag a contradictory complete expression, never infer that its operands are authoritative."""
    if not re.fullmatch(r"-?[0-9]{1,80}", answer) or not re.fullmatch(r"[0-9()+*/ -]{3,160}", check):
        return False
    value = arithmetic_result(check)
    return value is not None and value.denominator == 1 and int(answer) != value


def response_format(goal: str) -> ResponseFormat | None:
    """Recognize an explicit final output directive, excluding quoted examples and conditional branches."""
    masked = _QUOTED.sub(lambda m: " " * len(m[0]), goal)
    commands = list(_COMMAND.finditer(masked))
    if not commands:
        return None
    start = commands[-1].start(1)
    clause = masked[start:].strip().rstrip(".").strip()
    prefix = re.split(r"[.!?;\n]", masked[:start])[-1]
    if (re.search(r"\b(?:if|unless|otherwise)\b|(?:^|\s)(?:אם|אחרת)\s", prefix + " " + clause, re.I)
            or re.match(r"(?:give|return|write)\s+(?:(?:me|an?|the|three|some)\s+)*(?:examples?|explanation|description)\b",
                        clause, re.I)
            or not _EXCLUSIVE.search(clause)
            or re.search(r"[.!?;]\s+\w|\b(?:and (?:explain|its|the|also)|then|followed by)\b|והסבר", clause, re.I)):
        return None
    if re.search(r"\bJSON\b", clause, re.I):
        root = re.search(r"\bJSON\s+(?:(?:as|in)\s+(?:an?\s+)?)?(?:top-level\s+)?(array|object)\b"
                         r"|(?<!\w)(array|object|מערך|אובייקט)\s+(?:in\s+)?JSON\b"
                         r"|\bJSON\s+ב(?:פורמט|צורת)\s+(מערך|אובייקט)", clause, re.I)
        shape = next((group.casefold() for group in root.groups() if group), None) if root else None
        if shape in {"array", "מערך"}:
            kind = "json_array"
        elif (shape in {"object", "אובייקט"} or _FIELD_LIST.search(clause)
              or re.search(rf'\bwith\b[^.!?]+\bnamed\s+["`]{_FIELD_NAME}["`]', goal[start:], re.I)):
            kind = "json_object"
        else:
            kind = "json"
        return _json_format(goal[start:].strip(), kind)
    kinds = [kind for kind, pattern in _SHAPES.items() if re.search(pattern, clause, re.I)]
    if "integer" in kinds and "number" in kinds:
        kinds.remove("number")
    if len(kinds) != 1:
        return None
    references = tuple(re.findall(r"\[[A-Za-z][\w:-]{0,39}\]", goal)) if kinds[0] == "identifier" else ()
    return ResponseFormat(kinds[0], filename=bool(re.search(r"file\s?name|שם הקובץ", goal, re.I)),
                          references=references)

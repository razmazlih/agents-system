"""Ground conversion fixtures in unit definitions before freezing a browser plan."""

from decimal import Decimal, ROUND_HALF_UP
import re


_TEMPERATURE_FLOW = re.compile(
    r"\b(celsius|fahrenheit|kelvin)\b[^.!?;\n]{0,65}?"
    r"\b(?:to|into|show|display|output)\s+(?:degrees?\s+)?(celsius|fahrenheit|kelvin)\b",
    re.IGNORECASE,
)
_NUMBER = r"[+-]?\d{1,12}(?:\.\d{1,8})?"
_OUTPUT = re.compile(rf"(?P<value>{_NUMBER})(?P<suffix>\s*(?:°[CF]|[CFK])?)")
_UNITS = {"celsius": {"", "C", "°C"}, "fahrenheit": {"", "F", "°F"}, "kelvin": {"", "K"}}
_LENGTH = {
    "millimeter": ("mm", "0.001"),
    "centimeter": ("cm", "0.01"),
    "meter": ("m", "1"),
    "kilometer": ("km", "1000"),
    "inch": ("in", "0.0254"),
    "foot": ("ft", "0.3048"),
    "yard": ("yd", "0.9144"),
    "mile": ("mi", "1609.344"),
}
_LENGTH_NAMES = r"millimet(?:er|re)s?|centimet(?:er|re)s?|kilomet(?:er|re)s?|met(?:er|re)s?|inch(?:es)?|feet|foot|yards?|miles?"
_LENGTH_FLOW = re.compile(
    rf"\bconvert(?:s|ing|er)?\s+(?:from\s+)?({_LENGTH_NAMES})\s+(?:to|into)\s+({_LENGTH_NAMES})\b",
    re.I,
)
_PRECISION_REQUEST = re.compile(r"\b(?:round\w*|precision|decimals?|significant figures)\b", re.I)
_REQUESTED_EXAMPLE = re.compile(rf"(?<![\w.])({_NUMBER})\s+for\s+({_NUMBER})(?!\w|\.\d)", re.I)


def _length_name(name):
    name = name.casefold()
    if name == "feet":
        return "foot"
    if name == "inches":
        return "inch"
    return name.removesuffix("s").replace("metre", "meter")


def output_precision(text):
    match = _OUTPUT.fullmatch(text)
    return len(match["value"].partition(".")[2]) if match else None


def equivalent_output_precision(expected, observed):
    wanted, rendered = _OUTPUT.fullmatch(expected), _OUTPUT.fullmatch(observed or "")
    if (wanted and rendered and wanted["suffix"] == rendered["suffix"]
            and Decimal(wanted["value"]) == Decimal(rendered["value"])):
        return output_precision(expected)
    return None


def convert_temperature(value, source, destination):
    if source == "fahrenheit":
        value = (value - 32) * 5 / 9
    elif source == "kelvin":
        value -= Decimal("273.15")
    if destination == "fahrenheit":
        return value * 9 / 5 + 32
    if destination == "kelvin":
        return value + Decimal("273.15")
    return value


def ground_conversion_actions(goal, actions):
    length_pairs = {tuple(map(_length_name, pair)) for pair in _LENGTH_FLOW.findall(goal)}
    if length_pairs:
        if len(length_pairs) != 1 or _PRECISION_REQUEST.search(goal):
            return actions
        source, destination = next(iter(length_pairs))
        if source == destination:
            return actions
        suffix, factor = _LENGTH[destination]
        source_factor = Decimal(_LENGTH[source][1])
        destination_factor = Decimal(factor)

        def convert(value):
            return value * source_factor / destination_factor

        examples = ((Decimal(result), Decimal(value)) for result, value in _REQUESTED_EXAMPLE.findall(goal))
        if any(convert(value) != result for result, value in examples):
            return actions
        output = re.compile(rf"(?P<value>{_NUMBER})(?P<suffix>\s*(?:{suffix})?)")
        return _ground_actions(actions, output, {"", suffix}, convert, fixed_precision=False)

    units = {tuple(unit.casefold() for unit in pair) for pair in _TEMPERATURE_FLOW.findall(goal)}
    if len(units) != 1:
        return actions
    source, destination = next(iter(units))
    if source == destination:
        return actions
    return _ground_actions(
        actions, _OUTPUT, _UNITS[destination],
        lambda value: convert_temperature(value, source, destination), fixed_precision=True,
    )


def _ground_actions(actions, output, suffixes, convert, *, fixed_precision):
    # Use only a repeated, unambiguous fill-and-submit sequence with numeric
    # expected text. Do not infer semantics for unrelated controls or outputs.
    cases = []
    fills = {}
    for index, action in enumerate(actions):
        kind = action.get("type")
        if kind == "fill":
            fills[action["selector"]] = action["text"]
        elif kind in {"click", "click_expect_change", "navigate"}:
            if kind == "click_expect_change" and len(fills) == 1:
                (field, value), = fills.items()
                display = output.fullmatch(action["text"])
                if (re.fullmatch(_NUMBER, value) and display
                        and display["suffix"].strip() in suffixes):
                    cases.append((index, field, action["selector"], action["result_selector"], value, display))
            fills.clear()
    if len(cases) < 2 or len({case[1:4] for case in cases}) != 1 or len({Decimal(case[4]) for case in cases}) < 2:
        return actions

    corrected = list(actions)
    for index, _, _, _, value, display in cases:
        precision = len(display["value"].partition(".")[2])
        expected = convert(Decimal(value))
        if fixed_precision:
            expected = expected.quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP)
        if Decimal(display["value"]) != expected:
            result = format(expected, f".{precision}f" if fixed_precision else "f")
            if not fixed_precision and "." in result:
                result = result.rstrip("0").rstrip(".")
            if not output.fullmatch(result + display["suffix"]):
                return actions
            corrected[index] = {**actions[index], "text": result + display["suffix"]}
    return corrected

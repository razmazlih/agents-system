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


def ground_temperature_actions(goal, actions):
    units = {tuple(unit.casefold() for unit in pair) for pair in _TEMPERATURE_FLOW.findall(goal)}
    if len(units) != 1:
        return actions
    source, destination = next(iter(units))
    if source == destination:
        return actions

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
                display = _OUTPUT.fullmatch(action["text"])
                if (re.fullmatch(_NUMBER, value) and display
                        and display["suffix"].strip() in _UNITS[destination]):
                    cases.append((index, field, action["selector"], action["result_selector"], value, display))
            fills.clear()
    if len(cases) < 2 or len({case[1:4] for case in cases}) != 1 or len({case[4] for case in cases}) < 2:
        return actions

    corrected = list(actions)
    for index, _, _, _, value, display in cases:
        precision = len(display["value"].partition(".")[2])
        expected = convert_temperature(Decimal(value), source, destination)
        rounded = expected.quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP)
        if Decimal(display["value"]) != rounded:
            corrected[index] = {**actions[index], "text": f"{rounded:.{precision}f}{display['suffix']}"}
    return corrected

"""Compile a temperature converter with independent numerical checks."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import PurePosixPath
import re

from .browser_quantities import convert_temperature
from .source_actions import DECLARED_BROWSER_FILES


_UNIT = r"celsius|fahrenheit|kelvin"
_VALUE = r"-?(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,8})?"
_TEMPERATURE_APP = re.compile(
    rf"\s*(?:build|create|make)\s+an?\s+(?:interactive\s+)?temperature converter\s+"
    rf"(?:web app|browser app|website)[.!]\s+"
    rf"(?:enter|type)\s+(?:an?\s+)?(?P<source>{_UNIT})\s+value,\s+"
    rf"click\s+(?P<button>[a-z][a-z -]{{1,23}}?),\s+(?:and\s+)?"
    rf"(?:display|show)\s+(?:the\s+)?(?P<destination>{_UNIT})\s+value[.!]\s+"
    rf"show\s+(?P<examples>{_VALUE}\s+for\s+{_VALUE}"
    rf"(?:\s*(?:,\s*(?:and\s+)?|and\s+){_VALUE}\s+for\s+{_VALUE}){{1,4}})[.!]?\s*",
    re.I,
)
_EXAMPLE = re.compile(rf"({_VALUE})\s+for\s+({_VALUE})", re.I)
_ID = r"#[A-Za-z][\w-]*"
_HE_UNITS = {"צלזיוס": "celsius", "פרנהייט": "fahrenheit", "קלווין": "kelvin"}
_DECLARED_HE = re.compile(
    rf"\s*(?:אפילו )?דפדפן פשוט יספיק לי למעבר בין מעלות "
    rf"(?P<source>צלזיוס|פרנהייט|קלווין) ל(?P<destination>צלזיוס|פרנהייט|קלווין)[.]\s*"
    rf"השדה (?P<field>{_ID}) מזין מספר, לחיצה על (?P<control>{_ID}) מחשבת, "
    rf"ו[־-](?P<result>{_ID}) מציג מספר בלבד עם ספרה אחת אחרי הנקודה[.]\s*"
    rf"(?:אני צריך משהו פעיל, כולל עבור טמפרטורות שליליות[.]\s*)?"
    rf"(?:התצוגה המקומית צריכה לעבוד גם בנייד[.]\s*)?"
    rf"השתמש בדיוק ב[־-]{DECLARED_BROWSER_FILES}(?:,\s*בלי חבילות, משאבים חיצוניים או שליחת טפסים)?[.]\s*",
)
_DECLARED_EN = re.compile(
    rf"\s*(?:(?:build|create|make) (?:an? )?(?:interactive )?temperature converter[.]\s+)?"
    rf"convert (?P<source>{_UNIT}) to (?P<destination>{_UNIT})[.]\s+"
    rf"read (?P<field>{_ID}), click (?P<control>{_ID}), and show only the number with "
    rf"(?P<digits>one|two|three|[1-3]) decimal places? in (?P<result>{_ID})[.]\s+"
    rf"use exactly {DECLARED_BROWSER_FILES}[.]\s*",
    re.I,
)


@dataclass(frozen=True)
class DeclaredTemperatureBrief:
    source_unit: str
    destination_unit: str
    field: str
    control: str
    result: str
    digits: int
    hebrew: bool

    def browser_plan(self):
        actions = []
        quantum = Decimal(1).scaleb(-self.digits)
        for sample in ("0", "-40", "12.75", "-9.5"):
            value = convert_temperature(Decimal(sample), self.source_unit, self.destination_unit)
            rounded = value.quantize(quantum, rounding=ROUND_HALF_UP)
            displayed = format(abs(rounded) if not rounded else rounded, "f")
            actions.extend((["fill", self.field, sample],
                            ["click_expect_change", self.control, self.result, displayed]))
        return {"design": "Convert between the declared units and display the exact fixed decimal precision.",
                "browser": {"actions": actions}}

    def source(self, manifest):
        from .browser_temperature_source import render_declared_temperature_source

        return render_declared_temperature_source(self, manifest)


def parse_declared_temperature(goal, controls=None, *, manifest=None):
    match = _DECLARED_HE.fullmatch(goal) or _DECLARED_EN.fullmatch(goal)
    if not match or not manifest:
        return None
    paths = tuple(map(PurePosixPath, manifest))
    if (len({path.parent for path in paths}) != 1 or len({path.suffix for path in paths}) != len(paths)
            or any(path.name != "index.html" and path.suffix not in {".js", ".css"} for path in paths)):
        return None
    field, control, result = (match[key] for key in ("field", "control", "result"))
    if (len({field, control, result}) != 3 or {field, control, result} & {"#converter", "#quantity-error"}
            or (controls and set(controls) != {control})):
        return None
    source, destination = (match[key].lower() for key in ("source", "destination"))
    if source == destination:
        return None
    hebrew = source in _HE_UNITS
    if hebrew:
        source, destination = _HE_UNITS[source], _HE_UNITS[destination]
    precision = match.groupdict().get("digits", "one").lower()
    digits = int({"one": 1, "two": 2, "three": 3}.get(precision, precision))
    return DeclaredTemperatureBrief(source, destination, field, control, result, digits, hebrew)


def _display(value, source_unit, destination_unit):
    converted = convert_temperature(Decimal(value), source_unit, destination_unit)
    rounded = converted.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
    return "0" if not rounded else format(rounded, "f").rstrip("0").rstrip(".")


@dataclass(frozen=True)
class TemperatureBrief:
    source_unit: str
    destination_unit: str
    button: str
    examples: tuple[tuple[str, str], ...]

    def browser_plan(self):
        actions = [["expect_text_exact", "#result", ""]]
        for value, result in self.examples:
            actions.extend((
                ["fill", "#quantity", value],
                ["expect_text_exact", "#convert", self.button],
                ["click_expect_change", "#convert", "#result", result],
            ))
        return {
            "design": f"Convert {self.source_unit} to {self.destination_unit} when the user submits the value.",
            "browser": {"actions": actions},
        }

    def source(self):
        from .browser_temperature_source import render_temperature_source

        return render_temperature_source(self.source_unit, self.destination_unit, self.button)


def parse_temperature_app(goal):
    match = _TEMPERATURE_APP.fullmatch(goal)
    if match is None:
        return None
    source_unit, destination_unit = (match[key].casefold() for key in ("source", "destination"))
    if source_unit == destination_unit:
        return None
    examples = tuple((value, result) for result, value in _EXAMPLE.findall(match["examples"]))
    if (len({Decimal(value) for value, _ in examples}) != len(examples)
            or any(result != _display(value, source_unit, destination_unit) for value, result in examples)):
        return None
    # Also verify a fractional input the operator did not explicitly supply.
    known = {Decimal(value) for value, _ in examples}
    trial = next(value for value in ("12.5", "-2.5", "1.25", "5.5", "-7.5", "25.25")
                 if Decimal(value) not in known)
    sample = (trial, _display(trial, source_unit, destination_unit))
    return TemperatureBrief(source_unit, destination_unit, match["button"], (*examples, sample))

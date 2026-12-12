"""Derive browser checks for a declared two-input division form."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from html import escape
import json
from pathlib import PurePosixPath
import re

from .source_actions import DECLARED_BROWSER_FILES


_ID = r"#[A-Za-z][\w-]*"
_SHARE = re.compile(
    rf"\b(?:take|enter|accept) an amount in (?P<amount>{_ID}) and a (?:party|group) size in "
    rf"(?P<divisor>{_ID})[.!]\s+clicking (?P<button>{_ID}) (?:shows?|displays?) "
    rf"(?:just |only )?the (?:share|amount per person) as a number with "
    rf"(?P<digits>one|two|three|[1-3]) decimals? in (?P<result>{_ID})[.!]",
    re.I,
)
_RATIO = re.compile(
    rf"\bclicking (?P<button>{_ID}) divides (?P<amount>{_ID}) by (?P<divisor>{_ID}) and "
    rf"(?:shows?|displays?) the result with (?P<digits>one|two|three|[1-3]) decimals? "
    rf"in (?P<result>{_ID})[.!]",
    re.I,
)
_ZERO = re.compile(r"\s*(?:treat|reject)\s+0\s+(?:people|as (?:an? )?(?:invalid )?divisor)"
                   r"(?:\s+as invalid)?\s+and\s+show\s+(?P<text>[^\w\s.,;:!?])[.!]", re.I)
_CUSTOM_ARITHMETIC = re.compile(
    r"\b(?:tips?|tax(?:es)?|fees?|discounts?|surcharges?|round(?:ing)? (?:up|down)|percentage)\b", re.I,
)
_SOURCE_REQUEST = re.compile(
    rf"\s*(?:use (?:exactly|only)|deliver a working private preview from) {DECLARED_BROWSER_FILES}"
    r"(?:,? without packages or external assets)?[.]"
    r"(?:\s*Use desktop and mobile friendly layout[.])?"
    r"(?:\s*All clicks must work without a form submission[.])?\s*",
    re.I,
)
_PURPOSE = re.compile(
    r"\s*(?:for (?:our|my) [a-z -]+,\s*)?(?:build|create|make|could we have)\s+"
    r"(?:an?\s+)?(?:interactive\s+)?(?:little\s+)?"
    r"(?:bill[- ]splitter|unit price calculator|ratio calculator|division calculator)"
    r"(?: that we can actually open)?[.!?]\s*", re.I,
)
_READING_HE = re.compile(
    rf"\s*(?:אשמח ל|בנה לי |תבנה לי |צור )מחשבון (?:קטן )?שמראה כמה זמן תימשך קריאה[.]\s+"
    rf"שדה (?P<amount>{_ID}) לכמות מילים, שדה (?P<divisor>{_ID}) לקצב בדקה וכפתור (?P<button>{_ID})[.]\s+"
    rf"הצג ב[־-](?P<result>{_ID}) את מספר הדקות (?:המדויק )?כמספר שלם מעוגל כלפי מעלה, בלי מילים נוספות[.]\s+"
    rf"(?:פתח לי תצוגה עובדת[.]\s+)?(?:התצוגה המקומית צריכה לעבוד גם בנייד[.]\s+)?"
    rf"השתמש בדיוק ב[־-]{DECLARED_BROWSER_FILES}(?:,\s*בלי חבילות, משאבים חיצוניים או שליחת טפסים)?[.]\s*",
)
_READING_EN = re.compile(
    rf"\s*(?:build|create|make) (?:an? )?(?:interactive )?reading time calculator[.]\s+"
    rf"(?:enter|use) the word count in (?P<amount>{_ID}) and words per minute in (?P<divisor>{_ID})[.]\s+"
    rf"click (?P<button>{_ID}) to show only the minutes rounded up in (?P<result>{_ID})[.]\s+"
    rf"use exactly {DECLARED_BROWSER_FILES}[.]\s*", re.I,
)


@dataclass(frozen=True)
class DivisionBrief:
    amount: str
    divisor: str
    button: str
    result: str
    digits: int
    invalid: str
    reading_time: bool = False
    hebrew: bool = False

    def browser_plan(self):
        quantum = Decimal(1).scaleb(-self.digits)
        actions = []
        rounding = ROUND_CEILING if self.reading_time else ROUND_HALF_UP
        samples = (("601", "200"), ("400", "200"), ("400", "150"), ("400", "0")) if self.reading_time else (
            ("18.75", "4"), ("21.50", "4"), ("21.50", "3"), ("21.50", "0"))
        for total, count in samples:
            displayed = (format((Decimal(total) / Decimal(count)).quantize(quantum, rounding=rounding), "f")
                         if count != "0" else self.invalid)
            actions.extend((["fill", self.amount, total], ["fill", self.divisor, count],
                            ["click_expect_change", self.button, self.result, displayed]))
        precision = "Round minutes up to a whole number." if self.reading_time else "Preserve the specified decimal places."
        return {"design": f"Divide the amount by the divisor on the requested click. {precision}",
                "browser": {"actions": actions}}

    def source(self, manifest):
        page = next(path for path in manifest if PurePosixPath(path).name == "index.html")
        style_path = next((path for path in manifest if path.endswith(".css")), None)
        script_path = next((path for path in manifest if path.endswith(".js")), None)
        styles = (f'<link rel="stylesheet" href="{escape(PurePosixPath(style_path).name)}">' if style_path
                  else "<style>\n" + _STYLE + "</style>")
        values = json.dumps([self.amount, self.divisor, self.button, self.result, self.digits, self.invalid, self.reading_time])
        script = f"const [amountId, divisorId, buttonId, resultId, digits, invalid, roundUp] = {values};\n" + _SCRIPT
        wiring = (f'<script defer src="{escape(PurePosixPath(script_path).name)}"></script>' if script_path
                  else "<script>\n" + script + "</script>")
        title = "Bill splitter" if self.divisor.casefold() in {"#people", "#group", "#party"} else "Division calculator"
        amount_label, divisor_label = "Amount", "People" if title == "Bill splitter" else "Divisor"
        button_label, result_label, language = "Calculate", "Result", 'lang="en"'
        if self.reading_time:
            title, amount_label, divisor_label, result_label = "Reading time", "Words", "Words per minute", "Minutes"
        if self.hebrew:
            title, amount_label, divisor_label = "זמן קריאה", "מספר מילים", "מילים בדקה"
            button_label, result_label, language = "חישוב", "דקות", 'lang="he" dir="rtl"'
        html = f"""<!doctype html>
<html {language}>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>{title}</title>
  {styles}
</head>
<body>
  <main>
    <h1>{title}</h1>
    <label>{amount_label} <input id="{escape(self.amount[1:])}" type="number" step="any"></label>
    <label>{divisor_label} <input id="{escape(self.divisor[1:])}" type="number" step="any"></label>
    <button type="button" id="{escape(self.button[1:])}">{button_label}</button>
    <output id="{escape(self.result[1:])}" aria-label="{result_label}" aria-live="polite"></output>
  </main>
  {wiring}
</body>
</html>
"""
        return {page: html, **({style_path: _STYLE} if style_path else {}),
                **({script_path: script} if script_path else {})}


def parse_division(goal, controls=None, *, manifest=None):
    reading = _READING_HE.fullmatch(goal) or _READING_EN.fullmatch(goal)
    if reading:
        selectors = tuple(reading[key] for key in ("amount", "divisor", "button", "result"))
        if (len(set(selectors)) != 4 or (controls and set(controls) != {reading["button"]})
                or not _supported_manifest(manifest)):
            return None
        return DivisionBrief(*selectors, 0, "", reading_time=True, hebrew=reading.re is _READING_HE)
    match = _SHARE.search(goal) or _RATIO.search(goal)
    if not match or _CUSTOM_ARITHMETIC.search(goal):
        return None
    amount, divisor, button, result = (match[key] for key in ("amount", "divisor", "button", "result"))
    invalid = _ZERO.match(goal, match.end())
    if (len({amount, divisor, button, result}) != 4 or (controls is not None and set(controls) != {button}) or not invalid
            or set(re.findall(_ID, goal)) != {amount, divisor, button, result}):
        return None
    if manifest:
        if (not _PURPOSE.fullmatch(goal[:match.start()]) or not _SOURCE_REQUEST.fullmatch(goal[invalid.end():])
                or not _supported_manifest(manifest)):
            return None
    digits = {"one": 1, "two": 2, "three": 3}.get(match["digits"].lower(), match["digits"])
    return DivisionBrief(amount, divisor, button, result, int(digits), invalid["text"])


def _supported_manifest(manifest):
    if not manifest:
        return False
    paths = tuple(map(PurePosixPath, manifest))
    return (any(path.name == "index.html" for path in paths)
            and len({path.parent for path in paths}) == 1
            and len({path.suffix for path in paths}) == len(paths)
            and all(path.name == "index.html" or path.suffix in {".css", ".js"} for path in paths))


def explicit_division_plan(goal, controls):
    brief = parse_division(goal, controls)
    return brief.browser_plan() if brief else None


_STYLE = """
body { margin: 0; padding: 1rem; background: #f6f9ff; color: #071a3a; font: 1rem system-ui; }
main { max-width: 24rem; margin: 8vh auto; display: grid; gap: 1rem; padding: 1.5rem;
       background: white; border: 1px solid #d9e3f2; border-radius: 1rem; }
h1 { margin: 0 0 .25rem; font-size: 1.65rem; }
label { display: grid; gap: .35rem; }
input, button, output { font: inherit; padding: .65rem .75rem; border-radius: .45rem; }
input { min-width: 0; border: 1px solid #7b8ba5; }
button { background: #155eef; color: white; border: 0; cursor: pointer; font-weight: 600; }
button:hover { background: #124ac2; }
output { min-height: 1.25em; background: #eaf2ff; font-variant-numeric: tabular-nums; }
@media (prefers-color-scheme: dark) {
  body { background: #071a3a; color: #f6f9ff; }
  main, output { background: #12213d; }
}
"""

_SCRIPT = """
const amount = document.querySelector(amountId);
const divisor = document.querySelector(divisorId);
const result = document.querySelector(resultId);
function calculate() {
  const quotient = amount.valueAsNumber / divisor.valueAsNumber;
  if (!Number.isFinite(quotient) || (roundUp && (amount.valueAsNumber < 0 || divisor.valueAsNumber <= 0))) {
    result.textContent = invalid;
    return;
  }
  result.textContent = roundUp ? String(Math.ceil(quotient)) : quotient.toFixed(digits);
}
document.querySelector(buttonId).addEventListener("click", calculate);
for (const input of [amount, divisor]) {
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.isComposing) calculate();
  });
}
"""

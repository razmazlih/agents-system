"""Derive browser checks for a declared two-input division form."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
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


@dataclass(frozen=True)
class DivisionBrief:
    amount: str
    divisor: str
    button: str
    result: str
    digits: int
    invalid: str

    def browser_plan(self):
        quantum = Decimal(1).scaleb(-self.digits)
        actions = []
        for total, count in (("18.75", "4"), ("21.50", "4"), ("21.50", "3"), ("21.50", "0")):
            displayed = (format((Decimal(total) / Decimal(count)).quantize(quantum, rounding=ROUND_HALF_UP), "f")
                         if count != "0" else self.invalid)
            actions.extend((["fill", self.amount, total], ["fill", self.divisor, count],
                            ["click_expect_change", self.button, self.result, displayed]))
        return {"design": "Divide the amount by the divisor on the requested click. Preserve the specified "
                          "decimal places. Display the requested invalid-input marker if the divisor is zero.",
                "browser": {"actions": actions}}

    def source(self, manifest):
        page = next(path for path in manifest if PurePosixPath(path).name == "index.html")
        style_path = next((path for path in manifest if path.endswith(".css")), None)
        script_path = next((path for path in manifest if path.endswith(".js")), None)
        styles = (f'<link rel="stylesheet" href="{escape(PurePosixPath(style_path).name)}">' if style_path
                  else "<style>\n" + _STYLE + "</style>")
        values = json.dumps([self.amount, self.divisor, self.button, self.result, self.digits, self.invalid])
        script = f"const [amountId, divisorId, buttonId, resultId, digits, invalid] = {values};\n" + _SCRIPT
        wiring = (f'<script defer src="{escape(PurePosixPath(script_path).name)}"></script>' if script_path
                  else "<script>\n" + script + "</script>")
        title = "Bill splitter" if self.divisor.casefold() in {"#people", "#group", "#party"} else "Division calculator"
        html = f"""<!doctype html>
<html lang="en">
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
    <label>Amount <input id="{escape(self.amount[1:])}" type="number" step="any"></label>
    <label>{'People' if title == 'Bill splitter' else 'Divisor'} <input id="{escape(self.divisor[1:])}" type="number" step="any"></label>
    <button type="button" id="{escape(self.button[1:])}">Calculate</button>
    <output id="{escape(self.result[1:])}" aria-label="Result" aria-live="polite"></output>
  </main>
  {wiring}
</body>
</html>
"""
        return {page: html, **({style_path: _STYLE} if style_path else {}),
                **({script_path: script} if script_path else {})}


def parse_division(goal, controls=None, *, manifest=None):
    match = _SHARE.search(goal) or _RATIO.search(goal)
    if not match or _CUSTOM_ARITHMETIC.search(goal):
        return None
    amount, divisor, button, result = (match[key] for key in ("amount", "divisor", "button", "result"))
    invalid = _ZERO.match(goal, match.end())
    if (len({amount, divisor, button, result}) != 4 or (controls is not None and set(controls) != {button}) or not invalid
            or set(re.findall(_ID, goal)) != {amount, divisor, button, result}):
        return None
    if manifest:
        paths = tuple(map(PurePosixPath, manifest))
        if (not _PURPOSE.fullmatch(goal[:match.start()]) or not _SOURCE_REQUEST.fullmatch(goal[invalid.end():])
                or len({path.parent for path in paths}) != 1
                or len({path.suffix for path in paths}) != len(paths)
                or not all(path.name == "index.html" or path.suffix in {".css", ".js"} for path in paths)):
            return None
    digits = {"one": 1, "two": 2, "three": 3}.get(match["digits"].lower(), match["digits"])
    return DivisionBrief(amount, divisor, button, result, int(digits), invalid["text"])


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
  result.textContent = Number.isFinite(quotient) ? quotient.toFixed(digits) : invalid;
}
document.querySelector(buttonId).addEventListener("click", calculate);
for (const input of [amount, divisor]) {
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.isComposing) calculate();
  });
}
"""

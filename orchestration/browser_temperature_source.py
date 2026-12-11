"""Render a standalone temperature converter from a validated unit pair."""

from html import escape
import json


_UNIT_NAMES = {"celsius": "Celsius", "fahrenheit": "Fahrenheit", "kelvin": "Kelvin"}

_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>{source} to {destination}</title>
  <link rel="stylesheet" href="app.css">
  <script defer src="app.js"></script>
</head>
<body>
  <main class="converter">
    <h1>{source} to {destination}</h1>
    <form id="converter" novalidate>
      <label for="quantity">Temperature in {source}</label>
      <div class="controls">
        <input type="text" id="quantity" inputmode="decimal" autocomplete="off"
               aria-describedby="quantity-error">
        <button type="submit" id="convert">{button}</button>
      </div>
      <p id="quantity-error" role="alert" hidden></p>
      <output id="result" for="quantity" aria-label="Temperature in {destination}" aria-live="polite"></output>
    </form>
  </main>
</body>
</html>
"""

_SCRIPT = r"""
const decimalInput = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/;
const formatDecimal = new Intl.NumberFormat("en-US", {
  useGrouping: false,
  maximumFractionDigits: 8,
});

const conversions = {
  celsius: {
    fahrenheit: value => value * (9 / 5) + 32,
    kelvin: value => value + 273.15,
  },
  fahrenheit: {
    celsius: value => (value - 32) * (5 / 9),
    kelvin: value => (value - 32) * (5 / 9) + 273.15,
  },
  kelvin: {
    celsius: value => value - 273.15,
    fahrenheit: value => (value - 273.15) * (9 / 5) + 32,
  },
};

const form = document.querySelector("#converter");
const button = document.querySelector("#convert");
const quantity = document.querySelector("#quantity");
const result = document.querySelector("#result");
const error = document.querySelector("#quantity-error");
const convert = sourceUnit === destinationUnit
  ? value => value
  : conversions[sourceUnit][destinationUnit];

function showError(message) {
  result.textContent = "";
  quantity.setAttribute("aria-invalid", "true");
  error.hidden = false;
  error.textContent = message;
}

function submitTemperature(event) {
  event.preventDefault();
  const input = quantity.value.trim();
  if (!decimalInput.test(input) || !Number.isFinite(Number(input))) {
    showError("Enter a valid temperature.");
    return;
  }
  const converted = convert(Number(input));
  if (!Number.isFinite(converted)) {
    showError("This temperature is outside the supported range.");
    return;
  }
  const display = formatDecimal.format(converted);
  result.textContent = display === "-0" ? "0" : display;
  quantity.removeAttribute("aria-invalid");
  error.hidden = true;
  error.textContent = "";
}

form.addEventListener("submit", submitTemperature);
// The static preview blocks native form navigation. Handle the submit button in the page.
button.addEventListener("click", submitTemperature);
quantity.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.isComposing) submitTemperature(event);
});
"""

_STYLES = """
:root {
  color-scheme: light dark;
  --background: #f6f9ff;
  --surface: #fff;
  --text: #12213d;
  --heading: #071a3a;
  --line: #d9e3f2;
  --control-border: #7b8ba5;
  --result-background: #eaf2ff;
  --error: #9b2629;
  --focus: #124ac2;
}

@media (prefers-color-scheme: dark) {
  :root {
    --background: #071a3a;
    --surface: #12213d;
    --text: #f6f9ff;
    --heading: #fff;
    --line: #425574;
    --result-background: #203452;
    --error: #ffb3a7;
    --focus: #13c8f3;
  }
}

* { box-sizing: border-box; }

body {
  margin: 0;
  min-height: 100vh;
  padding: clamp(1rem, 5vw, 4rem);
  display: grid;
  align-items: safe center;
  justify-items: center;
  background: var(--background);
  color: var(--text);
  font-family: system-ui, sans-serif;
}

.converter {
  width: min(100%, 33rem);
  min-width: 0;
  padding: clamp(1rem, 5vw, 2rem);
  border: 1px solid var(--line);
  border-radius: 1rem;
  background: var(--surface);
}

h1 {
  margin: 0 0 1.5rem;
  color: var(--heading);
  font-size: clamp(1.4rem, 5vw, 2rem);
  overflow-wrap: anywhere;
}

label { display: block; margin-block-end: .45rem; font-weight: 600; }
.controls { display: flex; flex-wrap: wrap; gap: .6rem; }

input,
button {
  min-height: 2.75rem;
  border-radius: .6rem;
  padding: .6rem .8rem;
  font: inherit;
}

input {
  flex: 1 1 9rem;
  min-width: 0;
  border: 1px solid var(--control-border);
  background: var(--surface);
  color: var(--text);
}

button {
  max-width: 100%;
  border: 1px solid #155eef;
  background: #155eef;
  color: #fff;
  font-weight: 600;
  overflow-wrap: anywhere;
  cursor: pointer;
}

button:hover { background: #124ac2; }
:focus-visible { outline: 3px solid var(--focus); outline-offset: 3px; }

#quantity-error { color: var(--error); margin-block-end: 0; }

#result {
  display: block;
  margin-block-start: 1rem;
  min-height: 3rem;
  padding: .55rem .8rem;
  border-radius: .6rem;
  background: var(--result-background);
  color: var(--heading);
  font-size: clamp(1.25rem, 4vw, 1.6rem);
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
"""


def render_temperature_source(source_unit: str, destination_unit: str, button: str) -> dict[str, str]:
    page = _PAGE.format(source=_UNIT_NAMES[source_unit], destination=_UNIT_NAMES[destination_unit],
                        button=escape(button))
    unit_constants = (f"const sourceUnit = {json.dumps(source_unit)};\n"
                      f"const destinationUnit = {json.dumps(destination_unit)};\n")
    return {"index.html": page, "app.js": unit_constants + _SCRIPT, "app.css": _STYLES}

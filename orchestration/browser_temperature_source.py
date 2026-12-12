"""Render a standalone temperature converter from a validated unit pair."""

from html import escape
import json
from string import Template

from .browser_static import static_page


_UNIT_NAMES = {"celsius": "Celsius", "fahrenheit": "Fahrenheit", "kelvin": "Kelvin"}

_BODY = """  <main class="converter">
    <h1>{title}</h1>
    <form id="converter" novalidate>
      <label for="{field}">{input_label}</label>
      <div class="controls">
        <input type="text" id="{field}" inputmode="decimal" autocomplete="off"
               aria-describedby="quantity-error">
        <button type="submit" id="{control}">{button}</button>
      </div>
      <p id="quantity-error" role="alert" hidden></p>
      <output id="{result}" for="{field}" aria-label="{result_label}" aria-live="polite"></output>
    </form>
  </main>"""

_SCRIPT = Template(r"""
const decimalInput = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$$/;
const formatDecimal = new Intl.NumberFormat("en-US", {
  useGrouping: false,
  $precision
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
const button = document.querySelector($control);
const quantity = document.querySelector($field);
const result = document.querySelector($result);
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
    showError("$invalid");
    return;
  }
  const converted = convert(Number(input));
  if (!Number.isFinite(converted)) {
    showError("$overflow");
    return;
  }
  const display = formatDecimal.format(converted);
  result.textContent = $display;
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
""")

_STYLES = Template("""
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

$result {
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
""")


def render_temperature_source(source_unit: str, destination_unit: str, button: str, *,
                              brief=None, manifest=None) -> dict[str, str]:
    field, control, result = (brief.field, brief.control, brief.result) if brief else ("#quantity", "#convert", "#result")
    hebrew = brief is not None and brief.hebrew
    names = {"celsius": "צלזיוס", "fahrenheit": "פרנהייט", "kelvin": "קלווין"} if hebrew else _UNIT_NAMES
    source, destination = names[source_unit], names[destination_unit]
    title = f"המרה מ{source} ל{destination}" if hebrew else f"{source} to {destination}"
    label = "טמפרטורה ב" if hebrew else "Temperature in "
    body = _BODY.format(title=title, input_label=label + source, result_label=label + destination,
                        button=escape(button), field=escape(field[1:]), control=escape(control[1:]),
                        result=escape(result[1:]))
    precision = "maximumFractionDigits: 8,"
    display = 'display === "-0" ? "0" : display'
    if brief:
        precision = f"minimumFractionDigits: {brief.digits},\n  maximumFractionDigits: {brief.digits},"
        display = "Object.is(converted, -0) ? formatDecimal.format(0) : display"
    unit_constants = (f"const sourceUnit = {json.dumps(source_unit)};\n"
                      f"const destinationUnit = {json.dumps(destination_unit)};\n")
    script = unit_constants + _SCRIPT.substitute(
        field=json.dumps(field), control=json.dumps(control), result=json.dumps(result),
        precision=precision, display=display,
        invalid="יש להזין טמפרטורה תקינה." if hebrew else "Enter a valid temperature.",
        overflow="הטמפרטורה מחוץ לטווח הנתמך." if hebrew else "This temperature is outside the supported range.",
    )
    return static_page(title, body, styles=_STYLES.substitute(result=result), script=script,
                       manifest=manifest, hebrew=hebrew, color_scheme=True)


def render_declared_temperature_source(brief, manifest):
    return render_temperature_source(brief.source_unit, brief.destination_unit, "המרה" if brief.hebrew else "Convert",
                                     brief=brief, manifest=manifest)

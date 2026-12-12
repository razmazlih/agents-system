"""Build a live name filter and numeric sort from explicit seed records."""

from dataclasses import dataclass
from decimal import Decimal
from html import escape
import json
import re

from .browser_saved_entries import ENTRY_FORM_STYLE


_RECORD = r"[A-Za-z][A-Za-z0-9 '&-]{0,23}?\s*\(-?\d{1,7}(?:\.\d{1,2})?\)"
_RECORDS = rf"{_RECORD}(?:,\s*{_RECORD}){{0,4}}(?:,?\s+and\s+{_RECORD}|,\s*{_RECORD})"
_BRIEF = re.compile(
    r"\s*(?:build|create|make) an? interactive (?:browser app|web app|website) for (?:a |an )?"
    r"(?P<title>[a-z][a-z -]{1,39})[.!]\s+"
    rf"start with (?P<records>{_RECORDS})[.!]\s+"
    r"(?:provide|add|include) a (?:text box|text field|text input|search box) that filters the "
    r"(?:rows|items|records) by (?:item )?name (?:as (?:I|you|the user) types?|while typing),\s*"
    r'and a (?P<quote>"?)(?P<button>sort by (?:price|cost|score|quantity|rating))(?P=quote) '
    r"button that toggles between "
    r"(?:ascending and descending|descending and ascending)(?: (?:price|cost|score|quantity|rating))?[.!]\s+"
    r"(?:show|display) the matching (?:item )?names and (?:prices|costs|scores|quantities|ratings|values)[.!]?\s*",
    re.I,
)
_TOKEN = re.compile(rf"(?:^|,\s*(?:and\s+)?|\s+and\s+)(?P<record>{_RECORD})", re.I)
_ROW = re.compile(r"(?P<name>[^(),]+?)\s*\((?P<number>-?\d+(?:\.\d+)?)\)")
_DIRECTIONS = ("Ascending", "Descending")


def _display(records):
    return "\n".join(f"{name} ({number})" for name, number in records)


@dataclass(frozen=True)
class SortedRecords:
    title: str
    button: str
    records: tuple[tuple[str, str], ...]
    queries: tuple[tuple[str, str], ...]

    def browser_plan(self):
        actions = [["expect_text_exact", "#rows", _display(self.records)]]
        for query, expected in self.queries:
            actions.extend([["type_text", "#query", query], ["expect_text_exact", "#rows", expected]])
        actions.extend([
            ["type_text", "#query", ""],
            ["expect_text_exact", "#rows", _display(self.records)],
            ["expect_text_exact", "#sort", self.button],
        ])
        for direction, descending in zip(_DIRECTIONS, (False, True), strict=True):
            ordered = sorted(self.records, key=lambda row: Decimal(row[1]), reverse=descending)
            actions.extend([
                ["click_expect_change", "#sort", "#direction", direction],
                ["expect_text_exact", "#rows", _display(ordered)],
            ])
        return {"design": "Filter the seed records by a name substring and toggle their numeric order.",
                "browser": {"actions": actions}}

    def source(self):
        title, button = escape(self.title), escape(self.button)
        return {
            "index.html": f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="app.css">
<script src="app.js" defer></script>
</head>
<body>
<main>
<h1>{title}</h1>
<label>Filter by name <input id="query" type="search" autocomplete="off"></label>
<p><button id="sort" type="button">{button}</button> <output id="direction">Original order</output></p>
<ul id="rows" aria-label="Matching items"></ul>
</main>
</body>
</html>
""",
            "app.js": "const records = " + json.dumps(self.records, ensure_ascii=True) + ";\n" + _SCRIPT,
            "app.css": ENTRY_FORM_STYLE,
        }


_SCRIPT = """const query = document.getElementById("query");
const sort = document.getElementById("sort");
const direction = document.getElementById("direction");
const rows = document.getElementById("rows");
let order = 0;

function render() {
  const term = query.value.trim().toLowerCase();
  const matches = records.filter(([name]) => name.toLowerCase().includes(term));
  if (order) matches.sort((left, right) => order * (Number(left[1]) - Number(right[1])));
  const list = document.createDocumentFragment();
  for (const [name, value] of matches) {
    const item = document.createElement("li");
    item.textContent = name + " (" + value + ")";
    list.append(item, "\\n");
  }
  rows.replaceChildren(list);
}

query.addEventListener("input", render);
sort.addEventListener("click", () => {
  order = order === 1 ? -1 : 1;
  direction.textContent = order === 1 ? "Ascending" : "Descending";
  render();
});
render();
"""


def parse_sorted_records(goal):
    match = _BRIEF.fullmatch(goal)
    if not match:
        return None
    # Separators have already been validated. Extract only complete record tokens
    # so the conjunction before the final record is never part of its name.
    records = tuple(
        (parsed["name"].strip(), parsed["number"])
        for token in _TOKEN.finditer(match["records"])
        if (parsed := _ROW.fullmatch(token["record"]))
    )
    names = {name.casefold() for name, _ in records}
    if not 2 <= len(records) <= 6 or len(names) != len(records) or len({Decimal(n) for _, n in records}) < 2:
        return None

    queries = []
    expected_outputs = {_display(records)}
    for name, _ in records:
        for query in (name[:-1].strip(), name[1:].strip()):
            if not query:
                continue
            expected = _display(row for row in records if query.casefold() in row[0].casefold())
            if expected in expected_outputs:
                continue
            queries.append((query, expected))
            expected_outputs.add(expected)
            if len(queries) == 2:
                return SortedRecords(match["title"][0].upper() + match["title"][1:], match["button"],
                                     records, tuple(queries))
    return None

"""Build a live name filter and numeric sort from explicit seed records."""

from dataclasses import dataclass
from decimal import Decimal
from html import escape
import json
import re

from .browser_saved_entries import ENTRY_FORM_STYLE


_RECORD = r"[A-Za-zא-ת][A-Za-zא-ת0-9 '&-]{0,23}?\s*\(-?[0-9]{1,7}(?:\.[0-9]{1,2})?\)"
_RECORDS = rf"{_RECORD}(?:,\s*{_RECORD}){{0,4}}(?:,?\s+and\s+{_RECORD}|,\s*{_RECORD})"
_BRIEF = re.compile(
    r"\s*(?:build|create|make) an? interactive (?:browser app|web app|website) for (?:a |an )?"
    r"(?P<title>[a-z][a-z -]{1,39})[.!]\s+"
    rf"start with (?P<records>{_RECORDS})[.!]\s+"
    r"(?:provide|add|include) a (?:text box|text field|text input|search box) that filters the "
    r"(?:rows|items|records) by (?:item )?name (?:as (?:I|you|the user) types?|while typing),\s*"
    r'and a (?P<quote>"?)(?P<button>sort by (?P<unit>price|cost|score|quantity|rating))(?P=quote) '
    r"button that toggles between "
    r"(?:ascending and descending|descending and ascending)(?: (?P=unit))?[.!]\s+"
    r"(?:show|display) the matching (?:item )?names and (?P<shown>prices|costs|scores|quantities|ratings|values)[.!]?\s*",
    re.I,
)
_HEBREW_RECORDS = (
    rf"(?P<prefix>{_RECORD}(?:,\s*{_RECORD}){{0,4}})(?:,\s*(?:ו\s+)?|\s+ו\s*)(?P<last>{_RECORD})"
)
_HEBREW_BRIEF = re.compile(
    r"\s*(?:בנה|תבנה|צור|תיצור) (?:אפליקציית (?:ווב|אינטרנט)|אתר) אינטראקטיבי(?:ת)? "
    r"(?:לניהול|עבור) (?P<title>[א-ת][א-תA-Za-z0-9 -]{1,39})[.!]\s+"
    rf"(?:התחל|תתחיל) עם {_HEBREW_RECORDS}[.!]\s+"
    r"(?:הוסף|תוסיף) שדה (?:חיפוש|טקסט) שמסנן את (?:הפריטים|השורות|הרשומות) "
    r"לפי (?:שם|השם) (?:תוך כדי הקלדה|בזמן ההקלדה),?\s*"
    r'ו(?:כפתור|לחצן) (?P<quote>["״]?)(?P<button>מיון לפי (?P<unit>מחיר|עלות|ציון|כמות|דירוג))(?P=quote) '
    r"שמחליף בין (?:סדר עולה לסדר יורד|סדר יורד לסדר עולה|סדר עולה ויורד)[.!]\s+"
    r"(?:הצג|תציג) את השמות וה(?P<shown>מחירים|עלויות|ציונים|כמויות|דירוגים|ערכים) של "
    r"ה(?:פריטים|שורות|רשומות) התואמ(?:ים|ות)[.!]?\s*"
)
_TOKEN = re.compile(rf"(?:^|,\s*(?:and\s+)?|\s+and\s+)(?P<record>{_RECORD})", re.I)
_ROW = re.compile(r"(?P<name>[^(),]+?)\s*\((?P<number>-?\d+(?:\.\d+)?)\)")
_UNITS = {
    "price": "prices", "cost": "costs", "score": "scores", "quantity": "quantities", "rating": "ratings",
    "מחיר": "מחירים", "עלות": "עלויות", "ציון": "ציונים", "כמות": "כמויות", "דירוג": "דירוגים",
}
_LABELS = {
    False: ("en", "ltr", "Filter by name", "Original order", "Matching items", "Ascending", "Descending"),
    True: ("he", "rtl", "סינון לפי שם", "סדר מקורי", "פריטים תואמים", "סדר עולה", "סדר יורד"),
}


def _display(records):
    return "\n".join(f"{name} ({number})" for name, number in records)


@dataclass(frozen=True)
class SortedRecords:
    title: str
    button: str
    records: tuple[tuple[str, str], ...]
    queries: tuple[tuple[str, str], ...]
    hebrew: bool

    def browser_plan(self):
        actions = [["expect_text_exact", "#rows", _display(self.records)]]
        for query, expected in self.queries:
            actions.extend([["type_text", "#query", query], ["expect_text_exact", "#rows", expected]])
        actions.extend([
            ["type_text", "#query", ""],
            ["expect_text_exact", "#rows", _display(self.records)],
            ["expect_text_exact", "#sort", self.button],
        ])
        for direction, descending in zip(_LABELS[self.hebrew][-2:], (False, True), strict=True):
            ordered = sorted(self.records, key=lambda row: Decimal(row[1]), reverse=descending)
            actions.extend([
                ["click_expect_change", "#sort", "#direction", direction],
                ["expect_text_exact", "#rows", _display(ordered)],
            ])
        return {"design": "Filter the seed records by a name substring and toggle their numeric order.",
                "browser": {"actions": actions}}

    def source(self):
        title, button = escape(self.title), escape(self.button)
        language, direction, filter_label, original, matches, ascending, descending = _LABELS[self.hebrew]
        return {
            "index.html": f"""<!doctype html>
<html lang="{language}" dir="{direction}">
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
<label>{filter_label} <input id="query" type="search" dir="auto" autocomplete="off"></label>
<p><button id="sort" type="button">{button}</button> <output id="direction">{original}</output></p>
<ul id="rows" aria-label="{matches}"></ul>
</main>
</body>
</html>
""",
            "app.js": ("const records = " + json.dumps(self.records, ensure_ascii=True) + ";\n"
                       + "const orderLabels = " + json.dumps([ascending, descending], ensure_ascii=True) + ";\n"
                       + _SCRIPT),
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
    const number = document.createElement("bdi");
    number.dir = "ltr";
    number.textContent = value;
    item.append(name + " (", number, ")");
    list.append(item, "\\n");
  }
  rows.replaceChildren(list);
}

query.addEventListener("input", render);
sort.addEventListener("click", () => {
  order = order === 1 ? -1 : 1;
  direction.textContent = orderLabels[order === 1 ? 0 : 1];
  render();
});
render();
"""


def parse_sorted_records(goal):
    hebrew = _HEBREW_BRIEF.fullmatch(goal)
    match = hebrew or _BRIEF.fullmatch(goal)
    if not match or match["shown"].lower() not in {_UNITS[match["unit"].lower()], "values", "ערכים"}:
        return None
    if hebrew:
        # Only the separator before the final record can contain a conjunction.
        tokens = [*match["prefix"].split(","), match["last"]]
    else:
        tokens = [token["record"] for token in _TOKEN.finditer(match["records"])]
    records = tuple(
        (parsed["name"], parsed["number"]) for token in tokens
        if (parsed := _ROW.fullmatch(token.strip()))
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
                                     records, tuple(queries), bool(hebrew))
    return None

"""Compile explicit seeded browser lists with a search and reset control."""

from dataclasses import dataclass
from html import escape
import json
import re

from .browser_saved_entries import ENTRY_FORM_STYLE


_BRIEF = re.compile(
    r"\s*(?:build|create|make) an? (?:responsive |interactive )?(?:browser app|web app|website) "
    r"with an? (?P<title>[a-z][a-z -]{1,40}?) (?:containing|with) (?P<items>[^.?!\r\n]{4,220})[.!]\s+"
    r"(?:enter|type) (?:text|a search term) (?:in|into) (?:a|the) (?:search|filter) box and click "
    r"(?P<filter>[a-z][a-z -]{1,20}?) to (?:keep|show|display) only matching (?:items|entries|results)[.!]\s+"
    r"(?:an?|the) (?P<clear>[a-z][a-z -]{1,20}?) button (?:should |must )?"
    r"(?:show|restore) all (?:(?P<count>two|three|four|five|six|[2-6]) )?(?:items|entries|results)(?: again)?[.!]?\s*",
    re.I,
)


@dataclass(frozen=True)
class SeededSearch:
    title: str
    items: tuple[str, ...]
    filter_label: str
    clear_label: str

    def browser_plan(self):
        full = "\n".join(self.items)
        first = self.items[0]
        query = first.upper()
        missing = "No matching seed 4352"
        return {"design": "Filter a seeded list by a search term and restore it on reset.", "browser": {"actions": [
            ["expect_text_exact", "#items", full],
            ["fill", "#search", query],
            ["expect_text_exact", "#filter", self.filter_label],
            ["click_expect_change", "#filter", "#items", first],
            ["expect_text_exact", "#clear", self.clear_label],
            ["click_expect_change", "#clear", "#items", full],
            ["fill", "#search", missing],
            ["expect_text_exact", "#filter", self.filter_label],
            ["click_expect_change", "#filter", "#items", ""],
            ["expect_text_exact", "#clear", self.clear_label],
            ["click_expect_change", "#clear", "#items", full],
        ]}}

    def source(self):
        title = escape(self.title)
        return {
            "index.html": f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><link rel="stylesheet" href="app.css"><script src="app.js" defer></script></head>
<body><main><h1>{title}</h1>
<form id="search-form">
<label>Search<input type="search" id="search"></label>
<button type="button" id="filter">{escape(self.filter_label)}</button>
<button type="button" id="clear">{escape(self.clear_label)}</button>
</form>
<ul id="items" aria-live="polite"></ul>
</main></body></html>
""",
            "app.js": f"const items = {json.dumps(self.items)};\n" + """const search = document.querySelector("#search");
const list = document.querySelector("#items");

function render(query) {
  const term = query.trim().toLowerCase();
  list.replaceChildren(...items.filter(item => item.toLowerCase().includes(term)).map(item => {
    const row = document.createElement("li");
    row.textContent = item;
    return row;
  }));
}

document.querySelector("#filter").addEventListener("click", () => render(search.value));
document.querySelector("#search-form").addEventListener("submit", event => {
  event.preventDefault();
  render(search.value);
});
document.querySelector("#clear").addEventListener("click", () => {
  search.value = "";
  render("");
  search.focus();
});
render("");
""",
            "app.css": ENTRY_FORM_STYLE + "\ninput { box-sizing: border-box; inline-size: 100%; }\n",
        }


def parse_seeded_search(goal):
    match = _BRIEF.fullmatch(goal)
    if not match:
        return None
    items = tuple(item.strip() for item in re.split(r",\s*(?:and\s+)?|\s+and\s+", match["items"], flags=re.I))
    counts = {"two": "2", "three": "3", "four": "4", "five": "5", "six": "6"}
    count = match["count"].casefold() if match["count"] else None
    if (not 2 <= len(items) <= 6
            or count is not None and counts.get(count, count) != str(len(items))
            or any(not re.fullmatch(r"[\w][\w '–-]{0,34}", item) for item in items)
            or len({item.casefold() for item in items}) != len(items)
            or any(items[0].casefold() in item.casefold() for item in items[1:])
            or match["filter"].casefold() == match["clear"].casefold()
            or re.search(r"\b(?:and|using|plus)\b", match["title"], re.I)):
        return None
    return SeededSearch(match["title"].strip().capitalize(), items, match["filter"], match["clear"])

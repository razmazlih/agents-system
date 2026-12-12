"""Compile explicit append forms and their independent browser checks."""

from dataclasses import dataclass
from html import escape
import re


_FORM = re.compile(
    r'\s*(?:build|create|make)\s+a\s+(?P<app>[a-z][a-z -]{1,31}?)\s+'
    r'(?:web app\s+)?(?:using|with)\s+a\s+(?P<runtime>python|node(?:\.js)?)\s+'
    r'(?:(?:http|web)\s+)?server[.!]\s+'
    r'(?:(?:visitors|users)\s+(?:can\s+)?)?(?:type|enter)\s+'
    r'(?P<name>(?:(?:their|a)\s+name\s+and\s+))?(?:a|their)\s+(?P<field>message|note),\s+'
    r'click\s+(?P<button>[a-z]{2,20}),\s+(?:and\s+)?(?:see|display|show)\s+'
    r'(?:the\s+)?(?:new\s+|saved\s+)?(?:entry|message|note)[.!]\s+'
    r'(?:the server must retain entries after the page reloads|'
    r'keep (?:it|the (?:entry|note|message)) visible after reload)[.!]?\s*',
    re.I,
)


_SQLITE_FORM = re.compile(
    r"\s*(?:build|create|make) an? (?:browser app|web app|website) with a Python backend using SQLite[.!]\s+"
    r"start with no (?P<plural>[a-z]{3,20})[.!]\s+"
    r"(?:let me|let users) enter an? (?P<item>[a-z]{2,19}) name and click (?P<button>save|add)[.!]\s+"
    r"(?:list|show|display) the saved names"
    r"(?: and (?:keep|retain) them after the server restarts[.!]?|"
    r"[.!]\s+(?:provide|add) a (?P<rename>rename) button (?:beside|next to) each (?P=item) "
    r"so (?:I|users) can change just that (?P=item)[.!]\s+"
    r"(?:keep|retain) the renamed (?P=plural) after the server restarts[.!]?)\s*",
    re.I,
)


@dataclass(frozen=True)
class ServerAppendForm:
    runtime: str
    title: str
    fields: tuple[str, ...]
    button: str
    persistent: bool = False
    item: str = ""
    rename: str = ""

    @property
    def entry(self):
        return "server.py" if self.runtime == "python" else "server.js"

    def browser_plan(self):
        actions = [["expect_text_exact", "#entries", ""]]
        results = []
        samples = (("Zohar", "Morning delivery"), ("Alon", "Evening collection"))
        for index, sample in enumerate(samples, 1):
            values = sample[-len(self.fields):]
            actions.extend(["fill", f"#{field}", value] for field, value in zip(self.fields, values, strict=True))
            actions.append(["expect_text_exact", "#submit", self.button])
            selector = f"#entries li:nth-child({index})" + (" .entry-name" if self.rename else "")
            text = ": ".join(values)
            actions.append(["click_expect_change", "#submit", selector, text])
            results.append(["expect_text_exact", selector, text])
        if self.rename:
            row = "#entries li:nth-child(2)"
            updated = "Updated name"
            actions.extend([
                ["fill", row + " input", updated],
                ["expect_text_exact", row + " button", self.rename],
                ["click_expect_change", row + " button", row + " .entry-name", updated],
                results[0],
            ])
            results[1][-1] = updated
        browser = {"server": self.runtime, "entry": self.entry, "actions": [*actions, ["navigate", "/"], *results]}
        if self.persistent:
            record = {"name": "Independent restore entry"}
            browser["require_service_state"] = True
            checks = [
                {"method": "GET", "path": "/api/entries", "status": 200, "expect": {"entries": []}},
                {"method": "POST", "path": "/api/entries", "status": 201, "request": record, "expect": record},
            ]
            expected = [record]
            if self.rename:
                second = {"name": "Second restore entry"}
                renamed = {"name": "Renamed restore entry"}
                checks.extend([
                    {"method": "POST", "path": "/api/entries", "status": 201, "request": second, "expect": second},
                    {"method": "POST", "path": "/api/entries/2", "status": 200, "request": renamed, "expect": renamed},
                ])
                expected.append(renamed)
            checks.append({"method": "GET", "path": "/api/entries", "status": 200, "expect": {"entries": expected}})
            browser["api_checks"] = checks
        return {
            "design": (
                f"Serve {self.title} with a {self.button} action and fields for "
                f"{' and '.join(self.fields)}. Append submissions in order and retain them on page reload."
            ),
            "source_files": [self.entry],
            "single_file": True,
            "browser": browser,
        }

    def page(self):
        title = escape(self.title)
        button = escape(self.button)
        controls = []
        for field in self.fields:
            field_name = escape(field, quote=True)
            label = f"{self.item.capitalize()} name" if self.item and field == "name" else field.title()
            controls.append(f'<label for="{field_name}">{escape(label)}</label>')
            if field == "name":
                controls.append(f'<input id="{field_name}" name="{field_name}" maxlength="256" required>')
            else:
                controls.append(
                    f'<textarea id="{field_name}" name="{field_name}" maxlength="256" rows="3" required></textarea>'
                )
        fields = "\n".join(controls)
        return f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ color-scheme: light dark; font: 16px/1.5 system-ui, sans-serif;
    --background: #F6F9FF; --surface: #FFFFFF; --text: #071A3A; --border: #7B8BA5; }}
  @media (prefers-color-scheme: dark) {{ :root {{
    --background: #071A3A; --surface: #12213D; --text: #F6F9FF;
  }} }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: var(--background); color: var(--text); }}
  main {{ max-width: 40rem; margin: 0 auto; padding: clamp(1rem, 5vw, 3rem); }}
  h1 {{ margin: 0 0 1.25rem; overflow-wrap: anywhere; }}
  form {{ display: grid; gap: .6rem; background: var(--surface); padding: 1.25rem; border-radius: .75rem; }}
  label {{ font-weight: 600; }}
  input, textarea {{ width: 100%; padding: .7rem; font: inherit; background: var(--surface);
    color: var(--text); border: 1px solid var(--border); border-radius: .4rem; }}
  textarea {{ resize: vertical; }}
  button {{ justify-self: start; margin-top: .4rem; background: #155EEF; color: #FFFFFF;
    padding: .65rem 1.25rem; font: inherit; font-weight: 600; border: 0; border-radius: .4rem; cursor: pointer; }}
  :focus-visible {{ outline: 2px solid #155EEF; outline-offset: 3px; }}
  li {{ margin-block: .6rem; overflow-wrap: anywhere; white-space: pre-wrap; }}
</style>
<main>
  <h1>{title}</h1>
  <form method="post" action="/">
    {fields}
    <button id="submit" type="submit">{button}</button>
  </form>
  <ul id="entries" aria-label="Saved entries"><!--entries--></ul>
</main>
</html>"""

    def source(self):
        if self.runtime == "python":
            from .server_form_python import render_python_form

            return render_python_form(self.page(), self.fields, persistent=self.persistent, rename=self.rename)
        from .server_form_node import render_node_form

        return render_node_form(self.page(), self.fields)


def parse_server_append_form(goal):
    sqlite = _SQLITE_FORM.fullmatch(goal)
    if sqlite:
        item = sqlite["item"].lower()
        plural = item[:-1] + "ies" if item.endswith("y") and item[-2] not in "aeiou" else item + "s"
        if sqlite["plural"].lower() == plural:
            return ServerAppendForm("python", f"{item.capitalize()} list", ("name",), sqlite["button"],
                                    persistent=True, item=item, rename=sqlite["rename"] or "")
        return None
    match = _FORM.fullmatch(goal)
    if not match or re.search(r"\b(?:and|with|plus|then)\b", match["app"], re.I):
        return None
    runtime = match["runtime"].casefold().split(".")[0]
    title = match["app"].strip()
    fields = ("name", match["field"].casefold()) if match["name"] else (match["field"].casefold(),)
    return ServerAppendForm(runtime, title[0].upper() + title[1:], fields, match["button"])

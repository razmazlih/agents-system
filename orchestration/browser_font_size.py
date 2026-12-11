"""Compile fully specified two-button font size controls and their browser checks."""

from dataclasses import dataclass
from html import escape
import re


_HEBREW = re.compile(
    r"\s*(?:בנה|צור|תבנה) אפליקצי(?:ה|ית|ת) (?:אינטרנט|ווב) אינטראקטיבית לשינוי גודל הטקסט[.!]\s+"
    r"הצג את (?:המילים|הטקסט) (?P<sample>[^.!?<>]{1,80})[.!]\s+"
    r"לחץ על כפתור (?P<larger>[^\s<>]{1,24}) כדי להגדיל את הטקסט ולהציג את הגודל (?P<large>[0-9]{1,3}),\s*"
    r"ולחץ על כפתור (?P<smaller>[^\s<>]{1,24}) כדי להקטין אותו ולהציג את הגודל (?P<small>[0-9]{1,3})[.!]?\s*"
)
_ENGLISH = re.compile(
    r'\s*(?:build|create|make) an? interactive (?:web app|browser app|website) (?:to change|for changing) '
    r'text size[.!]\s+show "(?P<sample>[^"<>\r\n]{1,80})"[.!]\s+'
    r'click "(?P<larger>[^"<>\r\n]{1,24})" to enlarge the text to (?P<large>[0-9]{1,3})\s*px,\s*'
    r'and click "(?P<smaller>[^"<>\r\n]{1,24})" to shrink (?:it|the text) to (?P<small>[0-9]{1,3})\s*px[.!]?\s*',
    re.I,
)


@dataclass(frozen=True)
class FontSizeBrief:
    sample: str
    labels: tuple[str, str]
    sizes: tuple[int, int]
    hebrew: bool

    def browser_plan(self):
        actions = [["expect_text_exact", "#sample", self.sample]]
        for index in (0, 1, 0):
            button = ("#larger", "#smaller")[index]
            size = self.sizes[index]
            actions.extend((
                ["expect_text_exact", button, self.labels[index]],
                ["click_expect_change", button, "#size", str(size)],
                ["expect_font_size", "#sample", size],
            ))
        return {"design": "Set and display the requested size of the visible sample.", "browser": {"actions": actions}}

    def source(self):
        larger, smaller = map(escape, self.labels)
        large, small = self.sizes
        title = "גודל הטקסט" if self.hebrew else "Text size"
        language = 'lang="he" dir="rtl"' if self.hebrew else 'lang="en"'
        return {
            "index.html": f"""<!doctype html>
<html {language}>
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
    <p id="sample">{escape(self.sample)}</p>
    <div class="controls">
      <button id="larger" type="button" data-size="{large}">{larger}</button>
      <button id="smaller" type="button" data-size="{small}">{smaller}</button>
    </div>
    <p>{title} <output id="size" aria-live="polite"></output></p>
  </main>
</body>
</html>
""",
            "app.js": """const sample = document.querySelector("#sample");
const output = document.querySelector("#size");
for (const button of document.querySelectorAll("button[data-size]")) {
  button.addEventListener("click", () => {
    sample.style.fontSize = button.dataset.size + "px";
    output.textContent = button.dataset.size;
  });
}
""",
            "app.css": """html { color-scheme: light dark; font-family: system-ui, sans-serif; background: #f6f9ff; color: #071a3a; }
body { margin: 0; padding: 1.25rem; }
main { max-inline-size: 38rem; margin-inline: auto; }
#sample { overflow-wrap: anywhere; }
.controls { display: flex; flex-wrap: wrap; gap: .75rem; }
button {
  font: inherit;
  padding: .6rem 1rem;
  border: 1px solid transparent;
  border-radius: .5rem;
  background: #155eef;
  color: #fff;
  cursor: pointer;
}
button:hover { background: #124ac2; }
@media (prefers-color-scheme: dark) {
  html { background: #071a3a; color: #f6f9ff; }
}
""",
        }


def parse_font_size_app(goal):
    hebrew = _HEBREW.fullmatch(goal)
    match = hebrew or _ENGLISH.fullmatch(goal)
    if match is None:
        return None
    labels = tuple(match[name].strip() for name in ("larger", "smaller"))
    large, small = (int(match[name]) for name in ("large", "small"))
    sample = match["sample"].strip()
    if not sample or not all(labels) or labels[0].casefold() == labels[1].casefold() or not 8 <= small < large <= 96:
        return None
    return FontSizeBrief(sample, labels, (large, small), bool(hebrew))

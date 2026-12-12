"""Compile explicit pairs of independently expandable native answers."""

from dataclasses import dataclass
from html import escape
import re

from .browser_saved_entries import ENTRY_FORM_STYLE


_QUOTE = r'"([^"\r\n<>]{1,100})"'
_FAQ = re.compile(
    r"\s*(?:build|create|make) an? (?:responsive )?(?:browser|web) FAQ for "
    r"(?:an? |the )?(?P<title>[\w][\w -]{1,48})[.!]\s+"
    r"Use native details and summary controls, with both answers collapsed initially[.!]\s+"
    rf"The questions should be {_QUOTE} and {_QUOTE}\s*[.!]?\s+"
    rf"The answers should be {_QUOTE} and {_QUOTE}\s*[.!]?\s+"
    r"Opening either answer should leave the other unchanged[.!]?\s*",
    re.I,
)


@dataclass(frozen=True)
class NativeFAQ:
    title: str
    entries: tuple[tuple[str, str], tuple[str, str]]

    def browser_plan(self):
        (first, first_answer), (second, second_answer) = self.entries
        actions = [
            ["expect_text_exact", "#faq-1:not([open]) > summary", first],
            ["expect_text_exact", "#faq-2:not([open]) > summary", second],
            ["click_expect_change", "#faq-1 > summary", "#faq-1[open] > p", first_answer],
            ["expect_text_exact", "#faq-2:not([open]) > summary", second],
            ["click_expect_change", "#faq-2 > summary", "#faq-2[open] > p", second_answer],
            ["expect_text_exact", "#faq-1[open] > p", first_answer],
            ["click_expect_change", "#faq-1 > summary", "#faq-1:not([open]) > summary", first],
            ["expect_text_exact", "#faq-2[open] > p", second_answer],
            ["click_expect_change", "#faq-2 > summary", "#faq-2:not([open]) > summary", second],
        ]
        return {"design": "Render independent native question disclosures with exact supplied answers.",
                "source_files": ["index.html", "app.css"],
                "browser": {"actions": actions, "viewports": [360, 390, 1280]}}

    def source(self):
        title = escape(self.title)
        disclosures = "\n".join(
            f'<details id="faq-{number}"><summary>{escape(question)}</summary><p>{escape(answer)}</p></details>'
            for number, (question, answer) in enumerate(self.entries, 1)
        )
        return {
            "index.html": f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><link rel="stylesheet" href="app.css"></head>
<body><main><h1>{title}</h1>
{disclosures}
</main></body></html>
""",
            "app.css": ENTRY_FORM_STYLE + """
details { border-block-end: 1px solid #b7c8e5; padding: .75rem 0; overflow-wrap: anywhere; }
summary { cursor: pointer; font-weight: 600; }
""",
        }


def parse_native_faq(goal):
    match = _FAQ.fullmatch(goal)
    if match is None:
        return None
    _, first, second, first_answer, second_answer = (field.strip() for field in match.groups())
    if not all((first, second, first_answer, second_answer)) or first.casefold() == second.casefold():
        return None
    return NativeFAQ(match["title"].strip().capitalize() + " FAQ", ((first, first_answer), (second, second_answer)))

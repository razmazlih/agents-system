"""Optional output instructions for the final conversation reply."""

import re

from orchestration.delivery_intent import delivery_intent


_VISUAL_REQUEST = re.compile(
    r"\b(?:charts?|plots?|graphs?|tables?|visuali[sz]e|visuali[sz]ation|diagrams?|"
    r"comparisons?|compare|metrics|data analysis|performance (?:assessment|analysis|summary)|"
    r"work plan|process flow|simulators?|simulation|calculators?|break[ -]even|payback)\b"
    r"|תרשי[םמ]|גרף|גרפים|טבל[הת]|השוו?אה|השווה|מדדים|ניתוח נתונים|הערכת ביצועים|"
    r"תוכ?נית עבודה|סימולצי[הי]|סימולטור|נקודת איזון|החזר השקעה|המחשה",
    re.IGNORECASE,
)

_OPTIONAL_VISUAL = """When a chart, comparison, plan or scenario genuinely clarifies this reply,
and the requested output format and length allow it, answer in complete ordinary Markdown first.
Then optionally append one final fenced relay-visual block with a JSON object under 4096 characters.
Always keep the explanation, sources, units and caveats in the preceding prose.
Do not invent numbers or present proposed steps as completed. Omit the block if the data are inadequate.
The top-level object requires version:1, type and title. Use only the fields for its chosen type:
- bars: items [{label,value}], up to 8 comparable nonnegative numbers in the stated unit.
- kpi: items [{label,value,detail?}], up to 4, value is text, number or null when unavailable.
- table: columns [label], up to 6; rows [[cell]], up to 12, with text, number or null cells.
- flow: steps [{label,detail?}], up to 8 short descriptions. Explain if it is a proposed plan.
- calculator: calculator is learning, hardware or fallback. The app supplies editable assumptions.
Use the reply's language for labels and title. Keep them under 96 characters, and details and text
cells under 160. Use plain text, finite numbers or null only where allowed. Omit HTML and links.
Open the block with exactly three backticks followed by relay-visual. Close it with three backticks."""


def visual_response_instructions(goal: str) -> str:
    if not _VISUAL_REQUEST.search(goal):
        return ""
    # A definition or explanation may mention a widget as its subject.
    # Do not let presentation schemas become factual context for the answer.
    if delivery_intent(goal).discussion and not re.search(
            rf"(?:\b(?:as|with|using|in) (?:a |an )?|(?:בעזרת |באמצעות |כ|ב))(?:{_VISUAL_REQUEST.pattern})",
            goal, re.I):
        return ""
    return _OPTIONAL_VISUAL

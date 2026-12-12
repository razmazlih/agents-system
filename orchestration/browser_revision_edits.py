"""Recognize literal presentation edits to a verified static page."""

from html import escape, unescape
from html.parser import HTMLParser
import re


_CHANGE = re.compile(
    r'\s*(?:in the same app,\s*)?change the (?:visible )?(?:main )?heading from '
    r'(?P<old>[^.!?<>"\r\n]{1,72}?) to (?P<new>[^.!?<>"\r\n]{1,72})[.!]?'
    r'(?:\s+(?P<keep>keep [^.!?<>\r\n]{1,135})[.!]?)?\s*',
    re.I,
)
_EXTRA_CHANGE = re.compile(r"\b(?:add|remove|delete|change|replace|instead|also|except|new)\b", re.I)
_ADD_FOOTER = re.compile(
    r'\s*(?:(?:in the same (?:page|app)|באותו עמוד),?\s*)?'
    r'(?:(?:add|append) (?:a |an )?footer (?:with (?:the )?text|saying)|'
    r'(?:הוסף|הוסיפו|תוסיף) (?:בסוף העמוד )?(?:כותרת תחתונה|פוטר) עם הטקסט)'
    r'\s+["“״]([^"”״<>\r\n]{1,160})["”״][.!]?'
    r'(?:\s+((?:keep|preserve|שמור על|שמרו על) [^.!?<>\r\n]{1,155})[.!]?)?\s*',
    re.I,
)
_ADDITIONAL_EDIT = re.compile(r"\b(?:הוסף|הסר|החלף|שנה|תוסיף|תסיר|תחליף|תשנה|במקום|חוץ)\b")


def heading_change(goal):
    match = _CHANGE.fullmatch(goal)
    if match is None or _EXTRA_CHANGE.search(match["keep"] or ""):
        return None
    old, new = (match[key].strip() for key in ("old", "new"))
    if not old or not new or old == new or re.search(r"\b(?:and|then)\b", new, re.I):
        return None
    return old, new


class _Heading(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.offsets = [0, *(match.end() for match in re.finditer("\n", source))]
        self.starts = []
        self.ends = []

    def handle_starttag(self, tag, attrs):
        if tag == "h1":
            row, column = self.getpos()
            self.starts.append(self.offsets[row - 1] + column + len(self.get_starttag_text()))

    def handle_endtag(self, tag):
        if tag == "h1":
            row, column = self.getpos()
            self.ends.append(self.offsets[row - 1] + column)


def edit_heading(source, old, new):
    parser = _Heading(source)
    try:
        parser.feed(source)
        parser.close()
    except AssertionError:
        return None
    if len(parser.starts) != 1 or len(parser.ends) != 1 or parser.starts[0] >= parser.ends[0]:
        return None
    start, end = parser.starts[0], parser.ends[0]
    current = source[start:end]
    if "<" in current or unescape(current).strip() != old:
        return None
    return source[:start] + escape(new) + source[end:]


def footer_addition(goal):
    match = _ADD_FOOTER.fullmatch(goal)
    if match is None or _EXTRA_CHANGE.search(match[2] or "") or _ADDITIONAL_EDIT.search(match[2] or ""):
        return None
    return match[1].strip() or None


class _FooterLocation(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.offsets = [0, *(match.end() for match in re.finditer("\n", source))]
        self.body_ends = []
        self.has_footer = False

    def handle_starttag(self, tag, attrs):
        if tag == "footer":
            self.has_footer = True

    def handle_endtag(self, tag):
        if tag == "body":
            row, column = self.getpos()
            self.body_ends.append(self.offsets[row - 1] + column)


def append_footer(source, text):
    parser = _FooterLocation(source)
    try:
        parser.feed(source)
        parser.close()
    except AssertionError:
        return None
    if parser.has_footer or len(parser.body_ends) != 1:
        return None
    position, = parser.body_ends
    return source[:position] + f'\n<footer>{escape(text)}</footer>\n' + source[position:]


_COLOR_VALUE = r"#[a-f0-9]{6}|[a-z ]{3,24}?"
_BACKGROUND = re.compile(
    rf"\s*(?:in the same app,\s*)?(?:(?:change|set) the (?:page |app )?background(?: color)? to "
    rf"(?P<set_color>{_COLOR_VALUE})|(?:give (?:this|the) app|give (?:this|the) page) (?:a|an) "
    rf"(?P<give_color>{_COLOR_VALUE}) (?:page |app )?background)[.!]?"
    r"(?:\s+(?P<keep>keep [^.!?<>\r\n]{1,135})[.!]?)?\s*",
    re.I,
)
_COLOR_NAMES = {"pale gold": "#eee8aa", "ivory": "#fffff0", "lavender": "#e6e6fa", "alice blue": "#f0f8ff"}


def background_change(goal):
    match = _BACKGROUND.fullmatch(goal)
    if match is None or _EXTRA_CHANGE.search(match["keep"] or ""):
        return None
    color = (match["set_color"] or match["give_color"]).strip().casefold()
    return color if color.startswith("#") else _COLOR_NAMES.get(color)


def _background_rule(color):
    if not color or not re.fullmatch(r"#[a-f0-9]{6}", color):
        raise ValueError("A literal background edit requires a six-digit color")
    rgb = [int(color[start:start + 2], 16) / 255 for start in (1, 3, 5)]
    linear = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4 for value in rgb]
    luminance = sum(value * weight for value, weight in zip(linear, (.2126, .7152, .0722), strict=True))
    text = "#071a3a" if luminance >= .2 else "#ffffff"
    return f"\nhtml {{ background-color: {color}; color: {text}; }}\n"


def edit_background(source, color, previous_color=None):
    if previous_color:
        source = source.removesuffix(_background_rule(previous_color))
    return source + _background_rule(color)

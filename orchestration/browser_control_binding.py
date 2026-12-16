"""Bind literal button checks and reconcile unambiguous IDs in generated markup."""

from collections import Counter, defaultdict
from html import unescape
from html.parser import HTMLParser
import re

from orchestration.source_actions import QUOTED_EXAMPLE


_ID = r"[A-Za-z][A-Za-z0-9_-]{0,63}"
_HASH_ID = re.compile(rf"#({_ID})(?![\w-])")
_LITERAL_ID = re.compile(rf"""\bid\s*=\s*['"]?#?({_ID})(?![\w-])""", re.I)
_TEMPLATE = re.compile(r"\{\{|\{%|<%|\$\{|<\?")
_ATTRIBUTE = re.compile(r"""\s+([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")
_IDREFS = {"for", "aria-activedescendant", "aria-controls", "aria-describedby", "aria-details",
           "aria-errormessage", "aria-flowto", "aria-labelledby", "aria-owns"}
_CLICK = {"click", "click_expect_change", "fill_click_read_number"}

# Scope grouped fields to the noun. A nearby button or result is not an input.
_FIELD_ID = rf"#{_ID}(?![\w-])"
_LISTED_FIELDS = re.compile(
    rf"\b(?:text|number|numeric|search) (?:inputs|fields):? +"
    rf"(?P<ids>{_FIELD_ID}(?:(?:, *(?:and )?| and ){_FIELD_ID}){{1,19}})", re.I,
)
_ENTRY_FIELD = re.compile(
    r"\b(?:(?:text|number|numeric|search) (?:input|field)|text ?box|"
    r"ו?ה?(?:שדה|תיבת) (?:קלט|חיפוש|טקסט)|"
    r"(?:type|enter|fill) (?:[^.?!:;#,\n]{1,48} )?in(?:to)?|"
    r"(?:הקלד|הקלידי|הזן|הזיני) (?:[^.?!:;#,\n]{1,48} )?ב[־-]?) *"
    rf"(?P<id>{_FIELD_ID})", re.I,
)
_SUBMIT_FIELD = re.compile(
    rf"\b(?:add|save|submit) [\w -]{{1,48}} (?:in|from) (?P<id>{_FIELD_ID}) "
    rf"(?:with|using) (?:the )?(?P<button>{_FIELD_ID} button|button {_FIELD_ID})\b", re.I,
)
_LIVE_FIELD = re.compile(
    rf"\b(?:as|while) (?:I|you|the user) types? in(?:to)? (?P<id>{_FIELD_ID})", re.I,
)
_PAINT = re.compile(r"\b(?:background|paint|color|colour|shade|border|רקע|צבע)\b", re.I)
_HEX_COLOR = re.compile(r"#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})")
_SKIP_FIELD = re.compile(
    r"\b(?:do not|don't|not|without|no|disabled|readonly|read[- ]only|hidden|"
    r"אל|לא|בלי|ללא|לקריאה בלבד|מוסתר)\b", re.I,
)


def _active_clauses(goal):
    for clause in re.split(r"[.!?;\n]", QUOTED_EXAMPLE.sub("…", goal)):
        if "#" in clause and not _SKIP_FIELD.search(clause):
            yield clause


def interface_ids(goal):
    """Keep user-named DOM locators distinct from IDs proposed by the implementation."""
    return list(dict.fromkeys(
        token[0] for clause in _active_clauses(goal) for token in _HASH_ID.finditer(clause)
        if not (_PAINT.search(clause) and _HEX_COLOR.fullmatch(token[0]))
    ))[:20]


def submission_targets(goal):
    """Pairs explicitly connected by a submit instruction in the same clause."""
    return {(match["id"], _HASH_ID.search(match["button"])[0])
            for clause in _active_clauses(goal) for match in _SUBMIT_FIELD.finditer(clause)}


def input_targets(goal):
    """Return literal editable field IDs and any with an explicit live event."""
    editable, live = set(), set()
    for clause in _active_clauses(goal):
        for group in _LISTED_FIELDS.finditer(clause):
            editable.update("#" + name for name in _HASH_ID.findall(group["ids"]))
        for pattern in (_ENTRY_FIELD, _SUBMIT_FIELD):
            for match in pattern.finditer(clause):
                if _PAINT.search(match[0]) and _HEX_COLOR.fullmatch(match["id"]):
                    continue
                editable.add(match["id"])
        live.update(match["id"] for match in _LIVE_FIELD.finditer(clause))
    return editable | live, live


def offer_control_ids(goal, labels):
    """Give a new page a shared ID vocabulary when captions need transliteration."""
    if (not labels or _HASH_ID.search(goal) or _LITERAL_ID.search(goal)
            or all(label.isascii() for label in labels)
            or any(not label or len(label) > 64 or not label.isprintable() for label in labels)
            or len({label.casefold() for label in labels}) != len(labels)):
        return {}
    return {f"#control-{index}": name for index, name in enumerate(sorted(labels), 1)}


_TEXT_BUTTON = re.compile(
    r"""button:(?:has-text|text-is)\((?P<quote>["'])(?P<label>[^"'\\\[\]\x00-\x1f\x7f]{1,64})(?P=quote)\)"""
)


def named_button_selector(selector, required):
    """Resolve only exact operator captions in a proposed Playwright button locator.

    New pages can adopt a CSS selector before any markup exists. The caller
    must also check visible text and the actual interaction in the browser.
    """
    match = _TEXT_BUTTON.fullmatch(selector)
    if match and match["label"] in required:
        label = match["label"]
        return f'button[aria-label="{label}"]', label
    return selector, None


class _ButtonMarkup(HTMLParser):
    CDATA_CONTENT_ELEMENTS = (*HTMLParser.CDATA_CONTENT_ELEMENTS, "iframe", "xmp", "noembed", "noframes")

    def __init__(self, content):
        super().__init__()
        self.line_starts = [0, *(match.end() for match in re.finditer("\n", content))]
        self.ids = Counter()
        self.tags = []
        self.buttons = {}
        self.captions = Counter()
        self.indirect = set()
        self.current_button = None
        self.caption = []
        self.inline_style = []
        self.foreign_depth = 0
        self.unsafe = False

    def handle_starttag(self, tag, attrs):
        if tag in {"svg", "math"}:
            self.foreign_depth += 1
        if (tag in {"template", "noscript", "plaintext"}
                or any(re.match(r"(?:on[a-z]|[:@]|v-|x-|ng-)", name) for name, _ in attrs)):
            self.unsafe = True
        fields = dict(attrs)
        identifier = fields.get("id")
        if identifier:
            self.ids[identifier] += 1
        if sum(name == "id" for name, _ in attrs) > 1:
            self.unsafe = True
        line, column = self.getpos()
        self.tags.append((self.line_starts[line - 1] + column, self.get_starttag_text(), fields))
        if tag == "button" and not self.foreign_depth:
            if self.current_button is not None:
                self.unsafe = True
            self.current_button = (identifier or "") if "is" not in fields else ""
            if fields.keys() & {"disabled", "hidden", "inert", "aria-label", "aria-labelledby", "aria-hidden",
                                "aria-disabled", "role"}:
                self.indirect.add(identifier)
            self.caption = []

    def handle_startendtag(self, tag, attrs):
        if tag == "button":
            self.unsafe = True
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in {"svg", "math"}:
            self.foreign_depth = max(0, self.foreign_depth - 1)
        if tag == "button" and not self.foreign_depth and self.current_button is not None:
            self.buttons[self.current_button] = text = "".join(self.caption).strip()
            self.captions[" ".join(text.casefold().split())] += 1
            self.current_button = None

    def handle_data(self, data):
        if self.cdata_elem == "script" and data.strip():
            self.unsafe = True
        if self.cdata_elem == "style":
            self.inline_style.append(data)
        if self.current_button is not None:
            self.caption.append(data)


def _safe_button_markup(content):
    if not content or _TEMPLATE.search(content):
        return None
    markup = _ButtonMarkup(content)
    try:
        markup.feed(content)
        markup.close()
    except (AssertionError, ValueError):
        return None
    return None if markup.unsafe or markup.current_button is not None else markup


def has_observed_button_caption(content, selector, observed):
    """Match a visible browser observation to a single literal button in this draft."""
    if not observed or not _HASH_ID.fullmatch(selector) or not (markup := _safe_button_markup(content)):
        return False
    identifier = selector[1:]
    return markup.ids[identifier] == 1 and markup.buttons.get(identifier) == observed


def retained_button_ids(content, labels):
    """Match only user-named buttons. The browser must still check each caption and effect."""
    if not labels or not (markup := _safe_button_markup(content)):
        return {}
    identifiers = Counter(identifier.casefold() for identifier in markup.ids.elements())
    requested = Counter(" ".join(label.casefold().split()) for label in labels)
    matches = {}
    for identifier, text in markup.buttons.items():
        label = " ".join(text.casefold().split())
        if (text in labels and text.isprintable() and 0 < len(text) <= 64
                and markup.captions[label] == requested[label] == 1
                and identifier not in markup.indirect and re.fullmatch(_ID, identifier)
                and identifiers[identifier.casefold()] == 1):
            matches["#" + identifier] = text
    return matches


def _value_spans(markup, old, new):
    """Return exact source spans for the ID and related literal references."""
    changes = []
    literal_reference = re.compile(rf"(?<!\S){re.escape(old)}(?!\S)")
    for offset, tag, fields in markup.tags:
        relevant = {name: value for name, value in fields.items()
                    if value and (name == "id" and value == old
                                  or name in _IDREFS and old in value.split())}
        if any(old in _HASH_ID.findall(value) for name, value in fields.items()
               if value and name not in relevant):
            return None
        for attr in _ATTRIBUTE.finditer(tag):
            name = attr[1].lower()
            if name not in relevant:
                continue
            group = next((i for i in (2, 3, 4) if attr[i] is not None), None)
            if group is None or unescape(attr[group]) != relevant.pop(name):
                return None
            updated = literal_reference.sub(new, attr[group])
            if updated == attr[group]:
                return None
            # An HTML entity could hide an additional occurrence in the same value.
            if old in unescape(updated).split():
                return None
            start = offset + attr.start(group)
            changes.extend((start + token.start(), start + token.end(), new)
                           for token in literal_reference.finditer(attr[group]))
        if relevant:
            return None
    return changes


def normalize_generated_button_ids(content, actions, goal):
    """Change case only when the planned click and exact caption identify one button."""
    used = defaultdict(set)
    captions = defaultdict(set)
    clicked = set()
    for action in actions:
        for key, selector in action.items():
            if key.endswith("selector") and isinstance(selector, str):
                for identifier in _HASH_ID.findall(selector):
                    used[identifier.casefold()].add(identifier)
        kind = action.get("type")
        selector = action.get("control_selector" if kind == "fill_click_read_number" else "selector", "")
        if not isinstance(selector, str) or not re.fullmatch(rf"#{_ID}", selector):
            continue
        identifier = selector[1:]
        if kind in _CLICK:
            clicked.add(identifier)
        if kind == "expect_text_exact" and action.get("text"):
            captions[identifier].add(action["text"])
    if not clicked.intersection(captions):
        return content

    markup = _safe_button_markup(content)
    if not markup or any(count > 1 for count in markup.ids.values()):
        return content
    actual = defaultdict(list)
    for identifier in markup.ids:
        actual[identifier.casefold()].append(identifier)
    explicit = {identifier.casefold()
                for identifier in (*_HASH_ID.findall(goal), *_LITERAL_ID.findall(goal))}
    inline_style = "".join(markup.inline_style)
    style_ids = {*_HASH_ID.findall(inline_style), *_LITERAL_ID.findall(inline_style)}
    changes = []
    for target in sorted(clicked.intersection(captions)):
        folded = target.casefold()
        matches = actual[folded]
        if folded in explicit or len(matches) != 1 or len(used[folded]) != 1:
            continue
        old = matches[0]
        caption = markup.buttons.get(old)
        if old == target or not re.fullmatch(_ID, old) or old in style_ids or not caption or captions[target] != {caption}:
            continue
        changes.extend(_value_spans(markup, old, target) or [])
    for start, end, replacement in sorted(changes, reverse=True):
        content = content[:start] + replacement + content[end:]
    return content

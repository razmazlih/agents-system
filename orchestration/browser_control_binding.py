"""Cross-check controls on newly staged pages before the browser contract is frozen."""

from collections import Counter, defaultdict
from html import unescape
from html.parser import HTMLParser
import re


_ID = r"[A-Za-z][A-Za-z0-9_-]{0,63}"
_HASH_ID = re.compile(rf"#({_ID})(?![\w-])")
_LITERAL_ID = re.compile(rf"""\bid\s*=\s*['"]?#?({_ID})(?![\w-])""", re.I)
_TEMPLATE = re.compile(r"\{\{|\{%|<%|\$\{|<\?")
_ATTRIBUTE = re.compile(r"""\s+([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")
_IDREFS = {"for", "aria-activedescendant", "aria-controls", "aria-describedby", "aria-details",
           "aria-errormessage", "aria-flowto", "aria-labelledby", "aria-owns"}
_CLICK = {"click", "click_expect_change", "fill_click_read_number"}

# This is a conservative hint for construction, never proof that JavaScript
# works. Restrict it to literal, directly dereferenced field lookups. Optional
# chaining, aliases and dynamically created inputs belong to the browser.
_DYNAMIC_FIELDS = re.compile(
    r"""<\s*(?:input|textarea|select)\b|\bcreateElement\s*\(\s*(?!['"\x60])"""
    r"""|\bcreateElement\s*\(\s*['"\x60](?:input|textarea|select)\b"""
    r"""|\b(?:createElementNS|cloneNode|write|insertAdjacentElement)\s*\(""", re.I,
)
_READ_FIELD = re.compile(
    r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\x60(?:\\.|[^\x60\\])*\x60"""
    rf"""|\bdocument\s*\.\s*(?:getElementById\s*\(\s*['"]({_ID})|querySelector\s*\(\s*['"]#({_ID}))"""
    r"""['"]\s*\)\s*\.\s*(?:value|valueAsNumber|checked)\b""", re.S,
)


def static_field_reads(script):
    """Return a bounded set of literal IDs or None for potentially dynamic input fields."""
    if _DYNAMIC_FIELDS.search(script):
        return None
    names = {match[1] or match[2] for match in _READ_FIELD.finditer(script) if match[1] or match[2]}
    return tuple(sorted(names)) if len(names) <= 8 else None


class _ButtonMarkup(HTMLParser):
    CDATA_CONTENT_ELEMENTS = (*HTMLParser.CDATA_CONTENT_ELEMENTS, "iframe", "xmp", "noembed", "noframes")

    def __init__(self, content):
        super().__init__()
        self.line_starts = [0, *(match.end() for match in re.finditer("\n", content))]
        self.ids = Counter()
        self.tags = []
        self.buttons = {}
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
            self.buttons[self.current_button] = "".join(self.caption).strip()
            self.current_button = None

    def handle_data(self, data):
        if self.cdata_elem == "script" and data.strip():
            self.unsafe = True
        if self.cdata_elem == "style":
            self.inline_style.append(data)
        if self.current_button is not None:
            self.caption.append(data)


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
    if _TEMPLATE.search(content):
        return content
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

    markup = _ButtonMarkup(content)
    try:
        markup.feed(content)
        markup.close()
    except (AssertionError, ValueError):
        return content
    if markup.unsafe or markup.current_button is not None or any(count > 1 for count in markup.ids.values()):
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

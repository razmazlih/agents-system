"""Derive browser checks from literal content requested for a read-only page."""

from html import escape, unescape
import re


_TITLE = re.compile(
    r'\b(?:(?:the )?(?:page )?(?:title|main heading) (?:should be|must be|is)|'
    r'כותרת (?:העמוד|הדף) (?:צריכה להיות|תהיה|היא))\s+([^.!?;\r\n]{1,100})[.!?;]', re.I,
)
_HEADING = re.compile(
    r'\b(?:(?:a |the )?section (?:headed|titled)|(?:מקטע|חלק) (?:שכותרתו|בכותרת))'
    r'\s+([^.!?;\r\n]{1,100})[.!?;]', re.I,
)
_MUTATION = re.compile(
    r'\b(?:interactive|click|button|submit|input|calculator|form|filter|save|database|log in|sign in|'
    r'accounts?|checkout|upload|download|toggle|sort|search|play|אינטראקטיבי|כפתור|לחצן|טופס|'
    r'סינון|חיפוש|שמירה|התחברות)\b', re.I,
)
_HOURS = re.compile(
    r'\b((?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+'
    r'\d{1,2}:\d{2}\s*(?:[–—-]|to)\s*\d{1,2}:\d{2})\b',
    re.I,
)
_QUOTED_VISIBLE = re.compile(
    r'\b(?:show|display|include|הצג|הציגו|כלול)\s+(?:the text\s+|את הטקסט\s+)?'
    r'["“״]([^"”״\r\n]{1,140})["”״]', re.I,
)
_EXCLUSION = re.compile(r"\b(?:omit|without|do not|don't|exclude|hide|אל תציג|הסתר|בלי|ללא)\b", re.I)
_HEBREW = re.compile(r"\b(?:בעברית|in Hebrew)\b", re.I)
_RTL = re.compile(r"\b(?:מימין לשמאל|right.to.left|rtl)\b", re.I)
_TEXT_ELEMENT = r"(<{tag}\b[^>]*>)([^<>]*)(</{tag}\s*>)"
_SECTION_HEADING = re.compile(r"<(h2|p|div|span|section)\b([^<>]*)>([^<>]*)</\1\s*>", re.I)
_SECTION_MARKER = re.compile(r"""\s+data-relay-section\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.I)
_MARKED_MAIN = re.compile(r"(<main\b[^<>]*>)(?:(?!<main\b|</main\s*>).)*</main\s*>", re.I | re.S)
_VIEWPORT = re.compile(r"""<meta\b(?=[^<>]*\bname\s*=\s*(?:"viewport"|'viewport'|viewport\b))[^<>]*>""", re.I)
_DEVICE_WIDTH = re.compile(r"""\bcontent\s*=\s*(?:"[^"]*\bwidth=device-width\b[^"]*"|'[^']*\bwidth=device-width\b[^']*')""", re.I)
_VIEWPORT_TAG = '<meta name="viewport" content="width=device-width, initial-scale=1">'
_TITLE_AT_DEVICE_WIDTH = 'head:has(meta[name="viewport"][content*="width=device-width"]) title'


def _section_selector(number):
    return f'main h2[data-relay-section="{number}"]'


def literal_page_plan(goal):
    if (not re.search(r"\b(?:build|create|make|design|בנה|בנו|צור|צרו|עצב|הכן)\b", goal, re.I)
            or _MUTATION.search(goal) or _EXCLUSION.search(goal)):
        return None
    titles = [match.strip(' "“”״') for match in _TITLE.findall(goal)]
    headings = [match.strip(' "“”״') for match in _HEADING.findall(goal)]
    details = list(dict.fromkeys([*_HOURS.findall(goal), *_QUOTED_VISIBLE.findall(goal)]))
    if (len(titles) != 1 or len(headings) > 3 or len(set(headings)) != len(headings)
            or len(details) > 4 or not all(titles + headings + details)):
        return None
    attrs = ('[lang|="he"]' if _HEBREW.search(goal) else "") + ('[dir="rtl"]' if _RTL.search(goal) else "")
    heading = f"html{attrs} h1" if attrs else "h1"
    actions = [["expect_text_exact", heading, titles[0]], ["expect_text_exact", _TITLE_AT_DEVICE_WIDTH, titles[0]]]
    actions.extend(["expect_text_exact", _section_selector(number), text]
                   for number, text in enumerate(headings, 1))
    actions.extend(["expect_text", "main", text] for text in details)
    if _RTL.search(goal):
        actions.extend([["expect_direction", "body", "rtl"], ["expect_direction", "main", "rtl"]])
    return {
        "design": ("Render the requested title as the main heading and the literal page content inside main. "
                   "Use h2 for each requested section heading and set the data-relay-section attribute from its check. "
                   "Declare UTF-8 and a device-width viewport."),
        "source_files": ["index.html", "app.css"],
        "browser": {"server": "static", "viewports": [360, 390, 1280], "actions": actions},
    }


def repair_literal_page_content(goal, source):
    plan = literal_page_plan(goal)
    if plan is None:
        return None
    actions = plan["browser"]["actions"]
    result = source
    wanted_attrs = {}
    if _HEBREW.search(goal):
        wanted_attrs["lang"] = "he"
    if _RTL.search(goal):
        wanted_attrs["dir"] = "rtl"
    if wanted_attrs:
        def localize_root(match):
            attributes = match[1]
            for name, value in wanted_attrs.items():
                attributes = re.sub(rf"""\s+{name}\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", "", attributes, flags=re.I)
                attributes += f' {name}="{value}"'
            return f"<html{attributes}>"

        result = re.sub(r"<html\b([^<>]*)>", localize_root, result, count=1, flags=re.I)
        charset = re.compile(r"""(<meta\s+charset\s*=\s*)(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.I)
        if charset.search(result):
            result = charset.sub(lambda match: match[1] + '"utf-8"', result, count=1)
        else:
            result = re.sub(r"<head\b[^>]*>", lambda match: match[0] + '\n    <meta charset="utf-8">',
                            result, count=1, flags=re.I)
    viewport = _VIEWPORT.search(result)
    if viewport is None:
        result = re.sub(r"<head\b[^>]*>", lambda match: match[0] + "\n    " + _VIEWPORT_TAG,
                        result, count=1, flags=re.I)
    elif not _DEVICE_WIDTH.search(viewport[0]):
        result = result[:viewport.start()] + _VIEWPORT_TAG + result[viewport.end():]
    for (_, _, expected), tag in zip(actions[:2], ("h1", "title"), strict=True):
        pattern = re.compile(_TEXT_ELEMENT.format(tag=tag), re.I)
        if len(pattern.findall(result)) == 1:
            result = pattern.sub(lambda match: match[1] + escape(expected) + match[3], result)
        elif not re.search(rf"<{tag}\b", result, re.I):
            parent = "body" if tag == "h1" else "head"
            opening = re.compile(rf"<{parent}\b[^>]*>", re.I)
            if len(opening.findall(result)) == 1:
                result = opening.sub(lambda match: match[0] + f"\n    <{tag}>{escape(expected)}</{tag}>", result)
    if not re.search(r"<main\b", result, re.I):
        body = re.compile(r"(<body\b[^>]*>)(.*?)(</body\s*>)", re.I | re.S)
        if len(body.findall(result)) == 1:
            result = body.sub(lambda match: f"{match[1]}\n    <main>{match[2]}</main>\n{match[3]}", result)
    if len(re.findall(r"<main\b", result, re.I)) > 1:
        def restore_main_landmark(match):
            opening = match[1]
            if not _SECTION_MARKER.search(opening):
                return match[0]
            attributes = _SECTION_MARKER.sub("", opening)[5:]
            content = re.sub(r"</main\s*>$", "", match[0][len(opening):], flags=re.I)
            return f"<section{attributes}{content}</section>"

        result = _MARKED_MAIN.sub(restore_main_landmark, result)
    main_pattern = re.compile(r"(<main\b[^>]*>)(.*?)(</main\s*>)", re.I | re.S)
    if len(main_pattern.findall(result)) == 1:
        def restore_details(match):
            body = re.sub(r"<h2\b[^>]*>", lambda tag: _SECTION_MARKER.sub("", tag[0]), match[2], flags=re.I)
            for number, text in enumerate(_HEADING.findall(goal), 1):
                text = text.strip(' "“”״')
                matches = [row for row in _SECTION_HEADING.finditer(body) if unescape(row[3]).strip() == text]
                if len(matches) == 1:
                    element, = matches
                    attributes = _SECTION_MARKER.sub("", element[2])
                    if element[1].casefold() == "section":
                        heading = (f'<section{attributes}><h2 data-relay-section="{number}">'
                                   f'{element[3]}</h2></section>')
                    else:
                        heading = f'<h2{attributes} data-relay-section="{number}">{element[3]}</h2>'
                    body = body[:element.start()] + heading + body[element.end():]
                elif not matches:
                    body += f'\n        <h2 data-relay-section="{number}">{escape(text)}</h2>'
            visible_text = unescape(re.sub(r"<[^>]*>", " ", body))
            for kind, _, text in actions[2:]:
                if kind == "expect_text" and text not in visible_text:
                    body += f"\n        <p>{escape(text)}</p>"
            return match[1] + body + match[3]

        result = main_pattern.sub(restore_details, result)
    return result if result != source else None

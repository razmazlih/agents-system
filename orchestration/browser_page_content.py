"""Derive browser checks from literal content requested for a read-only page."""

from html import escape, unescape
import re


_TITLE = re.compile(r'\b(?:the )?(?:page )?(?:title|main heading) (?:should be|must be|is)\s+([^.!?;\r\n]{1,100})[.!?;]', re.I)
_HEADING = re.compile(r'\b(?:a |the )?section (?:headed|titled)\s+([^.!?;\r\n]{1,100})[.!?;]', re.I)
_MUTATION = re.compile(
    r'\b(?:interactive|click|button|submit|input|calculator|form|filter|save|database|log in|sign in|'
    r'accounts?|checkout|upload|download|toggle|sort|search|play)\b', re.I,
)
_HOURS = re.compile(
    r'\b((?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+'
    r'\d{1,2}:\d{2}\s*(?:[–—-]|to)\s*\d{1,2}:\d{2})\b',
    re.I,
)
_QUOTED_VISIBLE = re.compile(r'\b(?:show|display|include)\s+(?:the text\s+)?["“]([^"”\r\n]{1,140})["”]', re.I)
_EXCLUSION = re.compile(r"\b(?:omit|without|do not|don't|exclude|hide)\b", re.I)
_TEXT_ELEMENT = r"(<{tag}\b[^>]*>)([^<>]*)(</{tag}\s*>)"


def literal_page_plan(goal):
    if (not re.search(r"\b(?:build|create|make|design)\b", goal, re.I)
            or _MUTATION.search(goal) or _EXCLUSION.search(goal)):
        return None
    titles = [match.strip(' "“”') for match in _TITLE.findall(goal)]
    headings = [match.strip(' "“”') for match in _HEADING.findall(goal)]
    details = list(dict.fromkeys([*_HOURS.findall(goal), *_QUOTED_VISIBLE.findall(goal)]))
    if len(titles) != 1 or len(headings) > 3 or len(details) > 4 or not all(titles + headings + details):
        return None
    actions = [["expect_text_exact", "h1", titles[0]], ["expect_text_exact", "title", titles[0]]]
    actions.extend(["expect_text", "main", text] for text in headings + details)
    return {
        "design": "Render the requested title as the main heading and the literal page content inside main.",
        "source_files": ["index.html", "app.css"],
        "browser": {"server": "static", "actions": actions},
    }


def repair_literal_page_content(goal, source):
    plan = literal_page_plan(goal)
    if plan is None:
        return None
    actions = plan["browser"]["actions"]
    result = source
    for _, tag, expected in actions[:2]:
        pattern = re.compile(_TEXT_ELEMENT.format(tag=tag), re.I)
        if len(pattern.findall(result)) == 1:
            result = pattern.sub(lambda match: match[1] + escape(expected) + match[3], result)
    main_pattern = re.compile(r"(<main\b[^>]*>)(.*?)(</main\s*>)", re.I | re.S)
    sections = {text.strip(' "“”') for text in _HEADING.findall(goal)}
    if len(main_pattern.findall(result)) == 1:
        def restore_details(match):
            body = match[2]
            visible_text = unescape(re.sub(r"<[^>]*>", " ", body))
            for _, _, text in actions[2:]:
                if text not in visible_text:
                    tag = "h2" if text in sections else "p"
                    body += f"\n        <{tag}>{escape(text)}</{tag}>"
            return match[1] + body + match[3]

        result = main_pattern.sub(restore_details, result)
    return result if result != source else None

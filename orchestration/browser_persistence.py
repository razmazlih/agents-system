"""Require a checked nondefault state after the requested page reload."""

import re


_REQUEST = re.compile(
    r"(?:^|[.!?;]\s*|\band\s+)(?:keep|retain|preserve|persist|restore(?=\s+(?:the\s+)?saved\b))\s+"
    r"(?:(?!\b(?:but|until|unless|except)\b)[^.!?;]){1,125}?\b(?:after|across|through)\s+(?:(?:a|the)\s+)?"
    r"(?:refresh(?:ing)?|reload(?:ing)?)(?:\s+the\s+page)?\b"
    r"|(?:^|[.!?;]\s*)(?:שמור|שמרו|השאר|השאירו|שחזר)\s+[^.!?;]{1,120}?"
    r"(?:אחרי|לאחר)\s+(?:רענון|טעינה מחדש)",
    re.I,
)


def asks_for_page_replay(goal):
    return bool(_REQUEST.search(goal))


def add_page_replay(browser, *, limit):
    """Replay a submitted value before the following action can change it."""
    actions = browser["actions"]
    if checks_changed_state_after_reload(browser) or len(actions) > limit:
        return browser
    sample = ""
    for index, action in enumerate(actions):
        kind = action["type"]
        if kind == "fill":
            sample = action["text"].strip()
        elif kind == "click" and sample and index + 1 < len(actions):
            observed = actions[index + 1]
            if (observed["type"] == "expect_text_exact" and observed["text"] == sample
                    and len(actions) + 1 <= limit):
                actions = [*actions[:index], {
                    "type": "click_expect_change", "selector": action["selector"],
                    "result_selector": observed["selector"], "text": sample,
                }, *actions[index + 2:]]
                break
            sample = ""
        elif kind == "click_expect_change":
            if sample and action["text"] == sample and len(actions) + 2 <= limit:
                observed = {"type": "expect_text_exact", "selector": action["result_selector"], "text": sample}
                break
            sample = ""
        elif kind != "expect_text_exact":
            sample = ""
    else:
        return browser
    replay = [{"type": "navigate", "path": browser["path"]}, observed]
    return dict(browser, actions=[*actions[:index + 1], *replay, *actions[index + 1:]])


def checks_changed_state_after_reload(browser):
    """Match the latest checked mutation to a nondefault value after navigation."""
    page = browser.get("path", "/")
    initial = {}
    candidate = None
    replay = None
    started = False
    for action in browser["actions"]:
        kind = action["type"]
        if kind == "click_expect_change":
            started = True
            replay = None
            selector, text = action["result_selector"], action["text"]
            candidate = ((selector, text) if text.strip() and initial.get(selector) != text else None)
        elif kind in {"click", "fill", "type_text", "fill_click_read_number"}:
            started = True
            candidate = replay = None
        elif kind == "navigate":
            replay = candidate if action["path"] == page else None
            candidate = None
        elif kind == "expect_text_exact":
            observation = action["selector"], action["text"]
            if replay == observation:
                return True
            if not started:
                initial[observation[0]] = observation[1]
    return False

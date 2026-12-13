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
# Bind a stated storage outcome directly to the reload. A separate instruction
# to display something after a refresh is not a promise to retain a mutation.
_DECLARATION = re.compile(
    r"\b(?:(?:persists?|(?:be|is|are|remain|remains|stay|stays)\s+(?:saved|retained|preserved|stored))"
    r"\s+(?:even\s+)?(?:after|across|through)|survives?)"
    r"\s+(?:(?:a|the)\s+)?(?:page\s+)?(?:refresh(?:es|ing)?|reload(?:s|ing)?)\b"
    r"|\b[וש]?(?:יי?שמרו?|תי?שמר(?:נה)?|נשמר(?:ים|ות|ת)?)\s+(?:גם\s+)?(?:אחרי|לאחר)\s+(?:רענון|טעינה מחדש)\b",
    re.I,
)
_NEGATED = re.compile(
    r"\b(?:no|not|never|without|cannot|[וש]?(?:לא|אין|אינ[הוםן]|בלי|ללא|אסור))\b|n['’]t\b", re.I,
)
_DISPLAY_EACH_IN_LIST = re.compile(r"\b(?:show|display|render)\s+each\b[^.!?;]{1,85}\bin\s+(?:a|the)\s+list\b", re.I)
_CUSTOM_LIST_ORDER = re.compile(
    r"\b(?:sort\w*|alphabetic\w*|order(?:ed)? by|reverse|newest|oldest|filter\w*|replac\w*)\b", re.I,
)


def asks_for_page_replay(goal):
    if _REQUEST.search(goal):
        return True
    for clause in re.split(r"[.!?;,]", goal):
        match = _DECLARATION.search(clause)
        if match and not _NEGATED.search(clause, 0, match.start()):
            return True
    return False


def lost_state_after_reload(actions, checks, number):
    """Find a successful assertion of the same value before the failed reload replay."""
    failed = actions[number - 1]
    if failed["type"] != "expect_text_exact" or not failed["text"].strip():
        return None
    witness = None
    replay = None
    for index, (action, check) in enumerate(zip(actions[:number - 1], checks[1:number]), 1):
        if not check["passed"]:
            return None
        kind = action["type"]
        if kind == "navigate":
            replay = {"verified_action": witness, "reload_action": index, "path": action["path"]} if witness else None
            witness = None
        elif kind in {"click", "click_expect_change", "fill", "type_text", "set_checked", "fill_click_read_number"}:
            replay = witness = None
        selector = action.get("result_selector") if kind == "click_expect_change" else action.get("selector")
        if (kind in {"click_expect_change", "expect_text_exact"} and selector == failed["selector"]
                and action["text"] == failed["text"]):
            witness = index
    return replay


def saved_list_row_checks(scenarios, goal):
    """Identify verified rows for consecutive submissions of distinct text values."""
    if (not scenarios or not asks_for_page_replay(goal) or not _DISPLAY_EACH_IN_LIST.search(goal)
            or _CUSTOM_LIST_ORDER.search(goal)):
        return {}
    button, container, _, first_fields, _ = scenarios[0]
    if len(first_fields) != 1 or container in goal:
        return {}
    field = next(iter(first_fields))
    values = set()
    rows = {}
    exact_witness = False
    for index, (control, result, after, fields, also) in enumerate(scenarios):
        value = fields.get(field, "")
        if (control != button or result != container or set(fields) != {field}
                or not value.strip() or value in values or also):
            break
        values.add(value)
        exact_witness |= after == value
        rows[index] = (f"{container} > li:nth-of-type({index + 1})", value)
    return rows if len(rows) > 1 and exact_witness else {}


def add_page_replay(browser, *, limit):
    """Replay a submitted value before the following action can change it."""
    actions = browser["actions"]
    if checks_changed_state_after_reload(browser) or len(actions) > limit:
        return browser
    # If a plan already checks a derived value on both sides of reload,
    # require the click itself to change it. Keep the exact replay intact.
    for index in range(len(actions) - 3):
        click, after, navigation, replay = actions[index:index + 4]
        if (click["type"] == "click" and after["type"] == "expect_text_exact"
                and after["text"].strip() and replay == after and navigation["type"] == "navigate"
                and navigation["path"] == browser["path"]):
            transition = {"type": "click_expect_change", "selector": click["selector"],
                          "result_selector": after["selector"], "text": after["text"]}
            return dict(browser, actions=[*actions[:index], transition, *actions[index + 2:]])
    # A form can display any submitted field. Track only the latest fill per
    # selector and never reuse a value across a separate mutation/navigation.
    fields = {}
    for index, action in enumerate(actions):
        kind = action["type"]
        if kind == "fill":
            fields[action["selector"]] = action["text"].strip()
        elif kind == "click" and fields and index + 1 < len(actions):
            observed = actions[index + 1]
            if (observed["type"] == "expect_text_exact" and observed["text"]
                    and observed["text"] in fields.values()
                    and len(actions) + 1 <= limit):
                actions = [*actions[:index], {
                    "type": "click_expect_change", "selector": action["selector"],
                    "result_selector": observed["selector"], "text": observed["text"],
                }, *actions[index + 2:]]
                break
            fields.clear()
        elif kind == "click_expect_change":
            if action["text"] and action["text"] in fields.values() and len(actions) + 2 <= limit:
                observed = {"type": "expect_text_exact", "selector": action["result_selector"], "text": action["text"]}
                break
            fields.clear()
        elif kind != "expect_text_exact":
            fields.clear()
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
        elif kind in {"click", "fill", "type_text", "set_checked", "fill_click_read_number"}:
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

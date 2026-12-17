"""Validate browser state across retained revisions and page reloads."""

import re

from orchestration.reports import InvalidReport


def _exact_observations(browser):
    """Map identical interaction prefixes and targets to exact text assertions.

    A click with an embedded assertion and a click followed by an exact read
    observe the same state. Stop at unknown actions. Inputs never leave this
    comparison and an initial page open is distinct from a subsequent reload.
    """
    prefix = []
    for index, action in enumerate(browser.get("actions", ())):
        kind = action["type"]
        if kind == "navigate" and not index and action.get("path") == browser.get("path", "/"):
            continue
        if kind == "click_expect_change":
            prefix.append(("click", action["selector"]))
            selector = action["result_selector"]
        elif kind == "expect_text_exact":
            selector = action["selector"]
        elif kind == "click":
            prefix.append(("click", action["selector"]))
            continue
        elif kind in ("fill", "type_text"):
            prefix.append((kind, action["selector"], action["text"]))
            continue
        elif kind == "expect_text":
            continue
        else:
            break
        # A partial read or a rendered list can permit multiple spellings.
        if not action.get("text_parts") and "\n" not in action["text"]:
            yield (tuple(prefix), selector), action["text"]


def _observed_pairs(retained, controls):
    """Capture repeated relationships without sending prior strings or test cases.

    Use only isolated, exactly checked clicks. Never infer a rule from one
    example, mix in a form's data or extrapolate an observed effect as proof.
    """
    observations = {}
    repeats = set()
    for previous in retained:
        exact = dict(_exact_observations(previous))
        for (prefix, target), after in exact.items():
            if (not prefix or prefix[-1][0] != "click" or prefix[-1][1] not in controls
                    or any(action != prefix[-1] for action in prefix)
                    or not re.fullmatch(r"#[a-zA-Z][a-zA-Z0-9_-]{0,63}", target)):
                continue
            before = exact.get((prefix[:-1], target))
            if before is not None:
                key = (prefix[-1][1], target)
                observations.setdefault(key, set()).add((before, after))
                opening = exact.get(((), target))
                if (len(prefix) == 2 and opening is not None and opening != after
                        and before == after and key[0] != target):
                    repeats.add(key)
    return observations, repeats


def stable_results(retained, controls):
    """Keep exact text local. Offer a reference only for repeated, convergent effects."""
    if not retained or any(plan.get("server") != "static" or plan.get("path", "/") != "/"
                           or plan.get("entry") != retained[0].get("entry") for plan in retained):
        return {}
    results = {}
    observations, repeats = _observed_pairs(retained, controls)
    for key, pairs in observations.items():
        outputs = {after for _, after in pairs}
        if key in repeats and len(pairs) == 2 and len(outputs) == 1:
            results[key] = outputs.pop()
    return results


def restore_results(browser, refs, required, *, evidence=(), goal=""):
    """Bind the new transitions to the same verified parent as the replay."""
    actions = browser.get("actions")
    if not isinstance(actions, list):
        raise InvalidReport("Supply the new interactions and a return to the retained controls")
    resolved = []
    pending = set(refs)
    seen = set()
    for row in actions:
        if isinstance(row, list) and row[:1] == ["click_expect_previous"]:
            if (len(row) != 3 or not all(isinstance(s, str) for s in row)
                    or browser.get("path", "/") != "/" or tuple(row[1:]) not in refs):
                raise InvalidReport("Choose a retained control and result pair on the same page")
            if seen:
                pending.discard(tuple(row[1:]))
            row = ["click_expect_change", row[1], row[2], refs[tuple(row[1:])]]
        else:
            if (not isinstance(row, list) or len(row) != 4 or not all(isinstance(s, str) for s in row)
                    or row[0] != "click_expect_change" or tuple(row[1:3]) not in required):
                raise InvalidReport("Use a new effect or an exact retained reference")
            # Never strip punctuation, infer a label from the implementation
            # or let an ambiguous prose suffix drive a source repair. Quoted
            # literals, standalone values and direct instructions are distinct.
            label = row[3]
            if (label not in goal and re.search(r"\w\w\.$", label)
                    and any(item.get("category") == "decision" and item.get("trust") in ("user_recorded", "user_approved")
                            and item["excerpt"].endswith(" " + label) for item in evidence)):
                raise InvalidReport(
                    "The proposed label includes the period ending a longer project decision. "
                    "Separate the literal display value from the final sentence delimiter. "
                    "Exclude that final period unless explicitly required. Keep the same controls.")
            seen.add(tuple(row[1:3]))
        resolved.append(row)
    if seen != required or pending:
        raise InvalidReport("Show each new effect and test each retained control after a new effect")
    return dict(browser, actions=resolved)


def prior_click_states(retained, controls):
    """Index complete, exact displays along one isolated click path, starting at open.

    Only the control, selectors and available step numbers may reach the planner.
    No form values, draft text, extrapolated states or unrelated mounts.
    """
    if len(controls) != 1 or not retained:
        return {}
    button, = controls
    states = {}
    for plan in retained:
        if (plan.get("server") != "static" or plan.get("entry") != retained[0].get("entry")
                or plan.get("path", "/") != "/" or any(
                    a["type"] not in {"click", "click_expect_change", "expect_text", "expect_text_exact"}
                    for a in plan["actions"])):
            return {}
        for (prefix, target), value in _exact_observations(plan):
            if (any(action != ("click", button) for action in prefix)
                    or not re.fullmatch(r"#[a-zA-Z][a-zA-Z0-9_-]{0,63}", target) or target == button):
                return {}
            display = states.setdefault(str(len(prefix)), {})
            if display.setdefault(target, value) != value:
                return {}
    opening = states.get("0", {})
    if (not 1 <= len(opening) <= 4 or len(states) < 3
            or any(set(states.get(str(i), ())) != set(opening) for i in range(len(states)))
            or len({tuple(sorted(s.items())) for s in states.values()}) != len(states)):
        return {}
    return states


def observed_form_spacing(browser, form):
    """Describe repeated steps in a verified single-field response without exposing samples."""
    if len(form["fields"]) != 1 or not form.get("result"):
        return None
    field, = form["fields"]
    output = form["result"]
    selectors = {"fill": field, "click": form["submit"], "click_expect_change": form["submit"],
                 "expect_text_exact": output}
    for step in browser["actions"]:
        if (step["type"] not in selectors or step.get("selector") != selectors[step["type"]] or step.get("text_parts")
                or step.get("result_selector", output) != output):
            return None
    samples = {}
    for (chain, target), text in _exact_observations(browser):
        if not chain:
            continue
        if (target != output or len(chain) % 2 or chain[-2][0] != "fill" or chain[-1][0] != "click"):
            return None
        value = chain[-2][2]
        if not re.fullmatch(r"0|[1-9][0-9]{0,3}", value):
            continue
        if not re.fullmatch(r"0|[1-9][0-9]{0,3}", text):
            return None
        x, y = int(value), int(text)
        if samples.setdefault(x, y) != y:
            return None
    points = sorted(samples.items())
    changes, transitions = [], []
    for (x, y), (next_x, next_y) in zip(points, points[1:]):
        delta = [next_x - x, next_y - y]
        if delta == [1, 1]:
            transitions.append(next_x)
        elif delta[1] != 0:
            return None
        changes.append(delta)
    gaps = {b - a for a, b in zip(transitions, transitions[1:])}
    if len(gaps) != 1 or 1 in gaps:
        return None
    return {"input": field, "output": output, "ordered_input_output_deltas": changes,
            "input_distance_between_unit_increases": gaps.pop()}


def repeated_effects(retained, controls):
    observations, _ = _observed_pairs(retained, controls)
    effects = []
    for (control, target), pairs in observations.items():
        if len({before for before, _ in pairs}) < 2:
            continue
        effect = {"control": control, "output": target}
        if all(re.fullmatch(r"-?[0-9]{1,5}", value) for pair in pairs for value in pair):
            offsets = {int(after) - int(before) for before, after in pairs}
            if len(offsets) == 1:
                effect["observed_change_per_click"] = offsets.pop()
        if len(pairs) == 2 and all(a != b and (b, a) in pairs for a, b in pairs):
            effect["reversed_after_second_click"] = True
        if len(effect) > 2:
            effects.append(effect)
    return effects[:4]


def replay_conflict(browser, retained):
    """Identify the conflicting phase without publishing any prior answers."""
    for previous in retained:
        if (previous.get("entry") != browser.get("entry") or previous.get("server") != browser.get("server")
                or previous.get("path", "/") != browser.get("path", "/")
                or not set(previous.get("viewports", (390, 1280))).intersection(browser.get("viewports", (390, 1280)))):
            continue
        facts = dict(_exact_observations(previous))
        for key, value in _exact_observations(browser):
            if key in facts and facts[key] != value:
                return "interaction" if key[0] else "opening"
    return None


_REQUEST = re.compile(
    r"(?:^|[.!?;]\s*|\band\s+)(?:keep|retain|preserve|persist|restore(?=\s+(?:the\s+)?saved\b))\s+"
    r"(?:(?!\b(?:but|until|unless|except)\b)[^.!?;]){1,125}?\b(?:after|across|through)\s+(?:(?:a|the)\s+)?"
    r"(?:refresh(?:ing)?|reload(?:ing)?)(?:\s+the\s+page)?\b"
    r"|(?:^|[.!?;]\s*)(?:ת?שמור|שמרו|השאר|השאירו|שחזר|"
    r"(?:יש|צריך|נדרש)\s+(?:(?:(?!(?:לא|בלי|אל|ללא|אסור)\b)[א-ת׳'״-]+\s+){1,6}ו)?לשמור)\s+"
    r"(?:(?!\b(?:אבל|אלא|עד|ו?לא|שלא|בלי|ללא)\b)[^.!?;]){1,120}?"
    r"(?:(?:אחרי|לאחר)\s+(?:רענון|טעינה מחדש)"
    r"|\b(?:ו?על|כולל)\s+ה?שמירה\s+ב(?:רענון|טעינה מחדש)(?=\s*(?:[.!;,]|גם\b|$)))"
    r"|(?:^|[.!?;]\s*)(?:(?!(?:no|not|never|without|\w+n['’]t)\b)[\w'’-]+\s+){1,7}"
    r"(?:persists?|survives?|remains? (?:saved|available)|is (?:saved|retained)|are (?:saved|retained))\s+"
    r"(?:(?:after|across|through)\s+)?(?:(?:a|the|page)\s+){0,2}(?:refresh|reload)(?:ing|es|s)?\b"
    r"|(?:^|[.!?;]\s*)(?:(?!(?:לא|ללא|בלי|אין|אסור|אל|שלא|אינ[הוםן]?)\b)[א-ת׳'״-]+\s+){1,6}"
    r"(?:(?:נשמר|[ית]י?שמר|[ית]י?שאר)(?:ים|ות|ת|ו)?|(?:צרי(?:ך|כה|כים|כות)|חייב(?:ת|ים|ות)?)\s+להי?שמר)"
    r"\s+(?:גם\s+)?(?:(?:אחרי|לאחר)\s+(?:רענון|טעינה מחדש)"
    r"|ב(?:רענון|טעינה מחדש)(?:\s+ה(?:דף|עמוד))?(?=\s*(?:[.!;,]|$))"
    r"|(?:כש|אם\s+)מרעננים\s+את\s+ה(?:דף|עמוד)\b)"
    r"|(?:^|[.!;]\s*)(?:גם\s+)?(?:אחרי|לאחר)\s+(?:רענון|טעינה מחדש)(?:\s+ה(?:דף|עמוד))?\s+"
    r"(?:יש|צריך)\s+(?:להציג|לראות|לשחזר)\s+את\s+ה(?:מצב|ערך)\s+האחרון(?=\s*(?:[.!;]|$))",
    re.I,
)
_DISPLAY_EACH_IN_LIST = re.compile(r"\b(?:show|display|render)\s+each\b[^.!?;]{1,85}\bin\s+(?:a|the)\s+list\b", re.I)
_CUSTOM_LIST_ORDER = re.compile(
    r"\b(?:sort\w*|alphabetic\w*|order(?:ed)? by|reverse|newest|oldest|filter\w*|replac\w*)\b", re.I,
)


def asks_for_page_replay(goal):
    return bool(_REQUEST.search(goal))


def requests_storage_fallback(goal):
    """A contingency for denied storage is a separate behavior from restoring after refresh."""
    return bool(re.search(
        r"\b(?:(?:without|no|denied|disabled|blocked|unavailable) (?:access to )?(?:browser |local ?|web )?storage|"
        r"(?:local ?|web |browser )?storage (?:is )?(?:denied|disabled|blocked|unavailable|fails)|"
        r"(?:ללא|בלי|בהיעדר) (?:גישה ל)?אחסון|(?:ה)?אחסון (?:חסום|אינו זמין|לא זמין))\b",
        goal, re.I))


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


def _changed_display(actions):
    """Locate the latest noninitial value on a button-only, single-output path."""
    changes = [a for a in actions if a["type"] == "click_expect_change"]
    if not changes:
        return None
    target = changes[0]["result_selector"]
    controls = {a["selector"] for a in actions if a["type"] in {"click", "click_expect_change"}}
    if target in controls:
        return None
    initial = current = witness = None
    for index, action in enumerate(actions):
        if action["type"] == "expect_text_exact":
            if action["selector"] in controls:
                continue
            if action["selector"] != target or not action["text"].strip():
                return None
            if initial is None:
                initial = current = action["text"]
            elif action["text"] != current:
                return None
        elif action["type"] == "click" and initial is not None and index + 1 < len(actions):
            # Plain setup and boundary clicks are allowed only with their own
            # exact read. They cannot establish a change or supply a witness.
            after = actions[index + 1]
            if after["type"] != "expect_text_exact" or after["selector"] != target:
                return None
            current = after["text"]
        elif (action["type"] == "click_expect_change" and action["result_selector"] == target
              and initial is not None and action["text"].strip() and action["text"] != current):
            current = action["text"]
            if current != initial:
                witness = index, {"type": "expect_text_exact", "selector": target, "text": current}
        else:
            return None
    return witness


def add_page_replay(browser, *, limit):
    """Replay a submitted value before the following action can change it."""
    actions = browser["actions"]
    if checks_changed_state_after_reload(browser) or len(actions) > limit:
        return browser
    # A generated plan can already contain both exact assertions, but no
    # proof that the preceding click changed the page. Retain the asserted
    # value, order and reload. Require a fresh pre-click sample as well.
    for index in range(len(actions) - 3):
        click, after, navigation, repeated = actions[index:index + 4]
        if (click["type"] == "click" and after["type"] == "expect_text_exact"
                and after["text"].strip() and after["selector"] != click["selector"]
                and navigation == {"type": "navigate", "path": browser["path"]} and after == repeated):
            changed = dict(click, type="click_expect_change", result_selector=after["selector"], text=after["text"])
            candidate = dict(browser, actions=[*actions[:index], changed, *actions[index + 2:]])
            if checks_changed_state_after_reload(candidate):
                return candidate
    # Never infer persistence from source code or discard any existing action.
    # The requested reload must replay a changed, independently specified value.
    if (browser.get("server") == "static" and len(actions) + 2 <= limit
            and (witness := _changed_display(actions))):
        index, observed = witness
        reload = {"type": "navigate", "path": browser["path"]}
        return dict(browser, actions=[*actions[:index + 1], reload, observed, *actions[index + 1:]])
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

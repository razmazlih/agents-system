"""Grade an Auto chat build and follow-up from the exact downloaded expense app."""

import asyncio
import json
import secrets
from time import monotonic

from execution.browser import BrowserCheck, check_browser
from scripts import accept_website as website
from scripts.accept_development import services
from scripts.accept_repository_model import observe_run
from scripts.static_preview import fetch_static_preview, project_preview_scope


BUILD = """אני רוצה שתיצור לי מערכת לניהול הוצאות.
מסור יישום סטטי שעובד ללא רשת ובדיוק בשלושה קבצים: index.html, styles.css ו-app.js.
יש להוסיף, לערוך ולמחוק הוצאות ולחשב סכום מדויק כולל אגורות. הנתונים נשמרים אחרי טעינה מחדש
בפתיחה עצמאית של התוצר, ובתצוגה מקדימה ללא אחסון יש לעבוד עם זיכרון זמני.
השתמש בבוררים הבאים לצורך בדיקה עצמאית: #description לתיאור, #amount לסכום ו-#save לשמירה,
#expenses לרשימה, ובכל שורה כפתורי .edit ו-.delete. כל שורת הוצאה תהיה ילד ישיר של #expenses,
בלי כותרות או רכיבים קבועים בתוכו. אם משתמשים בטבלה, המזהה #expenses יהיה על ה-tbody.
הצג סכום מספרי בלבד בשתי ספרות אחרי
הנקודה ב-#total. עריכה טוענת את ההוצאה לטופס הקיים. שמור על סדר הוספת השורות.
אפשר להשתמש בדוגמה הבאה בתכנית בדיקת הדפדפן: הוספת 1.25 ו-2.50 נותנת 3.75.
לאחר שינוי ההוצאה הראשונה ל-1.75 הסכום הוא 4.25, וגם אחרי טעינה מחדש.
לאחר מחיקת ההוצאה הראשונה נשאר 2.50. בדוק תיאור בתוך #expenses וסכום מדויק בתוך #total."""

FOLLOW_UP = """תוסיף אפשרות חיפוש למערכת שבנית.
הוסף שדה #search לסינון מיידי לפי תיאור ההוצאה, בהתאמה חלקית ללא תלות ברישיות.
שמור על כל ההתנהגות הקודמת, שמות הבוררים ונתוני ההוצאות. אין צורך בחבילות או בקבצים נוספים.
בתכנית בדיקת הדפדפן אפשר להוסיף שתי הוצאות בתיאורים Coffee beans ו-Bus fare.
בכל אירוע input בשדה #search יש לרענן מיד את הרשימה, גם בלי ללחוץ על כפתור.
אחרי מילוי FFE, ודא ש-Coffee beans מופיע בבורר #expenses > :only-child כדי לבדוק
שההוצאה האחרת מוסתרת. ניקוי שדה החיפוש מחזיר את שתי ההוצאות."""


def fill(selector, text):
    return {"type": "fill", "selector": selector, "text": text}


def click(selector):
    return {"type": "click", "selector": selector}


def exact(selector, text):
    return {"type": "expect_text_exact", "selector": selector, "text": text}


def challenge(*, search=False):
    first, second = (f"{prefix}-{secrets.token_hex(6)}" for prefix in ("Oak", "Spruce"))
    amounts = [125 + secrets.randbelow(600), 840 + secrets.randbelow(400), 170 + secrets.randbelow(950)]
    small, large, updated = amounts
    if updated == small:
        updated += 1  # An unchanged edit cannot prove the edited amount was saved.

    def money(cents):
        return f"{cents // 100}.{cents % 100:02}"

    actions = [
        fill("#description", first), fill("#amount", money(small)), click("#save"),
        fill("#description", second), fill("#amount", money(large)),
        {"type": "click_expect_change", "selector": "#save", "result_selector": "#total",
         "text": money(small + large)},
        exact("#total", money(small + large)),
        click("#expenses .edit"), fill("#amount", money(updated)), click("#save"),
        exact("#total", money(updated + large)),
        {"type": "navigate", "path": "/"},
        exact("#total", money(updated + large)),
        click("#expenses .delete"),
        exact("#total", money(large)),
        {"type": "expect_text", "selector": "#expenses", "text": second},
        {"type": "navigate", "path": "/"},
        exact("#total", money(large)),
    ]
    checks = [BrowserCheck(actions=actions)]
    if search:
        checks.append(BrowserCheck(actions=[
            *actions[:6],
            fill("#search", second[-6:].upper()),
            {"type": "expect_text", "selector": "#expenses > :only-child", "text": second},
            fill("#search", first[1:7].upper()),
            {"type": "expect_text", "selector": "#expenses > :only-child", "text": first},
            fill("#search", second[1:10].upper()),
            {"type": "expect_text", "selector": "#expenses > :only-child", "text": second},
            fill("#search", ""),
            {"type": "expect_text", "selector": "#expenses > :first-child", "text": first},
            {"type": "expect_text", "selector": "#expenses > :nth-child(2):last-child", "text": second},
        ]))
    return checks


def grade(sandbox, files, checks, policies=None):
    outcomes = []
    exams = [(files, check) for check in checks]
    # The app must also work with storage denied. Keep all edits, totals and
    # deletion checks, omitting only navigation and duplicate post-reload reads.
    actions = checks[0].model_dump()["actions"]
    transient = [row for i, row in enumerate(actions) if row["type"] != "navigate"
                 and (not i or actions[i - 1]["type"] != "navigate")]
    exams.append((files, BrowserCheck(actions=transient)))
    if policies is not None:
        protected = {**files, "site_grade.py": website.POLICY_SERVER, "policy.json": json.dumps(policies).encode()}
        exams.extend((protected, check.model_copy(update={"server": "python", "entry": "site_grade.py"}))
                     for check in checks)
    for snapshot, check in exams:
        browser, _ = check_browser(sandbox, snapshot, check)
        if check.server == "python":
            website.need(browser.get("isolated_backend") is True, "isolated_delivery_policy_check")
        kinds = ["http_status", *(action.type for action in check.actions), "responsive"]
        website.need(browser["passed"] and browser["error"] is None, "expense_browser_behavior_failed")
        website.need([row["width"] for row in browser["viewports"]] == check.viewports, "expense_viewports_missing")
        for view in browser["viewports"]:
            website.need(view["status"] == 200 and 0 < (view["document_width"] or 0) <= view["width"]
                         and [row["type"] for row in view["checks"]] == kinds
                         and all(row["passed"] for row in view["checks"]), "expense_browser_evidence_incomplete")
        outcomes.append({"checks_per_width": len(kinds), "widths": check.viewports, "server": check.server})
    return outcomes


async def attempt(root, sandbox, model_settings, model, observation, *, provenance, run_seconds):
    """Exercise the same conversation twice, retaining evidence even when a turn fails."""
    observation["turns"] = turns = []
    async with services(root, sandbox, model_settings=model_settings, client_role="OPERATOR",
                        pinned_model=model) as (api, delivery):
        (await api.get("/api/readiness")).raise_for_status()
        project = "expenses-acceptance"
        (await api.post("/api/projects", json={"id": project, "title": "Expenses acceptance"})).raise_for_status()
        base = f"/api/projects/{project}/conversations"
        created = (await api.post(base, json={"title": "Expenses acceptance"})).raise_for_status().json()
        chat = f"{base}/{created['id']}"
        previous = None
        previous_publication = None
        project_scope = None
        for name, goal in (("build", BUILD), ("search", FOLLOW_UP)):
            started = monotonic()
            turn = {"turn": name, "submitted": False}
            turns.append(turn)
            try:
                response = await api.post(chat + "/messages", json={"prompt": goal, "mode": "auto"})
                turn["http_status"] = response.status_code
                body = response.json()
                if response.status_code != 202:
                    turn["terminal_code"] = body.get("code")
                    raise website.Failed("expense_turn_rejected")
                turn.update(submitted=True, strategy=body["strategy"])
                observation["submitted"] = True
                route = f"{chat}/runs/{body['id']}"
                run, events = await observe_run(api, route, timeout=run_seconds, receipt=turn)
                turn["strategy"] = run["strategy"]
                website.need(run["strategy"] == "engineering", "expense_goal_not_routed_to_engineering")
                website.need(run["status"] == "completed", "expense_turn_not_completed")
                turn.update(provenance(run, events, model))
                result = run["result"]
                website.need(result["verification"]["status"] == "passed", "expense_completion_gate_not_passed")
                artifact = result["delivery"]
                publication = delivery.last_preview
                builds = (await api.get(f"/api/projects/{project}/engineering/builds")).raise_for_status().json()
                project_scope = project_preview_scope(project, created["id"], body["id"], run, events,
                                                      builds["builds"], prior=project_scope)
                files, policies = await fetch_static_preview(artifact, publication, project, project_scope)
                turn["preview_policy"] = "isolated_storage" if policies is not None else "opaque"
                website.need(artifact["parent_revision"] == (previous["revision"] if previous else None),
                             "expense_revision_parent_mismatch")
                if previous:
                    website.need(artifact["source_sha256"] != previous["source_sha256"], "expense_revision_did_not_change")
                    await fetch_static_preview(previous, previous_publication, project, project_scope)
                    turn["previous_download_preserved"] = True
                turn["artifact"] = {key: artifact[key] for key in
                                    ("revision", "parent_revision", "source_sha256", "sha256", "bytes")}
                previous = artifact
                previous_publication = publication
                turn["browser"] = await asyncio.to_thread(grade, sandbox, files, challenge(search=name == "search"),
                                                          policies)
            finally:
                turn["wall_seconds"] = round(monotonic() - started, 3)
    return {"verified_turns": len(turns)}

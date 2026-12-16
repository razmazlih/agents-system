"""Execute one local page interaction and answer from its browser receipt."""

import re

from execution.browser import BrowserCheck
from execution.protocol import ExecutionError


async def run_local_page(broker, record, target, prompt, emit):
    hebrew = bool(re.search(r"[א-ת]", prompt))
    action = target["action"]
    if action.get("target_required"):
        return _ask_for_page(hebrew)
    if not action:
        answer = ("איזה שדה לשנות? ציין את התווית המדויקת שלו או את המזהה שלו, והשלם פרטים חסרים על הכפתור והתוצאה."
                  if hebrew else "Which field should I change? Give its exact label or ID, along with any missing button or result details.")
        return {"answer": answer, "sources": [], "simulated": False}
    if broker is None or (target["source"] == "preview" and not target["revision"]):
        return _ask_for_page(hebrew)
    check = BrowserCheck(viewports=[1280], require_responsive=False,
                         actions=[{"type": "fill_click_read_number", **action}])
    args = {"check": check.model_dump()}
    if target["revision"]:
        args.update(conversation=target.get("project_scope") or record["conversation"], revision=target["revision"])
    try:
        receipt = await broker.call(record["project"], "browser.check", args)
    except ExecutionError as error:
        if error.code in {"page_target_required", "revision_unavailable"}:
            return _ask_for_page(hebrew)
        raise
    rows = receipt.get("viewports") or []
    checks = rows[0].get("checks", []) if len(rows) == 1 else []
    outcome = checks[1] if len(checks) == 2 else {}
    observation = outcome.get("observation")
    if observation:
        emit({"target": "preview" if target["revision"] else "import",
              "passed": receipt["passed"], **observation})
    if not receipt.get("passed") or not outcome.get("passed") or not observation:
        if outcome.get("failure_reason") in {"selector_missing", "selector_ambiguous"} and not observation:
            return {"answer": ("איזה שדה, כפתור או תוצאה בדף התכוונת לבחור?"
                               if hebrew else "Which field, button, or result on the page should I use?"),
                    "sources": [], "simulated": False}
        raise ExecutionError("page_action_unverified", "The isolated browser could not verify the requested interaction.")
    return {"answer": observation["after"], "browser": observation, "sources": [], "simulated": False}


def _ask_for_page(hebrew):
    return {"answer": ("באיזה דף מורשה להשתמש? אפשר לייבא index.html לפרויקט או לפתוח תצוגה מקדימה שמורה בשיחה."
                       if hebrew else "Which approved page should I use? Import index.html into this project or open a saved preview in this conversation."),
            "sources": [], "simulated": False}

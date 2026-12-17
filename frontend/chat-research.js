import { plannedTeam } from "./strength.js";
import { api, t } from "./app.js";
import { el } from "./dom.js";
import { approvalCard } from "./integration-approvals.js";
import { decisionLabel } from "./integration-view.js";

export function webReviewPanel(approval, project, isAdmin, signal) {
  const decide = (id, approve) => api(
    "projects/" + encodeURIComponent(project) + "/integrations/approvals/" + encodeURIComponent(id) + "/decision",
    "POST", {approve}, signal);
  return el("section", {class:"chat-approval", "aria-label":t("Web research", "בדיקה באינטרנט")},
    approvalCard(approval, isAdmin, decide, undefined, true));
}

export function webActivity(detail) {
  const labels = {
    search: t("Searching", "מחפש ב־"),
    fetch: t("Reading", "קורא מתוך"),
    synthesize: t("Preparing the answer", "מכין תשובה מהמקורות"),
  };
  return el("span", {class: "chat-web-activity", "data-stage": detail.stage},
    el("span", {}, labels[detail.stage]),
    detail.host ? el("bdi", {class: "chat-web-host", dir: "ltr", title: detail.host}, detail.host) : null);
}

export function researchPlan(run, caps) {
  if (run.strategy !== "research") return null;
  const approval = run.plan?.approval;
  const search = run.plan?.web_search;
  return el("div", {class: "plan-content"},
    el("p", {class: "plan-mode"}, t("Web research", "מחקר באינטרנט")),
    plannedTeam(t, run, caps),
    search && run.status !== "cancelled" ? el("p", {class:"muted"}, search.arguments?.sources?.length
      ? t("Automatic link reading", "קריאה אוטומטית של קישורים")
      : t("Automatic web search", "חיפוש אוטומטי באינטרנט"), " · ", decisionLabel(search.status)) : null,
    run.status === "cancelled" && search ?
      el("p", {class:"muted"}, t("Search stopped. Requests already sent cannot be recalled.",
        "החיפוש נעצר. אי אפשר לבטל פניות שכבר נשלחו.")) : null,
    run.status === "cancelled" && approval && approval.status !== "invalidated" ?
      el("p", {class:"muted"}, t("Chat stopped. Requests already sent cannot be recalled. Check Integrations for the final receipt.",
        "השיחה נעצרה. אי אפשר להחזיר בקשות שכבר נשלחו. התוצאה הסופית מופיעה באינטגרציות.")) : null,
    approval ? el("p", {class: "muted"}, el("bdi", {}, approval.integration), " · ", decisionLabel(approval.status)) : null);
}

function budgetReason(reason) {
  switch (reason) {
    case "task_calls": return t("This task reached its model call limit.", "המשימה הגיעה למכסת הקריאות למודל.");
    case "task_time": return t("This task ran out of time.", "הזמן שהוקצה למשימה נגמר.");
    case "task_tokens": return t("This task has too few tokens left for the next call.",
      "במשימה הזו לא נשארו מספיק טוקנים לקריאה הבאה למודל.");
    case "task_cost": return t("The next call would exceed the task cost limit.",
      "הקריאה הבאה הייתה חורגת ממגבלת העלות של המשימה.");
    case "context_fit": return t("The required context and evidence could not fit in one model request.",
      "לא היה מקום לכל ההקשר והראיות הנחוצים בבקשה אחת למודל.");
    case "decision_limit": return t("This step reached its attempt limit.", "השלב הגיע למספר הניסיונות המרבי.");
    case "usage_reservation": return t("The model reported more usage than was reserved for this call.",
      "המודל דיווח על שימוש שחורג מהמכסה שהוקצתה לקריאה הזו.");
    default: return null;
  }
}

function recoveryError(error, resumable) {
  const {checked_candidates, repair_attempts, strategy_switches} = error.recovery;
  const reasons = {
    no_progress: t("Repairs stopped making progress toward passing the required checks.",
      "ניסיונות התיקון הפסיקו לקדם את התוצר לקראת מעבר הבדיקות הנדרשות."),
    check_limit: t("The verification limit was reached before a draft passed the required checks.",
      "מכסת האימות נוצלה לפני שנמצאה טיוטה שעוברת את הבדיקות הנדרשות."),
    repair_limit: t("The repair limit was reached before a draft passed the required checks.",
      "מכסת התיקונים נוצלה לפני שנמצאה טיוטה שעוברת את הבדיקות הנדרשות."),
    deadline: t("The run reached its execution deadline during recovery.", "זמן הביצוע תם במהלך ההתאוששות."),
    budget_exhausted: budgetReason(error.reason) ||
      t("The run used its available budget during recovery.", "ההרצה ניצלה את התקציב הזמין במהלך ההתאוששות."),
  };
  const reason = error.code === "checks_failed" ? error.reason : error.code;
  const counts = [checked_candidates, repair_attempts, strategy_switches].every(n => Number.isSafeInteger(n) && n >= 0)
    ? t(`Drafts checked (${checked_candidates}) · Repair attempts (${repair_attempts}) · Strategy changes (${strategy_switches}).`,
        `טיוטות שנבדקו (${checked_candidates}) · ניסיונות תיקון (${repair_attempts}) · שינויי אסטרטגיה (${strategy_switches}).`)
    : "";
  const strategies = ["",
    t("Recovery switched to source inspection and targeted repair.", "ההתאוששות עברה לחקירת הקוד ולתיקון ממוקד."),
    t("Recovery switched to targeted repair and then to revising the failing behavior.",
      "ההתאוששות עברה לתיקון ממוקד ואחר כך לשינוי המימוש של ההתנהגות שנכשלה.")];
  const next = resumable ? t("Use Resume run to continue from the saved work.", "אפשר לבחור ״המשך הרצה״ כדי להמשיך מהעבודה שנשמרה.")
    : error.code === "checks_failed" ? t("To try again, send a follow-up with the expected behavior.",
      "לניסיון נוסף, אפשר לשלוח הודעת המשך עם פירוט ההתנהגות הרצויה.")
    : t("Start a new request with a smaller scope.", "אפשר להתחיל בקשה חדשה בהיקף מצומצם יותר.");
  return [Object.hasOwn(reasons, reason) ? reasons[reason]
    : t("The required checks still failed after recovery.", "הבדיקות הנדרשות עדיין נכשלו אחרי ניסיונות ההתאוששות."),
    Number.isInteger(strategy_switches) ? strategies[strategy_switches] : "", counts,
    t("The best draft and its check results are saved in this run.", "הטיוטה הטובה ביותר ותוצאות הבדיקות שלה נשמרו בהרצה."), next]
    .filter(Boolean).join(" ");
}

export function chatError(error, {resumable = false} = {}) {
  if (error?.recovery && ["checks_failed", "budget_exhausted", "deadline"].includes(error.code)) {
    return recoveryError(error, resumable);
  }
  if (error?.code === "budget_exhausted") {
    const reason = budgetReason(error.reason) ||
      t("This run reached its model or time limit.", "ההרצה נעצרה במגבלת השימוש במודל או במגבלת הזמן.");
    return reason + " " + (resumable
      ? t("Choose Resume run to continue.", "אפשר לבחור ״המשך הרצה״ כדי להמשיך.")
      : t("Try a smaller request in this project.", "אפשר לבקש שינוי מצומצם יותר באותו פרויקט."));
  }
  if (error?.code === "deadline" && error.retryable === false) {
    return t("This run used all its execution time. Start a new request with a smaller scope.",
      "ההרצה ניצלה את כל זמן הביצוע. אפשר להתחיל בקשה חדשה בהיקף מצומצם יותר.");
  }
  if (error?.code === "broker_upgrade_required") {
    return t("Restart the local execution broker from the same Relay checkout as the backend.",
      "יש להפעיל מחדש את שירות הביצוע המקומי מאותו עותק של Relay שממנו פועל השרת.");
  }
  if (error?.code === "verification_failed" && error.reason === "response_language") {
    return t("The available models did not produce a reply in the requested language. Try again.",
      "המודלים הזמינים לא הפיקו תשובה בשפה המבוקשת. נסו שוב.");
  }
  if (error?.code === "model_unavailable") {
    switch (error.reason) {
      case "timeout":
        return t("The model did not answer in time. Try again shortly.", "המודל לא ענה בזמן. נסו שוב בעוד רגע.");
      case "invalid_output":
        return t("The model returned an incomplete answer. Try again.", "המודל החזיר תשובה חלקית. נסו שוב.");
      case "out_of_memory":
        return t("The model ran out of memory. Try a shorter request.",
          "למודל נגמר הזיכרון. נסו בקשה קצרה יותר.");
      case "output_limit":
        return t("The model reached its response limit. Try a shorter request.",
          "המודל הגיע למגבלת אורך התשובה. נסו בקשה קצרה יותר.");
      case "thinking_exhausted":
        return t("The model used its reasoning budget before answering. Try a simpler request.",
          "המודל מיצה את זמן החשיבה בלי לענות. נסו בקשה פשוטה יותר.");
    }
  }
  const labels = {
    model_unavailable: t("Inference failed. Check the model service and try again.",
      "ההסקה נכשלה. בדקו את שירות המודלים ונסו שוב."),
    ollama_offline: t("Ollama is unavailable. Start Ollama and try again.", "Ollama אינו זמין. הפעילו את Ollama ונסו שוב."),
    model_not_installed: t("No suitable installed model was found. Check the model inventory and try again.",
      "לא נמצא מודל מותקן מתאים. בדקו את מלאי המודלים ונסו שוב."),
    local_resources: t("The selected model cannot run with the current context or available memory.",
      "המודל שנבחר אינו יכול לרוץ עם חלון ההקשר או הזיכרון הזמין."),
    revision_unavailable: t("The saved revision is unavailable in this workspace.", "הגרסה השמורה אינה זמינה בסביבת העבודה הזאת."),
    revision_storage_unavailable: t("The execution broker cannot open its private revision store.",
      "שירות הביצוע אינו מצליח לפתוח את מאגר הגרסאות הפרטי."),
    revision_capacity: t("The execution broker’s private revision store is full.", "מאגר הגרסאות הפרטי של שירות הביצוע מלא."),
    delivery_capacity: t("Preview capacity is full. Resume after an older link expires.",
      "מכסת התצוגות מלאה. המשיכו את ההרצה אחרי שקישור קודם יפקע."),
    delivery_unavailable: t("The local preview and download service is unavailable. Try again shortly.",
      "שירות התצוגה וההורדה המקומי אינו זמין. נסו שוב בעוד רגע."),
    research_public_question_required: t("No search was sent. Ask one clear public question in a single sentence of up to 360 characters, without personal details.",
      "לא נשלח חיפוש. כתבו את השאלה הציבורית בנפרד, במשפט אחד של עד 360 תווים, בלי פרטים אישיים."),
    research_disabled: t("Public web search is off for this project. You can find the setting in Integrations.",
      "החיפוש באינטרנט כבוי בפרויקט הזה. ההגדרה נמצאת במסך האינטגרציות."),
    research_invalidated: t("The web settings changed. Send the question again to use the current settings.",
      "הגדרות החיפוש השתנו. אפשר לשלוח את השאלה שוב כדי להשתמש בהגדרות העדכניות."),
    research_unavailable: t("Enable a matching Web integration in this project’s Integrations to check the sources.",
      "כדי לבדוק את המקורות, יש להפעיל חיבור אינטרנט מתאים במסך האינטגרציות של הפרויקט."),
    research_search_unavailable: t("DuckDuckGo returned no results. Try the same question again or send a public source link.",
      "DuckDuckGo לא החזיר תוצאות. אפשר לשלוח שוב את אותה שאלה או לצרף קישור ציבורי לבדיקה ישירה."),
    research_sports_unavailable: t("ESPN could not verify the score of the last completed match.",
      "לא הצלחתי לאמת ב־ESPN את תוצאת המשחק האחרון שהסתיים."),
    research_weather_unavailable: t("Open-Meteo could not find a forecast for this city.",
      "לא נמצאה תחזית ב־Open-Meteo לעיר שצוינה."),
    research_no_sources: t("I could not verify an answer from the available sources.",
      "לא הצלחתי לאמת תשובה מהמקורות הזמינים."),
    research_provider_unavailable: t("The search provider is unavailable. I could not verify the answer.",
      "ספק החיפוש אינו זמין ולכן לא הצלחתי לאמת את התשובה."),
    research_provider_http_error: t("The search provider returned an error. I could not verify the answer.",
      "ספק החיפוש החזיר שגיאה ולכן לא הצלחתי לאמת את התשובה."),
    research_timeout: t("The web check timed out before I could verify the answer.",
      "בדיקת המקורות באינטרנט הסתיימה לפני שהצלחתי לאמת את התשובה."),
    research_denied: t("The administrator declined the web check.", "המנהל דחה את הבקשה לבדיקה באינטרנט."),
    research_expired: t("The web check approval expired. Send the question again to retry.",
      "פג תוקף הבקשה לבדיקה באינטרנט. אפשר לשלוח שוב את השאלה."),
  };
  return labels[error?.code] ?? error?.message ?? "";
}

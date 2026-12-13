import { plannedTeam } from "./strength.js";
import { api, t } from "./app.js";
import { el } from "./dom.js";
import { approvalCard } from "./integration-approvals.js";
import { decisionLabel } from "./integration-view.js";

export function updateWebReview(panel, run, project, isAdmin, signal) {
  const approval = run.plan?.approval;
  const pending = run.status === "running" && approval?.capability === "research.run" && approval.status === "pending";
  panel.hidden = !pending;
  if (!pending) {
    if (panel.childElementCount) panel.replaceChildren();
    delete panel.dataset.approvalId;
    return;
  }
  if (panel.dataset.approvalId === approval.id) return;
  panel.dataset.approvalId = approval.id;
  const decide = (id, approve) => api(
    "projects/" + encodeURIComponent(project) + "/integrations/approvals/" + encodeURIComponent(id) + "/decision",
    "POST", {approve}, signal);
  panel.replaceChildren(el("h3", {}, t("Check online sources", "בדיקת מקורות באינטרנט")),
    approvalCard(approval, isAdmin, decide, undefined, true));
  if (approval.integration === "chat-web" && !approval.arguments?.sources?.length) {
    panel.append(el("p", {class: "muted"}, t(
      "An administrator can enable automatic searches for the built-in provider in project Integrations.",
      "כדי לאשר חיפושים עתידיים בספק המובנה, מנהל הפרויקט יכול להפעיל ״חיפוש אוטומטי כשצריך״ במסך האינטגרציות.",
    )));
  }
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
  return el("div", {class: "plan-content"},
    el("p", {class: "plan-mode"}, t("Web research", "מחקר באינטרנט")),
    plannedTeam(t, run, caps),
    approval ? el("p", {class: "muted"}, el("bdi", {}, approval.integration), " · ", decisionLabel(approval.status)) : null);
}

export function chatError(error) {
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
    research_expired: t("The web check approval expired. Send the question again to request approval.",
      "פג תוקף הבקשה לבדיקה באינטרנט. אפשר לשלוח שוב את השאלה כדי לבקש אישור."),
  };
  return labels[error?.code] ?? error?.message ?? "";
}

import { el } from "./dom.js";

const terminalKinds = new Set(["node.completed", "node.failed", "node.cancelled"]);
const stepKinds = new Set(["node.started", "node.retry", "node.skipped", ...terminalKinds]);
const visibleKinds = new Set([
  ...stepKinds, "task.route", "plan.route", "plan.fallback", "run.planned", "run.replanned", "run.stalled", "intent.classified",
  "model.call", "tool.receipt", "report.validation", "context.visual_omitted", "engineering.checked",
  "execution.action",
]);
const limit = 24;
const text = value => typeof value === "string" ? value : "";
const count = value => Number.isFinite(value) && value >= 0 ? value : null;

export function groupTrace(events) {
  const groups = new Map();
  for (const event of events) {
    if (!visibleKinds.has(event.kind)) continue;
    const key = event.detail.node_id || null;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(event);
  }
  return groups;
}

export function observedInterval(events) {
  let started = null;
  let finished = null;
  for (const event of events) {
    const time = Date.parse(event.created_at);
    if (event.kind === "node.started") {
      started = time;
      finished = null;
    }
    if (terminalKinds.has(event.kind) && Number.isFinite(started) && time >= started)
      finished = time;
  }
  return Number.isFinite(finished) ? [started, finished] : null;
}

export function concurrentPairs(groups, nodeIds, comparable = () => true) {
  const pairs = [];
  const intervals = nodeIds.map(id => [id, observedInterval(groups.get(id) ?? [])]);
  for (const [index, [a, left]] of intervals.entries()) {
    if (!left) continue;
    for (const [b, right] of intervals.slice(index + 1)) {
      if (!right || !comparable(a, b)) continue;
      if (Math.min(left[1], right[1]) > Math.max(left[0], right[0])) pairs.push([a, b]);
    }
  }
  return pairs;
}

export function observedParallel(pairs, name, t) {
  if (!pairs.length) return null;
  const title = t("Steps that overlapped", "שלבים שבוצעו בחפיפה");
  return el("details", {class: "execution-trace", "data-plan-section": "parallel"},
    el("summary", {}, title, " · ", String(pairs.length)),
    el("p", {class: "muted"}, t(
      "The latest recorded start and end of each pair overlapped. Model calls may still have run in sequence.",
      "זמני ההתחלה והסיום האחרונים שתועדו בכל זוג חפפו. ייתכן שהקריאות למודלים עדיין בוצעו זו אחר זו.",
    )),
    el("ul", {class: "trace-pairs"}, pairs.map(([a, b]) =>
      el("li", {}, el("bdi", {}, name(a)), " · ", el("bdi", {}, name(b))))));
}

function describe(event, t) {
  const d = event.detail;
  const attempt = count(d.attempt);
  const latency = count(d.latency_ms);
  const timing = latency == null ? "" : t(`${latency} ms`, `${latency} מילישניות`);
  const attemptText = attempt == null ? "" : t(`Attempt ${attempt}`, `ניסיון ${attempt}`);
  const reason = text(d.reason) || text(d.error?.message);
  const detail = (...parts) => parts.filter(Boolean).map(part => `\u2068${part}\u2069`).join(" · ");
  const received = t("Received", "התקבל");
  const failed = t("Failed", "נכשל");
  const nodeLabels = {
    "node.started": t("Step started", "השלב התחיל"),
    "node.retry": t("Retry requested", "התבקש ניסיון חוזר"),
    "node.completed": t("Step completed", "השלב הושלם"),
    "node.failed": t("Step failed", "השלב נכשל"),
    "node.cancelled": t("Step stopped", "השלב נעצר"),
    "node.skipped": t("Step skipped", "השלב דולג"),
  };
  if (stepKinds.has(event.kind))
    return {label:nodeLabels[event.kind], detail:detail(attemptText, reason)};
  switch (event.kind) {
    case "task.route":
      return {label:t("Execution route selected", "נבחר מסלול ביצוע"),
        detail:d.mode === "direct" ? t("Manager only", "מנהל בלבד") : t("Delegated task", "משימה מואצלת")};
    case "plan.route":
      return {label:t("Execution route selected", "נבחר מסלול ביצוע"),
        detail:d.method === "arithmetic" ? t("Exact calculation", "חישוב מדויק")
          : d.method === "capability_discovery" ? t("Project capabilities checked", "יכולות הפרויקט נבדקו") : ""};
    case "intent.classified": {
      const routing = Array.isArray(d.routing) ? d.routing.filter(item => typeof item === "string").join(", ") : "";
      return {label:t("Software intent classified", "כוונת הפיתוח זוהתה"),
        status:d.simulated ? t("Simulated transport", "תעבורה מדומה") : received,
        detail:detail(d.intent, d.target, d.model, timing, routing)};
    }
    case "run.planned":
      return {label:t("Plan saved", "התוכנית נשמרה")};
    case "run.replanned":
      return {label:t("Plan revised", "התוכנית עודכנה"), detail:reason};
    case "plan.fallback":
      return {label:t("Planning fallback", "מסלול גיבוי לתכנון"), detail:reason};
    case "run.stalled":
      return {label:t("Execution stalled", "הביצוע נתקע"), detail:reason};
    case "context.visual_omitted":
      return {label:t("Optional visual omitted", "המחשה אופציונלית הושמטה"),
        detail:t("The answer needed the available context.", "המקום בחלון ההקשר נשמר עבור התשובה.")};
    case "model.call": {
      const usage = count(d.input_tokens) != null && count(d.output_tokens) != null
        ? d.input_tokens + d.output_tokens : null;
      const tokens = usage == null ? "" : (d.usage_estimated ?? d.estimated)
        ? t(`≈ ${usage} tokens`, `כ־${usage} טוקנים`) : t(`${usage} tokens`, `${usage} טוקנים`);
      const source = d.simulated === true || d.provider === "mock" ? t("Simulated (Mock)", "מדומה (Mock)") : received;
      const routing = Array.isArray(d.routing) ? d.routing.filter(item => typeof item === "string").join(", ") : "";
      return {label:d.stage === "plan" ? t("Planning model call", "קריאת מודל לתכנון") : t("Model call", "קריאה למודל"),
        status:source, detail:detail(d.model, d.provider, timing, tokens, attemptText, routing)};
    }
    case "execution.action":
      return {label:d.status === "observed" ? t("Action result received", "התקבלה תוצאת פעולה") :
        d.status === "invalid_action" ? t("Action format rejected", "פורמט הפעולה נדחה") :
          d.status === "repeated_action" ? t("Repeated action skipped", "פעולה חוזרת דולגה") :
          t("Action dispatched", "הפעולה נשלחה"), detail:text(d.action)};
    case "engineering.checked":
      return {label:t("Sandbox verification", "אימות בסביבת הבידוד"),
        status:d.ok === true ? t("Passed", "עבר") : failed,
        detail:detail(d.error || d.browser?.error)};
    case "tool.receipt":
      return {label:t("Tool receipt", "תיעוד שימוש בכלי"), status:d.status === "ok" ? received : failed,
        detail:detail(d.tool, timing)};
    case "report.validation":
      return {label:t("Report format check", "בדיקת מבנה הדוח"),
        status:d.status === "passed" ? t("Passed", "עבר") : failed, detail:attemptText};
    default:
      return null;
  }
}

export function recordedActivity(events, t, id) {
  if (!events.length) return null;
  const name = t("Recorded activity", "פעילות מתועדת");
  const interval = observedInterval(events);
  const duration = interval ? Math.round(interval[1] - interval[0]) : null;
  const elapsed = duration == null ? null : duration < 1000
    ? t(`${duration} ms`, `${duration} אלפיות השנייה`)
    : t(`${(duration / 1000).toFixed(1)} s`, `${(duration / 1000).toFixed(1)} שנ׳`);
  const details = el("details", {class:"execution-trace", "data-plan-section":"trace-" + id},
    el("summary", {}, name, " · ", String(events.length), elapsed ? [" · ", el("bdi", {}, elapsed)] : null));
  details.addEventListener("toggle", () => {
    if (!details.open || details.childElementCount > 1) return;
    if (events.length > limit) details.append(el("p", {class:"muted"},
      t(`Showing the last ${limit} recorded events.`, `מוצגים ${limit} האירועים האחרונים שתועדו.`)));
    const rows = events.slice(-limit).map(event => {
      const item = describe(event, t);
      return el("li", {class:"trace-event"},
        el("span", {class:"trace-event-heading"}, el("strong", {}, item.label),
          item.status ? el("span", {class:"trace-event-status"}, item.status) : null),
        item.detail ? el("span", {class:"trace-event-detail"}, item.detail) : null);
    });
    details.append(el("ol", {class:"trace-events", role:"list", "aria-label":name}, rows));
  });
  return details;
}

import { el } from "./dom.js";
import { depthLabel } from "./strength.js";

const terminalKinds = new Set(["node.completed", "node.failed", "node.cancelled"]);
const stepKinds = new Set(["node.started", "node.retry", "node.skipped", ...terminalKinds]);
const visibleKinds = new Set([
  ...stepKinds, "task.route", "plan.route", "plan.fallback", "run.planned", "run.replanned", "run.stalled", "intent.classified",
  "model.call", "model.route", "tool.receipt", "report.validation", "context.reduced", "context.visual_omitted", "engineering.checked",
  "execution.action", "engineering.adapting", "engineering.observed", "engineering.advised",
]);
const limit = 24;
const text = value => typeof value === "string" ? value : "";
const count = value => Number.isFinite(value) && value >= 0 ? value : null;

function routePhase(t, phase) {
  const labels = {
    planned: ["Model chosen", "נבחר מודל"],
    queued: ["Waiting for resources", "ממתין למשאבים"],
    loading: ["Preparing model", "מכין מודל"],
    dispatch: ["Inference requested", "התבקשה הסקה"],
  };
  return Object.hasOwn(labels, phase) ? t(...labels[phase]) : "";
}

function routingReason(t, reason) {
  const labels = {
    quality_fit: ["Quality fit", "התאמה לדרישות האיכות"],
    lightweight_fit: ["Efficient fit", "התאמה תוך חיסכון במשאבים"],
    warm_fit: ["Already loaded", "כבר טעון"],
    verification_retry: ["Retry after verification", "ניסיון חוזר בעקבות אימות"],
    engine_single_model: ["Single-model engine", "מנוע שתומך במודל יחיד"],
    pinned_model: ["Pinned for evaluation", "מקובע לצורך ניסוי"],
    measured_fit: ["Measured performance", "ביצועים שנמדדו"],
    local_resources: ["Limited inference resources", "משאבי הסקה מוגבלים"],
    thermal_recovery: ["Waiting for the Mac to cool down", "ממתין להתקררות המק"],
    local_context: ["Context limit", "מגבלת חלון הקשר"],
    local_capability: ["Requested capability unavailable", "היכולת המבוקשת אינה זמינה"],
    local_deadline: ["Declared model latency exceeds time remaining", "זמן הריצה המוצהר של המודל חורג מהזמן שנותר"],
    out_of_memory: ["Insufficient memory", "זיכרון לא מספיק"],
    model_not_installed: ["Model unavailable", "המודל אינו זמין"],
    thinking_exhausted: ["Reasoning budget exhausted", "תקציב החשיבה מוצה"],
    reasoning_unsupported: ["This model does not expose thinking controls", "המודל אינו מציע בקרת חשיבה"],
    reasoning_budget: ["Thinking reduced to fit the budget", "עומק החשיבה הוגבל בהתאם לתקציב"],
    reasoning_model_limit: ["Thinking adjusted to supported levels", "עומק החשיבה הותאם לרמות הנתמכות"],
    reasoning_boolean_only: ["This model supports thinking on or off", "המודל תומך בהפעלה או בכיבוי של חשיבה"],
    output_limit: ["Output limit reached", "התשובה הגיעה למגבלת האורך"],
    invalid_output: ["Invalid output", "פלט לא תקין"],
    invalid_tool_call: ["Invalid tool call", "קריאה לא תקינה לכלי"],
    native_tool_fallback: ["Retried without native tool calling", "ניסיון חוזר ללא קריאה מובנית לכלי"],
    native_tools_unsupported: ["Native tool calling unavailable", "המודל אינו תומך בקריאה מובנית לכלי"],
    ollama_offline: ["Ollama unavailable", "Ollama אינו זמין"],
    budget_exceeded: ["Run budget exhausted", "תקציב ההרצה מוצה"],
    provider_identity: ["Model identity unconfirmed", "זהות המודל לא אומתה"],
    cancelled: ["Cancelled", "בוטל"],
    model_not_configured: ["Model route unconfigured", "נתיב המודל אינו מוגדר"],
    provider_authorization: ["Provider refused access", "ספק ההסקה דחה את ההרשאה"],
    timeout: ["Model timed out", "תם זמן ההמתנה למודל"],
  };
  return Object.hasOwn(labels, reason) ? t(...labels[reason]) : "";
}

function reasoningLevel(t, level) {
  const labels = {
    none: ["Off", "כבויה"],
    on: ["On", "פעילה"],
    low: ["Low", "נמוכה"],
    medium: ["Medium", "בינונית"],
    high: ["High", "גבוהה"],
  };
  return Object.hasOwn(labels, level) ? t(...labels[level]) : "";
}

function actionLabel(t, action) {
  const labels = {
    intent: ["Classifying intent", "סיווג הכוונה"],
    plan: ["Planning", "תכנון"],
    replan: ["Replanning", "תכנון מחדש"],
    implementation: ["Implementation", "מימוש"],
    worker: ["Specialist contribution", "עבודת מומחה"],
    tool_selection: ["Tool selection", "בחירת כלי"],
    extraction: ["Extracting information", "חילוץ מידע"],
    lookup: ["Looking up information", "איתור מידע"],
    answer: ["Answer", "תשובה"],
    format: ["Formatting", "עיצוב הפלט"],
    synthesis: ["Synthesis", "סינתזה"],
    review: ["Review", "ביקורת"],
    repair: ["Correction", "תיקון"],
  };
  return Object.hasOwn(labels, action) ? t(...labels[action]) : "";
}

export function updateModelRoutes(pending, {kind, detail}) {
  const key = detail.node_id || null;
  if (kind === "model.route" && detail.phase === "failed") pending.delete(key);
  else if (kind === "model.route" && detail.model && ["planned", "queued", "loading", "dispatch"].includes(detail.phase))
    pending.set(key, detail);
  else if (kind === "model.call" || terminalKinds.has(kind)) pending.delete(key);
  else if (kind === "run.status" && detail.status === "queued") pending.clear();
}

export function liveModelRoutes(routes, t) {
  const limit = 2;
  return [
    ...routes.slice(0, limit).map(route => el("span", {class:"live-model-route", "data-model-phase":route.phase},
      routePhase(t, route.phase), " · ", el("bdi", {}, route.model))),
    routes.length > limit ? el("span", {}, t(`+${routes.length - limit} more`, `ועוד ${routes.length - limit}`)) : null,
  ];
}

const totalTokens = detail => count(detail.input_tokens) != null && count(detail.output_tokens) != null
  ? detail.input_tokens + detail.output_tokens : null;
const estimatedUsage = detail => (detail.usage_estimated ?? detail.estimated) === true;
const receivedModel = ({kind, detail}) => (kind === "model.call" || kind === "intent.classified") && detail.model;
const dispatchedFailure = ({kind, detail}) => kind === "model.route" && detail.phase === "failed" && detail.dispatched === true;
const simulatedCall = ({detail}) => detail.simulated === true || detail.provider === "mock";

export function runUsage(run, events, t) {
  const receipts = events.filter(event => receivedModel(event) || dispatchedFailure(event));
  const usage = run.usage ?? {};
  const calls = Math.max(count(usage.calls) ?? 0, receipts.length);
  const receiptTokens = receipts.map(({detail}) => totalTokens(detail)).filter(value => value != null);
  const charged = count(usage.total_tokens) ?? (receiptTokens.length ? receiptTokens.reduce((a, b) => a + b, 0) : null);
  const providerUsage = usage.provider_usage;
  const measured = providerUsage?.measured_calls > 0 ? totalTokens(providerUsage) : null;
  const hasEstimates = providerUsage?.unmeasured_calls > 0 || usage.uncertain_calls > 0
    || receipts.some(({detail}) => estimatedUsage(detail));
  const elapsed = count(usage.elapsed_ms);
  const exact = events.some(event => event.kind === "plan.route" && event.detail.method === "arithmetic");
  if (!calls && !charged && !exact && !elapsed) return null;
  return el("p", {class:"plan-team"},
    exact && [t("Exact calculation", "חישוב מדויק"), " · "],
    t("Model calls", "קריאות למודל"), " ", String(calls),
    measured != null && [" · ", t("Measured tokens", "טוקנים שנמדדו"), " ", String(measured)],
    hasEstimates && charged != null && [" · ", t("Estimated tokens", "טוקנים משוערים"), " ",
      String(Math.max(0, charged - (measured ?? 0)))],
    !hasEstimates && measured == null && charged != null &&
      [" · ", calls ? t("Tokens charged to run", "טוקנים שנזקפו להרצה") : t("Tokens", "טוקנים"), " ", String(charged)],
    elapsed > 0 && [" · ", t("Execution time", "זמן ביצוע"), " ",
      el("bdi", {}, elapsed < 1000 ? t(`${elapsed} ms`, `${elapsed} מילישניות`)
        : t(`${(elapsed / 1000).toFixed(1)} s`, `${(elapsed / 1000).toFixed(1)} שניות`))]);
}

export function modelActivitySummary(run, events, t, includeTrace) {
  const depth = depthLabel(t, run.strength);
  const calls = events.filter(receivedModel);
  const models = [...new Set(calls.map(({detail}) => detail.model))];
  const simulated = calls.every(simulatedCall) ? t("Simulated", "הדמיה")
    : calls.some(simulatedCall) ? t("Includes simulated calls", "כולל קריאות מדומות") : null;
  return [
    depth && el("p", {class:"plan-team"}, t("Requested depth", "רמת העמקה מבוקשת"), " · ", depth),
    models.length > 0 && el("p", {class:"plan-team", "data-used-models":""},
      t("Models used", "מודלים שהופעלו"), " · ", el("bdi", {}, models.join(", ")),
      simulated && [" · ", el("span", {class:"muted"}, simulated)]),
    includeTrace && runUsage(run, events, t),
    includeTrace && recordedActivity(events.filter(({kind}) => visibleKinds.has(kind)), t, "models"),
  ];
}

function reasoningReceipt(t, detail) {
  const applied = reasoningLevel(t, detail.reasoning_applied);
  const requested = detail.reasoning_requested !== detail.reasoning_applied
    ? reasoningLevel(t, detail.reasoning_requested) : "";
  return [
    applied ? t("Thinking setting", "הגדרת חשיבה") + " · " + applied : "",
    requested ? t("Thinking requested", "חשיבה מבוקשת") + " · " + requested : "",
    detail.reasoning_observed ? t("Thinking observed", "זוהתה חשיבה בפועל") : "",
  ];
}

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
  const usage = totalTokens(d);
  const tokens = usage == null ? "" : estimatedUsage(d)
    ? t(`≈ ${usage} tokens`, `כ־${usage} טוקנים`) : t(`${usage} tokens`, `${usage} טוקנים`);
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
      const routing = Array.isArray(d.routing) ? d.routing.map(reason => routingReason(t, reason)).filter(Boolean).join(", ") : "";
      return {label:t("Software intent classified", "כוונת הפיתוח זוהתה"),
        status:simulatedCall(event) ? t("Simulated transport", "תעבורה מדומה") : received,
        detail:detail(d.intent, d.target, d.model, timing, routing, ...reasoningReceipt(t, d))};
    }
    case "run.planned":
      return {label:t("Plan saved", "התוכנית נשמרה")};
    case "run.replanned":
      return {label:t("Plan revised", "התוכנית עודכנה"), detail:reason};
    case "plan.fallback":
      return {label:t("Planning fallback", "מסלול גיבוי לתכנון"), detail:reason};
    case "run.stalled":
      return {label:t("Execution stalled", "הביצוע נתקע"), detail:reason};
    case "context.reduced": {
      const removed = count(d.turns_removed);
      return {label:t("Conversation context shortened", "הקשר השיחה צומצם"),
        detail:detail(removed ? t(`Earlier turns omitted: ${removed}`, `הודעות קודמות שהושמטו – ${removed}`) : "",
          d.previous_candidate_omitted ? t("The rejected draft was omitted.", "הטיוטה שנדחתה הושמטה.") : "")};
    }
    case "context.visual_omitted":
      return {label:t("Optional visual omitted", "המחשה אופציונלית הושמטה"),
        detail:t("The answer needed the available context.", "המקום בחלון ההקשר נשמר עבור התשובה.")};
    case "model.route": {
      const action = actionLabel(t, d.action);
      if (d.phase === "failed")
        return {label:d.dispatched ? t("Model attempt failed", "ניסיון ההסקה נכשל") : t("Route blocked", "נתיב המודל נחסם"),
          status:simulatedCall(event) ? t("Simulated transport", "תעבורה מדומה") : null,
          detail:detail(d.model, action, routingReason(t, d.failure_reason), timing, tokens,
            ...reasoningReceipt(t, d))};
      const retry = d.phase === "dispatch" && d.fallback_reason;
      return {label:retry ? t("Inference retried", "נשלח ניסיון הסקה חוזר")
        : routePhase(t, d.phase) || t("Model routing", "ניתוב מודל"),
        detail:detail(d.model, action, routingReason(t, d.reason), routingReason(t, d.fallback_reason))};
    }
    case "model.call": {
      const source = simulatedCall(event) ? t("Simulated (Mock)", "מדומה (Mock)") : received;
      const routing = Array.isArray(d.routing) ? d.routing.map(reason => routingReason(t, reason)).filter(Boolean).join(", ") : "";
      return {label:d.stage === "plan" ? t("Planning model call", "קריאת מודל לתכנון") : t("Model call", "קריאה למודל"),
        status:source, detail:detail(d.model, d.provider, actionLabel(t, d.action), timing, tokens, attemptText, routing, ...reasoningReceipt(t, d),
          routingReason(t, d.limitation), routingReason(t, d.fallback_reason))};
    }
    case "engineering.adapting": {
      const decisions = {
        inspect_existing: ["Inspecting existing files", "בודק את הקבצים הקיימים"],
        plan_rejected: ["Revising the draft before planning checks", "ממשיך בטיוטה לפני תכנון הבדיקות"],
        truncated_design: ["Splitting the work into smaller actions", "מחלק את העבודה לפעולות קטנות יותר"],
        inspect_next_source: ["Reading another file in the draft", "קורא קובץ נוסף בטיוטה"],
        verify_inspected_draft: ["Checking the draft after inspection", "עובר לבדיקת הטיוטה אחרי קריאת הקבצים"],
        local_context: ["Working with shorter file excerpts", "עובר לקריאת קטעי קבצים קצרים יותר"],
      };
      return {label:Object.hasOwn(decisions, d.reason) ? t(...decisions[d.reason])
        : t("Working on a private draft", "עובד על טיוטה מבודדת")};
    }
    case "engineering.advised":
      return {label:t("Specialist observations received", "התקבלו הערות מהמומחים")};
    case "engineering.observed":
      return {label:t("Draft action", "פעולה בטיוטה"), detail:text(d.action),
        status:d.ok === true ? received : t("Needs attention", "נדרש תיקון")};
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

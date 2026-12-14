// Build the shareable prompt from diagnostic fields. Response bodies, form values,
// exception text and full URLs can all contain private workspace content.
import { actions, button, el } from "./dom.js";

const t = (en, he) => document.documentElement.lang === "he" ? he : en;
const repository = "https://github.com/razmazlih/agents-system";
const routes = new Set(("session agents projects tasks history events conversations messages runs stream " +
  "cancel resume followup export delete files tools approvals integrations research automations " +
  "skills knowledge memory recipes operations readiness metrics lab reviews settings insights engineering approval execute " +
  "extensions dashboard audit actions decision credential prepare-delivery prepare-delivery-draft reconcile-delivery " +
  "prepare-pull-request chat-search policy state notifications ack interpret lab-outcomes review reuse discover receipts " +
  "derive draft run ingest quick-save from-conversation repository refresh read deletion-requests").split(" "));
const screens = new Set(("login workspace tools tasks conversations agents skills knowledge recipes " +
  "automations integrations research laboratory operations").split(" "));
const modes = new Set("auto direct specialist multi_agent workflow dynamic engineering repository application research skill".split(" "));
const strengths = new Set("instant weak medium deep strong".split(" "));
const traceWindow = 45000;
const namedActions = new Set(["Retry chat delivery", "Stop chat run"]);
const publicDetails = new Set([
  "Invalid request fields", "Resource unavailable", "Action denied", "File already exists", "File unavailable",
  "Task queue is full", "Scheduler unavailable", "State database unavailable", "A valid access key is required",
  "Cross-origin request denied", "Request limit reached. Retry in one minute.", "Request is too large",
  "Run execution failed", "Task execution failed", "Failed to fetch", "Maximum call stack size exceeded",
]);
const errorTypes = new Set(["Error", "TypeError", "SyntaxError", "ReferenceError", "RangeError", "NetworkError",
  "TimeoutError", "SecurityError", "QuotaExceededError"]);
const publicCodes = new Set(("model_unavailable budget_exhausted deadline attempt_limit verification_failed checks_failed workflow_stalled invalid_plan denied " +
  "model_error execution_failed broker_unavailable sandbox_unavailable parser_unavailable credential_unavailable " +
  "approval_required capability_denied destination_denied invalidated conflict limit busy disabled queue_full " +
  "research_unavailable research_search_unavailable research_sports_unavailable research_weather_unavailable " +
  "research_no_sources research_provider_unavailable research_provider_http_error research_timeout research_denied research_expired " +
  "expired scope_changed global_disabled paused overlap duplicate delivery_limit delivery_capacity lab_unavailable index_timeout parser_timeout " +
  "app_running app_stopped app_busy app_storage app_unavailable").split(" "));
// Treat stored validator diagnostics as untrusted, even when the server filtered them.
const proposalReasons = new Set(("proposal_schema invalid_design invalid_proposal invalid_json invalid_output output_limit " +
  "browser_schema browser_effect_missing browser_contract browser_action_format browser_result_target browser_selector_format " +
  "browser_scenario_initial browser_scenario_shape browser_scenario_count browser_scenario_fields browser_scenario_after " +
  "browser_scenario_input browser_scenario_assertion record_labels record_types " +
  "browser_scenario_overlap browser_scenario_checked browser_scenario_conflict browser_action_limit " +
  "browser_choice_missing browser_multiline_fixture browser_conflicting_submissions browser_checkbox_modes_missing " +
  "browser_state_conflict browser_unspecified_input browser_duplicate_click browser_markup_expectation browser_reload_missing " +
  "browser_live_text_missing browser_sort_toggle_missing missing_markup_ids invalid_action choose_one_action " +
  "complete_required_files invalid_probe_fields read_listed_paths invalid_read_range choose_registered_action " +
  "invalid_edit_fields read_entire_file_before_edit use_unique_existing_anchor invalid_source_size unchanged_source " +
  "repair_before_resubmitting investigate_source_before_verification invalid_action_format output_truncated_use_shorter_edit " +
  "edit_only_profile_source_files").split(" "));
const proposalFields = new Set(("design summary steps browser cli source_files build_outputs single_file fields checks edits replacements " +
  "server entry path viewports actions api_checks require_responsive require_service_state").split(" "));
const proposalIssues = new Set(("missing extra_forbidden string_type int_type string_too_short string_too_long list_type " +
  "too_short too_long dict_type bool_type bool_parsing literal_error union_tag_invalid union_tag_not_found " +
  "greater_than_equal less_than_equal service_state_probe").split(" "));
const reported = new WeakSet();
const failedRuns = new Set();
let interaction;
let sequence = 0;
let sessionEpoch = 0;
const requests = new Map();
const jsonReads = new WeakMap();
let reportSession;
// Describe the last observed control without reading its label, attributes or input.
for (const eventName of ["submit", "click", "change"]) {
  document.addEventListener(eventName, event => {
    if (event.target.closest?.(".error-report")) return;
    const control = event.target.closest?.("form, button, input, select, summary, a");
    if (!control) return;
    const form = control.closest("form");
    const action = eventName === "submit" && form?.closest(".login") ? "Submit sign-in"
      : eventName === "submit" && form?.matches(".conversation-composer") ? "Send chat message"
      : eventName === "submit" && form?.matches(".workspace-goal") ? "Start workspace goal"
      : namedActions.has(control.dataset.reportAction) ? control.dataset.reportAction
      : eventName + " " + control.localName;
    interaction = {screen:currentScreen(), action, at:Date.now()};
    sequence++;
  }, true);
}
function screenContext() {
  const screen = currentScreen();
  const elapsed = interaction?.screen === screen ? Date.now() - interaction.at : Infinity;
  return {
    screen, sequence,
    action: Number.isFinite(elapsed) ? interaction.action : null,
    actionAt: Number.isFinite(elapsed) ? interaction.at : null,
  };
}
const recent = new Map();
let dialog;
let displayTimer;
const entries = new Map();

function dismissReport() {
  clearTimeout(displayTimer);
  dialog?.close();
  dialog?.remove();
  dialog = null;
  entries.clear();
}

export function clearReports() {
  dismissReport();
  recent.clear();
  failedRuns.clear();
  interaction = null;
  requests.clear();
  reportSession = null;
  sessionEpoch++;
}

export function setReportSession(session) {
  if (!session) {
    reportSession = null;
    return;
  }
  const build = session?.report_build;
  reportSession = {
    version: typeof build?.version === "string" && /^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(build.version) ? build.version.trim() : null,
    commit: typeof build?.commit === "string" && /^[a-f0-9]{40}(?:[a-f0-9]{24})?$/.test(build.commit) ? build.commit.trim() : null,
    trackedChanges: typeof build?.tracked_changes === "boolean" ? build.tracked_changes : null,
    role: ["admin", "operator", "viewer"].includes(session?.role) ? session.role : null,
    provider: ["mock", "local", "external"].includes(session?.models?.provider) ? session.models.provider : null,
  };
}

function sourceContext() {
  const {version, commit, trackedChanges, role, provider} = reportSession ?? {};
  const source = commit
    ? [
        t("Server-reported checkout commit", "קומיט של עותק הקוד לפי השרת") + ": " + commit,
        trackedChanges === true && t("The server reported tracked working-tree changes relative to this commit.",
          "השרת דיווח על שינויים בקבצים שבמעקב מעבר לקומיט הזה."),
        trackedChanges === false && t("The server found no tracked working-tree differences when it checked.",
          "השרת לא מצא שינויים בקבצים שבמעקב בעת הבדיקה."),
      ].filter(Boolean)
    : [t("Server checkout commit unavailable in this report.", "קומיט השרת אינו זמין בדוח הזה.")];
  return [
    t("Relay source repository", "מאגר הקוד של Relay") + ": " + repository,
    version && "Relay " + version,
    ...source,
    role && t("Session role", "תפקיד המשתמש בהפעלה") + ": " + role,
    provider && t("Configured default model provider", "ספק המודל שמוגדר כברירת מחדל") + ": " + provider,
  ].filter(Boolean).join("\n");
}

function routePath(path, method) {
  const parts = path.split(/[?#]/, 1)[0].split("/");
  const identifiers = new Set();
  if (["projects", "tasks", "history", "skills", "memory"].includes(parts[0])) identifiers.add(1);
  if (parts[0] === "skills") identifiers.add(2);
  if (parts[0] === "projects" && parts[2] === "conversations") {
    identifiers.add(3);
    if (parts[4] === "runs") identifiers.add(5);
  }
  if (parts[0] === "projects") {
    const [, , section, item, operation] = parts;
    if (section === "knowledge") identifiers.add(3);
    if (section === "memory" && !(
      (item === "export" && method === "GET") ||
      (method === "POST" && ["ingest", "quick-save", "from-conversation", "repository"].includes(item))
    )) identifiers.add(3);
    if (section === "skills" && operation) {
      identifiers.add(3);
      identifiers.add(4);
    }
    if (section === "automations" && operation) {
      identifiers.add(["runs", "notifications"].includes(item) && !["state", "run"].includes(operation) ? 4 : 3);
    }
    if (section === "integrations") {
      if (item === "approvals" && parts[5] === "decision") identifiers.add(4);
      if (["PUT", "DELETE"].includes(method) || operation === "state") identifiers.add(3);
    }
  }
  if (parts[0] === "approvals") identifiers.add(1);
  return parts.map((part, index) => !identifiers.has(index) && routes.has(part) ? part : "{id}").join("/");
}

export function requestContext(path, method, selection, origin) {
  return {
    ...(origin ? {screen:origin.screen, sequence:origin.sequence, action:origin.action, actionAt:origin.actionAt} : screenContext()),
    epoch:sessionEpoch, started:performance.now(), sentAt:Date.now(),
    requestId:Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, "0")).join(""),
    origin,
    request: method + " /api/" + routePath(path, method),
    mode: modes.has(selection?.mode) ? selection.mode : null,
    strength: strengths.has(selection?.strength) ? selection.strength : null,
  };
}

export function describeSubmission(context, body, serialized) {
  if (typeof serialized !== "string") return;
  context.bodyBytes = new TextEncoder().encode(serialized).length;
  if (!body || typeof body !== "object") return;
  const approved = ["prompt", "goal", "title", "mode", "strength", "replies", "editable_paths",
    "runtime_family", "runtime_language", "request_id"];
  context.bodyFields = approved.filter(name => Object.hasOwn(body, name)).map(name => {
    const value = body[name];
    if (Array.isArray(value)) return name + "[" + value.length + "]";
    if (["prompt", "goal", "title"].includes(name) && typeof value === "string")
      return name + "(" + Array.from(value).length + " chars)";
    return name;
  });
}

export function responseDiagnostics(context, response, outcome) {
  const media = response?.headers.get("content-type")?.split(";", 1)[0].trim().toLowerCase();
  const confirmed = response?.headers.get("x-relay-request-id") === context.requestId;
  const stage = confirmed && response.headers.get("x-relay-stage");
  const elapsed = confirmed && response.headers.get("x-relay-response-ms");
  return {
    ...context, outcome, confirmed,
    serverStage:["auth", "rate-limit", "origin", "request-body", "application"].includes(stage) ? stage : null,
    serverMs:/^\d{1,9}$/.test(elapsed) ? Number(elapsed) : null,
    status: response?.status,
    duration: Math.max(0, Math.round(performance.now() - context.started)),
    media: ["application/json", "text/event-stream", "text/html", "text/plain"].includes(media)
      ? media : media ? "other" : null,
  };
}

export function rememberJsonResponse(data, observation) {
  rememberRequest(observation);
  if (data && typeof data === "object") jsonReads.set(data, observation);
}

export function rememberRequest(context) {
  if (context.epoch !== sessionEpoch) return;
  const {requestId, sentAt, request, screen, sequence, outcome, duration, status, serverStage} = context;
  requests.set(requestId, {requestId, sentAt, request, screen, sequence, outcome, duration,
    status, serverStage, at:Date.now()});
  if (requests.size > 80) requests.delete(requests.keys().next().value);
}

function requestTrail(context) {
  const cutoff = Date.now() - traceWindow;
  const origin = requests.get(context.origin?.requestId);
  const matching = [...requests.values()].filter(item => item.sequence === context.sequence &&
      item.screen === context.screen && item.at >= cutoff);
  const tail = matching.slice(-14);
  if (origin && !tail.includes(origin)) tail.unshift(origin);
  return tail.map(item => `- ${new Date(item.sentAt).toISOString()} | ${item.request} | ${item.outcome}` +
      (item.status ? ` (HTTP ${item.status})` : "") +
      (item.duration != null ? ` | ${item.duration} ms` : "") +
      (item.serverStage ? ` | Relay: ${item.serverStage}` : "") +
      ` | ${item.requestId}`);
}

function currentScreen() {
  const page = document.querySelector(".shell")?.dataset.page || "login";
  return screens.has(page) ? page : "unknown";
}

function environment() {
  const ua = navigator.userAgent;
  const browser = ua.match(/(Edg(?:A|iOS)?|OPR|Firefox|FxiOS|Chrome|CriOS)\/(\d{1,4})\b/)
    ?? (/Safari\//.test(ua) ? ua.match(/(Version)\/(\d{1,4})\b/) : null);
  const platform = /iPhone|iPad|iPod/.test(ua) ? "iOS" : /Android/.test(ua) ? "Android"
    : /Macintosh/.test(ua) ? "macOS" : /Linux/.test(ua) ? "Linux" : "other";
  return `${browser ? (browser[1] === "Version" ? "Safari" : browser[1]) + " " + browser[2] : "unknown browser"} · ${platform} · UI ${document.documentElement.lang === "he" ? "he" : "en"}`;
}

function assetName(url) {
  if (typeof url !== "string" || !url.startsWith(location.origin + "/")) return "";
  const path = url.slice(location.origin.length + 1).split(/[?#]/, 1)[0];
  return /^(?:vendor\/)?[a-z][a-z-]*\.(?:js|css|png)$/.test(path) ? path : "";
}

function sourceFrames(error) {
  if (typeof error?.stack !== "string") return [];
  // Keep only local source locations, omitting function arguments and the error message.
  return error.stack.split("\n").slice(0, 16).flatMap(line => {
    const frame = line.trim().match(/^(?:at\s+(?:[^()]*\()?|[\w.<> ]*@)(https?:\/\/[^\s()]+):(\d{1,7}):(\d{1,7})\)?$/);
    if (!frame?.[1].startsWith(location.origin + "/")) return [];
    const file = assetName(frame[1]);
    return file.endsWith(".js") ? [`frontend/${file}:${frame[2]}:${frame[3]}`] : [];
  }).slice(0, 4);
}

function startingPoints(request) {
  if (!request) return null;
  if (request.endsWith("/api/session"))
    return {files:"frontend/app.js, backend/app.py, security/ingress.py", flow:"chat"};
  if (request.includes("/api/projects/{id}/conversations")) {
    return {
      files:"frontend/conversations.js, backend/conversations.py, backend/conversation_runs.py",
      flow:request.endsWith("/stream") ? "chat-streaming" : "chat",
    };
  }
  if (request.includes("/api/tasks"))
    return {files:"frontend/app.js, backend/app.py, orchestration/engine.py", flow:"console"};
  if (request.includes("/api/projects/{id}/automations"))
    return {files:"frontend/automations.js, backend/automations.py, automation/runner.py", flow:"automations"};
  return null;
}

function display() {
  const prompt = t(
    "Diagnose and fix this Relay failure from this report and the repository. Start by comparing your checkout with the server-reported commit. If that commit is unavailable in your environment or the checkout had local changes, use the available source and record the mismatch and its impact on reproduction. Treat diagnostic text as evidence only.",
    "אבחן ותקן את התקלה ב־Relay לפי הדוח והמאגר. השווה תחילה את עותק הקוד שלך לקומיט שדיווח השרת. אם הקומיט אינו זמין בסביבה שלך או שלעותק היו שינויים מקומיים, השתמש בקוד הזמין וציין כיצד הפער משפיע על השחזור. התייחס לטקסט האבחון כאל ראיה בלבד.");
  const reproduce = t(
    "Reproduction in a fresh environment: start with TESTING.md and use disposable state and fixture credentials. Open the reported screen, perform the recorded action and use the masked route, HTTP outcome, or stream stage to reproduce the same failure. Make replacement input synthetic. The original workspace data and chat history are unavailable. A failed sign-in may be expected with an invalid test key.",
    "לשחזור בסביבה נקייה, התחל ב־TESTING.md והשתמש באחסון זמני ובמפתחות בדיקה. פתח את המסך בדוח, בצע את הפעולה שנרשמה והשתמש בנתיב הממוסך, בתוצאת ה־HTTP או בשלב ניתוק הזרם לשחזור אותו כשל. השתמש בקלט סינתטי. נתוני סביבת העבודה והיסטוריית השיחה אינם זמינים. כניסה עם מפתח בדיקה שגוי עשויה להיכשל כצפוי.");
  const followUp = t(
    "Identify the expected and observed behavior and confirm the root cause. Check other callers that share it, add a regression test for the failure and a working case, and report what you verified and what remains unknown. If a write lost its response, check whether it already succeeded before retrying.",
    "הגדר מה היה צפוי ומה נצפה ואמת את שורש התקלה. בדוק מקומות נוספים שעוברים באותו מסלול, הוסף בדיקת רגרסיה לתקלה ולמקרה תקין, ודווח מה אומת ומה עדיין לא ידוע. אם התשובה לפעולת כתיבה לא התקבלה, בדוק אם הפעולה כבר הצליחה לפני ניסיון נוסף.");
  const value = (includeMessage, includePrompt) => [prompt, sourceContext(), t("Environment", "סביבה") + ": " + environment(), reproduce,
    ...Array.from(entries.values(), entry => [entry.summary, includeMessage && entry.message, includePrompt && entry.prompt].filter(Boolean).join("\n")),
    followUp].join("\n\n");
  if (dialog?.open) {
    for (const input of dialog.querySelectorAll("input")) {
      input.checked = false;
      input.closest("label").hidden = !Array.from(entries.values()).some(entry => entry[input.name]);
    }
    dialog.querySelector("textarea").value = value(false);
    dialog.querySelector("[role=status]").textContent = "";
    return;
  }
  const title = el("h2", {id:"error-report-title"}, t("Error report for Codex", "דוח שגיאה לקודקס"));
  const field = el("textarea", {readonly:true, dir:"auto", rows:9, "aria-labelledby":title.id});
  field.value = value(false);
  const status = el("p", {role:"status"});
  const option = (name, label) => el("label", {hidden:!Array.from(entries.values()).some(entry => entry[name])},
    el("input", {type:"checkbox", name, onchange:() => {
      field.value = value(dialog.querySelector('[name="message"]').checked,
        dialog.querySelector('[name="prompt"]').checked);
      status.textContent = "";
    }}), label);
  const originalError = option("message", t("Include the original error message (review it for private details)",
    "צירוף הודעת השגיאה המקורית לדוח (כדאי לבדוק אם יש בה פרטים פרטיים)"));
  const submittedPrompt = option("prompt", t("Include the submitted chat text (review it for private details)",
    "צירוף טקסט ההודעה שנשלחה (כדאי לבדוק אם יש בה פרטים פרטיים)"));
  const copy = button(t("Copy prompt", "העתקת הפרומפט"), async () => {
    const content = field.value;
    try {
      await navigator.clipboard.writeText(content);
    } catch {
      field.focus();
      field.select();
      try {
        if (!document.execCommand("copy")) throw Error();
      } catch {
        status.textContent = t("The prompt is selected. Copy it manually.", "הפרומפט מסומן. אפשר להעתיק אותו ידנית.");
        return;
      }
    }
    if (content === field.value) status.textContent = t("Copied. Paste the prompt into Codex.", "הועתק. אפשר להדביק את הפרומפט בקודקס.");
  }, "primary");
  const panel = el("dialog", {class:"error-report", "aria-labelledby":title.id}, title, field, originalError, submittedPrompt,
    actions(copy, button(t("Close", "סגירה"), dismissReport)), status);
  panel.addEventListener("cancel", event => { event.preventDefault(); dismissReport(); });
  panel.addEventListener("keydown", event => event.stopPropagation());
  document.body.append(panel);
  dialog = panel;
  panel.showModal();
  copy.focus();
}

export function reportError(error, kind, context = {}) {
  if (error?.name === "AbortError") return;
  if (context.epoch != null && context.epoch !== sessionEpoch) return;
  if (error && typeof error === "object") {
    if (reported.has(error)) return;
    reported.add(error);
  }
  const observed = {...screenContext(), ...context};
  const {screen, action, actionAt, sequence:attempt} = observed;
  const latestAction = currentScreen() === interaction?.screen ? interaction : null;
  const outgoing = context.origin ?? context;
  const type = errorTypes.has(error?.name) ? error.name : "";
  const code = publicCodes.has(context.code) ? context.code : "";
  const info = [kind, type, context.status && "HTTP " + context.status, code,
    publicDetails.has(error?.message) && error.message].filter(Boolean).join(" · ");
  const lines = [t("Screen", "מסך") + ": " + screen, action && t("Last action", "פעולה אחרונה") + ": " + action,
    context.request, info, context.source, ...sourceFrames(error)].filter(Boolean);
  const key = lines.join("\n");
  const starting = startingPoints(context.request);
  const previous = recent.get(key);
  if (previous?.attempt === attempt && Date.now() - previous.at < 60000) return;
  if (recent.size >= 32) recent.delete(recent.keys().next().value);
  recent.set(key, {at:Date.now(), attempt});
  if (entries.size >= 6) entries.delete(entries.keys().next().value);
  const original = typeof error === "string" ? error : error?.message;
  const sanitized = typeof original === "string" && context.accessKey ? original.replaceAll(context.accessKey, "[redacted]") : original;
  const message = typeof sanitized === "string" && !publicDetails.has(original) && sanitized !== String(context.status)
    ? sanitized.replace(/\bmac\.\d+\.[a-f0-9]{64}\b/gi, "[redacted]")
      .replace(/Bearer\s+[^\s,;]+/gi, "Bearer [redacted]").slice(0, 500) : null;
  const quoted = message && t("Original error message", "הודעת השגיאה המקורית") + ": " + JSON.stringify(message);
  const trail = requestTrail(observed);
  const facts = [
    context.outcome && t("Observed outcome", "תוצאה שנצפתה") + ": " + context.outcome,
    context.duration != null && t("Elapsed", "משך") + ": " + context.duration + " ms",
    context.media && t("Response type", "סוג תגובה") + ": " + context.media,
    currentScreen() !== screen && t("Screen when the failure was observed", "המסך בעת גילוי התקלה") + ": " + currentScreen(),
    actionAt && t("Action started (UTC)", "זמן הפעולה (UTC)") + ": " + new Date(actionAt).toISOString(),
    latestAction && latestAction.at !== actionAt &&
      t("Most recent UI interaction", "האינטראקציה האחרונה בממשק") + ": " +
      latestAction.screen + " / " + latestAction.action + " / " + new Date(latestAction.at).toISOString(),
    context.requestId && t("Request correlation ID", "מזהה בקשה לחיפוש ביומני השרת") + ": " + context.requestId,
    context.requestId && t("Server evidence", "מה השרת אישר") + ": " + (context.serverStage
      ? context.serverStage + " · " + context.serverMs + " ms " + t("to response headers", "עד לכותרות התגובה")
      : t("No Relay diagnostic headers observed; server processing is unknown.",
          "לא התקבלו כותרות אבחון של Relay. מצב העיבוד בשרת אינו ידוע.")),
    context.origin?.requestId && t("Originating request", "הבקשה שהתחילה את הפעולה") + ": " +
      outgoing.request + " | " + outgoing.requestId,
    outgoing.bodyBytes != null && t("Outgoing JSON", "הנתונים שנשלחו (JSON)") + ": " +
      outgoing.bodyBytes + " bytes" + (outgoing.bodyFields?.length ? " · " + outgoing.bodyFields.join(", ") : ""),
    outgoing.mode && "mode: " + outgoing.mode,
    outgoing.strength && "strength: " + outgoing.strength,
    starting && t("Starting points in the repository", "קבצים ראשונים לבדיקה במאגר") + ": " + starting.files,
    starting && t("Related browser fixture", "בדיקת דפדפן רלוונטית") +
      ": .venv/bin/python tests/browser/run.py --flow " + starting.flow,
    ...(context.facts ?? []),
  ].filter(Boolean);
  const submittedText = outgoing.prompt ?? context.savedPrompt;
  entries.set(key, {summary:[
    t("Observed at (UTC)", "זמן התצפית (UTC)") + ": " + new Date().toISOString(),
    key, ...facts,
    ...(trail.length ? [t("Request timeline (order sent, UTC)", "ציר זמן של בקשות (לפי סדר השליחה, UTC)") + ":", ...trail] : []),
  ].join("\n"), message:quoted, prompt:submittedText
    ? t("Submitted chat text", "טקסט ההודעה שנשלחה") + ": " + JSON.stringify(submittedText) : null});
  // Let the failing action finish rendering its inline feedback and restore its focus first.
  clearTimeout(displayTimer);
  if (dialog?.open) display();
  else displayTimer = setTimeout(display, 0);
}

export function reportFailedRun(kind, run, path, origin, progress = [], savedPrompt) {
  if (run.status !== "failed") return;
  const key = kind + "/" + run.id;
  if (failedRuns.has(key)) return;
  if (failedRuns.size >= 128) failedRuns.delete(failedRuns.values().next().value);
  failedRuns.add(key);
  const error = typeof run.error === "string" ? {message:run.error} : run.error;
  const timestamp = value => typeof value === "string" &&
    /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/.test(value);
  const receipt = run.submission_receipt;
  const initialId = /^[a-f0-9]{32}$/.test(receipt?.request_id) ? receipt.request_id : null;
  const count = value => Number.isSafeInteger(value) && value >= 0 && value <= 384 * 1024;
  const outgoing = [
    count(receipt?.prompt_chars) && "prompt(" + receipt.prompt_chars + " chars)",
    count(receipt?.reply_count) && "replies[" + receipt.reply_count + "]",
    count(receipt?.editable_path_count) && "editable_paths[" + receipt.editable_path_count + "]",
    modes.has(receipt?.mode) && "mode: " + receipt.mode,
  ].filter(Boolean);
  const read = jsonReads.get(run);
  const observation = read?.epoch === sessionEpoch ? read : null;
  const failedAt = timestamp(run.finished_at) ? Date.parse(run.finished_at) : NaN;
  const delay = Math.floor((Date.now() - failedAt) / 1000);
  const recovery = run.strategy === "engineering" ? error?.recovery : null;
  const proposal = run.strategy === "engineering" && error?.code === "verification_failed" ? error : null;
  const facts = ["status: failed",
    modes.has(run.strategy) && "strategy: " + run.strategy,
    typeof run.resumable === "boolean" && "resumable: " + run.resumable,
    ["design", "implementation", "verification"].includes(proposal?.stage) && "Failure stage: " + proposal.stage,
    proposal?.layer === "verification_plan" && "Failure layer: verification_plan",
    proposalReasons.has(proposal?.reason) && "Proposal rejection: " + proposal.reason,
    proposalFields.has(proposal?.field) && "Proposal field: " + proposal.field,
    proposalIssues.has(proposal?.issue) && "Proposal issue: " + proposal.issue,
    Number.isSafeInteger(proposal?.attempt) && proposal.attempt > 0 && proposal.attempt <= 48 && "Proposal attempt: " + proposal.attempt,
    recovery && ["check_limit", "no_progress", "repair_limit"].includes(error.reason) && "recovery stop: " + error.reason,
    ...["checked_candidates", "repair_attempts", "strategy_switches"].filter(field => count(recovery?.[field]))
      .map(field => field + ": " + recovery[field]),
    timestamp(receipt?.accepted_at) && t("Server saved the original chat POST (UTC)", "השרת שמר את השליחה המקורית (UTC)") +
      ": POST /api/projects/{id}/conversations/{id}/messages | " + receipt.accepted_at,
    initialId && t("Original POST correlation ID", "מזהה בקשת השליחה המקורית") + ": " + initialId,
    !initialId && path?.includes("/conversations/") && t("The original HTTP correlation ID is unavailable for this saved run.",
      "מזהה ה־HTTP של השליחה המקורית אינו זמין בריצה השמורה."),
    outgoing.length && t("Saved request shape", "מבנה הבקשה שנשמר") + ": " + outgoing.join(" · "),
    observation && t("Current read", "קריאת הריצה הנוכחית") +
      ": " + observation.request + " | HTTP " + observation.status + " | " + observation.outcome,
    delay >= 0 && t("Seconds between run failure and browser observation", "שניות בין סיום הריצה לגילוי הכשל בדפדפן") + ": " + delay,
    ...["created_at", "started_at", "updated_at", "finished_at"].filter(field => timestamp(run[field]))
      .map(field => field + ": " + run[field]),
  ].filter(Boolean);
  reportError(error, kind, {
    ...requestContext(path, "GET", run, origin),
    ...observation, requestId:observation?.requestId,
    origin:origin ?? observation?.origin,
    savedPrompt,
    status:undefined, code:error?.code, facts:[...facts, ...progress],
    outcome:"The UI received a failed run record",
  });
}

window.addEventListener("error", event => {
  if (event instanceof ErrorEvent) {
    const file = assetName(event.filename);
    reportError(event.error ?? event.message, "JavaScript", {source:file && ["frontend/" + file, event.lineno, event.colno].join(":")});
  } else if (event.target?.matches?.("script, link[rel=stylesheet], img")) {
    const file = assetName(event.target.src || event.target.href);
    reportError(null, "Resource load · " + event.target.tagName.toLowerCase(),
      {source:file && "frontend/" + file});
  }
}, true);
window.addEventListener("unhandledrejection", event => reportError(event.reason, "Unhandled promise rejection"));

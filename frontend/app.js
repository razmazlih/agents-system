import * as signInConfig from "./login-key-limit.js";
import { pairing, hasMacLogin, macLoginProof, forgetMacLogin } from "./mac-login.js";
import { describeSubmission, clearReports, rememberJsonResponse, rememberRequest, reportError, reportFailedRun, requestContext, responseDiagnostics, setReportSession } from "./error-report.js";
import { strengthPicker } from "./strength.js";
import { toolOptions } from "./tool-panels.js";
import { el, field, panel, actions, button, facts } from "./dom.js";
import { brand, createShell } from "./shell.js";
import { executionTree } from "./activity.js";
import { recipesPage } from "./recipes.js";
import { knowledgePage, operationsPage } from "./resources.js";
import { forgetHistoryEntry } from "./chat-history.js";
import { conversationsPage } from "./conversations.js";
import { integrationsPage } from "./integrations.js";
import { researchPage } from "./research.js";
import { automationsPage } from "./automations.js";
import { laboratoryPage } from "./laboratory.js";
import { skillsPage } from "./skills.js";
import { projectTools } from "./project-tools.js";
import { workspacePage } from "./workspace.js";
import { readRoute, routeURL } from "./routes.js";
import { intelligencePage } from "./intelligence.js";
import { modelStatusLabel } from "./local-models.js";

let language = localStorage.getItem("relay-language") || "he";
let token = "",
  session,
  agents = [],
  page = "tasks",
  project = "default",
  selected = null,
  timer,
  generation = 0,
  noticeTimer,
  disposePage;
const conversationState = new Map();
const goalDrafts = new Map();
const toolState = new Map();
const intelligenceState = new Map();
let routeSubview, intelligenceView;
let sectionTarget;
let lastChatProject = null;
const main = document.querySelector("#app");
export const t = (en, he) => (language === "he" ? he : en);
const pages = () => ({
  ...(session.features?.workspace && {
    workspace: t("Workspace", "סביבת עבודה"),
  }),
  ...(session.role !== "viewer" && (session.features?.engineering || session.features?.application) && { tools: t("Project tools", "כלי הפרויקט") }),
  ...(session.features?.project_insights && session.role !== "viewer" && { intelligence: t("Intelligence center", "מרכז בקרה") }),
  tasks: t("Task desk", "שולחן המשימות"),
  ...(session.features?.conversations && session.role !== "viewer" && {
    conversations: t("Conversations", "שיחות"),
  }),
  agents: t("Agents", "סוכנים"),
  ...(session.role !== "viewer" && session.features?.skills && { skills:t("Skills","מיומנויות") }),
  ...(session.role !== "viewer" && {
    knowledge: t("Knowledge", "מאגר הידע"),
    recipes: t("Work templates", "תבניות עבודה"),
  }),
  ...(session.role !== "viewer" && session.features?.automations && {
    automations: t("Scheduled workflows", "תהליכים מתוזמנים"),
  }),
  ...(session.role !== "viewer" && session.features?.integrations && {
    integrations: t("Integrations", "אינטגרציות"),
    research: t("Research", "מחקר"),
  }),
  ...(session.role === "admin" && session.features?.lab_dashboard && { laboratory:t("Laboratory","מעבדה") }),
  operations: t("Operations", "תפעול"),
});
export function notify(message) {
  document.querySelector("#notice").textContent = message;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(
    () => (document.querySelector("#notice").textContent = ""),
    6500,
  );
}
export async function apiResponse(path, method = "GET", body, signal, {allowMissing = false, localErrors = false, context = requestContext(path, method)} = {}) {
  const activeToken = token;
  let response;
  try {
    const serialized = body ? JSON.stringify(body) : undefined;
    describeSubmission(context, body, serialized);
    rememberRequest({...context, outcome:"Request dispatched; awaiting HTTP response"});
    response = await fetch("/api/" + path, {
      method,
      headers: {
        ...(activeToken ? {Authorization: "Bearer " + activeToken}
          : signInConfig.localAccess ? {"X-Relay-Local": "1"} : {}),
        "X-Relay-Request-ID": context.requestId,
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      body: serialized,
      signal,
    });
  } catch (error) {
    if (!signal?.aborted && token === activeToken) {
      const diagnostic = responseDiagnostics(context, null, "No HTTP response observed");
      if (error instanceof Error) error.diagnostic = diagnostic;
      rememberRequest(diagnostic);
      if (!localErrors) reportError(error, "Network request", diagnostic);
    }
    throw error;
  }
  const relevant = !signal?.aborted && token === activeToken;
  const diagnostic = responseDiagnostics(context, response, response.ok ? "HTTP response received" : "HTTP error response received");
  if (relevant) rememberRequest(diagnostic);
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const error = new Error(data?.detail || String(response.status));
    error.status = response.status;
    error.code = data?.code;
    error.executionRoute = data?.execution_route;
    error.diagnostic = diagnostic;
    if (!signal?.aborted && token === activeToken) {
      const expired = response.status === 401 && session;
      if (expired) logout({preserveRoute:true});
      if (!localErrors && !error.executionRoute && error.code !== "submission_cancelled" && error.code !== "execution_not_configured" && !(allowMissing && error.status === 404)) {
        const observation = expired ? {...diagnostic, epoch:undefined, facts:["The active session returned to sign-in"]} : diagnostic;
        reportError(error, "API response", {...observation, code:data?.code, accessKey:activeToken});
      }
    }
    throw error;
  }
  return response;
}
export async function api(path, method = "GET", body, signal, options) {
  const context = options?.context ?? requestContext(path, method, options?.diagnosticSelection, options?.diagnosticOrigin);
  const response = await apiResponse(path, method, body, signal, {...options, context});
  if (response.status === 204) return null;
  try {
    const data = await response.json();
    if (!signal?.aborted) rememberJsonResponse(data, responseDiagnostics(context, response, "JSON response decoded"));
    return data;
  } catch (error) {
    if (!signal?.aborted) {
      const diagnostic = responseDiagnostics(context, response, "Response body could not be read as JSON");
      error.diagnostic = diagnostic;
      rememberRequest(diagnostic);
      reportError(error, "Reading JSON response", diagnostic);
    }
    throw error;
  }
}
export const safe = (fn) => async (event) => {
  event?.preventDefault();
  try {
    await fn(event);
  } catch (error) {
    if (error?.name !== "AbortError") {
      reportError(error, "Interface action");
      notify(error?.message);
    }
  }
};
function langButton() {
  return button(
    t("עברית", "English"),
    () => {
      language = language === "he" ? "en" : "he";
      localStorage.setItem("relay-language", language);
      render();
    },
    "lang",
  );
}
function logout({preserveRoute = false} = {}) {
  clearReports();
  clearTimeout(noticeTimer);
  document.querySelector("#notice").textContent = "";
  token = "";
  session = null;
  selected = null;
  agents = [];
  conversationState.clear();
  goalDrafts.clear();
  toolState.clear();
  intelligenceState.clear();
  routeSubview = null;
  if (!preserveRoute) writeRoute({}, true);
  sectionTarget = null;
  lastChatProject = null;
  project = "default";
  page = "tasks";
  render();
}
let pairingNoticeShown = false;
async function openSession(localErrors = false) {
  const info = await api("session", "GET", undefined, undefined, {localErrors});
  agents = await api("agents");
  setReportSession(info);
  session = info;
  applyLocation();
}

function login() {
  const error = el("p", {class:"login-error", id:"login-error", role:"alert", hidden:true});
  const status = el("p", {id:"mac-login-status", role:"status", hidden:true});
  const languageSwitch = langButton();
  const quick = el("button", {id:"mac-quick-login", type:"submit", formnovalidate:true, hidden:true},
    t("Fill and sign in", "מילוי וכניסה"));
  const forget = button(t("Forget this browser", "שכח את הדפדפן הזה"), async () => {
    setBusy(true);
    try {
      await forgetMacLogin();
      showQuick(false);
      status.textContent = t("Quick sign-in was removed from this browser.", "הכניסה המהירה הוסרה מהדפדפן הזה.");
      key.focus();
    } catch {
      status.textContent = t("Could not remove quick sign-in. Try again.", "הסרת הכניסה המהירה נכשלה. אפשר לנסות שוב.");
    } finally {
      status.hidden = false;
      setBusy(false);
    }
  });
  forget.id = "mac-forget-login";
  forget.hidden = true;
  function showQuick(available) {
    quick.hidden = !available;
    forget.hidden = !available;
    quick.classList.toggle("primary", available);
    submit.classList.toggle("primary", !available);
  }
  function setBusy(busy) {
    submit.disabled = quick.disabled = forget.disabled = languageSwitch.disabled = busy;
  }
  const key = el("input", {
    type: "password",
    required: true,
    autocomplete: "off",
    spellcheck: "false",
    id: "access-key",
    minlength: 32,
    maxlength: signInConfig.default,
    oninput: () => {
      error.hidden = true;
      key.removeAttribute("aria-invalid");
      key.removeAttribute("aria-describedby");
    },
  });
  const submit = el(
    "button",
    { class: "primary", type: "submit" },
    t("Open workbench", "כניסה לסביבת העבודה"),
  );
  const form = el(
    "form",
    {
      class: "form",
      onsubmit: safe(async (event) => {
        if (submit.disabled) return;
        const useMac = event.submitter === quick;
        let proof;
        setBusy(true);
        setReportSession(null);
        error.hidden = true;
        status.hidden = true;
        submit.textContent = t("Connecting…", "מתבצעת כניסה…");
        try {
          if (useMac) {
            proof = await macLoginProof();
            if (!proof) {
              showQuick(false);
              throw new Error("Pairing unavailable");
            }
            key.value = proof.token;
          }
          token = key.value.trim();
          await openSession();
          key.value = "";
          render();
        } catch (e) {
          token = "";
          const denied = e.status === 401 || e.status === 403;
          if (useMac) key.value = "";
          if (proof && e.status === 401) {
            await forgetMacLogin(proof.id).catch(() => {});
            showQuick(await hasMacLogin());
          }
          error.textContent = useMac && (denied || !proof)
            ? t("Quick sign-in is unavailable. Use your access key or pair this browser again.",
              "הכניסה המהירה אינה זמינה. אפשר להיכנס עם מפתח הגישה או לצמד שוב את הדפדפן.")
            : denied
            ? t("Check your access key and try again.", "יש לבדוק את מפתח הגישה ולנסות שוב.")
            : t("Could not connect to Relay. Check the server connection and try again.", "החיבור ל־Relay נכשל. יש לבדוק את החיבור לשרת ולנסות שוב.");
          error.hidden = false;
          key.setAttribute("aria-describedby", error.id);
          if (denied) {
            key.setAttribute("aria-invalid", "true");
            key.focus();
            key.select();
          }
        } finally {
          setBusy(false);
          submit.textContent = t("Open workbench", "כניסה לסביבת העבודה");
        }
      }),
    },
    field(t("Access key", "מפתח גישה"), key),
    error,
    submit,
    quick,
    status,
  );
  pairing.then(async result => {
    const available = await hasMacLogin();
    if (!form.isConnected) return;
    showQuick(available);
    if (result && !pairingNoticeShown) {
      pairingNoticeShown = true;
      status.textContent = result === "paired"
        ? t("Quick sign-in is ready in this browser.", "הכניסה המהירה מוכנה בדפדפן הזה.")
        : t("Pairing failed. Open a new pairing link on your MacBook.", "הצימוד נכשל. יש לפתוח קישור צימוד חדש במקבוק.");
      status.hidden = false;
    }
  });
  return el("main", {class:"login"},
    el("div", {class:"login-header"}, languageSwitch),
    el("section", {class:"entry"},
      brand(),
      el("h1", {}, t("Connect to Relay", "כניסה ל־Relay")),
      el("p", {class:"muted"}, t("Use your access key to open the workbench.",
        "כדי לפתוח את סביבת העבודה, הזינו את מפתח הגישה.")),
      form,
      el("details", {class:"login-help"}, el("summary", {}, t("Where can I find my key?", "איפה מוצאים את המפתח?")),
        el("p", {}, t("Ask the person who manages your Relay server for an access key. If you run the server, use the key for your role from its .env file.",
          "אפשר לקבל מפתח גישה ממנהל שרת Relay. בהתקנה עצמית, המפתח המתאים להרשאה שלך נמצא בקובץ ‎.env בשרת."))),
      forget));

}
function fallbackPage() {
  return pages().conversations ? "conversations" :
    session.features?.workspace ? "workspace" : "tasks";
}
function writeRoute(route, replace = false) {
  const url = routeURL(location.href, route);
  if (url && url.href !== location.href) history[replace ? "replaceState" : "pushState"](null, "", url);
}
function currentRoute() {
  return {view:page,project,
    record:page === "tasks" ? selected : page === "conversations" ? conversationState.get(project)?.conversation : null,
    tab:routeSubview};
}
function applyLocation() {
  const route = readRoute(location.href,pages(),fallbackPage());
  page = route.view;
  project = route.project;
  selected = page === "tasks" ? route.record : null;
  routeSubview = route.tab;
  sectionTarget = null;
  if (page === "conversations") {
    const saved = conversationState.get(project) ?? {};
    if (saved.conversationRecord?.id !== route.record) delete saved.conversationRecord;
    saved.conversation = route.record;
    conversationState.set(project,saved);
  }
  if (route.unavailable) {
    writeRoute(currentRoute(),true);
    notify(t("That view is not available for this role.","התצוגה אינה זמינה להרשאה הנוכחית."));
  }
}
window.addEventListener("popstate", () => {
  if (!session) return;
  const previous = currentRoute();
  applyLocation();
  if (intelligenceView && page === "intelligence" && previous.view === page && project === previous.project) {
    intelligenceView.select(routeSubview ?? "overview");
  } else {
    render();
    focusDestination();
  }
});
function choose(next, target, goalSeed) {
  if (!Object.hasOwn(pages(),next)) return;
  if (next !== "intelligence") routeSubview = null;
  else routeSubview = intelligenceState.get(project)?.subview ?? null;
  if (next === "tasks" && target) selected = target;
  if (next === "conversations" && target !== undefined) {
    const saved = conversationState.get(project) || {};
    if (saved.conversationRecord?.id !== target) delete saved.conversationRecord;
    saved.conversation = target;
    if (goalSeed) saved.goalSeed = goalSeed;
    conversationState.set(project, saved);
  }
  page = next;
  sectionTarget = (next === "operations" || next === "tools") ? target : null;
  writeRoute(currentRoute());
  render();
  focusDestination();
}
function focusDestination() {
  if (!sectionTarget) window.scrollTo({top:0, behavior:"instant"});
  const destination = main.querySelector(".content > h1") || main.querySelector(".content");
  destination?.focus({preventScroll: true});
}
function returnToChat() {
  if (lastChatProject && lastChatProject !== project) {
    project = lastChatProject;
    selected = null;
  }
  choose("conversations");
}
function chooseProject(next, replace = false) {
  if (next === project) return;
  project = next;
  selected = null;
  routeSubview = page === "intelligence" ? intelligenceState.get(project)?.subview ?? null : null;
  writeRoute(currentRoute(), replace);
  render();
  focusDestination();
}
let disposeShell, activeChrome;
function render() {
  disposeShell?.();
  disposePage?.();
  disposePage = null;
  intelligenceView = null;
  clearTimeout(timer);
  generation++;
  document.documentElement.lang = language;
  document.documentElement.dir = language === "he" ? "rtl" : "ltr";
  document.title = session ? pages()[page] + " · Relay" : "Relay · Personal AI";
  if (!session) {
    activeChrome = null;
    main.replaceChildren(login());
    return;
  }
  const titles = pages(),
    view = el("main", { class: "content", id: "workspace-content", tabindex:"-1", "aria-label":titles[page] });
  const {shell, rail, titleSlot, historyRail, closeDrawer, openSidebar, dispose} = createShell({
    t, titles, page, project, role:session.role, choose, chooseProject, languageButton:langButton, logout, view,
    simulated: session.models?.provider === "mock",
    localModelStatus: session.role === "viewer" ? null : session.models?.ollama,
    requestLocalModels: signal => api("local-models", "GET", undefined, signal, {localErrors:true}),
    localAccess: signInConfig.localAccess && !token,
    reuse:activeChrome?.session === session ? activeChrome.shell : null,
    recents:conversationState.get(project)?.recents ?? [],
    eraseRecent: page !== "conversations" && session.role !== "viewer" ? async id => {
      const saved = conversationState.get(project);
      await api(`projects/${encodeURIComponent(project)}/conversations/${encodeURIComponent(id)}/delete`,
        "POST", {confirm_id:id});
      forgetHistoryEntry(saved, id);
      notify(t("Chat deleted.", "השיחה נמחקה."));
    } : null,
    safe,
    returnToChat,
    loadProjectChoices: titles.conversations
      ? (signal) => api("projects", "GET", undefined, signal) : null,
  });
  disposeShell = dispose;
  const skip = t("Skip to content", "דילוג לתוכן");
  if (shell.isConnected) main.querySelector(".skip-link").textContent = skip;
  else main.replaceChildren(el("a", { class: "skip-link", href: "#workspace-content" }, skip), shell);
  activeChrome = {session,shell};
  if (page !== "conversations") view.append(el("h1", {class:"title", tabindex:"-1"}, titles[page]));
  if (!toolState.has(project)) toolState.set(project, {});
  const preferences = toolState.get(project);
  const state = { session, agents, project, redraw: render, sectionTarget, choose, titles, preferences };
  const openConversations = titles.conversations ? () => choose("conversations") : null;
  if (page === "workspace") {
    if (!goalDrafts.has(project)) goalDrafts.set(project, {});
    disposePage = workspacePage(view, { ...state, chooseProject, draft: goalDrafts.get(project) });
  }
  if (page === "tools") disposePage = projectTools(view, state);
  if (page === "tasks") disposePage = taskPage(view, preferences);
  if (page === "conversations") {
    lastChatProject = project;
    if (!conversationState.has(project)) conversationState.set(project, {});
    disposePage = conversationsPage(view, {
      ...state,
      chooseProject, rail, titleSlot, historyRail, closeDrawer, openSidebar, isSessionCurrent: () => session === state.session,
      routeConversation: (replace = false) => { if (session === state.session && project === state.project && page === "conversations") writeRoute(currentRoute(),replace); },
      saved: conversationState.get(project),
      projectLabel: shell.querySelector(".header-project bdi"),
      openQuickStart() {
        const inbox = conversationState.get("default") ?? {};
        inbox.conversation = null;
        conversationState.set("default", inbox);
        chooseProject("default");
      },
      openStartedProject(next, id, draft) {
        if (session !== state.session || state.project !== "default" || next !== "quick-" + id) return;
        const prior = conversationState.get(state.project);
        const selected = page === "conversations" && project === state.project && prior?.conversation === id;
        const target = conversationState.get(next) ?? {};
        const drafts = target.drafts ??= new Map();
        if (!drafts.has(id)) drafts.set(id, draft);
        if (selected || target.conversation === undefined) target.conversation = id;
        conversationState.set(next, target);
        if (prior) forgetHistoryEntry(prior, id);
        // A late server receipt must not take over an unrelated project or chat.
        if (selected) chooseProject(next, true);
      },
    });
  }
  if (page === "agents") agentsPage(view, preferences);
  if (page === "intelligence") {
    if (!intelligenceState.has(project)) {
      if (intelligenceState.size >= 8) intelligenceState.delete(intelligenceState.keys().next().value);
      intelligenceState.set(project,{});
    }
    const saved = intelligenceState.get(project);
    intelligenceView = intelligencePage(view,{session,project,titles,choose,saved,subview:routeSubview,
      setSubview: tab => { saved.subview = routeSubview = tab; writeRoute(currentRoute()); }});
    disposePage = intelligenceView.dispose;
  }
  if (page === "laboratory") disposePage = laboratoryPage(view, project);
  if (page === "skills") disposePage = skillsPage(view,state);
  if (page === "knowledge") disposePage = knowledgePage(view, state);
  if (page === "recipes") safe(() => recipesPage(view, state))();
  if (page === "automations") disposePage = automationsPage(view, {
    ...state,
    openIntegrations: titles.integrations ? () => choose("integrations") : null,
  });
  if (page === "integrations") disposePage = integrationsPage(view, { ...state, openConversations });
  if (page === "research") disposePage = researchPage(view, { ...state, openConversations });
  if (page === "operations") safe(() => operationsPage(view, state))();
}
function agentsPage(view, preferences) {
  const list = el("div", {class:"agent-catalog"});
  const search = el("input", {type:"search", placeholder:t("Search agents","חיפוש סוכנים"),
    "aria-label":t("Search agents","חיפוש סוכנים"), oninput:draw});
  search.value = preferences.agentFilter ?? "";
  const count = el("small", {class:"muted",role:"status"});
  function draw() {
    preferences.agentFilter = search.value;
    const query = search.value.trim().toLocaleLowerCase();
    const matches = agents.filter(agent => [agent.label, agent.id, agent.role].join(" ").toLocaleLowerCase().includes(query));
    count.textContent = t(`${matches.length} of ${agents.length} agents`, `${matches.length} מתוך ${agents.length} סוכנים`);
    list.replaceChildren(...matches.map(agent => el("details", {class:"agent-entry"},
      el("summary", {}, el("strong", {dir:"auto"}, agent.label), el("span", {dir:"auto"}, agent.role)),
      facts([
        [t("Model route","נתיב מודל"),agent.model],
        [t("Tools","כלים"),agent.tools.join(", ") || "—"],
        [t("Delegates","האצלה"),agent.delegates.join(", ") || "—"],
        [t("Output limit","מגבלת פלט"),agent.limits.max_output_tokens],
      ]))));
    if (!matches.length) list.append(el("p", {class:"muted"}, t("No matching agents.","לא נמצאו סוכנים מתאימים.")));
  }
  draw();
  view.append(el("section", {class:"panel agent-directory"}, actions(search,count), list));
}
export const stateName = (s) =>
  language === "en"
    ? s
    : {
        queued: "בתור",
        running: "בביצוע",
        completed: "הושלמה",
        cancelled: "בוטלה",
        interrupted: "נקטעה",
        failed: "נכשלה",
      }[s] || s;
export const badge = (s) => el("span", { class: "badge " + s }, stateName(s));
function taskStrength() {
  const policy = session.execution_strength;
  if (!policy) return null;
  const limit = Math.min(session.limits.max_workers, session.limits.max_nodes - 1);
  const select = strengthPicker(t, policy, {}, limit);
  const saved = localStorage.getItem("relay-task-strength");
  if (Object.hasOwn(policy.caps, saved)) select.value = saved;
  select.addEventListener("change", () => localStorage.setItem("relay-task-strength", select.value));
  return select;
}
function taskPage(view, preferences) {
  const historyBase = "projects/" + encodeURIComponent(project) + "/history";
  const cursors = [null];
  const detail = el("div", {}),
    history = el("div", {}),
    currentGeneration = generation;
  const refreshBtn = button(
    t("Refresh", "רענון"),
    safe(() => refresh()),
  );
  const searchLabel = t("Filter this page of tasks", "סינון המשימות בעמוד זה");
  const filter = el("input", {
    type:"search", dir:"auto", "aria-label":searchLabel, placeholder:searchLabel, hidden:true,
    oninput:filterTasks,
  });
  const noMatch = el("p", {class:"muted", role:"status", hidden:true},
    t("No matching tasks on this page.", "אין משימות תואמות בעמוד הזה."));
  function filterTasks() {
    const text = filter.value.trim().toLocaleLowerCase();
    const tasks = history.querySelectorAll(".item");
    let visible = 0;
    for (const item of tasks) {
      item.hidden = !item.textContent.toLocaleLowerCase().includes(text);
      if (!item.hidden) visible++;
    }
    noMatch.hidden = !tasks.length || visible > 0;
  }
  const left = el("div", { class: "stack" }),
    right = el(
      "div",
      { class: "stack" },
      panel(t("Recent tasks", "משימות אחרונות"), filter, noMatch, history, refreshBtn),
    );
  if (session.role !== "viewer") {
    const prompt = el("textarea", {
      id: "task-prompt",
      oninput:event => { preferences.taskDraft = event.target.value; },
      "aria-label": t("Task message", "תוכן המשימה"),
      required: true,
      maxlength: 4000,
      dir: "auto",
      placeholder: t("What should the team work on?", "על מה הצוות יעבוד?"),
    });
    const submit = el(
      "button",
      { class: "primary", type: "submit" },
      t("Run task", "הפעלת משימה"),
    );
    prompt.value = preferences.taskDraft ?? "";
    const strength = taskStrength();
    left.append(
      el(
        "section",
        { class: "panel hero" },
        el("h2", {}, t("New task", "משימה חדשה")),
        el(
          "form",
          {
            class: "form",
            onsubmit: safe(async () => {
              submit.disabled = true;
              const submitted = prompt.value;
              try {
                const job = await api("tasks", "POST", {
                  project,
                  prompt: prompt.value,
                  ...(strength ? {strength:strength.value} : {}),
                });
                if (preferences.taskDraft === submitted) delete preferences.taskDraft;
                if (currentGeneration !== generation) return;
                cursors.splice(1);
                selected = job.id;
                filter.value = "";
                layout.classList.add("show-task");
                if (!preferences.taskDraft) prompt.value = "";
                writeRoute(currentRoute());
                await refresh();
              } finally {
                submit.disabled = false;
              }
            }),
          },
          prompt,
          strength && toolOptions(t("Task options", "אפשרויות משימה"),
            field(t("Execution strength", "עוצמת ביצוע"), strength)),
          actions(submit),
        ),
      ),
    );
  }
  const layout = el("div", {class:"cols task-layout"}, right, left);
  const back = button(t("Back to tasks","חזרה למשימות"), () => {
    layout.classList.remove("show-task");
    const activeTask = history.querySelector('[aria-pressed="true"]:not([hidden])');
    (activeTask ?? filter).focus();
  }, "back-to-tasks");
  detail.className = "task-detail";
  left.append(back, detail);
  if (selected) layout.classList.add("show-task");
  const provider = session.models.provider;
  const modelStatus = session.models.ollama;
  right.append(
    panel(
      t("Inference", "הסקת מודל"),
      facts([
        [t("Provider", "ספק"), provider],
        modelStatus?.selection_mode === "auto"
          ? [t("Model routing", "ניתוב מודלים"), modelStatusLabel(t, modelStatus)]
          : [t("Engine model", "מודל המנוע"), modelStatus?.selected_model ?? session.models.models[provider]],
        [t("Concurrent tasks", "משימות במקביל"), session.limits.max_active],
      ]),
      provider === "mock"
        ? el(
            "p",
            { class: "muted" },
            t(
              "Mock produces simulated reports for workflow testing.",
              "ספק Mock מחזיר דוחות מדומים לבדיקת תהליך העבודה.",
            ),
          )
        : null,
    ),
  );
  view.append(layout);
  let requestController,
    historyKey,
    displayedTaskId = null,
    displayedTerminalId = null;
  function renderHistory(jobs, nextCursor) {
    const focusedId = history.contains(document.activeElement) ? document.activeElement.dataset.task : null;
    history.replaceChildren(
      ...jobs.map((j) =>
        el(
          "button",
          {
            class: "item", "data-task": j.id,
            "aria-pressed": j.id === selected,
            onclick: safe(async () => {
              selected = j.id;
              writeRoute(currentRoute());
              layout.classList.add("show-task");
              await refresh();
            }),
          },
          el("span", { class: "crop", dir: "auto" }, j.prompt),
          el(
            "span",
            { class: "row" },
            badge(j.status),
            el(
              "small",
              { class: "time" },
              new Date(j.created_at).toLocaleTimeString(language, {
                hour: "2-digit",
                minute: "2-digit",
              }),
            ),
          ),
        ),
      ),
    );
    function navigateHistory(newer) {
      if (newer) cursors.pop();
      else cursors.push(nextCursor);
      selected = null;
      return refresh();
    }
    if (cursors.length > 1 || nextCursor)
      history.append(
        actions(
          cursors.length > 1
            ? button(
                t("Newer tasks", "משימות חדשות יותר"),
                safe(() => navigateHistory(true)),
              )
            : null,
          nextCursor
            ? button(
                t("Older tasks", "משימות ישנות יותר"),
                safe(() => navigateHistory(false)),
              )
            : null,
        ),
      );
    if (!jobs.length)
      history.append(
        el(
          "p",
          { class: "muted" },
          session.role === "viewer"
            ? t("No tasks in this project yet.", "עדיין אין משימות בפרויקט הזה.")
            : t("Describe your first task in the new task form.", "אפשר להתחיל בתיאור העבודה בשדה המשימה החדשה."),
        ),
      );
    filter.hidden = jobs.length < 5 && !filter.value;
    filterTasks();
    if (focusedId) {
      const target = [...history.querySelectorAll(".item")].find(node => node.dataset.task === focusedId);
      target?.focus({preventScroll:true});
    }
  }
  async function refresh() {
    if (currentGeneration !== generation) return;
    clearTimeout(timer);
    requestController?.abort();
    requestController = new AbortController();
    const {signal} = requestController;
    const valid = () => currentGeneration === generation && !signal.aborted;
    const cursor = cursors.at(-1);
    let page;
    try {
      page = await api(historyBase + "?limit=25" + (cursor ? "&before=" + encodeURIComponent(cursor) : ""),
        "GET", undefined, signal);
    } catch (error) {
      if (!valid()) return;
      historyKey = null;
      filter.hidden = noMatch.hidden = true;
      history.replaceChildren(el("p", {role:"alert"}, t("Task history is unavailable. Use Refresh to try again.",
        "היסטוריית המשימות אינה זמינה. אפשר לנסות שוב בלחיצה על רענון.")));
      throw error;
    }
    if (!valid()) return;
    const {items:jobs, next_cursor:nextCursor} = page;
    if (!jobs.some((job) => job.id === selected))
      selected = jobs[0]?.id ?? null;
    // Background polling should leave keyboard focus and the scroll position intact.
    const key = JSON.stringify([selected, cursor, nextCursor, jobs.map(j => [j.id, j.status, j.prompt, j.created_at])]);
    if (key !== historyKey) {
      historyKey = key;
      renderHistory(jobs, nextCursor);
    }
    if (selected && selected !== displayedTerminalId) {
      if (displayedTaskId !== selected) {
        detail.replaceChildren(el("p", {role:"status"}, t("Loading execution trace…", "מעקב הביצוע בטעינה…")));
        displayedTaskId = null;
        displayedTerminalId = null;
      }
      const taskPath = historyBase + "/" + encodeURIComponent(selected);
      let j, events;
      try {
        [j, events] = await Promise.all([
          api(taskPath, "GET", undefined, signal),
          api(taskPath + "/events", "GET", undefined, signal),
        ]);
      } catch (error) {
        if (!valid()) return;
        detail.replaceChildren(el("p", {role:"alert"}, t("Execution trace is unavailable. Use Refresh to try again.",
          "מעקב הביצוע אינו זמין. אפשר לנסות שוב בלחיצה על רענון.")));
        throw error;
      }
      if (!valid()) return;
      reportFailedRun("Task failed", j, taskPath);
      const inner = panel(
        t("Task activity", "פעילות המשימה"),
        el(
          "div",
          { class: "row" },
          badge(j.status),
          el("small", { class: "time" }, j.id.slice(0, 10)),
        ),
        el("p", { dir: "auto" }, j.prompt),
        executionTree(events, agents, t, j.status),
        events.length === 200 ? el("p", {class:"muted"}, t("Trace shows the first 200 events. Additional events may be available in an export.",
          "מעקב הביצוע מציג את 200 האירועים הראשונים. ייתכן שאירועים נוספים זמינים בייצוא.")) : null,
        j.error ? el("p", { role: "alert" }, j.error) : null,
        j.result
          ? el(
              "details",
              {
                open: !events.some(
                  (e) =>
                    e.kind === "model.call" && e.detail.provider === "mock",
                ),
              },
              el("summary", {}, t("Consolidated report", "הדוח המאוחד")),
              el("pre", { class: "report", dir: "auto" }, j.result),
            )
          : null,
        j.usage?.calls
          ? toolOptions(t("Usage and cost", "שימוש ועלות"), facts([
              [t("Model calls", "קריאות למודל"), j.usage.calls],
              [t("Tokens", "טוקנים"), j.usage.total_tokens],
              [t("Cost (USD)", "עלות בדולר"), j.usage.cost_usd],
            ]))
          : null,
      );
      if (["queued", "running"].includes(j.status) && session.role !== "viewer")
        inner.append(
          button(
            t("Cancel task", "ביטול משימה"),
            safe(async () => {
              await api("tasks/" + j.id + "/cancel", "POST");
              await refresh();
            }),
            "danger",
          ),
        );
      const timeline = el(
        "ol",
        { class: "events" },
        events.map((e) =>
          el(
            "li",
            {},
            el("span", { class: "code" }, e.kind),
            " · ",
            e.detail.agent ||
              stateName(e.detail.status) ||
              e.detail.previous_task ||
              "",
            e.detail.depth !== undefined
              ? " · " + t("depth ", "עומק ") + e.detail.depth
              : "",
          ),
        ),
      );
      inner.append(
        el(
          "details",
          { "data-plan-section":"log" },
          el(
            "summary",
            {},
            t("Execution log", "יומן הרצה") + " (" + events.length + ")",
          ),
          timeline,
        ),
      );
      if (j.status === "completed" && session.role !== "viewer") {
        const msg = el("input", {
          required: true,
          maxlength: 1800,
          dir: "auto",
        });
        const followupStrength = taskStrength();
        const sendFollowup = el(
          "button",
          {},
          t("Send follow-up", "שליחת שאלת המשך"),
        );
        inner.append(
          el(
            "form",
            {
              class: "form",
              onsubmit: safe(async () => {
                sendFollowup.disabled = true;
                try {
                  const created = await api(
                    "tasks/" + j.id + "/followup",
                    "POST",
                    { prompt: msg.value, ...(followupStrength ? {strength:followupStrength.value} : {}) },
                  );
                  if (currentGeneration !== generation) return;
                  cursors.splice(1);
                  selected = created.id;
                  await refresh();
                } finally {
                  sendFollowup.disabled = false;
                }
              }),
            },
            field(t("Follow up on this result", "שאלת המשך על התוצאה"), msg),
            el("div", { class: "row" }, followupStrength, sendFollowup),
          ),
        );
      }
      if (session.role !== "viewer") {
        const url = historyBase + "/" + j.id;
        const exportJob = button(
          t("Export task", "ייצוא המשימה"),
          safe(async () => {
            const content = await api(url + "/export");
            const blob = URL.createObjectURL(
              new Blob([JSON.stringify(content, null, 2)], {
                type: "application/json",
              }),
            );
            el("a", { href: blob, download: "task-" + j.id + ".json" }).click();
            setTimeout(() => URL.revokeObjectURL(blob), 1000);
          }),
        );
        const erase =
          session.role === "admin" && !["running", "queued"].includes(j.status)
            ? button(
                t("Delete task", "מחיקת משימה"),
                safe(async () => {
                  if (
                    !confirm(
                      t(
                        "Permanently delete this task and its events?",
                        "למחוק לצמיתות את המשימה ואת יומן האירועים שלה?",
                      ) +
                        "\n" +
                        j.prompt.slice(0, 160),
                    )
                  )
                    return;
                  await api(url + "/delete", "POST", { confirm_id: j.id });
                  if (currentGeneration !== generation) return;
                  selected = null;
                  await refresh();
                }),
                "danger",
              )
            : null;
        inner.append(
          el(
            "details",
            {},
            el("summary", {}, t("Manage history", "ניהול היסטוריה")),
            actions(exportJob, erase),
          ),
        );
      }
      // Cache only when the history read already saw this terminal state. A task
      // can finish between the history, detail and event requests.
      const listed = jobs.find((job) => job.id === j.id);
      displayedTerminalId =
        listed?.status === j.status && !["running", "queued"].includes(j.status)
          ? j.id
          : null;
      const focused = document.activeElement;
      const focusedDisclosure = detail.contains(focused) && focused.matches("summary")
        ? focused.parentElement.dataset.planSection : null;
      const opened = new Set(Array.from(detail.querySelectorAll("details[open][data-plan-section]"),
        node => node.dataset.planSection));
      detail.replaceChildren(inner);
      if (displayedTaskId === j.id) {
        for (const node of inner.querySelectorAll("details[data-plan-section]")) {
          if (opened.has(node.dataset.planSection)) node.open = true;
          if (node.dataset.planSection === focusedDisclosure) node.querySelector("summary").focus({preventScroll:true});
        }
      }
      displayedTaskId = j.id;
    } else if (!selected) {
      displayedTaskId = null;
      displayedTerminalId = null;
      detail.replaceChildren();
    }
    if (valid() && jobs.some((j) => ["running", "queued"].includes(j.status)))
      timer = setTimeout(() => safe(refresh)(), 950);
  }
  safe(refresh)();
  return () => requestController?.abort();
}
if (signInConfig.localAccess) {
  openSession(true).catch(() => {}).finally(render);
} else {
  render();
}

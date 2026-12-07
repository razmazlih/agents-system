import * as signInConfig from "./login-key-limit.js";
import { pairing, hasMacLogin, macLoginProof, forgetMacLogin } from "./mac-login.js";
import { clearReports, rememberRequest, reportError, reportFailedRun, requestContext, responseDiagnostics, setReportSession } from "./error-report.js";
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
import { clusterPage } from "./cluster.js";
import { clusterPeerPage } from "./cluster-peer.js";
import { skillsPage } from "./skills.js";
import { projectTools } from "./project-tools.js";
import { workspacePage } from "./workspace.js";
import { readRoute, routeURL } from "./routes.js";
import { intelligencePage } from "./intelligence.js";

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
const intelligenceState = new Map();
let routeSubview, intelligenceView;
let sectionTarget;
let lastChatProject = null;
const main = document.querySelector("#app");
export const t = (en, he) => (language === "he" ? he : en);
const isHosted = () => session?.mode === "control";
const pages = () => isHosted() ? {
  clusterPeer: t("Shared Relay", "Relay משותפת"),
  intelligence: t("Intelligence center", "מרכז בקרה"),
  ...(session.role === "admin" && { cluster: t("Compute cluster", "אשכול מחשוב") }),
} : ({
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
  ...(session.features?.skills && { skills:t("Skills","מיומנויות") }),
  knowledge: t("Knowledge", "מאגר הידע"),
  recipes: t("Work templates", "תבניות עבודה"),
  ...(session.features?.automations && {
    automations: t("Scheduled workflows", "תהליכים מתוזמנים"),
  }),
  ...(session.features?.integrations && {
    integrations: t("Integrations", "אינטגרציות"),
    research: t("Research", "מחקר"),
  }),
  ...(session.role === "admin" && session.features?.lab_dashboard && { laboratory:t("Laboratory","מעבדה") }),
  ...(session.role === "admin" && session.features?.cluster && { cluster:t("Compute cluster","אשכול מחשוב") }),
  ...(session.role === "admin" && session.features?.cluster_peer && { clusterPeer:t("Shared Relay","Relay משותפת") }),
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
    response = await fetch("/api/" + path, {
      method,
      headers: {
        ...(activeToken ? {Authorization: "Bearer " + activeToken}
          : signInConfig.localAccess ? {"X-Relay-Local": "1"} : {}),
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch (error) {
    if (!signal?.aborted && token === activeToken) {
      const diagnostic = responseDiagnostics(context, null, "No HTTP response observed");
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
    if (!signal?.aborted && token === activeToken) {
      const expired = response.status === 401 && session;
      if (expired) logout({preserveRoute:true});
      if (!localErrors && error.code !== "execution_not_configured" && !(allowMissing && error.status === 404)) {
        const observation = expired ? {...diagnostic, epoch:undefined, facts:["The active session returned to sign-in"]} : diagnostic;
        reportError(error, "API response", {...observation, code:data?.code, accessKey:activeToken});
      }
    }
    throw error;
  }
  return response;
}
export async function api(path, method = "GET", body, signal, options) {
  const context = requestContext(path, method, options?.diagnosticSelection);
  const response = await apiResponse(path, method, body, signal, {...options, context});
  if (response.status === 204) return null;
  try {
    return await response.json();
  } catch (error) {
    if (!signal?.aborted) reportError(error, "Reading JSON response",
      responseDiagnostics(context, response, "Response body could not be read as JSON"));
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
  token = "";
  session = null;
  selected = null;
  agents = [];
  conversationState.clear();
  goalDrafts.clear();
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
  agents = info.mode === "control" ? [] : await api("agents");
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
    el("div", {class:"login-header"}, brand(), languageSwitch),
    el("section", {class:"entry"},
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
  return isHosted() ? "clusterPeer" : pages().conversations ? "conversations" :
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
function chooseProject(next) {
  if (next === project) return;
  project = next;
  selected = null;
  routeSubview = page === "intelligence" ? intelligenceState.get(project)?.subview ?? null : null;
  writeRoute(currentRoute());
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
  if (!session) {
    activeChrome = null;
    main.replaceChildren(login());
    return;
  }
  const titles = pages(),
    view = el("main", { class: "content", id: "workspace-content", tabindex:"-1", "aria-label":titles[page] });
  const {shell, rail, titleSlot, historyRail, closeDrawer, openSidebar, dispose} = createShell({
    t, titles, page, project, role:session.role, choose, chooseProject, languageButton:langButton, logout, view,
    localModelStatus: session.role === "viewer" ? null : session.models?.ollama,
    requestLocalModels: (method, body, signal) => api("local-models", method, body, signal, {localErrors:true}),
    showProjectInput: !isHosted() || page === "cluster", hosted:isHosted(),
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
    loadProjectChoices: titles.conversations || (isHosted() && page === "cluster")
      ? (signal) => api("projects", "GET", undefined, signal) : null,
  });
  disposeShell = dispose;
  const skip = t("Skip to content", "דילוג לתוכן");
  if (shell.isConnected) main.querySelector(".skip-link").textContent = skip;
  else main.replaceChildren(el("a", { class: "skip-link", href: "#workspace-content" }, skip), shell);
  activeChrome = {session,shell};
  if (page !== "conversations") view.append(el("h1", {class:"title", tabindex:"-1"}, titles[page]));
  const state = { session, agents, project, redraw: render, sectionTarget };
  const openConversations = titles.conversations ? () => choose("conversations") : null;
  if (page === "workspace") {
    if (!goalDrafts.has(project)) goalDrafts.set(project, {});
    disposePage = workspacePage(view, { ...state, choose, chooseProject, draft: goalDrafts.get(project) });
  }
  if (page === "tools") disposePage = projectTools(view, state);
  if (page === "tasks") disposePage = taskPage(view);
  if (page === "conversations") {
    lastChatProject = project;
    if (!conversationState.has(project)) conversationState.set(project, {});
    disposePage = conversationsPage(view, {
      ...state,
      chooseProject, rail, titleSlot, historyRail, closeDrawer, openSidebar, isSessionCurrent: () => session === state.session,
      routeConversation: (replace = false) => { if (session === state.session && project === state.project && page === "conversations") writeRoute(currentRoute(),replace); },
      saved: conversationState.get(project),
    });
  }
  if (page === "agents") agentsPage(view);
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
  if (page === "laboratory") disposePage = laboratoryPage(view);
  if (page === "cluster") disposePage = clusterPage(view,project,{hosted:isHosted(),chooseProject});
  if (page === "clusterPeer") disposePage = clusterPeerPage(view,project,{
    hosted:isHosted(),admin:session.role==="admin",hostedChatFlag:session.features?.hosted_chat_pilot,
  });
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
function agentsPage(view) {
  const list = el("div", {class:"agent-catalog"});
  const search = el("input", {type:"search", placeholder:t("Search agents","חיפוש סוכנים"),
    "aria-label":t("Search agents","חיפוש סוכנים"), oninput:draw});
  function draw() {
    const query = search.value.trim().toLocaleLowerCase();
    const matches = agents.filter(agent => [agent.label, agent.id, agent.role].join(" ").toLocaleLowerCase().includes(query));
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
  view.append(el("section", {class:"panel agent-directory"}, search, list));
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
function taskPage(view) {
  const historyBase = "projects/" + encodeURIComponent(project) + "/history";
  const cursors = [null];
  const detail = el("div", {}),
    history = el("div", {}),
    currentGeneration = generation;
  const refreshBtn = button(
    t("Refresh", "רענון"),
    safe(() => refresh()),
  );
  const left = el("div", { class: "stack" }),
    right = el(
      "div",
      { class: "stack" },
      panel(t("Recent tasks", "משימות אחרונות"), history, refreshBtn),
    );
  if (session.role !== "viewer") {
    const prompt = el("textarea", {
      id: "task-prompt",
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
              try {
                const job = await api("tasks", "POST", {
                  project,
                  prompt: prompt.value,
                  ...(strength ? {strength:strength.value} : {}),
                });
                if (currentGeneration !== generation) return;
                cursors.splice(1);
                selected = job.id;
                layout.classList.add("show-task");
                prompt.value = "";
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
    history.querySelector('[aria-pressed="true"]')?.focus();
  }, "back-to-tasks");
  detail.className = "task-detail";
  left.append(back, detail);
  if (selected) layout.classList.add("show-task");
  const provider = session.models.provider;
  right.append(
    panel(
      t("Inference", "הסקת מודל"),
      facts([
        [t("Provider", "ספק"), provider],
        [t("Model", "מודל"), session.models.ollama?.selected_model ?? session.models.models[provider]],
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
    displayedTaskId = null,
    displayedTerminalId = null;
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
      history.replaceChildren(el("p", {role:"alert"}, t("Task history is unavailable. Use Refresh to try again.",
        "היסטוריית המשימות אינה זמינה. אפשר לנסות שוב בלחיצה על רענון.")));
      throw error;
    }
    if (!valid()) return;
    const {items:jobs, next_cursor:nextCursor} = page;
    if (!jobs.some((job) => job.id === selected))
      selected = jobs[0]?.id ?? null;
    history.replaceChildren(
      ...jobs.map((j) =>
        el(
          "button",
          {
            class: "item",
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
          ? facts([
              [t("Model calls", "קריאות למודל"), j.usage.calls],
              [t("Tokens", "טוקנים"), j.usage.total_tokens],
              [t("Cost (USD)", "עלות בדולר"), j.usage.cost_usd],
            ])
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
          { open: ["queued", "running"].includes(j.status) },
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

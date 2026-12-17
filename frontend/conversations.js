import { icon, lineIcon } from "./icons.js";
import { chatOutline } from "./chat-outline.js";
import { deliveryState } from "./delivery-state.js";
import { strategySelection } from "./chat-strategy.js";
import { rememberRequest, reportError, reportFailedRun, requestContext, responseDiagnostics } from "./error-report.js";
import { messageMemory } from "./message-memory.js";
import { depthLabel, depthSlider } from "./strength.js";
import { actions, button, el, field, statusMessage } from "./dom.js";
import { api, apiResponse, badge, notify, safe, t } from "./app.js";
import { chatModeChoices, currentStage, executionPlan, modeLabels, updatePlanStrip, verificationSummary } from "./plan.js";
import { memorySources } from "./knowledge-memory.js";
import { projectInstructions, repositoryProgress, repositoryReview } from "./repository.js";
import { engineeringDeliveryLinks } from "./engineering.js";
import { developmentEnvironment } from "./development.js";
import { managedApplication } from "./application.js";
import { copyText, renderAnswer } from "./message-format.js";
import { renderChatAnswer } from "./chat-sources.js";
import { forgetHistoryEntry, historyEntries, historyRow } from "./chat-history.js";
import { quotedPassage, replyCards, selectionReply } from "./chat-quotes.js";
import { chatError, researchPlan, webReviewPanel, webActivity } from "./chat-research.js";
import { liveModelRoutes, modelActivitySummary, updateModelRoutes } from "./execution-trace.js";

function projectRunLabel(mode, projectName) {
  if (!["application", "engineering", "repository"].includes(mode)) return null;
  return el("span", {class:"muted", "data-execution-route":mode}, modeLabels()[mode], " · ",
    t("Workspace", "סביבת עבודה"), " ", el("bdi", {}, projectName));
}

function routingFailure(code) {
  switch (code) {
    case "project_changed": return t("The project changed. Load the latest version and review your draft before sending it again.",
      "הפרויקט השתנה. טענו את הגרסה העדכנית ובדקו את הטיוטה לפני שתשלחו אותה שוב.");
    case "project_busy": return t("Another chat is updating this project. Your draft is saved. Reload after the update.",
      "שיחה אחרת מעדכנת את הפרויקט. הטיוטה נשמרה. אפשר לטעון את הגרסה העדכנית בסיום העדכון.");
    case "execution_not_configured": return t(
      "Building or editing a project needs a Relay instance with an execution broker and a real local model. Your draft is still here.",
      "כדי לבנות או לערוך פרויקט צריך להפעיל את Relay עם שירות ביצוע מבודד ומודל מקומי אמיתי. הטיוטה שלך עדיין כאן.",
    );
    case "broker_unavailable": return t("The execution broker is unavailable. Your draft is still here.",
      "שירות הביצוע אינו זמין. הטיוטה שלך עדיין כאן.");
    case "broker_upgrade_required": return chatError({code}) + " " +
      t("Your draft is still here.", "הטיוטה שלך עדיין כאן.");
    case "capability_denied": return t("The execution broker does not support this route. Your draft is still here.",
      "שירות הביצוע אינו תומך במסלול הזה. הטיוטה שלך עדיין כאן.");
    case "workspace_required": return t("Which repository should Relay change? Choose the project and repository mode.",
      "איזה מאגר קוד Relay צריכה לשנות? בחרו את הפרויקט ואת מצב הנדסת מאגר הקוד.");
    case "discussion_requested": return t("This request asks for advice or excludes edits. Choose a chat mode to continue.",
      "הבקשה מיועדת לייעוץ או מגבילה עריכה. בחרו מצב שיחה כדי להמשיך.");
    default: return null;
  }
}

const active = (run) => ["queued", "running"].includes(run?.status);
const route = (part) => encodeURIComponent(part);
const writeRequestId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)),
  byte => byte.toString(16).padStart(2, "0")).join("");
function assistantSpeaker() {
  return el("strong", {lang:"en"}, el("i", {class:"mark", "aria-hidden":"true"}), "Relay");
}

function copyMessageButton(message) {
  const label = t("Copy message", "העתקת הודעה");
  const icon = el("i", {class:"copy-icon", "aria-hidden":"true"});
  let feedback;
  const copy = el("button", {type:"button", class:"message-action copy-message", title:label, "aria-label":label,
    onclick:async () => {
      const parts = (message.replies ?? []).flatMap(({quote, comment}) => [quote, comment]);
      const content = [...parts, message.content].filter(Boolean).join("\n\n");
      try {
        if (await copyText(content, copy)) {
          clearTimeout(feedback);
          icon.className = "";
          icon.textContent = "✓";
          copy.setAttribute("aria-label", t("Copied", "הועתק"));
          feedback = setTimeout(() => {
            icon.textContent = "";
            icon.className = "copy-icon";
            copy.setAttribute("aria-label", label);
          }, 1800);
          return;
        }
      } catch { /* Clipboard access can be unavailable. */ }
      reportError(null, "Copy chat message failed");
      notify(t("Could not copy the message", "העתקת ההודעה נכשלה"));
    }}, icon);
  return copy;
}

function messageActions(message, memory) {
  const label = t("Message actions", "פעולות להודעה");
  const group = el("div", {class:"message-action-buttons", id:`message-actions-${message.id}`},
    copyMessageButton(message), memory);
  const toggle = el("button", {type:"button", class:"message-action message-actions-toggle",
    title:label, "aria-label":label, "aria-controls":group.id, "aria-expanded":false,
    onclick: () => {
      const opening = toggle.getAttribute("aria-expanded") === "false";
      const previous = toggle.closest(".transcript").querySelector('.message-actions-toggle[aria-expanded="true"]');
      previous?.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-expanded", String(opening));
    }}, lineIcon("M4 12h.01M12 12h.01M20 12h.01"));
  return el("div", {class:"message-actions", onkeydown: event => {
    if (event.key !== "Escape" || toggle.getAttribute("aria-expanded") !== "true") return;
    event.stopPropagation();
    toggle.setAttribute("aria-expanded", "false");
    toggle.focus();
  }}, toggle, group);
}

async function readEvents(path, cursor, signal, receive, onFailure, origin) {
  const url = `${path}/stream?after=${cursor}`;
  const context = requestContext(url, "GET", null, origin);
  let stage = "Opening the event stream";
  let response;
  let reader;
  let pending = "";
  let data = [];
  try {
    response = await apiResponse(url, "GET", undefined, signal, {context, localErrors:true});
    stage = "Reading the event stream body";
    reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    while (!signal.aborted) {
      stage = "Reading the event stream body";
      const { value, done } = await reader.read();
      if (done) break;
      pending += value;
      let end;
      while ((end = pending.indexOf("\n")) !== -1) {
        const line = pending.slice(0, end).replace(/\r$/, "");
        pending = pending.slice(end + 1);
        if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
        if (!line && data.length) {
          stage = "Decoding an event as JSON";
          const event = JSON.parse(data.join("\n"));
          data = [];
          stage = "Applying a conversation event";
          await receive(event);
        }
      }
    }
  } catch (error) {
    const observation = response ? responseDiagnostics(context, response, stage)
      : {...(error.diagnostic ?? responseDiagnostics(context, null, stage)), outcome:stage};
    rememberRequest(observation);
    onFailure(error.diagnostic && response ? error.diagnostic : observation);
    throw error;
  } finally {
    if (reader) {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  }
}

const submitButton = (en, he) =>
  el("button", { type: "submit", class: "primary" }, t(en, he));
const empty = (en, he) => el("p", { class: "muted" }, t(en, he));

export function conversationsPage(
  view,
  { project, chooseProject, openStartedProject, openQuickStart, projectLabel, choose, titles, agents, saved, session, rail,
    historyRail = rail, titleSlot, closeDrawer, openSidebar, isSessionCurrent, routeConversation = () => {} },
) {
  if (session.role === "viewer") {
    view.append(
      empty(
        "Conversations require an operator or administrator key.",
        "לגישה לשיחות נדרש מפתח מפעיל או מנהל.",
      ),
    );
    return;
  }

  const page = new AbortController();
  const stage = view.closest(".stage");
  const viewport = window.visualViewport;
  function fitViewport() {
    // Some mobile browsers shrink only the visual viewport when the keyboard opens.
    // Pinch zoom stays under browser control.
    if (viewport.scale === 1 && viewport.height < window.innerHeight - 1) {
      stage.style.setProperty("--chat-visible-height", Math.floor(viewport.height) + "px");
    } else {
      stage.style.removeProperty("--chat-visible-height");
    }
  }
  if (viewport) {
    fitViewport();
    viewport.addEventListener("resize", fitViewport, {signal:page.signal});
  }
  const drafts = saved.drafts ??= new Map();
  const sending = saved.sending ??= new Map();
  const application = session.features?.application ? managedApplication(project, session.role === "admin", page.signal) : null;
  const environment = session.features?.development
    ? developmentEnvironment(project, session.role === "admin", page.signal) : null;
  const projectTools = el("details", { class: "chat-project-tools", hidden: true },
    el("summary", {}, t("Project tools", "כלי הפרויקט")), el("div", {}, environment, application));
  let turn;
  const base = "projects/" + route(project) + "/conversations";
  const trackProject = project !== "default" && session.features?.quick_start;
  const read = (path, signal = page.signal, diagnosticOrigin) =>
    api(path, "GET", undefined, signal, {diagnosticOrigin});
  const projects = el("div", { class: "chat-projects" });
  let projectName = project;
  const projectMenu = el("section", {id:"chat-project-picker", class:"chat-project-popover", popover:"auto",
    "aria-labelledby":"chat-project-title"},
    el("header", {class:"chat-project-header"},
      el("h2", {id:"chat-project-title"}, t("Projects", "פרויקטים")),
      el("button", {type:"button", class:"icon-button", popovertarget:"chat-project-picker", popovertargetaction:"hide",
        "aria-label":t("Close project picker", "סגירת בורר הפרויקטים")},
        lineIcon("m6 6 12 12M18 6 6 18"))),
    projects, projectTools);
  const list = el("div", { class: "conversation-list" });
  const filterLabel = t("Filter loaded chats", "סינון השיחות שנטענו");
  const filter = el("input", {class:"chat-history-filter", type:"search", dir:"auto",
    value:saved.historyFilter ?? "", placeholder:t("Search recent chats", "חיפוש בשיחות האחרונות"),
    "aria-label":filterLabel, "aria-keyshortcuts":"Control+K Meta+K", title:filterLabel});
  const historySearch = el("div", {class:"chat-history-search"},
    lineIcon("M15.5 15.5 21 21M18 11a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z"), filter);
  const noMatches = el("p", {class:"chat-no-matches", hidden:true, role:"status"},
    t("No matches in loaded chats.", "לא נמצאו התאמות בשיחות שנטענו."));
  function filterChats() {
    saved.historyFilter = filter.value;
    const match = filter.value.trim().toLocaleLowerCase();
    let count = 0;
    for (const row of list.children) {
      row.hidden = !row.dataset.title.toLocaleLowerCase().includes(match);
      if (!row.hidden) count++;
    }
    noMatches.hidden = !match || count > 0;
  }
  filter.addEventListener("input", filterChats);
  filter.addEventListener("keydown", event => {
    if (event.isComposing || !["ArrowDown", "Enter"].includes(event.key)) return;
    const matches = list.querySelectorAll(".chat-history-row:not([hidden]) > .item");
    if (!matches.length) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      matches[0].focus();
    } else if (filter.value.trim() && matches.length === 1) {
      event.preventDefault();
      matches[0].click();
    }
  });
  const thread = el("section", { class: "chat-thread" });
  function loading() {
    thread.replaceChildren(statusMessage("loading", t("Loading conversation…", "השיחה נטענת…")));
  }
  function unavailable(retry) {
    thread.replaceChildren(el("div", {class:"project-setup"},
      statusMessage("error", t("Could not load this conversation. Check your connection and try again.",
        "לא ניתן לטעון את השיחה. כדאי לבדוק את החיבור ולנסות שוב.")),
      button(t("Try again", "ניסיון חוזר"), safe(retry))));
  }
  const newChat = button(t("New chat", "שיחה חדשה"), safe(() => {
    closeDrawer();
    return showConversation(null, true);
  }), "chat-new");
  newChat.prepend(icon("plus", "chat-icon"));
  newChat.disabled = true;
  view.classList.add("chat-view");
  view.append(thread, projectMenu);
  let items = [];
  let hasMoreConversations = false;
  const deletedConversations = new Set();
  const moreConversations = button(
    t("More conversations", "שיחות נוספות"),
    safe(async () => {
      moreConversations.disabled = true;
      try {
        const cursor = items.at(-1)?.id;
        const next = await read(cursor ? `${base}?before=${route(cursor)}` : base);
        if (page.signal.aborted) return;
        items = [...items, ...next.filter(item => !deletedConversations.has(item.id))];
        hasMoreConversations = next.length === 100;
        renderConversationList(saved.conversation);
      } finally {
        moreConversations.disabled = false;
      }
    }),
  );
  moreConversations.hidden = true;
  const history = el("section", { class: "chat-history", hidden: true },
    el("h2", {}, t("Chat history", "היסטוריית שיחות"), el("kbd", {dir:"ltr", "aria-hidden":true},
      /Mac/.test(navigator.platform) ? "⌘ K" : "Ctrl K")), historySearch, list, noMatches, moreConversations);
  document.addEventListener("keydown", event => {
    if (history.hidden || event.defaultPrevented || event.isComposing || event.altKey || event.shiftKey ||
      !(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "k" || document.querySelector("dialog[open]")) return;
    event.preventDefault();
    if (projectMenu.matches(":popover-open")) projectMenu.hidePopover();
    openSidebar();
    historyRail.scrollTop = 0;
    filter.focus({preventScroll:true});
    filter.select();
  }, {signal:page.signal});
  rail.append(newChat);
  const noHistory = el("p", {class:"empty-history", hidden:true},
    t("Chats in this project will appear here.", "שיחות בפרויקט יופיעו כאן."));
  historyRail.append(history, noHistory);

  async function loadProjects() {
    let pageItems = await read("projects");
    if (page.signal.aborted) return;
    let selectedProject = pageItems.find((item) => item.id === project);
    if (!selectedProject && pageItems.length === 100) {
      try {
        selectedProject = await api("projects/" + route(project), "GET", undefined, page.signal, {allowMissing:true});
      } catch (error) {
        if (error.status !== 404) throw error;
      }
      if (page.signal.aborted) return;
    }
    projectName = selectedProject?.title ?? project;
    if (projectLabel && /^quick-[0-9a-f]{32}$/.test(project)) {
      projectLabel.textContent = projectName;
      projectLabel.title = project;
    }
    const picker = el("div", {class:"chat-project-choices", role:"group",
      "aria-label":t("Saved projects", "פרויקטים שמורים")});
    const searchLabel = t("Filter loaded projects", "סינון הפרויקטים שנטענו");
    const search = el("input", {type:"search", dir:"auto", placeholder:t("Search projects", "חיפוש פרויקטים"),
      autofocus:true, "aria-label":searchLabel, oninput: () => renderProjectPicker()});
    const searchField = el("div", {class:"chat-project-search"},
      lineIcon("M15.5 15.5 21 21M18 11a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z"), search);
    search.addEventListener("keydown", event => {
      if (event.isComposing || !["ArrowDown", "Enter"].includes(event.key)) return;
      const results = picker.querySelectorAll("button");
      if (!results.length) return;
      if (event.key === "ArrowDown") {
        event.preventDefault();
        results[0].focus();
      } else if (search.value.trim() && results.length === 1) {
        event.preventDefault();
        results[0].click();
      }
    });
    const noMatches = el("p", {class:"chat-no-matches", role:"status", hidden:true},
      t("No matches in loaded projects.", "לא נמצאו פרויקטים תואמים ברשימה."));
    let after = pageItems.length === 100 ? pageItems.at(-1).id : null;
    const moreProjects = button(
      t("More projects", "פרויקטים נוספים"),
      safe(async () => {
        moreProjects.disabled = true;
        try {
          const next = await read("projects?after=" + route(after));
          if (page.signal.aborted) return;
          pageItems = [...pageItems, ...next];
          after = next.length === 100 ? next.at(-1).id : null;
          renderProjectPicker();
        } finally {
          moreProjects.disabled = false;
        }
      }),
    );
    function renderProjectPicker() {
      const choices = new Map(pageItems.map((item) => [item.id, item]));
      if (selectedProject) choices.delete(project);
      const ordered = selectedProject ? [selectedProject, ...choices.values()] : [...choices.values()];
      searchField.hidden = ordered.length <= 5 && after == null;
      const query = search.value.trim().toLocaleLowerCase();
      const matches = ordered.filter(item =>
        [item.title, item.id].some(value => value.toLocaleLowerCase().includes(query)));
      picker.replaceChildren(...matches.map(item => {
        const current = item.id === project;
        return el("button", {type:"button", class:"chat-project-choice", title:item.title,
          "data-project":item.id, "aria-current":current ? "true" : null, autofocus:current && searchField.hidden,
          onclick: () => {
            if (current) projectMenu.hidePopover();
            else chooseProject(item.id);
          }},
          icon("workspace", "chat-icon"),
          el("bdi", {dir:"auto"}, ordered.some(other => other.id !== item.id && other.title === item.title)
            ? item.title + " · " + (item.id.startsWith("quick-") ? item.id.slice(-8) : item.id) : item.title),
          current ? lineIcon("m5 12 4 4L19 6") : null);
      }));
      noMatches.hidden = !query || matches.length > 0;
      moreProjects.hidden = after == null;
    }
    renderProjectPicker();
    const id = el("input", {
      required: true,
      maxlength: 48,
      dir: "ltr",
      pattern: "[a-zA-Z0-9][a-zA-Z0-9_\\-]{0,47}",
      value: selectedProject ? "" : project,
    });
    const title = el("input", { required: true, maxlength: 100, dir: "auto",
      autofocus: !selectedProject && searchField.hidden });
    const submit = submitButton("Create project", "יצירת פרויקט");
    const create = el(
      "details",
      { class: "conversation-create", open: !selectedProject },
      el("summary", {}, t("New project", "פרויקט חדש")),
      session.features?.quick_start ? button(t("Quick Start · describe what to build", "התחלה מהירה · תארו מה לבנות"), () => {
        projectMenu.hidePopover();
        if (project === "default") newChat.click();
        else openQuickStart();
      }) : null,
      el(
        "form",
        {
          class: "form",
          onsubmit: safe(async () => {
            submit.disabled = true;
            try {
              const created = await api("projects", "POST", {
                id: id.value,
                title: title.value.trim(),
              });
              if (page.signal.aborted) return;
              if (created.id === project) await loadProjects();
              else chooseProject(created.id);
            } finally {
              submit.disabled = false;
            }
          }),
        },
        field(t("Project ID", "מזהה פרויקט"), id),
        field(t("Project name", "שם הפרויקט"), title),
        submit,
      ),
    );
    projects.replaceChildren(searchField, picker, noMatches, moreProjects, create);
    if (selectedProject && session.features?.project_rename) {
      const name = el("input", {required:true, maxlength:100, dir:"auto", value:projectName});
      const save = submitButton("Save name", "שמירת השם");
      const rename = el("details", {class:"conversation-create"},
        el("summary", {}, t("Rename project", "שינוי שם הפרויקט")),
        el("form", {class:"form", onsubmit:safe(async () => {
          if (save.disabled || !name.value.trim()) return;
          save.disabled = true;
          try {
            await api("projects/" + route(project) + "/rename", "POST",
              {title:name.value.trim(), expected_title:projectName});
            if (page.signal.aborted) return;
            projectMenu.hidePopover();
            await loadProjects();
          } finally {
            save.disabled = false;
          }
        })}, field(t("New project name", "שם חדש לפרויקט"), name), save));
      projects.append(rename);
    }
    if (selectedProject && titles.tools && session.features?.engineering)
      projects.append(button(t("Open code and files", "פתיחת קוד וקבצים"), () => choose("tools","source"), "project-link"));
    projectTools.hidden = !selectedProject || !(application || environment);
    if (selectedProject) await loadConversations();
    else
      thread.replaceChildren(
        el("div", {class:"project-setup"}, empty(
          "Save this project to start a conversation.",
          "יש לשמור את הפרויקט כדי להתחיל שיחה.",
        ), el("button", {type:"button", class:"primary", popovertarget:"chat-project-picker",
          onclick: () => { create.open = true; }},
          t("Set up project", "הגדרת פרויקט"))),
      );
  }

  async function loadConversations() {
    const pageItems = await read(base);
    if (page.signal.aborted) return;
    items = pageItems;
    hasMoreConversations = items.length === 100;
    newChat.disabled = false;
    // Resume the most recent project chat after a restart.
    // Explicit New Chat uses null and must always keep its empty draft.
    const initial = saved.conversation === undefined && /^quick-[0-9a-f]{32}$/.test(project) && items[0];
    if (initial) {
      saved.conversation = initial.id;
      routeConversation(true);
    }
    await showConversation(saved.conversation ?? null);
  }

  function renderConversationList(id) {
    const choices = new Map(items.map((item) => [item.id, item]));
    if (
      saved.conversationRecord &&
      saved.conversationRecord.id === id &&
      !choices.has(id)
    )
      choices.set(id, saved.conversationRecord);
    saved.recents = historyEntries([...choices.values()], document.documentElement.lang);
    list.replaceChildren(
      ...saved.recents.map(item => historyRow(item, {
        t,
        selected:item.id === id,
        open:safe(() => { closeDrawer(); return showConversation(item.id, true); }),
        erase:safe(() => eraseConversation(item.id)),
      })),
    );
    moreConversations.hidden = !hasMoreConversations;
    history.hidden = choices.size === 0 && !hasMoreConversations;
    noHistory.hidden = !history.hidden;
    filterChats();
  }

  async function eraseConversation(id) {
    if (sending.has(id)) {
      notify(t("Finish or cancel the active run before deleting this chat.",
        "כדי למחוק את השיחה, יש להמתין לסיום הריצה הפעילה או לבטל אותה."));
      return;
    }
    await api(`${base}/${route(id)}/delete`, "POST", {confirm_id:id});
    const selected = saved.conversation === id;
    forgetHistoryEntry(saved, id);
    if (page.signal.aborted) return;
    deletedConversations.add(id);
    items = items.filter(item => item.id !== id);
    notify(t("Chat deleted.", "השיחה נמחקה."));
    if (selected) {
      routeConversation(true);
      await showConversation(null);
    } else {
      renderConversationList(saved.conversation);
    }
    (history.hidden ? newChat : filter).focus({preventScroll:true});
  }

  async function showConversation(id, focus = false) {
    turn?.abort();
    titleSlot?.replaceChildren();
    const request = new AbortController();
    turn = request;
    const visible = () => !page.signal.aborted && !request.signal.aborted;
    saved.conversation = id;
    if (focus) routeConversation();
    renderConversationList(id);
    // Retire the previous editor before awaiting a fresh project's head.
    // Otherwise input can attach to the old chat and vanish on hydration.
    if (id || trackProject || sending.has(id))
      loading();
    // A new view may mount while the previous view is still posting this draft.
    // Wait before reading its transcript or offering another submit button.
    if (sending.has(id)) {
      await sending.get(id).catch(() => {});
      if (!visible()) return;
      id = saved.conversation;
    }
    let url = id && base + "/" + route(id);
    let conversation;
    try {
      conversation = id ? await read(url, request.signal) : { messages: [], runs: [], next_cursor: null };
      if (!id && trackProject)
        conversation.project_revision = (await read("projects/" + route(project), request.signal)).revision;
    } catch (error) {
      if (!visible()) return;
      if (!id || ![403,404].includes(error.status)) {
        unavailable(() => showConversation(id, true));
        return;
      }
      saved.conversation = null;
      delete saved.conversationRecord;
      routeConversation(true);
      notify(t("That conversation is unavailable in this project.","השיחה אינה זמינה בפרויקט הזה."));
      return showConversation(null);
    }
    if (!visible()) return;
    if (id) saved.conversationRecord = { id, title: conversation.title, created_at:conversation.created_at };
    renderConversationList(id);
    const runPanels = new Map();
    let pending = false;
    let routingReceipt = null;
    let stopping = false;
    let conversationRequest = 0;
    let before = conversation.next_cursor;
    let olderMessages = [];
    let olderRuns = [];
    const messages = el("ol", {
      class: "transcript",
      "aria-label": t("Messages", "הודעות"),
    });
    document.addEventListener("click", event => {
      const expanded = messages.querySelector('.message-actions-toggle[aria-expanded="true"]');
      if (expanded && !expanded.parentElement.contains(event.target)) {
        expanded.setAttribute("aria-expanded", "false");
      }
    }, {signal:request.signal});
    const older = button(
      t("Older messages", "הודעות קודמות"),
      safe(async () => {
        older.disabled = true;
        try {
          const head = conversation.runs.at(-1)?.id;
          const history = await read(`${url}?before=${before}`, request.signal);
          if (!visible() || head !== conversation.runs.at(-1)?.id) return;
          const previousHeight = scroller.scrollHeight;
          const previousTop = scroller.scrollTop;
          olderMessages = [...history.messages, ...olderMessages];
          olderRuns = [...history.runs, ...olderRuns];
          before = history.next_cursor;
          renderConversation(false);
          scroller.scrollTop = previousTop + scroller.scrollHeight - previousHeight;
        } finally {
          older.disabled = false;
        }
      }),
    );
    const chooseProjectLabel = t("Switch project", "החלפת פרויקט");
    const currentProject = el("button", {class:"chat-compose-project", type:"button",
      popovertarget:"chat-project-picker", "aria-label":chooseProjectLabel, "aria-description":projectName,
      title:`${chooseProjectLabel} · ${projectName}`},
      icon("workspace", "chat-icon"), el("bdi", {dir:"auto"}, projectName));
    const heading = el("h1", {}, t("What are we working on?", "על מה נעבוד היום?"));
    const revision = conversation.project_revision;
    const welcome = el("header", { class: "chat-welcome" },
      el("span", {class:"relay-symbol", "aria-hidden":true}),
      revision && session.features?.engineering ? el("div", {}, heading,
        el("button", {class:"chat-current-build", type:"button", title:revision,
          onclick:() => choose("tools", "source")},
          icon("workspace", "chat-icon"), t("Project files", "קובצי הפרויקט"), " · ",
          el("bdi", {dir:"ltr"}, revision.slice(0, 12)))) : heading);
    const index = chatOutline(messages, t);
    const title = el("h1", { class: "chat-title", dir: "auto" }, conversation.title ?? "");
    if (saved.goalSeed && saved.goalSeed.id === id) {
      if (!conversation.messages.length && !drafts.has(id)) {
        drafts.set(id, { text: saved.goalSeed.prompt, mode: saved.goalSeed.mode, paths: "" });
      }
      delete saved.goalSeed;
    }
    const draftState = drafts.get(id) ?? { text: "", mode: "auto", paths: "" };
    const draft = el("textarea", {
      maxlength: 4000,
      required: true,
      dir: "auto",
      rows: 1,
      "aria-label": t("Message Relay", "הודעה ל־Relay"),
      placeholder: t("Ask a question or start a task", "כתבו שאלה או משימה"),
    });
    draft.value = draftState.text;
    const replies = draftState.replies ??= [];
    // Keep a lost-response check with the draft if the user visits another tool.
    function matchingMessage(receipt) {
      return conversation.messages.find(message => message.id > receipt.after &&
        message.role === "user" && message.content === receipt.prompt &&
        (message.replies?.length ?? 0) === receipt.submitted.length &&
        receipt.submitted.every((reply, index) => reply.quote === message.replies[index].quote &&
          reply.comment === message.replies[index].comment));
    }
    function clearSubmitted({typedText, originalReplies, submitted, resend}) {
      if (resend) return;
      delete draftState.startKey;
      if (draftState.text === typedText) {
        draftState.text = "";
        delete draftState.projectRevision;
      }
      originalReplies.forEach((reply, index) => {
        const position = replies.indexOf(reply);
        if (position >= 0 && reply.comment === submitted[index].comment) replies.splice(position, 1);
      });
      draft.value = draftState.text;
    }
    function saveDraft() {
      drafts.set(id, draftState);
      updateControls();
    }
    draft.addEventListener("input", () => {
      draftState.text = draft.value;
      if (trackProject && draft.value) draftState.projectRevision ??= conversation.project_revision ?? "empty";
      if (!draft.value) delete draftState.projectRevision;
      saveDraft();
    });
    const replyEditor = replyCards(replies, draft, t, notify, saveDraft, request.signal, messages);
    const suggestions = [
      [t("Plan a task", "תכנון משימה"),
        t("Help me break this task into steps: ", "עזור לי לחלק את המשימה הבאה לשלבים: "),
        "M9 6h11M9 12h11M9 18h11M3 6l1 1 2-3M3 12l1 1 2-3M3 18l1 1 2-3"],
      [t("Summarize notes", "סיכום הערות"),
        t("Summarize these notes and list the next steps: ", "סכם את ההערות הבאות וציין מה כדאי לעשות בהמשך: "),
        "M5 3h10l4 4v14H5z M14 3v5h5 M8.5 12h7M8.5 16h5"],
      [t("Compare options", "השוואת אפשרויות"),
        t("Compare the benefits and tradeoffs of these options: ", "השווה בין האפשרויות הבאות ופרט את היתרונות והחסרונות של כל אחת: "),
        "M4 5h6v14H4z M14 5h6v14h-6z M6.5 9h1M16.5 9h1 M6.5 12h1M16.5 12h1"],
    ];
    const starters = el("div", {class:"chat-starters", role:"group",
      "aria-label":t("Conversation starters", "הצעות לפתיחת שיחה")},
      suggestions.map(([label, prompt, icon]) => el("button", {
        type:"button", onclick:() => {
          if (draft.value || pending) return;
          draft.value = prompt;
          draft.dispatchEvent(new Event("input"));
          draft.focus();
          draft.setSelectionRange(prompt.length, prompt.length);
        },
      }, lineIcon(icon), label)));
    const modes = new Map(chatModeChoices(session.features));
    let executionMode = modes.has(draftState.mode) ? draftState.mode : "auto";
    const strengthPolicy = session.execution_strength;
    const strength = strengthPolicy ? depthSlider(t, strengthPolicy,
      draftState.strength ?? conversation.runs.at(-1)?.strength) : null;
    const strategy = strategySelection(t, (signal, path) =>
      api("projects/" + route(project) + "/learning/strategies" + (path === "conversation" ? "" : "?path=" + path),
        "GET", undefined, signal, {localErrors:true}), request.signal);
    // A compatible route can appear as soon as the operator changes depth.
    // Keep it reachable when the execution-mode disclosure is collapsed.
    strength?.element.append(strategy.element);
    function strategyPath() {
      if (replies.length) return null;
      if (executionMode === "dynamic" && strength?.value() === "medium") return "conversation";
      if (executionMode === "auto" && strength?.value() === "deep") return "auto_deep_graph";
      return null;
    }
    const paths = el("textarea", { dir: "ltr", rows: 2 });
    paths.value = draftState.paths;
    paths.addEventListener("input", () => { draftState.paths = paths.value; drafts.set(id, draftState); });
    const repositoryOptions = el("div", { class: "stack chat-repository-options", hidden: executionMode !== "repository" },
      field(t("Permitted paths (optional, one per line)", "נתיבים מותרים (אופציונלי, נתיב בכל שורה)"), paths),
      el("small", { class: "muted" }, t(
        "Leave blank to use eligible existing modules. List up to 24 exact paths to restrict edits or permit a new file.",
        "אפשר להשאיר ריק כדי להשתמש במודולים המותרים הקיימים. ניתן לציין עד 24 נתיבים מדויקים להגבלת עריכות או להוספת קובץ.",
      )), projectInstructions(project, request.signal));
    const optionsLabel = t("Chat options", "אפשרויות שיחה");
    const optionsToggle = el("button", {type:"button", class:"chat-options-toggle",
      "aria-label":optionsLabel, "aria-expanded":"false", "aria-controls":"chat-options"},
      lineIcon("M4 7h5m4 0h7M4 17h10m4 0h2M9 4v6m5 4v6"));
    const selection = el("span", {class:"composer-choice", "aria-hidden":true});
    const modeLabel = t("Execution mode", "מצב ביצוע");
    const modeCurrent = el("span", {class:"chat-mode-current"});
    const modeHelp = el("p", {class:"chat-mode-help"});
    const showModeHelp = (value) => { modeHelp.textContent = modes.get(value)[1]; };
    const modeChoices = el("div", {class:"chat-mode-choices", role:"radiogroup", "aria-label":modeLabel},
      [...modes].map(([value, [label, description, icon]]) => {
        const labelId = `chat-mode-${value}`;
        return el("label", {class:"chat-mode-choice",
          onpointerenter:event => { if (event.pointerType !== "touch") showModeHelp(value); },
          onpointerleave:() => showModeHelp(executionMode),
          onfocusin:() => showModeHelp(value),
          onfocusout:() => showModeHelp(executionMode)},
          el("input", {type:"radio", name:"chat-execution-mode", value, checked:value === executionMode,
            "aria-labelledby":labelId, "aria-describedby":labelId + "-description",
            onchange:() => {
              executionMode = draftState.mode = value;
              drafts.set(id, draftState);
              repositoryOptions.hidden = value !== "repository";
              showMode();
            }}),
          lineIcon(icon),
          el("span", {id:labelId}, label),
          el("span", {id:labelId + "-description", hidden:true}, description));
      }));
    const optionsContent = el("div", {class:"chat-options-content"}, strength?.element,
      el("details", {class:"chat-routing-options", open:executionMode !== "auto"},
        el("summary", {}, el("span", {}, modeLabel), modeCurrent), modeChoices, modeHelp));
    const options = el("div", {id:"chat-options", class:"chat-options-panel", role:"group",
      "aria-label":optionsLabel, inert:true}, el("div", {class:"chat-options-reveal"}, optionsContent));
    const optionsGroup = el("div", {class:"chat-options-group"}, optionsToggle);
    function setOptions(open, focusTarget) {
      options.inert = !open;
      if (open) strategy.sync(strategyPath(), true);
      optionsToggle.setAttribute("aria-expanded", String(open));
      focusTarget?.focus({preventScroll:true});
    }
    optionsToggle.onclick = () => {
      const opening = options.inert;
      setOptions(opening, opening ? (strength?.control ?? options.querySelector("summary")) : optionsToggle);
    };
    currentProject.addEventListener("click", () => setOptions(false));
    function showMode() {
      strategy.sync(strategyPath());
      const [modeName] = modes.get(executionMode);
      modeCurrent.textContent = modeName;
      showModeHelp(executionMode);
      selection.textContent = [modeName, strength && depthLabel(t, strength.value())].filter(Boolean).join(" · ");
      selection.title = selection.textContent;
      optionsToggle.title = [optionsLabel, selection.textContent].filter(Boolean).join(" · ");
      optionsToggle.setAttribute("aria-description", selection.textContent);
    }
    showMode();
    strength?.control.addEventListener("input", () => {
      draftState.strength = strength.value();
      drafts.set(id, draftState);
      showMode();
    });
    const sendLabel = t("Send message", "שליחת הודעה");
    const send = el("button", { type: "submit", class: "chat-send", "aria-label": sendLabel, title: sendLabel },
      lineIcon("M12 19V5m-6 6 6-6 6 6"));
    const sendingStatus = el("span", { class: "chat-sending", role: "status" });
    const stop = button(
      t("Stop run", "עצירת הרצה"),
      safe(stopMessage),
      "danger",
    );
    const scroller = el("div", { class: "chat-scroll" },
      el("div", { class: "chat-column" }, titleSlot ? null : title, older, messages));
    selectionReply(scroller, request.signal, t, replyEditor.add, notify);
    const jumpLabel = t("Jump to latest message", "מעבר להודעה האחרונה");
    const jump = el("button", {type:"button", class:"jump-latest", hidden:true, "aria-label":jumpLabel,
      title:jumpLabel, onclick:() => {
        scroller.scrollTop = scroller.scrollHeight;
        jump.hidden = true;
        draft.focus({preventScroll:true});
      }}, lineIcon("M12 4v15m-6-6 6 6 6-6"));
    const nearLatest = () => scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
    scroller.addEventListener("scroll", () => {
      jump.hidden = nearLatest();
    }, {passive:true});
    const errorText = el("span", {role:"alert"});
    const errorRoute = el("div", {hidden:true});
    let reloadNeeded = false;
    const retryLabel = t("Try again", "ניסיון חוזר");
    let failedSubmission = null;
    const retrySend = button(retryLabel, safe(async () => {
      // A lost receipt can be reconciled even while the accepted run is busy.
      if (!reloadNeeded && !(draftState.receipt && send.disabled)) {
        if (failedSubmission) await submitMessage(failedSubmission);
        else composer.requestSubmit();
        return;
      }
      if (reloadNeeded) delete draftState.projectRevision;
      await showConversation(id, true);
    }));
    retrySend.dataset.reportAction = "Retry chat delivery";
    stop.dataset.reportAction = "Stop chat run";
    function resolveDraft(useExisting) {
      if (useExisting) clearSubmitted(draftState.receipt);
      delete draftState.receipt;
      sendError.hidden = true;
      deliveryChoices.hidden = true;
      retrySend.hidden = false;
      replyEditor.render();
      updateControls();
      draft.focus({preventScroll:true});
    }
    const deliveryChoices = actions(
      button(t("Use existing message", "שימוש בהודעה הקיימת"), () => resolveDraft(true)),
      button(t("Keep editing draft", "המשך עריכת הטיוטה"), () => resolveDraft(false)),
    );
    deliveryChoices.hidden = true;
    const sendError = el("div", {class:"chat-send-error", hidden:true}, errorRoute, errorText, retrySend, deliveryChoices);
    function receiptPath(receipt, action = "") {
      const proof = receipt.creationId ? "?creation_id=" + route(receipt.creationId) : "";
      return url + "/messages/receipts/" + route(receipt.requestId) + action + proof;
    }
    async function checkReceipt(receipt) {
      const saved = session.features?.conversation_receipts
        ? await read(receiptPath(receipt), request.signal) : null;
      if (!visible() || draftState.receipt !== receipt) return true;
      if (saved?.run_id) {
        failedSubmission = null;
        resolveDraft(true);
        followStart(receipt, saved);
        return true;
      }
      const match = matchingMessage(receipt);
      if (!match) return false;
      // Matching text can also come from another operator. Only the user can resolve this draft.
      errorRoute.hidden = true;
      errorText.textContent = t("A matching message is already in this chat. Your draft is saved.",
        "הודעה זהה כבר מופיעה בשיחה. הטיוטה שלך שמורה.");
      retrySend.hidden = true;
      deliveryChoices.hidden = false;
      sendError.hidden = false;
      return true;
    }
    const messageNodes = new Map();
    let lastMessageId = null;

    function renderConversation(follow = true) {
      const nearEnd = nearLatest();
      const latest = conversation.messages.at(-1)?.id ?? 0;
      const arrived = lastMessageId !== null && latest > lastMessageId;
      const allMessages = new Map(
        [...olderMessages, ...conversation.messages].map((message) => [
          message.id,
          message,
        ]),
      );
      const allRuns = new Map(
        [...olderRuns, ...conversation.runs].map((run) => [run.id, run]),
      );
      let position = 0;
      function place(node) {
        if (messages.children[position] !== node)
          messages.insertBefore(node, messages.children[position] ?? null);
        position++;
      }
      const answeredRuns = new Set(Array.from(allMessages.values()).filter(message => message.role === "assistant")
        .map(message => message.run_id));
      const placedRuns = new Set();
      function placePlan(runId) {
        const run = allRuns.get(runId);
        if (!run || placedRuns.has(runId)) return;
        if (!runPanels.has(runId)) runPanels.set(runId, createRunPanel(run));
        const panel = runPanels.get(runId);
        panel.updateActions();
        place(panel.node);
        if (panel.preview && !answeredRuns.has(runId)) place(panel.preview);
        placedRuns.add(runId);
      }
      const animate = lastMessageId !== null && follow && !matchMedia("(prefers-reduced-motion: reduce)").matches;
      for (const message of allMessages.values()) {
        let node = messageNodes.get(message.id);
        if (!node) {
          const assistant = message.role === "assistant";
          const preview = assistant && runPanels.get(message.run_id)?.finishAnswer();
          node = preview || el("li", {class:"message " + (assistant ? "assistant-message" : "user-message")});
          node.dataset.messageId = message.id;
          const speaker = assistant ? assistantSpeaker() : el("strong", {}, t("You", "אתם"));
          node.replaceChildren(speaker);
          if (assistant) {
            node.append(renderChatAnswer(message.content, allRuns.get(message.run_id)?.web_sources, t));
          } else {
            const bubble = el("div", {class:"user-message-bubble"});
            for (const {quote, comment} of message.replies ?? []) {
              bubble.append(el("div", {class:"message-reply"}, quotedPassage(quote, t),
                comment && el("div", {class:"message-quote-comment", dir:"auto"}, comment)));
            }
            if (message.content) bubble.append(el("div", {class:"message-text", dir:"auto"}, message.content));
            node.append(bubble);
          }
          const memory = session.features?.conversation_memory ? messageMemory(
            project, id, message, request.signal, lineIcon("M6 4h12v16l-6-4-6 4z"),
          ) : null;
          node.append(messageActions(message, memory));
          if (!preview && animate && message.id > lastMessageId) {
            node.classList.add("new-message");
            node.addEventListener("animationend", () => node.classList.remove("new-message"), {once:true});
          }
          messageNodes.set(message.id, node);
        }
        if (message.role === "assistant") placePlan(message.run_id);
        place(node);
        if (message.role === "user") placePlan(message.run_id);
      }
      for (const [messageId, node] of messageNodes) {
        if (!allMessages.has(messageId)) {
          node.remove();
          messageNodes.delete(messageId);
        }
      }
      for (const [runId, panel] of runPanels) {
        if (!placedRuns.has(runId)) {
          panel.dispose();
          runPanels.delete(runId);
        }
      }
      replyEditor.refreshMarks();
      lastMessageId = latest;
      older.hidden = before == null;
      const isFresh = !id && !allMessages.size && !conversation.runs.length;
      thread.classList.toggle("is-fresh", isFresh);
      welcome.hidden = !isFresh;
      starters.hidden = !isFresh;
      scroller.hidden = isFresh;
      title.textContent = conversation.title ?? "";
      title.hidden = !id;
      if (titleSlot && id && title.parentNode !== titleSlot) titleSlot.replaceChildren(title, index.trigger, index.popover);
      index.trigger.hidden = allMessages.size === 0;
      if (follow && nearEnd) scroller.scrollTop = scroller.scrollHeight;
      if (follow && arrived && !nearEnd) jump.hidden = false;
    }

    function updateControls() {
      strategy.sync(strategyPath());
      const latest = conversation.runs.at(-1);
      const panel = runPanels.get(latest?.id);
      const busy = active(panel?.record ?? latest);
      const completeReplies = replies.length > 0 && replies.every(reply => reply.comment.trim());
      send.disabled = stopping || pending || busy || !deliveryChoices.hidden ||
        (!draft.value.trim() && !completeReplies);
      retrySend.disabled = pending || (!reloadNeeded && !draftState.receipt && (failedSubmission ? busy : send.disabled));
      send.hidden = busy || Boolean(routingReceipt) || stopping;
      for (const choice of modeChoices.querySelectorAll("input")) choice.disabled = pending || busy;
      optionsToggle.disabled = pending || busy;
      if (strength) strength.control.disabled = pending || busy;
      if (pending || busy) setOptions(false);
      countDraft();
      selection.hidden = pending || busy || !counter.hidden;
      starters.classList.toggle("has-input", Boolean(draft.value));
      starters.inert = Boolean(draft.value) || pending;
      stop.hidden = !busy && !routingReceipt && !stopping;
      stop.disabled = stopping || (pending && !routingReceipt);
      stop.textContent = stopping ? t("Stopping…", "עוצר…") : t("Stop run", "עצירת הרצה");
      for (const rendered of runPanels.values()) rendered.updateActions();
    }

    let submittedRun;
    async function refreshConversation(signal = request.signal, origin, watchedRunId) {
      const ticket = ++conversationRequest;
      // A lost first POST may have atomically moved the empty chat. Check the
      // scoped receipt before attempting to read its old project URL.
      const uncertain = draftState.receipt;
      if (uncertain?.quickStart && !watchedRunId) {
        const received = await read(receiptPath(uncertain), signal);
        if (received?.project && followStart(uncertain, received)) return false;
      }
      const updated = await read(url, signal, origin);
      const latest = updated.runs.at(-1);
      // A previous run's final read can see the next answer before its POST receipt.
      // Let that submission finish before displaying a different run, then recheck freshness.
      if (watchedRunId && latest?.id !== watchedRunId && sending.has(id))
        await sending.get(id).catch(() => {});
      if (!visible() || signal.aborted || ticket !== conversationRequest)
        return;
      const firstMessage = updated.messages[0]?.id;
      const uncovered = conversation.messages.filter(
        (message) => message.id < firstMessage,
      );
      if (uncovered.length) {
        olderMessages.push(...uncovered);
        const uncoveredRuns = new Set(
          uncovered.map((message) => message.run_id),
        );
        olderRuns.push(
          ...conversation.runs.filter((run) => uncoveredRuns.has(run.id)),
        );
      }
      // A completed turn and a new submission can refresh the same conversation.
      // The refresh that first renders the new run also subscribes to its updates.
      const newPanel = latest && !runPanels.has(latest.id);
      if (latest && latest.id !== conversation.runs.at(-1)?.id) {
        const retained = new Set(updated.runs.map(run => run.id));
        const removed = new Set([...olderRuns, ...conversation.runs]
          .filter(run => (runPanels.get(run.id)?.record.status === "failed" || run.status === "failed") &&
            !retained.has(run.id))
          .map(run => run.id));
        olderMessages = olderMessages.filter(message => !removed.has(message.run_id));
        olderRuns = olderRuns.filter(run => !removed.has(run.id));
      }
      conversation = updated;
      renderConversation();
      updateControls();
      if (newPanel) runPanels.get(latest.id)?.watch();
      return true;
    }

    async function stopMessage() {
      if (stopping) return;
      const receipt = routingReceipt;
      stopping = true;
      updateControls();
      try {
        if (!receipt) return await action("cancel");
        // The browser may deliver the stop request before the message POST.
        const endpoint = receiptPath(receipt, "/cancel");
        for (let attempt = 0; isSessionCurrent(); attempt++) {
          try {
            const result = await api(endpoint, "POST", undefined, undefined, {localErrors:true});
            if (result.run_id && followStart(receipt, result)) return;
            if (visible() && result.run_id) await refreshConversation();
            break;
          } catch (error) {
            if (error.code !== "submission_missing" || attempt >= 5) throw error;
            if (routingReceipt !== receipt && !receipt.posted) break;
            await new Promise(resolve => setTimeout(resolve, 100 * (attempt + 1)));
          }
        }
      } finally {
        stopping = false;
        if (visible()) updateControls();
      }
    }

    async function action(name) {
      const runId = conversation.runs.at(-1)?.id;
      if (pending || !runId) return;
      pending = true;
      updateControls();
      try {
        const result = await api(`${url}/runs/${route(runId)}/${name}`, "POST");
        if (!visible()) return;
        await refreshConversation();
        if (visible() && conversation.runs.at(-1)?.id === runId) runPanels.get(runId)?.watch(result);
      } finally {
        pending = false;
        if (visible()) updateControls();
      }
    }

    async function createChat(title, origin) {
      if (!session.features?.conversation_receipts) return api(base, "POST", {title}, undefined, {diagnosticOrigin:origin});
      const previous = draftState.creationReceipt;
      const receipt = previous ?? {title, requestId:writeRequestId()};
      draftState.creationReceipt = receipt;
      drafts.set(null, draftState);
      const lookup = () => api(`${base}/receipts/${route(receipt.requestId)}`);
      if (previous) {
        const saved = await lookup();
        if (saved.conversation || !isSessionCurrent()) return saved.conversation;
      }
      try {
        return await api(base, "POST", {title:receipt.title, request_id:receipt.requestId},
          undefined, {localErrors:true, diagnosticOrigin:origin});
      } catch (error) {
        if (error.status && error.status < 500) {
          delete draftState.creationReceipt;
          throw error;
        }
        if (!isSessionCurrent()) return null;
        const saved = await lookup();
        if (saved.conversation) return saved.conversation;
        throw error;
      }
    }

    let followedStart = false;
    function followStart(receipt, result) {
      if (!receipt.quickStart || result?.project !== "quick-" + id) return false;
      if (!followedStart && isSessionCurrent()) {
        followedStart = true;
        clearSubmitted(receipt);
        delete draftState.receipt;
        items = items.filter(item => item.id !== id);
        openStartedProject(result.project, id, draftState);
        if (!page.signal.aborted) renderConversationList(saved.conversation);
      }
      return true;
    }

    async function postMessage(payload, receipt) {
      if (!id) {
        const words = Array.from(payload.prompt.trim().replace(/\s+/gu, " "));
        const title = words.length > 64 ? words.slice(0, 63).join("") + "…" : words.join("");
        const created = await createChat(title, receipt.diagnostic);
        if (!created) return null;
        if (project === "default" && session.features?.quick_start && draftState.creationReceipt &&
            payload.mode === "auto" && !payload.replies && !payload.editable_paths) {
          draftState.startKey = draftState.creationReceipt.requestId;
          receipt.requestId = payload.request_id = draftState.startKey;
        }
        delete draftState.creationReceipt;
        id = created.id;
        url = base + "/" + route(id);
        conversation.title = created.title;
        drafts.delete(null);
        drafts.set(id, draftState);
        sending.set(id, sending.get(null));
        if (saved.conversation == null) {
          saved.conversation = id;
          saved.conversationRecord = created;
          if (!page.signal.aborted && isSessionCurrent()) routeConversation(true);
        }
        items.unshift(created);
        if (!page.signal.aborted) renderConversationList(saved.conversation);
        // A second write must never be issued with a subsequently changed session.
        if (!isSessionCurrent()) return null;
      }
      if (draftState.startKey && payload.mode === "auto" && !payload.replies && !payload.editable_paths) {
        // A deliberate retry gets a fresh message ID. A lost response reuses
        // the pending ID. Both must still prove ownership of the same draft.
        if (receipt.requestId !== draftState.startKey) {
          receipt.creationId = payload.creation_id = draftState.startKey;
        }
        receipt.quickStart = payload.quick_start = true;
      }
      draftState.receipt = receipt;
      drafts.set(id, draftState);
      receipt.diagnostic = {
        ...requestContext(url + "/messages", "POST", payload, receipt.diagnostic),
        origin:undefined, prompt:payload.prompt,
      };
      routingReceipt = receipt;
      if (visible()) updateControls();
      try {
        return await api(url + "/messages", "POST", payload, undefined,
          {context:receipt.diagnostic, localErrors:!!receipt.quickStart});
      } catch (error) {
        if (!receipt.quickStart || !isSessionCurrent() || error.status < 500) throw error;
        // A successful admission moves the chat. Recover the authoritative
        // receipt before reporting an outage or refreshing the old URL.
        const proof = await api(receiptPath(receipt),
          "GET", undefined, undefined, {localErrors:true, diagnosticOrigin:receipt.diagnostic});
        if (!proof?.run_id) throw error;
        return {id:proof.run_id, project:proof.project ?? project};
      }
    }

    async function submitMessage(resend = null) {
      if (pending || !deliveryChoices.hidden ||
          active(runPanels.get(conversation.runs.at(-1)?.id)?.record)) return;
      if (!resend && send.disabled) return;
      const typedText = resend ? resend.message.content : draft.value;
      const prompt = typedText.trim() ? typedText : "";
      const originalReplies = resend ? [] : replies.slice();
      const submitted = (resend ? resend.message.replies ?? [] : replies).map(({quote, comment}) => ({quote, comment}));
      const total = submitted.reduce((n, reply) => n + Array.from(reply.quote).length + Array.from(reply.comment).length, 0);
      if (total > 16000)
        throw Error(t("Shorten the passages or replies to fit 16,000 characters.", "יש לקצר את הקטעים או התגובות לעד 16,000 תווים יחד."));
      const receipt = {resend:Boolean(resend), after:conversation.messages.at(-1)?.id ?? 0, typedText, prompt, originalReplies, submitted};
      let posted = false;
      const editablePaths = paths.value.split("\n").map((path) => path.trim()).filter(Boolean);
      if (!resend && executionMode === "repository" && editablePaths.length > 24)
        throw Error(t("Choose up to 24 paths.", "אפשר לבחור עד 24 נתיבים."));
      failedSubmission = resend;
      pending = true;
      reloadNeeded = false;
      retrySend.textContent = retryLabel;
      retrySend.hidden = false;
      sendError.hidden = true;
      sendingStatus.textContent = t("Sending…", "שולח…");
      updateControls();
      const originalId = id;
      // These strategies are selected by Auto and are not accepted as explicit modes.
      const priorMode = ["research", "capabilities"].includes(resend?.run.strategy)
        ? "auto" : resend?.run.strategy ?? resend?.run.mode;
      const selectedStrength = resend ? resend.run.strength : strength?.value();
      const selectedRoute = !resend && strategy.selection(strategyPath());
      const payload = {
        ...(selectedRoute ? {runtime_family:selectedRoute.family, runtime_language:selectedRoute.language} : {}),
        prompt, mode: priorMode ?? executionMode,
        ...(trackProject ? {project_revision: draftState.projectRevision ?? conversation.project_revision ?? "empty"} : {}),
        ...(selectedStrength ? {strength: selectedStrength} : {}),
        ...(submitted.length ? {replies:submitted} : {}),
        ...(!resend && executionMode === "repository" && editablePaths.length ? { editable_paths: editablePaths } : {}),
      };
      receipt.diagnostic = {...requestContext(url ? url + "/messages" : base, "POST", payload), requestId:null};
      if (resend) receipt.diagnostic.action = "Resend chat message";
      const previousReceipt = draftState.receipt;
      async function submit() {
        if (draftState.receipt) {
          // Reconnect first when both a POST response and the subsequent transcript read were lost.
          if (!await refreshConversation()) return null;
          if (await checkReceipt(draftState.receipt)) {
            runPanels.get(conversation.runs.at(-1)?.id)?.watch();
            return null;
          }
        }
        if (resend && ["repository", "engineering", "application"].includes(payload.mode)) {
          const original = await read(url + "/runs/" + route(resend.run.id), request.signal);
          const savedPaths = original.plan?.scope?.editable_paths;
          if (payload.mode === "repository" && savedPaths?.length) payload.editable_paths = savedPaths;
          else if (original.delivery_route?.explicit === false) payload.mode = "auto";
        }
        receipt.payload = JSON.stringify(payload);
        receipt.requestId = previousReceipt?.payload === receipt.payload ? previousReceipt.requestId : writeRequestId();
        payload.request_id = receipt.requestId;
        const result = await postMessage(payload, receipt);
        if (result) {
          submittedRun = {id:result.id, diagnostic:receipt.diagnostic};
          failedSubmission = null;
          posted = receipt.posted = true;
          if (selectedRoute && payload.mode === "auto") strategy.clear();
          if (!followStart(receipt, result)) {
            clearSubmitted(receipt);
            delete draftState.receipt;
            if (visible()) replyEditor.render();
          }
        }
        return result;
      }
      const submission = submit().then(result => {
        if (visible() && result && !followedStart) return refreshConversation(request.signal, receipt.diagnostic);
      });
      sending.set(originalId, submission);
      try {
        await submission;
      } catch (error) {
        if (error.code === "submission_cancelled") {
          if (draftState.receipt === receipt) delete draftState.receipt;
          if (visible()) notify(t("Stopped before execution. Your draft is saved.", "ההרצה נעצרה לפני הביצוע. הטיוטה נשמרה."));
          return;
        }
        const refused = !posted && (error.executionRoute || error.code === "execution_not_configured")
          ? routingFailure(error.code) : null;
        if ((refused || (error.status && error.status < 500)) && draftState.receipt === receipt)
          delete draftState.receipt;
        if (!visible()) return;
        errorRoute.replaceChildren();
        errorRoute.hidden = true;
        if (refused) {
          const selected = projectRunLabel(error.executionRoute, projectName);
          if (selected) {
            errorRoute.append(selected);
            errorRoute.hidden = false;
          }
          errorText.textContent = refused;
          reloadNeeded = ["project_changed", "project_busy"].includes(error.code);
          if (reloadNeeded) retrySend.textContent = t("Load latest version", "טעינת הגרסה העדכנית");
          retrySend.hidden = !reloadNeeded && error.code !== "broker_unavailable";
          sendError.hidden = false;
          return;
        }
        reportError(error, "Sending chat message", {
          ...error.diagnostic, origin:receipt.diagnostic.requestId ? receipt.diagnostic : null,
        });
        reloadNeeded = posted;
        errorText.textContent = posted ? t("Message sent. The conversation could not be refreshed.",
          "ההודעה נשלחה. לא ניתן היה לטעון את השיחה המעודכנת.") : error.message;
        if (posted) retrySend.textContent = t("Reload conversation", "טעינת השיחה מחדש");
        sendError.hidden = false;
        if (draftState.receipt === receipt) {
          try {
            if (!await refreshConversation()) return;
          } catch (readError) {
            if (!(readError instanceof TypeError) || !visible()) return;
            errorText.textContent = t("Connection interrupted. Checking whether the message arrived…",
              "החיבור נקטע. בודק אם ההודעה התקבלה…");
            await new Promise(resolve => setTimeout(resolve, 1000));
            if (!visible() || draftState.receipt !== receipt) return;
            try {
              if (!await refreshConversation()) return;
            } catch {
              if (visible()) errorText.textContent = t("Delivery is still unknown. Your draft is saved. Try again to check.",
                "עדיין לא ידוע אם ההודעה התקבלה. הטיוטה שמורה. אפשר לנסות שוב כדי לבדוק.");
              return;
            }
            errorText.textContent = t("The message was not found in the conversation. Your draft is ready to retry.",
              "ההודעה לא נמצאה בשיחה. הטיוטה מוכנה לשליחה חוזרת.");
          }
          if (!visible()) return;
          try {
            if (await checkReceipt(receipt)) runPanels.get(conversation.runs.at(-1)?.id)?.watch();
          } catch (readError) {
            if (visible()) errorText.textContent = readError.message;
          }
        }
      } finally {
        routingReceipt = null;
        if (sending.get(originalId) === submission) sending.delete(originalId);
        if (sending.get(id) === submission) sending.delete(id);
        sendingStatus.textContent = "";
        pending = false;
        if (visible()) updateControls();
      }
    }

    const counter = el("small", {class:"draft-count", dir:"ltr", hidden:true});
    function countDraft() {
      counter.hidden = draft.value.length < 3500;
      if (!counter.hidden) counter.textContent = draft.value.length + " / " + draft.maxLength;
    }
    const composer = el(
      "form",
      {class: "form conversation-composer", onsubmit: safe(() => submitMessage())},
      replyEditor.list, draft,
      el("div", { class: "chat-compose-controls" },
        el("div", {class:"chat-compose-settings", role:"group",
          "aria-label":t("Composer settings", "הגדרות כתיבה")},
          currentProject, optionsGroup), selection, sendingStatus, counter, send, stop),
      options,
      session.features?.repository ? repositoryOptions : null,
    );
    composer.addEventListener("keydown", event => {
      if (event.key !== "Escape" || event.defaultPrevented || options.inert) return;
      event.preventDefault();
      event.stopPropagation();
      setOptions(false, optionsToggle);
    });
    draft.addEventListener("keydown", event => {
      if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229 ||
          event.altKey || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      if (!send.disabled) composer.requestSubmit();
    });
    const liveRow = el("div", {class:"chat-live-row"});
    const dock = el("div", { class: "chat-dock" }, jump, liveRow, sendError, composer, starters);
    thread.replaceChildren(scroller, welcome, dock);
    renderConversation();
    updateControls();
    if (draftState.receipt) {
      checkReceipt(draftState.receipt).catch(error => {
        if (!visible()) return;
        errorText.textContent = error.message;
        sendError.hidden = false;
      });
    }
    if (focus || (!id && document.activeElement === document.body)) draft.focus({ preventScroll: true });
    runPanels.get(conversation.runs.at(-1)?.id)?.watch();

    function createRunPanel(run) {
      const runId = run.id;
      const progress = el("span", { class: "run-status row", role: "status", "aria-atomic": "true" }, badge(run.status));
      const resume = button(
        t("Resume run", "המשך הרצה"),
        safe(() => action("resume")),
      );
      const plan = el("div", { class: "run-plan" });
      const candidatePanel = el("div", {});
      const reviewHint = el("span", { class: "chat-plan-review-hint", hidden: true });
      const strip = el("span", {class:"chat-step-strip", hidden:true});
      const planSummary = el("summary", { class: "chat-plan-toggle" },
        el("span", { class: "chat-plan-title" }, lineIcon("M5 5h3v3H5z M12 6.5h7 M5 12h3v3H5z M12 13.5h7 M6.5 18.5h12.5"),
          t("Thinking process", "תהליך החשיבה")),
        reviewHint, strip,
      );
      const planBody = el("section", { class: "chat-plan-body", tabindex: "0",
        "aria-label": t("Run details", "פרטי ההרצה") }, plan, candidatePanel);
      const runDetails = el("details", { class: "chat-run-details" }, planSummary, planBody);
      const streamIssue = el("div", { role: "status" });
      const runError = el("p", { class: "run-error", role: "status", hidden: true });
      const sharedStatus = el("p", { class: "muted", role: "status", hidden: true });
      const reviewNotice = button(t("Review candidate", "סקירת ההצעה"), () => {
        runDetails.open = true;
        planSummary.focus();
      }, "chat-review-notice");
      reviewNotice.hidden = true;
      const resend = button(t("Send again", "שליחה שוב"), safe(async () => {
        const message = [...olderMessages, ...conversation.messages].find(item => item.role === "user" && item.run_id === runId);
        if (message && runRecord.status === "failed") await submitMessage({message, run:runRecord});
      }));
      const runRow = el("div", {class:"chat-run-row"}, progress, resume, reviewNotice);
      let webReview;
      const deliveryPanel = el("div", {hidden:true});
      const initialRoute = projectRunLabel(run.strategy, projectName);
      const routeStatus = el("div", {class:"delivery-status", hidden:!initialRoute}, initialRoute);
      const runPanel = el("li", { class: "chat-run", "data-run-id": run.id }, routeStatus, runRow, deliveryPanel, runDetails, runError, sharedStatus, resend, streamIssue);
      let deliveryRecord;
      let runRecord = run;
      let controller;
      let preview = null;
      let previewBody;
      let interrupted;
      let answerCursor = 0;
      let answerText = "";
      let paintFrame = 0;
      let finished = run.status === "completed";
      function paintAnswer() {
        paintFrame = 0;
        if (finished || request.signal.aborted || !answerText) return;
        const follow = nearLatest();
        const body = renderAnswer(answerText, t);
        if (!preview) {
          interrupted = el("small", {class:"muted", hidden:true}, t("Response interrupted", "התשובה נקטעה"));
          preview = el("li", {class:"message assistant-message", "data-streaming-answer":runId},
            assistantSpeaker(), body, interrupted);
          runPanel.after(preview);
        } else {
          previewBody.replaceWith(body);
        }
        previewBody = body;
        interrupted.hidden = active(runRecord) || runRecord.status === "completed";
        if (follow) scroller.scrollTop = scroller.scrollHeight;
        else jump.hidden = false;
      }
      function clearPreview() {
        cancelAnimationFrame(paintFrame);
        paintFrame = 0;
        answerText = "";
        previewBody = null;
        preview?.remove();
        preview = null;
      }
      function restoreAnswer(snapshot) {
        if (finished || !(snapshot.answer_cursor > answerCursor)) return;
        clearPreview();
        answerCursor = snapshot.answer_cursor;
        answerText = snapshot.partial_answer || "";
        if (answerText) paintFrame = requestAnimationFrame(paintAnswer);
      }
      restoreAnswer(run);
      const latest = () => conversation.runs.at(-1)?.id === runId;
      if (!active(run)) {
        progress.classList.add("chat-plan-outcome");
        planSummary.insertBefore(progress, reviewHint);
      }
      function updateActions() {
        resume.hidden = !latest() || !runRecord.resumable || active(runRecord);
        resume.disabled = pending;
        resend.hidden = runRecord.status !== "failed";
        const current = conversation.runs.at(-1);
        resend.disabled = pending || !deliveryChoices.hidden || active(runPanels.get(current?.id)?.record ?? current);
        runRow.hidden = progress.parentElement !== runRow && resume.hidden && reviewNotice.hidden;
      }
      runDetails.addEventListener("toggle", () => {
        if (runDetails.open && !controller) watchRun();
      });
      return {node: runPanel, dispose() {
        controller?.abort();
        clearPreview();
        runPanel.remove();
        progress.remove();
      }, get preview() { return preview; }, finishAnswer() {
        finished = true;
        cancelAnimationFrame(paintFrame);
        answerText = "";
        previewBody = null;
        const node = preview;
        preview = null;
        if (node) delete node.dataset.streamingAnswer;
        return node;
      }, get record() { return runRecord; }, watch: watchRun, updateActions};

      function watchRun(knownRun) {
        controller?.abort();
        controller = new AbortController();
        const signal = AbortSignal.any([controller.signal, request.signal, page.signal]);
        const attached = () => !signal.aborted;
        const path = url + "/runs/" + route(runId);
        plan.replaceChildren();
        candidatePanel.replaceChildren();
        let reviewKey = null;
        let lastWebActivity;
        streamIssue.replaceChildren();
        updateControls();
        const events = [];
        const origin = submittedRun?.id === runId ? submittedRun.diagnostic : null;
        let seenEvents = 0;
        let lastStage;
        let answerDeltas = 0;
        const progressFacts = () => [
          "Last observed run status: " + runRecord.status,
          "Decoded events in this subscription: " + seenEvents,
          "Answer deltas received: " + answerDeltas,
          ...(lastStage ? ["Last recorded execution stage: " + lastStage] : []),
        ];
        const pendingRoutes = new Map();
        let cursor = 0;
        let initial = true;
        runDetails.addEventListener("toggle", () => {
          if (runDetails.open && runRecord && attached()) renderRun();
        }, {signal});

        function renderRun() {
          const executing = active(runRecord);
          restoreAnswer(runRecord);
          if (preview) interrupted.hidden = executing || runRecord.status === "completed";
          const approval = runRecord.plan?.approval;
          const waiting = runRecord.status === "running" && approval?.capability === "research.run" && approval.status === "pending";
          if (waiting && !webReview) {
            webReview = webReviewPanel(approval, project, session.role === "admin", request.signal);
            runPanel.prepend(webReview);
          } else if (!waiting && webReview) {
            webReview.remove();
            webReview = null;
          }
          progress.dataset.active = String(executing);
          if (executing && progress.parentElement !== liveRow) liveRow.prepend(progress);
          if (!executing && progress.parentElement !== planSummary) planSummary.insertBefore(progress, reviewHint);
          progress.classList.toggle("chat-plan-outcome", !executing);
          const review = runRecord.result?.verification;
          const hint = review && !executing ? verificationSummary(review) : "";
          if (reviewHint.textContent !== hint) reviewHint.textContent = hint;
          reviewHint.dataset.status = review?.status ?? "";
          reviewHint.hidden = !hint;
          reviewNotice.hidden = runRecord.status !== "completed" ||
            !(runRecord.result?.repository?.adoption?.candidate_id || runRecord.result?.application);
          updatePlanStrip(strip, runRecord, events, agents);
          const stage = executing ? currentStage(events) : null;
          const web = runRecord.plan?.web_search ?? approval;
          const activity = executing && web?.status === "executing" ? lastWebActivity : null;
          const routes = executing && !waiting ? [...pendingRoutes.values()] : [];
          const summary = JSON.stringify([runRecord.status, waiting, stage, activity?.stage, activity?.host,
            routes.map(({model, phase}) => [model, phase])]);
          if (progress.dataset.summary !== summary) {
            const returnFocus = progress.contains(document.activeElement);
            progress.dataset.summary = summary;
            progress.replaceChildren(waiting ? t("Waiting for approval", "ממתין לאישור")
              : activity ? webActivity(activity) : badge(runRecord.status));
            if (stage && !activity && !waiting) progress.append(el("span", {}, stage));
            if (routes.length) {
              const wasOpen = progress.dataset.modelsOpen === "true";
              progress.append(el("details", {class:"live-models", open:wasOpen,
                ontoggle:event => { progress.dataset.modelsOpen = String(event.target.open); }},
                el("summary", {}, t("Model activity", "פעילות מודלים")), liveModelRoutes(routes, t)));
            }
            progress.classList.toggle("awaiting", waiting);
            if (returnFocus) {
              const target = progress.querySelector("summary") ?? (waiting ? webReview.querySelector("summary") : null);
              (target ?? planSummary).focus({preventScroll:true});
            }
          }
          if (latest() && !["research_search_unavailable", "research_disabled", "research_public_question_required"].includes(runRecord.error?.code))
            reportFailedRun("Conversation run failed", runRecord, path, origin, progressFacts(),
              conversation.messages.find(item => item.run_id === runId && item.role === "user")?.content);
          runError.textContent = chatError(runRecord.error, {resumable: latest() && runRecord.resumable});
          runError.dir = "auto";
          runError.hidden = !runRecord.error?.message;
          const sharedDegraded = runRecord.result?.memory?.shared_status === "degraded";
          sharedStatus.hidden = !sharedDegraded;
          if (sharedDegraded && !sharedStatus.textContent) sharedStatus.textContent = t(
            "Shared project knowledge was unavailable when this reply was generated.",
            "הידע המשותף של הפרויקט לא היה זמין בזמן יצירת התשובה.",
          );
          if (latest()) updateControls();
          else updateActions();
          const result = runRecord.result;
          const completion = runRecord.completion?.status ?? result?.completion?.status;
          const nextDeliveryRecord = [runRecord.status, runRecord.strategy, result?.delivery?.artifact_id, result?.delivery?.revision, result?.delivery?.status,
            result?.repository?.adoption?.candidate_id, result?.application?.candidate_revision, completion, result?.simulated, review?.status].join(":");
          if (deliveryRecord !== nextDeliveryRecord) {
            deliveryRecord = nextDeliveryRecord;
            const hadFocus = deliveryPanel.contains(document.activeElement);
            const focusedURL = hadFocus ? document.activeElement.href : null;
            const workspacePath = `projects/${route(project)}/engineering/conversations/${route(id)}/runs/${route(runId)}`;
            const [tone, artifact] = deliveryState(runRecord, t);
            const delivery = runRecord.status === "completed" ? engineeringDeliveryLinks(result, {
              verified: tone === "verified",
              workspacePath, signal,
              async refreshReceipt(reopened) {
                const updated = await api(path, "GET", undefined, signal, {localErrors: true});
                if (!attached() || !delivery.isConnected || updated.id !== runId ||
                    updated.result?.delivery?.revision !== reopened.revision) return;
                // The background publisher may have saved an earlier set of links.
                runRecord = updated;
                runRecord.result.delivery = reopened;
                renderRun();
              },
            }) : null;
            const routeLabel = projectRunLabel(runRecord.strategy, projectName);
            if (routeLabel || delivery) {
              const commit = runRecord.result?.verification?.checkout?.commit;
              const revision = /^[a-f0-9]{40,64}$/.test(commit ?? "")
                ? el("code", {dir:"ltr", title:commit}, commit.slice(0, 12)) : null;
              routeStatus.replaceChildren(...(routeLabel ? [routeLabel] : []), el("span", {class:"badge " + tone}, artifact),
                ...(revision ? [revision] : []));
              routeStatus.hidden = false;
            }
            deliveryPanel.replaceChildren(...(delivery ? [delivery] : []));
            deliveryPanel.hidden = !delivery;
            if (hadFocus) {
              const link = [...deliveryPanel.querySelectorAll("a")].find(item => item.href === focusedURL);
              (link ?? planSummary).focus({preventScroll:true});
            }
          }
          if (!runDetails.open) return;
          const openSections = new Set(Array.from(plan.querySelectorAll("details[open][data-plan-section]"),
            section => section.dataset.planSection));
          const focused = document.activeElement;
          const focusedSection = plan.contains(focused) && focused.matches("summary")
            ? focused.parentElement.dataset.planSection : null;
          const focusedLink = plan.contains(focused) && focused.matches("a[href]") ? focused.href : null;
          const scrollTop = planBody.scrollTop;
          const research = researchPlan(runRecord, strengthPolicy?.caps);
          plan.replaceChildren(
            ...modelActivitySummary(runRecord, events, t, Boolean(research || !runRecord.plan)).filter(Boolean),
            research ?? executionPlan(runRecord, events, agents, strengthPolicy?.caps, {compact: true}),
          );
          if (runRecord.mode === "repository" || runRecord.strategy === "repository") {
            const details = repositoryProgress(runRecord, events);
            if (details) plan.append(details);
            const candidate = runRecord.result?.repository?.adoption;
            if (candidate?.candidate_id && reviewKey !== candidate.candidate_id && runRecord.status === "completed") {
              reviewKey = candidate.candidate_id;
              candidatePanel.replaceChildren(repositoryReview(project, candidate, session.role === "admin", signal,
                runRecord.result.verification));
            }
          }
          const olderContext = runRecord.result?.compacted?.excerpts;
          if (olderContext > 0) plan.append(empty(
            `Earlier conversation excerpts carried forward · ${olderContext}`,
            `קטעים מוקדמים מהשיחה שנכללו בהקשר · ${olderContext}`,
          ));
          const sources = memorySources(runRecord.result?.memory);
          if (sources) plan.append(sources);
          const skill = runRecord.result?.skill;
          if (skill) plan.append(el("section",{class:"plan-criteria"},el("h3",{},t("Skill execution","ביצוע מיומנות")),
            el("p",{dir:"auto"},skill.slug," · ",t("Version","גרסה")," ",String(skill.version)," · ",
              skill.scope === "global" ? t("Global","כללי") : project),
            el("p",{},t("Model calls","קריאות למודל")," · ",String(runRecord.result.execution.model_calls)),
            el("p",{class:"code break",dir:"ltr"},skill.receipt_id),
            el("details",{"data-plan-section":"skill-steps"},el("summary",{},t("Step results","תוצאות השלבים")),
              el("pre",{class:"report",dir:"auto"},JSON.stringify(skill.steps,null,2)))));
          const candidate = runRecord.result?.application;
          if (candidate) {
            plan.append(el("section",{class:"plan-criteria"},el("h3",{},t("Application candidate","הצעת יישום")),
              el("p",{class:"code break",dir:"ltr"},candidate.candidate_revision),
              el("p",{},t("Declared cases passed","בדיקות מוצהרות שעברו")," · ",String(candidate.tests.passed),"/",String(candidate.tests.total)),
              el("p",{class:"muted"},runRecord.result.simulated
                ? t("Design source: simulated model","מקור התכנון: מודל מדומה")
                : t("Design source: local model","מקור התכנון: מודל מקומי"))));
          }
          for (const section of plan.querySelectorAll("details[data-plan-section]")) {
            if (openSections.has(section.dataset.planSection)) section.open = true;
            if (section.dataset.planSection === focusedSection)
              section.querySelector("summary").focus({ preventScroll: true });
          }
          if (focusedLink) Array.from(plan.querySelectorAll("a[href]"))
            .find(link => link.href === focusedLink)?.focus({ preventScroll: true });
          planBody.scrollTop = scrollTop;
        }

        async function watch() {
          let failures = 0;
          while (attached()) {
            let diagnostic = {...requestContext(path, "GET", null, origin), requestId:null, outcome:"Reading the run record"};
            try {
              if (initial) {
                const fetched = knownRun && (!active(knownRun) || active(runRecord))
                  ? knownRun : await read(path, signal, origin);
                if (!attached()) return;
                runRecord = fetched;
                renderRun();
                initial = false;
              }
              await readEvents(path, cursor, signal, async (event) => {
                if (!attached() || event.id <= cursor) return;
                seenEvents++;
                if (event.kind === "run.stage" &&
                    ["understand", "plan", "act", "verify", "correct"].includes(event.detail?.stage))
                  lastStage = event.detail.stage;
                if (event.kind === "answer_delta") answerDeltas++;
                if ((event.kind === "run.planned" && !runRecord.plan) || event.kind === "run.replanned" ||
                    event.kind === "research.review" || event.kind === "research.search") {
                  const planned = await read(path, signal, origin);
                  if (!attached()) return;
                  runRecord = planned;
                }
                cursor = event.id;
                if (event.kind === "answer_delta" || event.kind === "answer_reset") {
                  if (!finished && event.id > answerCursor) {
                    answerCursor = event.id;
                    if (event.kind === "answer_reset") clearPreview();
                    else {
                      answerText += event.detail.text;
                      if (!paintFrame) paintFrame = requestAnimationFrame(paintAnswer);
                    }
                  }
                  return;
                }
                events.push(event);
                updateModelRoutes(pendingRoutes, event);
                if (event.kind === "research.activity") lastWebActivity = event.detail;
                if (
                  event.kind === "run.status" &&
                  active(runRecord) &&
                  event.detail.status === "running"
                )
                  runRecord.status = "running";
                renderRun();
              }, observation => { diagnostic = observation; }, origin);
              diagnostic = {...requestContext(path, "GET", null, origin),
                requestId:null, outcome:"Checking the run record after the event stream closed"};
              if (!attached()) return;
              const fetched = await read(path, signal, origin);
              if (!attached()) return;
              runRecord = fetched;
              streamIssue.replaceChildren();
              renderRun();
              if (!active(runRecord)) {
                if (latest()) {
                  diagnostic = {...requestContext(url, "GET", null, origin),
                    requestId:null, outcome:"Refreshing the transcript after the run ended"};
                  await refreshConversation(signal, origin, runId);
                }
                return;
              }
              failures = 0;
            } catch (error) {
              if (!attached()) return;
              if (error.diagnostic && !diagnostic.requestId)
                diagnostic = {...error.diagnostic, outcome:diagnostic.outcome + " · " + error.diagnostic.outcome};
              if (lastWebActivity) {
                lastWebActivity = null;
                renderRun();
              }
              if (++failures >= 3) {
                streamIssue.replaceChildren(
                  empty(
                    "Live updates disconnected.",
                    "החיבור לעדכונים חיים נותק.",
                  ),
                  button(t("Reconnect updates", "חיבור מחדש לעדכונים"), () => {
                    streamIssue.replaceChildren();
                    void watch();
                  }),
                );
                reportError({name:error?.name}, "Reading conversation updates", {
                  ...diagnostic, facts:[
                    ...progressFacts(),
                    "Consecutive failures: " + failures,
                    "Live updates disconnected and an explicit reconnect is available",
                  ],
                });
                notify(error.message);
                return;
              }
            }
            await new Promise((resolve) => setTimeout(resolve, 850));
          }
        }
        void watch();
      }
    }
  }

  projects.append(empty("Loading projects…", "הפרויקטים נטענים…"));
  async function start() {
    loading();
    try { await loadProjects(); }
    catch (error) {
      if (page.signal.aborted) return;
      unavailable(start);
      throw error;
    }
  }
  safe(start)();
  return () => {
    page.abort();
    turn?.abort();
  };
}

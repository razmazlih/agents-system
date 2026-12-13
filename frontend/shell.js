import { icon } from "./icons.js";
// The shell owns navigation and presentation preferences. Session and project data
// remain in the application controller and are discarded on sign-out.
import { button, el, field } from "./dom.js";
import { areaOf, areas } from "./routes.js";
import { historyEntries, historyRow } from "./chat-history.js";
import { localModelsStatus } from "./local-models.js";

const narrow = matchMedia("(max-width: 960px)");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
let collapsed = localStorage.getItem("relay-sidebar") === "collapsed";

export function brand() {
  return el(
    "span",
    { class: "brand", lang: "en" },
    el("i", { class: "mark", "aria-hidden": "true" }),
    el("span", { dir: "ltr" }, "Relay"),
  );
}

function areaLabels(t) {
  return {
    work: t("Project", "פרויקט"),
    workflows: t("Workflows", "תהליכי עבודה"),
    decisions: t("Learning & decisions", "למידה והחלטות"),
    management: t("Management", "ניהול"),
  };
}

function workTools(t, titles, page, choose) {
  const label = t("Work tools", "כלי עבודה");
  const closeLabel = t("Close work tools", "סגירת כלי העבודה");
  const dialog = el("dialog", {
    id: "work-tools", class: "work-tools", closedby: "any", "aria-labelledby": "work-tools-title",
  });
  const close = el("button", {
    type: "button", class: "icon-button", autofocus: true,
    "aria-label": closeLabel, title: closeLabel, onclick: () => dialog.close(),
  }, icon("close"));
  const nav = el("nav", { id: "tool-nav", class: "tool-nav", "aria-labelledby": "work-tools-title" });
  const searchLabel = t("Find a tool", "חיפוש כלי");
  const noMatches = el("p", { class: "tools-no-matches", role: "status", hidden: true },
    t("No tools match this search.", "לא נמצאו כלים שמתאימים לחיפוש."));
  const search = el("input", {
    type: "search", dir: "auto", "aria-label": searchLabel, "aria-controls": nav.id,
    placeholder: searchLabel, oninput: filterTools,
    onkeydown: event => {
      if (event.isComposing || !["ArrowDown", "Enter"].includes(event.key)) return;
      const matches = nav.querySelectorAll(".work-tool-card:not([hidden])");
      if (!matches.length) return;
      if (event.key === "ArrowDown") {
        event.preventDefault();
        matches[0].focus();
      } else if (search.value.trim() && matches.length === 1) {
        event.preventDefault();
        matches[0].click();
      }
    },
  });
  const descriptions = {
    workspace: t("Goals, recent work and approvals", "מטרות, פעילות אחרונה ואישורים"),
    tasks: t("Run tasks and review results", "הפעלת משימות ובדיקת תוצאות"),
    tools: t("Code, files, terminal and previews", "קוד, קבצים, מסוף ותצוגות מקדימות"),
    research: t("Web reports and sources", "דוחות ומקורות מהאינטרנט"),
    knowledge: t("Project documents and memory", "מסמכים וזיכרון הפרויקט"),
    recipes: t("Save and reuse prompts", "שמירה ושימוש חוזר בהנחיות"),
    automations: t("Schedules, runs and notifications", "תזמונים, הרצות והתראות"),
    skills: t("Reviewed skills for agents", "מיומנויות מאושרות לסוכנים"),
    intelligence: t("Metrics, comparisons and simulations", "מדדים, השוואות וסימולציות"),
    laboratory: t("Experiments and learning policies", "ניסויים ומדיניות למידה"),
    agents: t("Roles, models and tools", "תפקידים, מודלים וכלים"),
    integrations: t("Connections and permission requests", "חיבורים ובקשות הרשאה"),
    operations: t("Hardware, model limits and file approvals", "חומרה, מגבלות מודלים ואישורי קבצים"),
  };
  for (const [area, groupLabel] of Object.entries(areaLabels(t))) {
    const cards = areas[area].filter(id => titles[id]).map(id => {
      const description = descriptions[id];
      const titleId = `work-tool-${id}-title`;
      const descriptionId = `work-tool-${id}-description`;
      return el("button", {
        type: "button", class: "work-tool-card", "aria-current": page === id ? "page" : null,
        "aria-labelledby": titleId, "aria-describedby": descriptionId,
        onclick: () => {
          dialog.close();
          if (page !== id) choose(id);
        },
      }, el("span", { class: "work-tool-icon" }, icon(id)),
      el("span", { class: "work-tool-text" },
        el("strong", { id: titleId }, titles[id]), el("span", { id: descriptionId }, description)));
    });
    if (cards.length) nav.append(el("section", { class: "tool-group" },
      el("h3", {}, groupLabel), el("div", { class: "work-tool-grid" }, cards)));
  }
  function filterTools() {
    const query = search.value.trim().toLocaleLowerCase();
    let visibleCount = 0;
    for (const group of nav.children) {
      const cards = [...group.querySelectorAll(".work-tool-card")];
      for (const card of cards) {
        card.hidden = !card.textContent.toLocaleLowerCase().includes(query);
        if (!card.hidden) visibleCount++;
      }
      group.hidden = cards.every(card => card.hidden);
    }
    noMatches.hidden = visibleCount > 0;
  }
  dialog.append(el("header", { class: "work-tools-head" },
    el("div", { class: "work-tools-title-row" },
      el("h2", { id: "work-tools-title" }, icon("directory"), label), close),
    el("div", { class: "work-tools-search" }, icon("research"), search)),
    nav, noMatches);

  function launcher(className, name) {
    return el("button", {
      type: "button", class: className, "aria-label": name, title:name, "aria-keyshortcuts":"Alt+/",
      "aria-haspopup": "dialog", "aria-controls": dialog.id,
      onclick: event => {
        search.value = "";
        filterTools();
        event.currentTarget.focus({ preventScroll: true });
        dialog.showModal();
        dialog.scrollTop = 0;
      },
    }, icon(className === "tool-launch" ? "research" : "directory"),
      el("span", {}, name), className === "tool-launch" ? el("kbd", {dir:"ltr", "aria-hidden":true}, "Alt /") : null);
  }
  return {
    dialog,
    header: launcher("tool-launch", label),
    sidebar: launcher("rail-action rail-tools", t("Browse work tools", "עיון בכלי העבודה")),
  };
}

// Keep daily destinations one click away. Expand the rest of the current
// area in place, with the complete role-filtered directory one shortcut away.
function navigation({ t, titles, page, choose, closeDrawer }) {
  const current = areaOf(page);
  const link = id => {
    if (!Object.hasOwn(titles, id)) return null;
    return el("button", {
      type:"button", class:"rail-action", "aria-current":page === id ? "page" : null,
      onclick:() => {
        if (page !== id) choose(id);
        else closeDrawer();
      },
    }, icon(id === "conversations" ? "chat" : id), titles[id]);
  };
  const main = el("nav", {class:"rail-nav", "aria-label":t("Main areas", "אזורים ראשיים")});
  const daily = ["workspace", "tasks", "tools", "research", "knowledge", "intelligence"];
  if (page === "conversations") {
    main.append(...daily.map(link).filter(Boolean));
  } else {
    for (const [area, label] of Object.entries(areaLabels(t))) {
      const ids = areas[area].filter(id => Object.hasOwn(titles,id));
      if (!ids.length) continue;
      const group = el("details", {class:"rail-group", open:area === current},
        el("summary", {}, label, icon("chevron")), ids.map(link));
      main.append(group);
    }
  }
  return main;
}

export function createShell({
  t,
  titles,
  page,
  project,
  role,
  simulated,
  choose,
  chooseProject,
  returnToChat,
  loadProjectChoices,
  reuse,
  languageButton,
  localAccess,
  localModelStatus,
  requestLocalModels,
  logout,
  view,
  recents,
  eraseRecent,
  safe,
}) {
  const lifetime = new AbortController();
  const rail = el("div", { class: "chat-rail" });
  const historyRail = el("div", { class: "rail-history" });
  const tools = workTools(t, titles, page, choose);

  const themeSelect = el(
    "select",
    {
      onchange: (event) => {
        localStorage.setItem("relay-theme", event.target.value);
        window.dispatchEvent(new Event("relay-theme-change"));
      },
    },
    [
      ["system", t("Device setting", "לפי המכשיר")],
      ["light", t("Light", "בהיר")],
      ["dark", t("Dark", "כהה")],
    ].map(([value, label]) => el("option", { value }, label)),
  );
  themeSelect.value = document.documentElement.dataset.themePreference;
  const models = localModelStatus
    ? localModelsStatus(t, localModelStatus, requestLocalModels, lifetime.signal)
    : null;
  const settings = el(
    "section",
    { id: "settings-menu", class: "shell-settings", hidden: true },
    el("strong", {class:"account-role"}, icon("key"), t("Access", "הרשאה"), " · ", el("bdi", {}, role)),
    models?.element,
    field(t("Appearance", "מראה"), themeSelect),
    languageButton(),
    titles.operations ? button(t("Model & resource settings", "הגדרות מודלים ומשאבים"),
      () => choose("operations", "models")) : null,
    button(localAccess ? t("Sign in with a key", "כניסה עם מפתח") : t("Sign out", "יציאה"),
      logout, "shell-sign-out"),
  );
  const settingsButton = el(
    "button",
    {
      type: "button",
      class: "rail-action settings-toggle",
      "aria-expanded": "false",
      "aria-controls": "settings-menu",
      onclick: () => {
        settings.hidden = !settings.hidden;
        settingsButton.setAttribute("aria-expanded", String(!settings.hidden));
        if (!settings.hidden) models?.refresh();
      },
    },
    icon("settings"),
    t("Settings", "הגדרות"),
    icon("chevron"),
  );
  const sidebar = el("aside", {
    id: "relay-sidebar",
    class: "sidebar",
    "aria-label": t("Sidebar", "סרגל הצד"),
  });
  const chatLink =
    titles.conversations && page !== "conversations"
      ? el(
          "button",
          {
            type: "button",
            class: "rail-action",
            onclick: () => choose("conversations"),
          },
          icon("chat"),
          titles.conversations,
        )
      : null;
  if (chatLink) {
    const fresh = button(
      t("New chat", "שיחה חדשה"),
      () => choose("conversations", null),
      "chat-new",
    );
    fresh.prepend(icon("compose"));
    rail.append(fresh);
    if (recents.length) {
      const recentList = el("div", { class: "conversation-list" });
      for (const item of historyEntries(recents, document.documentElement.lang).slice(0, 8)) {
        const row = historyRow(item, {
          t,
          open:() => choose("conversations", item.id),
          erase:eraseRecent ? safe(async () => {
            await eraseRecent(item.id);
            if (!row.isConnected) return;
            row.remove();
            if (!recentList.childElementCount) recentList.parentElement.hidden = true;
            (recentList.querySelector(".item") ?? fresh).focus({preventScroll:true});
          }) : null,
        });
        recentList.append(row);
      }
      historyRail.append(
        el(
          "section",
          { class: "chat-history rail-recents" },
          el("h2", {}, t("Chat history", "היסטוריית שיחות")),
          recentList,
        ),
      );
    }
  }
  const close = el(
    "button",
    {
      type: "button",
      class: "icon-button",
      "aria-label": t("Close sidebar", "סגירת סרגל הצד"),
      title: t("Close sidebar", "סגירת סרגל הצד"),
      onclick: () => setSidebar(false),
    },
    icon("sidebar"),
  );
  sidebar.append(
    el("div", { class: "rail-head" }, brand(), close),
    el("div", { class: "rail-body" }, rail, chatLink, tools.sidebar,
      navigation({t,titles,page,choose,closeDrawer})),
    historyRail,
    el("div", { class: "rail-bottom" }, settingsButton, settings),
  );
  const open = el(
    "button",
    {
      type: "button",
      class: "icon-button",
      "aria-label": t("Open sidebar", "פתיחת סרגל הצד"),
      title: t("Open sidebar", "פתיחת סרגל הצד"),
      "aria-controls": sidebar.id,
      onclick: () => setSidebar(true),
    },
    icon("sidebar"),
  );
  const titleSlot = el("div",{class:"chat-header-title"});
  const top = el(
    "header",
    { class: "top" },
    el(
      "div",
      { class: "top-start" },
      open,
      page !== "conversations" && titles.conversations
        ? el("button", { type: "button", class: "return-chat", onclick: returnToChat },
          icon("back"), t("Back to chat", "חזרה לשיחה"))
        : el(
        "span",
        { class: "top-location" },
        brand(),
        page === "conversations" ? el("span", { class: "top-fresh-location" },
          icon("chat"), t("New chat", "שיחה חדשה")) : null,
      ),
      page === "conversations" ? titleSlot : null,
    ),
  );
  if (page === "conversations") {
    top.append(
      el(
        "span",
        { class: "header-project", hidden: project === "default" },
        t("Project", "פרויקט"),
        " · ",
        el("bdi", { dir: "auto" }, project),
      ),
    );
  } else {
    const apply = el("button", {type:"submit", class:"project-submit", hidden:true},
      t("Switch project", "מעבר לפרויקט"));
    const choices = el("datalist", {id:"project-options"});
    let requested = false;
    const input = el("input", {
      value: project,
      required: true,
      dir: "ltr",
      pattern: "[a-zA-Z0-9][a-zA-Z0-9_\\-]{0,47}",
      "aria-label": t("Project", "פרויקט"),
      list: loadProjectChoices ? choices.id : null,
      oninput: () => { apply.hidden = input.value === project; },
      onfocus: async () => {
        if (!loadProjectChoices || requested) return;
        requested = true;
        try {
          const records = await loadProjectChoices(lifetime.signal);
          if (!lifetime.signal.aborted) choices.replaceChildren(...records.map(record =>
            el("option", {value:record.id, label:record.title})));
        } catch {
          requested = false;
        }
      },
    });
    top.append(
      el("form", { class: "project", onsubmit: event => {
        event.preventDefault();
        if (input.value !== project) chooseProject(input.value);
      }}, el("label", {}, icon("workspace"), t("Project", "פרויקט"), input), choices, apply),
    );
  }
  if (simulated) top.append(el("span", {class:"simulated", title:t("Simulated inference", "הסקת מודל מדומה")},
    icon("laboratory"), el("bdi", {}, "Mock")));
  top.append(tools.header);
  if (titles.conversations && page === "conversations") {
    const label = t("Start new chat", "פתיחת שיחה חדשה");
    top.append(
      el(
        "button",
        {
          type: "button",
          class: "icon-button header-new-chat",
          "aria-label": label,
          title: label,
          onclick: () => choose("conversations", null),
        },
        icon("compose"),
      ),
    );
  }
  const stage = reuse?.querySelector(":scope > .stage") ?? el("div", {class:"stage"});
  stage.style.removeProperty("--chat-visible-height");
  stage.replaceChildren(top, view);
  const overlay = el("div", {
    class: "sidebar-shade",
    hidden: true,
    "aria-hidden": "true",
    onclick: () => setSidebar(false),
  });
  const shell = reuse ?? el("div", {class:"shell"});
  shell.dataset.page = page;
  // Keep the stage attached across full routes; replace only its view and chrome.
  if (reuse) {
    reuse.querySelector(":scope > .sidebar").replaceWith(sidebar);
    reuse.querySelector(":scope > .sidebar-shade").replaceWith(overlay);
    reuse.querySelector(":scope > #work-tools").replaceWith(tools.dialog);
  } else shell.append(sidebar,overlay,stage,tools.dialog);
  let drawer = false;
  let animations = [];
  function cancelMotion() {
    for (const animation of animations) animation.cancel();
    animations = [];
  }
  function update() {
    const mobile = narrow.matches;
    const visible = mobile ? drawer : !collapsed;
    sidebar.hidden = !visible;
    sidebar.inert = !visible;
    open.hidden = visible;
    open.setAttribute("aria-expanded", String(visible));
    shell.classList.toggle("rail-visible", visible);
    shell.classList.toggle("drawer-open", mobile && drawer);
    overlay.hidden = !mobile || !drawer;
    stage.inert = mobile && drawer;
    if (mobile && drawer) {
      sidebar.setAttribute("role", "dialog");
      sidebar.setAttribute("aria-modal", "true");
    } else {
      sidebar.removeAttribute("role");
      sidebar.removeAttribute("aria-modal");
    }
  }
  function setSidebar(visible) {
    cancelMotion();
    const mobile = narrow.matches;
    const width = sidebar.offsetWidth || parseFloat(getComputedStyle(shell).getPropertyValue("--rail-width"));
    if (mobile) drawer = visible;
    else {
      collapsed = !visible;
      localStorage.setItem(
        "relay-sidebar",
        collapsed ? "collapsed" : "expanded",
      );
    }
    update();
    sidebar.inert = !visible;
    (visible ? close : open).focus({ preventScroll: true });
    if (!reducedMotion.matches) {
      const duration = visible ? 180 : 150;
      const timing = { duration, easing: "cubic-bezier(.2,.7,.25,1)" };
      const frames = (from, to) => (visible ? [from, to] : [to, from]);
      sidebar.hidden = false;
      const sign = document.documentElement.dir === "rtl" ? 1 : -1;
      animations.push(
        sidebar.animate(
          frames(
            {
              transform: "translateX(" + sign * (mobile ? 100 : 15) + "%)",
              opacity: mobile ? 0.8 : 0,
            },
            { transform: "translateX(0)", opacity: 1 },
          ),
          timing,
        ),
      );
      if (mobile) {
        overlay.hidden = false;
        animations.push(
          overlay.animate(frames({ opacity: 0 }, { opacity: 1 }), timing),
        );
      } else {
        animations.push(
          shell.animate(
            frames(
              { gridTemplateColumns: "0px minmax(0,1fr)" },
              { gridTemplateColumns: width + "px minmax(0,1fr)" },
            ),
            timing,
          ),
        );
      }
      animations[0].finished.then(update, () => {});
    }
  }
  function closeDrawer() {
    if (drawer && narrow.matches) setSidebar(false);
  }
  function resize() {
    cancelMotion();
    drawer = false;
    update();
  }
  function keys(event) {
    if (event.defaultPrevented || event.isComposing || document.querySelector("dialog[open]")) return;
    if (event.altKey && !event.ctrlKey && !event.metaKey && event.code === "Slash") {
      event.preventDefault();
      (drawer ? tools.sidebar : tools.header).click();
      tools.dialog.querySelector("input").focus();
      return;
    }
    if (event.key === "Escape") {
      if (!settings.hidden) {
        settingsButton.click();
        settingsButton.focus();
      } else if (drawer) closeDrawer();
    }
    if (event.key !== "Tab" || !drawer) return;
    const elements = Array.from(
      sidebar.querySelectorAll(
        "button:not(:disabled),input:not(:disabled),select:not(:disabled),summary,a[href]",
      ),
    ).filter((element) => element.getClientRects().length);
    const end = event.shiftKey ? elements[0] : elements.at(-1);
    if (document.activeElement === end) {
      event.preventDefault();
      (event.shiftKey ? elements.at(-1) : elements[0]).focus();
    }
  }
  document.addEventListener("pointerdown", event => {
    if (!settings.hidden && !settings.parentElement.contains(event.target)) settingsButton.click();
  }, {signal:lifetime.signal});
  function motionPreferenceChanged() { cancelMotion(); update(); }
  narrow.addEventListener("change", resize);
  reducedMotion.addEventListener("change", motionPreferenceChanged);
  document.addEventListener("keydown", keys);
  update();
  return {
    shell,
    rail,
    titleSlot,
    historyRail,
    closeDrawer,
    openSidebar: () => {
      if (sidebar.hidden) setSidebar(true);
    },
    dispose() {
      lifetime.abort();
      if (tools.dialog.open) tools.dialog.close();
      cancelMotion();
      narrow.removeEventListener("change", resize);
      reducedMotion.removeEventListener("change", motionPreferenceChanged);
      document.removeEventListener("keydown", keys);
    },
  };
}

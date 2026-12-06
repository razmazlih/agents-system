import { el } from "./dom.js";
import { concurrentPairs, groupTrace, observedParallel, recordedActivity } from "./execution-trace.js";

const hebrewLabels = {
  manager: "מנהל",
  workflow: "מיומנות מקומית",
  research: "מחקר",
  software_engineer: "הנדסת תוכנה",
  quality_assurance: "אבטחת איכות",
  devops: "תשתיות",
  data_analyst: "ניתוח נתונים",
  security_reviewer: "סקירת אבטחה",
  memory: "זיכרון",
  automation: "אוטומציה",
};

export function agentName(id, agents, t) {
  const name = agents.find((agent) => agent.id === id)?.label || id;
  return t(name, hebrewLabels[id] || name);
}

export function executionTree(events, agents, t, taskStatus) {
  const nodes = new Map();
  const groups = groupTrace(events);
  for (const e of events) {
    const id = e.detail.node_id;
    if (!id || !["node.started", "node.completed", "node.failed", "node.cancelled"].includes(e.kind)) continue;
    nodes.set(id, { ...nodes.get(id), ...e.detail, status: e.kind.slice(5) });
  }
  if (!nodes.size) return el("p", {class:"muted"}, t("No execution steps recorded yet.", "עדיין לא תועדו שלבי ביצוע."));
  const children = new Map();
  const root = [];
  for (const node of nodes.values()) {
    if (node.parent_id === node.node_id || !nodes.has(node.parent_id)) root.push(node);
    else {
      if (!children.has(node.parent_id)) children.set(node.parent_id, []);
      children.get(node.parent_id).push(node);
    }
  }
  const status = {
    started: t("Running", "בביצוע"),
    completed: t("Complete", "הסתיים"),
    failed: t("Failed", "נכשל"),
    cancelled: t("Stopped", "נעצר"),
    unrecorded: t("No end recorded", "סיום השלב לא תועד"),
  };
  const name = id => nodes.get(id)?.assigned_role || agentName(nodes.get(id)?.agent || id, agents, t);
  const isActive = ["queued", "running"].includes(taskStatus);
  function branch(node) {
    const nested = children.get(node.node_id);
    const state = !isActive && node.status === "started" ? "unrecorded" : node.status;
    return el(
      "li",
      {},
      el(
        "div",
        { class: "agent-node" },
        el("span", { class: "dot " + state, "aria-hidden": "true" }),
        el("strong", { dir: "auto" }, name(node.node_id)),
        el("small", {}, status[state]),
      ),
      node.focus_items?.length ? el("p", {class:"trace-scope muted"}, t("Assigned request items", "סעיפים מהבקשה שהוקצו לשלב"),
        " · ", el("bdi", {}, node.focus_items.join(", "))) : null,
      recordedActivity(groups.get(node.node_id) ?? [], t, node.node_id),
      nested?.length ? el("ul", {class:"execution-children"}, nested.map(branch)) : null,
    );
  }
  const pairs = concurrentPairs(groups, [...nodes.keys()], (a, b) => nodes.get(a).parent_id === nodes.get(b).parent_id);
  const route = events.find(event => event.kind === "task.route")?.detail.mode;
  return el("section", {class:"execution-visualizer", "aria-label":t("Execution trace", "מעקב ביצוע")},
    route ? el("p", {class:"trace-scope"}, t("Selected route", "מסלול שנבחר"), " · ", route === "direct"
      ? t("Manager only", "מנהל בלבד") : t("Delegated task", "משימה מואצלת")) : null,
    observedParallel(pairs, name, t),
    el("ul", {class:"execution", "aria-label":t("Agent hierarchy", "עץ הסוכנים")}, root.map(branch)),
  );
}

// URL state deliberately contains only allowlisted routes and opaque identifiers.
export const areas = {
  chat: ["conversations", "research"],
  work: ["workspace", "tasks", "tools", "knowledge", "automations", "recipes", "skills"],
  decisions: ["intelligence", "laboratory"],
  management: ["clusterPeer", "cluster", "agents", "integrations", "operations"],
};
export const areaOf = view => Object.keys(areas).find(area => areas[area].includes(view));
const key = /^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$/;
const recordKey = /^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$/;
const scopes = ["overview","decision","simulators"];
const fields = ["relay-view","relay-project","relay-item","relay-tab"];

export function readRoute(href, allowed, fallback) {
  const p = new URL(href).searchParams;
  const requested = p.get(fields[0]);
  const available = !!requested && Object.hasOwn(allowed, requested);
  const view = available ? requested : fallback;
  const project = p.get(fields[1]);
  const record = p.get(fields[2]);
  const tab = p.get(fields[3]);
  return {
    view,
    project: available && key.test(project ?? "") ? project : "default",
    record: available && ["tasks","conversations"].includes(view) && recordKey.test(record ?? "") ? record : null,
    tab: available && view === "intelligence" && scopes.includes(tab) ? tab : null,
    unavailable: !!requested && !available,
  };
}

export function routeURL(href, {view, project, record, tab}) {
  const url = new URL(href);
  // The login module owns the pairing fragment and scrubs it before network use.
  if (url.hash.startsWith("#relay-pair=")) return null;
  for (const field of fields) url.searchParams.delete(field);
  if (areaOf(view)) {
    url.searchParams.set(fields[0], view);
    if (project !== "default" && key.test(project ?? "")) url.searchParams.set(fields[1], project);
    if (["tasks","conversations"].includes(view) && recordKey.test(record ?? "")) url.searchParams.set(fields[2], record);
    if (view === "intelligence" && scopes.includes(tab)) url.searchParams.set(fields[3], tab);
  }
  return url;
}

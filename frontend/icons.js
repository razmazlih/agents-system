const paths = {
  delete: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 10v7m4-7v7",
  workspace: "M3 8V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8z",
  tools: "M8 6l-6 6 6 6m8-12 6 6-6 6M14 3l-4 18",
  key: "M12 12a5.5 5.5 0 1 0-2-2L2 18v4h4v-3h3v-3zM17 7h.01",
  file: "M5 3h10l4 4v14H5z M14 3v5h5 M8 12h8 M8 16h6",
  list: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
  check: "m5 12 4 4L19 6",
  plus: "M12 5v14M5 12h14",
  alert: "M12 8v5m0 3h.01M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0",
  archive: "M3 4h18v5H3z M5 9v11h14V9 M10 13h4",
  terminal: "M3 4h18v16H3z M7 9l3 3-3 3m6 0h4",
  intelligence: "M3 3v18h18 M7 17v-4 M12 17V9 M17 17V5",
  tasks: "M20 11v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h9M9 10l4 4 8-9",
  agents:
    "M3 19v-2c0-4 12-4 12 0v2 M6 7a3 3 0 1 0 6 0a3 3 0 1 0-6 0 M16 5c4 0 4 5 1 6 M18 14q3 0 3 5",
  skills: "m12 3 2.4 6.6 6.6 2.4-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4z",
  knowledge: "M3 5q5-2 9 1q4-3 9-1v14q-5-2-9 1q-4-3-9-1z M12 6v14",
  recipes: "M5 3h10l4 4v14H5z M14 3v5h5 M8 12h8 M8 16h6",
  automations: "M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18 M12 6v6l4 2",
  integrations: "m8 7 9 9 M9 9l-4 4a4 4 0 0 0 6 6l4-4 M14 8l3-3 M18 12l3-3",
  research: "M10 3a7 7 0 1 0 0 14a7 7 0 1 0 0-14 M15 15l6 6",
  laboratory: "M9 3h6 M10 3v6L4 19q-1 2 1 2h14q2 0 1-2L14 9V3 M7 15h10",
  operations: "M2 12h5l3-7 4 14 3-7h5",
  compose:
    "M12 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-6 M16 4l4 4 M9 15l4-1 8-8-3-3-8 8z",
  sidebar: "M3 5h18v14H3z M9 5v14",
  directory: "M3 4h7v7H3z M14 4h7v7h-7z M3 15h7v5H3z M14 15h7v5h-7z",
  settings: "M4 7h6m5 0h5M4 17h11m4 0h1 M10 4v6 M15 14v6",
  chat: "M20 14a2 2 0 0 1-2 2H9l-5 4V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z",
  back: "M20 12H4m7-7-7 7 7 7",
  chevron: "m7 10 5 5 5-5",
  close: "m6 6 12 12 M18 6 6 18",
};
export function icon(name, className = "shell-icon") {
  return lineIcon(paths[name], className);
}

export function lineIcon(pathData, className = "chat-icon") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  for (const [key, value] of Object.entries({
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.65",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
    class: className,
  }))
    svg.setAttribute(key, value);
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", pathData);
  svg.append(path);
  return svg;
}

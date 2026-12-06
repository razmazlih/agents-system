import { el } from "./dom.js";
import { renderDecisionSimulator } from "./decision-simulators.js";
import { visualBars, visualFlow, visualKpis, visualTable } from "./visualization.js";

export function renderVisualResponse(data, t) {
  const display = value => value === null ? t("Unavailable", "לא זמין") : String(value);
  let visual;
  switch (data.type) {
    case "bars":
      visual = visualBars({label: data.title, max: Math.max(...data.items.map(item => item.value)),
        items: data.items.map(item => ({...item, display: display(item.value)}))});
      break;
    case "kpi":
      visual = visualKpis(data.items.map(item => ({...item, value: display(item.value)})));
      break;
    case "table": {
      const columns = data.columns.map((label, index) => ({
        label, key: String(index), display,
        numeric: data.rows.every(row => row[index] === null || typeof row[index] === "number"),
      }));
      visual = visualTable({label: data.title, columns, rows: data.rows});
      break;
    }
    case "flow":
      visual = visualFlow({label: data.title, steps: data.steps});
      break;
    case "calculator":
      visual = renderDecisionSimulator(data.calculator);
      break;
  }
  if (!visual) return null;
  return el("section", {class: "chat-response-visual", dir: document.documentElement.dir || "ltr"},
    el("h3", {dir: "auto"}, data.title),
    el("small", {class: "muted"},
      data.type === "calculator"
        ? t("Interactive scenario with editable assumptions", "תרחיש אינטראקטיבי עם הנחות לעריכה")
        : t("Illustration from this reply", "המחשה מתוך התשובה")),
    visual);
}

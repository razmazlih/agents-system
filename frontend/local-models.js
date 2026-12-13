import { el } from "./dom.js";

const singleModel = model => ["single", "fixed_engine"].includes(model?.selection_mode);
const availableModels = model => Array.isArray(model?.available) ? model.available : null;

export function modelStatusLabel(t, model) {
  if (typeof model?.service_ready === "boolean") {
    if (!model.service_ready) return t("Model service unavailable", "שירות המודל אינו זמין");
    const available = availableModels(model);
    if (available ? !available.length : model.selected_available === false)
      return t("No available models", "אין מודלים זמינים");
    if (singleModel(model)) return t("Single-model engine", "מנוע שתומך במודל יחיד");
    if (model.selection_mode === "auto")
      return t("Automatic routing active", "בחירת מודל אוטומטית פעילה");
    return model.inference_verified ? t("Inference verified", "ההסקה אומתה")
      : t("Installed, inference unverified", "מותקן, ההסקה טרם אומתה");
  }
  const labels = {
    listed: ["Installed, inference unverified", "מותקן, ההסקה טרם אומתה"],
    missing: ["No available models", "אין מודלים זמינים"],
    unreachable: ["Model service unavailable", "שירות המודל אינו זמין"],
    simulated: ["Simulated", "הדמיה"],
    not_local: ["No local model configured", "לא הוגדר מודל מקומי"],
  };
  return Object.hasOwn(labels, model?.status) ? t(...labels[model.status]) : "—";
}

export function localModelsStatus(t, initial, request, signal) {
  const element = el("div", {class:"local-models-status", role:"status", "aria-atomic":"true"});
  let loading = false;

  function render(current) {
    const available = availableModels(current);
    const models = available ?? current.installed;
    const count = Array.isArray(models) && current.service_ready
      ? t(available ? `Available models · ${models.length}` : `Installed models · ${models.length}`,
        available ? `מודלים זמינים · ${models.length}` : `מודלים מותקנים · ${models.length}`)
      : null;
    element.replaceChildren(el("strong", {}, modelStatusLabel(t, current)));
    if (count) element.append(el("small", {class:"muted"}, count));
    if (singleModel(current) && current.selected_model)
      element.append(el("small", {class:"muted"}, el("bdi", {}, current.selected_model)));
  }

  render(initial);
  return {
    element,
    async refresh() {
      if (loading || signal.aborted) return;
      loading = true;
      try {
        const current = await request(signal);
        if (!signal.aborted) {
          Object.assign(initial, current);
          render(initial);
        }
      } catch {
        if (!signal.aborted)
          element.replaceChildren(el("small", {class:"muted"},
            t("Could not refresh model status.", "לא ניתן לרענן את מצב המודלים.")));
      } finally {
        loading = false;
      }
    },
  };
}

import { el, field } from "./dom.js";

const updates = new WeakMap();

export function modelStatusLabel(t, model) {
  if (typeof model?.service_ready === "boolean") {
    if (!model.service_ready) return t("Model service unavailable", "שירות המודל אינו זמין");
    if (model.selection_mode === "auto") {
      return model.selected_available ? t("Automatic routing active", "בחירת מודל אוטומטית פעילה")
        : t("No available chat models", "אין מודלי שיחה זמינים");
    }
    if (!model.selected_available) return t("Select an installed model", "בחרו מודל מותקן");
    return model.inference_verified ? t("Inference verified", "ההסקה אומתה")
      : t("Installed, inference unverified", "מותקן, ההסקה טרם אומתה");
  }
  const labels = {
    listed: ["Installed, inference unverified", "מותקן, ההסקה טרם אומתה"],
    missing: ["Select an installed model", "בחרו מודל מותקן"],
    unreachable: ["Model service unavailable", "שירות המודל אינו זמין"],
    simulated: ["Simulated", "הדמיה"],
    not_local: ["No local model configured", "לא הוגדר מודל מקומי"],
  };
  return Object.hasOwn(labels, model?.status) ? t(...labels[model.status]) : "—";
}

export function localModelsControl(t, current, request, signal, {compact = false, onChange} = {}) {
  if (!updates.has(current)) updates.set(current, new EventTarget());
  const state = updates.get(current);
  let locked = false;
  let error;
  const feedback = el("small", { class: "muted", role: "status" });
  const label = t("Local Ollama model", "מודל Ollama מקומי");
  const picker = el("select", {
    dir: "ltr", "aria-label": label,
    onchange: () => update("PUT", { model: picker.value }),
  });
  const element = compact
    ? el("div", { class: "chat-model-picker" }, picker)
    : el("div", { class: "local-models-control" }, field(label, picker), feedback);

  function syncDisabled() {
    picker.disabled = !(current.installed.length || current.automatic_selection) || Boolean(state.method) || locked;
  }

  function display() {
    const automatic = current.selection_mode === "auto";
    const automaticLabel = t("Automatic", "אוטומטי");
    const models = current.automatic_selection ? current.installed.filter(model => model !== "auto") : current.installed;
    const options = models.map(model => el("option", { value: model }, model));
    if (current.automatic_selection) options.unshift(el("option", { value: "auto" }, automaticLabel));
    if (!current.selected_available && !automatic) {
      const unavailable = current.selected_model
        ? t("Unavailable", "לא זמין") + " · " + current.selected_model
        : compact ? t("Model", "מודל") : t("No local model selected", "לא נבחר מודל מקומי");
      options.unshift(el("option", { value: "", disabled: true }, unavailable));
    }
    picker.replaceChildren(...options);
    picker.value = state.choice ?? (automatic || current.selected_available ? current.selected_model : "");
    picker.title = picker.value === "auto" ? automaticLabel : state.choice || current.selected_model || label;
    syncDisabled();
    if (compact) return;
    feedback.textContent = error || (!current.service_ready
      ? t("Start the local Ollama service and reopen Settings.", "הפעילו את Ollama המקומי ופתחו שוב את ההגדרות.")
      : current.inference_verified
        ? t("Inference verified in this session.", "הסקה אומתה מאז הפעלת השרת.")
        : automatic
          ? modelStatusLabel(t, current)
        : current.selected_available
          ? t("Installed. Inference has yet to be verified.", "מותקן. טרם אומתה הסקה.")
          : t("Select an installed chat model.", "בחרו מודל שיחה מותקן."));
    if (current.selected_model && current.selection_saved === false) {
      feedback.append(" ", t("The current choice could not be saved for restart.",
        "לא ניתן היה לשמור את הבחירה הנוכחית להפעלה מחדש."));
    }
  }

  async function update(method, payload) {
    if (state.method || signal.aborted) return;
    state.method = method;
    state.choice = payload?.model;
    error = undefined;
    state.dispatchEvent(new Event("change"));
    try {
      // A committed selection still belongs to the workbench after changing chats.
      Object.assign(current, await request(method, payload, method === "GET" ? signal : undefined));
    } catch {
      error = method === "PUT"
        ? t("Could not save the model. Check Ollama and try again.", "שמירת המודל נכשלה. בדקו את Ollama ונסו שוב.")
        : t("Could not refresh local models.", "רענון המודלים המקומיים נכשל.");
    } finally {
      state.method = null;
      state.choice = undefined;
      state.dispatchEvent(new Event("change"));
      if (compact && error && !signal.aborted) onChange?.(error);
    }
  }

  state.addEventListener("change", () => {
    display();
    onChange?.();
  }, {signal});
  display();
  return {
    element,
    refresh: () => update("GET"),
    saving: () => state.method === "PUT",
    setLocked(value) {
      locked = value;
      syncDisabled();
    },
  };
}

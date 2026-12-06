import { el, field } from "./dom.js";

export function localModelsControl(t, initial, request, signal) {
  let current = initial;
  let busy = false;
  const feedback = el("small", { class: "muted", role: "status" });
  const label = t("Local Ollama model", "מודל Ollama מקומי");
  const picker = el("select", {
    dir: "ltr", "aria-label": label,
    onchange: () => update("PUT", { model: picker.value }),
  });
  const element = el("div", { class: "local-models-control" }, field(label, picker), feedback);

  function display(error) {
    const options = current.installed.map(model => el("option", { value: model }, model));
    if (!current.selected_available) {
      const unavailable = current.selected_model
        ? t("Unavailable", "לא זמין") + " · " + current.selected_model
        : t("No local model selected", "לא נבחר מודל מקומי");
      options.unshift(el("option", { value: "", disabled: true }, unavailable));
    }
    picker.replaceChildren(...options);
    picker.value = current.selected_available ? current.selected_model : "";
    picker.disabled = !current.installed.length || busy;
    feedback.textContent = error || (!current.service_ready
      ? t("Start the local Ollama service and reopen Settings.", "הפעילו את Ollama המקומי ופתחו שוב את ההגדרות.")
      : current.inference_verified
        ? t("Inference verified in this session.", "הסקה אומתה מאז הפעלת השרת.")
        : current.selected_available
          ? t("Installed. Inference has yet to be verified.", "מותקן. טרם אומתה הסקה.")
          : t("Select an installed chat model.", "בחרו מודל שיחה מותקן."));
    if (current.selected_model && current.selection_saved === false) {
      feedback.append(" ", t("The current choice could not be saved for restart.",
        "לא ניתן היה לשמור את הבחירה הנוכחית להפעלה מחדש."));
    }
  }

  async function update(method, payload) {
    if (busy || signal.aborted) return;
    busy = true;
    picker.disabled = true;
    let error;
    try {
      current = await request(method, payload, signal);
      Object.assign(initial, current);
    } catch {
      error = method === "PUT"
        ? t("Could not save the model. Check Ollama and try again.", "שמירת המודל נכשלה. בדקו את Ollama ונסו שוב.")
        : t("Could not refresh local models.", "רענון המודלים המקומיים נכשל.");
    } finally {
      busy = false;
      if (!signal.aborted) display(error);
    }
  }

  display();
  return { element, refresh: () => update("GET") };
}

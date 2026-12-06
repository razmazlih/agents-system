import { api, t } from "./app.js";
import { actions, button, el, field } from "./dom.js";
import { learningSetupCommand } from "./learning-worker-enrollment.js";

export function learningWorkerEnrollment(project, signal, refresh) {
  const origin = location.origin;
  const title = t("Add learning computer","הוספת מחשב ללמידה");
  const note = el("details",{class:"note","data-learning-enrollment":""},el("summary",{},title));
  if (!learningSetupCommand(origin,"probe","a".repeat(32))) {
    note.append(el("p",{class:"muted"},t("Open the Coordinator's HTTPS address to enroll a remote computer.",
      "לרישום מחשב מרוחק, פתחו את כתובת ה־HTTPS של המתאם.")));
    return note;
  }
  const id = el("input",{required:true,dir:"ltr",maxLength:64,pattern:"[A-Za-z0-9][A-Za-z0-9_\\-]{0,63}",autocomplete:"off"});
  const status = el("p",{role:"status"});
  const output = el("div",{class:"stack"});
  const submit = el("button",{type:"submit",class:"primary"},t("Create learning key","יצירת מפתח למידה"));
  let waiting = false;
  let uncertainId;
  id.addEventListener("input",()=>{submit.disabled = waiting || id.value.trim() === uncertainId;});
  const timeout = () => t("No receipt was verified. Check the worker list before trying again.",
    "לא אומת אישור. בדקו את רשימת המחשבים לפני ניסיון נוסף.");
  const form = el("form",{class:"form stack",onsubmit:async event=>{
    event.preventDefault();
    if (waiting || submit.disabled || signal.aborted) return;
    const worker = id.value.trim();
    waiting = true;
    submit.disabled = true;
    output.replaceChildren();
    let writeDispatched = false;
    try {
      status.textContent = t("Checking the Coordinator…","בודק את המתאם…");
      const identity = await api("cluster/join/state","GET",undefined,signal,{localErrors:true});
      if (signal.aborted) return;
      const command = learningSetupCommand(origin,worker,identity?.cluster_id);
      if (!command || identity?.protocol !== 1) {
        status.textContent = t("Coordinator identity could not be verified.","לא ניתן לאמת את זהות המתאם.");
        return;
      }
      status.textContent = t("Creating a learning-only grant…","נוצרת הרשאת למידה בלבד…");
      writeDispatched = true;
      const registered = await api("cluster/workers","POST",{worker_id:worker,projects:[project],
        kinds:["learning"],max_parallel:1,max_tokens:12000},signal,{localErrors:true});
      if (signal.aborted) return;
      if (registered?.id !== worker || !/^[A-Za-z0-9_-]{43}$/.test(registered?.token ?? "")) {
        uncertainId = worker;
        status.textContent = timeout();
        return;
      }
      status.textContent = t("Key created. The computer is not yet connected.","המפתח נוצר. המחשב עדיין לא מחובר.");
      const secret = el("input",{type:"password",value:registered.token,readonly:true,autocomplete:"off",spellcheck:"false"});
      const copyNotice = el("span",{role:"status"});
      output.append(
        el("p",{},t("From the checked-out Relay folder on the target computer, run this command and enter the key only at the hidden prompt.",
          "מתיקיית הקוד של Relay במחשב היעד, הריצו את הפקודה והזינו את המפתח רק בבקשה המוסתרת.")),
        el("pre",{class:"break",dir:"ltr"},command),
        actions(button(t("Copy command","העתקת הפקודה"),async()=>{
          try { await navigator.clipboard.writeText(command); copyNotice.textContent=t("Command copied.","הפקודה הועתקה."); }
          catch { copyNotice.textContent=t("Select and copy the command above.","אפשר לסמן ולהעתיק את הפקודה שמופיעה למעלה."); }
        }),copyNotice),
        field(t("Learning key (shown once)","מפתח למידה (מוצג פעם אחת)"),secret),
        actions(button(t("Show or mask key","הצגת המפתח או מיסוכו"),()=>{secret.type = secret.type === "password" ? "text" : "password";}),
          button(t("Hide key","הסתרת המפתח"),()=>{secret.value="";output.replaceChildren();})));
      id.value = "";
      refresh?.();
    } catch {
      if (!signal.aborted) {
        if (writeDispatched) uncertainId = worker;
        status.textContent = writeDispatched ? timeout()
          : t("Could not verify the Coordinator. No key was requested.","לא ניתן לאמת את המתאם. לא התבקש מפתח.");
      }
    } finally {
      waiting = false;
      if (!signal.aborted) submit.disabled = id.value.trim() === uncertainId;
    }
  }},el("p",{},t("This grants learning only in the current project, with one task at a time. Docker and the Relay source are required.",
    "ההרשאה מוגבלת ללמידה בפרויקט הנוכחי, משימה אחת בכל פעם. נדרשים Docker וקוד המקור של Relay.")),
    field(t("Name this computer","שם מזהה למחשב"),id),actions(submit));
  signal.addEventListener("abort",()=>output.replaceChildren(),{once:true});
  note.append(form,status,output);
  return note;
}

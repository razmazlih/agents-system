import {button, el, field} from "./dom.js";
import {hostedChatTaskPath, hostedChatRequest, hostedChatTaskID, hostedChatResult, activeChatStates} from "./hosted-chat-pilot-state.js";

// For a disposable, server-isolated project only. The caller supplies a trusted
// deployment setting, never a route parameter, user setting, or storage value.
export function hostedChatPilot({t, call, project, isolatedProject, admin, canSubmit, workers,
  signal, pollDelay = 1600, pollLimit = 45}) {
  const path = hostedChatTaskPath(project, admin, isolatedProject);
  if (!path || !canSubmit || signal.aborted) return null;
  let previousTaskID;
  let turn, timer, busy = false, blocked = false;
  const online = new Map(workers.filter(item => item.active === true && item.available === true && item.kinds?.includes("prompt")).map(item => [item.id,item]));
  const worker = el("select", {required:true,"aria-label":t("Target computer","מחשב לביצוע")},
    el("option",{value:""},t("Choose a computer","בחרו מחשב")),
    [...online.values()].map(item=>el("option",{value:item.id},item.id)));
  const model = el("select",{required:true,"aria-label":t("Model","מודל")});
  const input = el("textarea",{"aria-label":t("Test message","הודעת בדיקה"),required:true,rows:3,maxlength:2000,dir:"auto",autocomplete:"off"});
  const consent = el("input",{type:"checkbox",required:true});
  const submit = el("button",{type:"submit",class:"primary"},t("Send test message","שליחת הודעת בדיקה"));
  const transcript = el("ol",{class:"transcript",role:"log","aria-label":t("Messages in this tab","הודעות בטאב הזה")});
  const status = el("p",{class:"muted",role:"status"});
  const retry = button(t("Retry the same request","ניסיון חוזר לאותה בקשה"),()=>void request());
  const refresh = button(t("Check status","בדיקת מצב"),()=>void watch(0));
  const newChat = button(t("New test conversation","שיחת בדיקה חדשה"),()=>{
    if (turn || blocked || signal.aborted) return;
    previousTaskID = undefined;
    transcript.replaceChildren();
    consent.checked = false;
    status.textContent = "";
    controls();
    input.focus();
  });
  const timeoutText = t("No final result yet. Check status without sending again.",
    "עדיין אין תוצאה סופית. אפשר לבדוק שוב בלי לשלוח הודעה נוספת.");

  function updateModels() {
    const entries = new Map((online.get(worker.value)?.models ?? [])
      .filter(item=>/^sha256:[a-f0-9]{64}$/.test(item.digest ?? "") && typeof item.name==="string")
      .map(item=>[item.digest,item.name]));
    model.replaceChildren(el("option",{value:""},t("Choose a model","בחרו מודל")),
      ...[...entries].map(([digest,name])=>el("option",{value:digest},name)));
    controls();
  }
  function controls() {
    input.disabled = consent.disabled = blocked || !!turn;
    worker.disabled = model.disabled = blocked || !!turn || !!previousTaskID;
    newChat.disabled = blocked || !!turn;
    submit.disabled = blocked || !!turn || !worker.value || !model.value || !consent.checked || !input.value.trim();
    retry.hidden = blocked || !turn || !!turn.id || !turn.uncertain;
    refresh.hidden = blocked || !turn?.id || !turn.paused;
    refresh.disabled = retry.disabled = busy;
  }
  function complete(message) {
    clearTimeout(timer);
    turn = null;
    consent.checked = false;
    status.textContent = message;
    controls();
  }
  function deny() {
    blocked = true;
    previousTaskID = undefined;
    transcript.replaceChildren();
    input.value = "";
    complete(t("Access is no longer available.","אין יותר גישה לשיחת הבדיקה."));
  }
  async function request() {
    if (!turn || busy || signal.aborted || blocked || turn.id) return;
    const current = turn;
    busy = true;
    current.uncertain = false;
    status.textContent = t("Sending to the coordinator…","שולח למתאם…");
    controls();
    try {
      const item = await call(path,"POST",current.body,signal);
      if (signal.aborted || turn !== current) return;
      const id = hostedChatTaskID(item);
      if (!id) throw new Error("unconfirmed");
      current.id = id;
    } catch (error) {
      if (signal.aborted || turn !== current) return;
      if (error.status === 401 || error.status === 403) deny();
      else if ([400,422].includes(error.status)) complete(t("The coordinator rejected this input.","המתאם דחה את הקלט."));
      else {
        current.uncertain = true;
        status.textContent = t("No submission confirmation. Retry keeps the same request ID.",
          "לא התקבל אישור לשליחה. ניסיון חוזר ישתמש באותו מזהה בקשה.");
      }
    } finally {
      busy = false;
      if (!signal.aborted) controls();
    }
    if (turn === current && current.id) void watch(0);
  }
  async function watch(count) {
    if (!turn?.id || busy || signal.aborted || blocked) return;
    clearTimeout(timer);
    const current = turn;
    busy = true;
    current.paused = false;
    controls();
    try {
      const item = await call(path+"/"+encodeURIComponent(current.id),"GET",undefined,signal);
      if (signal.aborted || turn !== current) return;
      const verdict = hostedChatResult(item,current.id,current.body,admin);
      if (verdict.status === "denied") deny();
      else if (verdict.status === "succeeded") {
        previousTaskID = current.id;
        const {taskID,worker:machine,model:digest,truncated} = verdict.receipt;
        transcript.append(el("li",{class:"message assistant-message"},
          el("strong",{},"Relay"),el("p",{class:"message-text",dir:"auto"},verdict.answer),
          el("details",{class:"note"},el("summary",{},t("Model receipt","פרטי הרצת המודל")),
            el("p",{class:"muted break",dir:"ltr"},taskID," · ",machine," · ",digest)),
          truncated && el("small",{class:"muted"},t("Truncated response.","התשובה קוצרה."))));
        complete(t("Response received.","התקבלה תשובה."));
      } else if (!activeChatStates.has(verdict.status)) {
        complete(verdict.status==="unverified"
          ? t("Result did not match the selected computer and model.","התוצאה לא תאמה למחשב ולמודל שנבחרו.")
          : t("The task ended without a response.","המשימה הסתיימה בלי תשובה."));
      } else {
        status.textContent = verdict.reason === "no_eligible_worker"
          ? t("Waiting for the selected computer to become available.","ממתין שהמחשב שנבחר יהיה זמין.")
          : verdict.status==="queued" ? t("Queued.","ממתין בתור.") : t("Waiting for a response…","ממתין לתשובה…");
        if (count+1 >= pollLimit) {
          current.paused = true;
          status.textContent = timeoutText;
        } else timer = setTimeout(()=>void watch(count+1),pollDelay);
      }
    } catch (error) {
      if (signal.aborted || turn !== current) return;
      if (error.status === 401 || error.status === 403) deny();
      else {
        current.paused = true;
        status.textContent = timeoutText;
      }
    } finally {
      busy = false;
      if (!signal.aborted) controls();
    }
  }
  signal.addEventListener("abort",()=>{
    clearTimeout(timer);
    previousTaskID = undefined;
    transcript.replaceChildren();
    input.value = "";
    turn = null;
  },{once:true});
  worker.addEventListener("change",updateModels);
  model.addEventListener("change",controls);
  input.addEventListener("input",controls);
  consent.addEventListener("change",controls);
  updateModels();
  if (!online.size) status.textContent = t("No available computer in this project.","אין מחשב זמין בפרויקט הזה.");
  return el("section",{class:"panel stack","aria-label":t("Shared conversation pilot","פיילוט שיחה משותפת")},
    el("h2",{},t("Shared conversation pilot","שיחת בדיקה משותפת")),
    el("p",{class:"muted"},t("Use synthetic data only. Project members can read submitted results. The conversation view resets on refresh.",
      "השתמשו בנתוני בדיקה בלבד. חברי הפרויקט יכולים לקרוא תוצאות שנשלחו. תצוגת השיחה מתאפסת ברענון.")),
    transcript, status, retry, refresh, newChat,
    el("form",{class:"form stack",onsubmit:event=>{
      event.preventDefault();
      if (submit.disabled || turn || signal.aborted || !consent.checked) return;
      const text = input.value.trim();
      const body = hostedChatRequest({text,previousTaskID,worker:worker.value,model:model.value,
        requestKey:crypto.randomUUID()});
      if (!body) return;
      turn = {body};
      while (transcript.children.length >= 20) transcript.firstElementChild.remove();
      transcript.append(el("li",{class:"message user-message",dir:"auto"},text));
      input.value = "";
      void request();
    }},field(t("Target computer","מחשב לביצוע"),worker),field(t("Model","מודל"),model),
    field(t("Test message","הודעת בדיקה"),input),
    field(t("Share this message and recent context with the project’s authorized computer.",
      "שתפו את ההודעה וההקשר האחרון עם המחשב המורשה בפרויקט."),consent),submit));
}

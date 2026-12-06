import { api, t } from "./app.js";
import { button, el, field, panel } from "./dom.js";
import { comparisonPanel } from "./decision-comparison.js";
import { mountDecisionSimulators } from "./decision-simulators.js";
import { visualBars, visualKpis, visualTable, visualTrend } from "./visualization.js";

const format = (n, options = {}) => typeof n === "number" && Number.isFinite(n)
  ? new Intl.NumberFormat(document.documentElement.lang, {maximumFractionDigits:2,...options}).format(n) : "—";
const count = value => format(value);
const percent = value => format(value, {style:"percent",maximumFractionDigits:1});
const duration = value => value == null ? "—" : count(value/1000) + " " + t("s","ש׳");
const money = value => format(value, {style:"currency",currency:"USD",maximumFractionDigits:8});
const paragraph = value => el("p",{class:"muted"},value);
const details = (label, ...children) => el("details",{class:"visual-details"},el("summary",{},label),children);
const stateLabels = () => ({
  completed:t("Completed","הושלמו"), failed:t("Failed","נכשלו"), cancelled:t("Cancelled","בוטלו"),
  interrupted:t("Interrupted","נקטעו"), active:t("Active","פעילות"),
});
const modes = () => ({
  auto:t("Automatic","אוטומטי"), direct:t("Direct","ישיר"), graph:t("Workflow","תהליך עבודה"),
  adaptive:t("Adaptive agents","סוכנים אדפטיביים"), specialist:t("Specialist","מומחה"),
  workflow:t("Workflow","תהליך עבודה"), multi_agent:t("Multi-agent","ריבוי סוכנים"),
  dynamic:t("Dynamic agents","סוכנים דינמיים"), engineering:t("Engineering","הנדסה"),
  repository:t("Repository","ריפו"), application:t("Application","יישום"), skill:t("Skill","מיומנות"),
});
const failures = () => ({
  model_unavailable:t("Model unavailable","מודל לא זמין"),
  model_identity_unconfirmed:t("Model identity unconfirmed","זהות המודל לא אומתה"),
  budget_exhausted:t("Budget exhausted","התקציב אזל"),
  deadline:t("Deadline exceeded","חריגה ממגבלת הזמן"),
  attempt_limit:t("Attempt limit reached","הגעה למגבלת ניסיונות"),
  verification_failed:t("Verification failed","האימות נכשל"),
  workflow_stalled:t("Workflow stalled","תהליך העבודה נעצר"),
  invalid_plan:t("Invalid plan","תוכנית לא תקינה"),
  denied:t("Request denied","הבקשה נדחתה"),
  model_error:t("Model error","שגיאת מודל"),
  execution_failed:t("Execution failed","הביצוע נכשל"),
  broker_unavailable:t("Tool broker unavailable","שירות הכלים לא זמין"),
  sandbox_unavailable:t("Sandbox unavailable","סביבת הבידוד אינה זמינה"),
  sandbox_timeout:t("Sandbox time limit","מגבלת זמן בסביבת הבידוד"),
  review_expired:t("Review expired","פג תוקף הבדיקה"),
  dependency_approval_required:t("Dependency approval required","נדרש אישור תלות"),
});

function sourceBody(data, source) {
  const row = data[source], titles = stateLabels(), modeLabels = modes(), failureLabels = failures();
  if (row.sampled === 0) return panel(t("No runs in this sample","אין הרצות במדגם"),
    paragraph(t("Select a longer period, a different project or another source. A run appears after its record is created.",
      "אפשר לבחור תקופה ארוכה יותר, פרויקט אחר או מקור אחר. הרצה תופיע אחרי יצירת הרשומה שלה.")));
  const coverage = n => count(n) + "/" + count(row.sampled) + " " + t("with measurements","עם מדידה");
  const firstFailure = row.failure_codes[0], secondFailure = row.failure_codes[1];
  const evidence = paragraph(t(
    "Completion rate is completed ÷ (completed + failed). Counts use one run record per execution; chat resumes stay on that record. Cancelled, interrupted and active runs are outside the rate. A completed run may still produce an incorrect answer.",
    "שיעור השלמה הוא מספר ההרצות שהושלמו חלקי אלה שהושלמו או נכשלו. כל הרצה נספרת פעם אחת, גם אם חודשה בשיחה. הרצות שבוטלו, נקטעו או פעילות מחוץ למכנה. גם הרצה שהושלמה עשויה להחזיר תשובה שגויה."));
  const limitNote = row.truncated || source === "conversation_runs" && data.more_threads ? paragraph(t(
    "The source exceeded its sampling limit. Counts and the chart cover the available sample only.",
    "המקור חרג ממגבלת הדגימה. הספירות והתרשים מתייחסים למדגם הזמין בלבד.")) : null;
  const trend = row.by_day.length ? panel(t("Daily run volume","נפח הרצות יומי"),
    paragraph(t("UTC creation date and latest recorded status. Activity volume alone cannot establish improvement.",
      "תאריך יצירה לפי UTC והסטטוס האחרון שתועד. נפח הפעילות כשלעצמו אינו מעיד על שיפור.")),
    visualTrend({label:t("Completed and failed runs per day","השלמות וכשלים לפי יום"),
      points:dailyPoints(row.by_day), series:[{key:"completed",label:titles.completed},{key:"failed",label:titles.failed}]})) : null;
  const outcomes = panel(t("Run outcomes","תוצאות הרצה"),
    visualBars({label:t("Outcome counts","ספירת תוצאות"),
      items:Object.entries(titles).map(([key,label])=>({label,value:row[key]}))}), details(t("How the rate is calculated","כיצד חושב השיעור"),evidence));
  const issuePanel = panel(t("Recorded failure causes","סיבות כשל מתועדות"),
    firstFailure ? el("p",{class:"intelligence-callout"}, firstFailure.count === secondFailure?.count
      ? t("Several recorded causes share the highest count.", "לכמה סיבות מתועדות יש אותה שכיחות מרבית.")
      : t("Most frequent coded cause", "סיבת הכשל המקודדת השכיחה ביותר") + " · " + (failureLabels[firstFailure.code] || firstFailure.code)) :
      paragraph(t("This sample has no classified failures. Inspect task traces for more context.","במדגם אין כשלים עם סיווג. אפשר לבדוק את תיעוד הביצוע של משימות בודדות.")),
    firstFailure ? visualBars({label:t("Coded failure counts","מספר כשלים שסווגו"),
      items:row.failure_codes.map(({code,count:value}) => ({label:failureLabels[code] || code,value}))}) : null,
    row.failed ? paragraph(t("Coded failures", "כשלים שתועדו עם קוד") + " · " +
      count(row.failure_codes.reduce((total,item)=>total+item.count,0)) + "/" + count(row.failed)) : null);
  return [visualKpis([
    {label:t("Completion rate","שיעור השלמה"),value:percent(row.completion_rate),detail:count(row.completed)+"/"+count(row.decided)+" "+t("completed or failed","הושלמו או נכשלו")},
    {label:t("Median duration","משך חציוני"),value:duration(row.median_elapsed_ms),detail:coverage(row.elapsed_records)},
    {label:t("Recorded tokens","טוקנים מתועדים"),value:count(row.total_tokens),detail:coverage(row.usage_records)},
    {label:t("Recorded cost","עלות מתועדת"),value:money(row.cost_usd),detail:coverage(row.cost_records)},
  ]), limitNote, el("div",{class:"intelligence-split"},outcomes,trend), issuePanel,
  panel(t("Measurement coverage","כיסוי המדידות"),
    details(t("Usage, retries and data source","שימוש, ניסיונות חוזרים ומקור הנתונים"),
      visualKpis([
        {label:t("Model calls","קריאות למודל"),value:count(row.model_calls),detail:coverage(row.model_call_records)},
        {label:t("Unconfirmed calls","קריאות ללא אישור תוצאה"),value:count(row.uncertain_calls),detail:coverage(row.uncertain_records)},
        {label:t("Retry dispatches","שליחות חוזרות לביצוע"),value:count(row.manual_retries)},
        {label:t("Completed after resume","הרצות שהושלמו אחרי חידוש"),value:row.resumed_runs == null ? "—" : count(row.completed_after_resume)+"/"+count(row.resumed_runs)},
      ]), paragraph(t(
        "Local project ledger. Time is the median among runs with recorded terminal duration. Token and USD totals sum the accounting values on reporting runs and may include estimates. Zero is a reported value; a dash means unavailable. The historical ledger does not identify the evidence lane for each run.",
        "יומן הפרויקט המקומי. משך הוא החציון בהרצות עם משך סופי מתועד. סך הטוקנים והעלות מבוסס על הערכים החשבונאיים שדווחו ועשוי לכלול הערכות. אפס הוא ערך מדווח וקו מפריד מציין מידע חסר. ביומן ההיסטורי לא תועד סוג הראיה לכל הרצה.")),
      paragraph(t(
        "This summary lacks verified outcome quality, verified strategy and model versions, cost per successful task, tool usage, human intervention and comparable production regressions.",
        "בסיכום חסרים ציוני איכות מאומתים, אסטרטגיה וגרסת מודל מאומתות, עלות למשימה מוצלחת, שימוש בכלים, התערבות אנושית ונתוני רגרסיה בני השוואה בשימוש אמיתי.")),
      paragraph(t("Sample limits","מגבלות דגימה")+" · "+ count(data.sample_limit)+" "+
        t("rows per source; latest","רשומות למקור. נדגמות עד")+ " "+count(data.conversation_thread_limit)+" "+
        t("conversation threads. Sampled threads","שיחות אחרונות. שיחות שנדגמו")+ " · "+count(data.threads_sampled))),
    row.requested_modes.length ? details(t("Requested conversation modes","מצבי שיחה שהתבקשו"),
      paragraph(t("These are requested modes. Automatic routing can execute a different strategy.",
        "אלה המצבים שהתבקשו. ניתוב אוטומטי עשוי להפעיל אסטרטגיה אחרת.")),
      visualTable({label:t("Requested mode counts","ספירה לפי מצב שהתבקש"),
        columns:[{key:"mode",label:t("Requested mode","מצב שהתבקש")},
          {key:"sampled",label:t("Sampled","נדגמו"),numeric:true},
          ...Object.entries(titles).map(([key,label])=>({key,label,numeric:true}))],
        rows:row.requested_modes.map(item=>({...item,mode:modeLabels[item.mode] || item.mode}))})) : null)];
}

function dailyPoints(rows) {
  const byDate = new Map(rows.map(row => [row.date,row]));
  const points = [];
  const start = Date.parse(rows[0].date), end = Date.parse(rows.at(-1).date);
  for (let day = start; day <= end && points.length <= 90; day += 86400000) {
    const date = new Date(day).toISOString().slice(0,10);
    points.push(byDate.get(date) || {date});
  }
  return points;
}

function diagnosticEvidence(project, signal) {
  const content = el("div",{class:"intelligence-stack"});
  const disclosure = details(t("Open terminal-run evidence","פתיחת ראיות מהרצות שהסתיימו"),content);
  const status = el("p",{class:"muted",role:"status"});
  const refresh = button(t("Reload observations","טעינה מחדש של התצפיות"),load,"secondary");
  const result = el("div",{class:"intelligence-stack"});
  content.append(status,result,refresh);
  const sources = {
    task:t("Task desk","שולחן המשימות"), conversation:t("Conversation","שיחה"), automation:t("Scheduled workflow","תהליך מתוזמן"),
  };
  const origins = {
    simulated:t("Simulated (Mock)","הדמיית Mock"), local_reported:t("Reported local model","מודל מקומי לפי דיווח"),
    external_reported:t("Reported external model","מודל חיצוני לפי דיווח"),
    deterministic:t("Deterministic activity","פעילות דטרמיניסטית"), unattributed:t("Evidence origin unknown","מקור ראיה לא ידוע"),
  };
  const signals = {
    ...failures(),
    frozen_tests_failed:t("Frozen tests failed","נכשלו בדיקות שהוגדרו מראש"),
    check_inventory_mismatch:t("Check inventory mismatch","מלאי הבדיקות אינו תואם"),
    tool_call_rejected:t("Tool call rejected","הקריאה לכלי נדחתה"), tool_unavailable:t("Tool unavailable","כלי לא זמין"),
    index_timeout:t("Index timeout","תם הזמן לעדכון האינדקס"), lexical_fallback:t("Keyword search fallback","גיבוי בחיפוש מילות מפתח"),
    interrupted:t("Interrupted","נקטע"), uncertain:t("Outcome uncertain","התוצאה אינה ודאית"),
    checks_failed:t("Checks failed","הבדיקות נכשלו"),
  };
  let loaded = false;
  disclosure.addEventListener("toggle",()=>{ if (disclosure.open && !loaded) load(); });
  async function load() {
    if (refresh.disabled || signal.aborted) return;
    refresh.disabled = true;
    result.replaceChildren();
    status.textContent = t("Loading terminal-run evidence…","ראיות ההרצות שהסתיימו בטעינה…");
    try {
      const packet = await api("projects/"+encodeURIComponent(project)+"/automations/lab-outcomes","GET",undefined,signal,{localErrors:true});
      if (signal.aborted) return;
      if (!Array.isArray(packet.rows)) throw new Error("Invalid observation window");
      loaded = true;
      status.textContent = packet.rows.length ?
        count(packet.rows.length)+" "+t("terminal observations","תצפיות מהרצות שהסתיימו") :
        t("There are no terminal observations for this project.","אין בפרויקט תצפיות מהרצות שהסתיימו.");
      if (!packet.rows.length) return;
      const rows = Object.entries(sources).flatMap(([key,label]) => {
        const grouped = packet.rows.filter(row => row.source === key);
        return grouped.length ? [{source:label, ...Object.fromEntries(Object.keys(origins).map(origin =>
          [origin,grouped.filter(row=>row.provenance===origin).length]))}] : [];
      });
      const recordedSignals = new Map();
      for (const row of packet.rows) for (const code of row.signals) {
        recordedSignals.set(code,(recordedSignals.get(code)||0)+1);
      }
      result.replaceChildren(visualTable({
        label:t("Evidence origins by source","מקור הראיה לפי סוג הרצה"),
        columns:[{key:"source",label:t("Source","מקור")},
          ...Object.entries(origins).map(([key,label])=>({key,label,numeric:true}))],rows,
      }), ...recordedSignals.size ? [
        el("h3",{},t("Recorded diagnostic signals","אותות אבחון מתועדים")),
        visualBars({label:t("Observations containing each signal","תצפיות שתיעדו כל אות"),
          max:packet.rows.length,items:[...recordedSignals].sort((a,b)=>b[1]-a[1]).map(([code,value])=>
            ({label:signals[code] || code,value,display:count(value)+"/"+count(packet.rows.length)}))}),
      ] : []);
    } catch {
      if (!signal.aborted) status.textContent=t("Terminal-run evidence is unavailable.","הראיות מהרצות שהסתיימו אינן זמינות.");
    } finally {
      if (!signal.aborted) refresh.disabled = false;
    }
  }
  return panel(t("Diagnostic evidence","ראיות אבחון"),
    paragraph(t("The lab handoff samples up to eight recent terminal tasks, conversations and scheduled runs. Its own sample is independent of the filters above. One observation can contain several signals.",
      "המעבדה דוגמת עד שמונה הרצות אחרונות שהסתיימו משולחן המשימות, משיחות ומתזמונים. זה מדגם נפרד מהסינון שלמעלה. כל תצפית יכולה לכלול כמה אותות.")),disclosure);
}

function overview(root, {project, session, navigate, saved, revoke}) {
  const hosted = session.mode === "control", permitted = !hosted && session.features?.project_insights;
  const output = el("div",{class:"intelligence-stack"});
  if (!permitted) {
    root.append(panel(t("Operational evidence","ראיות תפעוליות"),
      paragraph(t("This installation does not provide local project run summaries. Open the authorized shared views for worker and learning evidence.",
        "בסביבה הזו אין סיכום מקומי של הרצות פרויקט. אפשר לפתוח את מסכי Relay המשותפת לראיות על מחשבים ולמידה.")),
      navigate("cluster",t("Open compute and learning","פתיחת מחשוב ולמידה")),
      navigate("clusterPeer",t("Open shared Relay","פתיחת Relay משותפת"))));
    return () => {};
  }
  const diagnostics = new AbortController();
  const source = el("select",{"aria-label":t("Run source","מקור הרצות"),onchange:() => { saved.source = source.value; draw(); }},
    el("option",{value:"conversation_runs"},t("Conversation runs","הרצות בשיחות")),
    el("option",{value:"tasks"},t("Task desk runs","הרצות משולחן המשימות")));
  const days = el("select",{"aria-label":t("Period","תקופה"),onchange:() => { saved.days = days.value; load(); }},
    [7,30,90].map(value=>el("option",{value,selected:value===30},value+" "+t("days","ימים"))));
  const refresh = button(t("Refresh","רענון"),load,"secondary");
  const status = el("p",{role:"status",class:"intelligence-status"});
  source.value = saved.source ?? "conversation_runs";
  days.value = saved.days ?? "30";
  let request, recent = saved.receipt?.days === days.value ? saved.receipt.data : null;
  let showing, freshness = recent ? "cached" : "initial";
  function draw() {
    if (!recent) return;
    const sampled = recent[source.value].sampled;
    const message = freshness === "cached"
      ? t("Refreshing · showing previous evidence","מתעדכן · מוצגות הראיות הקודמות")
      : freshness === "failed" ? t("Refresh failed · showing previous evidence","העדכון נכשל · מוצגות הראיות הקודמות")
      : t("Local project ledger","יומן פרויקט מקומי");
    status.textContent = message+" · "+count(sampled)+" "+t("run records","רשומות הרצה");
    const key = JSON.stringify([days.value,source.value,recent[source.value],recent.more_threads]);
    if (key !== showing) {
      showing = key;
      output.replaceChildren(...[sourceBody(recent, source.value)].flat().filter(Boolean));
    }
  }
  async function load() {
    request?.abort();
    const controller = new AbortController();
    request = controller;
    const period = days.value;
    recent = saved.receipt?.days === period ? saved.receipt.data : null;
    freshness = recent ? "cached" : "initial";
    if (recent) draw();
    else {
      showing = null;
      output.replaceChildren();
      status.textContent = t("Loading project evidence…","ראיות הפרויקט בטעינה…");
    }
    refresh.disabled = true;
    try {
      const data = await api("projects/"+encodeURIComponent(project)+"/insights?days="+days.value,
        "GET",undefined,controller.signal,{localErrors:true});
      if (!controller.signal.aborted) {
        saved.receipt = {days:period,data};
        recent = data;
        freshness = "current";
        draw();
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      if ([401,403,404].includes(error.status)) {
        delete saved.receipt;
        if ([401,403].includes(error.status)) revoke();
        recent = null;
        showing = null;
        output.replaceChildren();
      }
      if (recent) { freshness = "failed"; draw(); }
      else status.textContent = error.status === 403 ?
        t("You do not have access to this evidence.","אין לך הרשאה לראיות האלה.") :
        t("Could not load project evidence. Check the connection and refresh.","טעינת ראיות הפרויקט נכשלה. יש לבדוק את החיבור ולרענן.");
    } finally {
      if (!controller.signal.aborted) refresh.disabled = false;
    }
  }
  root.append(...[el("section",{class:"intelligence-controls", "aria-label":t("Evidence filters","סינון ראיות")},
    el("div",{class:"intelligence-filters"},
      field(t("Run source","מקור הרצות"),source),field(t("Period","תקופה"),days),refresh),status),output,
    session.role === "admin" ? diagnosticEvidence(project,diagnostics.signal) : null].filter(Boolean));
  load();
  return () => { request?.abort(); diagnostics.abort(); };
}

function decision(root, navigate, saved) {
  const topics = [
    [t("Agents, models and versions","סוכנים, מודלים וגרסאות"),
      t("Replay one frozen cohort with the same grader, tools, time cap and spend cap. Compare pass rates, regressions and cost.",
        "הריצו את אותה קבוצת משימות עם אותו בודק, אותם כלים ואותן מגבלות זמן ועלות. השוו שיעורי מעבר, רגרסיות ועלות."),
      "laboratory",t("Review lab evidence","בדיקת ראיות מהמעבדה")],
    [t("Learning and verification","למידה ואימות"),
      t("Trace the candidate from a controlled trial to active policy. Then compare verified outcomes in ordinary project work before attributing a benefit.",
        "עקבו אחר המועמד מהניסוי המבוקר ועד הפעלת המדיניות. כדי לייחס שיפור, השוו גם תוצאות מאומתות בעבודה שוטפת."),
      "cluster",t("Review learning and policies","בדיקת למידה ומדיניות")],
    [t("Hardware and fallback","חומרה וגיבוי"),
      t("Identify the constraint on a real workload and replay it at matched quality. Use measured throughput and your operating estimates in the simulators.",
        "זהו את המגבלה בעומס עבודה אמיתי ושחזרו אותו באיכות דומה. הזינו לסימולטורים תפוקה שנמדדה והערכות תפעול."),
      "cluster",t("Review worker evidence","בדיקת ראיות מהמחשבים")],
  ];
  root.append(el("div",{class:"intelligence-stack"},
    panel(t("Decision checks","בדיקות לפני החלטה"),
      el("div",{class:"intelligence-topic-list"},topics.map(([name,why,page,cta])=>el("article",{},
        el("h3",{},name),paragraph(why),navigate(page,cta))))),
    comparisonPanel(t,saved)));
}

export function intelligencePage(view, {session, project, titles, choose, saved, subview, setSubview}) {
  view.classList.add("intelligence");
  const tabs = el("div",{class:"intelligence-tabs",role:"group","aria-label":t("Intelligence views","תצוגות מרכז הבקרה")});
  const body = el("div",{class:"intelligence-stack",id:"intelligence-view"});
  const navigate = (key,label) => titles[key] ? button(label,()=>choose(key),"secondary") : null;
  const sources = el("div",{class:"intelligence-links"},
    navigate("laboratory",t("Laboratory","מעבדה")),
    navigate("cluster",t("Compute and learning","מחשוב ולמידה")),
    navigate("clusterPeer",t("Shared Relay","Relay משותפת")));
  view.append(el("header",{class:"intelligence-header"},
    el("div",{},el("p",{class:"intelligence-project"},t("Project","פרויקט")," · ",el("bdi",{},project)),
      el("p",{},t("Review execution, investigate evidence and test the economics of your next decision.",
        "סקירת ביצועים, חקירת ראיות ובדיקת הכדאיות של ההחלטה הבאה."))),sources),tabs,body);
  let dispose;
  const sections = [
    [t("Overview","סקירה"),()=>overview(body,{project,session,navigate,saved:(saved.overview ??= {}), revoke:() => {
      delete saved.comparison;
      delete saved.simulators;
    }})],
    [t("Decision center","מרכז החלטות"),()=>decision(body,navigate,(saved.comparison ??= {}))],
    [t("Simulators","סימולטורים"),()=>{ mountDecisionSimulators(body,{saved:(saved.simulators ??= {})}); }],
  ];
  const keys = ["overview","decision","simulators"];
  const buttons = sections.map(([label],index)=>button(label,()=>{
    show(index);
    setSubview(keys[index]);
  },"secondary"));
  for (const tab of buttons) tab.setAttribute("aria-controls",body.id);
  function show(index) {
    if (buttons[index].getAttribute("aria-pressed")==="true") return;
    dispose?.();
    dispose = null;
    body.replaceChildren();
    buttons.forEach((tab,i)=>tab.setAttribute("aria-pressed",String(i===index)));
    dispose = sections[index][1]();
  }
  tabs.append(...buttons);
  const select = value => show(Math.max(0,keys.indexOf(value ?? saved.subview)));
  select(subview);
  return {select, dispose:() => { if (typeof dispose === "function") dispose(); }};
}

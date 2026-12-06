import { t } from "./app.js";
import { el } from "./dom.js";
import { visualFlow, visualKpis, visualTable } from "./visualization.js";

const format = (value, options) => new Intl.NumberFormat(document.documentElement.lang, options).format(value);
const countPair = (passed, scored) => Number.isSafeInteger(passed) && Number.isSafeInteger(scored)
  && passed >= 0 && scored > 0 && passed <= scored;
const percent = (passed, scored) => format(passed / scored, {style:"percent",maximumFractionDigits:1});
const terminal = new Set(["succeeded", "failed", "cancelled"]);
export const reportedVram = value => value === 0 ? t("None reported","לא דווח")
  : Number.isFinite(value) && value > 0 ? format(value) + " MiB" : "—";

export function pairedRate(passed, paired) {
  return countPair(passed, paired) ? passed / paired : null;
}

export function learningLifecycle(row, champion, policies) {
  const receipts = Array.isArray(policies) ? policies.filter(policy => policy.experiment === row.id) : null;
  const active = receipts?.find(policy => policy.state === "active");
  const approved = active || receipts?.find(policy => policy.approved_at);
  const evaluated = Object.values(row.metrics ?? {}).some(metric =>
    pairedRate(metric.baseline_passed, metric.paired) !== null &&
    pairedRate(metric.candidate_passed, metric.paired) !== null);
  const selected = champion?.experiment_id === row.id;
  const capability = row.evaluation?.capability_status;
  const selectionHistory = row.state === "promoted" || row.state === "rolled_back";
  const pending = t("Pending","ממתין");
  const none = t("No record","אין תיעוד");
  const unavailable = t("Unavailable","לא זמין");
  const steps = [
    {label:t("Hypothesis","השערה"), status:row.hypothesis ? t("Recorded","תועדה") : none},
    {label:t("Experiment","ניסוי"),
      status:row.state === "running" ? t("In progress","בביצוע")
        : row.state === "failed" ? t("Failed","נכשל") : t("Closed","הסתיים")},
    {label:t("Independent evaluation","הערכה נפרדת"), status:evaluated ? capability === "repeatable_synthetic"
        ? t("Repeated on synthetic cohorts","שוחזרה בקבוצות סינתטיות")
        : t("Synthetic results recorded","תועדו תוצאות סינתטיות") : t("No paired result","אין תוצאה מזווגת")},
    {label:t("Research champion","בחירה למחקר"), status:selected ? t("Current research selection","הבחירה הנוכחית למחקר")
        : selectionHistory ? t("Previously selected","נבחר בעבר")
        : row.state === "reviewable" ? t("Ready for review","ממתין לבדיקה") : none},
    {label:t("Runtime proposal","הצעה לשימוש שוטף"), status:receipts ? receipts.length ? t("Recorded","תועדה") : none : unavailable},
    {label:t("Approval","אישור"), status:approved ? t("Approved by operator","אושרה בידי מפעיל")
        : !receipts ? unavailable : receipts.some(policy => policy.state === "pending") ? pending : none},
    {label:t("Active policy","מדיניות פעילה"), status:active ? t("Active within approved scope","פעילה בהיקף שאושר") : receipts ? none : unavailable},
    {label:t("Verified runtime effect","תועלת מאומתת בשימוש שוטף"), detail:t("Needs matched outcomes from ordinary tasks","נדרשות תוצאות בנות השוואה ממשימות שוטפות")},
  ];
  return el("div", {class:"stack", "data-learning-lifecycle":row.id},
    el("h4", {}, t("Experiment to runtime","מניסוי לשימוש שוטף")),
    visualFlow({label:t("Experiment to runtime","מניסוי לשימוש שוטף"), steps}));
}

function workerSummary(workers, tasks) {
  const counters = new Map(workers.map(worker => [worker.id, {succeeded:0, terminal:0, learning:0}]));
  for (const task of tasks) {
    const counts = counters.get(task.worker_id);
    if (!counts) continue;
    if (task.status === "succeeded") {
      counts.succeeded++;
      if (task.kind === "learning") counts.learning++;
    }
    if (terminal.has(task.status)) counts.terminal++;
  }
  return counters;
}

function taskSampleDescription(scope) {
  return scope === "all"
    ? t("Cluster-wide task counts use the latest 60 task records returned by the coordinator, grouped by the worker on each record.",
      "ספירת המשימות באשכול מבוססת על 60 הרשומות האחרונות שהמתאם מחזיר, לפי המחשב בכל רשומה.")
    : t("Project task counts use this project's records within the coordinator's latest 60 cluster-wide tasks.",
      "ספירת הפרויקט מבוססת על הרשומות שלו מתוך 60 המשימות האחרונות שהמתאם מחזיר לכל האשכול.");
}

export function workerComparison(workers, tasks, scope, connection) {
  if (!workers.length) return null;
  const counts = workerSummary(workers, tasks);
  const online = workers.filter(worker => worker.available && worker.active !== false).length;
  return el("section", {class:"panel stack", "data-compute-comparison":""},
    el("h2", {}, t("Compare computers","השוואת מחשבים")),
    visualKpis([
      {label:t("Online","מחוברים"), value:format(online) + " / " + format(workers.length),
        detail:t("Coordinator heartbeat in the selected worker scope","אותות החיים למתאם בהיקף המחשבים שנבחר")},
      {label:t("Completed in task sample","הושלמו במדגם המשימות"), value:format(tasks.filter(task => task.status === "succeeded").length),
        detail:t(`From ${format(tasks.length)} task records`, `מתוך ${format(tasks.length)} רשומות משימה`)},
    ]),
    visualTable({
      label:t("Worker capacity and recorded outcomes","קיבולת מחשבים ותוצאות מתועדות"),
      columns:[
        {label:t("Computer","מחשב"), key:"computer"},
        {label:t("Connection","חיבור"), key:"connection"},
        {label:t("RAM (MiB)","זיכרון RAM (MiB)"), key:"ram", numeric:true},
        {label:t("VRAM","זיכרון VRAM"), key:"vram", numeric:true, display:reportedVram},
        {label:t("Online CPU load (%)","עומס מעבד במחשב מחובר (%)"), key:"load", numeric:true},
        {label:t("Active leases (all projects)","הקצאות פעילות (כל הפרויקטים)"), key:"active", numeric:true},
        {label:t("Parallel limit","מגבלת מקביליות"), key:"limit", numeric:true},
        {label:t("Model inventory","מלאי מודלים"), key:"models"},
        {label:t("Completed","הושלמו"), key:"succeeded", numeric:true},
        {label:t("Recorded terminal tasks","משימות סופיות מתועדות"), key:"terminal", numeric:true},
        {label:t("Completed learning batches","קבוצות למידה שהושלמו"), key:"learning", numeric:true},
      ],
      rows:workers.map(worker => ({
        computer:worker.id, connection:connection(worker), ram:worker.hardware?.ram_mib, vram:worker.hardware?.vram_mib,
        load:worker.available ? worker.hardware?.load_percent : undefined,
        active:worker.active_leases, limit:worker.max_parallel,
        models:worker.models?.map(model => model.name).filter(Boolean).join(" · ") || undefined,
        ...counts.get(worker.id),
      })),
    }),
    el("p", {class:"muted"}, taskSampleDescription(scope)),
    el("p", {class:"muted"}, t("Active leases apply to the whole worker. Hardware and model inventory come from its last heartbeat. CPU load is the one-minute load average divided by CPU cores.",
      "הקצאות פעילות מתייחסות לכל פעילות המחשב. החומרה ומלאי המודלים מגיעים מאות החיים האחרון. עומס המעבד הוא ממוצע העומס בדקה האחרונה חלקי מספר הליבות.")));
}

export function workerEvaluationComparison(evaluations) {
  const runs = evaluations.filter(row => row.body?.evidence === "local_model" && row.body.node && row.body.model);
  if (!runs.length) return el("p", {class:"muted"}, t("No reviewed performance receipts tied to a worker and model in this project.",
    "בפרויקט הזה אין קבלות ביצועים שנבדקו ושויכו למחשב ולמודל."));
  return el("section", {class:"stack"},
    el("h3", {}, t("Performance receipts by computer and model","קבלות ביצועים לפי מחשב ומודל")),
    visualTable({
      label:t("Published local evaluation runs","הרצות הערכה מקומיות שפורסמו"),
      columns:[
        {label:t("Computer","מחשב"), key:"computer"},
        {label:t("Model","מודל"), key:"model"},
        {label:t("Mode","מצב"), key:"mode"},
        {label:t("Run / revision","הרצה / גרסה"), key:"revision"},
        {label:t("Passed / scored","עברו / קיבלו ציון"), key:"score"},
        {label:t("Sample","מדגם"), key:"sample", numeric:true},
        {label:t("Run tokens","טוקנים בהרצה"), key:"tokens", numeric:true},
        {label:t("Wall time (ms)","זמן כולל (מ״ש)"), key:"duration", numeric:true},
      ],
      rows:runs.map(({id, body, summary}) => ({
        computer:body.node, model:body.model, mode:body.mode, revision:id?.slice(0, 12) + " / " + body.revision?.slice(0, 12),
        score:countPair(summary?.passed, summary?.scored)
          ? format(summary.passed) + " / " + format(summary.scored) + " · " + percent(summary.passed, summary.scored)
          : summary?.scored === 0 ? t("0 scored","0 קיבלו ציון") : undefined,
        sample:summary?.sample, tokens:body.tokens, duration:body.wall_ms,
      })),
    }),
    el("p", {class:"muted"}, t("One row per published local evaluation. Read the receipt's cohort, budget and evaluator before comparing runs.",
      "כל שורה היא הערכה מקומית שפורסמה. לפני השוואה בדקו את קבוצת המבחנים, התקציב והמעריך בקבלה.")));
}

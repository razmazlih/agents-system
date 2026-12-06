import { el, field, panel } from "./dom.js";
import { visualTable } from "./visualization.js";

export const comparisonFileLimit = 128 * 1024;
const requiredText = value => typeof value === "string" && value.trim().length > 0 && value.length <= 160 &&
  !/[\p{Cc}\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/u.test(value);
const finite = (value, max = 1e9) => typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= max;
const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
const strings = (value, min, max) => Array.isArray(value) && value.length >= min && value.length <= max &&
  value.every(requiredText) && new Set(value).size === value.length;
const optional = (value, predicate) => value === undefined || value === null || predicate(value);
const metrics = ["seconds", "tokens", "costUSD"];
const costBases = ["metered","verified_incremental"];

function shape(value, fields) {
  return object(value) && Object.keys(value).every(key => fields.includes(key));
}

/** Parse an operator-supplied cohort. One result per arm and task is required for comparison. */
export function recordedComparison(input, qualityFloor = 0.8) {
  if (!shape(input, ["version","evidence","reference","protocol","grader","tools","taskIds","arms","costBasis"]) ||
      input.version !== 1 || !["recorded","fixture","synthetic","mock","estimate"].includes(input.evidence) ||
      ![input.reference,input.protocol,input.grader].every(requiredText) ||
      !optional(input.costBasis, value => costBases.includes(value)) ||
      !strings(input.tools, 0, 20) || !strings(input.taskIds, 1, 256) ||
      !Array.isArray(input.arms) || input.arms.length < 2 || input.arms.length > 8 || !finite(qualityFloor, 1)) {
    return {error:"schema"};
  }
  const cases = new Set(input.taskIds), names = new Set(), summaries = [], matched = [];
  for (const arm of input.arms) {
    if (!shape(arm, ["name","systemVersion","modelVersion","strategy","budget","results"]) ||
        ![arm.name,arm.systemVersion,arm.modelVersion,arm.strategy].every(requiredText) || names.has(arm.name) ||
        !shape(arm.budget, metrics) || !metrics.every(key => optional(arm.budget[key], finite)) ||
        !Array.isArray(arm.results) || arm.results.length > cases.size) return {error:"schema"};
    names.add(arm.name);
    const seen = new Map(), records = {seconds:0,tokens:0,costUSD:0}, sums = {...records};
    let passed = 0, scored = 0;
    for (const result of arm.results) {
      if (!shape(result, ["taskId","status",...metrics]) || !cases.has(result.taskId) || seen.has(result.taskId) ||
          !["pass","fail","interrupted","blocked"].includes(result.status) ||
          !metrics.every(key => optional(result[key], value => finite(value) && (key !== "tokens" || Number.isInteger(value))))) {
        return {error:"schema"};
      }
      seen.set(result.taskId, result.status);
      if (result.status === "pass") passed++;
      if (["pass","fail"].includes(result.status)) scored++;
      for (const key of metrics) {
        if (result[key] != null) {
          records[key]++;
          sums[key] += result[key];
        }
      }
    }
    matched.push(seen);
    summaries.push({
      name:arm.name, systemVersion:arm.systemVersion, modelVersion:arm.modelVersion, strategy:arm.strategy,
      budget:arm.budget, passed, scored, failed:scored-passed, unavailable:cases.size-scored,
      quality:scored ? passed/scored : null, records,
      seconds:records.seconds ? sums.seconds/records.seconds : null,
      tokens:records.tokens ? sums.tokens : null,
      costUSD:records.costUSD ? sums.costUSD : null,
      costPerSuccess:passed && records.costUSD === cases.size ? sums.costUSD/passed : null,
    });
  }
  const budgets = summaries.map(arm => arm.budget);
  const differingBudget = metrics.some(key => new Set(budgets.map(b => b[key]).filter(value => value != null)).size > 1);
  const exceeded = input.arms.some(arm => arm.results.some(result =>
    metrics.some(key => result[key] != null && arm.budget[key] != null && result[key] > arm.budget[key])));

  const documentedBudget = budgets.every(b => b.seconds > 0 && b.tokens > 0 && b.costUSD != null);
  const budget = differingBudget ? "unequal" : documentedBudget ? "equal" : "unknown";
  const paired = summaries.every(arm => arm.scored === cases.size);
  const eligible = input.evidence === "recorded" && paired && budget === "equal" && !exceeded;
  const qualified = summaries.filter(arm => arm.quality >= qualityFloor && arm.quality != null);
  const costComparable = eligible && costBases.includes(input.costBasis) && qualified.length > 0 && qualified.every(arm => arm.records.costUSD === cases.size);
  const lowest = costComparable ? Math.min(...qualified.map(arm => arm.costUSD)) : null;
  const cheapest = costComparable ? qualified.filter(arm =>
    arm.costUSD - lowest <= 8 * Number.EPSILON * Math.max(1, arm.costUSD)).map(arm => arm.name) : [];
  const reference = matched[0];
  summaries.forEach((arm, index) => {
    const scoredPairs = [...matched[index]].filter(([id, status]) =>
      ["pass","fail"].includes(status) && ["pass","fail"].includes(reference.get(id)));
    arm.gains = scoredPairs.filter(([id,status]) => status === "pass" && reference.get(id) === "fail").length;
    arm.regressions = scoredPairs.filter(([id,status]) => status === "fail" && reference.get(id) === "pass").length;
    arm.paired = scoredPairs.length;
  });
  return {summaries, budget, exceeded, paired, cheapest, eligible, evidence:input.evidence, sample:cases.size};
}

export function comparisonPanel(t, saved = {}) {
  const status = el("p", {role:"status", class:"muted"});
  const result = el("div", {class:"intelligence-stack"});
  const file = el("input", {type:"file", accept:".json,application/json"});
  const quality = el("input", {type:"number", min:0, max:100, value:80, step:"any", inputmode:"decimal"});
  const count = value => typeof value === "number" ? new Intl.NumberFormat(document.documentElement.lang,
    {maximumSignificantDigits:6}).format(value) : "—";
  const percent = value => value == null ? "—" : count(value*100) + "%";
  quality.value = saved.quality ?? "80";
  let current = saved.current ?? null;
  let revision = 0;
  const evidenceTypes = {
    recorded: t("Recorded · operator import", "מדידה מתועדת · ייבוא מפעיל"),
    fixture: t("Fixture", "נתוני בדיקה"),
    synthetic: t("Synthetic", "נתונים סינתטיים"),
    mock: t("Mock", "הדמיית Mock"),
    estimate: t("Estimate", "הערכה"),
  };
  const clear = el("button",{type:"button",class:"secondary",onclick:() => {
    ++revision; current = null; delete saved.current; delete saved.sort; file.value = ""; draw();
  }},t("Clear comparison","ניקוי ההשוואה"));
  function draw() {
    saved.quality = quality.value;
    clear.disabled = !current && !file.value;
    result.replaceChildren();
    if (!current) { status.textContent = ""; return; }
    if (quality.value === "" || !quality.validity.valid) {
      status.textContent = t("Enter a quality threshold from 0 to 100.", "יש להזין סף איכות בין 0 ל־100.");
      return;
    }
    const comparison = recordedComparison(current, quality.valueAsNumber / 100);
    if (comparison.error) {
      status.textContent = t("Invalid comparison file. Check the documented schema and unique task IDs.", "קובץ ההשוואה אינו תקין. יש לבדוק את הסכמה ואת מזהי המשימות.");
      return;
    }
    const {summaries, budget, exceeded, paired, cheapest, eligible, evidence, sample} = comparison;
    status.textContent = evidenceTypes[evidence];
    const budgetLabel = {
      equal: t("Equal documented limits", "מגבלות תקציב מתועדות זהות"),
      unequal: t("Different limits across alternatives", "מגבלות שונות בין החלופות"),
      unknown: t("Budget equivalence unverified", "שוויון התקציב טרם אומת"),
    }[budget];
    const columns = [
      {key:"name", label:t("Alternative","חלופה")},
      {key:"strategy", label:t("Strategy","אסטרטגיה")},
      {key:"quality", label:t("Pass rate","שיעור מעבר"), numeric:true, display:(value,row) => percent(value) + " · " + row.passed + "/" + row.scored},
      {key:"failed", label:t("Failed","נכשלו"), numeric:true},
      {key:"unavailable", label:t("Unscored / missing","חסרים או ללא ציון"), numeric:true},
      {key:"seconds", label:t("Mean seconds","ממוצע שניות"), numeric:true, display:(value,row) => count(value) + " · " + row.records.seconds + "/" + sample},
      {key:"tokens", label:t("Total tokens","סך הטוקנים"), numeric:true, display:(value,row) => count(value) + " · " + row.records.tokens + "/" + sample},
      {key:"costUSD", label:t("Total USD","סך עלות בדולר"), numeric:true, display:(value,row) => count(value) + " · " + row.records.costUSD + "/" + sample},
      {key:"costPerSuccess", label:t("USD per pass","עלות בדולר למעבר"), numeric:true, display:count},
    ];
    result.append(el("p", {class:"intelligence-callout"},
      budgetLabel, " · ", count(sample), " ", t("tasks per alternative", "משימות לכל חלופה"), ". ",
      paired ? t("Every task has a pass or fail in each alternative.", "לכל משימה יש תוצאת מעבר או כישלון בכל חלופה.") :
        t("Complete paired outcomes are required for a cost comparison.", "להשוואת עלות נדרשת תוצאה לכל משימה בכל חלופה.")),
    exceeded ? el("p",{class:"intelligence-callout"},t("A recorded measurement exceeds its declared limit. Verify the protocol before drawing a cost conclusion.",
      "מדידה מתועדת חרגה מהמגבלה שהוצהרה. יש לבדוק את הפרוטוקול לפני מסקנה לגבי העלות.")) : null,
    cheapest.length ? el("p", {class:"intelligence-callout"},
      t("Lowest measured cost at this quality threshold", "העלות הנמדדת הנמוכה ביותר בסף האיכות שנבחר"),
      " · ", el("bdi", {}, cheapest.join(" · "))) :
      el("p", {class:"muted"}, eligible && !costBases.includes(current.costBasis) ?
        t("A cost recommendation requires a shared documented basis for the dollar amounts.",
          "להמלצת עלות נדרש בסיס מדידה משותף ומתועד לסכומים בדולר.") : eligible ?
        t("No alternative meets the threshold with complete comparable cost evidence for every qualifying alternative.",
          "אין הכרעת עלות בסף זה. נדרשות מדידות עלות מלאות לכל חלופה שעומדת בסף.") :
        t("A cost recommendation requires recorded outcomes for the same tasks within equal documented limits.",
          "להמלצת עלות נדרשות תוצאות מתועדות על אותן משימות במסגרת מגבלות תקציב זהות ומתועדות.")),
    sample < 20 ? el("p",{class:"muted"},t("Small cohort. Repeat on new tasks before generalizing.",
      "המדגם קטן. יש לחזור על ההשוואה במשימות חדשות לפני הכללה.")) : null,
    visualTable({label:t("Imported alternatives","חלופות מיובאות"),columns,rows:summaries,sortState:(saved.sort ??= {})}),
    el("details",{class:"visual-details"},el("summary",{},t("Protocol, versions and tasks","פרוטוקול, גרסאות ומשימות")),
      el("dl",{class:"facts"},[
        [t("Reference","אסמכתה"),current.reference], [t("Protocol","פרוטוקול"),current.protocol],
        [t("Grader","בודק"),current.grader], [t("Available tools","כלים זמינים"),current.tools.join(", ") || "—"],
        [t("Cost basis","בסיס מדידת העלות"), current.costBasis === "metered" ? t("Metered billing","חיוב שנמדד") :
          current.costBasis === "verified_incremental" ? t("Verified incremental spend","הוצאה שולית שאומתה") : "—"],
        [t("Task identifiers","מזהי משימות"),current.taskIds.join(", ")],
      ].map(([key,value]) => [el("dt",{},key),el("dd",{},el("bdi",{},value))])),
      visualTable({label:t("Conditions and changes vs first alternative","תנאים ושינויים לעומת החלופה הראשונה"),
        columns:[
          {key:"name",label:t("Alternative","חלופה")},{key:"systemVersion",label:t("System version","גרסת מערכת")},
          {key:"modelVersion",label:t("Model version","גרסת מודל")},{key:"limits",label:t("Limits (seconds / tokens / USD)","מגבלות (שניות / טוקנים / דולר)")},
          ...[["paired",t("Paired","זוגות")],["gains",t("Gains","שיפורים")],["regressions",t("Regressions","נסיגות")]]
            .map(([key,label]) => ({key,label,numeric:true})),
        ],rows:summaries.map(row => ({...row,limits:metrics.map(key => count(row.budget[key])).join(" / ")}))})));
  }
  file.addEventListener("change", async () => {
    const requested = ++revision, selected = file.files[0];
    current = null;
    delete saved.current;
    delete saved.sort;
    clear.disabled = !selected;
    result.replaceChildren();
    if (!selected) { status.textContent = ""; return; }
    if (selected.size > comparisonFileLimit) {
      status.textContent = t("File is larger than 128 KB.", "הקובץ גדול מ־128KB.");
      return;
    }
    status.textContent = t("Reading comparison…","ההשוואה בטעינה…");
    try {
      const parsed = JSON.parse(await selected.text());
      if (requested !== revision || !file.isConnected) return;
      if (recordedComparison(parsed).error) {
        status.textContent = t("Invalid comparison file. Check the documented schema and unique task IDs.", "קובץ ההשוואה אינו תקין. יש לבדוק את הסכמה ואת מזהי המשימות.");
        return;
      }
      saved.current = current = parsed;
      draw();
    } catch {
      if (requested === revision && file.isConnected) status.textContent = t("Could not read the comparison JSON.", "לא ניתן לקרוא את קובץ ההשוואה.");
    }
  });
  quality.addEventListener("input", draw);
  draw();
  return panel(t("Compare external systems", "השוואה למערכות חיצוניות"),
    el("p",{class:"muted"},t("Import a documented comparison with Relay, Codex, a direct model or another system. The file stays in memory for this project until cleared or signed out.",
      "אפשר לייבא השוואה מתועדת של Relay, ‏Codex, מודל ישיר או מערכת אחרת. הקובץ נשאר בזיכרון של הפרויקט עד לניקוי או ליציאה.")),
    el("div",{class:"intelligence-filters"},field(t("Comparison JSON","קובץ השוואה JSON"),file),
      field(t("Minimum pass rate (%)","שיעור מעבר מינימלי (%)"),quality),clear),
    el("details",{class:"visual-details"},el("summary",{},t("Import format","פורמט הייבוא")),
      el("p",{},t("Version 1 accepts 2–8 alternatives and up to 256 unique task IDs. Use one protocol, grader and tool set for all arms. Use null for unknown measurements and limits.",
        "גרסה 1 כוללת 2–8 חלופות ועד 256 מזהי משימות ייחודיים. יש להשתמש באותו פרוטוקול, בודק וכלים לכל החלופות. ערך null מציין מדידה או מגבלה חסרה.")),
      el("p",{},t("Set evidence to recorded, fixture, synthetic, mock or estimate. Status is pass, fail, interrupted or blocked. Budgets and results use seconds, tokens and costUSD.",
        "מקור הראיה הוא recorded, fixture, synthetic, mock או estimate. סטטוס הוא pass, fail, interrupted או blocked. מדידות ומגבלות משתמשות בשדות seconds, tokens ו־costUSD.")),
      el("p",{},t("For a cost recommendation, document a shared costBasis of metered or verified_incremental.",
        "להמלצת עלות יש לתעד בסיס מדידה אחיד בשדה costBasis עם הערך metered או verified_incremental.")),
      el("code",{class:"break",dir:"ltr"},"{version, evidence, reference, protocol, grader, costBasis, tools: [], taskIds: [], arms: [{name, systemVersion, modelVersion, strategy, budget: {seconds, tokens, costUSD}, results: [{taskId, status, seconds, tokens, costUSD}]}]}")),
    status,result);
}

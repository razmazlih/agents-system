import { api, t } from "./app.js";
import { button, el, facts, field, panel } from "./dom.js";
import { visualBars, visualTable } from "./visualization.js";

const score = metric => metric.scored ? metric.passed + "/" + metric.scored : "—";
const assignmentScore = metric => metric.assigned ? metric.passed + "/" + metric.assigned : "—";
const timestamp = value => new Date(value).toLocaleString(document.documentElement.lang);
const profiles = {
  quick:["Quick","מהירה"], standard:["Standard","רגילה"], deep:["Deep","מעמיקה"], release:["Release","גרסת שחרור"], pr:["Pull request","בקשת מיזוג"],
};
const outcomes = {
  finished:["Finished","הסתיימה"], paused:["Paused","מושהית"], interrupted:["Interrupted","נקטעה"], running:["Running","בביצוע"],
  identity_changed:["Model identity changed","זהות המודל השתנתה"], fail:["Failed","נכשלה"], blocked:["Blocked","חסומה"],
  error:["Error","שגיאה"], budget:["Budget exhausted","התקציב אזל"], timeout:["Timed out","הזמן אזל"], undecidable:["Undecidable","ללא הכרעה"],
};
const metrics = {
  reasoning:["Reasoning","חשיבה"], research:["Research","מחקר"], software:["Software","תוכנה"],
  tools:["Tools and automation","כלים ואוטומציה"], memory_agents:["Memory and agents","זיכרון וסוכנים"],
  safety_recovery_improvement:["Safety and recovery","בטיחות והתאוששות"],
  easy:["Easy","קל"], medium:["Medium","בינוני"], hard:["Hard","קשה"],
  artifact:["Executable artifacts","תוצרים להפעלה"], structured:["Structured answers","תשובות מובנות"],
};
const blockers = {
  artifact_sandbox_required:["OCI sandbox required","נדרשת סביבת OCI"], artifact_sandbox_unavailable:["OCI sandbox unavailable","סביבת OCI אינה זמינה"],
  endpoint_unavailable:["Model endpoint unavailable","חיבור למודל אינו זמין"], model_missing:["Model missing","המודל אינו מותקן"],
  identity_unverified:["Model identity unavailable","לא ניתן לאמת את זהות המודל"], deadline:["Deadline exceeded","חריגה ממגבלת הזמן"],
  budget_exhausted:["Budget exhausted","חריגה מהתקציב"], checks_failed:["Criteria failed","קריטריונים נכשלו"],
  local_context:["Required input and output do not fit","הקלט והפלט הנדרשים אינם נכנסים בחלון"],
  local_resources:["Host resource limit","מגבלת משאבי המחשב"],
  output_limit:["Output allowance exhausted","מכסת הפלט אזלה"],
  provider_timeout:["Provider timed out","הספק חרג ממגבלת הזמן"],
  invalid_output:["Invalid response format","פורמט תשובה שגוי"], invalid_artifact_submission:["Invalid file submission","הגשת קבצים לא תקינה"],
};
const modes = {
  model:["Raw model","מודל גולמי"], direct:["Direct","ישיר"], single_agent:["Single agent","סוכן יחיד"],
  specialist:["Specialist","מומחה"], multi_agent:["Multi-agent","ריבוי סוכנים"], workflow:["Workflow","תהליך עבודה"],
  dynamic:["Dynamic agents","סוכנים דינמיים"], auto:["Automatic","אוטומטי"], controls:["Controls","בקרות"],
};
const sources = {
  evaluator_controls:["Evaluator controls","בקרות הבודק"], local_model:["Local model lane","מסלול מודל מקומי"],
};
const title = (catalog, key) => Object.hasOwn(catalog, key) ? t(...catalog[key]) : key;
const code = value => el("bdi",{dir:"ltr",class:"code break"},value);
const muted = (en, he) => el("p",{class:"muted"},t(en,he));
const percent = (passed, count) => count ? new Intl.NumberFormat(document.documentElement.lang, {
  style:"percent",maximumFractionDigits:1,
}).format(passed/count) : "—";


const trialStates = {
  ...outcomes,
  rejected:["Rejected","נדחה"], inconclusive:["Inconclusive","הראיות אינן מספיקות"],
  reviewable:["Ready for operator review","מוכן לביקורת מפעיל"],
};
const trialReasons = {
  ...blockers,
  model_identity_changed:["Model identity changed","זהות המודל השתנתה"],
  incomplete_or_unconfirmed_evidence:["Incomplete or unconfirmed evidence","ראיות חסרות או לא מאומתות"],
  regression:["Regression observed","זוהתה נסיגה"],
  required_controls_failed:["Required checks failed","בדיקות חובה נכשלו"],
  sample_too_small:["Sample too small","המדגם קטן מדי"],
  repeatable_quality_gain:["Repeated quality gain","שיפור איכות חוזר"],
  repeatable_token_savings:["Repeated token savings","חיסכון חוזר בטוקנים"],
  benefit_not_established:["Benefit unproven","לא הוכח יתרון"],
  revision_changed:["Git revision changed","גרסת Git השתנתה"],
  dynamic_execution_not_observed:["No dynamic execution observed","לא נצפה ביצוע דינמי"],
};
const trialStages = {
  development:["Development","פיתוח"], fresh:["Fresh cases","מקרים חדשים"], regressions:["Regression controls","בדיקות רגרסיה"],
};
const strategySources = {
  local_adviser:["Local model","מודל מקומי"], graded_signals:["Graded runs","הרצות שנבדקו"], operator:["Operator","מפעיל"],
};

function strategyView(candidates) {
  if (!candidates.length) return null;
  return el("section",{},el("h4",{},t("Experimental strategies","אסטרטגיות ניסיוניות")),
    candidates.map(candidate=>el("details",{class:"note","data-strategy-proposal":candidate.id},
      el("summary",{},code(candidate.digest.slice(0,12))," · ",title(strategySources,candidate.source)),
      facts([
        [t("Agent limit","מגבלת סוכנים"),candidate.settings.max_agents],
        [t("Parallel cap","מגבלת מקביליות"),candidate.settings.max_parallel],
        [t("Replan cap","מגבלת שינויי תוכנית"),candidate.settings.max_replans],
        [t("Independent review available","ביקורת עצמאית זמינה"),candidate.settings.independent_review ? t("Yes","כן") : t("No","לא")],
      ]),
      candidate.trials.length ? candidate.trials.map(trial=>el("details",{class:"note"},
        el("summary",{},title(trialStates,trial.state)," · ",code(trial.baseline)," · ",code(trial.model)),
        facts([
          ...(trial.reason ? [[t("Finding","ממצא"),title(trialReasons,trial.reason)]] : []),
          [t("Git revision","גרסת Git"),trial.revision],
          ...Object.entries(trial.comparisons).map(([stage,result])=>[
            title(trialStages,stage),
            t("Baseline ","בסיס ")+score(result.baseline)+t(", candidate ",", מועמד ")+score(result.candidate)
              +t(", paired ",", זוגות ")+result.paired+t(", losses ",", נסיגות ")+result.regressions,
          ]),
        ]))) : el("p",{class:"muted"},t("Awaiting an experiment.","ממתינה לניסוי.")))));
}

function budgetFacts(limits) {
  return limits ? facts([
    [t("Run / case time limits (s)","מגבלות זמן להרצה ולמקרה (שניות)"),[limits.seconds,limits.case_seconds].join(" / ")],
    [t("Run / case token limits","מגבלות טוקנים להרצה ולמקרה"),[limits.tokens,limits.case_tokens].join(" / ")],
    [t("Parallel case limit","מגבלת מקרים במקביל"),limits.parallel],
    [t("External spend limit (USD)","מגבלת הוצאה חיצונית (דולר)"),limits.cost_usd],
  ]) : muted("This export predates the display of numeric budget limits.","טיוטת ייצוא זו קדמה להצגת מגבלות תקציב מספריות.");
}

function comparisonView(rows) {
  const byId = new Map(rows.map(row=>[row.id,row]));
  const comparisons = rows.filter(row=>(row.paired?.count || row.paired?.assignments?.assigned) && byId.has(row.paired.before));
  if (!comparisons.length) {
    return muted("No scored matched pairs in this export. Run both alternatives on the same cases, with the same evaluator and limits.",
      "אין זוגות שנבדקו בייצוא זה. הריצו את שתי החלופות על אותם מקרי מבחן, עם אותו בודק ובאותן מגבלות.");
  }
  const runName = row => [title(modes,row.mode),row.model,timestamp(row.timestamp),row.id.slice(0,8)].filter(Boolean).join(" · ");
  const baseline = t("Baseline","בסיס"), candidate = t("Candidate","מועמדת");
  const comparison = el("div",{class:"stack"});
  const select = el("select",{onchange:draw,"aria-label":t("Matched evaluation","השוואה בזוגות")},comparisons.map(row=>el("option",{value:row.id},
    runName(byId.get(row.paired.before))+" → "+runName(row))));
  function draw() {
    const row = byId.get(select.value), pair = row.paired, before = byId.get(pair.before), matched = pair.matched;
    const results = matched && pair.count ? visualBars({label:t("Passed among scored pairs","עברו מתוך הזוגות שנבדקו"),max:1,items:[
      {label:baseline,value:matched.baseline_paired_passed/pair.count,display:matched.baseline_paired_passed+"/"+pair.count},
      {label:candidate,value:matched.candidate_paired_passed/pair.count,display:matched.candidate_paired_passed+"/"+pair.count},
    ]}) : muted("Scored pairs are unavailable.","אין זוגות עם ניקוד.");
    comparison.replaceChildren(results, facts([
      [t("Evidence source","מקור הראיות"),title(sources,row.evidence)],
      [t("Paired / gains / regressions","זוגות / שיפורים / נסיגות"),[pair.count,pair.gains,pair.regressions].join(" / ")],
      [t("Cases outside paired score","מקרים מחוץ לציון הזוגות"),matched?.unpaired],
      ...(pair.assignments ? [
        [t("Baseline / candidate passed per assignment","עברו מתוך כל המשימות בבסיס ובמועמדת"),
          [assignmentScore(before.overall),assignmentScore(row.overall)].join(" · ")],
        [t("Assignment gains / regressions","שיפורים / נסיגות בכלל המשימות"),
          [pair.assignments.gains,pair.assignments.regressions].join(" / ")],
        [t("Shared blockers","חסמים משותפים"),pair.assignments.shared_blockers],
        [t("Baseline / candidate missing results","תוצאות חסרות בבסיס ובמועמדת"),
          [pair.assignments.baseline_missing,pair.assignments.candidate_missing].join(" / ")],
      ] : []),
      [t("Baseline / candidate wall time (s)","זמן הרצה של הבסיס והמועמדת (שניות)"),[before.seconds,row.seconds].join(" / ")],
      [t("Baseline / candidate recorded tokens","טוקנים שתועדו בבסיס ובמועמדת"),[before.tokens,row.tokens].join(" / ")],
      [t("Baseline / candidate external spend (USD)","הוצאה חיצונית בבסיס ובמועמדת (דולר)"),[before.cost_usd,row.cost_usd].join(" / ")],
      [t("Baseline / candidate revision","גרסת בסיס ומועמדת"),[before.revision.slice(0,12),row.revision.slice(0,12)].join(" / ")],
      [t("Same recorded OS, architecture and Python","אותה מערכת הפעלה, ארכיטקטורה וגרסת Python לפי התיעוד"),
        matched?.host_metadata_match == null ? null : matched.host_metadata_match ? t("Yes","כן") : t("No","לא")],
      [t("Exact McNemar p, exploratory","ערך p מדויק של McNemar, גישושי"),matched?.exact_mcnemar_p?.toPrecision(3)],
    ]), budgetFacts(row.limits),
    muted("The evaluator matched case IDs, judging rules and configured limits. Actual resource use is shown for each run; exact hardware equivalence is unverified. Small or incomplete pairs limit conclusions.",
      "הבודק התאים את מזהי המקרים, כללי השיפוט והמגבלות שנקבעו. השימוש בפועל מוצג לכל הרצה. שקילות החומרה לא אומתה. מדגם קטן או לא שלם מגביל את המסקנות."));
  }
  draw();
  return el("details",{class:"note"},el("summary",{},t("Before and after on matched cases","לפני ואחרי על אותם מקרים")),
    field(t("Matched evaluation","השוואה בזוגות"),select),comparison);
}

function runExplorer(rows, runDetails) {
  const summary = el("div",{class:"stack"});
  const columns = [
    {key:"timestamp",label:t("Run time","מועד ההרצה"),display:timestamp},
    {key:"model",label:t("Model","מודל")}, {key:"mode",label:t("Strategy","אסטרטגיה"),display:value=>title(modes,value)},
    {key:"evidence",label:t("Evidence","ראיות"),display:value=>title(sources,value)},
    {key:"rate",label:t("Passed / scored","עברו / נבדקו"),numeric:true,
      display:(_value,row)=>score(row.overall)+" ("+percent(row.overall.passed,row.overall.scored)+")"},
    {key:"assignedRate",label:t("Passed / assigned","עברו / הוקצו"),numeric:true,
      display:(_value,row)=>assignmentScore(row.overall)},
    {key:"sample",label:t("Observed cases","מקרים שתועדו"),numeric:true}, {key:"seconds",label:t("Wall time (s)","זמן הרצה (שניות)"),numeric:true},
    {key:"tokens",label:t("Charged tokens","טוקנים שחויבו בתקציב"),numeric:true},
    {key:"cost_usd",label:t("External spend (USD)","הוצאה חיצונית (דולר)"),numeric:true},
  ];
  const filters = [
    ["evidence",t("Evidence source","מקור הראיות"),sources], ["model",t("Model","מודל"),{}],
    ["mode",t("Strategy","אסטרטגיה"),modes], ["profile",t("Evaluation profile","פרופיל הערכה"),profiles],
  ].map(([key,label,labels])=>{
    const values = [...new Set(rows.map(row=>row[key]).filter(Boolean))].sort();
    if (key === "evidence" && values.includes("local_model")) {
      values.splice(values.indexOf("local_model"), 1);
      values.unshift("local_model");
    }
    const select = el("select",{onchange:draw,"aria-label":label},key !== "evidence" ? el("option",{value:""},t("All","הכול")) : null,
      values.map(value=>el("option",{value},title(labels,value))));
    return {key,select,control:field(label,select)};
  });
  function draw() {
    const shown = rows.filter(row=>filters.every(({key,select})=>!select.value || row[key]===select.value));
    const tableRows = shown.map(row=>({...row,sample:row.overall.sample,
      assignedRate:row.overall.assigned ? row.overall.passed/row.overall.assigned : null,
      rate:row.overall.scored ? row.overall.passed/row.overall.scored : null}));
    summary.replaceChildren(
      el("p",{class:"muted",role:"status"},t("Runs shown","הרצות בתצוגה")+" · "+shown.length+"/"+rows.length),
      ...(shown.length ? [visualTable({label:t("Evaluation runs","הרצות הערכה"),columns,rows:tableRows}),
        ...shown.map(runDetails)] : [muted("No evaluation runs match these filters.","אין הרצות הערכה שמתאימות למסננים.")]));
  }
  draw();
  return el("section",{class:"stack"},
    muted("These are benchmark records. Evaluator controls and model runs answer different questions; use matched pairs for before/after comparisons.",
      "אלו רשומות מבחני הערכה. בקרות הבודק והרצות מודל עונות על שאלות שונות. להשוואות לפני ואחרי השתמשו בזוגות תואמים."),
    el("div",{class:"actions"},filters.map(item=>item.control)),summary);
}

export async function loadDynamicEvaluation(target, signal) {
  target.replaceChildren(panel(t("Dynamic evaluation","הערכה דינמית"),
    el("p",{role:"status"},t("Loading evaluation…","ההערכה נטענת…"))));
  try {
    const data = await api("lab/dynamic","GET",undefined,signal);
    if (signal.aborted) return;
    const select = el("select",{"aria-label":t("Profile","פרופיל")},Object.entries(profiles).filter(([key])=>key!=="pr").map(([key,names])=>el("option",{value:key},t(...names))));
    const command = el("code",{class:"break",dir:"ltr"});
    const showCommand = () => { command.textContent = "python -m lab --home /path/to/private-lab dynamic --profile " + select.value; };
    select.addEventListener("change",showCommand);showCommand();
    const control = el("details",{class:"note"},el("summary",{},t("Operator run command","פקודת הפעלה למפעיל")),
      field(t("Profile","פרופיל"),select),command);
    const schedules = data.schedules.length ? data.schedules.map(row=>{
      const status = el("span",{role:"status"});
      let requestId;
      const run = button(t("Run now","הרצה עכשיו"),async()=>{
        run.disabled=true;
        requestId ??= crypto.randomUUID?.() ?? Date.now()+"-"+Math.random().toString(16).slice(2);
        try {
          await api("projects/"+encodeURIComponent(row.project)+"/automations/"+encodeURIComponent(row.id)+"/run",
            "POST",{idempotency_key:requestId},signal);
          requestId=undefined;
          if (!signal.aborted) status.textContent=t("Queued for local evaluation.","נשלח לתור המעבדה.");
        } catch {
          if (!signal.aborted) status.textContent=t("Could not queue this evaluation.","לא ניתן לשלוח את ההערכה לתור.");
        } finally { if (!signal.aborted) run.disabled=false; }
      });
      return el("div",{class:"actions"},title(profiles,row.profile.replace("dynamic-",""))," · ",
        row.status==="enabled" && row.next_due && data.automation_enabled ? timestamp(row.next_due) : t("Paused","מושהה"),
        row.status==="enabled" && data.automation_enabled ? run : null,status);
    }) : [el("p",{class:"muted"},t("No active evaluation schedule.","אין תזמון הערכה פעיל."))];
    const runDetails = row=>el("details",{class:"note","data-dynamic-run":row.id},
      el("summary",{},title(profiles,row.profile)," · ",title(outcomes,row.state)," · ",score(row.overall)," · ",timestamp(row.timestamp)),
      facts([
        [t("Evidence","ראיות"),title(sources,row.evidence)],
        [t("Model and mode","מודל ואופן ביצוע"),[row.model,title(modes,row.mode)].filter(Boolean).join(" · ")],
        [t("Passed / scored","עברו / נבדקו"),score(row.overall)],
        ...(row.overall.assigned == null ? [] : [
          [t("Passed / assigned","עברו / הוקצו"),assignmentScore(row.overall)],
          [t("Scoring coverage","כיסוי הניקוד"),percent(row.overall.scored,row.overall.assigned)],
          [t("Missing results","תוצאות חסרות"),row.overall.assigned-row.overall.sample],
        ]),
        [t("Outside scored denominator","מחוץ למכנה הבדיקה"),row.overall.sample-row.overall.scored],
        [t("Wall seconds / calls / charged tokens","שניות להרצה / קריאות / טוקנים שחויבו"),
          [row.seconds,row.calls,row.tokens].join(" / ")],
        ...(row.accounting ? [
          [t("Observed attempt time (s)","זמן ניסיונות שנמדד (שניות)"),
            row.accounting.timed_rows ? row.accounting.attempt_seconds_observed : t("No measurements","אין מדידה")],
          [t("Timed cases / assigned","מקרים עם זמן מדוד / משימות שהוקצו"),
            [row.accounting.timed_rows,row.overall.assigned ?? "—"].join(" / ")],
          [t("Observed provider time (ms)","זמן ספק שנמדד (אלפיות השנייה)"),
            row.accounting.provider_usage.duration_calls ? row.accounting.provider_usage.elapsed_ms : t("No measurements","אין מדידה")],
          [t("Provider measured input / output tokens","טוקני קלט / פלט שנמדדו אצל הספק"),
            row.accounting.provider_usage.measured_calls
              ? [row.accounting.provider_usage.input_tokens,row.accounting.provider_usage.output_tokens].join(" / ")
              : t("No measurements","אין מדידה")],
          [t("Calls without token measurements","קריאות ללא מדידת טוקנים"),row.accounting.provider_usage.unmeasured_calls],
          [t("Charged tokens per pass","טוקנים שחויבו לכל הצלחה"),row.accounting.charged_tokens_per_success ?? "—"],
          [t("Measured tokens per pass","טוקנים שנמדדו לכל הצלחה"),
            row.accounting.provider_usage.tokens_per_success ?? "—"],
        ] : []),
        [t("Recorded external spend (USD)","הוצאה חיצונית שתועדה (דולר)"),row.cost_usd],
        [t("Seed","זרע שחזור"),row.seed],
        [t("Git revision","גרסת Git"),row.revision],
        ...(row.revision_dirty ? [[t("Checkout status","מצב עותק העבודה"),t("Uncommitted changes","שינויים מקומיים")]] : []),
        ...(row.paired ? [[t("Paired / regressions / gains","זוגות / נסיגות / שיפורים"),
          [row.paired.count,row.paired.regressions,row.paired.gains].join(" / ")]] : []),
      ]),
      el("details",{class:"note"},el("summary",{},t("Benchmark limits","מגבלות מבחן ההערכה")),budgetFacts(row.limits)),
      Object.entries(row.groups).map(([group,values])=>{
        const label = title({category:["Capability","יכולת"],difficulty:["Difficulty","קושי"],lane:["Lane","מסלול"]},group);
        return el("section",{},el("h4",{},label),visualBars({label,max:1,items:Object.entries(values).map(([name,metric])=>({
          label:title(metrics,name),value:metric.scored ? metric.passed/metric.scored : null,display:score(metric),
        }))}));
      }),
      row.issues.length ? el("details",{class:"note"},
        el("summary",{},t("Failures and blockers","כשלים וחסמים")," · ",row.issues.length),
        el("ul",{},row.issues.map(issue=>el("li",{},code(issue.id)," · ",code(issue.slug)," · ",
          title(outcomes,issue.outcome)," · ",title(blockers,issue.reason))))) : null,
      el("details",{class:"note"},el("summary",{},t("Replay this case queue","שחזור רשימת המשימות")),
        el("code",{class:"break",dir:"ltr"},"python -m lab --home /path/to/private-lab dynamic --replay "+row.id
          +(row.model ? " --model "+row.model+" --mode "+row.mode : "")
          +(row.proposal ? " --strategy "+row.proposal : ""))));
    target.replaceChildren(panel(t("Dynamic evaluation","הערכה דינמית"),control,...schedules,strategyView(data.strategies || []),
      ...(data.runs.length ? [comparisonView(data.runs),runExplorer(data.runs,runDetails)] :
        [el("p",{class:"muted"},data.configured ? t("No exported runs yet.","טרם יוצאו הרצות.") :
          t("The operator has not configured the evaluation export.","המפעיל עדיין לא הגדיר ייצוא הערכות."))])));
  } catch {
    if (!signal.aborted) target.replaceChildren(panel(t("Dynamic evaluation","הערכה דינמית"),
      el("p",{role:"status"},t("Evaluation summary unavailable.","סיכום ההערכה אינו זמין."))));
  }
}

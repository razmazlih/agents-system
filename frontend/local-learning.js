import { api, t } from "./app.js";
import { actions, button, el, facts, field, panel } from "./dom.js";

const states = {
  disabled: ["Off", "כבויה"], waiting: ["Waiting", "בהמתנה"], running: ["Running", "בביצוע"],
  queued: ["Queued", "בתור"], blocked: ["Blocked", "חסומה"], failed: ["Failed", "נכשל"],
  rejected: ["Rejected", "נדחה"], inconclusive: ["Inconclusive", "ללא הכרעה"],
  reviewable: ["Ready for review", "מוכן לבדיקה"], pending: ["Pending approval", "ממתין לאישור"],
  held: ["Held after restore", "ממתינה לאישור לאחר שחזור"],
  active: ["Active", "פעילה"], rolled_back: ["Rolled back", "שוחזרה הגרסה הקודמת"],
  revoked: ["Revoked", "בוטלה"], superseded: ["Superseded", "הוחלפה"],
  proposed: ["Proposed", "הוצע"], validated: ["Validated", "אומת"], approved: ["Approved", "אושר"],
  foreground: ["Waiting for foreground work to finish", "ממתינה לסיום העבודה השוטפת"],
  finishing_unit: ["Finishing the current checkpoint", "משלימה את יחידת הלמידה הנוכחית"],
  verified_local_model_required: ["Waiting for verified local inference", "ממתין לאימות הסקה מקומית"],
  daily_budget: ["Daily token limit reached", "מגבלת הטוקנים היומית הושגה"],
  research_cooldown: ["Waiting for the next experiment", "ממתינה לניסוי הבא"],
  resource_pressure: ["Waiting for free compute and memory", "ממתינה למשאבי מחשוב וזיכרון פנויים"],
  host_busy: ["Host is busy", "המחשב עסוק"],
  learning_unavailable: ["Learning service unavailable", "שירות הלמידה אינו זמין"],
  clean_revision_required: ["A verified source revision is required", "נדרשת גרסת קוד מאומתת"],
  hardware_identity_required: ["Host identity could not be verified", "זיהוי חומרת המחשב נכשל"],
  model_identity_required: ["Model identity could not be verified", "זיהוי גרסת המודל נכשל"],
  unsupported_limits: ["Review the configured inference limits", "בדקו את מגבלות ההסקה שהוגדרו"],
  strategy_catalog_exhausted: ["All eligible strategies have been evaluated", "כל האסטרטגיות המתאימות נבדקו"],
  full_study_required: ["A complete qualifying study is required", "נדרש ניסוי מלא שעבר את תנאי הסף"],
  protected_attestation_required: ["Independent protected evaluation required", "נדרשת הערכה מוגנת ועצמאית"],
  repeatable_quality_gain: ["Gain reproduced in independent evaluations", "השיפור שוחזר בהערכות עצמאיות"],
  strategy: ["Execution strategy", "אסטרטגיית ביצוע"], model_routing: ["Model routing", "בחירת מודלים"],
  dynamic_agents: ["Dynamic agents", "סוכנים דינמיים"], reasoning_planning: ["Reasoning and planning", "חשיבה ותכנון"],
  unsupported_runtime_strategy: ["Research-only strategy", "אסטרטגיה למחקר בלבד"],
  resolve_execution_conditions: ["Review recurring execution failures", "בדקו כשלי הרצה חוזרים"],
  verifier_unavailable: ["Verifier unavailable", "המאמת אינו זמין"], controls_failed: ["Verifier controls failed", "בדיקות המאמת נכשלו"],
  partial_correction: ["Partial correction", "תיקון חלקי"], ignored_draft: ["Ignored draft", "טיוטה שלא נבחרה"],
  operator_rejected: ["Excluded by administrator", "הוחרג על ידי מנהל"],
  insufficient_evidence: ["Insufficient evidence", "אין די ראיות"], required_controls_failed: ["Required controls failed", "בדיקות חובה נכשלו"],
  dynamic_execution_not_observed: ["Dynamic execution unverified", "ביצוע דינמי לא אומת"],
  benefit_not_established: ["No confirmed benefit", "טרם אומת שיפור"], regression: ["Regression", "נסיגה"],
  easy: ["Easy", "קלה"], medium: ["Medium", "בינונית"], hard: ["Hard", "קשה"],
  diagnostic: ["Diagnostic", "אבחון"], reference: ["Reference", "ייחוס"],
  development: ["Development", "פיתוח"], fresh: ["Held-out evaluation", "הערכה על מדגם נפרד"],
  regressions: ["Regression checks", "בדיקות רגרסיה"],
};
const label = value => Object.hasOwn(states, value) ? t(...states[value]) : value;
const code = value => el("bdi", {dir:"auto", class:"break"}, value);

function experimentDetails(run) {
  const metrics = Object.entries(run.metrics || {});
  return el("details", {class:"note"}, el("summary", {}, label(run.state), " · ", code(run.model)),
    facts([
      [t("Experiment", "ניסוי"), run.id],
      [t("Evaluation", "הערכה"), t("Synthetic tasks on this host", "משימות סינתטיות במחשב הזה")],
      [t("Completed steps", "שלבים שהושלמו"), run.completed_steps + "/" + run.total_steps],
      ...(run.area ? [[t("Area", "תחום"), label(run.area)]] : []),
      ...(run.hypothesis ? [[t("Hypothesis", "השערה"), run.hypothesis.change ?? run.hypothesis]] : []),
      ...(run.reason ? [[t("Outcome", "תוצאה"), label(run.reason)]] : []),
      [t("Runtime eligibility", "כשירות לשימוש שוטף"), label(run.eligibility?.reason)],
    ]),
    metrics.map(([stage, row]) => el("section", {class:"note"}, el("h4", {}, label(stage)), facts([
      [t("Paired cases", "מבחנים מזווגים"), row.planned_pairs ? row.paired + "/" + row.planned_pairs : row.paired],
      [t("Baseline passes", "עברו בגרסת הבסיס"), row.planned_pairs ? row.baseline_passed + "/" + row.planned_pairs : row.baseline_passed],
      [t("Candidate passes", "עברו בגרסה המועמדת"), row.planned_pairs ? row.candidate_passed + "/" + row.planned_pairs : row.candidate_passed],
      [t("Regressions", "נסיגות"), row.regressions],
      [t("Baseline / candidate charged tokens", "טוקנים שחויבו בבסיס / במועמד"), row.baseline_tokens + " / " + row.candidate_tokens],
      ...(row.baseline_measured_calls == null ? [] : [[t("Baseline / candidate provider tokens", "טוקנים שנמדדו בבסיס / במועמד"),
        ["baseline", "candidate"].map(arm => row[arm + "_measured_calls"] ?
          row[arm + "_measured_tokens"] + " (" + row[arm + "_measured_calls"] + "/" + row[arm + "_calls"] + ")"
          : "—").join(" · ")]]),
      [t("Baseline / candidate time (ms)", "משך בבסיס / במועמד (מ״ש)"), row.baseline_ms + " / " + row.candidate_ms],
    ]))));
}

export function localLearning(project, signal) {
  const path = "projects/" + encodeURIComponent(project) + "/learning";
  const state = el("div"), runs = el("div"), policies = el("div"), cases = el("div");
  const feedback = el("p", {role:"status"});
  const enabled = el("input", {type:"checkbox"});
  const budget = el("input", {type:"number", min:1, max:10000000, step:1, required:true});
  const save = el("button", {type:"submit"}, t("Save learning settings", "שמירת הגדרות הלמידה"));
  const form = el("form", {class:"form", onsubmit: event => {
    event.preventDefault();
    void mutate("", "PATCH", {enabled:enabled.checked, daily_tokens:budget.valueAsNumber});
  }},
    field(t("Run learning when this host is idle", "הפעלת למידה כשהמחשב פנוי"), enabled),
    field(t("Daily learning token limit", "מגבלת טוקנים יומית ללמידה"), budget), save);
  const controls = el("fieldset", {class:"learning-settings", disabled:true}, form);
  let changing = false, reading = 0;

  async function mutate(suffix, method, payload) {
    if (changing || signal.aborted) return;
    changing = true;
    ++reading;
    controls.disabled = true;
    try {
      await api(path + suffix, method, payload, signal, {localErrors:true});
      if (!signal.aborted) await refresh();
    } catch (error) {
      if (!signal.aborted) {
        controls.disabled = false;
        feedback.textContent = error.status === 409
        ? t("The reviewed state has changed. Refresh the experiments and review again.",
          "הנתונים שנבדקו השתנו. רעננו את הניסויים ובדקו שוב.")
        : t("Update failed. Refresh and check the settings and your permissions.", "העדכון נכשל. רעננו ובדקו את ההגדרות וההרשאות.");
      }
    } finally {
      changing = false;
    }
  }

  function policyDetails(policy) {
    const action = {pending:"approve", held:"approve", active:"rollback"}[policy.state];
    const autoGraph = policy.scope.path === "auto_deep_graph"
      ? t("Automatic · Deep · workflow graph", "אוטומטי · מעמיק · גרף תהליך עבודה") : "";
    const title = action === "approve" ? t("Approve strategy", "אישור האסטרטגיה")
      : t("Roll back strategy", "חזרה לאסטרטגיה הקודמת");
    return el("details", {class:"note"}, el("summary", {}, label(policy.state), " · ", code(policy.scope.model),
      autoGraph && " · " + autoGraph),
      facts([
        [t("Project", "פרויקט"), project], [t("Experiment", "ניסוי"), policy.experiment],
        [t("Language and task family", "שפה ומשפחת משימות"), policy.scope.language + " / " + policy.scope.family],
        [t("Candidate strategy", "אסטרטגיה מועמדת"), JSON.stringify(policy.candidate)],
        [t("Baseline strategy", "אסטרטגיית הבסיס"), JSON.stringify(policy.baseline)],
        [t("Protected evaluation pairs", "זוגות בהערכה מוגנת"), policy.evidence.pairs],
        [t("Gains / regressions", "שיפורים / נסיגות"), policy.evidence.gains + " / " + policy.evidence.regressions],
        [t("Revision", "גרסת הקוד"), policy.scope.revision],
        [t("Review digest", "חתימת הבדיקה"), policy.review_digest],
      ]),
      action && actions(button(title, async () => {
        if (changing || !window.confirm([title + " · " + project, autoGraph, policy.review_digest].filter(Boolean).join("\n"))) return;
        await mutate("/runtime-policies/" + encodeURIComponent(policy.id) + "/" + action, "POST",
          {review_digest:policy.review_digest});
      })));
  }

  function caseDetails(proposal) {
    const suffix = "/cases/" + encodeURIComponent(proposal.id) + "/";
    const review = (action, title) => button(title, () => mutate(suffix + action, "POST"));
    const spec = proposal.descriptor;
    return el("details", {class:"note"}, el("summary", {}, label(proposal.state), " · ", code(label(spec.variation))),
      facts([
        [t("Diagnostic case", "מבחן אבחון"), proposal.id],
        [t("Family", "משפחה"), spec.family], [t("Difficulty", "רמת קושי"), label(spec.difficulty)],
        [t("Verifier", "מאמת"), proposal.validation?.verifier],
        ...(proposal.reason ? [[t("Reason", "סיבה"), label(proposal.reason)]] : []),
      ]),
      actions(
        proposal.state === "proposed" && review("validate", t("Validate case", "אימות מבחן")),
        proposal.state === "validated" && review("approve", t("Approve for diagnostic use", "אישור לשימוש באבחון")),
        ["proposed","validated","approved"].includes(proposal.state) && review("reject", t("Exclude diagnostic case", "החרגת מבחן האבחון"))));
  }

  async function refresh() {
    const request = ++reading;
    try {
      const [data, caseData] = await Promise.all([path, path + "/cases"].map(url =>
        api(url, "GET", undefined, signal, {localErrors:true})));
      if (signal.aborted || request !== reading) return;
      enabled.checked = data.enabled;
      budget.value = data.daily_tokens;
      controls.disabled = false;
      feedback.textContent = "";
      state.replaceChildren(facts([
        [t("Scheduler", "מתזמן"), label(data.status)],
        ...(data.reason ? [[t("Reason", "סיבה"), label(data.reason)]] : []),
        [t("Tokens reserved today", "טוקנים ששוריינו היום"), data.reserved_tokens],
      ]));
      runs.replaceChildren(...data.experiments.map(experimentDetails));
      policies.replaceChildren(...data.policies.map(policyDetails));
      cases.replaceChildren(...caseData.proposals.map(caseDetails));
      if (caseData.proposals.length) cases.prepend(el("h3", {}, t("Diagnostic case proposals", "הצעות למבחני אבחון")));
      if (data.experiments.length) runs.prepend(el("h3", {}, t("Local experiments", "ניסויים מקומיים")));
      if (data.policies.length) policies.prepend(el("h3", {}, t("Runtime strategies", "אסטרטגיות לשימוש שוטף")));
    } catch {
      if (signal.aborted || request !== reading) return;
      controls.disabled = true;
      state.replaceChildren();
      runs.replaceChildren();
      policies.replaceChildren();
      cases.replaceChildren();
      feedback.textContent = t("Could not load local learning. Check the server and refresh experiments.",
        "טעינת הלמידה המקומית נכשלה. בדקו את השרת ורעננו את הניסויים.");
    }
  }
  return {element:panel(t("Background learning", "למידה ברקע"), state, controls, feedback, runs, cases, policies), refresh};
}

import { plannedTeam } from "./strength.js";
import { el } from "./dom.js";
import { t } from "./app.js";
import { agentName } from "./activity.js";
import { concurrentPairs, groupTrace, observedParallel, recordedActivity, runUsage } from "./execution-trace.js";
import { engineeringDelivery, engineeringFailure } from "./engineering.js";

// These strings are emitted by the planner and verifier. Free-form text remains verbatim.
const builtInText = new Map([
  ["Inspect the project and choose the next safe action.", "סקירת הפרויקט ובחירת הפעולה הבאה."],
  ["Explore and revise a disposable candidate.", "הכנה ועריכה של טיוטה מבודדת."],
  ["Select the next repository action from observed evidence.", "פעולת הקוד הבאה תיבחר לפי הממצאים שנאספו במאגר."],
  ["Execute the enabled local workflow selected for this request.", "הפעלת המיומנות המקומית שנבחרה לבקשה."],
  ["Design and verify a managed application for administrator review.", "תכנון ובדיקה של יישום מנוהל לקראת סקירת מנהל המערכת."],
  ["Pass the protected project tests.", "לעבור את בדיקות הפרויקט המוגנות."],
  ["Complete the pinned workflow.", "להשלים את כל שלבי המיומנות בגרסה שנבחרה."],
  ["Pass the declared application cases.", "לעבור את הבדיקות שהוגדרו ליישום."],
  ["Design, build, verify and deliver in a private sandbox.", "תכנון, בנייה, אימות ומסירה בסביבה מבודדת."],
  ["Analyze the project and design the application.", "ניתוח הפרויקט ותכנון היישום."],
  ["Propose revision-bound source changes.", "הצעת שינויים לפי גרסת קובצי המקור."],
  ["Build, run and test the candidate in isolated environments.", "בנייה, הרצה ובדיקה בסביבות מבודדות."],
  ["Publish verified source and a local preview when available.", "מסירת הקוד המאומת ותצוגה מקומית כשהיא זמינה."],
  ["The broker records successful supported commands and browser checks.", "מתווך הביצוע מתעד פקודות ובדיקות דפדפן שהצליחו."],
  ["Deliver the exact source snapshot verified by the broker.", "מסירת אותו עותק קוד שאומת על ידי מתווך הביצוע."],
  [
    "One response handles this goal within the available resources.",
    "אפשר לענות לבקשה בתשובה אחת במסגרת המשאבים הזמינים.",
  ],
  ["One specialist handles the requested work.", "סוכן מומחה אחד מטפל בבקשה."],
  [
    "Independent specialists produce evidence before synthesis.",
    "סוכנים מומחים עובדים במקביל ומעבירים את הממצאים לסיכום.",
  ],
  [
    "Specialists work in sequence before synthesis.",
    "הסוכנים המומחים עובדים לפי סדר השלבים, ואז המנהל מסכם את הממצאים.",
  ],
  ["Synthesize the supported workflow evidence.", "סכם את הממצאים שיש להם ביסוס."],
  ["A required contribution failed.", "שלב נדרש נכשל."],
  ["Adaptive planning could not construct an admissible graph.", "התכנון האדפטיבי לא מצא תוכנית שעומדת במגבלות."],
  ["No admissible step can advance the workflow.", "אין שלב מורשה שיכול לקדם את התוכנית."],
  ["Answer the current request.", "ענה לבקשה הנוכחית."],
  [
    "Address the goal using your specialty.",
    "טפל בבקשה לפי תחום המומחיות שלך.",
  ],
  [
    "Review the earlier work against the requested outcome and identify corrections.",
    "בדוק אם העבודה הקודמת עומדת בדרישות וסמן תיקונים נדרשים.",
  ],
  [
    "Synthesize and attribute the specialist evidence.",
    "סכם את ממצאי הסוכנים המומחים וציין את מקורם.",
  ],
  [
    "Check the result of the stated arithmetic expression.",
    "בדוק את תוצאת הביטוי החשבוני שצוין.",
  ],
  ["Check feasibility and maximum total score.", "בדוק עמידה באילוצים וניקוד כולל מרבי."],
  ["Verified against the feasible subsets.", "אומת מול בחירות שעומדות באילוצים."],
  ["Selection failed exact verification.", "הבחירה נכשלה באימות המדויק."],
  [
    "Check delegated numeric claims and references.",
    "בדוק את הנתונים המספריים ואת ההפניות שהציגו הסוכנים.",
  ],
  ["The model found evidence in the answer.", "המודל מצא ביסוס בתשובה."],
  [
    "The model found a missing requirement.",
    "המודל מצא דרישה שהתשובה לא מילאה.",
  ],
  ["This criterion still needs review.", "תנאי זה עדיין דורש בדיקה."],
  ["Exact text present.", "הטקסט המדויק מופיע בתשובה."],
  ["Exact text absent.", "הטקסט המדויק חסר בתשובה."],
  ["Exact text requirement failed.", "התשובה לא עמדה בדרישה לנוסח מדויק."],
  ["The answer did not match the requested calculation.", "התשובה לא תאמה את החישוב המבוקש."],
  ["Compared numbers and references with the recorded text.", "המספרים וההפניות הושוו לטקסט שנשמר."],
  ["No numbers or references were available for comparison.", "לא נמצאו מספרים או הפניות להשוואה."],
  [
    "The exact rational result appears in the answer.",
    "התוצאה המדויקת מופיעה בתשובה.",
  ],
  [
    "The expected exact result is absent.",
    "התוצאה המדויקת הצפויה חסרה בתשובה.",
  ],
  [
    "Checked against the goal and recorded evidence.",
    "הבדיקה התבססה על הבקשה ועל הממצאים שנשמרו.",
  ],
]);

function localizeBuiltIn(message) {
  return t(message, builtInText.get(message) ?? message);
}

function rationaleText(message) {
  const prefix =
    "Available model and execution capacity reduced the requested delegation. ";
  const remaining = message.slice(prefix.length);
  if (message.startsWith(prefix) && builtInText.has(remaining))
    return (
      t(prefix, "מגבלות המודל והביצוע צמצמו את חלוקת העבודה בין הסוכנים. ") +
      localizeBuiltIn(remaining)
    );
  return localizeBuiltIn(message);
}

function criterionText(row) {
  const prefix = "Preserve exact text: ";
  if (row.id.startsWith("literal-") && row.description.startsWith(prefix))
    return [
      t(prefix, "שמור על הטקסט המדויק: "),
      el("bdi", {}, row.description.slice(prefix.length)),
    ];
  if (["arithmetic", "finite-selection", "synthesis-anchors", "sandbox", "delivery", "original-checks", "reviewed-steps", "application-checks"].includes(row.id))
    return localizeBuiltIn(row.description);
  return row.description;
}

export const modeLabels = () => ({
  auto: t("Automatic", "אוטומטי"),
  direct: t("Direct response", "תשובה ישירה"),
  specialist: t("Single specialist", "סוכן מומחה יחיד"),
  multi_agent: t("Multi-agent", "שיתוף פעולה בין סוכנים"),
  workflow: t("Multi-stage workflow", "תהליך רב־שלבי"),
  dynamic: t("Adaptive workflow", "תהליך אדפטיבי"),
  engineering: t("Software engineering", "הנדסת תוכנה"),
  repository: t("Repository engineering", "הנדסת מאגר קוד"),
  application: t("Managed application", "יישום מנוהל"),
  skill: t("Reviewed skill", "מיומנות מאושרת"),
});

export function availableModes(features) {
  return Object.entries(modeLabels()).filter(([value]) => {
    if (value === "skill") return features?.skills;
    return !["engineering", "repository", "application"].includes(value) || features?.[value];
  });
}

export function chatModeChoices(features) {
  const choices = {
    auto: [t("Automatic", "אוטומטי"), t("Relay chooses how to handle the request.", "Relay בוחר דרך עבודה לפי הבקשה."),
      "M4 12h4m0 0c4 0 3-5 7-5h5m-5 10h5c-4 0-3-5-7-5m4-8 3 3-3 3m0 4 3 3-3 3"],
    direct: [t("Direct", "ישיר"), t("Answer in one step.", "מענה בשלב אחד."), "m13 2-8 12h6l-1 8 9-12h-6l1-8z"],
    specialist: [t("Specialist", "מומחה"), t("One specialist agent handles the task.", "סוכן מומחה אחד מטפל במשימה."),
      "M15 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM5 20v-2a4 4 0 0 1 4-4h6a4 4 0 0 1 4 4v2"],
    multi_agent: [t("Team", "צוות"), t("Agents work in parallel and combine their findings.", "כמה סוכנים עובדים במקביל ומשלבים תוצאות."),
      "M13 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM3 20v-2a4 4 0 0 1 4-4h6a4 4 0 0 1 4 4v2m0-16a3 3 0 0 1 0 6m1 4a4 4 0 0 1 3 4v2"],
    workflow: [t("Step by step", "שלבים"), t("Work through ordered, dependent steps.", "ביצוע בשלבים מסודרים שתלויים זה בזה."),
      "M9 5h11M9 12h11M9 19h11M4 5h1m-1 7h1m-1 7h1"],
    dynamic: [t("Adaptive", "אדפטיבי"), t("Adjust the plan based on intermediate results.", "התכנון מתעדכן לפי תוצאות הביניים."),
      "M20 10a8 8 0 0 0-14-4L3 9m0-5v5h5m-4 5a8 8 0 0 0 14 4l3-3m0 5v-5h-5"],
    engineering: [t("Build software", "פיתוח תוכנה"), t("Build and test a new software project.", "בנייה ובדיקה של פרויקט תוכנה חדש."),
      "m8 6-6 6 6 6m8-12 6 6-6 6m-3-15-2 18"],
    repository: [t("Edit repository", "עריכת מאגר"), t("Change code and verify it in an existing repository.", "עריכת קוד ובדיקתו במאגר קיים."),
      "M8 5a2 2 0 1 1-4 0 2 2 0 0 1 4 0Zm0 14a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM20 5a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM6 7v10m12-10v2a5 5 0 0 1-5 5H6"],
    application: [t("Managed app", "יישום מנוהל"), t("Build or update a managed application.", "בנייה או עדכון של יישום מנוהל."),
      "M4 4h16v16H4zM4 9h16m-10 0v11"],
    skill: [t("Saved skill", "מיומנות שמורה"), t("Use a reviewed and approved workflow.", "הרצת תהליך שמור שנבדק ואושר."),
      "M6 3h12v18l-6-4-6 4zM9 9l2 2 4-4"],
  };
  return availableModes(features).map(([value, label]) => [value, choices[value] ?? [label, "", "M5 5h14v14H5z"]]);
}

const stageLabels = () => ({
  understand: t("Understanding", "הבנת הבקשה"),
  plan: t("Planning", "תכנון"),
  act: t("Executing", "ביצוע"),
  model_queued: t("Waiting for Ollama", "ממתין למודל"),
  model_loading: t("Preparing the model", "מכין את המודל"),
  model_thinking: t("Thinking", "חושב"),
  model_generating: t("Writing the answer", "כותב את התשובה"),
  observe: t("Reviewing outputs", "סקירת התוצרים"),
  verify: t("Verifying", "אימות"),
  correct: t("Correcting", "תיקון"),
  complete: t("Finalizing", "סיום"),
});

export function currentStage(events) {
  const stage = events.findLast((event) => event.kind === "run.stage")?.detail
    .stage;
  return stageLabels()[stage] || null;
}

function nodeStates(run, events) {
  const states = new Map();
  for (const { kind, detail } of events) {
    if (kind === "run.status" && detail.status === "queued") states.clear();
    if (kind.startsWith("node.") && detail.node_id)
      states.set(detail.node_id, kind.slice("node.".length));
  }
  for (const [id, step] of Object.entries(run.steps || {})) {
    if (["repository", "application", "skill"].includes(id) && run.strategy === id) {
      states.set(id, run.status === "running" ? "started" : run.status);
      continue;
    }
    if (step.checkpoint != null)
      states.set(id, step.checkpoint.workflow_outcome || "completed");
  }
  return states;
}

function stepStatusLabels() {
  return {
    started: t("Running", "בביצוע"),
    completed: t("Done", "הושלם"),
    retry: t("Retrying", "מנסה שוב"),
    failed: t("Failed", "נכשל"),
    skipped: t("Skipped", "דולג"),
    blocked: t("Blocked", "חסום"),
    cancelled: t("Stopped", "נעצר"),
    interrupted: t("Interrupted", "נקטע"),
    unrecorded: t("No end recorded", "סיום השלב לא תועד"),
  };
}

function stepState(run, status) {
  if (["started", "retry"].includes(status) && !["queued", "running"].includes(run.status))
    return "unrecorded";
  return status ?? (run.plan.mode === "dynamic" && run.error?.code === "workflow_stalled" ? "blocked" : null);
}

// Derive the compact view from the same events and checkpoints as the full plan.
// A checkpoint records work on a step, never independent proof of delivery.
export function updatePlanStrip(strip, run, events, agents) {
  const nodes = run.plan?.nodes ?? [];
  const active = ["queued", "running"].includes(run.status);
  strip.hidden = !nodes.length || (nodes.length === 1 && !active);
  if (strip.hidden) return;
  const states = nodeStates(run, events);
  const phases = new Map([
    ["design", t("Inspect", "סקירה")], ["implementation", t("Build", "פיתוח")],
    ["verification", t("Test", "בדיקה")], ["delivery", t("Deliver", "מסירה")],
  ]);
  const labels = stepStatusLabels();
  const steps = nodes.map(node => {
    const state = stepState(run, states.get(node.id)) ?? (active ? "pending" : "unrecorded");
    const phase = run.strategy === "engineering" && phases.get(node.id);
    const label = phase || node.assigned_role || agentName(node.agent, agents, t);
    return {state, label};
  });
  // Keep long and parallel plans readable without implying serial dependencies.
  const rows = [];
  if (steps.length <= 4) rows.push(...steps);
  else {
    const groups = new Map();
    for (const {state, label} of steps) {
      if (!groups.has(state)) groups.set(state, []);
      groups.get(state).push(label);
    }
    for (const [state, names] of groups)
      rows.push({state, label: names.length === 1 ? names[0] : names.length + " " + (labels[state] || t("planned", "בתכנון"))});
  }
  const key = JSON.stringify(rows);
  if (strip.dataset.steps === key) return;
  strip.dataset.steps = key;
  strip.replaceChildren(...rows.map(({label, state}) => {
    const current = ["started", "retry"].includes(state);
    const symbol = state === "completed" ? "✓" : state === "failed" ? "×" : state === "skipped" ? "–"
      : state === "blocked" ? "!" : current ? "●" : state === "pending" ? "○" : "·";
    const description = label + " · " + (labels[state] || t("Planned", "מתוכנן"));
    return el("span", {class:"chat-step", "data-state":state, title:description,
      "aria-current":current ? "step" : null},
      el("span", {"aria-hidden":true}, symbol), el("bdi", {}, label),
      el("span", {class:"visually-hidden"}, " " + (labels[state] || t("Planned", "מתוכנן"))));
  }));
}

// Earlier receipts used the model's opinion as the criterion status.
function verificationRows(review, planned = []) {
  return (review.criteria ?? planned).map(row => row.method === "model" && row.status !== "unverified"
    ? { ...row, status: "unverified" } : row);
}

export function verificationSummary(review, compact = true) {
  if (!review) return "";
  if (review.status === "simulated") return compact ? t("Simulated checks", "אימות מדומה")
    : t("Simulated verification (Mock)", "אימות מדומה (Mock)");
  if (review.status === "passed") return t("Checks passed", "הבדיקות עברו");
  if (review.status !== "needs_review") return review.status;

  const rows = verificationRows(review);
  const failed = rows.filter((row) => row.status === "failed").length;
  const unverified = rows.filter((row) => row.status === "unverified").length;
  const counts = [];
  if (failed) {
    const label = failed === 1 ? t("1 failed check", "בדיקה אחת נכשלה")
      : t(`${failed} failed checks`, `${failed} בדיקות נכשלו`);
    counts.push(compact ? t(`${failed} failed`, failed === 1 ? "בדיקה נכשלה" : `${failed} נכשלו`) : label);
  }
  if (unverified) {
    const label = unverified === 1 ? t("1 criterion awaiting review", "תנאי אחד ממתין לבדיקה")
      : t(`${unverified} criteria awaiting review`, `${unverified} תנאים ממתינים לבדיקה`);
    counts.push(compact ? t(`${unverified} awaiting review`,
      unverified === 1 ? "תנאי לבדיקה" : `${unverified} תנאים לבדיקה`) : label);
  }
  return counts.join(" · ") || t("Needs review", "נדרשת בדיקה");
}

function checks(plan, review) {
  const rows = review ? verificationRows(review, plan.acceptance_criteria) : plan.acceptance_criteria;
  if (!rows.length && !review) return null;
  const criterionLabels = {
    passed: t("Passed", "עבר"),
    failed: t("Failed", "נכשל"),
    unverified: t("Unverified", "לא אומת"),
    pending: t("Pending", "בהמתנה"),
  };
  const firstStatus = rows[0]?.status;
  const sharedState = rows.length > 1 && Object.hasOwn(criterionLabels, firstStatus) &&
    rows.every((row) => row.status === firstStatus) ? firstStatus : null;
  const pendingNote = "This criterion still needs review.";
  const firstDetail = rows[0]?.detail;
  // Keep case-specific findings on their own rows, even when their text is identical.
  let sharedDetail = null;
  if (rows.length > 1 && builtInText.has(firstDetail) && rows.every((row) => row.detail === firstDetail))
    sharedDetail = firstDetail;
  else if (rows.filter((row) => row.detail === pendingNote).length > 1)
    sharedDetail = pendingNote;
  const title = el("span", { class: "plan-check-title" }, review
    ? t("Verification", "אימות התוצאה") : t("Acceptance criteria", "תנאי קבלה"));
  // A simulated or fallback review can differ from every individual criterion.
  const summaryShowsSharedState = review?.status === "needs_review"
    ? ["unverified", "failed"].includes(sharedState) : review?.status === "passed" && sharedState === "passed";
  let stateNote = null;
  if (sharedState && !summaryShowsSharedState) {
    stateNote = {
      passed: t("All criteria passed.", "כל התנאים עברו את הבדיקה."),
      failed: t("All criteria failed.", "כל התנאים נכשלו בבדיקה."),
      unverified: t("All criteria are unverified.", "כל התנאים ממתינים לאימות."),
    }[sharedState];
  }
  const count = el("span", { class: "plan-check-count" }, review ? verificationSummary(review, false)
    : t(`${rows.length} ${rows.length === 1 ? "criterion" : "criteria"}`,
      rows.length === 1 ? "תנאי אחד" : `${rows.length} תנאים`));
  if (!rows.length && !review.fallback)
    return el("div", { class: "plan-criteria plan-check-empty" }, title, count);
  return el(
    "details",
    { class: "plan-criteria", "data-plan-section": "criteria" },
    el("summary", {}, title, count),
    el("div", { class: "plan-check-body" },
      review?.fallback ? el("p", { class: "muted" },
        t("Used a fallback answer.", "נעשה שימוש בתשובת גיבוי.")) : null,
      stateNote ? el("p", { class: "plan-check-group-note" }, stateNote) : null,
      sharedDetail && !(sharedState === "unverified" && sharedDetail === pendingNote)
        ? el("p", { class: "muted", dir: "auto" }, sharedDetail === pendingNote
        ? t("Unverified criteria still need review.", "התנאים שסומנו כלא מאומתים עדיין דורשים בדיקה.")
        : localizeBuiltIn(sharedDetail)) : null,
      rows.length ? el("ul", { class: "plan-check-list", role: "list", "data-shared-state": sharedState,
        "aria-label": criterionLabels[sharedState] }, rows.map((row) =>
        el("li", { "data-state": row.status || "pending" },
          el("span", { class: "plan-check-description", dir: "auto" }, criterionText(row)),
          row.status && !sharedState ? el("small", { class: "plan-check-state" },
            criterionLabels[row.status] || row.status) : null,
          row.detail && row.detail !== sharedDetail && !(sharedState === "unverified" && row.detail === pendingNote)
            ? el("small", { class: "plan-check-detail", dir: "auto" }, localizeBuiltIn(row.detail)) : null,
          row.added?.length ? el("small", { class: "plan-check-detail" },
            t("Unsupported in answer", "ללא ביסוס בתשובה"), " · ", el("bdi", {}, row.added.join(", "))) : null,
          row.omitted?.length ? el("small", { class: "plan-check-detail" },
            t("Missing from answer", "חסר בתשובה"), " · ", el("bdi", {}, row.omitted.join(", "))) : null,
        ),
      )) : null,
    ),
  );
}

function evidence(sources) {
  if (!sources?.length) return null;
  return el(
    "details",
    { class: "plan-evidence", "data-plan-section": "sources" },
    el(
      "summary",
      {},
      t("Recorded evidence", "ממצאים שנשמרו"),
      ` (${sources.length})`,
    ),
    sources.map((item) =>
      el(
        "section",
        { class: "plan-source" },
        el("h4", { dir: "auto" }, item.title || item.id),
        el(
          "small",
          { class: "muted" },
          item.kind === "worker"
            ? t("Specialist finding", "ממצא של סוכן מומחה")
            : t("Project note", "הערת פרויקט"),
          " · ",
          el("bdi", {}, item.id),
          item.truncated ? t(" · Excerpt", " · קטע") : null,
        ),
        el("pre", { class: "report", dir: "auto" }, item.text),
      ),
    ),
  );
}

function workflowActivity(run, events) {
  const additions = [];
  const replans = events.filter(event => event.kind === "run.replanned");
  if (run.plan.revision) {
    const reason = replans.at(-1)?.detail.reason;
    additions.push(el("p", { class: "plan-team" },
      t("Revision", "גרסה"), " ", String(run.plan.revision + 1),
      reason ? [" · ", el("bdi", {}, localizeBuiltIn(reason))] : null));
  }
  additions.push(el("p", { class: "plan-team" },
    t("Parallel limit", "מגבלת מקביליות"), " ", String(run.plan.strategy.max_parallel)));
  const stalled = events.findLast(event => event.kind === "run.stalled")?.detail.reason;
  if (stalled) additions.push(el("p", { class: "plan-rationale" }, localizeBuiltIn(stalled)));
  return additions;
}

function workflowAssignment(node, run, events, named) {
  if (!node.assignment) return null;
  const kind = {
    contribution: t("Contribution", "תרומה"),
    review: t("Independent review", "ביקורת נפרדת"),
    repair: t("Recovery", "התאוששות"),
  };
  const models = [...new Set(events.filter(({ kind, detail }) =>
    kind === "model.call" && detail.node_id === node.id && detail.model).map(event => event.detail.model))];
  const attempts = Math.max(run.steps?.[node.id]?.attempts ?? 0,
    ...events.filter(({ kind, detail }) => kind === "node.started" && detail.node_id === node.id)
      .map(event => event.detail.attempt ?? 0));
  const when = node.trigger?.outcome === "failure" ? t("Runs if step fails", "מופעל אם השלב נכשל")
    : t("Runs if step succeeds", "מופעל אם השלב מצליח");
  return el("details", { class: "plan-assignment", "data-plan-section": "assignment-" + node.id },
    el("summary", {}, kind[node.purpose]),
    el("p", { dir: "auto" }, node.assignment.reason),
    el("p", {}, t("Expected evidence", "ממצא נדרש"), " · ", el("bdi", {}, node.assignment.success)),
    node.trigger ? el("p", {}, when, " ", el("bdi", {}, named.get(node.trigger.dependency))) : null,
    models.length ? el("p", {}, t("Models", "מודלים"), " · ", el("bdi", { class: "break" }, models.join(", "))) : null,
    el("p", {}, t("Max output tokens", "מגבלת טוקנים לתשובה"), " ", String(node.assignment.max_output_tokens),
      attempts > 1 ? [" · ", t("Attempts", "ניסיונות"), " ", String(attempts)] : null));
}

export function executionPlan(run, events, agents, caps, {compact = false} = {}) {
  if (!run.plan)
    return el(
      "p",
      { class: "muted" },
      t("No plan recorded yet.", "עדיין לא נשמרה תוכנית."),
    );

  const { plan } = run;
  const dynamic = plan.mode === "dynamic" && plan.version === 2;
  const states = nodeStates(run, events);
  const trace = groupTrace(events);
  const completeStates = dynamic ? ["completed", "failed", "skipped"] : ["completed"];
  const completed = plan.nodes.filter(node => completeStates.includes(states.get(node.id))).length;
  const progress = dynamic
    ? t(`${completed} of ${plan.nodes.length} finished`, `${completed} מתוך ${plan.nodes.length} הסתיימו`)
    : t(`${completed} of ${plan.nodes.length} complete`, `${completed} מתוך ${plan.nodes.length} הושלמו`);
  const fallback = run.mode === "dynamic" && !dynamic
    ? events.findLast(event => event.kind === "plan.fallback")?.detail.reason : null;
  const named = new Map(
    plan.nodes.map((node, index) => [node.id, String(index + 1)]),
  );
  const title = new Map(plan.nodes.map(node => [node.id, node.assigned_role || agentName(node.agent, agents, t)]));
  const runTrace = [...trace.entries()].filter(([id]) => !named.has(id)).flatMap(([, activity]) => activity)
    .sort((a, b) => a.id - b.id);
  const overlaps = concurrentPairs(trace, [...named.keys()]);
  const applied = events.find(event => event.kind === "runtime.policy" && event.detail?.applied === true)?.detail;
  const overview = [
    applied && el("p", {class:"plan-rationale"}, t("Approved strategy used", "הופעלה אסטרטגיה מאושרת"), " · ",
      el("bdi", {class:"break"}, applied.id)),
    dynamic ? workflowActivity(run, events) : plannedTeam(t, run, caps),
    runUsage(run, events, t),
    fallback ? el("p", { class: "plan-rationale" }, localizeBuiltIn(fallback)) : null,
    plan.rationale ? el("p", { class: "plan-rationale", dir: "auto" }, rationaleText(plan.rationale)) : null,
  ];
  const stepLabels = stepStatusLabels();
  return el(
    "div",
    { class: "plan-content" },
    el("div", { class: "plan-intro" },
      el("div", { class: "plan-overview" },
        el("p", { class: "plan-mode" }, modeLabels()[run.strategy] || modeLabels()[plan.mode] || plan.mode),
        plan.nodes.length > 1 ? el("span", {
          class: "plan-count", role: "progressbar",
          "aria-label": t("Plan completion", "התקדמות התוכנית"),
          "aria-valuemin": 0, "aria-valuenow": completed, "aria-valuemax": plan.nodes.length,
        }, progress) : null,
      ),
      compact && overview.flat().some(Boolean)
        ? el("details", {class: "plan-run-metadata", "data-plan-section": "run-metadata"},
          el("summary", {}, t("Run information", "מידע על ההרצה")), overview)
        : overview,
      recordedActivity(runTrace, t, "run-overview"),
      observedParallel(overlaps, id => title.get(id), t),
    ),
    el(
      "ol",
      { class: "plan-steps", role: "list", "aria-label": t("Plan steps", "שלבי התוכנית") },
      plan.nodes.map((node, index) => {
        const agent = title.get(node.id);
        const activity = trace.get(node.id) ?? [];
        const state = stepState(run, states.get(node.id));
        const metadata = [
          node.dependencies.length
            ? el(
                "small",
                { class: "muted" },
                t("Depends on steps", "תלוי בשלבים"),
                " ",
                el(
                  "bdi",
                  {},
                  node.dependencies.map((id) => named.get(id) || id).join(", "),
                ),
              )
            : null,
          node.capabilities.length
            ? el(
                "div", {class:"plan-capability-set"},
                el("small", {class:"muted"}, t("Planned capabilities", "יכולות מתוכננות")),
                el("ul", {class:"plan-capabilities"},
                  node.capabilities.map((name) => el("li", { dir: "ltr" }, name))),
              )
            : null,
        ];
        return el(
          "li",
          { "data-state": state || "pending" },
          el("span", { class: "plan-marker", "aria-hidden": true }),
          el("div", { class: "plan-step-body" },
            el(
              "div",
              { class: "plan-step-heading" },
              el("strong", { dir: "auto" },
                plan.nodes.length > 1 ? [el("bdi", { class: "plan-step-number" }, `${index + 1}.`), " "] : null,
                agent),
              el("small", { class: "plan-step-state" }, stepLabels[state] || t("Planned", "מתוכנן")),
            ),
            el("p", { class: "plan-objective", dir: "auto" }, localizeBuiltIn(node.objective)),
            compact && metadata.some(Boolean)
              ? el("details", {class: "plan-step-metadata", "data-plan-section": "step-metadata-" + node.id},
                el("summary", {}, t("Requirements", "דרישות")), metadata)
              : metadata,
            dynamic ? workflowAssignment(node, run, activity, named) : null,
            recordedActivity(activity, t, node.id),
          ),
        );
      }),
    ),
    checks(plan, run.result?.verification),
    engineeringFailure(events),
    engineeringDelivery(run.result, {withDeliveryLinks: !compact || run.status !== "completed"}),
    evidence(run.result?.sources),
  );
}

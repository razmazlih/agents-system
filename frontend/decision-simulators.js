import { sectionSwitch } from "./tool-panels.js";
import { el } from "./dom.js";
import { visualKpis } from "./visualization.js";

const taskCount = {
  label: ["Expected tasks", "מספר משימות צפוי"],
  initial: 1000, min: 0, max: 10_000_000, sliderMax: 20_000, digits: 0,
};

function dollars(label, initial, sliderMax, { min = 0, max = 10_000_000, sliderMin = min, digits = 2 } = {}) {
  return { label, initial, min, max, sliderMin, sliderMax, digits, unit: "USD" };
}

function percent(label, initial) {
  return { label, initial, min: 0, max: 100, sliderMax: 100, digits: 1, unit: "%" };
}

const learningFields = {
  experimentCost: dollars(["Learning experiment cost", "עלות ניסויי למידה"], 100, 1000),
  savingPerTask: dollars(["Net saving per future task", "חיסכון נקי למשימה עתידית"], 0.05, 1,
    { min: -10_000, max: 10_000, sliderMin: -1, digits: 4 }),
  tasks: { ...taskCount, initial: 3000 },
};

const hardwareFields = {
  purchaseCost: dollars(["Purchase cost", "עלות רכישה"], 1800, 10_000),
  monthlyCloudCost: dollars(["Alternative monthly cloud cost", "עלות ענן חודשית חלופית"], 180, 1000),
  monthlyOperatingCost: dollars(["Monthly electricity and operating cost", "עלות חודשית לחשמל ולתפעול"], 55, 1000),
};

const fallbackFields = {
  relaySuccess: percent(["Relay success rate", "שיעור הצלחה של Relay"], 70),
  relayCost: dollars(["Cost per Relay attempt", "עלות לניסיון של Relay"], 0.03, 1, { digits: 4 }),
  failureDetection: percent(["Detection among Relay failures", "שיעור זיהוי מתוך כשלי Relay"], 90),
  falsePositive: percent(["False alarms among Relay successes", "שיעור אזעקות שווא מתוך הצלחות Relay"], 5),
  fallbackSuccess: percent(["Fallback success on detected failures", "הצלחת הגיבוי מתוך הכשלים שזוהו"], 80),
  fallbackCost: dollars(["Cost per fallback attempt", "עלות לניסיון גיבוי"], 0.2, 2, { digits: 4 }),
  tasks: taskCount,
};

function validAssumption(value, spec) {
  return Number.isFinite(value) && value >= spec.min && value <= spec.max
    && value === Number(value.toFixed(spec.digits));
}

function validAssumptions(values, fields) {
  return values != null && Object.entries(fields).every(([key, spec]) => validAssumption(values[key], spec));
}

export function calculateLearning(values) {
  if (!validAssumptions(values, learningFields)) return null;
  const { experimentCost, savingPerTask, tasks } = values;
  // Work in ten-thousandths of USD to find the first whole task that breaks even.
  const experimentUnits = Math.round(experimentCost * 10_000);
  const savingUnits = Math.round(savingPerTask * 10_000);
  const grossUnits = savingUnits * tasks || 0;
  const breakEvenTasks = experimentUnits === 0 && savingUnits >= 0 ? 0
    : savingUnits > 0 ? Math.ceil(experimentUnits / savingUnits) : null;
  return { breakEvenTasks, grossSaving: grossUnits / 10_000, netSaving: (grossUnits - experimentUnits) / 10_000 };
}

export function calculateHardware(values) {
  if (!validAssumptions(values, hardwareFields)) return null;
  const { purchaseCost, monthlyCloudCost, monthlyOperatingCost } = values;
  const monthlySavings = (Math.round(monthlyCloudCost * 100) - Math.round(monthlyOperatingCost * 100)) / 100;
  const paybackMonths = purchaseCost === 0 && monthlySavings >= 0 ? 0
    : monthlySavings > 0 ? purchaseCost / monthlySavings : null;
  return { monthlySavings, paybackMonths };
}

export function calculateFallback(values) {
  if (!validAssumptions(values, fallbackFields)) return null;
  const { relaySuccess, relayCost, failureDetection, falsePositive, fallbackSuccess, fallbackCost, tasks } = values;
  // Rates are entered in tenths of a percentage point. Scale them as whole counts
  // per thousand so that the fully successful and fully failed cases stay exact.
  const successful = Math.round(relaySuccess * 10);
  const detectedFailures = (1000 - successful) * Math.round(failureDetection * 10);
  const falseAlarms = successful * Math.round(falsePositive * 10);
  const fallbackRate = (detectedFailures + falseAlarms) / 1_000_000;
  const combinedSuccess = (successful * 1_000_000 + detectedFailures * Math.round(fallbackSuccess * 10)) / 1_000_000_000;
  const costPerTask = relayCost + fallbackRate * fallbackCost;
  return {
    fallbackRate, combinedSuccess, costPerTask,
    totalCost: costPerTask * tasks,
    costPerSuccessfulTask: combinedSuccess > 0 ? costPerTask / combinedSuccess : null,
  };
}

const scenarios = {
  learning: {
    title: ["Learning economics", "כדאיות הלמידה"],
    fields: learningFields,
    calculate: calculateLearning,
    metrics: [
      ["breakEvenTasks", "integer", ["Tasks to break even", "משימות עד נקודת האיזון"]],
      ["grossSaving", "money", ["Cumulative saving", "חיסכון מצטבר"]],
      ["netSaving", "money", ["Net saving after experiments", "חיסכון נקי לאחר הניסויים"]],
    ],
    notes: [
      ["Cumulative saving = net saving per task × expected tasks.",
        "חיסכון מצטבר = חיסכון נקי למשימה × מספר המשימות הצפוי."],
      ["Net saving = cumulative saving − experiment cost.",
        "חיסכון נקי = חיסכון מצטבר פחות עלות הניסויים."],
      ["Break-even tasks = experiment cost ÷ saving per task, rounded up to a whole task. Positive experiment costs cannot be recovered without positive savings.",
        "נקודת האיזון = עלות הניסויים חלקי החיסכון למשימה, בעיגול כלפי מעלה. כשיש עלות לניסויים, נדרש חיסכון חיובי כדי לכסות אותה."],
      ["The scenario assumes the same saving on every future task.",
        "התרחיש מניח חיסכון זהה בכל משימה עתידית."],
    ],
  },
  hardware: {
    title: ["Hardware payback", "כדאיות רכישת חומרה"],
    fields: hardwareFields,
    calculate: calculateHardware,
    metrics: [
      ["monthlySavings", "money", ["Monthly saving", "חיסכון חודשי"]],
      ["paybackMonths", "months", ["Payback time", "זמן החזר השקעה"]],
    ],
    notes: [
      ["Monthly saving = equivalent monthly cloud cost − monthly electricity and operating cost.",
        "חיסכון חודשי = עלות חודשית מקבילה בענן פחות עלויות החשמל והתפעול לחודש."],
      ["Payback months = purchase cost ÷ positive monthly saving.",
        "זמן ההחזר בחודשים = עלות הרכישה חלקי החיסכון החודשי, כאשר החיסכון חיובי."],
      ["Assumes equivalent workload capacity and constant monthly costs. Financing and resale value are outside this calculation.",
        "התרחיש מניח קיבולת שוות ערך לעומס העבודה ועלויות חודשיות קבועות. החישוב אינו כולל מימון או שווי מכירה עתידי."],
    ],
  },
  fallback: {
    title: ["Relay with a fallback", "Relay עם מערכת גיבוי"],
    fields: fallbackFields,
    calculate: calculateFallback,
    metrics: [
      ["combinedSuccess", "rate", ["Combined success rate", "שיעור הצלחה משולב"]],
      ["costPerSuccessfulTask", "successCost", ["Cost per successful task", "עלות למשימה מוצלחת"]],
      ["fallbackRate", "rate", ["Tasks sent to fallback", "שיעור משימות שנשלחות לגיבוי"]],
      ["costPerTask", "money", ["Cost per incoming task", "עלות למשימה נכנסת"]],
      ["totalCost", "money", ["Expected total cost", "עלות כוללת צפויה"]],
    ],
    notes: [
      ["Detected failures = Relay failure rate × detection rate. False alarms = Relay success rate × false-alarm rate. The fallback receives both groups.",
        "כשלים שזוהו = שיעור הכשל של Relay × שיעור זיהוי הכשלים. אזעקות שווא = שיעור ההצלחה של Relay × שיעור אזעקות השווא. שתי הקבוצות נשלחות לגיבוי."],
      ["Combined success = Relay success + detected failures × fallback success on those failures. A false alarm incurs cost but keeps the successful Relay result.",
        "הצלחה משולבת = שיעור ההצלחה של Relay ועוד שיעור הכשלים שזוהו כפול שיעור ההצלחה של הגיבוי באותם כשלים. אזעקת שווא מוסיפה עלות והתוצאה המוצלחת של Relay נשמרת."],
      ["Cost per incoming task = Relay attempt cost + fallback rate × fallback attempt cost. Total cost multiplies by expected tasks. Cost per success divides cost per incoming task by combined success.",
        "עלות למשימה נכנסת = עלות ניסיון של Relay ועוד שיעור המשימות שנשלחות לגיבוי כפול עלות ניסיון גיבוי. העלות הכוללת מכפילה במספר המשימות הצפוי. עלות למשימה מוצלחת מחלקת את העלות למשימה נכנסת בשיעור ההצלחה המשולב."],
      ["Assumes a single Relay attempt and at most one fallback attempt per task. Per-task rates model future tasks even if the projected task count is zero.",
        "התרחיש מניח ניסיון אחד של Relay ולכל היותר ניסיון גיבוי אחד למשימה. המדדים למשימה מתארים משימות עתידיות גם כשמספר המשימות הצפוי הוא אפס."],
    ],
  },
};

function assumptionControl(key, spec, t, update, saved) {
  const { initial, min, max, sliderMin = min, sliderMax, digits, label, unit } = spec;
  const title = t(...label);
  const caption = unit ? title + " (" + unit + ")" : title;
  const step = digits ? "0." + "0".repeat(digits - 1) + "1" : "1";
  const numeric = el("input", {
    type: "number", dir: "ltr", min, max, step, value: saved[key] ?? initial, required: true,
    "data-decision-assumption": key,
  });
  const range = el("input", {
    type: "range", min: sliderMin, max: sliderMax, step, value: initial,
    "aria-label": caption + t(" slider", " — מחוון"),
  });
  const syncSlider = () => {
    const value = numeric.valueAsNumber;
    if (validAssumption(value, spec)) {
      range.min = Math.min(sliderMin, value);
      range.max = Math.max(sliderMax, value);
      range.value = String(value);
    }
  };
  syncSlider();
  numeric.addEventListener("input", () => {
    saved[key] = numeric.value;
    syncSlider();
    update();
  });
  range.addEventListener("input", () => {
    saved[key] = numeric.value = range.value;
    update();
  });
  return { numeric, element: el("div", { class: "decision-simulators__field" },
    el("label", {}, caption, numeric), range) };
}

function resultFormatter(locale, t) {
  const integer = new Intl.NumberFormat(locale);
  const currency = new Intl.NumberFormat(locale, { style: "currency", currency: "USD", maximumFractionDigits: 6 });
  const tinyCurrency = new Intl.NumberFormat(locale, { style: "currency", currency: "USD", maximumFractionDigits: 10 });
  const money = value => value !== 0 && Math.abs(value) < 0.000001 ? tinyCurrency.format(value) : currency.format(value || 0);
  const months = new Intl.NumberFormat(locale, {
    style: "unit", unit: "month", unitDisplay: "long", maximumFractionDigits: 3,
  });
  const rate = new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 7 });
  return (kind, value) => {
    if (kind === "integer") return value === null ? t("No break-even", "אין נקודת איזון") : integer.format(value);
    if (kind === "months") {
      if (value === null) return t("No payback", "אין החזר השקעה");
      if (value > 0 && value < 0.001) return t("Less than ", "פחות מ־") + months.format(0.001);
      return months.format(value || 0);
    }
    if (kind === "rate") return rate.format(value);
    return value === null ? "—" : money(value);
  };
}

export function renderDecisionSimulator(id, { language = document.documentElement.lang, saved = {} } = {}) {
  if (!Object.hasOwn(scenarios, id)) return null;
  const he = language === "he";
  const t = (en, hebrew) => he ? hebrew : en;
  const { title, fields, calculate, metrics, notes } = scenarios[id];
  const locale = he ? "he-IL" : "en-US";
  const format = resultFormatter(locale, t);
  const formatLimit = new Intl.NumberFormat(locale).format;
  const results = el("div", { class: "decision-simulators__results", "data-decision-results": id, "aria-live": "polite" });
  const update = () => {
    const values = {};
    let invalidField = null;
    controls.forEach(([key, spec, control]) => {
      const value = control.numeric.valueAsNumber;
      values[key] = value;
      const valid = validAssumption(value, spec);
      if (valid) control.numeric.removeAttribute("aria-invalid");
      else {
        control.numeric.setAttribute("aria-invalid", "true");
        invalidField ??= spec;
      }
    });
    const result = calculate(values);
    if (invalidField) {
      const { label, min, max, digits } = invalidField;
      const name = t(...label);
      const low = formatLimit(min);
      const high = formatLimit(max);
      results.replaceChildren(el("p", { class: "muted" }, digits
        ? t(`${name} must be between ${low} and ${high}, with at most ${digits} decimal places.`,
          `בשדה ״${name}״ יש להזין מספר בין ${low} ל־${high} עם עד ${digits} ספרות אחרי הנקודה.`)
        : t(`${name} must be a whole number between ${low} and ${high}.`,
          `בשדה ״${name}״ יש להזין מספר שלם בין ${low} ל־${high}.`)));
      return;
    }
    const conclusion = id === "learning" ?
      (result.netSaving >= 0
        ? t("Expected savings cover the experiment.", "החיסכון הצפוי מכסה את עלות הניסוי.")
        : t("Expected savings fall short of the experiment cost.", "החיסכון הצפוי אינו מכסה את עלות הניסוי.")) :
      id === "hardware" && result.paybackMonths === null ?
        t("These monthly costs leave no path to payback.", "לפי העלויות החודשיות האלה אין החזר על ההשקעה.") : null;
    results.replaceChildren(visualKpis(metrics.map(([key, kind, label]) => ({
      label: t(...label), value: format(kind, result[key]),
      detail: kind === "successCost" && result[key] === null
        ? t("Undefined at 0% success", "לא מוגדר ב־0% הצלחה") : undefined,
    }))));
    if (conclusion) results.append(el("p", {class:"intelligence-callout"}, conclusion));
  };
  const controls = Object.entries(fields).map(([key, spec]) => [key, spec, assumptionControl(key, spec, t, update, saved)]);
  update();
  return el("section", { class: "panel decision-simulators__scenario", "data-decision-simulator": id,
    lang: he ? "he" : "en", dir: he ? "rtl" : "ltr" },
    el("h3", {}, t(...title)),
    el("p", { class: "muted" }, t("Simulation with editable example assumptions · USD",
      "סימולציה עם הנחות לדוגמה שאפשר לערוך · דולר ארה״ב")),
    el("div", { class: "decision-simulators__inputs" }, controls.map(([, , control]) => control.element)),
    results,
    el("details", { class: "note" }, el("summary", {}, t("Formulas and assumptions", "נוסחאות והנחות")),
      el("ul", {}, notes.map(row => el("li", {}, t(...row))))));
}

export function mountDecisionSimulators(root, options) {
  const language = options?.language ?? document.documentElement.lang;
  const saved = options?.saved ?? {};
  const labels = language === "he" ? ["למידה", "חומרה", "גיבוי"] : ["Learning", "Hardware", "Fallback"];
  const panels = Object.keys(scenarios).map((id, i) => [
    id, labels[i], renderDecisionSimulator(id, {language, saved:(saved[id] ??= {})}),
  ]);
  const section = el("section", {class:"decision-simulators"},
    sectionSwitch(language === "he" ? "סימולטורים לקבלת החלטות" : "Decision simulators",
      panels, saved.scenario, key => { saved.scenario = key; }));
  root.append(section);
  return section;
}

import { el, field } from "./dom.js";

const families = {
  1: ["Profitability", "רווחיות"], 2: ["Document history", "היסטוריית מסמכים"],
  3: ["Work scheduling", "תזמון עבודה"], 4: ["Business risk", "סיכון עסקי"],
  5: ["Decisions with missing data", "החלטות עם מידע חסר"], 6: ["Product availability", "זמינות מוצרים"],
  7: ["Release compatibility", "תאימות גרסאות"], 8: ["Conflicting sources", "מקורות סותרים"],
  9: ["Multi-source research", "מחקר מרובה מקורות"], 10: ["Research gaps", "פערי מידע במחקר"],
};

export function strategySelection(t, getRoutes, signal) {
  const title = t("Approved strategy (when compatible)", "אסטרטגיה מאושרת בתנאים תואמים");
  const select = el("select", {"aria-label":title});
  const element = field(title, select);
  element.hidden = true;
  let routes = [], eligible = false, requested = false;

  function sync(allow, refresh = false) {
    const entering = allow && !eligible;
    eligible = allow;
    if (!allow) select.value = "";
    element.hidden = !eligible || !routes.length;
    if (eligible && (entering || refresh)) void load();
  }
  async function load() {
    if (requested) return;
    requested = true;
    try {
      const packet = await getRoutes(signal);
      if (signal.aborted) return;
      const selected = select.value;
      routes = packet.strategies.filter(row => Object.hasOwn(families, row.family) && ["en","he"].includes(row.language));
      select.replaceChildren(el("option", {value:""}, t("Default planning", "תכנון רגיל")), ...routes.map(row =>
        el("option", {value:row.family + "-" + row.language}, t(...families[row.family]), " · ",
          row.language === "he" ? t("Hebrew", "עברית") : t("English", "אנגלית"))));
      select.value = [...select.options].some(option => option.value === selected) ? selected : "";
      element.hidden = !eligible || !routes.length;
    } catch {
      routes = [];
      select.replaceChildren();
      element.hidden = true;
    } finally {
      requested = false;
    }
  }
  function selection() {
    return eligible && routes.find(row => select.value === row.family + "-" + row.language);
  }
  return {element, sync, selection};
}

import { el } from "./dom.js";
import { t } from "./app.js";

// The server projects the immutable grant for display. Decisions still use the receipt id.
export function researchReview(scope, expiry, request) {
  const row = (label, entries, dir = "auto") => el("div", {class:"review-row"},
    el("strong", {}, label), entries.map((value, i) =>
      [i ? " · " : " ", el("bdi", {dir}, value)]));
  const reads = [];
  if (scope.pages) reads.push(t(`Up to ${scope.pages} public HTTPS results`, `עד ${scope.pages} תוצאות HTTPS ציבוריות`));
  if (scope.weather) reads.push(t("city name and city coordinates sent to Open-Meteo", "שליחת שם העיר והקואורדינטות שלה ל־Open-Meteo"));
  if (scope.articles) reads.push(t(`up to ${scope.articles} Wikipedia articles`, `עד ${scope.articles} ערכי ויקיפדיה`));
  if (scope.links) reads.push(t(`up to ${scope.links} linked pages within ${scope.depth} levels`,
    `עד ${scope.links} דפים מקושרים בעומק ${scope.depth} רמות`));
  if (scope.redirects) reads.push(t("up to two same-site redirects per result", "עד שתי הפניות באותו אתר לכל תוצאה"));
  if (scope.citations) reads.push(t("publisher links from Wikipedia", "קישורי מקורות מוויקיפדיה"));
  if (scope.recovery) reads.push(t(`up to ${scope.recovery} replacement requests if reads fail`,
    `עד ${scope.recovery} בקשות חלופיות אם הקריאה נכשלת`));
  return el("div", {class:"research-review"},
    el("div", {class:"review-data"},
      scope.urls ? row(t("Public links to open", "קישורים ציבוריים לפתיחה"), scope.urls, "ltr") : [
        row(t("Search terms that may be sent", "מונחי החיפוש שעשויים להישלח"), scope.queries),
        scope.hosts.length ? row(t("External services", "שירותים חיצוניים"), scope.hosts, "ltr") : null,
        scope.other.length ? row(t("Additional scope", "הרשאות ויעדים נוספים"), scope.other) : null,
        reads.length ? row(t("Allowed reads", "קריאה מותרת"), reads) : null,
      ]),
    el("p", {}, t("Approval allows one check to verify the answer and save a report in this project. Rejection stops the check before anything is sent.",
      "אישור יאפשר בדיקה חד־פעמית לאימות התשובה ושמירת דוח בפרויקט. דחייה תעצור את הבדיקה לפני שליחת מידע.")),
    el("div", {class:"review-meta"},
      el("details", {class:"review-technical"},
        el("summary", {}, t("Exact request and permissions", "פרטי הבקשה וההרשאות")), request),
      el("span", {class:"muted"}, t("Expires ", "בתוקף עד "), el("bdi", {}, expiry))));
}

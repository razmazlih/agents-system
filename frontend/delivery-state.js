// Status belongs to the run receipt. Links can be missing, renewed or
// historical and their presence alone is not evidence of verification.
export function deliveryState(run, t) {
  const {result, status} = run;
  const completion = run.completion?.status ?? result?.completion?.status;
  if (status === "failed" || completion === "blocked")
    return ["failed", t("Execution blocked", "הביצוע חסום")];
  if (status === "running" || status === "queued")
    return ["running", t("Preparing deliverable", "מכין תוצר")];
  if (status !== "completed") return ["inactive", t("No deliverable available", "אין תוצר זמין")];
  if (completion === "project_conflict")
    return ["waiting", t("Saved separately. The project changed.", "נשמר בנפרד עקב שינוי בפרויקט.")];
  if (completion === "partial") return ["waiting", t("Partially completed", "הביצוע הושלם חלקית")];
  if (completion === "unverified") return ["waiting", t("Work unverified", "הביצוע טרם אומת")];
  if (result?.repository?.adoption?.candidate_id || result?.application?.candidate_revision)
    return ["review", t("Candidate available for review", "תוצר זמין לסקירה")];
  if (result?.simulated || result?.verification?.status === "simulated")
    return ["waiting", t("Simulated checks", "אימות מדומה")];
  if (completion === "waiting_for_delivery")
    return ["waiting", t("Verified · links pending", "הפרויקט אומת · ממתינים לקישורים")];
  if (completion === "verified_checks") return ["passed", t("Tests passed", "הבדיקות עברו")];
  if (completion === "verified" && result?.delivery)
    return ["verified", t("Verified project", "פרויקט מאומת")];
  return result?.delivery
    ? ["waiting", t("Verification not reported", "לא דווח על אימות")]
    : ["inactive", t("No deliverable available", "אין תוצר זמין")];
}

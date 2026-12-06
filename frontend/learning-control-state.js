// Read only fields actually reported by the active Coordinator.
const statuses = new Set(["off", "stopping", "starting", "offline", "waiting_quota", "blocked", "running", "idle"]);

export function learningControlState(control, policy) {
  const reported = control?.status;
  const status = statuses.has(reported) ? reported : reported == null ? "unreported" : "unknown";
  const model = typeof control?.model === "string" && control.model.trim() ? control.model.trim() : null;
  const enabled = typeof control?.enabled === "boolean" ? control.enabled : null;
  const canChange = statuses.has(status) && enabled !== null &&
    Number.isSafeInteger(policy?.generation) && policy.generation >= 0;
  return {status, model, enabled, canChange};
}

// Disposable hosted pilot. UI-owned IDs identify this tab's turns, not a privacy boundary.
const idPattern = /^[a-zA-Z0-9_-]{1,96}$/;
const digestPattern = /^sha256:[a-f0-9]{64}$/;
export const activeChatStates = new Set(["queued", "leased", "running"]);

export function authorizedHostedChatProject({hosted, admin, pilot, project, permissions}) {
  if (hosted !== true || admin !== false || pilot?.synthetic_only !== true ||
      !Array.isArray(permissions) || !permissions.includes("submit") ||
      typeof project !== "string" || !idPattern.test(project) || pilot.project_id !== project) return null;
  return pilot.project_id;
}

export function hostedChatTaskPath(project, admin, isolatedProject) {
  if (typeof project !== "string" || !idPattern.test(project) || project !== isolatedProject) return null;
  return (admin ? "cluster/projects/" : "cluster/member/projects/") + encodeURIComponent(project) + "/tasks";
}

export function hostedChatRequest({text, previousTaskID, worker, model, requestKey}) {
  const input = text.trim();
  if (!input || Array.from(input).length > 2000 || input.includes("\0") ||
      !idPattern.test(worker ?? "") || !digestPattern.test(model ?? "") || !idPattern.test(requestKey ?? "")) return null;
  if (previousTaskID != null && (typeof previousTaskID !== "string" || !idPattern.test(previousTaskID))) return null;
  return {request_key:requestKey,kind:"prompt",
    payload:{prompt:input,...(previousTaskID && {include_dependencies:true})},
    ...(previousTaskID && {dependencies:[previousTaskID]}),
    requirements:{worker_id:worker,model_digest:model},max_attempts:1};
}

export function hostedChatTaskID(task) {
  return typeof task?.id === "string" && idPattern.test(task.id) ? task.id : null;
}

export function hostedChatResult(task, taskID, body, admin) {
  if (task?.id !== taskID || (!admin && task?.owned !== true)) return {status:"denied"};
  if (activeChatStates.has(task.status)) return {status:task.status, reason:task.waiting_reason};
  if (task.status !== "succeeded") return {status:"failed"};
  const {worker_id:worker,model_digest:model} = body.requirements;
  const result = task.result;
  if (task.worker_id !== worker || result?.model_digest !== model ||
      (task.selected_model?.digest && task.selected_model.digest !== model) ||
      typeof result?.answer !== "string" || !result.answer.trim() ||
      new TextEncoder().encode(result.answer).length > 32768 || result.answer.includes("\0")) {
    return {status:"unverified"};
  }
  return {status:"succeeded",answer:result.answer,receipt:{taskID,worker,model,truncated:result.truncated === true}};
}

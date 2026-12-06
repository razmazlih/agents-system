// Build a copyable command using only validated public identifiers; never a bearer.
const workerPattern = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const clusterPattern = /^[a-f0-9]{32}$/;
export function learningSetupCommand(origin, worker, cluster) {
  let url;
  try { url = new URL(origin); } catch { return null; }
  if (url.protocol !== "https:" || origin !== url.origin ||
      !/^[a-z0-9.-]+$/.test(url.hostname) || (url.hostname === "localhost" || url.hostname.startsWith("127.")) ||
      !workerPattern.test(worker ?? "") || !clusterPattern.test(cluster ?? "")) return null;
  return `python -m scripts.learning_worker_setup install --origin ${url.origin} --worker-id ${worker} --cluster-id ${cluster}`;
}

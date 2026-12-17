import { brokerLink, button, el, field } from "./dom.js";
import { api, t } from "./app.js";
import { chatError } from "./chat-research.js";

export function engineeringRequest(project, endpoint, operation, args, signal, approval) {
  return api("projects/" + encodeURIComponent(project) + "/engineering/" + endpoint,
    "POST", { operation, arguments: args, ...(approval ? { approval } : {}) }, signal);
}

function previewLink(record) {
  const service = record.service;
  const label = service?.status === "waiting_for_capacity"
    ? t("Check preview status", "בדיקת מצב התצוגה")
    : service?.transport === "private_loopback"
      ? t("Open private API", "פתיחת API פרטי")
      : t("Open local preview", "פתיחת תצוגה מקומית");
  return brokerLink(record.preview_url, "p", label);
}

export function downloadLink(record) {
  return brokerLink(record.download_url, "d", t("Download project ZIP", "הורדת הפרויקט כ־ZIP"));
}

function waitingForPreview(service) {
  return service?.status === "waiting_for_capacity"
    ? t("The preview is waiting for an available runtime.", "התצוגה ממתינה למשאבי הרצה פנויים.")
    : "";
}

function serviceDescription(service) {
  if (!service) return "";
  if (service.status === "ready_to_start") return t(
    "Opening the preview starts its server.", "פתיחת התצוגה מפעילה את השרת.",
  );
  return waitingForPreview(service) || (service.transport === "private_loopback"
    ? t("The private API runs for a limited session on the execution host.",
      "ה־API הפרטי פועל לזמן מוגבל במחשב שמריץ את שירות הביצוע.")
    : t("The running app is available for a limited session.", "האפליקציה זמינה לזמן מוגבל."));
}

export function workspaceFiles(path, signal, verified) {
  const label = verified ? t("Open verified project files", "פתיחת קובצי הפרויקט המאומתים")
    : t("Open project files", "פתיחת קובצי הפרויקט");
  const name = t("Source file", "קובץ מקור");
  const files = el("select", { dir: "ltr" });
  const content = el("pre", { dir: "ltr", tabindex: 0, "aria-label": name, hidden: true });
  const notice = el("p", { class: "muted", role: "status", hidden: true });
  const source = field(name, files);
  source.hidden = true;
  const details = el("details", { class: "chat-delivery-files" }, el("summary", {}, label), source, notice, content);
  const status = (value) => {
    notice.textContent = value;
    notice.hidden = !value;
  };
  let loaded = false;
  let reading = 0;
  const get = (file) => api(path + "/files" + (file ? "?path=" + encodeURIComponent(file) : ""),
    "GET", undefined, signal, {localErrors: true});
  async function read() {
    const current = ++reading;
    content.hidden = true;
    status(t("Loading file…", "הקובץ בטעינה…"));
    try {
      const {files: [file]} = await get(files.value);
      if (current !== reading) return;
      content.textContent = file.content || "";
      content.hidden = file.binary === true;
      status(file.binary ? t("Download this binary file in the project ZIP.", "אפשר להוריד את הקובץ הבינארי בארכיון הפרויקט.")
        : file.truncated ? t("The ZIP contains the full file.", "הקובץ המלא נמצא בארכיון הפרויקט.") : "");
    } catch (error) {
      if (current === reading && !signal?.aborted) status(chatError(error));
    }
  }
  files.addEventListener("change", read);
  details.addEventListener("toggle", async () => {
    if (!details.open || loaded) return;
    loaded = true;
    status(t("Loading files…", "הקבצים בטעינה…"));
    try {
      const manifest = await get();
      files.replaceChildren(...manifest.files.map(row => el("option", { value: row.path }, row.path)));
      source.hidden = false;
      await read();
    } catch (error) {
      if (!signal?.aborted) status(chatError(error));
      loaded = false;
    }
  });
  return details;
}

export function engineeringDeliveryLinks(result, {workspacePath, signal, verified = false, refreshReceipt} = {}) {
  const delivery = result?.delivery;
  if (!delivery || !result?.engineering) return null;
  const retained = delivery.revision && workspacePath;
  let pending = !!retained && delivery.status === "waiting_for_delivery";
  const notice = el("small", { class: "muted", role: "status", hidden: true });
  const serviceNote = el("small", { class: "muted", role: "status", hidden: !delivery.service },
    serviceDescription(delivery.service));
  let resolving = false;
  const links = (record, allowDirectOpen = false) => {
    const preview = previewLink(record);
    if (preview && retained) {
      preview.addEventListener("click", event => {
        if (allowDirectOpen) {
          allowDirectOpen = false;
          return;
        }
        event.preventDefault();
        if (resolving || signal?.aborted) return;
        // Reserve the tab in the original activation so refresh can be asynchronous.
        const tab = window.open("about:blank", "_blank");
        if (tab) tab.opener = null;
        void renewLinks("preview", tab);
      });
    }
    const download = downloadLink(record);
    if (download && retained) {
      download.addEventListener("click", event => {
        event.preventDefault();
        void renewLinks("download");
      });
    }
    return [download, preview].filter(Boolean);
  };
  const existing = links(delivery);
  if (!existing.length && !pending) return null;
  const downloads = el("span", { class: "row" }, existing);
  const renew = retained ? button(delivery.service
    ? t("Reopen service", "פתיחה מחדש של השירות") : t("Renew links", "חידוש קישורים"),
    () => renewLinks()) : null;
  const waitingMessage = t("The project is saved. Waiting for an available preview link…",
    "הפרויקט נשמר. ממתינים למקום פנוי להנפקת קישור…");
  if (pending) {
    notice.textContent = waitingMessage;
    notice.hidden = false;
  }

  async function renewLinks(intent = null, tab = null, automatic = false) {
    if (resolving || signal?.aborted) return;
    resolving = renew.disabled = true;
    if (!automatic) {
      notice.textContent = "";
      notice.hidden = true;
    }
    try {
      const reopened = await api(workspacePath + "/links", "POST", undefined, signal, {localErrors: true});
      if (signal?.aborted) return;
      const needsSecondClick = intent === "preview" && (!tab || tab.closed);
      const refreshed = links(reopened, needsSecondClick);
      if (pending) {
        const screenshot = brokerLink(reopened.screenshot?.screenshot_url, "s",
          t("Open test screenshot", "פתיחת צילום מסך מהבדיקה"));
        if (screenshot) refreshed.push(screenshot);
        pending = false;
      }
      const preview = previewLink(reopened);
      if (intent === "preview" && !preview) throw new Error(t("The preview is unavailable.", "התצוגה אינה זמינה."));
      if (tab && !tab.closed) tab.location.replace(preview.href);
      tab = null;
      if (intent === "download") {
        const download = downloadLink(reopened);
        if (!download) throw new Error(t("The ZIP is unavailable.", "קובץ ה־ZIP אינו זמין."));
        // The broker serves the verified ZIP as an attachment, preserving the console tab.
        window.location.assign(download.href);
      }
      const hadFocus = downloads.contains(document.activeElement);
      downloads.replaceChildren(...refreshed);
      if (hadFocus) refreshed.at(-1)?.focus();
      serviceNote.textContent = serviceDescription(reopened.service);
      serviceNote.hidden = !reopened.service;
      notice.textContent = needsSecondClick
        ? t("The link is ready. Select the preview again to open it.", "הקישור מוכן. לחצו שוב על התצוגה כדי לפתוח אותה.")
        : waitingForPreview(reopened.service) ? ""
          : reopened.service?.transport === "private_loopback"
            ? t("The private API is ready.", "ה־API הפרטי זמין.")
            : t("Links are ready.", "הקישורים זמינים.");
      // Link availability alone cannot promote a simulated or unverified run.
      if (delivery.status === "waiting_for_delivery" && refreshReceipt && section.isConnected) {
        try {
          await refreshReceipt(reopened);
        } catch {
          if (!signal?.aborted) notice.textContent = t(
            "Links are ready. Renew to retry loading verification.",
            "הקישורים זמינים. לחצו על חידוש קישורים כדי לטעון שוב את תוצאות האימות.");
        }
      }
    } catch (error) {
      if (!signal?.aborted) {
        const waiting = pending && (error.status === 503 || error.status === 429 || error instanceof TypeError);
        if (!waiting) pending = false;
        notice.textContent = waiting ? waitingMessage : chatError(error);
      }
    } finally {
      if (tab && !tab.closed) tab.close();
      notice.hidden = !notice.textContent;
      resolving = renew.disabled = false;
    }
  }
  const section = el("section", {class:"chat-delivery", "aria-label":t("Project delivery", "תוצר הפרויקט")},
    el("strong", {}, t("Project delivery", "תוצר הפרויקט"), retained ? [" · ",
      el("code", {dir: "ltr", title: delivery.revision}, delivery.revision.slice(0, 12))] : null),
    el("div", {class:"row"}, downloads, renew),
    retained ? workspaceFiles(workspacePath, signal, verified) : null,
    notice,
    serviceNote,
    el("small", {class:"muted"}, t("Open on the computer running the execution service.",
      "הקישורים נפתחים במחשב שמריץ את שירות הביצוע.")));
  if (pending) {
    let timer;
    signal?.addEventListener("abort", () => clearTimeout(timer), {once: true});
    async function checkSlot() {
      if (!pending || signal?.aborted || !section.isConnected) return;
      if (!document.hidden) await renewLinks(null, null, true);
      if (pending && !signal?.aborted && section.isConnected) timer = setTimeout(checkSlot, 15000);
    }
    timer = setTimeout(checkSlot, 5000);
  }
  return section;
}

export function engineeringDelivery(result, {withDeliveryLinks = true} = {}) {
  const delivery = result?.delivery;
  const evidence = result?.engineering;
  if (!evidence) return null;
  const screenshot = brokerLink(delivery?.screenshot?.screenshot_url, "s",
    t("Open test screenshot", "פתיחת צילום מסך מהבדיקה"));
  const viewports = evidence.browser?.viewports?.map((row) =>
    el("li", { dir: "auto" }, `${row.width} × ${row.height} · `,
      t("passed browser checks", "בדיקות דפדפן שעברו"), ` ${row.checks.filter((check) => check.passed).length}`),
  );
  const apiChecks = evidence.browser?.api_results;
  const backendChecks = [
    apiChecks?.length ? el("li", {}, t("API checks passed", "בדיקות API שעברו"),
      ` ${apiChecks.filter((check) => check.passed).length}/${apiChecks.length}`) : null,
    evidence.browser?.service_state === "restored" ? el("li", {},
      t("Data restored in a fresh isolated service", "הנתונים שוחזרו בשירות מבודד חדש")) : null,
  ];
  const commands = evidence.commands?.map((record) =>
    el("li", {},
      el("code", { dir: "ltr" }, record.argv.join(" ")),
      el("span", { dir: "auto" }, ` · ${t("exit", "קוד יציאה")} ${record.exit_code} · ${record.duration_ms} ms`),
      record.stdout || record.stderr
        ? el("pre", { dir: "auto" }, [record.stdout, record.stderr].filter(Boolean).join("\n"))
        : null,
    ),
  );
  const cli = evidence.cli;
  const cliChecks = cli ? [
    cli.stdout === null ? null : el("li", {}, t("Terminal output", "פלט מסוף"), " · ",
      cli.stdout ? t("Passed", "עבר") : t("Failed", "נכשל")),
    Object.entries(cli.files ?? {}).map(([path, passed]) => el("li", {},
      el("code", {dir: "ltr"}, path), " · ", passed ? t("Passed", "עבר") : t("Failed", "נכשל"))),
  ] : null;
  const sandbox = el("details", { class: "plan-evidence", "data-plan-section": "sandbox-evidence" },
    el("summary", {}, t("Sandbox execution evidence", "תיעוד הביצוע בסביבה המבודדת")),
    withDeliveryLinks ? null : screenshot,
    el("ul", {}, commands, viewports, backendChecks, cliChecks),
    delivery ? el("p", { dir: "ltr" }, delivery.source_sha256) : null,
  );
  if (!withDeliveryLinks || !delivery) return sandbox;
  const waiting = waitingForPreview(delivery.service);
  return el("section", { class: "plan-criteria" },
    el("h3", {}, t("Engineering delivery", "מסירת הפרויקט")),
    el("div", { class: "row" },
      previewLink(delivery),
      downloadLink(delivery),
      screenshot),
    waiting ? el("small", {class: "muted", role: "status"}, waiting) : null,
    el("small", { class: "muted" }, t(
      "Links are available on the broker’s machine until they expire.",
      "הקישורים זמינים במחשב שמריץ את מתווך הביצוע עד שפג תוקפם.",
    )),
    sandbox,
  );
}

export function engineeringFailure(events) {
  const failed = events.findLast((event) => event.kind === "engineering.checked" && !event.detail.ok)?.detail;
  if (!failed) return null;
  const commands = failed.commands.filter((command) => command.exit_code !== 0);
  const code = failed.error || failed.browser?.error;
  const reason = {
    service_state_checkpoint_failed: t("The broker could not save the required SQLite state.",
      "מתווך הביצוע לא הצליח לשמור את נתוני ה־SQLite הנדרשים."),
    service_state_restore_failed: t("The service did not recover the expected data after restart.",
      "השירות לא שחזר את הנתונים הצפויים לאחר הפעלה מחדש."),
  }[code] || code;
  return el("details", { class: "plan-evidence", "data-plan-section": "sandbox-failure" },
    el("summary", {}, t("Last failed sandbox check", "בדיקת הסביבה האחרונה שנכשלה")),
    commands.map((command) => el("div", {},
      el("code", { dir: "ltr" }, command.argv.join(" ")),
      el("pre", { dir: "auto" }, command.error_excerpt),
    )),
    el("p", { dir: "auto" }, reason),
    failed.browser?.backend_log_excerpt ? el("pre", { dir: "auto" }, failed.browser.backend_log_excerpt) : null,
  );
}

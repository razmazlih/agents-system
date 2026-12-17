async (page) => {
  let checkpoint = "startup";
  try {
  const shell = (BROWSER_SHELL)(page);
  const button = name => page.getByRole("button", {name, exact:true});
  const composer = page.getByRole("textbox", {name:"הודעה ל־Relay", exact:true});
  const prompt = "כתוב שלום בעברית";
  const preview = page.locator("[data-streaming-answer] .message-text");
  const verifyPreview = async () => {
    const heading = preview.getByRole("heading", {name:"שלום", level:4});
    await heading.waitFor();
    await preview.locator("li strong").filter({hasText:/^יתרון$/}).waitFor();
    if (!await heading.evaluate(node => getComputedStyle(node).direction === "rtl"))
      throw Error("Partial Hebrew output should read right to left");
  };
  const login = async () => {
    await page.getByLabel("מפתח גישה", {exact:true}).fill(FIXTURE_ROLE_KEY);
    await button("כניסה לסביבת העבודה").click();
    await composer.waitFor();
  };
  page.setDefaultTimeout(9000);
  await page.setViewportSize({width:390, height:844});
  await login();
  await shell.mode("direct");
  let streamFailures = 0;
  const interruptedStream = "**/runs/*/stream?*";
  await page.route(interruptedStream, route => {
    return ++streamFailures === 1
      ? route.fulfill({status:503, contentType:"text/plain", body:"private startup issue"})
      : route.fulfill({contentType:"text/event-stream", body:"data: private broken event\n\n"});
  }, {times:3});
  checkpoint = "initial_submit";
  await composer.fill(prompt);
  const submitted = page.waitForResponse(response =>
    response.request().method() === "POST" && response.url().endsWith("/messages"));
  await composer.press("Enter");
  const first = await submitted;
  const conversationUrl = first.url().replace(/\/messages$/, "");
  const previousRun = conversationUrl + "/runs/" + (await first.json()).id;
  const dialog = page.getByRole("dialog", {name:"דוח שגיאה לקודקס"});
  checkpoint = "report";
  await dialog.waitFor();
  await page.waitForFunction(() => document.querySelector(".error-report textarea")?.value.includes("Consecutive failures: 3"));
  const diagnostic = await dialog.getByRole("textbox").inputValue();
  const session = await page.request.get(new URL("/api/session", page.url()).href,
    {headers:{Authorization:"Bearer " + FIXTURE_ROLE_KEY}});
  const {report_build:build} = await session.json();
  checkpoint = "report_context";
  if (!diagnostic.includes("https://github.com/razmazlih/agents-system") ||
      !diagnostic.includes("backend/conversations.py") || !diagnostic.includes("TESTING.md") ||
      !diagnostic.includes("tests/browser/run.py --flow chat-streaming") ||
      !diagnostic.includes("Relay " + build.version) ||
      !(build.commit ? diagnostic.includes(build.commit) : diagnostic.includes("קומיט השרת אינו זמין בדוח הזה")) ||
      diagnostic.includes(prompt) || diagnostic.includes(FIXTURE_ROLE_KEY) ||
      diagnostic.includes(new URL(page.url()).origin))
    throw Error("The copied report is missing its standalone source and reproduction context or exposed local data");
  checkpoint = "report_privacy";
  if (streamFailures !== 3 || !diagnostic.includes("GET /api/projects/{id}/conversations/{id}/runs/{id}/stream") ||
      !diagnostic.includes("HTTP 503") || !diagnostic.includes("SyntaxError · HTTP 200") ||
      !diagnostic.includes("Decoding an event as JSON") || !diagnostic.includes("text/event-stream") ||
      diagnostic.includes("private broken event") || diagnostic.includes(previousRun.split("/").at(-1)) ||
      diagnostic.includes("?after=") || !diagnostic.includes("Send chat message") ||
      !diagnostic.includes("prompt(" + prompt.length + " chars)") ||
      !diagnostic.includes("HTTP 202") || !diagnostic.includes("Relay: application") ||
      !diagnostic.includes("Last observed run status:"))
    throw Error("The event stream report lost the failure stage, retry outcome, or privacy boundary");
  checkpoint = "reconnect";
  await dialog.getByRole("button", {name:"סגירה"}).click();
  await button("חיבור מחדש לעדכונים").click();
  await verifyPreview();
  checkpoint = "live";
  const activity = page.locator(".chat-live-row .live-models");
  await activity.waitFor();
  if (await activity.evaluate(node => node.open)) throw Error("Model details should be collapsed on entry");
  await activity.locator("summary").press("Enter");
  await page.locator('.chat-live-row [data-model-phase="dispatch"]')
    .getByText("stream-fixture", {exact:true}).waitFor();
  await page.reload();
  await login();
  await shell.conversation(prompt);
  await verifyPreview();
  const process = page.locator(".chat-run-details");
  const processToggle = process.locator(":scope > summary");
  if (await process.evaluate(node => node.open)) throw Error("Run details opened during streaming");
  await processToggle.focus();
  await processToggle.press("Enter");
  await process.getByRole("region", {name:"פרטי ההרצה"}).waitFor();
  if (await process.locator("[data-used-models]").count())
    throw Error("The model call was presented as received before the streaming transport completed");
  checkpoint = "bubble";
  await preview.evaluate(node => { window.firstAnswerBubble = node.parentElement; });
  const finishAnswer = async () => {
    const released = await page.request.post(new URL("/fixture/release", page.url()).href,
      {headers:{Authorization:"Bearer " + FIXTURE_ROLE_KEY}});
    if (!released.ok()) throw Error("Fixture failed to release its second output chunk");
  };
  await finishAnswer();
  const final = page.locator(".assistant-message:not([data-streaming-answer]) .reply-markdown");
  await final.locator("strong").filter({hasText:/^עולם$/}).waitFor();
  await processToggle.locator(".badge.completed").waitFor();
  await process.locator("[data-used-models]").getByText("stream-fixture", {exact:true}).waitFor();
  if (await page.locator(".chat-live-row [data-model-phase]").count())
    throw Error("A completed model call still appeared active");
  if (!await processToggle.evaluate(node => node.parentElement.open && node === document.activeElement))
    throw Error("Finishing the reply closed the open thinking process or displaced keyboard focus");
  if (await final.locator("li").innerText() !== "יתרון עם עולם" || await page.locator(".assistant-message").count() !== 1 ||
      !await final.evaluate(node => node.parentElement === window.firstAnswerBubble))
    throw Error("Completed answer must replace its partial content in the same bubble");

  checkpoint = "prior_watcher";
  // Reopen the finished turn. Let its final status read trigger a transcript refresh
  // only after the next submission has already requested its own transcript.
  let allowPreviousStatus, allowSubmitTranscript;
  const submitRead = new Promise(resolve => { allowPreviousStatus = resolve; });
  const overlappingRead = new Promise(resolve => { allowSubmitTranscript = resolve; });
  let previousStream = false;
  page.on("request", request => {
    if (request.url().startsWith(previousRun + "/stream?")) previousStream = true;
  });
  await page.route(previousRun, async route => {
    if (!previousStream) return route.continue();
    const response = await route.fetch();
    await submitRead;
    await route.fulfill({response});
  });
  const finalStatusRead = page.waitForRequest(request => previousStream && request.url() === previousRun);
  await shell.conversation(prompt);
  await finalStatusRead;

  let transcriptReads = 0;
  await page.route(conversationUrl, async route => {
    const order = ++transcriptReads;
    if (order > 2) return route.continue();
    if (order === 1) allowPreviousStatus();
    else allowSubmitTranscript();
    const response = await route.fetch();
    if (order === 1) await overlappingRead;
    // The winning snapshot reaches the UI after the submit handler has finished.
    else await page.waitForFunction(() => document.querySelector(".chat-sending")?.textContent === "");
    await route.fulfill({response});
  });
  checkpoint = "overlap";
  await shell.mode("direct");
  await composer.fill("כתוב שוב");
  await composer.press("Enter");
  await verifyPreview();
  if (transcriptReads < 2) throw Error("The previous watcher and the follow-up must both refresh the conversation");
  await page.unroute(conversationUrl);
  await page.unroute(previousRun);
  await preview.evaluate(node => { window.retryAnswerBubble = node.parentElement; });
  checkpoint = "correct_stream";
  await finishAnswer();
  const retryStarted = await page.request.get(new URL("/fixture/retry-started", page.url()).href,
    {headers:{Authorization:"Bearer " + FIXTURE_ROLE_KEY}});
  if (!retryStarted.ok()) throw Error("Fixture did not start correcting the second answer");
  await preview.locator("strong").filter({hasText:/^עולם$/}).waitFor();
  await verifyPreview();
  if (!await preview.evaluate(node => node.parentElement === window.retryAnswerBubble))
    throw Error("The in-place preview must survive an automatic correction");
  checkpoint = "correct_done";
  await finishAnswer();
  await final.nth(1).locator("strong").filter({hasText:/^עולם$/}).waitFor();
  await final.nth(1).getByRole("heading", {name:"תיקון", level:4}).waitFor();
  if (!await final.nth(1).evaluate(node => node.parentElement === window.retryAnswerBubble) ||
      await page.locator(".assistant-message").count() !== 2)
    throw Error("The verified correction must appear once in the original answer bubble");
  checkpoint = "cancel";
  await composer.fill("כתוב פעם נוספת");
  await composer.press("Enter");
  await verifyPreview();
  await page.locator(".chat-compose-controls .danger").click();
  await page.getByText("התשובה נקטעה", {exact:true}).waitFor();
  await verifyPreview();
  checkpoint = "continue_turn";
  await composer.fill("המשך אחרי ביטול");
  const send = button("שליחת הודעה");
  const followup = page.waitForResponse(response =>
    response.request().method() === "POST" && response.url().endsWith("/messages"));
  await send.click();
  const acceptedFollowup = await followup;
  if (acceptedFollowup.status() !== 202) throw Error("The cancelled run should release the composer");
  // A cancelled bubble can keep the same heading. Only this run can release its own provider.
  const {id:followupRun} = await acceptedFollowup.json();
  await page.locator(`[data-streaming-answer="${followupRun}"] .message-text`)
    .getByRole("heading", { name:"שלום" }).waitFor();
  await finishAnswer();
  await final.nth(2).locator("strong").filter({hasText:/^עולם$/}).waitFor();
  checkpoint = "exact";
  await shell.mode("auto");
  await composer.fill("חשב 17 ÷ 4?");
  await composer.press("Enter");
  await final.last().getByText("17/4", {exact:true}).waitFor();
  const exactPlan = page.locator(".chat-run-details").last();
  await exactPlan.locator(":scope > summary").click();
  await shell.details(/^מידע על ההרצה$/, exactPlan);
  await exactPlan.getByText(/חישוב מדויק.*קריאות למודל 0.*טוקנים 0/).waitFor();
  checkpoint = "stop_receipt";
  // Hold the accepted POST response so the UI must stop by request receipt.
  await shell.mode("direct");
  let releasePost;
  const held = new Promise(resolve => { releasePost = resolve; });
  let accepted;
  const dispatched = new Promise(resolve => { accepted = resolve; });
  await page.route("**/messages", async route => {
    const response = await route.fetch();
    accepted(await response.json());
    await held;
    await route.fulfill({response});
  }, {times:1});
  await composer.fill("עוד הודעה לבדיקת עצירה");
  await composer.press("Enter");
  const active = await dispatched;
  try {
    const stopped = page.waitForResponse(response =>
      response.request().method() === "POST" && response.url().includes("/messages/receipts/") &&
      response.url().endsWith("/cancel"));
    await button("עצירת הרצה").click();
    const receipt = await (await stopped).json();
    if (!active.id || receipt.run_id !== active.id || receipt.status !== "cancelled")
      throw Error("Stop receipt mismatch " + [active.status, receipt.status, receipt.code, receipt.run_id === active.id]);
  } finally {
    releasePost();
  }
  checkpoint = "after_stop";
  await send.waitFor();
  await shell.mode("auto");
  await composer.fill("13 + 18");
  await send.click();
  await final.last().getByText("31", {exact:true}).waitFor();
  checkpoint = "format";
  await composer.fill("מה המספר ברשומה? ענה במספר בלבד.");
  await composer.press("Enter");
  await final.last().getByText("42", {exact:true}).waitFor();
  if (await page.getByText("התשובה היא 42.", {exact:true}).count())
    throw Error("The unchecked draft was rendered instead of the verified response format");
  // Reopen a completed run and pause its watcher. Then let its final read observe
  // the next turn while that submission's own transcript response is still in flight.
  checkpoint = "watch_again";
  const priorId = await page.locator(".chat-run").last().getAttribute("data-run-id");
  // Retire the original subscription before observing the one created on reopen.
  // The original watcher can start after its answer has already appeared.
  await button("פתיחת שיחה חדשה").click();
  await page.locator(".chat-thread.is-fresh").waitFor();
  const priorEvents = conversationUrl + "/runs/" + priorId + "/stream?*";
  let resumePrior, releaseOwnRead;
  const priorHeld = new Promise(resolve => { resumePrior = resolve; });
  const ownReadHeld = new Promise(resolve => { releaseOwnRead = resolve; });
  await page.route(priorEvents, async route => {
    await priorHeld;
    await route.continue();
  });
  const priorStarted = page.waitForRequest(priorEvents);
  await shell.conversation(prompt);
  await priorStarted;
  await final.last().getByText("42", {exact:true}).waitFor();
  let ownRead;
  await page.route(conversationUrl, async route => {
    ownRead = route.request();
    const response = await route.fetch();
    resumePrior();
    await ownReadHeld;
    await route.fulfill({response});
  }, {times:1});
  checkpoint = "watch_late";
  const nameSubmission = page.waitForResponse(response =>
    response.request().method() === "POST" && response.url() === conversationUrl + "/messages");
  const earlyTranscript = page.waitForResponse(response =>
    ownRead && response.request() !== ownRead && response.url() === conversationUrl);
  await composer.fill("תיקון: שם הקובץ הוא גפן. מהו השם העדכני? ענה בשם בלבד.");
  await composer.press("Enter");
  try {
    const submittedName = await nameSubmission;
    const snapshot = await (await earlyTranscript).json();
    const nextId = snapshot.runs.at(-1)?.id;
    if (submittedName.status() !== 202 || !nextId || nextId === priorId || nextId !== (await submittedName.json()).id)
      throw Error("The prior watcher did not see the new turn");
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    if (await page.locator(".chat-run").last().getAttribute("data-run-id") !== priorId)
      throw Error("A prior watcher displayed a later turn while the composer was still submitting");
  } finally {
    resumePrior();
    const resumed = page.waitForResponse(response => response.request() === ownRead);
    releaseOwnRead();
    await (await resumed).finished();
    await page.unroute(priorEvents);
  }
  checkpoint = "correct_name";
  await final.last().getByText("גפן", {exact:true}).waitFor();
  // This draft fails semantic review. It must never appear, even briefly,
  // and restoring the conversation must show just the corrected reply.
  checkpoint = "semantic";
  const repaired = "הבקשה הוגשה וטרם אושרה.";
  const rejected = "המימון אושר.";
  const before = await final.count();
  await page.evaluate(bad => {
    window.sawRejected = false;
    const observer = new MutationObserver(mutations => {
      for (const record of mutations) {
        if ([record.target, ...record.addedNodes, ...record.removedNodes].some(n => n.textContent?.includes(bad)))
          window.sawRejected = true;
      }
    });
    observer.observe(document.body, {subtree:true, childList:true, characterData:true});
  }, rejected);
  await composer.fill("סכם את הרשומה.\nנרשם: בקשת מימון הוגשה.\nהדיון יתקיים בהמשך.");
  await composer.press("Enter");
  await final.last().getByText(repaired, {exact:true}).waitFor();
  if (await page.evaluate(() => window.sawRejected) || await final.count() !== before + 1)
    throw Error("A rejected candidate reached the conversation or created an extra reply");
  checkpoint = "reopen";
  await page.reload();
  await login();
  await shell.conversation(prompt);
  await final.last().getByText(repaired, {exact:true}).waitFor();
  if (await final.count() !== before + 1 || await page.getByText(rejected, {exact:true}).count())
    throw Error("The saved conversation restored an invalid candidate");
  checkpoint = "bundle";
  // This disposable page ends here. Keep Compose file digests distinct from Git metadata.
  for (const [role, state, allowed] of [["operator", "matched", true], ["viewer", "matched", false],
                                      ["admin", "mismatch", false]]) {
    const hash = "ab".repeat(32);
    await page.evaluate(async ({role, state, hash}) => {
      const {setReportSession, reportError} = await import("/error-report.js");
      setReportSession({role, report_build:{version:"0.1.0", bundle_state:state, bundle_sha256:hash}});
      reportError(new Error(), "Bundle check " + role);
    }, {role, state, hash});
    const report = await dialog.getByRole("textbox").inputValue();
    if (report.includes(hash) !== allowed || (allowed && !report.includes("SHA-256 " + hash)) ||
        !report.includes("קומיט השרת אינו זמין") || report.includes("קובצי היישום שונים") !== (state === "mismatch"))
      throw new Error("Bundle diagnostics lost the role or build boundary");
    await dialog.getByRole("button", {name:"סגירה"}).click();
  }
  return "RELAY_CHAT_STREAMING_PASS";
  } catch (error) {
    const kind = error?.name === "TimeoutError" ? "timeout" : "assert_or_runtime";
    throw new Error("RELAY_CHAT_STREAMING_FAILURE " + checkpoint + " " + kind);
  }
}

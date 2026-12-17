async (page) => {
  const shell = (BROWSER_SHELL)(page);
  const ensure = (ok, message) => { if (!ok) throw Error(message); };
  const button = name => page.getByRole("button", {name, exact: true});
  const title = "מה הטמפרטורה באשדוד?";
  const criteria = [
    "The retrieved temperature is from a reliable weather source.",
    "The temperature is in Celsius.",
    "The location is specified as Ashdod.",
    "The data is up-to-date (within the last hour).",
  ].map((description, index) => ({id: "criterion-" + index, description,
    status: "unverified", detail: "This criterion still needs review."}));
  const step = {id: "weather", agent: "data_analyst", assigned_role: "בודק תצפיות חוף",
    objective: "Retrieve the current temperature in Ashdod.", dependencies: [], capabilities: []};
  const completed = {id: "a".repeat(32), status: "completed", strategy: "specialist", strength:"medium",
    steps: {weather: {checkpoint: {}}}, plan: {nodes: [step], acceptance_criteria: criteria,
      rationale: "The goal is to find the current temperature in Ashdod. This requires data retrieval from a reliable weather source."},
    result: {verification: {status: "needs_review", criteria},
      engineering: {browser: {service_state: "restored", api_results: [{passed: true}, {passed: true}, {passed: true}]}},
      delivery: {
      revision: "f".repeat(64),
      download_url: "http://127.0.0.1:8783/d/" + "z".repeat(43) + "/project.zip",
      preview_url: "http://127.0.0.1:8783/p/" + "v".repeat(43) + "/",
      service: {status: "waiting_for_capacity", transport: "private_loopback", runtime_state: "pending"},
      screenshot: {screenshot_url: "http://127.0.0.1:8783/s/" + "w".repeat(43) + "/preview.png"},
    }}};
  const failed = {id: "b".repeat(32), status: "failed", strategy: "workflow",
    steps: completed.steps, plan: {acceptance_criteria: [], nodes: [step, {
      id: "source", agent: "research", objective: "בדיקת מועד העדכון מול המקור",
      capabilities: [], dependencies: [step.id],
    }]}, error: {message: "The source was unavailable."}};
  const running = {...failed, id: "e".repeat(32), status: "running", error: null,
    plan: {...failed.plan, nodes: [...failed.plan.nodes, {...step, id: "last", assigned_role: "בדיקה סופית"}]}};
  const reason = "The available source did not provide an observation time.";
  const reviewed = {...completed, id: "c".repeat(32), result: {verification: {status: "needs_review", criteria: [
    {...criteria[3], status: "failed", detail: reason},
    {...criteria[0], method: "model", status: "passed", detail: "The model found evidence in the answer."},
  ]}}};
  const assignment = {reason: "Recover a missing observation independently.",
    success: "Identify the time attached to the fallback observation.", max_output_tokens: 240};
  const dynamic = {id: "d".repeat(32), status: "completed", mode: "dynamic", strength: "strong",
    steps: {
      "step-1": {attempts: 2, checkpoint: {workflow_outcome: "failed"}},
      "repair-1": {attempts: 1, checkpoint: {}},
      "step-2": {attempts: 1, checkpoint: {}},
      "step-3": {attempts: 1, checkpoint: {workflow_outcome: "skipped"}},
      synthesis: {attempts: 1, checkpoint: {}},
    },
    plan: {version: 2, mode: "dynamic", revision: 1, strategy: {max_parallel: 2},
      rationale: "Keep the coverage requirement for the observation time.", acceptance_criteria: [],
      nodes: [
        {...step, id: "step-1", purpose: "contribution", assignment,
          objective: "Check when the coastal station last reported."},
        {...step, id: "repair-1", assigned_role: "Observation fallback analyst", purpose: "repair",
          objective: "Find the observation time in the sensor log.", dependencies: ["step-1"],
          assignment, trigger: {dependency: "step-1", outcome: "failure"}},
        {...step, id: "step-2", assigned_role: "בודק השוואת טמפרטורות", purpose: "contribution", assignment,
          objective: "Compare the readings from two independent stations."},
        {...step, id: "step-3", assigned_role: "Archived readings analyst", purpose: "repair", assignment,
          objective: "Consult archived temperatures if the comparison fails.", dependencies: ["step-2"],
          capabilities: ["memory.search"],
          trigger: {dependency: "step-2", outcome: "failure"}},
        {id: "synthesis", agent: "manager", objective: "Synthesize the supported workflow evidence.",
          capabilities: [], dependencies: ["step-1", "repair-1", "step-2", "step-3"]},
      ]},
    usage: {calls: 4, total_tokens: 1350, elapsed_ms: 1530,
      provider_usage: {measured_calls: 3, input_tokens: 710, output_tokens: 190, unmeasured_calls: 1}},
  };
  const messages = [
    {id: 1, role: "user", run_id: completed.id, content: title},
    {id: 2, role: "assistant", run_id: completed.id, content: "עדיין נדרש אימות של מקור הנתונים ומועד העדכון."},
  ];
  const runs = [completed];
  // Seed a saved conversation, then replay deterministic run responses through its normal UI.
  const endpoint = new URL("/api/projects/default/conversations", page.url()).href;
  const response = await page.request.post(endpoint, {headers: {Authorization: "Bearer " + FIXTURE_ROLE_KEY}, data: {title}});
  ensure(response.status() === 201, "Could not create the saved plan fixture");
  const room = await response.json();
  const path = endpoint + "/" + room.id;
  await page.route(path, route => route.fulfill({json: {...room, next_cursor: null, messages, runs}}));
  const linksPath = new URL(`/api/projects/default/engineering/conversations/${room.id}/runs/${completed.id}/links`, endpoint).href;
  let renewals = 0;
  let denyRenewal = false;
  const renewedPreview = "http://127.0.0.1:8783/p/" + "r".repeat(43) + "/";
  await page.context().route(renewedPreview, route => route.fulfill({
    contentType: "text/html", body: "<h1>Restored verified preview</h1>",
  }));
  await page.route(linksPath, route => {
    renewals++;
    if (denyRenewal) return route.fulfill({status: 409, json: {code: "revision_unavailable"}});
    return route.fulfill({json: {
      ...completed.result.delivery,
      preview_url: renewedPreview,
      service: {status: "running", transport: "browser_loopback", runtime_state: "ephemeral"},
    }});
  });
  let releaseStream;
  const holdStream = new Promise(resolve => { releaseStream = resolve; });
  for (const run of [completed, reviewed, failed, dynamic]) {
    const runPath = path + "/runs/" + run.id;
    await page.route(runPath, route => route.fulfill({json: run}));
    const event = run === failed ? {id: 1, kind: "node.failed", detail: {node_id: "source"}}
      : {id: 1, kind: "node.completed", detail: {node_id: "weather"}};
    const events = run === dynamic ? [
      {id: 1, kind: "run.replanned", detail: {revision: 1, node_id: "step-1", reason: "A required contribution failed."}},
      {id: 2, kind: "node.started", created_at:"2026-12-01T10:00:00.001Z", detail: {node_id: "repair-1", attempt: 1}},
      {id: 3, kind: "node.started", created_at:"2026-12-01T10:00:00.040Z", detail: {node_id: "step-2", attempt: 1}},
      {id: 4, kind: "model.route", detail: {node_id: "repair-1", phase: "failed", action: "repair",
        model: "attempted-fixture", failure_reason:"timeout", dispatched:true,
        latency_ms:120, input_tokens:220, output_tokens:230, estimated:true}},
      {id: 5, kind: "model.route", detail: {node_id: "repair-1", phase: "dispatch", action: "repair",
        model: "fixture-model", reason:"quality_fit", fallback_reason:"timeout"}},
      {id: 6, kind: "model.call", detail: {node_id: "repair-1", model: "fixture-model", provider: "mock",
        simulated:true, latency_ms:0, input_tokens: 40, output_tokens: 32,
        reasoning_requested:"high", reasoning_applied:"on", reasoning_observed:true,
        routing:["warm_fit"], fallback_reason:"invalid_output"}},
      {id: 7, kind: "tool.receipt", detail: {node_id: "repair-1", tool: "memory.search", status: "ok"}},
      {id: 8, kind: "node.completed", created_at:"2026-12-01T10:00:00.590Z", detail: {node_id: "step-2"}},
      {id: 9, kind: "node.completed", created_at:"2026-12-01T10:00:00.610Z", detail: {node_id: "repair-1"}},
    ] : [event];
    await page.route(runPath + "/stream?*", async route => {
      if (run === completed) await holdStream;
      await route.fulfill({contentType: "text/event-stream",
        body: events.map(item => "data: " + JSON.stringify(item) + "\n\n").join("")});
    });
  }
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(7000);
  await page.setViewportSize({width: 1440, height: 1000});
  await page.emulateMedia({colorScheme: "light", reducedMotion: "reduce"});
  await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await shell.savedProject("default");
  await shell.conversation(title);

  const panelFor = run => page.locator('.chat-run[data-run-id="' + run.id + '"]');
  const plan = panelFor(completed).locator(".chat-run-details");
  const summary = plan.locator(":scope > summary");
  const body = plan.locator(":scope > .chat-plan-body");
  const checks = plan.locator("details.plan-criteria");
  const checksSummary = checks.locator(":scope > summary");
  const checkRows = checks.locator(".plan-check-list > li");
  const isOpen = locator => locator.evaluate(node => node.open);
  async function keyboardOpen(locator, control) {
    await control.focus();
    await control.press("Enter");
    ensure(await isOpen(locator), "Keyboard did not expand the disclosure");
  }
  async function fits(target = plan) {
    const issue = await target.evaluate(node => {
      if (document.documentElement.scrollWidth > innerWidth || node.scrollWidth > node.clientWidth + 1) return "plan width";
      for (const item of node.querySelectorAll("summary, li, p, select, small")) {
        const rect = item.getBoundingClientRect();
        if (item.checkVisibility() && rect.width && (rect.left < -1 || rect.right > innerWidth + 1)) return item.tagName;
      }
      return "";
    });
    ensure(!issue, "Execution plan extends beyond the viewport: " + issue);
  }
  async function checkScroll(target) {
    const metrics = await target.evaluate(node => ({
      client: node.clientHeight, content: node.scrollHeight, viewport: innerHeight,
    }));
    ensure(metrics.client <= metrics.viewport * .4 && metrics.content > metrics.client,
      "An expanded plan should scroll inside a bounded area");
    await target.focus();
    ensure(await target.evaluate(node => node === document.activeElement), "The plan scroll area must be keyboard focusable");
    await target.evaluate(node => { node.scrollTop = 0; });
    await target.press("PageDown");
    await page.waitForFunction(node => node.scrollTop > 0, await target.elementHandle())
      .catch(() => { throw Error("Keyboard scrolling did not move the plan at viewport height " + metrics.viewport); });
    await target.evaluate(node => { node.scrollTop = 0; });
  }
  await summary.waitFor();
  ensure(await panelFor(completed).evaluate(node => node.nextElementSibling?.classList.contains("assistant-message") &&
    node.previousElementSibling?.classList.contains("user-message")), "Saved plan did not appear within its turn");
  ensure(!await isOpen(plan), "Plan should be collapsed on opening a conversation");
  const delivery = panelFor(completed).getByRole("region", {name:"תוצר הפרויקט"});
  const download = delivery.getByRole("link", {name:"הורדת הפרויקט כ־ZIP"});
  await download.waitFor();
  await panelFor(completed).getByText("לא דווח על אימות", {exact:true}).waitFor();
  await delivery.getByText("פתיחת קובצי הפרויקט", {exact:true}).waitFor();
  const outline = page.locator(".chat-outline");
  await button("בשיחה הזו").click();
  await outline.getByRole("button", {name:"תוצר הפרויקט"}).click();
  ensure(await delivery.evaluate(node => node === document.activeElement) && renewals === 0,
    "The chat index must focus the delivery without requesting a new link");
  await button("בשיחה הזו").click();
  const find = outline.getByRole("searchbox");
  await find.fill("באשדוד");
  await find.press("Enter");
  ensure(await page.locator(".user-message").first().evaluate(node => node === document.activeElement),
    "Searching the chat did not focus the matching prompt");
  ensure(await download.getAttribute("href") === completed.result.delivery.download_url,
    "Completed delivery must be available outside the collapsed plan");
  await download.focus();
  ensure(await download.evaluate(node => document.activeElement === node), "Delivery link is not keyboard focusable");
  const previewStatus = delivery.getByRole("link", {name: "בדיקת מצב התצוגה"});
  ensure(await previewStatus.getAttribute("href") === completed.result.delivery.preview_url,
    "Queued preview must link to the broker status page");
  await delivery.getByText("התצוגה ממתינה למשאבי הרצה פנויים.", {exact: true}).waitFor();
  const popupPromise = page.waitForEvent("popup");
  await previewStatus.click();
  const popup = await popupPromise;
  await popup.getByRole("heading", {name: "Restored verified preview"}).waitFor();
  ensure(popup.url() === renewedPreview && renewals === 1,
    "Opening the retained preview must use the renewed URL on the first click");
  ensure(await popup.evaluate(() => window.opener === null), "The preview retained an opener");
  await popup.close();
  const livePreview = delivery.getByRole("link", {name: "פתיחת תצוגה מקומית"});
  await livePreview.waitFor();
  await page.evaluate(() => {
    const originalOpen = window.open;
    window.open = () => { window.open = originalOpen; return null; };
  });
  await livePreview.click();
  await delivery.getByText("הקישור מוכן. לחצו שוב על התצוגה כדי לפתוח אותה.", {exact: true}).waitFor();
  ensure(renewals === 2 && await livePreview.getAttribute("href") === renewedPreview,
    "A blocked popup must leave a renewed, usable link in the conversation");
  await delivery.getByRole("button", {name: "פתיחה מחדש של השירות"}).click();
  await delivery.getByText("הקישורים זמינים.", {exact: true}).waitFor();
  ensure(renewals === 3, "Manual renewal remains available");
  denyRenewal = true;
  const errorPopupPromise = page.waitForEvent("popup");
  await livePreview.click();
  const errorPopup = await errorPopupPromise;
  await delivery.getByText("הגרסה השמורה אינה זמינה בסביבת העבודה הזאת.", {exact: true}).waitFor();
  if (!errorPopup.isClosed()) await errorPopup.waitForEvent("close");
  ensure(errorPopup.isClosed() && renewals === 4, "A denied renewal must close the reserved tab");
  denyRenewal = false;
  ensure(await previewStatus.count() === 0 && await download.count() === 1,
    "Renewing a ready preview should replace the queued label and keep the ZIP");
  await summary.getByText("תהליך החשיבה", {exact: true}).waitFor();
  ensure(!await body.isVisible() && (await summary.boundingBox()).height <= 52,
    "The collapsed plan should fit in a single compact row at desktop width");
  await summary.getByText("4 תנאים לבדיקה", {exact: true}).waitFor();
  await summary.locator(".run-status .badge.completed").waitFor();
  ensure(await page.locator(".chat-run .run-status .badge.completed:visible").count() === 1 &&
    !await page.locator(".chat-run-row .run-status:visible").count(),
    "Completed status should only appear in the plan summary");
  await keyboardOpen(plan, summary);
  await plan.locator('.plan-steps > li[data-state="completed"]').getByText("הושלם", {exact: true}).waitFor();
  await plan.locator(".plan-step-heading").getByText(step.assigned_role, {exact:true}).waitFor();
  ensure(await panelFor(completed).getByRole("link", {name:"הורדת הפרויקט כ־ZIP"}).count() === 1,
    "The expanded plan duplicated the download link outside it");
  const sandbox = plan.locator('details[data-plan-section="sandbox-evidence"]');
  const sandboxSummary = sandbox.locator(":scope > summary");
  const screenshotLink = sandbox.getByRole("link", {name:"פתיחת צילום מסך מהבדיקה"});
  ensure(!await isOpen(sandbox) && !await screenshotLink.isVisible(), "Sandbox evidence should start collapsed");
  await keyboardOpen(sandbox, sandboxSummary);
  ensure(await screenshotLink.getAttribute("href") === completed.result.delivery.screenshot.screenshot_url,
    "The sandbox screenshot was unavailable from the expanded evidence");
  await sandbox.getByText("בדיקות API שעברו 3/3", {exact: true}).waitFor();
  await sandbox.getByText("הנתונים שוחזרו בשירות מבודד חדש", {exact: true}).waitFor();
  await sandboxSummary.press("Space");
  const runMetadata = plan.locator("details.plan-run-metadata");
  const teamSize = runMetadata.getByText("גודל הצוות · 1 מתוך 2 תתי־סוכנים · בינוני", {exact:true});
  ensure(!await isOpen(runMetadata) && !await teamSize.isVisible(), "Team metadata should remain closed by default");
  await keyboardOpen(runMetadata, runMetadata.locator("summary"));
  await teamSize.waitFor();
  ensure(!await plan.getByRole("progressbar").count(), "Single-step plan had a redundant progress bar");
  await checksSummary.getByText("4 תנאים ממתינים לבדיקה", {exact: true}).waitFor();
  ensure(!await isOpen(checks), "Verification should initially show its summary");
  await keyboardOpen(checks, checksSummary);
  const refreshed = page.waitForResponse(response => response.url() === path && response.ok());
  releaseStream();
  await refreshed;
  ensure(await isOpen(checks) && await checksSummary.evaluate(node => node === document.activeElement),
    "Live refresh closed verification or displaced keyboard focus");
  ensure(await isOpen(runMetadata), "Live refresh closed run metadata");
  ensure(await checkRows.count() === criteria.length &&
    !await checkRows.getByText("לא אומת", {exact: true}).count() &&
    !await checks.getByText(/עדיין דורש(?:ים|ת)? בדיקה/).count(),
    "Shared unverified state should be summarized once for all four criteria");
  for (const line of [completed.plan.rationale, step.objective, ...criteria.map(item => item.description)]) {
    ensure(await plan.getByText(line, {exact: true}).evaluate(node => getComputedStyle(node).direction === "ltr"),
      "English plan text inherited Hebrew direction: " + line);
  }
  await checkScroll(body);
  await fits();
  await page.locator(".user-message").scrollIntoViewIfNeeded();
  const screenshot = FIXTURE_PLAN_SCREENSHOT;
  if (screenshot) {
    await page.locator("#notice:empty").waitFor({state:"attached"});
    await plan.locator(".plan-mode").click();
    await page.screenshot({path: screenshot, animations: "disabled"});
  }
  await page.setViewportSize({width: 320, height: 844});
  for (const theme of ["light", "dark"]) {
    await page.emulateMedia({colorScheme: theme});
    await page.waitForFunction(value => document.documentElement.dataset.theme === value, theme)
      .catch(() => { throw Error("The chat did not switch to the " + theme + " theme"); });
    await checkScroll(body);
    await fits();
  }
  await checksSummary.press("Space");
  ensure(!await isOpen(checks), "Space did not collapse verification");
  const mobileScreenshot = FIXTURE_MOBILE_PLAN_SCREENSHOT;
  if (mobileScreenshot) {
    await page.setViewportSize({width: 390, height: 844});
    await runMetadata.locator("summary").click();
    await page.locator(".user-message").scrollIntoViewIfNeeded();
    await body.evaluate(node => { node.scrollTop = 0; });
    await page.screenshot({path: mobileScreenshot, animations: "disabled"});
  }
  await summary.press("Space");
  ensure(!await isOpen(plan) && (await summary.boundingBox()).height <= 72,
    "A narrow chat should keep the collapsed plan compact");
  runs.push(reviewed, dynamic, failed);
  messages.push(
    {id: 3, role: "user", run_id: reviewed.id, content: "Can you check its observation time?"},
    {id: 4, role: "assistant", run_id: reviewed.id, content: reason},
    {id: 5, role: "user", run_id: dynamic.id, content: "Check the fallback observation as a separate step."},
    {id: 6, role: "assistant", run_id: dynamic.id, content: "The fallback source recorded an observation time."},
    {id: 7, role: "user", run_id: failed.id, content: "Try retrieving a newer observation."},
  );
  await shell.account("English");
  const reportDialog = page.getByRole("dialog", {name:"Error report for Codex"});
  await reportDialog.waitFor();
  ensure((await reportDialog.getByRole("textbox").inputValue()).includes("Conversation run failed"), "Missing run failure report");
  await reportDialog.getByRole("button", {name:"Close"}).click();
  await shell.conversation(title);
  await panelFor(failed).waitFor();
  for (const run of runs) {
    const turn = await panelFor(run).evaluate(node => [
      node.previousElementSibling?.textContent, node.nextElementSibling?.textContent,
    ]);
    const messagesInTurn = messages.filter(message => message.run_id === run.id);
    ensure(messagesInTurn.every((message, index) => turn[index]?.includes(message.content)),
      "A saved plan was attached to another turn");
  }
  const failedPlan = panelFor(failed).locator(".chat-run-details");
  await keyboardOpen(failedPlan, failedPlan.locator(":scope > summary"));
  await failedPlan.locator('.plan-steps > li[data-state="failed"]').getByText("Failed", {exact: true}).waitFor();
  await failedPlan.locator('.chat-step[data-state="failed"]').waitFor();
  ensure(!await failedPlan.locator(".chat-step[aria-current]").count(), "A stopped plan still claims live work");
  const count = failedPlan.getByRole("progressbar", {name: "Plan completion"});
  ensure(await count.getAttribute("aria-valuenow") === "1" && await count.getAttribute("aria-valuemax") === "2",
    "Failed second step incorrectly counted as completed");
  const dependencies = failedPlan.locator('.plan-steps > li[data-state="failed"] details.plan-step-metadata');
  await keyboardOpen(dependencies, dependencies.locator("summary"));
  await dependencies.getByText(/Depends on steps.*1/).waitFor();
  ensure(await failedPlan.getByText(failed.plan.nodes[1].objective, {exact: true}).evaluate(node =>
    getComputedStyle(node).direction === "rtl"), "Hebrew objective inherited English layout direction");
  await fits(failedPlan);
  const dynamicPlan = panelFor(dynamic).locator(".chat-run-details");
  await keyboardOpen(dynamicPlan, dynamicPlan.locator(":scope > summary"));
  await dynamicPlan.getByText("Adaptive workflow", {exact: true}).waitFor();
  await dynamicPlan.getByText("Requested depth · High", {exact: true}).waitFor();
  const usedModels = dynamicPlan.locator("[data-used-models]");
  await usedModels.getByText("fixture-model", {exact: true}).waitFor();
  ensure(!await usedModels.getByText("attempted-fixture", {exact:false}).count(),
    "The timed-out dispatch was listed as a confirmed model receipt");
  const dynamicMetadata = dynamicPlan.locator("details.plan-run-metadata");
  await keyboardOpen(dynamicMetadata, dynamicMetadata.locator("summary"));
  await dynamicMetadata.getByText("Revision 2 · A required contribution failed.", {exact: true}).waitFor();
  await dynamicMetadata.getByText("Parallel limit 2", {exact: true}).waitFor();
  await dynamicMetadata.getByText(
    "Model calls 4 · Measured tokens 900 · Estimated tokens 450 · Execution time 1.5 s", {exact:true},
  ).waitFor();
  const dynamicNodes = dynamicPlan.locator(".plan-steps > li");
  await dynamicNodes.nth(0).getByText("Failed", {exact: true}).waitFor();
  await dynamicNodes.nth(3).getByText("Skipped", {exact: true}).waitFor();
  const recovery = dynamicNodes.nth(1).locator("details.plan-assignment");
  await dynamicNodes.nth(1).locator(".plan-step-heading strong")
    .filter({hasText: "Observation fallback analyst"}).waitFor();
  await keyboardOpen(recovery, recovery.getByText("Recovery", {exact: true}));
  await recovery.getByText(assignment.reason, {exact: true}).waitFor();
  await recovery.getByText("Runs if step fails 1", {exact: true}).waitFor();
  await recovery.getByText("Models · fixture-model", {exact: true}).waitFor();
  const repairTrace = dynamicNodes.nth(1).locator("details.execution-trace");
  ensure(!await isOpen(repairTrace), "Recorded activity should start collapsed");
  await keyboardOpen(repairTrace, repairTrace.locator("summary"));
  await repairTrace.getByText("Model attempt failed", {exact:true}).waitFor();
  await repairTrace.getByText(/attempted-fixture.*Correction.*Model timed out.*120 ms.*≈ 450 tokens/).waitFor();
  await repairTrace.getByText("Inference retried", {exact:true}).waitFor();
  await repairTrace.getByText(/fixture-model.*Correction.*Quality fit.*Model timed out/).waitFor();
  await repairTrace.getByText("Simulated (Mock)", {exact:true}).waitFor();
  await repairTrace.getByText(/fixture-model.*0 ms.*72 tokens/).waitFor();
  await repairTrace.getByText(/Already loaded.*Thinking setting.*On.*Thinking requested.*High.*Thinking observed.*Invalid output/).waitFor();
  await repairTrace.getByText("Tool receipt", {exact:true}).waitFor();
  const overlap = dynamicPlan.locator('details[data-plan-section="parallel"]');
  await keyboardOpen(overlap, overlap.locator("summary"));
  await overlap.locator(".trace-pairs").getByText("Observation fallback analyst", {exact:true}).waitFor();
  ensure(await overlap.locator(".trace-pairs li").count() === 1, "Did not show the measured overlap");
  const skipped = dynamicNodes.nth(3);
  const capabilities = skipped.locator("details.plan-step-metadata");
  await keyboardOpen(capabilities, capabilities.locator("summary"));
  await capabilities.getByText("Planned capabilities", {exact:true}).waitFor();
  ensure(!await skipped.locator("details.execution-trace").count(), "A skipped capability appeared as executed");
  await fits(dynamicPlan);
  const reviewedPlan = panelFor(reviewed).locator(".chat-run-details");
  await keyboardOpen(reviewedPlan, reviewedPlan.locator(":scope > summary"));
  const reviewedChecks = reviewedPlan.locator("details.plan-criteria");
  const reviewedSummary = reviewedChecks.locator(":scope > summary");
  await reviewedSummary.getByText("1 failed check · 1 criterion awaiting review", {exact: true}).waitFor();
  await keyboardOpen(reviewedChecks, reviewedSummary);
  const reviewRows = reviewedChecks.locator(".plan-check-list > li");
  const failedCheck = reviewRows.filter({hasText: criteria[3].description});
  await failedCheck.getByText("Failed", {exact: true}).waitFor();
  await failedCheck.getByText(reason, {exact: true}).waitFor();
  const modelReview = reviewRows.filter({hasText: criteria[0].description});
  await modelReview.getByText("Unverified", {exact: true}).waitFor();
  await modelReview.getByText("The model found evidence in the answer.", {exact: true}).waitFor();
  await keyboardOpen(plan, summary);
  await checksSummary.getByText("4 criteria awaiting review", {exact: true}).waitFor();
  ensure(await plan.locator(".plan-steps > li").count() === 1, "Run switch retained the failed workflow");
  await keyboardOpen(checks, checksSummary);
  await fits();
  await shell.account("עברית");
  if (FIXTURE_ADAPTIVE_PLAN_SCREENSHOT) {
    await page.setViewportSize({width: 820, height: 1080});
    await shell.conversation(title);
    const toggle = dynamicPlan.locator(":scope > summary");
    if (!await isOpen(dynamicPlan)) await keyboardOpen(dynamicPlan, toggle);
    await dynamicPlan.getByText("תהליך אדפטיבי", {exact: true}).waitFor();
    const summary = recovery.getByText("התאוששות", {exact: true});
    if (!await isOpen(recovery)) await keyboardOpen(recovery, summary);
    await dynamicPlan.locator(".plan-mode").click();
    await dynamicPlan.screenshot({path: FIXTURE_ADAPTIVE_PLAN_SCREENSHOT, animations: "disabled"});
  }
  // Completed runs stop streaming while a retained build can still be awaiting links.
  const react = {id: "f".repeat(32), strategy: "engineering", status: "completed",
    steps: {delivery: {checkpoint: {}}}, plan: {acceptance_criteria: [], nodes: [
      {id: "delivery", agent: "developer", objective: "Build the voting app.", dependencies: [], capabilities: []},
    ]},
    result: {completion: {status: "waiting_for_delivery"}, simulated: false,
      engineering: {commands: [{argv: ["dev-react-vite", "build"], exit_code: 0, duration_ms: 42}],
        browser: {viewports: [{width: 390, height: 844, checks: [{passed: true}]}]}},
      verification: {status: "passed", criteria: [{id: "delivery", method: "broker",
        description: "Issue download links", status: "pending"}]},
      delivery: {revision: "a".repeat(32), status: "waiting_for_delivery"}}};
  const reactPath = path + "/runs/" + react.id;
  const retained = linksPath.replace(completed.id, react.id);
  await page.route(reactPath, route => route.fulfill({json: react}));
  const attempts = [false, true].map((ok, index) => ({id: index + 1, kind: "engineering.checked",
    detail: {node_id: "delivery", ok, commands: [{argv: ["dev-react-vite", "build"],
      exit_code: ok ? 0 : 2, error_excerpt: ok ? "" : "src/App.tsx error TS2345"}]}}));
  await page.route(reactPath + "/stream?*", route => route.fulfill({contentType: "text/event-stream",
    body: attempts.map(item => "data: " + JSON.stringify(item) + "\n\n").join("")}));
  const freshZip = completed.result.delivery.download_url.replace("z".repeat(43), "x".repeat(43));
  await page.route(freshZip, route => route.fulfill({contentType: "application/zip",
    headers: {"Content-Disposition": "attachment; filename=project.zip"}, body: Buffer.from(FIXTURE_REACT_ZIP)}));
  await page.route(retained, route => {
    const first = react.result.completion.status === "waiting_for_delivery";
    react.result.completion.status = "verified";
    react.result.verification.criteria[0].status = "passed";
    react.result.delivery = {revision: react.result.delivery.revision, preview_url: renewedPreview,
      download_url: first ? completed.result.delivery.download_url : freshZip};
    return route.fulfill({json: react.result.delivery});
  });
  runs.push(react);
  messages.push({id: 8, role: "user", run_id: react.id, content: "Build a voting app with React/Vite."});
  await shell.conversation(title);
  const build = panelFor(react);
  await build.getByText("הפרויקט אומת · ממתינים לקישורים", {exact:true}).waitFor();
  ensure(!await build.getByRole("link").count(), "Pending delivery offered premature links");
  await build.getByRole("button", {name:"חידוש קישורים"}).click();
  await build.getByText("פרויקט מאומת", {exact:true}).waitFor();
  await build.getByText("פתיחת קובצי הפרויקט המאומתים", {exact:true}).waitFor();
  ensure(await build.getByRole("link", {name:"פתיחת תצוגה מקומית"}).getAttribute("href") === renewedPreview &&
    await build.getByRole("link", {name:"הורדת הפרויקט כ־ZIP"}).getAttribute("href") === completed.result.delivery.download_url,
    "Retained React build did not expose its preview and ZIP");
  const downloadStarted = page.waitForEvent("download");
  await build.getByRole("link", {name:"הורדת הפרויקט כ־ZIP"}).click();
  const projectZip = await downloadStarted;
  ensure(projectZip.url() === freshZip && projectZip.suggestedFilename() === "project.zip" &&
    !await projectZip.failure(), "Download did not use the renewed archive link");
  await shell.plan();
  const evidence = build.locator('[data-plan-section="sandbox-evidence"]');
  await evidence.locator("summary").click();
  await evidence.getByText("dev-react-vite build", {exact:true}).waitFor();
  await evidence.getByText(/390 × 844.*בדיקות דפדפן שעברו 1/).waitFor();
  const priorFailure = build.locator('[data-plan-section="sandbox-failure"]');
  await priorFailure.locator("summary").click();
  await priorFailure.getByText("src/App.tsx error TS2345", {exact:true}).waitFor();
  await build.getByText("פרויקט מאומת", {exact:true}).waitFor();
  await fits(build);
  runs.push(running);
  messages.push({id: 9, role: "user", run_id: running.id, content: "Compare the latest observation."});
  const runningPath = path + "/runs/" + running.id;
  await page.route(runningPath, route => route.fulfill({json: running}));
  await page.route(runningPath + "/stream?*", route => route.fulfill({contentType: "text/event-stream",
    body: 'data: {"id":1,"kind":"node.started","detail":{"node_id":"source"}}\n\n' +
      'data: {"id":2,"kind":"run.stage","detail":{"stage":"verify"}}\n\n'}));
  await shell.conversation(title);
  const runningPlan = panelFor(running).locator(".chat-run-details");
  await runningPlan.waitFor();
  await page.locator('.chat-live-row .badge.running').waitFor();
  await page.locator('.chat-live-row').getByText("אימות", {exact:true}).waitFor();
  ensure(!await isOpen(runningPlan), "An active plan should stay collapsed while progress is visible");
  const strip = runningPlan.locator("summary .chat-step-strip");
  await strip.locator('[data-state="completed"]').waitFor();
  await strip.locator('[aria-current="step"][data-state="started"]').waitFor();
  await strip.locator('[data-state="pending"]').getByText("בדיקה סופית", {exact:true}).waitFor();
  for (const width of [1024, 390, 320]) {
    await page.setViewportSize({width, height:760});
    ensure(await runningPlan.evaluate(node => node.clientHeight <= 72 && node.scrollWidth <= node.clientWidth + 1),
      "Collapsed progress obscured the conversation at " + width);
  }
  await shell.account("יציאה");
  ensure(!errors.length, "Execution plan raised JavaScript errors: " + errors.join(" | "));
  return "RELAY_PLAN_BROWSER_PASS";
}

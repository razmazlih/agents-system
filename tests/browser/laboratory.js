async page => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(12000);
  const fixture = FIXTURE_LAB_RUNS;
  const button = (name,owner=page)=>owner.getByRole("button",{name,exact:true});
  const heading = name=>page.getByRole("heading",{name,exact:true});
  const panel = name=>heading(name).locator("..");
  const ensure = (x,msg)=>{if(!x) throw Error(msg);};
  const calls = [];
  page.on("request",request=>{if(new URL(request.url()).pathname==="/api/lab/dashboard") calls.push(request.method());});
  await page.evaluate(()=>localStorage.setItem("relay-language","en"));await page.reload();
  async function signIn(key){
    await page.getByLabel("Access key",{exact:true}).fill(key);await button("Open workbench").click();
    await shell.navigate("Workspace");
  }
  await signIn(FIXTURE_ADMIN_KEY);
  await button("Open laboratory dashboard").click();
  const local = panel("Background learning");
  const control = local.getByLabel("Run learning when this host is idle", {exact:true});
  const tokenLimit = local.getByLabel("Daily learning token limit", {exact:true});
  const path = "/api/projects/default/learning";
  const url = suffix => new URL(path + suffix, page.url()).href;
  const headers = {Authorization:"Bearer " + FIXTURE_ADMIN_KEY};
  await local.getByText("Off", {exact:true}).waitFor();
  ensure(!await control.isChecked(), "Learning enabled without an administrator");
  await control.check();
  await tokenLimit.fill("2048");
  const saved = page.waitForResponse(response => response.url() === url("") && response.request().method() === "PATCH");
  await button("Save learning settings", local).click();
  ensure((await saved).ok(), "Could not save project learning settings");
  const configuration = await (await page.request.get(url(""), {headers})).json();
  ensure(configuration.enabled && configuration.daily_tokens === 2048, "Opt-in or daily token cap was not persisted");
  const proposed = await page.request.post(url("/cases"), {headers, data:{descriptor:{
    family:2, variation:"partial_correction", difficulty:"hard",
  }}});
  ensure(proposed.ok(), "Could not prepare the diagnostic case");
  await button("Refresh experiments").click();
  const entry = local.locator("details").filter({hasText:"Partial correction"});
  await entry.locator("summary").click();
  await button("Validate case", entry).click();
  await entry.locator("summary").filter({hasText:"Validated"}).click();
  await button("Approve for diagnostic use", entry).click();
  await entry.locator("summary").filter({hasText:"Approved"}).waitFor();
  await control.uncheck();
  await button("Save learning settings", local).click();
  await local.getByText("Off", {exact:true}).waitFor();
  ensure(await tokenLimit.inputValue() === "2048", "Disabling learning reset its budget");
  // A fixture exposes the approval boundary without staging or approving a real policy.
  const disabled = await (await page.request.get(url(""), {headers})).json();
  const autoPolicy = {id:"a".repeat(32), state:"pending", experiment:"fixture", review_digest:"b".repeat(64),
    scope:{path:"auto_deep_graph", model:"fixture:local", family:1, language:"en", revision:"c".repeat(40)},
    candidate:{max_agents:1}, baseline:{max_agents:3}, evidence:{pairs:30, gains:11, regressions:0}};
  await page.route(url(""), route => route.fulfill({json:{...disabled, policies:[autoPolicy]}}));
  await button("Refresh experiments").click();
  const autoLabel = "Automatic · Deep · workflow graph";
  const autoReview = local.locator("details").filter({hasText:autoLabel});
  await autoReview.locator("summary").click();
  // Observe and cancel at the native dialog boundary. Never authorize a fixture.
  const confirmation = await button("Approve strategy", autoReview).evaluate(element => {
    const ask = window.confirm;
    let message = "";
    try {
      window.confirm = text => { message = text; return false; };
      element.click();
      return message;
    } finally {
      window.confirm = ask;
    }
  });
  ensure(confirmation.includes(autoLabel) && confirmation.includes(autoPolicy.review_digest),
    "Auto approval did not identify the exact entry path and digest");
  await page.unroute(url(""));
  await button("Refresh experiments").click();
  await autoReview.waitFor({state:"detached"});
  const pending=panel("Pending proposals"),history=panel("Experiment history"),learning=panel("Learning records");
  await pending.waitFor();
  ensure(await pending.locator("article").count()===1,"Only the routing candidate should qualify");
  const routing = fixture.candidates.find(c=>c.kind==="routing"), workflow = fixture.candidates.find(c=>c.kind==="workflow");
  ensure((await pending.innerText()).includes(routing.id) && !(await pending.innerText()).includes(workflow.id) &&
    (await pending.innerText()).includes(routing.candidate+"/"+routing.cohort),"Qualified proposal or score mismatch");
  await button("Inspect experiment",pending).first().click();
  const inspected=history.locator('details[open][data-experiment="'+fixture.run+'"]');
  await inspected.getByText("Completed stages",{exact:true}).waitFor();
  const rejectedWorkflow = inspected.locator("section.note").filter({hasText:workflow.id});
  ensure((await inspected.innerText()).includes("Request review") && (await rejectedWorkflow.innerText()).includes("Workflow · Regression") &&
    workflow.regressions>0,"A failed workflow control did not veto review or its comparison was hidden");
  const filter = history.getByRole("combobox");
  await filter.selectOption("failure");
  await history.locator('details[data-experiment="'+fixture.failed+'"] summary').click();
  ensure((await history.innerText()).includes("Observe") && await history.locator("details").count()===1,"Failure filter or last stage incorrect");
  await filter.selectOption("rejected");
  await history.locator('details[data-experiment="'+fixture.rejected+'"] summary').click();
  ensure((await history.innerText()).includes("Routing · Regression"),"Rejected candidate hidden");
  ensure(await learning.locator("article").count()===2,"Missing learning record");
  await button("Inspect experiment",learning).first().click();
  ensure(await history.locator("details[open]").count()===1,"Learning did not open its source run");
  const studies = panel("Model and software studies");
  async function inspectStudy(id){
    const row = studies.locator('details[data-study="'+id+'"]');
    await row.locator("summary").click();return row;
  }
  const model = await inspectStudy(fixture.model);
  ensure((await model.innerText()).includes("Model policy study · Blocked") && (await model.innerText()).includes("Local inventory preflight")
    && (await model.innerText()).includes("Installed local model unavailable") &&
    (await model.locator("dt").filter({hasText:"Recorded model calls"}).locator("+ dd").innerText())==="0",
    "Actual unavailable preflight was missing or mislabeled");
  const software = await inspectStudy(fixture.software);
  ensure((await software.innerText()).includes("Simulated fixture") && !(await software.innerText()).includes("Pending review")
    && Number(await software.locator("dt").filter({hasText:"Recorded model calls"}).locator("+ dd").innerText())>0,
    "Software fixture evidence was mislabeled");
  const missing = await inspectStudy(fixture.missing_runtime);
  ensure((await missing.innerText()).includes("Software improvement · Blocked") && (await missing.innerText()).includes("Sandbox unavailable"),
    "Blocked software attempt omitted");
  await shell.account("עברית");await heading("היסטוריית ניסויים").waitFor();
  await page.setViewportSize({width:390,height:844});
  ensure(await page.evaluate(()=>document.documentElement.dir==="rtl" && document.documentElement.scrollWidth<=innerWidth),
    "Hebrew laboratory overflows on mobile");
  if (FIXTURE_LEARNING_SCREENSHOT) {
    await heading("למידה ברקע").scrollIntoViewIfNeeded();
    await page.screenshot({path:FIXTURE_LEARNING_SCREENSHOT,animations:"disabled"});
  }
  await shell.account("English");await heading("Experiment history").waitFor();
  ensure(calls.length && calls.every(method=>method==="GET"),"Unexpected dashboard mutation");
  // Supply only the operator projection. The message uses the normal API.
  // The lifecycle tests exercise evidence binding with synthetic fixtures.
  await page.route("**/api/projects/default/learning/strategies", route =>
    route.fulfill({json:{strategies:[{family:2,language:"en"}]}}));
  const autoRoutes = url("/strategies?path=auto_deep_graph");
  await page.route(autoRoutes, route => route.fulfill({json:{strategies:[{family:7,language:"en"}]}}));
  await shell.navigate("Conversations");
  const chooser = page.getByLabel("Approved strategy (when compatible)", {exact:true});
  const depth = page.getByRole("slider", {name:"Depth level", exact:true});
  await button("Chat options").click();
  ensure(!await page.locator("#chat-options details").evaluate(node => node.open),
    "Auto opened the advanced execution controls");
  ensure(!await chooser.isVisible(), "Default Auto must not offer unapproved tags");
  await depth.press("ArrowRight");
  await chooser.waitFor({state:"visible"});
  await chooser.selectOption("7-en");
  ensure(await chooser.locator("option").count() === 2, "Auto offered a Dynamic-only approval");
  await depth.press("ArrowLeft");
  await chooser.waitFor({state:"hidden"});
  await depth.press("ArrowRight");
  await chooser.waitFor({state:"visible"});
  ensure(await chooser.inputValue() === "", "A previous depth retained an approval selection");
  await chooser.selectOption("7-en");
  await page.emulateMedia({colorScheme:"dark",reducedMotion:"reduce"});
  await page.waitForFunction(() => document.documentElement.dataset.theme === "dark");
  ensure(await chooser.evaluate(node => {
    const box = node.getBoundingClientRect();
    return box.top >= 0 && box.bottom <= innerHeight && box.left >= 0 && box.right <= innerWidth &&
      document.documentElement.scrollWidth <= innerWidth;
  }), "The approved route was clipped in the mobile composer");
  if (FIXTURE_STRATEGY_SCREENSHOT)
    await page.screenshot({path:FIXTURE_STRATEGY_SCREENSHOT,animations:"disabled"});
  await page.emulateMedia({colorScheme:null,reducedMotion:null});
  await chooser.press("Escape");
  const autoPosted = page.waitForRequest(request => request.method() === "POST" &&
    /\/api\/projects\/default\/conversations\/[^/]+\/messages$/.test(new URL(request.url()).pathname));
  await page.getByLabel("Message Relay", {exact:true}).fill("Compare the two release schedules and review compatibility.");
  await button("Send message").click();
  const autoRequest = await autoPosted;
  const autoBody = autoRequest.postDataJSON();
  ensure(autoBody.runtime_family === 7 && autoBody.runtime_language === "en" && autoBody.strength === "deep" &&
    autoBody.mode === "auto" && (await autoRequest.response())?.status() === 202,
    "A selected Auto strategy must reach the ordinary message API");
  await button("Send message").waitFor();
  await button("Chat options").click();
  await chooser.waitFor({state:"visible"});
  ensure(await chooser.inputValue() === "", "Auto reused an explicit strategy on a different task");
  await depth.press("ArrowLeft");
  await depth.press("Escape");
  await shell.mode("dynamic");
  await button("Chat options").click();
  await chooser.selectOption("2-en");
  ensure(await chooser.locator("option").count() === 2, "Dynamic offered an Auto-only approval");
  await chooser.press("Escape");
  const posted = page.waitForRequest(request => request.method() === "POST" &&
    /\/api\/projects\/default\/conversations\/[^/]+\/messages$/.test(new URL(request.url()).pathname));
  await page.getByLabel("Message Relay", {exact:true}).fill("Compare two document revisions");
  await button("Send message").click();
  const message = await posted;
  const body = message.postDataJSON();
  ensure(body.runtime_family === 2 && body.runtime_language === "en" && body.strength === "medium" &&
    body.mode === "dynamic" && (await message.response())?.status() === 202,
    "The selected strategy scope did not reach the ordinary conversation API");
  await page.unroute("**/api/projects/default/learning/strategies");
  await page.unroute(autoRoutes);
  for(const key of [FIXTURE_OPERATOR_KEY,FIXTURE_VIEWER_KEY]){
    const count = calls.length;
    await shell.account("Sign out");await signIn(key);
    await panel("Recent project work").getByRole("heading", {name:"Tasks", exact:true}).waitFor();
    ensure(!await button("Laboratory").count() && !await button("Open laboratory dashboard").count() && calls.length===count,
      "Non-administrator queried the lab dashboard");
    const response=await page.request.get(new URL("/api/lab/dashboard",page.url()).href,{headers:{Authorization:"Bearer "+key}});
    ensure(response.status()===403,"Dashboard API role denial missing");
    for (const suffix of ["", "/cases", "/runtime-policies"]) {
      ensure((await page.request.get(url(suffix), {headers:{Authorization:"Bearer "+key}})).status() === 403,
        "Local learning data visible without administrator authorization");
    }
  }
  return "RELAY_LAB_DASHBOARD_BROWSER_PASS";
}

async (page) => {
  const shell = (BROWSER_SHELL)(page);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(12000);
  const ensure = (ok, message) => { if (!ok) throw Error(message); };
  const base = new URL("/api/projects", page.url()).href;
  const project = "chat-routing";
  const headers = {Authorization: "Bearer " + FIXTURE_ROLE_KEY};
  async function setup(url, data) {
    const response = await page.request.post(url, {headers, data});
    ensure(response.ok(), "Research setup failed: " + response.status());
  }
  async function signIn(key = FIXTURE_ROLE_KEY) {
    await page.getByLabel("מפתח גישה", {exact: true}).fill(key);
    await page.getByRole("button", {name: "כניסה לסביבת העבודה", exact: true}).click();
  }
  await setup(base, {id: project, title: "ניתוב שיחה"});
  await signIn(FIXTURE_OPERATOR_KEY);
  await shell.savedProject(project);
  const draft = page.getByRole("textbox", {name:"הודעה ל־Relay", exact:true});
  const newChat = page.getByRole("button", {name:"שיחה חדשה", exact:true});
  const retry = page.getByRole("button", {name:"שליחה שוב", exact:true});
  const reject = page.getByRole("button", {name:"דחיית הפעולה", exact:true});
  const latestReply = page.locator(".assistant-message").last();
  async function approvals() {
    const response = await page.request.get(base + "/" + project + "/integrations", {headers});
    ensure(response.ok(), "Could not read the project approvals");
    return (await response.json()).approvals.length;
  }
  async function sendMessage(text) {
    await draft.fill(text);
    await draft.press("Enter");
  }
  async function checkNoEvidence(text) {
    await latestReply.locator(".reply-markdown > p").filter({hasText:text}).waitFor();
    ensure(!await latestReply.locator(".chat-citation, .chat-sources").count(), "Unavailable evidence became a citation");
    ensure(!await retry.count() && !await page.locator(".run-error:visible").count() &&
      !await page.locator(".error-report[open]").count(), "Provider exhaustion appeared as a failed turn");
  }
  const previousApprovals = await approvals();
  await newChat.click();
  await sendMessage("מה קורה?");
  await latestReply.locator(".reply-markdown > p").first().waitFor();
  ensure(await approvals() === previousApprovals, "A casual Hebrew greeting created a research approval");
  await newChat.click();
  await sendMessage("האם אתה יכול לבנות מערכות?");
  await latestReply.getByText("לבנות ולבדוק פרויקטי קוד בסביבה מבודדת", {exact:true}).waitFor();
  ensure(await latestReply.locator(".reply-markdown li").filter({hasText:"יש להגדיר את סביבת הביצוע המקומית"}).count() === 3,
    "The capability report did not expose the unavailable execution broker");
  ensure(await approvals() === previousApprovals, "A capability question created a research approval");
  await newChat.click();
  await sendMessage("תיקון: שם הקובץ הוא גפן. מהו השם העדכני? ענה בשם בלבד.");
  await latestReply.locator(".reply-markdown > p").first().waitFor();
  ensure(await approvals() === previousApprovals, "A supplied correction created a research approval");
  await newChat.click();
  await sendMessage("תספר לי חדשות מהיום");
  await page.locator('.chat-web-activity[data-stage="search"]').filter({hasText:"html.duckduckgo.com"}).waitFor();
  ensure(!await page.locator(".chat-approval").count() && await approvals() === previousApprovals,
    "A fresh operator search created an approval while running");
  await checkNoEvidence("לא הצלחתי לאמת");
  await shell.plan();
  await page.locator(".chat-plan-body").getByText("חיפוש אוטומטי באינטרנט", {exact:false}).waitFor();
  ensure(await approvals() === previousApprovals, "A direct search left an approval in the inbox");
  await newChat.click();
  await sendMessage("I booked a tour last week. What are the current opening hours of Cedar Observatory?");
  await page.locator(".run-error:visible").filter({hasText:"לא נשלח חיפוש"}).waitFor();
  ensure(!await page.locator(".error-report[open], .chat-approval").count() && await approvals() === previousApprovals,
    "A mixed turn leaked into the approval workflow");
  const beforeOff = await approvals();
  await setup(base + "/" + project + "/integrations/chat-search/policy", {enabled:false});
  await newChat.click();
  await sendMessage("Search for bird migration");
  await page.locator(".run-error").filter({hasText:"החיפוש באינטרנט כבוי"}).waitFor();
  ensure(!await page.locator(".error-report[open], .chat-approval").count() && await approvals() === beforeOff,
    "Disabled public search asked for review or opened an unexpected error dialog");
  await setup(base + "/" + project + "/integrations/chat-search/policy", {enabled:true, expanded_discovery:false});
  await newChat.click();
  const repeated = "Search the web for stork migration";
  await sendMessage(repeated);
  await checkNoEvidence("I could not verify");
  await page.reload();
  await signIn();
  await shell.savedProject(project);
  await shell.conversation(repeated);
  await checkNoEvidence("I could not verify");
  await sendMessage(repeated);
  await page.locator(".assistant-message").nth(1).getByText(/I could not verify/).waitFor();
  await checkNoEvidence("I could not verify");
  ensure(await approvals() === previousApprovals, "A repeated search escalated the configured scope to a review");
  await setup(base + "/" + project + "/integrations", {id:"custom-source", kind:"web",
    config:{search_provider:"duckduckgo", allowed_hosts:["en.wikipedia.org"]}});
  await setup(base + "/" + project + "/integrations/custom-source/state", {enabled:true});
  const individual = "Search for stork migration. Include seasonal patterns.";
  await sendMessage(individual);
  await page.getByText("en.wikipedia.org", {exact:false}).filter({visible:true}).first().waitFor();
  const scope = page.locator(".chat-approval .review-data");
  await scope.getByText("מונחי החיפוש שעשויים להישלח", {exact:true}).waitFor();
  const grant = await scope.innerText();
  ensure(grant.includes("en.wikipedia.org") && grant.includes("html.duckduckgo.com") &&
    grant.includes("stork migration") && !grant.includes("GET up to"), "Web review obscured the public scope");
  await page.setViewportSize({width:390,height:844});
  ensure(await scope.evaluate(node => node.scrollWidth <= node.clientWidth + 1 &&
    node.clientWidth > innerWidth * .7), "Long research scope collapsed on a phone");
  if (FIXTURE_REVIEW_MOBILE) {
    await reject.scrollIntoViewIfNeeded();
    await page.screenshot({path:FIXTURE_REVIEW_MOBILE, animations:"disabled"});
  }
  await page.setViewportSize({width:1280,height:920});
  await reject.click();
  const report = page.getByRole("dialog", {name:"דוח שגיאה לקודקס"});
  await report.waitFor();
  const diagnostic = await report.getByRole("textbox").inputValue();
  ensure(diagnostic.includes("research_denied") && diagnostic.includes("Conversation run failed"),
    "The declined research action produced an unexpected error report");
  await report.getByRole("button", {name:"סגירה", exact:true}).click();
  await retry.waitFor();
  await draft.fill("מה קורה?");
  await page.getByRole("button", {name:"שליחת הודעה", exact:true}).click();
  await page.locator(".assistant-message").nth(2).locator(".reply-markdown > p").first().waitFor();
  await page.reload();
  await signIn();
  await shell.savedProject(project);
  await shell.conversation(repeated);
  await page.locator(".user-message").filter({hasText:"מה קורה?"}).waitFor();
  ensure(await page.locator(".user-message").filter({hasText:repeated}).count() === 2 &&
    !await page.locator(".user-message").filter({hasText:individual}).count() && !await retry.count(),
    "Replacing a denied turn removed a completed question or restored the denied turn");
  await page.locator(".assistant-message").first().getByText(/I could not verify/).waitFor();
  ensure(errors.length === 0, errors.join(" | "));
  return "RELAY_CHAT_ROUTING_PASS";
};

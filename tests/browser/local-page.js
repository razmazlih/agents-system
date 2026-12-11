async (page) => {
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(12000);
  await page.getByLabel(/^(Access key|מפתח גישה)$/).fill(FIXTURE_ROLE_KEY);
  await page.getByRole("button", {name: /^(Open workbench|כניסה לסביבת העבודה)$/}).click();
  const draft = page.getByRole("textbox", {name: /^(Message Relay|הודעה ל־Relay)$/});
  await draft.fill(FIXTURE_PROMPT);
  const submitted = page.waitForRequest(request => request.method() === "POST" && request.url().endsWith("/messages"));
  await draft.press("Enter");
  if ((await submitted).postDataJSON().mode !== "auto") throw Error("Expected Auto mode");
  await page.locator(".assistant-message").last().getByText("122", {exact: true}).waitFor();
  await page.locator(".chat-run").last().locator("summary").filter({hasText: /^(Thinking process|תהליך החשיבה)/}).click();
  await page.locator(".plan-mode").waitFor();
  if (errors.length) throw Error(errors.join(" | "));
  return "RELAY_LOCAL_PAGE_UI_PASS";
};

async (page) => {
  let checkpoint = "startup";
  class ChatShellAssertion extends Error {}
  try {
  const shell = (BROWSER_SHELL)(page);
  const button = name => page.getByRole("button", {name, exact: true});
  const message = page.getByRole("textbox", {name: "הודעה ל־Relay", exact: true});
  const ensure = (ok, detail) => { if (!ok) throw new ChatShellAssertion(detail); };
  const posts = [];
  const errors = [];
  const modes = [];
  const strengths = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", request => {
    if (request.method() === "POST") {
      const path = new URL(request.url()).pathname;
      posts.push(path);
      if (path.endsWith("/messages")) {
        modes.push(request.postDataJSON().mode);
        strengths.push(request.postDataJSON().strength);
      }
    }
  });

  const dialog = page.getByRole("dialog", {name:"דוח שגיאה לקודקס"});
  const report = dialog.getByRole("textbox");
  const dismiss = () => dialog.getByRole("button", {name:"סגירה"}).click();
  const masked = await page.evaluate(async () => {
    const {requestContext} = await import("/error-report.js");
    return requestContext("projects/research/conversations/operations/runs/stream/stream?after=private#private", "GET").request;
  });
  ensure(masked === "GET /api/projects/{id}/conversations/{id}/runs/{id}/stream",
    "Route keywords used as identifiers must still be masked");
  const accessKey = page.getByLabel("מפתח גישה", {exact:true});
  if (FIXTURE_LOGIN_SCREENSHOT_PATH) {
    await accessKey.waitFor();
    await page.emulateMedia({colorScheme:"dark"});
    await page.waitForFunction(() => document.documentElement.dataset.theme === "dark");
    await page.screenshot({path:FIXTURE_LOGIN_SCREENSHOT_PATH, animations:"disabled"});
    await page.emulateMedia({colorScheme:null});
  }
  await accessKey.fill("short");
  ensure(await accessKey.evaluate(node => node.validity.tooShort), "Sign-in accepted a short key");
  ensure(await accessKey.evaluate(node => node.maxLength) === FIXTURE_ROLE_KEY.length,
    "Sign-in length must accept the configured fixture keys");
  await accessKey.fill("invalid-fixture-key".padEnd(32, "x"));
  await button("כניסה לסביבת העבודה").click();
  await page.getByText("יש לבדוק את מפתח הגישה ולנסות שוב.", {exact:true}).waitFor();
  await dialog.waitFor();
  const loginReport = await report.inputValue();
  ensure(loginReport.includes("GET /api/session") && loginReport.includes("HTTP 401") &&
    loginReport.includes("Submit sign-in") && loginReport.includes("HTTP error response received") &&
    loginReport.includes("application/json") && loginReport.includes("Chrome ") &&
    !loginReport.includes("invalid-fixture-key") && !loginReport.includes(FIXTURE_ROLE_KEY) &&
    !loginReport.includes(new URL(page.url()).origin), "Incorrect sign-in report");
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"], {origin:new URL(page.url()).origin});
  await dialog.getByRole("button", {name:"העתקת הפרומפט"}).click();
  ensure(await page.evaluate(() => navigator.clipboard.readText()) === loginReport, "Clipboard lost the diagnostic prompt");
  await page.keyboard.press("Escape");
  await dialog.waitFor({state:"hidden"});
  ensure(await accessKey.evaluate(node => node === document.activeElement && node.getAttribute("aria-invalid") === "true"),
    "Access-key error did not identify and focus the field");
  await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await message.waitFor();
  ensure(await button("אפשרויות שיחה").getAttribute("aria-description") === "אוטומטי · בינוני",
    "The settings action should announce the current mode and depth");
  const chatOptions = page.locator("#chat-options");
  async function checkOptionsMotion(open) {
    const motion = await chatOptions.evaluate(async panel => {
      const trigger = document.querySelector('[aria-controls="chat-options"]');
      const height = () => panel.getBoundingClientRect().height;
      const start = height();
      trigger.click();
      height();
      const samples = [];
      for (let frame = 0; frame < 45 && panel.getAnimations().some(animation => animation.playState === "running"); frame++) {
        await new Promise(resolve => requestAnimationFrame(resolve));
        samples.push(height());
      }
      return {expanded: !panel.inert, start, end: height(), samples};
    });
    const {start, end, samples, expanded} = motion;
    const intermediate = samples.some(height => height > Math.min(start, end) + 1 && height < Math.max(start, end) - 1);
    ensure(expanded === open && (open ? end > start : end < start) && intermediate,
      "Chat options jumped between sizes");
  }
  async function checkDepthDrag(slider, rtl) {
    await page.waitForFunction(() => !document.getElementById("chat-options").getAnimations().length);
    const box = await slider.boundingBox();
    const x = fraction => box.x + box.width * (rtl ? 1 - fraction : fraction);
    const y = box.y + box.height / 2;
    await page.mouse.click(x(.25), y);
    ensure(await slider.inputValue() === "1", "Clicking the track should select the nearest depth");
    await page.mouse.move(x(.25), y);
    await page.mouse.down();
    await page.mouse.move(x(1), y, {steps:8});
    ensure(await slider.inputValue() === "4", "Dragging toward the high end should update depth before release");
    await page.mouse.move(x(0), y, {steps:8});
    ensure(await slider.inputValue() === "0", "Reversing the drag should reach the low end");
    const thumb = slider.locator("..").locator(".depth-thumb");
    await page.mouse.move(x(.58), y, {steps:6});
    const held = await thumb.boundingBox();
    ensure(Math.abs(held.x + held.width / 2 - x(.58)) < 2, "The thumb should follow the pointer between stops");
    await page.mouse.up();
    ensure(await slider.inputValue() === "2", "Release should retain the selected depth");
    await page.waitForFunction(center => {
      const rect = document.querySelector(".depth-thumb").getBoundingClientRect();
      return Math.abs(rect.x + rect.width / 2 - center) < 2;
    }, x(.5));
  }
  await checkOptionsMotion(true);
  await checkOptionsMotion(false);
  ensure(await chatOptions.evaluate(panel => {
    const trigger = document.querySelector('[aria-controls="chat-options"]');
    trigger.click();
    trigger.click();
    return panel.inert && trigger.getAttribute("aria-expanded") === "false";
  }), "Rapid toggling left the options in an inconsistent state");
  await button("אפשרויות שיחה").click();
  const hebrewDepth = page.getByRole("slider", {name:"רמת העמקה", exact:true});
  const depthScale = page.locator(".depth-labels");
  ensure((await depthScale.locator("span").allTextContents()).join(" · ") === "מהיר · קל · בינוני · מעמיק · גבוה",
    "The depth scale should show every available setting");
  ensure(await depthScale.locator("[data-selected]").textContent() === "בינוני",
    "The depth scale should highlight the current setting");
  await checkDepthDrag(hebrewDepth, true);
  await hebrewDepth.press("Escape");
  const screenshot = FIXTURE_HOME_SCREENSHOT_PATH;
  const mobileHomeScreenshot = FIXTURE_HOME_MOBILE_SCREENSHOT_PATH;
  if (screenshot || mobileHomeScreenshot) {
    await page.emulateMedia({colorScheme: "light"});
    await page.evaluate(() => document.activeElement.blur());
    await page.mouse.move(0, 0);
    await page.setViewportSize({width: 1440, height: 900});
    if (screenshot) await page.screenshot({path: screenshot, animations: "disabled"});
    if (mobileHomeScreenshot) {
      await page.setViewportSize({width: 390, height: 844});
      await button("אפשרויות שיחה").click();
      await hebrewDepth.waitFor();
      await page.screenshot({path: mobileHomeScreenshot, animations: "disabled"});
      await hebrewDepth.press("Escape");
      await page.setViewportSize({width: 1440, height: 900});
    }
  }
  const starter = button("תכנון משימה");
  await starter.focus();
  await starter.press("Enter");
  ensure((await message.inputValue()).trim() && await message.evaluate(node => document.activeElement === node),
    "A starter did not place a draft in the focused composer");
  ensure(!posts.some(path => path.endsWith("/conversations") || path.endsWith("/messages")),
    "Choosing a starter sent or persisted the prompt");
  const starterDraft = await message.inputValue();
  const toolsLauncher = page.locator(".top .tool-launch");
  const toolsDirectory = page.getByRole("dialog", {name: "כלי עבודה", exact: true});
  const closeTools = toolsDirectory.getByRole("button", {name: "סגירת כלי העבודה", exact: true});
  checkpoint = "desktop_tools";
  const railTools = page.locator("#relay-sidebar").getByRole("button", {name: "עיון בכלי העבודה", exact: true});
  await railTools.waitFor();
  ensure(await railTools.getAttribute("aria-controls") === "work-tools",
    "The chat sidebar did not expose the shared work tools directory");
  await toolsLauncher.press("Enter");
  await toolsDirectory.waitFor();
  ensure(await toolsDirectory.getByRole("button", {name: "סביבת עבודה", exact: true}).isVisible(),
    "Tool directory did not expose the workspace from the chat header");
  ensure(await toolsDirectory.locator(".work-tool-card").evaluateAll(cards => cards.every(card =>
    document.getElementById(card.getAttribute("aria-describedby"))?.textContent.trim())),
    "A work tool is missing its description");
  ensure(await closeTools.evaluate(node => node === document.activeElement),
    "Opening work tools did not focus the dialog");
  const toolSearch = toolsDirectory.getByRole("searchbox", {name:"חיפוש כלי", exact:true});
  await toolSearch.fill("סביבת עבודה");
  ensure(await toolsDirectory.getByRole("button", {name:"סביבת עבודה", exact:true}).isVisible() &&
    !(await toolsDirectory.getByRole("button", {name:"תפעול", exact:true}).isVisible()),
    "Searching work tools did not keep only matching tools available");
  await toolSearch.press("ArrowDown");
  ensure(await toolsDirectory.getByRole("button", {name:"סביבת עבודה", exact:true})
    .evaluate(node => node === document.activeElement), "ArrowDown did not focus the first matching tool");
  await toolSearch.fill("אין כלי תואם");
  ensure(await toolsDirectory.getByRole("status").isVisible() &&
    (await toolsDirectory.locator(".work-tool-card:visible").count()) === 0,
    "An empty tool search did not explain that there were no matches");
  await closeTools.focus();
  await page.keyboard.press("Escape");
  await toolsDirectory.waitFor({state: "hidden"});
  ensure(await toolsLauncher.evaluate(node => node === document.activeElement) && await message.inputValue() === starterDraft,
    "Closing work tools lost focus or changed the draft");
  await page.keyboard.press("Alt+/");
  await toolsDirectory.waitFor();
  ensure(await toolSearch.evaluate(node => node === document.activeElement),
    "The work tools shortcut did not focus search");
  await page.keyboard.press("Escape");
  await toolsDirectory.waitFor({state:"hidden"});
  await toolsLauncher.click();
  await toolSearch.fill("");
  await toolSearch.press("Enter");
  ensure(await toolsDirectory.isVisible(), "Submitting an empty tool search navigated unexpectedly");
  await toolSearch.fill("סביבת עבודה");
  await toolSearch.press("Enter");
  await page.locator('.shell[data-page="workspace"]').waitFor();
  const projectField = page.getByLabel("פרויקט", {exact:true});
  await projectField.fill("another-project");
  await projectField.press("Tab");
  ensure(await projectField.inputValue() === "another-project" && await page.locator(".shell").getAttribute("data-page") === "workspace",
    "Leaving the project field unexpectedly navigated");
  await button("חזרה לשיחה").click();
  await message.waitFor();
  ensure(await message.inputValue() === starterDraft, "Returning from tools lost the draft");
  await button("שיחה חדשה").click();
  ensure(!posts.some(path => path.endsWith("/conversations")), "New chat eagerly created a history entry");
  await button("הגדרות").click();
  const appearance = page.getByRole("combobox", {name: "מראה", exact: true});
  await appearance.selectOption("dark");
  ensure(await page.locator("html").getAttribute("data-theme") === "dark", "Dark selection was ignored");
  await page.reload();
  await page.getByLabel("מפתח גישה", {exact: true}).waitFor();
  ensure(await page.locator("html").getAttribute("data-theme") === "dark", "Manual theme was lost on reload");
  await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await button("הגדרות").click();
  await appearance.selectOption("light");
  ensure(await page.locator("html").getAttribute("data-theme") === "light", "Light selection was ignored");
  await appearance.selectOption("system");
  await page.emulateMedia({colorScheme: "dark"});
  await page.waitForFunction(() => document.documentElement.dataset.theme === "dark");
  await page.emulateMedia({colorScheme: "light"});
  await page.waitForFunction(() => document.documentElement.dataset.theme === "light");
  await button("הגדרות").click();

  checkpoint = "mobile_layout";
  await page.setViewportSize({width: 320, height: 568});
  await page.emulateMedia({reducedMotion: "reduce"});
  await button("אפשרויות שיחה").click();
  ensure(await chatOptions.evaluate(node => {
    const bounds = node.getBoundingClientRect();
    const composer = node.closest(".conversation-composer").getBoundingClientRect();
    return bounds.left >= composer.left && bounds.right <= composer.right &&
      bounds.top >= composer.top && bounds.bottom <= composer.bottom &&
      bounds.left >= 0 && bounds.right <= innerWidth && bounds.bottom <= innerHeight;
  }), "Chat options should expand inside the composer on the smallest phone viewport");
  const routingSummary = chatOptions.locator("summary");
  await routingSummary.press("Enter");
  const smallModeGrid = chatOptions.getByRole("radiogroup", {name:"מצב ביצוע"});
  await smallModeGrid.waitFor();
  ensure(await smallModeGrid.evaluate(grid => [...grid.children].every(choice => {
    const item = choice.getBoundingClientRect();
    return item.top >= 0 && item.bottom <= innerHeight && item.left >= 0 && item.right <= innerWidth;
  })), "The full execution grid should fit on the smallest phone viewport");
  ensure(await chatOptions.evaluate(node => matchMedia("(prefers-reduced-motion: reduce)").matches &&
    [getComputedStyle(node), getComputedStyle(node.querySelector("details"), "::details-content"),
      getComputedStyle(node.querySelector("summary"), "::after")].every(style => style.transitionDuration === "0s")),
    "Reduced motion animated the chat options or execution controls");
  await routingSummary.press("Enter");
  await page.keyboard.press("Escape");
  await page.emulateMedia({reducedMotion: "no-preference"});
  await page.setViewportSize({width: 390, height: 844});
  ensure(await page.getByRole("group", {name:"הגדרות כתיבה", exact:true}).evaluate(node => {
    const project = node.querySelector(".chat-compose-project bdi");
    const options = node.querySelector(".chat-options-toggle");
    const seam = Math.abs(project.closest("button").getBoundingClientRect().left - options.getBoundingClientRect().right);
    return node.getBoundingClientRect().width <= 140 && project.scrollWidth <= project.clientWidth &&
      options.getBoundingClientRect().width >= 44 && !options.textContent.trim() && seam <= 1;
  }), "The composer settings lost their compact layout or their touch target");
  checkpoint = "drawer_motion";
  // Observe motion in both directions. The visual state changes before keyboard focus is handed back.
  await page.evaluate(() => {
    window.drawerMotions = [];
    const rail = document.getElementById("relay-sidebar");
    const observer = new MutationObserver(() => {
      for (const animation of rail.getAnimations()) {
        if (window.drawerMotions.includes(animation) || !animation.effect.getKeyframes().some(frame => frame.transform)) continue;
        window.drawerMotions.push(animation);
      }
    });
    observer.observe(rail, {attributes: true});
  });
  const opener = button("פתיחת סרגל הצד");
  await opener.focus();
  await opener.press("Enter");
  const drawer = page.getByRole("dialog", {name: "סרגל הצד", exact: true});
  await drawer.waitFor();
  ensure(await drawer.evaluate(node => node.contains(document.activeElement)), "Drawer did not receive keyboard focus");
  await page.keyboard.press("Shift+Tab");
  ensure(await drawer.evaluate(node => node.contains(document.activeElement)), "Backward tab escaped the drawer");
  await page.waitForFunction(() => window.drawerMotions.length === 1);
  ensure(await railTools.isVisible(), "The mobile drawer did not expose work tools");
  ensure(await drawer.evaluate(node => {
    const mark = node.querySelector(".brand .mark").getBoundingClientRect();
    const word = node.querySelector(".brand > span").getBoundingClientRect();
    return mark.left > word.right &&
      Math.abs((mark.top + mark.bottom) / 2 - (word.top + word.bottom) / 2) <= 1;
  }), "The logo and wordmark are misaligned in the RTL drawer");
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => window.drawerMotions.length === 2);
  await drawer.waitFor({state: "hidden"});
  ensure(await opener.evaluate(node => document.activeElement === node), "Escape lost the drawer opener focus");

  await toolsLauncher.click();
  await toolsDirectory.waitFor();
  ensure(await toolsDirectory.evaluate(node => {
    const {left, right, top, bottom} = node.getBoundingClientRect();
    return left >= 0 && top >= 0 && right <= innerWidth && bottom <= innerHeight && node.scrollWidth === node.clientWidth;
  }), "The tools directory overflows the mobile viewport");
  if (FIXTURE_WORK_TOOLS_SCREENSHOT_PATH) {
    await page.screenshot({path: FIXTURE_WORK_TOOLS_SCREENSHOT_PATH, animations: "disabled"});
  }
  await page.keyboard.press("Escape");
  await toolsDirectory.waitFor({state: "hidden"});
  ensure(await toolsLauncher.evaluate(node => document.activeElement === node),
    "Closing the mobile tools directory should return focus to the header launcher");

  await page.emulateMedia({reducedMotion: "reduce"});
  await opener.press("Enter");
  await drawer.waitFor();
  ensure(await drawer.evaluate(node => !node.getAnimations().length), "Reduced motion animated the drawer opening");
  await page.keyboard.press("Escape");
  await drawer.waitFor({state: "hidden"});
  ensure(await page.evaluate(() => window.drawerMotions.length === 2), "Reduced motion animated the drawer closing");
  await page.emulateMedia({reducedMotion: "no-preference"});

  checkpoint = "locale_layout";
  await shell.account("English");
  const options = button("Chat options");
  await options.focus();
  await options.press("Enter");
  const strength = page.getByRole("slider", {name:"Depth level", exact:true});
  ensure(await strength.inputValue() === "2" && await strength.evaluate(node => node === document.activeElement),
    "Opening the menu should focus the default medium depth");
  await checkDepthDrag(strength, false);
  await strength.press("Home");
  for (const [index, label] of ["Quick", "Light", "Medium", "Deep", "High"].entries()) {
    if (index) await strength.press("ArrowRight");
    ensure(await strength.inputValue() === String(index) && await strength.getAttribute("aria-valuetext") === label,
      `Keyboard selection should announce depth ${label}`);
    ensure(await depthScale.locator("[data-selected]").textContent() === label,
      `Keyboard selection should highlight depth ${label}`);
  }
  await strength.hover();
  await page.mouse.wheel(0, 100);
  await page.waitForFunction(() => document.querySelector(".depth-picker input").getAttribute("aria-valuetext") === "Deep");
  ensure(await options.getAttribute("aria-description") === "Automatic · Deep", "Wheel selection did not update the composer");
  await strength.press("End");
  await chatOptions.locator("summary").click();
  const modeChoices = chatOptions.getByRole("radiogroup", {name:"Execution mode", exact:true});
  const automatic = modeChoices.getByRole("radio", {name:"Automatic", exact:true});
  const direct = modeChoices.getByRole("radio", {name:"Direct", exact:true});
  ensure(await automatic.isChecked() && await direct.getAttribute("aria-describedby"),
    "Mode choices should expose the selection and an explanation");
  await direct.hover();
  await chatOptions.locator(".chat-mode-help").filter({hasText:"Answer in one step."}).waitFor();
  ensure(await modeChoices.evaluate(grid => {
    const icons = [...grid.querySelectorAll("svg path")].map(path => path.getAttribute("d"));
    const bounds = grid.getBoundingClientRect();
    return icons.length >= 6 && icons.length === new Set(icons).size &&
      grid.scrollHeight <= grid.clientHeight &&
      [...grid.children].every(choice => choice.getBoundingClientRect().bottom <= bounds.bottom);
  }), "Every execution mode should show its own icon in the grid without scrolling");
  await automatic.focus();
  await automatic.press("ArrowDown");
  ensure(await direct.isChecked() && (await options.getAttribute("aria-description")).startsWith("Direct"),
    "Keyboard selection did not update the execution mode");
  await direct.press("Escape");
  ensure(await options.getAttribute("aria-expanded") === "false", "Escape did not close execution choices");
  await shell.account("עברית");
  const line = "מה אפשר לעשות כאן?";
  const prompt = line + "\nסכם בקצרה";
  await message.fill(line);
  await message.press("Shift+Enter");
  await message.pressSequentially("סכם בקצרה");
  ensure(await message.inputValue() === prompt && !posts.some(path => path.endsWith("/messages")),
    "Shift+Enter did not preserve a multiline draft");
  await page.route("**/conversations/*/messages", route => route.fulfill({
    status: 503, json: {detail: "Fixture temporarily unavailable"},
  }), {times: 1});
  let releaseCreation;
  const holdCreation = new Promise(resolve => { releaseCreation = resolve; });
  await page.route("**/projects/default/conversations", async route => {
    if (route.request().method() === "POST") await holdCreation;
    await route.continue();
  });
  checkpoint = "first_send";
  const creating = page.waitForRequest(request => request.method() === "POST" && request.url().endsWith("/conversations"));
  await message.press("Enter");
  await creating;
  await message.press("Enter");
  releaseCreation();
  await page.getByText("Fixture temporarily unavailable", {exact: true}).waitFor();
  await dialog.waitFor();
  const sendReport = await report.inputValue();
  ensure(sendReport.includes("POST /api/projects/{id}/conversations/{id}/messages") && sendReport.includes("HTTP 503") &&
    sendReport.includes("Send chat message") && !sendReport.includes(prompt) && !sendReport.includes(FIXTURE_ROLE_KEY) &&
    !sendReport.includes("Fixture temporarily unavailable"), "Missing context or private text in the default report");
  await dialog.getByRole("checkbox", {name:/צירוף הודעת השגיאה המקורית/}).check();
  ensure((await report.inputValue()).includes("Fixture temporarily unavailable"), "Could not include the original error");
  const shareText = dialog.getByRole("checkbox", {name:/צירוף טקסט ההודעה שנשלחה/});
  await shareText.check();
  ensure((await report.inputValue()).includes(JSON.stringify(prompt)), "The explicit opt-in did not include the sent message");
  await shareText.uncheck();
  ensure(!(await report.inputValue()).includes(JSON.stringify(prompt)), "The sent message remained after opt-out");
  await dismiss();
  ensure(await message.inputValue() === prompt, "First submission failure discarded the draft");
  ensure(posts.filter(path => path.endsWith("/conversations")).length === 1,
    "The first submission created more than one conversation");
  await page.waitForFunction(() => !document.querySelector(".chat-send").disabled);
  await message.press("Enter");
  // A streaming preview can appear while the composer is still busy. Continue
  // to the next turn only after this answer is committed to the transcript.
  const savedAnswers = page.locator(".assistant-message[data-message-id]");
  await savedAnswers.first().waitFor();
  const attempts = posts.filter(path => path.endsWith("/messages"));
  ensure(attempts.length === 2 && attempts[0] === attempts[1] &&
    posts.filter(path => path.endsWith("/conversations")).length === 1 &&
    await page.locator(".user-message").count() === 1, "Retry duplicated a conversation or message");
  ensure(modes.length === 2 && modes.every(mode => mode === "direct"), "Keyboard-selected mode did not reach both submissions");
  ensure(strengths.length === 2 && strengths.every(value => value === "strong"), "Retry lost its chosen strength");
  const details = page.locator("summary").filter({hasText: /^תהליך החשיבה/});
  await details.waitFor();
  ensure(!await details.evaluate(node => node.parentElement.open), "Run details were open by default");
  await details.click();
  await shell.details(/^מידע על ההרצה$/, page.locator(".chat-run").last());
  await page.getByText("גודל הצוות · 0 מתוך 4 תתי־סוכנים · חזק", {exact:true}).waitFor();
  await details.click();
  // A long user turn overflows the transcript. A reader at the end should follow the reply.
  const transcript = page.locator(".chat-scroll");
  await message.fill("פרט את השלבים. ".repeat(45));
  await message.press("Enter");
  const activity = page.locator('.run-status[data-active="true"]');
  await activity.waitFor();
  const activePlan = page.locator(".chat-run-details").nth(1);
  ensure(!await activePlan.evaluate(node => node.open), "Technical details opened without a request");
  ensure(await activity.evaluate(node => getComputedStyle(node, "::before").animationName !== "none"),
    "An active run did not show its working indicator");
  await page.emulateMedia({reducedMotion: "reduce"});
  ensure(await activity.evaluate(node => getComputedStyle(node, "::before").animationName === "none"),
    "Reduced motion left the active status pulsing");
  await savedAnswers.nth(1).waitFor();
  ensure(!await activePlan.evaluate(node => node.open), "The thinking process opened when the reply arrived");
  const panels = page.locator(".transcript > .chat-run");
  ensure(await panels.count() === 2 && await panels.evaluateAll(nodes => nodes.every(node =>
    node.nextElementSibling?.matches(".assistant-message") && node.previousElementSibling?.matches(".user-message"))),
  "Each completed turn should contain its own plan before the reply");
  await page.emulateMedia({reducedMotion: "no-preference"});
  ensure(await transcript.evaluate(node => node.scrollHeight > node.clientHeight &&
    node.scrollHeight - node.clientHeight - node.scrollTop <= 80), "Transcript did not follow the latest reply");

  checkpoint = "scroll_stream";
  // While a reader is inspecting older messages, an arriving reply must not jump to the bottom.
  await shell.mode("auto");
  await message.fill("סכם בקצרה.");
  // Hold the first run snapshot until the reader has scrolled. Under load the
  // response can otherwise render between the user-turn assertion and the scroll.
  let releaseSnapshot;
  const readerReady = new Promise(resolve => { releaseSnapshot = resolve; });
  await page.route("**/conversations/*/runs/*", async route => {
    await readerReady;
    await route.continue();
  }, {times:1});
  await message.press("Enter");
  try {
    await page.locator(".user-message").nth(2).waitFor();
    await transcript.evaluate(node => { node.scrollTop = 0; });
  } finally {
    releaseSnapshot();
  }
  await page.locator(".assistant-message").nth(2).waitFor();
  ensure(await transcript.evaluate(node => node.scrollTop < 80), "Incoming reply displaced the reader");
  ensure(modes.at(-1) === "auto" && strengths.at(-1) === "strong", "Automatic route lost its team cap");
  // Mock can stream a partial third answer before its final verification fails.
  const thirdRun = page.locator(".chat-run").nth(2);
  await thirdRun.locator('.run-status[data-active="false"]').waitFor({state:"attached"});
  if (await thirdRun.locator(".badge.failed").count()) {
    await dialog.waitFor();
    ensure((await report.inputValue()).includes("verification_failed"), "Missing final verification error");
    await dismiss();
  }
  await button("מעבר להודעה האחרונה").click();
  ensure(await transcript.evaluate(node => node.scrollHeight - node.clientHeight - node.scrollTop <= 80),
    "Jump to latest did not reveal the newest reply");
  const usable = (direction) => message.evaluate((node, dir) => {
    const rect = node.getBoundingClientRect();
    return document.documentElement.dir === dir && document.documentElement.scrollWidth <= innerWidth &&
      rect.top >= 0 && rect.bottom <= innerHeight && rect.width >= 160;
  }, direction);
  ensure(await usable("rtl"), "Hebrew mobile composer overflowed or was outside the viewport");

  await shell.account("English");
  const englishMessage = page.getByRole("textbox", {name: "Message Relay", exact: true});
  await englishMessage.waitFor();
  ensure(await englishMessage.evaluate(node => document.documentElement.dir === "ltr" &&
    document.documentElement.scrollWidth <= innerWidth && node.getBoundingClientRect().bottom <= innerHeight),
    "English mobile composer overflowed or was outside the viewport");
  // Exercise the same localized formatter the conversation uses for stored run failures.
  const runErrors = async () => page.evaluate(async () => {
    const resource = performance.getEntriesByType("resource").find(entry =>
      new URL(entry.name).pathname.endsWith("/chat-research.js"));
    if (!resource) throw new Error("Chat error module was not loaded");
    const {chatError} = await import(resource.name);
    const model = ["timeout", "out_of_memory", "invalid_output", "output_limit", "thinking_exhausted", "future_reason",
      undefined].map(reason => chatError({code: "model_unavailable", reason, message: "private diagnostic sentinel"}));
    const failure = {message: "private diagnostic sentinel", recovery: {checked_candidates: 2, repair_attempts: 3, strategy_switches: 1}};
    const recovery = chatError({...failure, code: "checks_failed", reason: "no_progress", retryable: false});
    const timedOut = chatError({...failure, code: "deadline", retryable: true}, {resumable: true});
    const exhausted = {code: "budget_exhausted", message: "private diagnostic sentinel"};
    const budget = [chatError(exhausted), chatError(exhausted, {resumable: true})];
    budget.push(chatError({...exhausted, reason: "task_calls"}),
      chatError({...exhausted, reason: "task_tokens"}),
      chatError({...failure, ...exhausted, reason: "context_fit"}),
      chatError({...exhausted, reason: "private diagnostic sentinel"}));
    return {model, recovery, timedOut, budget};
  });
  checkpoint = "localized_errors";
  const {model: englishModelErrors, recovery: englishRecovery, timedOut: englishTimedOut, budget: enLimit} = await runErrors();
  ensure(englishModelErrors[0].includes("did not answer in time") && englishModelErrors[1].includes("ran out of memory"),
    "English chat did not distinguish timeout from memory limits");
  await shell.account("עברית");
  const {model: hebrewModelErrors, recovery: hebrewRecovery, timedOut: hebrewTimedOut, budget: heLimit} = await runErrors();
  ensure(enLimit[2].includes("call limit") && heLimit[2].includes("מכסת הקריאות") &&
    enLimit[3].includes("tokens") && heLimit[3].includes("טוקנים") &&
    enLimit[4].includes("context") && heLimit[4].includes("ההקשר") &&
    enLimit[4].includes("(3)") && heLimit[4].includes("(3)") &&
    enLimit[5] === enLimit[0] && heLimit[5] === heLimit[0],
    "Execution limits lost the specific public reason, recovery counts or safe fallback");
  ensure(enLimit[0].includes("smaller request") && !enLimit[0].includes("Resume") && enLimit[1].includes("Resume") &&
    heLimit[0].includes("באותו פרויקט") && !heLimit[0].includes("המשך הרצה") && heLimit[1].includes("המשך הרצה") &&
    ![...enLimit, ...heLimit].some(message => message.includes("private diagnostic sentinel")),
    "Budget limits need safe next steps that match the actual resume capability");
  ensure(hebrewModelErrors[0].includes("לא ענה בזמן") && hebrewModelErrors[1].includes("נגמר הזיכרון") &&
    hebrewModelErrors[2].includes("תשובה חלקית") && hebrewModelErrors[3].includes("מגבלת אורך") &&
    hebrewModelErrors[4].includes("זמן החשיבה") && hebrewModelErrors[5] === hebrewModelErrors[6] &&
    ![...englishModelErrors, ...hebrewModelErrors].some(message => message.includes("private diagnostic sentinel")),
    "Hebrew chat did not distinguish safe reasons or leaked raw details");
  ensure(englishRecovery.includes("stopped making progress") && englishRecovery.includes("Strategy changes (1)") &&
    englishRecovery.includes("source inspection and targeted repair") && hebrewRecovery.includes("לחקירת הקוד ולתיקון ממוקד") &&
    englishRecovery.includes("best draft and its check results are saved") && englishRecovery.includes("send a follow-up") &&
    hebrewRecovery.includes("הפסיקו לקדם") && hebrewRecovery.includes("שינויי אסטרטגיה (1)") &&
    hebrewRecovery.includes("תוצאות הבדיקות שלה נשמרו") && hebrewRecovery.includes("הודעת המשך") &&
    ![englishRecovery, hebrewRecovery].some(message => message.includes("private diagnostic sentinel")),
    "Chat did not explain the recovery stop, saved draft, and next step in both languages");
  ensure(englishTimedOut.includes("execution deadline") && englishTimedOut.includes("Resume run") &&
    hebrewTimedOut.includes("זמן הביצוע תם") && hebrewTimedOut.includes("המשך הרצה"),
    "Chat did not describe how to resume a recovery that timed out before the lifetime deadline");
  await page.locator('.chat-run').nth(2).locator('.run-status[data-active="false"]').waitFor({state:"attached"});
  // The server accepts the message but its response and the first transcript check are lost.
  // Retrying must recover the accepted turn without a second POST.
  checkpoint = "response_recovery";
  const recoveryPrompt = "סיכום לאחר ניתוק";
  const sendCount = () => posts.filter(path => path.endsWith("/messages")).length;
  const beforeRecovery = sendCount();
  let requestId;
  await page.route("**/conversations/*/messages", async route => {
    requestId = route.request().postDataJSON().request_id;
    const accepted = await route.fetch();
    ensure(accepted.status() === 202, "The lost-response fixture did not accept the turn");
    await page.route(route.request().url().replace(/\/messages$/, ""),
      check => check.abort("failed"), {times:1});
    await route.abort("failed");
  }, {times:1});
  const receiptResponse = page.waitForResponse(response => response.request().method() === "GET"
    && requestId && response.url().endsWith("/messages/receipts/" + requestId));
  await message.fill(recoveryPrompt);
  await message.press("Enter");
  await dialog.waitFor();
  await page.waitForFunction(() => document.querySelector(".error-report textarea")?.value.match(/Network request/g)?.length >= 2);
  const lostReport = await report.inputValue();
  const lastObservation = lostReport.lastIndexOf("ציר זמן של בקשות");
  const trace = lostReport.slice(lastObservation);
  ensure(lastObservation >= 0 && trace.includes("No HTTP response observed") &&
    trace.indexOf("POST /api/projects/{id}/conversations/{id}/messages") >= 0 &&
    trace.indexOf("POST /api/projects/{id}/conversations/{id}/messages") <
      trace.indexOf("GET /api/projects/{id}/conversations/{id}") &&
    lostReport.includes("mode: auto") && !lostReport.includes(recoveryPrompt),
    "The lost send and failed read should share an ordered, private diagnostic trail");
  await dismiss();
  // The recovered Mock run can also reach its terminal verification failure while the draft is open.
  await page.addLocatorHandler(dialog, async () => {
    const run = await report.inputValue();
    ensure(run.includes("Conversation run failed · verification_failed") && run.includes("status: failed") &&
      run.includes("updated_at: ") && !run.includes(recoveryPrompt), "Unexpected recovery error");
    await dismiss();
  });
  await page.locator(".user-message").getByText(recoveryPrompt, {exact:true}).waitFor();
  const receipt = await receiptResponse;
  ensure(receipt.ok() && (await receipt.json()).run_id, "Lost POST was not resolved by its exact receipt");
  await page.waitForFunction(() => !document.querySelector(".conversation-composer textarea").value);
  ensure(sendCount() === beforeRecovery + 1, "Retry sent an already accepted message twice");

  checkpoint = "conversation_recovery";
  // Lose the committed conversation response while opening a new chat. The message
  // may only go to the conversation confirmed by its creation request ID.
  await button("פתיחת שיחה חדשה").click();
  const conversationPosts = () => posts.filter(path => path.endsWith("/conversations")).length;
  const beforeCreation = conversationPosts();
  const creationPath = "**/conversations";
  let creationId;
  const loseCreation = async route => {
    if (route.request().method() !== "POST") return route.fallback();
    await page.unroute(creationPath, loseCreation);
    creationId = route.request().postDataJSON().request_id;
    const created = await route.fetch();
    ensure(created.status() === 201, "The lost creation fixture did not create the conversation");
    await route.abort("failed");
  };
  await page.route(creationPath, loseCreation);
  const creationReceipt = page.waitForResponse(response => response.request().method() === "GET"
    && creationId && response.url().endsWith("/conversations/receipts/" + creationId));
  const createdMessage = page.waitForResponse(response => response.request().method() === "POST"
    && response.url().endsWith("/messages"));
  await message.fill("8 * 9");
  await message.press("Enter");
  const recovered = await (await creationReceipt).json();
  const sent = await createdMessage;
  ensure(sent.status() === 202 && sent.url().includes("/conversations/" + recovered.conversation.id + "/messages"),
    "First message did not use the conversation confirmed by its receipt");
  await page.locator(".user-message").getByText("8 * 9", {exact:true}).waitFor();
  ensure(conversationPosts() === beforeCreation + 1, "A lost receipt duplicated the new conversation");

  await button("פתיחת שיחה חדשה").click();
  const siteRequest = "לניהול משמרות, תבנה אתר.";
  await message.fill(siteRequest);
  const blocked = page.waitForResponse(response => response.request().method() === "POST"
    && new URL(response.url()).pathname.endsWith("/messages"));
  await button("שליחת הודעה").click();
  const blockedResponse = await blocked;
  ensure(blockedResponse.status() === 503 && (await blockedResponse.json()).code === "execution_not_configured",
    "Missing execution configuration did not reject the build explicitly");
  await page.getByText("כדי לבנות או לערוך פרויקט צריך להפעיל את Relay עם שירות ביצוע מבודד ומודל מקומי אמיתי. הטיוטה שלך עדיין כאן.", {exact:true}).waitFor();
  const blockedRoute = page.locator(".chat-send-error [data-execution-route=engineering]");
  await blockedRoute.filter({hasText:"סביבת עבודה"}).waitFor();
  ensure(await message.inputValue() === siteRequest, "Blocked build lost the draft");
  ensure(!await dialog.isVisible(), "Missing execution configuration opened a generic error report");
  await page.route("**/conversations/*/messages", route => route.fulfill({
    status:503, json:{code:"broker_upgrade_required", execution_route:"engineering"},
  }), {times:1});
  await button("שליחת הודעה").click();
  await page.getByText("יש להפעיל מחדש את שירות הביצוע המקומי מאותו עותק של Relay שממנו פועל השרת. הטיוטה שלך עדיין כאן.",
    {exact:true}).waitFor();
  ensure(await message.inputValue() === siteRequest, "An incompatible broker lost the draft");
  ensure(!await dialog.isVisible(), "An incompatible broker opened a generic error report");
  checkpoint = "connection_question";
  await button("אפשרויות שיחה").click();
  await hebrewDepth.press("Home");
  await hebrewDepth.press("ArrowUp");
  await hebrewDepth.press("ArrowUp");
  await hebrewDepth.press("Escape");
  const connectionQuestion = "אתה מחובר לגיטהאב?";
  await message.fill(connectionQuestion);
  const accepted = page.waitForResponse(response => response.request().method() === "POST"
    && new URL(response.url()).pathname.endsWith("/messages"));
  await button("שליחת הודעה").click();
  const acceptedResponse = await accepted;
  ensure(acceptedResponse.status() === 202, "Ordinary chat could not be sent after a blocked build");
  await page.waitForFunction(() => !document.querySelector(".conversation-composer textarea").value);
  await page.removeLocatorHandler(dialog);
  const {id: failedRun, strategy} = await acceptedResponse.json();
  ensure(strategy === "capabilities" && modes.at(-1) === "auto" && strengths.at(-1) === "medium",
    "Auto should inspect capabilities for an integration status question");
  await savedAnswers.filter({hasText:"GitHub"}).waitFor();
  await page.locator('.chat-run[data-run-id="' + failedRun + '"] .run-status[data-active="false"]')
    .waitFor({state:"attached"});
  const savedURL = new URL(acceptedResponse.url());
  savedURL.pathname = savedURL.pathname.replace(/\/messages$/, "");
  const savedRoute = url => url.origin === savedURL.origin && url.pathname === savedURL.pathname;
  const savedRunRoute = url => url.origin === savedURL.origin &&
    url.pathname === savedURL.pathname + "/runs/" + failedRun;
  const originalPostId = await acceptedResponse.headerValue("x-relay-request-id");
  let legacyRecord = false, misrouted = false;
  const injectFailure = run => ({...run,
    ...(misrouted ? {strategy:"application", delivery_route:{explicit:false}} : {}),
    submission_receipt:legacyRecord ? undefined : run.submission_receipt,
    status:"failed", result:null, resumable:true,
    error:misrouted ? {code:"verification_failed"} : {code:"model_unavailable", reason:"timeout", message:"private diagnostic sentinel"}});
  checkpoint = "saved_failure";
  // Supply a saved failure via HTTP and verify what the conversation actually renders.
  // The real API persistence and resume are tested separately by test_api.py.
  await page.route(savedRoute, async route => {
    if (route.request().method() !== "GET") return route.fallback();
    const response = await route.fetch();
    const value = await response.json();
    value.runs = value.runs.map(run => run.id === failedRun ? injectFailure(run) : run);
    value.messages = value.messages.filter(item => item.run_id !== failedRun || item.role !== "assistant");
    await route.fulfill({response, json:value});
  });
  await page.route(savedRunRoute, async route => {
    const response = await route.fetch();
    await route.fulfill({response, json:injectFailure(await response.json())});
  });
  try {
    const restore = new URL(page.url());
    restore.searchParams.set("relay-view", "conversations");
    restore.searchParams.set("relay-project", "default");
    restore.searchParams.set("relay-item", savedURL.pathname.split("/").at(-1));
    const reopen = async () => {
      await page.goto(restore.href);
      await accessKey.fill(FIXTURE_ROLE_KEY);
      // An inactive badge can precede the old SSE watcher's final GET.
      // Only the newly loaded page's authenticated read belongs to this report.
      const read = page.waitForResponse(response => response.request().method() === "GET" &&
        savedRunRoute(new URL(response.url())));
      await button("כניסה לסביבת העבודה").click();
      return (await read).headerValue("x-relay-request-id");
    };
    const currentReadId = await reopen();
    await page.locator('.chat-run[data-run-id="' + failedRun + '"] .run-error')
      .filter({hasText:"המודל לא ענה בזמן. נסו שוב בעוד רגע."}).waitFor();
    ensure(!(await page.locator(".transcript").innerText()).includes("private diagnostic sentinel"),
      "The saved run exposed private provider text");
    await dialog.waitFor();
    const reopened = await report.inputValue();
    ensure(/^[a-f0-9]{32}$/.test(originalPostId) && /^[a-f0-9]{32}$/.test(currentReadId) &&
      currentReadId !== originalPostId && reopened.includes("מזהה בקשת השליחה המקורית: " + originalPostId) &&
      reopened.includes("מזהה בקשה לחיפוש ביומני השרת: " + currentReadId) &&
      reopened.includes("HTTP 200 | JSON response decoded") && reopened.includes("prompt(18 chars)") &&
      !reopened.includes(connectionQuestion) && !reopened.includes("private diagnostic sentinel"),
      "Reopened report did not distinguish the original POST, current successful read and saved failure");
    legacyRecord = true;
    await reopen();
    await dialog.waitFor();
    const legacy = await report.inputValue();
    ensure(legacy.includes("מזהה ה־HTTP של השליחה המקורית אינו זמין") && !legacy.includes(originalPostId) &&
      legacy.includes("HTTP 200 | JSON response decoded"), "Legacy report invented a submission correlation");
    await dismiss();
    checkpoint = "connection_resend";
    legacyRecord = false;
    misrouted = true;
    await reopen();
    await dialog.waitFor();
    ensure((await report.inputValue()).includes("verification_failed"), "Missing saved verification failure");
    await dismiss();
    const retry = page.waitForResponse(response => response.request().method() === "POST"
      && response.url() === acceptedResponse.url());
    await button("שליחה שוב").click();
    const retried = await retry;
    const payload = retried.request().postDataJSON();
    ensure(retried.status() === 202 && payload.mode === "auto" && payload.prompt === connectionQuestion &&
      (await retried.json()).strategy === "capabilities", "Resend should reclassify the original Auto question");
    await savedAnswers.filter({hasText:"GitHub"}).last().waitFor();
  } finally {
    await page.unroute(savedRoute);
    await page.unroute(savedRunRoute);
  }
  if (await dialog.isVisible()) await dismiss();
  await shell.account("יציאה");
  ensure(!errors.length, "Conversation shell raised errors: " + errors.join(" | "));
  await page.route("**/api/session", route => route.fulfill({contentType:"application/json", body:"{"}), {times:1});
  await accessKey.fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await dialog.waitFor();
  ensure((await report.inputValue()).includes("Reading JSON response · SyntaxError · HTTP 200"), "Missing JSON failure");
  await dismiss();

  await page.evaluate(() => { setTimeout(() => { throw new TypeError("private runtime fixture"); }); });
  await dialog.waitFor();
  ensure((await report.inputValue()).includes("JavaScript · TypeError") &&
    !(await report.inputValue()).includes("private runtime fixture"), "Incorrect runtime error report");
  await dismiss();
  await page.evaluate(() => { void Promise.reject(new RangeError("private rejection fixture")); });
  await dialog.waitFor();
  ensure((await report.inputValue()).includes("Unhandled promise rejection · RangeError"), "Missing rejected promise");
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {value:undefined, configurable:true});
    document.execCommand = () => false;
  });
  await dialog.getByRole("button", {name:"העתקת הפרומפט"}).click();
  await dialog.getByText("הפרומפט מסומן. אפשר להעתיק אותו ידנית.").waitFor();
  ensure(await report.evaluate(node => node.selectionStart === 0 && node.selectionEnd === node.value.length),
    "Manual copy fallback did not select the report");
  await dismiss();
  await page.evaluate(() => { void Promise.reject(new DOMException("Cancelled", "AbortError")); });
  await page.waitForFunction(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true)))));
  ensure(!await dialog.isVisible(), "Expected cancellation opened an error report");

  checkpoint = "model_picker";
  const models = {
    service_ready:true, selection_mode:"auto",
    installed:["fixture-model-a:latest", "fixture-model-b-with-a-long-name:latest"],
    available:["fixture-model-a:latest"],
  };
  await page.route("**/api/session", async route => {
    const response = await route.fetch();
    const session = await response.json();
    session.models.ollama = models;
    await route.fulfill({response, json:session});
  }, {times:1});
  const requests = [];
  let current = {...models, available:models.installed};
  await page.route("**/api/local-models", async route => {
    requests.push(route.request().method());
    await route.fulfill({json:current});
  });
  await accessKey.fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await page.setViewportSize({width:320, height:568});
  await message.fill("Keep this draft");
  const sendButton = button("שליחת הודעה");
  const composer = page.locator(".conversation-composer");
  ensure(!await composer.locator('.chat-model-picker, select[aria-label="מודל Ollama מקומי"]').count(),
    "The composer exposed a manual model picker");
  const layout = await composer.evaluate(node => {
    const send = node.querySelector(".chat-send").getBoundingClientRect();
    const controls = node.querySelector(".chat-compose-settings").getBoundingClientRect();
    return send.left >= 0 && controls.left >= send.right && controls.right <= window.innerWidth;
  });
  ensure(layout && !await sendButton.isDisabled(), "The mobile composer overflowed or blocked an ordinary send");

  await shell.openRail();
  const settingsButton = button("הגדרות");
  await settingsButton.click();
  const setting = page.locator("#settings-menu .local-models-status");
  await setting.getByText("בחירת מודל אוטומטית פעילה", {exact:true}).waitFor();
  await setting.getByText("מודלים זמינים · 2", {exact:true}).waitFor();
  ensure(!await setting.locator("select, button, input").count(), "Model status allowed local writes");
  current = {...models, selection_mode:"single", selected_model:models.installed[1], available:[models.installed[1]]};
  await settingsButton.click();
  await settingsButton.click();
  await setting.getByText("מנוע שתומך במודל יחיד", {exact:true}).waitFor();
  await setting.getByText(current.selected_model, {exact:true}).waitFor();
  await setting.getByText("מודלים זמינים · 1", {exact:true}).waitFor();
  ensure(await setting.evaluate(node => node.scrollWidth <= node.clientWidth), "The model status overflowed the phone sidebar");
  ensure(requests.join(",") === "GET,GET", "Opening model status should only refresh inventory");
  ensure(await message.inputValue() === "Keep this draft", "Refreshing model status changed the chat draft");
  await shell.account("יציאה");
  await accessKey.waitFor();
  await page.unroute("**/api/local-models");
  return "RELAY_CHAT_SHELL_PASS";
  } catch (error) {
    const kind = error instanceof ChatShellAssertion ? "assert" : error?.name === "TimeoutError" ? "timeout" : "runtime";
    throw new Error("RELAY_CHAT_SHELL_FAILURE " + checkpoint + " " + kind);
  }
}

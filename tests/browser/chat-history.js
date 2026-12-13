async (page) => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(10000);
  const ensure = (value, detail) => { if (!value) throw Error(detail); };
  const button = name => page.getByRole("button", {name, exact: true});
  const filter = page.getByRole("searchbox", {name: "סינון השיחות שנטענו", exact: true});
  const rail = page.locator(".rail-history");
  const rows = rail.locator("button[data-conversation]");
  const first = "history-fixture", sibling = "history-sibling";
  const longTitle = "English conversation title ".repeat(3).trim();
  const create = async (path, data) => {
    const res = await page.request.post(new URL("/api/" + path, page.url()).href, {
      headers: {Authorization: "Bearer " + FIXTURE_ROLE_KEY}, data,
    });
    ensure(res.status() === 201, "Could not create synthetic history fixture: " + res.status());
    return res.json();
  };
  await create("projects", {id: first, title: "היסטוריית שיחות"});
  await create("projects", {id: sibling, title: "פרויקט נוסף"});
  for (let i = 0; i < 5; i++) await create("projects", {id: "history-choice-" + i, title: "פרויקט בדיקה " + i});
  const records = [];
  for (let i = 0; i < 106; i++) {
    records.push(await create("projects/" + first + "/conversations", {
      title: i >= 102 ? "טיוטה לעיון" : i === 101 ? longTitle : "פגישת צוות " + i.toString().padStart(3, "0"),
    }));
  }
  for (let i = 0; i < 6; i++) await create("projects/" + sibling + "/conversations", {title: "סקירה " + i});

  await page.setViewportSize({width: 1440, height: 900});
  await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await page.setViewportSize({width: 472, height: 904});
  await page.emulateMedia({reducedMotion:"no-preference"});
  const switchProject = button("החלפת פרויקט");
  const projectPicker = page.locator("#chat-project-picker");
  const projectFilter = projectPicker.getByRole("searchbox", {name:"סינון הפרויקטים שנטענו", exact:true});
  await switchProject.press("Enter");
  await projectFilter.waitFor();
  ensure(await projectFilter.evaluate(node => node === document.activeElement),
    "The composer project action did not focus the project search");
  ensure(!await page.locator(".drawer-open").count() && !await page.locator("#relay-sidebar .chat-project-choices").count(),
    "Project selection still opens or lives in the sidebar");
  ensure(await projectPicker.evaluate(node => {
    const bounds = node.getBoundingClientRect();
    return bounds.left >= 0 && bounds.right <= innerWidth && bounds.top >= 0 && bounds.bottom <= innerHeight
      && getComputedStyle(node).animationName !== "none";
  }), "The animated project picker does not fit the phone viewport");
  await projectFilter.fill("לא קיים");
  await page.getByText("לא נמצאו פרויקטים תואמים ברשימה.", {exact:true}).waitFor();
  await projectFilter.fill(first);
  await projectFilter.press("Enter");
  await projectPicker.waitFor({state:"hidden"});
  await switchProject.filter({hasText:"היסטוריית שיחות"}).waitFor();
  await page.emulateMedia({reducedMotion:"reduce"});
  await shell.projects();
  ensure(await projectPicker.locator("[aria-current=true]").getAttribute("data-project") === first,
    "The active project is missing from the picker");
  ensure(await projectPicker.evaluate(node => getComputedStyle(node).animationName === "none"),
    "Reduced motion animated project selection");
  await page.keyboard.press("Escape");
  await projectPicker.waitFor({state:"hidden"});
  ensure(await switchProject.evaluate(node => node === document.activeElement),
    "Escape did not return focus to the composer project button");
  await page.emulateMedia({reducedMotion:"no-preference"});
  await page.setViewportSize({width: 1440, height: 900});
  await filter.waitFor();
  const filterStyle = () => filter.evaluate(node => {
    const {outlineStyle, boxShadow, borderColor, backgroundColor} = getComputedStyle(node);
    return JSON.stringify([outlineStyle, boxShadow, borderColor, backgroundColor]);
  });
  const restingFilter = await filterStyle();
  await page.keyboard.press("Control+k");
  ensure(await filter.evaluate(node => node === document.activeElement), "Control+K did not focus the history search");
  await filter.click();
  ensure(await filterStyle() === restingFilter, "The history filter changed appearance on click");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Shift+Tab");
  ensure(await filter.evaluate(node => node === document.activeElement) && await filterStyle() === restingFilter,
    "The keyboard-focused history filter gained a ring or became unreachable");
  ensure(await rows.count() === 100, "Chat history did not begin with the first page");
  const loadedIds = await rows.evaluateAll(buttons => buttons.map(node => node.dataset.conversation));
  const missing = records.find(record => !loadedIds.includes(record.id) && record.title.startsWith("פגישת צוות"));
  ensure(missing, "Fixture did not provide a unique unloaded chat");
  await filter.fill(missing.title);
  await page.getByText("לא נמצאו התאמות בשיחות שנטענו.", {exact: true}).waitFor();
  await button("שיחות נוספות").click();
  await page.waitForFunction(() => document.querySelectorAll(".rail-history button[data-conversation]").length === 106);
  await filter.fill(longTitle);
  await page.setViewportSize({width: 472, height: 904});
  await page.locator("#relay-sidebar").waitFor({state:"hidden"});
  await page.keyboard.press("Control+k");
  ensure(await filter.evaluate(node => node === document.activeElement), "The history shortcut did not open and focus the drawer");
  await page.locator("#relay-sidebar").evaluate(node =>
    Promise.allSettled(node.getAnimations().map(animation => animation.finished)));
  const longRow = rows.filter({hasText: longTitle});
  const titleFit = await longRow.locator("span").evaluate(node => {
    const style = getComputedStyle(node);
    const text = node.getBoundingClientRect();
    const rail = node.closest("#relay-sidebar").getBoundingClientRect();
    return {direction: style.direction, overflow: style.textOverflow, truncated: node.scrollWidth > node.clientWidth,
      fits: text.left >= rail.left && text.right <= rail.right};
  });
  ensure(titleFit.direction === "ltr" && titleFit.overflow === "ellipsis" && titleFit.truncated && titleFit.fits,
    `A long English title overflowed the Hebrew drawer: ${JSON.stringify(titleFit)}`);
  await filter.fill(missing.title);
  await filter.press("ArrowDown");
  ensure(await rows.filter({hasText: missing.title}).evaluate(node => node === document.activeElement),
    "ArrowDown did not reach the matching history result");
  await filter.press("Enter");
  await page.getByRole("heading", {name: missing.title, exact: true}).waitFor();
  ensure(await rows.count() === 106, "Loading more chats lost or duplicated history");
  const composer = page.getByRole("textbox", {name:"הודעה ל־Relay", exact:true});
  const unsent = "טיוטה לשיחה שבחרתי";
  await composer.fill(unsent);
  await page.setViewportSize({width:390, height:844});
  await shell.navigate("סביבת עבודה");
  await shell.project(sibling);
  await page.getByRole("heading", {name:"פרויקט נוסף", exact:true}).waitFor();
  await button("חזרה לשיחה").click();
  await page.getByRole("heading", {name:missing.title, exact:true}).waitFor();
  ensure(await composer.inputValue() === unsent, "Returning from another project's tools lost the original chat or draft");
  await page.setViewportSize({width:1440, height:900});
  await shell.openRail();
  await filter.fill("טיוטה לעיון");
  const duplicated = rows.filter({hasText: "טיוטה לעיון"});
  ensure(await duplicated.count() === 4 && await duplicated.locator("time[datetime]").count() === 4,
    "Duplicate chat titles lacked timestamps");
  await shell.savedProject(sibling);
  await filter.waitFor();
  ensure(await filter.inputValue() === "" && await rows.count() === 6 && !await duplicated.count(),
    "Chats or query crossed into the sibling project");
  await shell.savedProject(first);
  await filter.waitFor();
  ensure(await filter.inputValue() === "טיוטה לעיון", "Returning to the project lost its history query");
  ensure(await composer.inputValue() === unsent, "Switching projects from the composer lost the original draft");
  await filter.fill("");

  for (const viewport of [
    {width: 320, height: 640}, {width: 844, height: 390}, {width: 768, height: 1024},
    {width: 1024, height: 768}, {width: 1920, height: 1080},
    {width: 390, height: 340}, {width: 390, height: 844},
  ]) {
    await page.setViewportSize(viewport);
    await shell.openRail();
    await filter.waitFor();
    const scrollable = await rail.evaluate(node => {
      node.scrollTop = node.scrollHeight;
      const scrolled = node.scrollTop > 0 && node.clientHeight > 32 && node.scrollHeight > node.clientHeight;
      node.scrollTop = 0;
      return scrolled && document.documentElement.scrollWidth <= innerWidth;
    });
    ensure(scrollable, "Loaded history could not scroll inside " + viewport.width + "px rail");
    if (viewport.width === 1920) {
      ensure(await page.evaluate(() => {
        const shell = document.querySelector(".shell").getBoundingClientRect();
        const stage = document.querySelector(".stage").getBoundingClientRect();
        const rail = document.querySelector("#relay-sidebar").getBoundingClientRect();
        const main = document.querySelector("main.chat-view").getBoundingClientRect();
        return Math.abs(shell.left) <= 1 && Math.abs(shell.right - innerWidth) <= 1 &&
          shell.height >= innerHeight && Math.abs(stage.width + rail.width - shell.width) <= 1 &&
          Math.abs(main.width - stage.width) <= 1 && stage.height >= innerHeight;
      }), "Ultrawide shell or chat region left part of the viewport unused");
    }
  }
  await button("סגירת סרגל הצד").click();
  const device = await page.context().newCDPSession(page);
  await device.send("Emulation.setTouchEmulationEnabled", {enabled: true, maxTouchPoints: 5});
  ensure(await page.evaluate(() => navigator.maxTouchPoints > 0), "Touch emulation did not start");
  // A closing drawer finishes its exit transition before a touch can land behind it.
  await page.locator(".sidebar-shade").waitFor({state: "hidden"});
  const tap = await button("פתיחת שיחה חדשה").boundingBox();
  ensure(tap && tap.width >= 40 && tap.height >= 40, "Phone new-chat control lacks a usable touch target");
  await device.send("Input.dispatchTouchEvent", {
    type: "touchStart", touchPoints: [{x: tap.x + tap.width / 2, y: tap.y + tap.height / 2}],
  });
  await device.send("Input.dispatchTouchEvent", {type: "touchEnd", touchPoints: []});
  await page.getByRole("heading", {name: "על מה נעבוד היום?", exact: true}).waitFor();
  await device.send("Emulation.setTouchEmulationEnabled", {enabled: false});
  await device.detach();
  ensure(await page.getByRole("textbox", {name: "הודעה ל־Relay", exact: true}).inputValue() === "",
    "Mobile new-chat button reopened a saved thread");
  await page.setViewportSize({width:1440, height:900});
  await filter.waitFor();
  const deleteChat = title => button("מחיקת שיחה · " + title);
  await filter.fill(longTitle);
  await deleteChat(longTitle).click();
  const confirmation = page.getByRole("dialog", {name:"למחוק את השיחה לצמיתות?"});
  await confirmation.getByRole("button", {name:"ביטול", exact:true}).click();
  ensure(await rows.filter({hasText:longTitle}).count() === 1,
    "Cancelling the confirmation removed a chat");
  await filter.press("Enter");
  await page.getByRole("heading", {name:longTitle, exact:true}).waitFor();
  await deleteChat(longTitle).click();
  await confirmation.getByRole("button", {name:"מחיקת שיחה", exact:true}).click();
  await page.getByRole("heading", {name:"על מה נעבוד היום?", exact:true}).waitFor();
  ensure(!await rows.filter({hasText:longTitle}).count(), "Deleted chat remained in history");
  await page.reload();
  await page.getByLabel("מפתח גישה", {exact:true}).fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await shell.savedProject(first);
  await filter.waitFor();
  ensure(!await rows.filter({hasText:longTitle}).count(), "Deleted chat reappeared after reload");
  const savedTitle = await rows.filter({hasText:"פגישת צוות"}).first().getAttribute("data-title");
  await shell.conversation(savedTitle);
  await page.getByRole("heading", {name:savedTitle, exact:true}).waitFor();
  await composer.fill("טיוטה פרטית של המנהל");
  await filter.fill(savedTitle);
  await shell.account("יציאה");
  const key = page.getByLabel("מפתח גישה", {exact:true});
  await key.waitFor();
  ensure(await key.inputValue() === "", "Sign-out retained the previous access key");
  await key.fill(FIXTURE_OPERATOR_KEY);
  await button("כניסה לסביבת העבודה").click();
  await shell.savedProject(first);
  await filter.waitFor();
  ensure(await filter.inputValue() === "", "New operator inherited the administrator's history filter");
  await shell.conversation(savedTitle);
  await page.getByRole("heading", {name:savedTitle, exact:true}).waitFor();
  ensure(await composer.inputValue() === "", "New operator inherited an unsent draft in the saved chat");
  await shell.navigate("סביבת עבודה");
  await shell.openRail();
  const recent = rows.first();
  const recentId = await recent.getAttribute("data-conversation");
  await recent.locator("..").locator(".chat-history-delete").click();
  await confirmation.getByRole("button", {name:"מחיקת שיחה", exact:true}).click();
  await rail.locator(`[data-conversation="${recentId}"]`).waitFor({state:"detached"});
  ensure(await page.getByRole("main", {name:"סביבת עבודה", exact:true}).count() === 1,
    "Deleting a recent chat navigated away from the workspace");
  await shell.account("יציאה");
  return "RELAY_CHAT_HISTORY_PASS";
}

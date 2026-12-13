async (page) => {
  const shell = (BROWSER_SHELL)(page);
  const pages = [
    ["conversations", "Conversations", "שיחות", ".conversation-composer textarea"],
    ["workspace", "Workspace", "סביבת עבודה", ".workspace-grid:not([aria-busy]) .facts:visible"],
    ["tasks", "Task desk", "שולחן המשימות", "#task-prompt"],
    ["agents", "Agents", "סוכנים", ".agent-entry > summary"],
    ["skills", "Skills", "מיומנויות", ".skill-controls:not([disabled]) input[type=search]"],
    ["knowledge", "Knowledge", "מאגר הידע", ".tool-search input"],
    ["recipes", "Work templates", "תבניות עבודה", ".tool-action > summary"],
    ["automations", "Scheduled workflows", "תהליכים מתוזמנים", ".schedule-switch"],
    ["integrations", "Integrations", "אינטגרציות", ".integration-details.tool-action > summary"],
    ["research", "Research", "מחקר", ".tool-action > summary"],
    ["operations", "Operations", "תפעול", ".service-state .badge"],
  ];
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(5000);
  const viewports = [
    {width:1920, height:1080}, {width:1440, height:960}, {width:1024, height:768},
    {width:768, height:1024}, {width:844, height:390}, {width:320, height:568},
    {width:390, height:340}, {width:390, height:844},
  ];
  const button = name => page.getByRole("button", {name, exact: true});
  let views = 0;
  let navigationChecks = 0;

  const previewContext = await page.context().browser().newContext();
  try {
    const preview = await previewContext.newPage();
    await preview.route("**/app.js", route => route.abort());
    await preview.addInitScript(() => localStorage.setItem("relay-theme", "dark"));
    await preview.emulateMedia({colorScheme: "light"});
    await preview.goto(page.url());
    await preview.reload();
    const earlyAppearance = await preview.evaluate(() => {
      const root = document.documentElement;
      return [root.dataset.theme, getComputedStyle(root).backgroundColor,
        document.querySelector('meta[name="theme-color"]').content];
    });
    if (earlyAppearance.join("|") !== "dark|rgb(7, 26, 58)|#071A3A")
      throw Error(`Incorrect RABEN appearance before app startup: ${earlyAppearance.join(" | ")}`);
  } finally {
    await previewContext.close();
    await page.bringToFront();
  }

  async function sweep(id, lang) {
    for (const viewport of viewports) {
      await page.setViewportSize(viewport);
      for (const theme of ["light", "dark"]) {
        await page.emulateMedia({colorScheme: theme});
        await page.waitForFunction(expected => document.documentElement.dataset.theme === expected, theme);
        const issue = await page.evaluate(({id, lang, theme}) => {
          const root = document.documentElement;
          if (root.lang !== lang || root.dir !== (lang === "he" ? "rtl" : "ltr")) return "incorrect document language or direction";
          if (root.scrollWidth > innerWidth) return `document width ${root.scrollWidth}px`;
          const headerControls = [...document.querySelectorAll(".top button, .top input")]
            .filter(control => control.checkVisibility())
            .map(control => ({ label: control.getAttribute("aria-label") || control.textContent.trim(),
              rect: control.getBoundingClientRect() }));
          for (const [index, control] of headerControls.entries()) {
            const {left, right, top, bottom} = control.rect;
            if (left < -1 || right > innerWidth + 1) return `header control ${control.label} outside viewport`;
            for (const other of headerControls.slice(index + 1)) {
              const horizontalOverlap = Math.min(right, other.rect.right) - Math.max(left, other.rect.left);
              const verticalOverlap = Math.min(bottom, other.rect.bottom) - Math.max(top, other.rect.top);
              if (horizontalOverlap > 1 && verticalOverlap > 1)
                return `header controls overlap: ${control.label} / ${other.label}`;
            }
          }
          const main = document.querySelector("main");
          if (!main || main.closest("[inert]")) return "main area is unavailable";
          if (id === "conversations") {
            for (const control of main.querySelectorAll(".conversation-composer, .chat-starters button")) {
              const rect = control.getBoundingClientRect();
              if (rect.top < 0 || rect.bottom > innerHeight + 1) return "fresh chat controls extend below the usable viewport";
            }
            if (innerWidth <= 680 && innerHeight >= 568) {
              const composer = main.querySelector(".conversation-composer").getBoundingClientRect();
              const heading = main.querySelector(".chat-welcome h1").getBoundingClientRect();
              const starters = main.querySelector(".chat-starters").getBoundingClientRect();
              const gap = composer.top - heading.bottom;
              if (gap < 0 || gap > 32 || starters.top < composer.bottom) return "the phone welcome and composer are visually separated";
            }
          }
          const colors = getComputedStyle(root);
          if (!colors.colorScheme.includes(theme)) return "native controls use the wrong theme";
          const light = theme === "light";
          const canvas = light ? "#F6F9FF" : "#071A3A";
          const canvasRgb = light ? "rgb(246, 249, 255)" : "rgb(7, 26, 58)";
          if (colors.backgroundColor !== canvasRgb) return "incorrect RABEN canvas color";
          const browserChrome = document.querySelector('meta[name="theme-color"]').content;
          if (browserChrome !== canvas) return "browser chrome and page canvas use different colors";
          if (id === "login" || id === "conversations") {
            const heading = main.querySelector("h1");
            const headingRgb = light ? "rgb(7, 26, 58)" : "rgb(246, 249, 255)";
            if (!heading || getComputedStyle(heading).color !== headingRgb) return "incorrect RABEN heading color";
          }
          for (const node of main.querySelectorAll("button, input, textarea, select, summary, h1, h2, dd, .report")) {
            if (!node.checkVisibility()) continue;
            const bounds = node.getBoundingClientRect();
            if (!bounds.width || !bounds.height) continue;
            if (bounds.left < -1 || bounds.right > innerWidth + 1)
              return `${node.tagName} outside viewport [${bounds.left.toFixed(0)}, ${bounds.right.toFixed(0)}]`;
          }
          return "";
        }, {id, lang, theme});
        if (issue) throw Error(`${id} · ${lang} · ${theme} · ${viewport.width}px · ${issue}`);
        views++;
      }
    }
  }

  async function verifySidebarNavigation(lang) {
    const names = lang === "en"
      ? {open: "Open sidebar", close: "Close sidebar", sidebar: "Sidebar",
          newChat: "Start new chat", tools: "Work tools", browse: "Browse work tools"}
      : {open: "פתיחת סרגל הצד", close: "סגירת סרגל הצד", sidebar: "סרגל הצד",
          newChat: "פתיחת שיחה חדשה", tools: "כלי עבודה", browse: "עיון בכלי העבודה"};
    const sidebar = page.locator("#relay-sidebar");
    const open = button(names.open);
    const close = button(names.close);
    const newChat = page.locator(".top").getByRole("button", {name: names.newChat, exact: true});
    await page.emulateMedia({reducedMotion: "reduce"});
    try {
      await page.setViewportSize({width: 1440, height: 960});
      await close.waitFor();
      await close.press("Enter");
      await sidebar.waitFor({state: "hidden"});
      await newChat.waitFor();
      await newChat.press("Enter");
      await page.locator(".chat-welcome h1").waitFor();
      await open.press("Enter");
      await sidebar.waitFor();

      await page.setViewportSize({width: 320, height: 568});
      await open.waitFor();
      await open.press("Enter");
      const drawer = page.getByRole("dialog", {name: names.sidebar, exact: true});
      const fromSidebar = drawer.getByRole("button", {name: names.browse, exact: true});
      if (!await fromSidebar.evaluate(node => {
        const {left, right, top, bottom} = node.getBoundingClientRect();
        return left >= 0 && right <= innerWidth && top >= 0 && bottom <= innerHeight;
      })) throw Error(`Work tools launcher extends beyond the ${lang} phone drawer viewport`);
      await fromSidebar.press("Enter");
      const tools = page.getByRole("dialog", {name: names.tools, exact: true});
      await tools.waitFor();
      if (!await tools.evaluate(node => node.contains(document.activeElement)))
        throw Error(`Opening work tools from the ${lang} drawer lost focus`);
      await page.keyboard.press("Escape");
      await tools.waitFor({state: "hidden"});
      await drawer.waitFor();
      if (!await fromSidebar.evaluate(node => node === document.activeElement))
        throw Error(`Closing work tools did not return focus to the ${lang} drawer launcher`);
      await page.keyboard.press("Escape");
      await drawer.waitFor({state: "hidden"});
      if (!await open.evaluate(node => node === document.activeElement))
        throw Error(`Closing the ${lang} drawer did not return focus to the header`);
      navigationChecks++;
    } finally {
      await page.emulateMedia({reducedMotion: "no-preference"});
    }
  }

  for (const lang of ["he", "en"]) {
    if (lang === "en") await button("English").click();
    await page.locator("#access-key").waitFor();
    await sweep("login", lang);
  }
  await page.setViewportSize({width: 1440, height: 960});
  await page.emulateMedia({colorScheme: "light"});
  const signIn = button("Open workbench");
  const defaultColors = await signIn.evaluate(node => {
    const {backgroundColor, color} = getComputedStyle(node);
    return {backgroundColor, color};
  });
  if (defaultColors.backgroundColor !== "rgb(21, 94, 239)" || defaultColors.color !== "rgb(255, 255, 255)")
    throw Error(`Incorrect RABEN primary action colors: ${JSON.stringify(defaultColors)}`);
  await signIn.hover();
  await page.waitForFunction(node => getComputedStyle(node).backgroundColor === "rgb(18, 74, 194)",
    await signIn.elementHandle(), {timeout: 3000});
  await button("עברית").click();
  await page.locator("#access-key").fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();

  for (const lang of ["he", "en"]) {
    if (lang === "en") await shell.account("English");
    for (const [id, en, he, selector] of pages) {
      const current = await page.locator(".shell").getAttribute("data-page");
      if (current !== id) await shell.navigate(lang === "en" ? en : he);
      const main = page.locator(`.shell[data-page="${id}"] main`);
      if (id === "knowledge" && lang === "en") {
        await main.locator('.knowledge-switch [aria-pressed="true"]').filter({hasText: "Project memory"}).waitFor();
        await button("Project library").click();
      }
      await main.locator(selector).first().waitFor();
      if (id === "conversations") await verifySidebarNavigation(lang);
      if (id === "agents") {
        const search = main.getByRole("searchbox");
        await search.fill("fixture-agent-no-match");
        if (await main.locator(selector).count()) throw Error("Agent search retained unrelated entries");
        await search.fill("");
        await main.locator(selector).first().click();
      }
      if (id === "tasks") {
        if (lang === "he") await main.locator(selector).fill("טיוטת משימה · v2");
        else if (await main.locator(selector).inputValue() !== "טיוטת משימה · v2")
          throw Error("Navigating between tools and languages lost the task draft");
      }
      if (id === "integrations" || id === "recipes") await main.locator(selector).click();
      if (id === "automations") await shell.details(/^(New workflow|תהליך חדש)$/);
      if (id === "skills") await button(lang === "en" ? "New skill" : "מיומנות חדשה").click();
      await sweep(id, lang);
      if (id === "knowledge") {
        await button(lang === "en" ? "Project memory" : "זיכרון הפרויקט").click();
        await shell.details(/^(New memory|רשומת זיכרון חדשה)$/);
        await sweep("memory", lang);
      }
    }
  }
  if (errors.length) throw Error(errors.join(" | "));
  return `RELAY_APPEARANCE_PASS · ${views} rendered views · ${navigationChecks} sidebar navigation checks`;
}

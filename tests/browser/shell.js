(page) => {
  const button = (name) => page.getByRole("button", { name, exact: true });
  const openSidebar = button(/^(Open sidebar|פתיחת סרגל הצד)$/);
  const workTools = page.locator(".top .tool-launch");
  const settings = button(/^(Settings|הגדרות)$/);

  async function openRail() {
    await page.locator("#relay-sidebar").waitFor({state: "attached"});
    // A changed viewport is applied before the browser dispatches media-query change events.
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    if (await page.evaluate(() => matchMedia("(max-width: 960px)").matches)) {
      if (!await page.getByRole("dialog", {name: /^(Sidebar|סרגל הצד)$/}).isVisible()) await openSidebar.click();
    } else if (await openSidebar.isVisible()) {
      await openSidebar.click();
    }
  }
  async function reveal(target, section) {
    await openRail();
    if (section && !(await target.isVisible())) await section.click();
    await target.waitFor();
  }
  async function navigate(name) {
    if (name === "Conversations" || name === "שיחות") {
      await openRail();
      await page.locator("#relay-sidebar").getByRole("button", {name, exact: true}).click();
      return;
    }
    const directory = page.locator("#work-tools");
    if (!await directory.isVisible()) {
      const closeSidebar = page.locator(".drawer-open .rail-head .icon-button");
      if (await closeSidebar.isVisible()) await closeSidebar.click();
      await workTools.click();
    }
    await directory.getByRole("button", {name, exact: true}).click();
  }
  async function account(name) {
    const target = button(name);
    if (await page.locator("#relay-sidebar").count()) await reveal(target, settings);
    await target.click();
  }
  async function project(value) {
    const input = page.getByLabel(/^(Project|פרויקט)$/);
    if (!await input.isVisible()) {
      const english = await page.locator('html').getAttribute('lang') === 'en';
      await navigate(english ? 'Workspace' : 'סביבת עבודה');
    }
    await input.fill(value);
    await input.press("Enter");
  }
  async function projects() {
    const picker = page.locator("#chat-project-picker");
    if (!await picker.isVisible()) {
      const closeSidebar = page.locator(".drawer-open .rail-head .icon-button");
      if (await closeSidebar.isVisible()) await closeSidebar.click();
      const trigger = page.locator(".chat-compose-project, .project-setup button[popovertarget]");
      await trigger.click();
    }
    await picker.locator(".chat-project-choices").waitFor();
  }
  async function savedProject(value) {
    await projects();
    await page.locator(`.chat-project-choice[data-project="${value}"]`).click();
  }
  async function conversation(title) {
    const target = page.locator("button[data-conversation]").filter({ hasText: title });
    await reveal(target);
    await target.click();
  }
  async function details(label, scope = page) {
    const summary = scope.locator("summary").filter({ hasText: label });
    await summary.waitFor();
    if (!await summary.evaluate(node => node.parentElement.open)) await summary.click();
  }
  const plan = () => details(/^(Thinking process|תהליך החשיבה)/, page.locator(".chat-run").last());
  async function projectTools() {
    await projects();
    await details(/^(Project tools|כלי הפרויקט)$/);
  }
  async function mode(value) {
    const menu = page.locator("#chat-options");
    const toggle = button(/^(Chat options|אפשרויות שיחה)$/);
    if (await toggle.getAttribute("aria-expanded") !== "true") await toggle.click();
    const disclosure = menu.locator("details");
    if (!await disclosure.evaluate(node => node.open)) await disclosure.locator("summary").click();
    const picker = menu.locator(`input[type="radio"][value="${value}"]`);
    await picker.check();
    await picker.press("Escape");
  }
  return { openRail, navigate, account, project, projects, savedProject, conversation, details, plan, projectTools, mode };
}

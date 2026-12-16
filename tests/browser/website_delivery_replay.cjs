// Independently exercise the reviewed fixtures in the delivered iframe and extracted ZIP.
const assert = require("node:assert/strict");
const {createHash} = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const {createRequire} = require("node:module");

async function text(surface, selector, value, exact = false) {
  const node = surface.locator(selector);
  await node.waitFor({state: "visible"});
  const actual = await node.innerText();
  if (exact) assert.equal(actual, value);
  else assert.ok(actual.includes(value), selector);
}

async function shiftChecks(surface, page, target, recordPreview) {
  const fill = async (id, value) => surface.locator("#" + id).fill(value);
  const click = async selector => surface.locator(selector).click();
  const total = async value => text(surface, "#hours", value, true);
  assert.equal(await surface.locator("html").getAttribute("dir"), "rtl");
  assert.equal(await surface.locator("html").getAttribute("lang"), "he");
  await text(surface, "h1", "המשמרות שלי");
  const currentMonth = await surface.locator("#month").inputValue();

  await fill("date", "2024-01-15");
  await fill("start", "22:00");
  await fill("end", "06:00");
  await fill("note", "לילה סינתטי");
  await click("#save");
  await total("0");
  await fill("month", "2024-01");
  await total("8");
  await text(surface, "#shifts", "לילה סינתטי");
  await recordPreview();

  const storage = await surface.locator("html").evaluate(() => {
    try { return localStorage.getItem("shifts"); }
    catch (error) { return error.name; }
  });
  if (target !== "export") {
    assert.equal(await surface.locator("html").evaluate(() => {
      try { void parent.document; return false; }
      catch (error) { return error.name === "SecurityError"; }
    }), true);
  }
  if (target === "opaque") {
    assert.equal(storage, "SecurityError");
  } else {
    assert.ok(storage.includes("לילה סינתטי"));
    await page.reload();
    await fill("month", "2024-01");
    await total("8");
    await text(surface, "#shifts", "לילה סינתטי");
  }

  await click(".edit");
  await fill("end", "04:00");
  await click("#save");
  await total("6");
  await click(".remove");
  await total("0");
  assert.equal(await surface.locator("#shifts li").count(), 0);

  await fill("end", "22:00");
  await click("#save");
  await text(surface, "#error", "שעות התחלה וסיום שונות");
  assert.equal(await surface.locator("#shifts li").count(), 0);

  await fill("month", currentMonth);
  await click("#sample");
  await text(surface, "#shifts", "דוגמה");
  return ["rtl", "historical_month_filter", "overnight_8h", "edit_6h", "delete",
    "equal_times_error", "sample", target === "opaque" ? "opaque_origin_memory" : target + "_reload_persistence"];
}


async function submit(browser, job) {
  const context = await browser.newContext({serviceWorkers: "block", viewport: {width: 390, height: 800}});
  const page = await context.newPage();
  await page.goto(job.url);
  await page.getByLabel("מפתח גישה", {exact: true}).fill(job.token);
  await page.getByRole("button", {name: "כניסה לסביבת העבודה", exact: true}).click();
  await page.getByRole("textbox", {name: "הודעה ל־Relay", exact: true}).fill(job.prompt);
  const reply = page.waitForResponse(response => response.request().method() === "POST"
    && new URL(response.url()).pathname === job.path);
  await page.getByRole("button", {name: "שליחת הודעה", exact: true}).click();
  const response = await reply;
  assert.equal(response.status(), 202);
  const run = await response.json();
  const result = {run};
  if (run.strategy === "engineering") {
    const panel = page.locator(".chat-delivery");
    let phase = "artifact_links";
    try {
      result.preview = await panel.getByRole("link", {name: "פתיחת תצוגה מקומית", exact: true})
        .getAttribute("href", {timeout: 55_000});
      result.download = await panel.getByRole("link", {name: "הורדת הפרויקט כ־ZIP", exact: true})
        .getAttribute("href", {timeout: 5000});
      const runPath = job.path.replace("/conversations/", "/engineering/conversations/")
        .replace(/\/messages$/, "/runs/" + run.id);
      phase = "anonymous_denial";
      assert.equal((await page.request.get(new URL(runPath + "/files", job.url).href)).status(), 401);
      phase = "source_viewer";
      await panel.getByText("פתיחת קובצי הפרויקט המאומתים", {exact: true}).click();
      const picker = panel.getByRole("combobox", {name: "קובץ מקור", exact: true});
      await picker.selectOption("index.html");
      const source = panel.locator("pre");
      await source.waitFor({state: "visible"});
      assert.match(await source.textContent(), /<html/i);
      assert.equal(await source.locator("h1").count(), 0);
      phase = "link_renewal";
      const renewal = page.waitForResponse(response => response.request().method() === "POST"
        && new URL(response.url()).pathname === runPath + "/links");
      await panel.getByRole("button", {name: "חידוש קישורים", exact: true}).click();
      const renewed = await renewal;
      assert.equal(renewed.status(), 200);
      const artifact = await renewed.json();
      assert.match(artifact.revision, /^[a-f0-9]{32}$/);
      assert.equal(artifact.preview_url, result.preview);
      assert.equal(artifact.download_url, result.download);
      phase = "renew_on_download";
      const downloadRenewal = page.waitForResponse(response => response.request().method() === "POST"
        && new URL(response.url()).pathname === runPath + "/links");
      const pendingDownload = page.waitForEvent("download");
      await panel.getByRole("link", {name: "הורדת הפרויקט כ־ZIP", exact: true}).click();
      assert.equal((await downloadRenewal).status(), 200);
      const download = await pendingDownload;
      const bytes = fs.readFileSync(await download.path());
      assert.equal(createHash("sha256").update(bytes).digest("hex"), artifact.sha256);
      assert.equal(new URL(page.url()).origin, new URL(job.url).origin);
      phase = "mobile_overflow";
      assert.equal(await page.locator("html").evaluate(node => node.scrollWidth <= innerWidth + 1), true);
      result.retained_workspace = true;
    } catch (error) {
      result.delivery_links_error = phase + "_" + error.name;
    }
  }
  await context.close();
  return result;
}

async function main() {
  const job = JSON.parse(fs.readFileSync(0, "utf8"));
  const req = createRequire(job.cli);
  const lock = require("./package-lock.json").packages;
  const cli = JSON.parse(fs.readFileSync(path.join(path.dirname(job.cli), "package.json"), "utf8"));
  assert.equal(cli.name, "@playwright/cli");
  assert.equal(cli.version, lock["node_modules/@playwright/cli"].version);
  for (const lib of ["playwright", "playwright-core"])
    assert.equal(req(lib + "/package.json").version, lock["node_modules/" + lib].version);

  const browser = await req("playwright").chromium.launch({executablePath: job.browser, headless: true});
  const observations = [];
  let shiftPreview;
  try {
    if (job.submit) {
      process.stdout.write(JSON.stringify(await submit(browser, job.submit)));
      return;
    }
    const targets = job.opaque ? ["preview", "export", "opaque"] : ["preview", "export"];
    for (const target of targets) {
      const origin = new URL(job[target]).origin;
      assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
      const storage = target === "preview" && !!job.storageOrigin;
      const preview = new URL(job.preview);
      const prefix = "/" + preview.pathname.split("/")[2] + "/content/";
      if (storage) {
        assert.match(job.storageOrigin, /^http:\/\/[0-9a-f]{52}\.localhost:\d+$/);
        assert.equal(new URL(job.storageOrigin).port, preview.port);
        assert.match(preview.pathname, /^\/p\/[A-Za-z0-9_-]{43}\/$/);
      }
      for (const width of [390, 1280]) {
        const context = await browser.newContext({
          viewport: {width, height: 800}, acceptDownloads: false, serviceWorkers: "block",
        });
        context.setDefaultTimeout(3500);
        await context.route("**/*", route => {
          const url = new URL(route.request().url());
          const child = storage && url.origin === job.storageOrigin && url.pathname.startsWith(prefix);
          return url.origin === origin || child ? route.continue() : route.abort();
        });
        const page = await context.newPage();
        const errors = [];
        page.on("pageerror", error => errors.push(error.name));
        const response = await page.goto(job[target]);
        assert.equal(response.status(), 200);
        const isPreview = target === "preview";
        const sandbox = storage ? "allow-scripts allow-same-origin" : "allow-scripts";
        const surface = target === "export" ? page : page.frameLocator("iframe[sandbox='" + sandbox + "']");
        let checks;
        if (job.case === "shifts") {
          checks = await shiftChecks(surface, page, target, async () => {
            if (isPreview && width === 390) shiftPreview = (await page.screenshot()).toString("base64");
          });
        }
        else {
          for (const action of job.actions) {
            const node = surface.locator(action.selector);
            if (action.type === "click") await node.click();
            else if (action.type === "fill") await node.fill(action.text);
            else if (action.type === "expect_text") await text(surface, action.selector, action.text);
            else throw Error("unsupported_action");
          }
          checks = job.actions.map(action => action.type);
        }
        const documentWidth = await surface.locator("html").evaluate(
          element => Math.max(element.scrollWidth, element.ownerDocument.body.scrollWidth));
        assert.ok(documentWidth <= width, `document overflows ${width}px by ${documentWidth - width}px`);
        assert.deepEqual(errors, []);
        observations.push({target, width, document_width: documentWidth, checks});
        await context.close();
      }
    }
    process.stdout.write(JSON.stringify({engine: "Chromium", version: browser.version(), observations, shiftPreview}));
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});

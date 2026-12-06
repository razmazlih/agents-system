/* Opt-in acceptance check; only the disposable loopback proof runner calls this. */
const assert = require('node:assert/strict');
const {chromium} = require('playwright');

(async () => {
  const origin = new URL(process.env.RELAY_PILOT_BROWSER_ORIGIN);
  assert.equal(origin.protocol, 'http:');
  assert.equal(origin.hostname, '127.0.0.1');
  assert.match(origin.port, /^[0-9]+$/);
  assert.equal(origin.pathname, '/');
  assert.equal(origin.search + origin.hash + origin.username + origin.password, '');
  const member = process.env.RELAY_PILOT_BROWSER_KEY;
  assert.match(member, /^web_[A-Za-z0-9_-]{43}$/);
  const code = process.env.RELAY_PILOT_BROWSER_CODE;
  assert.match(code, /^[0-9]{5}$/);

  const browser = await chromium.launch({executablePath: process.env.RELAY_PILOT_CHROME || undefined});
  try {
    const page = await browser.newPage({viewport: {width: 390, height: 844}, locale: 'he-IL'});
    page.setDefaultTimeout(10000);
    // A synthetic browser key is used only on the fixture origin.
    await page.route('**/*', route => new URL(route.request().url()).origin === origin.origin
      ? route.continue() : route.abort());
    await page.addInitScript(() => localStorage.setItem('relay-language', 'he'));
    await page.goto(origin.href);
    await page.getByLabel('מפתח גישה', {exact: true}).fill(member);
    await page.getByRole('button', {name: 'כניסה לסביבת העבודה', exact: true}).click();
    const panel = page.getByRole('region', {name: 'פיילוט שיחה משותפת'});
    await panel.waitFor();
    await panel.getByLabel('מחשב לביצוע').selectOption('synthetic-chat-worker');
    await panel.getByLabel('מודל', {exact: true}).selectOption({label: 'qwen2.5:1.5b'});
    const input = panel.getByLabel('הודעת בדיקה', {exact: true});
    const assistant = panel.locator('.assistant-message');
    const path = '/api/cluster/member/projects/relay-chat-pilot/tasks';
    async function send(prompt, count, previous = null) {
      await input.fill(prompt);
      await panel.getByRole('checkbox').check();
      const posted = page.waitForResponse(r => new URL(r.url()).pathname === path
        && r.request().method() === 'POST');
      await panel.getByRole('button', {name: 'שליחת הודעת בדיקה'}).click();
      const response = await posted;
      assert.equal(response.status(), 202);
      const id = (await response.json()).id;
      assert.match(id, /^[0-9a-f]{32}$/);
      const start = Date.now();
      const body = response.request().postDataJSON();
      const postDependencyMatches = previous
        ? JSON.stringify(body.dependencies) === JSON.stringify([previous])
          && body.payload.include_dependencies === true
          && body.payload.prompt === prompt && !body.payload.prompt.includes(code)
        : !body.dependencies?.length && body.payload.include_dependencies !== true;
      let rendered = false;
      try {
        assert.equal(postDependencyMatches, true, 'Browser POST dependency does not match the prior turn');
        await assistant.nth(count - 1).getByText(code, {exact: true}).waitFor({timeout: 70000});
        rendered = true;
      } finally {
        console.log('Hosted chat browser turn: ' + JSON.stringify({
          turn: count, id, rendered_exact: rendered, elapsed_ms: Date.now() - start,
          post_dependency_matches: postDependencyMatches
        }));
      }
      return {id};
    }
    const first = await send(process.env.RELAY_PILOT_BROWSER_FIRST, 1);
    const followUp = process.env.RELAY_PILOT_BROWSER_FOLLOWUP;
    const second = await send(followUp, 2, first.id);
    assert.notEqual(first.id, second.id);
    assert.equal(await assistant.count(), 2);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    // Only random fixture task IDs are emitted, never credentials or prompts.
    console.log('Hosted chat browser proof: ' + JSON.stringify({tasks: [first.id, second.id], real_ui: true}));
  } finally {
    await browser.close();
  }
})().catch(error => {
  // Avoid including Playwright call log values (e.g. synthetic bearer keys).
  console.error('Hosted chat browser proof failed: ' + error.name + ' / ' + String(error.message).split('\n')[0].slice(0, 180));
  process.exitCode = 1;
});

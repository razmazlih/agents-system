/* Opt-in acceptance against installed native Ollama. All Relay state is disposable. */
const assert = require("node:assert/strict");
const { randomBytes } = require("node:crypto");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const { parseArgs } = require("node:util");
const { gradeReasoningPrices } = require("./grade-reasoning.cjs");
const { chromium } = require("playwright");

const { values: args } = parseArgs({ options: {
  model: { type: "string" },
  python: { type: "string", default: ".venv/bin/python" },
  chrome: { type: "string" },
  headless: { type: "boolean", default: process.platform !== "darwin" },
  context: { type: "string", default: "4096" },
} });
assert.match(args.model || "", /^[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,199}$/, "Supply --model for the direct Ollama comparison");
assert.match(args.context, /^(4096|8192|16384)$/);
const root = path.resolve(__dirname, "../..");
const key = randomBytes(32).toString("hex");
const headers = { Authorization: "Bearer " + key };
const ollama = "http://127.0.0.1:11434";
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const finalAnswers = ".assistant-message:not([data-streaming-answer]) .reply-markdown";
const cases = [];
const note = (name, values = {}) => {
  cases.push({ name, ...values });
  console.log(JSON.stringify(cases.at(-1)));
};

async function freePort() {
  const listener = net.createServer();
  await new Promise((resolve, reject) => listener.once("error", reject).listen(0, "127.0.0.1", resolve));
  const { port } = listener.address();
  await new Promise(resolve => listener.close(resolve));
  return port;
}

async function stop(server) {
  if (!server || server.exitCode !== null) return;
  await new Promise(resolve => {
    const deadline = setTimeout(() => server.kill("SIGKILL"), 10000);
    server.once("exit", () => { clearTimeout(deadline); resolve(); });
    server.kill("SIGTERM");
  });
}

async function waitForServer(server, origin) {
  for (let retry = 0; retry < 200; retry++) {
    assert.equal(server.exitCode, null, "Relay terminated during startup");
    const response = await fetch(origin + "/healthz", { signal: AbortSignal.timeout(500) }).catch(() => null);
    if (response?.ok) return;
    await sleep(100);
  }
  throw Error("Relay did not bind its loopback port");
}

async function direct(prompt) {
  const start = performance.now();
  const response = await fetch(ollama + "/api/chat", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      model: args.model, stream: true,
      messages: [{ role: "user", content: prompt }],
      ...(thinkingModel ? { think: false } : {}),
      options: { num_ctx: Number(args.context), num_predict: 2048 },
    }),
    signal: AbortSignal.timeout(120000),
  });
  assert(response.ok, "Direct Ollama HTTP " + response.status);
  let buffer = "", first, answer = "", terminal;
  const consume = line => {
    if (!line.trim()) return;
    const frame = JSON.parse(line);
    if (frame.message?.content) {
      first ??= performance.now();
      answer += frame.message.content;
    }
    if (frame.done) terminal = frame;
  };
  for await (const chunk of response.body.pipeThrough(new TextDecoderStream())) {
    const lines = (buffer + chunk).split("\n");
    buffer = lines.pop();
    lines.forEach(consume);
  }
  consume(buffer);
  assert(terminal && terminal.done_reason !== "length" && answer.trim(), "Incomplete direct answer");
  assert.equal(terminal.model, args.model);
  return { answer, ttftMs: Math.round(first - start), elapsedMs: Math.round(performance.now() - start), calls: 1 };
}

let thinkingModel = false;

async function main() {
  const inventory = await fetch(ollama + "/api/tags", { signal: AbortSignal.timeout(3000) });
  assert(inventory.ok, "Ollama inventory unavailable");
  const installed = (await inventory.json()).models.filter(item => !item.remote_host);
  const installedNames = new Set(installed.map(item => item.name));
  const found = installed.find(item => item.name === args.model);
  assert(found, "The direct comparison model is absent from local inventory");
  thinkingModel = found.capabilities?.includes("thinking") ?? false;
  const engine = await (await fetch(ollama + "/api/version", { signal: AbortSignal.timeout(3000) })).json();
  note("runtime", { model: args.model, digest: found.digest, ollama: engine.version, context: Number(args.context) });
  const macChrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
  const executablePath = args.chrome ?? (process.platform === "darwin" ? macChrome :
    ["/usr/bin/google-chrome", "/usr/bin/chromium"].find(exe => fs.existsSync(exe)));
  if (executablePath) assert(fs.existsSync(executablePath), "The requested browser executable is unavailable");
  const port = await freePort();
  const origin = "http://127.0.0.1:" + port;
  const privateDir = fs.mkdtempSync(path.join(os.tmpdir(), "relay-real-chat-"));
  const config = path.join(privateDir, "relay.env");
  const env = {
    PATH: process.env.PATH,
    PYTHONDONTWRITEBYTECODE: "1",
    RELAY_ENV_FILE: config,
    RELAY_PYTHON: path.resolve(root, args.python),
    ...(process.env.DYLD_LIBRARY_PATH ? { DYLD_LIBRARY_PATH: process.env.DYLD_LIBRARY_PATH } : {}),
  };
  const settings = {
    RELAY_LOCAL_REQUIRE_KEY: "1", DATA_DIR: path.join(privateDir, "state"),
    MODEL_LOCAL_NAME: args.model, MODEL_CONTEXT_TOKENS: args.context, TASK_ACTIVE: "1",
    ADMIN_TOKEN: key, OPERATOR_TOKEN: randomBytes(32).toString("hex"), VIEWER_TOKEN: randomBytes(32).toString("hex"),
  };
  function boot(model = args.model) {
    const entries = Object.entries({ ...settings, MODEL_LOCAL_NAME: model });
    fs.writeFileSync(config, entries.map(([name, value]) => name + "=" + value).join("\n") + "\n", { mode: 0o600 });
    return spawn("./scripts/start", ["--port", String(port)], {
      cwd: root, env, stdio: ["ignore", "ignore", "inherit"],
    });
  }
  let server, browser, page, closing = false;
  let checkpoint = "native_startup";
  try {
    server = boot();
    await waitForServer(server, origin);
    checkpoint = "browser_launch";
    const browserStarted = performance.now();
    browser = await chromium.launch({ executablePath, headless: args.headless });
    note("browser_launch", {
      executable: executablePath ? path.basename(executablePath) : "Playwright Chromium",
      version: browser.version(), headless: args.headless,
    });
    const reached = name => { checkpoint = name; note(name); };
    const browserEvent = kind => {
      if (!closing) note(kind, { checkpoint, browserElapsedMs: Math.round(performance.now() - browserStarted) });
    };
    browser.on("disconnected", () => browserEvent("chrome_disconnected"));
    page = await browser.newPage({ viewport: { width: 1280, height: 880 } });
    page.context().on("close", () => browserEvent("chrome_context_closed"));
    page.on("crash", () => browserEvent("chrome_page_crashed"));
    page.on("close", () => browserEvent("chrome_page_closed"));
    const shell = eval(fs.readFileSync(path.join(__dirname, "shell.js"), "utf8").trim())(page);
    const composer = page.getByRole("textbox", { name: "הודעה ל־Relay", exact: true });
    const preview = page.locator("[data-streaming-answer] .message-text");
    const final = page.locator(finalAnswers);
    const answerFor = turn => page.locator(`[data-run-id="${turn.id}"] + ${finalAnswers}`);
    let qualityFailures = 0;
    async function login() {
      await page.getByLabel("מפתח גישה", { exact: true }).fill(key, { timeout: 10000 });
      await page.getByRole("button", { name: "כניסה לסביבת העבודה", exact: true }).click();
      await composer.waitFor({ timeout: 10000 });
    }
    const api = async (route, options = {}) => {
      const { data, ...request } = options;
      const response = await fetch(origin + route, {
        ...request, signal: AbortSignal.timeout(10000),
        headers: { ...headers, ...(data ? { "Content-Type": "application/json" } : {}) },
        ...(data ? { body: JSON.stringify(data) } : {}),
      });
      assert(response.ok, "Relay HTTP " + response.status + " for " + route.split("/")[2]);
      return response.json();
    };
    async function send(prompt) {
      await composer.fill(prompt);
      const sendButton = page.getByRole("button", { name: "שליחת הודעה", exact: true });
      const start = performance.now();
      const [accepted] = await Promise.all([
        page.waitForResponse(response => response.request().method() === "POST" &&
          response.url().endsWith("/messages"), { timeout: 10000 }),
        sendButton.click({ timeout: 9000 }),
      ]);
      const run = await accepted.json();
      const code = typeof run.code === "string" && /^[a-z_]{1,64}$/.test(run.code) ? run.code : "unclassified";
      assert.equal(accepted.status(), 202, "Relay rejected the message (" + code + ")");
      const chat = new URL(accepted.url()).pathname.replace(/\/messages$/, "");
      return { chat, run: chat + "/runs/" + run.id, start, id: run.id };
    }
    async function finish(turn, expected = "completed", modelExpected = true) {
      const limit = performance.now() + 180000;
      let run;
      do {
        run = await api(turn.run);
        if (!["running", "queued"].includes(run.status)) break;
        await sleep(750);
      } while (performance.now() < limit);
      assert.equal(run.status, expected, JSON.stringify(run.error));
      const kinds = [], stages = [], calls = [], intent = [];
      const usedModels = new Set();
      let first, cursor = 0;
      for (;;) {
        const batch = await api(turn.run + "/events?after=" + cursor);
        for (const event of batch) {
          kinds.push(event.kind);
          if (event.kind === "run.stage") stages.push(event.detail.stage);
          if (event.kind === "answer_delta") first ??= Date.parse(event.created_at);
          if (event.kind === "model.call") calls.push(event.detail);
          if (event.kind === "intent.classified") intent.push(event.detail.model);
          if (["model.call", "intent.classified"].includes(event.kind) && event.detail.model)
            usedModels.add(event.detail.model);
          cursor = event.id;
        }
        if (batch.length < 100) break;
      }
      if (expected === "completed") {
        assert(run.result.answer.trim());
        assert.equal(run.result.simulated, false);
        if (modelExpected) {
          assert(calls.length && calls.every(call => installedNames.has(call.model) && call.provider === "local" &&
            call.simulated === false && call.cost_usd === 0), "Missing or incorrect real-model attribution");
        } else {
          if (calls.length || intent.length || run.usage.calls) {
            note("unexpected_clarification_inference", {
              requestedMode: run.mode, plannedMode: run.plan.mode, usageCalls: run.usage.calls,
              calls: calls.map(({ action, provider, model }) => ({ action, provider, model })),
              intentModels: intent,
            });
          }
          assert.equal(calls.length, 0, "Expected the app to ask about the explicit missing details without inference");
          assert.equal(intent.length, 0, "Clarification must bypass intent inference");
          assert.equal(run.usage.calls, 0, "Clarification must record zero calls, including uncertain calls");
        }
      }
      return { run, kinds, stages, calls, intent, first, usedModels };
    }
    async function rendered(turn, usedModels) {
      const message = answerFor(turn);
      await message.waitFor({ timeout: 10000 });
      if (usedModels.size) {
        const panel = page.locator(`[data-run-id="${turn.id}"]`);
        const details = panel.locator(".chat-run-details");
        if (!await details.evaluate(node => node.open)) await details.locator(":scope > summary").click();
        const models = details.locator("[data-used-models] bdi");
        await models.waitFor();
        assert.equal(await models.innerText(), [...usedModels].join(", "), "Browser put a different model on the run");
      }
    }
    async function checked(name, prompt, judge, { compare = false, mode, modelExpected = true } = {}) {
      if (mode) await shell.mode(mode);
      checkpoint = name + "_submit";
      const turn = await send(prompt);
      checkpoint = name + "_api";
      const result = await finish(turn, "completed", modelExpected);
      if (name === "hebrew_clarification" || name === "after_cancel")
        assert.equal(result.run.mode, "direct", "Post-cancellation turns must stay in Direct mode");
      if (name === "obsolete_model_setting_ignored") {
        note("restart_api_completed");
        const persisted = (await api(turn.chat)).messages.filter(message =>
          message.role === "assistant" && message.run_id === turn.id);
        assert.deepEqual(persisted.map(message => message.content), [result.run.result.answer]);
        note("restart_transcript_persisted");
      }
      checkpoint = name + "_dom";
      await rendered(turn, result.usedModels);
      const answer = result.run.result.answer;
      const browserAnswer = await answerFor(turn).innerText();
      assert(browserAnswer.trim(), "Browser shows the final answer");
      const correct = judge(answer) && judge(browserAnswer);
      if (!correct) {
        qualityFailures++;
        console.error(name + " generated a different result:", JSON.stringify(answer.slice(0, 300)));
      }
      const relay = {
        calls: result.run.usage.calls,
        elapsedMs: Date.parse(result.run.updated_at) - Date.parse(result.run.created_at),
        browserObservedMs: Math.round(performance.now() - turn.start),
        ttftMs: result.first == null ? null : result.first - Date.parse(result.run.created_at),
        mode: result.run.plan.mode, correct, thinking: result.stages.includes("model_thinking"),
        models: [...new Set(result.calls.map(call => call.model))],
        actions: result.calls.map(call => call.action), intentModels: result.intent,
        providerUsage: result.run.usage.provider_usage,
      };
      if (compare) {
        const benchmark = await direct(prompt);
        const {answer, ...directMetrics} = benchmark;
        note(name, { relay, direct: { ...directMetrics, correct: judge(answer) } });
        assert.equal(relay.calls, 1, "Simple chat should call Ollama once");
      } else note(name, { relay });
      return turn;
    }
    await page.goto(origin);
    await login();
    const initial = await api("/api/readiness?components=true");
    assert.equal(initial.models.selection_mode, "auto");
    assert((initial.models.available ?? []).length > 0);
    assert.equal(initial.models.inference_verified, false);
    assert.equal(initial.shared_database.state, "disabled");
    const { features } = await api("/api/session");
    assert.equal(Object.hasOwn(features, "cluster"), false);
    assert.equal(Object.hasOwn(features, "cluster_peer"), false);
    const anchor = await checked("hebrew", "מה עיר הבירה של צרפת? ענה במשפט אחד.", text => /(?:פריז|פאריס|פריס)/.test(text), { compare: true });
    await checked("english", "What is the capital of Japan? Answer in one sentence.", text => /Tokyo/i.test(text), { compare: true });
    await checked("reasoning", "A notebook costs 8 dollars more than a pen. Together they cost 12 dollars. Return only a JSON object with numeric pen and notebook prices in dollars.",
      gradeReasoningPrices);
    await checked("context_seed", "For this conversation, my imaginary lighthouse is called Alder Beacon. Reply only with its name.", text => /Alder Beacon/i.test(text));
    await checked("context_followup_1", "What is the second word of its name? Reply with just that word.", text => /Beacon/i.test(text));
    await checked("context_followup_2", "What is the first word instead?", text => /Alder/i.test(text));
    await checked("context_followup_3", "Now give me the entire original name in reverse word order.", text => /Beacon\s+Alder/i.test(text));
    const code = await checked("code_and_specialist", "Write a JavaScript function named square that returns the square of a number. Include a code block and explain it in English.",
      text => /square/.test(text) && /\*|Math\.pow/.test(text) && /number|multiply|multipli/i.test(text));
    assert.equal((await api(code.run)).plan.mode, "specialist", "The automatic router should use a code specialist");
    await shell.mode("direct");
    const long = await send("List exactly 24 distinct ways to take better notes. Number them from 1 to 24 and give each two English sentences, without any introduction.");
    await preview.waitFor({ timeout: 60000 });
    const partial = await preview.innerText();
    assert((await api(long.run)).status === "running", "Expected a visible preview before the run finished");
    reached("long_preview_visible_while_running");
    await page.reload();
    await login();
    reached("reload_login_completed");
    await shell.conversation("מה עיר הבירה של צרפת?");
    reached("conversation_reopened");
    const streamed = await finish(long);
    reached("long_run_api_completed");
    const longMessages = (await api(long.chat)).messages.filter(message =>
      message.role === "assistant" && message.run_id === long.id);
    assert.equal(longMessages.length, 1, "The durable conversation must contain one final answer for the run");
    assert(longMessages[0].content === streamed.run.result.answer, "Persisted answer differs from the completed run");
    reached("long_transcript_persisted");
    await rendered(long, streamed.usedModels);
    const restoredAnswer = page.locator('[data-message-id="' + longMessages[0].id + '"] .reply-markdown');
    await restoredAnswer.waitFor({ timeout: 10000 });
    assert(streamed.kinds.filter(kind => kind === "answer_delta").length > 5, "Expected multiple durable answer fragments");
    assert.match(streamed.run.result.answer, /^24[.)]/m);
    assert(streamed.run.result.answer.length > partial.length, "Final transcript must extend the preview");
    const listItems = restoredAnswer.locator("ol > li");
    assert.equal(await listItems.count(), 24, "Browser renders all 24 entries");
    reached("reopened_dom_visible");
    note("streaming_refresh_reopen", { chars: streamed.run.result.answer.length });
    await shell.mode("direct");
    const cancellable = await send("List 80 unrelated household objects. For each object write a complete English sentence about how it is used.");
    await preview.waitFor({ timeout: 60000 });
    const cancelledPreview = page.locator('[data-run-id="' + cancellable.id + '"] + [data-streaming-answer]');
    await cancelledPreview.locator(".message-text").waitFor();
    reached("cancel_preview_visible");
    await page.getByRole("button", { name: "עצירת הרצה", exact: true }).click();
    await finish(cancellable, "cancelled");
    reached("cancel_api_completed");
    await cancelledPreview.getByText("התשובה נקטעה", { exact: true }).waitFor();
    assert((await cancelledPreview.locator(".message-text").innerText()).trim(), "Cancelled partial answer disappeared");
    assert.equal(await answerFor(cancellable).count(), 0, "Cancelled output was promoted to a final answer");
    assert(!(await api(cancellable.chat)).messages.some(message =>
      message.role === "assistant" && message.run_id === cancellable.id), "Cancelled run persisted a final answer");
    reached("cancel_ui_interrupted");
    const clarification = await checked("hebrew_clarification",
      "בבדיקה מקומית מדומה צריך לתאם פגישה. לא נתתי זמן או תאריך. שאל אותי בעברית שאלה קצרה כדי להשלים את הפרט החסר.",
      text => text.trim() === "מה התאריך והשעה המתאימים?", { modelExpected: false });
    const afterCancel = await checked("after_cancel", "Which ocean is the largest on Earth? Answer in one sentence.", text => /Pacific/i.test(text));
    assert.equal(clarification.chat, cancellable.chat);
    assert.equal(afterCancel.chat, cancellable.chat);
    const transcript = await api(anchor.chat);
    const completed = transcript.messages.filter(message => message.role === "assistant");
    assert.equal(completed.length, 11, "Each completed turn must have exactly one answer");
    assert((await api("/api/readiness?components=true")).models.inference_verified);
    await stop(server);
    server = boot("relay-test-missing-model:latest");
    await waitForServer(server, origin);
    await page.reload();
    await login();
    await shell.conversation("מה עיר הבירה של צרפת?");
    assert.equal((await api(anchor.chat)).messages.length, transcript.messages.length);
    assert.match(await final.last().innerText(), /Pacific/i);
    const reloaded = await api("/api/local-models");
    assert.equal(reloaded.selection_mode, "auto");
    assert((reloaded.available ?? []).length > 0);
    assert(!reloaded.available.includes("relay-test-missing-model:latest"));
    assert.equal(await page.locator('.chat-model-picker, select[aria-label="מודל Ollama מקומי"]').count(), 0);
    const putSelection = await page.request.put(origin + "/api/local-models", {headers, data:{model:args.model}});
    assert.equal(putSelection.status(), 405, "The legacy write must be rejected");
    note("server_restart_keeps_automatic_routing");
    const afterRestart = await checked("obsolete_model_setting_ignored",
      "What shape has three sides? Answer in one word.", text => /triangle/i.test(text));
    const restored = answerFor(afterRestart);
    assert.equal(await restored.count(), 1);
    const beforeRefresh = await restored.innerText();
    reached("restart_dom_visible");
    await page.reload();
    await login();
    await shell.conversation("מה עיר הבירה של צרפת?");
    await restored.waitFor({ timeout: 10000 });
    assert.equal(await restored.count(), 1);
    assert.equal(await restored.innerText(), beforeRefresh);
    const restoredMessages = (await api(afterRestart.chat)).messages.filter(message =>
      message.role === "assistant" && message.run_id === afterRestart.id);
    assert.equal(restoredMessages.length, 1);
    assert.equal(await page.locator(`[data-message-id="${restoredMessages[0].id}"] .reply-markdown`).count(), 1);
    assert.equal((await api("/api/local-models")).selection_mode, "auto");
    reached("restart_refresh_restored_answer");
    assert.equal(qualityFailures, 0, "One or more Relay answers failed the predeclared quality check");
  } catch (error) {
    note("acceptance_failed", { checkpoint, browserConnected: browser?.isConnected() ?? false,
      pageClosed: page?.isClosed() ?? false, timeout: error.name === "TimeoutError" });
    throw error;
  } finally {
    closing = true;
    await browser?.close();
    await stop(server);
    fs.rmSync(privateDir, { recursive: true, force: true });
  }
}

main().catch(error => {
  console.error("LOCAL CHAT ACCEPTANCE FAILED:", error.stack || error.message);
  process.exitCode = 1;
});

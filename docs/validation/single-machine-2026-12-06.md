# Single Machine validation · 2026-12-06

The starting commit was `f88fe485ccd915049409fe2e58bc62bc96fb884a`,
confirmed on GitHub before and after the work. The candidate is on
`codex/single-machine-runtime` in its own worktree. Hosted chat pilot PR #25
was inspected for overlap. No candidate changes were deployed or pushed.

## Reproductions and fixes

- The private sample-style configuration selected Mock. The native launcher
  now selects single-machine Ollama mode even with a legacy Mock configuration.
- With `qwen3.6:27b` explicitly configured, baseline Relay sent both the Hebrew
  and English smoke prompts to `qwen2.5:7b` because hardware routing ranked a
  lightweight candidate ahead of the requested tag. The single-machine gateway
  snapshots one selection for the conversation run and requires its response
  identity. Missing or insufficient resources produce an explicit failure.
- Native Ollama 0.40.21 advertised an MLX resident context capacity of 262,144
  for Qwen 3.6 while the requested context was 4,096. Baseline admission added
  an estimated 49,152 MiB of preallocated KV on top of the model. It rejected a
  warm model that answered the direct Ollama probe. The fix separates reported
  MLX context capacity from actual reservation and retains headroom limits.
- Automatic web intent could spend up to eight seconds on an Ollama
  classification before saving the user turn. Ordinary ambiguous prompts now
  go through the durable conversation scheduler in this mode. Explicit public
  research remains subject to the existing project integration policy.
- The transcript could be read before an ambiguous POST had committed. Relay
  now retains a scoped send key across that retry and records it transactionally
  with the user turn. Concurrent client retries and restart replay were tested.
- The direct prompt now labels history as context and places the current
  request last. The model receives an explicit instruction about the current
  turn's language. A regression checks that a clarification also invokes the
  local model. Partial text remains temporary and is marked interrupted if the
  run is canceled or fails.

## Runtime and performance

Apple Silicon Mac with 64 GiB unified memory, CPython 3.12, native Ollama 0.40.21
and the installed `qwen3.6:27b` MLX artifact with digest prefix `fb512b7f3368`.
The browser gate runs the normal launcher, disposable SQLite, headless Chromium,
and the full UI and HTTP/SSE path. Its short paired samples used an Ollama
context cap of 4,096, an output cap of 2,048, and disabled thinking for Direct
Chat. The same user prompt was sent in each pair. Relay adds its system
instructions and, for the English prompt, relevant chat history. These are
two warm samples and do not estimate sustained throughput.

| Prompt | Relay first fragment / saved completion | Ollama direct first fragment / completion | Completed and correct |
| --- | ---: | ---: | --- |
| Capital of France in Hebrew | 0.965 / 1.287 s | 0.253 / 0.582 s | Both, one model call each |
| Capital of Japan in English | 0.267 / 0.441 s | 0.252 / 0.424 s | Both, one model call each |

Relay records first fragment and completion relative to durable admission.
The direct measurement starts before its local HTTP request. Browser observation
of the saved answer took 1.600 s and 0.816 s respectively, including the API
and UI observation interval.

## Verification

- **Real browser and local model.** Passed English and Hebrew, an arithmetic
  reasoning problem, three context follow-ups, automatic coding specialist,
  a 4,445-character stream across browser reload,
  cancellation, a subsequent answer, saved history after server restart,
  explicit failure for a missing tag, and recovery through the Settings picker.
  The selected replacement survived another restart. The test asserted that
  Coordinator and peer features were disabled.
- **Real Thinking via the API.** The independent prompt passed in 39.3 s. The run made 1 model call and recorded the thinking phase.
- **Real Multi-Agent via the API.** The multi-objective prompt passed in 115 s. It recorded mode `multi_agent` and 5 completed model calls.

- **Existing Mac workbench.** A private SQLite backup passed its integrity
  check. The normal startup upgraded the existing SQLite schema from 15 to 16.
  Counts before and after startup matched for 3 projects, 34 conversations,
  89 messages and 15 notes. The live local workbench was ready at
  `http://127.0.0.1:8780/` with Qwen 3.6 selected and no synthetic transcript
  written to the operator's database. The real browser gate uses disposable state.
- **Shared PostgreSQL.** On isolated schema 10, an authorized project returned
  the exact synthetic value and verified versioned citation using a real
  Qwen 3.6 call. It took 1.393 s. With PostgreSQL stopped, a dependent request
  completed with a degraded result in 1.849 s, while an ordinary request
  answered in 0.146 s. The same Relay instance reported ready after the database
  restarted. The shared suite passed 14 tests and the adjacent memory suite
  passed 30 tests.
- **Existing hosted database.** An authorized hosted member endpoint returned
  one accessible project. Its knowledge endpoint returned zero records.
  A direct native connection to the existing database remains **Not Verified**.
  The private local installation has no database URL or shared project
  allowlist. No shared database was created, migrated, or granted new permissions.
- **Offline.** 1,134 of 1,158 tests passed with disposable PostgreSQL. The same
  11 failures and 13 errors reproduced by exact test ID on the clean base on
  this Mac. They are in sandboxed application, laboratory and integration
  paths. JavaScript tests passed 25 of 25.
- **Browser fixtures.** Chat shell, history, Markdown, execution-plan and SSE
  checks passed in Chrome for Testing. The extended SSE scenario confirms a
  subsequent turn completes after canceling a partial answer. Fixture inference
  is separate from the real browser gate.
- **Unverified.** Docker's daemon was not running. Container and enforcing OCI
  gates, long-running learning under real foreground load, additional device
  configurations and the direct production database credential remain open.

## Reproduce

From the worktree, run `./scripts/start` for a configured installation.
The existing Mac state is selected by `RELAY_ENV_FILE`. To reproduce the
tested running instance, pass `MODEL_LOCAL_NAME=qwen3.6:27b` and
`MODEL_CONTEXT_TOKENS=4096` with that environment file. Use
`./scripts/start status` for the current scheduler, model and shared data
status. [Setup and the real browser gate](../SINGLE_MACHINE.md)

## Changed files

```text
.env.example
ARCHITECTURE.md
DEPLOYMENT.md
README.md
ROADMAP.md
SECURITY.md
STATUS.md
TASKS.md
TESTING.md
backend/app.py
backend/chat_research.py
backend/conversation_runs.py
backend/conversations.py
backend/local_models.py
backend/schemas.py
backend/shared_knowledge.py
docs/DISTRIBUTED_RELAY.md
docs/LOCAL_COMPOSE.md
docs/OPERATOR_GUIDE_HE.md
docs/RABEN_SHARED_RELAY.md
docs/SINGLE_MACHINE.md
docs/VERCEL_CONTROL_PLANE.md
docs/validation/single-machine-2026-12-06.md
frontend/app.js
frontend/chat-research.js
frontend/conversations.js
frontend/knowledge-memory.js
frontend/local-models.js
frontend/plan.js
frontend/shell.js
memory/conversations.py
memory/service.py
models/gateway.py
models/hardware.py
models/providers.py
models/resources.py
models/selection.py
models/settings.py
orchestration/adaptive.py
relay_cluster/db.py
relay_cluster/shared.py
scripts/dev_server.py
scripts/local_runtime.py
scripts/start
scripts/test_offline.py
tests/browser/accept-local-chat.cjs
tests/browser/chat-streaming.js
tests/test_adaptive_gateway.py
tests/test_api.py
tests/test_cluster_shared.py
tests/test_hardware_resources.py
tests/test_local_runtime.py
tests/test_web_intent.py
```

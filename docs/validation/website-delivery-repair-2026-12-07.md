# Website delivery through ordinary Relay chat · 2026-12-07

## Revision

The Cloud checkout started clean on `4053a1a3a20fe37da2f066ab781bf49a36e22309`. After fetching, `origin/main` was `23e1677d4eda8995f3931d614d13da5716e44eca` and the work branch was `82ebecc939425b08c84131c2ce1239e7f09713db`. The work branch included the recorded main tip. The browser replay below ran from clean commit `38653a6c9689147de7e7fa6e95b1a83e8359ded2`. The pre-commit offline suite used the same implementation tree `d54a206437cb039df0cad41f33fd51560977e96c`.

## Failure and repair

The Mac handoff recorded HTTP 200 on the run read and a failure inside engineering verification. The January 2024 shift was added while the summary still showed a different month. The previous branch supplied a current test date and guided the planner to select a historical period. The reported Relay 0.1.0 response did not include a server commit. The Mac run `c4f23f5d3f0e3d19060977a3114a1345` reportedly reached a valid plan and then a 3,600-token aggregate output limit. A ZIP from that run was unavailable here.

For a fresh static site with 3–8 files and 9–20 frozen actions, Relay now starts with one response per file. Simpler projects can generate in a batch and fall back after truncation. Planner feedback describes invalid browser fields, and repair input preserves the failing action, viewport and bounded observation as structured evidence. Browser verification keeps isolated storage per viewport and supports up to 20 typed actions per workflow. The configured overall token, time and cost ceilings are unchanged. Chat creation and message submission look up the authenticated request receipt before replaying an uncertain write.

## Cloud results

Chromium 156.0.8078.79 and Playwright CLI 0.1.25 submitted all three requests through authenticated chat with the automatic route. Relay ran the HTTP API, Unix broker and production browser driver against reviewed fixture bytes. Codex authored the synthetic responses and reviewed the separate Playwright assertions. The test checked that the chat links matched the delivery receipt, matched the archive SHA-256 and exercised the live preview iframe and extracted ZIP files at 390 and 1280 px without editing the files. The archive checks served the extracted files over loopback HTTP. Cloud Chromium blocked direct file navigation with `ERR_BLOCKED_BY_ADMINISTRATOR`.

| Request | Run ID | Observed result |
| --- | --- | --- |
| Exact Hebrew shift-site prompt | `4c097ad51eae569dc487521a36b7f950` | Three source responses. Chromium observed 0 against exact 8 at both widths on the synthetic broken candidate. The correction passed all 19 frozen actions per width. Independent checks passed historical-month selection, overnight 8-hour total, edit, deletion, equal-time error, example data, preview memory and exported reload persistence. |
| Field Journal | `1d89a51bc466c163851fdd11fce907e3` | Batch generation passed the frozen check. Independent checks added a separate observation and verified the updated list and count. |
| Kitchen Ratios | `474a423b3240887f0fb5c5d1b6a5d5bd` | The scripted provider reported aggregate truncation. Relay generated the three files separately and verification passed. The independent browser checks exercised scaling and rejection of zero original servings. |

The shift ZIP from that replay has SHA-256 `f6a54f74e6b3fd044597741a2943b38d6765363b4af16f688619f7a7c283987b`. The equivalent SHA-256 values for Field Journal and Kitchen Ratios are `0cc2b786cf2290ad14ed32fda2c19d2fca366e5d9daef2c3760f45eb9e6136b0` and `115a44184b86fa68fea2f0b4f9a6b1db1fbc8accd830e605e91533219b087ef0`.

The full Linux offline suite ran 1,235 tests with zero skips using disposable PostgreSQL 17.12. The clean implementation revision independently passed 394 unit and 841 integration tests without skips. The clean revision's targeted browser lane also passed the chat shell, history, plan and Markdown scenarios with Mock inference and injected lost write responses. The first commit hook reported failed snapshots, including zero integration tests without PostgreSQL configured. The detached unit snapshot passed all 394 checks on rerun.

## Remaining acceptance

The selected Cloud computer had no Ollama listener or installed `qwen3.6:27b`. Rootless Docker reported unavailable memory, swap, CPU quota and PID controls. The production broker rejected the environment before staging. The image build attempt also stopped at the PyPI certificate check. The browser replay's allowlisted fixture adapter does not establish OCI enforcement or real-model website generation.

Safari on macOS was unavailable. Repeat the three prompts using the installed local model and the enforcing broker. The replay cases record the prompts used here. Keep the shift-site ZIP from that successful run for the Safari check. Record the Relay revision, model digest, run IDs, archive hash and Safari version. The scripted ZIP remains a separate browser regression artifact. The work branch stays available for these gates. [Replay command and Safari checklist](../../TESTING.md#website-delivery-through-ordinary-chat) · [Three replay prompts](../../tests/website_delivery_cases.py)

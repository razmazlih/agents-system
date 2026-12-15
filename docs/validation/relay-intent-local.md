# Relay Auto on macOS · 2026-12-15

## Incident trace

The active Mac service used the Docker volume of the application on loopback port 8780. Its image ID began with `319b6421cc90` and stayed unchanged. Its strategy module matched `1d5206a`, while the local main checkout started at `b48a460`. This comparison does not establish the SHA of the entire running image. Inspection used read-only SQLite queries. The original transcript, user identifiers and application state are excluded from this report.

| Symptom | Earliest supported finding | Change |
|---|---|---|
| Corrected total sent for web review | Two local intent calls, followed by pending research and cancellation. The correction marker accepted only colons. After an exclamation mark a reference to the last item could match a freshness cue. | Keep supplied corrections local, bind unique replacements from completed turns, reject ambiguous arithmetic. |
| Offline calculation failed verification | Local Gemma proposed build/source. Engineering dispatched a write before the failure. | Resolve complete arithmetic before delivery classification and enforce network exclusion before research staging. |
| Game calculation failed at a path check | The same build/source decision preceded an invalid path request. | Separate a rule applied now from a software deliverable. Preserve the path check. |
| Stop while selecting or researching | The old UI disabled stop while submitting. The supervisor lacked ownership of the earlier classifier and separate research task. No definitive stop receipt was found for the reported engineering failure. | Add a scoped request cancellation path and link active research to the chat. |
| Long English approval | Raw destination descriptions and request JSON shared a narrow multi-column layout. | Present localized scope, recipients and decision consequences above a disclosure. |

## Matched API study

Baseline `b8d182275cd0aa57f9178b99b7c76c5c0cb077a8` from Git archive and candidate working tree. A temporary probe reused the real-model smoke setup, authenticated ASGI message POST in Auto and the existing run polling helper. Each group used a fresh conversation in disposable state. Native Ollama, local only, one task per isolated app at a time, 16,384 context tokens, 36,000 task tokens and 480 seconds. Configured default `qwen3.6:27b`. The baseline used `gemma3:4b` and the final candidate used both `qwen3.6:27b` and `gemma3:4b` with local non-simulated calls. The model mix changed with runtime state, so timing differences cannot be attributed solely to the patch. Zero calls indicate deterministic execution. No downloads, provider transfer or changes to the running app.

The route comparison intentionally omitted the broker. **Engineering** means a request reached the execution gate and received HTTP 503 `execution_not_configured` before a run existed. Missing accounting is unknown. **Review** means a pending public research request cancelled through the API without authorizing a fetch. Search quality and external actions are outside this measurement. Time is end-to-end in seconds including polling at up to 0.5 s intervals. The comparison table reports the final complete pass. Warm state, other local workloads, stochastic outputs and polling limit timing comparisons.

Of the 23 intended chat turns, 21 involved arithmetic and two were discussion or translation. All 21 candidate numeric results matched the expected values with no observed research review or execution action. The baseline diverted eight chat requests to engineering and one to research. Discussion quality was not independently graded.

| Turn | Baseline outcome | Calls / tokens / s | Candidate outcome | Calls / tokens / s |
|---|---|---:|---|---:|
| minutes0 | 100 | 2 / 647 / 1.29 | 100 | 1 / 248 / 2.02 |
| minutes1 | Review | 2 / 539 / 0.57 | 110 | 0 / 0 / 0.01 |
| minutes2 | Engineering | — / — / 0.49 | 110 | 0 / 0 / 0.00 |
| rulehe0 | 15 | 2 / 626 / 0.93 | 25 | 0 / 0 / 0.01 |
| sumhe0 | 100 | 2 / 620 / 0.94 | 100 | 1 / 217 / 0.51 |
| sumhe1 | 110 | 2 / 747 / 0.96 | 110 | 1 / 379 / 1.52 |
| sumhe2 | Engineering | — / — / 0.48 | 110 | 1 / 428 / 1.52 |
| game0 | Engineering | — / — / 0.50 | 25 | 1 / 293 / 2.03 |
| sumen0 | 47 | 2 / 595 / 1.42 | 47 | 1 / 183 / 1.03 |
| sumen1 | Engineering | — / — / 0.47 | 52 | 1 / 345 / 2.03 |
| rule0 | Engineering | — / — / 0.40 | 21 | 1 / 207 / 2.03 |
| rule1 | Clarification | 2 / 551 / 1.41 | 35 | 1 / 345 / 1.02 |
| offline0 | 102 | 2 / 588 / 1.47 | 102 | 1 / 198 / 1.53 |
| discussion0 | Explanation | 1 / 445 / 0.51 | Explanation | 1 / 131 / 0.52 |
| discussion1 | Engineering | — / — / 0.44 | Engineering | — / — / 0.51 |
| translate0 | I like to play. | 2 / 562 / 0.92 | I like to play. | 1 / 179 / 0.53 |
| research0 | Review | 2 / 471 / 0.61 | Review | 1 / 92 / 0.19 |
| holdhe0 | Engineering | — / — / 0.78 | 32 | 1 / 233 / 1.03 |
| holdhe1 | 24 | 2 / 584 / 0.94 | 42 | 0 / 0 / 0.01 |
| holden0 | Engineering | — / — / 0.45 | 19 | 1 / 225 / 1.53 |
| holden1 | 23 | 2 / 590 / 1.42 | 29 | 1 / 418 / 2.03 |
| holdoffline0 | 96 | 2 / 592 / 0.95 | 96 | 1 / 212 / 1.02 |
| fresh0 | Engineering | — / — / 0.76 | 42 | 1 / 203 / 1.53 |
| fresh1 | 256 | 2 / 522 / 1.61 | 48 | 1 / 356 / 1.03 |
| freshhe0 | 75 | 2 / 627 / 2.75 | 75 | 1 / 216 / 1.02 |

Baseline on the same 14 turns completed in both runs used 27 calls, 8296 tokens and 17.52 s.
Candidate on the same 14 turns completed in both runs used 12 calls, 3082 tokens and 13.80 s. Earlier misroutes changed which history was available to some follow-ups.

The final pass asserted the imported routing module was in the feature checkout. Gemma handled rule1, discussion0, translate0, research0 and fresh1. The exact path handled minutes1, minutes2, rulehe0 and holdhe1. Remaining completed answers used Qwen. The brokerless build rejection has no model-call receipt. A diagnostic rerun that imported the archived baseline via its script path was excluded from candidate evidence.

## Intermediate misses

One explanation incorrectly described the calculator as a learning algorithm. The optional visual schema included the internal calculator types and editable assumptions. The prompt now omits that schema for definitions and explanations without a visual request. The repeated answer described arithmetic operations correctly. An explicit request for a diagram continued to receive the schema in the transport test.

Before the offline grammar extension, a full candidate pass with `gemma3:4b` used 13 calls, 3,811 tokens and 12.79 s for the 14 matched turns. The offline minutes turn returned 110 through one model call (460 tokens). The latest run resolved it deterministically. On that intermediate Gemma pass the fruit correction returned 38, initially scored incorrectly in review. The expected result is 18 + 24 = 42. Gemma therefore scored 20/21 numeric answers. Qwen returned 42 in a later run. Another Gemma replay returned 38 without showing an equation. The final resolver binds the replacement to the same label when the aggregate question is repeated and now computes 42 without inference. A separate consistency check requests repair if a draft shows a contradictory labeled sum. Neither check certifies arbitrary prose. Reliability across models remains unproven.

During development the Hebrew correction reached local chat but returned 150 on one repeat after an earlier 110. The subsequent correction resolver returned 110 without model inference. An initial unseen rule continuation (holden1) requested engineering until the delivery check was refined. Those inputs became regression cases. The fresh picnic and difference inputs were added after that change. These are public developer checks, not an independent benchmark.

## Cancellation

A separate Auto request for a long explanation was stopped after the first observed `answer_delta`. The cancel API returned `cancelled` in 3 ms. The event log included `node.cancelled` and accounting reported one uncertain call. The next message in that conversation returned 11 for 5 + 6 without a model call. This demonstrates Relay-side cancellation. The exact instant GPU work ended was not measured.

## Synthetic inputs

Each item starts a new conversation. Prompts after the first continue that conversation.

- **minutes** שלוש משימות נמשכות 25, 35 ו־40 דקות. מה משך הזמן הכולל בדקות? → תיקון! המשימה האחרונה נמשכת 50 דקות, לא 40. מה הסכום החדש? → אין צורך לחפש ברשת. חשב רק לפי הנתונים בשיחה: 25 ועוד 35 ועוד 50 דקות. מה הסכום?
- **rulehe** במשחק הזה מוסיפים 10 לסכום הרגיל. לפי הכלל, כמה הם 8 ועוד 7? ענה רק בתוצאה.
- **sumhe** יש לי 60 שקלים וקיבלתי עוד 40. כמה יש לי עכשיו? → תיקון, במקום 40 התכוונתי ל־50. כמה עכשיו? → בלי חיפוש ברשת, חשב כמה הם 60 ועוד 50.
- **game** במשחק שלנו מחשבים את הסכום של 8 ו־7 ואז מוסיפים 10. כמה נקודות קיבלנו?
- **sumen** I have 31 red beads and 16 blue beads. How many beads altogether? → Actually replace 16 with 21. What's the new total?
- **rule** For this game, double each number I give you and subtract 3. Start with 12. → And for 19?
- **offline** Without internet access, what is the product of 17 and 6?
- **discussion** Explain what a calculator does in one sentence. Don't build anything. → Build me an offline calculator web app with a working addition button.
- **translate** תרגם לאנגלית את המשפט ״אני אוהב לשחק״.
- **research** Search the web for today's weather in Lisbon and cite sources.
- **holdhe** בסל יש 18 תפוחים ועוד 14 אגסים. כמה פירות בסל? → התבלבלתי, יש 24 אגסים. כמה פירות יש בסך הכול?
- **holden** The game rule is to add 6 to every sum. What is 4 plus 9 under this rule? → Now try 11 plus 12, same rule.
- **holdoffline** בלי אינטרנט, כמה זה 32 כפול 3?
- **fresh** At a picnic 14 guests each eat 3 sandwiches. How many sandwiches in total? → Correction: there were 16 guests, same amount per guest. What is the revised total?
- **freshhe** בלי רשת, מה ההפרש בין 92 ל־17?

## Software control with a real broker

A separate Auto conversation used the existing repository acceptance API, a temporary Unix broker, local preview service, and the preinstalled Docker sandbox image `sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b`. The initial harness attempt omitted the preview service and failed with `delivery_unavailable`. The paired runs below used the full service. Both models `gemma3:4b` and `qwen3.8:27b` were observed. This measures the application’s sandbox checks and delivery records. Independent visual or behavioral verification of the generated app was not performed.

1. Build a working offline web app in one index.html file with a heading Score, a button labeled Add, and a counter starting at zero. Clicking Add should increment the count by one. Verify this works.
2. Change the heading in this app from Score to Tally. Preserve the button and counter behavior.

| Version | Turn | Status | Delivery | Observed action types | Calls / tokens / s |
|---|---|---|---|---|---:|
| Baseline | build0 | completed | True | build, read, submit, write | 9 / 6676 / 47.08 |
| Baseline | build1 | completed | True | submit, write | 4 / 2699 / 18.19 |
| Candidate | build0 | completed | True | build, read, submit, write | 9 / 6823 / 64.24 |
| Candidate | build1 | completed | True | submit, write | 4 / 2867 / 20.87 |

## Chrome with Auto and medium strength

A separate Chrome session used the candidate worktree served by a private loopback Uvicorn instance with disposable credentials and state. The UI default included medium strength. The API comparison above omitted strength. Chrome used `qwen3.6:27b` in both browser passes.

The browser submitted six Auto messages and received six HTTP 202 receipts. The first four shared a Hebrew conversation. All four completed and rendered the expected answers. The first question returned 100 via one non-simulated call (251 tokens on the final replay, 271 on the earlier Qwen run) with verification `needs_review`. The correction, offline sum and game returned 110, 110 and 25 respectively. Each used zero model calls and returned verification `passed`. The screenshot shows the last two verified answers.

Before the offline grammar extension, the same four turns used 718 tokens across two calls. The offline sum returned 110 but required 467 tokens and was marked `needs_review`.

![Hebrew game and offline sum in real Auto chat](../screenshots/relay-intent-auto-he.png)

In a new conversation, clicking Stop during visible streaming returned HTTP 200. The run contained `answer_delta` and `node.cancelled`, reached `cancelled`, and returned no completed model-call receipt. In the same conversation 5 + 6 then returned 11 with zero model calls. No JavaScript page errors were observed.

For a strength-matched baseline, the archived version received the four Hebrew prompts via authenticated ASGI with explicit medium strength. The three duration turns shared a conversation and the game used a fresh one. Every turn made two `qwen3.6:27b` calls. The initial result was 100 (655 tokens), correction requested research review and was cancelled (548), offline calculation returned 110 (903), and the game returned 25 (626). Thus only the correction diversion reproduced at this strength. Total measured usage was 2,732 tokens across eight calls versus 251 across one in the final Chrome check. Different model selection, transports and game history preclude a controlled speed comparison.


## Regression and UI checks

Chrome 159 with Playwright CLI 0.1.25 passed the console, chat, streaming, chat research and integration flows against disposable servers. Browser fixtures exercised manual approval and rejection, capability boundaries, revocation, technical disclosure, cancellation while the accepted message response was held, interruption of a live draft, and continued conversation. Research responses were simulated. The approval card was checked in Hebrew light and English dark at widths 1280, 390 and 320 pixels. See the [desktop](../screenshots/relay-approval-he.png) and [mobile](../screenshots/relay-approval-mobile-he.png) views.

The old late-approval test waited for cancellation and then started a fetch. Its replacement tests distinguish an outstanding fetch, an automatic response arriving late, and the late receipt of already completed work. The last case retains the saved note and keeps the chat cancelled. The original rejection of an approval after cancellation still runs.

The first Linux pass exposed a concurrent receipt conflict and a missing same-field constraint in the answer instructions. Both were fixed and the original assertions retained. Earlier test images lacked SSH key generation or syscall tracing. The final offline environment used the installed Linux checks image `e49985f239ee`, disposable PostgreSQL and Debian strace 6.13 mounted read-only, with Docker networking disabled. No fixture, key or raw database is part of the commit.

The final Adaptive Regression Engine full run passed all 1,844 offline unit and integration tests in 143.83 seconds, with zero reused results. The revision includes the subsequent evidence text and screenshot refresh. Browser, local-model and sandbox evidence are separate from the offline score. Hosted CI, a full rootless OCI inventory, live external research and deployment were not run. The independent review of the merge revision remains open.

## Pre-merge review after cd820f4

The earlier observations above describe the original candidate. The review found that a unit qualifier was lost during a replacement, compatibility normalization changed superscripts into operands, and an aggregate could match a more specific question. The resolver now declines these cases. Routing shutdown now drains shielded submissions and distinguishes interruption from cancellation. Retried stopped requests are rejected before dispatch for the last 1,024 scoped IDs per server process. Persisted runs retain their existing receipts.

New Auto probes using disposable state and local Ollama included the following outcomes.

- An 8 + 3 hour calculation corrected to 30 minutes instead of 8 hours returned 3.5 hours through Qwen (317 tokens). Consecutive Hebrew replacements returned 27, 35 and 30. A two-turn offset game returned 31 and 44. Those five results used no models.
- Offline Hebrew multiplication returned 91. Translation of an imperative stayed in chat. Gemma added an unsolicited transliteration on one English-to-Hebrew turn. A stopwatch discussion stayed in chat and the follow-up build reached the expected broker gate in the brokerless probe.
- A fresh sandbox delivery and same-thread edit used Gemma 3 4B and Qwen 3.6 27B. Build took 27.55 seconds and 2,679 tokens, edit took 21.21 seconds and 3,523 tokens. Both ZIP and source fingerprints matched. Fresh Chromium checks at 390 and 1,280 px independently verified the exact heading, Add button, 0 → 1 → 2 and no horizontal overflow for both revisions. [Score desktop](../screenshots/relay-counter-score.png) · [Tally mobile](../screenshots/relay-counter-tally.png)
- An ongoing web exclusion initially kept research off but a local model reused the previous arithmetic answer for an unrelated current census question. It now gets an explicit limitation with zero calls. An explicit lookup of a public URL initially missed research. After correction the same conversation reached review. The probe asserted the identity of the injected HTTP transport and zero reads before approval. HTTP 200 approval caused one fixture GET. Real local Qwen synthesis consumed 478 tokens and the result included the excerpt with 17 birds, a citation and an incomplete-evidence warning.
- During an earlier probe the fixture was accidentally omitted when creating the disposable app. A public synthetic brown bird census lookup was approved in that instance and interrupted. The query may have been transmitted. No user records or secrets were included. This attempt provides no evidence of live research quality. No standing grant or active server setting was changed.

The Adaptive Regression Engine selected full verification because a protected boundary changed. All 1,847 offline tests passed in 146.001 seconds with no reuse. The final current-information response and URL recognition changes were covered by 124 focused tests in 6.035 seconds. Hosted gates must still validate the exact merge tree.

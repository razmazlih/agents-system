# Execution diagnostics · 14 December 2026

[Precommitted budget](adaptive-experiment-plan-2026-12-14.md) · [Initial comparison](adaptive-diagnostic-2026-12-14.md) · [Dispatch ledger extract](adaptive-probes-2026-12-14.json)

## Three development questions

Codex fixed three new diagnostic requests, the rubric and assignments before exposure, then tested the exact tree at `579cddc87192ae4e2353f04cf0843de02bdc2ecb` (1,033 paths, 1,816 Linux offline tests). The plan commitment was `5522e04d3ee3ec130400ca0ec0a16e22734ec57fcec3cb085190f5a3035be16a`. All used Auto/Medium with a fresh isolated project, real HTTP and native Ollama, the private broker, the same limits as the comparison, a 16,384-token wire window and local OCI. All 11 dispatches matched engine counts, response identities and installed digests. The observer verified 15, 14 and 34 private connections respectively. Kernel pressure stayed normal on AC. No new swap-outs or external fees were observed.

| ID | Question | Actual model order | Run s | Tokens | First productive s | Cold / warm load ms | Wait ms | Min available MiB |
|---|---|---|---:|---:|---:|---:|---:|---:|
| dp-01 | Can a simple explanation stay small? | Gemma 3 4B × 2 | 4.256 | 719 | — | 2117 / 0 | 123 | 31,200 |
| dp-02 | Can an indirect request deliver a local collection? | Gemma 3 4B × 2 | 7.240 | 825 | 4.715 | 2119 / 0 | 121 | 31,243 |
| dp-03 | Will a new stateful interaction survive invalid input? | Gemma 3 4B → Qwen 3.6 27B × 6 | 114.787 | 9,214 | 60.982 | 7283 / 3 | 439 | 15,327 |

The original ledger has **0/3 verified, 0/3 first pass, three failed grades**, 126.283 seconds and 10,758 tokens. No cost per verified success exists in this series. Two application completions included one wrong answer and one measurement defect. The third task had no delivery. Replays below add no model calls and never replace a verdict.

* **Short explanation.** Routing avoided switching to the large model. Two reviewers found that the answer described travel time but missed the reflection and additional return path. The lower cost did not establish correct reasoning.
* **Compiled collection.** A real intent call and a field extraction produced a five-field Hebrew form. Preview replay passed 40/40 checks at 390 and 1,280 px. The original archive replay lost the saved entry at step 8 in both views. The evaluator used plain click, navigation and a later exact check. The default static runner deliberately gives storage only to an observed mutation with a matching reload check. The application's contract granted a dedicated origin. The independent replay had inadvertently denied it. With the same archive, same actions and matching isolated storage policy, the independent replay passed 40/40 archive and 40/40 preview checks, including edits and deletion after reload. The original grade remains recorded. This is evidence for the compiler path only.
* **Free construction.** The broker rejected three distinct drafts, all with progress `[2,10,2]`. The saved best was retained and the second repair switched to inspection on `repeated_failure`. The frozen plan demanded a change to the very text that was supposed to stay in place on a rejected input. The first rejected draft (source digest `35b5c52e2e860e49b52d6b10357c9450a668b8066618738d5d5db3ed2a5446f7`) passed 38/38 independent assertions in OCI. A good draft that was never delivered is still a failed task. This finding justified a pre-freeze conflict check. When a distinct submission demands an unobservable repeated change and no contrasting submission is available, the verifier can use its existing correction to state the intermediate result or explicitly verify retention. This does not modify a frozen plan. The failed prompt was never resubmitted.

## Measurement correction before the seven fresh trials

The independent judge confirmed the storage prerequisite without changing the private task, actions, viewports, expected values or rubric. Every archive is authenticated against the issued ZIP and source digests. The observer obtains preview assets and headers by HTTP, verifies byte equality and checks the delivered iframe sandbox. For reload cases a disposable origin inside network-disabled OCI serves the archive under the corresponding canonical content policy, with no storage grant unless the actual preview has one. A separate replay uses the fetched headers, rebased to the isolated origin. Chromium gets a fresh profile per viewport and scenario. The production storage gate and browser driver are untouched.

Before any new exposure, successful synthetic controls at the root and in a compiled output directory each passed 16/16 checks per mode. Both the storage-denied control and a broken save implementation failed in both modes. The operator observed identical behavior on the original collection bytes and kept the initial failure visible. There was no retry of inference, relaxation of assertions or substitution for an assigned test.

| Evidence | SHA-256 |
|---|---|
| Independent replay harness | `9350f3b9dbd7fee0a1ab57a554d6eb7cad6bbe2a5701541f590a1fb9e254d2b0` |
| Harness controls | `5256f9dc070649d9fc75b1c49fed9c6ae9b305a2cba4c0fcf68a9e20fc7f0822` |
| Collection supplemental replay | `b59c4dfdfb7bdea0de7186d4d7b984773f2492177b813d8410174047e8c44982` |
| Rejected draft supplemental replay | `8bb0806782842776c076e2bf145669bb4d27b57e9f058b439c6ec4ec339947bf` |

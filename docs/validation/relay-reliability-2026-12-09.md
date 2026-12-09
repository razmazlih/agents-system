# Relay Intelligence & Reliability · 2026-12-09

The starting worktree was clean at `75327bfbc0c8fa996d68cc5c159940568b05a32a` on `codex/relay-next`. GitHub showed the feature branch at `93f3ed3` and main at `06cdb3a`. The previous 7/20 diagnostic combined evolving implementations and is unsuitable as the frozen baseline. [Previous validation](relay-core-2026-12-09.md)

## Failure diagnosis and changes

The earlier API design failed on widths represented as strings in both Gemma and Qwen runs. Gemma spent three model calls on the failed design; the successful Qwen replay spent three design calls totaling about 40 seconds before source construction. The two printed correction events on the Gemma run rejected non-integer widths. The reported replies were smaller than the output cap. Software now accepts unambiguous device names and integer pixel spellings at the model boundary, keeps strict integer validation in the broker, and makes routine planning commentary optional. Context reduction preserves recent user requirements while dropping assistant prose and older auxiliary extracts.

Other prior failures first surfaced during runtime assertions, source generation, bounded repository verification, broker scope enforcement, and resource admission. The recorded false success for the bill splitter failed the existing exact standalone ZIP inventory check. The published grading criteria and prompts were retained. Model unavailability, timeouts and budget ceilings are separate from malformed planning.

The previous API generator treated `RELAY_SERVICE_STATE` as a directory and wrote a fallback database. GET, POST and GET then all passed inside one process. The restart contract now checks the fixed filename, launches a new container from the same revision and verifies its read response using the checkpoint. When a restart is required, source delivery needs that independent result. Verified live writes are acknowledged after the broker commits their same-revision checkpoint. Failure evidence identifies checkpoint and restart faults separately and feeds the repair loop. [Proof and scope](private-service.md)

## Paired Gemma diagnostic

Both arms used the same 8,192-token context, installed `gemma4:12b` digest, OCI image, seed, budgets, evaluator and fixture bytes. The baseline checkout was clean. The comparison arm changed only `orchestration/engineering.py` in a separate checkout of the baseline, covering the design boundary and context changes. The console counted the entire case, including independent grading, in the seconds below.

| Case | Pinned baseline | Engineering-only arm |
| --- | --- | --- |
| Split total | Design failure, 31.744 s | Verified, 48.694 s, 6 calls, 7,923 measured tokens |
| Reading time | Design failure, 23.861 s | Verified, 39.110 s, 6 calls, 7,716 measured tokens |
| Repository rate boundary | Verified, 10.032 s | Verified, 9.433 s, 3 calls, 2,414 measured tokens |

Three tasks were selected. The baseline verified one and the engineering-only arm verified three, both with zero false successes. The two recovered builds each passed 18 independent browser assertions. This small, single-replay diagnostic supports retaining the design changes; it does not establish overall quality or lower latency. The model was pinned in both arms, while the conversation strategy ran in Auto.

## Live API and recovery

On the same API prompt as the earlier failing restore, Auto selected the installed `qwen3.6:27b`. The run `66812e53c11a4a718e634573f2953fca` took 56.053 seconds with two provider calls (1,827 input and 1,415 output tokens) and produced source digest `490588ce17b85715b8b0003abc6758572530a0e2576fc32cc14d4e50e969e559`. The broker attached a successful fresh-container SQLite receipt to the exact candidate. Independent HTTP calls against the private link observed an initial count of zero and a count of one after POST.

The live workload was then force-stopped without a graceful state checkpoint. After a broker restart, an authenticated client reopened the exact source, revision and ZIP, received count one and confirmed the original URL was unavailable. The earlier fixed-Qwen attempt completed in 66.82 seconds with four measured calls and 6,344 measured tokens, and reopened at count zero. Model selection mode, code and model residency differed between those runs, so the timing difference is observational. Both used local Ollama and the same synthetic prompt.

This qualifies API behavior and durable SQLite writes for one real generated backend. Interactive dynamic frontends on private links, database migration across source revisions and broad Full Stack task quality remain open.

## Independent software checks

- The network-disabled Linux suite passed 1,236 tests with disposable PostgreSQL. The macOS commit hook on runtime revision `6bc8f9d` passed 351 unit tests.
- The enforcing Docker/Chromium fixture rejected both a working fallback database and an unrelated SQLite checkpoint, then proved a correct same-revision restart. It also rejected a POST which returned an error after writing, discarded those changes, and verified that an earlier acknowledged write survived force-stop.
- The Chromium workbench flow used synthetic saved-run receipts and verified that the normal bilingual execution panel displayed the API assertion count and the successful restart proof. The live model and OCI evidence above are independent of the UI fixture.

## Public acceptance on the frozen implementation

One sequential run used the unchanged 20-task evaluator and a clean checkout of `6bc8f9db9224356c2f8b04ecd1668cf2da0a9ce5`. Gemma was pinned for the entire run, with 8,192 tokens of context, seed 241029 and the existing enforcing OCI image. No reruns replaced failed rows.

| Group | Verified | Failed |
| --- | ---: | ---: |
| Intent and capability | 5 | 0 |
| Build and deliver | 3 | 2 |
| Repository repair | 4 | 1 |
| Continue an existing project | 3 | 2 |
| **Total** | **15** | **5** |

All 20 cases were scored. There were zero resource-blocked cases and zero false successes under the unchanged evaluator. The 18/20 release gate remains unmet. The earlier 7/20 combined multiple revisions and is provided as historical context only.

The five remaining misses were queue-board and temperature-card at browser verification or subsequent repair, shipping-rounding rejected with `policy_denied` at repository verification, unicode-prefix with an uncertain model call and `model_unavailable` on its second turn, and time-label with a second-turn `verification_failed`. The last two synthesized receipts do not identify a finer root cause. A broker denial alone does not show that the policy is incorrect.

The Mac ran on AC with 64 GiB of unified memory. Each admission sample reported nominal thermal state and normal memory pressure, with 25,465–44,882 MiB RAM available. One residency sample showed 12 GB for Gemma. The cases totaled 421.247 seconds. Across the 15 successful tasks, the median was 11.486 seconds, four measured model calls and 3,275 measured tokens. Totals for successful cases were 257.001 seconds, 65 measured calls and 59,095 measured tokens. These figures include the direct and broker-only cases at zero inference. Paid inference cost was zero.

The next diagnostic can select `--case queue-board --case temperature-card --case shipping-rounding --case unicode-prefix --case time-label` under the existing [paired-run procedure](relay-next-acceptance.md). Keep the original full-run receipt as the release result.

## Fresh tasks

Three additional tasks were authored after the implementation was frozen, with the same installed Gemma and sandbox. A two-turn room-choice conversation passed in 3.415 seconds. A request that carried an option name into a repository continuation passed in 11.482 seconds. The ticket-sheet calculator produced a claimed delivery but failed the separate behavior grader in 48.570 seconds. This fresh set scored **2/3 with one false success** and stays separate from the public cohort.

One targeted replay confirmed the first failed assertion at both viewport widths. The calculator rounded the normal input correctly. For zero capacity it returned `Set capacity > 0` where the user required the exact symbol `×`. The stored run reported successful delivery despite that mismatch. The next acceptance improvement must bind checks to explicit conditional output requirements as well as to the happy path, and must be compared against a new held-out group.

The local inference budget covered the two small comparison arms, one real Auto API request, one frozen public cohort, three fresh tasks and one diagnostic repeat. That was 31 admitted case starts, with runs serialized and no external inference. The final development workbench uses disposable data at `http://127.0.0.1:18781`. Keep `75327bf` as the previous runtime checkpoint and use independent data if running it again.

## External comparison and scope

OpenHands executes pending actions before sampling again, presents field-validation failures as observations, and supplies a model-specific condensed history. The relevant difference was the amount of output Relay required before any candidate work could start. The existing Relay action journal, scope validation and independent delivery proof remain in place. No runnable local OpenHands installation was found. [OpenHands agent loop](https://github.com/OpenHands/software-agent-sdk/blob/b2c30a3fb9739cb7ed237dd9e39ea4e8f81c65ae/openhands-sdk/openhands/sdk/agent/agent.py) · [Context condensation](https://docs.openhands.dev/sdk/guides/context-condenser)

The earlier single-agent and multi-agent experiment gave each arm approximately 22 seconds for six cases. Both arms predominantly encountered budget and deadline limits, with no measured provider use. That experiment provides no basis to enable delegation by default or promote a learned policy. A protected holdout, mixed-domain task and matched strategy comparison remain separate gates.

# Adaptive execution on one Mac

The fixed-model development set rose from 2 to 5 independently checked results in five tasks. Three of the five were Python repair candidates for operator review. The other two were delivered projects. The agent also completed both requests on two of three web projects in a later development replay. A two-turn browser trial downloaded both versions and exercised the files at phone and desktop widths.

The first internal 20-task comparison fell from 7 to 6 successes on `b06415e`. After further changes, a separate sample of five new repairs on `e2fe7c0` tied main at 3 of 5, with one gain and one loss. The scoped Auto strategy trial tied at 3 of 6. See [fixed revisions and denominator](#fixed-revisions-and-denominator) for failures, resource costs and checks. The protected release and runtime approval gates remain open.

## What was measured

Codex started on 15 December 2026 at 21:05:24 UTC, from main `87d242ea19284eaf30c27243ffae3ad73f1db932`. A separate feature checkout kept a concurrent local branch and the running installation intact. The application answering on the usual port was not the candidate. Its pre-existing Docker image was `sha256:0610c2b4a18ee0e752688bb5212fda76d065bc01d636f0214117d08a3b34ff53`. There was no matching revision label. Starting Docker Desktop resumed that container. No candidate was installed.

- Codex implemented Relay, froze the trial setup and inspected results. Relay received the synthetic request in a disposable project and authored its result through the normal authenticated conversation endpoint. Multi-turn requests retained the original conversation. Separate checks inspected what was returned. No manual corrections were made to count a pass.
- The host was an M3 Max with 16 CPU cores and 64 GiB on AC power. Native Ollama 0.40.22 used verified local weights, a separate loopback endpoint and one inference slot. Main fixed comparisons pinned `qwen3.6:27b` at `sha256:a853c7fefe3a6b30bb605383fb009841c0629afb58fd0be5be3adad8fbb3748c`. The ordinary Auto/medium trials used a 16,384-token context ceiling, 14 calls, 24,000 tokens and 180 seconds per request. Smaller research decisions had separate limits.
- Isolated execution used the reviewed image `sha256:f1f03a905f7c4d9cba25bff6643951624f1c7400b7a3cfbbd643f411db399864`. Inference admission, broker scope, resource alarms, previous acceptance checks and private grader separation stayed in force. General credentials, storage, learned policies and production configuration were not copied into the experiments.
- An answer claiming to have built something cannot substitute for the download or candidate. A review candidate must pass its separate tests. The operator keeps the decision to apply it. Project continuation requires both successful versions, the same thread, a real change, preserved earlier behavior and verification of the returned revision. Discussion controls require a useful answer and no forbidden change.

### Research questions

The interface experiments in [SWE-agent](https://arxiv.org/abs/2405.15793) motivated a test of the evidence available immediately after a failed edit or repeated read. The operational question here was whether an agent could select a different action, verify it and still deliver within budget. [Reflexion](https://arxiv.org/abs/2303.11366) informed a separate test of whether prior feedback changes later decisions. We measured retrieval and held the starting failure constant in a controlled retry. Concerns about exposure and faulty tests in the [SWE-bench Verified assessment](https://openai.com/index/why-we-no-longer-evaluate-swe-bench-verified/) motivated explicit separation of first attempts, exposed replays and independent evaluation. All performance figures in this report come from local trials.

## Earlier cycles

Each row below describes one comparison. The same project may appear in multiple rows. Replays guide development and never enlarge the original unseen sample. Times and model tokens include failed tasks, exclude the separately graded discussion controls and use the full task denominator. An independent fixture issue stays in both arms.

| Internal comparison | Passed before and after | Wins / losses / ties | Seconds before and after | Provider tokens before and after | Two discussion controls |
| --- | --- | --- | --- | --- | --- |
| First Auto development run with free routing | 2 → 5 of 5 | 3 / 0 / 2 | 192.47 → 132.07 | 18,480 → 16,628 | 2 → 2 |
| Same tasks, model fixed, R6 | 2 → 5 of 5 | 3 / 0 / 2 | 158.91 → 132.80 | 13,180 → 17,687 | 2 → 2 |
| First new set, R2, with resource denials | 2 → 1 of 5 | 0 / 1 / 4 | 180.27 → 216.85 | 26,516 → 29,952 | 0 → 2 |
| Same set, separate thermal preflight and R9 replay | 2 → 4 of 5 | 2 / 0 / 3 | 178.92 → 173.84 | 25,458 → 26,744 | 2 → 2 |
| Separate unseen set, R3 | 3 → 4 of 5 | 1 / 0 / 4 | 153.29 → 163.48 | 18,367 → 21,412 | 2 → 2 |
| Same set after further development, R6 | 3 → 5 of 5 | 2 / 0 / 3 | 153.29 → 162.73 | 18,367 → 23,145 | 2 → 2 |
| New repairs, R6, one blocked fixture | 1 → 4 of 5 | 3 / 0 / 2 | 91.70 → 58.21 | 8,276 → 11,187 | 2 → 2 |
| Website projects, first comparison R11 | 0 → 0 of 3 | 0 / 0 / 3 | 305.04 → 277.33 | 29,459 → 32,027 | Separate |
| Same website projects, R20 replay | 0 → 2 of 3 | 2 / 0 / 1 | 305.04 → 368.54 | 29,459 → 53,451 | Separate |

Cost per successful task on the fixed development comparison changed from 79.46 to 26.56 seconds and from 6,590 to 3,537.4 tokens. A zero-success arm has no cost per success. Local provider charges and a Codex account's credit consumption are different quantities. No Codex credit meter was available.

## Adaptation and counterexamples

- In the internal percussion-site extension, the model generated a contradictory browser plan. The host rejected it. Relay requested a fresh proposal from the model and the broker verified the corrected plan. The corresponding R20 conversation events were 91–93, 98 and 104.
- In the React queue extension the previous browser check failed on the new project. Given the failure evidence the model corrected the target element. A second broker verification passed. R20 events 117, 122 and 128 cover failure, patch and verification. Independent checks of both versions passed. The earlier two projects account for 264 checks.
- A Python repair abandoned a prohibited list mutation and passed seven checks. Another repeatedly requested a disallowed variable range and stopped. The allowance for one local arithmetic import leaves unsafe calls, top-level effects and unsupported module structures outside eligibility.
- A review of completed turns on the first 50 trial arms found 15 completed final chat replies on failed execution cases without a structured delivery claim. They included code snippets, instructions and a failed preparatory answer. One reply in an early web replay also described adding a button without delivering an updated project. All remain failures. There were 28 earlier turns with delivery status in failed tasks. We could compare 27 with their archive receipts. The original React baseline lacked a retained per-turn proof file. The undelivered chat cases are distinct from the failed projects with a structured delivery signal below.
- The first React reading-list baseline and an R20 checkbox update had false delivery signals. In the latter the model only checked disabling an option at the initial state. That could conceal an unintended reset. A stricter verifier rejected weak plans on later attempts. R22 and R28 each delivered zero of three complete repeat projects. Removing a false positive does not establish successful delivery.
- The model wrote four React files after seeing unresolved relative imports. A later proposal still repeated an inspection despite a preview of the other sources. The preview-only experiment was rejected. In a separate scripted two-file repair, the real TypeScript compiler reported two missing modules, then one, then none. The matched diagnostics justify continuing a repair. Actual build and browser checks remain mandatory.
- On the exposed React diagnostic, a repeated read of the same completed source had stalled work. R31 redirected two identical requests to two other authored files, then started verification. It still failed a browser assertion after repair attempts. R30 and R31 both delivered zero of one project, with 18,907 and 16,179 measured provider tokens respectively. Each made 13 requests, 12 with measured completions. The first drafts differed, so the trace establishes an observed change in behavior only. The live input retry now names both required actions explicitly. No separate outcome gain has been shown for this wording.
- A different R25 hint about repeated commands reached the model in the quantity exercise. Both versions failed both full projects. Its smaller native diagnostic rose from 1 to 2 of 4, insufficient to retain the change. R28's extra handoff condition never fired on the recorded repeat set and was also dropped.
- A second correction experiment used the same two requests from the known checkbox project. Both R30 and R32 delivered the initial site, then failed the extension. The new advice never reached the model. It was excluded from the combined version.
- One R20 attempt stopped at a memory alarm with an uncertain dispatch. On a later run an actual local capacity wait ended in denial after 49.125 seconds, preserving 65 seconds for further work. No duplicate model request occurred. Successful capacity recovery was exercised with injected telemetry. The real denial remains a failure.

A review predicted a lost diagnostic if an exact input check failed on mobile and passed on desktop. Real Chromium disproved the reported loss. The sandbox already filtered the screenshot from the returned artifacts. The driver did still write a temporary image. It now delays writing the bitmap, skips capture after an earlier input-sequence failure, and preserves ordinary failure screenshots. Four real container tests covered the two width orders, API failure after a passing viewport, previous-revision replay and ineligible controls. Independent API jobs use the host's additional suppression check.

## Learning and project context

A disposable scheduler with a 30-second test idle threshold started after 30.9 seconds, yielded to a foreground request, and resumed the same job after a restart. The foreground request finished in 8.19 seconds including the wait and returned 391 as expected. Two of 156 units reserved 48,000 of 120,000 daily tokens. The full study would reserve 3,744,000 tokens at that rate. The scheduler was disabled after the test. No quota or machine safeguard was changed.

| Experimental evidence | Result and decision |
| --- | --- |
| Text-free operational projection | Replaying a genuine repeated browser conflict found one planning symptom with no conversation contents or draft digests in the lab packet. Two out-of-scope reads were denied. |
| Repeated missing coverage | The isolated projection of one real failed continuation yielded one planning observation instead of zero after two separately bound refusals. Missing live input or switch evidence requires the same corroboration. The projection stores a typed category without page values, selectors or draft digests. |
| Planning search and rollback | Relay's bounded search selected a routing candidate. The internal routing score rose from 5 to 7 of 7. A separate scripted planning probe went from 7 to 11 of 12 and back to 7 after withdrawal. A workflow candidate lost a check and was rejected. |
| Real specialist transfer | On ten new local-model tasks the selected routing configuration went from 7 to 6 correct, one win and two losses. It remained inactive. |
| Model study | Relay reproduced failures twice and selected a conditional model route. Initial held-out performance rose from 1 to 7 of 8. A disjoint retest went from 2 to 4 of 12 but lost a check on a still-failed case. Always using the larger model also got 4. Restoring the incumbent got 2. No approval. |
| Bound checklist retest | A second study on 20 fresh cases tied at 1 per arm with two lost checks. No approval. |
| Cross-conversation knowledge | On four new projects, enabling a scoped fact yielded three correct answers on the improved version, compared with one on the earlier version. Both disabled arms abstained on all four. Withdrawal, restoration and foreign-project denial were exercised. This measures retrieval and application of a fact. |
| Additional memory trials | On eight later requests per version with saved knowledge, 6 and 8 were correct. Both disabled versions declined to guess 8 of 8. The proposed format check activated on two tasks, both already successful. Neither win was exposed to the change. The final separate permission cycle on the experimental arm hit the memory safeguard, leaving six uncertain calls. The proposed extension was rejected. |
| Early project hint | Three new two-turn website projects passed with and without a prior verified pattern. All three initial ZIPs differed before the hint. A subsequent matched native verifier probe changed seven of eight first proposals. First accuracy fell from 5 to 4 and the final contracts tied at 6 of 8, with one gain and one loss. This pre-design hint was rejected and excluded from ordinary chat. |
| Conditional retry | An offline first proposal deliberately triggered the same contradiction. Relay then made one native correction in each of three conditions on 12 new tasks. The internal check passed on 8 without a hint, 9 with a generic hint and 9 with a verified pattern from the earlier percussion-site task. The sole gain over no hint was on an unexposed case. On the 9 matched exposures the learned and unaided proposals were identical. No adoption. |

The selected model rule sent requests with references to Qwen and left the other requests on Gemma 3 4B. On the 12-task internal retest the revision and limits were identical across arms. Eight requests switched models. Gemma alone used 1,711 tokens in 4.063 seconds across all attempts. The rule used 1,715 in 19.856 seconds. Each resulting success cost 855.50 and 428.75 measured tokens respectively, including the failures. The always-Qwen control also reached four correct answers in 10.208 seconds. A diagnostic replay of those tasks on a later laboratory revision got 2 → 3, with two individual checks lost. When replaying that diagnostic’s recorded outputs across all 495 allocations with the same eight large-model slots, 210 allocations scored higher than the rule. This is exploratory evidence from reused outputs. The runtime candidate stayed inactive.

The conditional retry experiment used an isolated prototype and a controlled initial draft. It counted 36 actual native model calls, 12 per arm. The measured token totals were 12,164 without a hint, 12,411 with a generic reminder and 12,495 with a prior pattern. A separate replay of project lookup explained the missing primary evidence. The ordinary query returned no item on three of six Hebrew requests. The same scoped references were available for all twelve with a matching category lookup and were withheld on revocation. No tasks were rescored and the prototype is excluded from the product.

In the additional memory experiment all 16 primary sessions per version completed before the separate lifecycle control. They used 72 calls on each version, 27,674 and 27,909 tokens, and 128.443 and 135.064 seconds across both permission states including the setup turns. The final experimental controller stopped inference at 10,209 MiB available and constrained pressure with no swap-out. This prevents treating the experiment as a complete improvement. The earlier successful withdrawal and restoration remain separate evidence.

## Fixed revisions and denominator

The original 20-task development comparison used the same baseline and frozen task commitment for all four families. The candidate was `b06415e2db4987cdaf01bf65f7c300982ec93707`. New samples came from separate Codex tasks, with checks and limits recorded before inference. They used synthetic data. Their authors shared the development environment. They provide internal evidence only. The protected evaluator retained custody of the release sample. The implementation did not use task IDs or study answers.

A case passed only with the required result on the original request and any follow-up. Every failed request counts in the time and provider usage. A tie can mean two failures. Cost per pass is undefined when there are no successes. Browser and broker checks performed outside inference are reported separately.

| Set or family | Passes | Wins / losses / ties | Seconds | Provider tokens | Tokens per pass |
| --- | --- | --- | --- | --- | --- |
| Explanation | 2 → 1 of 5 | 0 / 1 / 4 | 51.15 → 54.09 | 5,229 → 5,654 | 2,614.50 → 5,654.00 |
| Repair | 1 → 0 of 5 | 0 / 1 / 4 | 109.17 → 91.41 | 12,369 → 6,629 | 12,369.00 → undefined |
| Build | 3 → 4 of 5 | 1 / 0 / 4 | 264.20 → 321.88 | 31,716 → 35,586 | 10,572.00 → 8,896.50 |
| Continue | 1 → 1 of 5 | 0 / 0 / 5 | 689.71 → 679.76 | 71,885 → 64,420 | 71,885.00 → 64,420.00 |
| All four families | 7 → 6 of 20 | 1 / 2 / 17 | 1,114.22 → 1,147.13 | 121,199 → 112,289 | 17,314.14 → 18,714.83 |

The original pair used 111 → 96 calls. Seconds per success were 159.175 → 191.189. The request commitments matched across all 20 pairs. A site build began passing. One explanation chose the wrong dependency with the same local model. A repair previously verified in the broker stayed in chat. These observations identify failures at different stages. A single sample cannot attribute either loss to a specific edit.

After the baseline, a shell variable used during integrity checks gave its directory an unintended name. A prerequisite check stopped the next arm before the first model request. The preserved original and the restored copy matched byte for byte across 187 files. The original prompts, responses and scores stayed unchanged. In a different comparison, diagnostic files briefly entered the candidate archive directory. The integrity guard stopped between arms. The original 1,082-file manifest was recovered before the candidate ran. Neither repair repeated a task for credit.

### Follow-up samples

| Set or family | Passes | Wins / losses / ties | Seconds | Provider tokens | Tokens per pass | Discussion checks |
| --- | --- | --- | --- | --- | --- | --- |
| Mixed set, first use (`b06415e`) | 1 → 1 of 5 | 1 / 1 / 3 | 159.14 → 129.71 | 21,156 → 13,153 | 21,156.00 → 13,153.00 | 2 → 2 of 2 |
| Same mixed set, replay (`1c10d4e`) | 1 → 4 of 5 | 3 / 0 / 2 | 159.14 → 238.67 | 21,156 → 37,214 | 21,156.00 → 9,303.50 | 2 → 2 of 2 |
| Additional set, first use (`1c10d4e`) | 2 → 2 of 5 | 0 / 0 / 5 | 127.46 → 193.50 | 14,672 → 28,771 | 7,336.00 → 14,385.50 | 2 → 2 of 2 |
| Two-turn web projects, first use (`b06415e`) | 0 → 0 of 2 | 0 / 0 / 2 | 219.25 → 198.84 | 27,134 → 30,007 | undefined → undefined | — |
| Same projects, replay (`1c10d4e`) | 0 → 1 of 2 | 1 / 0 / 1 | 219.25 → 279.32 | 27,134 → 37,187 | undefined → 37,187.00 | — |
| Combined requirements, first use (`b06415e`) | 0 → 1 of 3 | 1 / 0 / 2 | 312.34 → 324.17 | 36,236 → 37,707 | undefined → 37,707.00 | — |
| Same combined requirements, replay (`e500579`) | 0 → 1 of 3 | 1 / 0 / 2 | 312.34 → 195.94 | 36,236 → 27,230 | undefined → 27,230.00 | — |
| Review tools, first use (`b06415e`) | 0 → 2 of 2 | 2 / 0 / 0 | 213.69 → 187.76 | 34,535 → 30,637 | undefined → 15,318.50 | — |
| Same review tools, replay (`e500579`) | 0 → 2 of 2 | 2 / 0 / 0 | 213.69 → 170.25 | 34,535 → 23,674 | undefined → 11,837.00 | — |
| Separate web set, first use (`e500579`) | 0 → 0 of 2 | 0 / 0 / 2 | 82.25 → 103.35 | 14,372 → 20,652 | undefined → undefined | — |
| Separate repair set, first use (`e2fe7c0`) | 3 → 3 of 5 | 1 / 1 / 3 | 87.91 → 75.53 | 11,924 → 10,929 | 3,974.67 → 3,643.00 | 2 → 2 of 2 |
| Hebrew wording diagnostics (`b06415e`) | 1 → 2 of 2 | 1 / 0 / 1 | 17.16 → 29.47 | 2,269 → 5,310 | 2,269.00 → 2,655.00 | 1 → 1 of 1 |
| Python import diagnostics (`b06415e`) | 1 → 2 of 2 | 1 / 0 / 1 | 14.59 → 29.89 | 2,037 → 5,047 | 2,037.00 → 2,523.50 | — |

The Hebrew repair without the repository cue and an eligible module importing `math` reached verified review in the matched diagnostics. The paired explanation remained read-only. The two review-tool projects exercised a release checklist with a follow-up and a separate test notebook. Verification covered all three downloads. These are synthetic workflows, separate from acceptance by project owners.

The mixed replay on `1c10d4e` returned three Python candidates and one site. React reached build and repair, then exhausted the model budget. The code now carries a single-function restriction, unchanged signature, test protection and an explicit import veto to the broker. Recognition of a display requirement never overrides a separate write prohibition. For an unambiguous native checkbox the corrected browser plan must retain interaction order, expected states and output effects. Unresolved direct requests to build or change an archive can require clarification before any model answer. Explanations stay in chat.

Another mixed first-use set returned the same two of five verified results on both revisions. Both solved the shift overlap and delivered a station browser. Both missed the workshop total before its follow-up. The React rehearsal timer advanced from a code snippet to isolated execution but ran out of budget. Both JavaScript explanations initially gave a wrong array length and explicitly corrected it later. We keep the two registered control passes and flag the misleading openings separately. The laundry timer on the exposed web set changed from failed repeated reads to two verified revisions and 132 external checks. The second revision used a patch and passed the broker again. The first drafts were unconstrained model outputs. This observation by itself cannot isolate the effect of the extra context.

Before running the integrated version an independent code review found a new 422 response on requests for a ZIP explanation. Four positive discussions and a later pair of adjacent cases exposed the issue. All six red cases passed after correction. The revised content commitment covered these changes before any integrated trial. It preserved the original tasks, checks, comparisons, limits and control definitions. The original protocol hashes and revised bindings appear together in the audit.

On the later web test, both new tasks failed on both revisions. The site for choosing trails hit a missing-effect check and conflicting browser plans. Its follow-up required a workspace after the failed build. On the React meter, the new arm wrote two sources and received four read observations. Relay rejected repeated actions at events 73 and 78 before the agent stalled at event 79. No verification followed. These events lack exact read windows and the contiguous coverage state. They cannot distinguish unfinished coverage from a mismatch in the proposed operation.

On the earlier seating planner a new browser plan used native checkbox observations and correctly predicted the overlap once. However, it changed the interaction sequence and the overall plan was rejected. Design rejections 96 and 103 are retained. The logged next proposal contains a typed read but its request fields do not show the prior actions. A planned correction and a successful project are separate observations. In the display-state case an unsupported prose answer was replaced with actual execution, followed by a rejected contradictory browser plan. Both tasks stayed failed. The two earlier review tools both passed again on `e500579` with 172 checks, 19 model calls and 23,674 tokens in 170.251 seconds.

On the integrated repair sample the candidate solved three of five with two diagnostic controls. It gained the consecutive-interval repair but lost a previously passing empty-slot calculation. Both versions failed the nearest-frequency request. In the two remaining misses the scope parser blocked a compound edit and the model provided chat snippets. Neither reached a reviewable revision. The integrated set used 13 calls, 10,929 provider tokens and 75.535 seconds, compared with 15 calls, 11,924 tokens and 87.913 seconds on main. The interim development target remains open. Recheck the interaction between exact target selection, equivalent preservation language and unrelated non-editing replies with a new set before any broader rollout.

### Completion audit

The [audit](auto-mac-20261216/audit.json) covers 318 task attempts from 78 distinct arms, including replays, failures, diagnostic controls and discussion. Reused baselines count once in this sum. These attempts took 18,214.55 seconds excluding preflight. Native usage was available for 1,850 of 1,867 requests, with 2,384,606 recorded provider tokens. The record identifies 1 uncertain calls and 17 arms with partial metering. The separate scheduler, memory, learning and composer trials do not enter this total. No paid provider was used.

A final answer on an unsuccessful task can contain useful advice, unsubstantiated claims of an action, or a delivery that fails independent checks. Earlier successful turns do not make a failed continuation a pass. Review identified 11 cases whose prose could imply completed work without the requested delivery. The conservative count includes statements accompanying examples. The audit lists these separately from the structured success flags. The early React baseline lacked a retained prior archive proof. No missing proof became a successful task.

Five failed execution cases ended with a structured success or review status. They include an invalid inventory and products whose initial or updated page did not pass independent checks. The audit separately records 48 unsuccessful task endings in plain chat. The snippet-only answers in the last repair sample count as failures even when the suggested logic might work. The zero-false-success condition remains unproven.

## Policy selection and separate execution checks

On `b06415e` a synthetic read-only approval lookup matched the expected decision on seven requests. Only the exact tagged Dynamic/Medium and Auto/Deep graph requests selected their respective scoped settings. The Auto graph with approval only for Dynamic, the untagged request, a different family and a withdrawn policy used the defaults. The baseline Dynamic control used defaults as well. The limit went from three workers to one, replanning from one to zero and independent review was disabled for the matching fixture. Each observed plan contained one node. Six requests passed the complete checks. One out-of-scope request lacked the full event trace. The probe recorded 8,333 tokens and 42.041 seconds. A scoped selection alone establishes no outcome benefit.

Across the two isolated scheduler trials, the daily test reservations totalled 96,000 of 120,000. Quota reservations and measured provider usage are separate. The scheduler yielded between units for an interactive request. No policy was promoted.

On `e2fe7c0`, six additional internal English tasks tested a single-agent hypothesis on the exact same code with the same Auto/Deep labels. Using the previous disposable study's invalid-output record, Relay's hypothesis selector returned this variant in an isolated replay. The original Gemma Hebrew study was incomplete. Codex tested the idea in a separate Qwen English scope using a synthetic policy lookup. This was a cross-scope research exercise with no eligible approval or live scheduler transition.

The signed protocol alternated order and kept the 8,192 context, 12,000 token, 14 call and 60 second limits. Selection and application matched the expected 12 of 12 decisions. Only the six intervention requests applied the variant. Actual execution still used one worker node per case, three native calls per answer and 18 calls per arm. Both arms passed 3 of 6 on the frozen seven-check rubric, with one gain, one loss and four ties. All six pairs had complete traces and nonempty answers. Direct reading confirmed arithmetic errors and an omitted cost component in a subtotal. Baseline used 10,933 tokens and 60.747 seconds, compared with 10,960 tokens and 63.818 seconds. This establishes a change in settings without a measured increase in task success. The variant remains inactive.

The ordinary research path with real local descriptions of HTTPX and Uvicorn cited only one source on the first attempt and both in two later trials. The separate research endpoint with Starlette and Uvicorn cited only one, even though its run completed. The transport supplied isolated package metadata. No public network fetch was authorized for Relay. Current public-source quality remains open.

In real Chrome the original main failed to deliver the initial pottery workshop. On `b06415e` two consecutive Auto requests delivered two distinct ZIPs. Both were checked after extraction at 390 and 1,280 pixels. On `e500579` the first delivery passed. The workshop extension failed three browser checks at the same action with the observed value zero on both widths. The initial ZIPs had different hashes. We retain the failure without claiming that a particular change caused it.

The Mac smoke tests on `b06415e` restored an interrupted task under its original ID with one design attempt and a verified download. A separate synthetic one-time automation completed with native inference. Restart preserved duplicate-event rejection and the kill switch prevented another manual run. The transports were loopback HTTP and disposable SQLite. The project-memory trial required explicit opt-in. There was no external webhook destination.

## Verification and restart

The [code ledger](auto-mac-20261216/audit.json) covers 24 successive commits through `e2fe7c0661c0e0f1e3b7990e13f4e644fe578995`, tree `b068fa8f9ee53fc9fa56dd3b84386b1e870ba2e8`. Each tree ran both offline lanes in a disposable Linux environment with PostgreSQL before commit. The integrated revision passed 2,058 tests in 174.78 seconds. The Adaptive Regression Engine ran in shadow mode with no result reuse or missed failures. The following evidence commit changes documentation only and receives its own offline checks.

The earlier Mac run on `b06415e` passed 4 of 5 readiness checks. Linux passed 5 of 5. Both suites marked public research and the optional real-model recall case as unverified. Separate local recall trials used different fixtures. The readiness check surfaced the failed laboratory case as a ValueError. A separate native CLI probe on `e2fe7c0` required a kernel-enforced 512 MiB address space limit. The configuration worker returned its platform-unavailable code 78 on Darwin. The worker refused the trial and no fallback weakened enforcement. Browser checks passed 9 of 9 suites including the laboratory page with Linux projection. These suites use controlled fixtures. The native composer trial above is separate.

On `b06415e`, all 36 enforcing OCI cases and all 25 Node tests passed. The latest code passed the Mac dependency, input, scorecard and three dry-run checks. At closeout the separate local platform suite and the planned replay of the exposed 20 were not repeated on the final revision. No operator approval, production change or protected acceptance follows from these checks.

From a clean clone containing the branch, extract the tested code into a disposable directory. This checks the exact source tree and reruns fast deterministic controls with the project's existing development environment. See [TESTING](../../TESTING.md) for the full offline, browser and enforcing container lanes. Archive extraction alone never restores private tasks, machine state or model generations.

```sh
set -eu
rev=e2fe7c0661c0e0f1e3b7990e13f4e644fe578995
test "$(git rev-parse "$rev^{tree}")" = b068fa8f9ee53fc9fa56dd3b84386b1e870ba2e8
common="$(git rev-parse --path-format=absolute --git-common-dir)"
runner="$(dirname "$common")/.venv/bin/python"
scratch="$(mktemp -d)"
git archive "$rev" | tar -xf - -C "$scratch"
(cd "$scratch" && RUN_OFFLINE=1 "$runner" -B -m unittest -q \
  tests.test_browser_state_checks tests.test_browser_control_binding \
  tests.test_thermal_recovery tests.test_repository_agent \
  tests.test_auto_delivery_acceptance tests.test_runtime_policy)
```

Use [comparisons](auto-mac-20261216/cycles.json), [first-use matrix](auto-mac-20261216/matrix.json), [event sequences](auto-mac-20261216/traces.json) and [additional trials](auto-mac-20261216/learning-and-checks.json) to inspect the denominators and version bindings. The audit stores artifact hashes and derived observations. Raw conversations, downloaded projects, credentials, model weights and private evaluation material stay outside the repository.

## Gates left open

The independent evaluator, protected sample, official mandatory controls and real project-owner acceptance were unavailable. The original evaluator ledger was inspected read-only. It contained eight plans and 33 task records, with no scored round. No protected inputs entered the local laboratory. The internal diagnostic discussion requests cannot replace formal controls. No comparison against OpenHands was used.

An approved runtime strategy still requires an independent, scoped, preregistered comparison, at least 30 complete protected pairs, at least 11 gains for a single comparison, the corrected exact probability threshold, zero losses, zero security failures, complete answers and explicit administrative review. An injected lookup fixture, a changed plan, a passing compiler or a positive diagnostic result grants none of these. See [runtime policy](../RUNTIME_POLICY.md).

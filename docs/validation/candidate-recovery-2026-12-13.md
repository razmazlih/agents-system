# Engineering candidate recovery · 2026-12-13

## Incident

GitHub `main` was `f2f996a2a34423c0a3c869147e4de080930f6eba` at the start of the fix. The local Docker request log and saved run matched the two supplied request IDs. All 404 shipped source files checked against that revision matched byte-for-byte. The image had no declared Git SHA.

The original Auto/Medium turn inherited a discussion about demonstrating software capabilities. The classifier chose a fresh source build in the engineering route. Nine measured local `gemma3:4b` calls used 5,839 tokens of the configured 36,000. Design used one context reduction and two files were drafted. The first `npm run build` failed because a script wrote to `dist/index.html` before creating its directory. A manifest edit then failed with an unterminated shell string. Both errors occurred before browser checks. The candidates tied on measured progress, so Relay restored the first candidate. The staged repair path received the first error again without the rejected alternative and reproduced the second candidate exactly. The digest guard ended the run immediately. The initiating repair failure is established at the broker, and the repeated proposal followed a rollback with incomplete feedback.

## Change and proof

Code-owned recovery restores the draft with the strongest recorded check evidence. Effective edits are fingerprinted and checked against the durable failure ledger. A repeated proposal opens a bounded source investigation and targeted repair, then a different implementation of the affected behavior if the proposal repeats again. Both strategies keep the frozen verification contract. A broker without draft exploration uses the existing bounded source reader and complete-edit model path. Permission failures and sandbox setup failures escape source repair.

The cursor retains the best staged source, observed failure, attempt history and pending repair alongside cumulative usage. A transient interruption keeps the same attempt and its broker-action journal. A verification interrupted before its receipt is committed can be retried. A recorded failure never triggers another verification of the same effective edits. Exhaustion reports the attempted repairs and retained evidence in the original run. A draft becomes downloadable only after the broker returns evidence bound to the contract, exact source and archive.

- The authenticated Auto/Medium API and Unix-socket broker tests exercise recovery, continued repetition, interruption during inspection and same-run continuation. They assert one check per distinct source and no publication or resume affordance after exhaustion. The tests use disposable state and injected model decisions.
- Candidate and strategy tests cover checkpoints from the previous version, redundant edits equal to the base, retained browser checks, permission and infrastructure errors, a passing first candidate and a broker without draft exploration. The normal passing path skips recovery.
- The first Linux/PostgreSQL offline run completed 1,670 tests with one environment error, a missing `ssh-keygen`. That exact signing test passed on macOS and in the configured Linux validation image. The configured image passed 267 focused Python tests.
- Chrome 158 exercised the Hebrew and English error text and resume advice via the isolated chat fixture.
- A fully unscripted Auto/Medium CLI run with installed `gemma3:4b` used six measured model calls and stopped with `verification_failed` before any broker verification. It produced no artifact. This leaves autonomous recovery on unscripted work open.
- A 4.24-second hybrid run used scripted decisions to generate the duplicate, then one native Ollama `gemma3:4b` call during `inspect_and_repair`. The repair call used 975 measured input tokens and 20 output tokens. The enforcing OCI broker checked three distinct candidates, published one verified ZIP and bound the source and archive digests. An independent execution of the downloaded source in OCI confirmed exact stdout. The application correctly marked the mixed run simulated.

To reproduce the deterministic paths, run `python -m unittest tests.test_candidate_loop tests.test_engineering tests.test_engineering_actions.AdaptiveChatTests tests.test_conversation_runs tests.test_engineering_learning` on disposable state. Codex authored the code and fixtures. The broker and the separate archive execution supplied the behavioral verification. The diagnosed local service was left running on its original image.

## Learning handoff

The existing `MemoryService.record_outcome` reads the trusted recovery summary alongside the saved run. Project memory receives allowlisted check profiles, strategies, counts and stop reasons. The original draft and detailed failure evidence stay in the run. The existing provenance and verified-delivery gates determine whether the outcome becomes an observed lesson or a solution. The resulting records use `model_context=False` and existing per-run deduplication.

The smallest next step is a review action that turns recurring, sanitized recovery patterns into candidate cases in the existing learning registry. An operator can review the synthetic reproduction, an independent evaluator can compare the baseline and proposed change on a held-out cohort, and the existing approval and rollback path can govern adoption. Code changes would need their own reviewed patch and release checks.

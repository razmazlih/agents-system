# Relay Next stateful acceptance

These grades extend schema 1 of the [rotating acceptance protocol](CODEX_COMPARISON.md#rotating-relay-acceptance-for-each-iteration). Existing grades and the 20 scored, 18 verified, zero false-success floor retain their meaning. The tables describe the format for an evaluator. They contain no private cases or expected results.

Every extended case has a `state` object and a `check` object. The package pin binds the author-approved starting state and the private checks. Before the graded user request or resume, the evaluator uses ordinary Relay interfaces to observe live state. A receipt's `preflight` shows `status`, the expected `state_sha256` and `observed_state_sha256`. A missing observation is null. Unsupported state, an invalid checkpoint and mismatched digests stop that dispatch. The evaluator sends only ordinary user requests and expressly approved fixture state to Relay, and holds the oracle and state projections in its own private directories.

## Independent short-answer judgment

Choose `judged` for an intent or continuation case. Use `state.kind = "empty_conversation"` and `state_sha256` from `scripts.relay_next_judgment.state_sha256({"messages": [], "runs": []})`. Set `check.criteria` to one to eight records containing an opaque `id` and the criterion's short `description`. This grade begins in a fresh authenticated conversation. Separate evidence checks tool/accounting events, artifact fields and the actual persisted answer inventory. Observed tools or artifacts fail the case before a judgment packet is issued.

Supply `--judge-packets "$packets"` on the private run. The private packet contains the exact answers and frozen criteria without the run arm or dispatch request text. The pending receipt has no grade for that row. The independent reviewer named by the package writes `<token>.json` with `token`, `reviewer`, `packet_sha256`, `checks` mapping every criterion ID to a boolean, and a short `rationale`. Missing or unbound reviews block finalization. All criteria must pass. The finalized receipt contains counts, status and the original receipt digest; private review text stays with the reviewer.

```sh
python -m scripts.accept_relay_next --review-pending "$pending_receipt" \
  --package "$package" --package-sha256 "$approved_digest" --ledger "$ledger" \
  --judge-packets "$packets" --judge-reviews "$reviews" --output "$fresh_final_receipt"
```

The ledger binds the original pending receipt to the already registered arm and pinned evaluator. Finalization accepts only those exact receipt bytes and commits the independent verdict once. It starts no services and makes no model calls. The original pending receipt is retained.

## Existing page, choice and separate download

Choose `page_state` in build or continuation. `state.import_files` optionally maps approved static paths to UTF-8 text, with an `index.html` root. `state.saved` optionally identifies a conversation via `conversation_id` and lists its sealed static `revisions` in chronological order. Each entry has `run_id`, `revision`, `source_sha256` and `archive_sha256` observed through the ordinary completed-delivery API. At least one of these sources is required. Use `relay_next_page.state_digest(fingerprint(imported_bytes), saved_or_empty_object)` for `state_sha256`. A saved state uses a combined system archive as described below.

`check.steps` has one criterion per user turn:

- `interact` chooses `target` of `import` or `preview` and can pin the saved `revision` on a preview step. Its `operation` contains `selector`, `unchanged_selector`, `control_selector`, `result_selector` and `text`. Freeze the expected numeric `before` and `after` and the input value `unchanged`. The evaluator checks the actual typed action, selected source and independent broker observation.
- `clarify` freezes accepted short `answers`, verifies preserved page sources and approvals, and requires zero page mutation or publication. A typed ambiguity guard may run if it changes no page state.
- `download` freezes either a mobile and desktop `browser` check under the existing browser rules or a `files` map of logical ZIP member names to SHA-256. It requires a new distinct publication and verifies the actual issued download, separately from the starting pages.

Relay Auto selects the latest retained preview in the conversation or an approved imported page. Arbitrary older revision selection and carrying a live DOM from one isolated browser check to another are unsupported. An older saved version remains observable through the authenticated delivered-files API.

## Scoped Python and JavaScript repository

Choose `scoped_repository` for repair or continuation. Set `state.files` to the full approved UTF-8 repository tree, `state.editable_paths` to exact relative paths, `state.state_sha256` to `execution.protocol.fingerprint` of the encoded tree and `state.baseline_failures` to the expected count of the existing checks that fail. The evaluator runs only broker-registered, dependency-free Python unittest or Node ES module lanes in the preinstalled enforcing image. A single repository can have both. Unsupported builds, arbitrary commands, dependencies and protected edits fail closed.

`check.observations` records two or more cases, each with a `path`, exported `function`, `args`, and exactly one of expected `value` or `error`. Approved source readback and baseline checks precede Auto. Only exact allowed paths enter the Auto edit scope; the evaluator verifies the broker review and adopts the exact candidate in the disposable project. It compares all out-of-scope bytes and their combined digests from before and after, reruns the existing checks and runs fixed sandbox drivers. Expected outputs stay outside sandbox execution.

## Cancel a live run without resuming it

Choose `cancellation` for one target prompt in the continuation family. Use a fresh conversation state, with the same optional deterministic history and digest as recovery. Archived runs are unsupported. Set `check.cancel_at.kind` to `partial_answer`, `checkpoint`, `running` or `action`. A partial answer requires an observed answer event. A checkpoint requires its `node_id` and accepts an optional `checkpoint_sha256`. Running requires a dispatched model event. An action takes an allowlisted `event` and requires `observe_artifacts: true`, which tracks the disposable broker's active requests and physical publication count.

The evaluator waits for the requested activity and requests cancellation through the normal API. The cancel response awaits the Relay dispatch. The evaluator checks for any delivery at that point, observes the scheduler drain and, where enabled, the broker worker drain, then rereads the run, events and persisted transcript. A cancelled response, a partial answer before cancellation and an unchanged request receipt can coexist with zero final deliveries.

Set `require_late_output` to a boolean. If false, absence of final delivery after Relay cleanup satisfies this part of the case. If true, independent evidence that the original provider emitted a late final frame at its response boundary is also required. A stopped producer or missing probe leaves the strict case `BLOCKED`. The ordinary Relay and Ollama APIs attest Relay's cancellation and transport cleanup; they do not attest that a disconnected Ollama request later produced a frame. Only a trusted evaluator transport fixture can provide that observation in the current runner. The receipt distinguishes observed late output from a clean producer stop or an unobserved producer.

## Resume from an observed checkpoint

Choose `recovery` separately for continuation on the same run. Use the `checkpoint` trigger when this case requires a documented restore point. `state.kind` is `conversation`. With a fresh conversation, optional `history` can hold up to four deterministic arithmetic `{prompt, answer}` pairs created through ordinary messages. For a cold archive, set `conversation_id` and optionally `run_id` to existing authenticated API identifiers. A pinned run must already be genuinely cancelled and resumable with its original prompt and runtime events. A cold archive of a completed conversation can start a new target run. Hash the observed message list and, for a pinned run, its status and checkpoints with `relay_next_recovery.state_digest(messages, run_or_none)`.

`check.cancel_at.kind` is `running`, `partial_answer` or `checkpoint`. Checkpoints also set `node_id` and may pin `checkpoint_sha256`. Set exactly one of `check.answers` for accepted exact answers or `check.delivery` for the existing independent website/browser check. The evaluator observes the running state, requests cancellation through the ordinary endpoint, checks the cancelled state and then resumes the same run. For an already-cancelled archive it verifies the original cancel event before resuming. It observes a single final assistant message, rejects the duplicate resume, checks checkpoint reuse where requested and counts the observed publication for a website. An already completed run, raw database snapshot instructions or a restart interruption without actual cancellation do not qualify.

## Private cold archives

For a saved page or saved conversation, add `archive` to the case with opaque `id`, `format`, `project` and bare `sha256`. Store the fixture in the evaluator-owned private directory passed via `--state-bundles`, under that exact `id`. The project is the existing synthetic project's ordinary API ID. The evaluator restores only into a newly created disposable service home.

- `workbench` supports saved chat or cancelled answer state. The SHA-256 pins the exact `manifest.json` bytes created by `scripts.archive.backup`.
- `system` supports saved pages and artifact-bearing recovery. The SHA-256 is the manifest pin returned by `scripts.system_archive backup`. Combined restore requires Linux with mount inspection.

Prepare fixtures with the normal Relay UI or authenticated API and the existing cold backup commands. Use synthetic state and keep the original archive and checks outside Git. A fixture needs the appropriate observed retained state; the evaluator does not insert conversations, checkpoints, runs or events. [Cold backup and restore](../BACKUP_AND_RECOVERY.md)

## Offline verification

```sh
python -m unittest tests.test_relay_next_acceptance tests.test_relay_next_state \
  tests.test_relay_next_page tests.test_relay_next_repository \
  tests.test_relay_next_cancellation tests.test_relay_next_recovery
```

These checks exercise the authenticated API, normal archive restore and evaluator logic with synthetic inputs and scripted provider or sandbox transport. Loopback and Unix listeners are local fixtures. Qualification with a real installed model and an enforcing OCI image uses separate evidence.

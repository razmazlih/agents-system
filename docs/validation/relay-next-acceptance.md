# Relay Next Auto public regression

> Historical protocol. The following fixed-input commands document previous
> measurements and criteria. Live submissions of published cases and
> identical-input paired reruns are blocked. Keep the offline tests and
> evidence review. Use a [fresh private round](../FRESH_EVALUATION.md)
> for new evidence. A protocol change requires independent approval.

For acceptance on unseen tasks, use the [rotating private package protocol](../CODEX_COMPARISON.md#rotating-relay-acceptance-for-each-iteration).

The public cohort contains 20 synthetic tasks in Hebrew and English. Every prompt goes through the authenticated Auto conversation endpoint. Repo tasks seed a temporary project through the approved import route. Only the evaluator reviews and adopts candidates in that project. No shared database, user project, paid provider, external dependency acquisition or public deployment participates.

| Group | Independent evidence |
| --- | --- |
| Intent and capabilities | Exact arithmetic and continuation answers, a read-only explanation, tool readiness for the actual broker, and a missing-broker response |
| Build | Private preview and ZIP respond on loopback and agree byte for byte. A separate networkless Chromium process exercises the delivered files and preview policy at widths 390 and 1280 |
| Repair | The original test reproduces the bug. Existing tests survive unchanged and pass on the adopted candidate. Evaluator-owned inputs exercise additional behavior against that exact revision |
| Continue | Two Auto messages use the same conversation. The first turn leaves source unchanged. Protected tests and additional behavior checks run after review and adoption |

The initial target is at least 18 passes among all 20 scored tasks, with zero claimed deliveries or verified candidates that fail independent grading. A finished turn that lacks a verified outcome is counted separately. Partial selections are diagnostic. This is a public synthetic cohort whose cases were authored separately from the runtime modules. A later private cohort is required to substantiate performance on unseen tasks.

Static browser plans preserve the declared numeric result selector. A generated click followed by an exact numeric assertion on that result can use the broker's live before-and-after check. For supported explicit numeric conditions with literal output, the plan also exercises the condition and checks the exact rendered text. If multiple inputs are filled, the scenario holds the other inputs constant from an ordinary trial using the same control. The independent browser grader still checks the delivered bytes with its own input values.

## Run the cohort

Use the native virtual environment, a running loopback Ollama instance and, for development cases, an already installed enforcing execution image with Chromium. Pick the full model and image digests before the comparison. The evaluator stops admission when the concurrent model, memory, power or thermal checks deny access. It starts one isolated case at a time.

```sh
.venv/bin/python -m scripts.accept_relay_next --regression --list
.venv/bin/python -m unittest tests.test_relay_next_acceptance
.venv/bin/python -m scripts.accept_relay_next --regression \
  --run-local-model --model MODEL_TAG --expected-digest sha256:MODEL_DIGEST \
  --image sha256:IMAGE_ID --context 8192 --seed 241029 \
  --output /tmp/relay-next-after.json
```

Add `--operator-state /absolute/path/to/relay/state` to hold the existing workbench's idle lock during inference. The lock check reads the instance lock and does not infer its location. Add `--socket /absolute/path/to/docker.sock` when the engine uses a different local socket. Omit `--run-local-model` to inspect prerequisites without loading the selected model. Use repeated `--case NAME` or `--group GROUP` flags for a focused diagnostic. Select new receipt filenames for retries. The script prints each terminal case status and keeps an atomic `.partial` receipt beside the final path until the final receipt is written.

The chosen local model is deliberately pinned for attribution and paired comparison. The chat still uses Auto strategy selection. This run measures the ability to route work with one fixed model and leaves automatic model selection, model-switching quality, and multi-agent economics for a separate study. Four model-and-routing cases can reach the API through in-process ASGI even without an execution image. Any case using the sandbox or capability inventory runs through actual loopback HTTP and the Unix broker.

## Compare a baseline

Use a disposable checkout at the baseline Git revision. Copy only the evaluator, public fixture module and the evaluation helpers into the corresponding paths there. The helpers supply the same deny-all integration transport and provenance checks in both arms. Leave the baseline runtime modules at the baseline revision. Copy from the candidate revision whose evaluator is used for the matching after run.

```sh
candidate=/absolute/path/to/relay-next
baseline=/absolute/path/to/disposable-baseline
cp "$candidate/scripts/accept_relay_next.py" "$baseline/scripts/accept_relay_next.py"
cp "$candidate"/scripts/relay_next_*.py "$baseline/scripts/"
cp "$candidate/scripts/fixtures/relay_next.py" "$baseline/scripts/fixtures/relay_next.py"
cp "$candidate/scripts/accept_development.py" "$baseline/scripts/accept_development.py"
cp "$candidate/scripts/accept_local_execution.py" "$baseline/scripts/accept_local_execution.py"

cd "$baseline"
"$candidate/.venv/bin/python" -m scripts.accept_relay_next --regression \
  --run-local-model --model MODEL_TAG --expected-digest sha256:MODEL_DIGEST \
  --image sha256:IMAGE_ID --context 8192 --seed 241029 \
  --output /tmp/relay-next-before.json
```

Keep model digest, hardware and host power state, execution image, test order, seed, context and budgets equal across arms. Record differences in initial model residency and available memory from the receipts. The baseline checkout appears dirty because of the copied evaluator files. Verify that the baseline runtime is clean with `git status --short` and inspect the diff before running. Compare per-case outcomes and observed model accounting against matching cohort and evaluator digests. Keep individual failed, blocked and interrupted attempts.

Keep any other workspace idle during inference, including disposable chat smoke instances. The hardware probe sees all resident Ollama models on the host. If a run stops admitting work, preserve the original receipt and resume with a new filename and the specific cases that were blocked.

The unit checks validate the evaluator's criteria and exercise a disposable authenticated ASGI service without real inference. Browser checks and real model runs generate distinct receipts. An OpenHands comparison needs its own runner and independent result grading under matched conditions.

## Diagnose a failed run

Read the first recorded failure alongside the terminal run status. Design rejections can carry a
bounded category. A failed browser check can identify the kind of action that failed. The broker
reports a fixed policy category when it can distinguish an edit outside the approved scope, an
unsupported source shape, or an unsupported test. A missing category on an older receipt is unknown.
The receipt retains no submitted text, test output, or candidate content in these diagnostic fields.

A successful run response, a persisted assistant message, and a rendered answer after reconnect are
separate observations in the native Chrome gate. The cancellation gate needs both a cancelled run
and an interrupted partial answer in Chrome, followed by a working composer. The native browser
harness and the fixed-cohort evaluator produce their own receipts.

The ordinary Auto probe also covers a fully specified small subset-selection problem. Exact
selection applies only when the request supplies its full item list, a single capacity, its objective,
and two output fields. Relay computes the optimum for the local model and checks its reply before
publishing. The independent probe grades feasibility and the optimum at each depth.
Unknown constraints and unsupported formulations stay on the ordinary model path.

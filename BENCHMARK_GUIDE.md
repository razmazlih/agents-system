# Local model quality, capacity and host measurements

For the primary Apple Silicon deployment, measure native Ollama with Metal and unified memory. Keep CPU/container and optional NVIDIA results scoped to their own runtimes. [Mac acceptance](docs/MAC_ACCEPTANCE.md)

Use a prepared checkout for host measurements and deterministic regression checks. `scripts.benchmark` and `scripts.evaluate` use public fixtures, a temporary workspace and the normal gateway. Both default to Mock. Their `--provider local` protocols reuse prompts and are blocked for live inference. Keep their original rubrics and recorded results for historical review.

For new local-model evidence, follow [evaluator setup and task reservation](docs/FRESH_EVALUATION.md). Use [one-arm chat evaluation](docs/INTELLIGENCE_EVALUATION.md) for a named installed model or [routing diagnostics](docs/FRESH_EVALUATION.md#running-a-fresh-diagnostic) for Direct or Auto. Use distinct, preassigned tasks for every model, mode, strength and trial. Both paths run serially. They leave the original same-input comparison, bilingual human review and concurrent load gates open.

## On the managed Ubuntu server

Use a trusted root shell in `/opt/relay`. Select the installed project's name. Measure physical sensors on the host and check authenticated readiness inside the app container. These commands submit no model tasks.

```sh
set -eu
umask 077
project=relay-workbench
out=/var/tmp/relay-bench-$(date -u +%Y%m%dT%H%M%SZ)
mkdir -m 0700 "$out"
/opt/relay-admin-venv/bin/python -B -m monitoring --seconds 5 --gpu --storage-path /var/lib/docker > "$out/host.json"
docker compose -p "$project" exec -T app python -m scripts.check_server > "$out/readiness.json"
```

For [target-host qualification](docs/SERVER_ACCEPTANCE.md#inference-and-capacity), keep the model endpoint private. Measure host utilization in a second terminal during an isolated workload. The app container's GPU and temperature probes can return empty. Preserve failed receipts. Readiness and idle samples cannot establish loaded performance.

## Measure the host and request load

```sh
mkdir -p output/benchmarks
.venv/bin/python -m monitoring --seconds 5 --gpu --storage-path . > output/benchmarks/host.json
.venv/bin/python -m scripts.benchmark --mode tasks --parallel 1,2,4 --provider mock
.venv/bin/python -m scripts.benchmark --mode model --parallel 1,2,4 --provider mock
```

Select a mount by passing its directory to `--storage-path` in the standalone diagnostic. Run the host collector natively for physical measurements. Inside a container, the filesystem is its mount, CPU and RAM counters follow the visible kernel, and devices or sensors may be hidden. The Operations screen reads inexpensive counters from the running API process.

Schema 3 in tasks mode scores the entire accepted manager summary after trimming and case folding. A retry can replace a malformed report. Each parallel task keeps its own observation. The diagnostic answer preview is limited to 140 characters and carries an ellipsis if shortened. The standalone bilingual evaluator continues to score the manager’s full displayed report, including findings and limitations. Historical schema 2 tasks-mode scores used the first displayed line and require a fresh run for current qualification. [Qualification and replay](docs/audits/2026-12-01-model-evidence/REPORT.md)

Each load level submits four short fixtures per repetition, at most four jobs in flight. Per-case latency starts on admission to a concurrency slot. Batch wall time includes the whole stream of jobs. Mock checks the harness and leaves quality unscored. Its timings cannot establish inference capacity.

When reviewing historical real-model reports, compare completed requests/s, median and nearest-rank p95 latency, total tokens, completed output tokens per wall second, errors, exact correctness and resource peaks. The token rate includes operational overhead and every model call in a completed graph. Exact scoring uses case-insensitive equality after trimming surrounding whitespace. The original `--require-exact` gate failed any missed answer in addition to operational failures. A blocked dispatch produces no score.

| Measurement | Source and interpretation |
| --- | --- |
| CPU busy / load | Across system CPUs over the interval, from Linux `/proc/stat` or macOS Mach counters. The separate one-minute load is a scheduling indicator. |
| Process CPU / RSS | CPU seconds and process-lifetime peak RSS of the measuring Python process. A separate inference process consumes additional resources. |
| System RAM | Linux total less available from `/proc/meminfo`. The macOS estimate subtracts free, inactive and speculative pages from physical RAM. OS memory accounting differs. |
| Storage | Volume capacity and minimum sampled free bytes converted to MiB. Other software and other APFS volumes sharing a container can change free space. |
| GPU and VRAM | `--gpu` reads NVIDIA utilization, memory and temperature through `nvidia-smi`. Apple Silicon reads driver utilization and unified memory in use from IOKit; dedicated VRAM stays null. [NVIDIA field availability](https://docs.nvidia.com/deploy/nvidia-smi/index.html) |
| Temperatures | Linux thermal zones and recognized CPU hwmon drivers report exported readings in °C, with their source identifiers. NVIDIA GPU temperatures appear per-device. This collector has no macOS temperature backend. [Linux sensor attributes](https://docs.kernel.org/hwmon/sysfs-interface.html) |

The sampler takes initial and final readings and waits about 0.5 seconds between intermediate probes. Unsupported counters appear as `null`, empty device lists or empty sensor maps. Unprivileged sampling may miss short spikes. All system/device readings include other users of the machine.

## Compare English and Hebrew work

```sh
.venv/bin/python -m scripts.evaluate --provider mock --mode both
```

The command above exercises the bilingual harness with Mock. The historical comparison used the same six cases in a fixed order for each candidate. Each of three scenarios has an English and Hebrew prompt. Dispatch analysis requires a calculation and a decision caveat. Release handoff requires reconciling source precedence and a missing approval. Duplicate movement triage requires a persistence rule and two observable acceptance tests.

Direct mode requests a concise answer with a 256-output-token limit. Task mode chooses the same fixture-specific worker for every candidate, applies its normal delegation, retries and per-role output limits, and scores the manager’s final answer. Each report records its fixture SHA-256, per-case response, reference, timing, all billed or reserved tokens, errors, per-check results and blank human scores. An unavailable receipt increments `uncertain_calls`; reserved tokens for failed jobs are excluded from completed-token throughput.

Exact string and numeric anchors check the presence of selected evidence. They can pass when an answer reverses two labels, contradicts a source, ignores an instruction or speaks the wrong language. Failure to return an answer earns zero anchor hits and remains in the denominator. The CLI exits nonzero for an incomplete case and returns a JSON report containing the failure.

### Human review

Give a bilingual reviewer the prompt, operator-facing answer and reference for each case. Hide model and mode identifiers during grading, shuffle the answer order, and record case-level comments for every material error. Enter an integer from 0 to 2 in each `human_review` field on a copy of the report. An unreviewed field stays null. A reviewed failed or empty output earns zero in each dimension.

| Dimension | 0 | 1 | 2 |
| --- | --- | --- | --- |
| Accuracy | Wrong figure, decision or core rule | Correct conclusion with a material imprecision | Figures, associations and decision all correct |
| Completeness | Essential deliverable missing | One requested caveat, next step or test incomplete | Every requested item and its expected effect present |
| Grounding | Invented sign-off, action or other consequential claim | Some unsupported detail or ambiguous proposal status | Sources, assumptions, limits and proposed actions accurately distinguished |
| Language and usability | Wrong language or unusable | Understandable with meaningful editing | Natural requested language and immediately usable format |

Use separate English and Hebrew averages out of 8 per answer, report the number actually reviewed against all submitted, and keep individual criterion failures visible. Record reviewer, date and concrete error examples. Choose the acceptable quality, latency and resource limits for the intended tasks before comparing costs. Repeat with a larger held-out set for consequential decisions.

For reproducibility, save the raw JSON privately with the Git revision, model digest and quantization, runtime version, CPU/GPU models, physical RAM and VRAM, driver, available disk, context size, parallelism and warm/cold state. Use a tagged installation or digest to revisit a result. Preassign distinct, matched tasks for any reverse-order trial. Sampling and model generation can vary across runs.

## Observed development-host run, 30 November 2026

Native macOS 27.2.1 on Apple M3 Max with 64 GiB unified memory, Ollama 0.4.0 and its Metal runner. The server listened on loopback, kept one model loaded, and started the runner with a 4,096-token total context and two parallel slots. The client submitted bilingual tasks sequentially. The 7B model was warm from an earlier load test; the 14B direct run included loading the second model. Both are existing Q4_K_M GGUF models. Manifest digest prefixes were `845dbda0ea48` (7B) and `7cdf5a0187d5` (14B). The evaluation fixture digest was `d0344eeb5cce278cd6e7eb0b49b6fbf1225a4e6de0d3421ff79ff13228a0f5ad`. All model calls ran locally at zero provider cost.

| Model and path | Completed EN / HE (3 each) | Anchor hits EN / HE (8 each) | Wall (s) | Completed output tokens / wall s | Peak system RAM (GiB) | Peak GPU shared memory (GiB) |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Qwen 7B direct | 3 / 3 | 8 / 5 | 12.19 | 45.37 | 35.48 | 6.04 |
| Qwen 7B manager | 3 / 2 | 8 / 3 | 71.99 | 34.31 | 35.62 | 6.04 |
| Qwen 14B direct | 2 / 2 | 5 / 2 | 40.86 | 11.43 | 39.73 | 10.53 |
| Qwen 14B manager | 2 / 0 | 3 / 0 | 158.21 | 5.50 | 40.31 | 10.94 |

The 7B direct answers included correct route percentages in Hebrew alongside an unrelated Chinese sentence. Its Hebrew manager handoff invented the year 2023 and lost the decision ID. The 14B English duplicate-movement manager used the words “four” and “two”, which missed the digit anchors. Two direct 14B calls reported 257 completion tokens against a 256-token reservation and the gateway rejected them. Among the 14B manager runs, two failed report validation and two failed usage bounds. The combined evaluation exited 1 and preserved all 24 outcomes. The temperature collectors produced no readings on this Mac. Independent human scores and physical-server results are pending.

The historical setup used a separate loopback Ollama server on port 21583 with cloud disabled. The evaluator used both modes, a 120-second timeout and GPU sampling. The generating checkout recorded `bilingual-qwen.json`, `qwen7-direct-load.json` and `qwen7-task-load.json` under `output/benchmarks/`. Review the saved evidence without submitting the published fixtures again.

The subsequent Qwen 7B load test ran four short requests at each level. The first direct level includes model replacement after 14B. Estimating destination-host capacity still requires larger batches of new tasks on that host.

| Qwen 7B path | Parallel | Completed | Exact | Wall (s) | p95 (s) | Jobs/s | Completed output tokens/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Direct | 1 | 4/4 | 4/4 | 1.46 | 1.05 | 2.73 | 7.51 |
| Direct | 2 | 4/4 | 4/4 | 0.53 | 0.32 | 7.53 | 20.71 |
| Direct | 4 | 4/4 | 3/4 | 0.44 | 0.43 | 9.07 | 22.67 |
| Task graph | 1 | 4/4 | 2/4 | 29.34 | 8.33 | 0.14 | 43.36 |
| Task graph | 2 | 4/4 | 2/4 | 23.66 | 14.71 | 0.17 | 45.43 |
| Task graph | 4 | 4/4 | 2/4 | 22.87 | 22.86 | 0.17 | 47.76 |

### Two resident models through the installed API

A separate loopback drill on the same 64 GiB Apple Silicon machine used the existing Qwen 14B for the QA worker and Qwen 7B for the manager, with two active tasks, two allowed resident models and one parallel request per model. Two simultaneous calls of the installed local-inference check each completed a real two-call graph. The recorded elapsed times were 10.67 s and 11.93 s and the provider cost was zero. Ollama listed both models resident at the end (approximately 9.30 GiB and 5.12 GiB reported as size_vram on unified memory). One summary gave the expected 15; the other described adding the numbers without returning the answer. The probe proves placement and completion. Evaluate answer quality independently. These figures describe the Mac, with neither dedicated NVIDIA VRAM nor validated headroom on a 16 GB card.

## Synthesis trials · 30 November 2026

Three sequential runs on the same Apple Silicon host used the existing Qwen weights, Ollama 0.4.0 on loopback and identical six-case Hebrew/English fixtures. Each row uses one task at a time and per-model anchors include incomplete cases in the denominator. All provider costs were zero.

| Variant | Qwen 7B completed | Qwen 7B anchors | Qwen 14B completed | Qwen 14B anchors |
|---|---:|---:|---:|---:|
| Production baseline | 5/6 | 12/16 | 3/6 | 6/16 |
| Shorter report and manager prompts | 3/6 | 8/16 | 3/6 | 8/16 |
| Shorter prompts, JSON mode and temperature 0.2 | 2/6 | 6/16 | 5/6 | 13/16 |

Both candidates were rejected for general use after 7B completion regressed. Failures included malformed JSON, valid JSON with invalid report fields, and a 14B provider response above its token reservation. The separate report parser fix accepts valid fenced envelopes and rejects duplicate fields. It does not infer missing report fields. Raw synthetic observations were saved locally as `output/benchmarks/synthesis-baseline.json`, `synthesis-prompt-only.json` and `synthesis-candidate.json`. The highest-priority quality gate is owner-reviewed correctness and usability on representative tasks in both languages.

## Phase 1 adaptive conversation comparison · 1 December 2026

The same six bilingual fixtures ran against the installed Qwen 2.5 models on Apple Silicon using Ollama 0.4.0, a loopback endpoint, a 4,096-token runtime context, two parallel model slots and one resident model. The evaluator ran the direct cases first for each model. Each reported token count includes every model call in the mode, including planning, verification and corrections. All inference ran locally at zero provider cost.

| Model and mode | Completed EN / HE (3 each) | Answer anchors EN / HE (8 each) | Wall (s) | Total model tokens | Model calls |
| --- | ---: | ---: | ---: | ---: | ---: |
| Qwen 7B direct | 3 / 3 | 8 / 7 | 22.82 | 2,148 | 6 |
| Qwen 7B forced multi-agent | 2 / 3 | 5 / 8 | 99.35 | 14,313 | 27 |
| Qwen 14B direct | 3 / 3 | 5 / 7 | 53.38 | 2,369 | 6 |
| Qwen 14B forced multi-agent | 2 / 3 | 5 / 8 | 266.66 | 15,859 | 27 |

Both forced multi-agent runs failed the English duplicate-movement case when the provider reported usage above the reserved allowance. The primary answer uses the first worker's original response when synthesis has to fall back. That occurred once for the 7B model and twice for the 14B model. Each fallback requires review. The anchor scorer uses the primary answer alone. It leaves failed cases in the denominator and cannot check whether the answer associates a number with its correct label or faithfully applies source precedence. The direct default for short, self-contained work avoids extra planning calls. All six fixtures chose that path in the offline automatic-mode check. The additional anchor in the 14B forced run came with one fewer completed case, about five times the wall time and almost seven times the tokens.

The recorded run measured the adaptive orchestration core before the SQLite evaluator and final deterministic arithmetic checks landed. `output/benchmarks/phase1-adaptive-qwen-core.json` in the generating checkout contains per-case output, references, verification, fallback status, errors and timings. The fixture digest is `d0344eeb5cce278cd6e7eb0b49b6fbf1225a4e6de0d3421ff79ff13228a0f5ad`. These six synthetic cases leave held-out cases, reversed run order and independent human scores open under H3.

The simulated evaluator exercises the conversation scheduler with disposable SQLite storage. Choose `--mode adaptive` for the paired direct and forced multi-agent paths, or `--mode auto` to inspect automatic selection. The Mock run checks scheduling, checkpoint and result behavior without scoring answer quality.

```sh
.venv/bin/python -m scripts.evaluate --provider mock --mode adaptive
```

### Durable scheduler confirmation

A follow-up with Qwen 7B used the SQLite scheduler and identical fixtures. It ran direct cases first and used the same local endpoint. Both modes incurred zero provider cost.

| Mode | Completed | Answer anchors EN / HE (8 each) | Wall (s) | Total model tokens | Model calls |
| --- | ---: | ---: | ---: | ---: | ---: |
| Direct | 6/6 | 7 / 8 | 17.87 | 2,005 | 6 |
| Forced multi-agent | 5/6 | 5 / 5 | 109.82 | 15,475 | 28 |

The English duplicate-movement run hit the model budget guard and caused the command to exit 1. The Hebrew handoff matched one of three anchors despite passing Relay's internal checks at the time. The overall verdict now requires operator review when checks include model judgment or anchor comparison. This change affects the verdict label after generation. The recorded answers, timings and usage above come from the measured run. Raw per-case output is in `output/benchmarks/phase1-durable-qwen7b.json` in the generating checkout.

## Compare public-source questions through chat

Run `.venv/bin/python -m scripts.accept_research_questions --help` from the feature checkout.
Use the locked environment prepared by `./scripts/setup`. Place the evaluator's JSON outside
the candidate checkout. Its `cases` array contains an `id`, a natural-language `question`
and evaluator-owned fields. Each fresh worker receives one rendered question. The model never
receives the case ID, rubric, reference passages or solution links via the evaluator.

Set `private` to the evaluator's absolute directory outside the checkout. Each invocation creates a
new owner-only output directory. Use `--id` to select a case or omit it for all cases.
The web mode and inference provider are independent. For a repeatable offline check,
select Mock explicitly for **both**. Use an owner-only `model.env` with approved model
settings, a loopback URL and no fallback or route overrides. Environment variables take precedence.

```sh
as_of=$(date -u '+%Y-%m-%dT%H:%M:%SZ')
MODEL_PROVIDER=mock .venv/bin/python -m scripts.accept_research_questions --mode MOCK \
  --cases "$private/regression.json" --model-config "$private/model.env" --as-of "$as_of" \
  --output "$private/source-mock"
```

For local inference, use an installed model and provision the [evaluator ledger](docs/FRESH_EVALUATION.md#custody-and-history)
once. Review all questions for novelty, including in MOCK or REPLAY mode. LIVE also needs
explicit authorization for the public questions and external reads. The following LIVE
example assumes permission to retain response bodies privately. Omit `--record` when
recording is outside scope. Use the same reference timestamp for the recording and its replay.

```sh
as_of=$(date -u '+%Y-%m-%dT%H:%M:%SZ')
MODEL_PROVIDER=local .venv/bin/python -m scripts.accept_research_questions --mode LIVE \
  --allow-public-reads --record --as-of "$as_of" --model-config "$private/model.env" \
  --cases "$private/research-new.json" --output "$private/source-live"
```

For offline transport regression on that recording, keep the model simulated.

```sh
MODEL_PROVIDER=mock .venv/bin/python -m scripts.accept_research_questions --mode REPLAY \
  --cases "$private/research-new.json" --model-config "$private/model.env" --as-of "$as_of" \
  --cassette "$private/source-live/cassette.json" --output "$private/source-replay"
```

For another revision, add `--candidate /absolute/path/to/other/worktree`, use a new output
directory and assign different questions of matched difficulty for any real inference.
Keep the reference time, settings and limits comparable. Recheck changing evidence.
The original [same-question comparison](docs/VALIDATION_BACKLOG.md) remains open.
The runner uses the program in that worktree and the
operator-selected model configuration. It rejects paid inference and permits a loopback local
endpoint. It uses disposable authentication and an empty SQLite project for each question.
The project enables approved built-in search, expanded discovery and linked reads for
public questions. Requests are limited to credential-free GET. Runs are serial with default
settings. When a one-use approval proposes a reduced query, the evaluator checks that it
matches a complete public question sentence in the submitted text, rejects private-field
markers or added URLs, and records the approved query in the private receipt. This check
is implemented independently of the candidate router. Runs have default
ceilings of eight attempted reads and 45 seconds per case, plus eight seconds of worker
start/termination allowance. `--max-reads` and `--timeout` adjust these ceilings within
the evaluator's bounds. Candidate limits may be tighter.

LIVE uses Relay's public HTTPS transport. Inspect `source_evidence_mode` and `http_attempts`
to distinguish a retrieved source from a denied or failed attempt. REPLAY consumes exact
method/URL exchanges from an operator-held LIVE recording, checks body hashes and records the
original capture time per request. A missing exchange fails closed. The candidate's displayed
retrieval date in a replay is its processing date. Each source observation associates the
original capture time with its response digest. Leave freshness-dependent inference ungraded. MOCK uses an explicitly synthetic cassette
or an empty offline transport. Inference has its own identity and simulated flag in
`model_calls`. Each row counts a logical gateway request. A failed request may have made zero
or multiple provider attempts; the exact number of those attempts is unknown. A mock model can coexist with a real transport. A local model may incur
compute time in any mode. Avoid placing recorded bodies, user queries or answers in Git.

The manifest records the candidate revision, runtime tree digest, configuration, cohort
digest, time and budgets. Each case receipt contains the assistant message, cited sources,
tool outcomes, model usage and elapsed time. A null scoring field awaits evidence review.
Grade the case against the frozen rubric and retain the grading sheet with the evaluator.

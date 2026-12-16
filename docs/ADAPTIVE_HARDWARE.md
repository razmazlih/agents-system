# Adaptive inference in Relay

Native and Compose Ollama workbenches enable adaptive admission by default. A single Relay process shares the controller across its agents. Model selection responds to workload, memory, installed and loaded models, context, capabilities and task budget. Relay leaves device placement to the inference engine. Managed Compose Ollama uses the inference service limits. For native Ollama on a Mac, Docker Desktop starts with a declared or conservative host budget and supports [opt-in private host measurements](LOCAL_COMPOSE.md#native-ollama-headroom). The backend container limit describes the backend process.

## Desktop admission

The host broker samples unified memory, logical core count, AC or battery power, thermal state, kernel pressure and new swap-outs. It uses fixed native probes with no user-provided arguments. It sends only these measurements, a schema version and a timestamp over the existing private broker transport. The app accepts a strict schema for Apple Silicon, age under five seconds and at most one second of forward clock skew. Unavailable sensors, unsupported schemas, clock drift, timeouts and missing authorization cannot raise the fallback. Native Mac admission also combines the kernel pressure level, where available, with the existing headroom estimate.

The app checks Ollama residency and Mac headroom again when a queued operation acquires its slot and before a native retry. Full memory credit for a warm MLX runner requires the same context window. If the admissible window shrinks, Relay recomputes the pending allocation using only the observed weight credit, then checks that the input and minimum output still fit. A caller can opt into a shorter generation by declaring an explicit minimum output. Without one, the full requested output must fit. The check applies before dispatch and on retries. It considers two separate bounds.

* The aggregate inference cap counts each runner once. Other resident runners still count after a call finishes. The smaller of the physical RAM and the optional Desktop ceiling determines the policy cap. Model, profile and hardware mode limits can reduce it further.
* The incremental allocation must fit available RAM after a reserve of at least one eighth of physical RAM and at least 1 GiB. Existing memory receives credit only for the requested resident runner, bounded by its observed size. The workspace includes 256 MiB plus the profile's KV estimate for the admitted context and engine parallelism. The selected window can shrink to fit a fresh measurement, down to 512 tokens, while preserving the entire input and required output. A larger observed preallocation remains a floor. Only an identified MLX runner gets the growing-cache treatment. A request that cannot fit is declined before dispatch.

Desktop keeps one active inference slot. Constrained or critical pressure, serious or critical heat, and more than 512 MiB of observed swap-outs in the recent minute stop new starts. The broker compares counters since its first sample and retains the preceding sample across gaps, so a long gap can conservatively include earlier activity. Losing telemetry after a hazard cannot clear the stop. Healthy readings must satisfy the controller's recovery delay (25 seconds by default). Battery power limits the envelope to at most 8,192 MiB and 4,096 tokens. Fair thermal state applies the existing constrained cap. These are admission checks. They cannot stop a model load already running or reserve RAM against other Mac applications. Keep an independent resource monitor during heavy trials.

The authenticated `GET /api/readiness?components=true` exposes `hardware.desktop_telemetry` when enabled. `measured` means a fresh reading was accepted. `no_broker`, `unavailable`, `invalid` and `stale` explain fallback or expiration. `pressure`, `thermal`, `swap_activity` and `battery` identify active limitations. Check `health`, `parallelism`, `model_limit_mib`, `current_headroom_mib` and `context_limit` together. The latter is the current controller ceiling. The model and its workspace can lower the actual dispatch further. A standalone gateway without a bound broker always uses the conservative path when telemetry is requested.

An unavailable sensor cannot increase the last measured incremental headroom. If a tag changes while a different digest remains resident, Desktop admission waits for a consistent inventory. A declared engine parallelism above one reserves the extra KV memory even for a single client request. The native launcher ignores the Compose-only telemetry flag.

After lengthy generation or tool use, the workbench refreshes expiring observations before sizing source excerpts, repairs and answer history. The minimum response must fit on every route. For quality-sensitive work, an optional allowance below three quarters of the best eligible window counts as a substantial shortfall. Smaller differences break ties after skill, effort, applicable validation history and profile quality. This is a routing heuristic. Only trusted deterministic outcomes count as verified quality. Schema acceptance and timing remain separate signals.

### Foreground recovery on a warm Mac

During the first dispatch of an engineering chat, a confirmed implementation can wait once if the next request has no admissible route. This is limited to a single resident MLX runner that exceeds the temporary thermal cap, with matching installed and loaded digests, unchanged context, sufficient headroom and a spare scheduler slot. The Mac must have fresh AC telemetry, normal pressure and zero recent swap-outs. Short budgets, uncertain calls, additional foreground demand, changed identities and missing readings cannot qualify.

Relay holds no inference lease while waiting. Every five seconds it refreshes the inventory and sensors, up to 75 seconds, preserving at least 65 seconds for the remaining work. The normal recovery interval still applies. The recovered request must independently pass routing and atomic reservation using the same model and context. One dispatch is allowed for that request. A new thinking attempt cannot follow it. The model trace distinguishes cooling time from the inference queue. No deadline or call limit is extended. Tests simulate the transition and cancellation through an injected transport. They do not establish recovery on a naturally warming Mac.

## Native macOS setup

The inspected MacBook Pro (Mac15,9) has an M3 Max, 16 CPU cores, 40 GPU cores, 64 GiB of unified memory and Metal support. The power source was AC, free storage was about 97 GiB, and the native thermal sensor reported nominal. Native Ollama 0.40.19 listed `qwen2.5:7b` (Q4_K_M, `845dbda0ea48`), `qwen3.6:27b` (NVFP4, `fb512b7f3368`) and `gemma4:31b-it-qat` (Q4_0, `e0812a55773b`), with an empty loaded-model list at the time of inspection. This is a T3 host. Resource availability is sampled again when Relay runs.

For an initialized local Relay checkout with Ollama already running, apply these values in its private `.env` and restart with `./scripts/start`. For a new checkout, first run `./scripts/setup`. Keep Ollama native on Apple Silicon and compare the actual device placement with `ollama ps` during an authorized model run.

```dotenv
MODEL_PROVIDER=local
MODEL_LOCAL_URL=http://127.0.0.1:11434/v1
MODEL_LOCAL_ENGINE=ollama
MODEL_HARDWARE_MODE=balanced
MODEL_CONTEXT_TOKENS=4096
MODEL_LOCAL_MAX_PARALLEL=1
MODEL_ENGINE_PARALLEL=1
```

Relay passes the context cap to Ollama on each request and sets a short idle retention on cold loads. `MODEL_ENGINE_PARALLEL` declares the engine's available slots for KV accounting. Review the actual engine setting before increasing it or `MODEL_LOCAL_MAX_DISTINCT_MODELS`. For other compatible engines, configure the runtime context limit separately. [Ollama chat API](https://docs.ollama.com/api/chat) · [Ollama concurrency](https://docs.ollama.com/faq#how-does-ollama-handle-concurrent-requests)

Run `.venv/bin/python -m scripts.hardware` to inspect local inference status. The authenticated `GET /api/session` model status exposes the hardware snapshot, policy, model inventory and active resource limits. Unknown values reflect unreadable or unsupported sensors or inventory. A successful inventory probe establishes installed and loaded state at that moment. It takes an inference run to establish that a model answers correctly with the current engine. Take a copy of the private configuration before changing it. To restore the previous behavior, restore that copy, return to the previous committed feature revision, and restart Relay with the same data directory.

Choose `auto` for hardware and workload adaptation, `eco` for reduced local work, `balanced` for general use, `performance` for more concurrency when capacity permits, or `maximum-intelligence` for quality-oriented routing. An optional `MODEL_HARDWARE_PROFILE` sets the desired tier. Admission still checks the current memory and engine limits.

## Reference profiles and candidates

The profiles use effective capacity. Host memory, the largest usable accelerator, unified memory, workload and engine configuration can yield different limits for two computers with the same installed RAM. The table gives starting candidates for a short context on a suitable target. Check live fit before using an artifact, particularly near a threshold. A recommendation does not download weights. If an appropriate tag is missing, review its size and run `ollama pull <exact-tag>` explicitly.

| Tier | Memory reference | Example Ollama candidates |
| --- | --- | --- |
| T0 | 8–12 GiB | `qwen3:1.7b` for simple prompts. [Ollama tag](https://ollama.com/library/qwen3:1.7b) |
| T1 Lightweight | 16 GiB | `qwen2.5:7b` or `gemma4:e2b-it-qat`. [Qwen tag](https://ollama.com/library/qwen2.5:7b) · [Gemma tag](https://ollama.com/library/gemma4:e2b-it-qat) |
| T2 Balanced | 24–32 GiB | `qwen3:14b` when an accelerator has suitable capacity, with a 7B fallback. [Ollama tag](https://ollama.com/library/qwen3:14b) |
| T3 Advanced | 48–64 GiB | `qwen3.6:27b`, `gemma4:31b-it-qat` or `qwen3.6:35b-a3b-q4_K_M`. The MoE needs memory for its full weights. [27B](https://huggingface.co/Qwen/Qwen3.6-27B) · [Gemma QAT tag](https://ollama.com/library/gemma4:31b-it-qat) · [35B-A3B tag](https://ollama.com/library/qwen3.6:35b-a3b-q4_K_M) |
| T4 Professional | 96–128 GiB | `gpt-oss:120b` MXFP4 on an accelerator that fits it, or a qualified 27B/35B model with room for longer contexts and concurrent requests. [OpenAI release](https://openai.com/index/introducing-gpt-oss/) · [Ollama tag](https://ollama.com/library/gpt-oss:120b) |
| T5 AI Server | 192+ GiB | `qwen3:235b` on a sufficiently large device or unified memory system. Multiple discrete devices require an engine configuration validated for that model. [Ollama tag](https://ollama.com/library/qwen3:235b) |

The [bundled catalog](../models/local_catalog.json) records upstream tags and quantization references, estimated memory before KV cache, separate KV cost per 1,024 context tokens, candidate capability tags and advisory tiers. The two Qwen3.6 models offer engine-specific thinking controls. The `qwen3.6:27b` registry alias can select different quantization artifacts on different engines, so record the local digest for validation. The catalog keeps advisory routing order in `priority` and leaves benchmark quality and latency empty. The historical Qwen2.5-7B evaluation has its own [audit record](../AUDIT_REPORT.md). [Qwen3.6 documentation](https://huggingface.co/Qwen/Qwen3.6-27B) · [Ollama Qwen3.6 registry](https://ollama.com/library/qwen3.6/tags)

The Qwen3 release lists Hebrew among its supported languages. Measure Hebrew accuracy and structured output on the exact local artifact before setting a measured quality score. [Qwen3 release](https://qwenlm.github.io/blog/qwen3/)

Use `MODEL_LOCAL_CATALOG` to add or override rows by model ID for new quantizations, engines, or locally measured profiles. The original array and version-1 object syntax still work. Use `null` for unmeasured `quality` and `latency_ms`, `evidence: "measured"` with a `measurement_ref` for recorded measurements, and `available` as an operator declaration for engines without live inventory. Keep the effective context and memory limits within those confirmed on the target.

Keep model weights, API keys and benchmark inputs outside Git. Use a sanitized evaluation set when comparing models and record the artifact digest, engine version, hardware, context, concurrency, checks, first-token latency and peak memory. Run one lightweight smoke test before any larger evaluation on new hardware. [Relay benchmark guide](../BENCHMARK_GUIDE.md)

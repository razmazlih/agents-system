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

## External comparison and scope

OpenHands executes pending actions before sampling again, presents field-validation failures as observations, and supplies a model-specific condensed history. The relevant difference was the amount of output Relay required before any candidate work could start. The existing Relay action journal, scope validation and independent delivery proof remain in place. No runnable local OpenHands installation was found. [OpenHands agent loop](https://github.com/OpenHands/software-agent-sdk/blob/b2c30a3fb9739cb7ed237dd9e39ea4e8f81c65ae/openhands-sdk/openhands/sdk/agent/agent.py) · [Context condensation](https://docs.openhands.dev/sdk/guides/context-condenser)

The earlier single-agent and multi-agent experiment gave each arm approximately 22 seconds for six cases. Both arms predominantly encountered budget and deadline limits, with no measured provider use. That experiment provides no basis to enable delegation by default or promote a learned policy. A protected holdout, mixed-domain task and matched strategy comparison remain separate gates.

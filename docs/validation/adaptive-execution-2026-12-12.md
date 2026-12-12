# Adaptive execution validation

The starting checkout and upstream main matched `544bfe0b6e096a355bb8dc9add0c627095202719`. The [historical 18/20 run](relay-execution-stability-2026-12-10.md) ended two cases before any browser receipt. Rejection of an incomplete behavioral design exhausted the planning path before the model could inspect a working artifact. The previous per-file action adapter also required a predetermined inventory and accepted a single write per path. Increasing retries alone would leave both constraints in place.

The new comparison uses the ordinary chat route with a locally installed Gemma 4 12B, an 8,192-token context and a pinned sandbox. On the current public regression cohort the clean baseline verified 20/20 with zero blocks or false successes, 65 calls, 52,706 accounting tokens and 232.147 summed case-seconds. This is a separate comparison from the historical run. The development team has no private task or answer-key access. The private workload is managed and judged separately.

Qualification is in progress. A passing synthetic transport, a visible preview and a successful model response are each insufficient evidence of correct behavior. The release decision requires independent artifact checks and the existing acceptance gates.

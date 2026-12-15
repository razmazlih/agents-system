# Verified arithmetic in Auto · 2026-12-15

The active 0185efa release routed the reported Hebrew power calculation and its explanation to Gemma 3 4B. The answers disagreed, both carried needs_review, and together consumed 1,255 tokens. The literal checker recognized only two operands or canonical sums and limited scalar results to 18 digits.

The candidate used an isolated copy of the application with disposable data, one active task, native Ollama in local-only mode and 16,384 context tokens. Chrome submitted all ten turns through the ordinary Auto composer. The table uses run events and visible responses. Durations are observed submission-to-poll times, not benchmark scores.

| Request | Observed result | Verification | Calls / tokens | ms |
|---|---|---|---:|---:|
| Hebrew, 20 times 80 to the tenth power | 214748364800000000000 | passed | 0 / 0 | 74 |
| Show the calculation in Hebrew | Power first, then multiplication | passed | 0 / 0 | 49 |
| (14 + 5) × 3² − 8 | 163 | passed | 0 / 0 | 54 |
| Show your work | 19, 9, 171, 163 | passed | 0 / 0 | 49 |
| Explain why (2 + 3)² differs from 2 + 3² | Qwen 3.6 27B explained the scope of the exponent and returned 25 and 11 | needs_review | 1 / 421 | 6964 |
| Translate a Hebrew greeting | Qwen 3.6 27B returned Good morning | needs_review | 1 / 433 | 2367 |
| 39 plus 14 | 53 | passed | 0 / 0 | 51 |
| 2^-3 + 3/8 | 1/2 | passed | 0 / 0 | 53 |
| Explain the calculation | 1/8 + 3/8 = 1/2 | passed | 0 / 0 | 51 |
| Hebrew, 7 divided by (4 minus 4) | Division by zero diagnostic | needs_review | 0 / 0 | 56 |

No tool dispatch, web approval or page error was observed. Both Qwen calls were non-simulated. The two prose answers were manually checked. An earlier Chrome pass used Gemma 3 4B for translation. Supported calculations require no model. The new zero-division test explicitly checks abstention and zero calls, replacing the earlier expectation that an invalid operation would go to inference. Mixed prose and explicit manual modes retain their separate checks.

![Verified Hebrew calculation and subsequent explanation](../screenshots/relay-math-he.png)

The Adaptive Regression Engine selected the full offline run for a protected boundary change. All 1,854 tests passed in 149.584 seconds with zero reused results in network-disabled Linux with temporary PostgreSQL. A separate seeded check (81734) compared 1,659 defined compound expressions and their follow-up derivations against independently composed rational values. This local evidence does not include hosted CI or deployment.

## Natural-language follow-up

A fresh Chrome Auto session on the candidate returned 80 for a starting value of 60 with 40 added and 20 subtracted. The single-word Hebrew request for explanation yielded 60 + 40 = 100 and 100 - 20 = 80. Starting with 23, adding 7 and then multiplying by 4 returned 120. Both explanations used zero model calls. [Hebrew chat](../screenshots/relay-sequence-he.png)

Gemma 3 4B proposed expressions for two free-form product-of-difference requests in English and Hebrew using 159 and 156 tokens. The exact evaluator returned 66 and 28. Follow-ups replayed the same checked expressions without inference. Both interpretations retained needs_review. No approvals or browser errors were observed across eight turns.

The full offline regression run passed 1,857 tests with zero reused results in 144.056 seconds.

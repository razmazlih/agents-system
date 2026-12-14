# Measuring adaptive development checks

Codex Cloud, 2026-12-14, Linux x86_64, Python 3.12.14, PostgreSQL 17.12. A Codex agent separate from the planner author prepared the controls and ran the initial [benchmark](../../scripts/regression/benchmark.py). The planner author repeated the public sample after hardening reuse. All data came from disposable copies of Relay at `a1916acac766f59102845024fd86215aea6c6d4f`, public fixtures and synthetic credentials. No live model calls, paid tokens or production state participated. The measurements cover development feedback. The [candidate validation record](adaptive-regression-engine.md) covers the independent delivery gates.

## Reproduction

Run from a reviewed checkout with the locked Python dependencies, including the PostgreSQL adapter, and local test binaries. Git history must include the pinned base and both historical parents. For this disposable Cloud installation the binary directory was `/tmp/relay-pg/usr/lib/postgresql/17/bin`. Output consists of aggregate JSON lines. Fixture checkouts, Git histories and local databases disappear at exit.

```sh
export RELAY_TEST_PG_BIN="$(pg_config --bindir)"
.venv/bin/python -m scripts.regression.benchmark
.venv/bin/python -m scripts.regression.benchmark --catalog
```

For the original reference, run `.venv/bin/python -m scripts.test_offline unit` followed by `.venv/bin/python -m scripts.test_offline integration --with-postgres` at the pinned base. The catalog comparison overlays the adaptive Python modules, excluding the benchmark driver itself, on that archive and keeps its collector and lane assignment intact. This holds the offline inventory constant even as the candidate adds coverage.

## Fault detection

The evaluator recorded a digest for eight edits before seeing the planner. SHA-256 of `json.dumps(CASES).encode()` was `369a5e034e1703677aef60a7ab35b7acb9557e9955fc501b16c784290c805d8d`. This is a recorded input digest, without independent time attestation. A ninth case exercises a narrow dependency chain after seeing the plan. All cases are public regression inputs from this point onward.

Each case starts with a fresh Git copy and empty run history. The compact suite retains 19 original methods in automation, bilingual memory, ingress and input validation, adds one sensor assertion and keeps a failing sentinel outside the offline lanes. The intact sample must pass first. For each change, an independent `test_offline all` run establishes the exact failing method set. Shadow must run all 20, match that set, and include every failing method in its proposed selection. Skips, missing reports, mismatched exits, missed methods and silent fallback all fail the comparison.

| Isolated edit | Selected of 20 | Failing methods | Missed |
| --- | ---: | ---: | ---: |
| Choose the later occurrence of a repeated local hour | 20 | 1 | 0 |
| Split Hebrew terms at vowel marks under passage and hybrid retrieval | 20 | 3 | 0 |
| Move the expected one-shot schedule timestamp by an hour | 8 | 1 | 0 |
| Harmless dependency-lock edit | 20 | 0 | 0 |
| Reject valid mixed-case bearer headers | 20 | 2 | 0 |
| Harmless edit to the offline selector | 20 | 0 | 0 |
| Restore `memory/passages.py` immediately before `500ec46`, keeping the new range check | 20 | 1 | 0 |
| Restore `memory/retrieval.py` immediately before `2bee174` | 20 | 0 | 0 |
| Additional control, change MiB conversion below the host and reporting modules | 1 | 1 | 0 |

The initial shadow comparison preceded the active catalog runs. The five preregistered faults produced eight failing method observations. The supplementary fault produced one more. All six were caught. The historical controls replace specific blobs and retain the modern tests. No claim extends to the whole historical revisions. The isolated sensor consumer has fewer dependents than the full Relay application. Most cases deliberately exercised conservative expansion. This small sample cannot rule out future misses.

After optimizing discovery, the planner still selected the same counts for all nine paths. We repeated the isolated sensor change in shadow and active modes. The active run caught the failing method, expanded to the other 19 tests and blocked delivery. The package and two callers exercised the chain from `monitoring.sensors` through `monitoring.host` and `monitoring.report` into the probe. The final replay also checks all nine shadow comparisons against the pinned samples.

## Development cost

The original run completed all 500 unit and 1,208 integration methods without a skip. Standalone disposable PostgreSQL setup and teardown cost 3.055 s wall and 1.185 s CPU. The integration lane already includes its database, so this measurement does not increase its reported cost.

| Check | Tests run | Wall s | CPU s | First result s |
| --- | ---: | ---: | ---: | ---: |
| Original unit | 500 | 10.571 | 9.864 | 3.295 |
| Original integration | 1,208 | 315.311 | 221.248 | 3.222 |
| Original serial total | 1,708 | 325.882 | 231.112 | 3.295 |
| Add a weekday case to the scheduler test | 8 | 12.068 | 16.25 | 11.123 |
| Simplify the Compose setup platform condition | 14 | 13.383 | 17.53 | 11.438 |
| Extract a profile comparison used indirectly by host and model admin tests | 20 | 14.524 | 17.15 | 12.934 |

All 42 selected tests passed in 39.975 s combined, consuming 50.93 CPU seconds. Each isolated edit started a new CLI process. The test-only case adds a parameter. Both code edits preserve behavior. The original full run supplies a single reference cost. We did not repeat all 1,708 tests after each edit. Separate public fault controls above check detection against matched full samples.

The first completed test was slower in every cold adaptive run. Parsing, discovery and isolated Python startup dominate these small subsets. The former unit lane alone also finished sooner. The saving here is measured against both offline lanes, which include the much more expensive integration work. No reduction in mandatory CI runs or billed CI time follows from this measurement.

A separate `watch` experiment extended one exact arithmetic check. The live process ran 19 tests in 10.736 s, then reused those 19 results on identical inputs in 0.373 s with zero test executions. It had no stored passes from another process. Initial tuning exposed a 10.033 s repeat cost and 62.720 s across the three cold cases. Parallel discovery and in-session catalog reuse preceded the reported rerun.

The measured `scripts/regression` overlay tree was `d8d2fef71e0826e435be5dc7828a469bc21805bc`. Its disposable archive and Git setup added 1.651 s once. Peak child RSS reached 94,748 KiB across the catalog experiment and 686,148 KiB on the reference integration lane. Each value is a per-child high-water mark. Total concurrent resident memory was not measured. CPU counts child user and system time. First result measures the first verbose unittest result line on the baseline and first completed method in the adaptive worker. The clock for watch starts inside the CLI. The final replay shared this Cloud host with integration checks. Earlier three-edit measurements were 40.133 s and 41.180 s. Repeated watch requests took 0.338 s and 0.422 s respectively. Host contention, cold imports and filesystem caches affect comparisons.

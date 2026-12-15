# Hosted verification baseline

On 15 December 2026 Codex read the Actions job logs for three successful pushes. OCI finished last all three times. At the same revision, `b48a460`, OCI validation alone took 323–344 seconds and browser validation took 380–382 seconds. Even eliminating all setup would leave both serial gates above four minutes.

## Runner time in seconds

| Run | Checkout | Host | Unit | Integration | Browser | Container | OCI | Earlier groups | Sum | Span |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| [49282091900](https://github.com/razmazlih/agents-system/actions/runs/49282091900) | `1d5206a` | 3.1 | 35.9 | 221.0 | 399.5 | 79.4 | 406.7 | 226.8 + 181.1 | 1553.5 | 407.4 |
| [49307095296](https://github.com/razmazlih/agents-system/actions/runs/49307095296) | `b48a460` | 3.2 | 24.9 | 224.0 | 409.2 | 83.6 | 509.1 | — | 1254.2 | 509.1 |
| [49530733177](https://github.com/razmazlih/agents-system/actions/runs/49530733177) | `b48a460` | 3.2 | 37.1 | 209.5 | 402.6 | 83.6 | 499.1 | — | 1235.1 | 499.4 |

For each completed job, subtract the first runner log timestamp from the last. Sum those durations before rounding. Span runs from the earliest line across jobs to the latest. This excludes unlogged overhead, explaining the difference from the reported 414 seconds for the first workflow. The connector omitted dispatch and job start timestamps. Queue delay, billed minutes, CPU time and peak memory remain unknown. Compare like-for-like scopes. The first run spent 407.9 additional runner seconds checking earlier revisions.

## Step breakdown in seconds

| Run | Browser Python | Node tests | CLI install | Browser validation | OCI Python | Rootless | Fixture build | Compose | OCI validation | Integration PDF + PG setup |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 49282091900 | 9.7 | 2.4 | 2.1 | 375.2 | 9.1 | 31.9 | 72.8 | 16.8 | 267.5 | 33.2 + 5.1 |
| 49307095296 | 10.8 | 3.5 | 2.2 | 381.6 | 9.3 | 27.7 | 123.1 | 21.6 | 322.6 | 34.5 + 4.9 |
| 49530733177 | 9.1 | 2.8 | 1.6 | 379.7 | 8.8 | 20.8 | 98.5 | 23.0 | 343.7 | 26.0 + 4.8 |

Measure from each runner `Run` group header to the next header, or to the tier's `VERIFIED` line for validation. Python covers `scripts/setup` through the start of `pip check`. Fixture build includes the engine information check. Browser uses hosted Chrome. All three jobs reported 25 Node tests. Shadow observed 531 unit and 1254 integration cases on the first revision and 544 and 1259 on each subsequent run. All three predictions selected the full offline inventory. Zero misses on these passing runs provide no estimate of detection power against failures. No first failure occurred. The logs omit individual browser and OCI test timings and counts.

## Reuse decision

Each OCI log showed one BuildKit `CACHED` step for the digest-pinned Python base during the subsequent Compose build. That gives three within-job base hits in three Compose builds. No cross-run cache restore was configured. Python and npm download hit rates are unknown. Even a free CLI install saves at most 2.2 seconds here. Preserve fresh locked installs and runtime identification.

The expensive fixture reads live signed Debian package indexes, installs security upgrades and enforces patch floors. The Dockerfile hash alone cannot identify current packages. Before sharing any layers, require a trusted producer, authenticated content, platform and toolchain identity, pinned base digest, all referenced build inputs and locks, security policy and current repository metadata. Refresh security-sensitive layers and recheck floors on any change or unknown freshness. Keep disposable databases, workspaces, browser profiles and validation results outside dependency caches.

# Full validation on bounded workers

Codex authored and exercised this candidate in Cloud from `062cbf5304c0d273a90e91180e34024e15299994`. The original local checkout was `b48a460`. PR #52 was open on a separate math branch. After the paired measurements, the branch fast-forwarded to the math merge `8e66d05` before applying the candidate. Changed integration modules automatically lose their old estimates. These checks use scripted providers, disposable data and real local transports. Release approval and independent review remain open.

### Hosted baseline

GitHub Actions on 2026-12-15, seconds from workflow creation to completion and job start to finish. Parentheses give the validation step alone. Runner seconds sum job times, including earlier push revisions where applicable, before billing rounding.

| Run | Wall | Browser | OCI | Integration | Container | Unit | Host | Runner seconds |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| [PR #52](https://github.com/razmazlih/agents-system/actions/runs/49571510585) | 420 | 416 (401) | 342 (204) | 287 (249) | 87 (72) | 44 (20) | 5 | 1181 |
| [main b36ad442](https://github.com/razmazlih/agents-system/actions/runs/49572492353) | 432 | 409 (394) | 427 (263) | 254 (222) | 88 (71) | 26 (16) | 8 | 1771 |
| [PR #52 after merge from main](https://github.com/razmazlih/agents-system/actions/runs/49573460429) | 418 | 414 (382) | 338 (203) | 253 (219) | 89 (66) | 39 (25) | 6 | 1139 |

The push includes two earlier revision jobs of 269 and 290 seconds. OCI rootless preparation took 41/20/40 seconds and fixture build plus Compose restart 73/122/72 seconds respectively. Integration PDF and PostgreSQL preparation together took 20/17/17 seconds. The latest PR spent 11 seconds installing Python dependencies and 3 installing Playwright in Browser. Even instantaneous browser execution would leave a 338-second OCI job on that run.

The last PR's verification logs recorded zero reused cases. Browser spent 6.73 seconds on setup and 374.17 on 22 scenarios. Integration recorded 200.46 seconds for 1,273 cases. OCI forecast 16 and 15 seconds for two workers covering 31 cases and observed 196.12 and 74.02. Browser, Integration and OCI reported 60.78/159.69/30.37 child CPU seconds and 218992/709984/102396 KiB child max RSS. These counters exclude external daemons and do not measure aggregate memory. The artifact storage redirect was unavailable. The committed timing samples are separate historical data, led by console.js (30.42 seconds) and WebOCITests.test_create_repair_and_continue (69.45 seconds).

The [starting main revision 062cbf53](https://github.com/razmazlih/agents-system/actions/runs/49576420635/job/152655616179) failed Browser after 118 seconds with invalid verification evidence. The log did not identify a specific assertion. Excluded from successful timing comparisons.

## Execution and isolation

The hosted matrix, earlier revision loop, signed Mac policy, shadow prediction, developer impact selector and release gates retain their existing responsibilities. Separate shards would repeat setup (17 seconds just for Integration system packages on the last PR), queue separately and require another result collector. The existing job instead runs at most two children. Affinity, CPU quotas and remaining memory through visible cgroup v2 ancestors must allow two CPUs and 5 GiB. Unknown capacity selects one worker. Use [the normal receipt commands](../../TESTING.md) with fresh output names. Set `RELAY_VERIFICATION_SERIAL=1` before starting any gate for the serial control. A later control has its own exit and evidence. There is no automatic retry.

- Integration discovery groups all methods by Python module, retaining fixture order. Each child rediscovers its assigned IDs with a separate home, temporary directory and process environment. Only the worker owning `tests.test_shared_postgres` gets the loopback database pair created by the existing wrapper. The other modules use fixture-local state. A new database consumer must explicitly declare its isolation needs. A missing database pair keeps execution serial and the existing skip rejection still applies. The combined `test_offline all` compatibility command stays serial.
- OCI uses the same process supervisor. Only the existing independent preview methods can split across workers. BuildKit already overlaps the lifecycle check. Keep the signed package refresh, pinned image, rootless engine, delegated controllers and restart checks. A static Dockerfile digest cannot establish freshness of security updates. No new cross-job cache, shared credentials or persisted runner workspace. See [cache analysis](verification-baseline.md).
- `scripts/regression/verification.py` records the planned worker count before execution. The supervisor checks exit status, unique keys, exact per-worker membership, finite timings and disjoint results. Shadow receives the merged records. The outer receipt independently checks identity, inventory, worker count, unittest total and unchanged inputs. Incomplete results cannot earn a pass. A private output file is a consistency check within a trusted runner account. It cannot defend against arbitrary malicious code running as that user.

## Scheduling cost

The existing scheduler uses observed method durations, setup cost and nonpass priority. Cold runners can use reviewed timing hints for 30 days. For Integration, multiply each module mean by the actual discovered method count. For OCI, use individual method samples. Changes to one module drop only its estimates. Shared input changes invalidate the tier's seed. Local history and hints influence order and balance only. The OCI replay using the same 31 historical durations changes the longest predicted worker from 237.35 to 162.56 seconds, with 162.55 on the other worker. Real OCI contention and build time require hosted measurement.

A synthetic cold replay duplicated the 108 discovered Integration modules and their method IDs with unique suffixes. Median of five planner calls on four Cloud CPUs was 0.34 ms for 1,270 cases, 1.69 ms for 6,350 and 8.02 ms for 12,700. Every module appeared once. These measure scheduling alone. Real elapsed time remains bounded below by the longest indivisible group and half the total work on two workers. Inspect the longest entries in `verification.cases` and measured versus predicted worker seconds before splitting any fixture.

## Browser investigation

In a disposable Chromium 156.0.8078.79 / Playwright CLI 0.1.25 chat-shell probe, issue one authenticated GET from the old page for the same saved run just before navigation. Compare its response correlation ID with the one captured by the test, retaining only an equality flag. On 062cbf5 the old listener captured the stale ID (negative control failed at 29.227 s). Arming it after navigation, before login, rejected the stale ID and passed all shell assertions (34.773 s). This proves a race is possible, without identifying the exact cause of every historical failure. The initial adaptive prelude on Cloud failed at saved_failure (61.373 s) before this change.

The receipt command now selects `--flow adaptive`. Appearance, chat shell, history, plan, Markdown and streaming use the original shared prelude before fan-out. This retains browser restarts and keeps held streams and native selection out of concurrent Chrome sessions within the gate. The selection probe measures both visible rectangles in the same frame. The remaining groups own separate directories, sockets, servers, session names, databases and ledgers. The prelude and console explicitly forbid unexpected transport calls that the former shared integrations ledger would have caught. Research and routing, application and its follow-up, and dynamic evaluation and laboratory stay paired. Every callback and teardown must complete. One-worker plans use the original `all` path. The separate `scheduled` experiment stays opt-in.

## Cloud measurements

Four CPU quota, 16 GiB cgroup limit, Python 3.12.14, PostgreSQL 17.12 with SCRAM. The serial and candidate copies overlapped on this host with browser and offline checks, so contention varied. Raw timings include independent discovery and receipt generation for the offline gates. Browser comparisons use direct runner wall time. CI also charges dependency installation, host checks, queue and setup. Child CPU and maximum RSS for waited children exclude external daemons. No inference, production traffic or Mac work was used.

The first serial Integration run on main reported an error in `AdaptiveChatTests.test_auto_medium_exhausts_repeated_repairs_without_delivery_or_resume` at 118.17 seconds and finished in 307.32 seconds. The sanitized receipt cannot establish the cause. This remains a failure. The cold two-worker run completed in 188.49 seconds with 192.74 child CPU seconds, 551968 KiB max RSS and 1.80 seconds of worker setup. It verified the same 1,270 IDs with zero reuse. The reviewed seed uses averages from the 107 complete passing baseline modules only. No outcome is imported.

| Passing Cloud run | Wall s | Child CPU s | Child max RSS KiB | Distribution |
|---|---:|---:|---:|---|
| Browser shared | 556.17 | 107.23 | unavailable | 22 callbacks |
| Browser adaptive | 394.21 | 106.14 | unavailable | 6 shared then 9 + 7 concurrent |
| Integration serial control | 310.88 | 193.62 | 706752 | 1,270 |
| Integration cold | 188.49 | 192.74 | 551968 | 635 + 635 |
| Integration seeded | 190.42 | 202.43 | 462692 | 642 + 628 |

Browser saved 29.1% wall time on identical successful IDs. The sequential prelude took 133.86 and 164.12 seconds respectively. The remaining 419.50 seconds became two concurrent lanes of 228.79 and 206.11 seconds. Aggregate callback time increased 8.3%. Browser CPU comes from shell user and system time and omits detached Chrome processes. The adaptive comparison predates an additional positive-size assertion on both rectangles. The initial failure remains recorded above.

Against the successful serial control on the same starting tree, seeded Integration reduced elapsed time by 38.8% and increased child CPU by 4.6%. Seeded worker setup was 1.45 seconds. Measured method times were 162.62 and 162.99 seconds. The seed improved balance relative to 138.64 and 160.25 cold. Total wall time differed by only 1% between the parallel runs. No independent speedup is attributed to the seed. Both receipts report inventory digest `926de9ca635b763fa3c750db7eef1ca213bf5bc649e89f212c292dcf148b04a1` and 0 missed failures in shadow mode.

Cloud Docker reported no cgroup driver. Use the hosted push and proposed merge checks for enforcing OCI and Compose evidence. The sum of individual improvements cannot establish end-to-end savings. Compare the last completed job, total runner seconds and any earlier revision work independently. The next bottlenecks are the browser prelude and variable rootless setup and build time.

## Continuous timing updates

The three parallel gates learn automatically from their own completed GitHub Actions runs. No maintenance commit, model, new repository permission or scheduled task is required.

1. A successful, clean, freshly executed push tier on `razmazlih/agents-system` main can publish after receipt retention. The supervisor verifies the live receipt's SHA, tree, inventory, status, per-case outcomes and zero reuse. Other branches, pull requests, manual runs, earlier revisions, unsuccessful tiers and Mac reuse cannot publish through this path. Each eligible tier is independent of unrelated jobs.
2. `scripts/regression/hosted_timings.py` hashes IDs with their source fingerprints. OCI and Browser learn individual durations. Integration stores one mean per indivisible module and multiplies by current membership at planning time. Each compatible refresh averages the prior estimate and the latest observation equally. First observations take full weight. Deleted groups disappear. New or changed modules receive the existing fallback until measured.
3. GitHub stores one JSON file per tier with an immutable key per run and attempt. The newest matching cache visible to the ref wins. An isolated job restores archives with empty permissions and no checkout. Only bounded printable strings pass to the ordinary runner as data. Treat even branch-local caches as untrusted. The parser rejects duplicates, unexpected schemas, invalid numbers, incompatible runtime, locks or fixture inputs and observations outside the 30-day window. The 110,000-byte limit per tier keeps job outputs within runner limits. Concurrent pushes may publish in completion order. Cache eviction, outages and over-limit data can reduce forecast quality.
4. The scheduling order of precedence is Git-local observations, matching hosted estimates, reviewed seeds, then the existing median or cold default. Worker limits, exclusive groups, shadow policy, discovery and independent receipt reconciliation still apply. No cached data can supply a test result. A cache miss or failed reader leaves the validation jobs enabled.

Check `verification.learned_cases` in each sanitized receipt alongside worker forecast and observed seconds. A first run normally reports zero. A later compatible run can learn once the default branch has published. `verification.reused` must remain zero for fresh full execution. Use `RELAY_VERIFICATION_SERIAL=1` for the original serial control. Omitting `RELAY_HOSTED_TIMINGS` disables both the hosted reader and publisher in the receipt command.

### Quote selection during transcript refresh

[PR #57's first run](https://github.com/razmazlih/agents-system/actions/runs/49594422502) failed in the original quote selection checkpoint. The receipt does not isolate the exact assertion. A disposable Chromium probe held the terminal transcript refresh until after measuring the highlighted word. Releasing the response moved the word from y=303.44 to y=252.44 before the native drag. The fixture now marks the opening read and waits for the real title to be rendered by the refresh before starting selection. The original gesture, focus, geometry and excerpt checks remain mandatory. Separate drag and excerpt checkpoints narrow future diagnostics without logging selected text.

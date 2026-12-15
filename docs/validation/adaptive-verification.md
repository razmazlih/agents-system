# Adaptive verification · 15 December 2026

Codex started with a clean Cloud checkout of `1d5206a` and fetched `main` at `b48a460fb0ebb2d43f807c1fe49ad40010740a32`. GitHub listed only main and no open PR. The routing changes in the last commit are outside this patch. Codex authored and exercised the checks. Mock generation and scripted transports do not establish model quality or autonomous delivery.

[Hosted baseline and cache decision](verification-baseline.md) · [Development selection](adaptive-regression-engine.md) · [Delivery policy](adaptive-delivery.md)

## Execution path

1. Existing discovery and most-specific lane rules own membership. A new unittest module defaults to integration. Browser reconciles the on-disk scenario set with the ordered fixture groups and refuses an unmapped file. Two invocations of application.js have distinct identities. The separately installed model flow and the JS helper stay outside the mock browser gate.
2. `scripts/regression/schedule.py` estimates group duration from observations no older than 30 days. Unknown cases take the median or one second without samples. The planner sorts by decreasing duration, assigns each group to the lightest worker and tries one gap-reducing swap for a pair of workers. It compares the longest load plus incremental setup and queue cost to serial. Workers inside one job add no runner queue. Ties favor fewer workers. Prior nonpasses and uncertain groups move earlier within their assigned worker. Module order can change, fixture order stays fixed.
3. `verification.py` bounds concurrency using CPU affinity, cgroup v2 quota and available memory. Unknown limits, fewer than two CPUs or less than 5 GiB available imply serial execution. The ordinary offline lanes remain serial within each job, including disposable PostgreSQL. The development selector still expands a failed subset without retrying completed tests.
4. `tests/browser/run.py` uses at most two workers. Each group owns a separate directory, socket, server, browser session and ledger. Chat history, plan and Markdown stay together. Research and routing, the application sequence, and dynamic evaluation and laboratory retain their respective state. Setup covers runtime checks. Browser case durations include server startup, postconditions and teardown.
5. `scripts/prepare_oci_checks` overlaps fixture construction and Compose lifecycle on the same rootless daemon. Both exit codes and a full immutable image ID are mandatory. `oci.py` rediscovers OCI cases in isolated worker processes under the gate deadline, each with a distinct TMPDIR. Independent preview methods can split. Other modules remain indivisible. Setup records maximum worker startup and discovery time. The parent checks IDs and exit codes before merging. No worker can request a new deadline or retry.
6. `validation_evidence.py` independently obtains the inventory, creates a private report destination and checks exact membership and summary counts. A missing worker, duplicate ID, changed input, invalid result, skip, timeout or nonzero exit prevents success. Reports bind the runtime inputs, effective checkout, SHA, tier and OCI image. Only rediscovered IDs and bounded structured measurements are published. A run that dies before reporting has no complete receipt. The hosted status remains authoritative.

## Learning and limitations

On a fresh checkout the reviewed `scripts/regression/browser-times.json` supplies timing hints only. A change under `tests/browser/` or expiration after 30 days disables this seed. Local measurements take priority. The seed contains the 22 measured callback durations of the two-worker pilot, rounded to hundredths. It excludes some inter-scenario setup and cleanup. Replaying those durations gave 192.54 and 202.68 seconds for the cold bins versus 197.09 and 198.13 seconds after learning. This replay estimates balance only. It does not measure a new browser run.

The existing Git-local SQLite store accumulates counts, nonpasses and seconds. Planning consumes these values and worker setup on subsequent invocations. A mixture of passes and failures warrants investigation for flakiness. Changing environments, code or load may make estimates inaccurate. A fresh machine cannot assume another machine's local history. No dependency cache or test receipt supplies a hosted pass. A diagnostic overlap index compares completed work for 30 days by effective tree, runtime, environment and inventory and distinguishes same SHA and equal tree on another SHA. It observes only receipts measured against that store. The push job, earlier commits and PR merge checks retain separate requirements. Signed Mac v2 eligibility is unchanged.

Inspect `verification.workers` for observed method seconds versus estimates. The absolute error excludes worker setup. Child CPU includes waited descendants and excludes Docker daemon CPU. Maximum RSS is the process-wide high-water mark for waited children, not aggregate memory. First nonpass measures elapsed time from planning completion to the first recorded unittest nonpass. Empty values indicate unavailable data or no such failure. Shadow savings sum excluded passing method time, excluding setup and fixtures. Review missed failures before considering any policy changes.

## Reproduction and rollback

Run the commands in [TESTING](../../TESTING.md). Use fresh receipt filenames. Set `RELAY_VERIFICATION_SERIAL=1` on a validation command to force one worker and discovery order. To restore the previous workflow, browser fixture lifetime and runner completely, revert this feature on a review branch and rerun every gate. Preserve observations for diagnosis. Never replace a failed run with a retry.

The deterministic simulation in `tests/test_verification_schedule.py` scales a 100-case inventory to 1,000 and 10,000, using four hypothetical workers. Median planning times across five local samples were 0.33, 2.67 and 37.56 ms respectively. Worker loads differed by at most one simulated second. Two writes to a temporary History reduced the projected makespan of the five-case fixture from 11 to 9 seconds. These are planner measurements and synthetic loads.

## Cloud experiments

The original full browser harness and a functional pilot shared a four-CPU, 16 GiB Linux environment. The pilot used alternating bins and completed all 22 callback identities in about 349 seconds from first runtime log. It used real Chromium 156.0.8078.79, Playwright CLI 0.1.25, disposable SQLite and scripted providers. It exercised the application restart, export and migration. Its temporary harness ran before the receipt reconciliation was connected, so it supplies timings only.

Three paired controls invoked `tests/browser/run.py --flow development` and `--flow skills` in separate processes, serially and concurrently, alternating which strategy ran first. Each process needed a successful exit and the success marker. Other Cloud tests were active. These 12 launches measure limited parallelism on a fixed subset, not full CI.

| Pair | Serial wall s | Two workers wall s | Serial child CPU s | Two workers child CPU s |
| --- | ---: | ---: | ---: | ---: |
| 1 | 37.246 | 20.628 | 10.459 | 9.960 |
| 2 | 56.617 | 25.509 | 14.424 | 11.510 |
| 3 | 52.899 | 29.229 | 14.787 | 12.723 |

Median wall time fell from 52.899 to 25.509 seconds. Child CPU excludes detached browser processes. The maximum child RSS observed was 106,148 KiB. These readings cannot establish total machine cost. In two local unit runs under changing load the same 569-case inventory took 15.664 and 25.650 method seconds. The forecast changed from 569 seconds (cold default) to 15.664 seconds, reducing absolute error from 553.336 to 9.986 seconds. Both shadow predictions selected every test and missed no failures. Two subsequent controls cover timing-seed invalidation and pair balancing.

A second planner-only scale check used the approximate size of the full offline suite. Single runs for 1,831, 18,310 and 183,100 synthetic groups took 6.32, 135.35 and 2,253.8 ms. This bypassed discovery, database and report size limits. Large inventories still need empirical end-to-end capacity tests.

## Precommit findings

The first combined offline run failed five controls. The collector expected a different field name and the miniature hook repository lacked the new modules. The fixes aligned the collector with its producer and supplied the real scheduler to the fixture, including Python cache exclusions. All eight hook and signature controls then passed. Cloud verified 571 unit cases, 1,259 integration cases with PostgreSQL 17.12 and 25 Node tests. The unit count includes the final two scheduling controls added after integration began.

The original serial browser baseline completed in 574.076 seconds on the loaded Cloud machine. A separate integrated pilot **failed** after 273.738 seconds at the saved failure checkpoint of chat-shell.js. The gate rejected incomplete records. That failed experiment predates the pair swap and remains a failure. The sanitized checkpoint does not establish a cause. No assertion, timeout or skip was relaxed. Review subsequent candidate and merge checks separately. Cloud rootless Docker reports no cgroup driver, so enforcing OCI requires the hosted gate. No native Mac or inference run was attempted.

# React/Vite validation, 13 December 2026

Codex authored the changes and fixtures on `codex/react-vite-engine` from upstream `1d65fd094b0d3100d8b408af458aa32e536f94f0`. Checks ran on the Cloud working tree before the feature commit. The public scenarios and assertions were also authored by Codex. A scripted local transport supplied all model decisions. These results establish no independent model score.

## Evidence

The [Auto scenario](../../tests/test_web_builds.py) uses authenticated HTTP, a disposable project, the Unix broker, the ordinary action and repair journals, retained revisions and loopback delivery. It stages a voting application split between a stateful component, a vote button, an entry module and CSS. A string in a numeric state declaration must fail. After a patch it checks two consecutive score changes. A follow-up searches, reads and edits the same source, adds reset and must pass the original checks before the new ones. The read-only request rebuilds the same digest without another publication.

- **Offline tests** use fake compiler and browser responses. They also exercise administrator-approved import, preservation of the workspace, stale pins, changed rebuild bytes, failed and omitted replay, changed integrity or registry, unreviewed packages, scripts, configuration and output choices. The denial tests check that no tool runs or ticket is issued where applicable.
- **Controlled runtime** used the same Auto requests with a temporary test adapter limited to the three fixed source variants. It invoked the real driver and Chromium code in a disposable rootless Docker fixture on Linux x86-64. The final fixture used a single network-disabled container, read-only image, unprivileged UID 65532, dropped capabilities, tmpfs and a clean workspace between commands. It did not exercise Relay's container orchestration or establish per-job resource enforcement. No such adapter is shipped in Relay.
- **Observed output** used image `sha256:492bc9c051b6fb4aa726a3b2cb7f8eb08153d2308e377e938efb03e4612e234f`, TypeScript 5.9.3 and Vite 6.4.6. The compiler reported TS2345. The corrected bundle was 143,058 bytes of JS and the continuation 143,122 bytes. Both had 309-byte HTML and 32-byte CSS. Browser actions and responsive checks passed at 390 and 1280 pixels. Playwright independently opened each issued preview, voted three times and verified reset on the second version. Download checks compared source bytes, ordered file fingerprints and ZIP hashes. The second build repeated with the same digest on read-only retest.
- **Failed attempts** exposed an image permission issue reading the public lock as the job UID. The image now grants read access to the toolchain and tests it as that UID. A first external harness created the screenshot directory twice and timed out during retries. The corrected fixture leaves that directory to the driver. The original assertions and production isolation checks stayed in place.
- **Cloud OCI limitation**. The managed Docker daemon reported unavailable memory and swap limits. Broker preflight refused execution. The mandatory OCI lane includes `tests.test_web_builds.WebOCITests` and requires a host with enforcing resource controllers. No real model ran.

## Hosted follow-up

GitHub Actions [verified the OCI lane](https://github.com/razmazlih/agents-system/actions/runs/49101597648/job/151043732693) on `ac303dfde23020d2c6c430e90078a6a15435a88d` with rootless Docker, cgroup v2, a pinned execution build and Compose lifecycle checks. The scripted Auto test now exercised the production broker and isolated compiler and browser. Real-model autonomy remains a separate check.

The original [PR run](https://github.com/razmazlih/agents-system/actions/runs/49103456702) exhausted the 300-second suite deadline twice. No individual failure could be identified from the timeout receipt. Commit `6284240` allows 450 seconds for the complete serial suite including the new multi-turn build. All individual deadlines and isolation limits remain in force. Both the [push](https://github.com/razmazlih/agents-system/actions/runs/49105123254) and [PR](https://github.com/razmazlih/agents-system/actions/runs/49105127166) passed the full gate.

## Cloud regression results

The final offline gates passed 475 unit and 1,179 integration tests, with zero skips and disposable PostgreSQL 17. Two local launcher tests failed in the first integration run while other gates were active. Both passed in isolation and in the full repeat without changing the assertions. The cause of the initial failures remains unconfirmed.

The Node suite passed 23 tests. The browser gate passed with Chromium 156.0.8078.79 and Playwright CLI 0.1.25 using simulated models. The separate container persistence and restore gate passed with Docker 29.9.2 and Compose 2.40.3. The OCI gate reported `required_oci_isolation_or_cgroups_unavailable`.

## Reproduce and qualify

Use the exact feature commit from the handoff in a clean checkout. Record `git rev-parse HEAD`. Provision the image from this checkout and use its local ID. For Linux with rootless Docker and delegated cgroup v2 controllers, run the normal CI command with a fresh output path.

```sh
docker build --target execution --iidfile /tmp/relay-react-image -f infrastructure/Execution.Dockerfile .
.venv/bin/python -m scripts.validation_evidence oci --image "$(cat /tmp/relay-react-image)" --output /tmp/relay-react-oci.json
```

For the focused scripted test on Docker Desktop, use the actual local Docker Unix socket.

```sh
RELAY_TEST_PRIVATE_SERVICE_IMAGE="$(cat /tmp/relay-react-image)" \
RELAY_TEST_PRIVATE_SERVICE_SOCKET="$HOME/.docker/run/docker.sock" \
.venv/bin/python -m unittest tests.test_web_builds.WebOCITests
```

For the minimum live-model check, follow [broker and local startup](../ENGINEERING.md) with this image ID, a fresh state directory and the installed local model. Keep routing automatic and external inference disabled. Record hardware, model identity, depth, calls and any repair attempts.

1. In a new Auto chat, request a React/Vite TypeScript reading list with separate components, an add field and a filter. Enter two distinct titles and confirm filtering changes the visible list. Inspect the ZIP for TSX, the full lock and the compiled files. Compare its SHA-256 with the delivery receipt.
2. In that chat request a clear-filter control. Confirm it restores both titles, then add a third title and filter again. Check the parent revision and the previous behavior receipt. Ask to run tests without changing anything and compare the returned fingerprint.
3. Count a missing receipt, broken preview or lost previous behavior as a failure. Record recovery separately only if an actual failed check is followed by a successful model-authored correction. The scripted TS2345 case cannot establish autonomous recovery.

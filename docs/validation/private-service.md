# Verified private API services

A Python or Node backend with a passing isolated browser check can be delivered as a live private API. The broker starts a new OCI session from the same source and build bytes, pinned image, and approved Python wheel bundle. The backend starts under its own unprivileged UID and must answer a fresh startup check before the link is returned.

```mermaid
flowchart LR
    V["Verified source, image and dependencies"] --> O["Networkless OCI service"]
    O --> L["Bearer link bound to Mac loopback"]
    O --> S["Graceful SQLite checkpoint"]
    S --> R["Reopen the same project revision"]
    R --> V
```

The bearer URL opens the original checked route. API clients may request another path under the same bearer prefix with GET or a bounded UTF-8 JSON POST. Candidate HTML is served as inert text. Static project previews still use their existing sandboxed browser path.

The host broker forwards the method, local path, and validated body to its fixed in-container loopback endpoint. It discards candidate headers, cookies, and redirects. The OCI engine has no published ports, network egress, Docker socket or host mounts inside the workload. The broker allows two private service sessions per runtime, each with a 15-minute lease, cgroup limits, 16 KiB request and 32 KiB response caps, a short request deadline and an independent container watchdog. The application may write to its own disposable scratch copy. The retained source and ZIP still identify the verified boot bytes.

A dynamic verification plan can include up to six `api_checks`. The trusted controller makes a single pass after the viewport assertions, using only GET and JSON POST to the fixed service inside the testing container. It requires the declared status and exact JSON value. Requests, expected bodies and observed bodies stay out of the check results. A failing check stops the sequence and prevents a delivery ticket. Each candidate starts in fresh test scratch state.

## SQLite state

A generated backend can use the path supplied in `RELAY_SERVICE_STATE`, with a local filename fallback in ordinary development. Browser checks use fresh scratch state. During a graceful service close or lease expiry, the broker can preserve a supported SQLite database up to 1 MiB from that fixed filename. SQLite parses and copies committed data inside the sandbox, including committed write-ahead log pages. The broker holds an exclusive revision lease, checksums the resulting bytes and commits them atomically in its private retained-revision store.

A reopened session restores the state for the same project, conversation and revision. A different revision starts with new state. The state checkpoint does not contain other filesystem changes. A hard process or host failure before checkpoint completion can lose newer writes. An oversized, unavailable or invalid database preserves the last committed checkpoint if one exists.

## Observed checks · 2026-12-09

The arm64 Mac used Docker Desktop's Linux guest and the existing image `sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b`. Both a Python and a Node fixture passed real isolated Chromium and then answered HTTP requests through the native broker's loopback gateway. The Python fixture retained a synthetic SQLite write while the service was active and restored it after a graceful close and reopen. The reopened ZIP and source revision matched, and the prior link was revoked. A wrong-origin write and an invalid token were denied. The combined run passed 43 tests and left no `relay-service-` containers. The fixtures were authored for the evaluator, so this evidence covers runtime behavior and isolation on the stated image.

The subsequent API contract test verified GET, POST, GET against SQLite, rejected a wrong final count without a delivery ticket, and confirmed that the newly delivered service started with zero records.

```sh
RELAY_TEST_PRIVATE_SERVICE_IMAGE=sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b \
  .venv/bin/python -m unittest -v tests.test_private_service tests.test_execution_sandbox \
  tests.test_engineering_revisions tests.test_execution_delivery tests.test_development_sandbox
```

The opt-in test uses temporary storage and synthetic service data. A separate normal-chat run with installed-model authorship is required to measure how reliably Auto produces a compatible backend.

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

When the verified browser plan includes UI checks and the restarted entry responds with HTML, the bearer landing page opens the running app in a sandboxed iframe. Each publication uses a different loopback hostname. The frame can load its own assets, send same-origin JSON requests and submit URL-encoded forms. A form redirect must be a 303 to a local path on that hostname. The trusted shell restricts the frame to its assigned hostname. The bridge discards candidate cookies and response headers. Requests to API paths through the bearer prefix retain the private API policy.

Dynamic browser verification runs each viewport against a fresh backend so writes in one viewport do not affect another. A viewport uses the same backend throughout its full action sequence, including reload checks. API checks and any restart proof use a separate, clean backend.

If both runtime slots are in use, Relay still delivers verified files and a preview link marked **Waiting for a preview slot**. Open the link to wait for capacity. The page retries every five seconds until the verified service starts on that same link or the link expires. Pending links are valid for up to 30 minutes, and the running service has up to 15 minutes within that window. API clients receive HTTP 503 with `Retry-After: 5` while waiting. Relay keeps existing sessions running.

The host broker forwards the method, local path, and validated body to its fixed in-container loopback endpoint. It discards candidate headers, cookies, and redirects. The OCI engine has no published ports, network egress, Docker socket or host mounts inside the workload. The broker allows two private service sessions per runtime, each with a 15-minute lease, cgroup limits, 16 KiB request and 32 KiB response caps, a short request deadline and an independent container watchdog. The application may write to its own disposable scratch copy. The retained source and ZIP still identify the verified boot bytes.

A dynamic verification plan can include up to six `api_checks`. The trusted controller makes a single pass after the viewport assertions, using only GET and JSON POST to the fixed service inside the testing container. It requires the declared status and exact JSON value. Requests, expected bodies and observed bodies stay out of the check results. A failing check stops the sequence and prevents a delivery ticket. Each candidate starts in fresh test scratch state.

## SQLite state

A generated backend can open `RELAY_SERVICE_STATE` directly as an absolute SQLite filename. It may initially be absent. The application may use a local filename when the environment variable is unset. SQLite parses and copies committed data inside the sandbox, including committed write-ahead log pages. The broker holds an exclusive revision lease, checksums the bounded database (up to 1 MiB) and commits it atomically in its private retained-revision store.

With restart persistence required, the verification plan must cover a changed record or count using a successful GET, POST and GET sequence. After the browser and JSON checks, the broker reads the fixed file and starts a fresh isolated backend from the same source and a copy of that database. It repeats only the final GET. The proof comes from the host-controlled sandbox workflow. A missing or unrelated SQLite file fails verification and prevents a delivery ticket. Verification data stays in the test containers.

For a verified durable service, the broker saves a valid checkpoint before acknowledging a successful POST. A failed response that changed SQLite state, or an uncertain POST, revokes the lease and discards unacknowledged state. Relay sends no automatic retry. An authenticated reopen creates a fresh lease if needed and restores the last checkpoint for the same project, conversation and revision. An HTTP response lost after the checkpoint may describe a write that survived. Clients should inspect the restored state before retrying. Services without this contract retain best-effort checkpointing on graceful close.

A different source revision starts with new state. Only the designated SQLite database participates in recovery.

## Observed checks · 2026-12-09

The arm64 Mac used Docker Desktop's Linux guest and the existing image `sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b`. Both a Python and a Node fixture passed real isolated Chromium and then answered HTTP requests through the native broker's loopback gateway. The Python fixture retained a synthetic SQLite write while the service was active and restored it after a graceful close and reopen. The reopened ZIP and source revision matched, and the prior link was revoked. A wrong-origin write and an invalid token were denied. The combined run passed 43 tests and left no `relay-service-` containers. The fixtures were authored for the evaluator, so this evidence covers runtime behavior and isolation on the stated image.

The subsequent API contract test verified GET, POST, GET against SQLite, rejected a wrong final count without a delivery ticket, and confirmed that the newly delivered service started with zero records.

```sh
RELAY_TEST_PRIVATE_SERVICE_IMAGE=sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b \
  .venv/bin/python -m unittest -v tests.test_private_service tests.test_execution_sandbox \
  tests.test_engineering_revisions tests.test_execution_delivery tests.test_development_sandbox
```

The opt-in test uses temporary storage and synthetic service data. A separate normal-chat run with installed-model authorship is required to measure how reliably Auto produces a compatible backend.

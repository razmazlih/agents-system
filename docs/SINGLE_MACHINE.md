# Relay Single Machine

Relay runs on one Apple Silicon MacBook with native Ollama. The launcher requires macOS ARM64. Linux runs the full CI suite and enforcing OCI jobs. [Mac acceptance](MAC_ACCEPTANCE.md)
Python 3.12 with `venv`, a browser and at least one installed Ollama chat model
are required. The launcher reuses the running native Ollama service and attempts to open the installed Ollama application
if the default endpoint is unavailable. It does not download weights.

## Installation and daily use

From the repository root, run `./scripts/setup` once and then `./scripts/start`.
Open [Relay on loopback](http://127.0.0.1:8780/) to enter the local workbench
as an operator. Use **Settings → Sign in with a key** for a different role.
To require a key on startup, set `RELAY_LOCAL_REQUIRE_KEY=1` in the runtime's
private `.env` and restart. The automatic session is limited to the native
launcher's direct loopback origin. Require keys before forwarding the port.

| Operation | Command |
| --- | --- |
| Start in the foreground | `./scripts/start` |
| View scheduler, model and shared database status | `./scripts/start status` |
| Stop the active native workbench | `./scripts/start stop` |
| Stop and start again | `./scripts/start restart` |

The launcher prevents a second native server for the same state directory and
refuses to take an occupied port. Use a separate state directory and `--port`
for a disposable workbench. The service binds only to loopback.

On an existing checkout, use the same private `.env` and `DATA_DIR` to keep
conversations, projects, notes and options. Across checkouts, set
`RELAY_ENV_FILE=/absolute/path/to/existing/.env` before calling the launcher.
Relative paths in its `DATA_DIR` resolve next to that file. Native and Compose
installations use separate state. [Archive and restore](../BACKUP_AND_RECOVERY.md)

## Ollama and chat

Choose the depth in the composer. Relay discovers the chat models installed in
Ollama and selects a model per operation. **Settings → Local inference** shows
the inventory status, while each run shows its own model receipts. Existing
model preference files and `MODEL_LOCAL_NAME` have no effect on Ollama routing.

Startup and `status` distinguish a reachable Ollama service, available models,
and successful inference in this server process. The third
state is earned by a completed real provider response. Neither the inventory
nor an HTTP health check runs the model. Native inference uses the configured
loopback service and checks the model identity returned by Ollama. Knowledge and model output arrive
as data and cannot grant execution permissions.

Relay shares its resource admission across local calls. It bounds active and
queued jobs, caps context and output, and tracks disk and resident model memory.
Larger hosts can use the same runtime with reviewed context, hardware and
parallelism settings. The native provider and whole-run deadlines are separately
bounded. Set `MODEL_TIMEOUT_SECONDS` or `TASK_TIMEOUT_SECONDS` explicitly
when measuring an installation that requires different limits. Set
`MODEL_CONTEXT_TOKENS` when qualifying a larger context on a specific model.

Simple questions use Direct Chat when selected by the existing router. Focused
tasks use a specialist, while multi-step goals can use the existing bounded
agent workflows. Ordinary answers stream as they are generated. Workflows that
require review publish the final answer after verification. A canceled or failed
stream stays marked interrupted. Restart preserves completed messages and marks
unfinished runs as interrupted. The local execution broker remains available
when configured. [Broker setup](ENGINEERING.md)

## Existing shared database

To use an authorized PostgreSQL reader install the optional dependency with `./scripts/setup --with-postgres`. On platforms outside the pinned Linux binary wheels, including macOS, Psycopg also needs a locally available `libpq` client library. Reuse the existing private settings and database role. Leave the connection unset on installations that use only local memory.

| Private setting | Purpose |
| --- | --- |
| `DATABASE_URL` | Existing database URL with the reader credential |
| `RELAY_CLUSTER_EXPECTED_DB_HOST`, `RELAY_CLUSTER_EXPECTED_DB_NAME` | Existing pins for the allowed host and database |
| `RELAY_SHARED_KNOWLEDGE_PROJECTS` | Comma-separated allowlist of up to 16 shared project IDs |

The reader checks the supported schema and uses read-only transactions. Its role needs schema `USAGE` and `SELECT` on `relay_cluster.schema_version` and `relay_cluster.knowledge`. Keep the existing TLS and hostname verification. The `relay_cluster` name identifies the original storage schema. The workbench has no need for an owner credential or schema-management rights.

An explicit project-memory request can retrieve bounded, verified records from an authorized project. Their excerpts and versions may be kept in the local transcript. Ordinary chat runs when the shared database is unavailable. The status view distinguishes a missing credential, unavailable storage and usable access as supported by the configured reader. Workbench startup leaves shared schemas, pending historical tasks and earlier experiments in place. [Backup and restore](../BACKUP_AND_RECOVERY.md) · [Local learning](CONTINUOUS_LEARNING.md)

A separate optional allowlist, `RELAY_SHARED_LEARNING_PROJECTS`, enables administrator-only archival summaries under `GET /api/projects/{project}/learning/archive`. For a compatible historical schema (v6 through v10), the reader needs existing `SELECT` on the schema-version and experiment summary columns it reads. At most 30 recent records are returned. An archival summary supplies context only. Local study registration and runtime approval use their own evidence and never import earlier assignments. Keep the variable unset unless the project and existing reader have been authorized.

## Verify a release

Use `./scripts/start status` to inspect readiness without inference. For a two-turn recall diagnostic, start with a clean, committed checkout, running Ollama and an installed chat model. Follow [evaluator setup and the recall plan format](FRESH_EVALUATION.md#readiness-and-local-recall). Set `private` to the evaluator's absolute directory outside the checkout.

```sh
RELAY_VERIFY_PLAN="$private/recall.json" ./scripts/start verify
```

The launcher pins one model for two authenticated Direct turns in an isolated workbench. Keep the task ID and model attribution. A missing plan, unavailable engine or missing model leaves inference unverified. Each attempt needs new prompts and the same persistent evaluator ledger.

The historical Chrome comparison in `tests/browser/accept-local-chat.cjs` used the same published prompts for Relay and direct Ollama. Live execution now stops with `fresh_prompt_required`. The browser release gate stays open. It requires native startup, stop and restart on disposable data without the shared database, visible first fragment and completion times, model-call attribution and case-level grades at matching model and context settings. Keep the original same-input comparison separate from any fresh trial.

Check the configured database reader separately with `./scripts/start status`. The isolated recall diagnostic covers neither Chrome nor shared database access. [Offline tests](../TESTING.md)

## File map

| Responsibility | Entry point |
| --- | --- |
| Native lifecycle and startup diagnostics | [`scripts/local_runtime.py`](../scripts/local_runtime.py) |
| API, scheduler, cursor-based progress | [`backend/conversations.py`](../backend/conversations.py), [`backend/conversation_runs.py`](../backend/conversation_runs.py) |
| Routing, batching and verification | [`orchestration/adaptive.py`](../orchestration/adaptive.py) |
| Ollama transport, selection and host admission | [`models/providers.py`](../models/providers.py), [`models/gateway.py`](../models/gateway.py), [`models/resources.py`](../models/resources.py) |
| Private thread persistence and optional shared knowledge | [`memory/conversations.py`](../memory/conversations.py), [`backend/shared_knowledge.py`](../backend/shared_knowledge.py) |

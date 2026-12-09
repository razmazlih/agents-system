# Relay Next shared execution verification · 2026-12-09

The clean local and remote `codex/relay-next` branch started at `93f3ed3803f209a9644b9d5e1fae185ef5667ebe`. Remote main was `06cdb3a6a57f561db548b01e02c20265c13708e4`. The baseline container suite ran 1,205 tests with six PostgreSQL-dependent skips. Development used a separate local SQLite workspace, an existing Docker image and installed Ollama models.

## Runtime changes

- The shared action engine validates and checkpoints a proposed action before dispatch. It bounds decisions, provides correction feedback and detects repeated actions against the same candidate revision. Source generation can read staged or retained source, select the next authorized file, write it, and finish construction. The broker still owns sandbox verification and publication.
- Ollama tool calling submits a single proposal under application-defined closed schema. A structured action remains available when native tools lack support or return unusable proposals. The repository adapter uses native actions for exploration and the existing exact edit protocol after reading source or observing a failure.
- Managed application staging, shared note search, admitted research leads and reviewed automation traversal use the shared action engine. Research still enforces its reviewed destinations. Scheduled external effects retain the original effect journal. Consecutive research and software adapters in one approved chat remain a separate integration gate.
- Verified Python and Node backends can open a time-bounded loopback API in an isolated OCI service. The broker checks the revision, image and dependency bundle at startup. A graceful close can checkpoint one fixed SQLite database, up to 1 MiB, for that exact project, conversation and revision. Dynamic HTML is served as inert text on the private API gateway. A general dynamic frontend, migration across source revisions and crash-durable state remain open. [Service fixtures and threat model](private-service.md)
- Outcome collection picks up native routing receipts and malformed action signals. The existing learning policy and operator review retain admission authority. The new source allowlist accepts only literal `raise ValueError("…")` and bounded literal integer format specs. Other dynamic formatting and exception dispatch remain excluded.

## Model evidence and limitations

With the same `gemma4:12b` and 8192-token context, the two repository cases previously blocked by scope or format policy passed independent checks in a targeted run. A measured Gemma design probe reproduced invalid browser server values and object shape failures under healthy resource conditions. The design prompt now states exact allowed values and is shorter than the original. On the first build replay several cases reached the broker, but zero of five passed independent grading, including one candidate that completed with an incorrect source inventory.

An unchanged 20-task screen across the initial implementation checkpoints scored 5/5 intent, 0/5 build, 1/5 repair and 1/5 continuation. This was a diagnostic across checkpoints. It included one false success, in the build group. The evaluator kept its behavior tests and fixture inventory intact. Later changes enforce explicit closed inventories and switch the repository protocol according to the action. On a targeted replay, two repository regressions passed, two website tasks still failed before the broker, and there were zero false successes. The 18-of-20 threshold remains open.

## Software and browser evidence

Chrome 158 with fixture transport verified ordinary chat routing, authenticated research, citations, mobile behavior and restored research history. The private service tests ran real Python and Node through Chromium and Docker, including same-revision SQLite recovery in a new broker and OCI process. The service fixtures were evaluator-authored.

## Remaining release gates

- Run the full acceptance cohort on one frozen candidate and qualify general software, cross-domain work and a protected fresh cohort.
- Confirm improvements from dynamic delegation and learning at release thresholds before operator adoption.
- Compare with OpenHands under matching conditions. The local project directory contained no runnable checkout and no executable or installed container was found. The SDK architecture was used as a reference for action interfaces and workspace separation. [OpenHands SDK architecture](https://docs.openhands.dev/sdk/arch/overview)
- Verify an interactive dynamic frontend, service lifecycle across process loss and migration between source revisions. The shared production database remains outside disposable verification.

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

The prior [Relay Next evaluation](relay-next-local-2026-12-09.md) also found zero of five Gemma builds, with three of five repairs and three of five continuations in the context-fix replay. Its 20-task Qwen screen verified 7 of 20, including three builds, with 12 cases encountering resource admission limits. The current targeted improvements do not establish a system-wide delta against either screen.

In the local development workbench, the private SQLite API smoke used the ordinary Auto conversation entry point. Automatic selection chose `gemma4:12b`. Run `f33a260f2ea14f14822c00548b75d63f` failed at design after three calls. Two validation events identify non-integer browser viewport values. No authoring or broker stage ran, which separates this failure from the isolated backend runtime.

The same Auto conversation with manual model selection `qwen3.6:27b` (digest `sha256:fb512b7f3368cd3078cc3a0fcf6c31386f7db2c98e3d2b3a020f8a29b45974ec`) produced running source and passed its heading and responsive layout checks. Its first verification plan represented a JSON POST as an unrequested HTML form interaction. Those browser assertions failed and the run reached its deadline during repair. After adding bounded direct API checks, the unchanged request completed in four model calls and passed all three broker API checks. An independent client verified the issued URL with GET returning zero, POST returning the saved flag, and GET returning one. Run `cf45b26aa0184360bc3f55a07380f3ea`, source `8d33c10bc2d2dd0a5d8210eaa44fd8fe9347d319f3909d1a983b259b4c1cf956`. No thermal warning was recorded during this replay; one sample showed 19 GB of resident Qwen memory with an 8192-token context.

After graceful broker restart, the same source and archive reopened and the prior URL was revoked, but the counter returned zero. The generated code treated `RELAY_SERVICE_STATE` as a directory and wrote to the fallback working directory. This model-authored smoke verifies live API behavior and persistence within the running process. It fails the broker-restart state check. The authored OCI fixture exercised the fixed filename and restored its record.

## Software and browser evidence

The implementation snapshot passed 1,229 unit and integration tests in a network-disabled Linux container using disposable PostgreSQL. The macOS commit hook passed 350 unit tests against implementation revision `cccac4ee042e4fc79169d2d3a11a015e0b5b5e91`.

Chrome 158 with fixture transport verified ordinary chat routing, authenticated research, citations, mobile behavior and restored research history. The private service tests ran real Python and Node through Chromium and Docker, including same-revision SQLite recovery in a new broker and OCI process. The service fixtures were evaluator-authored.

The API contract revision discovered 1,230 offline tests, passed 1,224 and skipped the six disposable PostgreSQL cases in that container run. Those six cases passed separately against disposable PostgreSQL. An additional focused run passed 59 checks, including the two real OCI service tests with an incorrect API expectation denied before delivery.

## Delegation and learning screen

A bounded real-model experiment evaluated single-agent and multi-agent configurations with the same installed Gemma digest in two independently seeded synthetic reasoning cohorts. Both arms scored 0/6 on the original cohort and 0/6 on the fresh cohort. Errors, timeouts and capped rows dominated. Estimations and failed calls provide no basis for an efficiency claim. The paired comparison produced no gain, and no strategy was adopted. This is exploratory evidence and does not qualify a complete learning cycle against release thresholds.

## Remaining release gates

- Run the full acceptance cohort on one frozen candidate and qualify general software, cross-domain work and a protected fresh cohort.
- Confirm improvements from dynamic delegation and learning at release thresholds before operator adoption.
- Compare with OpenHands under matching conditions. The local project directory contained no runnable checkout and no executable or installed container was found. The SDK architecture was used as a reference for action interfaces and workspace separation. [OpenHands SDK architecture](https://docs.openhands.dev/sdk/arch/overview)
- Verify an interactive dynamic frontend, generated-code use of the broker-managed database filename, crash durability and migration between source revisions. The shared production database remains outside disposable verification.

## Local restart point

The development instance uses the disposable workbench at `http://127.0.0.1:18781` and separate broker state. The shared database and older development instance were untouched. The previous implementation and local test results remain available at `93f3ed3`. For a previous-version review, start that commit in a separate checkout and point it at independent test state.

# Execution-first software in Auto chat

## Starting point and reproduced behavior

Fetched `origin/main` and matched the clean Cloud checkout at `57a2297fdbb17aefc6263b2a54933dd3ed49fa1a`. Codex authored the implementation and synthetic fixtures. Relay executed those workflows. Separate browser and CLI assertions graded the delivered fixture artifacts.

In an isolated baseline checkout, authenticated Auto chat selected the intended execution route for 2 of 10 software requests. With the broker absent, the explicit website and unscoped repair returned an execution blocker. The other eight requests completed as text without a deliverable. All three discussion controls completed in chat. The baseline used Mock inference. The candidate comparison used scripted local classifier responses with the broker absent. All ten software requests selected the intended route and surfaced the blocker, while all three discussion controls stayed in chat. This comparison measures dispatch and failure handling. The baseline answers provide no measurement of code-only responses or of product quality.

The previous selector depended on leading verbs and a small set of recognizable deliverables. A generic app could enter the declarative CRUD engine even if it needed custom behavior. Unscoped repairs preferred the repository path even when a source artifact existed in the chat. Engineering expected browser verification for every build. The download cache had a short lifetime, and the next turn inspected managed project files instead of the tested source. Long model inputs could exhaust conservative UTF-8 context and token reservations before the request reached the provider.

## Behavior and boundaries

- Clear discussion and product requests use the fast path. Ambiguous software requests use one bounded, local-only structured decision with recent user turns and the current artifact kind. The admitted run includes the classifier's usage. A malformed decision cannot supply a path, approval, tool or command.
- Auto chooses the existing engineering, repository or managed-application controller. Source engineering uses bounded design, implementation, verification and delivery stages. It checks the runtime before generation. Model context reduction, per-file generation and bounded repair reuse observed failures. Managed and repository proposals remain subject to approval before adoption.
- Browser verification and supported Python or Node CLI verification run against candidate bytes. Check-only turns cannot publish a new revision. For a retained source revision, they use its saved checks and reject changed rebuilt bytes. If a follow-up selects different behavioral checks, its completion states that the earlier checks were outside the current run.
- The supervisor requires passing broker evidence and a matching delivery digest before completing a source build. The broker retains exact source, build outputs and check parameters in a private, bounded revision store. The chat can inspect files, renew links and continue from the pinned revision without overwriting manually managed source. Combined cold backup and restoration preserve the revision store. [Operator guide](../ENGINEERING.md) · [Trust boundary](../../SECURITY.md#engineering-execution-boundary)

## Verification

The clean source revision is `8ff40c74feac227b99a99393740927ffe5f19cbd`, tree `b6423bbf0e64102b0cd721f538f2795da0a2dc17`. The website and expense reports identify that commit and a clean worktree. Chromium was 156.0.8078.79 and Playwright CLI was 0.1.25. All data and credentials used for the checks were disposable.

| Gate | Observed outcome |
| --- | --- |
| Offline | 324 unit and 824 integration tests passed with zero skips using Python 3.12.14 and disposable PostgreSQL 17.12. The same counts passed on the separate clean commit checks. |
| Authenticated Auto API | Correct routes for 10/10 positive dispatch cases and 3/3 discussion controls. The cohort includes indirect requests, mixed Hebrew and English and a typo. Malformed intent with an extra approval field was rejected. |
| CLI delivery | Scripted generation with actual HTTP and Unix broker transport. Independent Python exercised the exact downloaded file organizer on a separately generated sample. A same-thread test-only turn verified the same digest and issued no new download. |
| Expense application | Two Hebrew HTTP turns with scripted local responses and Chromium. A wrong total failed; the corrected artifact passed. An independent grader ran 106 checks at 390 and 1280 px over the delivered ZIPs, including add, edit, delete, calculation, reload and search. It rejected an intentionally broken ZIP. The search candidate named the first revision as its parent and the original ZIP retained identical bytes. |
| Website delivery | Three authenticated Hebrew Chromium UI flows verified source access, anonymous denial, link renewal and mobile layout. Independent checks exercised the actual preview and extracted ZIP at 390 and 1280 px. The scripted runs also exercised truncated output and repair. |
| Browser regression | The full runner passed the chat and workspace scenarios, then stopped at repository rollback follow-up. The fix preserves explicitly selected current paths after rollback. The separate repository, development, managed application, skills, dynamic evaluation and laboratory flows passed. |
| Compose | Docker 29.9.2 and Compose 2.40.3 validated resource configuration and retained an authenticated Mock task digest across replacement and fresh-volume restore. |
| Enforcing OCI | The execution image built successfully. The Cloud rootless engine lacked delegated cgroup limits, and Relay blocked the enforcing gate before candidate staging. |
| Installed model | Ollama on loopback was unreachable. No installed-model inference or quality assessment ran in Cloud. |

[Mobile preview captured during the scripted shift-site check](../screenshots/software-delivery-preview-he.png)

The Compose rehearsal used app image `sha256:2adc24423374a10b06e68e16dea1b03633c6400797858450c80846baed3bc003`. The separate OCI preflight used `sha256:b9d797a1ab44fff558a2d1be67eef0ff9229a40e468d1676c4e56ff1e99409cf` and returned `required_oci_isolation_or_cgroups_unavailable`. The local acceptance CLI reproduced that blocker on the managed Docker socket and reported `endpoint_unavailable` for Ollama.

Fixture timings and reported usage describe the harness only. The clean expense replay recorded 9.968 s and 920 scripted tokens for the repaired build, and 6.798 s and 670 scripted tokens for the search turn, including independent browser checks. The ZIP hashes were `2f6a1e17540ff34376f8d079fa92b2ceffd0e3413ad1bef03d9dbedd6f721cb4` and `5a5962e9ca05c174979eaa4d22fca1e176bfd0dec82865c18e9a19c60985d5aa`. A matched installed-model comparison is still needed for latency, token use, quality, completion and user intervention.

The first offline discovery stopped when a new test module lacked lane registration. An in-progress run rejected a forbidden test-only edit with the correct error code and different message wording than its original assertion. The revised test checks the stable denial code and confirms that the revision and download survive. The native two-turn launcher check failed in an earlier full run with a missing attributable model receipt. It passed on isolated and full reruns with its original assertion intact. The first commit hook lacked a PostgreSQL tools path, and its repeat reported an integration failure without detailed output. A detached checkout of the same commit, using the hook's environment allowlist and PostgreSQL tools path, passed all 824 integration tests with detailed output.

## Reproduce

Run the [Cloud regression and browser commands](../../TESTING.md#software-delivery-and-follow-up-through-auto). The installed-model command detects the native Ollama selection and saves readiness, configuration and test receipts. Supply an already installed immutable image on an enforcing host.

```sh
.venv/bin/python -m scripts.accept_local_execution --software --development --run-local-model \
  --image "$(docker image inspect --format '{{.Id}}' relay-execution:phase2)" \
  --output output/execution-first.json
```

A source ZIP and its verified files are available for dynamic backends, with browser evidence when applicable. Live preview links apply to static builds. Managed applications can start after approval. Historical deliveries that predate retention require their downloaded source for continuation. The broker retains up to 512 revisions or 128 MiB and reports its capacity limit while preserving saved work.

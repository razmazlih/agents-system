# Delivery checks and evidence boundaries

## Which results can travel

| Revision | Required observation |
| --- | --- |
| Local commit or merge | The ordinary hook checks the recorded SHA in a fresh clone. Linux runs both offline lanes and macOS runs unit. The optional Mac installation uses an isolated Docker Desktop snapshot. |
| Earlier commit in a push | Hosted Linux unit and integration in a separate worktree and virtual environment per SHA. Every revision remains in the push matrix. |
| Non-main branch tip | Unit, integration and browser may use a signed Mac v2 receipt for that SHA. Every other job runs hosted. |
| Main, PR merge or manual run | Hosted checks. A branch-tip result cannot satisfy the merge tree. |

The adaptive development report has no authority to satisfy these gates. A local run, including the standard post-commit hook, cannot write an accepted CI receipt. Per the existing per-commit requirement, substituting an earlier SHA's hosted test run would require owner approval of a new rule specifying eligible runner identity, environment, protected policy, content equivalence, expiration and per-SHA audit records. Until then, even commits with equal trees run both lanes. Tests can observe Git history.

The earlier job removes one redundant pip operation per matching revision. The reviewed installer supports `--with-postgres`, and the PostgreSQL lock includes the base lock. A single hash-required install resolves both. The pip bootstrap and `pip check` remain. An unknown installer or lock set takes the original path. The workflow digest matched `a1916ac`, `0b01b9c`, `250f662` and `6c66c23` in Cloud. `4d60132` selected the legacy path. This counts commands, with hosted time and billing still unmeasured. Recompute only after reviewing the installer and lock inclusion.

```sh
git ls-tree -z HEAD -- scripts/setup requirements.txt requirements-postgres.txt infrastructure/pip-bootstrap.txt | sha256sum
```

## Signed branch-tip evidence

The installed hook and key live outside the working tree. The hook checks the committed validation inputs before running the pinned Linux arm64 image without a network, host mounts or credentials. Ed25519 signs a fixed namespace, repository, exact SHA, image identity, all three tiers, policy digest and timestamp. The digest covers Git entries for `scripts`, `tests`, `ops`, `lab`, `.github/workflows`, `infrastructure`, `compose.yaml`, `.python-version` and both Python requirements files. Entire directory identities include new, removed and changed files.

Actions checks out main and runs its verifier in isolated Python before any candidate checkout in the eligible job. It derives the policy independently. A stale installation, v1 proof, policy change, missing or invalid signature, future timestamp or age over one hour triggers hosted validation. A batch of up to 64 tips is a lookup table only. Reusing an entry requires independent verification against the event's SHA. A concurrent publication can cause extra hosted checks. No shared test-result cache or new permissions are involved.

The operator, reviewed main, installer, host, signing key and Actions administrators remain trusted. The signature authenticates the operator's report. Application code can still influence a test process, and a contributor can propose workflow edits. Require independent review of those edits. Enforcing an immutable workflow independently of the candidate would require repository administration. No protection settings changed. Keep untrusted clones away from the signing host.

## Reproduction

Cloud ran `.venv/bin/python -m unittest tests.test_commit_checks tests.test_push_commits` with temporary Git repositories and Ed25519 keys. The workflow verification shell also accepted a matching synthetic branch-tip proof and declined a foreign policy and PR event. These exercises made no repository-variable writes.

Native follow-up requires the exact reviewed revision from the integration report, Apple Silicon, Docker Desktop with at least four CPUs and 6 GiB, and an operator-approved v2 installation from matching reviewed main. [Installation and revocation](../../TESTING.md#optional-mac-checks-before-push) change repository trust and require separate authorization. Record the full pinned SHA before running the installed command twice on the same checkout.

```sh
sha=$(git rev-parse --verify HEAD)
state="$(git rev-parse --git-common-dir)/relay-mac"
.venv/bin/python -I "$state/mac_push.py" check "$sha"
.venv/bin/python -I "$state/mac_push.py" check "$sha"
```

Expect one successful snapshot and reuse within the hour, or hosted fallback on policy mismatch. On an authorized non-main push of this exact SHA, inspect all three receipts for `execution=reused`, matching policy and SHA. Verify the PR merge, host, container and OCI jobs still run. No live Mac, private operator signature or hosted reuse is claimed here.

## Local cost of the earlier-commit setup

On two clean copies of `a1916ac`, Cloud fetched the pinned wheel set once in 17.950 s. Both installations then used the same offline wheel directory with `PIP_NO_INDEX=1`, `PIP_FIND_LINKS` and `RELAY_LINUX_VALIDATION=1`. The old sequence ran `./scripts/setup`, a hash-checked PostgreSQL requirements installation and `pip check`. The combined path ran `PIP_REQUIRE_HASHES=1 ./scripts/setup --with-postgres` and `pip check`. Both produced identical `pip freeze --all` listings of 20 packages.

| Local setup | Wall s | CPU s | Peak child RSS KiB |
| --- | ---: | ---: | ---: |
| Original | 10.195 | 10.044 | 65,896 |
| Combined | 8.626 | 8.507 | 65,988 |

These are single local observations with warm dependencies. Neither changes the number of required revisions or establishes billed GitHub runner savings.

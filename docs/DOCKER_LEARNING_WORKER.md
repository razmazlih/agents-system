# Shared learning Worker with Docker

This installs a **Worker**, not a copy of Relay. It contacts the selected existing
Coordinator over its HTTPS Worker API. Leases, the project policy, quotas, records
and PostgreSQL remain on that Coordinator. No browser cookies, administrator
keys, ports, database URLs, SQLite, Docker socket or laptop folders are passed
in. The Workbench remains a separate setup.

## Connect a computer

1. A Relay admin uses **Add computer** on the intended Coordinator, grants
   membership only in the intended shared projects, and selects just
   **learning** with **one** concurrent task. Keep the computer outside any project
   with data that should not be shared on it. Obtain the Coordinator's HTTPS origin
   and displayed cluster ID, Worker ID and one-time-disclosed Worker key.
2. Run this against a Coordinator that includes the learning-only claim route.
   With Docker Compose v2, Git, Python 3.12+, and a clean Relay checkout of that
   release, run:
   ```sh
   python -m scripts.learning_worker_setup install
   ```
   A metadata-only JSON handoff from the Coordinator can fill the three public fields:
   add `--connection-details path/to/connection.json`. Its fields are
   `origin`, `worker_id`, and `cluster_id`. Do not put the key in that file.
   Use the hidden prompt for the key, never a URL, environment setting or command
   argument. An offline setup container writes it once to a private named volume.
3. **Management → Computers** must show a fresh heartbeat. A running container
   alone is not ready. A project policy must also be enabled and allow the Worker
   and the exact installed model digest. This command does not enable policies,
   download weights, accept a new licence, or make a model call.

The installer checks the local Docker Linux engine, architecture, CPU count and
memory and reports the measured Docker VM headroom plus the bounded local model
capacity. The Worker itself gets a separate 768 MiB limit and uses at most one CPU;
the CPU quotas together stay within the measured Docker resources. Docker needs
at least two CPUs and 12 GiB engine RAM for this shared learning lane; a smaller
engine is rejected before setup, not marked ready.
The default route is CPU on Docker's Linux x86-64 or ARM64 engine; it works
independently of the Workbench setup. A restrictive or unavailable engine may
start successfully but remain ineligible for learning. This Worker uses the existing
shared research limits (8,192 model context, 12,000 task-token ceiling and required
memory headroom); a smaller workstation is not advertised as ready with a profile
the existing experiments cannot schedule. Choosing CPU does not
claim Apple unified memory, Metal or NVIDIA passthrough; the Docker variants and
native accelerators need separate platform validation before claiming support.
There is no copy of existing host Ollama weights. Into the private companion's
volume, provision only an approved locally served model under your
organization's model/license process. As with the Workbench, that is a separate
opt-in operation. For example, if the model administrator has already approved a
specific local model tag and its license, use:
```sh
docker compose -f compose.learning.yaml --profile learning exec learning-model ollama pull APPROVED_LOCAL_TAG
```
This deliberately downloads weights; skip it if the installation must be
download-free. Never provide an Ollama cloud tag. The Worker rechecks recognized, local installed digests and
current host pressure before advertising/claiming. No fitting or available model
means no inference, not a cloud or mock fallback. The same-origin, loopback-only
Ollama service exposes no host/LAN port.

## Operate

```sh
python -m scripts.learning_worker_setup status
python -m scripts.learning_worker_setup logs
python -m scripts.learning_worker_setup stop
python -m scripts.learning_worker_setup start
python -m scripts.learning_worker_setup update
python -m scripts.learning_worker_setup remove
```

In the UI, pause/resume assignment while the Worker service is running. Pause
does not remotely start a stopped machine; the existing lease and revocation
rules still apply. Use the stop command to stop the local Worker and companion,
with a bounded drain; start reuses the existing enrollment. Update builds a
fresh local image from the exact clean checkout without replacing the key.
Remove stops and deletes the service containers, retaining their private data.
To disconnect permanently, pause and revoke the key on the Coordinator
first, then run `remove --forget` to delete the local enrollment volume.
Model weights are not deleted by this command.

The low-level Compose equivalent for an already built/configured worker is
`docker compose -f compose.learning.yaml --profile learning up -d learning-worker`.
Use the launcher when a Workbench `.env` exists or resource limits should match
the Docker engine. Do not combine this manifest with `compose.yaml`.

The image reports the immutable packaged source SHA (not remote attestation).
The Coordinator's learning-only claim checks require the dedicated role and
one slot even if the Worker encounters a misconfigured server response. Longer
term credentials should be revoked centrally if the computer leaves the project.

### Coordinator browser handoff

The modified Coordinator exposes **Compute cluster → Workers → Add learning computer** to its existing administrators on its HTTPS origin. Enter a unique worker identifier to issue a grant for only the current project, learning only and one concurrent task. The browser displays a token-free command with the Coordinator's origin, cluster identity and worker identifier. Enter the key separately at the local hidden prompt. The key is masked until revealed, cannot appear in the generated command, and can be cleared from the view. No machine is reported connected just because enrollment succeeded. Use the existing pause/resume controls after the computer is connected. The earlier general worker enrollment remains available.

Checkpoint verification: the real Coordinator with a disposable PostgreSQL passed its browser scenario plus issuance of the scoped learning-only key and the token-free command with an isolated HTTPS-origin transport fixture. The same combined revision passed 39 Worker/learning/queue tests against disposable PostgreSQL and two command-rendering tests. The backend-only candidate separately passed 70 affected tests. These are not tests of Docker Linux containers, Windows, macOS, GPU use, or real Ollama inference. The Worker path requires the matching Coordinator code before it can use the new claim endpoint.

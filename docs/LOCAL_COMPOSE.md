# Relay on a local machine with Docker Compose

Compose is optional for local services and validation. Use [native Single Machine with native Ollama](SINGLE_MACHINE.md) as the primary Apple Silicon deployment and qualify it with the [Mac checklist](MAC_ACCEPTANCE.md).

For the default one-machine setup, [run the native launcher](SINGLE_MACHINE.md).
The Compose profiles below are available for separately managed installations.

The host-installed service is documented separately in [Server setup](../SERVER_SETUP.md).

## One-time setup

Use Docker Compose v2, Git, and Python 3.12 on macOS/Linux or on WSL2 on Windows.
From the checkout run `./scripts/setup` once, then choose **one** profile:

| Profile | One-time configuration | Runtime |
| --- | --- | --- |
| CPU | `.venv/bin/python -m scripts.compose_setup cpu` | App and Ollama CPU |
| NVIDIA GPU | `.venv/bin/python -m scripts.compose_setup gpu` | App and Ollama GPU |
| Mac with native Ollama | `.venv/bin/python -m scripts.compose_setup mac` | App uses the existing Ollama on the Mac through Docker Desktop |
| vLLM | Set `VLLM_MODEL_DIR` in the private `.env` to the path of an existing snapshot, then run `.venv/bin/python -m scripts.compose_setup vllm --model YOUR_SERVED_NAME` | App and vLLM with the mounted snapshot |

On Mac, check `ollama list` on the host first. As Docker Desktop networking varies by
version, verify the Docker-to-host connection in **Workspace**. If the host-only
listener is inaccessible, use the native `./scripts/start` path instead. Do not
publish Ollama to the LAN to make this work. For managed Ollama, provisioning
an approved model into the Compose weights volume is an explicit operation;
startup never pulls model weights. See [server setup](../SERVER_SETUP.md) for
model preparation and hardware prerequisites. The app image and model service
images are not model weights.

The inference service profile persists in the checkout's ignored private `.env`.
Relay discovers the configured Ollama service's installed chat models and routes each call automatically.
For vLLM, the served alias identifies the single mounted model.
Use the same directory and existing Compose project name to retain the current
state and weights volumes. Do not run the native and Compose workbenches on the same port;
native SQLite state is separate. If changing profiles, run `docker compose down`
before saving the new profile. Clear old shell exports for the profile, model,
and Compose project name; Docker gives them precedence over `.env`.

## Optional shared storage

The app image includes the PostgreSQL driver. A default Compose app has no shared database credential. When the operator authorizes this container to read a specific project, use a private Compose override to supply the app with the reader’s `DATABASE_URL`, the exact `RELAY_SHARED_KNOWLEDGE_PROJECTS` and/or `RELAY_SHARED_LEARNING_PROJECTS`, and the existing database target and TLS pins. Keep the native workbench’s private environment separate from the container configuration. If using a private CA, bind-mount only its public certificate read-only into the app, and set `RELAY_CLUSTER_CA_FILE` to its **in-container** path. The CA signing key stays with its owner. [Reader configuration and privileges](SINGLE_MACHINE.md#existing-shared-database)

## Start and stop

From the same checkout, including from a new terminal:

```sh
docker compose up --build -d
docker compose down
```

Use the commands separately; the second stops the first. Open
[the local workbench](http://127.0.0.1:8780/) for automatic operator access.
If you changed `RELAY_PORT`, use that port with `127.0.0.1`. For admin access,
choose **Sign in with a key** and use the private `ADMIN_TOKEN`.
Set `RELAY_COMPOSE_REQUIRE_KEY=1` in `.env` before exposing Relay through a
proxy or tunnel. Keep the host port published only on loopback and the Docker
networks limited to trusted services. Never add the volume-deletion flag to `down`.

Use the same startup command for updates so the app is rebuilt and the configured
profile starts with its persistent volumes. On Apple Silicon, start native Ollama
and the configured private broker on the Mac before starting Compose.

`docker compose ps` reports process health. In **Settings**, local inference status
reports the available model count or the served alias for a single-model engine.
The authenticated `/api/readiness?components=true` endpoint also probes the
configured broker. A broker marked available answered the capability probe.
Listed models and advertised broker capabilities still need runtime checks.
If no local model can serve the call, Relay reports the blocker. To check
real local inference explicitly, run
`docker compose exec -T app python -m scripts.check_server --inference`.

The resource policy uses `OLLAMA_MEMORY_LIMIT` for the managed Ollama service,
along with the configured context and parallelism. Docker Desktop cannot observe
the native Mac's memory pressure from the app container, so the Mac profile
uses a conservative declared budget. Set `COMPOSE_OLLAMA_HOST_MEMORY_MIB` only
to an amount reserved for Ollama on the host. Requests still pass context and
model residency admission. See [resource policy](ADAPTIVE_HARDWARE.md).

### Website building on Mac

For an installed local model, use the Mac profile above. A default Compose
installation keeps execution disabled. To enable it on Docker Desktop, start
the [native broker](ENGINEERING.md#start-the-private-runtime) with an immutable
execution image and `--compose-tls-dir /absolute/private/server`. Use a broker
state directory dedicated to the Compose installation.

On the Mac, put `ca.crt`, `cert.crt`, and `key.pem` in a private server
directory. Issue the server certificate with the DNS name
`host.docker.internal` and the server authentication purpose. Issue a separate
client certificate with the client authentication purpose, signed by the same
installation-only CA. Keep the CA signing key on the host. In a private local
Compose override, mount only the client CA certificate, certificate and key as
read-only files under `/run/relay-broker-tls`, readable by the app's non-root
UID. Set `RELAY_COMPOSE_BROKER_TLS_DIR=/run/relay-broker-tls` in the override.
The broker binds TLS to Mac loopback on port 18782 and requires a client
certificate. To use a different port, set `--compose-tls-port` on the broker
and `RELAY_COMPOSE_BROKER_PORT` in the override.

Compose uses the same data volume and HTTP port with this override. The app
container receives no Docker socket. Check that **Software engineering** is
available in Conversations. A completed build should contain a browser check
and a downloadable project archive.

## Local acceptance checks

- Isolated fresh and upgrade runs: verify role keys and a seeded synthetic project
  across `down` / `up` from a fresh shell, reject a wrong key, verify the
  available and missing inventory states and one authentic inference.
- On native Mac verify a model listed through Docker Desktop; `down` must leave
  it running. With a managed profile, verify the app and managed model stop.

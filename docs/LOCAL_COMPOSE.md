# Relay on an Apple Silicon MacBook with Docker Compose

The default [Single Machine setup](SINGLE_MACHINE.md) runs Relay and Ollama natively.
For a containerized workbench on the same MacBook, Docker Desktop runs Relay and
connects to native Ollama on the host. [Mac acceptance](MAC_ACCEPTANCE.md)

## One-time setup

Install Docker Desktop, Git and native Python 3.12 or newer. From the checkout:

```sh
./scripts/setup
.venv/bin/python -m scripts.compose_setup
```

Check `ollama list` on the host first. As Docker Desktop networking varies by
version, verify the Docker-to-host connection in **Workspace**. If the host-only
listener is inaccessible, use the native `./scripts/start` path instead. Do not
publish Ollama to the LAN to make this work.

The setup saves the host connection in the ignored private `.env`. Relay discovers
the native Ollama service's installed chat models and routes each call automatically.
Use the same directory and Compose project name to keep the existing Compose state.
Native and Compose workbenches use separate SQLite state and require different
ports if they run simultaneously. If switching from an existing managed Compose
installation, stop it with `docker compose down` before running setup and clear old
shell exports for the model and profile. The setup leaves existing volumes intact.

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

Use the same startup command for updates so the app rebuilds and uses its persistent
volume. Start native Ollama and any configured private broker before starting Compose.

`docker compose ps` reports process health. In **Settings**, local inference status
reports the available model count.
The authenticated `/api/readiness?components=true` endpoint also probes the
configured broker. A broker marked available answered the capability probe.
Listed models and advertised broker capabilities still need runtime checks.
For authenticated readiness without submitting work, run
`docker compose exec -T app python -m scripts.check_server`.
The former `--inference` probe is blocked because it reused a published
prompt on the operator server. Keep the Compose inference gate open until a
fresh, attributable trial runs through an isolated deployment of that profile.
The [native recall diagnostic](FRESH_EVALUATION.md#readiness-and-local-recall)
can check the host model separately. It cannot establish container connectivity.

### Native Ollama headroom

The Desktop container can observe its VM. Native Ollama uses the Mac's unified
memory, so the workbench starts with a conservative declared budget. Set `COMPOSE_OLLAMA_HOST_MEMORY_MIB` only
to an amount reserved for Ollama on the host. Requests still pass context and
model residency admission. The Docker Desktop fallback of 8,192 MiB limits
the effective context to 4,096 tokens even if the requested window is larger.
Check the current Mac's sustained headroom, swap activity and thermal state
before reserving more. A single active call may leave multiple runners
resident. Relay checks Ollama's running inventory again at admission, accounts
for other resident models and blocks dispatch when that inventory is unknown.
See [resource policy](ADAPTIVE_HARDWARE.md).

To opt in to fresh host readings, configure both ends at the next approved
restart. Start the full native Mac broker with `--desktop-telemetry` in addition
to its existing options. Use the mutually authenticated TLS configuration below
for Docker Desktop. A private Unix broker on the same host is also supported
for an isolated test process. Its socket and enclosing directory must be owned
by the current user with modes 0600 and 0700. The probe adds no network listener,
Docker socket, general file mount or model-facing tool.

Set `RELAY_DESKTOP_TELEMETRY=1` for the Desktop app. Leave
`COMPOSE_OLLAMA_HOST_MEMORY_MIB` empty to derive capacity from the fresh
measurement, or set an explicit upper bound. `MODEL_CONTEXT_TOKENS` remains
an upper bound as well. The broker has two seconds to answer. With an absent,
older, disabled or unreadable broker, or an invalid or stale reading, the app
uses at most 8,192 MiB and 4,096 tokens even if a higher ceiling was supplied.
See [admission and status fields](ADAPTIVE_HARDWARE.md#desktop-admission).
To restore the previous declared policy, set the app flag to `0`, restore
the earlier memory setting and omit the broker flag at the next restart.

### Website building on Mac

A default Compose installation keeps execution disabled. To enable it on Docker Desktop, start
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
- Verify a native Ollama model listed through Docker Desktop. `down` must leave
  the native Ollama service running.

# Local Docker Desktop checks. Supply the revision at run time, without a Docker socket.
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# The integration runner initializes its own disposable cluster as the checks user.
RUN mkdir -p /etc/postgresql-common/createcluster.d \
    && echo 'create_main_cluster = false' > /etc/postgresql-common/createcluster.d/relay.conf \
    && apt-get -o Acquire::Retries=3 update --error-on=any \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        git openssh-client postgresql-17 gnupg openssl poppler-utils docker-cli docker-compose \
        chromium fonts-dejavu-core fonts-liberation nodejs npm \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 65532 checks \
    && useradd --uid 65532 --gid checks --home-dir /tmp --no-create-home checks \
    && install -d -o checks -g checks /work

WORKDIR /opt/checks
COPY infrastructure/pip-bootstrap.txt requirements.txt requirements-postgres.txt ./
RUN python -m pip install --no-cache-dir --require-hashes --upgrade -r pip-bootstrap.txt \
    && python -m pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements-postgres.txt \
    && python -m pip check
COPY tests/browser/package.json tests/browser/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund --engine-strict \
    && npm cache clean --force

ENV PATH="/opt/checks/node_modules/.bin:${PATH}" RELAY_TEST_PG_BIN=/usr/lib/postgresql/17/bin \
    HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /work
USER 65532:65532
RUN docker compose version && "$RELAY_TEST_PG_BIN/initdb" --version \
    && chromium --version && playwright-cli --version

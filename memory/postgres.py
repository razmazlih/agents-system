"""Read-only PostgreSQL connections to existing shared Relay data."""

from contextlib import contextmanager
import re
from urllib.parse import parse_qsl, urlsplit

import certifi


class SharedDatabaseError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def connection_options(url, env):
    try:
        address = urlsplit(url)
        query = parse_qsl(address.query, keep_blank_values=True, strict_parsing=True)
        host = address.hostname
        port = address.port
    except (AttributeError, TypeError, ValueError):
        raise SharedDatabaseError("invalid_configuration") from None
    if (address.scheme not in {"postgres", "postgresql"} or not host or not address.username
            or not address.path.strip("/") or "," in host or "%" in host or "/" in host or port == 0
            or address.fragment or any(key != "sslmode" for key, _ in query) or len(query) > 1):
        raise SharedDatabaseError("invalid_configuration")
    expected_host = env.get("RELAY_CLUSTER_EXPECTED_DB_HOST")
    expected_name = env.get("RELAY_CLUSTER_EXPECTED_DB_NAME")
    if (expected_host and host != str(expected_host).lower()
            or expected_name and address.path != "/" + expected_name):
        raise SharedDatabaseError("invalid_configuration")
    transport = env.get("RELAY_CLUSTER_DB_TRANSPORT", "external")
    if transport not in {"external", "render-private"}:
        raise SharedDatabaseError("invalid_configuration")
    loopback_test = env.get("RELAY_CLUSTER_LOCAL_DEV") == "1" and host in {"127.0.0.1", "::1"}
    offline = loopback_test and (not query or query[0][1] == "disable")
    private = transport == "render-private"
    if private and (not expected_host or not expected_name or not re.fullmatch(r"dpg-[a-z0-9]+-[a-z]", host)
                    or loopback_test or query and query[0][1] != "require"):
        raise SharedDatabaseError("invalid_configuration")
    if query and query[0][1] not in ({"disable", "require", "verify-full"} if offline else {"require", "verify-full"}):
        raise SharedDatabaseError("invalid_configuration")
    options = {
        "sslmode": "disable" if offline else "require" if private else "verify-full",
        "connect_timeout": 2,
        "application_name": "relay_shared_archive",
        "options": "-c search_path=pg_catalog -c statement_timeout=4500 -c lock_timeout=1800 "
                   "-c idle_in_transaction_session_timeout=8000 -c timezone=UTC",
    }
    if not offline:
        options["ssl_min_protocol_version"] = "TLSv1.2"
    if not offline and not private:
        options["sslrootcert"] = env.get("RELAY_CLUSTER_CA_FILE") or certifi.where()
    if private:
        # A Render internal URL uses the provider's private self-signed endpoint.
        # Explicitly suppress a libpq default client root file changing require semantics.
        options["sslrootcert"] = ""
    return options


class KnowledgeDatabase:
    def __init__(self, url, env):
        self._options = connection_options(url, env)
        self._options["application_name"] = "relay_local_knowledge"
        self._options["options"] += " -c default_transaction_read_only=on -c statement_timeout=750 -c lock_timeout=500"
        self._url = url
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError:
            raise SharedDatabaseError("driver_unavailable") from None
        self._driver = psycopg
        self._options["row_factory"] = dict_row

    @contextmanager
    def transaction(self):
        # Each read lane has a single in-flight request. Context exit closes the
        # physical connection and the next request observes current grants.
        try:
            with self._driver.connect(self._url, **self._options) as conn:
                yield conn
        except self._driver.errors.InsufficientPrivilege:
            raise SharedDatabaseError("shared_access_denied") from None
        except (self._driver.errors.InvalidSchemaName, self._driver.errors.UndefinedTable, self._driver.errors.UndefinedColumn):
            raise SharedDatabaseError("schema_unready") from None
        except self._driver.OperationalError:
            raise SharedDatabaseError("database_unavailable") from None
        except self._driver.Error:
            raise SharedDatabaseError("database_operation_failed") from None

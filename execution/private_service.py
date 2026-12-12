"""Bounded bridge from a private loopback delivery link to one networkless OCI service."""

import base64
import binascii
from hashlib import sha256
import json
import math
import re
import tempfile
from threading import Lock, Timer
import time
from urllib.parse import unquote, urlsplit


REQUEST_LIMIT = 16 * 1024
RESPONSE_LIMIT = 32 * 1024
HTTP_CALL_SECONDS = 3
SERVICE_COUNT_LIMIT = 2
STATE_LIMIT = 1024 * 1024
STATE_PATH = "/tmp/relay-service-state/state.sqlite"
_SQLITE_MAGIC = b"SQLite format 3\x00"
JSON_MEDIA = re.compile(r"application/(?:json|[a-z0-9.-]+\+json)\Z")

RESTORE_DRIVER = r"""
import os, sys
from pathlib import Path
path, maximum = Path(sys.argv[1]), int(sys.argv[2])
data = sys.stdin.buffer.read(maximum + 1)
if len(data) > maximum:
    raise SystemExit(1)
os.umask(0o077)
path.parent.mkdir(mode=0o700)
if data:
    with path.open("xb") as file:
        file.write(data)
"""

BACKUP_DRIVER = r"""
from contextlib import closing
import os, sqlite3, stat, sys
from pathlib import Path
path, maximum = Path(sys.argv[1]), int(sys.argv[2])
directory = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
try:
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        raise SystemExit(0)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_size > maximum:
            raise SystemExit(1)
        for suffix in ("-wal", "-shm", "-journal"):
            try:
                sidecar = os.stat(path.name + suffix, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if (not stat.S_ISREG(sidecar.st_mode) or sidecar.st_uid != os.getuid()
                    or sidecar.st_nlink != 1 or sidecar.st_size > maximum):
                raise SystemExit(1)
        # Use SQLite's backup API so committed pages in a write-ahead log
        # are included. Parsing stays inside the project's Linux sandbox.
        with closing(sqlite3.connect(f"file:/proc/self/fd/{fd}?mode=ro", uri=True, timeout=.2)) as source:
            source.execute("PRAGMA trusted_schema=OFF")
            page_size = source.execute("PRAGMA page_size").fetchone()[0]
            with closing(sqlite3.connect(":memory:")) as copy:
                copy.execute("PRAGMA trusted_schema=OFF")
                def limit(_status, _remaining, pages):
                    if pages * page_size > maximum:
                        raise ValueError("State is too large")
                source.backup(copy, pages=32, progress=limit, sleep=.025)
                current = os.stat(path, follow_symlinks=False)
                if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
                    raise SystemExit(1)
                data = copy.serialize()
                if len(data) > maximum:
                    raise SystemExit(1)
                sys.stdout.buffer.write(data)
    finally:
        os.close(fd)
finally:
    os.close(directory)
"""

# The broker selects the only upstream and forwards the method, bounded target
# and body. The process runs under the controller UID inside the same OCI job.
REQUEST_DRIVER = r"""
import base64, http.client, json, sys

method, target, limit, mode = sys.argv[1:]
limit = int(limit)
body = sys.stdin.buffer.read(16385) if method == "POST" else None
if body is not None and len(body) > 16384:
    raise SystemExit(1)
headers = {"Connection": "close"}
if body is not None:
    headers["Content-Type"] = (
        "application/x-www-form-urlencoded" if mode == "form" else "application/json"
    )
connection = http.client.HTTPConnection("127.0.0.1", 4173, timeout=1.5)
try:
    connection.request(method, target, body, headers)
    response = connection.getresponse()
    data = response.read(limit + 1)
    redirect = mode == "form" and response.status == 303
    if len(data) > limit or not (200 <= response.status < 300 or 400 <= response.status < 500 or redirect):
        raise SystemExit(1)
    media = (response.getheader("Content-Type") or "").partition(";")[0].strip().lower()
    if redirect:
        locations = [value for name, value in response.getheaders() if name.lower() == "location"]
        if len(locations) != 1 or len(locations[0]) > 512:
            raise SystemExit(1)
        media, data = locations[0], b""
    print(json.dumps([response.status, media if redirect else media[:100], base64.b64encode(data).decode("ascii")]))
finally:
    connection.close()
"""


def local_target(value):
    if not isinstance(value, str) or len(value) > 512 or not value.startswith("/") or value.startswith("//"):
        raise ValueError("Invalid private API path")
    try:
        parsed = urlsplit(value)
        decoded = unquote(parsed.path, errors="strict")
        query = unquote(parsed.query, errors="strict")
    except (UnicodeError, ValueError):
        raise ValueError("Invalid private API path") from None
    if (parsed.scheme or parsed.netloc or parsed.fragment or decoded.startswith("//")
            or "\\" in decoded or any(part in {".", ".."} for part in decoded.split("/"))
            or any(ord(char) <= 32 or ord(char) >= 127 for char in value)
            or any(ord(char) < 32 or ord(char) == 127 for char in decoded + query)):
        raise ValueError("Invalid private API path")
    return value


def validate_json(body):
    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return value

    def invalid(_value):
        raise ValueError("Nonfinite JSON value")

    def number(value):
        result = float(value)
        if not math.isfinite(result):
            invalid(value)
        return result

    json.loads(body.decode("utf-8", "strict"), object_pairs_hook=unique, parse_constant=invalid,
               parse_float=number)


def deferred_release(deadline, release):
    timer = Timer(max(0, deadline - time.monotonic()), release)
    timer.daemon = True
    timer.start()


def valid_state(value):
    if type(value) is not bytes or not 512 <= len(value) <= STATE_LIMIT or not value.startswith(_SQLITE_MAGIC):
        return False
    page_size = int.from_bytes(value[16:18], "big")
    page_size = 65536 if page_size == 1 else page_size
    return 512 <= page_size <= 65536 and page_size & (page_size - 1) == 0 and len(value) % page_size == 0


def read_service_state(sandbox, name, env, deadline, cancel=None):
    """Read the broker-managed SQLite file without exposing application paths."""
    command = sandbox._exec_args(name, (
        "python3", "-I", "-S", "-B", "-c", BACKUP_DRIVER, STATE_PATH, str(STATE_LIMIT),
    ), backend=True)
    code, output, _ = sandbox._cli(env, command, min(deadline, time.monotonic() + 3),
                                    cancel, limit=STATE_LIMIT + 4096)
    if code:
        raise RuntimeError("Private service state could not be checkpointed")
    if output and not valid_state(output):
        raise ValueError("Private service checkpoint is invalid")
    return output or None


class PrivateService:
    """A single trusted caller at a time, with an independently expiring container."""

    def __init__(self, sandbox, name, start_path, deadline, release, checkpoint=None, cleanup_deadline=None,
                 *, durable_writes=False):
        if durable_writes and checkpoint is None:
            raise ValueError("Durable service writes require a revision checkpoint store")
        self._sandbox = sandbox
        self._name = name
        self.start_path = local_target(start_path)
        self.browser_page = False
        self.deadline = deadline
        self._release = release
        self._checkpoint = checkpoint
        self._durable_writes = durable_writes
        self._write_uncertain = False
        self._cleanup_deadline = cleanup_deadline or deadline + 20
        self._lock = Lock()
        self._closed = False
        self._timer = Timer(max(0, deadline - time.monotonic()), self.close)
        self._timer.daemon = True

    def activate(self):
        self._timer.start()

    @property
    def state_mode(self):
        return "same_revision_sqlite" if self._checkpoint is not None else "lease"

    @property
    def available(self):
        return not self._closed and time.monotonic() < self.deadline

    def request(self, method, target, body=b"", *, deadline=None, cancel=None, browser=False, form=False):
        if method not in {"GET", "POST"} or type(body) is not bytes or len(body) > REQUEST_LIMIT or (
            method == "GET" and body or form and (not browser or method != "POST")
        ):
            raise ValueError("Invalid private API request")
        target = local_target(target)
        acquired = self._lock.acquire(timeout=HTTP_CALL_SECONDS) if browser else self._lock.acquire(blocking=False)
        if not acquired:
            raise RuntimeError("The private service is busy")
        try:
            end = min(self.deadline, time.monotonic() + HTTP_CALL_SECONDS,
                      self.deadline if deadline is None else deadline)
            if not self.available or self._write_uncertain or end <= time.monotonic():
                raise RuntimeError("The private service has expired")
            with tempfile.TemporaryDirectory(prefix="relay-engine-") as config:
                env = self._sandbox._engine_env(config)
                durable_post = self._durable_writes and method == "POST"
                if durable_post:
                    baseline = self._state_digest(env, end, cancel)
                    # If dispatch or durable acknowledgement fails, don't reuse this
                    # service or silently save the unacknowledged state on close.
                    self._write_uncertain = True
                command = self._sandbox._exec_args(self._name, (
                    "python3", "-I", "-S", "-B", "-c", REQUEST_DRIVER, method, target, str(RESPONSE_LIMIT),
                    "form" if form else "json",
                ), interactive=method == "POST")
                code, out, _ = self._sandbox._cli(env, command, end, cancel,
                                                  data=body if method == "POST" else None)
                if code:
                    raise RuntimeError("The private service did not return a bounded response")
                status, media, data = self._decode_response(out, form=form)
                if durable_post:
                    self._write_uncertain = not self._settle_write(status, baseline, env, end, cancel)
            if browser:
                return status, data, media
            # Keep the private API transport inert. No candidate headers are forwarded.
            content_type = "application/json" if JSON_MEDIA.fullmatch(media) else "text/plain; charset=utf-8"
            return status, data, content_type
        finally:
            uncertain = self._write_uncertain
            self._lock.release()
            if uncertain:
                self.close(save=False)

    @staticmethod
    def _decode_response(out, *, form=False):
        try:
            status, media, encoded = json.loads(out)
            data = base64.b64decode(encoded, validate=True)
            if type(status) is not int or not (200 <= status < 300 or 400 <= status < 500 or form and status == 303):
                raise ValueError
            if type(media) is not str or len(data) > RESPONSE_LIMIT:
                raise ValueError
            if status == 303:
                local_target(media)
        except (binascii.Error, TypeError, ValueError, RecursionError):
            raise RuntimeError("The private service returned an invalid response") from None
        return status, media, data

    def _state_digest(self, env, deadline, cancel):
        state = self._snapshot_state(env, deadline, cancel)
        return sha256(state).digest() if state is not None else None

    def _snapshot_state(self, env, deadline, cancel):
        try:
            return read_service_state(self._sandbox, self._name, env, deadline, cancel)
        except (OSError, ValueError):
            raise RuntimeError("Private service state could not be checkpointed") from None

    def _settle_write(self, status, baseline, env, deadline, cancel):
        if status >= 400:
            # A valid rejection keeps the lease only if it left the SQLite state
            # unchanged. A backend that wrote anyway loses its uncommitted state.
            return self._state_digest(env, deadline, cancel) == baseline
        state = self._snapshot_state(env, deadline, cancel)
        if state is None:
            raise RuntimeError("The service did not write to its verified SQLite file")
        self._checkpoint(state)
        return True

    def _save_state(self, env):
        state = read_service_state(self._sandbox, self._name, env, time.monotonic() + 3)
        if state is not None:
            self._checkpoint(state)

    def close(self, *, save=True):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._timer.cancel()
            try:
                with tempfile.TemporaryDirectory(prefix="relay-engine-") as config:
                    env = self._sandbox._engine_env(config)
                    try:
                        if save and self._checkpoint is not None and not self._durable_writes:
                            self._save_state(env)
                    except (OSError, RuntimeError, ValueError):
                        pass  # Retain the prior committed checkpoint.
                    self._sandbox._cleanup(env, self._name)
            except (OSError, RuntimeError):
                deferred_release(self._cleanup_deadline, self._release)
            else:
                self._release()

"""Short-lived loopback previews and downloads served outside Relay's origin."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path, PurePosixPath
import os
import re
import secrets
import stat
from tempfile import NamedTemporaryFile
from threading import BoundedSemaphore, Lock, Thread
import time
import unicodedata
from urllib.parse import quote, unquote, urlsplit
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from .private_service import REQUEST_LIMIT, PrivateService, local_target, validate_json
from .protocol import ExecutionError


def preview_content_policy(allowed, frame_origin, *, isolated_storage=False):
    sandbox = "allow-scripts allow-same-origin" if isolated_storage else "allow-scripts"
    return (f"default-src 'none'; sandbox {sandbox}; "
            f"script-src 'unsafe-inline' {allowed}; style-src 'unsafe-inline' {allowed}; "
            f"img-src {allowed} data:; font-src {allowed}; frame-ancestors {frame_origin}; "
            "base-uri 'none'; form-action 'none'; connect-src 'none'; worker-src 'none'")


MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
MAX_SNAPSHOT_FILES = 256
MAX_FILE_BYTES = 256 * 1024
MAX_SCREENSHOT_BYTES = 2 * 1024 * 1024
MAX_PUBLICATIONS = 12
MAX_PUBLICATION_BYTES = 100 * 1024 * 1024
PREVIEW_SECONDS = 15 * 60
DEFERRED_PREVIEW_SECONDS = 2 * PREVIEW_SECONDS
_ALLOWED_HIDDEN = {".dockerignore", ".editorconfig", ".env.example", ".flake8", ".gitattributes", ".github",
                   ".gitignore", ".prettierignore", ".prettierrc", ".prettierrc.json", ".stylelintrc", ".stylelintrc.json"}
_CREDENTIAL_NAMES = {"secrets", "tokens", "id_rsa", "id_ed25519"}
_PRIVATE_SUFFIXES = (".pem", ".key", ".pfx", ".sqlite", ".sqlite3")
_PREVIEW_TYPES = {
    ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8", ".png": "image/png",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".gif": "image/gif", ".ico": "image/x-icon", ".avif": "image/avif",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
}
_SERVICE_BROWSER_TYPES = {value.partition(";")[0]: value for value in _PREVIEW_TYPES.values()}
_SERVICE_BROWSER_TYPES["application/javascript"] = "text/javascript; charset=utf-8"
_COMMON_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), display-capture=()",
}
_DOWNLOAD_CSP = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; sandbox"
_FORM_MEDIA = "application/x-www-form-urlencoded"


def _safe_path(value):
    return (isinstance(value, str) and 0 < len(value.encode("utf-8")) <= 512
            and "\\" not in value and ":" not in value
            and all(part and part not in {".", ".."}
                    and (not part.startswith(".") or part in _ALLOWED_HIDDEN)
                    and part.casefold() not in _CREDENTIAL_NAMES and not part.casefold().endswith(_PRIVATE_SUFFIXES)
                    for part in value.split("/"))
            and not any(unicodedata.category(char) in {"Cc", "Cf", "Zl", "Zp"} for char in value))


def checked_document(files, index, path):
    """Resolve a checked local path under its original static mount, never a listing."""
    if not index or not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
        return None
    try:
        parsed = urlsplit(path)
        relative = unquote(parsed.path[1:], errors="strict")
    except (UnicodeError, ValueError):
        return None
    if parsed.fragment or any(ord(c) < 32 or ord(c) == 127 for c in path):
        return None
    directory, slash, _ = index.rpartition("/")
    name = directory + slash + relative
    if name not in files:
        # SimpleHTTPRequestHandler redirects directories before trying either index.
        folder = name + "/" if name and not name.endswith("/") else name
        name = next((folder + leaf for leaf in ("index.html", "index.htm") if folder + leaf in files), "")
    if (not _safe_path(name) or any(part.startswith(".") for part in name.split("/"))
            or PurePosixPath(name).suffix.lower() not in {".html", ".htm"}):
        return None
    return name


def resolve_preview_asset(files, directory, document, kind, reference):
    """Return the exact supported local source or its existing preview error."""
    # The browser sandbox serves /, but preview mounts beneath a per-publication capability.
    try:
        url = urlsplit(reference.strip())
        parts = [unquote(segment, errors="strict") for segment in url.path.split("/")]
    except (ValueError, UnicodeError):
        return None, "Use a valid local file path."
    if url.scheme or url.netloc or url.path.startswith("/") or parts[-1] in {"", ".", ".."}:
        return None, "Use a path relative to this HTML document inside the preview."
    folder = list(PurePosixPath(document.removeprefix(directory)).parent.parts)
    for part in parts:
        if part == "..":
            if not folder:
                return None, "Keep the relative path inside the preview directory."
            folder.pop()
        elif part != ".":
            folder.append(part)
    target = directory + "/".join(folder)
    if target not in files or not _safe_path(target) or any(p.startswith(".") for p in target.split("/")):
        return None, "Include the missing file in the preview directory or fix the relative path."
    required = "text/javascript" if kind == "script" else "text/css"
    if not _PREVIEW_TYPES.get(PurePosixPath(target).suffix.lower(), "").startswith(required):
        return None, "Link a JavaScript file (.js or .mjs)." if kind == "script" else "Link a stylesheet (.css)."
    return target, None


def preview_asset_error(files, directory, documents):
    """Check explicit script and stylesheet links only in the served, checked documents."""
    from .development_profiles import html_assets

    for document in dict.fromkeys(documents):
        if not document:
            continue
        try:
            assets = html_assets(files[document])
        except ExecutionError:
            return f"Static preview cannot read {document} as UTF-8 HTML."
        for line, kind, value in assets.references:
            _, error = resolve_preview_asset(files, directory, document, kind, value)
            if error:
                return f"Static preview cannot load the {kind} in {document} at line {line}. {error}"
    return None


def _snapshot_files(snapshot):
    if type(snapshot) is not dict or not 1 <= len(snapshot) <= MAX_SNAPSHOT_FILES:
        raise ValueError("Project delivery requires a bounded, nonempty source snapshot")
    total = 0
    for name, data in snapshot.items():
        if not _safe_path(name) or type(data) is not bytes or len(data) > MAX_FILE_BYTES:
            raise ValueError("Project snapshot has an unsafe path or oversized file")
        total += len(data)
    if total > MAX_SNAPSHOT_BYTES:
        raise ValueError("Project source exceeds the delivery size limit")
    return snapshot.copy()


def _zip(files):
    buffer = BytesIO()
    with ZipFile(buffer, mode="w", compression=ZIP_STORED, allowZip64=False) as archive:
        for name, data in sorted(files.items()):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(entry, data)
    return buffer.getvalue()


@dataclass(frozen=True)
class _Publication:
    project: str
    id: str
    expires: float
    payload: bytes
    preview: dict[str, bytes]
    entry: str | None
    query_suffix: str = ""
    screenshot: bool = False
    service: PrivateService | DeferredService | None = None
    service_browser: bool = False
    isolated_storage: bool = False
    storage_scope: str | None = None
    attached: bool = False

    @property
    def resident_bytes(self):
        return len(self.payload) + sum(map(len, self.preview.values()))


class DeliveryCapacityError(ExecutionError):
    """The active delivery count or payload budget has been reached."""

    def __init__(self, message):
        super().__init__("delivery_capacity", message)
        self.receipt = None


class DeferredService:
    """Own a verified service publication before a sandbox slot is available."""

    def __init__(self, start, *, on_open=False):
        self._start = start
        self.waiting_for_capacity = not on_open
        self.deadline = time.monotonic() + DEFERRED_PREVIEW_SECONDS
        self.service = None
        self._closed = False
        self._lock = Lock()

    @property
    def available(self):
        return (not self._closed and time.monotonic() < self.deadline
                and (self.service is None or self.service.available))

    def activate(self):
        if not self._lock.acquire(blocking=False):
            return None
        try:
            if not self.available or self.service is not None:
                return self.service if self.available else None
            lifetime = min(PREVIEW_SECONDS, int(self.deadline - time.monotonic()))
            if lifetime < 1:
                return None
            try:
                service = self._start(lifetime, self.deadline)
            except ExecutionError as error:
                if error.code == "service_capacity":
                    self.waiting_for_capacity = True
                    return None
                self._closed = True
                raise
            if not self.available:
                service.close(save=False)
                return None
            self.service = service
            return service
        finally:
            self._lock.release()

    def close(self, *, save=True):
        with self._lock:
            self._closed = True
            if self.service is not None:
                self.service.close(save=save)


def _service_host(token, port):
    name = sha256(token.encode("ascii")).hexdigest()[:52]
    return f"{name}.localhost:{port}"


class _Listener(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 8

    def __init__(self, service, port=0):
        self.service = service
        self.slots = BoundedSemaphore(8)
        super().__init__(("127.0.0.1", port), _Request)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(3)
        return connection, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class _Request(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass  # URLs carry bearer tokens. Keep them out of logs.

    def do_GET(self):
        self._serve()

    def do_HEAD(self):
        self._serve(head=True, method="HEAD")

    def do_POST(self):
        sizes = self.headers.get_all("Content-Length", ())
        if (len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,5}", sizes[0])
                or not 1 <= int(sizes[0]) <= REQUEST_LIMIT
                or self.headers.get_all("Content-Type") not in (["application/json"], [_FORM_MEDIA])
                or "Transfer-Encoding" in self.headers):
            self._write(400, b"Expected a bounded request\n", {"Content-Security-Policy": _DOWNLOAD_CSP})
            return
        body = bytearray()
        deadline = time.monotonic() + 2
        try:
            while len(body) < int(sizes[0]):
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError
                self.connection.settimeout(left)
                chunk = self.rfile.read1(int(sizes[0]) - len(body))
                if not chunk:
                    raise EOFError
                body.extend(chunk)
        except (OSError, EOFError):
            self._write(400, b"Incomplete request\n", {"Content-Security-Policy": _DOWNLOAD_CSP})
            return
        self._serve(method="POST", body=bytes(body))

    def _serve(self, head=False, *, method="GET", body=b""):
        status, payload, headers = self.server.service.response(self.headers, self.path, method=method, body=body)
        self._write(status, payload, headers, head=head)

    def _write(self, status, payload, headers, *, head=False):
        self.close_connection = True
        self.send_response_only(status)
        for name, value in {**_COMMON_HEADERS, **headers}.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        if not head:
            self.wfile.write(payload)


class DeliveryService:
    """The trusted host broker owns ephemeral links and bounded source receipts."""

    def __init__(self, *, port_file=None, port=0):
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Invalid loopback preview port")
        self._port_file = Path(port_file) if port_file is not None else None
        self._port = port
        self._lock = Lock()
        self._publications: dict[str, _Publication] = {}
        self._listener = None
        self._thread = None
        self._closed = False

    def _purge(self, current):
        expired = [token for token, item in self._publications.items() if item.expires <= current]
        for token in expired:
            del self._publications[token]

    def _start_listener(self):
        path = self._port_file
        port = self._port
        stored = False
        if path is not None:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                pass
            except OSError:
                raise RuntimeError("Could not read the retained local preview port") from None
            else:
                with os.fdopen(fd, "rb") as receipt:
                    info = os.fstat(receipt.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                        raise RuntimeError("Invalid preview port file")
                    value = receipt.read(7)
                if not re.fullmatch(rb"[1-9][0-9]{0,4}\n", value) or int(value) > 65535:
                    raise RuntimeError("Invalid preview port file")
                if port and port != int(value):
                    raise RuntimeError("The configured preview port differs from the retained port")
                port = int(value)
                stored = True
        try:
            listener = _Listener(self, port) if port else _Listener(self)
        except OSError:
            raise RuntimeError("Could not bind the retained local preview port") from None
        try:
            if path is not None and not stored:
                with NamedTemporaryFile(dir=path.parent) as receipt:
                    receipt.write(f"{listener.server_port}\n".encode("ascii"))
                    receipt.flush()
                    os.fsync(receipt.fileno())
                    os.link(receipt.name, path)
        except BaseException:
            listener.server_close()
            raise
        return listener

    def _register(self, *publications):
        with self._lock:
            if self._closed:
                raise RuntimeError("Project delivery listener is closed")
            self._purge(time.monotonic())
            active = (*self._publications.values(), *publications)
            if sum(not item.attached for item in active) > MAX_PUBLICATIONS:
                raise DeliveryCapacityError("Active delivery limit reached")
            if sum(item.resident_bytes for item in active) > MAX_PUBLICATION_BYTES:
                raise DeliveryCapacityError("Active delivery byte limit reached")
            if self._listener is None:
                self._listener = self._start_listener()
                self._thread = Thread(target=self._listener.serve_forever, daemon=True, name="relay-preview")
                self._thread.start()
            tokens = tuple(secrets.token_urlsafe(32) for _ in publications)
            self._publications.update(zip(tokens, publications, strict=True))
            return f"http://127.0.0.1:{self._listener.server_port}", tokens

    @staticmethod
    def _receipt(publication):
        return {"artifact_id": publication.id, "bytes": len(publication.payload),
                "sha256": sha256(publication.payload).hexdigest(), "expires_seconds": PREVIEW_SECONDS}

    def publish(self, project, snapshot, entry="index.html", *, screenshot=None, service=None,
                service_browser=False, isolated_storage=False, storage_scope=None, checked_path=None):
        files = _snapshot_files(snapshot)
        if entry is not None and (not _safe_path(entry) or PurePosixPath(entry).suffix.lower() not in {".html", ".htm"}):
            raise ValueError("Preview entry must name a relative HTML document")
        # If the build entry is in dist/, limit the visible preview tree to that directory.
        prefix = entry.rpartition("/")[0] if entry else ""
        directory = prefix + "/" if prefix else ""
        query_suffix = ""
        if checked_path is not None:
            entry = checked_document(files, entry, checked_path)
            if entry and (query := urlsplit(checked_path).query):
                query_suffix = "?" + query
        preview = {}
        if entry in files and not preview_asset_error(files, directory, [entry]):
            for name, data in files.items():
                if (name.startswith(directory) and not any(part.startswith(".") for part in name.split("/"))
                        and PurePosixPath(name).suffix.lower() in _PREVIEW_TYPES):
                    preview[name] = data
        expires = time.monotonic() + PREVIEW_SECONDS
        if isinstance(service, DeferredService):
            expires = service.deadline
        elif service is not None:
            expires = min(expires, service.deadline)
        image = self._image(project, screenshot, expires, attached=True) if screenshot is not None else None
        publication = _Publication(project, secrets.token_hex(16), expires,
                                   _zip(files), preview, entry if entry in preview else None, query_suffix=query_suffix,
                                   service=service, service_browser=service_browser,
                                   isolated_storage=isolated_storage and service is None, storage_scope=storage_scope)
        try:
            origin, tokens = self._register(publication, image) if image else self._register(publication)
        except DeliveryCapacityError as error:
            error.receipt = {**self._receipt(publication), "files": len(files), "expires_seconds": 0,
                             "status": "waiting_for_delivery", "preview_url": None, "download_url": None}
            raise
        token = tokens[0]
        result = {**self._receipt(publication), "files": len(files),
                  "download_url": f"{origin}/d/{token}/project.zip",
                  "preview_url": f"{origin}/p/{token}/" if publication.entry or service else None}
        if service is not None:
            result["service"] = self._service_status(publication)
            if isinstance(service, DeferredService):
                result["expires_seconds"] = result["service"]["expires_seconds"]
        if image:
            result["screenshot"] = self._image_receipt(origin, tokens[1], image)
        return result

    @staticmethod
    def _image(project, png, expires, *, attached=False):
        if type(png) is not bytes or not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > MAX_SCREENSHOT_BYTES:
            raise ValueError("Browser screenshot is missing or exceeds the delivery limit")
        return _Publication(project, secrets.token_hex(16), expires, png, {}, None, screenshot=True, attached=attached)

    def _image_receipt(self, origin, token, publication):
        return {**self._receipt(publication), "screenshot_url": f"{origin}/s/{token}/preview.png"}

    def publish_screenshot(self, project, png):
        publication = self._image(project, png, time.monotonic() + PREVIEW_SECONDS)
        origin, (token,) = self._register(publication)
        return self._image_receipt(origin, token, publication)

    @staticmethod
    def _service_status(item):
        pending = isinstance(item.service, DeferredService)
        service = item.service.service if pending else item.service
        browser = service.browser_page if pending and service else item.service_browser
        expires = min(item.expires, service.deadline) if service else item.expires
        return {
            "status": ("running" if service else
                       "waiting_for_capacity" if item.service.waiting_for_capacity else "ready_to_start"),
            "transport": "browser_loopback" if browser else "private_loopback",
            "methods": ["GET", "POST"],
            "expires_seconds": max(0, int(expires - time.monotonic())),
            "runtime_state": service.state_mode if service else "pending",
        }

    def private_link_status(self, url):
        path = urlsplit(url).path
        match = re.fullmatch(r"/p/([A-Za-z0-9_-]{43})/", path)
        if match is None:
            return None
        with self._lock:
            item = self._publications.get(match[1])
            if item and time.monotonic() < item.expires and item.service and item.service.available:
                return self._service_status(item)
        return None

    @staticmethod
    def _browser_runtime(item):
        if isinstance(item.service, DeferredService):
            service = item.service.service
            return service if service and service.browser_page and item.service.available else None
        return item.service if item.service_browser else None

    def close(self):
        with self._lock:
            self._closed = True
            services = [item.service for item in self._publications.values() if item.service is not None]
            self._publications.clear()
            listener, thread = self._listener, self._thread
            self._listener = self._thread = None
        if listener is not None:
            listener.shutdown()
            listener.server_close()
            thread.join(timeout=2)
        for service in services:
            service.close()

    def response(self, headers, target, *, method="GET", body=b""):
        missing = (404, b"Delivery unavailable\n", {"Content-Type": "text/plain; charset=utf-8",
                                                 "Content-Security-Policy": _DOWNLOAD_CSP})
        with self._lock:
            if self._listener is None:
                return missing
            port = self._listener.server_port
            origin = f"http://127.0.0.1:{port}"
            if ("Transfer-Encoding" in headers or method not in {"GET", "HEAD", "POST"}
                    or method in {"GET", "HEAD"} and headers.get_all("Content-Length", ["0"]) != ["0"]):
                return missing
            if len(target) > 2048:
                return missing
            self._purge(time.monotonic())
            hosts = headers.get_all("Host")
            shared_host = hosts == [f"127.0.0.1:{port}"]
            separate = None
            storage_token = None
            if not shared_host:
                storage_target = re.match(r"^/([A-Za-z0-9_-]{43})/content/", target)
                if storage_target:
                    token = storage_target[1]
                    item = self._publications.get(token)
                    if (item and item.isolated_storage and item.entry
                            and hosts == [_service_host(item.storage_scope or token, port)]):
                        separate, storage_token = item, token
                if separate is None:
                    separate = next((item for token, item in self._publications.items()
                                     if not item.isolated_storage and hosts == [_service_host(token, port)]), None)
        if not shared_host:
            if separate is None:
                return missing
            child_origin = f"http://{hosts[0]}"
            if storage_token:
                return self._storage_asset(separate, origin, child_origin, storage_token, headers, method, target, missing)
            browser_service = self._browser_runtime(separate)
            if browser_service is None:
                return missing
            return self._browser_service_response(browser_service, origin, child_origin,
                                                  headers, method, target, body, missing)
        with self._lock:
            try:
                parsed = urlsplit(target)
                if parsed.scheme or parsed.netloc or parsed.fragment:
                    return missing
                path = unquote(parsed.path, errors="strict")
            except (UnicodeError, ValueError):
                return missing
            match = re.fullmatch(r"/(p|d|s)/([A-Za-z0-9_-]{43})/(.*)", path)
            if match is None:
                return missing
            kind, token, name = match.groups()
            item = self._publications.get(token)
            if item is None:
                return missing
        if kind == "d" and not item.screenshot and name == "project.zip":
            if method == "POST":
                return missing
            return 200, item.payload, {"Content-Type": "application/zip", "Content-Security-Policy": _DOWNLOAD_CSP,
                                      "Content-Disposition": "attachment; filename=relay-project.zip"}
        if kind == "s" and item.screenshot and name == "preview.png":
            if method == "POST":
                return missing
            return 200, item.payload, {"Content-Type": "image/png", "Content-Security-Policy": _DOWNLOAD_CSP,
                                      "Content-Disposition": "attachment; filename=relay-preview.png"}
        if kind == "p" and item.service is not None:
            service = item.service
            if not service.available:
                return missing
            if isinstance(service, DeferredService):
                if service.service is None:
                    destination = headers.get("Sec-Fetch-Dest")
                    cross_site = headers.get("Sec-Fetch-Site") == "cross-site"
                    if (method != "GET" or parsed.path != f"/p/{token}/" or parsed.query
                            or destination not in (None, "document")
                            or cross_site and not (destination == "document" and headers.get("Sec-Fetch-User") == "?1")
                            or headers.get_all("Origin") not in (None, [origin])):
                        return missing
                    try:
                        active = service.activate()
                    except (ExecutionError, RuntimeError):
                        return 503, b"Preview could not start. Reopen it in Relay.\n", {
                            "Content-Type": "text/plain; charset=utf-8", "Content-Security-Policy": _DOWNLOAD_CSP,
                        }
                    if active is None:
                        return self._waiting_page()
                else:
                    active = service.service
                service = active
                service_browser = service.browser_page
            else:
                service_browser = item.service_browser
            if service_browser and not name and method != "POST":
                frame_origin = f"http://{_service_host(token, port)}"
                start = escape(frame_origin + service.start_path, quote=True)
                return self._preview_frame(start, frame_origin, "allow-scripts allow-same-origin allow-forms",
                                           referrer_origin=True)
            if method == "HEAD":
                return 405, b"", {"Allow": "GET, POST", "Content-Security-Policy": _DOWNLOAD_CSP}
            # Route by decoded token, but preserve percent-encoded upstream path
            # segments so the same target reaches the checked application.
            prefix = f"/p/{token}/"
            if not parsed.path.startswith(prefix):
                return missing
            target = parsed.path[len(prefix):]
            target = "/" + target if target else service.start_path
            if parsed.query:
                target = target.partition("?")[0] + "?" + parsed.query
            return self._service_response(service, origin, headers, method, target, body, missing)
        if kind != "p" or item.entry is None or method == "POST":
            return missing
        entry = escape(quote(item.entry, safe="/") + item.query_suffix, quote=True)
        if item.isolated_storage:
            if name:
                return missing
            allowed = f"http://{_service_host(item.storage_scope or token, port)}/{token}/content/"
            return self._preview_frame(allowed + entry, allowed, "allow-scripts allow-same-origin")
        allowed = f"{origin}/p/{token}/content/"
        if name == "":
            return self._preview_frame(f"content/{entry}", allowed, "allow-scripts")
        if not name.startswith("content/"):
            return missing
        asset = name[len("content/"):]
        payload = item.preview.get(asset)
        if payload is None:
            return missing
        kind = _PREVIEW_TYPES[PurePosixPath(asset).suffix.lower()]
        if kind.startswith("text/html") and headers.get("Sec-Fetch-Dest") != "iframe":
            return missing
        # The outer iframe owns top-level navigation. This policy independently restricts
        # generated assets and keeps access to this origin opaque even inside that frame.
        headers = {"Content-Type": kind, "Cross-Origin-Resource-Policy": "cross-origin",
                   "Content-Security-Policy": preview_content_policy(allowed, origin)}
        if not kind.startswith("text/html"):
            # ES modules and fonts in the opaque frame use its serialized null origin.
            headers["Access-Control-Allow-Origin"] = "null"
        return 200, payload, headers

    @staticmethod
    def _storage_asset(item, parent, child_origin, token, headers, method, target, missing):
        if method not in {"GET", "HEAD"}:
            return missing
        try:
            parsed = urlsplit(target)
            path = unquote(parsed.path, errors="strict")
        except (UnicodeError, ValueError):
            return missing
        prefix = f"/{token}/content/"
        if parsed.scheme or parsed.netloc or parsed.fragment or not path.startswith(prefix):
            return missing
        asset = path.removeprefix(prefix)
        payload = item.preview.get(asset)
        if payload is None:
            return missing
        content_type = _PREVIEW_TYPES[PurePosixPath(asset).suffix.lower()]
        html = content_type.startswith("text/html")
        if html and headers.get("Sec-Fetch-Dest") != "iframe":
            return missing
        return 200, payload, {
            "Content-Type": content_type,
            "Cross-Origin-Resource-Policy": "cross-origin" if html else "same-origin",
            "Content-Security-Policy": preview_content_policy(
                f"{child_origin}{prefix}", parent, isolated_storage=True,
            ),
        }

    @staticmethod
    def _waiting_page():
        payload = (b'<!doctype html><html lang="en"><meta charset="utf-8">'
                   b'<meta name="viewport" content="width=device-width, initial-scale=1">'
                   b'<meta http-equiv="refresh" content="5"><title>Waiting for preview</title>'
                   b'<h1>Waiting for a preview slot</h1>'
                   b'<p>The build passed verification. This page retries every five seconds.</p></html>')
        return 503, payload, {"Content-Type": "text/html; charset=utf-8", "Retry-After": "5",
                              "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"}

    @staticmethod
    def _preview_frame(source, allowed, sandbox, *, referrer_origin=False):
        referrer = ' referrerpolicy="origin"' if referrer_origin else ""
        outer = ('<!doctype html><html lang="en"><meta charset="utf-8">'
                 '<meta name="viewport" content="width=device-width, initial-scale=1">'
                 '<title>Relay local preview</title><style>body{margin:0}iframe{display:block;'
                 'width:100%;height:100dvh;border:0}</style>'
                 f'<iframe title="Generated project preview" sandbox="{sandbox}" src="{source}"{referrer}>'
                 '</iframe></html>').encode()
        return 200, outer, {"Content-Type": "text/html; charset=utf-8",
                            "Content-Security-Policy": ("default-src 'none'; style-src 'unsafe-inline'; "
                                f"frame-src {allowed}; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")}

    @staticmethod
    def _browser_service_response(service, parent, origin, headers, method, target, body, missing):
        destination = headers.get("Sec-Fetch-Dest")
        site = headers.get("Sec-Fetch-Site")
        if (not service.available or method == "HEAD" or destination in {None, "document"}
                or site != "same-origin" and not (
                    site == "cross-site" and destination == "iframe" and method == "GET"
                    and target == service.start_path and headers.get_all("Referer") == [parent + "/"]
                )
                or headers.get_all("Origin") not in (None, [origin])
                or method == "POST" and headers.get_all("Origin") != [origin]):
            return missing
        form = method == "POST" and headers.get_all("Content-Type") == [_FORM_MEDIA]
        try:
            local_target(target)
            if method == "POST":
                if not 1 <= len(body) <= REQUEST_LIMIT:
                    raise ValueError
                if form and destination == "iframe":
                    body.decode("ascii", errors="strict")
                elif not form and headers.get_all("Content-Type") == ["application/json"]:
                    validate_json(body)
                else:
                    raise ValueError
        except (TypeError, ValueError, UnicodeError, RecursionError):
            return missing
        try:
            status, payload, media = service.request(method, target, body, browser=True, **({"form": True} if form else {}))
        except RuntimeError:
            return 503, b"Private service unavailable\n", {"Content-Security-Policy": _DOWNLOAD_CSP}
        if status == 303:
            return status, b"", {"Location": local_target(media), "Content-Security-Policy": _DOWNLOAD_CSP}
        content_type = _SERVICE_BROWSER_TYPES.get(media, "text/plain; charset=utf-8")
        if media == "application/json":
            content_type = "application/json"
        if media == "text/html" and destination != "iframe":
            return missing
        return status, payload, {
            "Content-Type": content_type,
            "Referrer-Policy": "same-origin",
            "Cross-Origin-Resource-Policy": "cross-origin" if destination == "iframe" else "same-origin",
            "Content-Security-Policy": (
                "default-src 'none'; sandbox allow-scripts allow-same-origin allow-forms; "
                "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                f"img-src 'self' data:; font-src 'self'; frame-ancestors {parent}; "
                "base-uri 'none'; form-action 'self'; connect-src 'self'; worker-src 'none'"
            ),
        }

    @staticmethod
    def _service_response(service, origin, headers, method, target, body, missing):
        if (headers.get_all("Origin") not in (None, [origin])
                or headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none")):
            return missing
        policy = {"Content-Type": "text/plain; charset=utf-8", "Content-Security-Policy": _DOWNLOAD_CSP}
        try:
            local_target(target)
            if method == "POST":
                if not 1 <= len(body) <= REQUEST_LIMIT or headers.get_all("Content-Type") != ["application/json"]:
                    raise ValueError
                validate_json(body)
        except (TypeError, ValueError, UnicodeError, RecursionError):
            return 400, b"Invalid private API request\n", policy
        try:
            status, payload, media = service.request(method, target, body)
        except RuntimeError:
            return 503, b"Private service unavailable\n", policy
        return status, payload, {**policy, "Content-Type": media}

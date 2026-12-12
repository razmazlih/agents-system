"""Generate a standalone Python adapter for a local append form."""


def render_python_form(page: str, fields: tuple[str, ...], *, persistent: bool = False) -> str:
    if page.count("<!--entries-->") != 1:
        raise ValueError("The form page needs exactly one entries placeholder")
    if not 1 <= len(fields) <= 2 or len(set(fields)) != len(fields) or set(fields) - {"name", "note", "message"}:
        raise ValueError("Invalid append form fields")
    page_lines = "\n".join(f"    {line!r}" for line in page.splitlines(keepends=True))
    storage = _SQLITE if persistent else _MEMORY
    return f"""from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
from urllib.parse import parse_qs

PAGE = (
{page_lines}
)
FIELDS = {fields!r}
PERSISTENT = {persistent!r}
""" + storage + _SERVER


_MEMORY = """
entries = []


def load_entries():
    return entries


def insert_entry(entry):
    entries.append(entry)
"""


_SQLITE = """
import os
import sqlite3

db = sqlite3.connect(os.environ.get("RELAY_SERVICE_STATE", "entries.sqlite3"))
with db:
    db.execute("CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")


def load_entries():
    return [json.loads(row[0]) for row in db.execute("SELECT value FROM entries ORDER BY id")]


def insert_entry(entry):
    with db:
        db.execute("INSERT INTO entries (value) VALUES (?)", (json.dumps(entry),))
"""


_SERVER = r"""
MAX_FORM_BYTES = 4096
MAX_PAGE_BYTES = 32 * 1024


def render_page(entries):
    rows = ("<li>" + ": ".join(escape(entry[field]) for field in FIELDS) + "</li>" for entry in entries)
    return PAGE.replace("<!--entries-->", "".join(rows)).encode("utf-8")


class FormHandler(BaseHTTPRequestHandler):
    timeout = 3

    def send_payload(self, status, payload, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def send_json(self, status, value):
        self.send_payload(status, json.dumps(value).encode("utf-8"), "application/json")

    def do_GET(self):
        if self.path == "/":
            self.send_payload(200, render_page(load_entries()), "text/html; charset=utf-8")
        elif PERSISTENT and self.path == "/api/entries":
            self.send_json(200, {"entries": load_entries()})
        else:
            self.send_error(404)

    def do_POST(self):
        api = PERSISTENT and self.path == "/api/entries"
        if not api and self.path != "/":
            self.send_error(404)
            return
        content_type = "application/json" if api else "application/x-www-form-urlencoded"
        if (len(self.headers.get_all("Content-Type", [])) != 1
                or self.headers.get_content_type() != content_type
                or self.headers.get_content_charset("utf-8") != "utf-8"):
            self.send_error(415)
            return
        sizes = self.headers.get_all("Content-Length", [])
        if ("Transfer-Encoding" in self.headers or len(sizes) != 1
                or not re.fullmatch(r"[0-9]{1,5}", sizes[0])):
            self.send_error(400)
            return
        size = int(sizes[0])
        if not 1 <= size <= MAX_FORM_BYTES:
            self.send_error(413 if size else 400)
            return
        try:
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError("Incomplete request")
            entry = json.loads(body.decode("utf-8")) if api else self.read_form(body)
            if not isinstance(entry, dict) or entry.keys() != set(FIELDS) or any(
                    not isinstance(text, str) or not text.strip() for text in entry.values()):
                raise ValueError("Missing or invalid field")
            page = render_page([*load_entries(), entry])
        except (OSError, ValueError, RecursionError):
            self.send_error(400)
            return
        if len(page) > MAX_PAGE_BYTES:
            self.send_error(413)
            return
        insert_entry(entry)
        if api:
            self.send_json(201, entry)
        else:
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Content-Length", "0")
            self.end_headers()

    def read_form(self, body):
        if re.search(rb"%(?![0-9a-fA-F]{2})", body):
            raise ValueError("Malformed form body")
        values = parse_qs(body.decode("ascii"), keep_blank_values=True, strict_parsing=True,
                          max_num_fields=len(FIELDS), encoding="utf-8", errors="strict")
        if any(len(value) != 1 for value in values.values()):
            raise ValueError("Repeated form field")
        return {field: value[0] for field, value in values.items()}


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1", 4173), FormHandler) as server:
        try:
            server.serve_forever()
        finally:
            if PERSISTENT:
                db.close()
"""

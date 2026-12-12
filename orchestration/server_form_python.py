"""Generate a standalone Python adapter for a local append form."""


def render_python_form(page: str, fields: tuple[str, ...], *, persistent: bool = False, rename: str = "") -> str:
    if page.count("<!--entries-->") != 1:
        raise ValueError("The form page needs exactly one entries placeholder")
    if not 1 <= len(fields) <= 2 or len(set(fields)) != len(fields) or set(fields) - {"name", "note", "message"}:
        raise ValueError("Invalid append form fields")
    if rename and (not persistent or fields != ("name",)):
        raise ValueError("Renaming requires a persistent name-only list")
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
RENAME = {rename!r}
""" + storage + _SERVER


_MEMORY = """
entries = []


def load_rows():
    return list(enumerate(entries, 1))


def insert_entry(entry):
    entries.append(entry)
"""


_SQLITE = """
import os
import sqlite3

db = sqlite3.connect(os.environ.get("RELAY_SERVICE_STATE", "entries.sqlite3"))
with db:
    db.execute("CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")


def load_rows():
    return [(row_id, json.loads(value)) for row_id, value in db.execute("SELECT id, value FROM entries ORDER BY id")]


def insert_entry(entry):
    with db:
        db.execute("INSERT INTO entries (value) VALUES (?)", (json.dumps(entry),))


def rename_entry(row_id, entry):
    with db:
        db.execute("UPDATE entries SET value=? WHERE id=?", (json.dumps(entry), row_id))
"""


_SERVER = r"""
MAX_FORM_BYTES = 4096
MAX_PAGE_BYTES = 32 * 1024


def render_row(row_id, entry):
    text = ": ".join(escape(entry[field]) for field in FIELDS)
    if not RENAME:
        return "<li>" + text + "</li>"
    return (
        f'<li><span class="entry-name">{text}</span>'
        f'<form method="post" action="/rename/{row_id}">'
        f'<label for="rename-{row_id}">New name for {text}</label>'
        f'<input id="rename-{row_id}" name="name" maxlength="256" required>'
        f'<button type="submit">{escape(RENAME)}</button></form></li>'
    )


def render_page(rows):
    return PAGE.replace("<!--entries-->", "".join(render_row(*row) for row in rows)).encode("utf-8")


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
            self.send_payload(200, render_page(load_rows()), "text/html; charset=utf-8")
        elif PERSISTENT and self.path == "/api/entries":
            self.send_json(200, {"entries": [entry for _, entry in load_rows()]})
        else:
            self.send_error(404)

    def do_POST(self):
        target = re.fullmatch(r"/(rename|api/entries)/([1-9][0-9]{0,18})", self.path) if RENAME else None
        api = PERSISTENT and (self.path == "/api/entries" or target and target[1] == "api/entries")
        row_id = int(target[2]) if target else None
        if not api and not target and self.path != "/":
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
            rows = load_rows()
            if row_id is not None:
                if not any(key == row_id for key, _ in rows):
                    self.send_error(404)
                    return
                updated = [(key, entry if key == row_id else value) for key, value in rows]
            else:
                updated = [*rows, ((rows[-1][0] + 1) if rows else 1, entry)]
            page = render_page(updated)
        except (OSError, ValueError, RecursionError):
            self.send_error(400)
            return
        if len(page) > MAX_PAGE_BYTES:
            self.send_error(413)
            return
        if row_id is None:
            insert_entry(entry)
        else:
            rename_entry(row_id, entry)
        if api:
            self.send_json(201 if row_id is None else 200, entry)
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

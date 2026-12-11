"""Generate a standalone Python adapter for a local append form."""


def render_python_form(page: str, fields: tuple[str, ...]) -> str:
    if page.count("<!--entries-->") != 1:
        raise ValueError("The form page needs exactly one entries placeholder")
    if not 1 <= len(fields) <= 2 or len(set(fields)) != len(fields) or set(fields) - {"name", "note", "message"}:
        raise ValueError("Invalid append form fields")
    page_lines = "\n".join(f"    {line!r}" for line in page.splitlines(keepends=True))
    return f"""from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import re
from urllib.parse import parse_qs

PAGE = (
{page_lines}
)
FIELDS = {fields!r}
""" + r"""
MAX_FORM_BYTES = 4096
MAX_PAGE_BYTES = 32 * 1024
entries = []


def render_page(rows):
    return PAGE.replace("<!--entries-->", "".join(rows)).encode("utf-8")


class FormHandler(BaseHTTPRequestHandler):
    timeout = 3

    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        payload = render_page(entries)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        if self.path != "/":
            self.send_error(404)
            return
        if (len(self.headers.get_all("Content-Type", [])) != 1
                or self.headers.get_content_type() != "application/x-www-form-urlencoded"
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
            if len(body) != size or re.search(rb"%(?![0-9a-fA-F]{2})", body):
                raise ValueError("Malformed form body")
            values = parse_qs(body.decode("ascii"), keep_blank_values=True, strict_parsing=True,
                              max_num_fields=len(FIELDS), encoding="utf-8", errors="strict")
            if values.keys() != set(FIELDS) or any(len(values[field]) != 1 or not values[field][0].strip()
                                                   for field in FIELDS):
                raise ValueError("Missing or invalid form field")
        except (OSError, ValueError):
            self.send_error(400)
            return

        row = "<li>" + ": ".join(escape(values[field][0]) for field in FIELDS) + "</li>"
        if len(render_page([*entries, row])) > MAX_PAGE_BYTES:
            self.send_error(413)
            return
        entries.append(row)

        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Content-Length", "0")
        self.end_headers()


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1", 4173), FormHandler) as server:
        server.serve_forever()
"""

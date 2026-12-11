"""Render a dependency-free Node server for a typed append form."""

import json


def render_node_form(page: str, fields: tuple[str, ...]) -> str:
    constants = (
        f"const page = {json.dumps(page, ensure_ascii=False)};\n"
        f"const fieldNames = {json.dumps(fields)};\n"
    )
    return '"use strict";\n\nconst http = require("node:http");\n' + constants + r"""

const requestLimit = 4096;
const valueLimit = 256;
const entryMarker = "<!--entries-->";
const entryBytesLimit = 32768 - Buffer.byteLength(page.replace(entryMarker, ""));
const utf8 = new TextDecoder("utf-8", {fatal: true, ignoreBOM: true});
const entries = [];
let entryBytes = 0;

function respond(response, status, body, contentType = "text/plain; charset=utf-8") {
  response.writeHead(status, {
    "Content-Type": contentType,
    "Content-Length": Buffer.byteLength(body),
    "Connection": "close",
  });
  response.end(body);
}

function decodeField(value) {
  return decodeURIComponent(value.replace(/\+/g, " "));
}

function parseForm(chunks) {
  const fields = new Map();
  for (const pair of utf8.decode(Buffer.concat(chunks)).split("&")) {
    const separator = pair.indexOf("=");
    if (separator < 1) throw new Error("Missing form field");
    const name = decodeField(pair.slice(0, separator));
    const value = decodeField(pair.slice(separator + 1));
    if (!fieldNames.includes(name) || fields.has(name) || !value.trim() || value.length > valueLimit) {
      throw new Error("Invalid form field");
    }
    fields.set(name, value);
  }
  if (fields.size !== fieldNames.length) throw new Error("Missing form field");
  return fieldNames.map(name => fields.get(name));
}

function escapeHtml(value) {
  const entities = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"};
  return value.replace(/[&<>"']/g, character => entities[character]);
}

function appendEntry(request, response) {
  const media = (request.headers["content-type"] || "").split(";", 1)[0].trim().toLowerCase();
  if (media !== "application/x-www-form-urlencoded") {
    request.resume();
    respond(response, 415, "Expected a URL-encoded form");
    return;
  }
  const chunks = [];
  let size = 0;
  request.on("data", chunk => {
    size += chunk.length;
    if (size <= requestLimit) chunks.push(chunk);
    else if (!response.headersSent) respond(response, 413, "Form is too large");
  });
  request.on("error", () => {
    if (!response.headersSent) respond(response, 400, "Unreadable form");
  });
  request.on("end", () => {
    if (response.headersSent) return;
    let row;
    try {
      row = "<li>" + parseForm(chunks).map(escapeHtml).join(": ") + "</li>";
    } catch {
      respond(response, 400, "Invalid form");
      return;
    }
    const bytes = Buffer.byteLength(row);
    if (entryBytes + bytes > entryBytesLimit) {
      respond(response, 413, "Entry limit reached");
      return;
    }
    entries.push(row);
    entryBytes += bytes;
    response.writeHead(303, {"Location": "/", "Content-Length": "0", "Connection": "close"});
    response.end();
  });
}

const server = http.createServer({requestTimeout: 5000, headersTimeout: 5000}, (request, response) => {
  if (request.url !== "/") {
    respond(response, 404, "Not found");
  } else if (request.method === "GET") {
    const body = page.replace(entryMarker, () => entries.join(""));
    respond(response, 200, body, "text/html; charset=utf-8");
  } else if (request.method === "POST") {
    appendEntry(request, response);
  } else {
    response.setHeader("Allow", "GET, POST");
    respond(response, 405, "Method not allowed");
  }
});
server.listen(4173, "127.0.0.1");
"""

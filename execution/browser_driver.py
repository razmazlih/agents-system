"""Trusted stdlib Chromium driver executed only inside a disposable sandbox."""


from .delivery import preview_content_policy


_STATIC_ORIGIN = "http://127.0.0.1:4173"
_STATIC_POLICY = preview_content_policy(_STATIC_ORIGIN + "/", _STATIC_ORIGIN)
BROWSER_DRIVER = f"STATIC_PREVIEW_POLICY = {_STATIC_POLICY!r}\n" + r'''
import base64
import ctypes
import fcntl
import hashlib
import http.client
import json
import os
import re
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


ORIGIN = "http://127.0.0.1:4173"
HEIGHT = 800
PRIVATE_INPUT_CHECKS = ("expect_value_exact", "expect_checked")


def script_diagnostic(details):
    # Never copy an exception message, URL, stack, argument or field into
    # the receipt. The host can match the path digest only to staged source.
    kind = (details.get("exception") or {}).get("className")
    if kind not in ("Error", "TypeError", "ReferenceError", "RangeError", "SyntaxError"):
        return None
    frame = ((details.get("stackTrace") or {}).get("callFrames") or [{}])[0]
    url = frame.get("url") or details.get("url") or ""
    line = frame.get("lineNumber", details.get("lineNumber"))
    if not url.startswith(ORIGIN + "/") or type(line) is not int or not 0 <= line < 60000:
        return None
    path = url[len(ORIGIN) + 1:] or "index.html"
    if (not re.fullmatch(r"[a-zA-Z0-9_./-]{1,160}", path)
            or any(part in {"", ".", ".."} for part in path.split("/"))):
        return None
    return {"kind": kind, "line": line + 1, "path_id": hashlib.sha256(path.encode()).hexdigest()}
EVIDENCE = Path("/tmp/relay-controller/browser-evidence")
EXACT_TEXT = r"""
var visible = element => element && element.checkVisibility({
    opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true
});
var reachable = element => {
    if (!visible(element) || element.closest('[inert]')) return false;
    element.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
    const {x, y, width, height} = element.getBoundingClientRect();
    return width > 0 && height > 0 && element.contains(document.elementFromPoint(
        (Math.max(0, x) + Math.min(innerWidth, x + width)) / 2,
        (Math.max(0, y) + Math.min(innerHeight, y + height)) / 2));
};
var renderedText = element => {
    // Keep DOM whitespace and the existing list contract, but never count
    // script source, hidden descendants or an opacity-zero decoy as output.
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    const parts = [];
    for (let node; (node = walker.nextNode());) {
        let box = node.parentElement;
        while (box && getComputedStyle(box).display === 'contents') box = box.parentElement;
        if (!visible(box)) continue;
        if (node.data.trim()) {
            range.selectNodeContents(node);
            const rect = range.getBoundingClientRect();
            if (!rect.width || !rect.height) continue;
            for (; box; box = box.parentElement) {
                const style = getComputedStyle(box);
                const clipped = axis => ['hidden', 'clip'].includes(style[axis]);
                if (!clipped('overflowX') && !clipped('overflowY')) continue;
                const bounds = box.getBoundingClientRect();
                if ((clipped('overflowY') && (!bounds.height || rect.bottom <= bounds.top || rect.top >= bounds.bottom)) ||
                    (clipped('overflowX') && (!bounds.width || rect.right <= bounds.left || rect.left >= bounds.right)))
                    break;
            }
            if (box) continue;
        }
        parts.push(node.data);
    }
    return parts.join('');
};
var exactText = (element, expected) => {
    if (!visible(element)) return null;
    const raw = renderedText(element).trim();
    if (!expected.includes('\n') || !element.matches('ul, ol')) return raw;
    const nodes = Array.from(element.childNodes).filter(node =>
        (node.nodeType === Node.ELEMENT_NODE && visible(node)) ||
        (node.nodeType === Node.TEXT_NODE && node.textContent.trim()));
    if (!nodes.every(node => node.nodeName === 'LI')) return raw;
    const rows = nodes.map(node => renderedText(node).trim()).join('\n');
    return raw === expected ? raw : rows;
};
"""
CHROMIUM = ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
            "/opt/google/chrome/chrome")
STATIC_SERVER = """
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
import sys

class Server(HTTPServer):
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(1.5)
        return connection, address

class PreviewHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Content-Security-Policy", sys.argv[2])
        self.send_header("Cross-Origin-Resource-Policy", "cross-origin")
        self.send_header("Access-Control-Allow-Origin", "null")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

handler = partial(PreviewHandler, directory=sys.argv[1])
with Server(('127.0.0.1', 4173), handler) as server:
    server.serve_forever()
"""


class BrowserError(RuntimeError):
    pass


def pipe():
    original = os.pipe()
    try:
        return tuple(fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10) for fd in original)
    finally:
        for fd in original:
            os.close(fd)


def save_preview(data):
    fd = os.open(EVIDENCE / "preview.png", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


class Chrome:
    def __init__(self, executable, profile, deadline):
        source, self.writer = pipe()
        self.reader, output = pipe()
        self.deadline = deadline
        self.buffer = b""
        self.sequence = 0
        self.documents = {}
        self.script_error = None
        self.page = None
        self.frame = None
        self.context = None
        self.pid = None
        # A spare renderer and unreaped Chromium children can exhaust the sandbox PID cap.
        args = [executable, "--headless=new", "--no-sandbox", "--disable-gpu",
                "--disable-dev-shm-usage", "--no-first-run", "--no-default-browser-check",
                "--disable-extensions", "--disable-background-networking", "--no-proxy-server",
                "--renderer-process-limit=2", "--remote-debugging-pipe",
                "--user-data-dir=" + profile, "about:blank"]
        try:
            with open(os.devnull, "wb") as null:
                ops = [(os.POSIX_SPAWN_DUP2, null.fileno(), 1), (os.POSIX_SPAWN_DUP2, null.fileno(), 2),
                       (os.POSIX_SPAWN_DUP2, source, 3), (os.POSIX_SPAWN_DUP2, output, 4)]
                ops.extend((os.POSIX_SPAWN_CLOSE, fd) for fd in (source, output, self.writer, self.reader))
                self.pid = os.posix_spawn(executable, args, os.environ, file_actions=ops, setpgroup=0)
            os.set_blocking(self.reader, False)
            os.set_blocking(self.writer, False)
        except BaseException:
            self.close()
            raise
        finally:
            os.close(source)
            os.close(output)

    def close(self):
        os.close(self.reader)
        os.close(self.writer)
        if self.pid is not None:
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(self.pid, 0)
            while True:
                try:
                    os.waitpid(-self.pid, 0)
                except ChildProcessError:
                    break

    def _timeout(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise BrowserError("browser_timeout")
        return remaining

    def _next(self):
        while b"\0" not in self.buffer:
            ready, _, _ = select.select([self.reader], [], [], self._timeout())
            if not ready:
                raise BrowserError("browser_timeout")
            data = os.read(self.reader, 65536)
            if not data:
                raise BrowserError("browser_exited")
            self.buffer += data
            if len(self.buffer) > 3 * 1024 * 1024:
                raise BrowserError("browser_output_limit")
        payload, self.buffer = self.buffer.split(b"\0", 1)
        return json.loads(payload)

    def call(self, method, params=None, *, browser=False, tolerate_context=False):
        self.sequence += 1
        request = {"id": self.sequence, "method": method, "params": params or {}}
        if self.page and not browser:
            request["sessionId"] = self.page
        data = memoryview(json.dumps(request, ensure_ascii=True).encode() + b"\0")
        while data:
            _, ready, _ = select.select([], [self.writer], [], self._timeout())
            if not ready:
                raise BrowserError("browser_timeout")
            data = data[os.write(self.writer, data):]
        while True:
            reply = self._next()
            if reply.get("id") == self.sequence:
                if "error" in reply:
                    if tolerate_context and reply["error"].get("code") == -32000:
                        return {}
                    raise BrowserError("browser_command_failed")
                return reply.get("result", {})
            if (reply.get("method") == "Runtime.exceptionThrown" and reply.get("sessionId") == self.page
                    and self.script_error is None):
                self.script_error = script_diagnostic(reply.get("params", {}).get("exceptionDetails", {}))
            if reply.get("method") == "Network.responseReceived":
                item = reply.get("params", {})
                if item.get("type") == "Document" and len(self.documents) < 128:
                    response = item.get("response", {})
                    self.documents[item.get("frameId"), item.get("loaderId")] = response.get("status")

    def attach(self):
        target = self.call("Target.createTarget", {"url": "about:blank"}, browser=True)["targetId"]
        self.page = self.call("Target.attachToTarget", {"targetId": target, "flatten": True},
                              browser=True)["sessionId"]
        self.call("Page.enable")
        self.call("Network.enable")

    def evaluate(self, expression):
        if self.context is None:
            world = self.call("Page.createIsolatedWorld", {"frameId": self.frame, "worldName": "Relay evidence"},
                              tolerate_context=True)
            self.context = world.get("executionContextId")
        if self.context is None:
            return None
        result = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                               "contextId": self.context}, tolerate_context=True)
        if not result:
            self.context = None
        return result.get("result", {}).get("value")

    def viewport(self, width):
        self.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": HEIGHT,
                                                        "deviceScaleFactor": 1, "mobile": False})

    def navigate(self, path):
        self.documents.clear()
        result = self.call("Page.navigate", {"url": ORIGIN + path})
        if result.get("errorText") or result.get("isDownload") or not result.get("loaderId"):
            raise BrowserError("navigation_failed")
        self.frame = result["frameId"]
        self.context = None
        key = self.frame, result["loaderId"]
        end = min(self.deadline, time.monotonic() + 5)
        while time.monotonic() < end:
            # Creating the isolated world before the expected document commits can
            # bind it to the previous renderer, particularly for a CSP-sandboxed page.
            frame = self.call("Page.getFrameTree").get("frameTree", {}).get("frame", {})
            if ((frame.get("id"), frame.get("loaderId")) == key
                    and isinstance(self.documents.get(key), (int, float))
                    and self.evaluate("location.origin === " + json.dumps(ORIGIN)
                                      + " && document.readyState === 'complete'")):
                return int(self.documents[key])
            time.sleep(.05)
        raise BrowserError("navigation_failed")

    def action(self, step, *, before_click=None):
        if step["type"] == "navigate":
            return True if 200 <= self.navigate(step["path"]) < 400 else "http_status"
        if step["type"] == "click_expect_change":
            return self.click_expect_change(step)
        if step["type"] == "fill_click_read_number":
            return self.fill_click_read_number(step)
        script = """(() => {
            if (location.origin !== ORIGIN) return 'wrong_document';
            let element;
            try {
                if (['expect_background_color', 'expect_font_size', 'expect_value_exact', 'expect_checked'].includes(ACTION.type)) {
                    const elements = document.querySelectorAll(ACTION.selector);
                    if (!elements.length) return 'selector_missing';
                    if (elements.length !== 1) return 'selector_ambiguous';
                    const target = elements[0];
                    const {x, y, width, height} = target.getBoundingClientRect();
                    if (width <= 0 || height <= 0 || !target.checkVisibility({
                        opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true
                    })) return 'control_hidden';
                    const style = getComputedStyle(target);
                    if (ACTION.type === 'expect_value_exact' || ACTION.type === 'expect_checked') {
                        // Unknown HTML input types fall back to text. Check the declaration too.
                        const checkbox = ACTION.type === 'expect_checked';
                        const allowedTypes = checkbox ? ['checkbox'] : ['text', 'number', 'search'];
                        const declared = target.getAttribute('type');
                        if (!(target instanceof HTMLInputElement) || !allowedTypes.includes(target.type)
                            || (declared !== null && declared.toLowerCase() !== target.type)
                            || (!checkbox && target.matches('[autocomplete]:not([autocomplete="off" i])')))
                            return 'control_not_fillable';
                        if (target.readOnly || target.matches(':disabled')
                            || target.closest('[inert], [aria-disabled="true" i], [aria-readonly="true" i]'))
                            return 'control_disabled';
                        if (target.closest('[hidden], [aria-hidden="true" i]')
                            || style.getPropertyValue('-webkit-text-security') !== 'none'
                            || document.elementFromPoint(x + width / 2, y + height / 2) !== target)
                            return 'control_hidden';
                        // Read native live state in the isolated world. Do not click or dispatch events.
                        const read = key => Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, key).get.call(target);
                        if (checkbox) {
                            return (!read('indeterminate') && read('checked') === ACTION.checked) || 'checked_mismatch';
                        }
                        if (BEFORE_CLICK !== null) {
                            // Preserve the original click's first-match semantics
                            // for repeated row controls. The field stays unique.
                            const control = document.querySelector(BEFORE_CLICK);
                            if (!control) return 'selector_missing';
                            if (control === target) return 'control_not_clickable';
                            if (control.matches(':disabled') || control.closest('[aria-disabled="true" i]'))
                                return 'control_disabled';
                            if (!reachable(control)) return 'control_hidden';
                            // Sample and dispatch in one isolated evaluation. Only the
                            // boolean result or a reason code crosses the boundary.
                            if (read('value') === ACTION.text) return 'value_unchanged';
                            control.click();
                            return true;
                        }
                        return read('value') === ACTION.text || 'value_mismatch';
                    }
                    if (ACTION.type === 'expect_font_size') {
                        return style.fontSize === ACTION.pixels + 'px' || 'font_size_mismatch';
                    }
                    const channels = [1, 3, 5].map(start => Number.parseInt(ACTION.color.slice(start, start + 2), 16));
                    return style.backgroundColor === 'rgb(' + channels.join(', ') + ')'
                        || 'color_mismatch';
                }
                element = document.querySelector(ACTION.selector);
            } catch (error) {
                if (error.name === 'SyntaxError') return 'selector_invalid';
                throw error;
            }
            if (ACTION.type === 'expect_hidden') {
                return !Array.from(document.querySelectorAll(ACTION.selector)).some(node =>
                    node.checkVisibility({opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true})
                ) || 'control_visible';
            }
            if (!element) return 'selector_missing';
            if (!visible(element)) return 'control_hidden';
            if (ACTION.type === 'expect_direction') {
                return getComputedStyle(element).direction === ACTION.direction || 'direction_mismatch';
            }
            if (ACTION.type === 'expect_text') return renderedText(element).includes(ACTION.text) || 'text_mismatch';
            if (ACTION.type === 'expect_text_exact') return exactText(element, ACTION.text) === ACTION.text || 'text_mismatch';
            if (element.matches(':disabled') || element.closest('[aria-disabled="true" i]')) return 'control_disabled';
            if (!reachable(element)) return 'control_hidden';
            if (ACTION.type === 'set_checked') {
                if (document.querySelectorAll(ACTION.selector).length !== 1) return 'selector_ambiguous';
                if (!(element instanceof HTMLInputElement) || element.type !== 'checkbox')
                    return 'control_not_fillable';
                if (element.checked !== ACTION.checked) element.click();
                return element.checked === ACTION.checked || 'value_rejected';
            }
            if (ACTION.type === 'click') {
                element.click();
                return true;
            }
            if (ACTION.type !== 'fill' && ACTION.type !== 'type_text') return 'control_not_fillable';
            if (!(element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement ||
                element instanceof HTMLSelectElement)) return 'control_not_fillable';
            if (element instanceof HTMLInputElement && ['checkbox', 'radio'].includes(element.type))
                return 'control_not_fillable';
            if (element.disabled || element.readOnly) return 'control_disabled';
            if (ACTION.type === 'type_text' && element instanceof HTMLSelectElement)
                return 'control_not_fillable';
            if (element instanceof HTMLSelectElement &&
                !Array.from(element.options).some(option => option.value === ACTION.text &&
                    !option.disabled && !(option.parentElement instanceof HTMLOptGroupElement && option.parentElement.disabled)))
                return 'value_rejected';
            const prototype = element instanceof HTMLInputElement ? HTMLInputElement.prototype :
                element instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLTextAreaElement.prototype;
            Object.getOwnPropertyDescriptor(prototype, 'value').set.call(element, ACTION.text);
            if (element.value !== ACTION.text) return 'value_rejected';
            element.dispatchEvent(new Event('input', {bubbles: true}));
            if (ACTION.type !== 'type_text') element.dispatchEvent(new Event('change', {bubbles: true}));
            return true;
        })()"""
        prefix = "var ORIGIN = " + json.dumps(ORIGIN) + "; var ACTION = " + json.dumps(step, ensure_ascii=True) + "; "
        prefix += "var BEFORE_CLICK = " + json.dumps(before_click) + "; "
        end = min(self.deadline, time.monotonic() + 1.5)
        observed = None
        while time.monotonic() < end:
            observed = self.evaluate(prefix + EXACT_TEXT + script)
            if observed is True:
                return True
            if before_click is not None and observed not in ("selector_missing", "control_hidden", "control_disabled"):
                return observed if isinstance(observed, str) else "page_unavailable"
            if step["type"] in PRIVATE_INPUT_CHECKS and observed in (
                    "control_disabled", "control_hidden", "control_not_fillable", "selector_ambiguous",
                    "selector_invalid", "wrong_document"):
                return observed
            time.sleep(.05)
        return observed if isinstance(observed, str) else "page_unavailable"

    def click_expect_change(self, step):
        """Sample live state, click once, then poll the exact postcondition."""
        prefix = "var ORIGIN = " + json.dumps(ORIGIN) + "; var ACTION = " + json.dumps(step) + "; " + EXACT_TEXT
        prefix += """
        function sampleResult() {
            const element = document.querySelector(ACTION.result_selector);
            if (!element) return null;
            if (!visible(element)) return false;
            if (!ACTION.text_parts?.length) {
                return exactText(element, ACTION.text)?.slice(0, ACTION.text.length + 1) ?? null;
            }
            const text = renderedText(element);
            return ACTION.text_parts.every(part => text.includes(part)) ? true : 'mismatch';
        }
        """
        click = """(() => {
            if (location.origin !== ORIGIN) return 'wrong_document';
            try {
                const control = document.querySelector(ACTION.selector);
                if (!control) return 'selector_missing';
                if (control.matches(':disabled') || control.closest('[aria-disabled="true" i]')) return 'control_disabled';
                if (!reachable(control)) return 'control_hidden';
                const before = sampleResult();
                control.click();
                return [before];
            } catch (error) {
                if (error.name === 'SyntaxError') return 'selector_invalid';
                throw error;
            }
        })()"""
        end = min(self.deadline, time.monotonic() + 1.5)
        before = self.evaluate(prefix + click)
        while isinstance(before, str) and before in {"selector_missing", "control_disabled", "control_hidden"}:
            if time.monotonic() >= end:
                return before
            time.sleep(.05)
            before = self.evaluate(prefix + click)
        if not isinstance(before, list) or len(before) != 1:
            return before if isinstance(before, str) else "page_unavailable"
        observe = """(() => {
            if (location.origin !== ORIGIN) return 'wrong_document';
            return [sampleResult()];
        })()"""
        outcome = "page_unavailable"
        while time.monotonic() < end:
            after = self.evaluate(prefix + observe)
            if isinstance(after, list) and len(after) == 1:
                if after[0] is None:
                    outcome = "selector_missing"
                elif after[0] is False:
                    outcome = "control_hidden"
                elif step.get("text_parts"):
                    if after[0] is True and before[0] is not True:
                        return True
                    outcome = "text_unchanged" if after[0] is True else "text_mismatch"
                elif after == before and len(after[0]) <= len(step["text"].encode("utf-16-le")) // 2:
                    outcome = "text_unchanged"
                elif after[0] == step["text"]:
                    return True
                else:
                    outcome = "text_mismatch"
            elif after == "wrong_document":
                outcome = after
            time.sleep(.05)
        return outcome

    def fill_click_read_number(self, step):
        """Validate one form interaction and measure its DOM result in this viewport."""
        prefix = "var ORIGIN = " + json.dumps(ORIGIN) + "; var ACTION = " + json.dumps(step, ensure_ascii=True) + "; " + EXACT_TEXT
        find = r"""const select = key => {
            const selector = ACTION[key];
            if (!selector.startsWith('label:')) return document.querySelectorAll(selector);
            const normalize = text => text.trim().replace(/\s+/g, ' ');
            const wanted = normalize(selector.slice(6));
            if (!wanted) return [];
            const candidates = {
                selector: 'input, textarea, select',
                unchanged_selector: 'input, textarea, select',
                control_selector: 'button, input[type=button], input[type=submit], input[type=reset], [role=button]',
                result_selector: '[aria-label], [aria-labelledby], output',
            };
            return Array.from(document.querySelectorAll(candidates[key])).filter(node => {
                const references = (node.getAttribute('aria-labelledby') || '').trim().split(/\s+/);
                const referenced = normalize(references.map(id => document.getElementById(id)?.textContent || '').join(' '));
                const aria = normalize(node.getAttribute('aria-label') || '');
                const label = normalize(Array.from(node.labels || [], element => element.textContent).join(' '));
                const button = key === 'control_selector' ? normalize(node instanceof HTMLInputElement
                    ? node.value : node.textContent) : '';
                return (referenced || aria || label || button) === wanted;
            });
        }; """
        bindings = """(() => {
            if (location.origin !== ORIGIN) return 'wrong_document';
            """ + find + """
            const name = ['selector', 'unchanged_selector', 'control_selector', 'result_selector'];
            let matches;
            try {
                matches = name.map(select);
            } catch (error) {
                if (error.name === 'SyntaxError') return 'selector_invalid';
                throw error;
            }
            if (matches.some(nodes => nodes.length > 1)) return 'selector_ambiguous';
            if (matches.some(nodes => nodes.length === 0)) return 'selector_missing';
            const nodes = matches.map(found => found[0]);
            if (new Set(nodes).size !== nodes.length) return 'selector_ambiguous';
            if (nodes.some(node => !visible(node) || !node.getClientRects().length))
                return 'control_hidden';
            const [field, preserved, control, result] = nodes;
            const fieldPrototype = node => {
                if (node instanceof HTMLTextAreaElement) return HTMLTextAreaElement.prototype;
                if (node instanceof HTMLSelectElement && !node.multiple) return HTMLSelectElement.prototype;
                if (node instanceof HTMLInputElement && ['text', 'number', 'search', 'email', 'tel', 'url',
                        'range', 'date', 'time', 'month', 'week', 'datetime-local'].includes(node.type))
                    return HTMLInputElement.prototype;
                return null;
            };
            const prototype = fieldPrototype(field);
            if (!prototype || !fieldPrototype(preserved)) return 'control_not_fillable';
            if (field.matches(':disabled') || field.readOnly) return 'control_disabled';
            if (!(control instanceof HTMLButtonElement ||
                    control instanceof HTMLInputElement && ['button', 'submit', 'reset'].includes(control.type) ||
                    control.getAttribute('role') === 'button')) return 'control_not_clickable';
            if (control.matches(':disabled') || control.getAttribute('aria-disabled') === 'true')
                return 'control_disabled';
            const snapshot = () => {
                const value = renderedText(result).trim();
                if (value.length > 160 || preserved.value.length > 256) return 'observation_limit';
                return [value, preserved.value];
            };
            """
        fill_and_click = """const initial = snapshot();
            if (typeof initial === 'string') return initial;
            if (!reachable(field)) return 'control_hidden';
            if (field instanceof HTMLSelectElement &&
                    !Array.from(field.options).some(option => option.value === ACTION.text && !option.matches(':disabled')))
                return 'value_rejected';
            Object.getOwnPropertyDescriptor(prototype, 'value').set.call(field, ACTION.text);
            if (field.value !== ACTION.text) return 'value_rejected';
            field.dispatchEvent(new Event('input', {bubbles: true}));
            field.dispatchEvent(new Event('change', {bubbles: true}));
            if (nodes.some((node, index) => {
                const found = select(name[index]);
                return found.length !== 1 || found[0] !== node;
            })) return 'wrong_document';
            if (control.matches(':disabled') || control.getAttribute('aria-disabled') === 'true')
                return 'control_disabled';
            if (!reachable(control)) return 'control_hidden';
            const before = snapshot();
            if (typeof before === 'string') return before;
            if (before[1] !== initial[1]) return 'protected_field_changed';
            if (field.value !== ACTION.text) return 'value_rejected';
            control.click();
            return before;
        })()"""
        before = self.evaluate(prefix + bindings + fill_and_click)
        if not isinstance(before, list) or len(before) != 2:
            return before if isinstance(before, str) else "page_unavailable"
        # Repeated observations read state only. Mutations above are never retried.
        observe = prefix + """(() => {
            if (location.origin !== ORIGIN) return 'wrong_document';
            """ + find + """
            const results = select('result_selector');
            const preserved = select('unchanged_selector');
            if (results.length > 1 || preserved.length > 1) return 'selector_ambiguous';
            if (results.length !== 1 || preserved.length !== 1) return 'selector_missing';
            if (results[0] === preserved[0]) return 'selector_ambiguous';
            if (!visible(results[0]) || !results[0].getClientRects().length)
                return 'control_hidden';
            if (typeof preserved[0].value !== 'string' || ['password', 'hidden'].includes(preserved[0].type))
                return 'control_not_fillable';
            const value = renderedText(results[0]).trim();
            if (value.length > 160 || preserved[0].value.length > 256) return 'observation_limit';
            return [value, preserved[0].value];
        })()"""
        end = min(self.deadline, time.monotonic() + 1.5)
        outcome = "page_unavailable"
        observation = None
        while time.monotonic() < end:
            after = self.evaluate(observe)
            if isinstance(after, list) and len(after) == 2:
                observation = dict(before=before[0], after=after[0],
                                   unchanged_before=before[1], unchanged_after=after[1])
                if before[1] != after[1]:
                    outcome = "protected_field_changed"
                elif before[0] == after[0]:
                    outcome = "text_unchanged"
                elif not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", after[0]):
                    outcome = "result_not_numeric"
                elif step.get("expected") is not None and step["expected"] != after[0]:
                    outcome = "text_mismatch"
                else:
                    return {"observation": observation}
            elif isinstance(after, str):
                outcome = after
                observation = None
            else:
                outcome = "page_unavailable"
                observation = None
            time.sleep(.05)
        return {"observation": observation, "failure_reason": outcome} if observation is not None else outcome

    def observed_text(self, selector):
        return self.evaluate(EXACT_TEXT + "(node => visible(node) ? renderedText(node).trim().slice(0, 160) : null)"
                             + "(document.querySelector(" + json.dumps(selector, ensure_ascii=True) + "))")

    def probe_text(self, selector):
        # Read rendered text only in the isolated world. Never inspect control values or page JS.
        script = """((origin, selector) => {
            if (location.origin !== origin) return null;
            const matches = document.querySelectorAll(selector);
            if (matches.length !== 1) return null;
            const element = matches[0];
            if (!(element instanceof HTMLElement) || element.closest('input,textarea,select,option')
                || !element.checkVisibility({opacityProperty: true, visibilityProperty: true,
                                             contentVisibilityAuto: true})) return null;
            return element.innerText.trim().slice(0, 240).toWellFormed();
        })"""
        return self.evaluate(script + "(" + json.dumps(ORIGIN) + ", " + json.dumps(selector) + ")")

    def expected_in_control_value(self, step):
        # Report only that the existing predicate matches a different DOM
        # channel. Never return a form value as diagnostic content.
        args = {"selector": step.get("result_selector", step["selector"]), "text": step["text"],
                "substring": step["type"] == "expect_text"}
        script = """((origin, probe) => {
            if (location.origin !== origin) return false;
            const element = document.querySelector(probe.selector);
            if (!(element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement)
                || !element.readOnly || ['password', 'hidden'].includes(element.type)) return false;
            return probe.substring ? element.value.includes(probe.text)
                                   : element.value.trim() === probe.text;
        })"""
        return self.evaluate(script + "(" + json.dumps(ORIGIN) + ", " + json.dumps(args) + ")") is True

    def screenshot(self, save=save_preview):
        result = self.call("Page.captureScreenshot", {"format": "png", "fromSurface": True})
        data = base64.b64decode(result["data"], validate=True)
        if len(data) > 2 * 1024 * 1024:
            raise BrowserError("screenshot_limit")
        save(data)


def static_server(spec):
    entry = str(Path("/workspace") / spec["entry"])
    if not Path(entry).is_dir():
        raise BrowserError("server_entry_missing")
    argv = [sys.executable, "-I", "-B", "-c", STATIC_SERVER, entry, STATIC_PREVIEW_POLICY]
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, cwd="/workspace", start_new_session=True)


def stop(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def wait_for_server(process, deadline):
    startup = min(deadline, time.monotonic() + 8)
    while time.monotonic() < startup and (process is None or process.poll() is None):
        try:
            with socket.create_connection(("127.0.0.1", 4173), timeout=.2):
                return
        except OSError:
            time.sleep(.05)
    raise BrowserError("server_unavailable")


def run_actions(chrome, actions, *, ready=True):
    checks = []
    hidden_target = None
    for index, step in enumerate(actions):
        # Appearance can be checked independently on the same node. Never
        # resume the sequence, read field values or infer a CSS result.
        if (hidden_target is not None and step.get("selector") == hidden_target
                and step["type"] in {"expect_background_color", "expect_font_size"}):
            outcome = chrome.action(step)
            check = {"type": step["type"], "passed": outcome is True}
            if outcome is not True:
                check["failure_reason"] = outcome
            checks.append(check)
            hidden_target = None
            continue
        if ready:
            after = actions[index + 1] if index + 1 < len(actions) else {}
            if (step["type"] == "click" and after.get("type") == "expect_value_exact"
                    and after.get("require_change")):
                outcome = chrome.action(after, before_click=step["selector"])
            else:
                outcome = chrome.action(step)
            if step["type"] == "fill_click_read_number" and isinstance(outcome, dict):
                ready = "failure_reason" not in outcome
                checks.append({"type": step["type"], "passed": ready, **outcome})
                continue
            ready = outcome is True
            check = {"type": step["type"], "passed": ready}
            if not ready:
                check["failure_reason"] = outcome
                if outcome == "control_hidden" and step["type"] in {"expect_text", "expect_text_exact"}:
                    hidden_target = step.get("selector")
                if step["type"] not in PRIVATE_INPUT_CHECKS and outcome in {"text_mismatch", "text_unchanged"}:
                    observed = chrome.observed_text(step.get("result_selector", step["selector"]))
                    if isinstance(observed, str):
                        check["observed_text"] = observed
                    if chrome.expected_in_control_value(step) is True:
                        check["expected_in_control_value"] = True
            checks.append(check)
        else:
            hidden_target = None
            checks.append({"type": step["type"], "passed": False, "skipped": True})
    return checks


def run_viewport(executable, width, spec, deadline, *, screenshot, save=save_preview):
    with TemporaryDirectory(dir="/tmp", prefix="relay-chrome-") as profile:
        chrome = Chrome(executable, profile, deadline)
        try:
            chrome.attach()
            chrome.viewport(width)
            if spec.get("server") == "static":
                chrome.call("Runtime.enable")
            status = chrome.navigate(spec["path"])
            checks = [{"type": "http_status", "passed": 200 <= status < 400}]
            checks.extend(run_actions(chrome, spec["actions"], ready=checks[0]["passed"]))
            width_css = chrome.evaluate("Math.max(document.documentElement.scrollWidth, document.body.scrollWidth)")
            if spec["require_responsive"]:
                checks.append({"type": "responsive", "passed": isinstance(width_css, int) and width_css <= width + 1})
            if screenshot and (all(check["passed"] for check in checks)
                               or not any(step["type"] in PRIVATE_INPUT_CHECKS for step in spec["actions"])):
                chrome.screenshot(save)
            row = {"width": width, "height": HEIGHT, "document_width": width_css, "status": status, "checks": checks}
            if not all(item["passed"] for item in checks) and isinstance(chrome.script_error, dict):
                row["script_error"] = chrome.script_error
            if "observe_selector" in spec and all(check["passed"] for check in checks):
                text = chrome.probe_text(spec["observe_selector"])
                if isinstance(text, str):
                    row["probe_text"] = text
            return row
        finally:
            chrome.close()


def json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def check_api(step, deadline):
    def canonical(value):
        return json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=False)

    observed = {"status": None, "passed": False}
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return observed
    connection = http.client.HTTPConnection("127.0.0.1", 4173, timeout=min(remaining, 2))
    try:
        body = canonical(step["request"]).encode("utf-8") if step["method"] == "POST" else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(step["method"], step["path"], body=body, headers=headers)
        response = connection.getresponse()
        observed["status"] = response.status
        if response.status == step["status"] and response.headers.get_content_type() == "application/json":
            data = response.read(4097)
            if len(data) <= 4096:
                value = json.loads(data.decode("utf-8"), object_pairs_hook=json_object)
                observed["passed"] = canonical(value) == canonical(step["expect"])
    except (OSError, http.client.HTTPException, UnicodeError, RecursionError, ValueError):
        pass
    finally:
        connection.close()
    return observed


def run_api(spec, result, deadline):
    result["api_results"] = []
    for step in spec["api_checks"]:
        observed = check_api(step, deadline)
        result["api_results"].append(observed)
        if not observed["passed"]:
            result["passed"] = False
            result["error"] = "api_assertion_failed"
            break


def run_backend_api(spec):
    result = {"passed": False, "viewports": [], "error": None, "screenshot": False,
              "isolated_backend": True}
    deadline = time.monotonic() + 25
    try:
        wait_for_server(None, deadline)
        result["passed"] = True
        run_api(spec, result, deadline)
    except BrowserError as error:
        result.update(passed=False, error=str(error))
    return result


def run(spec, isolated_backend):
    result = {"passed": False, "viewports": [], "error": None, "screenshot": False,
              "isolated_backend": isolated_backend}
    server = None
    try:
        # Project children must not open the runner's private pipes through /proc.
        libc = ctypes.CDLL(None, use_errno=True)
        # Reap Chromium descendants so later viewports start with the same PID allowance.
        if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
            raise BrowserError("browser_runtime_error")
        if libc.prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE
            raise BrowserError("browser_runtime_error")
        if (spec["server"] != "static") != isolated_backend:
            raise BrowserError("browser_isolation_required")
        EVIDENCE.mkdir(mode=0o700)
        executable = next((name for name in CHROMIUM if Path(name).is_file()), None)
        if not executable:
            raise BrowserError("chromium_unavailable")
        deadline = time.monotonic() + 25
        if not isolated_backend:
            server = static_server(spec)
        wait_for_server(server, deadline)
        # Capture at most one bounded bitmap. A later successful viewport
        # cannot make a failed input sequence safe to export.
        private = any(step["type"] in PRIVATE_INPUT_CHECKS for step in spec["actions"])
        pending = []
        views_passed = True
        for index, width in enumerate(spec["viewports"]):
            last = index == len(spec["viewports"]) - 1
            row = run_viewport(executable, width, spec, deadline,
                               screenshot=last and (views_passed or not private), save=pending.append)
            result["viewports"].append(row)
            views_passed = views_passed and all(check["passed"] for check in row["checks"])
        result["passed"] = views_passed
        if not result["passed"]:
            result["error"] = "browser_assertion_failed"
        elif spec.get("api_checks"):
            run_api(spec, result, deadline)
        if pending and (result["passed"] or not private):
            save_preview(pending[0])
            result["screenshot"] = True
    except BrowserError as error:
        result.update(passed=False, error=str(error))
    except (OSError, ValueError, KeyError):
        result.update(passed=False, error="browser_runtime_error")
    finally:
        if server is not None:
            stop(server)
    return result


if __name__ == "__main__":
    arguments = json.loads(sys.argv[1])
    if sys.argv[2:] == ["verify-restored-service"]:
        # The host selected this read-only check from the original scenario.
        deadline = time.monotonic() + 8
        wait_for_server(None, deadline)
        if arguments["method"] != "GET":
            raise BrowserError("invalid_restore_probe")
        result = check_api(arguments, deadline)
    elif sys.argv[2:] == ["verify-backend-api"]:
        result = run_backend_api(arguments)
    else:
        result = run(arguments, sys.argv[2:] == ["attach-isolated-server"])
    print(json.dumps(result, allow_nan=False))
'''

_STORAGE_POLICY = preview_content_policy(_STATIC_ORIGIN + "/", _STATIC_ORIGIN, isolated_storage=True)
STORAGE_BROWSER_DRIVER = BROWSER_DRIVER.replace(
    f"STATIC_PREVIEW_POLICY = {_STATIC_POLICY!r}", f"STATIC_PREVIEW_POLICY = {_STORAGE_POLICY!r}", 1,
)

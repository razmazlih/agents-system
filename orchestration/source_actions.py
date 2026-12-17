"""Stage a design-bound source candidate through the shared action engine."""

import json
import re

from execution.development_profiles import CONFIG_SIGNALS, ENVIRONMENT_LABELS
from execution.protocol import ExecutionError, digest, source_path
from execution.web_builds import BUILDS, requested
from orchestration.action_engine import run_actions
from orchestration.reports import InvalidReport


_FILE_COUNTS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                "שני": 2, "שלושה": 3, "ארבעה": 4, "חמישה": 5, "שישה": 6}
_COUNT = r"(?:[0-9]{1,2}|" + "|".join(_FILE_COUNTS) + ")"
_MANIFEST_REQUEST = re.compile(
    r"(?:^|(?<=[.!?;\n]))\s*(?:(?:please\s+)?(?:use (?:exactly|only)|"
    r"(?P<direct>(?:deliver|provide|create|write)\s+(?:exactly|only))|"
    r"(?:deliver|serve|provide)\s+[^.!?;\n]{0,80}\bpreview\s+(?:from|(?P<preview>using|with))|"
    r"(?:deliver|provide)\s+(?:[^.!?;\n]{1,80}\band )?(?:(?:a|an|the) )?(?:downloadable )?"
    r"(?P<archive>archive|zip|bundle)\s+(?:containing|with) (?:exactly|only))\s+|"
    r"(?:השתמש|השתמשי|תשתמש|תשתמשי) (?:בדיוק|רק) ב[-־]?|"
    r"(?:מסור|ספק|צור|בנה|כתוב) (?:(?:יישום|אפליקציה|אתר|עמוד|דף|מערכת)\b[^.!?;:\n]{0,72}? ו?)?"
    rf"(?:בדיוק|רק) (?:ב[-־]?)?(?P<direct_count>{_COUNT}) (?:קבצים|קו?בצי מקור)\s*:\s*|"
    r"(?:מסור|ספק|צור) (?:תצוגה [^.!?;\n]{0,72}ו[-־]?)?(?:קובץ )?(?P<archive_he>ארכיון|zip) "
    r"(?:(?:שכולל|שמכיל) (?:בדיוק|רק) (?:את )?|"
    rf"עם (?P<count>{_COUNT}) קבצים בלבד(?: בשם |[ \t]*[:,][ \t]*)))\s*", re.I,
)
QUOTED_EXAMPLE = re.compile(r'```[\s\S]*?(?:```|\Z)|~~~[\s\S]*?(?:~~~|\Z)|["“][^"”\n]*["”]|^>[^\n]*', re.M)
_WEB_FILENAME = re.compile(
    r"`?(?P<path>[A-Za-z0-9_-][A-Za-z0-9_./-]*\.[A-Za-z0-9]{1,16})`?"
    r"(?=$|[\s,;:!?)]|\.(?![\w./]))", re.I,
)
# An explicit one-file handoff has the same completion boundary as a closed
# file list. Require the delivery clause itself to name the sole entry.
_SINGLE_PAGE = re.compile(
    r"(?:^|(?<=[.!;\n]))\s*(?:(?:build|create|provide|deliver) (?:a |the )?(?:static )?"
    r"(?:web ?page|web ?site|site|page|app) (?:in|as) (?:a )?(?:one|single) (?:html )?file"
    r"(?: named | called |: *){path}(?: without dependencies)?|"
    r"(?:צור|בנה|מסור|ספק) (?:לי )?(?:אתר|עמוד|דף|יישום)(?: סטטי)? בקובץ "
    r"(?:(?:אחד|יחיד)(?: בשם |: *){path}|{path} (?:אחד|יחיד))(?: (?:ללא|בלי) תלויות)?)"
    r"(?=[ \t]*(?:$|\n|[.!;](?:\s|$)))".format(path=r"`?[A-Za-z0-9_-][A-Za-z0-9_./-]*\.html`?"), re.I,
)
_FILES_JOIN = re.compile(r"\s*(?:,\s*(?:and\s+|ו[-־]\s*)?|and\s+|ו[-־]\s*)", re.I)
_LIST_LABEL = re.compile(
    rf"(?:(?:(?:the following|these|the) )?(?:(?P<count>{_COUNT}) )?(?:source )?files?|קבצים(?: הבאים)?|קובץ)"
    r"(?:[ \t]*:\s*|\s+)", re.I,
)
_LIST_END = re.compile(r"[ \t]*(?:$|\n|[.!?;](?:\s|$)|,\s*(?:without|with no|בלי|ללא)\b)", re.I)
_ARCHIVE_END = re.compile(
    r"[ \t]*(?:,[ \t]*(?:(?:all|each) non[- ]?empty|עם תוכן בכל אחד))?[ \t]*(?:$|\n|[.!?;](?:\s|$))", re.I,
)
_STANDALONE_BROWSER_FILE = r"[A-Za-z0-9_][A-Za-z0-9_./-]*\.(?:html|css|js)"
DECLARED_BROWSER_FILES = rf"{_STANDALONE_BROWSER_FILE}(?:{_FILES_JOIN.pattern}{_STANDALONE_BROWSER_FILE})*"


_COMPONENTS = re.compile(r"\b(?:components?|ה?רכיבים|ה?קומפוננטות)\b", re.I)
_SEPARATE_FILES = re.compile(
    r"\b(?:(?:separate|different|individual|distinct|multiple|own) (?:\.?tsx )?(?:modules?|files?)|"
    r"[בל]?קבצי(?:ם| tsx) נפרדים)\b", re.I,
)
_SINGLE_OR_NEGATED = re.compile(
    r"\b(?:don't|do not|never|without|no|one file|single file|אל|בלי|ללא|לא|בקובץ אחד)\b", re.I,
)
_PACKAGES = re.compile(
    r"\b(?:packag(?:es?|ing)|frameworks?|dependenc(?:y|ies)|librar(?:y|ies)|bundl(?:e|er|ing)s?|"
    r"install\w*|toolchain|תלו(?:ת|יות)|חביל(?:ה|ות)|ספרי[יה]?(?:ה|ות)|"
    r"פריימוורק(?:ים)?|התקנ[הת]|צד שלישי)\b", re.I,
)
_NO_BUILD = re.compile(
    r"\b(?:(?:vanilla|plain) (?:js|javascript|html)|(?:js|javascript|html)[ -]only|"
    r"native web components|(?:framework|dependency|library|package|bundler)[- ]free|ללא התקנה)\b", re.I,
)
_FRONTENDS = set(CONFIG_SIGNALS.values()) | {n for b in BUILDS.values() for n in b.frameworks}
_COMPILED = {name for spec in BUILDS.values() for name in spec.languages} - {"HTML", "CSS", "JavaScript"}
_WEB_LABELS = _FRONTENDS | _COMPILED
_VERSION = re.compile(r"^(?:@|\s+(?:(?:version|גרסה)\s+)?)v?([0-9]+(?:\.[0-9]+){0,2})(?![\w-]|\.\d)", re.I)
_TECH_USE = re.compile(
    r"(?:\b(?:in|with|using|require[ds]?|use|via|based on|built on|must be|framework|stack|"
    r"בעזרת|באמצעות|עם|בגרסת|ב)\s*[-־:]?\s*(?:the |a |an )?)$", re.I,
)
_TECH_BOUND = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\s*)?(?:only|is required|components?|project|app|site|website|בלבד|חובה)\b", re.I,
)
_TECH_EXCLUDE = re.compile(
    r"\b(?:do not|don't|never|avoid|without|no|not|excluding|instead of|אל|בלי|ללא|לא)\s+"
    r"(?:(?:use|using|include|install|any|the|תשתמש|להשתמש|עם)\s+)*[ב]?[־-]?$", re.I,
)


def _exclude_packages(text):
    return _NO_BUILD.search(text) or any(
        _PACKAGES.search(part) and _SINGLE_OR_NEGATED.search(part)
        for part in re.split(r"[!?;\n]|\.(?=\s|$)", text))


def requested_web_stack(goal, *, browser=False):
    """Do not turn quoted examples or explicit exclusions into a positive starter request."""
    text = QUOTED_EXAMPLE.sub("…", goal).replace("’", "'")
    for name in sorted(_WEB_LABELS, key=len, reverse=True):
        text = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])",
                      lambda m: "…" if _TECH_EXCLUDE.search(m.string[max(0, m.start() - 64):m.start()]) else m[0],
                      text, flags=re.I)
    profile = requested(text)
    if profile or not browser:
        return profile
    # A specified source language may already have a compatible offline compiler.
    needed = {name for name in _COMPILED for m in re.finditer(rf"\b{name}\b", text, re.I)
              if _TECH_USE.search(text[max(0, m.start() - 64):m.start()]) or _TECH_BOUND.search(text[m.end():])}
    compatible = [key for key, spec in BUILDS.items() if needed and needed.issubset(spec.languages)]
    return compatible[0] if len(compatible) == 1 else None


def check_web_stack(goal, profile):
    """Check explicit front-end commitments against the selected, registered toolchain.

    Enforce the same constraints on resume. A title, quoted example, or discussion
    of a technology is not by itself a request to build with that technology.
    """
    text = QUOTED_EXAMPLE.sub("…", goal).replace("’", "'")
    build = BUILDS.get(profile)
    provided = set(build.frameworks + build.languages) if build else set()
    if build and _exclude_packages(text):
        raise ExecutionError("unsupported_environment", "The registered toolchain requires packages the request excludes")
    for label in sorted(_WEB_LABELS):
        for match in re.finditer(rf"(?<![A-Za-z0-9_]){re.escape(label)}(?![A-Za-z0-9_])", text, re.I):
            before, after = text[max(0, match.start() - 64):match.start()], text[match.end():match.end() + 50]
            if _TECH_EXCLUDE.search(before):
                if label in provided:
                    raise ExecutionError("unsupported_environment", f"The registered toolchain includes excluded {label}")
            elif label in provided and (version := _VERSION.match(after)):
                package = json.loads(build.starter()["package.json"])
                installed = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
                parts = version[1].split(".")
                if installed.get(label.lower(), "").split(".")[:len(parts)] != parts:
                    raise ExecutionError("unsupported_environment", f"The approved lock does not supply {label} {version[1]}")
            elif label not in provided and (_TECH_USE.search(before) or _TECH_BOUND.search(after)):
                if any(re.search(rf"^\s+(?:or|או)\s+{re.escape(name)}\b", after, re.I)
                       or re.search(rf"\b{re.escape(name)}\s+(?:or|או)\s+$", before, re.I) for name in provided):
                    continue
                raise ExecutionError("unsupported_environment", f"The selected environment cannot verify {label}")


def separate_component_files(goal):
    """Recognize an explicit multi-file request, without assigning paths to the model."""
    return any(_COMPONENTS.search(part) and _SEPARATE_FILES.search(part) and not _SINGLE_OR_NEGATED.search(part)
               for part in re.split(r"[!?;\n]|\.(?=\s|$)", QUOTED_EXAMPLE.sub("…", goal)))


def component_starters(goal, advertised):
    """Offer only application-owned starters when the component layout is open."""
    if (type(advertised) is not list or not separate_component_files(goal)
            or _WEB_FILENAME.search(goal) or _MANIFEST_REQUEST.search(goal)
            or _exclude_packages(QUOTED_EXAMPLE.sub("…", goal))
            or any(_SINGLE_OR_NEGATED.search(part) and re.search(
                r"\b(?:files?|components?|modules?|builds?|קבצים|[לב]?קובץ|רכיבים)\b", part, re.I)
                   for part in re.split(r"[!?;\n]|\.(?=\s|$)", goal))):
        return {}
    technologies = ENVIRONMENT_LABELS["languages"] | ENVIRONMENT_LABELS["frameworks"]
    if any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", goal, re.I) for name in technologies):
        return {}
    return {key: {"frameworks": spec.frameworks, "required": spec.required,
                  "packages": json.loads(spec.starter().get("package.json", b"{}")).get("dependencies", {})}
            for key, spec in BUILDS.items() if key in advertised}


def standalone_manifest(goal):
    """Bind explicit static deliverable inventories while leaving open briefs flexible."""
    goal = QUOTED_EXAMPLE.sub("…", goal)
    for request in _MANIFEST_REQUEST.finditer(goal):
        start = request.end()
        label = _LIST_LABEL.match(goal, start)
        if request["direct"] and not label:
            continue
        if label:
            start = label.end()
        paths = []
        last = start
        while match := _WEB_FILENAME.match(goal, start):
            paths.append(source_path(match["path"]))
            last = match.end()
            join = _FILES_JOIN.match(goal, match.end())
            if join is None:
                break
            start = join.end()
        if request["archive"] or request["archive_he"] or request["preview"]:
            if not _ARCHIVE_END.match(goal, last):
                continue
        elif (label or request["direct_count"]) and not _LIST_END.match(goal, last):
            continue
        if any(path.rsplit("/", 1)[-1] == "index.html" for path in paths):
            count = request["count"] or request["direct_count"] or (label and label["count"])
            if count and len(paths) != (int(count) if count.isdigit() else _FILE_COUNTS.get(count.casefold())):
                raise InvalidReport("The declared source count must match the listed files")
            if len(paths) > 24 or len({path.casefold() for path in paths}) != len(paths):
                raise InvalidReport("Use a distinct list of up to 24 source files")
            roots = [path.rpartition("/")[0] or "." for path in paths
                     if path.rsplit("/", 1)[-1] == "index.html"]
            if len(roots) != 1:
                raise InvalidReport("Name a single static preview entry in the source list")
            return tuple(paths), roots[0]
    if _SINGLE_PAGE.search(goal):
        files = list(_WEB_FILENAME.finditer(goal))
        if len(files) == 1:
            path = source_path(files[0]["path"])
            if path.rpartition("/")[2] == "index.html":
                return (path,), path.rpartition("/")[0] or "."
    return (), None


def source_signature(goal, design, base, paths):
    return digest(json.dumps([goal, design, base, paths], ensure_ascii=False, sort_keys=True).encode())


async def construct_source(paths, retained, *, signature, generate, emit, node_id, state=None, persist=None):
    """Construct only selected files. An action can inspect retained or staged source."""
    if state is None:
        state = {"version": 1, "signature": signature, "files": {}, "observation": None, "submitted": False}
    elif state.get("version") != 1 or state.get("signature") != signature:
        raise ExecutionError("conflict", "The saved source actions do not match the current design and base")
    paths = tuple(paths)

    async def propose(state):
        remaining = [path for path in paths if path not in state["files"]]
        if not remaining:
            return {"action": "submit"}
        return await generate(remaining, state["files"], state["observation"],
                              state.get("action_engine", {}).get("feedback"))

    def validate(raw, state):
        if type(raw) is not dict:
            raise InvalidReport("Return one source action")
        action = raw.get("action")
        path = raw.get("path")
        if action == "submit" and set(raw) == {"action"}:
            if set(state["files"]) != set(paths):
                raise InvalidReport("Write the remaining designed files before submission")
        elif action == "read" and set(raw) == {"action", "path"}:
            if type(path) is not str or path not in retained and path not in state["files"]:
                raise InvalidReport("Read a retained or staged source path from the provided inventory")
        elif action == "write" and set(raw) == {"action", "path", "content"}:
            content = raw["content"]
            if type(path) is not str or path not in paths or path in state["files"]:
                raise InvalidReport("Write one file from the remaining selected source paths")
            if type(content) is not str or len(content) > 32000 or "\0" in content:
                raise InvalidReport("Write complete text source within the file limit")
            try:
                size = sum(len(value.encode()) for value in state["files"].values()) + len(content.encode())
            except UnicodeError:
                raise InvalidReport("Write valid UTF-8 source") from None
            if size > 60000:
                raise ExecutionError("limit", "Source actions exceeded the candidate source limit")
        else:
            raise InvalidReport("Choose a permitted read, write or submit action")
        return raw

    async def execute(action, state):
        name = action["action"]
        if name == "read":
            path = action["path"]
            content = state["files"].get(path, retained.get(path, ""))
            prefix = content.encode()[:1200].decode("utf-8", "ignore")
            state["observation"] = {"path": path, "content": prefix, "truncated": len(prefix) < len(content)}
        elif name == "write":
            state["files"][action["path"]] = action["content"]
            state["observation"] = None
        else:
            state["submitted"] = True

    await run_actions(
        state=state, propose=propose, validate=validate, execute=execute,
        revision=lambda state: sorted((path, digest(content.encode())) for path, content in state["files"].items()),
        finished=lambda state: state["submitted"], persist=persist, emit=emit, node_id=node_id,
        max_actions=2 * len(paths) + 1,
    )
    return [{"path": path, "content": state["files"][path]} for path in paths]

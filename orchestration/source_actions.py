"""Stage a design-bound source candidate through the shared action engine."""

import json
import re

from execution.protocol import ExecutionError, digest, source_path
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


def separate_component_files(goal):
    """Recognize an explicit multi-file request, without assigning paths to the model."""
    return any(_COMPONENTS.search(part) and _SEPARATE_FILES.search(part) and not _SINGLE_OR_NEGATED.search(part)
               for part in re.split(r"[!?;\n]|\.(?=\s|$)", QUOTED_EXAMPLE.sub("…", goal)))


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

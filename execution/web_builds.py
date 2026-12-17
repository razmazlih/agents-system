"""Application-owned web toolchains. Source data can match a profile, never define one."""

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import re

from .protocol import ExecutionError, digest

ROOT = Path(__file__).with_name("react_vite")
PROFILE = "react-vite-ts"
INDEX = b"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>React App</title></head>
<body><div id="root"></div><script type="module" src="/src/main.tsx"></script></body></html>
"""
MAIN = b"""import { createRoot } from "react-dom/client";
import App from "./App";
createRoot(document.getElementById("root")!).render(<App />);
"""


@dataclass(frozen=True)
class WebBuild:
    profile: str
    build: tuple[str, ...]
    typecheck: tuple[str, ...]
    outputs: tuple[str, ...]
    frameworks: tuple[str, ...]
    languages: tuple[str, ...]
    lockfile: str
    image_lock: str
    mount: str
    matches: Callable
    validate: Callable
    requested: Callable
    starter: Callable
    instructions: str
    required: tuple[str, ...]
    editable: Callable
    entry: str = "dist"


def starter():
    # Compact the full lock to fit one ordinary, checkpointed SourceEdit.
    lock = json.loads((ROOT / "package-lock.json").read_bytes())
    return {"package.json": (ROOT / "package.json").read_bytes(),
            "package-lock.json": json.dumps(lock, separators=(",", ":")).encode(),
            "tsconfig.json": (ROOT / "tsconfig.json").read_bytes(),
            "index.html": INDEX, "src/main.tsx": MAIN}


def driver():
    return (ROOT / "driver.mjs").read_text(encoding="utf-8"), digest((ROOT / "package-lock.json").read_bytes())


def _react_request(goal):
    return bool(re.search(r"(?<![a-zA-Z0-9])(?:react(?:\.js|js)?|vite)(?![a-zA-Z0-9])", goal, re.I)
                and not re.search(r"\b(?:react native|react to|without react|no react|בלי react)\b", goal, re.I))


def _react_sources(files):
    # A malformed or changed lock must never send a TSX application to npm run.
    if any(path.lower().endswith(".tsx") or path.startswith("vite.config.") for path in files):
        return True
    try:
        package = json.loads(files.get("package.json", b"{}"))
    except (ValueError, RecursionError):
        return False
    return isinstance(package, dict) and any(
        isinstance(package.get(field), dict) and package[field].keys() & {"react", "react-dom", "vite"}
        for field in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"))


def _react_edit(path):
    return path.startswith("src/") and path.endswith((".ts", ".tsx", ".css"))


def _identity(package):
    name = package.pop("name", None)
    version = package.pop("version", None)
    if (not isinstance(name, str) or not re.fullmatch("[a-z0-9][a-z0-9._-]{0,95}", name)
            or version is not None and (not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version))):
        raise ExecutionError("invalid_manifest", "Use a simple application name and optional exact version")
    return name, version


def _entry(data):
    # Permit conventional Vite shell formatting, language and title. Keep the
    # single module entry fixed. No inline scripts or additional asset roots.
    if len(data) > 4096:
        return False
    return re.fullmatch(
        rb'\s*<!doctype html>\s*<html(?: lang="[a-z-]{1,24}")?(?: dir="(?:rtl|ltr)")?>\s*<head>\s*'
        rb'<meta charset="utf-8"\s*/?>\s*'
        rb'<meta name="viewport" content="width=device-width,\s*initial-scale=1(?:\.0)?"\s*/?>\s*'
        rb'<title>[^<>%]{1,240}</title>\s*</head>\s*<body>\s*<div id="root"></div>\s*'
        rb'<script type="module" src="/src/main\.tsx"></script>\s*</body>\s*</html>\s*',
        data, re.I,
    ) is not None


def validate_react(files, parse):
    trusted = starter()
    # Compare parsed data, including every transitive package and integrity field.
    # Reject duplicate keys and distinguish JSON booleans from numbers.
    for path in ("package.json", "package-lock.json", "tsconfig.json"):
        limit = 64 * 1024 if path == "package-lock.json" else 32 * 1024
        actual = parse(files.get(path, b"{}"), limit=limit)
        approved = json.loads(trusted[path])
        if path == "package-lock.json":
            packages = actual.get("packages")
            root = packages.get("") if isinstance(packages, dict) else None
            if not isinstance(root, dict) or _identity(root) != identity or _identity(actual) != identity:
                raise ExecutionError("invalid_lock", "Match the application identity in the complete lock")
            _identity(approved)
            _identity(approved["packages"][""])
        if path == "package.json":
            identity = _identity(actual)
            _identity(approved)
            scripts = actual.pop("scripts", {})
            if not isinstance(scripts, dict) or any(
                cmd not in {"dev": ("vite",), "preview": ("vite preview",),
                            "build": ("vite build", "tsc --noEmit && vite build", approved["scripts"]["build"])}.get(key, ())
                for key, cmd in scripts.items()
            ):
                raise ExecutionError("unsupported_package_configuration", "Use only the standard Vite scripts")
            del approved["scripts"]
        if json.dumps(actual, sort_keys=True) != json.dumps(approved, sort_keys=True):
            raise ExecutionError("unapproved_dependency" if path.startswith("package") else "unsupported_web_config",
                                 f"Use the reviewed {path} from the React starter")
    if not _entry(files.get("index.html", b"")):
        raise ExecutionError("unsupported_web_config", "Use the reviewed index.html entry")
    if "src/main.tsx" not in files:
        raise ExecutionError("unsupported_project_layout", "Provide src/main.tsx")
    for path in files:
        if path not in trusted and path not in {"README.md", ".gitignore"} and not _react_edit(path):
            raise ExecutionError("unsupported_web_config", "Only TypeScript, TSX and CSS under src are supported")


REACT = WebBuild(
    profile=PROFILE, build=("dev-react-vite", "build"), typecheck=("dev-react-vite", "typecheck"),
    outputs=("dist/index.html", "dist/app.js", "dist/app.css"), frameworks=("React", "Vite"),
    languages=("TypeScript", "TSX", "CSS"),
    lockfile="package-lock.json", image_lock="/opt/relay-web/package-lock.json", mount="#root",
    matches=_react_sources, validate=validate_react, requested=_react_request, starter=starter,
    required=("src/App.tsx",), editable=_react_edit,
    instructions=(
        "React 18, TypeScript strict with automatic JSX, Vite. Relay supplies index.html, compiler configuration, "
        "package manifest and lock. Only edit local .ts/.tsx components and imported CSS under src/. "
        "Use only React and react-dom/client. No other libraries, configs, external assets or scripts. "
        "JSX provides no global React. Import hooks by name from 'react' or use import * as React from 'react'. "
        "For a new project src/main.tsx mounts the default export of src/App.tsx. Split features into components."
    ),
)
BUILDS = {REACT.profile: REACT}


def requested(goal):
    return next((spec.profile for spec in BUILDS.values() if spec.requested(goal)), None)


def claims_web_build(files):
    return next((spec for spec in BUILDS.values() if spec.matches(files)), None)

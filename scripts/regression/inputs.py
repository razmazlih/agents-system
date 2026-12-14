"""Pin the effective checkout, comparison base and execution environment."""

from dataclasses import dataclass
from functools import cached_property
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys

from scripts.validation_evidence import ROOT, gate_environment


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, timeout=30)


def paths(*args):
    return {os.fsdecode(path) for path in git(*args).split(b"\0") if path}


def resolve(ref):
    return git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode("ascii").strip()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def environment_id():
    # Never persist the environment or expose proxy settings.
    installed = sorted((d.name, d.version) for d in importlib.metadata.distributions())
    return digest([sys.version, sys.executable, platform.platform(), sqlite3.sqlite_version,
                   installed, gate_environment()])


@dataclass(frozen=True)
class Snapshot:
    head: str
    base: str
    files: dict
    changed: tuple
    environment: str

    @cached_property
    def tree(self):
        return digest(self.files)


def snapshot(ref):
    head, base = resolve("HEAD"), resolve(ref)
    changed = paths("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base, "--")
    extra = paths("ls-files", "--others", "--exclude-standard", "-z")
    files = {}
    for path in sorted(paths("ls-files", "--cached", "-z") | extra):
        file = ROOT / path
        if file.is_symlink() or not file.resolve().is_relative_to(ROOT):
            raise ValueError("Unsupported symlink in checkout")
        if file.is_file():
            with file.open("rb") as stream:
                files[path] = [file.stat().st_mode, hashlib.file_digest(stream, "sha256").hexdigest()]
        elif file.exists():
            raise ValueError("Unsupported submodule or special file")
        else:
            changed.add(path)
    return Snapshot(head, base, files, tuple(sorted(changed | extra)), environment_id())

"""Bounded source facts for operator diagnostics."""

from functools import cache
import hashlib
from pathlib import Path
import re
import stat
import subprocess


BUNDLE_STAMP = ".relay-source.sha256"


def bundle_sha256(root: Path) -> str:
    """Identify the image's /app files by relative name and content, independently of host metadata."""
    digest = hashlib.sha256(b"relay-bundle-v1\0")

    def visit(folder):
        for path in sorted(folder.iterdir()):
            if path == root / BUNDLE_STAMP:
                continue
            mode = path.lstat().st_mode
            if path.name.startswith(".") or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise ValueError("Expected only packaged sources")
            if stat.S_ISDIR(mode):
                visit(path)
            else:
                digest.update(path.relative_to(root).as_posix().encode() + b"\0")
                with path.open("rb") as stream:
                    digest.update(hashlib.file_digest(stream, "sha256").digest())

    visit(root)
    return digest.hexdigest()


def packaged_build(root: Path) -> dict:
    """Check the read-only build stamp at startup. It identifies packaged bytes, never a Git commit."""
    unknown = {"bundle_state": "unknown"}
    try:
        stamp = root / BUNDLE_STAMP
        info = stamp.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o222 or info.st_size != 65:
            return unknown
        expected = stamp.read_bytes()
        if not re.fullmatch(rb"[a-f0-9]{64}\n", expected):
            return unknown
        actual = bundle_sha256(root)
    except (OSError, ValueError, RecursionError):
        return unknown
    if actual.encode() != expected[:-1]:
        return {"bundle_state": "mismatch"}
    return {"bundle_state": "matched", "bundle_sha256": actual}


@cache
def source_checkout(root: Path) -> dict:
    # Packaged installs may have no Git checkout. Never search ancestor repos.
    if not (root / ".git").exists():
        return {}
    git = ["git", "-c", "core.fsmonitor=false"]
    try:
        head = subprocess.run(
            [*git, "rev-parse", "--verify", "HEAD"], cwd=root,
            capture_output=True, timeout=1, check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return {}
    if not re.fullmatch(rb"[a-f0-9]{40}(?:[a-f0-9]{24})?", head):
        return {}

    commit = head.decode("ascii")
    source: dict[str, str | bool] = {"commit": commit}
    try:
        result = subprocess.run(
            [*git, "diff", "--no-ext-diff", "--quiet", "--ignore-submodules=all", commit, "--"],
            cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1,
        )
    except (OSError, subprocess.SubprocessError):
        return source
    if result.returncode in (0, 1):
        source["tracked_changes"] = result.returncode == 1
    return source


if __name__ == "__main__":
    print(bundle_sha256(Path(__file__).resolve().parents[1]))

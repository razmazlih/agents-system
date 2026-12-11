"""Provision a frozen evaluator backup through Relay's ordinary restore commands."""

import re

from scripts import archive, system_archive
from scripts.accept_repository_model import CriterionFailed, require
from scripts.relay_next_judgment import private_json


_LABEL = re.compile(r"[a-z][a-z0-9-]{0,39}")
_SHA = re.compile(r"[0-9a-f]{64}")


def validate(value, grade):
    if not isinstance(value, dict) or set(value) != {"id", "format", "project", "sha256"}:
        raise ValueError("private_state_archive_invalid")
    allowed = {"system"} if grade == "page_state" else {"system", "workbench"} if grade == "recovery" else set()
    if (not isinstance(value["format"], str) or value["format"] not in allowed
            or any(not isinstance(value[key], str) or not _LABEL.fullmatch(value[key]) for key in ("id", "project"))
            or not isinstance(value["sha256"], str) or not _SHA.fullmatch(value["sha256"])):
        raise ValueError("private_state_archive_invalid")
    return value


def restore(spec, bundles, root):
    """Restore an approved synthetic archive into a new disposable service home."""
    require(bundles is not None, "state_archive_directory_required")
    bundle = bundles / spec["id"]
    try:
        require(bundle == bundle.resolve(strict=True) and bundle.is_dir(), "state_archive_unavailable")
        if spec["format"] == "system":
            destination = root / "restored"
            system_archive.restore(bundle, destination, spec["sha256"])
            (destination / "data").rename(destination / "state")
            return destination
        approved, observed = private_json(bundle / archive.MANIFEST, maximum=32 * archive.CHUNK)
        require(observed == spec["sha256"], "state_archive_digest_mismatch")
        copied = archive.restore(bundle, root / "state")
        require(copied == approved, "state_archive_changed_during_restore")
        return root
    except CriterionFailed:
        raise
    except system_archive.ArchivePlatformError:
        raise CriterionFailed("state_restore_platform_unsupported") from None
    except (ValueError, OSError, RuntimeError):
        raise CriterionFailed("state_archive_validation_failed") from None

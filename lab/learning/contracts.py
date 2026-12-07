"""Bounds for local evaluation records and stable evidence identifiers."""

import hashlib
import json
import re


class LearningError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def matching(value, pattern):
    if type(value) is not str or re.fullmatch(pattern, value, flags=re.ASCII) is None:
        raise LearningError("invalid_input")
    return value


def bounded(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise LearningError("invalid_input")
    return value


def json_object(value, limit=32768):
    if type(value) is not dict:
        raise LearningError("invalid_input")
    try:
        raw = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
        # PostgreSQL refuses U+0000 in JSONB. Check the serialized representation in addition to text inputs.
        if len(raw) > limit or b"\\u0000" in raw:
            raise ValueError
        return raw
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise LearningError("invalid_input") from None


def identity(value):
    return hashlib.sha256(json_object(value, 65536)).hexdigest()

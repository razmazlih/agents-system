"""A function-body constraint may narrow an authorized edit, never grant access."""

import ast
import re


def changed_body(before, after, symbol, *, max_bytes):
    """Return the revised tree and function only if the surrounding bytes match."""
    def locate(content):
        if len(content) > max_bytes:
            raise ValueError("module size")
        if re.search(br"coding[:=]\s*[-\w.]+", b"\n".join(content.split(b"\n", 2)[:2])):
            raise ValueError("source encoding")
        tree = ast.parse(content.decode("utf-8"))
        values = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == symbol]
        if len(values) != 1:
            raise ValueError("a unique top level function is required")
        fn = values[0]
        # Python reports UTF-8 offsets after universal newline handling.
        starts = [0, *(match.end() for match in re.finditer(br"\r\n?|\n", content))]
        first = fn.body[0]
        return tree, fn, starts[first.lineno - 1] + first.col_offset, starts[fn.end_lineno - 1] + fn.end_col_offset

    _, _, old_start, old_end = locate(before)
    tree, fn, start, end = locate(after)
    if before[:old_start] != after[:start] or before[old_end:] != after[end:]:
        raise ValueError("outside the requested function")
    return tree, fn

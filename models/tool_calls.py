"""Bounded operator-owned Ollama schemas and untrusted action proposals."""

import json
import re
from dataclasses import dataclass


NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
MAX_SCHEMA_BYTES = 8_192
MAX_ARGUMENT_BYTES = 16_000
_TYPE = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}
_LIMITS = {"array": ("minItems", "maxItems", 64), "string": ("minLength", "maxLength", MAX_ARGUMENT_BYTES),
           "integer": ("minimum", "maximum", 2**53 - 1)}
_FIELDS = {"object": {"properties", "required", "additionalProperties"}, "array": {"items"},
           "string": set(), "integer": set(), "boolean": set()}


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _schema(node, depth=0):
    if depth > 6 or type(node) is not dict or type(kind := node.get("type")) is not str or kind not in _TYPE:
        raise ValueError("Invalid native tool schema type")
    limits = _LIMITS.get(kind)
    allowed = {"type", "description", "enum"} | _FIELDS[kind] | (set(limits[:2]) if limits else set())
    if node.keys() - allowed:
        raise ValueError("Unsupported native tool schema field")
    if "description" in node and (type(node["description"]) is not str or len(node["description"]) > 400):
        raise ValueError("Invalid native tool parameter description")
    if "enum" in node:
        options = node["enum"]
        if (kind in {"object", "array"} or type(options) is not list or not 1 <= len(options) <= 32
                or any(type(item) is not _TYPE[kind] for item in options)):
            raise ValueError("Invalid native tool enumeration")
    if limits:
        lower, upper, ceiling = limits
        floor = -ceiling if kind == "integer" else 0
        low, high = node.get(lower, floor), node.get(upper, ceiling)
        if type(low) is not int or type(high) is not int or not floor <= low <= high <= ceiling:
            raise ValueError("Invalid native tool parameter limits")
    if kind == "array":
        _schema(node.get("items"), depth + 1)
    if kind == "object":
        props, required = node.get("properties"), node.get("required", [])
        if (node.get("additionalProperties") is not False or type(props) is not dict or len(props) > 32
                or any(type(name) is not str or not NAME.fullmatch(name) for name in props)
                or type(required) is not list or any(type(name) is not str or name not in props for name in required)
                or len(set(required)) != len(required)):
            raise ValueError("Native tool objects require a closed property schema")
        for child in props.values():
            _schema(child, depth + 1)


def _matches(value, node):
    kind = node["type"]
    if type(value) is not _TYPE[kind] or ("enum" in node and value not in node["enum"]):
        return False
    limits = _LIMITS.get(kind)
    if limits:
        lower, upper, ceiling = limits
        size = value if kind == "integer" else len(value)
        floor = -ceiling if kind == "integer" else 0
        if not node.get(lower, floor) <= size <= node.get(upper, ceiling):
            return False
    if kind == "string":
        return "\x00" not in value
    if kind == "array":
        return all(_matches(item, node["items"]) for item in value)
    if kind == "object":
        props = node["properties"]
        return (set(node.get("required", ())) <= value.keys() <= props.keys()
                and all(_matches(item, props[key]) for key, item in value.items()))
    return True


@dataclass(frozen=True)
class ToolSpec:
    """An application-owned action schema. No executable callback is accepted."""

    name: str
    description: str
    parameters: dict

    def payload(self):
        if (type(self.name) is not str or not NAME.fullmatch(self.name) or type(self.description) is not str
                or not 1 <= len(self.description) <= 400):
            raise ValueError("Invalid native tool name or description")
        _schema(self.parameters)
        if self.parameters["type"] != "object":
            raise ValueError("Native tool arguments require an object")
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                "parameters": self.parameters}}


@dataclass(frozen=True)
class ToolCall:
    """A validated proposal. The caller still owns execution scope and authorization."""

    name: str
    arguments: dict


def prepare_tools(tools):
    if type(tools) not in (tuple, list) or len(tools) > 8 or any(type(tool) is not ToolSpec for tool in tools):
        raise ValueError("Invalid native tool list")
    payload = [tool.payload() for tool in tools]
    if len({tool.name for tool in tools}) != len(tools):
        raise ValueError("Duplicate native tool name")
    wire = _encoded(payload)
    if len(wire) > MAX_SCHEMA_BYTES:
        raise ValueError("Native tool schemas exceed the byte limit")
    # Freeze an independent snapshot for asynchronous provider dispatch.
    return json.loads(wire), len(wire) if tools else 0


def parse_call(calls, tools, maximum):
    if type(calls) is not list or len(calls) != 1 or type(calls[0]) is not dict:
        raise ValueError("Expected exactly one native tool call")
    function = calls[0].get("function")
    if type(function) is not dict:
        raise ValueError("Invalid native tool call")
    name, arguments = function.get("name"), function.get("arguments")
    spec = next((tool["function"] for tool in tools if tool["function"]["name"] == name), None)
    if (spec is None or not _matches(arguments, spec["parameters"])
            or len(_encoded(arguments)) > min(MAX_ARGUMENT_BYTES, maximum)):
        raise ValueError("Invalid native tool name or arguments")
    return ToolCall(name, arguments)

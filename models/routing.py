"""Versioned local model profiles and routing requirements."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


MODEL_CATALOG_VERSION = 1
CAPABILITIES = frozenset({
    "conversation", "analysis", "structured", "synthesis", "coding", "reasoning", "hebrew",
})
_REQUIRED = frozenset({
    "name", "capabilities", "context_tokens", "quality", "latency_ms", "memory_mib", "available",
})
_METADATA = frozenset({
    "engine", "execution", "quantization", "version", "kv_mib_per_ktoken", "recommendation_tier",
    "reasoning", "evidence", "source", "measurement_ref", "priority",
})
STRENGTHS = ("instant", "weak", "medium", "deep", "strong")
EFFORTS = ("none", "low", "medium", "high")
LIGHTWEIGHT_ACTIONS = frozenset({"intent", "tool_selection", "extraction", "lookup", "format", "formatting"})


@dataclass(frozen=True)
class RouteRequest:
    capability: str
    prefer_quality: bool = True
    reasoning: bool | None = None
    strength: str | None = None
    action: str = "answer"
    complexity: str = "standard"
    language: str | None = None
    domain: str | None = None
    requires_tools: bool = False
    requires_structured: bool = False
    # Transient hint from the gateway receipt of the answer under review.
    # Never a pin, an authorization, or a measure of answer quality.
    review_digest: str | None = None

    def __post_init__(self):
        if (self.capability not in CAPABILITIES or type(self.prefer_quality) is not bool
                or self.reasoning is not None and type(self.reasoning) is not bool
                or self.strength is not None and self.strength not in STRENGTHS
                or self.complexity not in {"routine", "standard", "complex"}
                or not _route_label(self.action) or self.domain is not None and not _route_label(self.domain)
                or self.language is not None and self.language not in {"he", "en", "other"}
                or type(self.requires_tools) is not bool or type(self.requires_structured) is not bool
                or self.review_digest is not None and (
                    self.action != "review" or type(self.review_digest) is not str
                    or not re.fullmatch(r"[a-f0-9]{64}", self.review_digest))):
            raise ValueError("Invalid model routing requirements")

    @property
    def lightweight(self):
        return self.complexity == "routine" or (
            self.action in LIGHTWEIGHT_ACTIONS and self.complexity != "complex"
        )

    @property
    def software_action(self):
        # JSON describes a response format. A structured patch still needs
        # software skill, while a routine intent decision can stay inexpensive.
        return self.capability == "coding" or (self.domain == "software" and not self.lightweight)

    def requested_effort(self, mode):
        if self.reasoning is False or self.strength == "instant":
            return "none"
        if self.strength is None:
            return "medium" if self.reasoning or mode == "maximum-intelligence" or (
                self.prefer_quality and self.capability in {"analysis", "reasoning", "coding", "synthesis"}
            ) else "none"
        if self.lightweight and not self.reasoning:
            return "none"
        if self.requires_structured and self.complexity != "complex" and not self.reasoning:
            return "none"
        if self.strength == "weak":
            return "low" if self.complexity == "complex" or self.reasoning else "none"
        if self.strength == "medium":
            return "low" if self.complexity == "complex" or self.reasoning else "none"
        if self.strength == "deep":
            return "medium" if self.complexity == "complex" or self.reasoning else "low"
        return "high" if self.complexity == "complex" or self.reasoning else "medium"


def _route_label(value):
    return isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,39}", value)


@dataclass(frozen=True)
class LocalModelProfile:
    name: str
    capabilities: frozenset[str]
    context_tokens: int
    quality: int | None
    latency_ms: int | None
    memory_mib: int
    available: bool
    engine: str = "any"
    execution: str = "auto"
    quantization: str | None = None
    version: str | None = None
    kv_mib_per_ktoken: int = 128
    recommendation_tier: int | None = None
    reasoning: str = "default"
    evidence: str = "operator"
    source: str | None = None
    measurement_ref: str | None = None
    priority: int = 1
    observed_capabilities: frozenset[str] = frozenset()
    thinking_controls: tuple[bool | str, ...] = ()
    digest: str | None = None


def _integer(value, low, high) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid local model profile limit")
    return value


def _optional_integer(value, low, high) -> int | None:
    return None if value is None else _integer(value, low, high)


def _label(value, limit=100) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not 1 <= len(value) <= limit or not value.isprintable():
        raise ValueError("Invalid local model profile label")
    return value


def _choice(value, options) -> str:
    if not isinstance(value, str) or value not in options:
        raise ValueError("Invalid local model profile option")
    return value


def _source(value) -> str | None:
    value = _label(value, 512)
    if value is not None:
        url = urlsplit(value)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("Invalid local model profile source")
    return value


def load_profiles(raw: str, validate_name) -> tuple[LocalModelProfile, ...]:
    if len(raw) > 40_000:
        raise ValueError("Local model catalog is too large")
    data = json.loads(raw or "[]")
    if isinstance(data, dict):
        if (set(data) != {"version", "models"} or type(data["version"]) is not int
                or data["version"] != MODEL_CATALOG_VERSION):
            raise ValueError("Unsupported local model catalog version")
        rows = data["models"]
    else:
        rows = data
    if not isinstance(rows, list) or len(rows) > 32:
        raise ValueError("Invalid local model catalog")
    profiles = []
    for row in rows:
        if (not isinstance(row, dict) or not _REQUIRED <= row.keys() <= _REQUIRED | _METADATA
                or type(row["available"]) is not bool):
            raise ValueError("Invalid local model profile")
        capabilities = row["capabilities"]
        if (not isinstance(capabilities, list) or not capabilities
                or any(not isinstance(item, str) or item not in CAPABILITIES for item in capabilities)
                or len(set(capabilities)) != len(capabilities)):
            raise ValueError("Invalid local model capabilities")
        engine = row.get("engine", "any")
        if not isinstance(engine, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", engine):
            raise ValueError("Invalid local model engine")
        evidence = _choice(row.get("evidence", "operator"), {"operator", "estimate", "vendor", "measured"})
        measurement_ref = _label(row.get("measurement_ref"), 512)
        if evidence == "measured" and measurement_ref is None:
            raise ValueError("Measured profiles require a measurement reference")
        profiles.append(LocalModelProfile(
            validate_name(row["name"]), frozenset(capabilities),
            _integer(row["context_tokens"], 256, 2_000_000), _optional_integer(row["quality"], 1, 100),
            _optional_integer(row["latency_ms"], 1, 900_000),
            _integer(row["memory_mib"], 1, 1_000_000), row["available"],
            engine=engine,
            execution=_choice(row.get("execution", "auto"), {"auto", "cpu", "gpu"}),
            quantization=_label(row.get("quantization")),
            version=_label(row.get("version")),
            kv_mib_per_ktoken=_integer(row.get("kv_mib_per_ktoken", 128), 0, 32_768),
            recommendation_tier=_optional_integer(row.get("recommendation_tier"), 0, 5),
            reasoning=_choice(row.get("reasoning", "default"), {"default", "ollama_qwen", "ollama_boolean"}),
            evidence=evidence, source=_source(row.get("source")), measurement_ref=measurement_ref,
            priority=_integer(row.get("priority", 1), 1, 100),
        ))
    if len({profile.name for profile in profiles}) != len(profiles):
        raise ValueError("Duplicate local model profile")
    return tuple(profiles)


def load_builtin_profiles(validate_name) -> tuple[LocalModelProfile, ...]:
    path = Path(__file__).with_name("local_catalog.json")
    return load_profiles(path.read_text(encoding="utf-8"), validate_name)

"""Administrator-owned routing and endpoint configuration."""

import ipaddress
import json
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from .hardware_policy import HardwarePolicy
from .routing import LocalModelProfile, _integer, load_profiles


def _endpoint(raw: str, *, service: str = "") -> str:
    # Reject URL constructs with different meanings across URL/HTTP parsers.
    if not isinstance(raw, str) or re.search(r"[\s\\?#@\x00-\x1f\x7f]", raw):
        raise ValueError("Invalid provider URL")
    try:
        url = httpx.URL(raw)
    except httpx.InvalidURL:
        raise ValueError("Invalid provider URL") from None
    if not url.host or url.scheme not in {"http", "https"}:
        raise ValueError("Invalid provider URL scheme or host")
    if not re.fullmatch(r"(?:/[a-zA-Z0-9_-]+)*/v1/?", url.path):
        raise ValueError("Provider URL must be an API base ending in /v1")
    if url.host == "localhost":
        url = url.copy_with(host="127.0.0.1")
    try:
        loopback = ipaddress.ip_address(url.host).is_loopback
    except ValueError:
        loopback = False
    compose_service = service in {"ollama", "vllm"} and url.host == service
    desktop_ollama = (service == "docker-desktop"
                      and str(url).rstrip("/") == "http://host.docker.internal:11434/v1")
    if not (loopback or compose_service or desktop_ollama):
        raise ValueError("Local provider requires loopback or an explicitly trusted Compose service")
    return str(url).rstrip("/")


def _bounded_number(value, minimum, maximum):
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError("Invalid model timing limit")
    return number


def _model(value: str):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", value):
        raise ValueError("Invalid model identifier")
    return value


def _local_model(value: str):
    value = _model(value)
    if re.search(r"(?:^|[-._:/])cloud(?:$|[-._:/])", value, re.IGNORECASE):
        raise ValueError("Use a locally installed model")
    return value


@dataclass(frozen=True)
class Settings:
    provider: str
    local_url: str
    local_model: str
    timeout: float
    mock_delay: float
    local_models: dict[str, str] = field(default_factory=dict)
    local_catalog: tuple[LocalModelProfile, ...] = ()
    local_memory_mib: int = 1_000_000
    require_local_response_model: bool = False
    hardware_policy: HardwarePolicy | None = None
    compose_ollama_selection: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, *, workbench=False):
        env = os.environ if env is None else env
        provider = env.get("MODEL_PROVIDER") or "local"
        routes = json.loads(env.get("MODEL_ROUTES") or "{}")
        if provider not in {"local", "mock"} or env.get("MODEL_FALLBACK") or routes != {}:
            raise ValueError("Use a local provider without provider routes or fallback")
        compose = env.get("RELAY_COMPOSE") == "1"
        local_url = _endpoint(env.get("MODEL_LOCAL_URL") or "http://127.0.0.1:11434/v1",
                              service=env.get("MODEL_LOCAL_SERVICE", "") if compose else "")
        native = (workbench and provider == "local" and not compose
                  and (env.get("MODEL_LOCAL_ENGINE") or ("ollama" if urlsplit(local_url).port == 11434 else "")) == "ollama")
        if native:
            env = {**env, "MODEL_HARDWARE_MODE": env.get("MODEL_HARDWARE_MODE") or "auto",
                   "MODEL_CONTEXT_TOKENS": env.get("MODEL_CONTEXT_TOKENS") or "8192",
                   "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1"}
        name = env.get("MODEL_LOCAL_NAME")
        local_model = _local_model(name) if name else ""
        local_overrides = json.loads(env.get("MODEL_LOCAL_MODELS") or "{}")
        if (not isinstance(local_overrides, dict) or len(local_overrides) > 128
                or any(not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", key) for key in local_overrides)):
            raise ValueError("Invalid agent-to-local-model mapping")
        local_models = {key: _local_model(value) for key, value in local_overrides.items()}
        timeout = _bounded_number(env.get("MODEL_TIMEOUT_SECONDS") or 120, 0.01, 3600)
        delay = _bounded_number(env.get("MODEL_MOCK_DELAY_MS", 0), 0, 60_000) / 1_000
        catalog = load_profiles(env.get("MODEL_LOCAL_CATALOG", ""), _local_model)
        memory = _integer(int(env.get("MODEL_LOCAL_MAX_MEMORY_MIB") or 1_000_000), 1, 1_000_000)
        strict_identity = env.get("MODEL_LOCAL_REQUIRE_RESPONSE_MODEL", "0")
        if strict_identity not in {"0", "1"}:
            raise ValueError("MODEL_LOCAL_REQUIRE_RESPONSE_MODEL expects 0 or 1")
        hardware_policy = HardwarePolicy.from_env(env, local_url) if provider == "local" else None
        compose_ollama_selection = (
            compose
            and local_url in {"http://ollama:11434/v1", "http://host.docker.internal:11434/v1"}
            and provider == "local"
            and hardware_policy is None and not catalog
        )
        return cls(provider, local_url, local_model, timeout, delay, local_models=local_models,
                   local_catalog=catalog, local_memory_mib=memory, require_local_response_model=strict_identity == "1",
                   hardware_policy=hardware_policy, compose_ollama_selection=compose_ollama_selection)

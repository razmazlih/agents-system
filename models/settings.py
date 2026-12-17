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

from .desktop import FALLBACK_CONTEXT, FALLBACK_MIB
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


def _compose_memory_mib(value: str) -> int:
    # The backend does not share the inference container's cgroup. Read the
    # same operator-owned envelope Compose applies to the Ollama service.
    match = re.fullmatch(r"([0-9]{1,12})([bkmgt]?)(?:i?b)?", value.lower())
    if match is None:
        raise ValueError("Invalid Ollama container memory limit")
    units = {"": 1, "b": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}
    return _integer(int(match[1]) * units[match[2]] // (1024**2), 1, 1_000_000)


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
    inference_scope: str = "process_host"
    inference_memory_mib: int | None = None
    inference_execution: str = "auto"
    fixed_engine: bool = False
    desktop_telemetry: bool = False
    edit_output_tokens: int = 3600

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
        endpoint = urlsplit(local_url)
        compose_ollama = compose and endpoint.hostname in {"ollama", "host.docker.internal"}
        local_engine = env.get("MODEL_LOCAL_ENGINE") or ("ollama" if endpoint.port == 11434 else "")
        adaptive_ollama = local_engine == "ollama" and (
            workbench or bool(env.get("MODEL_HARDWARE_MODE")) or env.get("MODEL_LOCAL_ENGINE") == "ollama"
        )
        managed_ollama = provider == "local" and (compose_ollama or adaptive_ollama)
        fixed = not managed_ollama and provider == "local" and (endpoint.hostname == "vllm" or local_engine == "vllm")
        telemetry = env.get("RELAY_DESKTOP_TELEMETRY") or "0"
        if telemetry not in {"0", "1"} or telemetry == "1" and (
                not managed_ollama or endpoint.hostname != "host.docker.internal"):
            raise ValueError("Desktop telemetry requires native Ollama over Docker Desktop")
        scope, inference_memory, execution = "process_host", None, "auto"
        if managed_ollama:
            env = {**env, "MODEL_LOCAL_ENGINE": "ollama",
                   "MODEL_HARDWARE_MODE": env.get("MODEL_HARDWARE_MODE") or "auto",
                   "MODEL_CONTEXT_TOKENS": env.get("MODEL_CONTEXT_TOKENS") or "8192",
                   "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1"}
            if compose_ollama:
                sidecar = endpoint.hostname == "ollama"
                scope = "ollama_container" if sidecar else "desktop_host"
                profiles = {profile.strip() for profile in env.get("COMPOSE_PROFILES", "").split(",")}
                default_execution = "gpu" if "gpu" in profiles or env.get("RELAY_PROFILE") == "gpu" else "cpu"
                execution = (env.get("COMPOSE_OLLAMA_EXECUTION") or default_execution) if sidecar else "gpu"
                if execution not in {"cpu", "gpu"}:
                    raise ValueError("Invalid Ollama execution form")
                if sidecar:
                    inference_memory = _compose_memory_mib(env.get("OLLAMA_MEMORY_LIMIT") or "8g")
                    context = int(env.get("OLLAMA_CONTEXT_LENGTH") or "4096")
                    env["MODEL_CONTEXT_TOKENS"] = str(min(int(env["MODEL_CONTEXT_TOKENS"]), context))
                else:
                    if configured := env.get("COMPOSE_OLLAMA_HOST_MEMORY_MIB"):
                        inference_memory = _integer(int(configured), 1024, 1_000_000)
                    elif telemetry == "0":
                        inference_memory = FALLBACK_MIB
                    if inference_memory is not None and inference_memory <= FALLBACK_MIB:
                        env["MODEL_CONTEXT_TOKENS"] = str(min(int(env["MODEL_CONTEXT_TOKENS"]), FALLBACK_CONTEXT))
                # Engine KV preallocation can exceed the number of calls this
                # client submits. A client-side limit cannot reclaim those bytes.
                slots = _integer(int(env.get("OLLAMA_NUM_PARALLEL") or 1), 1, 64) if sidecar else 1
                reserved = _integer(int(env.get("MODEL_ENGINE_PARALLEL") or slots), 1, 64)
                client = _integer(int(env.get("MODEL_LOCAL_MAX_PARALLEL") or slots), 1, 64)
                env["MODEL_ENGINE_PARALLEL"] = str(max(slots, reserved))
                env["MODEL_LOCAL_MAX_PARALLEL"] = str(min(slots, reserved, client))
                loaded = int(env.get("OLLAMA_MAX_LOADED_MODELS") or 1) if sidecar else 1
                env["MODEL_LOCAL_MAX_DISTINCT_MODELS"] = str(min(loaded, int(env.get("MODEL_LOCAL_MAX_DISTINCT_MODELS") or loaded)))
        name = None if managed_ollama else env.get("MODEL_LOCAL_NAME")
        local_model = _local_model(name) if name else ""
        local_overrides = {} if managed_ollama or fixed else json.loads(env.get("MODEL_LOCAL_MODELS") or "{}")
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
        hardware_policy = HardwarePolicy.from_env(env, local_url) if provider == "local" and not fixed else None
        return cls(provider, local_url, local_model, timeout, delay, local_models=local_models,
                   local_catalog=catalog, local_memory_mib=memory, require_local_response_model=strict_identity == "1",
                   hardware_policy=hardware_policy, inference_scope=scope, inference_memory_mib=inference_memory,
                   inference_execution=execution, fixed_engine=fixed, desktop_telemetry=telemetry == "1",
                   edit_output_tokens=_integer(int(env.get("MODEL_EDIT_OUTPUT_TOKENS") or 3600), 3600, 24_576))

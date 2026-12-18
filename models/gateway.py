"""Policy, capability routing and accounting for bounded model requests."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import groupby

from .budget import BudgetExceeded, ModelError, RunBudget, Usage
from .hardware import Inventory, ModelDetails, OllamaInventory
from .providers import STRUCTURED_TEMPERATURE, ProviderIdentityError, ProviderUnavailable, chat_reply, mock_reply
from .resources import ResourceManager, ResourceUnavailable, inference_probe
from .route_evidence import RouteEvidence
from .routing import EFFORTS, MODEL_CATALOG_VERSION, LocalModelProfile, RouteRequest, load_builtin_profiles
from .settings import Settings, _local_model
from .tool_calls import ToolCall, prepare_tools


_runtime_pin = ContextVar("relay_runtime_model_pin", default=None)


@dataclass(frozen=True)
class _RuntimePin:
    gateway: "Gateway"
    model: str
    digest: str | None
    before_dispatch: Callable[[], Awaitable[None]] | None


@dataclass(frozen=True)
class Generation:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: int
    simulated: bool
    estimated: bool
    truncated: bool = False
    routing: tuple[str, ...] = ()
    provider_ms: dict[str, int] | None = None
    tool_call: ToolCall | None = None
    reasoning_requested: str | None = None
    reasoning_applied: str | None = None
    reasoning_observed: bool | None = None
    output_limit: int | None = None
    evidence_key: tuple | None = None
    response_model: str | None = None
    inventory_digest: str | None = None
    context_tokens: int | None = None
    resident_before_dispatch: bool | None = None
    resource_wait_ms: int | None = None
    profile_evidence: str | None = None
    temperature: float | None = None


@dataclass(frozen=True)
class Route:
    provider: str
    model: str
    profile: LocalModelProfile | None = None
    output_limit: int = 0
    reason: str = "configured"
    tool_output_limit: int = 0


class Gateway:
    def __init__(self, settings: Settings, *, transport=None, resources=None, ollama_context=None, pinned_model=None, workbench=False):
        self.settings = settings
        self._transport = transport
        self._ollama_context = ollama_context
        self._instance_pin = _local_model(pinned_model) if pinned_model is not None else None
        self._inferred_models: set[str] = set()
        self._ollama_details: dict[str, ModelDetails] = {}
        self._inventory_keys: dict[str, tuple] = {}
        self._details_attempted: dict[str, float] = {}
        self._inventory_client = None
        self._unavailable_until: dict[str, float] = {}
        self._evidence = RouteEvidence()
        policy = settings.hardware_policy
        self.resources = resources
        self._catalog = {profile.name: profile for profile in settings.local_catalog}
        self._configured_models = frozenset(self._catalog)
        self.uses_ollama = bool(policy and policy.engine == "ollama")
        self.native_selection = self.uses_ollama and (workbench or settings.inference_scope != "process_host")
        # Compatibility for callers checking whether read-only Ollama status is supported.
        self.model_selection_enabled = self.uses_ollama
        if policy is not None:
            if self.uses_ollama:
                self._inventory_client = OllamaInventory(settings.local_url, transport)
            if self.resources is None:
                self.resources = ResourceManager(
                    mode=policy.mode, profile=policy.profile, engine=policy.engine, endpoint=settings.local_url,
                    memory_limit_mib=settings.local_memory_mib, parallel_limit=policy.parallel_limit,
                    context_limit=policy.context_limit, loaded_limit=policy.loaded_limit,
                    engine_parallel=policy.engine_parallel, inventory=self._inventory_client,
                    probe=inference_probe(settings.inference_scope, settings.inference_memory_mib,
                                          settings.inference_execution, desktop_telemetry=settings.desktop_telemetry),
                )
            if self.uses_ollama:
                for profile in load_builtin_profiles(_local_model):
                    self._catalog.setdefault(profile.name, profile)

    @classmethod
    def from_env(cls, env=None, *, transport=None, resources=None, ollama_context=None, selection_path=None,
                 pinned_model=None):
        # The workbench/Compose endpoint owns the default policy. Its old selection
        # file is intentionally ignored, including after process restart.
        settings = Settings.from_env(env, workbench=selection_path is not None)
        return cls(settings, transport=transport, resources=resources, ollama_context=ollama_context,
                   pinned_model=pinned_model, workbench=selection_path is not None)

    async def refresh_hardware(self):
        if self.resources is None:
            return
        await self.resources.refresh()
        if self.uses_ollama:
            self._refresh_model_identities()
            now = time.monotonic()
            candidates = [name for name in self._installed_chat_models()
                          if name not in self._ollama_details and self._needs_show(name)
                          and self._details_attempted.get(name, 0) <= now]
            pin = self._pin()
            if pin in candidates:
                candidates.remove(pin)
                candidates.insert(0, pin)
            await asyncio.gather(*(self._discover_capabilities(name) for name in candidates[:8]))

    async def refresh_local_models(self):
        await self.refresh_hardware()

    def _model_inventory(self):
        return self.resources.inventory if self.resources is not None else Inventory()

    def _installed_chat_models(self):
        if self._model_inventory().installed is None:
            return ()
        names = sorted(self._inventory_keys, key=lambda name: (self._inventory_keys[name][1] or 0, name))
        return tuple(name for name in names
                     if (capabilities := self._model_capabilities(name)) is None or "completion" in capabilities)

    def _refresh_model_identities(self):
        inventory = self._model_inventory()
        if inventory.installed is None:
            return
        new = dict(inventory.digests)
        installed = set(inventory.installed)
        weights, quantizations = dict(inventory.weights), dict(inventory.quantizations)
        contexts, features = dict(inventory.contexts), dict(inventory.capabilities)
        keys = {name: (new.get(name), weights.get(name), quantizations.get(name), contexts.get(name), features.get(name))
                for name in installed}
        cached = self._inferred_models | self._ollama_details.keys() | self._unavailable_until.keys()
        for name in cached | self._details_attempted.keys():
            if name not in installed or self._inventory_keys.get(name) != keys[name]:
                self._inferred_models.discard(name)
                self._ollama_details.pop(name, None)
                self._unavailable_until.pop(name, None)
                self._details_attempted.pop(name, None)
        self._inventory_keys = keys

    def _needs_show(self, name):
        digest, _, _, _, capabilities = self._inventory_keys[name]
        # Production inventory includes a digest. Look up its exact controls
        # instead of depending on the name or assuming every think value works.
        return capabilities is None or ("completion" in capabilities and digest is not None)

    async def _discover_capabilities(self, name):
        inventory = self._model_inventory()
        if (name in (inventory.installed or ()) and self._inventory_client is not None
                and name not in self._ollama_details and self._needs_show(name)
                and self._details_attempted.get(name, 0) <= time.monotonic()):
            retry_at = self._details_attempted[name] = time.monotonic() + 15
            identity = self._inventory_keys.get(name)
            try:
                details = await self._inventory_client.model_details(name)
            except asyncio.CancelledError:
                if self._details_attempted.get(name) == retry_at:
                    self._details_attempted.pop(name)
                raise
            if (details is not None and identity == self._inventory_keys.get(name)
                    and name in (self._model_inventory().installed or ())):
                self._ollama_details[name] = details

    @property
    def selected_model(self):
        return None if self.uses_ollama else self.settings.local_model or None

    @property
    def auto_selection(self):
        return self.uses_ollama

    def _pin(self):
        scoped = _runtime_pin.get()
        return scoped.model if scoped and scoped.gateway is self else self._instance_pin

    def runtime_model_fixed(self, model):
        """True when a policy pin cannot change the current local model choice."""
        if pinned := self._pin():
            return pinned == model
        return self.uses_ollama and self._confirmed_chat_models() == (model,)

    def _local_choice(self, agent):
        if pin := self._pin():
            return pin
        if self.uses_ollama:
            return None
        if self.settings.fixed_engine:
            return self.settings.local_model or None
        return self.settings.local_models.get(agent, self.settings.local_model)

    def ollama_status(self):
        inventory = self._model_inventory()
        models = self._confirmed_chat_models()
        now = time.monotonic()
        available = [name for name in models if (profile := self._installed_profile(name)) is not None
                     and self._available(profile) and self._unavailable_until.get(name, 0) <= now
                     and self.resources.fits(
                         name, profile.memory_mib, min(512, self._context_window(profile)),
                         profile.kv_mib_per_ktoken, **self._admission(profile))]
        return {"service_ready": inventory.installed is not None, "selected_available": bool(available),
                "inference_verified": any(model in self._inferred_models for model in models),
                "automatic_selection": True, "selection_mode": "auto", "installed": models,
                "available": available, "loaded": [name for name in models if self.resources.loaded(name)]}

    def _confirmed_chat_models(self):
        return tuple(name for name in self._installed_chat_models()
                     if "completion" in (self._model_capabilities(name) or ()))

    def _model_capabilities(self, name):
        details = self._ollama_details.get(name)
        identity = self._inventory_keys.get(name)
        return details.capabilities if details is not None else identity[4] if identity else None

    def _installed_profile(self, name):
        policy = self.settings.hardware_policy
        identity = self._inventory_keys.get(name)
        if identity is None or "completion" not in (capabilities := self._model_capabilities(name) or ()):
            return None
        digest, disk_weight, quantization, listed_context, _ = identity
        observed = frozenset(capabilities)
        profile = self._catalog.get(name)
        if disk_weight is None:
            return None
        details = self._ollama_details.get(name)
        context = (details.context_tokens if details else None) or listed_context
        if profile is None:
            # Completion and constrained decoding are transport features, not
            # evidence of language, reasoning, coding or analysis quality.
            profile = LocalModelProfile(name, frozenset({"conversation", "structured"}), context or policy.context_limit,
                                        None, None, disk_weight, True, engine="ollama", evidence="estimate")
        controls = details.thinking_controls if details is not None else None
        if controls is None:
            controls = (False, True) if "thinking" in observed else ()
        elif controls == (False,):
            controls = ()
        execution = profile.execution
        if name not in self._configured_models:
            # A built-in recommendation for a GPU is not a required device.
            execution = self.settings.inference_execution
        return replace(profile, memory_mib=max(profile.memory_mib, disk_weight),
                       context_tokens=min(profile.context_tokens, context or profile.context_tokens),
                       quantization=quantization or profile.quantization,
                       execution=execution, observed_capabilities=observed, thinking_controls=controls,
                       digest=digest)

    @property
    def uses_injected_transport(self):
        return self._transport is not None

    @property
    def supports_native_tools(self):
        return self.uses_ollama

    async def verify_runtime_model(self, model=None):
        """Choose or verify an installed chat identity for an explicitly pinned study."""
        if not self.uses_ollama:
            return None
        name = _local_model(model) if model is not None else self._pin()
        await self.refresh_hardware()
        if name is not None:
            await self._discover_capabilities(name)
            candidates = (self._installed_profile(name),)
        else:
            profiles = [self._installed_profile(name) for name in self._confirmed_chat_models()]
            candidates = sorted((profile for profile in profiles if profile is not None),
                                key=lambda profile: (not self.resources.loaded(profile.name), profile.memory_mib))
        for profile in candidates:
            if profile is not None and self._available(profile):
                return profile.name, self._context_window(profile)
        return None

    @contextmanager
    def pin_runtime_model(self, model, *, digest=None, before_dispatch=None):
        token = _runtime_pin.set(_RuntimePin(self, _local_model(model), digest, before_dispatch))
        try:
            yield
        finally:
            _runtime_pin.reset(token)

    def describe(self):
        cfg = self.settings
        hardware = self.resources.describe() if self.resources else None
        if hardware is not None:
            hardware["inference_scope"] = cfg.inference_scope
        tier = int(hardware["profile"][1:]) if hardware and hardware["profile"] else None
        profiles = {**self._catalog, **{name: profile for name in self._confirmed_chat_models()
                                     if (profile := self._installed_profile(name)) is not None}}
        return {
            "provider": cfg.provider,
            "models": {"mock": "deterministic-v1", "local": self.selected_model},
            **({"ollama": self.ollama_status()} if self.model_selection_enabled else {}),
            "local_models": dict(cfg.local_models),
            "local_catalog_version": MODEL_CATALOG_VERSION if profiles else None,
            "local_catalog": [
                {"name": profile.name, "capabilities": sorted(profile.capabilities),
                 "context_tokens": profile.context_tokens, "quality": profile.quality,
                 "latency_ms": profile.latency_ms, "memory_mib": profile.memory_mib,
                 "available": self._available(profile),
                 "engine": profile.engine, "execution": profile.execution, "quantization": profile.quantization,
                 "version": profile.version, "evidence": profile.evidence, "source": profile.source,
                 "engine_capabilities": sorted(profile.observed_capabilities),
                 "thinking_controls": profile.thinking_controls,
                 "measurement_ref": profile.measurement_ref, "recommendation_tier": profile.recommendation_tier,
                 "within_reference_tier": profile.recommendation_tier <= tier
                 if tier is not None and profile.recommendation_tier is not None else None,
                 "kv_mib_per_ktoken": profile.kv_mib_per_ktoken,
                 "installed": self.resources.installed(profile.name) if self.resources else None,
                 "loaded": self.resources.loaded(profile.name) if hardware and hardware["loaded"] is not None else None}
                for profile in profiles.values()
            ],
            "timeout_seconds": cfg.timeout,
            "hardware": hardware,
        }

    def _schema_bytes(self, schema, json_object, native_tools):
        if schema is None:
            return 0
        if (not self.uses_ollama or not json_object or native_tools or type(schema) is not dict
                or schema.get("type") != "object"):
            raise ModelError("A response schema requires a structured Ollama route without tools")
        try:
            size = len(json.dumps(schema, allow_nan=False, separators=(",", ":")).encode())
        except (TypeError, ValueError, RecursionError):
            raise ModelError("Invalid structured response schema") from None
        if size > 4096:
            raise ModelError("Structured response schema exceeds the byte limit")
        return size

    def _output_ceiling(self, requirements):
        if (self.uses_ollama and requirements and requirements.requires_structured
                and requirements.software_action and requirements.action == "implementation"):
            return max(8192, self.settings.edit_output_tokens)
        return 8192

    def edit_allowance(self, system, prompt, schema, budget, *, reserve):
        """Spend only spare local headroom on a larger edit. Ordinary limits still apply at dispatch."""
        if not self.uses_ollama or self.settings.edit_output_tokens <= 3600:
            return 3600
        size = len(system.encode()) + len(prompt.encode()) + self._schema_bytes(schema, True, ())
        spare = budget.remaining_tokens - self._input_estimate("local", size) - reserve
        return max(3600, min(self.settings.edit_output_tokens, spare))

    async def generate(self, *, agent: str, system: str, prompt: str, budget: RunBudget,
                       allow_external: bool = False, max_output_tokens: int = 256, min_output_tokens: int | None = None,
                       requirements: RouteRequest | None = None, json_object: bool = False, on_delta=None,
                       strengthen_after: str | None = None, on_status=None, native_tools=(), on_route=None,
                       response_schema: dict | None = None) -> Generation:
        if requirements is not None and requirements.requires_structured and type(json_object) is bool:
            json_object = True
        if (json_object or native_tools) and on_delta is not None:
            raise ModelError("Structured model output cannot be streamed to the user")
        if allow_external:
            raise ModelError("Only local model inference is supported")
        if type(json_object) is not bool or json_object and requirements is None:
            raise ModelError("Structured JSON output requires a local capability route")
        schema_bytes = self._schema_bytes(response_schema, json_object, native_tools)
        tools, tool_bytes = (), 0
        if native_tools != ():
            if requirements is None:
                raise ModelError("Native tool proposals require a local capability route")
            try:
                tools, tool_bytes = prepare_tools(native_tools)
            except (TypeError, ValueError, RecursionError):
                raise ModelError("Invalid or oversized native tool schema") from None
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= self._output_ceiling(requirements):
            raise ModelError("Invalid model output limit")
        if min_output_tokens is not None and (type(min_output_tokens) is not int
                or not 1 <= min_output_tokens <= max_output_tokens):
            raise ModelError("Invalid minimum model output limit")
        if not isinstance(agent, str) or not 1 <= len(agent) <= 100:
            raise ModelError("Invalid agent identifier")
        if not isinstance(system, str) or not isinstance(prompt, str) or len(system) + len(prompt) > 256_000:
            raise ModelError("Invalid or oversized model input")
        try:
            input_bytes = len(system.encode("utf-8")) + len(prompt.encode("utf-8")) + schema_bytes
        except UnicodeEncodeError:
            raise ModelError("Invalid model input encoding") from None
        if input_bytes > 256_000:
            raise ModelError("Model input exceeded the byte limit")
        if requirements is not None and requirements.requires_tools and not tools:
            raise ModelError("Required native tools need a validated tool schema")
        if json_object:
            requirements = replace(requirements, requires_structured=True)
        budget.check(Usage(0, 0, Decimal(0)))
        try:
            async with asyncio.timeout(budget.deadline - time.monotonic()):
                await self.refresh_local_models()
        except TimeoutError:
            raise BudgetExceeded("Task model deadline reached during local model discovery", reason="task_time") from None
        return await self._generate_adaptive(
            agent, system, prompt, input_bytes, max_output_tokens, budget, requirements,
            json_object, on_delta, strengthen_after, on_status, min_output_tokens, tools, tool_bytes, on_route,
            response_schema,
        )

    def _available(self, profile):
        if self.resources is None:
            return profile.available
        installed = self.resources.installed(profile.name)
        if self.settings.hardware_policy.engine == "ollama":
            return installed is True and (profile.available or profile.name not in self._configured_models)
        return profile.available

    def _context_window(self, profile):
        full = min(limit for limit in (
            profile.context_tokens,
            self.settings.hardware_policy.context_limit if self.settings.hardware_policy else None,
            self.resources.context_limit if self.resources is not None else None,
            self._ollama_context,
        ) if limit is not None)
        if self.settings.inference_scope == "desktop_host" and self.resources is not None:
            return self.resources.context_window(profile.name, profile.memory_mib, full,
                                                 profile.kv_mib_per_ktoken, execution=profile.execution)
        return full

    @property
    def wide_local_context(self):
        return self.uses_ollama and self.settings.hardware_policy.context_limit > 32_768

    def _request_window(self, profile, tokens):
        maximum = self._context_window(profile)
        if not self.wide_local_context:
            return maximum
        # Group similar requests so a single extra token does not resize a
        # runner. Admission still accounts for any larger resident allocation.
        rounded = min(maximum, 262_144, max(8192, 1 << (tokens - 1).bit_length()))
        if (self.resources is not None and tokens < rounded
                and not self.resources.fits(profile.name, profile.memory_mib, tokens, profile.kv_mib_per_ktoken,
                                            execution=profile.execution, context_limit=rounded)):
            return max(512, tokens)
        return rounded

    def _admission(self, profile, tokens=512):
        options = {"execution": profile.execution}
        # Native Ollama also sends num_ctx. A profile or a caller can
        # narrow the policy window. Only the actual request window can
        # qualify for full credit from an already resident MLX runner.
        if self.uses_ollama or self.settings.inference_scope == "desktop_host":
            options["context_limit"] = self._request_window(profile, tokens)
        return options

    def _output_limit(self, provider, input_bytes, maximum, budget, profile=None, *, minimum=None):
        # The fallback tokenizer is deliberately conservative. Byte ceilings are
        # checked separately before dispatch. These figures are not provider usage.
        estimated_input = self._input_estimate(provider, input_bytes)
        remaining = budget.remaining_tokens - estimated_input
        window = self._context_window(profile) if profile is not None else (
            self._ollama_context if provider == "local" else None)
        if window is not None:
            context_space = window - estimated_input
            if minimum is None and maximum > context_space:
                return 0  # Existing callers can still ask whether the full envelope fits.
            remaining = min(remaining, context_space)
        return max(0, min(maximum, remaining))

    def _supports_request(self, profile, requirements):
        if requirements is None:
            return True
        if requirements.requires_tools and "tools" not in profile.observed_capabilities:
            return False
        if requirements.requires_structured and "structured" not in profile.capabilities:
            if not self.uses_ollama or "completion" not in profile.observed_capabilities:
                return False
        if requirements.capability in profile.capabilities:
            return True
        # Depth never widens an operator's capability list. Language and
        # thinking preferences are softer than explicit capability requests.
        if (not self.uses_ollama or profile.name in self._configured_models
                or requirements.capability in {"reasoning", "hebrew"}):
            return False
        # An uncatalogued completion model can be tried on a new domain, but
        # technical support is not a measured recommendation for that domain.
        return profile.name not in self._catalog or requirements.strength is not None

    def _tool_output(self, profile, input_bytes, output, tool_bytes, minimum, budget):
        if not tool_bytes or not self.uses_ollama or "tools" not in profile.observed_capabilities:
            return 0
        estimate = self._input_estimate("local", input_bytes + tool_bytes)
        extent = min(self._context_window(profile), budget.remaining_tokens)
        room = min(output, extent - estimate)
        if room < minimum or not self.resources.fits(
                profile.name, profile.memory_mib, estimate + room, profile.kv_mib_per_ktoken,
                **self._admission(profile)):
            return 0
        return room

    def _adaptive_routes(self, agent, requirements, input_bytes, max_output, budget, strengthen_after=None,
                         min_output=None, tool_bytes=0, *, schema=False):
        cfg = self.settings
        floor = min(64, max_output) if min_output is None else min_output
        if cfg.provider == "mock":
            output = self._output_limit("mock", input_bytes, max_output, budget)
            return [Route("mock", "deterministic-v1", output_limit=output)]
        now = time.monotonic()
        remaining_ms = (budget.deadline - now) * 1_000
        policy = cfg.hardware_policy
        pinned = self._pin()
        if requirements and requirements.requires_tools:
            if not self.uses_ollama or not tool_bytes:
                return []
            input_bytes += tool_bytes
        estimated_input = self._input_estimate("local", input_bytes)

        def allocation(profile):
            output = self._output_limit("local", input_bytes, max_output, budget, profile, minimum=min_output)
            if output < floor:
                return 0
            if self.resources is None:
                return output

            def fits(tokens):
                return self.resources.fits(profile.name, profile.memory_mib, estimated_input + tokens,
                                           profile.kv_mib_per_ktoken, **self._admission(profile, estimated_input + tokens))

            if fits(output):
                return output
            # Only flexible requests can trade output space for resource fit.
            # The resource manager retains the full preallocation floor of capped runners.
            if min_output is None or output == floor or not fits(floor):
                return 0
            low, high = floor, output
            while high - low > 1:
                mid = (low + high) // 2
                if fits(mid):
                    low = mid
                else:
                    high = mid
            return low

        preferred = self._local_choice(agent)
        if cfg.fixed_engine or (not self._catalog and self.resources is None):
            if cfg.fixed_engine and pinned and pinned != cfg.local_model:
                return []
            output = self._output_limit("local", input_bytes, max_output, budget, minimum=min_output)
            return [Route("local", preferred, output_limit=output,
                          reason="pinned_model" if pinned else "engine_single_model")] if preferred else []
        bound_model = pinned or (None if self.uses_ollama else cfg.local_models.get(agent))
        profiles = self._catalog.values()
        if self.uses_ollama:
            profiles = [profile for name in self._confirmed_chat_models()
                        if (profile := self._installed_profile(name)) is not None]
        eligible, tool_outputs = {}, {}
        for profile in profiles:
            if ((bound_model is None or profile.name == bound_model) and self._available(profile)
                    and self._supports_request(profile, requirements)
                    and profile.memory_mib <= cfg.local_memory_mib
                    and (profile.latency_ms is None or profile.latency_ms <= remaining_ms)
                    and (policy is None or profile.engine in {"any", policy.engine})
                    and self._unavailable_until.get(profile.name, 0) <= now
                    and (output := allocation(profile))):
                eligible[profile] = output
                if tool_bytes:
                    tool_outputs[profile] = output if requirements.requires_tools else self._tool_output(
                        profile, input_bytes, output, tool_bytes, floor, budget)

        prefer_quality = requirements is None or requirements.prefer_quality
        if requirements and requirements.strength is not None:
            routine = requirements.lightweight
            prefer_quality = requirements.strength not in {"instant", "weak"} and not routine or (
                requirements.strength == "weak" and requirements.complexity == "complex" and not routine)
        if strengthen_after is not None:
            prefer_quality = True
        elif policy is not None and (requirements is None or requirements.strength is None):
            prefer_quality = policy.mode == "maximum-intelligence" or prefer_quality and policy.mode != "eco"

        candidates = []
        for profile in self._rank(eligible, preferred, prefer_quality, strengthen_after, requirements,
                                  tool_outputs, schema):
            if pinned is not None:
                reason = "pinned_model"
            elif strengthen_after and profile.name != strengthen_after:
                reason = "verification_retry"
            elif (not prefer_quality and self.resources and self.resources.loaded(profile.name)
                  and requirements and requirements.strength):
                reason = "warm_fit"
            else:
                reason = "quality_fit" if prefer_quality else "lightweight_fit"
            candidates.append(Route("local", profile.name, profile, output_limit=eligible[profile], reason=reason,
                                    tool_output_limit=tool_outputs.get(profile, 0)))
        return candidates

    def _attempt_effort(self, profile, requirements, output, *, disabled=False):
        policy = self.settings.hardware_policy
        requested = requirements.requested_effort(policy.mode if policy else None) if requirements else "none"
        controls = profile.thinking_controls if profile is not None else ()
        if not controls:
            return requested, None, None, "reasoning_unsupported" if requested != "none" else None
        applied = requested
        limitation = None
        if disabled or policy is not None and policy.mode == "eco":
            if requested != "none":
                limitation = "reasoning_budget"
            applied = "none"
        elif requested != "none":
            # Count thinking inside the same output budget as the final answer.
            limits = {"low": 512, "medium": 768, "high": 1280}
            while applied != "none" and output < limits[applied]:
                applied = EFFORTS[EFFORTS.index(applied) - 1]
            if applied != requested:
                limitation = "reasoning_budget"
        named = [level for level in EFFORTS[1:] if level in controls]
        if (applied != "none" and not named and requirements and requirements.strength
                and (requirements.strength in {"weak", "medium"} or output < 1536)):
            # On/off runners have no separate thinking allowance. Avoid letting
            # a lightweight action spend its whole shared output on a trace.
            applied, limitation = "none", "reasoning_boolean_budget"
        if applied == "none" and False in controls:
            return requested, "none", False, limitation
        if named:
            lower = [level for level in named if EFFORTS.index(level) <= EFFORTS.index(applied)]
            wire = lower[-1] if lower else named[0]
            return requested, wire, wire, limitation or ("reasoning_model_limit" if wire != requested else None)
        if True in controls and applied != "none":
            return requested, "on", True, limitation or "reasoning_boolean_only"
        return requested, None, None, "reasoning_unsupported" if requested != "none" else None

    def _evidence_key(self, profile, requirements, applied, *, tools=False, schema=False, context=None):
        if profile is None or not profile.digest or requirements is None:
            return None
        protocol = "tools" if tools else "schema" if schema else "json" if requirements.requires_structured else "text"
        return (profile.digest, profile.quantization, requirements.action, requirements.domain,
                requirements.capability, requirements.language, requirements.complexity, requirements.strength,
                applied, protocol, context or self._context_window(profile))

    def _attributed_sample(self, generation: Generation) -> bool:
        """Use only complete, attributed local calls made by the ordinary router."""
        return bool(generation.evidence_key and generation.provider == "local"
                    and not (self.uses_injected_transport or generation.simulated or generation.estimated
                             or generation.truncated or generation.tool_call is not None)
                    and generation.response_model == generation.model
                    and generation.inventory_digest == generation.evidence_key[0])

    def record_verified_outcome(self, generation: Generation, *, passed: bool):
        """Only call for trusted deterministic checks, never for model judgments."""
        if type(passed) is not bool:
            raise ValueError("Verified outcome must be boolean")
        if self._attributed_sample(generation):
            self._evidence.verify(generation.evidence_key, passed)

    def record_proposal_validation(self, generation: Generation, *, accepted: bool):
        """Structural validation of a proposal or review, separate from task quality."""
        if type(accepted) is not bool:
            raise ValueError("Proposal validation outcome must be boolean")
        if self._attributed_sample(generation):
            self._evidence.proposal(generation.evidence_key, accepted)

    def _rank(self, eligible, preferred, prefer_quality, strengthen_after, requirements, tool_outputs, schema):
        def loaded(profile):
            return bool(self.resources and self.resources.loaded(profile.name))

        if not requirements or (requirements.strength is None and requirements.action == "answer"
                                and requirements.domain is None and requirements.complexity == "standard"):
            prefer_thinking = bool(requirements and requirements.reasoning is True)
            def legacy_key(profile):
                quality = profile.quality or profile.priority
                latency = profile.latency_ms if profile.latency_ms is not None else float("inf")
                if prefer_quality:
                    return (profile.name == strengthen_after, prefer_thinking and not profile.thinking_controls,
                            -quality, profile.name != preferred, not loaded(profile), latency, profile.memory_mib)
                return (latency, profile.memory_mib, not loaded(profile), profile.name != preferred, -quality)
            return sorted(eligible, key=legacy_key)

        def verified_preference(rate):
            # No comparable history is neutral. More successes than failures
            # are positive evidence and repeated failures count against a route.
            return 0 if rate is None else 1 - 2 * rate

        costs, priorities = {}, {}
        best_output = max((tool_outputs.get(p) or limit for p, limit in eligible.items()), default=0)
        failed_digest = self._inventory_keys.get(strengthen_after, (None,))[0]
        for profile, output in eligible.items():
            tool_output = tool_outputs.get(profile, 0)
            output = tool_output or output
            requested, applied, _, _ = self._attempt_effort(profile, requirements, output)
            key = self._evidence_key(profile, requirements, applied, tools=bool(tool_output), schema=schema)
            costs[profile] = self._evidence.cost(key, loaded(profile))
            relevant = requirements.capability in profile.capabilities or (
                requirements.requires_structured and "completion" in profile.observed_capabilities
                and requirements.capability == "structured")
            lacks_specialty = requirements.software_action and "coding" not in profile.capabilities
            failed = profile.name == strengthen_after or bool(failed_digest and profile.digest == failed_digest)
            language = requirements.language == "he" and "hebrew" in profile.capabilities
            catalog = profile.quality if profile.evidence in {"measured", "operator"} else None
            # Keep skill across retries. Within that skill prefer a different
            # identity, usable output space and actual checks before warm state.
            # A valid proposal cannot override a failed behavioral check.
            priorities[profile] = (
                verified_preference(self._evidence.quality(key)), not relevant, lacks_specialty, failed,
                # A major shortfall can prevent completion. Small differences
                # in optional capacity only break ties between comparable peers.
                prefer_quality and 4 * output < 3 * best_output,
                (requested == "none") != (applied in {None, "none"}),
                bool(tool_outputs) and not tool_output,
                verified_preference(self._evidence.acceptance(key)),
                -(catalog or profile.priority + 4 * language) if prefer_quality else 0,
                -output if prefer_quality else 0,
            )

        def startup_key(profile):
            language = requirements.language == "he" and "hebrew" in profile.capabilities
            # Among otherwise equivalent residents, keep the capability just
            # used for reasoning instead of switching purely for smaller RAM.
            resident = loaded(profile)
            reuse = resident and requirements.review_digest and profile.digest == requirements.review_digest
            return (not resident, not language, not reuse, profile.latency_ms or float("inf"),
                    profile.memory_mib, profile.name)

        # Compare observed timing only among peers with comparable samples.
        # A newly installed third model keeps its estimated position, without
        # making two measured models forget their relative performance.
        result = []
        for _, peers in groupby(sorted(eligible, key=priorities.get), key=priorities.get):
            ordered = sorted(peers, key=startup_key)
            measured = iter(sorted((p for p in ordered if costs[p] is not None), key=costs.get))
            result.extend(next(measured) if costs[p] is not None else p for p in ordered)
        return result

    def local_route_available(self, agent, requirements, input_bytes, max_output, budget):
        return self.request_output_limit(agent, requirements, input_bytes, max_output, budget) > 0

    def request_output_limit(self, agent, requirements, input_bytes, max_output, budget, *, minimum=None, native_tools=(),
                             response_schema=None):
        """Preview the same output allocation used at dispatch, using observed inventory."""
        if (type(input_bytes) is not int or not 0 <= input_bytes <= 256_000
                or type(max_output) is not int or not 1 <= max_output <= self._output_ceiling(requirements)
                or native_tools and requirements is None
                or minimum is not None and (type(minimum) is not int or not 1 <= minimum <= max_output)):
            return 0
        try:
            if response_schema is not None:
                if requirements is None:
                    return 0
                requirements = replace(requirements, requires_structured=True)
                input_bytes += self._schema_bytes(response_schema, True, native_tools)
                if input_bytes > 256_000:
                    return 0
            _, tool_bytes = prepare_tools(native_tools) if native_tools else ((), 0)
        except (ModelError, TypeError, ValueError, RecursionError):
            return 0
        routes = self._adaptive_routes(agent, requirements, input_bytes, max_output, budget, min_output=minimum,
                                       tool_bytes=tool_bytes, schema=response_schema is not None)
        floor = min(64, max_output) if minimum is None else minimum
        if not routes or routes[0].output_limit < floor:
            return 0
        return routes[0].tool_output_limit or routes[0].output_limit

    async def _dispatch_route(self, route, agent, system, prompt, input_bytes, output, budget, requirements,
                              json_object, on_delta, reasons, on_status, minimum, tools, tool_bytes,
                              on_route, attempted, response_schema=None, flexible=False, recovered=None):
        profile = route.profile
        policy = self.settings.hardware_policy
        native = self.uses_ollama and profile is not None
        requested, applied, _, _ = self._attempt_effort(profile, requirements, output)
        trace = {"model": route.model, "provider": route.provider, "reason": route.reason,
                 "simulated": route.provider == "mock" or self.uses_injected_transport,
                 "action": requirements.action if requirements else None,
                 "strength": requirements.strength if requirements else None,
                 "reasoning_requested": requested, "reasoning_applied": applied, "output_limit": output}
        if requirements:
            trace.update(capability=requirements.capability, language=requirements.language,
                         domain=requirements.domain, complexity=requirements.complexity)
        if len(reasons) > 1:
            trace["fallback_reason"] = reasons[-2]
        if recovered:
            trace["thermal_wait_ms"] = recovered.elapsed_ms

        def stage(phase, **changes):
            if on_route is not None:
                on_route({**trace, **changes, "phase": phase})

        def reject(message, reason):
            stage("failed", failure_reason=reason, dispatched=False)
            raise ProviderUnavailable(message, reason=reason)

        def verify_identity():
            # Admission may refresh inventory while this request is queued.
            # Never run a replaced tag using the previous model's profile.
            if self._model_inventory().installed is None:
                reject("Ollama became unavailable before dispatch.", "ollama_offline")
            self._refresh_model_identities()
            # A new profile may already have replaced the approved tag when
            # routing starts. Also compare against the operator's original pin.
            scoped = _runtime_pin.get()
            if scoped and scoped.gateway is self and scoped.digest is not None and (
                    route.model != scoped.model or not profile.digest or "sha256:" + profile.digest != scoped.digest):
                stage("failed", failure_reason="model_identity", dispatched=False)
                raise ProviderIdentityError("The selected model no longer matches its runtime policy")
            if self._installed_profile(route.model) != profile:
                reject("The Ollama model changed or was removed before dispatch.", "model_not_installed")

        stage("planned")
        tool_output = min(route.tool_output_limit, output) if tools else 0
        hard_tools = bool(requirements and requirements.requires_tools)
        if hard_tools and tool_output < minimum:
            reject("No route can fit the required native tool schema.", "local_resources")

        kwargs = dict(json_object=json_object, on_delta=on_delta, on_status=on_status)
        if response_schema is not None:
            kwargs["response_schema"] = response_schema

        async def attempt(allowance, reason_codes, *, use_tools=False, disable_thinking=False, fallback_reason=None):
            if native and fallback_reason is not None:
                # An earlier call can take long enough for the selected tag to
                # disappear or change identity. Reuse the admission probe and
                # its refresh cadence; never charge a retry under a stale profile.
                try:
                    async with asyncio.timeout(max(0, budget.deadline - time.monotonic())):
                        await self.resources.refresh()
                except TimeoutError:
                    stage("failed", failure_reason="budget_exceeded", dispatched=False)
                    raise BudgetExceeded("Task model deadline reached before retry dispatch", reason="task_time") from None
                verify_identity()
                renewed = self.resources.recheck(lease)
                # Retries must still fit the complete envelope agreed at dispatch.
                if renewed is None or renewed.context_limit < context:
                    reject("The model no longer fits current resources.", "local_resources")
                kwargs["ollama_context"] = min(kwargs["ollama_context"], self._context_window(profile),
                                               renewed.context_limit)
            requested, applied, wire, limitation = self._attempt_effort(profile, requirements, allowance,
                                                                      disabled=disable_thinking)
            if limitation and requirements and requirements.strength:
                reason_codes = (*reason_codes, limitation)
            if not attempted():
                raise BudgetExceeded("The model route attempt limit was reached", reason="decision_limit")
            call_bytes = input_bytes + (tool_bytes if use_tools else 0)
            admission = {}
            if native:
                if self._input_estimate("local", call_bytes) + allowance > kwargs["ollama_context"]:
                    reject("The admitted context cannot fit this request.", "local_context")
                admission = {"context_tokens": kwargs["ollama_context"],
                             "resource_wait_ms": 0 if fallback_reason else wait_ms,
                             "profile_evidence": profile.evidence if profile.name in self._catalog else "uncatalogued"}
                if self._model_inventory().loaded is not None:
                    admission["resident_before_dispatch"] = self.resources.loaded(route.model)
                if profile.digest:
                    admission["inventory_digest"] = profile.digest
                # Scoped to prose. Keep native tools, code and JSON on their own
                # protocol settings, including when the first attempt falls back.
                if not use_tools and json_object:
                    admission["temperature"] = STRUCTURED_TEMPERATURE
                elif (not use_tools and requirements and requirements.language == "he"
                      and requirements.capability in {"conversation", "analysis"}
                      and requirements.action in {"answer", "repair"} and not requirements.software_action):
                    admission["temperature"] = 0.25
            attempt_trace = {"reasoning_applied": applied, "output_limit": allowance, **admission}
            if fallback_reason is not None:
                attempt_trace["fallback_reason"] = fallback_reason
            result = await self._attempt(
                route.provider, agent, system, prompt, call_bytes, allowance, budget, route.model,
                reasons=reason_codes, tools=tools if use_tools else (), ollama_think=wire,
                ollama_temperature=admission.get("temperature"),
                reasoning_requested=requested, reasoning_applied=applied, require_tool_call=hard_tools,
                on_dispatch=lambda: stage("dispatch", **attempt_trace),
                on_failure=lambda **receipt: stage("failed", **attempt_trace, **receipt), **kwargs,
            )
            if not self.uses_injected_transport and not self._pin() and result.response_model == route.model:
                admission["evidence_key"] = self._evidence_key(
                    profile, requirements, applied, tools=use_tools, schema=response_schema is not None,
                    context=kwargs.get("ollama_context"))
            if admission:
                result = replace(result, **admission)
                self._evidence.observe(result.evidence_key, result)
            return result

        if self.resources is None or profile is None:
            return await attempt(output, reasons)
        prompt_tokens = self._input_estimate(route.provider, input_bytes)
        tool_tokens = self._input_estimate(route.provider, input_bytes + tool_bytes) if tool_output else 0
        context = max(prompt_tokens + output, tool_tokens + tool_output)
        # Desktop admission charges the entire fresh wire window. Only flexible requests
        # can trade output space for a smaller window. Never drop a selected tool schema.
        resize = (flexible and native and self.settings.inference_scope == "desktop_host"
                  and self.settings.desktop_telemetry)
        required = max(prompt_tokens, tool_tokens) + minimum if resize else context
        if prompt_tokens + output > self._context_window(profile):
            reject("The prompt and output allowance exceed the local model context.", "local_context")
        if on_status is not None:
            on_status("model_queued")
        stage("queued")
        queued_at = time.monotonic()
        async with AsyncExitStack() as stack:
            try:
                # Measure before dispatch and hold a recovery point while the
                # request waits, so a blocked call is preserved instead of lost.
                lease = await stack.enter_async_context(self.resources.reserve_with_recovery(
                    route.model, profile.memory_mib, required, profile.kv_mib_per_ktoken,
                    deadline=budget.deadline, **self._admission(profile, context)))
            except ResourceUnavailable:
                if time.monotonic() >= budget.deadline:
                    stage("failed", failure_reason="budget_exceeded", dispatched=False)
                    raise BudgetExceeded("Task model deadline reached in the resource queue", reason="task_time") from None
                if native:
                    verify_identity()
                stage("failed", failure_reason="local_resources", dispatched=False)
                raise
            if native:
                verify_identity()
                wait_ms = round((time.monotonic() - queued_at) * 1_000)
                kwargs["ollama_context"] = min(self._context_window(profile), lease.context_limit)
                if self.settings.inference_scope == "desktop_host":
                    if recovered and (not recovered.has_room() or kwargs["ollama_context"] != recovered.context
                                      or budget.deadline - time.monotonic() < 65
                                      or self.resources.thermal_observation(
                                          profile, recovered.context, lease=lease) != "normal"):
                        reject("The recovered model no longer fits the request.", "local_resources")
                    if resize and kwargs["ollama_context"] < context:
                        if (kwargs["ollama_context"] < required
                                or self.resources.describe().get("desktop_telemetry") != "measured"):
                            reject("The model no longer fits current resources.", "local_resources")
                        context = kwargs["ollama_context"]
                        output = min(output, context - prompt_tokens)
                        tool_output = min(tool_output, context - tool_tokens)
                        applied = self._attempt_effort(profile, requirements, output)[1]
                kwargs["ollama_keep_alive"] = "30s" if policy.mode == "eco" else "90s"
                if not self.resources.loaded(route.model):
                    # Transient classifiers and recovery calls can otherwise
                    # strand the main model outside the desktop envelope.
                    # Never request eviction of an already warm or pinned model.
                    if (self.settings.inference_scope == "desktop_host" and not self._pin()
                            and (not lease.retain or route.reason == "verification_retry" or len(reasons) > 1
                                 or requirements and requirements.action in {"intent", "extraction", "tool_selection"}
                                 and len(self.ollama_status()["available"]) > 1)):
                        kwargs["ollama_keep_alive"] = 0
                    if on_status is not None:
                        on_status("model_loading")
                    stage("loading")
            disable_thinking = False
            fallback_reason = None
            # One exhausted attempt and a successful structured retry are
            # evidence about an output ceiling, not about the model's quality.
            # Retry at a wider allowance if there is room for recovery.
            cutoffs = getattr(budget, "structured_cutoffs", None)
            key = None
            if (native and json_object and not tools and not recovered and requirements
                    and requirements.requires_structured and requirements.software_action
                    and requirements.strength in {"weak", "medium"} and requirements.reasoning is None
                    and applied == "low" and False in profile.thinking_controls
                    and _runtime_pin.get() is None and isinstance(cutoffs, dict)):
                key = self._evidence_key(profile, requirements, applied, schema=response_schema is not None,
                                         context=kwargs.get("ollama_context"))
                if key in cutoffs and (output <= cutoffs[key] or not getattr(budget, "has_retry_slot", True)):
                    return await attempt(output, reasons, disable_thinking=True)
            if tool_output:
                try:
                    return await attempt(tool_output, (*reasons, "native_tools"), use_tools=True)
                except ProviderUnavailable as error:
                    if hard_tools or error.reason not in {"native_tools_unsupported", "invalid_tool_call",
                                                          "invalid_output", "output_limit", "thinking_exhausted"}:
                        raise
                    output = min(output, budget.remaining_tokens - self._input_estimate(route.provider, input_bytes))
                    if output < minimum:
                        raise
                    reasons = (*reasons, "native_tool_fallback", error.reason)
                    fallback_reason = error.reason
                    disable_thinking = error.reason == "thinking_exhausted"
            elif tools:
                reasons = (*reasons, "structured_action")
            try:
                return await attempt(output, reasons, disable_thinking=disable_thinking, fallback_reason=fallback_reason)
            except ProviderUnavailable as error:
                if (recovered or not native or tool_output or applied in {None, "none"}
                        or False not in profile.thinking_controls
                        or error.reason != "thinking_exhausted"):
                    raise
                retry_output = min(output, budget.remaining_tokens - self._input_estimate(route.provider, input_bytes))
                if retry_output < minimum:
                    raise
                result = await attempt(retry_output, (*reasons, "thinking_exhausted"), disable_thinking=True,
                                       fallback_reason="thinking_exhausted")
                if (key and not result.truncated and result.response_model == profile.name
                        and result.inventory_digest == profile.digest and result.reasoning_applied == "none"):
                    cutoffs[key] = max(output, cutoffs.get(key, 0))
                return result

    def _no_route(self, agent, requirements, input_bytes, fit_output, deadline):
        if self.uses_ollama:
            inventory = self._model_inventory()
            if inventory.installed is None:
                return ProviderUnavailable("Ollama is unavailable. Start the local Ollama service, then retry.",
                                           reason="ollama_offline")
            pin = self._pin()
            names = self._confirmed_chat_models()
            if not names or pin is not None and pin not in names:
                return ProviderUnavailable("An installed Ollama chat model could not be confirmed.",
                                           reason="model_not_installed")
            available = [profile for name in names if (pin is None or name == pin)
                         and (profile := self._installed_profile(name)) is not None and self._available(profile)]
            supported = [profile for profile in available if self._supports_request(profile, requirements)]
            if (requirements and requirements.requires_tools
                    and not any("tools" in p.observed_capabilities for p in available)):
                return ProviderUnavailable("No installed model supports the required native tools.",
                                           reason="native_tools_unsupported")
            if available and not supported:
                return ProviderUnavailable("No available local model supports the requested capability.",
                                           reason="local_capability")
            required_context = self._input_estimate("local", input_bytes) + fit_output
            context_fit = [profile for profile in supported if required_context <= self._context_window(profile)]
            if supported and not context_fit:
                return ProviderUnavailable("The available context cannot fit the required input and minimum output.",
                                           reason="local_context")
            remaining_ms = (deadline - time.monotonic()) * 1_000
            if context_fit and all(profile.latency_ms is not None and profile.latency_ms > remaining_ms
                                   for profile in context_fit):
                return ProviderUnavailable("The available models' declared latency exceeds the remaining time.",
                                           reason="local_deadline")
            return ProviderUnavailable("No installed Ollama model fits the operation and current resource limits.",
                                       reason="local_resources")
        if not self._catalog and not self._local_choice(agent):
            return ProviderUnavailable("Set MODEL_LOCAL_NAME to the model served by the configured engine.",
                                       reason="model_not_configured")
        return ProviderUnavailable("No local model fits the requested capability and limits")

    async def _generate_adaptive(self, agent, system, prompt, input_bytes, max_output, budget,
                                 requirements, json_object, on_delta,
                                 strengthen_after, on_status, min_output, tools, tool_bytes, on_route,
                                 response_schema=None):
        floor = min(64, max_output) if min_output is None else min_output
        required_bytes = input_bytes + (tool_bytes if requirements and requirements.requires_tools else 0)
        input_estimate = self._input_estimate(self.settings.provider, required_bytes)
        if budget.remaining_tokens < input_estimate + floor:
            raise BudgetExceeded("Task model token limit cannot fit the input and minimum output", reason="task_tokens")
        budget.check(Usage(input_estimate, floor, Decimal(0)))
        routes = self._adaptive_routes(agent, requirements, input_bytes, max_output, budget, strengthen_after,
                                       min_output, tool_bytes, schema=response_schema is not None)
        recovery = (getattr(budget, "thermal_recovery", None) if isinstance(budget, RunBudget)
                    and requirements and requirements.action == "implementation" and self.uses_ollama
                    and not strengthen_after and not tools and _runtime_pin.get() is None else None)
        recovered = None
        can_wait = recovery and not recovery.used
        if not routes and can_wait:
            blocked = self._no_route(agent, requirements, required_bytes,
                                     floor if min_output is not None else max_output, budget.deadline)
            if blocked.reason == "local_resources" and await recovery.wait(self, budget, on_route):
                budget.check(Usage(input_estimate, floor, Decimal(0)))
                fresh = self._adaptive_routes(agent, requirements, input_bytes, max_output, budget, strengthen_after,
                                              min_output, tool_bytes, schema=response_schema is not None)
                if (fresh and fresh[0].profile == recovery.previous
                        and self._request_window(recovery.previous, input_estimate + fresh[0].output_limit)
                        == recovery.context):
                    routes = fresh[:1]
                    recovered = recovery
        if not routes:
            error = self._no_route(agent, requirements, required_bytes,
                                   floor if min_output is not None else max_output, budget.deadline)
            if self.uses_ollama and on_route is not None:
                on_route({"provider": "local", "phase": "failed", "failure_reason": error.reason,
                          **({"thermal_wait_ms": recovery.elapsed_ms} if can_wait and recovery.used else {}),
                          "dispatched": False, "action": requirements.action if requirements else None,
                          "simulated": self.uses_injected_transport})
            raise error
        reasons = []
        attempts = 0

        def attempted():
            nonlocal attempts
            attempts += 1
            return attempts <= 3

        route, *alternates = routes
        for index in range(2):
            output = min(route.output_limit, budget.remaining_tokens - input_estimate)
            if output < floor:
                raise BudgetExceeded("Task model token limit reached", reason="task_tokens")
            try:
                result = await self._dispatch_route(
                    route, agent, system, prompt, input_bytes, output, budget, requirements, json_object, on_delta,
                    (*reasons, route.reason), on_status, floor,
                    tools if index == 0 or requirements and requirements.requires_tools else (), tool_bytes, on_route,
                    attempted, response_schema=response_schema, flexible=min_output is not None and not attempts,
                    recovered=recovered,
                )
                if recovery:
                    recovery.observed(route.profile, result)
                return result
            except ResourceUnavailable as error:
                reasons.append("local_resources")
                if index or not alternates or time.monotonic() >= budget.deadline:
                    raise ProviderUnavailable(str(error), reason="local_resources") from None
            except ProviderUnavailable as error:
                reasons.append(error.reason)
                missing_at_dispatch = (error.reason == "model_not_installed" and
                                       self._installed_profile(route.model) == route.profile)
                if route.profile and (missing_at_dispatch or error.reason == "out_of_memory" or
                                      not self.uses_ollama and error.reason in {"provider", "rate_limit", "timeout"}):
                    self._unavailable_until[route.model] = time.monotonic() + (60 if error.reason == "out_of_memory" else 20)
                if index or not alternates or attempts >= 3:
                    raise
                model_failures = {"out_of_memory", "model_not_installed", "invalid_output", "invalid_tool_call",
                                  "native_tools_unsupported", "output_limit", "thinking_exhausted", "local_context"}
                if not self.uses_ollama:
                    model_failures |= {"provider", "rate_limit", "timeout"}
                if error.reason not in model_failures:
                    raise
                if error.reason == "local_context":
                    alternates = [candidate for candidate in alternates if route.profile and candidate.profile and
                                  self._context_window(candidate.profile) > self._context_window(route.profile)]
                elif error.reason == "output_limit":
                    available_output = budget.remaining_tokens - input_estimate
                    alternates = [candidate for candidate in alternates
                                  if min(candidate.output_limit, available_output) > output]
                if not alternates:
                    raise
            route = alternates[0]
        raise AssertionError("At least one model route is required")

    @staticmethod
    def _input_estimate(provider, input_bytes):
        # Chat framing and one byte per token is conservative for typical tokenizers.
        if provider == "mock":
            return 16 + (input_bytes + 3) // 4
        return 64 + input_bytes

    @classmethod
    def local_request_fits(cls, budget, system, prompt, output):
        return cls._input_estimate("local", len(system.encode()) + len(prompt.encode())) + output <= budget.remaining_tokens

    async def _attempt(self, provider, agent, system, prompt, input_bytes, max_output, budget, model_name=None,
                       *, json_object=False, on_delta=None, reasoning_effort=None, reasons=(),
                       ollama_context=None, ollama_keep_alive=None, on_status=None, tools=(), ollama_think=None,
                       reasoning_requested=None, reasoning_applied=None, require_tool_call=False,
                       on_dispatch=None, on_failure=None, response_schema=None, ollama_temperature=None):
        scoped = _runtime_pin.get()
        if scoped and scoped.gateway is self and scoped.before_dispatch is not None:
            # A queued lease or a fallback can outlive the operator's approval.
            # Check before charging the attempt or publishing a dispatch event.
            await scoped.before_dispatch()
        cfg = self.settings
        if provider == "local" and self._ollama_context is not None:
            ollama_context = min(ollama_context or self._ollama_context, self._ollama_context)
        input_estimate = self._input_estimate(provider, input_bytes)
        estimate = Usage(input_estimate, max_output, Decimal(0))
        budget.reserve(estimate)
        actual = provider_ms = reply = response_model = None
        measured = published = False
        failure = None

        async def publish(text):
            nonlocal published
            published = True
            await on_delta(text)

        started = time.monotonic()
        try:
            if on_dispatch is not None:
                on_dispatch()
            timeout = min(cfg.timeout, budget.deadline - started)
            async with asyncio.timeout(timeout):
                if provider == "mock":
                    model = "deterministic-v1"
                    reply = await mock_reply(agent, system, prompt, max_output, input_estimate, cfg.mock_delay)
                    if on_delta is not None:
                        await publish(reply.text)
                else:
                    model = model_name or self._local_choice(agent)
                    reply = await chat_reply(
                        url=cfg.local_url, model=model,
                        system=system, prompt=prompt,
                        input_estimate=input_estimate, max_output=max_output, timeout=timeout,
                        transport=self._transport, json_object=json_object,
                        on_delta=publish if on_delta is not None else None,
                        require_response_model=cfg.require_local_response_model or self._pin() is not None,
                        reasoning_effort=reasoning_effort,
                        ollama_context=ollama_context, ollama_keep_alive=ollama_keep_alive, on_status=on_status,
                        tools=tools, ollama_think=ollama_think, ollama_temperature=ollama_temperature,
                        **({"response_schema": response_schema} if response_schema is not None else {}),
                    )
            actual = Usage(reply.input_tokens, reply.output_tokens, Decimal(0))
            measured = provider == "local" and not reply.estimated
            provider_ms = reply.provider_ms
            response_model = reply.response_model
            if reply.input_tokens > input_estimate or reply.output_tokens > max_output:
                raise BudgetExceeded("Model usage exceeded the reserved allowance", reason="usage_reservation")
            if (reply.truncated and reply.reasoning_observed and ollama_think not in {None, False}
                    and not published):
                raise ProviderUnavailable("The model did not finish its answer within the shared thinking allowance",
                                          reason="thinking_exhausted")
            if require_tool_call and reply.tool_call is None:
                raise ProviderUnavailable("The model did not return the required native tool proposal.",
                                          reason="invalid_tool_call")
            if tools and reply.truncated:
                raise ProviderUnavailable("The model reached its output limit before finishing an action proposal",
                                          reason="output_limit")
            if json_object and provider == "local" and reply.tool_call is None:
                if reply.truncated:
                    raise ProviderUnavailable("The model reached its output limit before finishing structured output",
                                              reason="output_limit")
                try:
                    if not isinstance(json.loads(reply.text), dict):
                        raise ValueError("Expected a complete JSON object")
                except (ValueError, RecursionError):
                    raise ProviderUnavailable("Model returned invalid structured output", reason="invalid_output") from None
            if (self.model_selection_enabled and provider == "local" and not reply.truncated
                    and not self.uses_injected_transport):
                self._inferred_models.add(model)
            if tools and reply.tool_call is None:
                reasons = (*reasons, "native_tool_response_text")
            return Generation(reply.text, provider, model, reply.input_tokens, reply.output_tokens,
                              float(actual.cost), round((time.monotonic() - started) * 1_000),
                              provider == "mock", reply.estimated, reply.truncated, reasons, reply.provider_ms,
                              reply.tool_call, reasoning_requested, reasoning_applied, reply.reasoning_observed,
                              max_output, response_model=reply.response_model)
        except ProviderUnavailable as error:
            failure = error.reason
            response_model = response_model or error.response_model
            if error.usage is not None:
                actual = Usage(*error.usage, Decimal(0))
                measured = provider == "local"
            if error.provider_ms is not None:
                provider_ms = error.provider_ms
            if actual is not None and (actual.input_tokens > input_estimate or actual.output_tokens > max_output):
                failure = "budget_exceeded"
                raise BudgetExceeded("Model usage exceeded the reserved allowance", reason="usage_reservation") from None
            if published:
                raise ModelError("Model answer was interrupted") from None
            raise
        except TimeoutError:
            failure = "timeout"
            if published:
                raise ModelError("Model answer was interrupted") from None
            if time.monotonic() >= budget.deadline:
                failure = "budget_exceeded"
                raise BudgetExceeded("Task model deadline reached", reason="task_time") from None
            raise ProviderUnavailable("Model provider timed out", reason="timeout") from None
        except BudgetExceeded:
            failure = "budget_exceeded"
            raise
        except ProviderIdentityError:
            failure = "provider_identity"
            raise
        except asyncio.CancelledError:
            failure = "cancelled"
            raise
        finally:
            budget.settle(estimate, actual, measured=measured, provider_ms=provider_ms)
            if failure is not None and on_failure is not None:
                charged = actual or estimate
                on_failure(failure_reason=failure, dispatched=True, estimated=not measured,
                           input_tokens=charged.input_tokens, output_tokens=charged.output_tokens,
                           latency_ms=round((time.monotonic() - started) * 1_000), provider_ms=provider_ms,
                           **({"response_model": response_model} if response_model else {}))

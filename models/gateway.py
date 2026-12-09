"""Policy, capability routing and accounting for bounded model requests."""

import asyncio
import json
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from decimal import Decimal

from .budget import BudgetExceeded, ModelError, RunBudget, Usage
from .hardware import Inventory, ModelDetails, OllamaInventory
from .providers import ProviderUnavailable, chat_reply, mock_reply
from .resources import ResourceManager, ResourceUnavailable
from .routing import CAPABILITIES, MODEL_CATALOG_VERSION, LocalModelProfile, RouteRequest, load_builtin_profiles
from .selection import AUTO_MODEL_SELECTION, read_model_selection, write_model_selection
from .settings import Settings, _local_model
from .tool_calls import ToolCall, prepare_tools


_runtime_pin = ContextVar("relay_runtime_model_pin", default=None)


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


@dataclass(frozen=True)
class Route:
    provider: str
    model: str
    profile: LocalModelProfile | None = None
    output_limit: int = 0
    reason: str = "configured"


class Gateway:
    def __init__(self, settings: Settings, *, transport=None, resources=None, ollama_context=None, selection_path=None):
        self.settings = settings
        self._transport = transport
        self._ollama_context = ollama_context
        self._selection_path = selection_path
        self.native_selection = bool(selection_path is not None and settings.provider == "local"
                                     and settings.hardware_policy and settings.hardware_policy.engine == "ollama"
                                     and not (settings.local_models or settings.local_catalog))
        self.model_selection_enabled = self.native_selection or settings.compose_ollama_selection
        self._selected_model = read_model_selection(selection_path) if self.model_selection_enabled else None
        if self.native_selection and not self._selected_model:
            self._selected_model = settings.local_model or AUTO_MODEL_SELECTION
        self._selection_saved = bool(self._selected_model or settings.compose_ollama_selection)
        self._inferred_models: set[str] = set()
        self._ollama_details: dict[str, ModelDetails] = {}
        self._ollama_digests: dict[str, str] = {}
        self._inventory_client = None
        self._compose_inventory = Inventory()
        self._unavailable_until: dict[str, float] = {}
        policy = settings.hardware_policy
        self.resources = resources
        self._catalog = settings.local_catalog
        self._configured_models = frozenset(profile.name for profile in self._catalog)
        if settings.compose_ollama_selection:
            self._inventory_client = OllamaInventory(settings.local_url, transport)
        if policy is not None:
            if policy.engine == "ollama":
                self._inventory_client = OllamaInventory(settings.local_url, transport)
            if self.resources is None:
                self.resources = ResourceManager(
                    mode=policy.mode, profile=policy.profile, engine=policy.engine, endpoint=settings.local_url,
                    memory_limit_mib=settings.local_memory_mib, parallel_limit=policy.parallel_limit,
                    context_limit=policy.context_limit, loaded_limit=policy.loaded_limit,
                    engine_parallel=policy.engine_parallel,
                    inventory=self._inventory_client,
                )
            if policy.engine == "ollama":
                configured = {profile.name: profile for profile in self._catalog}
                self._catalog += tuple(profile for profile in load_builtin_profiles(_local_model)
                                       if profile.name not in configured)

    @classmethod
    def from_env(cls, env=None, *, transport=None, resources=None, ollama_context=None, selection_path=None):
        settings = Settings.from_env(env, workbench=selection_path is not None)
        return cls(settings, transport=transport, resources=resources, ollama_context=ollama_context,
                   selection_path=selection_path)

    async def refresh_hardware(self):
        if self.resources is not None:
            await self.resources.refresh()
            if self._inventory_client is not None:
                self._refresh_model_identities()
            if self.native_selection:
                if self.auto_selection:
                    # Older Ollama versions expose completion capability only on /api/show.
                    candidates = [name for name in self._installed_chat_models()
                                  if self._model_capabilities(name) is None][:8]
                    await asyncio.gather(*(self._discover_capabilities(name) for name in candidates))
                else:
                    await self._discover_capabilities(self._selected_model)

    async def refresh_local_models(self):
        if self.settings.compose_ollama_selection:
            self._compose_inventory = await self._inventory_client()
            self._refresh_model_identities()
        else:
            await self.refresh_hardware()

    def _model_inventory(self):
        return self._compose_inventory if self.settings.compose_ollama_selection else self.resources.inventory

    def _installed_chat_models(self):
        return tuple(name for name in self._model_inventory().chat_models()
                     if (capabilities := self._model_capabilities(name)) is None or "completion" in capabilities)

    def _refresh_model_identities(self):
        inventory = self._model_inventory()
        if inventory.installed is None:
            return
        new = dict(inventory.digests)
        installed = set(inventory.installed)
        for name in self._inferred_models | self._ollama_details.keys() | self._unavailable_until.keys():
            if name not in installed or self._ollama_digests.get(name) != new.get(name):
                self._inferred_models.discard(name)
                self._ollama_details.pop(name, None)
                self._unavailable_until.pop(name, None)
        self._ollama_digests = new

    async def _discover_capabilities(self, name):
        inventory = self._model_inventory()
        if (name in (inventory.installed or ()) and self._inventory_client is not None
                and name not in self._ollama_details
                and name not in dict(inventory.capabilities)):
            digest = self._ollama_digests.get(name)
            details = await self._inventory_client.model_details(name)
            if (details is not None and digest == self._ollama_digests.get(name)
                    and name in (self._model_inventory().installed or ())):
                self._ollama_details[name] = details

    @property
    def selected_model(self):
        return None if self.auto_selection else self._selected_model

    @property
    def auto_selection(self):
        return self.native_selection and self._selected_model == AUTO_MODEL_SELECTION

    def _local_choice(self, agent):
        pin = _runtime_pin.get()
        if pin and pin[0] is self:
            return pin[1]
        default = self.settings.local_model
        if self.auto_selection and default == AUTO_MODEL_SELECTION:
            default = ""
        return self.settings.local_models.get(agent, self.selected_model or default)

    async def select_model(self, name):
        if not self.model_selection_enabled:
            raise ValueError("Local Ollama model selection is inactive")
        name = _local_model(name)
        if self.native_selection and name == AUTO_MODEL_SELECTION:
            write_model_selection(self._selection_path, name)
            self._selected_model = name
            self._selection_saved = True
            await self.refresh_hardware()
            return
        await self.refresh_local_models()
        if self._model_inventory().installed is None:
            raise ProviderUnavailable("Ollama is unavailable. Start the local Ollama service, then retry.",
                                      reason="ollama_offline")
        await self._discover_capabilities(name)
        if (name not in self._installed_chat_models()
                or "completion" not in (self._model_capabilities(name) or ())):
            raise ValueError("Select a chat model installed in local Ollama")
        write_model_selection(self._selection_path, name)
        self._selected_model = name
        self._selection_saved = True

    def ollama_status(self):
        inventory = self._model_inventory()
        name = self._selected_model or self.settings.local_model
        models = self._installed_chat_models()
        confirmed = self._confirmed_chat_models() if self.auto_selection else ()
        installed = bool(confirmed) if self.auto_selection else name in models
        inferred = any(model in self._inferred_models for model in confirmed) if self.auto_selection else (
            installed and name in self._inferred_models)
        return {"service_ready": inventory.installed is not None, "selected_available": installed,
                "selected_model": name or None, "inference_verified": inferred,
                "automatic_selection": self.native_selection,
                "selection_mode": "auto" if self.auto_selection else "manual",
                "selection_saved": self._selection_saved, "installed": models}

    def _confirmed_chat_models(self):
        return tuple(name for name in self._installed_chat_models()
                     if "completion" in (self._model_capabilities(name) or ()))

    def _model_capabilities(self, name):
        inventory = self._model_inventory()
        result = dict(inventory.capabilities).get(name)
        details = self._ollama_details.get(name)
        return details.capabilities if details is not None and result is None else result

    def _installed_profile(self, name):
        inventory, policy = self.resources.inventory, self.settings.hardware_policy
        if name not in self._installed_chat_models():
            return None
        observed_capabilities = self._model_capabilities(name)
        profile = next((profile for profile in self._catalog if profile.name == name), None)
        disk_weight = dict(inventory.weights).get(name)
        if disk_weight is None:
            return profile
        details = self._ollama_details.get(name)
        context = dict(inventory.contexts).get(name) or (details.context_tokens if details else None)
        if profile is None:
            profile = LocalModelProfile(name, CAPABILITIES, context or policy.context_limit,
                                        None, None, disk_weight, True, engine="ollama", evidence="estimate")
        reasoning = profile.reasoning
        if observed_capabilities is not None:
            reasoning = ("default" if "thinking" not in observed_capabilities else
                         reasoning if reasoning != "default" else "ollama_boolean")
        return replace(profile, memory_mib=max(profile.memory_mib, disk_weight),
                       context_tokens=min(profile.context_tokens, context or profile.context_tokens),
                       quantization=dict(inventory.quantizations).get(name, profile.quantization),
                       reasoning=reasoning)

    @property
    def uses_injected_transport(self):
        return self._transport is not None

    @property
    def supports_native_tools(self):
        policy = self.settings.hardware_policy
        return self.settings.provider == "local" and self.resources is not None and bool(
            policy and policy.engine == "ollama")

    async def verify_runtime_model(self):
        """Resolve the host's model for one pinned study or explicitly requested policy."""
        cfg = self.settings
        policy = cfg.hardware_policy
        if (cfg.provider != "local" or not cfg.require_local_response_model or policy is None
                or policy.engine != "ollama" or self.resources is None):
            return None
        await self.refresh_hardware()
        # The serving selection and explicit manager route take precedence. An unavailable
        # configured model cannot silently substitute different weights for a studied policy.
        choice = None if self.auto_selection else self.selected_model or cfg.local_models.get("manager") or cfg.local_model
        if choice:
            candidates = (choice,)
        else:
            configured = ({p.name for p in cfg.local_catalog if p.available} if cfg.local_catalog
                          else set(cfg.local_models.values()))
            candidates = [name for name in self._installed_chat_models()
                          if not (cfg.local_catalog or cfg.local_models) or name in configured]
        for name in candidates:
            profile = self._installed_profile(name)
            if profile is None or profile.engine not in {"any", policy.engine} or not self._available(profile):
                continue
            await self._discover_capabilities(name)
            if "completion" in (self._model_capabilities(name) or ()):
                context = self._context_window(profile)
                return name, context
        return None

    @contextmanager
    def pin_runtime_model(self, model):
        token = _runtime_pin.set((self, model))
        try:
            yield
        finally:
            _runtime_pin.reset(token)

    def describe(self):
        cfg = self.settings
        hardware = self.resources.describe() if self.resources else None
        tier = int(hardware["profile"][1:]) if hardware and hardware["profile"] else None
        return {
            "provider": cfg.provider,
            "models": {"mock": "deterministic-v1", "local": self._selected_model or cfg.local_model},
            **({"ollama": self.ollama_status()} if self.model_selection_enabled else {}),
            "local_models": dict(cfg.local_models),
            "local_catalog_version": MODEL_CATALOG_VERSION if self._catalog else None,
            "local_catalog": [
                {"name": profile.name, "capabilities": sorted(profile.capabilities),
                 "context_tokens": profile.context_tokens, "quality": profile.quality,
                 "latency_ms": profile.latency_ms, "memory_mib": profile.memory_mib,
                 "available": self._available(profile),
                 "engine": profile.engine, "execution": profile.execution, "quantization": profile.quantization,
                 "version": profile.version, "evidence": profile.evidence, "source": profile.source,
                 "measurement_ref": profile.measurement_ref, "recommendation_tier": profile.recommendation_tier,
                 "within_reference_tier": profile.recommendation_tier <= tier
                 if tier is not None and profile.recommendation_tier is not None else None,
                 "kv_mib_per_ktoken": profile.kv_mib_per_ktoken,
                 "installed": self.resources.installed(profile.name) if self.resources else None,
                 "loaded": self.resources.loaded(profile.name) if hardware and hardware["loaded"] is not None else None}
                for profile in self._catalog
            ],
            "timeout_seconds": cfg.timeout,
            "hardware": hardware,
        }

    async def generate(self, *, agent: str, system: str, prompt: str, budget: RunBudget,
                       allow_external: bool = False, max_output_tokens: int = 256, min_output_tokens: int | None = None,
                       requirements: RouteRequest | None = None, json_object: bool = False, on_delta=None,
                       strengthen_after: str | None = None, on_status=None, native_tools=()) -> Generation:
        if (json_object or native_tools) and on_delta is not None:
            raise ModelError("Structured model output cannot be streamed to the user")
        if allow_external:
            raise ModelError("Only local model inference is supported")
        if type(json_object) is not bool or json_object and requirements is None:
            raise ModelError("Structured JSON output requires a local capability route")
        tools, tool_bytes = (), 0
        if native_tools != ():
            if requirements is None:
                raise ModelError("Native tool proposals require a local capability route")
            try:
                tools, tool_bytes = prepare_tools(native_tools)
            except (TypeError, ValueError, RecursionError):
                raise ModelError("Invalid or oversized native tool schema") from None
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 8192:
            raise ModelError("Invalid model output limit")
        if min_output_tokens is not None and (type(min_output_tokens) is not int
                or not 1 <= min_output_tokens <= max_output_tokens):
            raise ModelError("Invalid minimum model output limit")
        if not isinstance(agent, str) or not 1 <= len(agent) <= 100:
            raise ModelError("Invalid agent identifier")
        if not isinstance(system, str) or not isinstance(prompt, str) or len(system) + len(prompt) > 256_000:
            raise ModelError("Invalid or oversized model input")
        try:
            input_bytes = len(system.encode("utf-8")) + len(prompt.encode("utf-8"))
        except UnicodeEncodeError:
            raise ModelError("Invalid model input encoding") from None
        if input_bytes > 256_000:
            raise ModelError("Model input exceeded the byte limit")
        await self.refresh_local_models()
        if self.settings.compose_ollama_selection:
            model = self._local_choice(agent)
            await self._discover_capabilities(model)
            if model not in self._installed_chat_models() or "completion" not in (self._model_capabilities(model) or ()):
                raise ProviderUnavailable("Selected chat model is not installed in local Ollama", reason="model_not_installed")
        return await self._generate_adaptive(
            agent, system, prompt, input_bytes, max_output_tokens, budget, requirements,
            json_object, on_delta, strengthen_after, on_status, min_output_tokens, tools, tool_bytes,
        )

    def _available(self, profile):
        if self.resources is None:
            return profile.available
        installed = self.resources.installed(profile.name)
        if self.settings.hardware_policy.engine == "ollama":
            return installed is True and (profile.available or profile.name not in self._configured_models)
        return profile.available

    def _context_window(self, profile):
        return min(limit for limit in (
            profile.context_tokens,
            self.settings.hardware_policy.context_limit if self.settings.hardware_policy else None,
            self.resources.context_limit if self.resources is not None else None,
            self._ollama_context,
        ) if limit is not None)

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

    def _adaptive_routes(self, agent, requirements, input_bytes, max_output, budget, strengthen_after=None,
                         min_output=None):
        cfg = self.settings
        floor = min(64, max_output) if min_output is None else min_output
        if cfg.provider == "mock":
            output = self._output_limit("mock", input_bytes, max_output, budget)
            return [Route("mock", "deterministic-v1", output_limit=output)]
        now = time.monotonic()
        remaining_ms = (budget.deadline - now) * 1_000
        policy = cfg.hardware_policy
        pin = _runtime_pin.get()
        pinned_model = pin[1] if pin and pin[0] is self else None
        estimated_input = self._input_estimate("local", input_bytes)

        def allocation(profile):
            output = self._output_limit("local", input_bytes, max_output, budget, profile, minimum=min_output)
            if output < floor:
                return 0
            if self.resources is not None and not self.resources.fits(
                    profile.name, profile.memory_mib, estimated_input + output,
                    profile.kv_mib_per_ktoken, execution=profile.execution):
                return 0
            return output

        if self.native_selection and (not self.auto_selection or pinned_model):
            name = pinned_model or self._selected_model
            profile = self._installed_profile(name)
            features_fit = profile and (requirements is None or requirements.capability in profile.capabilities)
            if (features_fit and (profile.available or name not in self._configured_models)
                    and profile.memory_mib <= cfg.local_memory_mib and (output := allocation(profile))):
                return [Route("local", name, profile, output_limit=output, reason="selected_local_model")]
            return []
        preferred = self._local_choice(agent)
        if not self._catalog and self.resources is None:
            output = self._output_limit("local", input_bytes, max_output, budget)
            return [Route("local", preferred, output_limit=output)] if preferred else []
        # Explicit per-agent local model choices bind that role to its installed profile.
        bound_model = pinned_model or cfg.local_models.get(agent)
        profiles = self._catalog
        if policy and policy.engine == "ollama":
            names = self._confirmed_chat_models() if self.auto_selection else self._installed_chat_models()
            profiles = [profile for name in names
                        if (profile := self._installed_profile(name)) is not None]
        eligible = {}
        for profile in profiles:
            if ((bound_model is None or profile.name == bound_model) and self._available(profile)
                    and (requirements is None or requirements.capability in profile.capabilities)
                    and profile.memory_mib <= cfg.local_memory_mib
                    and (profile.latency_ms is None or profile.latency_ms <= remaining_ms)
                    and (policy is None or profile.engine in {"any", policy.engine})
                    and self._unavailable_until.get(profile.name, 0) <= now
                    and (output := allocation(profile))):
                eligible[profile] = output
        prefer_quality = requirements is None or requirements.prefer_quality
        if policy is not None:
            prefer_quality = (strengthen_after is not None or policy.mode == "maximum-intelligence"
                              or prefer_quality and policy.mode != "eco")
        prefer_thinking = bool(requirements and requirements.reasoning is True and max_output >= 768
                               and policy and policy.mode != "eco")
        candidates = []
        for profile in self._rank(eligible, preferred, prefer_quality, strengthen_after, prefer_thinking)[:2]:
            reason = "verification_retry" if strengthen_after and profile.name != strengthen_after else (
                "quality_fit" if prefer_quality else "lightweight_fit")
            candidates.append(Route("local", profile.name, profile, output_limit=eligible[profile], reason=reason))
        return candidates

    def _rank(self, eligible, preferred, prefer_quality, strengthen_after, prefer_thinking):
        def quality(profile):
            return (profile.quality or profile.priority)

        def latency(profile):
            return profile.latency_ms if profile.latency_ms is not None else float("inf")

        def loaded(profile):
            return bool(self.resources and self.resources.loaded(profile.name))

        if prefer_quality:
            return sorted(eligible, key=lambda p: (
                p.name == strengthen_after, prefer_thinking and p.reasoning == "default", -quality(p),
                p.name != preferred, not loaded(p), latency(p), p.memory_mib,
            ))
        return sorted(eligible, key=lambda p: (latency(p), p.memory_mib, not loaded(p), p.name != preferred, -quality(p)))

    def local_route_available(self, agent, requirements, input_bytes, max_output, budget):
        return self.request_output_limit(agent, requirements, input_bytes, max_output, budget) > 0

    def request_output_limit(self, agent, requirements, input_bytes, max_output, budget, *, minimum=None):
        """Preview the same output allocation used at dispatch, using observed inventory."""
        if input_bytes > 256_000:
            return 0
        routes = self._adaptive_routes(agent, requirements, input_bytes, max_output, budget, min_output=minimum)
        floor = min(64, max_output) if minimum is None else minimum
        return routes[0].output_limit if routes and routes[0].output_limit >= floor else 0

    async def _dispatch_route(self, route, agent, system, prompt, input_bytes, output, budget, requirements,
                              json_object, on_delta, reasons, on_status, minimum, tools, tool_bytes):
        effort = None
        profile = route.profile
        policy = self.settings.hardware_policy
        native = bool(self.resources is not None and profile and policy.engine == "ollama")
        if native:
            await self._discover_capabilities(route.model)
            if "completion" not in (self._model_capabilities(route.model) or ()):
                raise ProviderUnavailable("Ollama could not confirm a local chat model.", reason="model_not_installed")
            profile = self._installed_profile(route.model) or profile
            if self._input_estimate("local", input_bytes) + output > self._context_window(profile):
                raise ProviderUnavailable("The prompt and output allowance exceed the local model context.",
                                          reason="local_context")
        if native and profile.reasoning in {"ollama_qwen", "ollama_boolean"}:
            deep = requirements.reasoning if requirements and requirements.reasoning is not None else (
                policy.mode == "maximum-intelligence" or (requirements and requirements.prefer_quality
                and requirements.capability in {"analysis", "reasoning", "coding", "synthesis"}))
            effort = "medium" if deep and policy.mode != "eco" and output >= 768 else "none"
        if json_object and effort is not None and not (requirements and requirements.reasoning is True):
            effort = "none"  # Keep the structured output allowance for the result unless the operation requests thought.
        tool_output = 0
        if tools and native and "tools" in (self._model_capabilities(route.model) or ()):
            estimate = self._input_estimate(route.provider, input_bytes + tool_bytes)
            extent = min(self._context_window(profile), budget.remaining_tokens)
            tool_output = max(0, min(output, extent - estimate))
            if tool_output < minimum or not self.resources.fits(
                    profile.name, profile.memory_mib, estimate + tool_output, profile.kv_mib_per_ktoken,
                    execution=profile.execution):
                tool_output = 0
        kwargs = dict(json_object=json_object, on_delta=on_delta,
                      reasoning_effort=effort, reasons=reasons, on_status=on_status)
        if tools and not tool_output:
            kwargs["reasons"] = (*reasons, "structured_action")
        if self.resources is not None and profile:
            context = self._input_estimate(route.provider, input_bytes) + output
            if tool_output:
                context = max(context, self._input_estimate(route.provider, input_bytes + tool_bytes) + tool_output)
            if on_status is not None:
                on_status("model_queued")
            async with self.resources.reserve(route.model, profile.memory_mib, context, profile.kv_mib_per_ktoken,
                                              deadline=budget.deadline, execution=profile.execution):
                if native:
                    kwargs["ollama_context"] = self._context_window(profile)
                    if not self.resources.loaded(route.model):
                        if on_status is not None:
                            on_status("model_loading")
                        kwargs["ollama_keep_alive"] = "30s" if policy.mode == "eco" else "90s"
                    elif self.native_selection:
                        kwargs["ollama_keep_alive"] = "90s"
                if tool_output:
                    native_kwargs = dict(kwargs, reasons=(*reasons, "native_tools"))
                    try:
                        return await self._attempt(
                            route.provider, agent, system, prompt, input_bytes + tool_bytes, tool_output,
                            budget, route.model, tools=tools, **native_kwargs,
                        )
                    except ProviderUnavailable as error:
                        if error.reason not in {"native_tools_unsupported", "invalid_tool_call", "invalid_output",
                                                "output_limit", "thinking_exhausted"}:
                            raise
                        output = min(output, budget.remaining_tokens - self._input_estimate(route.provider, input_bytes))
                        if output < minimum:
                            raise
                        kwargs["reasons"] = (*reasons, "native_tool_fallback", error.reason)
                        if error.reason == "thinking_exhausted":
                            kwargs["reasoning_effort"] = "none"
                try:
                    return await self._attempt(route.provider, agent, system, prompt, input_bytes, output, budget,
                                               route.model, **kwargs)
                except ProviderUnavailable as error:
                    if not (not tool_output and self.native_selection and effort not in {None, "none"}
                            and error.reason == "thinking_exhausted"):
                        raise
                    # Retain the user's chosen model and finish with the unspent run budget.
                    retry_output = min(output, budget.remaining_tokens - self._input_estimate(route.provider, input_bytes))
                    if retry_output < minimum:
                        raise
                    kwargs.update(reasoning_effort="none", reasons=(*reasons, "thinking_exhausted"))
                    return await self._attempt(route.provider, agent, system, prompt, input_bytes, retry_output,
                                               budget, route.model, **kwargs)
        return await self._attempt(route.provider, agent, system, prompt, input_bytes, output, budget, route.model,
                                   **kwargs)

    async def _generate_adaptive(self, agent, system, prompt, input_bytes, max_output, budget,
                                 requirements, json_object, on_delta,
                                 strengthen_after, on_status, min_output, tools, tool_bytes):
        floor = min(64, max_output) if min_output is None else min_output
        if budget.remaining_tokens < self._input_estimate(self.settings.provider, input_bytes) + floor:
            raise BudgetExceeded("Task model token limit cannot fit the input and minimum output")
        routes = self._adaptive_routes(agent, requirements, input_bytes, max_output, budget, strengthen_after, min_output)
        if not routes:
            if self.native_selection:
                inventory = self.resources.inventory
                pin = _runtime_pin.get()
                name = pin[1] if pin and pin[0] is self else self.selected_model
                if inventory.installed is None:
                    raise ProviderUnavailable("Ollama is unavailable. Start the local Ollama service, then retry.",
                                              reason="ollama_offline")
                if self.auto_selection and not name:
                    if not self._confirmed_chat_models():
                        raise ProviderUnavailable("Ollama could not confirm an installed local chat model.",
                                                  reason="model_not_installed")
                    raise ProviderUnavailable("No installed Ollama model fits this request's capability and limits.",
                                              reason="local_resources")
                if not name:
                    raise ProviderUnavailable("No Ollama chat model is selected. Choose an installed model in Settings.",
                                              reason="model_not_installed")
                if name not in self._installed_chat_models():
                    raise ProviderUnavailable(
                        f"Local chat model {name!r} is unavailable. Choose an installed model in Settings.",
                        reason="model_not_installed")
                profile = self._installed_profile(name)
                if min_output is not None and profile is not None:
                    size = self._input_estimate("local", input_bytes)
                    window = self._context_window(profile)
                    if size + floor > window:
                        raise ProviderUnavailable(
                            f"Estimated input {size} tokens plus minimum output {floor} exceeds the "
                            f"{window}-token context. Shorten the required input or select a measured larger context.",
                            reason="local_context")
                raise ProviderUnavailable(
                    "The selected Ollama model does not fit current resources or context. "
                    "Try a shorter prompt or select a smaller installed model.", reason="local_resources")
            if not self._catalog and not self._local_choice(agent):
                raise ProviderUnavailable("Set MODEL_LOCAL_NAME to an installed local model.", reason="model_not_configured")
            raise ProviderUnavailable("No local model fits the requested capability and limits")
        reasons = []
        for index, route in enumerate(routes):
            output = min(route.output_limit, budget.remaining_tokens - self._input_estimate(route.provider, input_bytes))
            if output < floor:
                if index < len(routes) - 1:
                    continue
                raise BudgetExceeded("Task model token limit reached")
            try:
                return await self._dispatch_route(route, agent, system, prompt, input_bytes, output, budget,
                                                  requirements, json_object, on_delta, (*reasons, route.reason),
                                                  on_status, floor, tools if index == 0 else (), tool_bytes)
            except ResourceUnavailable as error:
                reasons.append("local_resources")
                if index == len(routes) - 1:
                    raise ProviderUnavailable(str(error), reason="local_resources") from None
            except ProviderUnavailable as error:
                reasons.append(error.reason)
                # A malformed answer or output limit does not make a model
                # unavailable. Shared Ollama failures also lack model attribution.
                if route.profile and (
                    not self.native_selection and error.reason in {
                        "provider", "rate_limit", "timeout", "out_of_memory", "model_not_installed",
                    }
                    or self.auto_selection and error.reason in {"out_of_memory", "model_not_installed"}
                ):
                    self._unavailable_until[route.model] = time.monotonic() + (60 if error.reason == "out_of_memory" else 20)
                if index == len(routes) - 1:
                    raise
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
                       ollama_context=None, ollama_keep_alive=None, on_status=None, tools=()):
        cfg = self.settings
        if provider == "local" and self._ollama_context is not None:
            ollama_context = min(ollama_context or self._ollama_context, self._ollama_context)
        input_estimate = self._input_estimate(provider, input_bytes)
        estimate = Usage(input_estimate, max_output, Decimal(0))
        budget.reserve(estimate)
        actual = provider_ms = None
        measured = published = False

        async def publish(text):
            nonlocal published
            published = True
            await on_delta(text)

        started = time.monotonic()
        try:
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
                        require_response_model=cfg.require_local_response_model,
                        reasoning_effort=reasoning_effort,
                        ollama_context=ollama_context, ollama_keep_alive=ollama_keep_alive, on_status=on_status,
                        tools=tools,
                    )
            actual = Usage(reply.input_tokens, reply.output_tokens, Decimal(0))
            measured = provider == "local" and not reply.estimated
            provider_ms = reply.provider_ms
            if reply.input_tokens > input_estimate or reply.output_tokens > max_output:
                raise BudgetExceeded("Model usage exceeded the reserved allowance")
            if tools and reply.truncated:
                raise ProviderUnavailable("The model reached its output limit before finishing an action proposal",
                                          reason="output_limit")
            if json_object and self.resources is not None and reply.tool_call is None:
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
                              reply.tool_call)
        except ProviderUnavailable as error:
            if error.usage is not None:
                actual = Usage(*error.usage, Decimal(0))
                measured = provider == "local"
            if error.provider_ms is not None:
                provider_ms = error.provider_ms
            if actual is not None and (actual.input_tokens > input_estimate or actual.output_tokens > max_output):
                raise BudgetExceeded("Model usage exceeded the reserved allowance") from None
            if published:
                raise ModelError("Model answer was interrupted") from None
            raise
        except TimeoutError:
            if published:
                raise ModelError("Model answer was interrupted") from None
            if time.monotonic() >= budget.deadline:
                raise BudgetExceeded("Task model deadline reached") from None
            raise ProviderUnavailable("Model provider timed out", reason="timeout") from None
        finally:
            budget.settle(estimate, actual, measured=measured, provider_ms=provider_ms)

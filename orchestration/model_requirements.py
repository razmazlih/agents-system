"""Derive model requirements from workflow actions and operator context."""

import re

from models import Generation
from models.routing import RouteRequest
from orchestration.auto_routing import task_affinity, warrants_deliberation
from orchestration.delivery_intent import delivery_intent
from orchestration.web_intent import needs_topic_context


_LANGUAGE = re.compile(
    r"\b(?:answer|respond|reply|write|explain)\b[^.!?\n]{0,64}?\bin (Hebrew|English)\b"
    r"|(?:ענה|עני|כתוב|כתבי|הסבר|הסבירי)[^.!?\n]{0,48}?(בעברית|באנגלית)", re.I,
)
_DOMAINS = {"software_engineer": "software", "research": "research", "data_analyst": "data_analysis"}
# The gateway already tried eligible routes. Revising an agent's assignment
# cannot repair these shared service, host admission, capability or timing failures.
SHARED_MODEL_FAILURES = frozenset({
    "ollama_offline", "model_not_installed", "model_not_configured", "local_resources", "provider_authorization",
    "local_capability", "local_deadline",
})


def referenced_goal(goal, history):
    """Resolve the topic for routing only. The current instruction stays authoritative."""
    if not (needs_topic_context(goal) or delivery_intent(goal).follows_project_work):
        return goal
    return next((row["content"] for row in reversed(history)
                 if row["role"] == "user" and not needs_topic_context(row["content"])
                 and not delivery_intent(row["content"]).follows_project_work), goal)


def language_preference(goal):
    if language := _LANGUAGE.search(goal[:320]):
        label = (language[1] or language[2]).casefold()
        return "he" if label in {"hebrew", "בעברית"} else "en"
    hebrew = sum("א" <= char <= "ת" for char in goal[:320])
    english = sum(char.isascii() and char.isalpha() for char in goal[:320])
    return "he" if hebrew and hebrew * 2 >= english else "en" if english else None


def inferred_domain(registry, topic, agent=None):
    if agent in _DOMAINS:
        return _DOMAINS[agent]
    best = max(registry.ranked(topic), key=lambda profile: task_affinity(profile, topic))
    return _DOMAINS.get(best.id) if task_affinity(best, topic) else None


def action_route(capability, goal, *, strength=None, action, complexity=None, domain=None, topic=None,
                 structured=False, reasoning=None):
    if complexity is None:
        complexity = "complex" if warrants_deliberation(topic or goal) else (
            "routine" if action == "answer" and not domain and len((topic or goal).split()) < 20 else "standard"
        )
    lightweight = {"intent", "tool_selection", "extraction", "lookup", "format"}
    prefer_quality = action not in lightweight and complexity != "routine"
    return RouteRequest(capability, prefer_quality, reasoning, strength=strength, action=action,
                        complexity=complexity, domain=domain,
                        language=language_preference(goal) or language_preference(topic or ""),
                        requires_structured=structured)


def route_event(emit, node_id, agent):
    return lambda detail: emit("model.route", {"node_id": node_id, "agent": agent, **detail})


def depth_receipt(reply, route):
    return {"requested_depth": route.strength, "action": route.action,
            **({"provider_ms": provider_ms} if (provider_ms := getattr(reply, "provider_ms", None)) else {}),
            **{name: value for name in ("reasoning_requested", "reasoning_applied", "reasoning_observed", "output_limit")
               if (value := getattr(reply, name, None)) is not None}}


def emit_model_call(emit, node_id, agent, gateway, response, route):
    if emit is None or not isinstance(response, Generation):
        return
    injected = gateway.uses_injected_transport
    emit("model.call", {"node_id": node_id, "agent": agent, "provider": response.provider,
                        "model": response.model, "transport": "injected" if injected else response.provider,
                        "simulated": response.simulated or injected, "estimated": response.estimated,
                        "input_tokens": response.input_tokens, "output_tokens": response.output_tokens,
                        "cost_usd": response.cost_usd, "latency_ms": response.latency_ms,
                        "routing": list(response.routing), **depth_receipt(response, route)})

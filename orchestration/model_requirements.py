"""Derive model requirements from workflow actions and operator context."""

import asyncio
from itertools import groupby
import re
import time
import unicodedata

from models import BudgetExceeded, Gateway, Generation
from models.routing import RouteRequest
from orchestration.auto_routing import has_task_structure, task_affinity, warrants_deliberation
from orchestration.delivery_intent import delivery_intent
from orchestration.exact_checks import arithmetic_result, instruction_text
from orchestration.web_intent import needs_topic_context


_LANGUAGE = re.compile(
    r"(?:\b(?:answer|respond|reply|write|draft|compose|summari[sz]e|translate|explain)\b[^.!?\n]{0,64}?"
    r"|^(?:please\s+)?)\bin(?:to)?\s+(Hebrew|English)\b"
    r"|(?:\b(?:ת?ענה|עני|ת?כתוב|ת?כתבי|השב|השיבי|הסבר|הסבירי|תסביר\w*|ת?נסח\w*|ת?סכ(?:ם|מי))"
    r"[^.!?\n]{0,48}?|^(?:בבקשה\s+)?)\b(בעברית|באנגלית)\b", re.I,
)
_NEGATED = re.compile(r"\b(?:don't|don’t|do not|never|אל|לא)\s*$", re.I)
_DOMAINS = {"software_engineer": "software", "research": "research", "data_analyst": "data_analysis"}
# The gateway already tried eligible routes. Revising an agent's assignment
# cannot repair these shared service, host admission, capability or timing failures.
SHARED_MODEL_FAILURES = frozenset({
    "ollama_offline", "model_not_installed", "model_not_configured", "local_resources", "provider_authorization",
    "local_capability", "local_deadline",
})

_CREDENTIAL = re.compile(
    r"(?:password|secret|token|api[ _-]?key|authorization|credential|cookie|סיסמ[הא]|מפתח גישה)[\"']?\s*[:=]"
    r"|\b(?:gh[pousr]_|github_pat_|sk-)[a-z0-9_-]{12,}"
    r"|\bbearer\s+\S+|-----BEGIN [^-]*PRIVATE KEY-----|://[^/\s:]+:[^/\s]+@", re.I,
)


async def refresh_context(gateway, budget):
    """Refresh expired resource observations before choosing how much evidence to retain."""
    if isinstance(gateway, Gateway) and gateway.resources and gateway.resources.planning_refresh_due:
        try:
            async with asyncio.timeout(budget.deadline - time.monotonic()):
                await gateway.refresh_local_models()
        except TimeoutError:
            raise BudgetExceeded("Task deadline reached before context selection", reason="task_time") from None


def project_evidence(memory):
    """Project only approved local MemoryService.evidence excerpts, never file mirrors or metadata."""
    items = memory.get("items") if isinstance(memory, dict) else None
    result = []
    for item in items[:4] if isinstance(items, list) else ():
        if not isinstance(item, dict) or item.get("category") == "repository":
            continue
        reference, text = item.get("reference"), item.get("excerpt")
        if (not isinstance(reference, str) or not re.fullmatch(r"memory:[0-9a-f]{32}@[1-9][0-9]{0,9}", reference)
                or not isinstance(text, str) or not 0 < len(text) <= 1024 or _CREDENTIAL.search(text)):
            continue
        excerpt = " ".join(text.split()).encode("utf-8", "ignore")[:384].decode("utf-8", "ignore")
        if excerpt and excerpt.isprintable():
            row = {"reference": reference, "excerpt": excerpt}
            # Keep only the distinction between a recorded requirement and
            # a hypothesis. Titles, source locators and file mirrors stay out.
            if item.get("trust") in ("user_recorded", "user_approved", "observed", "model_assumption", "untrusted"):
                row["trust"] = item["trust"]
                if item.get("category") in ("decision", "constraint", "requirement", "preference"):
                    row["category"] = item["category"]
            result.append(row)
        if len(result) == 2:
            break
    return result


def engineering_memory(memory, *, lookup=None):
    """Keep attribution in the conversation without storing file mirrors, paths or raw metadata."""
    items = []
    for row in project_evidence(memory):
        item_id, revision = row["reference"].split(":", 1)[1].split("@")
        if lookup:
            try:
                current = lookup(item_id)
            except KeyError:
                continue
            if (current["revision"] != int(revision) or current["status"] != "active"
                    or current["conflict"] or not current["model_context"] or current["category"] == "repository"
                    or _CREDENTIAL.search(current["content"])):
                continue
            if "trust" in row and (row["trust"] != current.get("trust")
                                   or row.get("category", current["category"]) != current["category"]):
                row = {"reference": row["reference"], "excerpt": row["excerpt"], "trust": "untrusted"}
        items.append({**row, "id": item_id, "revision": int(revision), "title": row["reference"]})
    return {"method": memory.get("method", "lexical"), "items": items}


def referenced_goal(goal, history):
    """Resolve the topic for routing only. The current instruction stays authoritative."""
    if not (needs_topic_context(goal) or delivery_intent(goal).follows_project_work):
        return goal
    return next((row["content"] for row in reversed(history)
                 if row["role"] == "user" and not needs_topic_context(row["content"])
                 and not delivery_intent(row["content"]).follows_project_work), goal)


def language_preference(goal):
    # An explicit instruction may follow the document. Do not route on a
    # language request embedded in a quoted passage or code block.
    instructions = instruction_text(goal).strip()
    languages = [match for match in _LANGUAGE.finditer(instructions)
                 if not _NEGATED.search(instructions[max(0, match.start() - 18):match.start()])]
    if languages:
        language = languages[-1]
        label = (language[1] or language[2]).casefold()
        return "he" if label in {"hebrew", "בעברית"} else "en"
    sample = instructions[:320]
    header = re.split(r"[:\n]", sample, maxsplit=1)[0]
    if len(header.split()) >= 3:
        sample = header
    hebrew = sum("א" <= char <= "ת" for char in sample)
    english = sum(char.isascii() and char.isalpha() for char in sample)
    return "he" if hebrew and hebrew * 2 >= english else "en" if english else None


def inferred_domain(registry, topic, agent=None):
    if agent in _DOMAINS:
        return _DOMAINS[agent]
    best = max(registry.ranked(topic), key=lambda profile: task_affinity(profile, topic))
    return _DOMAINS.get(best.id) if task_affinity(best, topic) else None


def _routine_text(text):
    # A single number can specify answer length. Multiple quantities, formulas
    # and code deserve more care unless the exact arithmetic checker applies.
    if arithmetic_result(text) is not None:
        return True
    return (not has_task_structure(text) and "`" not in text
            and not any(unicodedata.category(char) == "Sm" for char in text)
            and sum(numeric for numeric, _ in groupby(text, str.isnumeric)) <= 1)


def action_route(capability, goal, *, strength=None, action, complexity=None, domain=None, topic=None,
                 structured=False, reasoning=None):
    if complexity is None:
        subjects = (topic, goal) if action == "answer" and topic and topic != goal else (topic or goal,)
        if any(warrants_deliberation(text) for text in subjects):
            complexity = "complex"
        elif (action == "answer" and capability == "conversation" and not (domain or structured or reasoning)
              and strength not in {"deep", "strong"} and all(_routine_text(text) for text in subjects)):
            complexity = "routine"
        else:
            complexity = "standard"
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
            **{name: value for name in ("reasoning_requested", "reasoning_applied", "reasoning_observed", "output_limit",
                                         "response_model", "inventory_digest", "context_tokens", "temperature",
                                         "resident_before_dispatch", "resource_wait_ms", "profile_evidence")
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

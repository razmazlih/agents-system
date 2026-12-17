"""Model-derived subject selection for outbound research queries.

The local model may name the subject of a research question, but only as a
literal span of the question itself. This module applies that same rule to
the discovery query: without a usable, non-simulated local model it returns
the question verbatim, so a model can identify what is there but never
author the query.
"""

from orchestration.goals import read_object
from orchestration.reports import InvalidReport

from .secondary_discovery import article_span
from .source_routes import fallback_query


async def subject_query(gateway, question):
    """Return the literal subject span the local model selected, or the question."""
    if gateway is None or gateway.settings.provider != "local":
        return fallback_query(question)
    try:
        response = await gateway.generate(
            agent="research",
            system=('Return only JSON {"subject": string}. For a single named subject, '
                    'copy its exact name from the question. Use "" for comparisons, '
                    'ambiguous names or no specific entity.'),
            prompt=question, allow_external=False, json_object=True, max_output_tokens=64,
        )
    except (InvalidReport, ValueError):
        return fallback_query(question)
    if getattr(response, "simulated", True) or getattr(response, "truncated", True):
        return fallback_query(question)
    try:
        result = read_object(response.text, 256)
    except InvalidReport:
        return fallback_query(question)
    if set(result) != {"subject"}:
        return fallback_query(question)
    if subject := article_span(question, result["subject"]):
        return subject
    return fallback_query(question)
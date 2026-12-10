"""Read-only installed-model check; this never calls inference or pulls weights."""
import asyncio
import json

import httpx

from models.settings import _local_model


def _inventory_status(status, model, installed, *, fixed_engine):
    return {
        "selection_mode": "fixed_engine" if fixed_engine else "configured",
        "limitation": "engine_single_model" if fixed_engine else None,
        "service_ready": status != "unreachable",
        "installed": installed, "available": [model] if status == "listed" else [],
        "selected_model": model or None, "inference_verified": False,
    }


async def model_status(settings, transport=None, *, selected_model=None, include_inventory=False):
    provider, model = settings.provider, selected_model or settings.local_model
    if provider != "local":
        return {"status": "simulated" if provider == "mock" else "not_local"}
    try:
        async with asyncio.timeout(3), httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=2, transport=transport
        ) as client:
            async with client.stream("GET", settings.local_url + "/models",
                                     headers={"Accept-Encoding": "identity"}) as response:
                response.raise_for_status()
                data = bytearray()
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise ValueError("Model catalog must be uncompressed")
                async for part in response.aiter_raw(chunk_size=8192):
                    data.extend(part)
                    if len(data) > 256_000:
                        raise ValueError("Model catalog exceeds bound")
            rows = json.loads(data)["data"]
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError("Invalid model catalog")
    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, RecursionError):
        extra = _inventory_status("unreachable", model, [], fixed_engine=settings.fixed_engine) if include_inventory else {}
        return {"status": "unreachable", "name": model, **extra}
    aliases = {model, model.removesuffix(":latest") if model.endswith(":latest") else model + ":latest"}
    installed = set()
    for row in rows:
        try:
            installed.add(_local_model(row.get("id")))
        except ValueError:
            continue
    status = "listed" if installed & aliases else "missing"
    extra = _inventory_status(status, model, sorted(installed), fixed_engine=settings.fixed_engine) if include_inventory else {}
    return {"status": status, "name": model, **extra}

"""Read-only local inference inventory for the workbench."""

from fastapi import APIRouter, Depends, HTTPException, Request

from backend.compose_readiness import model_status
from security.ingress import writer


router = APIRouter(prefix="/api/local-models", dependencies=[Depends(writer)])


async def local_model_status(gateway):
    if gateway.model_selection_enabled:
        await gateway.refresh_local_models()
        return gateway.ollama_status()
    return await model_status(gateway.settings, selected_model=gateway.selected_model, include_inventory=True)


@router.get("")
async def local_models(request: Request):
    gateway = request.app.state.model_gateway
    if gateway.settings.provider != "local":
        raise HTTPException(404, "Local inference is inactive")
    return await local_model_status(gateway)

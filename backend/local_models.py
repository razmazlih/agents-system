"""Installed Ollama model selection for the local workbench."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from backend.api_types import Input
from models import ProviderUnavailable
from security.ingress import writer


router = APIRouter(prefix="/api/local-models", dependencies=[Depends(writer)])


class ModelChoice(Input):
    model: str = Field(min_length=1, max_length=200)


def _gateway(request):
    gateway = request.app.state.model_gateway
    if not gateway.model_selection_enabled:
        raise HTTPException(404, "Local Ollama model selection is inactive")
    return gateway


@router.get("")
async def local_models(request: Request):
    gateway = _gateway(request)
    await gateway.refresh_local_models()
    return gateway.ollama_status()


@router.put("")
async def set_local_model(request: Request, choice: ModelChoice):
    gateway = _gateway(request)
    try:
        await gateway.select_model(choice.model)
    except ProviderUnavailable as error:
        raise HTTPException(503, str(error)) from None
    except OSError:
        raise HTTPException(503, "Could not save the local model selection") from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return gateway.ollama_status()

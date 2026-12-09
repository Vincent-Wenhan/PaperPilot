"""Workbench model preferences and connectivity checks."""

from fastapi import APIRouter
from pydantic import BaseModel

from backend.schemas import LLMConnectionRequest, LLMConnectionResult
from backend.services.model_settings import defaults, resolve_key, save_settings
from tools.llm_client import LLMClient, LLMClientError

router = APIRouter(prefix="/api/llm", tags=["llm"])


class LlmConfigData(BaseModel):
    """Public view of the LLM configuration.

    ``api_key`` is kept for backward-compatible shape but is always returned
    as a masked hint.  ``configured`` is the authoritative flag clients should
    use to decide whether model calls can be made.
    """

    configured: bool = False
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    implementation_model: str = ""


def _public_view() -> LlmConfigData:
    config = defaults()
    key = config.pop("api_key")
    return LlmConfigData(
        **config,
        configured=bool(key),
        api_key=("••••" + key[-4:] if len(key) > 4 else "••••" if key else ""),
    )


@router.get("/config", response_model=LlmConfigData)
def get_llm_config() -> LlmConfigData:
    return _public_view()


@router.post("/config", response_model=LlmConfigData)
def save_llm_config(config: LlmConfigData) -> LlmConfigData:
    save_settings(
        config.base_url, config.model, config.implementation_model, config.api_key
    )
    return _public_view()


@router.post("/test", response_model=LLMConnectionResult)
def test_llm_connection(request: LLMConnectionRequest) -> LLMConnectionResult:
    endpoint = request.base_url or defaults()["base_url"]
    client = LLMClient(
        api_key=resolve_key(request.api_key, endpoint),
        base_url=endpoint,
        model=request.model or None,
        mock_mode=request.mock_mode,
    )
    try:
        message = client.test_connection()
    except LLMClientError as exc:
        return LLMConnectionResult(
            ok=False,
            message=str(exc),
            endpoint=client.endpoint_label,
            model=client.model,
            mock_mode=client.mock_mode,
        )
    return LLMConnectionResult(
        ok=True,
        message=message,
        endpoint=client.endpoint_label,
        model=client.model,
        mock_mode=client.mock_mode,
    )

"""Inference router: validate key -> check rate limit -> call Gemini -> respond.

Usage is logged asynchronously via BackgroundTasks *after* the response is
returned, so persistence never blocks the caller.
"""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from sqlalchemy.ext.asyncio import async_sessionmaker

from ..config import get_settings
from ..dependencies import enforce_rate_limit, get_current_api_key
from ..exceptions import ProviderError
from ..models import ApiKey, UsageLog
from ..providers.gemini import run_gemini_inference
from ..schemas import (
    InferenceRequest,
    InferenceResponse,
    TokensUsed,
    WhoAmIResponse,
)

router = APIRouter()


async def _record_usage(
    sessionmaker: async_sessionmaker,
    *,
    request_id: str,
    api_key_id: int,
    tokens_used: int,
) -> None:
    """Persist one usage row in its own session (runs after the response)."""
    async with sessionmaker() as session:
        session.add(
            UsageLog(
                request_id=request_id,
                api_key_id=api_key_id,
                tokens_used=tokens_used,
            )
        )
        await session.commit()


@router.get("/me", response_model=WhoAmIResponse, summary="Identify the calling key")
async def whoami(api_key: ApiKey = Depends(get_current_api_key)) -> WhoAmIResponse:
    return WhoAmIResponse(api_key_id=api_key.id, owner_name=api_key.owner_name)


@router.post("/inference", response_model=InferenceResponse)
async def create_inference(
    payload: InferenceRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    api_key: ApiKey = Depends(enforce_rate_limit),
) -> InferenceResponse:
    settings = get_settings()
    if not settings.llm_provider_api_key:
        raise ProviderError("LLM_PROVIDER_API_KEY is not configured")

    request_id = str(uuid4())
    generation_config: dict = {}
    if payload.temperature is not None:
        generation_config["temperature"] = payload.temperature
    if payload.max_output_tokens is not None:
        generation_config["max_output_tokens"] = payload.max_output_tokens

    # ProviderTimeoutError -> 504 and ProviderError -> 502 are handled globally.
    result = await run_gemini_inference(
        prompt=payload.prompt,
        system=payload.system,
        model=payload.model or settings.gemini_model,
        api_key=settings.llm_provider_api_key,
        timeout=settings.llm_timeout_seconds,
        generation_config=generation_config,
    )

    background_tasks.add_task(
        _record_usage,
        request.app.state.sessionmaker,
        request_id=request_id,
        api_key_id=api_key.id,
        tokens_used=result.total_tokens,
    )

    return InferenceResponse(
        requestId=request_id,
        model=result.model,
        output=result.text,
        tokensUsed=TokensUsed(
            promptTokens=result.prompt_tokens,
            candidatesTokens=result.candidates_tokens,
            totalTokens=result.total_tokens,
        ),
        finishReason=result.finish_reason,
    )

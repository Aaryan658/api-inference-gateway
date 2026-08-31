"""Google Gemini adapter using the `google-generativeai` SDK.

The SDK call is synchronous, so it runs in a worker thread to avoid blocking the
event loop. The provider API key is read from the caller-supplied argument
(sourced from the LLM_PROVIDER_API_KEY env var) and never hard-coded.

Timeouts map to ProviderTimeoutError (-> HTTP 504); every other upstream failure
maps to ProviderError (-> HTTP 502).
"""

from __future__ import annotations

from dataclasses import dataclass

from starlette.concurrency import run_in_threadpool

from ..exceptions import ProviderError, ProviderTimeoutError


@dataclass(frozen=True)
class InferenceResult:
    text: str
    model: str
    prompt_tokens: int
    candidates_tokens: int
    total_tokens: int
    finish_reason: str | None


def _generate_sync(
    *,
    prompt: str,
    system: str | None,
    model: str,
    api_key: str,
    timeout: float,
    generation_config: dict | None,
) -> InferenceResult:
    import google.generativeai as genai
    from google.api_core import exceptions as gexc

    genai.configure(api_key=api_key)
    gmodel = genai.GenerativeModel(model_name=model, system_instruction=system)

    try:
        response = gmodel.generate_content(
            prompt,
            generation_config=generation_config or None,
            request_options={"timeout": timeout},
        )
    except gexc.DeadlineExceeded as exc:
        raise ProviderTimeoutError(str(exc)) from exc
    except gexc.GoogleAPICallError as exc:
        raise ProviderError(str(exc)) from exc
    except TimeoutError as exc:
        raise ProviderTimeoutError(str(exc)) from exc
    except Exception as exc:  # SDK-internal errors, transport failures, etc.
        raise ProviderError(str(exc)) from exc

    usage = getattr(response, "usage_metadata", None)
    prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    candidates_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
    total_tokens = int(getattr(usage, "total_token_count", 0) or 0)

    finish_reason: str | None = None
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        raw_reason = getattr(candidates[0], "finish_reason", None)
        finish_reason = getattr(raw_reason, "name", None) or (
            str(raw_reason) if raw_reason is not None else None
        )

    try:
        text = response.text
    except Exception as exc:
        raise ProviderError(
            "provider returned no usable text (finish_reason=%s)" % finish_reason
        ) from exc

    return InferenceResult(
        text=text,
        model=model,
        prompt_tokens=prompt_tokens,
        candidates_tokens=candidates_tokens,
        total_tokens=total_tokens or (prompt_tokens + candidates_tokens),
        finish_reason=finish_reason,
    )


async def run_gemini_inference(
    *,
    prompt: str,
    system: str | None,
    model: str,
    api_key: str,
    timeout: float,
    generation_config: dict | None = None,
) -> InferenceResult:
    """Async wrapper: run the blocking SDK call in a thread."""
    return await run_in_threadpool(
        _generate_sync,
        prompt=prompt,
        system=system,
        model=model,
        api_key=api_key,
        timeout=timeout,
        generation_config=generation_config,
    )

"""Inference endpoint with a mocked Gemini call.

Covers: success payload shape, async usage logging, provider timeout -> 504,
provider error -> 502, and auth enforcement on the route.
"""

import pytest
from sqlalchemy import select

from app.exceptions import ProviderError, ProviderTimeoutError
from app.models import UsageLog
from app.providers.gemini import InferenceResult
from app.routers import inference as inference_module


def _fake_result() -> InferenceResult:
    return InferenceResult(
        text="Hello from a mocked model.",
        model="gemini-2.5-flash",
        prompt_tokens=11,
        candidates_tokens=7,
        total_tokens=18,
        finish_reason="STOP",
    )


@pytest.mark.asyncio
async def test_inference_success_shape(client, api_key_factory, monkeypatch):
    async def fake_infer(**_kwargs):
        return _fake_result()

    monkeypatch.setattr(inference_module, "run_gemini_inference", fake_infer)
    raw, _ = await api_key_factory()

    resp = await client.post(
        "/v1/inference",
        json={"prompt": "Say hello"},
        headers={"Authorization": f"Bearer {raw}"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["output"] == "Hello from a mocked model."
    assert body["model"] == "gemini-2.5-flash"
    assert body["finishReason"] == "STOP"
    assert body["tokensUsed"] == {
        "promptTokens": 11,
        "candidatesTokens": 7,
        "totalTokens": 18,
    }
    # requestId is a UUID string
    assert isinstance(body["requestId"], str) and len(body["requestId"]) == 36


@pytest.mark.asyncio
async def test_inference_writes_usage_log(client, api_key_factory, sessionmaker, monkeypatch):
    async def fake_infer(**_kwargs):
        return _fake_result()

    monkeypatch.setattr(inference_module, "run_gemini_inference", fake_infer)
    raw, key_id = await api_key_factory()

    resp = await client.post(
        "/v1/inference",
        json={"prompt": "Say hello"},
        headers={"Authorization": f"Bearer {raw}"},
    )
    assert resp.status_code == 200
    request_id = resp.json()["requestId"]

    async with sessionmaker() as session:
        rows = (await session.execute(select(UsageLog))).scalars().all()

    assert len(rows) == 1
    assert rows[0].request_id == request_id
    assert rows[0].api_key_id == key_id
    assert rows[0].tokens_used == 18


@pytest.mark.asyncio
async def test_inference_provider_timeout_returns_504(client, api_key_factory, monkeypatch):
    async def boom(**_kwargs):
        raise ProviderTimeoutError("deadline exceeded")

    monkeypatch.setattr(inference_module, "run_gemini_inference", boom)
    raw, _ = await api_key_factory()

    resp = await client.post(
        "/v1/inference",
        json={"prompt": "hi"},
        headers={"Authorization": f"Bearer {raw}"},
    )
    assert resp.status_code == 504
    assert resp.json() == {"error": "provider_timeout"}


@pytest.mark.asyncio
async def test_inference_provider_error_returns_502(client, api_key_factory, monkeypatch):
    async def boom(**_kwargs):
        raise ProviderError("upstream 500")

    monkeypatch.setattr(inference_module, "run_gemini_inference", boom)
    raw, _ = await api_key_factory()

    resp = await client.post(
        "/v1/inference",
        json={"prompt": "hi"},
        headers={"Authorization": f"Bearer {raw}"},
    )
    assert resp.status_code == 502
    assert resp.json() == {"error": "provider_error"}


@pytest.mark.asyncio
async def test_inference_requires_auth(client):
    resp = await client.post("/v1/inference", json={"prompt": "hi"})
    assert resp.status_code == 401
    assert resp.json() == {"error": "invalid_api_key"}

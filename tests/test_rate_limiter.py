"""Rate limiter: unit behaviour + end-to-end 429 shape.

RATE_LIMIT_PER_MIN is pinned to 3 in the test environment (see conftest).
"""

import pytest

from app.rate_limiter import InMemoryRateLimiter, RateLimitRule


@pytest.mark.asyncio
async def test_in_memory_limiter_allows_up_to_limit_then_blocks():
    limiter = InMemoryRateLimiter(max_requests=3, window_seconds=60)

    results = [await limiter.check("k") for _ in range(3)]
    assert all(r.allowed for r in results)
    assert [r.remaining for r in results] == [2, 1, 0]

    blocked = await limiter.check("k")
    assert blocked.allowed is False
    assert blocked.retry_after_seconds >= 1


@pytest.mark.asyncio
async def test_in_memory_limiter_is_per_key():
    limiter = InMemoryRateLimiter(max_requests=1, window_seconds=60)
    assert (await limiter.check("a")).allowed is True
    assert (await limiter.check("b")).allowed is True
    assert (await limiter.check("a")).allowed is False


@pytest.mark.asyncio
async def test_endpoint_returns_429_when_over_limit(client, api_key_factory, monkeypatch):
    from app.routers import inference as inference_module
    from app.providers.gemini import InferenceResult

    async def fake_infer(**_kwargs):
        return InferenceResult(
            text="ok",
            model="gemini-2.5-flash",
            prompt_tokens=1,
            candidates_tokens=1,
            total_tokens=2,
            finish_reason="STOP",
        )

    monkeypatch.setattr(inference_module, "run_gemini_inference", fake_infer)

    raw, _ = await api_key_factory()
    headers = {"Authorization": f"Bearer {raw}"}
    body = {"prompt": "hi"}

    for _ in range(3):
        ok = await client.post("/v1/inference", json=body, headers=headers)
        assert ok.status_code == 200

    limited = await client.post("/v1/inference", json=body, headers=headers)
    assert limited.status_code == 429
    payload = limited.json()
    assert payload["error"] == "rate_limit_exceeded"
    assert isinstance(payload["retryAfterSeconds"], int)
    assert payload["retryAfterSeconds"] >= 1


@pytest.mark.asyncio
async def test_endpoint_under_limit_is_allowed(client, api_key_factory, monkeypatch):
    from app.routers import inference as inference_module
    from app.providers.gemini import InferenceResult

    async def fake_infer(**_kwargs):
        return InferenceResult("ok", "gemini-2.5-flash", 1, 1, 2, "STOP")

    monkeypatch.setattr(inference_module, "run_gemini_inference", fake_infer)

    raw, _ = await api_key_factory()
    headers = {"Authorization": f"Bearer {raw}"}

    for _ in range(3):
        resp = await client.post("/v1/inference", json={"prompt": "hi"}, headers=headers)
        assert resp.status_code == 200


@pytest.mark.asyncio
async def test_enforces_daily_cap_independently_of_per_minute():
    # Per-minute is generous; the per-day tier (3) is what bites.
    limiter = InMemoryRateLimiter(
        rules=[
            RateLimitRule(100, 60, "minute"),
            RateLimitRule(3, 86400, "day"),
        ]
    )

    for _ in range(3):
        assert (await limiter.check("key")).allowed is True

    blocked = await limiter.check("key")
    assert blocked.allowed is False
    assert blocked.scope == "day"
    # retry is measured against the 24h window, so far more than a minute.
    assert blocked.retry_after_seconds > 60


@pytest.mark.asyncio
async def test_remaining_reflects_the_tighter_tier():
    limiter = InMemoryRateLimiter(
        rules=[
            RateLimitRule(5, 60, "minute"),
            RateLimitRule(2, 86400, "day"),
        ]
    )
    first = await limiter.check("key")
    assert first.allowed is True
    assert first.remaining == 1  # 2 - 1 (day tier), not 5 - 1 (minute tier)


def test_default_settings_use_gemini_free_tier_limits():
    # Assert the declared defaults (env vars in the test process would mask a
    # constructed instance), matching Gemini free tier: 15 RPM / 1,500 RPD.
    from app.config import Settings

    fields = Settings.model_fields
    assert fields["rate_limit_per_min"].default == 15
    assert fields["max_requests_per_day"].default == 1500
    assert fields["rate_limit_day_window_seconds"].default == 86400


@pytest.mark.asyncio
async def test_endpoint_returns_429_when_daily_cap_exceeded(
    client, api_key_factory, monkeypatch
):
    from app.main import app as fastapi_app
    from app.routers import inference as inference_module
    from app.providers.gemini import InferenceResult

    async def fake_infer(**_kwargs):
        return InferenceResult("ok", "gemini-2.5-flash", 1, 1, 2, "STOP")

    monkeypatch.setattr(inference_module, "run_gemini_inference", fake_infer)
    fastapi_app.state.rate_limiter = InMemoryRateLimiter(
        rules=[
            RateLimitRule(100, 60, "minute"),
            RateLimitRule(2, 86400, "day"),
        ]
    )

    raw, _ = await api_key_factory()
    headers = {"Authorization": f"Bearer {raw}"}

    for _ in range(2):
        assert (
            await client.post("/v1/inference", json={"prompt": "hi"}, headers=headers)
        ).status_code == 200

    limited = await client.post(
        "/v1/inference", json={"prompt": "hi"}, headers=headers
    )
    assert limited.status_code == 429
    body = limited.json()
    assert body["error"] == "rate_limit_exceeded"
    assert isinstance(body["retryAfterSeconds"], int)
    assert body["retryAfterSeconds"] > 60  # daily window, not the per-minute one

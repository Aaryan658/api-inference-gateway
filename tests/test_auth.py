"""Auth middleware: valid key passes, invalid/missing/deactivated key -> 401."""

import pytest


@pytest.mark.asyncio
async def test_valid_key_is_accepted(client, api_key_factory):
    raw, key_id = await api_key_factory(owner_name="acme")

    resp = await client.get("/v1/me", headers={"Authorization": f"Bearer {raw}"})

    assert resp.status_code == 200
    assert resp.json() == {"api_key_id": key_id, "owner_name": "acme"}


@pytest.mark.asyncio
async def test_missing_header_is_rejected(client):
    resp = await client.get("/v1/me")
    assert resp.status_code == 401
    assert resp.json() == {"error": "invalid_api_key"}


@pytest.mark.asyncio
async def test_malformed_header_is_rejected(client):
    resp = await client.get("/v1/me", headers={"Authorization": "token abc123"})
    assert resp.status_code == 401
    assert resp.json() == {"error": "invalid_api_key"}


@pytest.mark.asyncio
async def test_unknown_key_is_rejected(client, api_key_factory):
    await api_key_factory()  # a real key exists, but we present a different one
    resp = await client.get(
        "/v1/me", headers={"Authorization": "Bearer sk_ig_not-a-real-key"}
    )
    assert resp.status_code == 401
    assert resp.json() == {"error": "invalid_api_key"}


@pytest.mark.asyncio
async def test_deactivated_key_is_rejected(client, api_key_factory):
    raw, _ = await api_key_factory(active=False)
    resp = await client.get("/v1/me", headers={"Authorization": f"Bearer {raw}"})
    assert resp.status_code == 401
    assert resp.json() == {"error": "invalid_api_key"}

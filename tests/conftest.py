"""Test fixtures.

The suite runs fully offline:
* database  -> in-memory SQLite (aiosqlite) with a shared StaticPool connection
* Gemini    -> monkeypatched per test (no network, no google-generativeai needed)
* rate limiter -> in-memory backend attached directly to app.state
"""

from __future__ import annotations

import os

# Environment must be set before app.config.get_settings() is first called.
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite://")
os.environ.setdefault("LLM_PROVIDER_API_KEY", "test-provider-key")
os.environ.setdefault("ADMIN_API_KEY", "test-admin-token")
os.environ.setdefault("RATE_LIMIT_PER_MIN", "3")
os.environ.setdefault("RATE_LIMIT_WINDOW_SECONDS", "60")
# Daily cap set high so it never fires in the per-minute tests; the daily
# behaviour is exercised with dedicated limiter instances.
os.environ.setdefault("MAX_REQUESTS_PER_DAY", "1000")
os.environ.setdefault("RATE_LIMIT_DAY_WINDOW_SECONDS", "86400")
os.environ.setdefault("PER_TOKEN_RATE", "0.000002")

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.database import Base, get_db  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402
from app.models import ApiKey  # noqa: E402
from app.rate_limiter import (  # noqa: E402
    InMemoryRateLimiter,
    rules_from_settings,
)
from app.security import generate_api_key, hash_api_key  # noqa: E402


@pytest.fixture(autouse=True)
def _clear_fingerprint_cache():
    from app.dependencies import _fingerprint_cache

    _fingerprint_cache.clear()
    yield
    _fingerprint_cache.clear()


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def sessionmaker(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def client(engine, sessionmaker):
    async def _override_get_db():
        async with sessionmaker() as session:
            yield session

    fastapi_app.dependency_overrides[get_db] = _override_get_db
    fastapi_app.state.sessionmaker = sessionmaker
    fastapi_app.state.rate_limiter = InMemoryRateLimiter(
        rules=rules_from_settings(get_settings())
    )

    transport = ASGITransport(app=fastapi_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac

    fastapi_app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def api_key_factory(sessionmaker):
    async def _make(owner_name: str = "acme", active: bool = True) -> tuple[str, int]:
        raw = generate_api_key()
        async with sessionmaker() as session:
            record = ApiKey(
                key_hash=hash_api_key(raw), owner_name=owner_name, active=active
            )
            session.add(record)
            await session.commit()
            await session.refresh(record)
            return raw, record.id

    return _make

"""FastAPI dependencies: caller authentication, rate limiting, admin auth."""

from __future__ import annotations

import secrets

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .database import get_db
from .exceptions import AdminAuthError, AuthError, RateLimitExceeded
from .models import ApiKey
from .security import fingerprint, verify_api_key

# Maps sha256(raw_key) -> api_key_id for keys already verified in this process,
# so repeated requests skip bcrypt. Entries are dropped if the key is deleted
# or deactivated.
_fingerprint_cache: dict[str, int] = {}


def _extract_bearer(authorization: str | None) -> str:
    if not authorization:
        raise AuthError()
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthError()
    return token.strip()


async def get_current_api_key(
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> ApiKey:
    raw_key = _extract_bearer(authorization)
    fp = fingerprint(raw_key)

    cached_id = _fingerprint_cache.get(fp)
    if cached_id is not None:
        cached = await db.get(ApiKey, cached_id)
        if cached is not None and cached.active:
            return cached
        _fingerprint_cache.pop(fp, None)

    result = await db.execute(select(ApiKey).where(ApiKey.active.is_(True)))
    for candidate in result.scalars():
        if verify_api_key(raw_key, candidate.key_hash):
            _fingerprint_cache[fp] = candidate.id
            return candidate

    raise AuthError()


async def enforce_rate_limit(
    request: Request,
    api_key: ApiKey = Depends(get_current_api_key),
) -> ApiKey:
    limiter = request.app.state.rate_limiter
    outcome = await limiter.check("apikey:%d" % api_key.id)
    if not outcome.allowed:
        raise RateLimitExceeded(outcome.retry_after_seconds, scope=outcome.scope)
    return api_key


async def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    expected = get_settings().admin_api_key
    if not x_admin_token or not secrets.compare_digest(x_admin_token, expected):
        raise AdminAuthError()

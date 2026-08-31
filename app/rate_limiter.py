"""Sliding-window rate limiting, per API key, with multiple concurrent caps.

Google Gemini's free tier enforces *both* a per-minute and a per-day ceiling
(15 requests/minute, 1,500 requests/day), so a limiter here holds a list of
``RateLimitRule`` tiers and rejects a request if *any* tier is exceeded.

Two interchangeable backends implement the ``RateLimiter`` protocol:

* ``RedisRateLimiter``   - one per-key sorted set of request timestamps, trimmed
  to the widest window on every call, with a ``ZCOUNT`` per tier. Shared across
  app instances.
* ``InMemoryRateLimiter`` - a per-process dict of timestamp lists guarded by an
  ``asyncio.Lock``. Fine for a single-process prototype; state is not shared.

Each tier allows at most ``max_requests`` calls within any trailing
``window_seconds``. On rejection the result carries ``retry_after_seconds`` and
``scope`` (which tier was hit, e.g. ``"minute"`` / ``"day"``).
"""

from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass
from typing import Iterable, Protocol


@dataclass(frozen=True)
class RateLimitRule:
    max_requests: int
    window_seconds: int
    scope: str = "window"


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    remaining: int
    retry_after_seconds: int
    scope: str | None = None


def _resolve_rules(
    max_requests: int | None,
    window_seconds: int,
    rules: Iterable[RateLimitRule] | None,
) -> list[RateLimitRule]:
    """Accept either an explicit rule list or a single (max, window) pair."""
    if rules is not None:
        resolved = sorted(rules, key=lambda r: r.window_seconds)
        if not resolved:
            raise ValueError("at least one RateLimitRule is required")
        return resolved
    if max_requests is None:
        raise ValueError("provide either max_requests or rules")
    return [RateLimitRule(max_requests, window_seconds, "window")]


class RateLimiter(Protocol):
    async def check(self, key: str) -> RateLimitResult: ...


class InMemoryRateLimiter:
    def __init__(
        self,
        max_requests: int | None = None,
        window_seconds: int = 60,
        *,
        rules: Iterable[RateLimitRule] | None = None,
    ) -> None:
        self.rules = _resolve_rules(max_requests, window_seconds, rules)
        self.max_window = max(r.window_seconds for r in self.rules)
        self._hits: dict[str, list[float]] = {}
        self._lock = asyncio.Lock()

    async def check(self, key: str) -> RateLimitResult:
        now = time.time()
        async with self._lock:
            hits = [t for t in self._hits.get(key, ()) if t > now - self.max_window]

            for rule in self.rules:
                window_start = now - rule.window_seconds
                in_window = [t for t in hits if t > window_start]
                if len(in_window) >= rule.max_requests:
                    self._hits[key] = hits
                    retry = max(1, int(in_window[0] + rule.window_seconds - now) + 1)
                    return RateLimitResult(False, 0, retry, rule.scope)

            hits.append(now)
            self._hits[key] = hits
            remaining = min(
                rule.max_requests - sum(1 for t in hits if t > now - rule.window_seconds)
                for rule in self.rules
            )
            return RateLimitResult(True, max(0, remaining), 0, None)


class RedisRateLimiter:
    def __init__(
        self,
        redis_client,
        max_requests: int | None = None,
        window_seconds: int = 60,
        *,
        rules: Iterable[RateLimitRule] | None = None,
    ) -> None:
        self._redis = redis_client
        self.rules = _resolve_rules(max_requests, window_seconds, rules)
        self.max_window = max(r.window_seconds for r in self.rules)

    async def check(self, key: str) -> RateLimitResult:
        now = time.time()
        redis_key = "ratelimit:" + key
        member = "%.6f-%s" % (now, secrets.token_hex(4))

        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zremrangebyscore(redis_key, 0, now - self.max_window)
            pipe.zadd(redis_key, {member: now})
            for rule in self.rules:
                pipe.zcount(redis_key, now - rule.window_seconds, now)
            pipe.expire(redis_key, self.max_window + 1)
            outcome = await pipe.execute()

        counts = outcome[2 : 2 + len(self.rules)]

        for rule, count in zip(self.rules, counts):
            if count > rule.max_requests:
                # Reject: do not let this request hold a slot.
                await self._redis.zrem(redis_key, member)
                entries = await self._redis.zrange(redis_key, 0, -1, withscores=True)
                window_start = now - rule.window_seconds
                in_window = [score for _, score in entries if score >= window_start]
                if in_window:
                    retry = max(1, int(min(in_window) + rule.window_seconds - now) + 1)
                else:
                    retry = rule.window_seconds
                return RateLimitResult(False, 0, retry, rule.scope)

        remaining = min(
            rule.max_requests - int(count) for rule, count in zip(self.rules, counts)
        )
        return RateLimitResult(True, max(0, remaining), 0, None)


def rules_from_settings(settings) -> list[RateLimitRule]:
    """Build the per-minute + per-day tiers from application settings."""
    return [
        RateLimitRule(
            settings.rate_limit_per_min,
            settings.rate_limit_window_seconds,
            "minute",
        ),
        RateLimitRule(
            settings.max_requests_per_day,
            settings.rate_limit_day_window_seconds,
            "day",
        ),
    ]


async def build_rate_limiter(settings):
    """Return ``(limiter, redis_client_or_None)``.

    Falls back to the in-memory limiter if ``REDIS_URL`` is unset or the server
    is unreachable at startup.
    """
    rules = rules_from_settings(settings)

    if settings.redis_url:
        try:
            import redis.asyncio as redis_asyncio

            client = redis_asyncio.from_url(
                settings.redis_url, encoding="utf-8", decode_responses=True
            )
            await client.ping()
            return RedisRateLimiter(client, rules=rules), client
        except Exception:
            pass

    return InMemoryRateLimiter(rules=rules), None

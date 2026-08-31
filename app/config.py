"""Application configuration, loaded exclusively from environment variables.

No secrets are hard-coded here. Every sensitive value (database URL, provider
API key, admin token) must be supplied via the environment or a local ``.env``
file that is never committed.
"""

from __future__ import annotations

from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _normalize_db_url(url: str) -> str:
    """Coerce a plain Postgres URL into an asyncpg SQLAlchemy URL.

    Railway/Render/Neon/Supabase hand out ``postgres://`` / ``postgresql://``
    URLs, often with libpq-only query params (``sslmode``, ``channel_binding``)
    that asyncpg rejects. We rewrite the scheme to ``postgresql+asyncpg`` and
    translate ``sslmode`` into asyncpg's ``ssl`` argument (required by Neon and
    Supabase), dropping the params asyncpg cannot accept.
    """
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    if "+asyncpg" in url and ("sslmode=" in url or "channel_binding=" in url):
        parts = urlsplit(url)
        kept: list[tuple[str, str]] = []
        ssl_value: str | None = None
        for key, value in parse_qsl(parts.query):
            if key in ("sslmode", "ssl"):
                ssl_value = value
            elif key == "channel_binding":
                continue  # libpq-only; asyncpg rejects it
            else:
                kept.append((key, value))
        if ssl_value:
            disabled = ssl_value in ("disable", "allow", "false", "0")
            kept.append(("ssl", "prefer" if disabled else "require"))
        url = urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment)
        )
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Database --------------------------------------------------------
    database_url: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/inference_gateway",
        description="SQLAlchemy async database URL (DATABASE_URL).",
    )

    # --- LLM provider (Google Gemini) ---------------------------------
    llm_provider_api_key: str = Field(
        default="",
        description="Google Gemini API key (LLM_PROVIDER_API_KEY). Never hard-coded.",
    )
    gemini_model: str = Field(default="gemini-2.5-flash")
    llm_timeout_seconds: float = Field(default=30.0, gt=0)

    # --- Rate limiting -------------------------------------------------
    # Defaults match Google Gemini's free tier: 15 requests/minute AND
    # 1,500 requests/day. Both caps are enforced per API key.
    rate_limit_per_min: int = Field(
        default=15, ge=1, description="RATE_LIMIT_PER_MIN (Gemini free tier: 15 RPM)."
    )
    rate_limit_window_seconds: int = Field(default=60, ge=1)
    max_requests_per_day: int = Field(
        default=1500,
        ge=1,
        description="MAX_REQUESTS_PER_DAY (Gemini free tier: 1,500 requests/day).",
    )
    rate_limit_day_window_seconds: int = Field(default=86400, ge=1)

    # --- Billing -----------------------------------------------------
    per_token_rate: float = Field(
        default=0.0000005,
        ge=0,
        description="Currency units charged per token (PER_TOKEN_RATE).",
    )

    # --- Optional Redis backend for rate limiting -------------------
    redis_url: str | None = Field(default=None, description="REDIS_URL (optional).")

    # --- Admin endpoint protection --------------------------------
    admin_api_key: str = Field(
        default="change-me-admin-token",
        description="Shared secret for the admin key-creation endpoint (ADMIN_API_KEY).",
    )

    @field_validator("database_url", mode="after")
    @classmethod
    def _fix_db_url(cls, value: str) -> str:
        return _normalize_db_url(value)


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance (read once per process)."""
    return Settings()

"""Domain exceptions mapped to the exact HTTP responses required by the spec.

Handlers are registered in ``app.main``:

    invalid / missing API key   -> 401  {"error": "invalid_api_key"}
    invalid admin token         -> 401  {"error": "invalid_admin_token"}
    rate limit exceeded         -> 429  {"error": "rate_limit_exceeded",
                                          "retryAfterSeconds": <int>}
    provider timeout (30s)      -> 504  {"error": "provider_timeout"}
    provider error              -> 502  {"error": "provider_error"}
"""

from __future__ import annotations


class AuthError(Exception):
    """Missing or invalid caller API key."""


class AdminAuthError(Exception):
    """Missing or invalid admin token on the key-provisioning endpoint."""


class RateLimitExceeded(Exception):
    def __init__(self, retry_after_seconds: int, scope: str | None = None) -> None:
        self.retry_after_seconds = retry_after_seconds
        self.scope = scope
        label = f"{scope} " if scope else ""
        super().__init__(
            f"{label}rate limit exceeded, retry after {retry_after_seconds}s"
        )


class ProviderTimeoutError(Exception):
    """Upstream LLM provider did not respond within the timeout."""


class ProviderError(Exception):
    """Upstream LLM provider returned an error or an unusable response."""

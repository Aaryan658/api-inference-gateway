"""API-key generation and hashing helpers.

Keys are stored only as bcrypt hashes. Because bcrypt is salted, a hash cannot
be looked up directly, so authentication iterates active keys and verifies each
(see ``app.dependencies``). A per-process SHA-256 fingerprint cache keeps the
hot path from re-running bcrypt on every request.
"""

from __future__ import annotations

import hashlib
import secrets

import bcrypt

KEY_PREFIX = "sk_ig_"
_TOKEN_BYTES = 32  # -> ~43 url-safe chars; well under bcrypt's 72-byte limit


def generate_api_key() -> str:
    """Return a fresh random plaintext API key."""
    return KEY_PREFIX + secrets.token_urlsafe(_TOKEN_BYTES)


def hash_api_key(raw_key: str) -> str:
    """Return the bcrypt hash (utf-8 string) for a plaintext key."""
    return bcrypt.hashpw(raw_key.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_api_key(raw_key: str, key_hash: str) -> bool:
    """bcrypt comparison of a candidate key against a stored hash."""
    try:
        return bcrypt.checkpw(raw_key.encode("utf-8"), key_hash.encode("utf-8"))
    except ValueError:
        # Malformed / non-bcrypt hash stored in the row.
        return False


def fingerprint(raw_key: str) -> str:
    """Fast, deterministic, non-reversible fingerprint for cache keying only.

    This is NOT the stored credential (that is the bcrypt hash); it is only used
    as an in-memory dict key so repeated requests with the same key skip bcrypt.
    """
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

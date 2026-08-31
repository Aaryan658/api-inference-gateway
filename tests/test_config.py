"""Database-URL normalisation for managed Postgres providers."""

from app.config import _normalize_db_url


def test_plain_postgres_scheme_becomes_asyncpg():
    out = _normalize_db_url("postgres://u:p@host:5432/db")
    assert out == "postgresql+asyncpg://u:p@host:5432/db"


def test_render_style_sslmode_is_translated_to_asyncpg_ssl():
    out = _normalize_db_url("postgresql://u:p@host/db?sslmode=require")
    assert out == "postgresql+asyncpg://u:p@host/db?ssl=require"


def test_neon_style_params_are_cleaned():
    out = _normalize_db_url(
        "postgresql://u:p@ep-x.aws.neon.tech/db?sslmode=require&channel_binding=require"
    )
    assert out == "postgresql+asyncpg://u:p@ep-x.aws.neon.tech/db?ssl=require"


def test_local_url_without_ssl_is_untouched():
    url = "postgresql+asyncpg://postgres:postgres@localhost:5432/inference_gateway"
    assert _normalize_db_url(url) == url


def test_sqlite_url_is_untouched():
    assert _normalize_db_url("sqlite+aiosqlite://") == "sqlite+aiosqlite://"

"""FastAPI application factory, lifespan wiring, and error handlers."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .config import get_settings
from .database import SessionLocal, engine
from .exceptions import (
    AdminAuthError,
    AuthError,
    ProviderError,
    ProviderTimeoutError,
    RateLimitExceeded,
)
from .rate_limiter import build_rate_limiter
from .routers import admin, inference

logger = logging.getLogger("inference_gateway")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    limiter, redis_client = await build_rate_limiter(settings)
    app.state.rate_limiter = limiter
    app.state.redis_client = redis_client
    app.state.sessionmaker = SessionLocal
    logger.info(
        "rate limiter backend: %s",
        type(limiter).__name__,
    )
    try:
        yield
    finally:
        if redis_client is not None:
            await redis_client.aclose()
        await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI Model Inference API Gateway",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.include_router(admin.router, prefix="/admin", tags=["admin"])
    app.include_router(inference.router, prefix="/v1", tags=["inference"])

    @app.get("/health", tags=["meta"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.exception_handler(AuthError)
    async def _auth_error(_: Request, __: AuthError) -> JSONResponse:
        return JSONResponse(status_code=401, content={"error": "invalid_api_key"})

    @app.exception_handler(AdminAuthError)
    async def _admin_error(_: Request, __: AdminAuthError) -> JSONResponse:
        return JSONResponse(status_code=401, content={"error": "invalid_admin_token"})

    @app.exception_handler(RateLimitExceeded)
    async def _rate_limited(_: Request, exc: RateLimitExceeded) -> JSONResponse:
        logger.info(
            "rate limit hit (scope=%s, retry_after=%ss)",
            exc.scope,
            exc.retry_after_seconds,
        )
        return JSONResponse(
            status_code=429,
            content={
                "error": "rate_limit_exceeded",
                "retryAfterSeconds": exc.retry_after_seconds,
            },
            headers={"Retry-After": str(exc.retry_after_seconds)},
        )

    @app.exception_handler(ProviderTimeoutError)
    async def _provider_timeout(_: Request, __: ProviderTimeoutError) -> JSONResponse:
        return JSONResponse(status_code=504, content={"error": "provider_timeout"})

    @app.exception_handler(ProviderError)
    async def _provider_error(_: Request, __: ProviderError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"error": "provider_error"})

    return app


app = create_app()

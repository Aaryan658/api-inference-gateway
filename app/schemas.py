"""Pydantic request/response models for the public API."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class CreateApiKeyRequest(BaseModel):
    owner_name: str = Field(min_length=1, max_length=255)


class CreateApiKeyResponse(BaseModel):
    id: int
    owner_name: str
    api_key: str = Field(description="Plaintext key. Shown once and never again.")
    active: bool
    created_at: datetime


class InferenceRequest(BaseModel):
    prompt: str = Field(min_length=1, description="User prompt sent to the model.")
    system: str | None = Field(default=None, description="Optional system instruction.")
    model: str | None = Field(default=None, description="Override the configured model.")
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, ge=1, le=8192)


class TokensUsed(BaseModel):
    promptTokens: int
    candidatesTokens: int
    totalTokens: int


class InferenceResponse(BaseModel):
    requestId: str
    model: str
    output: str
    tokensUsed: TokensUsed
    finishReason: str | None = None


class WhoAmIResponse(BaseModel):
    api_key_id: int
    owner_name: str

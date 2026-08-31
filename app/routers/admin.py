"""Admin router: provision new API keys.

Protected by the X-Admin-Token header (compared to ADMIN_API_KEY). The plaintext
key is returned in this response only and is never stored or logged again -- only
its bcrypt hash is persisted.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..dependencies import require_admin
from ..models import ApiKey
from ..schemas import CreateApiKeyRequest, CreateApiKeyResponse
from ..security import generate_api_key, hash_api_key

router = APIRouter()


@router.post(
    "/api-keys",
    response_model=CreateApiKeyResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
    summary="Create a new API key (returns the plaintext key once)",
)
async def create_api_key(
    payload: CreateApiKeyRequest,
    db: AsyncSession = Depends(get_db),
) -> CreateApiKeyResponse:
    raw_key = generate_api_key()
    record = ApiKey(
        key_hash=hash_api_key(raw_key),
        owner_name=payload.owner_name,
        active=True,
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)

    return CreateApiKeyResponse(
        id=record.id,
        owner_name=record.owner_name,
        api_key=raw_key,
        active=record.active,
        created_at=record.created_at,
    )

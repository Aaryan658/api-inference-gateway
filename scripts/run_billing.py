"""Scheduled billing job.

Aggregates `usage_logs` created since the last billing run, grouped by
`api_key_id`, multiplies total tokens by PER_TOKEN_RATE, and writes one row per
key into `bills`.

Run it out-of-band -- cron, Railway scheduled job, or Render cron:

    python -m scripts.run_billing

It is intentionally NOT importable into the request path.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select

from app.config import get_settings
from app.database import SessionLocal, engine
from app.models import Bill, UsageLog

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_QUANTUM = Decimal("0.00000001")


async def run_billing() -> list[dict]:
    settings = get_settings()
    rate = Decimal(str(settings.per_token_rate))
    created: list[dict] = []

    async with SessionLocal() as session:
        last_period_end = (
            await session.execute(select(func.max(Bill.period_end)))
        ).scalar_one_or_none()
        if last_period_end is not None and last_period_end.tzinfo is None:
            # SQLite returns naive datetimes; Postgres returns tz-aware.
            last_period_end = last_period_end.replace(tzinfo=timezone.utc)
        period_start = last_period_end or _EPOCH
        period_end = datetime.now(timezone.utc)

        rows = (
            await session.execute(
                select(
                    UsageLog.api_key_id,
                    func.coalesce(func.sum(UsageLog.tokens_used), 0),
                )
                .where(UsageLog.timestamp > period_start)
                .where(UsageLog.timestamp <= period_end)
                .group_by(UsageLog.api_key_id)
            )
        ).all()

        for api_key_id, tokens in rows:
            amount = (Decimal(int(tokens)) * rate).quantize(_QUANTUM)
            session.add(
                Bill(
                    api_key_id=api_key_id,
                    amount=amount,
                    period_start=period_start,
                    period_end=period_end,
                )
            )
            created.append(
                {
                    "api_key_id": api_key_id,
                    "tokens": int(tokens),
                    "amount": str(amount),
                }
            )

        await session.commit()

    print(
        "billing run: window %s -> %s | %d bill(s) written"
        % (period_start.isoformat(), period_end.isoformat(), len(created))
    )
    for item in created:
        print(
            "  api_key_id=%s tokens=%s amount=%s"
            % (item["api_key_id"], item["tokens"], item["amount"])
        )
    return created


async def _main() -> None:
    try:
        await run_billing()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())

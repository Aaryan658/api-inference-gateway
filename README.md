# AI Model Inference API Gateway

A FastAPI gateway that authenticates callers with hashed API keys, enforces a
per-key sliding-window rate limit, proxies inference requests to Google Gemini,
logs usage asynchronously, and bills usage from a scheduled out-of-band job.

## Features

| Concern | Implementation |
| --- | --- |
| **Auth** | `Authorization: Bearer <key>`; keys stored as bcrypt hashes in `api_keys`. Plaintext returned once at creation, never stored/logged again. |
| **Rate limiting** | Sliding-window log per key, enforcing **two** caps at once: `RATE_LIMIT_PER_MIN` (default 15, last 60s) and `MAX_REQUESTS_PER_DAY` (default 1500, last 24h), matching Gemini's free tier of 15 RPM / 1,500 RPD. Redis sorted-set backend if `REDIS_URL` is set and reachable, otherwise in-process memory. `429` + `retryAfterSeconds` when either cap is exceeded. |
| **Inference** | `POST /v1/inference` -> `google-generativeai` SDK, model `gemini-2.5-flash`. Provider key from `LLM_PROVIDER_API_KEY`. Returns `requestId` and `tokensUsed`. |
| **Usage logging** | Written to `usage_logs` in a FastAPI `BackgroundTask` *after* the response is sent. |
| **Billing** | `scripts/run_billing.py` aggregates `usage_logs` since the last run, grouped by key, into `bills`. Cron / scheduled-job only. |

## Project layout

```
app/
  config.py          # env-only settings (pydantic-settings)
  database.py        # async engine + session
  models.py          # ApiKey, UsageLog, Bill
  security.py        # key generation, bcrypt hash/verify
  rate_limiter.py    # InMemory + Redis sliding-window backends
  dependencies.py    # auth / rate-limit / admin-auth dependencies
  exceptions.py      # domain errors -> HTTP responses
  providers/gemini.py# Gemini SDK adapter (runs in a threadpool)
  routers/
    admin.py         # POST /admin/api-keys
    inference.py     # POST /v1/inference, GET /v1/me
  main.py            # app factory, lifespan, exception handlers
alembic/             # migrations (async env)
scripts/run_billing.py
tests/               # auth, rate limiter, inference (mocked Gemini)
```

## Endpoints

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `POST` | `/admin/api-keys` | `X-Admin-Token: <ADMIN_API_KEY>` | Create a key; returns plaintext once. |
| `POST` | `/v1/inference` | `Authorization: Bearer <key>` | Run inference via Gemini. |
| `GET` | `/v1/me` | `Authorization: Bearer <key>` | Identify the calling key. |
| `GET` | `/health` | none | Liveness probe. |

### Error responses

| Condition | Status | Body |
| --- | --- | --- |
| Invalid / missing API key | `401` | `{"error": "invalid_api_key"}` |
| Invalid admin token | `401` | `{"error": "invalid_admin_token"}` |
| Rate limit exceeded (per-minute or per-day) | `429` | `{"error": "rate_limit_exceeded", "retryAfterSeconds": <int>}` |
| Provider timeout (30s) | `504` | `{"error": "provider_timeout"}` |
| Provider error | `502` | `{"error": "provider_error"}` |

## Local setup

Requires Python 3.11+ and a PostgreSQL database.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # then edit .env
alembic upgrade head              # create the schema
uvicorn app.main:app --reload
```

Interactive docs: http://localhost:8000/docs

### Create an API key

```bash
curl -X POST http://localhost:8000/admin/api-keys \
  -H "X-Admin-Token: $ADMIN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"owner_name": "acme-corp"}'
# -> {"id": 1, "owner_name": "acme-corp", "api_key": "sk_ig_...", "active": true, "created_at": "..."}
```

### Call the model

```bash
curl -X POST http://localhost:8000/v1/inference \
  -H "Authorization: Bearer sk_ig_..." \
  -H "Content-Type: application/json" \
  -d '{"prompt": "Explain sliding-window rate limiting in one sentence."}'
```

### Run billing manually

```bash
python -m scripts.run_billing
```

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The suite is fully offline: SQLite in-memory database, and the Gemini call is
monkeypatched (`app.routers.inference.run_gemini_inference`). In production the
same function performs the real SDK call. Coverage: auth middleware
(valid / invalid / missing / deactivated key), rate limiter (unit under/over
limit + end-to-end `429`), and the inference endpoint (success shape, async
usage-log write, `504` timeout, `502` provider error, auth required).

## Deployment

Both platforms run migrations on release and start Uvicorn bound to `$PORT`.
`DATABASE_URL` from either provider (a `postgres://` URL, sometimes with
`?sslmode=require`) is normalised to `postgresql+asyncpg://` at startup.

### Railway

1. `railway init` (or create a project in the dashboard) and push this repo.
2. Add the **PostgreSQL** plugin -> it injects `DATABASE_URL`.
3. Add a **Redis** plugin if you want shared rate-limit state -> sets `REDIS_URL`.
4. Set variables: `LLM_PROVIDER_API_KEY`, `ADMIN_API_KEY`, `RATE_LIMIT_PER_MIN`,
   `MAX_REQUESTS_PER_DAY`, `PER_TOKEN_RATE` (and optionally `GEMINI_MODEL`,
   `LLM_TIMEOUT_SECONDS`).
5. `railway.json` sets the start command
   (`alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT`).
   `Procfile` is honoured too if you prefer it.
6. **Scheduled billing:** add a second service from the same repo with
   *Settings -> Cron Schedule* `0 * * * *` and custom start command
   `python -m scripts.run_billing`.

### Render

1. Push the repo; Render reads `render.yaml` (Blueprint).
2. It provisions `inference-gateway-db` (Postgres), the web service, and the
   `inference-gateway-billing` cron job (`python -m scripts.run_billing`, hourly).
3. `ADMIN_API_KEY` is auto-generated; set `LLM_PROVIDER_API_KEY` manually
   (`sync: false`). Adjust `RATE_LIMIT_PER_MIN` / `MAX_REQUESTS_PER_DAY` /
   `PER_TOKEN_RATE` as needed.
4. For shared rate-limit state, add a Render **Key Value** (Redis) instance and
   set `REDIS_URL` on the web service.

## Notes & trade-offs

- **Key lookup:** the required `api_keys` schema stores only a bcrypt hash, which
  is unindexable. Auth iterates active keys and bcrypt-verifies; a per-process
  SHA-256 fingerprint cache (`app.dependencies._fingerprint_cache`) means only
  the first request for a given key pays the bcrypt cost. For very large key
  counts, add an indexed lookup column in a follow-up migration.
- **Rate limiter** enforces the per-minute and per-day caps together; a request
  is rejected as soon as either tier is full, and `retryAfterSeconds` refers to
  the tier that was hit (so a daily-cap rejection can report a large value).
- **In-memory rate limiter** is per-process only; run a single web instance or
  set `REDIS_URL` when scaling horizontally.
- **`google-generativeai`** is the SDK named in the spec. The call is synchronous
  and is run in a worker thread so it never blocks the event loop; the SDK's
  `request_options={"timeout": ...}` enforces the 30s deadline.
- **Secrets:** every credential comes from the environment. `.env` is git-ignored;
  `.env.example` lists the variables with placeholder values only.

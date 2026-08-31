# Portable container image. Works on Hugging Face Spaces (Docker SDK),
# Fly.io, Google Cloud Run, or any Docker host. Listens on $PORT (default
# 7860, which is what HF Spaces expects).
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=7860

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

EXPOSE 7860

# Apply migrations, then serve. DATABASE_URL / LLM_PROVIDER_API_KEY /
# ADMIN_API_KEY come from the host's secret store, never the image.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]

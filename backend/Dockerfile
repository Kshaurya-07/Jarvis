# Jarvis chat backend — Cloud Run image (Hybrid, 2026-12-10).
#
# The SAME FastAPI app that Vercel serves from api/index.py runs here as a
# persistent uvicorn server: same routes, same Google-sign-in auth
# (CLOUD_MODE=true), same Neon Postgres, same per-user encrypted BYOK
# Gemini keys. No code duplication — the build context is backend/ and
# WORKDIR /app makes `import app...` work exactly like api/index.py's
# sys.path setup does on Vercel.
#
# Build in GCP (no local Docker needed): see backend/cloudbuild.yaml and
# backend/deploy-cloudrun.sh. Region: asia-south1 (Mumbai, closest to
# Shaurya). The image never contains secrets — every credential comes
# from Cloud Run env vars at runtime.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Requirements first (better layer caching: code changes do not reinstall deps).
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Cloud Run injects $PORT (default 8080). The service runs with
# CLOUD_MODE=true and the generous chat budgets via env vars — see
# backend/deploy-cloudrun.sh. Health endpoint: GET /health.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"]

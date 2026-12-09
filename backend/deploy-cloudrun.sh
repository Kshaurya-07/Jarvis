#!/usr/bin/env bash
# Jarvis Hybrid — deploy the chat backend to Cloud Run (free tier).
#
# Run from Cloud Shell (or any machine with gcloud) AFTER the GCP
# project exists with billing enabled and the Cloud Run / Artifact
# Registry / Cloud Build APIs turned on. No local Docker needed:
# Cloud Build builds the image in GCP (backend/cloudbuild.yaml).
#
#   cd <repo root>
#   export PROJECT_ID=<your-gcp-project-id>   # or: gcloud config set project <id>
#   # put the secrets in your environment, or in a repo-root .env file
#   # (same file the local dev flow uses — never commit it):
#   bash backend/deploy-cloudrun.sh
#
# WHAT THIS DEPLOYS (Hybrid only — chat moves, everything else stays
# on Vercel): the SAME FastAPI app Vercel serves (same routes, same
# Google-sign-in auth, same Neon Postgres, same per-user encrypted
# BYOK Gemini keys), as a persistent uvicorn server. The frontend
# keeps calling Vercel for everything except chat, which it routes to
# the Cloud Run URL printed at the end.
#
# --allow-unauthenticated is SAFE here, and only here, because the app
# runs with CLOUD_MODE=true: every AI/data endpoint — including
# POST /api/chat and POST /api/chat/stream — requires a valid Google
# session JWT (Depends(require_user)) and returns 401 without one.
# The platform-level "public" flag just lets the request reach the app;
# the app itself still rejects unsigned callers. /health stays public
# (read-only status, no data). Verified 2026-12-10.
#
# FREE-TIER NOTES: --min-instances=0 (a warm instance costs money;
# cold starts are handled by keep-alive pings, a separate piece of
# work — NOT a load balancer, which does not prevent cold starts).
# --max-instances=3 caps runaway cost. --timeout=900 is the platform
# request ceiling; the app's own chat budget is 60s (below).
#
# ENV VARS (names only — values are NEVER printed or hardcoded here):
#   Required (script stops and names them if missing):
#     DATABASE_URL          Neon Postgres connection string (same DB as Vercel)
#     SESSION_SECRET        >= 32 chars; signs session JWTs, derives BYOK key
#   Optional (set them and they are passed through; unset = app default):
#     KEY_ENCRYPTION_KEY    dedicated Fernet key for BYOK keys (else derived
#                           from SESSION_SECRET — same value as on Vercel)
#     GEMINI_FALLBACK_MODEL fallback model in the chain (e.g. gemini-3.5-flash-lite)
#     GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET
#                           Google OAuth client (same "jarvis-web" client as Vercel)
#     GOOGLE_REDIRECT_URI   OAuth callback (auth itself stays on Vercel;
#                           set only if the Cloud Run host ever serves auth)
#     SEARCH_API_KEY        Tavily key for web search
#     UPSTASH_REDIS_REST_URL / UPSTASH_REDIS_REST_TOKEN
#                           SEPARATE free Upstash Redis DB for Jarvis — never
#                           reuse StorageVault's token. Unset = dormant,
#                           Postgres only (chat still works).
#     VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY / VAPID_SUBJECT
#                           Web Push keys (same as Vercel)
#     JARVIS_CRON_SECRET    secret for the scheduled due-check endpoint
#     FRONTEND_URL          default https://jarvis-kumar-shaurya.vercel.app
#   Fixed by this script (not secrets):
#     CLOUD_MODE=true
#     CHAT_TIME_BUDGET_SECONDS=60    (Vercel default is 9 — the 10s wall
#                                      does not exist on Cloud Run)
#     CHAT_PER_MODEL_TIMEOUT_SECONDS=7 (Vercel default is 3)
#   Set by this script AFTER the first deploy (step 2 below):
#     CLOUD_RUN_HOST        exact service hostname, e.g.
#                           jarvis-chat-abc123-uc.a.run.app — the app only
#                           accepts exactly this host, never all *.run.app
#
# HOW VALUES REACH THE SERVICE: from the caller's environment, or from
# a repo-root .env file loaded below (dotenv format; quote values that
# contain spaces). The script builds ONE --set-env-vars argument from
# those values and passes it to gcloud; it never echoes a value.
# Values must not contain a literal "~" (used as the list separator).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

REGION="${REGION:-asia-south1}"          # Mumbai — closest to Shaurya
SERVICE_NAME="${SERVICE_NAME:-jarvis-chat}"
ARTIFACT_REPO="${ARTIFACT_REPO:-jarvis-repo}"
TAG="${TAG:-latest}"

if ! command -v gcloud >/dev/null 2>&1; then
    echo "error: gcloud is not installed. Run this from Cloud Shell." >&2
    exit 1
fi

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}"
if [ -z "${PROJECT_ID:-}" ]; then
    echo "error: no GCP project. Set PROJECT_ID or run: gcloud config set project <id>" >&2
    exit 1
fi

# Secrets: caller's environment wins; a repo-root .env fills the rest.
# (set -a exports every key the file defines; the file itself is never
# printed and is gitignored — never commit it.)
if [ -f "$REPO_ROOT/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    . "$REPO_ROOT/.env"
    set +a
fi

# Required secrets — fail by NAME only; never print a value.
missing=()
for name in DATABASE_URL SESSION_SECRET; do
    if [ -z "${!name:-}" ]; then
        missing+=("$name")
    fi
done
if [ "${#missing[@]}" -gt 0 ]; then
    echo "error: missing required env var(s): ${missing[*]}" >&2
    echo "Set them in your environment or in $REPO_ROOT/.env (never commit that file)." >&2
    exit 1
fi

IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${ARTIFACT_REPO}/jarvis-chat:${TAG}"

# 1. Artifact Registry repo (create once; no-op when it already exists).
if ! gcloud artifacts repositories describe "$ARTIFACT_REPO" \
        --project="$PROJECT_ID" --location="$REGION" >/dev/null 2>&1; then
    gcloud artifacts repositories create "$ARTIFACT_REPO" \
        --project="$PROJECT_ID" --location="$REGION" \
        --repository-format=docker \
        --description="Jarvis chat backend images"
fi

# 2. Build the image in Cloud Build (no local Docker needed).
gcloud builds submit \
    --project="$PROJECT_ID" \
    --config backend/cloudbuild.yaml \
    --substitutions "_REGION=${REGION},_REPO=${ARTIFACT_REPO},_TAG=${TAG}" \
    .

# 3. Deploy. Env vars are passed by NAME from the caller's environment
# (or .env); unset optional vars are simply omitted. The "~" separator
# (gcloud's ^~^ syntax) keeps values containing commas intact.
env_args=()
add_env() { # add_env NAME [DEFAULT]
    local name="$1" default="${2:-}"
    local value="${!name:-$default}"
    if [ -n "$value" ]; then
        env_args+=("$name=$value")
    fi
}
add_env DATABASE_URL
add_env SESSION_SECRET
add_env KEY_ENCRYPTION_KEY
add_env GEMINI_FALLBACK_MODEL
add_env GOOGLE_CLIENT_ID
add_env GOOGLE_CLIENT_SECRET
add_env GOOGLE_REDIRECT_URI
add_env SEARCH_API_KEY
add_env UPSTASH_REDIS_REST_URL
add_env UPSTASH_REDIS_REST_TOKEN
add_env VAPID_PUBLIC_KEY
add_env VAPID_PRIVATE_KEY
add_env VAPID_SUBJECT
add_env JARVIS_CRON_SECRET
add_env FRONTEND_URL "https://jarvis-kumar-shaurya.vercel.app"
# Fixed (not secrets): cloud mode + generous chat budgets.
env_args+=("CLOUD_MODE=true")
env_args+=("CHAT_TIME_BUDGET_SECONDS=60")
env_args+=("CHAT_PER_MODEL_TIMEOUT_SECONDS=7")

env_joined="$(IFS='~'; echo "${env_args[*]}")"
gcloud run deploy "$SERVICE_NAME" \
    --project="$PROJECT_ID" \
    --image="$IMAGE" \
    --region="$REGION" \
    --platform=managed \
    --allow-unauthenticated \
    --timeout=900 \
    --memory=1Gi \
    --cpu=1 \
    --max-instances=3 \
    --min-instances=0 \
    --set-env-vars="^~^${env_joined}"

# 4. The service URL (and therefore its exact host) only exists after
# the first deploy. Set CLOUD_RUN_HOST to exactly that host so the
# app's host check accepts it — and no other *.run.app host.
SERVICE_URL="$(gcloud run services describe "$SERVICE_NAME" \
    --project="$PROJECT_ID" --region="$REGION" \
    --format='value(status.url)')"
SERVICE_HOST="${SERVICE_URL#https://}"
gcloud run services update "$SERVICE_NAME" \
    --project="$PROJECT_ID" \
    --region="$REGION" \
    --update-env-vars "CLOUD_RUN_HOST=${SERVICE_HOST}"

echo
echo "Jarvis chat backend is live on Cloud Run:"
echo "  ${SERVICE_URL}"
echo "  host: ${SERVICE_HOST} (set as CLOUD_RUN_HOST)"
echo "Next: point the frontend's chat calls at ${SERVICE_URL} (separate piece of work),"
echo "and confirm GET ${SERVICE_URL}/health returns 200."

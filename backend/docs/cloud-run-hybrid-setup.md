# Jarvis Hybrid — Cloud Run setup checklist (for Shaurya)

**What this is:** only the chat endpoints (`POST /api/chat`, `POST /api/chat/stream`) move to a Cloud Run service. Everything else stays on Vercel at https://jarvis-kumar-shaurya.vercel.app/. Cloud Run has no 10-second timeout, so the multi-model chain gets generous timeouts (7s per model, 60s overall) instead of squeezing into Vercel's 10s wall.

**Do these yourself, in order.** Muse cannot do them — there is no GCP project, no billing, and no `gcloud`/Docker on this machine, and your Google credentials are never used by Muse.

## Checklist

- [ ] **1. Create a GCP project** — https://console.cloud.google.com/projectcreate — suggested name: `jarvis-chat`. Note the Project ID (it is not the same as the name).
- [ ] **2. Enable billing on that project** — https://console.cloud.google.com/billing — a card must be on file even for the free tier. Usage stays inside the free tier: 2M requests/month, 180,000 vCPU-seconds/month, 360,000 GiB-seconds/month free. Nothing here costs money at Jarvis's traffic.
- [ ] **3. Enable these three APIs** (open each link, pick the `jarvis-chat` project, click Enable):
  - Cloud Run API — https://console.cloud.google.com/apis/library/run.googleapis.com
  - Artifact Registry API — https://console.cloud.google.com/apis/library/artifactregistry.googleapis.com
  - Cloud Build API — https://console.cloud.google.com/apis/library/cloudbuild.googleapis.com
- [ ] **4. Create an Artifact Registry Docker repo in `asia-south1`** — the deploy script does this for you if the repo is missing. Manual fallback (Cloud Shell):
  `gcloud artifacts repositories create jarvis-chat --repository-format=docker --location=asia-south1 --description="Jarvis chat backend"`
- [ ] **5. Deploy from Cloud Shell** — https://shell.cloud.google.com — clone the repo, then run:
  `bash backend/deploy-cloudrun.sh`
  (Check the script is in the repo first — it is part of the Hybrid work, along with the `Dockerfile`. If it is not there yet, tell Muse and wait; do not improvise the deploy.)
  Fallback if the script is missing — build and deploy by hand (replace `PROJECT_ID`):
  `gcloud builds submit --tag asia-south1-docker.pkg.dev/PROJECT_ID/jarvis-chat/jarvis-chat`
  `gcloud run deploy jarvis-chat --image asia-south1-docker.pkg.dev/PROJECT_ID/jarvis-chat/jarvis-chat --region asia-south1 --allow-unauthenticated --port 8000`
  The script (or the commands above) needs these env vars set on the Cloud Run service — **names only, never paste values into chat**: `DATABASE_URL`, `SESSION_SECRET`, `KEY_ENCRYPTION_KEY`, `GEMINI_FALLBACK_MODEL`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`, `SEARCH_API_KEY`, VAPID keys, `JARVIS_CRON_SECRET`, `CLOUD_MODE=true`, `CHAT_TIME_BUDGET_SECONDS=60`, `CHAT_PER_MODEL_TIMEOUT_SECONDS=7`, `CLOUD_RUN_HOST`, `FRONTEND_URL`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`. Copy the values from the Vercel project settings (same values, same names).
- [ ] **6. Create a SEPARATE free Upstash Redis DB for Jarvis** — https://console.upstash.com — free tier, region closest to `asia-south1`. Never reuse StorageVault's Redis token. Set `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` on the Cloud Run service (step 5) and optionally on Vercel too.
- [ ] **7. Point the Companion at Cloud Run** — in the Companion, Settings → Cloud backend address (or `config.js` → `chatApiBaseUrl`), set it to the Cloud Run service URL from the deploy output (looks like `https://jarvis-chat-xxxx.a.run.app`). Leave it empty to fall back to Vercel.
- [ ] **8. Enable the keep-alive hook** — tell Muse the Cloud Run URL. Muse sets `JARVIS_CLOUDRUN_URL` and enables the `jarvis-cloudrun-keepalive` hook (already created, currently disabled). Then retry **"hello"** in the Companion.

## Why no load balancer, and how cold starts are handled

- **No load balancer.** A Google Cloud Load Balancer does NOT prevent Cloud Run cold starts — it only distributes traffic across instances — and it costs ~$18/month minimum. It buys nothing here, so it is deliberately not used.
- **Keep-alive pings instead (free).** Cloud Run scales to zero only after ~15 minutes idle, so a ping every 5 minutes keeps one instance warm — the same trick as StorageVault's Render keep-alive and the existing Jarvis Vercel keep-alive hook. The `jarvis-cloudrun-keepalive` hook pings the Cloud Run `/api/health` every 5 minutes, stays silent when healthy, and wakes only if the service is unreachable.
- **No `min-instances: 1`.** Keeping one instance always on is the paid alternative to keep-alive pings. It is deliberately NOT used — the free pings do the same job.

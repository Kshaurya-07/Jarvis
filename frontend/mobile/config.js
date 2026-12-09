/* Jarvis Companion configuration.
 *
 * apiBaseUrl: where the cloud backend lives.
 *   "" (default) = same origin as this page. On Vercel the frontend and the
 *   backend are the SAME project, so same-origin /api calls just work and
 *   there is nothing to configure.
 *   Set a full URL here (or in Settings > Cloud backend address) ONLY if
 *   the backend is deployed somewhere else — never hardcode a backend URL
 *   that does not exist yet.
 *
 * chatApiBaseUrl: where the CHAT service lives (Hybrid — Cloud Run).
 *   "" (default) = same origin as this page, i.e. chat goes to the Vercel
 *   backend exactly as today. ONLY the two chat calls (POST /api/chat and
 *   POST /api/chat/stream) use this base; every other /api call keeps
 *   using apiBaseUrl above.
 *   Set the Cloud Run service URL here (or in Settings > Chat service
 *   URL) ONLY once that service actually exists — never hardcode a URL
 *   that does not exist yet. While it is "", chat behaviour is unchanged.
 *   If a chat call to the Cloud Run URL fails, the Companion falls back
 *   once to same-origin /api/chat on Vercel.
 */
window.JARVIS_CONFIG = {
  apiBaseUrl: "",
  chatApiBaseUrl: "",
};

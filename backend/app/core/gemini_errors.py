"""Friendly Gemini error translation, model chain, and time budget for chat calls.

Google's raw Gemini errors are JSON dicts (e.g. ``{'error': {'code': 503,
'message': 'This model is currently experiencing high demand...',
'status': 'UNAVAILABLE'}}``). Those must never reach the chat UI — a user
who just said "hello" should not have to read an API error dump. This
module translates them into short, human messages (English, same voice as
the rest of the Companion), and bounds how long one model call may run so
a chat request fits inside Vercel Hobby's 10s serverless function timeout
(a request that runs past it comes back to the user as a raw HTTP 504).

Model chain (2026-12-10): instead of one primary model + one retry +
one fallback, a chat call walks an ordered chain of every currently
available Gemini text model, fastest/lightest first, until one replies.
A model that is gone (404), overloaded (503), slow (timeout) or
rate-limited (429) is skipped for the next model in the chain. A bad
key (401/403) stops the chain at once — no model can fix a bad key.

Rules:
- Each model attempt is capped at ``GEMINI_CALL_TIMEOUT_SECONDS`` (~3s),
  so 2-3 models fit inside one request's ~9s budget.
- The overall budget is ``CHAT_TIME_BUDGET_SECONDS`` (~9s from request
  entry), just under Vercel Hobby's 10s function kill. There is NO way
  to remove that wall in code — a request that runs past 10s dies with
  a Vercel timeout no matter what the code does. Only moving off
  Vercel (Cloud Run — the hybrid chat service) removes it. The 9s
  budget exists so the user gets the friendly timeout message instead
  of a raw HTTP 504. Both values are env-driven (settings
  CHAT_TIME_BUDGET_SECONDS / CHAT_PER_MODEL_TIMEOUT_SECONDS): Vercel
  keeps the 9s/3s defaults, Cloud Run sets 60s/7s.
- Full technical detail stays in server logs only; the UI gets the short
  message plus a short error code (``gemini_overloaded`` etc.).
"""

import asyncio
import time
from typing import Optional, Tuple

import httpx

from app.core.config import settings
from app.core.logger import app_logger

# Vercel Hobby kills serverless functions at 10s. Keep one chat request
# just inside that: at most ~9s of Gemini work, so the response,
# history save, and serialization still fit before the gateway times out.
# This is a code budget, NOT the removal of the limit — nothing in code
# can make a Vercel function live past 10s. Only moving off Vercel
# (Cloud Run) removes the wall.
#
# These two constants are the DOCUMENTED VERCEL DEFAULTS only. The
# effective values are read LIVE from settings on every call (see
# chat_time_budget_seconds() / gemini_call_timeout_seconds() below):
# Vercel leaves the env vars unset and gets 9.0/3.0; Cloud Run sets
# CHAT_TIME_BUDGET_SECONDS=60 / CHAT_PER_MODEL_TIMEOUT_SECONDS=7.
# Never read the constants directly in call code — read settings.
CHAT_TIME_BUDGET_SECONDS = 9.0
# One Gemini model attempt may take at most this long before the
# client-side ``asyncio.wait_for`` in ``_call_generate`` aborts it and
# the chain moves to the next model. Short on purpose (~3s): with a 9s
# overall budget, 2-3 models can be tried inside one request. A slow
# model fails fast with the next model tried instead of hanging until
# Vercel kills the function and the user sees a raw HTTP 504. This is a
# client-side cap only — it is never sent to Google.
GEMINI_CALL_TIMEOUT_SECONDS = 3.0


def chat_time_budget_seconds() -> float:
    """Effective overall chat budget (seconds), live from settings."""
    return float(settings.CHAT_TIME_BUDGET_SECONDS)


def gemini_call_timeout_seconds() -> float:
    """Effective per-model attempt cap (seconds), live from settings."""
    return float(settings.CHAT_PER_MODEL_TIMEOUT_SECONDS)
# Deadline the Google GenAI SDK declares to the API
# (google-genai HttpOptions.timeout, in milliseconds). Google's
# generateContent endpoint rejects a declared deadline under 10s
# (400 INVALID_ARGUMENT: "Manually set deadline 7s is too short.
# Minimum allowed deadline is 10s."), so this must stay >= 10s. It is
# only a safety net: the real per-call cap is GEMINI_CALL_TIMEOUT_SECONDS
# above, enforced client-side by wait_for, so a slow call still fails
# fast at ~3s and the request stays inside Vercel's 10s function limit.
GEMINI_HTTP_TIMEOUT_SECONDS = 30.0

# Ordered model chain, fastest/lightest first. Source: Google's official
# Gemini models page (ai.google.dev/gemini-api/docs/models), read
# 2026-12-10. Only text-capable, currently-served models.
# EXCLUDED, with reasons:
# - gemini-2.x (2.0, 2.5, ...): RETIRED — Google removed them; they 404
#   for this key. Never include a retired model.
# - gemini-4-argon: DEPRECATED — Google shuts it down 2026-12-15 and
#   routes it to gemini-4-carbon; do not call it directly.
# - Live / TTS / image / transcribe models (gemini-*-live, *-tts,
#   *-image, *-transcribe, nano-banana, omni, genie): not text chat.
# A model that 404s at runtime is skipped for the next one in the chain
# (see is_chain_continuing_error), so the chain self-heals when Google
# retires a model — the list going stale costs one fast 404, not a
# broken chat.
MODEL_CHAIN = (
    "gemini-3.5-flash-lite",  # fastest; Google's fastest, most cost-effective 3.5 model
    "gemini-4-hydrogen",  # fast, lower-cost Gemini 4
    "gemini-4-neon",  # frontier-level intelligence, fast task completion
    "gemini-3.8-flash",  # most intelligent Flash; the configured primary
    "gemini-3.6-flash",  # stable Flash
    "gemini-3-flash-preview",  # preview Flash
    "gemini-3.1-flash-lite",  # still served (Stable); older generation, late in chain
    "gemini-4-carbon",  # strongest reasoning model; slowest, last resort
    "gemini-3.1-pro-preview",  # Pro preview; slowest, last resort
)


def build_model_chain(primary: str = "", fallback: str = "") -> list:
    """Ordered, deduped model chain for one chat request.

    The curated ``MODEL_CHAIN`` (fastest first) is the base. The
    configured primary and fallback are never ignored:
    - a primary that is NOT in the curated list goes FIRST (the owner
      explicitly chose it); one that IS in the list stays in its
      speed-ordered position.
    - a fallback that is NOT in the curated list is appended (a known-good
      model the owner configured, as a last resort); one that IS in the
      list stays in its speed-ordered position.
    In the live deployment the primary (gemini-3.8-flash) and the
    fallback (gemini-3.5-flash-lite, GEMINI_FALLBACK_MODEL) are both in
    the curated list, so the chain is exactly ``MODEL_CHAIN``.
    """
    chain: list = []
    primary = (primary or "").strip()
    fallback = (fallback or "").strip()
    if primary and primary not in MODEL_CHAIN:
        chain.append(primary)
    for candidate in MODEL_CHAIN:
        if candidate not in chain:
            chain.append(candidate)
    if fallback and fallback not in chain:
        chain.append(fallback)
    return chain

# Friendly messages — exact user-facing wording, in English. The 503 one
# is the wording the user asked for.
OVERLOADED_MESSAGE = "Gemini is busy, please try again in a few minutes"
MODEL_UNAVAILABLE_MESSAGE = "This Gemini model is not available — please tell the owner."
INVALID_KEY_MESSAGE = "Your Gemini key looks invalid or expired — please check it in Settings."
RATE_LIMITED_MESSAGE = "Too many requests — please wait a bit and try again."
TIMEOUT_MESSAGE = "That took too long — please try again."
GENERIC_MESSAGE = "Something went wrong talking to Gemini — please try again."


def classify_gemini_error(exc: BaseException) -> Tuple[str, str]:
    """Map a Gemini/SDK exception to (short_code, friendly_message).

    Uses the SDK's numeric ``code`` when present (``google.genai.errors``
    sets it), and falls back to matching the error text. Never returns raw
    API JSON — the friendly message is all the UI ever shows.
    """
    code = getattr(exc, "code", None)
    status = str(getattr(exc, "status", "") or "")
    text = " ".join(part for part in (str(code or ""), status, str(exc)) if part).lower()

    if (
        isinstance(exc, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException))
        or "timeout" in text
        or "timed out" in text
    ):
        return ("gemini_timeout", TIMEOUT_MESSAGE)
    if (
        code == 503
        or "503" in text
        or "unavailable" in text
        or "overloaded" in text
        or "high demand" in text
    ):
        return ("gemini_overloaded", OVERLOADED_MESSAGE)
    if (
        code == 429
        or "429" in text
        or "resource_exhausted" in text
        or "quota" in text
        or "rate limit" in text
    ):
        return ("gemini_rate_limited", RATE_LIMITED_MESSAGE)
    if (
        code in (401, 403)
        or "401" in text
        or "403" in text
        or "api_key_invalid" in text
        or "api key not valid" in text
        or "permission_denied" in text
        or "unauthenticated" in text
    ):
        return ("gemini_invalid_key", INVALID_KEY_MESSAGE)
    if (
        code == 404
        or "404" in text
        or "not_found" in text
        or "no longer available" in text
    ):
        return ("gemini_model_unavailable", MODEL_UNAVAILABLE_MESSAGE)
    return ("gemini_error", GENERIC_MESSAGE)


def is_chain_continuing_error(exc: BaseException) -> bool:
    """Should a failed model attempt move to the NEXT model in the chain?

    Yes for errors where another model may succeed: the model is gone
    (404 / not found — Google retired it), overloaded (503), slow
    (timeout), or rate-limited (429 — may be per-model quota). No for a
    bad key (401/403 — no model can fix it, so stop at once and show the
    key message) and for unknown errors (burning the budget on them only
    delays the friendly message).
    """
    return classify_gemini_error(exc)[0] in (
        "gemini_model_unavailable",
        "gemini_overloaded",
        "gemini_timeout",
        "gemini_rate_limited",
    )


async def _call_generate(client, model, contents, config, deadline: Optional[float]):
    """One model call, capped at ``min(3s, remaining budget)``.

    The SDK client's timeout is fixed at construction, so an attempt
    that starts with 2s of budget left could otherwise run for 3s and
    overrun the 9s chat budget (and Vercel's 10s function timeout).
    Running the blocking SDK call in a thread with ``wait_for`` enforces
    the cap.
    """
    remaining = (deadline - time.monotonic()) if deadline is not None else gemini_call_timeout_seconds()
    timeout = max(0.5, min(gemini_call_timeout_seconds(), remaining))
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                client.models.generate_content,
                model=model, contents=contents, config=config,
            ),
            timeout=timeout,
        )
    except (asyncio.TimeoutError, TimeoutError):
        raise TimeoutError("Gemini call exceeded its per-call time budget") from None


async def generate_content_with_retry(
    client,
    *,
    model: str,
    contents,
    config,
    fallback_model: str = "",
    deadline: Optional[float] = None,
):
    """One ``generate_content`` call, walking the model chain until one replies.

    - Tries each model in :func:`build_model_chain` order (fastest first):
      the configured primary and fallback are always in the chain, so
      this signature is unchanged for callers — the chain replaces the
      old "primary, retry once, fallback once" sequence.
    - A model that fails with a chain-continuing error (404 gone, 503
      overloaded, timeout, 429 rate-limited) is skipped immediately for
      the next model — no delay, so 2-3 models fit inside one request's
      ~9s budget. A bad key (401/403) or an unknown error raises at once.
    - Raises the last exception when every model fails; callers translate
      it with :func:`classify_gemini_error`. Raises ``TimeoutError``
      without calling the model at all when the budget is already spent,
      so a multi-turn chat stops instead of starting a call Vercel would
      kill.
    """
    if deadline is None:
        deadline = time.monotonic() + chat_time_budget_seconds()
    chain = build_model_chain(model, fallback_model)

    last_exc: Optional[BaseException] = None
    for candidate in chain:
        if time.monotonic() > deadline - 1.0:
            raise TimeoutError("Gemini call exceeded the chat time budget")
        try:
            return await _call_generate(client, candidate, contents, config, deadline)
        except Exception as exc:  # noqa: BLE001 — classified by the caller
            last_exc = exc
            if not is_chain_continuing_error(exc):
                raise
            app_logger.warning(
                "Gemini model %s failed (%s); trying the next model in the chain.",
                candidate,
                classify_gemini_error(exc)[0],
            )

    assert last_exc is not None  # a loop iteration always ran or raised
    raise last_exc

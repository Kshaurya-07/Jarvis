"""Optional Upstash Redis cache for the chat hot path (2026-12-09).

Why: on Vercel the chat fast path pays a fresh Neon Postgres connection
(TLS + auth, plus a possible Neon compute wake) for every store read —
key lookup and usage check — before the model is even called. Redis
(Upstash REST, same pattern as StorageVault) answers in one HTTPS call
from the function's region, so a warm cache removes both Neon connections
from the pre-call path entirely.

What is cached (and what is NOT):
- The encrypted BYOK key blob ONLY (``jarvis:key:<user_ns>``): the value
  is the Fernet ciphertext already stored in Postgres, base64-encoded. A
  raw Gemini key NEVER goes in Redis, is never logged, and is never in a
  URL. Invalidated when the key is saved/deleted.
- Per-user usage counters (``jarvis:usage:<ns>:<kind>:hour|day``): plain
  integers, the same fat-finger guard as Postgres. Seeded from Postgres
  on first miss; Postgres stays the durable record.

Rules (same as StorageVault's redis.ts):
- Dormant unless BOTH ``UPSTASH_REDIS_REST_URL`` and
  ``UPSTASH_REDIS_REST_TOKEN`` are set — a separate database/token for
  Jarvis, never another project's token. Unconfigured = Postgres only.
- Fail-open: any Redis error (or a slow Redis — calls are capped at
  0.8s) falls back to Postgres. A Redis outage never breaks chat.
- Per-user isolation: every key is namespaced by the user's namespace;
  one user can never read another user's cached key or counters.
- No secrets in code or logs: the token comes only from the environment,
  and values logged are key names, never values.
"""
from __future__ import annotations

import base64
from typing import Optional
from urllib.parse import quote

import httpx

from app.core.config import settings
from app.core.logger import app_logger

# One HTTPS call must never stall chat: Upstash REST from bom1 to
# Singapore is tens of ms; anything slower is treated as "no Redis".
REDIS_TIMEOUT_SECONDS = 0.5

_client: Optional[httpx.Client] = None
_warned_once = False
# After a Redis failure, skip Redis entirely for a minute instead of
# paying a timeout on every chat while it is down.
_unhealthy_until: float = 0.0
_UNHEALTHY_COOLDOWN_SECONDS = 60.0


def is_configured() -> bool:
    """True only when both Upstash env vars are set."""
    return bool(
        (settings.UPSTASH_REDIS_REST_URL or "").strip()
        and (settings.UPSTASH_REDIS_REST_TOKEN or "").strip()
    )


def _http_client() -> httpx.Client:
    """Shared sync client (connection reuse inside a warm instance)."""
    global _client
    if _client is None:
        _client = httpx.Client(
            base_url=(settings.UPSTASH_REDIS_REST_URL or "").rstrip("/"),
            headers={"Authorization": f"Bearer {settings.UPSTASH_REDIS_REST_TOKEN}"},
            timeout=REDIS_TIMEOUT_SECONDS,
        )
    return _client


def _warn_once(msg: str) -> None:
    global _warned_once
    if not _warned_once:
        _warned_once = True
        app_logger.warning("[redis] %s (falling back to Postgres)", msg)


def _request(*parts: str) -> Optional[object]:
    """One Upstash REST call (path form: /get/<key>, /set/<k>/<v>/EX/<n>,
    /incr/<key>, /expire/<key>/<n>, /del/<key>, /mget/<k1>/<k2>).
    Returns the ``result`` field, or None when unconfigured / on any
    error (fail-open). After a failure Redis is skipped for 60s so a
    down Redis cannot add a timeout to every chat."""
    import time

    global _unhealthy_until
    if not is_configured():
        return None
    if time.monotonic() < _unhealthy_until:
        return None
    path = "/" + "/".join(quote(str(p), safe="") for p in parts)
    try:
        resp = _http_client().get(path)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict):
            return data.get("result")
        return None
    except Exception as exc:  # noqa: BLE001 — fail-open by design
        _unhealthy_until = time.monotonic() + _UNHEALTHY_COOLDOWN_SECONDS
        _warn_once(f"request failed: {exc}")
        return None


def cache_mget(keys: list) -> Optional[list]:
    """Read several keys in one call; None when unconfigured / on error."""
    result = _request("mget", *keys)
    if isinstance(result, list):
        return result
    return None


def cache_get(key: str) -> Optional[str]:
    """Read a cached string, or None when absent / unconfigured / on error."""
    result = _request("get", key)
    if result is None:
        return None
    return str(result)


def cache_set(key: str, value: str, ttl_seconds: Optional[int] = None) -> bool:
    """Store a string (optional TTL). Best-effort — never raises."""
    parts = ["set", key, value]
    if ttl_seconds is not None:
        parts += ["EX", str(int(ttl_seconds))]
    return _request(*parts) is not None


def cache_delete(key: str) -> bool:
    """Delete a key. Best-effort — never raises."""
    return _request("del", key) is not None


def cache_incr(key: str) -> Optional[int]:
    """Atomically increment a counter; returns the new value or None."""
    result = _request("incr", key)
    if result is None:
        return None
    try:
        return int(result)
    except (TypeError, ValueError):
        return None


def cache_expire(key: str, ttl_seconds: int) -> bool:
    """Set a TTL on a key. Best-effort — never raises."""
    return _request("expire", key, str(int(ttl_seconds))) is not None


# -- Chat hot-path keys (all namespaced per user) -------------------------

def key_blob_cache_key(namespace: str) -> str:
    return f"jarvis:key:{namespace}"


def usage_counter_cache_key(namespace: str, kind: str, window: str) -> str:
    """window is 'hour' or 'day'."""
    return f"jarvis:usage:{namespace}:{kind}:{window}"


# -- Encrypted key blob (Fernet ciphertext, base64) -----------------------

def get_key_blob(namespace: str) -> Optional[bytes]:
    """Cached encrypted BYOK blob, or None on miss/error. Never a raw key."""
    raw = cache_get(key_blob_cache_key(namespace))
    if not raw:
        return None
    try:
        return base64.b64decode(raw.encode("ascii"))
    except Exception:  # noqa: BLE001 — corrupt cache entry: treat as miss
        return None


def set_key_blob(namespace: str, encrypted: bytes) -> None:
    """Cache the encrypted blob (no TTL; invalidated on save/delete)."""
    cache_set(
        key_blob_cache_key(namespace),
        base64.b64encode(encrypted).decode("ascii"),
    )


def delete_key_blob(namespace: str) -> None:
    cache_delete(key_blob_cache_key(namespace))


# -- Usage counters (fat-finger guard) ------------------------------------
# Counters are plain integers. On first miss they are seeded from the
# Postgres counts (see usage_limiter); Postgres stays the durable record
# and is still written on every successful call.

def get_usage_counts(namespace: str, kind: str) -> tuple[Optional[int], Optional[int]]:
    """(hour count, day count) from Redis in ONE call, or (None, None)."""
    values = cache_mget([
        usage_counter_cache_key(namespace, kind, "hour"),
        usage_counter_cache_key(namespace, kind, "day"),
    ])
    if not values or len(values) != 2 or values[0] is None or values[1] is None:
        return (None, None)
    try:
        return (int(values[0]), int(values[1]))
    except (TypeError, ValueError):
        return (None, None)


def record_usage_counters(namespace: str, kind: str) -> None:
    """INCR both counters; a counter created by this INCR (value 1) gets
    its window TTL so it expires on its own. Best-effort — never raises."""
    hour_key = usage_counter_cache_key(namespace, kind, "hour")
    day_key = usage_counter_cache_key(namespace, kind, "day")
    hour_val = cache_incr(hour_key)
    if hour_val == 1:
        cache_expire(hour_key, 3600)
    day_val = cache_incr(day_key)
    if day_val == 1:
        cache_expire(day_key, 86400)


def seed_usage_counters(namespace: str, kind: str, hour_count: int, day_count: int) -> None:
    """Seed both counters from the Postgres counts (first miss only)."""
    cache_set(usage_counter_cache_key(namespace, kind, "hour"), str(int(hour_count)), 3600)
    cache_set(usage_counter_cache_key(namespace, kind, "day"), str(int(day_count)), 86400)

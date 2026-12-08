"""Per-user Google OAuth tokens for the Connectors section (Gmail/Calendar).

Design (mirrors BYOK, ``app.core.byok``):
* One Fernet-encrypted blob per user — the whole token payload
  (access token, refresh token, client secret, scopes, account email,
  connected time) — stored through the active :class:`UserStore`:
  Postgres ``BYTEA`` in production, a ``0600`` file per user locally.
  The encryption key is the same single derivation as BYOK
  (``KEY_ENCRYPTION_KEY`` when set, else PBKDF2 from ``SESSION_SECRET``);
  rotating it invalidates stored tokens and users simply reconnect.
* Tokens are **never logged, never returned to the frontend** (status
  reports only account email + scopes + connected time from the public
  meta row), and never leave the server except inside HTTPS calls to
  Google's APIs for that user.
* Per-user isolation is structural: every store call is scoped
  ``WHERE user_ns = ...`` by the caller's own namespace, exactly like
  notes/memories/reminders/BYOK keys. A user can only ever load their
  own tokens.
* Disconnect (not data wipe) removes tokens: the Companion's "Delete all
  my data" keeps connections, like it keeps the Gemini key — removing a
  connection is an explicit, separate, revoking action.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from app.core.byok import fernet
from app.core.logger import app_logger
from app.core.store import get_user_store, uses_postgres
from app.core.user_context import UserIdentity, resolve_user


def storage_backend_name() -> str:
    """Human-readable description of where tokens live (no secrets)."""
    if uses_postgres():
        return "Postgres (Neon) — encrypted per user"
    return "Local file (0600) — encrypted per user"


def save_google_tokens(user: Optional[UserIdentity], payload: Dict[str, Any]) -> Dict[str, Any]:
    """Encrypt and store a user's Google OAuth token payload.

    ``payload`` is the token-exchange result: access_token, refresh_token,
    token_uri, client_id, client_secret, scopes, account_email,
    connected_at, expires_in. Returns only the public status (never the
    tokens themselves).
    """
    u = resolve_user(user)
    account_email = payload.get("account_email")
    scopes = list(payload.get("scopes") or [])
    serialized = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    encrypted = fernet().encrypt(serialized)
    get_user_store().save_google_tokens(u, encrypted, account_email, scopes)
    app_logger.info("Stored encrypted Google OAuth tokens for user namespace %s.", u.namespace)
    return {
        "connected": True,
        "account_email": account_email,
        "scopes": scopes,
        "connected_at": payload.get("connected_at"),
    }


def load_google_tokens(user: Optional[UserIdentity] = None) -> Optional[Dict[str, Any]]:
    """Decrypt and return a user's Google OAuth token payload, or None.

    Returns None when nothing is stored or the stored blob cannot be
    decrypted (e.g. the encryption key was rotated — the user reconnects).
    """
    u = resolve_user(user)
    encrypted = get_user_store().load_google_tokens(u)
    if not encrypted:
        return None
    try:
        data = json.loads(fernet().decrypt(encrypted).decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        app_logger.warning(
            "Stored Google OAuth tokens for user namespace %s could not be decrypted.",
            u.namespace,
        )
        return None


def google_tokens_status(user: Optional[UserIdentity] = None) -> Dict[str, Any]:
    """Public connection status: connected + account email + scopes.

    Derived from the meta row alone: one store round trip, no decrypt.
    A meta row only exists when tokens were saved (save writes both,
    delete removes both), so its presence is the connected signal.
    """
    u = resolve_user(user)
    meta = get_user_store().google_tokens_meta(u)
    if meta is None:
        return {"connected": False, "account_email": None, "scopes": [],
                "connected_at": None, "storage_backend": storage_backend_name()}
    return {
        "connected": True,
        "account_email": meta.get("account_email"),
        "scopes": meta.get("scopes") or [],
        "connected_at": meta.get("connected_at"),
        "storage_backend": storage_backend_name(),
    }


def delete_google_tokens(user: Optional[UserIdentity] = None) -> bool:
    """Delete a user's stored Google OAuth tokens (both blob and meta)."""
    u = resolve_user(user)
    removed = get_user_store().delete_google_tokens(u)
    if removed:
        app_logger.info("Deleted Google OAuth tokens for user namespace %s.", u.namespace)
    return removed

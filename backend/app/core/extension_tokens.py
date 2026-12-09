"""Browser-extension tokens (Piece 20, backend half).

Why a separate token: the extension popup runs on a
``chrome-extension://`` origin. The session cookie is SameSite=Lax, so
it is never sent on a cross-site fetch from the extension, and cookie
auth from the extension is impossible. The extension therefore
authenticates with its own Bearer token (``exttok_...``), accepted only
by the extension endpoints via ``require_extension_user`` — never by
any other endpoint, and never interchangeable with a Google session
JWT, a device secret, a cron token, or a Tailscale token.

Design (mirrors the device secrets in ``app.core.devices``):
* A token is ``"exttok_" + secrets.token_urlsafe(32)``, shown to the
  user exactly once at issue time; only its HMAC-SHA256 hash (keyed by
  SESSION_SECRET) is stored, exactly like a password hash — the token
  itself is never persisted, logged, or returned again.
* Storage is the per-user settings key ``extension_tokens``: a list of
  ``{id, name, token_hash, hint, created_at, last_used_at}``. Cap: 5
  tokens per user — issuing a 6th is a clear error.
* Verification enumerates namespaces holding extension tokens (store
  method ``list_extension_token_namespaces``, mirroring the Piece 18
  push-subscription enumeration), compares hashes in constant time,
  and on success stamps ``last_used_at``. A verified token resolves to
  a ``NamespaceIdentity`` (the Google ``sub`` cannot be recovered from
  the namespace hash) — the same identity the Piece 18/19 sweeps use.
  Failures log one generic warning only — never the token, the
  namespace, or any user data.
"""
from __future__ import annotations

import datetime
import hashlib
import hmac
import logging
import secrets
import uuid
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.core.user_context import NamespaceIdentity

logger = logging.getLogger("jarvis.extension_tokens")

EXTENSION_TOKEN_PREFIX = "exttok_"
_EXTENSION_TOKENS_KEY = "extension_tokens"
MAX_EXTENSION_TOKENS_PER_USER = 5
_DEFAULT_TOKEN_NAME = "Chrome extension"
_MAX_TOKEN_NAME_CHARS = 50


# --- Token minting / hashing (mirrors app.core.devices) -------------------

def generate_extension_token() -> str:
    """A new per-user extension token, shown to the user exactly once."""
    return EXTENSION_TOKEN_PREFIX + secrets.token_urlsafe(32)


def _hmac_key() -> bytes:
    secret = settings.SESSION_SECRET
    if not secret or len(secret) < 32:
        raise RuntimeError(
            "SESSION_SECRET is missing or too short to hash extension tokens."
        )
    return secret.encode("utf-8")


def hash_extension_token(token: str) -> str:
    """HMAC-SHA256 hex of an extension token. Never store or log the token."""
    return hmac.new(_hmac_key(), token.encode("utf-8"), hashlib.sha256).hexdigest()


def extension_token_matches(token: str, token_hash: str) -> bool:
    """Constant-time check of a presented token against a stored hash."""
    try:
        return hmac.compare_digest(hash_extension_token(token), token_hash)
    except Exception:
        return False


def token_hint_for_extension_token(token: str) -> str:
    """Last 4 chars of the token, for display only (never the token)."""
    return token[-4:]


# --- Storage (per-user settings, mirrors push_notifications) --------------

def _get_store():
    # Local import: store.py has no import of this module, but keep the
    # same lazy pattern as push_notifications for consistency.
    from app.core.store import get_user_store

    return get_user_store()


def _clean_token_name(name: Optional[Any]) -> str:
    """A display name for a token: stripped, defaulted, max 50 chars."""
    if name is None:
        return _DEFAULT_TOKEN_NAME
    if not isinstance(name, str):
        raise ValueError("Token name must be a string.")
    cleaned = name.strip()
    if not cleaned:
        return _DEFAULT_TOKEN_NAME
    if len(cleaned) > _MAX_TOKEN_NAME_CHARS:
        raise ValueError(
            f"Token name must be at most {_MAX_TOKEN_NAME_CHARS} characters."
        )
    return cleaned


def _load_tokens(user) -> List[Dict[str, Any]]:
    """The user's stored extension-token records (hashes only, never
    plaintext). Malformed records are skipped; a store error is []."""
    try:
        raw = _get_store().get_setting(user, _EXTENSION_TOKENS_KEY)
    except Exception:
        return []
    if not isinstance(raw, list):
        return []
    out = []
    for record in raw:
        if not isinstance(record, dict):
            continue
        if not isinstance(record.get("id"), str) or not record["id"]:
            continue
        if not isinstance(record.get("token_hash"), str) or not record["token_hash"]:
            continue
        out.append(record)
    return out


def _public_metadata(record: Dict[str, Any]) -> Dict[str, Any]:
    """Metadata safe to return: never the token value or its hash."""
    return {
        "id": record.get("id"),
        "name": record.get("name") or _DEFAULT_TOKEN_NAME,
        "hint": record.get("hint") or "",
        "created_at": record.get("created_at"),
        "last_used_at": record.get("last_used_at"),
    }


def issue_extension_token(user, name: Optional[str] = None) -> Dict[str, Any]:
    """Issue a token for ``user``; returns the PLAINTEXT token exactly
    once plus its metadata: ``{id, name, token, created_at}``.

    The caller is responsible for showing the token once and never
    storing or logging it. Raises ValueError when the 5-token cap is
    hit or the name is invalid; RuntimeError when SESSION_SECRET is
    not configured for hashing.
    """
    clean_name = _clean_token_name(name)
    tokens = _load_tokens(user)
    if len(tokens) >= MAX_EXTENSION_TOKENS_PER_USER:
        raise ValueError(
            f"Extension token limit reached: at most "
            f"{MAX_EXTENSION_TOKENS_PER_USER} tokens per user. "
            f"Revoke an existing token before issuing another."
        )
    token = generate_extension_token()
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    record = {
        "id": uuid.uuid4().hex,
        "name": clean_name,
        "token_hash": hash_extension_token(token),
        "hint": token_hint_for_extension_token(token),
        "created_at": now,
        "last_used_at": None,
    }
    tokens.append(record)
    _get_store().set_setting(user, _EXTENSION_TOKENS_KEY, tokens)
    return {
        "id": record["id"],
        "name": record["name"],
        "token": token,
        "created_at": now,
    }


def list_extension_tokens(user) -> List[Dict[str, Any]]:
    """Metadata for the user's tokens — never token values or hashes."""
    return [_public_metadata(r) for r in _load_tokens(user)]


def revoke_extension_token(user, token_id: str) -> bool:
    """Revoke one token by id. True when revoked, False when not found.
    A revoked token fails verification immediately."""
    tokens = _load_tokens(user)
    kept = [r for r in tokens if r.get("id") != token_id]
    if len(kept) == len(tokens):
        return False
    _get_store().set_setting(user, _EXTENSION_TOKENS_KEY, kept)
    return True


def verify_extension_token(token: Any) -> Optional[NamespaceIdentity]:
    """Verify a presented extension token; returns its user's
    ``NamespaceIdentity``, or None when the token is missing, has the
    wrong prefix, is unknown, or was revoked. Only tokens with the
    ``exttok_`` prefix are ever accepted. On success the token's
    ``last_used_at`` is stamped. Failures log one generic warning only
    — never the token, the namespace, or any user data.
    """
    if not isinstance(token, str) or not token.startswith(EXTENSION_TOKEN_PREFIX):
        return None
    try:
        namespaces = _get_store().list_extension_token_namespaces()
    except Exception:
        logger.warning("Extension token verification could not list token namespaces.")
        return None
    for namespace in namespaces or []:
        if not isinstance(namespace, str) or not namespace:
            continue
        identity = NamespaceIdentity(namespace=namespace)
        try:
            records = _load_tokens(identity)
        except Exception:
            continue
        for record in records:
            if extension_token_matches(token, record.get("token_hash") or ""):
                record["last_used_at"] = datetime.datetime.now(
                    datetime.timezone.utc
                ).isoformat()
                try:
                    _get_store().set_setting(
                        identity, _EXTENSION_TOKENS_KEY, records
                    )
                except Exception:
                    logger.warning(
                        "Extension token verification could not update last-used time."
                    )
                return identity
    logger.warning("Extension token verification failed.")
    return None

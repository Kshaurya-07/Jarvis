"""Pluggable per-user storage (Phase 12, cloud-first).

THE key serverless fact: **Vercel serverless functions have no persistent
filesystem.** Anything written to ``workspace/`` / ``data/`` on Vercel is
gone on the next invocation. So user data must live in an external store
in production.

Storage backends (chosen by ``DATABASE_URL``):
* **Postgres (production)** — Neon serverless Postgres (free tier), one
  database for every entity: notes, memories, reminders, encrypted BYOK
  keys, chat history, action log, usage counters. Chosen over Vercel KV
  (Redis — wrong shape for notes/documents, no queries) and Vercel Blob
  (object storage — no queries, no transactions). Standard SQL, one
  connection string, works with Supabase Postgres too (same wire
  protocol). Every query is scoped ``WHERE user_ns = ...``.
* **Files (local dev / tests)** — the historical layout, namespaced per
  user under ``data/users/<namespace>/`` etc. (see ``user_context``).
  Used whenever ``DATABASE_URL`` is unset, so ``uvicorn`` local dev and
  the test suite work with zero setup.

``get_user_store()`` picks the backend; tools and routes only talk to the
``UserStore`` interface, never to files or SQL directly.
"""
from __future__ import annotations

import datetime
import json
import secrets
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.user_context import UserIdentity, resolve_user, user_paths

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS jarvis_users (
    user_ns TEXT PRIMARY KEY,
    email TEXT,
    display_name TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS jarvis_notes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_ns TEXT NOT NULL REFERENCES jarvis_users(user_ns) ON DELETE CASCADE,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_ns, filename)
);
CREATE TABLE IF NOT EXISTS jarvis_memories (
    user_ns TEXT NOT NULL REFERENCES jarvis_users(user_ns) ON DELETE CASCADE,
    memory_key TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_ns, memory_key)
);
CREATE TABLE IF NOT EXISTS jarvis_reminders (
    id TEXT PRIMARY KEY,
    user_ns TEXT NOT NULL REFERENCES jarvis_users(user_ns) ON DELETE CASCADE,
    title TEXT NOT NULL,
    due_time TEXT NOT NULL,
    notes TEXT,
    completed BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ
);
-- Piece 8: parsed due time (ISO-8601 UTC) for push notifications. The
-- free-text due_time stays the source of truth; due_at is derived from
-- it at insert time and is NULL when it cannot be parsed.
ALTER TABLE jarvis_reminders ADD COLUMN IF NOT EXISTS due_at TIMESTAMPTZ;
-- Piece 25: recurrence. "none" (one-time) / "daily" / "weekly";
-- recurrence_days is the JSON list of weekdays (Mon=0..Sun=6) for weekly.
-- Existing rows get the one-time default, so old reminders are unchanged.
ALTER TABLE jarvis_reminders ADD COLUMN IF NOT EXISTS recurrence TEXT NOT NULL DEFAULT 'none';
ALTER TABLE jarvis_reminders ADD COLUMN IF NOT EXISTS recurrence_days JSONB NOT NULL DEFAULT '[]'::jsonb;
-- Piece 27: per-user quick-action shortcuts (short label + full prompt).
-- Same shape as reminders: TEXT id (sc_<hex>), scoped by user_ns, cap of
-- 20 per user enforced in the store, not in SQL.
CREATE TABLE IF NOT EXISTS jarvis_shortcuts (
    id TEXT PRIMARY KEY,
    user_ns TEXT NOT NULL REFERENCES jarvis_users(user_ns) ON DELETE CASCADE,
    label TEXT NOT NULL,
    prompt TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_shortcuts_user_created ON jarvis_shortcuts (user_ns, created_at);
CREATE TABLE IF NOT EXISTS jarvis_user_keys (
    user_ns TEXT PRIMARY KEY REFERENCES jarvis_users(user_ns) ON DELETE CASCADE,
    encrypted_key BYTEA NOT NULL,
    key_hint TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS jarvis_google_tokens (
    user_ns TEXT PRIMARY KEY REFERENCES jarvis_users(user_ns) ON DELETE CASCADE,
    encrypted_payload BYTEA NOT NULL,
    account_email TEXT,
    scopes TEXT,
    connected_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS jarvis_chat_history (
    id BIGSERIAL PRIMARY KEY,
    user_ns TEXT NOT NULL REFERENCES jarvis_users(user_ns) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS jarvis_action_log (
    id BIGSERIAL PRIMARY KEY,
    user_ns TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    status TEXT NOT NULL,
    details TEXT,
    execution_time_ms DOUBLE PRECISION,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS jarvis_usage (
    id BIGSERIAL PRIMARY KEY,
    user_ns TEXT NOT NULL,
    kind TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS jarvis_user_settings (
    user_ns TEXT NOT NULL REFERENCES jarvis_users(user_ns) ON DELETE CASCADE,
    setting_key TEXT NOT NULL,
    setting_value TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_ns, setting_key)
);
CREATE INDEX IF NOT EXISTS idx_chat_user_created ON jarvis_chat_history (user_ns, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_usage_user_created ON jarvis_usage (user_ns, kind, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_action_user_created ON jarvis_action_log (user_ns, created_at DESC);
-- Universal Phase 1: paired devices + device commands. Device secrets are
-- NEVER stored: only their HMAC-SHA256 hash (token_hash). Pairing codes
-- are stored hashed too; a code is single-use and single-active per user.
CREATE TABLE IF NOT EXISTS jarvis_devices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_ns TEXT NOT NULL REFERENCES jarvis_users(user_ns) ON DELETE CASCADE,
    name TEXT NOT NULL,
    device_type TEXT NOT NULL CHECK (device_type IN ('laptop', 'phone', 'tablet', 'other')),
    platform TEXT,
    app_version TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved')),
    token_hash TEXT NOT NULL UNIQUE,
    token_hint TEXT,
    last_seen_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_ns, name)
);
-- Piece 4: live status reported by the bridge (JSONB blob + timestamp).
ALTER TABLE jarvis_devices ADD COLUMN IF NOT EXISTS last_status JSONB;
ALTER TABLE jarvis_devices ADD COLUMN IF NOT EXISTS last_status_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_devices_user_status ON jarvis_devices (user_ns, status);
CREATE TABLE IF NOT EXISTS jarvis_device_pairing_codes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_ns TEXT NOT NULL REFERENCES jarvis_users(user_ns) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    used BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_pairing_user_expires ON jarvis_device_pairing_codes (user_ns, expires_at);
CREATE TABLE IF NOT EXISTS jarvis_device_commands (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_ns TEXT NOT NULL REFERENCES jarvis_users(user_ns) ON DELETE CASCADE,
    device_id UUID NOT NULL REFERENCES jarvis_devices(id) ON DELETE CASCADE,
    command_type TEXT NOT NULL,
    arguments JSONB NOT NULL DEFAULT '{}',
    requires_confirmation BOOLEAN NOT NULL DEFAULT FALSE,
    status TEXT NOT NULL CHECK (status IN ('pending_confirmation', 'queued', 'delivered', 'succeeded', 'failed', 'expired', 'cancelled', 'denied')),
    result_output TEXT,
    result_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_devcmd_user_created ON jarvis_device_commands (user_ns, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_devcmd_device_status ON jarvis_device_commands (device_id, status);
CREATE INDEX IF NOT EXISTS idx_devcmd_status_expires ON jarvis_device_commands (status, expires_at);
"""


def _utcnow_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _ns_of(user) -> str:
    """Namespace for a UserIdentity or a bare namespace string (bridge)."""
    if isinstance(user, str):
        return user
    return resolve_user(user).namespace


def _now_dt() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    return str(value)


def _parse_dt(value) -> Optional[datetime.datetime]:
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)
    try:
        parsed = datetime.datetime.fromisoformat(str(value))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.timezone.utc)
    except Exception:
        return None


def _read_json_list(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _write_json_file(path: Path, data: Any, secure: bool = False) -> None:
    """Write a JSON file; ``secure`` writes with mode 0600 (device secrets
    hashes / pairing-code hashes must not be world-readable)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    if secure:
        import os

        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
    else:
        path.write_bytes(payload)


def _device_row(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(row["id"]),
        "user_ns": row.get("user_ns"),
        "name": row.get("name"),
        "device_type": row.get("device_type"),
        "platform": row.get("platform"),
        "app_version": row.get("app_version"),
        "status": row.get("status"),
        "token_hash": row.get("token_hash"),
        "token_hint": row.get("token_hint"),
        "last_seen_at": _iso(row.get("last_seen_at")),
        "last_status": row.get("last_status"),
        "last_updated_at": _iso(row.get("last_status_at")),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def _command_row(row: Dict[str, Any]) -> Dict[str, Any]:
    args = row.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            args = {}
    return {
        "id": str(row["id"]),
        "user_ns": row.get("user_ns"),
        "device_id": str(row["device_id"]),
        "command_type": row.get("command_type"),
        "arguments": args if isinstance(args, dict) else {},
        "requires_confirmation": bool(row.get("requires_confirmation")),
        "status": row.get("status"),
        "result_output": row.get("result_output"),
        "result_error": row.get("result_error"),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "delivered_at": _iso(row.get("delivered_at")),
        "completed_at": _iso(row.get("completed_at")),
        "expires_at": _iso(row.get("expires_at")),
    }


def _paths_for(user):
    """UserPaths for a UserIdentity or a bare namespace string (bridge)."""
    if not isinstance(user, str):
        return user_paths(user)
    from app.core.user_context import LOCAL_OWNER, UserPaths

    if user == LOCAL_OWNER.sub:
        return user_paths(LOCAL_OWNER)
    data_dir = settings.DATA_DIR / "users" / user
    return UserPaths(
        workspace_dir=settings.WORKSPACE_DIR / "users" / user,
        notes_dir=settings.NOTES_DIR / "users" / user,
        screenshots_dir=settings.SCREENSHOTS_DIR / "users" / user,
        data_dir=data_dir,
        backups_dir=settings.BACKUPS_DIR / "users" / user,
        reminders_file=data_dir / "reminders.json",
        memories_file=data_dir / "memories.json",
        shortcuts_file=data_dir / "shortcuts.json",
        action_log_file=settings.DATA_DIR / "users" / user / "actions.jsonl",
        chat_history_file=data_dir / "chat_history.jsonl",
        gemini_key_file=data_dir / "gemini_key.enc",
        gemini_key_meta_file=data_dir / "gemini_key_meta.json",
        google_tokens_file=data_dir / "google_tokens.enc",
        google_tokens_meta_file=data_dir / "google_tokens_meta.json",
        devices_file=data_dir / "devices.json",
        device_commands_file=data_dir / "device_commands.json",
        device_pairing_codes_file=data_dir / "device_pairing_codes.json",
    )


_DEVICE_OPEN_STATUSES = ("pending_confirmation", "queued", "delivered")


def _normalise_pg_reminder(row: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise one Postgres reminder row for API/tool callers.

    Timestamps become ISO strings; ``recurrence`` defaults to "none"
    (old rows predate the Piece 25 columns); ``recurrence_days`` is
    always a list (psycopg returns JSONB as a list, but tolerate a JSON
    string or NULL).
    """
    row["created_at"] = row["created_at"].isoformat() if row.get("created_at") else _utcnow_iso()
    row["completed_at"] = row["completed_at"].isoformat() if row.get("completed_at") else None
    row["due_at"] = row["due_at"].isoformat() if row.get("due_at") else None
    row["recurrence"] = row.get("recurrence") or "none"
    days = row.get("recurrence_days")
    if isinstance(days, str):
        try:
            days = json.loads(days)
        except Exception:
            days = []
    if not isinstance(days, list):
        days = []
    row["recurrence_days"] = [d for d in days
                              if isinstance(d, int) and not isinstance(d, bool)
                              and 0 <= d <= 6]
    return row


def _clear_notified_mark(store, user, reminder_id: str) -> None:
    """Remove a reminder id from the user's push-notified list.

    Used when a recurring reminder is rescheduled (on fire or on
    complete): the next occurrence must be allowed to fire, and the
    once-only guard is keyed by reminder id. Never raises — a settings
    failure must not break completing a reminder.
    """
    try:
        ids = store.get_setting(user, "push_notified_reminder_ids")
        if isinstance(ids, list) and reminder_id in ids:
            store.set_setting(user, "push_notified_reminder_ids",
                              [i for i in ids if i != reminder_id])
    except Exception:
        return


class UserStore:
    """Interface every storage backend implements (all methods user-scoped)."""

    name = "base"

    # -- notes --
    def create_note(self, user: UserIdentity, title: str, content: str) -> Dict[str, Any]:
        raise NotImplementedError

    def search_notes(self, user: UserIdentity, query: str) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def list_notes(self, user: UserIdentity) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def delete_note(self, user: UserIdentity, filename: str) -> bool:
        raise NotImplementedError

    # -- memories --
    def list_memories(self, user: UserIdentity) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def put_memory(self, user: UserIdentity, key: str, content: str) -> Dict[str, Any]:
        raise NotImplementedError

    def delete_memory(self, user: UserIdentity, key: str) -> bool:
        raise NotImplementedError

    def clear_memories(self, user: UserIdentity) -> int:
        raise NotImplementedError

    # -- reminders --
    def list_reminders(self, user: UserIdentity, include_completed: bool = False) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def add_reminder(self, user: UserIdentity, title: str, due_time: str, notes: Optional[str],
                     recurrence: str = "none", recurrence_days: Optional[List[int]] = None) -> Dict[str, Any]:
        raise NotImplementedError

    def complete_reminder(self, user: UserIdentity, reminder_id: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def reschedule_reminder(self, user: UserIdentity, reminder_id: str, next_due_at_iso: str) -> Optional[Dict[str, Any]]:
        """Move a recurring reminder to its next occurrence (due_at AND
        due_time set to ``next_due_at_iso``), leaving it active. Returns
        the updated reminder, or None when the id is unknown."""
        raise NotImplementedError

    def delete_reminder(self, user: UserIdentity, reminder_id: str) -> bool:
        raise NotImplementedError

    def get_reminder(self, user: UserIdentity, reminder_id: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    # -- Piece 27: quick-action shortcuts (label + full prompt) --
    # Same per-user pattern as reminders: JSON list in file mode,
    # jarvis_shortcuts in Postgres mode. Cap of 20 per user, enforced in
    # add_shortcut (ValueError with the cap message).
    def list_shortcuts(self, user: UserIdentity) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def add_shortcut(self, user: UserIdentity, label: str, prompt: str) -> Dict[str, Any]:
        raise NotImplementedError

    def delete_shortcut(self, user: UserIdentity, shortcut_id: str) -> bool:
        raise NotImplementedError

    # -- BYOK key (encrypted bytes + public hint) --
    def save_key(self, user: UserIdentity, encrypted: bytes, hint: str) -> None:
        raise NotImplementedError

    def load_key(self, user: UserIdentity) -> Optional[bytes]:
        raise NotImplementedError

    def key_meta(self, user: UserIdentity) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def delete_key(self, user: UserIdentity) -> bool:
        raise NotImplementedError

    # -- Google OAuth tokens (Gmail/Calendar connectors, read-only scopes) --
    # Same shape as the BYOK key: one Fernet-encrypted blob per user plus
    # public meta (account email, scopes, connected time) for status
    # displays that must not decrypt. Tokens are never returned, logged,
    # or included in exports. Disconnect (not data wipe) removes them.
    def save_google_tokens(self, user: UserIdentity, encrypted: bytes,
                           account_email: Optional[str], scopes: List[str]) -> None:
        raise NotImplementedError

    def load_google_tokens(self, user: UserIdentity) -> Optional[bytes]:
        raise NotImplementedError

    def google_tokens_meta(self, user: UserIdentity) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def delete_google_tokens(self, user: UserIdentity) -> bool:
        raise NotImplementedError

    # -- chat history (cross-device sync) --
    def append_chat(self, user: UserIdentity, role: str, content: str) -> None:
        raise NotImplementedError

    def list_chat(self, user: UserIdentity, limit: int = 50) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def search_chat(self, user: UserIdentity, query: str, limit: int = 20) -> Dict[str, Any]:
        """Case-insensitive substring search over the signed-in user's OWN
        chat history (never another user's). Returns
        ``{"results": [...], "total": int}`` where each result carries
        ``role`` / ``content`` / ``created_at`` plus its 0-based ``index``
        (position in the user's full history, oldest first) so the caller
        can locate the turn. ``total`` is the number of matching messages
        overall; only the first ``limit`` are returned. Read-only: history
        is never modified, deleted, or reordered."""
        raise NotImplementedError

    # -- action log --
    def append_action(self, user: UserIdentity, entry: Dict[str, Any]) -> None:
        raise NotImplementedError

    def recent_actions(self, user: UserIdentity, limit: int = 50) -> List[Dict[str, Any]]:
        raise NotImplementedError

    # -- usage counters (per-user Gemini-call caps) --
    def record_usage(self, user: UserIdentity, kind: str) -> None:
        raise NotImplementedError

    def count_usage_since(self, user: UserIdentity, kind: str, since_ts: float) -> int:
        raise NotImplementedError

    def count_usage_both(self, user: UserIdentity, kind: str, hour_since_ts: float, day_since_ts: float) -> Tuple[int, int]:
        """(calls in the last hour, calls in the last day) in ONE query.

        The usage check used to run two separate COUNT queries — two Neon
        connections on a cold instance, before the model was even called.
        Default: the two counts (same result); Postgres overrides it with
        a single conditional-aggregation query on one connection.
        """
        return (
            self.count_usage_since(user, kind, hour_since_ts),
            self.count_usage_since(user, kind, day_since_ts),
        )

    def record_chat_turn_and_usage(self, user: UserIdentity, user_message: str, reply: str, kind: str = "gemini") -> None:
        """Save one chat turn (user + assistant) and record one usage call.

        Default: the separate calls (same behaviour). Postgres overrides
        it to do all three INSERTs on ONE connection, so a chat reply is
        not delayed by three separate connection setups after the model
        has already answered.
        """
        self.append_chat(user, "user", user_message.strip())
        self.append_chat(user, "assistant", reply or "")
        self.record_usage(user, kind)

    # -- per-user settings (memory toggle, approved domains, ...) --
    # Small key/value store so per-user preferences survive restarts and
    # are never shared between users. Values must be JSON-serializable.
    def get_setting(self, user: UserIdentity, key: str) -> Any:
        raise NotImplementedError

    def set_setting(self, user: UserIdentity, key: str, value: Any) -> None:
        raise NotImplementedError

    # -- Piece 18: scheduled background due checks --
    # Namespaces with at least one stored push subscription, so the
    # scheduled sweep can check due reminders without a signed-in user.
    # Returns namespace strings only — never endpoints or user data.
    def list_push_subscribed_namespaces(self) -> List[str]:
        raise NotImplementedError

    # -- Piece 20: browser-extension tokens --
    # Namespaces with at least one stored extension token, so an
    # extension Bearer token can be verified without a signed-in user.
    # Returns namespace strings only — never token values or hashes.
    def list_extension_token_namespaces(self) -> List[str]:
        raise NotImplementedError

    # -- whole-account wipe / export helpers --
    def clear_all_user_data(self, user: UserIdentity) -> Dict[str, int]:
        raise NotImplementedError

    # -- Universal Phase 1: paired devices + device commands --
    # ``user`` is a UserIdentity (signed-in routes) or a bare namespace
    # string (the bridge, which only knows user_ns from its token-hash
    # lookup). Every method scopes by that namespace; cross-user lookups
    # return None, never another user's row.
    def create_pairing_code(self, user) -> Dict[str, Any]:
        raise NotImplementedError

    def consume_pairing_code(self, code: str) -> Optional[str]:
        """Atomically consume a pairing code; returns its user_ns, or None
        when the code is unknown, expired, or already used."""
        raise NotImplementedError

    def register_device(self, user, name: str, device_type: str,
                        platform: Optional[str], app_version: Optional[str],
                        token_hash: str, token_hint: Optional[str]) -> Dict[str, Any]:
        raise NotImplementedError

    def list_devices(self, user) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def get_device(self, user, device_id: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def get_device_by_token_hash(self, token_hash: str) -> Optional[Dict[str, Any]]:
        """Only cross-user lookup: returns user_ns + device_id + status."""
        raise NotImplementedError

    def approve_device(self, user, device_id: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def delete_device(self, user, device_id: str) -> bool:
        raise NotImplementedError

    def touch_device_last_seen(self, user, device_id: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def update_device_status(self, user, device_id: str,
                             status_dict: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Store a bridge-reported live status for one of the user's
        devices (the caller sanitizes ``status_dict`` first); stamps
        last_status_at server-side. Returns the updated device row, or
        None when the device is not this user's."""
        raise NotImplementedError

    def enqueue_command(self, user, device_id: str, command_type: str,
                        arguments: Dict[str, Any], requires_confirmation: bool) -> Dict[str, Any]:
        raise NotImplementedError

    def list_commands(self, user, device_id: Optional[str] = None,
                      status: Optional[str] = None, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def get_command(self, user, command_id: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def claim_pending_commands(self, user, device_id: str) -> List[Dict[str, Any]]:
        """Atomically claim up to 10 queued commands (oldest first) as
        delivered; also lazily expires stale rows and touches last_seen."""
        raise NotImplementedError

    def confirm_command(self, user, command_id: str, approve: bool) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def cancel_command(self, user, command_id: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def report_command_result(self, user, device_id: str, command_id: str,
                              status: str, output: Optional[str],
                              error: Optional[str]) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def cancel_open_commands_for_device(self, user, device_id: str) -> int:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# File backend (local dev / tests)
# ---------------------------------------------------------------------------

class FileUserStore(UserStore):
    name = "file"

    # notes
    def create_note(self, user, title, content):
        from app.core.security import resolve_safe_path, sanitize_filename

        paths = user_paths(user)
        clean_title = sanitize_filename(title)
        filename = f"{clean_title}.md"
        target = resolve_safe_path(base_dir=paths.notes_dir, user_path=filename,
                                   allow_root=False, must_exist=False)
        if target.exists():
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"{clean_title}_{ts}.md"
            target = resolve_safe_path(base_dir=paths.notes_dir, user_path=filename,
                                       allow_root=False, must_exist=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        formatted = f"# {title.strip()}\n*Created: {now_iso}*\n\n{content}\n"
        target.write_text(formatted, encoding="utf-8")
        return {"title": title.strip(), "filename": target.name,
                "relative_path": target.name, "bytes_written": len(formatted.encode("utf-8"))}

    def _read_note_files(self, user):
        paths = user_paths(user)
        out = []
        if paths.notes_dir.exists():
            for fp in sorted(paths.notes_dir.glob("*.md")) + sorted(paths.notes_dir.glob("*.txt")):
                if fp.is_file():
                    try:
                        out.append((fp, fp.read_text(encoding="utf-8", errors="replace")))
                    except Exception:
                        continue
        return out

    def delete_note(self, user, filename):
        p = user_paths(user).notes_dir / Path(filename).name
        if p.exists() and p.is_file():
            p.unlink()
            return True
        return False

    def search_notes(self, user, query):
        term = query.strip().lower()
        matches = []
        for fp, text in self._read_note_files(user):
            lines = text.splitlines()
            hits = [{"line_number": i + 1, "text": ln.strip()[:200]}
                    for i, ln in enumerate(lines) if term in ln.lower()]
            if hits:
                matches.append({"filename": fp.name, "relative_path": fp.name,
                                "total_matches_in_file": len(hits), "snippets": hits[:5]})
        return matches

    def list_notes(self, user):
        items = []
        for fp, text in self._read_note_files(user):
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            items.append({"filename": fp.name, "title": lines[0].lstrip("# ").strip() if lines else fp.stem,
                          "content": text,
                          "modified_at": datetime.datetime.fromtimestamp(fp.stat().st_mtime, tz=datetime.timezone.utc).isoformat()})
        return items

    # memories / reminders via the existing JSON storage classes, per-user files
    def _mem_storage(self, user):
        from app.tools.memory_tools import MemoryStorage

        return MemoryStorage(file_path=user_paths(user).memories_file)

    def _rem_storage(self, user):
        from app.tools.reminders_tools import RemindersStorage

        return RemindersStorage(file_path=user_paths(user).reminders_file)

    def _shortcuts_storage(self, user):
        from app.tools.shortcuts_tools import ShortcutsStorage

        return ShortcutsStorage(file_path=user_paths(user).shortcuts_file)

    def list_memories(self, user):
        return [m.model_dump() for m in self._mem_storage(user).list_all()]

    def put_memory(self, user, key, content):
        return self._mem_storage(user).put(key=key, content=content).model_dump()

    def delete_memory(self, user, key):
        return self._mem_storage(user).delete(key)

    def clear_memories(self, user):
        return self._mem_storage(user).clear()

    def list_reminders(self, user, include_completed=False):
        return [r.model_dump() for r in self._rem_storage(user).list_all(include_completed=include_completed)]

    def add_reminder(self, user, title, due_time, notes, recurrence="none", recurrence_days=None):
        return self._rem_storage(user).add(
            title=title, due_time=due_time, notes=notes,
            recurrence=recurrence, recurrence_days=recurrence_days).model_dump()

    def complete_reminder(self, user, reminder_id):
        r = self._rem_storage(user).complete(reminder_id)
        if r is None:
            return None
        # Piece 25: a rescheduled recurring occurrence (still active)
        # must be allowed to fire again — clear its notified mark.
        if not r.completed and r.recurrence in ("daily", "weekly"):
            _clear_notified_mark(self, user, reminder_id)
        return r.model_dump()

    def reschedule_reminder(self, user, reminder_id, next_due_at_iso):
        r = self._rem_storage(user).reschedule(reminder_id, next_due_at_iso)
        return r.model_dump() if r else None

    def delete_reminder(self, user, reminder_id):
        return self._rem_storage(user).delete(reminder_id)

    def get_reminder(self, user, reminder_id):
        r = self._rem_storage(user).get_by_id(reminder_id)
        return r.model_dump() if r else None

    # Piece 27: shortcuts (file backend — one JSON list per user)
    def list_shortcuts(self, user):
        return [s.model_dump() for s in self._shortcuts_storage(user).list_all()]

    def add_shortcut(self, user, label, prompt):
        return self._shortcuts_storage(user).add(label=label, prompt=prompt).model_dump()

    def delete_shortcut(self, user, shortcut_id):
        return self._shortcuts_storage(user).delete(shortcut_id)

    # BYOK key
    def save_key(self, user, encrypted, hint):
        paths = user_paths(user)
        paths.data_dir.mkdir(parents=True, exist_ok=True)
        import os

        fd = os.open(str(paths.gemini_key_file), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(encrypted)
        with open(paths.gemini_key_meta_file, "w", encoding="utf-8") as f:
            json.dump({"hint": hint, "created_at": _utcnow_iso()}, f)

    def load_key(self, user):
        p = user_paths(user).gemini_key_file
        if not p.exists():
            return None
        try:
            return p.read_bytes()
        except Exception:
            return None

    def key_meta(self, user):
        p = user_paths(user).gemini_key_meta_file
        if not p.exists():
            return None
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def delete_key(self, user):
        paths = user_paths(user)
        removed = False
        for p in (paths.gemini_key_file, paths.gemini_key_meta_file):
            if p.exists():
                p.unlink()
                removed = True
        return removed

    # Google OAuth tokens (file backend: 0600 files, same as the BYOK key)
    def save_google_tokens(self, user, encrypted, account_email, scopes):
        paths = user_paths(user)
        paths.data_dir.mkdir(parents=True, exist_ok=True)
        import os

        fd = os.open(str(paths.google_tokens_file), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(encrypted)
        with open(paths.google_tokens_meta_file, "w", encoding="utf-8") as f:
            json.dump({"account_email": account_email, "scopes": list(scopes or []),
                       "connected_at": _utcnow_iso()}, f)

    def load_google_tokens(self, user):
        p = user_paths(user).google_tokens_file
        if not p.exists():
            return None
        try:
            return p.read_bytes()
        except Exception:
            return None

    def google_tokens_meta(self, user):
        p = user_paths(user).google_tokens_meta_file
        if not p.exists():
            return None
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def delete_google_tokens(self, user):
        paths = user_paths(user)
        removed = False
        for p in (paths.google_tokens_file, paths.google_tokens_meta_file):
            if p.exists():
                p.unlink()
                removed = True
        return removed

    # -- Universal Phase 1: devices / pairing codes / commands (files) --
    # One JSON list per user under data/users/<ns>/; the devices file
    # (which holds token hashes) is written 0600. Pairing-code lookup by
    # code alone is global, so consume scans every user's pairing file.
    def create_pairing_code(self, user):
        from app.core.devices import generate_pairing_code, hash_pairing_code

        paths = _paths_for(user)
        codes = _read_json_list(paths.device_pairing_codes_file)
        now = _now_dt()
        for c in codes:
            if not c.get("used") and (_parse_dt(c.get("expires_at")) or now) > now:
                c["used"] = True
        code = generate_pairing_code()
        rec = {
            "id": str(uuid.uuid4()),
            "user_ns": _ns_of(user),
            "code_hash": hash_pairing_code(code),
            "expires_at": (now + datetime.timedelta(seconds=settings.REMOTE_PAIRING_CODE_TIMEOUT_SECONDS)).isoformat(),
            "used": False,
            "created_at": now.isoformat(),
        }
        codes.append(rec)
        _write_json_file(paths.device_pairing_codes_file, codes, secure=True)
        return {"pairing_code": code,
                "expires_in_seconds": settings.REMOTE_PAIRING_CODE_TIMEOUT_SECONDS,
                "expires_at": rec["expires_at"]}

    def _pairing_files(self) -> List[Path]:
        files = []
        users_dir = settings.DATA_DIR / "users"
        if users_dir.exists():
            files.extend(sorted(users_dir.glob("*/device_pairing_codes.json")))
        local = settings.DATA_DIR / "device_pairing_codes.json"
        if local.exists():
            files.append(local)
        return files

    def consume_pairing_code(self, code):
        from app.core.devices import hash_pairing_code

        wanted = hash_pairing_code(code)
        now = _now_dt()
        for path in self._pairing_files():
            codes = _read_json_list(path)
            changed = False
            for c in codes:
                if (c.get("code_hash") == wanted and not c.get("used")
                        and (_parse_dt(c.get("expires_at")) or now) > now):
                    c["used"] = True
                    changed = True
                    _write_json_file(path, codes, secure=True)
                    return c.get("user_ns")
            if changed:
                _write_json_file(path, codes, secure=True)
        return None

    def register_device(self, user, name, device_type, platform, app_version, token_hash, token_hint):
        paths = _paths_for(user)
        devices = _read_json_list(paths.devices_file)
        if any(d.get("name") == name for d in devices):
            raise ValueError(f"A device named '{name}' is already paired.")
        if any(d.get("token_hash") == token_hash for d in devices):
            raise ValueError("Device secret collision; please pair again.")
        now = _utcnow_iso()
        rec = {
            "id": str(uuid.uuid4()), "user_ns": _ns_of(user), "name": name,
            "device_type": device_type, "platform": platform,
            "app_version": app_version, "status": "pending",
            "token_hash": token_hash, "token_hint": token_hint,
            "last_seen_at": None, "last_status": None, "last_status_at": None,
            "created_at": now, "updated_at": now,
        }
        devices.append(rec)
        _write_json_file(paths.devices_file, devices, secure=True)
        return _device_row(rec)

    def list_devices(self, user):
        devices = _read_json_list(_paths_for(user).devices_file)
        return [_device_row(d) for d in sorted(devices, key=lambda d: d.get("created_at") or "")]

    def get_device(self, user, device_id):
        for d in _read_json_list(_paths_for(user).devices_file):
            if str(d.get("id")) == str(device_id):
                return _device_row(d)
        return None

    def get_device_by_token_hash(self, token_hash):
        # Global scan: the bridge presents a secret, not a user.
        files = []
        users_dir = settings.DATA_DIR / "users"
        if users_dir.exists():
            files.extend(sorted(users_dir.glob("*/devices.json")))
        local = settings.DATA_DIR / "devices.json"
        if local.exists():
            files.append(local)
        for path in files:
            for d in _read_json_list(path):
                if d.get("token_hash") == token_hash:
                    return {"user_ns": d.get("user_ns"), "device_id": str(d.get("id")),
                            "status": d.get("status")}
        return None

    def approve_device(self, user, device_id):
        paths = _paths_for(user)
        devices = _read_json_list(paths.devices_file)
        for d in devices:
            if str(d.get("id")) == str(device_id):
                if d.get("status") != "pending":
                    return None
                d["status"] = "approved"
                d["updated_at"] = _utcnow_iso()
                _write_json_file(paths.devices_file, devices, secure=True)
                return _device_row(d)
        return None

    def delete_device(self, user, device_id):
        paths = _paths_for(user)
        devices = _read_json_list(paths.devices_file)
        kept = [d for d in devices if str(d.get("id")) != str(device_id)]
        if len(kept) == len(devices):
            return False
        _write_json_file(paths.devices_file, kept, secure=True)
        self.cancel_open_commands_for_device(user, device_id)
        return True

    def touch_device_last_seen(self, user, device_id):
        paths = _paths_for(user)
        devices = _read_json_list(paths.devices_file)
        for d in devices:
            if str(d.get("id")) == str(device_id):
                d["last_seen_at"] = _utcnow_iso()
                d["updated_at"] = d["last_seen_at"]
                _write_json_file(paths.devices_file, devices, secure=True)
                return _device_row(d)
        return None

    def update_device_status(self, user, device_id, status_dict):
        paths = _paths_for(user)
        devices = _read_json_list(paths.devices_file)
        for d in devices:
            if str(d.get("id")) == str(device_id):
                d["last_status"] = dict(status_dict or {})
                d["last_status_at"] = _utcnow_iso()
                d["updated_at"] = d["last_status_at"]
                _write_json_file(paths.devices_file, devices, secure=True)
                return _device_row(d)
        return None

    def _expire_file_commands(self, user, commands, now=None):
        """Lazily expire open commands past expires_at. Returns True if changed."""
        now = now or _now_dt()
        changed = False
        for c in commands:
            if c.get("status") in _DEVICE_OPEN_STATUSES:
                exp = _parse_dt(c.get("expires_at"))
                if exp is not None and exp <= now:
                    c["status"] = "expired"
                    c["updated_at"] = now.isoformat()
                    changed = True
        return changed

    def enqueue_command(self, user, device_id, command_type, arguments, requires_confirmation):
        paths = _paths_for(user)
        now = _now_dt()
        rec = {
            "id": str(uuid.uuid4()), "user_ns": _ns_of(user),
            "device_id": str(device_id), "command_type": command_type,
            "arguments": dict(arguments or {}),
            "requires_confirmation": bool(requires_confirmation),
            "status": "pending_confirmation" if requires_confirmation else "queued",
            "result_output": None, "result_error": None,
            "created_at": now.isoformat(), "updated_at": now.isoformat(),
            "delivered_at": None, "completed_at": None,
            "expires_at": (now + datetime.timedelta(seconds=settings.DEVICE_COMMAND_TTL_SECONDS)).isoformat(),
        }
        commands = _read_json_list(paths.device_commands_file)
        commands.append(rec)
        _write_json_file(paths.device_commands_file, commands, secure=True)
        return _command_row(rec)

    def list_commands(self, user, device_id=None, status=None, limit=None):
        paths = _paths_for(user)
        commands = _read_json_list(paths.device_commands_file)
        if self._expire_file_commands(user, commands):
            _write_json_file(paths.device_commands_file, commands, secure=True)
        out = [c for c in commands if c.get("user_ns") == _ns_of(user)]
        if device_id is not None:
            out = [c for c in out if str(c.get("device_id")) == str(device_id)]
        if status is not None:
            out = [c for c in out if c.get("status") == status]
        out.sort(key=lambda c: c.get("created_at") or "", reverse=True)
        if limit is not None:
            out = out[: max(0, int(limit))]
        return [_command_row(c) for c in out]

    def get_command(self, user, command_id):
        paths = _paths_for(user)
        commands = _read_json_list(paths.device_commands_file)
        changed = self._expire_file_commands(user, commands)
        for c in commands:
            if str(c.get("id")) == str(command_id) and c.get("user_ns") == _ns_of(user):
                if changed:
                    _write_json_file(paths.device_commands_file, commands, secure=True)
                return _command_row(c)
        if changed:
            _write_json_file(paths.device_commands_file, commands, secure=True)
        return None

    def claim_pending_commands(self, user, device_id):
        paths = _paths_for(user)
        commands = _read_json_list(paths.device_commands_file)
        now = _now_dt()
        self._expire_file_commands(user, commands, now=now)
        due = [c for c in commands
               if str(c.get("device_id")) == str(device_id)
               and c.get("user_ns") == _ns_of(user)
               and c.get("status") == "queued"]
        due.sort(key=lambda c: c.get("created_at") or "")
        claimed = due[:10]
        for c in claimed:
            c["status"] = "delivered"
            c["delivered_at"] = now.isoformat()
            c["updated_at"] = now.isoformat()
        _write_json_file(paths.device_commands_file, commands, secure=True)
        self.touch_device_last_seen(user, device_id)
        return [_command_row(c) for c in claimed]

    def confirm_command(self, user, command_id, approve):
        paths = _paths_for(user)
        commands = _read_json_list(paths.device_commands_file)
        for c in commands:
            if (str(c.get("id")) == str(command_id) and c.get("user_ns") == _ns_of(user)
                    and c.get("status") == "pending_confirmation"):
                c["status"] = "queued" if approve else "denied"
                c["updated_at"] = _utcnow_iso()
                _write_json_file(paths.device_commands_file, commands, secure=True)
                return _command_row(c)
        return None

    def cancel_command(self, user, command_id):
        paths = _paths_for(user)
        commands = _read_json_list(paths.device_commands_file)
        for c in commands:
            if (str(c.get("id")) == str(command_id) and c.get("user_ns") == _ns_of(user)
                    and c.get("status") in _DEVICE_OPEN_STATUSES):
                c["status"] = "cancelled"
                c["updated_at"] = _utcnow_iso()
                _write_json_file(paths.device_commands_file, commands, secure=True)
                return _command_row(c)
        return None

    def report_command_result(self, user, device_id, command_id, status, output, error):
        from app.core.devices import RESULT_OUTPUT_MAX_CHARS

        paths = _paths_for(user)
        commands = _read_json_list(paths.device_commands_file)
        for c in commands:
            if (str(c.get("id")) == str(command_id) and c.get("user_ns") == _ns_of(user)
                    and str(c.get("device_id")) == str(device_id)
                    and c.get("status") == "delivered"):
                c["status"] = status
                c["result_output"] = (output or "")[:RESULT_OUTPUT_MAX_CHARS] if output else None
                c["result_error"] = (error or "")[:RESULT_OUTPUT_MAX_CHARS] if error else None
                c["completed_at"] = _utcnow_iso()
                c["updated_at"] = c["completed_at"]
                _write_json_file(paths.device_commands_file, commands, secure=True)
                return _command_row(c)
        return None

    def cancel_open_commands_for_device(self, user, device_id):
        paths = _paths_for(user)
        commands = _read_json_list(paths.device_commands_file)
        n = 0
        for c in commands:
            if (str(c.get("device_id")) == str(device_id)
                    and c.get("user_ns") == _ns_of(user)
                    and c.get("status") in _DEVICE_OPEN_STATUSES):
                c["status"] = "cancelled"
                c["updated_at"] = _utcnow_iso()
                n += 1
        if n:
            _write_json_file(paths.device_commands_file, commands, secure=True)
        return n

    # chat history (JSONL, one line per turn)
    def append_chat(self, user, role, content):
        paths = _paths_for(user)
        paths.data_dir.mkdir(parents=True, exist_ok=True)
        rec = {"role": role, "content": content, "created_at": _utcnow_iso()}
        with open(paths.chat_history_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def list_chat(self, user, limit=50):
        p = _paths_for(user).chat_history_file
        if not p.exists():
            return []
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            return []
        out = []
        for ln in lines[-limit:]:
            try:
                rec = json.loads(ln)
                if isinstance(rec, dict) and rec.get("role") in ("user", "assistant"):
                    out.append(rec)
            except Exception:
                continue
        return out

    def search_chat(self, user, query, limit=20):
        # NOTE: the JSONL history has no content index — this is a
        # straightforward linear scan of the signed-in user's OWN file
        # only. Isolation is structural: _paths_for(user) resolves to a
        # per-namespace file (sha256 of the Google sub), so no other
        # user's lines are ever read. Do not invent an index here.
        p = _paths_for(user).chat_history_file
        if not p.exists():
            return {"results": [], "total": 0}
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            return {"results": [], "total": 0}
        needle = query.lower()
        results = []
        total = 0
        idx = -1
        for ln in lines:
            try:
                rec = json.loads(ln)
            except Exception:
                continue
            if not isinstance(rec, dict) or rec.get("role") not in ("user", "assistant"):
                continue
            idx += 1
            content = rec.get("content") or ""
            if needle in str(content).lower():
                total += 1
                if len(results) < limit:
                    results.append({
                        "role": rec["role"],
                        "content": content,
                        "created_at": rec.get("created_at"),
                        "index": idx,
                    })
        return {"results": results, "total": total}

    # action log (JSONL)
    def append_action(self, user, entry):
        paths = _paths_for(user)
        paths.action_log_file.parent.mkdir(parents=True, exist_ok=True)
        with open(paths.action_log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def recent_actions(self, user, limit=50):
        # In-memory entries are the live source; the file is the durable one.
        # File backend: read the tail of the JSONL file.
        p = _paths_for(user).action_log_file
        if not p.exists():
            return []
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            return []
        out = []
        for ln in lines[-limit:]:
            try:
                out.append(json.loads(ln))
            except Exception:
                continue
        return out

    # usage: in-memory counters (file mode only; Postgres mode counts in DB)
    _usage: Dict[str, List[float]] = {}

    def record_usage(self, user, kind):
        key = f"{resolve_user(user).namespace}:{kind}"
        self._usage.setdefault(key, []).append(time.time())

    def count_usage_since(self, user, kind, since_ts):
        key = f"{resolve_user(user).namespace}:{kind}"
        now = time.time()
        stamps = [t for t in self._usage.get(key, []) if t >= since_ts]
        self._usage[key] = stamps
        return len(stamps)

    def count_usage_both(self, user, kind, hour_since_ts, day_since_ts):
        # ONE pass over the in-memory list: counting the hour window
        # first would prune the list to the hour (count_usage_since
        # prunes), and the day count would then only see hour entries.
        # Prune only to the wider (day) window and count both from it.
        key = f"{resolve_user(user).namespace}:{kind}"
        stamps = [t for t in self._usage.get(key, []) if t >= day_since_ts]
        self._usage[key] = stamps
        return (
            sum(1 for t in stamps if t >= hour_since_ts),
            len(stamps),
        )

    def clear_all_user_data(self, user):
        paths = _paths_for(user)
        counts = {"notes": 0, "reminders": 0, "memories": 0, "screenshots": 0, "chat": 0, "shortcuts": 0}
        if paths.notes_dir.exists():
            for fp in list(paths.notes_dir.glob("*.md")):
                try:
                    fp.unlink()
                    counts["notes"] += 1
                except Exception:
                    pass
        if paths.screenshots_dir.exists():
            for fp in list(paths.screenshots_dir.glob("*.png")):
                try:
                    fp.unlink()
                    counts["screenshots"] += 1
                except Exception:
                    pass
        counts["reminders"] = len(self.list_reminders(user, include_completed=True))
        if paths.reminders_file.exists():
            paths.reminders_file.unlink()
        counts["shortcuts"] = len(self.list_shortcuts(user))
        if paths.shortcuts_file.exists():
            paths.shortcuts_file.unlink()
        counts["memories"] = self.clear_memories(user)
        # Chat history and the audit log belong to this user too: a wipe
        # that leaves them behind is not a wipe. The BYOK key is NOT
        # deleted (disclosed preservation: the user keeps their key).
        if paths.chat_history_file.exists():
            try:
                counts["chat"] = sum(1 for _ in paths.chat_history_file.read_text(encoding="utf-8", errors="replace").splitlines())
            except Exception:
                counts["chat"] = 0
            try:
                paths.chat_history_file.unlink()
            except Exception:
                pass
        if paths.action_log_file.exists():
            try:
                paths.action_log_file.unlink()
            except Exception:
                pass
        # In-memory usage counters for this user (all kinds).
        ns = resolve_user(user).namespace
        for key in [k for k in self._usage if k.startswith(f"{ns}:")]:
            self._usage.pop(key, None)
        # Devices, pairing codes and commands are live access credentials:
        # unlike the BYOK key / Google tokens, a wipe removes them, so a
        # revoked device cannot keep polling after the user deletes data.
        paths = _paths_for(user)
        for label, path in (("devices", paths.devices_file),
                            ("pairing_codes", paths.device_pairing_codes_file),
                            ("device_commands", paths.device_commands_file)):
            counts[label] = len(_read_json_list(path))
            try:
                if path.exists():
                    path.unlink()
            except Exception:
                pass
        # Push subscriptions are live delivery endpoints too: a wipe must
        # stop push notifications for this user. (Other settings, e.g.
        # memory_enabled, survive — they are preferences, not delivery.)
        settings_data = self._read_settings(user)
        removed = 0
        for key in ("push_subscriptions", "push_notified_reminder_ids"):
            if key in settings_data:
                del settings_data[key]
                removed += 1
        if removed:
            p = self._settings_file(user)
            try:
                p.write_text(json.dumps(settings_data), encoding="utf-8")
            except Exception:
                pass
        counts["push_settings"] = removed
        return counts

    # per-user settings (one JSON file per user under their data dir)
    def _settings_file(self, user):
        return user_paths(user).data_dir / "settings.json"

    def _read_settings(self, user) -> Dict[str, Any]:
        p = self._settings_file(user)
        if not p.exists():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def get_setting(self, user, key):
        return self._read_settings(user).get(key)

    def set_setting(self, user, key, value):
        paths = user_paths(user)
        paths.data_dir.mkdir(parents=True, exist_ok=True)
        data = self._read_settings(user)
        data[key] = value
        p = self._settings_file(user)
        p.write_text(json.dumps(data), encoding="utf-8")

    def list_push_subscribed_namespaces(self) -> List[str]:
        """Namespaces with a non-empty stored ``push_subscriptions`` list.

        Scans ``data/users/<namespace>/settings.json`` plus the local
        owner's top-level ``data/settings.json``. A malformed file is
        skipped, never raised — one bad file must not break the sweep.
        """
        namespaces: List[str] = []
        users_dir = settings.DATA_DIR / "users"
        try:
            setting_files = sorted(users_dir.glob("*/settings.json")) if users_dir.exists() else []
        except Exception:
            setting_files = []
        for path in setting_files:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            subs = data.get("push_subscriptions")
            if isinstance(subs, list) and subs:
                namespaces.append(path.parent.name)
        try:
            local_file = settings.DATA_DIR / "settings.json"
            if local_file.exists():
                data = json.loads(local_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    subs = data.get("push_subscriptions")
                    if isinstance(subs, list) and subs:
                        namespaces.append("local-owner")
        except Exception:
            pass
        return namespaces

    def list_extension_token_namespaces(self) -> List[str]:
        """Namespaces with a non-empty stored ``extension_tokens`` list.

        Scans ``data/users/<namespace>/settings.json`` plus the local
        owner's top-level ``data/settings.json``. A malformed file is
        skipped, never raised — one bad file must not break verification.
        Returns namespace strings only — never token values or hashes.
        """
        namespaces: List[str] = []
        users_dir = settings.DATA_DIR / "users"
        try:
            setting_files = sorted(users_dir.glob("*/settings.json")) if users_dir.exists() else []
        except Exception:
            setting_files = []
        for path in setting_files:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            tokens = data.get("extension_tokens")
            if isinstance(tokens, list) and tokens:
                namespaces.append(path.parent.name)
        try:
            local_file = settings.DATA_DIR / "settings.json"
            if local_file.exists():
                data = json.loads(local_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    tokens = data.get("extension_tokens")
                    if isinstance(tokens, list) and tokens:
                        namespaces.append("local-owner")
        except Exception:
            pass
        return namespaces


# ---------------------------------------------------------------------------
# Postgres backend (production on Vercel + Neon)
# ---------------------------------------------------------------------------

class PostgresUserStore(UserStore):
    name = "postgres"

    def __init__(self, dsn: str):
        self.dsn = dsn
        self._schema_ready = False

    def _connect(self):
        import psycopg

        return psycopg.connect(self.dsn, autocommit=True, connect_timeout=5)

    def ensure_schema(self, conn=None) -> None:
        """Create tables/indexes once per process (no-op after the first call).

        Pass the caller's open connection when one exists (``_fetch`` /
        ``_exec`` do this) so the first DB access of a cold instance costs
        ONE connection instead of two (schema connection + query
        connection). Each saved connection is ~100-500ms against Neon
        through the pooler — on a cold chat that is the difference between
        answering "hello" and hitting Vercel's 10s function timeout.

        Race-safe: two concurrent cold starts can both run this DDL.
        ``CREATE TABLE IF NOT EXISTS`` is NOT atomic against Postgres'
        ``pg_type`` unique index (every new table also creates a composite
        type), so the loser raises ``UniqueViolation`` (duplicate key on
        ``pg_type_typname_nsp_index``) — that error 500'd the Google
        status endpoint on concurrent cold starts. Retry once: by then the
        winner's tables exist and every statement is a no-op. A second
        failure is a real problem and is re-raised.
        """
        if self._schema_ready:
            return
        if conn is None:
            with self._connect() as c:
                self._ensure_schema_on(c)
            return
        self._ensure_schema_on(conn)

    def _ensure_schema_on(self, conn) -> None:
        import psycopg

        for attempt in (1, 2):
            try:
                with conn.cursor() as cur:
                    cur.execute(SCHEMA_SQL)
                break
            except psycopg.errors.UniqueViolation:
                if attempt == 2:
                    raise
                # Another cold start won the race; retry once — every
                # statement is IF NOT EXISTS, so this is a no-op pass.
                continue
        self._schema_ready = True

    def _ensure_user(self, cur, user: UserIdentity) -> None:
        cur.execute(
            "INSERT INTO jarvis_users (user_ns, email, display_name) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_ns) DO UPDATE SET email = EXCLUDED.email, "
            "display_name = EXCLUDED.display_name, updated_at = now()",
            (user.namespace, user.email, user.name),
        )

    @staticmethod
    def _decode_row(row: Dict[str, Any]) -> Dict[str, Any]:
        """Decode any bytes values to str.

        Defensive: a Postgres whose database encoding is not UTF-8 (e.g. a
        misconfigured self-hosted server; Neon/Supabase are UTF-8) makes
        psycopg return TEXT columns as bytes. Decoding here keeps every
        caller working with plain strings either way.
        """
        # BYTEA columns holding Fernet ciphertext must stay bytes: decoding
        # them to str would break decryption (and bytes(str) raises). The
        # BYOK key column and the Google-token payload column are the two.
        return {
            k: (v.decode("utf-8", "replace") if isinstance(v, bytes) and k not in ("encrypted_key", "encrypted_payload") else v)
            for k, v in row.items()
        }

    def _fetch(self, sql: str, params=()):
        # One connection for schema + query: the first DB access of a cold
        # instance must not pay for two separate Neon connections.
        with self._connect() as conn:
            self.ensure_schema(conn)
            with conn.cursor() as cur:
                cur.execute(sql, params)
                cols = [d.name for d in cur.description] if cur.description else []
                return [self._decode_row(dict(zip(cols, row))) for row in cur.fetchall()]

    def _exec(self, sql: str, params=(), fetch_one=False):
        # One connection for schema + statement (see _fetch).
        with self._connect() as conn:
            self.ensure_schema(conn)
            with conn.cursor() as cur:
                cur.execute(sql, params)
                if fetch_one:
                    row = cur.fetchone()
                    if row is None:
                        return None
                    cols = [d.name for d in cur.description]
                    return self._decode_row(dict(zip(cols, row)))
                return cur.rowcount

    # notes
    def create_note(self, user, title, content):
        from app.core.security import sanitize_filename

        import psycopg

        clean = sanitize_filename(title)
        filename = f"{clean}.md"
        now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        formatted = f"# {title.strip()}\n*Created: {now_iso}*\n\n{content}\n"
        # Plain INSERT (no ON CONFLICT): a duplicate filename raises
        # UniqueViolation, caught below and retried once with a timestamped
        # filename — the same outcome as before, but without the racy
        # SELECT-then-INSERT check (two concurrent creates could both see
        # "free" and one would silently overwrite the other).
        with self._connect() as conn:
            self.ensure_schema(conn)
            with conn.cursor() as cur:
                self._ensure_user(cur, user)
                for attempt in range(2):
                    try:
                        cur.execute(
                            "INSERT INTO jarvis_notes (user_ns, title, filename, content) "
                            "VALUES (%s, %s, %s, %s)",
                            (user.namespace, title.strip(), filename, formatted),
                        )
                        break
                    except psycopg.errors.UniqueViolation:
                        if attempt == 0:
                            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                            filename = f"{clean}_{ts}.md"
                            continue
                        raise
        return {"title": title.strip(), "filename": filename,
                "relative_path": filename, "bytes_written": len(formatted.encode("utf-8"))}

    def search_notes(self, user, query):
        rows = self._fetch(
            "SELECT filename, content FROM jarvis_notes WHERE user_ns=%s ORDER BY updated_at DESC",
            (user.namespace,),
        )
        term = query.strip().lower()
        matches = []
        for row in rows:
            lines = (row["content"] or "").splitlines()
            hits = [{"line_number": i + 1, "text": ln.strip()[:200]}
                    for i, ln in enumerate(lines) if term in ln.lower()]
            if hits:
                matches.append({"filename": row["filename"], "relative_path": row["filename"],
                                "total_matches_in_file": len(hits), "snippets": hits[:5]})
        return matches

    def list_notes(self, user):
        rows = self._fetch(
            "SELECT filename, title, content, updated_at FROM jarvis_notes "
            "WHERE user_ns=%s ORDER BY updated_at DESC",
            (user.namespace,),
        )
        return [{"filename": r["filename"], "title": r["title"], "content": r["content"],
                 "modified_at": r["updated_at"].isoformat() if r.get("updated_at") else None}
                for r in rows]

    def delete_note(self, user, filename):
        n = self._exec("DELETE FROM jarvis_notes WHERE user_ns=%s AND filename=%s",
                       (user.namespace, filename))
        return n > 0

    # memories
    def list_memories(self, user):
        rows = self._fetch(
            "SELECT memory_key AS key, content, created_at, updated_at FROM jarvis_memories "
            "WHERE user_ns=%s ORDER BY memory_key",
            (user.namespace,),
        )
        return [{"key": r["key"], "content": r["content"],
                 "created_at": r["created_at"].isoformat() if r.get("created_at") else _utcnow_iso(),
                 "updated_at": r["updated_at"].isoformat() if r.get("updated_at") else _utcnow_iso()}
                for r in rows]

    def put_memory(self, user, key, content):
        clean_key = key.strip().lower()
        now = _utcnow_iso()
        # User row must exist first (jarvis_memories references jarvis_users).
        self._exec(
            "INSERT INTO jarvis_users (user_ns, email, display_name) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_ns) DO NOTHING",
            (user.namespace, user.email, user.name),
        )
        row = self._exec(
            "INSERT INTO jarvis_memories (user_ns, memory_key, content) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_ns, memory_key) DO UPDATE SET content=EXCLUDED.content, "
            "updated_at=now() RETURNING memory_key AS key, content, created_at, updated_at",
            (user.namespace, clean_key, content.strip()), fetch_one=True,
        )
        # _exec opens its own connection; ensure user row exists first via a
        # separate upsert (no-op if already present).
        if row:
            row["created_at"] = row["created_at"].isoformat() if row.get("created_at") else now
            row["updated_at"] = row["updated_at"].isoformat() if row.get("updated_at") else now
            return row
        return {"key": clean_key, "content": content.strip(), "created_at": now, "updated_at": now}

    def delete_memory(self, user, key):
        n = self._exec("DELETE FROM jarvis_memories WHERE user_ns=%s AND memory_key=%s",
                       (user.namespace, key.strip().lower()))
        return n > 0

    def clear_memories(self, user):
        n = self._exec("DELETE FROM jarvis_memories WHERE user_ns=%s", (user.namespace,))
        return n or 0

    # reminders
    _PG_REMINDER_COLS = ("id, title, due_time, notes, completed, created_at, "
                         "completed_at, due_at, recurrence, recurrence_days")

    def list_reminders(self, user, include_completed=False):
        sql = (f"SELECT {self._PG_REMINDER_COLS} "
               "FROM jarvis_reminders WHERE user_ns=%s")
        params: list = [user.namespace]
        if not include_completed:
            sql += " AND completed = FALSE"
        sql += " ORDER BY created_at"
        rows = self._fetch(sql, tuple(params))
        return [_normalise_pg_reminder(r) for r in rows]

    def add_reminder(self, user, title, due_time, notes, recurrence="none", recurrence_days=None):
        # Local imports: push_notifications imports this module's
        # get_user_store, and reminders_tools is imported lazily by the
        # file store — top-level imports here would risk cycles.
        from app.core.push_notifications import parse_due_time
        from app.tools.reminders_tools import validate_recurrence

        rec, days = validate_recurrence(recurrence, recurrence_days)
        rid = f"rem_{secrets.token_hex(4)}"
        now = _utcnow_iso()
        due_at = parse_due_time(due_time.strip())
        self._exec(
            "INSERT INTO jarvis_users (user_ns, email, display_name) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_ns) DO NOTHING",
            (user.namespace, user.email, user.name),
        )
        self._exec(
            "INSERT INTO jarvis_reminders (id, user_ns, title, due_time, notes, due_at, recurrence, recurrence_days) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (rid, user.namespace, title.strip(), due_time.strip(),
             notes.strip() if notes else None, due_at, rec, json.dumps(days)),
        )
        return {"id": rid, "title": title.strip(), "due_time": due_time.strip(),
                "notes": notes.strip() if notes else None, "completed": False,
                "created_at": now, "completed_at": None, "due_at": due_at,
                "recurrence": rec, "recurrence_days": days}

    def reschedule_reminder(self, user, reminder_id, next_due_at_iso):
        """Move a recurring reminder to its next occurrence: due_at AND
        due_time both become the next occurrence ISO string, so the list
        shows the next due time honestly. Leaves it active."""
        row = self._exec(
            f"UPDATE jarvis_reminders SET due_time=%s, due_at=%s, completed=FALSE, completed_at=NULL "
            f"WHERE user_ns=%s AND id=%s RETURNING {self._PG_REMINDER_COLS}",
            (next_due_at_iso, next_due_at_iso, user.namespace, reminder_id),
            fetch_one=True,
        )
        if not row:
            return None
        return _normalise_pg_reminder(row)

    def complete_reminder(self, user, reminder_id):
        # Piece 25: completing a recurring reminder finishes THIS
        # occurrence only — the series keeps going. It is rescheduled to
        # its next occurrence and stays active (completed=False), because
        # setting completed=True would kill the whole series. A recurring
        # reminder whose due time cannot be parsed has no next occurrence
        # to advance to, so it completes like a one-time reminder.
        row = self.get_reminder(user, reminder_id)
        if not row:
            return None
        if row.get("recurrence") in ("daily", "weekly") and row.get("due_at"):
            from app.core.push_notifications import next_occurrence

            nxt = next_occurrence(row["due_at"], row["recurrence"],
                                  row.get("recurrence_days"))
            if nxt:
                rescheduled = self.reschedule_reminder(user, reminder_id, nxt)
                if rescheduled is not None:
                    _clear_notified_mark(self, user, reminder_id)
                    return rescheduled
        row = self._exec(
            "UPDATE jarvis_reminders SET completed=TRUE, completed_at=now() "
            f"WHERE user_ns=%s AND id=%s RETURNING {self._PG_REMINDER_COLS}",
            (user.namespace, reminder_id), fetch_one=True,
        )
        if not row:
            return None
        return _normalise_pg_reminder(row)

    def delete_reminder(self, user, reminder_id):
        n = self._exec("DELETE FROM jarvis_reminders WHERE user_ns=%s AND id=%s",
                       (user.namespace, reminder_id))
        return n > 0

    def get_reminder(self, user, reminder_id):
        rows = self._fetch(
            f"SELECT {self._PG_REMINDER_COLS} "
            "FROM jarvis_reminders WHERE user_ns=%s AND id=%s",
            (user.namespace, reminder_id),
        )
        if not rows:
            return None
        return _normalise_pg_reminder(rows[0])

    # Piece 27: shortcuts (Postgres backend — jarvis_shortcuts)
    def list_shortcuts(self, user):
        rows = self._fetch(
            "SELECT id, label, prompt, created_at FROM jarvis_shortcuts "
            "WHERE user_ns=%s ORDER BY created_at",
            (user.namespace,),
        )
        return [{
            "id": r["id"],
            "label": r["label"],
            "prompt": r["prompt"],
            "created_at": r["created_at"].isoformat() if r.get("created_at") else _utcnow_iso(),
        } for r in rows]

    def add_shortcut(self, user, label, prompt):
        from app.tools.shortcuts_tools import MAX_SHORTCUTS_PER_USER, SHORTCUTS_CAP_MESSAGE

        rows = self._fetch(
            "SELECT COUNT(*) AS n FROM jarvis_shortcuts WHERE user_ns=%s",
            (user.namespace,),
        )
        if rows and int(rows[0].get("n") or 0) >= MAX_SHORTCUTS_PER_USER:
            raise ValueError(SHORTCUTS_CAP_MESSAGE)
        sid = f"sc_{secrets.token_hex(4)}"
        now = _utcnow_iso()
        self._exec(
            "INSERT INTO jarvis_users (user_ns, email, display_name) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_ns) DO NOTHING",
            (user.namespace, user.email, user.name),
        )
        self._exec(
            "INSERT INTO jarvis_shortcuts (id, user_ns, label, prompt) "
            "VALUES (%s, %s, %s, %s)",
            (sid, user.namespace, label.strip(), prompt.strip()),
        )
        return {"id": sid, "label": label.strip(), "prompt": prompt.strip(),
                "created_at": now}

    def delete_shortcut(self, user, shortcut_id):
        n = self._exec("DELETE FROM jarvis_shortcuts WHERE user_ns=%s AND id=%s",
                       (user.namespace, shortcut_id))
        return n > 0

    # BYOK key
    def save_key(self, user, encrypted, hint):
        self._exec(
            "INSERT INTO jarvis_users (user_ns, email, display_name) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_ns) DO NOTHING",
            (user.namespace, user.email, user.name),
        )
        self._exec(
            "INSERT INTO jarvis_user_keys (user_ns, encrypted_key, key_hint) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_ns) DO UPDATE SET encrypted_key=EXCLUDED.encrypted_key, "
            "key_hint=EXCLUDED.key_hint, created_at=now()",
            (user.namespace, encrypted, hint),
        )

    def load_key(self, user):
        rows = self._fetch("SELECT encrypted_key FROM jarvis_user_keys WHERE user_ns=%s",
                           (user.namespace,))
        if not rows:
            return None
        val = rows[0]["encrypted_key"]
        return bytes(val) if val is not None else None

    def key_meta(self, user):
        rows = self._fetch("SELECT key_hint AS hint, created_at FROM jarvis_user_keys WHERE user_ns=%s",
                           (user.namespace,))
        if not rows:
            return None
        return {"hint": rows[0].get("hint"),
                "created_at": rows[0]["created_at"].isoformat() if rows[0].get("created_at") else None}

    def delete_key(self, user):
        n = self._exec("DELETE FROM jarvis_user_keys WHERE user_ns=%s", (user.namespace,))
        return n > 0

    # Google OAuth tokens
    def save_google_tokens(self, user, encrypted, account_email, scopes):
        self._exec(
            "INSERT INTO jarvis_users (user_ns, email, display_name) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_ns) DO NOTHING",
            (user.namespace, user.email, user.name),
        )
        self._exec(
            "INSERT INTO jarvis_google_tokens (user_ns, encrypted_payload, account_email, scopes) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (user_ns) DO UPDATE SET encrypted_payload=EXCLUDED.encrypted_payload, "
            "account_email=EXCLUDED.account_email, scopes=EXCLUDED.scopes, connected_at=now()",
            (user.namespace, encrypted, account_email, " ".join(scopes or [])),
        )

    def load_google_tokens(self, user):
        rows = self._fetch("SELECT encrypted_payload FROM jarvis_google_tokens WHERE user_ns=%s",
                           (user.namespace,))
        if not rows:
            return None
        val = rows[0]["encrypted_payload"]
        return bytes(val) if val is not None else None

    def google_tokens_meta(self, user):
        rows = self._fetch(
            "SELECT account_email, scopes, connected_at FROM jarvis_google_tokens WHERE user_ns=%s",
            (user.namespace,),
        )
        if not rows:
            return None
        row = rows[0]
        scopes = (row.get("scopes") or "").split() if isinstance(row.get("scopes"), str) else []
        return {"account_email": row.get("account_email"), "scopes": scopes,
                "connected_at": row["connected_at"].isoformat() if row.get("connected_at") else None}

    def delete_google_tokens(self, user):
        n = self._exec("DELETE FROM jarvis_google_tokens WHERE user_ns=%s", (user.namespace,))
        return n > 0

    # -- Universal Phase 1: devices / pairing codes / commands (Postgres) --
    def _ensure_user_row(self, ns: str) -> None:
        self._exec(
            "INSERT INTO jarvis_users (user_ns) VALUES (%s) ON CONFLICT (user_ns) DO NOTHING",
            (ns,),
        )

    def create_pairing_code(self, user):
        from app.core.devices import generate_pairing_code, hash_pairing_code

        ns = _ns_of(user)
        self._ensure_user_row(ns)
        code = generate_pairing_code()
        self._exec(
            "UPDATE jarvis_device_pairing_codes SET used=TRUE "
            "WHERE user_ns=%s AND used=FALSE AND expires_at > now()",
            (ns,),
        )
        row = self._exec(
            "INSERT INTO jarvis_device_pairing_codes (user_ns, code_hash, expires_at) "
            "VALUES (%s, %s, now() + (%s || ' seconds')::interval) "
            "RETURNING expires_at",
            (ns, hash_pairing_code(code), str(settings.REMOTE_PAIRING_CODE_TIMEOUT_SECONDS)),
            fetch_one=True,
        )
        return {"pairing_code": code,
                "expires_in_seconds": settings.REMOTE_PAIRING_CODE_TIMEOUT_SECONDS,
                "expires_at": _iso(row["expires_at"]) if row else None}

    def consume_pairing_code(self, code):
        from app.core.devices import hash_pairing_code

        row = self._exec(
            "UPDATE jarvis_device_pairing_codes SET used=TRUE "
            "WHERE code_hash=%s AND used=FALSE AND expires_at > now() "
            "RETURNING user_ns",
            (hash_pairing_code(code),),
            fetch_one=True,
        )
        return row["user_ns"] if row else None

    def register_device(self, user, name, device_type, platform, app_version, token_hash, token_hint):
        import psycopg

        ns = _ns_of(user)
        self._ensure_user_row(ns)
        try:
            row = self._exec(
                "INSERT INTO jarvis_devices (user_ns, name, device_type, platform, "
                "app_version, token_hash, token_hint) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "RETURNING id, user_ns, name, device_type, platform, app_version, "
            "status, token_hash, token_hint, last_seen_at, last_status, last_status_at, created_at, updated_at",
                (ns, name, device_type, platform, app_version, token_hash, token_hint),
                fetch_one=True,
            )
        except psycopg.errors.UniqueViolation as e:
            raise ValueError(f"A device named '{name}' is already paired.") from e
        return _device_row(row)

    def list_devices(self, user):
        rows = self._fetch(
            "SELECT id, user_ns, name, device_type, platform, app_version, status, "
            "token_hash, token_hint, last_seen_at, last_status, last_status_at, created_at, updated_at "
            "FROM jarvis_devices WHERE user_ns=%s ORDER BY created_at",
            (_ns_of(user),),
        )
        return [_device_row(r) for r in rows]

    def get_device(self, user, device_id):
        rows = self._fetch(
            "SELECT id, user_ns, name, device_type, platform, app_version, status, "
            "token_hash, token_hint, last_seen_at, last_status, last_status_at, created_at, updated_at "
            "FROM jarvis_devices WHERE user_ns=%s AND id=%s",
            (_ns_of(user), device_id),
        )
        return _device_row(rows[0]) if rows else None

    def get_device_by_token_hash(self, token_hash):
        rows = self._fetch(
            "SELECT user_ns, id AS device_id, status FROM jarvis_devices WHERE token_hash=%s",
            (token_hash,),
        )
        if not rows:
            return None
        return {"user_ns": rows[0]["user_ns"], "device_id": str(rows[0]["device_id"]),
                "status": rows[0]["status"]}

    def approve_device(self, user, device_id):
        row = self._exec(
            "UPDATE jarvis_devices SET status='approved', updated_at=now() "
            "WHERE user_ns=%s AND id=%s AND status='pending' "
            "RETURNING id, user_ns, name, device_type, platform, app_version, "
            "status, token_hash, token_hint, last_seen_at, last_status, last_status_at, created_at, updated_at",
            (_ns_of(user), device_id),
            fetch_one=True,
        )
        return _device_row(row) if row else None

    def delete_device(self, user, device_id):
        self.cancel_open_commands_for_device(user, device_id)
        n = self._exec("DELETE FROM jarvis_devices WHERE user_ns=%s AND id=%s",
                       (_ns_of(user), device_id))
        return (n or 0) > 0

    def touch_device_last_seen(self, user, device_id):
        row = self._exec(
            "UPDATE jarvis_devices SET last_seen_at=now(), updated_at=now() "
            "WHERE user_ns=%s AND id=%s "
            "RETURNING id, user_ns, name, device_type, platform, app_version, "
            "status, token_hash, token_hint, last_seen_at, last_status, last_status_at, created_at, updated_at",
            (_ns_of(user), device_id),
            fetch_one=True,
        )
        return _device_row(row) if row else None

    def update_device_status(self, user, device_id, status_dict):
        row = self._exec(
            "UPDATE jarvis_devices SET last_status=%s::jsonb, last_status_at=now(), "
            "updated_at=now() WHERE user_ns=%s AND id=%s "
            "RETURNING id, user_ns, name, device_type, platform, app_version, "
            "status, token_hash, token_hint, last_seen_at, last_status, last_status_at, created_at, updated_at",
            (json.dumps(status_dict or {}), _ns_of(user), device_id),
            fetch_one=True,
        )
        return _device_row(row) if row else None

    def _expire_pg_commands(self, ns: str, device_id: Optional[str] = None) -> None:
        sql = ("UPDATE jarvis_device_commands SET status='expired', updated_at=now() "
               "WHERE user_ns=%s AND status IN ('pending_confirmation', 'queued', 'delivered') "
               "AND expires_at <= now()")
        params: list = [ns]
        if device_id is not None:
            sql += " AND device_id=%s"
            params.append(device_id)
        self._exec(sql, tuple(params))

    def enqueue_command(self, user, device_id, command_type, arguments, requires_confirmation):
        ns = _ns_of(user)
        status = "pending_confirmation" if requires_confirmation else "queued"
        row = self._exec(
            "INSERT INTO jarvis_device_commands (user_ns, device_id, command_type, "
            "arguments, requires_confirmation, status, expires_at) "
            "VALUES (%s, %s, %s, %s::jsonb, %s, %s, now() + (%s || ' seconds')::interval) "
            "RETURNING id, user_ns, device_id, command_type, arguments, "
            "requires_confirmation, status, result_output, result_error, created_at, "
            "updated_at, delivered_at, completed_at, expires_at",
            (ns, device_id, command_type, json.dumps(arguments or {}),
             bool(requires_confirmation), status, str(settings.DEVICE_COMMAND_TTL_SECONDS)),
            fetch_one=True,
        )
        return _command_row(row)

    def list_commands(self, user, device_id=None, status=None, limit=None):
        ns = _ns_of(user)
        self._expire_pg_commands(ns, device_id)
        sql = ("SELECT id, user_ns, device_id, command_type, arguments, "
               "requires_confirmation, status, result_output, result_error, created_at, "
               "updated_at, delivered_at, completed_at, expires_at "
               "FROM jarvis_device_commands WHERE user_ns=%s")
        params: list = [ns]
        if device_id is not None:
            sql += " AND device_id=%s"
            params.append(device_id)
        if status is not None:
            sql += " AND status=%s"
            params.append(status)
        sql += " ORDER BY created_at DESC"
        if limit is not None:
            sql += " LIMIT %s"
            params.append(max(0, int(limit)))
        return [_command_row(r) for r in self._fetch(sql, tuple(params))]

    def get_command(self, user, command_id):
        ns = _ns_of(user)
        self._expire_pg_commands(ns)
        rows = self._fetch(
            "SELECT id, user_ns, device_id, command_type, arguments, "
            "requires_confirmation, status, result_output, result_error, created_at, "
            "updated_at, delivered_at, completed_at, expires_at "
            "FROM jarvis_device_commands WHERE user_ns=%s AND id=%s",
            (ns, command_id),
        )
        return _command_row(rows[0]) if rows else None

    def claim_pending_commands(self, user, device_id):
        ns = _ns_of(user)
        self._expire_pg_commands(ns, str(device_id))
        # Atomic claim: only rows still queued and unexpired flip to
        # delivered, oldest first, max 10 — a second poll cannot see them.
        rows = self._fetch(
            "UPDATE jarvis_device_commands SET status='delivered', delivered_at=now(), "
            "updated_at=now() WHERE id IN ("
            "  SELECT id FROM jarvis_device_commands WHERE user_ns=%s AND device_id=%s "
            "  AND status='queued' AND expires_at > now() ORDER BY created_at ASC LIMIT 10"
            ") RETURNING id, user_ns, device_id, command_type, arguments, "
            "requires_confirmation, status, result_output, result_error, created_at, "
            "updated_at, delivered_at, completed_at, expires_at",
            (ns, device_id),
        )
        self.touch_device_last_seen(ns, str(device_id))
        return [_command_row(r) for r in rows]

    def confirm_command(self, user, command_id, approve):
        row = self._exec(
            "UPDATE jarvis_device_commands SET status=%s, updated_at=now() "
            "WHERE user_ns=%s AND id=%s AND status='pending_confirmation' "
            "RETURNING id, user_ns, device_id, command_type, arguments, "
            "requires_confirmation, status, result_output, result_error, created_at, "
            "updated_at, delivered_at, completed_at, expires_at",
            ("queued" if approve else "denied", _ns_of(user), command_id),
            fetch_one=True,
        )
        return _command_row(row) if row else None

    def cancel_command(self, user, command_id):
        row = self._exec(
            "UPDATE jarvis_device_commands SET status='cancelled', updated_at=now() "
            "WHERE user_ns=%s AND id=%s AND status IN ('pending_confirmation', 'queued', 'delivered') "
            "RETURNING id, user_ns, device_id, command_type, arguments, "
            "requires_confirmation, status, result_output, result_error, created_at, "
            "updated_at, delivered_at, completed_at, expires_at",
            (_ns_of(user), command_id),
            fetch_one=True,
        )
        return _command_row(row) if row else None

    def report_command_result(self, user, device_id, command_id, status, output, error):
        from app.core.devices import RESULT_OUTPUT_MAX_CHARS

        row = self._exec(
            "UPDATE jarvis_device_commands SET status=%s, "
            "result_output=%s, result_error=%s, completed_at=now(), updated_at=now() "
            "WHERE user_ns=%s AND device_id=%s AND id=%s AND status='delivered' "
            "RETURNING id, user_ns, device_id, command_type, arguments, "
            "requires_confirmation, status, result_output, result_error, created_at, "
            "updated_at, delivered_at, completed_at, expires_at",
            (status,
             (output or "")[:RESULT_OUTPUT_MAX_CHARS] if output else None,
             (error or "")[:RESULT_OUTPUT_MAX_CHARS] if error else None,
             _ns_of(user), device_id, command_id),
            fetch_one=True,
        )
        return _command_row(row) if row else None

    def cancel_open_commands_for_device(self, user, device_id):
        n = self._exec(
            "UPDATE jarvis_device_commands SET status='cancelled', updated_at=now() "
            "WHERE user_ns=%s AND device_id=%s "
            "AND status IN ('pending_confirmation', 'queued', 'delivered')",
            (_ns_of(user), device_id),
        )
        return n or 0

    # chat history
    def append_chat(self, user, role, content):
        self._exec(
            "INSERT INTO jarvis_users (user_ns, email, display_name) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_ns) DO NOTHING",
            (user.namespace, user.email, user.name),
        )
        self._exec("INSERT INTO jarvis_chat_history (user_ns, role, content) VALUES (%s, %s, %s)",
                   (user.namespace, role, content))

    def list_chat(self, user, limit=50):
        rows = self._fetch(
            "SELECT role, content, created_at FROM jarvis_chat_history "
            "WHERE user_ns=%s ORDER BY created_at DESC, id DESC LIMIT %s",
            (user.namespace, limit),
        )
        out = [{"role": r["role"], "content": r["content"],
                "created_at": r["created_at"].isoformat() if r.get("created_at") else None}
               for r in reversed(rows)]
        return out

    def search_chat(self, user, query, limit=20):
        # Per-user isolation is structural: every predicate is scoped to
        # this user's namespace (user_ns = sha256 of the Google sub), so
        # no other user's rows can match. ILIKE gives case-insensitive
        # matching; LIKE wildcards in the query are escaped so they match
        # literally. The content column has no trigram/full-text index, so
        # Postgres scans the user's own rows (bounded by the
        # idx_chat_user_created index on user_ns) — acceptable at chat
        # history scale; do not invent an index here.
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        count_rows = self._fetch(
            "SELECT COUNT(*) AS n FROM jarvis_chat_history "
            "WHERE user_ns=%s AND content ILIKE %s ESCAPE '\\'",
            (user.namespace, pattern),
        )
        total = int(count_rows[0]["n"]) if count_rows else 0
        rows = self._fetch(
            "SELECT role, content, created_at, "
            "(SELECT COUNT(*) FROM jarvis_chat_history h2 WHERE h2.user_ns=%s "
            "AND (h2.created_at, h2.id) < (h.created_at, h.id)) AS idx "
            "FROM jarvis_chat_history h "
            "WHERE h.user_ns=%s AND h.content ILIKE %s ESCAPE '\\' "
            "ORDER BY h.created_at ASC, h.id ASC LIMIT %s",
            (user.namespace, user.namespace, pattern, limit),
        )
        results = [{"role": r["role"], "content": r["content"],
                    "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
                    "index": int(r["idx"])} for r in rows]
        return {"results": results, "total": total}

    # action log
    def append_action(self, user, entry):
        self._exec(
            "INSERT INTO jarvis_action_log (user_ns, tool_name, status, details, execution_time_ms) "
            "VALUES (%s, %s, %s, %s, %s)",
            (user.namespace, entry.get("tool_name", ""), entry.get("status", ""),
             (entry.get("details") or "")[:300], entry.get("execution_time_ms")),
        )

    def recent_actions(self, user, limit=50):
        rows = self._fetch(
            "SELECT created_at AS timestamp, tool_name, status, details, execution_time_ms "
            "FROM jarvis_action_log WHERE user_ns=%s ORDER BY created_at DESC, id DESC LIMIT %s",
            (user.namespace, limit),
        )
        out = []
        for r in rows:
            r["timestamp"] = r["timestamp"].isoformat() if r.get("timestamp") else _utcnow_iso()
            out.append(r)
        return list(reversed(out))

    # usage
    def record_usage(self, user, kind):
        self._exec("INSERT INTO jarvis_usage (user_ns, kind) VALUES (%s, %s)",
                   (user.namespace, kind))

    def count_usage_since(self, user, kind, since_ts):
        since = datetime.datetime.fromtimestamp(since_ts, tz=datetime.timezone.utc)
        rows = self._fetch(
            "SELECT COUNT(*) AS n FROM jarvis_usage WHERE user_ns=%s AND kind=%s AND created_at >= %s",
            (user.namespace, kind, since),
        )
        return int(rows[0]["n"]) if rows else 0

    def count_usage_both(self, user, kind, hour_since_ts, day_since_ts):
        # ONE query (and one connection) for both windows — the usage
        # check runs before the model call, so a second COUNT query is a
        # second Neon connection setup on a cold chat.
        hour_since = datetime.datetime.fromtimestamp(hour_since_ts, tz=datetime.timezone.utc)
        day_since = datetime.datetime.fromtimestamp(day_since_ts, tz=datetime.timezone.utc)
        rows = self._fetch(
            "SELECT COUNT(*) FILTER (WHERE created_at >= %s) AS hour_n, "
            "COUNT(*) FILTER (WHERE created_at >= %s) AS day_n "
            "FROM jarvis_usage WHERE user_ns=%s AND kind=%s AND created_at >= %s",
            (hour_since, day_since, user.namespace, kind, day_since),
        )
        if not rows:
            return (0, 0)
        return (int(rows[0]["hour_n"]), int(rows[0]["day_n"]))

    def record_chat_turn_and_usage(self, user, user_message, reply, kind="gemini"):
        # All three INSERTs on ONE connection: a chat reply must not wait
        # for three separate Neon connection setups after the model has
        # already answered (two append_chat + one record_usage).
        with self._connect() as conn:
            self.ensure_schema(conn)
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO jarvis_users (user_ns, email, display_name) VALUES (%s, %s, %s) "
                    "ON CONFLICT (user_ns) DO NOTHING",
                    (user.namespace, user.email, user.name),
                )
                cur.execute(
                    "INSERT INTO jarvis_chat_history (user_ns, role, content) VALUES (%s, %s, %s)",
                    (user.namespace, "user", user_message.strip()),
                )
                cur.execute(
                    "INSERT INTO jarvis_chat_history (user_ns, role, content) VALUES (%s, %s, %s)",
                    (user.namespace, "assistant", reply or ""),
                )
                cur.execute(
                    "INSERT INTO jarvis_usage (user_ns, kind) VALUES (%s, %s)",
                    (user.namespace, kind),
                )

    # per-user settings
    def get_setting(self, user, key):
        rows = self._fetch(
            "SELECT setting_value FROM jarvis_user_settings WHERE user_ns=%s AND setting_key=%s",
            (user.namespace, key),
        )
        if not rows:
            return None
        try:
            return json.loads(rows[0]["setting_value"])
        except Exception:
            return rows[0]["setting_value"]

    def set_setting(self, user, key, value):
        self._exec(
            "INSERT INTO jarvis_users (user_ns, email, display_name) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_ns) DO NOTHING",
            (user.namespace, user.email, user.name),
        )
        self._exec(
            "INSERT INTO jarvis_user_settings (user_ns, setting_key, setting_value) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_ns, setting_key) DO UPDATE SET setting_value=EXCLUDED.setting_value, updated_at=now()",
            (user.namespace, key, json.dumps(value)),
        )

    def list_push_subscribed_namespaces(self) -> List[str]:
        """Namespaces with a non-empty stored ``push_subscriptions`` list.

        The JSON is parsed in Python so a bad row is skipped, never
        raised — one bad row must not break the sweep. A database error
        returns an empty list (the sweep then notifies nobody) rather
        than raising into the scheduled endpoint.
        """
        try:
            rows = self._fetch(
                "SELECT user_ns, setting_value FROM jarvis_user_settings "
                "WHERE setting_key='push_subscriptions'"
            )
        except Exception:
            return []
        namespaces: List[str] = []
        for row in rows:
            try:
                raw = row.get("setting_value")
                value = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(value, list) and value:
                    namespaces.append(row.get("user_ns"))
            except Exception:
                continue
        return [ns for ns in namespaces if isinstance(ns, str) and ns]

    def list_extension_token_namespaces(self) -> List[str]:
        """Namespaces with a non-empty stored ``extension_tokens`` list.

        The JSON is parsed in Python so a bad row is skipped, never
        raised — one bad row must not break verification. A database
        error returns an empty list rather than raising into the auth
        path. Returns namespace strings only — never token values or
        hashes.
        """
        try:
            rows = self._fetch(
                "SELECT user_ns, setting_value FROM jarvis_user_settings "
                "WHERE setting_key='extension_tokens'"
            )
        except Exception:
            return []
        namespaces: List[str] = []
        for row in rows:
            try:
                raw = row.get("setting_value")
                value = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(value, list) and value:
                    namespaces.append(row.get("user_ns"))
            except Exception:
                continue
        return [ns for ns in namespaces if isinstance(ns, str) and ns]

    def clear_all_user_data(self, user):
        counts: Dict[str, int] = {}
        for table, label in (("jarvis_notes", "notes"), ("jarvis_reminders", "reminders"),
                             ("jarvis_memories", "memories"), ("jarvis_chat_history", "chat"),
                             ("jarvis_shortcuts", "shortcuts"),
                             ("jarvis_usage", "usage"), ("jarvis_action_log", "actions"),
                             ("jarvis_device_commands", "device_commands"),
                             ("jarvis_devices", "devices"),
                             ("jarvis_device_pairing_codes", "pairing_codes")):
            n = self._exec(f"DELETE FROM {table} WHERE user_ns=%s", (user.namespace,))
            counts[label] = n or 0
        # Push subscriptions are live delivery endpoints: a wipe must stop
        # push notifications for this user (other settings survive — they
        # are preferences, not delivery).
        n = self._exec(
            "DELETE FROM jarvis_user_settings WHERE user_ns=%s "
            "AND setting_key IN ('push_subscriptions', 'push_notified_reminder_ids')",
            (user.namespace,),
        )
        counts["push_settings"] = n or 0
        counts["screenshots"] = 0  # screenshots cannot exist in cloud mode
        return counts


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

_store: Optional[UserStore] = None


def memory_enabled_for(user: Optional[UserIdentity] = None) -> bool:
    """Per-user memory toggle: a stored per-user value wins, otherwise the
    global ``MEMORY_ENABLED`` default (ON). Never raises — a store error
    falls back to the global default so chat never breaks on a toggle read."""
    u = resolve_user(user)
    try:
        val = get_user_store().get_setting(u, "memory_enabled")
    except Exception:
        val = None
    if val is None:
        return bool(settings.MEMORY_ENABLED)
    return bool(val)


def set_memory_enabled(user: Optional[UserIdentity], enabled: bool) -> None:
    get_user_store().set_setting(resolve_user(user), "memory_enabled", bool(enabled))


def get_user_store() -> UserStore:
    """Return the active store: Postgres when DATABASE_URL is set, else files."""
    global _store
    if _store is not None:
        return _store
    dsn = (settings.DATABASE_URL or "").strip()
    if dsn:
        _store = PostgresUserStore(dsn)
    else:
        _store = FileUserStore()
    return _store


def reset_user_store() -> None:
    global _store
    _store = None


def uses_postgres() -> bool:
    return isinstance(get_user_store(), PostgresUserStore)

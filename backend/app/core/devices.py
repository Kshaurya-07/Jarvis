"""Universal Phase 1: paired devices + device commands (backend core).

Design:
* A *device* is a laptop/phone/tablet the user pairs with a one-time
  6-digit code. Pairing mints a per-device secret (``devsec_...``) shown
  exactly once; only its HMAC-SHA256 hash (keyed by SESSION_SECRET) is
  stored, exactly like a password hash — the secret itself is never
  persisted, logged, or returned again.
* The laptop bridge authenticates with ``X-Device-Id`` + ``Authorization:
  Bearer <device_secret>`` (``require_device`` below). A device secret is
  NOT a JWT and is never accepted by ``require_user``; a Google JWT is
  never accepted by ``require_device``. A secret grants exactly one
  capability: poll/report for that one device.
* Commands are allowlisted (``DEVICE_COMMAND_ALLOWLIST``) — there is no
  arbitrary shell/Python path, by construction. ``requires_confirmation``
  is computed server-side from ``REQUIRES_CONFIRMATION`` at enqueue;
  a client-supplied value is ignored (the API schema has no such field).
  ``pending_confirmation`` commands are never returned by poll; one
  confirmation covers exactly one command.
* Pairing codes are 6 digits, hashed with SHA-256, single-active per
  user, 300 s TTL, single-use (atomic consume in the store).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Optional

from fastapi import HTTPException, Request, status

from app.core.config import settings
from app.core.logger import app_logger
from app.core.rate_limiter import device_auth_rate_limiter

# --- Command allowlist (Phase 1 — ONLY these command_types) -------------
DEVICE_COMMAND_ALLOWLIST: FrozenSet[str] = frozenset({
    "ping",  # synthetic: no tool; bridge replies succeeded immediately
    "get_battery_status",
    "get_storage_status",
    "get_memory_status",
    "list_files",
    "read_text_file",
    "create_note",
    "open_application",
    "capture_screenshot",
    # Piece 12: device controls (laptop/bridge only — never Companion).
    "get_volume",
    "set_volume",
    "mute_volume",
    "unmute_volume",
    "get_brightness",
    "set_brightness",
    "get_wifi_status",
})

# Commands that stay pending_confirmation until the user approves exactly
# that one command in the Companion. Everything else queues immediately.
REQUIRES_CONFIRMATION: FrozenSet[str] = frozenset({
    "create_note",
    "create_reminder",
    "open_application",
    "capture_screenshot",
})

# --- Piece 10: laptop-to-phone commands -----------------------------------
# A linked Companion browser (app_version "companion-web-1.0") can only
# receive these command types — never laptop-only actions such as
# open_application or capture_screenshot. "ping" is shared by both kinds.

COMPANION_APP_VERSION = "companion-web-1.0"

PHONE_COMMAND_ALLOWLIST: FrozenSet[str] = frozenset({
    "ping",
    "create_reminder",
    "show_notification",
    "open_view",
})

PHONE_COMMAND_VIEWS: FrozenSet[str] = frozenset({
    "chat", "ideas", "library", "connectors", "activity", "devices", "settings",
})

# Deliberately OUT of v1: arbitrary shell/Python (no such tool exists),
# delete_reminder / forget_item / delete_note (no remote deletion),
# browser_* (Phase 2), a Wi-Fi TOGGLE (destructive — it could drop the
# bridge's own connection; Wi-Fi status is read-only), and cloud-side
# tools (they already run on the server).

DEVICE_TYPES: FrozenSet[str] = frozenset({"laptop", "phone", "tablet", "other"})

# Open (not yet terminal) command statuses. Used for caps and for
# revoke/cancel sweeps.
OPEN_COMMAND_STATUSES: FrozenSet[str] = frozenset({
    "pending_confirmation", "queued", "delivered",
})
TERMINAL_COMMAND_STATUSES: FrozenSet[str] = frozenset({
    "succeeded", "failed", "expired", "cancelled", "denied",
})

RESULT_OUTPUT_MAX_CHARS = 4096


# --- Device secrets ------------------------------------------------------

def generate_device_secret() -> str:
    """A new per-device secret, shown to the bridge exactly once."""
    return "devsec_" + secrets.token_urlsafe(32)


def _hmac_key() -> bytes:
    secret = settings.SESSION_SECRET
    if not secret or len(secret) < 32:
        raise RuntimeError(
            "SESSION_SECRET is missing or too short to hash device secrets."
        )
    return secret.encode("utf-8")


def hash_device_secret(secret: str) -> str:
    """HMAC-SHA256 hex of a device secret. Never store or log the secret."""
    return hmac.new(_hmac_key(), secret.encode("utf-8"), hashlib.sha256).hexdigest()


def device_secret_matches(secret: str, token_hash: str) -> bool:
    """Constant-time check of a presented secret against a stored hash."""
    try:
        return hmac.compare_digest(hash_device_secret(secret), token_hash)
    except Exception:
        return False


def token_hint_for_secret(secret: str) -> str:
    """Last 4 chars of the secret, for display only (never the secret)."""
    return secret[-4:]


# --- Pairing codes ---------------------------------------------------------

def generate_pairing_code() -> str:
    """A 6-digit code (100000-999999), cryptographically random."""
    return str(secrets.randbelow(900000) + 100000)


def hash_pairing_code(code: str) -> str:
    """SHA-256 hex of a pairing code. Plaintext is never stored."""
    return hashlib.sha256(code.strip().encode("utf-8")).hexdigest()


# --- Command argument validation ------------------------------------------

def validate_device_command_args(command_type: str, arguments: Any) -> Dict[str, Any]:
    """Validate a command's arguments against the allowlist.

    Delegates per-type validation to the tool registry's own validator
    (``registry._validate_args``) so device commands and chat tools can
    never drift apart on what counts as valid arguments. ``ping`` takes
    no arguments. Any ``confirmation_id`` supplied by the caller is
    stripped: device-command confirmation lives in the DB
    (pending_confirmation -> confirm endpoint), not in a tool token.
    Raises ValueError on an unknown type or bad arguments.
    """
    if command_type not in DEVICE_COMMAND_ALLOWLIST:
        raise ValueError(
            f"Unknown command type '{command_type}'. "
            f"Allowed: {', '.join(sorted(DEVICE_COMMAND_ALLOWLIST))}."
        )
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ValueError("Command arguments must be a JSON object.")
    args = {k: v for k, v in arguments.items() if k != "confirmation_id"}
    if command_type == "ping":
        return {}
    from app.tools.registry import tool_registry

    validated = tool_registry._validate_args(command_type, args)
    if command_type == "open_application":
        from app.tools.app_control_tools import ALLOWED_APPLICATIONS

        app_key = str(validated.get("app_name", "")).strip().lower()
        if app_key not in ALLOWED_APPLICATIONS:
            raise ValueError(
                f"Application '{validated.get('app_name')}' is not in the "
                f"server-side allowlist: {', '.join(sorted(ALLOWED_APPLICATIONS))}."
            )
        validated["app_name"] = app_key
    return validated


def requires_confirmation_for(command_type: str) -> bool:
    """Server-side confirmation gate for a command type."""
    return command_type in REQUIRES_CONFIRMATION


def target_kind_for_device(device_row: Any) -> str:
    """Return "companion" for a linked Companion browser, else "bridge".

    A linked Companion is identified by its server-set app_version
    (``COMPANION_APP_VERSION``); every other device is a bridge machine.
    """
    if isinstance(device_row, dict) and device_row.get("app_version") == COMPANION_APP_VERSION:
        return "companion"
    return "bridge"


def validate_phone_command_args(command_type: str, arguments: Any) -> Dict[str, Any]:
    """Validate a command's arguments against the phone allowlist.

    Mirrors ``validate_device_command_args`` for laptop commands, but
    only the phone actions in ``PHONE_COMMAND_ALLOWLIST`` are accepted.
    ``create_reminder`` delegates to the tool registry's own validator
    so phone commands and chat tools can never drift apart. Any
    ``confirmation_id`` supplied by the caller is stripped. Raises
    ValueError on an unknown type or bad arguments.
    """
    if command_type not in PHONE_COMMAND_ALLOWLIST:
        raise ValueError(
            f"Unknown phone command type '{command_type}'. "
            f"Allowed phone actions: {', '.join(sorted(PHONE_COMMAND_ALLOWLIST))}."
        )
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ValueError("Command arguments must be a JSON object.")
    args = {k: v for k, v in arguments.items() if k != "confirmation_id"}
    if command_type == "ping":
        return {}
    if command_type == "create_reminder":
        from app.tools.registry import tool_registry

        return tool_registry._validate_args("create_reminder", args)
    if command_type == "show_notification":
        title = args.get("title")
        if not title or not isinstance(title, str) or not title.strip():
            raise ValueError("Argument 'title' is required and must be a non-empty string.")
        title = title.strip()
        if len(title) > 200:
            raise ValueError("Argument 'title' must be at most 200 characters.")
        body = args.get("body", "")
        if body is None:
            body = ""
        if not isinstance(body, str):
            raise ValueError("Argument 'body' must be a string.")
        if len(body) > 500:
            raise ValueError("Argument 'body' must be at most 500 characters.")
        return {"title": title, "body": body}
    if command_type == "open_view":
        view = args.get("view")
        if not view or not isinstance(view, str) or not view.strip():
            raise ValueError("Argument 'view' is required and must be a non-empty string.")
        view = view.strip()
        if view not in PHONE_COMMAND_VIEWS:
            raise ValueError(
                f"Unknown view '{view}'. "
                f"Allowed views: {', '.join(sorted(PHONE_COMMAND_VIEWS))}."
            )
        return {"view": view}
    # Unreachable: the allowlist check above covers every type.
    raise ValueError(
        f"Unknown phone command type '{command_type}'. "
        f"Allowed phone actions: {', '.join(sorted(PHONE_COMMAND_ALLOWLIST))}."
    )


# --- Live status (Piece 4) ------------------------------------------------
# The bridge POSTs a live-status snapshot for its device. The server
# sanitizes it hard: only the contract keys survive, numbers are coerced
# into range, processes are capped at 10, and any client-supplied
# ``reported_at`` is dropped — the server stamps its own timestamp.

LIVE_STATUS_MAX_JSON_BYTES = 4096
LIVE_STATUS_MAX_PROCESSES = 10


def sanitize_live_status(payload: Any) -> Dict[str, Any]:
    """Sanitize a bridge-reported live-status object.

    Allows only the contract keys, coerces numbers into range, caps
    processes at 10, drops everything else. Raises ValueError on a
    non-object payload. ``reported_at`` is deliberately NOT accepted
    here — the route stamps it server-side.
    """
    if not isinstance(payload, dict):
        raise ValueError("Live status must be a JSON object.")
    out: Dict[str, Any] = {}

    def _num(value: Any, lo: Optional[float] = None,
             hi: Optional[float] = None) -> Optional[float]:
        try:
            n = float(value)
        except (TypeError, ValueError):
            return None
        if n != n:  # NaN
            return None
        if lo is not None:
            n = max(lo, n)
        if hi is not None:
            n = min(hi, n)
        return n

    def _int_bytes(value: Any) -> Optional[int]:
        n = _num(value, lo=0)
        return int(n) if n is not None else None

    if isinstance(payload.get("platform"), str) and payload["platform"].strip():
        out["platform"] = payload["platform"].strip()[:100]
    out["battery_percent"] = _num(payload.get("battery_percent"), 0, 100)
    out["power_plugged"] = payload.get("power_plugged") if isinstance(
        payload.get("power_plugged"), bool) else None
    out["memory_percent"] = _num(payload.get("memory_percent"), 0, 100)
    out["memory_total_bytes"] = _int_bytes(payload.get("memory_total_bytes"))
    out["memory_available_bytes"] = _int_bytes(payload.get("memory_available_bytes"))
    out["storage_total_bytes"] = _int_bytes(payload.get("storage_total_bytes"))
    out["storage_free_bytes"] = _int_bytes(payload.get("storage_free_bytes"))
    processes: List[Dict[str, Any]] = []
    raw_processes = payload.get("processes")
    if isinstance(raw_processes, list):
        for proc in raw_processes[:LIVE_STATUS_MAX_PROCESSES]:
            if not isinstance(proc, dict):
                continue
            name = proc.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            processes.append({
                "name": name.strip()[:100],
                "memory_percent": _num(proc.get("memory_percent"), 0, 100),
            })
    out["processes"] = processes
    workspace_files = _num(payload.get("workspace_files"), 0)
    out["workspace_files"] = int(workspace_files) if workspace_files is not None else None
    # Piece 12: device controls. Same strict style as above: numbers
    # coerced into range, bool only when actually a bool, wifi validated
    # key-by-key; a malformed wifi value becomes None, never an exception.
    out["volume_percent"] = _num(payload.get("volume_percent"), 0, 100)
    out["volume_muted"] = payload.get("volume_muted") if isinstance(
        payload.get("volume_muted"), bool) else None
    out["brightness_percent"] = _num(payload.get("brightness_percent"), 0, 100)
    wifi = payload.get("wifi")
    if isinstance(wifi, dict):
        ssid = wifi.get("ssid")
        out["wifi"] = {
            "connected": wifi.get("connected") if isinstance(
                wifi.get("connected"), bool) else None,
            "ssid": ssid.strip()[:100] if isinstance(ssid, str) and ssid.strip() else None,
            "signal_percent": _num(wifi.get("signal_percent"), 0, 100),
        }
    else:
        out["wifi"] = None
    if isinstance(payload.get("bridge_version"), str) and payload["bridge_version"].strip():
        out["bridge_version"] = payload["bridge_version"].strip()[:50]
    else:
        out["bridge_version"] = None
    return out


# --- Bridge auth -----------------------------------------------------------

@dataclass(frozen=True)
class DeviceIdentity:
    """An authenticated bridge: one device, one user namespace."""

    user_ns: str
    device_id: str
    status: str  # 'pending' | 'approved'

    @property
    def is_approved(self) -> bool:
        return self.status == "approved"


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def require_device(request: Request) -> DeviceIdentity:
    """FastAPI dependency: authenticate a laptop/phone bridge.

    Headers: ``X-Device-Id: <device uuid>`` + ``Authorization: Bearer
    <device_secret>``. Missing headers, an unknown hash, or a device-id
    mismatch all fail with 401 (and count as an auth failure for rate
    limiting). A Google session JWT presented here hashes to nothing
    stored, so it 401s too — JWTs and device secrets are never
    interchangeable. Returns the device identity; poll additionally
    requires ``status == 'approved'`` (enforced in the route, 403).
    """
    from app.core.store import get_user_store

    device_auth_rate_limiter.check_request(request)
    device_id = (request.headers.get("x-device-id") or "").strip()
    auth = request.headers.get("authorization") or ""
    secret = ""
    if auth.lower().startswith("bearer "):
        secret = auth[7:].strip()
    if not device_id or not secret:
        device_auth_rate_limiter.record_failure(request)
        raise _unauthorized(
            "Device authentication required: X-Device-Id and "
            "Authorization: Bearer <device_secret> headers."
        )
    try:
        token_hash = hash_device_secret(secret)
    except RuntimeError:
        device_auth_rate_limiter.record_failure(request)
        raise _unauthorized("Device authentication is not configured on this server.")
    row = get_user_store().get_device_by_token_hash(token_hash)
    if row is None or str(row.get("device_id")) != device_id:
        device_auth_rate_limiter.record_failure(request)
        app_logger.warning("Device auth failed for device id %s.", device_id)
        raise _unauthorized("Invalid device credentials.")
    return DeviceIdentity(
        user_ns=str(row["user_ns"]),
        device_id=str(row["device_id"]),
        status=str(row.get("status") or ""),
    )

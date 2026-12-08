"""Device chat tools (Piece 4): read a paired machine's live status and
send it an allowlisted command.

Cloud-safe: they only touch the caller's own devices via the store, and
commands go through the same allowlist + confirmation gates as the HTTP
routes (``validate_device_command_args`` / ``requires_confirmation_for``).
Nothing executes on the server — the bridge polls and runs the command
on the machine. Live numbers are only ever reported, never invented:
no devices or no report yet is stated honestly.
"""
import datetime
from typing import Any, Dict, List, Optional

from app.core.devices import (
    requires_confirmation_for,
    validate_device_command_args,
)
from app.core.store import get_user_store
from app.core.user_context import UserIdentity, resolve_user
from app.tools.base import ToolResult


def _live_age_seconds(updated_at: Optional[str]) -> Optional[int]:
    if not updated_at:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(updated_at))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return max(0, int((datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds()))


def _age_text(age_seconds: Optional[int]) -> str:
    if age_seconds is None:
        return "never reported"
    if age_seconds < 60:
        return f"{age_seconds}s ago"
    if age_seconds < 3600:
        return f"{age_seconds // 60}m ago"
    return f"{age_seconds // 3600}h ago"


def _resolve_device(store, user, device_id=None, device_name=None):
    """Resolve one of the caller's devices by id or name (case-insensitive).

    Returns (device_dict, None), or (None, error_message). When neither
    id nor name is given, returns (None, None) — the caller wants all.
    """
    devices = store.list_devices(user)
    if device_id:
        for d in devices:
            if str(d.get("id")) == str(device_id).strip():
                return d, None
        return None, f"No device with id '{device_id}' was found for your account."
    if device_name:
        wanted = str(device_name).strip().lower()
        for d in devices:
            if str(d.get("name", "")).strip().lower() == wanted:
                return d, None
        return None, f"No device named '{device_name}' was found for your account."
    return None, None


def _device_live_view(device: Dict[str, Any]) -> Dict[str, Any]:
    age = _live_age_seconds(device.get("last_updated_at"))
    return {
        "device_id": str(device["id"]),
        "name": device.get("name"),
        "status": device.get("status"),
        "last_seen_at": device.get("last_seen_at"),
        "live_status": device.get("last_status"),
        "live_updated_at": device.get("last_updated_at"),
        "live_age_seconds": age,
        "last_updated": _age_text(age),
    }


def get_device_live_status(device_id: Optional[str] = None,
                           device_name: Optional[str] = None,
                           user: Optional[UserIdentity] = None) -> ToolResult:
    """Read-only: the caller's approved devices' last reported live state
    (battery, memory, storage, top processes) plus how old the report is.

    Resolves one device by id, else by name (case-insensitive), else all
    approved devices. No devices / no report yet is stated honestly —
    numbers are never invented.
    """
    u = resolve_user(user)
    store = get_user_store()
    device, err = _resolve_device(store, u, device_id, device_name)
    if err:
        return ToolResult(success=False, error=err)

    if device is not None:
        if device.get("status") != "approved":
            return ToolResult(
                success=False,
                error=f"'{device.get('name')}' is not approved yet. Approve it in "
                      "the Companion Devices view first, then ask for its live status.",
            )
        devices = [device]
    else:
        devices = [d for d in store.list_devices(u) if d.get("status") == "approved"]

    if not devices:
        return ToolResult(success=True, output={
            "count": 0,
            "devices": [],
            "message": "No devices are paired and approved yet. Pair a laptop "
                       "from the Companion Devices view to see its live status here.",
        })

    views = [_device_live_view(d) for d in devices]
    without_report = [v["name"] for v in views if v["live_status"] is None]
    if without_report:
        message = (
            f"{', '.join(without_report)} has not reported a live status yet — "
            "its bridge needs to be running and polling."
            if len(without_report) == 1 else
            f"{', '.join(without_report)} have not reported a live status yet — "
            "their bridges need to be running and polling."
        )
    else:
        message = (
            f"Live status for {views[0]['name']} (last updated {views[0]['last_updated']})."
            if len(views) == 1 else
            f"Live status for {len(views)} devices."
        )
    return ToolResult(success=True, output={
        "count": len(views),
        "devices": views,
        "message": message,
    })


def send_device_command(device_id: Optional[str] = None,
                        device_name: Optional[str] = None,
                        command_type: Optional[str] = None,
                        arguments: Optional[Dict[str, Any]] = None,
                        user: Optional[UserIdentity] = None) -> ToolResult:
    """Send an allowlisted command to one of the caller's approved devices.

    The command is only *enqueued* — the bridge picks it up on its next
    poll. Types that need confirmation return status
    "pending_confirmation" with the command_id and a message telling the
    user to approve it in the Companion Activity view; nothing executes
    before that approval. An unapproved device is an error, not a queue.
    """
    u = resolve_user(user)
    if not command_type or not isinstance(command_type, str):
        return ToolResult(success=False, error="A command_type is required.")
    command_type = command_type.strip()
    if not device_id and not device_name:
        return ToolResult(
            success=False,
            error="Please say which device the command is for (device id or name).",
        )
    store = get_user_store()
    device, err = _resolve_device(store, u, device_id, device_name)
    if err:
        return ToolResult(success=False, error=err)
    if device is None:
        return ToolResult(success=False, error="No device was selected.")
    if device.get("status") != "approved":
        return ToolResult(
            success=False,
            error=f"'{device.get('name')}' is not approved yet. Approve it in "
                  "the Companion Devices view first, then send the command.",
        )
    try:
        validated = validate_device_command_args(command_type, arguments or {})
    except ValueError as e:
        return ToolResult(success=False, error=str(e))
    gated = requires_confirmation_for(command_type)
    row = store.enqueue_command(u, str(device["id"]), command_type, validated, gated)
    if gated:
        return ToolResult(success=True, output={
            "command_id": str(row["id"]),
            "device_id": str(device["id"]),
            "device_name": device.get("name"),
            "command_type": command_type,
            "status": "pending_confirmation",
            "message": (
                f"I've queued '{command_type}' on {device.get('name')} — please "
                "approve it in the Companion Activity view before it runs."
            ),
        })
    return ToolResult(success=True, output={
        "command_id": str(row["id"]),
        "device_id": str(device["id"]),
        "device_name": device.get("name"),
        "command_type": command_type,
        "status": "queued",
        "message": (
            f"'{command_type}' is queued for {device.get('name')} — the bridge "
            "will pick it up on its next poll."
        ),
    })

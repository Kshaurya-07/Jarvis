"""Piece 4: device live-status store + endpoints + chat tools.

Security properties pinned here:
* A bridge reports status only for its own device (403 otherwise);
  a user reads status only for their own devices (404, never 403).
* The stored snapshot is sanitized server-side: unknown keys are
  dropped, processes are capped at 10, the body at ~4KB, and
  ``reported_at`` is stamped by the server — a client timestamp is
  ignored.
* Chat tools never invent numbers: no devices / no report yet is stated
  honestly. Commands go through the same allowlist + confirmation gates
  as the HTTP routes; a gated command returns "pending_confirmation"
  and executes nothing until the user approves it in Activity.
"""
import pytest

from app.core.config import settings
from app.core.devices import sanitize_live_status
from app.core.rate_limiter import device_auth_rate_limiter, device_pairing_rate_limiter
from app.core.session import create_session_token
from app.core.store import get_user_store
from app.core.user_context import UserIdentity
from app.tools.device_tools import get_device_live_status, send_device_command
from app.tools.registry import tool_registry

USER_A = UserIdentity(sub="google-oauth2|user-a", email="a@example.com", name="User A")
USER_B = UserIdentity(sub="google-oauth2|user-b", email="b@example.com", name="User B")


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    yield


@pytest.fixture(autouse=True)
def _reset_device_limiters():
    device_auth_rate_limiter.reset()
    device_pairing_rate_limiter.reset()
    yield
    device_auth_rate_limiter.reset()
    device_pairing_rate_limiter.reset()


def _auth_headers(user: UserIdentity) -> dict:
    return {"Authorization": f"Bearer {create_session_token(user)}"}


def _device_headers(device_id: str, secret: str) -> dict:
    return {"X-Device-Id": device_id, "Authorization": f"Bearer {secret}"}


def _pair_device(client, user: UserIdentity, name: str = "Laptop",
                 device_type: str = "laptop") -> dict:
    res = client.post("/api/devices/pairing-code", headers=_auth_headers(user))
    assert res.status_code == 201, res.text
    code = res.json()["pairing_code"]
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": code, "name": name, "device_type": device_type,
        "platform": "Windows 11", "app_version": "bridge-1.0",
    })
    assert res.status_code == 201, res.text
    return res.json()


def _approved_device(client, user: UserIdentity, name: str = "Laptop"):
    paired = _pair_device(client, user, name=name)
    res = client.post(f"/api/devices/{paired['device_id']}/approve",
                      headers=_auth_headers(user))
    assert res.status_code == 200, res.text
    return paired["device_id"], paired["device_secret"]


def _full_status(**overrides):
    body = {
        "platform": "Windows 11",
        "battery_percent": 82,
        "power_plugged": True,
        "memory_percent": 41.5,
        "memory_total_bytes": 17179869184,
        "memory_available_bytes": 8589934592,
        "storage_total_bytes": 512000000000,
        "storage_free_bytes": 128000000000,
        "processes": [{"name": "chrome.exe", "memory_percent": 12.5}],
        "workspace_files": 37,
        "bridge_version": "bridge-1.0",
        "reported_at": "2001-01-01T00:00:00Z",  # client timestamp: must be ignored
        "evil_key": "should be dropped",
    }
    body.update(overrides)
    return body


# --- sanitize_live_status (unit) ---

def test_sanitize_live_status_drops_unknown_and_client_timestamp():
    clean = sanitize_live_status(_full_status())
    assert "evil_key" not in clean
    assert "reported_at" not in clean
    assert clean["platform"] == "Windows 11"
    assert clean["battery_percent"] == 82
    assert clean["power_plugged"] is True
    assert clean["processes"] == [{"name": "chrome.exe", "memory_percent": 12.5}]
    assert clean["bridge_version"] == "bridge-1.0"


def test_sanitize_live_status_caps_processes_and_coerces():
    body = _full_status(
        battery_percent=150,           # clamped to 100
        memory_percent="not-a-number",  # -> None
        processes=[{"name": f"p{i}", "memory_percent": 1} for i in range(12)],
    )
    clean = sanitize_live_status(body)
    assert clean["battery_percent"] == 100
    assert clean["memory_percent"] is None
    assert len(clean["processes"]) == 10
    assert clean["processes"][0]["name"] == "p0"
    assert clean["processes"][9]["name"] == "p9"


def test_sanitize_live_status_rejects_non_object():
    with pytest.raises(ValueError):
        sanitize_live_status(["not", "a", "dict"])
    with pytest.raises(ValueError):
        sanitize_live_status(None)


# --- Piece 12: volume / brightness / Wi-Fi keys ---

def test_sanitize_live_status_piece12_keys_pass_through():
    clean = sanitize_live_status(_full_status(
        volume_percent=75,
        volume_muted=True,
        brightness_percent=60,
        wifi={"connected": True, "ssid": "HomeWiFi", "signal_percent": 80},
    ))
    assert clean["volume_percent"] == 75
    assert clean["volume_muted"] is True
    assert clean["brightness_percent"] == 60
    assert clean["wifi"] == {
        "connected": True, "ssid": "HomeWiFi", "signal_percent": 80}
    # Old keys and the reported_at drop still hold with the new keys present.
    assert "reported_at" not in clean
    assert "evil_key" not in clean


def test_sanitize_live_status_piece12_clamps_and_truncates():
    clean = sanitize_live_status(_full_status(
        volume_percent=150,          # clamped to 100
        volume_muted="yes",          # not a bool -> None
        brightness_percent=-5,       # clamped to 0
        wifi={"connected": True, "ssid": "x" * 150, "signal_percent": 200},
    ))
    assert clean["volume_percent"] == 100
    assert clean["volume_muted"] is None
    assert clean["brightness_percent"] == 0
    assert clean["wifi"]["ssid"] == "x" * 100
    assert clean["wifi"]["signal_percent"] == 100


def test_sanitize_live_status_piece12_malformed_wifi_is_none():
    # A non-object wifi value never raises — it becomes None.
    for bad in ("not-a-dict", 42, ["connected"], True):
        assert sanitize_live_status(_full_status(wifi=bad))["wifi"] is None
    # A dict with wrong-typed fields degrades field-by-field, not fatally.
    clean = sanitize_live_status(_full_status(wifi={
        "connected": "yes", "ssid": 123, "signal_percent": "loud"}))
    assert clean["wifi"] == {
        "connected": None, "ssid": None, "signal_percent": None}
    # Absent keys are present as None, like the other sanitized keys.
    clean = sanitize_live_status(_full_status())
    assert clean["volume_percent"] is None
    assert clean["volume_muted"] is None
    assert clean["brightness_percent"] is None
    assert clean["wifi"] is None


def test_post_status_piece12_round_trip(client, cloud):
    device_id, secret = _approved_device(client, USER_A)
    body = _full_status(
        volume_percent=33, volume_muted=False, brightness_percent=90,
        wifi={"connected": True, "ssid": "Office-5G", "signal_percent": 72})
    res = client.post(f"/api/devices/{device_id}/status", json=body,
                      headers=_device_headers(device_id, secret))
    assert res.status_code == 200, res.text
    res = client.get(f"/api/devices/{device_id}/status", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    live = res.json()["live_status"]
    assert live["volume_percent"] == 33
    assert live["volume_muted"] is False
    assert live["brightness_percent"] == 90
    assert live["wifi"] == {
        "connected": True, "ssid": "Office-5G", "signal_percent": 72}


# --- store round-trip (file backend) ---

def test_store_update_device_status_round_trip(cloud):
    store = get_user_store()
    # Register directly through the store (file backend in tests).
    from app.core.devices import generate_device_secret, hash_device_secret
    secret = generate_device_secret()
    row = store.register_device(USER_A, "Laptop", "laptop", "Windows 11", "bridge-1.0",
                                hash_device_secret(secret), "hint")
    assert row["last_status"] is None
    assert row["last_updated_at"] is None
    updated = store.update_device_status(USER_A, row["id"], {"battery_percent": 50})
    assert updated["last_status"] == {"battery_percent": 50}
    assert updated["last_updated_at"] is not None
    # Another user's namespace cannot update it.
    assert store.update_device_status(USER_B, row["id"], {"battery_percent": 1}) is None
    assert store.get_device(USER_A, row["id"])["last_status"] == {"battery_percent": 50}


# --- POST /devices/{id}/status ---

def test_post_status_requires_device_auth(client, cloud):
    device_id, secret = _approved_device(client, USER_A)
    assert client.post(f"/api/devices/{device_id}/status", json=_full_status()).status_code == 401
    assert client.post(f"/api/devices/{device_id}/status", json=_full_status(),
                       headers=_device_headers(device_id, "devsec_wrong")).status_code == 401
    # A user JWT is not a device secret either.
    assert client.post(f"/api/devices/{device_id}/status", json=_full_status(),
                       headers=_auth_headers(USER_A)).status_code == 401


def test_post_status_for_other_device_is_403(client, cloud):
    device_id, secret = _approved_device(client, USER_A)
    other_id, _other_secret = _approved_device(client, USER_A, name="Desktop")
    res = client.post(f"/api/devices/{other_id}/status", json=_full_status(),
                      headers=_device_headers(device_id, secret))
    assert res.status_code == 403


def test_post_status_round_trip_and_sanitization(client, cloud):
    device_id, secret = _approved_device(client, USER_A)
    res = client.post(f"/api/devices/{device_id}/status", json=_full_status(),
                      headers=_device_headers(device_id, secret))
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "ok"
    assert data["device_id"] == device_id
    assert data["received_at"] != "2001-01-01T00:00:00Z"  # server-stamped

    res = client.get(f"/api/devices/{device_id}/status", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    data = res.json()
    assert data["live_status"]["battery_percent"] == 82
    assert data["live_status"]["reported_at"] != "2001-01-01T00:00:00Z"  # server-stamped
    assert data["live_status"]["reported_at"].startswith("20")
    assert "evil_key" not in data["live_status"]
    assert data["live_updated_at"] is not None
    assert isinstance(data["live_age_seconds"], int)
    assert data["live_age_seconds"] >= 0


def test_post_status_processes_capped_at_10(client, cloud):
    device_id, secret = _approved_device(client, USER_A)
    body = _full_status(processes=[{"name": f"p{i}", "memory_percent": 1} for i in range(15)])
    res = client.post(f"/api/devices/{device_id}/status", json=body,
                      headers=_device_headers(device_id, secret))
    assert res.status_code == 200
    res = client.get(f"/api/devices/{device_id}/status", headers=_auth_headers(USER_A))
    assert len(res.json()["live_status"]["processes"]) == 10


def test_post_status_too_large_is_400(client, cloud):
    device_id, secret = _approved_device(client, USER_A)
    body = _full_status(platform="x" * 5000)
    res = client.post(f"/api/devices/{device_id}/status", json=body,
                      headers=_device_headers(device_id, secret))
    assert res.status_code == 400
    assert "too large" in res.json()["detail"].lower()


def test_post_status_pending_device_may_report(client, cloud):
    # Like heartbeat: reporting needs a valid secret, not approval.
    paired = _pair_device(client, USER_A)
    res = client.post(f"/api/devices/{paired['device_id']}/status", json=_full_status(),
                      headers=_device_headers(paired["device_id"], paired["device_secret"]))
    assert res.status_code == 200


# --- GET /devices/{id}/status ---

def test_get_status_auth_and_ownership(client, cloud):
    device_id, secret = _approved_device(client, USER_A)
    assert client.get(f"/api/devices/{device_id}/status").status_code == 401
    # Another user's device is 404, never 403.
    res = client.get(f"/api/devices/{device_id}/status", headers=_auth_headers(USER_B))
    assert res.status_code == 404
    # Unknown id is 404 too.
    res = client.get("/api/devices/00000000-0000-0000-0000-000000000000/status",
                     headers=_auth_headers(USER_A))
    assert res.status_code == 404


def test_get_status_null_before_first_report(client, cloud):
    device_id, _secret = _approved_device(client, USER_A)
    res = client.get(f"/api/devices/{device_id}/status", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    data = res.json()
    assert data["live_status"] is None
    assert data["live_updated_at"] is None
    assert data["live_age_seconds"] is None


def test_devices_list_carries_live_status(client, cloud):
    device_id, secret = _approved_device(client, USER_A)
    client.post(f"/api/devices/{device_id}/status", json=_full_status(),
                headers=_device_headers(device_id, secret))
    res = client.get("/api/devices", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    devices = res.json()
    assert len(devices) == 1
    assert devices[0]["live_status"]["battery_percent"] == 82
    assert devices[0]["live_updated_at"] is not None


# --- chat tools ---

def test_chat_live_status_no_devices(client, cloud):
    res = get_device_live_status(user=USER_A)
    assert res.success is True
    assert res.output["count"] == 0
    assert "No devices" in res.output["message"]


def test_chat_live_status_no_report_yet(client, cloud):
    device_id, _secret = _approved_device(client, USER_A)
    res = get_device_live_status(user=USER_A)
    assert res.success is True
    assert res.output["count"] == 1
    view = res.output["devices"][0]
    assert view["live_status"] is None
    assert view["last_updated"] == "never reported"
    assert "not reported" in res.output["message"]


def test_chat_live_status_after_report_and_name_lookup(client, cloud):
    device_id, secret = _approved_device(client, USER_A)
    client.post(f"/api/devices/{device_id}/status", json=_full_status(),
                headers=_device_headers(device_id, secret))
    res = get_device_live_status(device_name="laptop", user=USER_A)  # case-insensitive
    assert res.success is True
    view = res.output["devices"][0]
    assert view["live_status"]["battery_percent"] == 82
    assert view["live_age_seconds"] is not None and view["live_age_seconds"] >= 0
    assert view["last_updated"].endswith("ago")
    # Unknown name is an honest error, not invented data.
    res = get_device_live_status(device_name="No Such Machine", user=USER_A)
    assert res.success is False
    assert "No device named" in res.error


def test_chat_live_status_unapproved_device_errors(client, cloud):
    paired = _pair_device(client, USER_A)
    res = get_device_live_status(device_id=paired["device_id"], user=USER_A)
    assert res.success is False
    assert "not approved" in res.error.lower()


def test_chat_send_command_queued(client, cloud):
    device_id, _secret = _approved_device(client, USER_A)
    res = send_device_command(device_id=device_id, command_type="ping", user=USER_A)
    assert res.success is True
    assert res.output["status"] == "queued"
    assert res.output["command_id"]
    rows = get_user_store().list_commands(USER_A, device_id=device_id)
    assert len(rows) == 1 and rows[0]["command_type"] == "ping"


def test_chat_send_command_confirmation_gated(client, cloud):
    device_id, _secret = _approved_device(client, USER_A)
    res = send_device_command(device_name="Laptop", command_type="create_note",
                              arguments={"title": "Hi", "content": "x"}, user=USER_A)
    assert res.success is True
    assert res.output["status"] == "pending_confirmation"
    assert res.output["command_id"]
    assert "Activity" in res.output["message"]
    # Nothing is queued for the bridge: it waits for approval.
    rows = get_user_store().list_commands(USER_A, device_id=device_id)
    assert rows[0]["status"] == "pending_confirmation"


def test_chat_send_command_unapproved_device_errors(client, cloud):
    paired = _pair_device(client, USER_A)
    res = send_device_command(device_id=paired["device_id"], command_type="ping", user=USER_A)
    assert res.success is False
    assert "not approved" in res.error.lower()
    assert "Approve" in res.error


def test_chat_send_command_rejects_unknown_type_and_no_device(client, cloud):
    device_id, _secret = _approved_device(client, USER_A)
    res = send_device_command(device_id=device_id, command_type="rm -rf /", user=USER_A)
    assert res.success is False
    assert "Unknown command type" in res.error
    res = send_device_command(command_type="ping", user=USER_A)
    assert res.success is False
    assert "which device" in res.error.lower()


def test_registry_validates_new_tools():
    assert tool_registry.get_tool("get_device_live_status") is not None
    assert tool_registry.get_tool("send_device_command") is not None
    assert tool_registry.get_tool("list_drive_files") is not None
    # _validate_args: missing command_type raises; sheet "range" maps to range_.
    with pytest.raises(ValueError):
        tool_registry._validate_args("send_device_command", {})
    assert tool_registry._validate_args(
        "read_google_sheet", {"sheet_id": "s1", "range": "B2:C9"}) == {
        "sheet_id": "s1", "range_": "B2:C9"}
    # New tools are cloud-safe: not in the excluded set.
    from app.tools.registry import CLOUD_EXCLUDED_TOOLS
    for name in ("list_drive_files", "read_google_doc", "read_google_sheet",
                 "read_google_slides", "list_google_contacts", "list_google_tasks",
                 "list_google_forms", "get_device_live_status", "send_device_command"):
        assert name not in CLOUD_EXCLUDED_TOOLS


def test_chat_send_command_via_execute_tool_audit_path(client, cloud):
    device_id, _secret = _approved_device(client, USER_A)
    res = tool_registry.execute_tool(
        "send_device_command",
        {"device_id": device_id, "command_type": "ping"},
        user=USER_A,
    )
    assert res.success is True
    assert res.output["status"] == "queued"

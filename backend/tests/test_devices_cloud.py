"""Universal Phase 1: paired devices + device commands, cloud mode.

Security properties pinned here:
* Pairing codes are 6-digit, single-active, single-use, 300 s TTL, and
  only their SHA-256 hash is stored; brute force is rate-limited (429).
* Device secrets are shown exactly once; only their HMAC-SHA256 hash is
  stored — the secret string never appears in file/DB bytes.
* Per-user isolation everywhere: another user's device/command ids are
  404, never 403, and never visible in lists.
* Device secrets and Google JWTs are not interchangeable either way.
* Commands are allowlisted server-side; gated commands wait for one
  explicit confirmation each and are never delivered by poll.
* Revoke kills the secret immediately and cancels open commands.
* Expiry is lazy: a past-expires_at command is never delivered.
"""
import json

import pytest

from app.core.config import settings
from app.core.devices import hash_device_secret
from app.core.rate_limiter import device_auth_rate_limiter, device_pairing_rate_limiter
from app.core.session import create_session_token
from app.core.store import get_user_store
from app.core.user_context import UserIdentity, user_paths

USER_A = UserIdentity(sub="google-oauth2|user-a", email="a@example.com", name="User A")
USER_B = UserIdentity(sub="google-oauth2|user-b", email="b@example.com", name="User B")


@pytest.fixture
def cloud(monkeypatch):
    """Cloud mode on (file store backend — DATABASE_URL stays None)."""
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


def _pairing_code(client, user: UserIdentity) -> str:
    res = client.post("/api/devices/pairing-code", headers=_auth_headers(user))
    assert res.status_code == 201, res.text
    assert res.json()["expires_in_seconds"] == 300
    return res.json()["pairing_code"]


def _pair_device(client, user: UserIdentity, name: str = "Laptop",
                 device_type: str = "laptop") -> dict:
    code = _pairing_code(client, user)
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": code, "name": name, "device_type": device_type,
        "platform": "Windows 11", "app_version": "bridge-1.0",
    })
    assert res.status_code == 201, res.text
    return res.json()


def _approved_device(client, user: UserIdentity, name: str = "Laptop"):
    """Pair + approve a device; returns (device_id, secret)."""
    paired = _pair_device(client, user, name=name)
    res = client.post(f"/api/devices/{paired['device_id']}/approve",
                      headers=_auth_headers(user))
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "approved"
    return paired["device_id"], paired["device_secret"]


def _enqueue(client, user: UserIdentity, device_id: str, command_type: str,
             arguments=None):
    return client.post("/api/commands", headers=_auth_headers(user), json={
        "device_id": device_id, "command_type": command_type,
        "arguments": arguments or {},
    })


# --- auth gates ---

def test_device_routes_require_sign_in(client, cloud):
    assert client.get("/api/devices").status_code == 401
    assert client.post("/api/devices/pairing-code").status_code == 401
    assert client.post("/api/commands", json={
        "device_id": "x", "command_type": "ping"}).status_code == 401
    assert client.get("/api/commands").status_code == 401
    assert client.get("/api/notes").status_code == 401
    assert client.get("/api/devices/commands/pending").status_code == 401
    assert client.post("/api/devices/heartbeat").status_code == 401


# --- pairing codes ---

def test_pairing_code_single_active(client, cloud):
    code1 = _pairing_code(client, USER_A)
    code2 = _pairing_code(client, USER_A)
    assert code1 != code2
    # The first code was invalidated by the second.
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": code1, "name": "Old", "device_type": "laptop"})
    assert res.status_code == 400
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": code2, "name": "New", "device_type": "laptop"})
    assert res.status_code == 201


def test_pairing_code_bad_reused_and_expired(client, cloud):
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": "000000", "name": "Nope", "device_type": "laptop"})
    assert res.status_code == 400
    code = _pairing_code(client, USER_A)
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": code, "name": "One", "device_type": "laptop"})
    assert res.status_code == 201
    # Reuse of the same code fails.
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": code, "name": "Two", "device_type": "laptop"})
    assert res.status_code == 400
    # Expired code fails.
    code2 = _pairing_code(client, USER_A)
    path = user_paths(USER_A).device_pairing_codes_file
    codes = json.loads(path.read_text(encoding="utf-8"))
    for c in codes:
        c["expires_at"] = "2020-01-01T00:00:00+00:00"
    path.write_text(json.dumps(codes), encoding="utf-8")
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": code2, "name": "Late", "device_type": "laptop"})
    assert res.status_code == 400


def test_pairing_code_rate_limited(client, cloud):
    for _ in range(5):
        assert client.post("/api/devices/pairing-code",
                           headers=_auth_headers(USER_A)).status_code == 201
    res = client.post("/api/devices/pairing-code", headers=_auth_headers(USER_A))
    assert res.status_code == 429
    # Failed exchanges count too: 5 bad codes -> 429.
    device_pairing_rate_limiter.reset()
    for _ in range(5):
        assert client.post("/api/devices/pair-exchange", json={
            "pairing_code": "000000", "name": "X", "device_type": "laptop"}).status_code == 400
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": "000000", "name": "X", "device_type": "laptop"})
    assert res.status_code == 429


def test_pair_exchange_bad_device_type_keeps_code(client, cloud):
    code = _pairing_code(client, USER_A)
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": code, "name": "X", "device_type": "toaster"})
    assert res.status_code == 400
    # The code was not consumed by the rejected exchange.
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": code, "name": "X", "device_type": "laptop"})
    assert res.status_code == 201


# --- device registry ---

def test_pair_exchange_creates_pending_device_secret_once(client, cloud):
    paired = _pair_device(client, USER_A, name="My Laptop")
    assert paired["status"] == "pending"
    secret = paired["device_secret"]
    assert secret.startswith("devsec_")
    # Only the HMAC hash is stored; the secret never appears in file bytes.
    raw = user_paths(USER_A).devices_file.read_bytes()
    assert secret.encode() not in raw
    assert hash_device_secret(secret).encode() in raw
    assert paired["device_secret"][-4:] == paired.get("device_secret", "")[-4:]
    # List shows public fields only — no secret, no hash.
    res = client.get("/api/devices", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert len(res.json()) == 1
    dev = res.json()[0]
    assert dev["device_id"] == paired["device_id"]
    assert dev["name"] == "My Laptop"
    assert dev["token_hint"] == secret[-4:]
    assert "device_secret" not in dev and "token_hash" not in dev


def test_device_list_isolation(client, cloud):
    _pair_device(client, USER_A, name="A-Laptop")
    _pair_device(client, USER_B, name="B-Phone", device_type="phone")
    names_a = [d["name"] for d in client.get("/api/devices", headers=_auth_headers(USER_A)).json()]
    names_b = [d["name"] for d in client.get("/api/devices", headers=_auth_headers(USER_B)).json()]
    assert names_a == ["A-Laptop"]
    assert names_b == ["B-Phone"]


def test_approve_only_owner_and_once(client, cloud):
    paired = _pair_device(client, USER_A)
    did = paired["device_id"]
    # Another user cannot approve it (404, not 403 — no existence oracle).
    assert client.post(f"/api/devices/{did}/approve",
                       headers=_auth_headers(USER_B)).status_code == 404
    assert client.post(f"/api/devices/{did}/approve",
                       headers=_auth_headers(USER_A)).status_code == 200
    # Re-approve is 404.
    assert client.post(f"/api/devices/{did}/approve",
                       headers=_auth_headers(USER_A)).status_code == 404
    assert client.post("/api/devices/does-not-exist/approve",
                       headers=_auth_headers(USER_A)).status_code == 404


def test_device_cap_409(client, cloud):
    code = _pairing_code(client, USER_A)
    store = get_user_store()
    for i in range(10):
        store.register_device(USER_A, f"D{i}", "laptop", None, None,
                              f"hash-{i}", f"hint{i}")
    res = client.post("/api/devices/pair-exchange", json={
        "pairing_code": code, "name": "Eleventh", "device_type": "laptop"})
    assert res.status_code == 409


def test_poll_403_before_approval_and_heartbeat(client, cloud):
    paired = _pair_device(client, USER_A)
    headers = _device_headers(paired["device_id"], paired["device_secret"])
    res = client.get("/api/devices/commands/pending", headers=headers)
    assert res.status_code == 403
    assert "device_not_approved" in res.json()["detail"]
    # Heartbeat works even while pending.
    res = client.post("/api/devices/heartbeat", headers=headers)
    assert res.status_code == 200
    assert res.json()["last_seen_at"]


# --- commands: enqueue ---

def test_enqueue_unknown_type_400(client, cloud):
    did, _ = _approved_device(client, USER_A)
    res = _enqueue(client, USER_A, did, "run_shell", {"cmd": "rm -rf /"})
    assert res.status_code == 400
    res = _enqueue(client, USER_A, did, "delete_note", {"filename": "x.md"})
    assert res.status_code == 400
    res = _enqueue(client, USER_A, did, "open_application", {"app_name": "evil-app"})
    assert res.status_code == 400
    res = _enqueue(client, USER_A, did, "read_text_file", {})
    assert res.status_code == 400


def test_enqueue_gated_vs_readonly(client, cloud):
    did, _ = _approved_device(client, USER_A)
    res = _enqueue(client, USER_A, did, "create_note",
                   {"title": "Hi", "content": "hello"})
    assert res.status_code == 201
    assert res.json()["status"] == "pending_confirmation"
    assert res.json()["requires_confirmation"] is True
    res = _enqueue(client, USER_A, did, "ping")
    assert res.status_code == 201
    assert res.json()["status"] == "queued"
    assert res.json()["requires_confirmation"] is False


def test_enqueue_other_user_device_404_and_unapproved_409(client, cloud):
    did_a, _ = _approved_device(client, USER_A)
    assert _enqueue(client, USER_B, did_a, "ping").status_code == 404
    paired = _pair_device(client, USER_A, name="Pending")
    assert _enqueue(client, USER_A, paired["device_id"], "ping").status_code == 409
    assert _enqueue(client, USER_A, "does-not-exist", "ping").status_code == 404


def test_pending_confirmation_cap_429(client, cloud):
    did, _ = _approved_device(client, USER_A)
    for i in range(20):
        res = _enqueue(client, USER_A, did, "create_note",
                       {"title": f"N{i}", "content": "x"})
        assert res.status_code == 201, res.text
    res = _enqueue(client, USER_A, did, "create_note",
                   {"title": "N20", "content": "x"})
    assert res.status_code == 429
    # Read-only commands are not blocked by the confirmation cap.
    assert _enqueue(client, USER_A, did, "ping").status_code == 201


# --- commands: confirm / poll / result ---

def test_confirm_approve_queues_deny_denies(client, cloud):
    did, secret = _approved_device(client, USER_A)
    gated = _enqueue(client, USER_A, did, "create_note",
                     {"title": "T", "content": "c"}).json()
    cid = gated["command_id"]
    # Pending_confirmation is never delivered by poll.
    res = client.get("/api/devices/commands/pending", headers=_device_headers(did, secret))
    assert res.status_code == 200
    assert res.json()["commands"] == []
    # Approve -> queued -> poll delivers it.
    res = client.post(f"/api/commands/{cid}/confirm", headers=_auth_headers(USER_A),
                      json={"approve": True})
    assert res.status_code == 200
    assert res.json()["status"] == "queued"
    res = client.get("/api/devices/commands/pending", headers=_device_headers(did, secret))
    assert len(res.json()["commands"]) == 1
    assert res.json()["commands"][0]["command_id"] == cid
    # A second gated command, denied, never appears in poll.
    gated2 = _enqueue(client, USER_A, did, "open_application",
                      {"app_name": "notepad"}).json()
    res = client.post(f"/api/commands/{gated2['command_id']}/confirm",
                      headers=_auth_headers(USER_A), json={"approve": False})
    assert res.json()["status"] == "denied"
    res = client.get("/api/devices/commands/pending", headers=_device_headers(did, secret))
    assert res.json()["commands"] == []


def test_confirm_other_user_404_and_not_pending_409(client, cloud):
    did, _ = _approved_device(client, USER_A)
    gated = _enqueue(client, USER_A, did, "create_note",
                     {"title": "T", "content": "c"}).json()
    cid = gated["command_id"]
    assert client.post(f"/api/commands/{cid}/confirm", headers=_auth_headers(USER_B),
                       json={"approve": True}).status_code == 404
    assert client.post(f"/api/commands/{cid}/cancel", headers=_auth_headers(USER_B)).status_code == 404
    queued = _enqueue(client, USER_A, did, "ping").json()
    assert client.post(f"/api/commands/{queued['command_id']}/confirm",
                       headers=_auth_headers(USER_A), json={"approve": True}).status_code == 409
    assert client.post(f"/api/commands/{queued['command_id']}/cancel",
                       headers=_auth_headers(USER_A)).status_code == 200


def test_poll_claims_once_and_marks_delivered(client, cloud):
    did, secret = _approved_device(client, USER_A)
    c1 = _enqueue(client, USER_A, did, "ping").json()
    c2 = _enqueue(client, USER_A, did, "get_battery_status").json()
    headers = _device_headers(did, secret)
    res = client.get("/api/devices/commands/pending", headers=headers)
    assert res.status_code == 200
    claimed = res.json()["commands"]
    assert [c["command_id"] for c in claimed] == [c1["command_id"], c2["command_id"]]
    assert claimed[0]["command_type"] == "ping"
    # Second poll is empty: no double delivery.
    assert client.get("/api/devices/commands/pending", headers=headers).json()["commands"] == []
    # Both are delivered now.
    detail = client.get(f"/api/commands/{c1['command_id']}",
                        headers=_auth_headers(USER_A)).json()
    assert detail["status"] == "delivered"
    assert detail["delivered_at"]


def test_result_flow_and_errors(client, cloud):
    did, secret = _approved_device(client, USER_A)
    headers = _device_headers(did, secret)
    cmd = _enqueue(client, USER_A, did, "ping").json()
    cid = cmd["command_id"]
    # Result on a queued (unclaimed) command -> 409.
    res = client.post(f"/api/devices/commands/{cid}/result", headers=headers,
                      json={"status": "succeeded", "output": "pong"})
    assert res.status_code == 409
    client.get("/api/devices/commands/pending", headers=headers)
    res = client.post(f"/api/devices/commands/{cid}/result", headers=headers,
                      json={"status": "succeeded", "output": "pong"})
    assert res.status_code == 200
    assert res.json() == {"command_id": cid, "status": "succeeded"}
    detail = client.get(f"/api/commands/{cid}", headers=_auth_headers(USER_A)).json()
    assert detail["status"] == "succeeded"
    assert detail["result_output"] == "pong"
    assert detail["completed_at"]
    # A second result for the same command -> 409.
    res = client.post(f"/api/devices/commands/{cid}/result", headers=headers,
                      json={"status": "failed", "error": "again"})
    assert res.status_code == 409
    # Failed result path.
    cmd2 = _enqueue(client, USER_A, did, "get_battery_status").json()
    client.get("/api/devices/commands/pending", headers=headers)
    res = client.post(f"/api/devices/commands/{cmd2['command_id']}/result",
                      headers=headers, json={"status": "failed", "error": "no psutil"})
    assert res.status_code == 200
    detail = client.get(f"/api/commands/{cmd2['command_id']}",
                        headers=_auth_headers(USER_A)).json()
    assert detail["status"] == "failed"
    assert detail["result_error"] == "no psutil"


def test_result_truncated_to_4096(client, cloud):
    did, secret = _approved_device(client, USER_A)
    headers = _device_headers(did, secret)
    cmd = _enqueue(client, USER_A, did, "ping").json()
    client.get("/api/devices/commands/pending", headers=headers)
    big = "x" * 9000
    res = client.post(f"/api/devices/commands/{cmd['command_id']}/result",
                      headers=headers, json={"status": "succeeded", "output": big})
    assert res.status_code == 200
    detail = client.get(f"/api/commands/{cmd['command_id']}",
                        headers=_auth_headers(USER_A)).json()
    assert len(detail["result_output"]) <= 4096


def test_device2_cannot_report_device1_command(client, cloud):
    did1, secret1 = _approved_device(client, USER_A, name="One")
    did2, secret2 = _approved_device(client, USER_A, name="Two")
    cmd = _enqueue(client, USER_A, did1, "ping").json()
    client.get("/api/devices/commands/pending", headers=_device_headers(did1, secret1))
    res = client.post(f"/api/devices/commands/{cmd['command_id']}/result",
                      headers=_device_headers(did2, secret2),
                      json={"status": "succeeded", "output": "forged"})
    assert res.status_code == 404
    # Device 1 can still report it.
    res = client.post(f"/api/devices/commands/{cmd['command_id']}/result",
                      headers=_device_headers(did1, secret1),
                      json={"status": "succeeded", "output": "real"})
    assert res.status_code == 200


def test_secret_and_jwt_not_interchangeable(client, cloud):
    did, secret = _approved_device(client, USER_A)
    # A device secret is not a session JWT.
    res = client.get("/api/devices", headers={"Authorization": f"Bearer {secret}"})
    assert res.status_code == 401
    # A Google JWT is not a device secret.
    jwt = create_session_token(USER_A)
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(did, jwt))
    assert res.status_code == 401
    res = client.post("/api/devices/heartbeat", headers=_device_headers(did, jwt))
    assert res.status_code == 401


def test_revoke_kills_secret_and_cancels_commands(client, cloud):
    did, secret = _approved_device(client, USER_A)
    cmd = _enqueue(client, USER_A, did, "ping").json()
    headers = _device_headers(did, secret)
    res = client.delete(f"/api/devices/{did}", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json() == {"deleted": True}
    assert client.get("/api/devices/commands/pending", headers=headers).status_code == 401
    assert client.post("/api/devices/heartbeat", headers=headers).status_code == 401
    # The queued command was cancelled by the revoke.
    detail = client.get(f"/api/commands/{cmd['command_id']}",
                        headers=_auth_headers(USER_A)).json()
    assert detail["status"] == "cancelled"
    # Deleting someone else's device is 404.
    did_b, _ = _approved_device(client, USER_B)
    assert client.delete(f"/api/devices/{did_b}", headers=_auth_headers(USER_A)).status_code == 404


def test_command_expiry_lazy(client, cloud):
    did, secret = _approved_device(client, USER_A)
    cmd = _enqueue(client, USER_A, did, "ping").json()
    path = user_paths(USER_A).device_commands_file
    cmds = json.loads(path.read_text(encoding="utf-8"))
    for c in cmds:
        c["expires_at"] = "2020-01-01T00:00:00+00:00"
    path.write_text(json.dumps(cmds), encoding="utf-8")
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(did, secret))
    assert res.json()["commands"] == []
    detail = client.get(f"/api/commands/{cmd['command_id']}",
                        headers=_auth_headers(USER_A)).json()
    assert detail["status"] == "expired"


def test_command_list_isolation_and_filters(client, cloud):
    did_a, _ = _approved_device(client, USER_A)
    did_b, _ = _approved_device(client, USER_B)
    _enqueue(client, USER_A, did_a, "ping")
    _enqueue(client, USER_B, did_b, "ping")
    mine = client.get("/api/commands", headers=_auth_headers(USER_A)).json()
    assert len(mine) == 1
    assert mine[0]["device_id"] == did_a
    # Filtering by another user's device is 404.
    assert client.get(f"/api/commands?device_id={did_b}",
                      headers=_auth_headers(USER_A)).status_code == 404
    filtered = client.get(f"/api/commands?device_id={did_a}",
                          headers=_auth_headers(USER_A)).json()
    assert len(filtered) == 1
    assert client.get("/api/commands/does-not-exist",
                      headers=_auth_headers(USER_A)).status_code == 404


# --- store isolation (unit level) ---

def test_store_isolation_unit(client, cloud):
    store = get_user_store()
    dev = store.register_device(USER_A, "Solo", "laptop", None, None,
                                "hash-solo", "solo")
    assert store.get_device(USER_B, dev["id"]) is None
    assert store.list_devices(USER_B) == []
    assert store.get_device_by_token_hash("hash-solo") == {
        "user_ns": USER_A.namespace, "device_id": dev["id"], "status": "pending"}
    assert store.get_device_by_token_hash("hash-nope") is None
    cmd = store.enqueue_command(USER_A, dev["id"], "ping", {}, False)
    assert store.get_command(USER_B, cmd["id"]) is None
    assert store.list_commands(USER_B) == []
    assert store.approve_device(USER_B, dev["id"]) is None
    assert store.delete_device(USER_B, dev["id"]) is False


def test_token_hash_round_trips_as_str(client, cloud):
    """Regression: token_hash must stay a plain str in both backends —
    no BYTEA column, no _decode_row special case needed for devices."""
    from app.core.store import PostgresUserStore

    row = PostgresUserStore._decode_row({
        "user_ns": "user_abc", "token_hash": b"deadbeef-hash",
        "token_hint": b"beef", "status": b"pending",
    })
    assert isinstance(row["token_hash"], str) and row["token_hash"] == "deadbeef-hash"
    assert row["token_hint"] == "beef"
    store = get_user_store()
    dev = store.register_device(USER_A, "Str", "laptop", None, None,
                                "hash-str", "str1")
    assert isinstance(store.get_device(USER_A, dev["id"])["token_hash"], str)


def test_clear_all_user_data_removes_devices(client, cloud):
    store = get_user_store()
    did, _ = _approved_device(client, USER_A)
    _enqueue(client, USER_A, did, "ping")
    _pairing_code(client, USER_A)
    counts = store.clear_all_user_data(USER_A)
    assert counts["devices"] == 1
    assert counts["device_commands"] == 1
    # Two code rows exist: one from pairing, one generated after (the
    # first was invalidated but its row remains until wipe).
    assert counts["pairing_codes"] == 2
    assert store.list_devices(USER_A) == []
    assert store.list_commands(USER_A) == []
    # The other user is untouched.
    did_b, _ = _approved_device(client, USER_B)
    assert len(store.list_devices(USER_B)) == 1


# --- notes endpoints (Library view) ---

def test_notes_endpoints_isolated(client, cloud):
    store = get_user_store()
    store.create_note(USER_A, "Groceries", "milk and eggs")
    store.create_note(USER_A, "Ideas", "build a robot")
    store.create_note(USER_B, "Secrets", "not yours")
    res = client.get("/api/notes", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    titles = [n["title"] for n in res.json()]
    assert "Groceries" in titles and "Ideas" in titles and "Secrets" not in titles
    res = client.get("/api/notes?limit=1", headers=_auth_headers(USER_A))
    assert len(res.json()) == 1
    res = client.get("/api/notes/search?q=robot", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert any(m["filename"].startswith("Ideas") for m in res.json())
    res = client.get("/api/notes/search?q=robot", headers=_auth_headers(USER_B))
    assert res.json() == []
    assert client.get("/api/notes/search", headers=_auth_headers(USER_A)).status_code == 422


# --- lock-and-key linking (Companion links this browser, no bridge) ---

def _link_device(client, user: UserIdentity, code: str, name: str = "My Laptop",
                 device_type: str = "laptop"):
    return client.post("/api/devices/link", headers=_auth_headers(user), json={
        "pairing_code": code, "name": name, "device_type": device_type,
        "platform": "web",
    })


def test_link_companion_device_happy_path(client, cloud):
    """Generate a code on one device, enter it on the other: linked pending,
    then approved. The linked browser is marked app_version
    companion-web-1.0 (never client-supplied) and its secret is shown once."""
    code = _pairing_code(client, USER_A)
    res = _link_device(client, USER_A, code, name="My Laptop")
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["status"] == "pending"
    assert data["device_secret"]
    device_id = data["device_id"]
    # The secret never appears in the devices list.
    res = client.get("/api/devices", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    devices = res.json()
    assert len(devices) == 1
    assert devices[0]["device_id"] == device_id
    assert devices[0]["app_version"] == "companion-web-1.0"
    assert "device_secret" not in res.text
    assert data["device_secret"] not in res.text
    # Pending devices cannot poll for commands yet.
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(device_id, data["device_secret"]))
    assert res.status_code == 403
    # Approve on the generating device: now it can poll.
    res = client.post(f"/api/devices/{device_id}/approve", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(device_id, data["device_secret"]))
    assert res.status_code == 200
    assert res.json()["commands"] == []


def test_link_requires_sign_in(client, cloud):
    code = _pairing_code(client, USER_A)
    res = client.post("/api/devices/link", json={
        "pairing_code": code, "name": "My Laptop", "device_type": "laptop",
    })
    assert res.status_code == 401


def test_link_other_users_code_rejected(client, cloud):
    """A code generated by USER_A must never link USER_B's device — and the
    failed attempt consumes the single-use code, so it cannot be retried."""
    code = _pairing_code(client, USER_A)
    res = _link_device(client, USER_B, code, name="Intruder Laptop")
    assert res.status_code == 400, res.text
    # The code is spent: even its owner cannot use it now.
    res = _link_device(client, USER_A, code, name="My Laptop")
    assert res.status_code == 400
    assert client.get("/api/devices", headers=_auth_headers(USER_B)).json() == []


def test_link_used_code_rejected(client, cloud):
    """A code is single-use: linking twice with it fails the second time."""
    code = _pairing_code(client, USER_A)
    assert _link_device(client, USER_A, code, name="My Laptop").status_code == 201
    res = _link_device(client, USER_A, code, name="Second Laptop")
    assert res.status_code == 400


def test_link_invalid_device_type_does_not_burn_code(client, cloud):
    """A bad device_type is rejected before the code is consumed."""
    code = _pairing_code(client, USER_A)
    res = _link_device(client, USER_A, code, name="My Laptop", device_type="toaster")
    assert res.status_code == 400
    # The same code still links fine afterwards.
    res = _link_device(client, USER_A, code, name="My Laptop")
    assert res.status_code == 201, res.text


def test_link_duplicate_name_rejected(client, cloud):
    """Two devices of one user cannot share a name (same as bridge pairing)."""
    code = _pairing_code(client, USER_A)
    assert _link_device(client, USER_A, code, name="My Laptop").status_code == 201
    code2 = _pairing_code(client, USER_A)
    res = _link_device(client, USER_A, code2, name="My Laptop")
    assert res.status_code == 409


def test_linked_browser_receives_and_reports_ping(client, cloud):
    """A linked + approved browser polls the relay like a bridge and can
    report a ping result (the browser answers ping only; anything else it
    reports as failed — that rule lives in the Companion, not the API)."""
    code = _pairing_code(client, USER_A)
    linked = _link_device(client, USER_A, code, name="My Laptop").json()
    device_id, secret = linked["device_id"], linked["device_secret"]
    client.post(f"/api/devices/{device_id}/approve", headers=_auth_headers(USER_A))
    res = _enqueue(client, USER_A, device_id, "ping")
    assert res.status_code == 201, res.text
    command_id = res.json()["command_id"]
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(device_id, secret))
    assert res.status_code == 200
    assert [c["command_id"] for c in res.json()["commands"]] == [command_id]
    res = client.post(f"/api/devices/commands/{command_id}/result",
                      headers=_device_headers(device_id, secret),
                      json={"status": "succeeded", "output": '{"device_id": "pong"}'})
    assert res.status_code == 200
    res = client.get("/api/commands", headers=_auth_headers(USER_A))
    assert res.json()[0]["status"] == "succeeded"


# --- Piece 10: laptop-to-phone commands (Universal Phase 2) ---

def _approved_companion(client, user: UserIdentity, name: str = "My Phone",
                       device_type: str = "phone"):
    """Link + approve a Companion browser; returns (device_id, secret)."""
    code = _pairing_code(client, user)
    linked = _link_device(client, user, code, name=name, device_type=device_type)
    assert linked.status_code == 201, linked.text
    data = linked.json()
    res = client.post(f"/api/devices/{data['device_id']}/approve",
                      headers=_auth_headers(user))
    assert res.status_code == 200, res.text
    return data["device_id"], data["device_secret"]


def _device_send(client, device_id: str, secret: str, body: dict):
    """POST /api/devices/commands as an authenticated device."""
    return client.post("/api/devices/commands",
                       headers=_device_headers(device_id, secret), json=body)


def test_enqueue_create_reminder_to_companion_gated(client, cloud):
    did, secret = _approved_companion(client, USER_A)
    res = _enqueue(client, USER_A, did, "create_reminder",
                   {"title": "Call mum", "due_time": "tomorrow 9am"})
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "pending_confirmation"
    assert res.json()["requires_confirmation"] is True
    # Gated: never delivered by poll until confirmed.
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(did, secret))
    assert res.status_code == 200
    assert res.json()["commands"] == []


def test_enqueue_show_notification_and_open_view_to_companion(client, cloud):
    did, _ = _approved_companion(client, USER_A)
    res = _enqueue(client, USER_A, did, "show_notification",
                   {"title": "Hello", "body": "From your laptop"})
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "queued"
    assert res.json()["arguments"] == {"title": "Hello", "body": "From your laptop"}
    res = _enqueue(client, USER_A, did, "open_view", {"view": "library"})
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "queued"
    assert res.json()["arguments"] == {"view": "library"}
    # Unknown keys are dropped; body defaults to "".
    res = _enqueue(client, USER_A, did, "show_notification",
                   {"title": "Hi", "bogus": 1})
    assert res.status_code == 201, res.text
    assert res.json()["arguments"] == {"title": "Hi", "body": ""}


def test_enqueue_open_application_to_companion_400(client, cloud):
    did, _ = _approved_companion(client, USER_A)
    res = _enqueue(client, USER_A, did, "open_application", {"app_name": "notepad"})
    assert res.status_code == 400
    assert "ping" in res.text and "show_notification" in res.text
    res = _enqueue(client, USER_A, did, "capture_screenshot")
    assert res.status_code == 400
    assert "open_view" in res.text


def test_enqueue_create_reminder_to_bridge_400(client, cloud):
    did, _ = _approved_device(client, USER_A)
    res = _enqueue(client, USER_A, did, "create_reminder",
                   {"title": "Call mum", "due_time": "tomorrow 9am"})
    assert res.status_code == 400
    # Laptop-only commands still work on a bridge.
    res = _enqueue(client, USER_A, did, "open_application", {"app_name": "notepad"})
    assert res.status_code == 201, res.text


def test_enqueue_ping_to_companion_201(client, cloud):
    did, secret = _approved_companion(client, USER_A)
    res = _enqueue(client, USER_A, did, "ping")
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "queued"
    # The companion can poll and report it, like a bridge.
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(did, secret))
    assert [c["command_type"] for c in res.json()["commands"]] == ["ping"]


def test_device_send_bridge_to_companion_happy_path(client, cloud):
    bridge_id, bridge_secret = _approved_device(client, USER_A, name="Laptop")
    comp_id, comp_secret = _approved_companion(client, USER_A, name="My Phone")
    # Address by device_id.
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": comp_id, "command_type": "show_notification",
        "arguments": {"title": "Hi from laptop"}})
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "queued"
    assert res.json()["device_id"] == comp_id
    # Address by exact device_name.
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_name": "My Phone", "command_type": "open_view",
        "arguments": {"view": "chat"}})
    assert res.status_code == 201, res.text
    assert res.json()["device_id"] == comp_id
    # The companion polls and sees both.
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(comp_id, comp_secret))
    assert [c["command_type"] for c in res.json()["commands"]] == [
        "show_notification", "open_view"]


def test_device_send_wrong_user_target_404(client, cloud):
    bridge_id, bridge_secret = _approved_device(client, USER_A, name="Laptop")
    comp_b, _ = _approved_companion(client, USER_B, name="B Phone")
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": comp_b, "command_type": "ping", "arguments": {}})
    assert res.status_code == 404
    # By name too: B's device name does not exist in A's namespace.
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_name": "B Phone", "command_type": "ping", "arguments": {}})
    assert res.status_code == 404


def test_device_send_bridge_target_400(client, cloud):
    bridge_id, bridge_secret = _approved_device(client, USER_A, name="Laptop")
    other_bridge, _ = _approved_device(client, USER_A, name="Desktop")
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": other_bridge, "command_type": "ping", "arguments": {}})
    assert res.status_code == 400
    assert "Companion" in res.json()["detail"]


def test_device_send_unapproved_target_409(client, cloud):
    bridge_id, bridge_secret = _approved_device(client, USER_A, name="Laptop")
    code = _pairing_code(client, USER_A)
    linked = _link_device(client, USER_A, code, name="Pending Phone",
                          device_type="phone")
    assert linked.status_code == 201, linked.text
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": linked.json()["device_id"], "command_type": "ping",
        "arguments": {}})
    assert res.status_code == 409


def test_device_send_unapproved_caller_403(client, cloud):
    pending = _pair_device(client, USER_A, name="Pending Laptop")
    comp_id, _ = _approved_companion(client, USER_A, name="My Phone")
    res = _device_send(client, pending["device_id"], pending["device_secret"], {
        "device_id": comp_id, "command_type": "ping", "arguments": {}})
    assert res.status_code == 403


def test_device_send_requires_exactly_one_target(client, cloud):
    bridge_id, bridge_secret = _approved_device(client, USER_A, name="Laptop")
    comp_id, _ = _approved_companion(client, USER_A, name="My Phone")
    res = _device_send(client, bridge_id, bridge_secret, {
        "command_type": "ping", "arguments": {}})
    assert res.status_code == 400
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": comp_id, "device_name": "My Phone",
        "command_type": "ping", "arguments": {}})
    assert res.status_code == 400
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": "does-not-exist", "command_type": "ping", "arguments": {}})
    assert res.status_code == 404


def test_device_send_bad_phone_args_400(client, cloud):
    bridge_id, bridge_secret = _approved_device(client, USER_A, name="Laptop")
    comp_id, _ = _approved_companion(client, USER_A, name="My Phone")
    # Bad view.
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": comp_id, "command_type": "open_view",
        "arguments": {"view": "bogus"}})
    assert res.status_code == 400
    # Missing reminder title.
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": comp_id, "command_type": "create_reminder",
        "arguments": {"due_time": "tomorrow"}})
    assert res.status_code == 400
    # Laptop-only type via the send endpoint names the phone actions.
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": comp_id, "command_type": "open_application",
        "arguments": {"app_name": "notepad"}})
    assert res.status_code == 400
    assert "show_notification" in res.text
    # Same bad args via the user enqueue path.
    assert _enqueue(client, USER_A, comp_id, "open_view",
                    {"view": "bogus"}).status_code == 400
    assert _enqueue(client, USER_A, comp_id, "create_reminder",
                    {"due_time": "tomorrow"}).status_code == 400


def test_device_send_gated_create_reminder_pending_confirmation(client, cloud):
    bridge_id, bridge_secret = _approved_device(client, USER_A, name="Laptop")
    comp_id, comp_secret = _approved_companion(client, USER_A, name="My Phone")
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": comp_id, "command_type": "create_reminder",
        "arguments": {"title": "Water plants", "due_time": "tonight 8pm"}})
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "pending_confirmation"
    assert res.json()["requires_confirmation"] is True
    # Not delivered until the user confirms it.
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(comp_id, comp_secret))
    assert res.json()["commands"] == []
    cid = client.get("/api/commands", headers=_auth_headers(USER_A)).json()[0]["command_id"]
    res = client.post(f"/api/commands/{cid}/confirm", headers=_auth_headers(USER_A),
                      json={"approve": True})
    assert res.status_code == 200
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(comp_id, comp_secret))
    assert [c["command_id"] for c in res.json()["commands"]] == [cid]


# --- Piece 11: tablet as a command source (Universal Phase 3) ---
# The backend already accepts "tablet" in DEVICE_TYPES and /api/devices/link
# sets app_version server-side to "companion-web-1.0" for any linked
# browser, so a tablet Companion resolves to kind "companion" via
# target_kind_for_device() (app_version-based, never device_type-based).
# These tests pin that: a tablet links, lists, and receives exactly the
# phone allowlist — no laptop-only commands — over both enqueue paths.


def test_link_tablet_companion_device_happy_path(client, cloud):
    """Link a device with device_type "tablet" end to end: pending, then
    approved; the devices list shows device_type "tablet" and app_version
    "companion-web-1.0", and the secret is never in the list."""
    code = _pairing_code(client, USER_A)
    res = _link_device(client, USER_A, code, name="My Tablet", device_type="tablet")
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["status"] == "pending"
    assert data["device_type"] == "tablet"
    assert data["device_secret"]
    device_id = data["device_id"]
    res = client.get("/api/devices", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    devices = res.json()
    assert len(devices) == 1
    assert devices[0]["device_id"] == device_id
    assert devices[0]["device_type"] == "tablet"
    assert devices[0]["app_version"] == "companion-web-1.0"
    assert "device_secret" not in res.text
    assert data["device_secret"] not in res.text
    # Pending devices cannot poll for commands yet.
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(device_id, data["device_secret"]))
    assert res.status_code == 403
    # Approve on the generating device: now it can poll.
    res = client.post(f"/api/devices/{device_id}/approve", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json()["device_type"] == "tablet"
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(device_id, data["device_secret"]))
    assert res.status_code == 200
    assert res.json()["commands"] == []


def test_enqueue_to_tablet_companion_phone_allowlist_only(client, cloud):
    """A tablet Companion target is kind "companion" (app_version-based):
    phone-allowlist commands are accepted, laptop-only ones are 400 —
    exactly like a phone Companion, even though the sender is a user JWT
    and the target is a tablet, not a phone."""
    did, _ = _approved_companion(client, USER_A, name="My Tablet",
                                device_type="tablet")
    # Phone-allowlist command, gated like on a phone.
    res = _enqueue(client, USER_A, did, "create_reminder",
                   {"title": "Call mum", "due_time": "tomorrow 9am"})
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "pending_confirmation"
    assert res.json()["requires_confirmation"] is True
    # Laptop-only commands are rejected and name the phone actions.
    res = _enqueue(client, USER_A, did, "open_application", {"app_name": "notepad"})
    assert res.status_code == 400
    assert "ping" in res.text and "show_notification" in res.text
    res = _enqueue(client, USER_A, did, "capture_screenshot")
    assert res.status_code == 400
    assert "open_view" in res.text
    # Other phone-allowlist commands queue normally.
    res = _enqueue(client, USER_A, did, "show_notification",
                   {"title": "Hi tablet", "body": "From your laptop"})
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "queued"


def test_device_send_bridge_to_tablet_companion(client, cloud):
    """Piece 10 reverse relay, tablet target: an approved laptop bridge
    addresses a tablet Companion by device_id and by device_name; the
    tablet polls and sees both, and a gated create_reminder stays
    pending_confirmation until the user confirms it."""
    bridge_id, bridge_secret = _approved_device(client, USER_A, name="Laptop")
    tab_id, tab_secret = _approved_companion(client, USER_A, name="My Tablet",
                                            device_type="tablet")
    # Address by device_id.
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": tab_id, "command_type": "show_notification",
        "arguments": {"title": "Hi from laptop"}})
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "queued"
    assert res.json()["device_id"] == tab_id
    # Address by exact device_name.
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_name": "My Tablet", "command_type": "open_view",
        "arguments": {"view": "chat"}})
    assert res.status_code == 201, res.text
    assert res.json()["device_id"] == tab_id
    # Gated reminder via the device-auth send endpoint.
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": tab_id, "command_type": "create_reminder",
        "arguments": {"title": "Water plants", "due_time": "tonight 8pm"}})
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "pending_confirmation"
    # The tablet polls: only the two queued commands arrive.
    res = client.get("/api/devices/commands/pending",
                     headers=_device_headers(tab_id, tab_secret))
    assert [c["command_type"] for c in res.json()["commands"]] == [
        "show_notification", "open_view"]
    # Laptop-only type via the send endpoint is still rejected.
    res = _device_send(client, bridge_id, bridge_secret, {
        "device_id": tab_id, "command_type": "open_application",
        "arguments": {"app_name": "notepad"}})
    assert res.status_code == 400
    assert "show_notification" in res.text


# --- Piece 12: device controls (volume, brightness, Wi-Fi status) ---
# Server side only: allowlist + arg validation + enqueue path. The bridge
# executes the commands and produces the result JSON; the server only
# validates args and relays. Volume/brightness setters are NOT
# confirmation-gated (user-initiated, instantly reversible, own approved
# device); reads are never gated; there is no Wi-Fi toggle.

PIECE12_COMMANDS = {
    "get_volume", "set_volume", "mute_volume", "unmute_volume",
    "get_brightness", "set_brightness", "get_wifi_status",
}


def test_piece12_allowlist_contains_new_types():
    from app.core.devices import (
        DEVICE_COMMAND_ALLOWLIST, PHONE_COMMAND_ALLOWLIST,
        REQUIRES_CONFIRMATION,
    )

    assert PIECE12_COMMANDS <= set(DEVICE_COMMAND_ALLOWLIST)
    # Laptop-only: never offered to a Companion target.
    assert PIECE12_COMMANDS.isdisjoint(set(PHONE_COMMAND_ALLOWLIST))
    # Not confirmation-gated: user-initiated and instantly reversible.
    assert PIECE12_COMMANDS.isdisjoint(set(REQUIRES_CONFIRMATION))


def _validate(name, args):
    """Small helper so the Piece 12 tests read like the registry calls."""
    from app.tools.registry import tool_registry

    return tool_registry._validate_args(name, args)


def test_piece12_level_validation():
    from app.core.devices import validate_device_command_args

    for cmd in ("set_volume", "set_brightness"):
        assert _validate(cmd, {"level": 0}) == {"level": 0}
        assert _validate(cmd, {"level": 100}) == {"level": 100}
        # Numeric string (Companion form values) is coerced to int.
        assert _validate(cmd, {"level": "50"}) == {"level": 50}
        for bad in (-1, 101, "loud", 50.5, True):
            with pytest.raises(ValueError):
                _validate(cmd, {"level": bad})
        with pytest.raises(ValueError):
            _validate(cmd, {})
    # The device-command path validates the same way.
    assert validate_device_command_args("set_volume", {"level": "42"}) == {"level": 42}
    with pytest.raises(ValueError):
        validate_device_command_args("set_brightness", {"level": 150})


def test_piece12_read_commands_take_no_args():
    for cmd in ("get_volume", "get_brightness", "get_wifi_status",
                "mute_volume", "unmute_volume"):
        assert _validate(cmd, {}) == {}
        assert _validate(cmd, {"bogus": 1}) == {}


def test_piece12_enqueue_set_volume_queued_not_gated(client, cloud):
    did, _ = _approved_device(client, USER_A)
    res = _enqueue(client, USER_A, did, "set_volume", {"level": 50})
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "queued"
    assert res.json()["requires_confirmation"] is False
    assert res.json()["arguments"] == {"level": 50}
    res = _enqueue(client, USER_A, did, "get_wifi_status")
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "queued"
    assert res.json()["requires_confirmation"] is False
    # The other setters/mutes queue the same way, ungated.
    for cmd, args in (("mute_volume", {}), ("unmute_volume", {}),
                      ("set_brightness", {"level": 80}),
                      ("get_volume", {}), ("get_brightness", {})):
        res = _enqueue(client, USER_A, did, cmd, args)
        assert res.status_code == 201, res.text
        assert res.json()["status"] == "queued"
        assert res.json()["requires_confirmation"] is False


def test_piece12_enqueue_bad_level_400(client, cloud):
    did, _ = _approved_device(client, USER_A)
    res = _enqueue(client, USER_A, did, "set_volume", {"level": 150})
    assert res.status_code == 400
    assert "level" in res.text.lower()
    res = _enqueue(client, USER_A, did, "set_brightness", {"level": "loud"})
    assert res.status_code == 400
    res = _enqueue(client, USER_A, did, "set_volume", {})
    assert res.status_code == 400


def test_piece12_companion_target_rejects_laptop_only_types(client, cloud):
    did, _ = _approved_companion(client, USER_A)
    for cmd, args in (("set_volume", {"level": 50}), ("get_volume", {}),
                      ("mute_volume", {}), ("set_brightness", {"level": 50}),
                      ("get_brightness", {}), ("get_wifi_status", {})):
        res = _enqueue(client, USER_A, did, cmd, args)
        assert res.status_code == 400, (cmd, res.text)
    # A tablet Companion is rejected the same way (kind "companion").
    tab_id, _ = _approved_companion(client, USER_A, name="My Tablet",
                                    device_type="tablet")
    assert _enqueue(client, USER_A, tab_id, "set_volume",
                    {"level": 50}).status_code == 400
    assert _enqueue(client, USER_A, tab_id, "get_wifi_status").status_code == 400


def test_piece12_server_bridge_allowlist_identity():
    """The server allowlist and the bridge's ALLOWED_COMMANDS must be
    exactly equal, parsed from source with ast (the bridge is a
    standalone script outside the package, so it is never imported).
    A drift here means a command the server enqueues but the bridge
    refuses — or vice versa."""
    import ast
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]

    def _frozenset_from(path: Path, name: str) -> set:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            target = None
            value = None
            if isinstance(node, ast.Assign):
                value = node.value
                targets = node.targets
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                value = node.value
                targets = [node.target]
            else:
                continue
            for target in targets:
                if isinstance(target, ast.Name) and target.id == name:
                    if isinstance(value, ast.Call) and value.args:
                        value = value.args[0]
                    if isinstance(value, (ast.Set, ast.List, ast.Tuple)):
                        return {
                            elt.value for elt in value.elts
                            if isinstance(elt, ast.Constant)
                        }
        raise AssertionError(f"{name} not found as a literal in {path}")

    server = _frozenset_from(repo_root / "backend" / "app" / "core" / "devices.py",
                             "DEVICE_COMMAND_ALLOWLIST")
    bridge = _frozenset_from(repo_root / "bridge" / "jarvis_bridge.py",
                             "ALLOWED_COMMANDS")
    assert server == bridge, (
        f"server↔bridge allowlist drift: server-only={sorted(server - bridge)}, "
        f"bridge-only={sorted(bridge - server)}"
    )

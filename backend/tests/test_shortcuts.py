"""Quick-action shortcuts (Piece 27): GET / POST / DELETE /api/shortcuts.

Backend contract under test:
- auth-gated (401 without sign-in, cloud mode);
- create/list/delete are scoped to the signed-in user only — one user
  never sees or deletes another user's shortcuts;
- label + prompt are both required and non-empty after stripping
  (empty / whitespace-only is a 422);
- cap of 20 shortcuts per user — the 21st create is a 422 with the
  "You can save up to 20 shortcuts" message;
- deleting a non-existent id (or another user's id) is a 404 and
  reveals nothing about ownership; deleting removes only that shortcut;
- list returns shortcuts in creation order.

Tests use the real storage path (TestClient + the real FileUserStore),
not a stand-in.
"""
from starlette.testclient import TestClient

from app.core.config import settings
from app.core.session import create_session_token
from app.core.user_context import UserIdentity
from app.main import app

USER_A = UserIdentity(sub="google-sub-shortcuts-a", email="a@example.com", name="User A")
USER_B = UserIdentity(sub="google-sub-shortcuts-b", email="b@example.com", name="User B")

MAX_SHORTCUTS = 20
CAP_MESSAGE = "You can save up to 20 shortcuts"


def _auth_headers(user: UserIdentity) -> dict:
    return {"Authorization": f"Bearer {create_session_token(user)}"}


def _cloud_client(monkeypatch) -> TestClient:
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    return TestClient(app)


def _create(client, user, label="Morning brief", prompt="Give me my morning briefing."):
    return client.post("/api/shortcuts", json={"label": label, "prompt": prompt},
                       headers=_auth_headers(user))


def test_create_and_list_shortcut(monkeypatch):
    client = _cloud_client(monkeypatch)
    resp = _create(client, USER_A)
    assert resp.status_code == 201
    body = resp.json()
    assert body["id"].startswith("sc_")
    assert body["label"] == "Morning brief"
    assert body["prompt"] == "Give me my morning briefing."
    assert body["created_at"] is not None

    resp = client.get("/api/shortcuts", headers=_auth_headers(USER_A))
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 1
    assert items[0]["id"] == body["id"]
    assert items[0]["label"] == "Morning brief"
    assert items[0]["prompt"] == "Give me my morning briefing."


def test_list_empty_for_new_user(monkeypatch):
    client = _cloud_client(monkeypatch)
    resp = client.get("/api/shortcuts", headers=_auth_headers(USER_A))
    assert resp.status_code == 200
    assert resp.json() == []


def test_list_returns_creation_order(monkeypatch):
    client = _cloud_client(monkeypatch)
    ids = []
    for i in range(3):
        resp = _create(client, USER_A, label=f"Shortcut {i}", prompt=f"Prompt {i}")
        assert resp.status_code == 201
        ids.append(resp.json()["id"])
    resp = client.get("/api/shortcuts", headers=_auth_headers(USER_A))
    assert resp.status_code == 200
    assert [s["id"] for s in resp.json()] == ids


def test_delete_shortcut_removes_only_that_one(monkeypatch):
    client = _cloud_client(monkeypatch)
    first = _create(client, USER_A, label="First", prompt="First prompt").json()
    second = _create(client, USER_A, label="Second", prompt="Second prompt").json()
    resp = client.delete(f"/api/shortcuts/{first['id']}", headers=_auth_headers(USER_A))
    assert resp.status_code == 200
    assert resp.json() == {"deleted": True, "id": first["id"]}
    remaining = client.get("/api/shortcuts", headers=_auth_headers(USER_A)).json()
    assert len(remaining) == 1
    assert remaining[0]["id"] == second["id"]


def test_delete_nonexistent_shortcut_is_404(monkeypatch):
    client = _cloud_client(monkeypatch)
    resp = client.delete("/api/shortcuts/sc_doesnotexist", headers=_auth_headers(USER_A))
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"].lower()


def test_cap_of_twenty_enforced(monkeypatch):
    client = _cloud_client(monkeypatch)
    for i in range(MAX_SHORTCUTS):
        resp = _create(client, USER_A, label=f"S{i}", prompt=f"P{i}")
        assert resp.status_code == 201, i
    resp = _create(client, USER_A, label="One too many", prompt="No room")
    assert resp.status_code == 422
    assert CAP_MESSAGE in resp.json()["detail"]
    # The 21st was not stored.
    items = client.get("/api/shortcuts", headers=_auth_headers(USER_A)).json()
    assert len(items) == MAX_SHORTCUTS
    # Deleting one frees a slot.
    client.delete(f"/api/shortcuts/{items[0]['id']}", headers=_auth_headers(USER_A))
    resp = _create(client, USER_A, label="Fits again", prompt="Room now")
    assert resp.status_code == 201


def test_cap_is_per_user(monkeypatch):
    client = _cloud_client(monkeypatch)
    for i in range(MAX_SHORTCUTS):
        assert _create(client, USER_A, label=f"A{i}", prompt=f"P{i}").status_code == 201
    # User B still has their own 20 slots.
    resp = _create(client, USER_B, label="B first", prompt="B prompt")
    assert resp.status_code == 201


def test_one_user_never_sees_anothers_shortcuts(monkeypatch):
    client = _cloud_client(monkeypatch)
    created = _create(client, USER_A, label="A secret", prompt="A secret prompt").json()
    resp = client.get("/api/shortcuts", headers=_auth_headers(USER_B))
    assert resp.status_code == 200
    assert resp.json() == []
    # And B cannot delete A's shortcut: 404, and it is still there.
    resp = client.delete(f"/api/shortcuts/{created['id']}", headers=_auth_headers(USER_B))
    assert resp.status_code == 404
    remaining = client.get("/api/shortcuts", headers=_auth_headers(USER_A)).json()
    assert len(remaining) == 1
    assert remaining[0]["id"] == created["id"]


def test_empty_label_or_prompt_rejected(monkeypatch):
    client = _cloud_client(monkeypatch)
    for payload in (
        {"label": "", "prompt": "Some prompt"},
        {"label": "   ", "prompt": "Some prompt"},
        {"label": "Label", "prompt": ""},
        {"label": "Label", "prompt": "   "},
        {"label": "Label"},
        {"prompt": "Prompt"},
        {},
    ):
        resp = client.post("/api/shortcuts", json=payload, headers=_auth_headers(USER_A))
        assert resp.status_code == 422, payload
    assert client.get("/api/shortcuts", headers=_auth_headers(USER_A)).json() == []


def test_whitespace_is_stripped_on_create(monkeypatch):
    client = _cloud_client(monkeypatch)
    resp = _create(client, USER_A, label="  Padded label  ", prompt="  Padded prompt  ")
    assert resp.status_code == 201
    assert resp.json()["label"] == "Padded label"
    assert resp.json()["prompt"] == "Padded prompt"


def test_shortcuts_require_sign_in(monkeypatch):
    client = _cloud_client(monkeypatch)
    assert client.get("/api/shortcuts").status_code == 401
    assert client.post("/api/shortcuts",
                       json={"label": "x", "prompt": "y"}).status_code == 401
    assert client.delete("/api/shortcuts/sc_anything").status_code == 401

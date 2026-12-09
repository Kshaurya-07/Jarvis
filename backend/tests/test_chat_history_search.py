"""Chat history search (Piece 26): GET /api/chat/history/search.

Backend contract under test:
- auth-gated (401 without sign-in, cloud mode);
- searches ONLY the signed-in user's own history, case-insensitively,
  across both user messages and Jarvis replies;
- blank/missing ``q`` is a 400, never a dump of all history;
- at most 20 results, with ``total`` / ``has_more`` saying whether more
  matches exist;
- read-only: searching never modifies history.

Tests use the real history storage path (TestClient + the real
FileUserStore via ``get_user_store().append_chat``), not a stand-in.
"""
from starlette.testclient import TestClient

from app.core.config import settings
from app.core.session import create_session_token
from app.core.store import get_user_store
from app.core.user_context import UserIdentity
from app.main import app

USER_A = UserIdentity(sub="google-sub-search-a", email="a@example.com", name="User A")
USER_B = UserIdentity(sub="google-sub-search-b", email="b@example.com", name="User B")

SEARCH_LIMIT = 20


def _auth_headers(user: UserIdentity) -> dict:
    return {"Authorization": f"Bearer {create_session_token(user)}"}


def _cloud_client(monkeypatch) -> TestClient:
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    return TestClient(app)


def _seed(user, turns):
    store = get_user_store()
    for role, content in turns:
        store.append_chat(user, role, content)


def test_finds_user_message(monkeypatch):
    client = _cloud_client(monkeypatch)
    _seed(USER_A, [
        ("user", "Remind me about the dentist tomorrow"),
        ("assistant", "Done, I will remind you."),
    ])
    resp = client.get("/api/chat/history/search", params={"q": "dentist"},
                      headers=_auth_headers(USER_A))
    assert resp.status_code == 200
    body = resp.json()
    assert body["query"] == "dentist"
    assert body["total"] == 1
    assert len(body["results"]) == 1
    assert body["results"][0]["role"] == "user"
    assert "dentist" in body["results"][0]["content"]
    assert body["results"][0]["index"] == 0
    assert body["results"][0]["created_at"] is not None
    assert body["limit"] == SEARCH_LIMIT
    assert body["has_more"] is False


def test_finds_jarvis_reply(monkeypatch):
    client = _cloud_client(monkeypatch)
    _seed(USER_A, [
        ("user", "What is the weather like?"),
        ("assistant", "The forecast mentions thunderstorms in the evening."),
    ])
    resp = client.get("/api/chat/history/search", params={"q": "thunderstorms"},
                      headers=_auth_headers(USER_A))
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["results"][0]["role"] == "assistant"
    assert "thunderstorms" in body["results"][0]["content"]
    assert body["results"][0]["index"] == 1


def test_search_is_case_insensitive(monkeypatch):
    client = _cloud_client(monkeypatch)
    _seed(USER_A, [
        ("user", "Tell me about Photosynthesis"),
        ("assistant", "PHOTOSYNTHESIS is how plants make food."),
    ])
    for q in ("photosynthesis", "PHOTOSYNTHESIS", "PhotoSynthesis"):
        resp = client.get("/api/chat/history/search", params={"q": q},
                          headers=_auth_headers(USER_A))
        assert resp.status_code == 200
        assert resp.json()["total"] == 2, q


def test_non_matching_query_returns_empty(monkeypatch):
    client = _cloud_client(monkeypatch)
    _seed(USER_A, [("user", "Hello there"), ("assistant", "Hi!")])
    resp = client.get("/api/chat/history/search", params={"q": "zebra-no-match"},
                      headers=_auth_headers(USER_A))
    assert resp.status_code == 200
    body = resp.json()
    assert body["results"] == []
    assert body["total"] == 0
    assert body["has_more"] is False


def test_never_returns_other_users_messages(monkeypatch):
    client = _cloud_client(monkeypatch)
    _seed(USER_A, [("user", "My secret pineapple codeword")])
    _seed(USER_B, [
        ("user", "My secret pineapple codeword"),
        ("assistant", "Your pineapple codeword is noted, User B."),
    ])
    resp = client.get("/api/chat/history/search", params={"q": "pineapple"},
                      headers=_auth_headers(USER_A))
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert all("User B" not in r["content"] for r in body["results"])
    assert body["results"][0]["content"] == "My secret pineapple codeword"
    # History itself is untouched by the search.
    assert len(get_user_store().list_chat(USER_A, limit=50)) == 1
    assert len(get_user_store().list_chat(USER_B, limit=50)) == 2


def test_empty_query_is_rejected(monkeypatch):
    client = _cloud_client(monkeypatch)
    _seed(USER_A, [("user", "Something searchable")])
    for params in ({"q": ""}, {"q": "   "}, {}):
        resp = client.get("/api/chat/history/search", params=params,
                          headers=_auth_headers(USER_A))
        assert resp.status_code == 400, params
        assert "q" in resp.json()["detail"]


def test_result_cap_is_respected(monkeypatch):
    client = _cloud_client(monkeypatch)
    _seed(USER_A, [("user", f"Cap test message number {i} about mangoes")
                   for i in range(25)])
    resp = client.get("/api/chat/history/search", params={"q": "mangoes"},
                      headers=_auth_headers(USER_A))
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["results"]) == SEARCH_LIMIT
    assert body["total"] == 25
    assert body["limit"] == SEARCH_LIMIT
    assert body["has_more"] is True
    # Oldest matches first, in history order.
    assert body["results"][0]["index"] == 0
    assert body["results"][-1]["index"] == SEARCH_LIMIT - 1


def test_search_requires_sign_in(monkeypatch):
    client = _cloud_client(monkeypatch)
    _seed(USER_A, [("user", "Something searchable")])
    resp = client.get("/api/chat/history/search", params={"q": "searchable"})
    assert resp.status_code == 401

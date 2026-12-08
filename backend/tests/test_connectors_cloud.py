"""Connectors round: per-user Google OAuth tokens + Gmail/Calendar in cloud mode.

Security properties pinned here:
* Tokens are encrypted at rest (Fernet, same key derivation as BYOK) —
  the stored bytes never contain a token in plaintext.
* Per-user isolation: user B can never load, see, or use user A's tokens,
  via the store, the manager, or the HTTP routes.
* The Gmail/Calendar OAuth flow is a separate consent from sign-in, bound
  to its own signed state cookie (flow="gmail") that cannot be replayed
  at the login callback.
* Disconnect revokes with Google and deletes only that user's tokens.
"""
import base64
import json
from unittest.mock import MagicMock, patch

import pytest

from app.core.config import settings
from app.core.google_auth import google_auth_manager
from app.core.google_tokens import (
    delete_google_tokens,
    google_tokens_status,
    load_google_tokens,
    save_google_tokens,
)
from app.core.session import (
    create_oauth_state_token,
    create_session_token,
    verify_oauth_state_token,
)
from app.core.user_context import UserIdentity, set_current_user, user_paths

USER_A = UserIdentity(sub="google-oauth2|user-a", email="a@example.com", name="User A")
USER_B = UserIdentity(sub="google-oauth2|user-b", email="b@example.com", name="User B")

PAYLOAD_A = {
    "access_token": "ya29.access-token-for-user-a",
    "refresh_token": "1//refresh-token-for-user-a",
    "token_uri": "https://oauth2.googleapis.com/token",
    "client_id": "test-client-id.apps.googleusercontent.com",
    "client_secret": "test-client-secret",
    "scopes": settings.GOOGLE_OAUTH_SCOPES,
    "account_email": "a@gmail.com",
    "connected_at": "2026-12-09T00:00:00Z",
    "expires_in": 3600,
}


def _fake_id_token(email: str) -> str:
    """Minimal unsigned JWT carrying only an email claim (display only)."""
    payload = base64.urlsafe_b64encode(json.dumps({"email": email}).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJub25lIn0.{payload}.sig"


def _token_response(email: str = "a@gmail.com") -> dict:
    return {
        "access_token": "ya29.access-token-for-user-a",
        "refresh_token": "1//refresh-token-for-user-a",
        "expires_in": 3600,
        "id_token": _fake_id_token(email),
    }


def _mock_httpx_post(monkeypatch, response_json, status_code=200):
    """Patch httpx.Client so token-exchange / revoke POSTs return canned JSON."""
    mock_resp = MagicMock()
    mock_resp.status_code = status_code
    mock_resp.json.return_value = response_json
    mock_resp.headers = {"content-type": "application/json"}
    mock_resp.text = json.dumps(response_json)
    mock_client = MagicMock()
    mock_client.post.return_value = mock_resp
    mock_client.__enter__.return_value = mock_client
    mock_client.__exit__.return_value = False
    monkeypatch.setattr("app.core.google_auth.httpx.Client", lambda *a, **k: mock_client)
    return mock_client


@pytest.fixture
def cloud(monkeypatch):
    """Cloud mode on (file store backend — DATABASE_URL stays None)."""
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setattr(
        settings, "GOOGLE_REDIRECT_URI",
        "https://jarvis-kumar-shaurya.vercel.app/api/auth/google/callback",
    )
    yield


def _auth_headers(user: UserIdentity) -> dict:
    return {"Authorization": f"Bearer {create_session_token(user)}"}


def _state_cookie(res) -> dict:
    """Extract the signed state cookie from a /url response.

    The cookie is Secure in cloud mode, so the http://testserver client
    does not send it back automatically — pass it explicitly, as a real
    HTTPS browser would.
    """
    set_cookie = res.headers.get("set-cookie", "")
    pair = set_cookie.split(";")[0]
    name, _, value = pair.partition("=")
    assert name == "jarvis_google_oauth_state"
    return {name: value}


# --- token store: encryption + isolation ---

def test_decode_row_keeps_encrypted_payload_bytes():
    """Regression: Postgres _decode_row must not decode the token BYTEA.

    It decodes every bytes value to str except the Fernet-ciphertext
    columns. If encrypted_payload were decoded, load_google_tokens would
    get a str, bytes(str) would raise TypeError, and every token read in
    production (status / Gmail / Calendar) would 500. No live DB needed:
    _decode_row is a pure function.
    """
    from app.core.store import PostgresUserStore

    row = PostgresUserStore._decode_row({
        "user_ns": "user_abc",
        "encrypted_payload": b"gAAAAABloremipsum",
        "encrypted_key": b"gAAAAABkeybytes",
        "account_email": b"a@gmail.com",
    })
    assert isinstance(row["encrypted_payload"], bytes)
    assert row["encrypted_payload"] == b"gAAAAABloremipsum"
    assert isinstance(row["encrypted_key"], bytes)
    assert row["account_email"] == "a@gmail.com"

def test_google_tokens_encrypted_at_rest(cloud):
    save_google_tokens(USER_A, dict(PAYLOAD_A))
    raw = user_paths(USER_A).google_tokens_file.read_bytes()
    # No token value may appear in the stored bytes (Fernet ciphertext).
    assert PAYLOAD_A["access_token"].encode() not in raw
    assert PAYLOAD_A["refresh_token"].encode() not in raw
    assert PAYLOAD_A["client_secret"].encode() not in raw
    assert load_google_tokens(USER_A) == PAYLOAD_A
    meta = google_tokens_status(USER_A)
    assert meta["connected"] is True
    assert meta["account_email"] == "a@gmail.com"
    assert meta["scopes"] == settings.GOOGLE_OAUTH_SCOPES
    assert "Local file" in meta["storage_backend"]


def test_google_tokens_per_user_isolation(cloud):
    save_google_tokens(USER_A, dict(PAYLOAD_A))
    assert load_google_tokens(USER_B) is None
    assert google_tokens_status(USER_B)["connected"] is False
    assert google_auth_manager.is_connected(user=USER_A) is True
    assert google_auth_manager.is_connected(user=USER_B) is False
    st_a = google_auth_manager.get_status(user=USER_A)
    assert st_a["connected"] is True and st_a["account_email"] == "a@gmail.com"
    assert google_auth_manager.get_status(user=USER_B)["connected"] is False


def test_google_tokens_delete_only_that_user(cloud):
    save_google_tokens(USER_A, dict(PAYLOAD_A))
    save_google_tokens(USER_B, dict(PAYLOAD_A, account_email="b@gmail.com"))
    assert delete_google_tokens(USER_A) is True
    assert load_google_tokens(USER_A) is None
    assert google_tokens_status(USER_A)["connected"] is False
    # User B is untouched.
    assert load_google_tokens(USER_B) is not None
    assert google_tokens_status(USER_B)["account_email"] == "b@gmail.com"


def test_manager_disconnect_revokes_and_isolates(cloud, monkeypatch):
    save_google_tokens(USER_A, dict(PAYLOAD_A))
    save_google_tokens(USER_B, dict(PAYLOAD_A, account_email="b@gmail.com"))
    _mock_httpx_post(monkeypatch, {})
    res = google_auth_manager.disconnect(user=USER_A)
    assert res["status"] == "disconnected"
    assert res["revoked_remotely"] is True
    assert google_auth_manager.is_connected(user=USER_A) is False
    assert google_auth_manager.is_connected(user=USER_B) is True


# --- state-cookie flow binding ---

def test_oauth_state_token_flow_binding():
    token = create_oauth_state_token("s1", "verifier1", "https://example.com/cb", flow="gmail")
    assert verify_oauth_state_token(token, flow="gmail")["state"] == "s1"
    assert verify_oauth_state_token(token, flow="login") is None
    # Callers that pass no flow keep the old behaviour.
    assert verify_oauth_state_token(token)["state"] == "s1"
    login_token = create_oauth_state_token("s2", "verifier2", "https://example.com/cb")
    assert verify_oauth_state_token(login_token, flow="gmail") is None
    assert verify_oauth_state_token(login_token, flow="login")["state"] == "s2"


# --- HTTP routes in cloud mode ---

def test_cloud_routes_require_sign_in(client, cloud):
    assert client.get("/api/auth/google/url").status_code == 401
    assert client.get("/api/auth/google/status").status_code == 401
    assert client.get("/api/gmail/messages").status_code == 401
    assert client.get("/api/calendar/events").status_code == 401


def test_cloud_url_endpoint_sets_state_cookie(client, cloud):
    res = client.get("/api/auth/google/url", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    data = res.json()
    assert "accounts.google.com/o/oauth2/v2/auth" in data["auth_url"]
    assert "gmail.readonly" in data["auth_url"]
    assert "calendar.readonly" in data["auth_url"]
    assert "access_type=offline" in data["auth_url"]
    assert "prompt=consent" in data["auth_url"]
    assert data["scopes"] == settings.GOOGLE_OAUTH_SCOPES
    assert "jarvis_google_oauth_state" in res.headers.get("set-cookie", "")


def test_cloud_status_not_connected(client, cloud):
    res = client.get("/api/auth/google/status", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json()["connected"] is False


def test_cloud_gmail_endpoints_400_when_not_connected(client, cloud):
    res = client.get("/api/gmail/messages", headers=_auth_headers(USER_A))
    assert res.status_code == 400
    assert "not connected" in res.json()["detail"].lower()
    res = client.get("/api/calendar/events", headers=_auth_headers(USER_A))
    assert res.status_code == 400
    assert "not connected" in res.json()["detail"].lower()


def test_cloud_callback_rejects_bad_state(client, cloud):
    res = client.get(
        "/api/auth/google/callback?code=x&state=wrong&format=json",
        headers=_auth_headers(USER_A),
    )
    assert res.status_code == 400


def test_cloud_connect_flow_end_to_end(client, cloud, monkeypatch):
    # 1. Get the connect URL (sets the signed state cookie).
    res_url = client.get("/api/auth/google/url", headers=_auth_headers(USER_A))
    assert res_url.status_code == 200
    state = res_url.json()["state"]
    cookies = _state_cookie(res_url)

    # 2. Google redirects back; exchange the code (mocked token endpoint).
    _mock_httpx_post(monkeypatch, _token_response("a@gmail.com"))
    res_cb = client.get(
        f"/api/auth/google/callback?code=auth-code-123&state={state}&format=json",
        headers=_auth_headers(USER_A),
        cookies=cookies,
    )
    assert res_cb.status_code == 200
    assert res_cb.json()["status"] == "connected"
    assert res_cb.json()["account_email"] == "a@gmail.com"

    # 3. Status now shows the connection.
    res_st = client.get("/api/auth/google/status", headers=_auth_headers(USER_A))
    assert res_st.json()["connected"] is True
    assert res_st.json()["account_email"] == "a@gmail.com"

    # 4. Gmail list works through the stored per-user tokens (mocked API).
    mock_service = MagicMock()
    mock_messages = MagicMock()
    mock_service.users.return_value.messages.return_value = mock_messages
    mock_list = MagicMock()
    mock_list.execute.return_value = {"messages": [{"id": "m1"}]}
    mock_messages.list.return_value = mock_list
    mock_get = MagicMock()
    mock_get.execute.return_value = {
        "id": "m1",
        "threadId": "t1",
        "payload": {"headers": [
            {"name": "From", "value": "x@example.com"},
            {"name": "Subject", "value": "Hello"},
            {"name": "Date", "value": "Mon, 9 Nov 2026 11:00:00 +0000"},
        ]},
        "snippet": "hi",
    }
    mock_messages.get.return_value = mock_get
    with patch("app.tools.gmail_tools.build", return_value=mock_service):
        res_gmail = client.get("/api/gmail/messages", headers=_auth_headers(USER_A))
    assert res_gmail.status_code == 200
    assert res_gmail.json()["count"] == 1
    assert res_gmail.json()["messages"][0]["subject"] == "Hello"

    # 5. User B is still unconnected (isolation via routes).
    assert client.get("/api/auth/google/status", headers=_auth_headers(USER_B)).json()["connected"] is False
    res_b = client.get("/api/gmail/messages", headers=_auth_headers(USER_B))
    assert res_b.status_code == 400

    # 6. Disconnect (mocked revoke) removes only A's tokens.
    _mock_httpx_post(monkeypatch, {})
    res_disc = client.post("/api/auth/google/disconnect", headers=_auth_headers(USER_A))
    assert res_disc.status_code == 200
    assert res_disc.json()["status"] == "disconnected"
    assert client.get("/api/auth/google/status", headers=_auth_headers(USER_A)).json()["connected"] is False
    res_gmail2 = client.get("/api/gmail/messages", headers=_auth_headers(USER_A))
    assert res_gmail2.status_code == 400


def test_cloud_callback_redirects_browser_on_success(client, cloud, monkeypatch):
    res_url = client.get("/api/auth/google/url", headers=_auth_headers(USER_A))
    state = res_url.json()["state"]
    _mock_httpx_post(monkeypatch, _token_response("a@gmail.com"))
    res_cb = client.get(
        f"/api/auth/google/callback?code=auth-code-123&state={state}",
        headers=_auth_headers(USER_A),
        cookies=_state_cookie(res_url),
        follow_redirects=False,
    )
    assert res_cb.status_code == 303
    assert res_cb.headers["location"].endswith("/mobile/?google=connected")


def test_cloud_callback_redirects_browser_on_error(client, cloud):
    res = client.get(
        "/api/auth/google/callback?code=x&state=wrong",
        headers=_auth_headers(USER_A),
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert res.headers["location"].endswith("/mobile/?google=error")

"""Piece 20 (backend half): browser-extension tokens.

Covers: token minting/hashing (HMAC-SHA256, never stored in plaintext),
issue/list/revoke via the token-management endpoints, the 5-token cap,
revocation invalidating the token at once, ``require_extension_user``
on the five extension endpoints in CLOUD_MODE (401 with no auth, garbage
Bearer, device secret, or revoked token; 200 with a valid extension
token or a valid Google JWT), wrong-user isolation, extension tokens
NOT authenticating non-extension endpoints, token management being
JWT-only, and chrome-extension:// CORS.

Security note for this file: every token used here is generated in-test
(never a real or production value) and is never printed or logged —
assertions compare only hashes, hints, ids, and status codes, or check
that a generated value is absent from stored data.
"""
from unittest.mock import MagicMock, patch

import pytest

from app.core.config import settings
from app.core.devices import generate_device_secret
from app.core.extension_tokens import (
    EXTENSION_TOKEN_PREFIX,
    MAX_EXTENSION_TOKENS_PER_USER,
    extension_token_matches,
    generate_extension_token,
    hash_extension_token,
    issue_extension_token,
    list_extension_tokens,
    revoke_extension_token,
    token_hint_for_extension_token,
    verify_extension_token,
)
from app.core.session import create_session_token
from app.core.store import get_user_store
from app.core.user_context import UserIdentity

USER_A = UserIdentity(sub="google-oauth2|user-a", email="a@example.com", name="User A")
USER_B = UserIdentity(sub="google-oauth2|user-b", email="b@example.com", name="User B")

EXT_ORIGIN = "chrome-extension://abcdefghijklmnopqrstuvwxyz123456"


@pytest.fixture
def cloud(monkeypatch):
    """Cloud mode on (file store backend — DATABASE_URL stays None)."""
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    yield


def _jwt_headers(user: UserIdentity) -> dict:
    return {"Authorization": f"Bearer {create_session_token(user)}"}


def _ext_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _issue(client, user: UserIdentity, name=None):
    body = {} if name is None else {"name": name}
    res = client.post("/api/extension/tokens", headers=_jwt_headers(user), json=body)
    assert res.status_code == 201, res.text
    return res.json()


def _read_page_body():
    return {
        "url": "https://docs.python.org/3/library/asyncio.html",
        "title": "asyncio docs",
        "page_text": "asyncio is a library to write concurrent code using the async/await syntax.",
        "question": "What is asyncio?",
        "mode": "summary",
    }


def _mocked_gemini():
    mock_response = MagicMock()
    mock_response.text = "This page discusses Python asynchronous programming concepts."
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_response
    return patch("app.services.agent_service.agent_service._get_client", return_value=mock_client)


# --- Token minting / hashing (unit) ---

def test_generate_extension_token_shape():
    t1 = generate_extension_token()
    t2 = generate_extension_token()
    assert t1.startswith(EXTENSION_TOKEN_PREFIX)
    assert t1 != t2
    assert len(t1) > len(EXTENSION_TOKEN_PREFIX) + 20


def test_token_hint_is_last_four_chars():
    # A literal fake value (not a real token) pins the hint rule.
    assert token_hint_for_extension_token("exttok_abcdefgh") == "efgh"


def test_hash_is_hmac_hex_not_plaintext():
    token = generate_extension_token()
    digest = hash_extension_token(token)
    assert len(digest) == 64
    assert all(c in "0123456789abcdef" for c in digest)
    assert digest != token
    assert extension_token_matches(token, digest) is True
    assert extension_token_matches(generate_extension_token(), digest) is False
    assert extension_token_matches(token, "0" * 64) is False


def test_hash_requires_long_session_secret(monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "too-short")
    with pytest.raises(RuntimeError):
        hash_extension_token(generate_extension_token())
    with pytest.raises(RuntimeError):
        issue_extension_token(USER_A)
    # Verification fails closed (None), never raises, when unconfigured.
    assert verify_extension_token(generate_extension_token()) is None


def test_verify_rejects_wrong_prefix_and_garbage():
    assert verify_extension_token("devsec_something") is None
    assert verify_extension_token("Bearer abc") is None
    assert verify_extension_token("") is None
    assert verify_extension_token(None) is None
    assert verify_extension_token(EXTENSION_TOKEN_PREFIX + "garbage-value") is None


# --- Issue / list / revoke (core + API) ---

def test_issue_returns_token_once_and_list_never_contains_it(client, cloud):
    issued = _issue(client, USER_A)
    assert set(issued.keys()) == {"id", "name", "token", "created_at"}
    assert issued["name"] == "Chrome extension"
    assert issued["token"].startswith(EXTENSION_TOKEN_PREFIX)

    listed = client.get("/api/extension/tokens", headers=_jwt_headers(USER_A))
    assert listed.status_code == 200, listed.text
    tokens = listed.json()["tokens"]
    assert len(tokens) == 1
    assert set(tokens[0].keys()) == {"id", "name", "hint", "created_at", "last_used_at"}
    assert tokens[0]["id"] == issued["id"]
    assert tokens[0]["last_used_at"] is None
    assert len(tokens[0]["hint"]) == 4

    # The stored record holds only the hash — the issued value is absent
    # from storage (generated in-test; never printed).
    stored = get_user_store().get_setting(USER_A, "extension_tokens")
    assert isinstance(stored, list) and len(stored) == 1
    assert stored[0]["token_hash"] == hash_extension_token(issued["token"])
    assert "token" not in stored[0]


def test_issue_custom_name_and_default_name(client, cloud):
    named = _issue(client, USER_A, name="Work laptop")
    assert named["name"] == "Work laptop"
    defaulted = _issue(client, USER_A, name="   ")
    assert defaulted["name"] == "Chrome extension"


def test_issue_name_too_long_rejected(client, cloud):
    res = client.post("/api/extension/tokens", headers=_jwt_headers(USER_A),
                      json={"name": "x" * 51})
    assert res.status_code == 422
    with pytest.raises(ValueError):
        issue_extension_token(USER_A, name="x" * 51)


def test_cap_enforced_at_five(client, cloud):
    for _ in range(MAX_EXTENSION_TOKENS_PER_USER):
        _issue(client, USER_A)
    assert len(list_extension_tokens(USER_A)) == MAX_EXTENSION_TOKENS_PER_USER
    res = client.post("/api/extension/tokens", headers=_jwt_headers(USER_A), json={})
    assert res.status_code == 400
    assert "5" in res.json()["detail"]
    assert len(list_extension_tokens(USER_A)) == MAX_EXTENSION_TOKENS_PER_USER


def test_revoke_happy_path_and_404(client, cloud):
    issued = _issue(client, USER_A)
    res = client.delete(f"/api/extension/tokens/{issued['id']}",
                        headers=_jwt_headers(USER_A))
    assert res.status_code == 200
    assert res.json() == {"deleted": True}
    assert client.get("/api/extension/tokens",
                      headers=_jwt_headers(USER_A)).json() == {"tokens": []}
    res2 = client.delete(f"/api/extension/tokens/{issued['id']}",
                         headers=_jwt_headers(USER_A))
    assert res2.status_code == 404
    assert revoke_extension_token(USER_A, "no-such-id") is False


def test_verify_resolves_owner_and_stamps_last_used(client, cloud):
    issued = _issue(client, USER_A)
    assert list_extension_tokens(USER_A)[0]["last_used_at"] is None
    identity = verify_extension_token(issued["token"])
    assert identity is not None
    assert identity.namespace == USER_A.namespace
    assert list_extension_tokens(USER_A)[0]["last_used_at"] is not None


# --- Token management is JWT-only ---

def test_token_management_requires_jwt(client, cloud):
    issued = _issue(client, USER_A)
    ext = _ext_headers(issued["token"])
    assert client.post("/api/extension/tokens", headers=ext, json={}).status_code == 401
    assert client.get("/api/extension/tokens", headers=ext).status_code == 401
    assert client.delete(f"/api/extension/tokens/{issued['id']}",
                         headers=ext).status_code == 401
    assert client.post("/api/extension/tokens", json={}).status_code == 401
    assert client.get("/api/extension/tokens").status_code == 401
    # The token still exists afterwards: management rejections changed nothing.
    assert len(list_extension_tokens(USER_A)) == 1


# --- Extension endpoints in CLOUD_MODE ---

def test_extension_endpoints_401_without_auth(client, cloud):
    assert client.get("/api/browser/approved-domains").status_code == 401
    assert client.post("/api/browser/approve-domain",
                       json={"domain": "example.com"}).status_code == 401
    assert client.post("/api/browser/plan-action", json={
        "action_type": "navigate", "url": "https://example.com/",
        "approved_domain": "example.com"}).status_code == 401
    assert client.post("/api/extension/read-page",
                       json=_read_page_body()).status_code == 401
    assert client.post("/api/confirm", json={
        "confirmation_id": "conf_nope", "approve": False}).status_code == 401


def test_extension_endpoints_401_with_garbage_and_device_secret(client, cloud):
    bad_headers = [
        _ext_headers(EXTENSION_TOKEN_PREFIX + "garbage-value"),
        {"Authorization": "Bearer nonsense-opaque-token"},
        {"Authorization": f"Bearer {generate_device_secret()}"},
        {"Authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.bad-signature"},
    ]
    for headers in bad_headers:
        res = client.get("/api/browser/approved-domains", headers=headers)
        assert res.status_code == 401, headers


def test_extension_endpoints_200_with_valid_extension_token(client, cloud):
    issued = _issue(client, USER_A)
    ext = _ext_headers(issued["token"])

    # Built-in defaults (e.g. wikipedia.org) are present for every user;
    # per-user approvals are what differ.
    res = client.get("/api/browser/approved-domains", headers=ext)
    assert res.status_code == 200, res.text
    assert "wikipedia.org" in res.json()["approved_domains"]
    assert "example.com" not in res.json()["approved_domains"]

    res = client.post("/api/browser/approve-domain", headers=ext,
                      json={"domain": "example.com"})
    assert res.status_code == 200, res.text
    assert "example.com" in res.json()["approved_domains"]

    res = client.post("/api/browser/plan-action", headers=ext, json={
        "action_type": "navigate",
        "url": "https://example.com/page",
        "approved_domain": "example.com"})
    assert res.status_code == 200, res.text
    assert res.json()["requires_confirmation"] is True
    confirmation_id = res.json()["confirmation_id"]

    # Deny via the extension token: no tool executes on the deny path.
    res = client.post("/api/confirm", headers=ext, json={
        "confirmation_id": confirmation_id, "approve": False})
    assert res.status_code == 200, res.text
    assert res.json()["success"] is True

    # Unknown confirmation id still 404 (auth passed, lookup failed).
    res = client.post("/api/confirm", headers=ext, json={
        "confirmation_id": "conf_does_not_exist", "approve": False})
    assert res.status_code == 404


def test_extension_token_via_x_session_token_header(client, cloud):
    issued = _issue(client, USER_A)
    res = client.get("/api/browser/approved-domains",
                     headers={"X-Session-Token": issued["token"]})
    assert res.status_code == 200, res.text


def test_read_page_with_extension_token_and_mocked_gemini(client, cloud):
    issued = _issue(client, USER_A)
    with _mocked_gemini():
        res = client.post("/api/extension/read-page", headers=_ext_headers(issued["token"]),
                          json=_read_page_body())
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["success"] is True
    assert "Python asynchronous programming" in data["reply"]


def test_valid_jwt_still_works_on_extension_endpoints(client, cloud):
    jwt = _jwt_headers(USER_A)
    res = client.get("/api/browser/approved-domains", headers=jwt)
    assert res.status_code == 200, res.text
    res = client.post("/api/browser/approve-domain", headers=jwt,
                      json={"domain": "example.com"})
    assert res.status_code == 200, res.text
    with _mocked_gemini():
        res = client.post("/api/extension/read-page", headers=jwt,
                          json=_read_page_body())
    assert res.status_code == 200, res.text
    assert res.json()["success"] is True


def test_revoke_invalidates_token_immediately(client, cloud):
    issued = _issue(client, USER_A)
    ext = _ext_headers(issued["token"])
    assert client.get("/api/browser/approved-domains", headers=ext).status_code == 200
    res = client.delete(f"/api/extension/tokens/{issued['id']}",
                        headers=_jwt_headers(USER_A))
    assert res.status_code == 200
    assert client.get("/api/browser/approved-domains", headers=ext).status_code == 401
    with _mocked_gemini():
        res = client.post("/api/extension/read-page", headers=ext,
                          json=_read_page_body())
    assert res.status_code == 401


def test_companion_can_confirm_extension_planned_action(client, cloud):
    """An action staged by the extension (unscoped owner) can be denied
    by the signed-in Companion user holding its confirmation_id."""
    issued = _issue(client, USER_A)
    ext = _ext_headers(issued["token"])
    client.post("/api/browser/approve-domain", headers=ext,
                json={"domain": "example.com"})
    planned = client.post("/api/browser/plan-action", headers=ext, json={
        "action_type": "navigate",
        "url": "https://example.com/page",
        "approved_domain": "example.com"})
    assert planned.status_code == 200, planned.text
    res = client.post("/api/confirm", headers=_jwt_headers(USER_A), json={
        "confirmation_id": planned.json()["confirmation_id"], "approve": False})
    assert res.status_code == 200, res.text
    assert res.json()["success"] is True


# --- Piece 21: Companion listing of extension-staged pending actions -----

def _stage_extension_navigation(client, ext_headers):
    """Approve a domain and stage a navigate action as the extension user."""
    res = client.post("/api/browser/approve-domain", headers=ext_headers,
                      json={"domain": "example.com"})
    assert res.status_code == 200, res.text
    planned = client.post("/api/browser/plan-action", headers=ext_headers, json={
        "action_type": "navigate",
        "url": "https://example.com/page",
        "approved_domain": "example.com"})
    assert planned.status_code == 200, planned.text
    assert planned.json()["requires_confirmation"] is True
    return planned.json()["confirmation_id"]


def test_companion_lists_extension_staged_pending_action(client, cloud):
    """Piece 21: an extension-staged action appears in the Companion's
    pending list for the same user, labelled "extension" — and nowhere
    else."""
    issued_a = _issue(client, USER_A)
    ext_a = _ext_headers(issued_a["token"])
    conf_id = _stage_extension_navigation(client, ext_a)

    # Same user, Google-signed-in Companion: sees it, labelled extension.
    res = client.get("/api/confirm/pending", headers=_jwt_headers(USER_A))
    assert res.status_code == 200, res.text
    items = res.json()
    assert [i["confirmation_id"] for i in items] == [conf_id]
    assert items[0]["source"] == "extension"
    assert items[0]["tool_name"] == "browser_navigate"

    # Same user, extension token: sees it too.
    res = client.get("/api/confirm/pending", headers=ext_a)
    assert res.status_code == 200, res.text
    assert [i["confirmation_id"] for i in res.json()] == [conf_id]

    # Another Google user: never sees it.
    res = client.get("/api/confirm/pending", headers=_jwt_headers(USER_B))
    assert res.status_code == 200, res.text
    assert res.json() == []

    # Another user's extension token: never sees it.
    issued_b = _issue(client, USER_B)
    res = client.get("/api/confirm/pending",
                     headers=_ext_headers(issued_b["token"]))
    assert res.status_code == 200, res.text
    assert res.json() == []

    # No auth at all: still 401.
    assert client.get("/api/confirm/pending").status_code == 401

    # Clean up: deny the staged action so later tests start with an
    # empty pending list (the manager is a process-global singleton).
    res = client.post("/api/confirm", headers=_jwt_headers(USER_A), json={
        "confirmation_id": conf_id, "approve": False})
    assert res.status_code == 200, res.text


def test_companion_can_approve_extension_staged_action(client, cloud):
    """Piece 21: the Companion Approve flow works for an extension-staged
    action (the navigate is staged for the extension on execution), and
    the action is consumed afterwards."""
    issued = _issue(client, USER_A)
    ext = _ext_headers(issued["token"])
    conf_id = _stage_extension_navigation(client, ext)

    res = client.post("/api/confirm", headers=_jwt_headers(USER_A), json={
        "confirmation_id": conf_id, "approve": True})
    assert res.status_code == 200, res.text
    assert res.json()["success"] is True
    assert res.json()["tool_result"]["output"]["status"] == "pending_extension"

    # Consumed: no longer listed for anyone.
    res = client.get("/api/confirm/pending", headers=_jwt_headers(USER_A))
    assert res.status_code == 200, res.text
    assert res.json() == []


def test_extension_token_does_not_authenticate_non_extension_endpoints(client, cloud):
    issued = _issue(client, USER_A)
    ext = _ext_headers(issued["token"])
    assert client.post("/api/chat", headers=ext,
                       json={"message": "hello"}).status_code == 401
    assert client.get("/api/reminders", headers=ext).status_code == 401
    # Piece 21: /api/confirm/pending IS extension-authenticated by design
    # (an extension holder lists their own namespace's pending actions),
    # so it is not asserted 401 here — see
    # test_companion_lists_extension_staged_pending_action.
    assert client.post("/api/reminders", headers=ext, json={
        "title": "x", "due_time": "tomorrow at 10:00"}).status_code == 401


# --- Wrong-user isolation ---

def test_wrong_user_isolation(client, cloud):
    issued_a = _issue(client, USER_A)
    ext_a = _ext_headers(issued_a["token"])
    # A's token approves a domain for A only (not a built-in default).
    res = client.post("/api/browser/approve-domain", headers=ext_a,
                      json={"domain": "example.com"})
    assert res.status_code == 200, res.text

    # B's JWT sees none of A's per-user domains (defaults aside).
    res_b = client.get("/api/browser/approved-domains", headers=_jwt_headers(USER_B))
    assert res_b.status_code == 200
    assert "example.com" not in res_b.json()["approved_domains"]

    # B's own extension token also sees none of A's domains.
    issued_b = _issue(client, USER_B)
    res_b2 = client.get("/api/browser/approved-domains",
                        headers=_ext_headers(issued_b["token"]))
    assert res_b2.status_code == 200
    assert "example.com" not in res_b2.json()["approved_domains"]

    # Token lists are per-user too.
    list_a = client.get("/api/extension/tokens", headers=_jwt_headers(USER_A)).json()
    list_b = client.get("/api/extension/tokens", headers=_jwt_headers(USER_B)).json()
    assert [t["id"] for t in list_a["tokens"]] == [issued_a["id"]]
    assert [t["id"] for t in list_b["tokens"]] == [issued_b["id"]]

    # B cannot revoke A's token: B's delete of A's id is 404, A's token lives.
    res = client.delete(f"/api/extension/tokens/{issued_a['id']}",
                        headers=_jwt_headers(USER_B))
    assert res.status_code == 404
    assert client.get("/api/browser/approved-domains", headers=ext_a).status_code == 200


# --- CORS from a chrome-extension:// origin ---

def test_cors_chrome_extension_origin_allowed(client, cloud):
    issued = _issue(client, USER_A)
    # Preflight from the extension origin is allowed.
    res = client.options(
        "/api/browser/approved-domains",
        headers={
            "Origin": EXT_ORIGIN,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert res.status_code == 200, res.text
    assert res.headers.get("access-control-allow-origin") == EXT_ORIGIN

    # An actual extension call from that origin is allowed too.
    res = client.get("/api/browser/approved-domains",
                     headers={**_ext_headers(issued["token"]), "Origin": EXT_ORIGIN})
    assert res.status_code == 200, res.text
    assert res.headers.get("access-control-allow-origin") == EXT_ORIGIN

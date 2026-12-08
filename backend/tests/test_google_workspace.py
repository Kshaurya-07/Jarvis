"""Piece 4: Google Workspace tools + connectors catalogue.

Security properties pinned here:
* Every Workspace tool checks connection first, then its own read-only
  scope; a connected account that only granted the older Gmail/Calendar
  scopes gets a clear "reconnect to enable X" error, never a success.
* The catalogue reflects JARVIS's state, not the reference assistant's:
  only the Google suite can be connected; everything else is honestly
  "coming_soon" with no invented description or capability.
* Per-user isolation: another user's tokens never change this user's
  catalogue status.
"""
from unittest.mock import MagicMock, patch

import pytest

from app.core.config import settings
from app.core.google_auth import google_auth_manager, has_scopes
from app.core.google_tokens import save_google_tokens
from app.core.session import create_session_token
from app.core.user_context import UserIdentity
from app.tools.google_workspace_tools import (
    list_drive_files,
    list_google_contacts,
    list_google_forms,
    list_google_tasks,
    read_google_doc,
    read_google_sheet,
    read_google_slides,
)

USER_A = UserIdentity(sub="google-oauth2|user-a", email="a@example.com", name="User A")
USER_B = UserIdentity(sub="google-oauth2|user-b", email="b@example.com", name="User B")

SCOPE = "https://www.googleapis.com/auth/"
OLD_SCOPES = [SCOPE + "gmail.readonly", SCOPE + "calendar.readonly"]


def _payload(scopes, email="a@gmail.com"):
    return {
        "access_token": "ya29.access-token-for-user-a",
        "refresh_token": "1//refresh-token-for-user-a",
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": "test-client-id.apps.googleusercontent.com",
        "client_secret": "test-client-secret",
        "scopes": scopes,
        "account_email": email,
        "connected_at": "2026-12-09T00:00:00Z",
        "expires_in": 3600,
    }


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "test-client-secret")
    yield


def _auth_headers(user: UserIdentity) -> dict:
    return {"Authorization": f"Bearer {create_session_token(user)}"}


def _mock_service():
    """A MagicMock Google API service: chain .x().y().execute() freely."""
    return MagicMock()


def _mock_build(monkeypatch, service):
    monkeypatch.setattr("app.tools.google_workspace_tools.build", lambda *a, **k: service)


# --- has_scopes ---

def test_has_scopes_real_payloads(cloud):
    save_google_tokens(USER_A, _payload(OLD_SCOPES))
    assert has_scopes(USER_A, [SCOPE + "gmail.readonly"]) is True
    assert has_scopes(USER_A, [SCOPE + "calendar.readonly"]) is True
    assert has_scopes(USER_A, [SCOPE + "drive.readonly"]) is False
    assert has_scopes(USER_A, [SCOPE + "gmail.readonly", SCOPE + "drive.readonly"]) is False
    assert has_scopes(USER_B, [SCOPE + "gmail.readonly"]) is False
    assert has_scopes(USER_A, []) is True  # no scopes required: connected is enough


def test_has_scopes_full_scopes(cloud):
    save_google_tokens(USER_A, _payload(settings.GOOGLE_OAUTH_SCOPES))
    for scope in settings.GOOGLE_OAUTH_SCOPES:
        assert has_scopes(USER_A, [scope]) is True


# --- Drive ---

def test_list_drive_files_success(monkeypatch):
    service = _mock_service()
    service.files.return_value.list.return_value.execute.return_value = {
        "files": [
            {"id": "f1", "name": "Notes", "mimeType": "application/vnd.google-apps.document",
             "modifiedTime": "2026-12-09T00:00:00Z"},
            {"id": "f2", "name": "photo.png", "mimeType": "image/png",
             "modifiedTime": "2026-12-08T00:00:00Z", "size": "12345"},
        ]
    }
    _mock_build(monkeypatch, service)
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch.object(google_auth_manager, "get_credentials", return_value=MagicMock()):
            with patch("app.tools.google_workspace_tools.has_scopes", return_value=True):
                res = list_drive_files(max_results=10, user=USER_A)
    assert res.success is True
    assert res.output["count"] == 2
    assert res.output["files"][0]["name"] == "Notes"
    assert res.output["files"][0]["size_bytes"] is None  # Google-native file: no size
    assert res.output["files"][1]["size_bytes"] == 12345
    assert res.output["read_only"] is True


def test_list_drive_files_not_connected(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=False):
        res = list_drive_files(user=USER_A)
    assert res.success is False
    assert "not connected" in res.error.lower()


def test_list_drive_files_missing_scope(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch("app.tools.google_workspace_tools.has_scopes", return_value=False):
            res = list_drive_files(user=USER_A)
    assert res.success is False
    assert "reconnect" in res.error.lower()
    assert "Drive" in res.error


# --- Docs ---

def _doc_payload(text="Hello world"):
    return {
        "title": "My Doc",
        "body": {"content": [
            {"paragraph": {"elements": [{"textRun": {"content": text}}]}},
            {"table": {}},  # non-paragraph element: ignored
        ]},
    }


def test_read_google_doc_success(monkeypatch):
    service = _mock_service()
    service.documents.return_value.get.return_value.execute.return_value = _doc_payload()
    _mock_build(monkeypatch, service)
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch.object(google_auth_manager, "get_credentials", return_value=MagicMock()):
            with patch("app.tools.google_workspace_tools.has_scopes", return_value=True):
                res = read_google_doc("doc123", user=USER_A)
    assert res.success is True
    assert res.output["title"] == "My Doc"
    assert res.output["text"] == "Hello world"
    assert res.output["doc_id"] == "doc123"


def test_read_google_doc_not_connected(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=False):
        res = read_google_doc("doc123", user=USER_A)
    assert res.success is False
    assert "not connected" in res.error.lower()


def test_read_google_doc_missing_scope(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch("app.tools.google_workspace_tools.has_scopes", return_value=False):
            res = read_google_doc("doc123", user=USER_A)
    assert res.success is False
    assert "reconnect" in res.error.lower()
    assert "Docs" in res.error


# --- Sheets ---

def test_read_google_sheet_success(monkeypatch):
    service = _mock_service()
    service.spreadsheets.return_value.get.return_value.execute.return_value = {
        "properties": {"title": "Budget"}}
    service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
        "values": [["Item", "Cost"], ["Rent", "5000"]]}
    _mock_build(monkeypatch, service)
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch.object(google_auth_manager, "get_credentials", return_value=MagicMock()):
            with patch("app.tools.google_workspace_tools.has_scopes", return_value=True):
                res = read_google_sheet("sheet1", range_="A1:B2", user=USER_A)
    assert res.success is True
    assert res.output["title"] == "Budget"
    assert res.output["values"] == [["Item", "Cost"], ["Rent", "5000"]]
    assert res.output["range"] == "A1:B2"


def test_read_google_sheet_not_connected(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=False):
        res = read_google_sheet("sheet1", user=USER_A)
    assert res.success is False
    assert "not connected" in res.error.lower()


def test_read_google_sheet_missing_scope(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch("app.tools.google_workspace_tools.has_scopes", return_value=False):
            res = read_google_sheet("sheet1", user=USER_A)
    assert res.success is False
    assert "reconnect" in res.error.lower()
    assert "Sheets" in res.error


# --- Slides ---

def test_read_google_slides_success(monkeypatch):
    service = _mock_service()
    service.presentations.return_value.get.return_value.execute.return_value = {
        "title": "Deck",
        "slides": [{"pageElements": [{"shape": {"text": {"textElements": [
            {"textRun": {"content": "Title slide"}},
            {"textRun": {"content": "\nBody"}},
        ]}}}]}],
    }
    _mock_build(monkeypatch, service)
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch.object(google_auth_manager, "get_credentials", return_value=MagicMock()):
            with patch("app.tools.google_workspace_tools.has_scopes", return_value=True):
                res = read_google_slides("pres1", user=USER_A)
    assert res.success is True
    assert res.output["title"] == "Deck"
    assert res.output["text"] == "Title slide\nBody"


def test_read_google_slides_not_connected(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=False):
        res = read_google_slides("pres1", user=USER_A)
    assert res.success is False
    assert "not connected" in res.error.lower()


def test_read_google_slides_missing_scope(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch("app.tools.google_workspace_tools.has_scopes", return_value=False):
            res = read_google_slides("pres1", user=USER_A)
    assert res.success is False
    assert "reconnect" in res.error.lower()
    assert "Slides" in res.error


# --- Contacts ---

def test_list_google_contacts_success(monkeypatch):
    service = _mock_service()
    service.people.return_value.connections.return_value.list.return_value.execute.return_value = {
        "connections": [
            {"names": [{"displayName": "Asha"}], "emailAddresses": [{"value": "asha@example.com"}]},
            {"names": [], "emailAddresses": []},
        ]
    }
    _mock_build(monkeypatch, service)
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch.object(google_auth_manager, "get_credentials", return_value=MagicMock()):
            with patch("app.tools.google_workspace_tools.has_scopes", return_value=True):
                res = list_google_contacts(user=USER_A)
    assert res.success is True
    assert res.output["count"] == 2
    assert res.output["contacts"][0] == {"name": "Asha", "email": "asha@example.com"}
    assert res.output["contacts"][1] == {"name": None, "email": None}


def test_list_google_contacts_not_connected(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=False):
        res = list_google_contacts(user=USER_A)
    assert res.success is False
    assert "not connected" in res.error.lower()


def test_list_google_contacts_missing_scope(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch("app.tools.google_workspace_tools.has_scopes", return_value=False):
            res = list_google_contacts(user=USER_A)
    assert res.success is False
    assert "reconnect" in res.error.lower()
    assert "Contacts" in res.error


# --- Tasks ---

def test_list_google_tasks_success(monkeypatch):
    service = _mock_service()
    service.tasklists.return_value.list.return_value.execute.return_value = {
        "items": [{"id": "TL1", "title": "My Tasks"}]}
    service.tasks.return_value.list.return_value.execute.return_value = {
        "items": [{"title": "Buy milk", "due": "2026-12-10T00:00:00.000Z", "status": "needsAction"}]}
    _mock_build(monkeypatch, service)
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch.object(google_auth_manager, "get_credentials", return_value=MagicMock()):
            with patch("app.tools.google_workspace_tools.has_scopes", return_value=True):
                res = list_google_tasks(user=USER_A)
    assert res.success is True
    assert res.output["tasks"] == [{
        "title": "Buy milk", "due": "2026-12-10T00:00:00.000Z",
        "status": "needsAction", "list": "My Tasks"}]


def test_list_google_tasks_not_connected(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=False):
        res = list_google_tasks(user=USER_A)
    assert res.success is False
    assert "not connected" in res.error.lower()


def test_list_google_tasks_missing_scope(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch("app.tools.google_workspace_tools.has_scopes", return_value=False):
            res = list_google_tasks(user=USER_A)
    assert res.success is False
    assert "reconnect" in res.error.lower()
    assert "Tasks" in res.error


# --- Forms ---

def test_list_google_forms_success(monkeypatch):
    service = _mock_service()
    service.files.return_value.list.return_value.execute.return_value = {
        "files": [{"id": "fm1", "name": "Feedback", "modifiedTime": "2026-12-09T00:00:00Z"}]}
    _mock_build(monkeypatch, service)
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch.object(google_auth_manager, "get_credentials", return_value=MagicMock()):
            with patch("app.tools.google_workspace_tools.has_scopes", return_value=True):
                res = list_google_forms(user=USER_A)
    assert res.success is True
    assert res.output["forms"] == [
        {"id": "fm1", "name": "Feedback", "modified_time": "2026-12-09T00:00:00Z"}]
    # The Drive query must restrict to Form files only.
    _, kwargs = service.files.return_value.list.call_args
    assert "application/vnd.google-apps.form" in kwargs["q"]


def test_list_google_forms_not_connected(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=False):
        res = list_google_forms(user=USER_A)
    assert res.success is False
    assert "not connected" in res.error.lower()


def test_list_google_forms_missing_scope(monkeypatch):
    with patch.object(google_auth_manager, "is_connected", return_value=True):
        with patch("app.tools.google_workspace_tools.has_scopes", return_value=False):
            res = list_google_forms(user=USER_A)
    assert res.success is False
    assert "reconnect" in res.error.lower()
    assert "Forms" in res.error


# --- Catalogue endpoint ---

def test_catalog_requires_sign_in(client, cloud):
    assert client.get("/api/connectors/catalog").status_code == 401


def test_catalog_not_connected(client, cloud):
    res = client.get("/api/connectors/catalog", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    data = res.json()
    assert data["counts"]["total"] == 287
    assert data["counts"]["connected"] == 0
    assert data["counts"]["available"] == 10  # 9 Google + machines
    assert data["counts"]["coming_soon"] == 277
    by_id = {c["id"]: c for c in data["connectors"]}
    assert by_id["gmail"]["status"] == "available"
    assert by_id["gmail"]["connect_url"] == "/api/auth/google/url"
    assert by_id["gmail"]["account_email"] is None
    assert by_id["machines"]["provider"] == "device"
    assert by_id["machines"]["status"] == "available"
    assert by_id["machines"]["connect_url"] is None
    assert by_id["spotify"]["status"] == "coming_soon"
    assert by_id["spotify"]["description"] == "Music streaming."
    assert by_id["spotify"]["connect_url"] is None
    # Obscure apps carry no invented description.
    assert by_id["arketa"]["description"] == ""
    # No duplicate ids, categories come from the data.
    assert len(by_id) == 287
    cats = {c["category"] for c in data["connectors"]}
    assert "Google" in cats and "Devices" in cats and "Other" in cats


def test_catalog_old_scopes_reconnect_needed(client, cloud):
    save_google_tokens(USER_A, _payload(OLD_SCOPES))
    res = client.get("/api/connectors/catalog", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    data = res.json()
    by_id = {c["id"]: c for c in data["connectors"]}
    assert data["counts"] == {"total": 287, "connected": 2, "available": 8, "coming_soon": 277}
    assert by_id["gmail"]["status"] == "connected"
    assert by_id["gmail"]["account_email"] == "a@gmail.com"
    assert by_id["google-calendar"]["status"] == "connected"
    drive = by_id["google-drive"]
    assert drive["status"] == "available"
    assert drive["missing_scopes"] == [SCOPE + "drive.readonly"]
    assert drive["account_email"] == "a@gmail.com"
    assert by_id["google-docs"]["missing_scopes"] == [SCOPE + "documents.readonly"]


def test_catalog_full_scopes_all_google_connected(client, cloud):
    save_google_tokens(USER_A, _payload(settings.GOOGLE_OAUTH_SCOPES))
    res = client.get("/api/connectors/catalog", headers=_auth_headers(USER_A))
    data = res.json()
    assert data["counts"] == {"total": 287, "connected": 9, "available": 1, "coming_soon": 277}
    by_id = {c["id"]: c for c in data["connectors"]}
    for gid in ("gmail", "google-calendar", "google-drive", "google-docs",
                "google-sheets", "google-slides", "google-contacts",
                "google-tasks", "google-forms"):
        assert by_id[gid]["status"] == "connected", gid
        assert by_id[gid]["missing_scopes"] == []
    # Other users are unaffected by user A's tokens.
    res_b = client.get("/api/connectors/catalog", headers=_auth_headers(USER_B))
    assert res_b.json()["counts"]["connected"] == 0


# --- Workspace endpoints (HTTP shape) ---

def test_workspace_routes_400_when_not_connected(client, cloud):
    h = _auth_headers(USER_A)
    for url in ("/api/drive/files", "/api/docs/d1", "/api/sheets/s1",
                "/api/slides/p1", "/api/contacts", "/api/tasks", "/api/forms"):
        res = client.get(url, headers=h)
        assert res.status_code == 400, url
        assert "not connected" in res.json()["detail"].lower(), url


def test_workspace_routes_400_when_scope_missing(client, cloud):
    save_google_tokens(USER_A, _payload(OLD_SCOPES))
    res = client.get("/api/drive/files", headers=_auth_headers(USER_A))
    assert res.status_code == 400
    assert "reconnect" in res.json()["detail"].lower()
    assert "Drive" in res.json()["detail"]


def test_drive_files_route_success(client, cloud, monkeypatch):
    save_google_tokens(USER_A, _payload(settings.GOOGLE_OAUTH_SCOPES))
    service = _mock_service()
    service.files.return_value.list.return_value.execute.return_value = {
        "files": [{"id": "f1", "name": "Notes", "mimeType": "text/plain",
                   "modifiedTime": "2026-12-09T00:00:00Z", "size": "10"}]}
    _mock_build(monkeypatch, service)
    res = client.get("/api/drive/files?max_results=5", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json() == {"count": 1, "files": [{"id": "f1", "name": "Notes",
        "mime_type": "text/plain", "modified_time": "2026-12-09T00:00:00Z",
        "size_bytes": 10}], "read_only": True}


def test_docs_route_success(client, cloud, monkeypatch):
    save_google_tokens(USER_A, _payload(settings.GOOGLE_OAUTH_SCOPES))
    service = _mock_service()
    service.documents.return_value.get.return_value.execute.return_value = _doc_payload("Hi")
    _mock_build(monkeypatch, service)
    res = client.get("/api/docs/doc9", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json() == {"doc_id": "doc9", "title": "My Doc", "text": "Hi",
                          "read_only": True}


def test_contacts_route_success(client, cloud, monkeypatch):
    save_google_tokens(USER_A, _payload(settings.GOOGLE_OAUTH_SCOPES))
    service = _mock_service()
    service.people.return_value.connections.return_value.list.return_value.execute.return_value = {
        "connections": [{"names": [{"displayName": "Asha"}],
                         "emailAddresses": [{"value": "asha@example.com"}]}]}
    _mock_build(monkeypatch, service)
    res = client.get("/api/contacts", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json()["contacts"] == [{"name": "Asha", "email": "asha@example.com"}]

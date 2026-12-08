"""Google Workspace tools (Piece 4): read-only Drive / Docs / Sheets /
Slides / Contacts / Tasks / Forms, mirroring gmail_tools.py exactly.

* Per-user Google tokens (the caller's own account), never shared.
* Every tool first checks connection, then the specific read-only scope
  it needs. A connected account that granted only the older scopes
  (gmail/calendar) gets a clear "reconnect to enable X" error — it is
  never told the feature works.
* Strictly read-only: list/get only, no writes, no deletes. Tokens are
  never logged.
"""
from typing import Any, Dict, List, Optional

from googleapiclient.discovery import build

from app.core.connectors_catalog import (
    SCOPE_CONTACTS,
    SCOPE_DOCS,
    SCOPE_DRIVE,
    SCOPE_FORMS_BODY,
    SCOPE_SHEETS,
    SCOPE_SLIDES,
    SCOPE_TASKS,
)
from app.core.google_auth import (
    google_auth_manager,
    has_scopes,
    GoogleAuthRequiredError,
    GoogleTokenRevokedError,
)
from app.core.logger import app_logger
from app.core.user_context import UserIdentity, resolve_user
from app.tools.base import ToolResult

MAX_WORKSPACE_RESULTS = 10
MAX_TEXT_CHARS = 8000
MAX_SHEET_ROWS = 50

_NOT_CONNECTED = (
    "Google account is not connected. Please connect your Google account "
    "via /api/auth/google/url to enable Google Workspace tools."
)


def _scope_error(label: str) -> str:
    return (
        f"Your Google account is connected, but {label} access was not "
        "granted yet. Please reconnect your Google account via "
        "/api/auth/google/url to enable it."
    )


def _check_access(user, scope: str, label: str) -> Optional[ToolResult]:
    """Return a failure ToolResult when the caller cannot use this tool,
    else None (access OK). Mirrors the gmail_tools connection check."""
    u = resolve_user(user)
    if not google_auth_manager.is_connected(user=u):
        return ToolResult(success=False, error=_NOT_CONNECTED)
    if not has_scopes(u, [scope]):
        return ToolResult(success=False, error=_scope_error(label))
    return None


def _get_service(user, service_name: str, version: str):
    creds = google_auth_manager.get_credentials(user=user)
    return build(service_name, version, credentials=creds, cache_discovery=False)


def list_drive_files(max_results: int = 10, user: Optional[UserIdentity] = None) -> ToolResult:
    """Read-only: list the caller's recently modified Drive files."""
    u = resolve_user(user)
    blocked = _check_access(u, SCOPE_DRIVE, "Google Drive")
    if blocked is not None:
        return blocked
    max_results = max(1, min(int(max_results), MAX_WORKSPACE_RESULTS))
    try:
        service = _get_service(u, "drive", "v3")
        res = service.files().list(
            orderBy="modifiedTime desc",
            pageSize=max_results,
            fields="files(id,name,mimeType,modifiedTime,size)",
        ).execute()
        files = []
        for f in res.get("files", []):
            size = f.get("size")
            files.append({
                "id": f.get("id"),
                "name": f.get("name"),
                "mime_type": f.get("mimeType"),
                "modified_time": f.get("modifiedTime"),
                "size_bytes": int(size) if size is not None else None,
            })
        return ToolResult(success=True, output={
            "count": len(files), "files": files, "read_only": True,
        })
    except (GoogleAuthRequiredError, GoogleTokenRevokedError) as e:
        return ToolResult(success=False, error=str(e))
    except Exception as e:
        app_logger.warning("Drive API list_files error: %s", e)
        return ToolResult(success=False, error=f"Google Drive API error: {str(e)}")


def _extract_docs_text(document: Dict[str, Any]) -> str:
    """Plain text from a Docs API document body (paragraphs only)."""
    parts: List[str] = []
    for element in document.get("body", {}).get("content", []):
        paragraph = element.get("paragraph")
        if not paragraph:
            continue
        for el in paragraph.get("elements", []):
            text_run = el.get("textRun")
            if text_run and text_run.get("content"):
                parts.append(text_run["content"])
    return "".join(parts)


def read_google_doc(doc_id: str, user: Optional[UserIdentity] = None) -> ToolResult:
    """Read-only: read a Google Doc as plain text (capped at 8000 chars)."""
    u = resolve_user(user)
    blocked = _check_access(u, SCOPE_DOCS, "Google Docs")
    if blocked is not None:
        return blocked
    if not doc_id or not isinstance(doc_id, str):
        return ToolResult(success=False, error="A Google Doc id is required.")
    try:
        service = _get_service(u, "docs", "v1")
        doc = service.documents().get(documentId=doc_id.strip()).execute()
        text = _extract_docs_text(doc)[:MAX_TEXT_CHARS]
        return ToolResult(success=True, output={
            "doc_id": doc_id.strip(),
            "title": doc.get("title"),
            "text": text,
            "read_only": True,
        })
    except (GoogleAuthRequiredError, GoogleTokenRevokedError) as e:
        return ToolResult(success=False, error=str(e))
    except Exception as e:
        app_logger.warning("Docs API read error: %s", e)
        return ToolResult(success=False, error=f"Google Docs API error: {str(e)}")


def read_google_sheet(sheet_id: str, range_: Optional[str] = None,
                      user: Optional[UserIdentity] = None) -> ToolResult:
    """Read-only: read values from a Google Sheet (default A1:Z50, max 50 rows)."""
    u = resolve_user(user)
    blocked = _check_access(u, SCOPE_SHEETS, "Google Sheets")
    if blocked is not None:
        return blocked
    if not sheet_id or not isinstance(sheet_id, str):
        return ToolResult(success=False, error="A Google Sheet id is required.")
    cell_range = (range_ or "A1:Z50").strip() or "A1:Z50"
    try:
        service = _get_service(u, "sheets", "v4")
        meta = service.spreadsheets().get(
            spreadsheetId=sheet_id.strip(), fields="properties.title").execute()
        values = service.spreadsheets().values().get(
            spreadsheetId=sheet_id.strip(), range=cell_range).execute()
        rows = values.get("values", [])[:MAX_SHEET_ROWS]
        return ToolResult(success=True, output={
            "sheet_id": sheet_id.strip(),
            "title": (meta.get("properties") or {}).get("title"),
            "range": cell_range,
            "values": rows,
            "read_only": True,
        })
    except (GoogleAuthRequiredError, GoogleTokenRevokedError) as e:
        return ToolResult(success=False, error=str(e))
    except Exception as e:
        app_logger.warning("Sheets API read error: %s", e)
        return ToolResult(success=False, error=f"Google Sheets API error: {str(e)}")


def _extract_slides_text(presentation: Dict[str, Any]) -> str:
    """Plain text from every slide of a Slides API presentation."""
    parts: List[str] = []
    for slide in presentation.get("slides", []):
        for element in slide.get("pageElements", []):
            shape = element.get("shape")
            if not shape:
                continue
            for text_el in shape.get("text", {}).get("textElements", []):
                text_run = text_el.get("textRun")
                if text_run and text_run.get("content"):
                    parts.append(text_run["content"])
    return "".join(parts)


def read_google_slides(presentation_id: str, user: Optional[UserIdentity] = None) -> ToolResult:
    """Read-only: read a Google Slides deck as plain text (capped at 8000 chars)."""
    u = resolve_user(user)
    blocked = _check_access(u, SCOPE_SLIDES, "Google Slides")
    if blocked is not None:
        return blocked
    if not presentation_id or not isinstance(presentation_id, str):
        return ToolResult(success=False, error="A Google Slides presentation id is required.")
    try:
        service = _get_service(u, "slides", "v1")
        pres = service.presentations().get(presentationId=presentation_id.strip()).execute()
        text = _extract_slides_text(pres)[:MAX_TEXT_CHARS]
        return ToolResult(success=True, output={
            "presentation_id": presentation_id.strip(),
            "title": pres.get("title"),
            "text": text,
            "read_only": True,
        })
    except (GoogleAuthRequiredError, GoogleTokenRevokedError) as e:
        return ToolResult(success=False, error=str(e))
    except Exception as e:
        app_logger.warning("Slides API read error: %s", e)
        return ToolResult(success=False, error=f"Google Slides API error: {str(e)}")


def list_google_contacts(max_results: int = 10, user: Optional[UserIdentity] = None) -> ToolResult:
    """Read-only: list the caller's Google contacts (name + email)."""
    u = resolve_user(user)
    blocked = _check_access(u, SCOPE_CONTACTS, "Google Contacts")
    if blocked is not None:
        return blocked
    max_results = max(1, min(int(max_results), MAX_WORKSPACE_RESULTS))
    try:
        service = _get_service(u, "people", "v1")
        res = service.people().connections().list(
            resourceName="people/me",
            personFields="names,emailAddresses",
            pageSize=max_results,
        ).execute()
        contacts = []
        for person in res.get("connections", []):
            names = person.get("names", [])
            emails = person.get("emailAddresses", [])
            contacts.append({
                "name": names[0].get("displayName") if names else None,
                "email": emails[0].get("value") if emails else None,
            })
        return ToolResult(success=True, output={
            "count": len(contacts), "contacts": contacts, "read_only": True,
        })
    except (GoogleAuthRequiredError, GoogleTokenRevokedError) as e:
        return ToolResult(success=False, error=str(e))
    except Exception as e:
        app_logger.warning("People API list_contacts error: %s", e)
        return ToolResult(success=False, error=f"Google Contacts API error: {str(e)}")


def list_google_tasks(max_results: int = 10, user: Optional[UserIdentity] = None) -> ToolResult:
    """Read-only: list tasks from the caller's first task list (or @default)."""
    u = resolve_user(user)
    blocked = _check_access(u, SCOPE_TASKS, "Google Tasks")
    if blocked is not None:
        return blocked
    max_results = max(1, min(int(max_results), MAX_WORKSPACE_RESULTS))
    try:
        service = _get_service(u, "tasks", "v1")
        lists = service.tasklists().list().execute().get("items", [])
        tasklist_id = lists[0].get("id") if lists else "@default"
        tasklist_title = lists[0].get("title") if lists else None
        res = service.tasks().list(
            tasklist=tasklist_id, maxResults=max_results, showCompleted=False,
        ).execute()
        tasks = []
        for t in res.get("items", []):
            tasks.append({
                "title": t.get("title"),
                "due": t.get("due"),
                "status": t.get("status"),
                "list": tasklist_title,
            })
        return ToolResult(success=True, output={
            "count": len(tasks), "tasks": tasks, "read_only": True,
        })
    except (GoogleAuthRequiredError, GoogleTokenRevokedError) as e:
        return ToolResult(success=False, error=str(e))
    except Exception as e:
        app_logger.warning("Tasks API list error: %s", e)
        return ToolResult(success=False, error=f"Google Tasks API error: {str(e)}")


def list_google_forms(max_results: int = 10, user: Optional[UserIdentity] = None) -> ToolResult:
    """Read-only: list the caller's Google Forms (via Drive file search)."""
    u = resolve_user(user)
    blocked = _check_access(u, SCOPE_FORMS_BODY, "Google Forms")
    if blocked is not None:
        return blocked
    max_results = max(1, min(int(max_results), MAX_WORKSPACE_RESULTS))
    try:
        service = _get_service(u, "drive", "v3")
        res = service.files().list(
            q="mimeType='application/vnd.google-apps.form'",
            orderBy="modifiedTime desc",
            pageSize=max_results,
            fields="files(id,name,modifiedTime)",
        ).execute()
        forms = [{
            "id": f.get("id"),
            "name": f.get("name"),
            "modified_time": f.get("modifiedTime"),
        } for f in res.get("files", [])]
        return ToolResult(success=True, output={
            "count": len(forms), "forms": forms, "read_only": True,
        })
    except (GoogleAuthRequiredError, GoogleTokenRevokedError) as e:
        return ToolResult(success=False, error=str(e))
    except Exception as e:
        app_logger.warning("Drive API list_forms error: %s", e)
        return ToolResult(success=False, error=f"Google Forms API error: {str(e)}")

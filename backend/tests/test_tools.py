"""Piece 24 (backend half): GET /api/tools — Companion "Capabilities" view.

The endpoint must return the tools from the ACTUAL registry the chat
uses, derived from the live registry at request time. Nothing here
hardcodes a tool list, a description, or a count: every count/name
assertion is computed from ``tool_registry`` itself, so the tests stay
true when tools are added or removed. The ~278 "Coming soon"
Connectors catalogue apps are not tools and must not appear.
"""

import re

from starlette.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.tools.capabilities import REQUIRES_VALUES
from app.tools.registry import tool_registry


def _cloud_client(monkeypatch) -> TestClient:
    """A TestClient with CLOUD_MODE on (fresh lifespan), mirroring
    ``test_cloud_byok.cloud_client`` — unauthenticated requests get 401."""
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    return TestClient(app)


def _tools(client):
    response = client.get("/api/tools")
    assert response.status_code == 200
    return response.json()


def _by_name(tools, name):
    for tool in tools:
        if tool["name"] == name:
            return tool
    raise AssertionError(f"tool {name!r} missing from /api/tools response")


def test_tools_endpoint_returns_live_registry(client):
    """(a) The endpoint returns the real registry: same tools, same
    count, same descriptions — counted from the registry, not a magic
    number copied from a doc."""
    tools = _tools(client)
    registered = tool_registry.get_all_tools()

    assert len(tools) == len(registered)
    assert {t["name"] for t in tools} == {t.name for t in registered}
    # Same description the model sees, straight from the registry.
    by_name = {t.name: t for t in registered}
    for entry in tools:
        assert entry["description"] == by_name[entry["name"]].description


def test_tools_endpoint_is_auth_gated(monkeypatch):
    """(b) 401 without sign-in (cloud mode, no session token)."""
    with _cloud_client(monkeypatch) as cloud:
        response = cloud.get("/api/tools")
        assert response.status_code == 401


def test_tools_entries_have_name_description_category_requires(client):
    """(c) Every entry carries a name, a non-empty description, a
    category, and a requires marker from the known set."""
    for entry in _tools(client):
        assert entry["name"]
        assert entry["description"] and entry["description"].strip()
        assert entry["category"] and entry["category"].strip()
        assert entry["requires"] in REQUIRES_VALUES


def test_tools_response_contains_no_secrets(client):
    """(d) No secret, key, or token-like value appears in the response
    body. The patterns target value-like leaks (key prefixes, key=value
    assignments, private-key blocks) — the bare words "token" and
    "password" legitimately appear in tool descriptions ("confirmation
    token", "never fills passwords"), so they are not flagged."""
    response = client.get("/api/tools")
    assert response.status_code == 200
    body = response.text
    secret_patterns = [
        r"AIza[0-9A-Za-z_-]{10,}",          # classic Google API key
        r"\bAQ\.[0-9A-Za-z_-]{20,}",        # new-format AI Studio key
        r"\bsk-[0-9A-Za-z]{8,}",            # sk- style secret key
        r"api[_-]?key\s*[:=]",              # api_key = ...
        r"client[_-]?secret",
        r"access[_-]?token\s*[:=]",
        r"refresh[_-]?token\s*[:=]",
        r"private[_-]?key",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        r"password\s*[:=]",
        r"secret\s*[:=]",
    ]
    for pattern in secret_patterns:
        assert not re.search(pattern, body, re.IGNORECASE), pattern
    # And no entry smuggles an extra secret-shaped field in.
    allowed_keys = {"name", "description", "parameters", "category", "requires"}
    for entry in response.json():
        assert set(entry.keys()) == allowed_keys


def test_google_tool_is_marked_google(client):
    """(e) A real Google-gated tool is marked as such: Gmail tools
    return early unless google_auth_manager.is_connected()."""
    tools = _tools(client)
    for name in ("list_gmail_messages", "summarize_gmail_messages",
                 "list_calendar_events", "list_drive_files",
                 "read_google_doc", "list_google_tasks"):
        assert _by_name(tools, name)["requires"] == "google"


def test_device_tools_are_marked_device(client):
    tools = _tools(client)
    for name in ("get_device_live_status", "send_device_command"):
        assert _by_name(tools, name)["requires"] == "device"


def test_browser_tools_are_marked_extension(client):
    tools = _tools(client)
    for name in ("browser_navigate", "browser_read_page", "browser_fill_field"):
        assert _by_name(tools, name)["requires"] == "extension"


def test_local_only_tools_are_marked_laptop(client):
    """Tools in the registry's own CLOUD_EXCLUDED_TOOLS only run on the
    local laptop host, so they are marked "laptop"."""
    tools = _tools(client)
    for name in ("list_files", "read_text_file", "open_application",
                 "get_battery_status", "capture_screenshot"):
        assert _by_name(tools, name)["requires"] == "laptop"


def test_plain_tools_require_nothing(client):
    tools = _tools(client)
    for name in ("create_note", "search_notes", "create_reminder",
                 "list_memories", "web_search", "get_daily_briefing"):
        assert _by_name(tools, name)["requires"] == "none"


def test_categories_come_from_registry_modules(client):
    """Category is derived from the tool function's defining module,
    not a per-tool list — spot-check the derivation."""
    tools = _tools(client)
    assert _by_name(tools, "list_gmail_messages")["category"] == "Gmail"
    assert _by_name(tools, "list_drive_files")["category"] == "Google Workspace"
    assert _by_name(tools, "browser_navigate")["category"] == "Browser Automation"
    assert _by_name(tools, "get_device_live_status")["category"] == "Device"
    assert _by_name(tools, "create_reminder")["category"] == "Reminders"
    assert _by_name(tools, "web_search")["category"] == "Search"


def test_no_coming_soon_catalogue_apps_listed(client):
    """The Connectors catalogue apps are not tools: every returned name
    must be a registered tool, and the count must equal the registry —
    nothing extra sneaks in."""
    tools = _tools(client)
    registered_names = {t.name for t in tool_registry.get_all_tools()}
    assert len(tools) == len(registered_names)
    assert all(t["name"] in registered_names for t in tools)

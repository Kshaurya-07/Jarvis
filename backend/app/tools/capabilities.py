"""Piece 24 — Companion "Capabilities" view: per-tool category + requirement.

The Capabilities view lists what Jarvis can do, so it needs more than a
tool's name and description: which group it belongs to, and what it needs
before it can run. Both are derived here from the LIVE tool registry at
request time — never from a hardcoded tool list, so the view cannot drift
from what the chat actually offers.

Derivation (the registry itself carries no category / requirement fields,
so both come from the one place that cannot drift: where the tool's
function is defined and how it is gated):

* ``category`` — from the defining module of the tool function, e.g. a
  function defined in ``app.tools.gmail_tools`` is in category "Gmail",
  one in ``app.tools.google_workspace_tools`` is "Google Workspace".
  The module name is turned into a label mechanically (strip the
  ``_tools`` suffix, title-case); no per-tool mapping exists to go stale.
  A tool whose function has no usable module falls back to "General".
* ``requires`` — from the real gating logic of the tool's module, plus
  the registry's own cloud-exclusion set:
  - ``"google"`` — tools in the Gmail / Calendar / Google Workspace
    modules. Their functions return early unless
    ``google_auth_manager.is_connected(user)`` (see e.g.
    ``gmail_tools.list_gmail_messages``), so they need a connected
    Google account.
  - ``"device"`` — tools in the device module. They read / command one
    of the caller's paired, approved devices from the device store, so
    they need a paired device.
  - ``"extension"`` — tools in the browser-automation module. They act
    through the browser extension on a user-approved domain
    (``browser_manager.is_approved``), so they need the extension and
    an approved domain.
  - ``"laptop"`` — tools in ``CLOUD_EXCLUDED_TOOLS`` (the registry's own
    set). They run on the local laptop host and are excluded from the
    Gemini declarations in cloud mode, so they need the laptop itself
    (local mode, or reached through a paired-device bridge command).
  - ``"none"`` — everything else: works with just the user's own key
    (notes, reminders, memory, web search, briefing, ...).

Only the tool's name, the description the model sees, and these two
derived labels are ever exposed — no parameters values, keys, tokens,
paths, or implementation details.
"""

from app.tools.base import ToolDefinition
from app.tools.registry import CLOUD_EXCLUDED_TOOLS

# Modules whose tools gate on a connected Google account
# (google_auth_manager.is_connected). Keyed by module suffix, not by tool
# name, so a new Google tool in one of these modules is picked up
# automatically.
_GOOGLE_MODULES = frozenset({"gmail_tools", "calendar_tools", "google_workspace_tools"})
# Modules whose tools gate on a paired device in the device store.
_DEVICE_MODULES = frozenset({"device_tools"})
# Modules whose tools gate on the browser extension + an approved domain.
_EXTENSION_MODULES = frozenset({"browser_automation_tools"})

# Every marker tool_requires() can return. The Companion maps these to
# user-facing labels; a new marker must be added here and documented
# above before it is returned.
REQUIRES_VALUES = frozenset({"none", "google", "device", "extension", "laptop"})


def _module_suffix(tool: ToolDefinition) -> str:
    """Last component of the defining module, e.g. ``"gmail_tools"``."""
    module = getattr(tool.func, "__module__", "") or ""
    return module.rsplit(".", 1)[-1]


def tool_category(tool: ToolDefinition) -> str:
    """Group label derived from the tool function's defining module."""
    suffix = _module_suffix(tool)
    if suffix.endswith("_tools"):
        suffix = suffix[: -len("_tools")]
    label = suffix.replace("_", " ").strip().title()
    return label or "General"


def tool_requires(tool: ToolDefinition) -> str:
    """Short honest marker for what the tool needs before it can run."""
    suffix = _module_suffix(tool)
    if suffix in _GOOGLE_MODULES:
        return "google"
    if suffix in _DEVICE_MODULES:
        return "device"
    if suffix in _EXTENSION_MODULES:
        return "extension"
    if tool.name in CLOUD_EXCLUDED_TOOLS:
        return "laptop"
    return "none"


def describe_tool(tool: ToolDefinition) -> dict:
    """Public Capabilities entry for one registered tool.

    Only the name, the description the model sees, and the two derived
    labels — nothing secret, no parameters, no internals.
    """
    return {
        "name": tool.name,
        "description": tool.description,
        "category": tool_category(tool),
        "requires": tool_requires(tool),
    }

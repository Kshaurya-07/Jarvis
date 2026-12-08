import subprocess
from typing import Dict, Optional

from app.core.config import settings
from app.core.confirmation import confirmation_manager
from app.core.security import verify_windows_os, UnsupportedPlatformError
from app.tools.base import ToolResult

# Server-side allowlist strictly mapping permitted app keys to executables
ALLOWED_APPLICATIONS: Dict[str, Dict[str, str]] = {
    "notepad": {
        "display_name": "Notepad",
        "executable": "notepad.exe",
        "description": "Windows standard text editor",
    },
    "calculator": {
        "display_name": "Calculator",
        "executable": "calc.exe",
        "description": "Windows Calculator",
    },
    "paint": {
        "display_name": "Paint",
        "executable": "mspaint.exe",
        "description": "Windows Paint graphics editor",
    },
    "explorer": {
        "display_name": "File Explorer",
        "executable": "explorer.exe",
        "description": "Windows File Explorer",
    },
    "cmd": {
        "display_name": "Command Prompt",
        "executable": "cmd.exe",
        "description": "Windows Command Prompt (opens interactive window only)",
    },
    "chrome": {
        "display_name": "Google Chrome",
        "executable": "chrome.exe",
        "description": "Google Chrome web browser",
    },
    "edge": {
        "display_name": "Microsoft Edge",
        "executable": "msedge.exe",
        "description": "Microsoft Edge web browser",
    },
    "firefox": {
        "display_name": "Firefox",
        "executable": "firefox.exe",
        "description": "Mozilla Firefox web browser",
    },
    "code": {
        "display_name": "Visual Studio Code",
        "executable": "code.exe",
        "description": "Visual Studio Code editor",
    },
    "word": {
        "display_name": "Microsoft Word",
        "executable": "WINWORD.EXE",
        "description": "Microsoft Word word processor",
    },
    "excel": {
        "display_name": "Microsoft Excel",
        "executable": "EXCEL.EXE",
        "description": "Microsoft Excel spreadsheet",
    },
    "powerpoint": {
        "display_name": "Microsoft PowerPoint",
        "executable": "POWERPNT.EXE",
        "description": "Microsoft PowerPoint presentations",
    },
    "slack": {
        "display_name": "Slack",
        "executable": "slack.exe",
        "description": "Slack messaging app",
    },
    "spotify": {
        "display_name": "Spotify",
        "executable": "spotify.exe",
        "description": "Spotify music app",
    },
    "zoom": {
        "display_name": "Zoom",
        "executable": "Zoom.exe",
        "description": "Zoom video meetings app",
    },
    "vlc": {
        "display_name": "VLC media player",
        "executable": "vlc.exe",
        "description": "VLC media player",
    },
}


def open_application(app_name: str, confirmation_id: Optional[str] = None, user=None) -> ToolResult:
    """
    Open an application from the server-side allowlist on Windows.
    Requires an explicit user confirmation step before launching.
    
    Args:
        app_name: The key of the allowed application (e.g. 'notepad', 'calculator', 'paint', 'explorer', 'cmd').
        confirmation_id: Optional confirmation token if confirmation was already granted.
    """
    from app.core.user_context import get_current_user, resolve_user

    _u = resolve_user(user or get_current_user())
    if settings.CLOUD_MODE:
        return ToolResult(
            success=False,
            error="Opening apps is a local-only feature: there is no laptop to open apps on "
            "in cloud mode. Not available in cloud mode.",
        )
    try:
        verify_windows_os("open_application")
    except UnsupportedPlatformError as e:
        return ToolResult(success=False, error=str(e))

    if not isinstance(app_name, str) or not app_name.strip():
        return ToolResult(
            success=False,
            error="Argument 'app_name' is required and must be a non-empty string.",
        )

    app_key = app_name.strip().lower()

    if app_key not in ALLOWED_APPLICATIONS:
        allowed_list = ", ".join(sorted(ALLOWED_APPLICATIONS.keys()))
        return ToolResult(
            success=False,
            error=(
                f"Application '{app_name}' is not in the server-side allowlist. "
                f"Approved applications for Phase 2: {allowed_list}."
            ),
        )

    app_config = ALLOWED_APPLICATIONS[app_key]
    action_args = {"app_name": app_key}

    # Confirmation enforcement
    if confirmation_id:
        is_valid = confirmation_manager.validate_and_consume(
            confirmation_id=confirmation_id.strip(),
            tool_name="open_application",
            arguments=action_args,
            user=_u,
        )
        if not is_valid:
            return ToolResult(
                success=False,
                error=(
                    f"Confirmation token '{confirmation_id}' is invalid, expired, or has not been approved yet. "
                    "Please approve the confirmation or request a new one."
                ),
            )
    else:
        # Generate pending action and pause execution
        pending = confirmation_manager.create_pending_action(
            tool_name="open_application",
            arguments=action_args,
            description=f"Launch application '{app_config['display_name']}' ({app_config['executable']})",
            user=_u,
        )
        return ToolResult(
            success=False,
            error=(
                f"Confirmation required: Opening '{app_config['display_name']}' modifies system state. "
                f"Please confirm this action with confirmation_id '{pending.confirmation_id}'."
            ),
            output={
                "requires_confirmation": True,
                "confirmation_id": pending.confirmation_id,
                "action": "open_application",
                "app_name": app_key,
                "display_name": app_config["display_name"],
            },
        )

    # Launch application without shell interpretation
    try:
        proc = subprocess.Popen([app_config["executable"]], shell=False)
        return ToolResult(
            success=True,
            output={
                "message": f"Successfully launched {app_config['display_name']}.",
                "app_name": app_key,
                "executable": app_config["executable"],
                "pid": proc.pid,
            },
        )
    except FileNotFoundError:
        return ToolResult(
            success=False,
            error=f"Executable '{app_config['executable']}' was not found on this system.",
        )
    except Exception as e:
        return ToolResult(
            success=False,
            error=f"Failed to open '{app_config['display_name']}': {str(e)}",
        )

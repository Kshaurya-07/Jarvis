#!/usr/bin/env python3
"""Jarvis laptop bridge — reference client for Universal Phase 1.

Runs on the user's laptop and polls Jarvis for commands the user sent
from the Companion (phone), executes them locally, and reports results.

STDLIB ONLY (urllib, json, argparse, ...). No third-party packages.

Security properties (mirror the server):
* Executes ONLY the allowlist (Phase 1 commands plus the Piece 12
  device controls: volume, brightness, Wi-Fi status), via a fixed dict
  of handlers. No shell, no eval/exec, no free-form strings from the
  server.
* ``open_application`` launches only the 16 allowlisted apps, with
  ``subprocess.Popen(..., shell=False)`` and no arguments.
* Device-control commands use fixed binaries with fixed argv only
  (``subprocess.Popen(..., shell=False)``); the only interpolated
  value is a bridge-validated integer level (0-100), passed as a
  separate argv element wherever possible. Wi-Fi is read-only: there
  is no toggle, because turning Wi-Fi off could drop the bridge's own
  connection to Jarvis.
* File paths are sandboxed to the workspace dir (``--workspace``,
  default ``~/JarvisBridge``): ``list_files`` / ``read_text_file``
  refuse anything outside it.
* The device secret is saved to a 0600 config file and NEVER printed.
* Battery/memory/screenshot use psutil/PIL only if installed; otherwise
  the bridge reports a clear "not available" failure — never a fake
  result.

Live status (bridge-1.2): while polling, the bridge also reports a
live snapshot of the machine — platform, battery, memory, storage,
top processes by memory, workspace file count, volume, brightness
and Wi-Fi status — to
POST /api/devices/{device_id}/status, once at start and then every
12th poll cycle (~60s at the 5s interval). A failed status POST never
breaks the poll loop. ``--status`` sends one snapshot and exits.
The snapshot contains aggregates only: never command lines, never
environment variables, never file contents.

Usage:
  python jarvis_bridge.py --pair --code 123456 --name "My Laptop" --type laptop
  python jarvis_bridge.py --poll [--interval 5] [--base-url https://...]
  python jarvis_bridge.py --heartbeat   # one-off last_seen refresh
  python jarvis_bridge.py --status      # one-off live-status report
  python jarvis_bridge.py --send --to "My Phone" --type create_reminder \
      --args '{"title": "Call Amma", "due_time": "today 6pm"}'
      # Phase 2 reverse direction: send one command TO a phone/tablet

Config file: ~/.jarvis_bridge.json (0600) holding device_id,
device_secret and base_url. The secret is printed exactly once, at pair
time, by the SERVER response — this script never prints it.
"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_BASE_URL = "https://jarvis-kumar-shaurya.vercel.app"
CONFIG_PATH = Path.home() / ".jarvis_bridge.json"
POLL_INTERVAL_MIN_SECONDS = 5
MAX_OUTPUT_CHARS = 4000
BRIDGE_VERSION = "bridge-1.2"
# Live status is sent once at poll start, then every 12th cycle
# (~60s at the default 5s interval).
LIVE_STATUS_INTERVAL_CYCLES = 12
MAX_LIVE_PROCESSES = 8
MAX_WORKSPACE_FILE_COUNT = 10000

# The ONLY commands this bridge will ever execute. The server allowlists
# the same set; anything else is refused here too, so a compromised or
# buggy server response cannot turn the laptop into a shell.
ALLOWED_COMMANDS = frozenset({
    "ping",
    "get_battery_status",
    "get_storage_status",
    "get_memory_status",
    "list_files",
    "read_text_file",
    "create_note",
    "open_application",
    "capture_screenshot",
    # Piece 12 — device controls (volume, brightness, Wi-Fi status).
    "get_volume",
    "set_volume",
    "mute_volume",
    "unmute_volume",
    "get_brightness",
    "set_brightness",
    "get_wifi_status",
})

# open_application allowlist (same KEYS as the server's ALLOWED_APPLICATIONS).
# Values are per-OS executables resolved from PATH; no arguments are ever
# passed. macOS entries are absolute .app bundle binaries, launched with
# plain Popen (no shell, no `open -a`). A key with no entry for this OS is
# absent from the dict, so the bridge reports it honestly as unavailable
# instead of launching something unexpected.
def _build_app_allowlist() -> dict:
    if os.name == "nt":
        return {
            "notepad": "notepad.exe",
            "calculator": "calc.exe",
            "paint": "mspaint.exe",
            "explorer": "explorer.exe",
            "cmd": "cmd.exe",
            "chrome": "chrome.exe",
            "edge": "msedge.exe",
            "firefox": "firefox.exe",
            "code": "code.exe",
            "word": "WINWORD.EXE",
            "excel": "EXCEL.EXE",
            "powerpoint": "POWERPNT.EXE",
            "slack": "slack.exe",
            "spotify": "spotify.exe",
            "zoom": "Zoom.exe",
            "vlc": "vlc.exe",
        }
    if sys.platform == "darwin":
        return {
            "chrome": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "edge": "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "firefox": "/Applications/Firefox.app/Contents/MacOS/firefox",
            "code": "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code",
            "word": "/Applications/Microsoft Word.app/Contents/MacOS/Microsoft Word",
            "excel": "/Applications/Microsoft Excel.app/Contents/MacOS/Microsoft Excel",
            "powerpoint": "/Applications/Microsoft PowerPoint.app/Contents/MacOS/Microsoft PowerPoint",
            "slack": "/Applications/Slack.app/Contents/MacOS/Slack",
            "spotify": "/Applications/Spotify.app/Contents/MacOS/Spotify",
            "zoom": "/Applications/zoom.us.app/Contents/MacOS/zoom.us",
            "vlc": "/Applications/VLC.app/Contents/MacOS/VLC",
        }
    # Linux. libreoffice with no args opens the start center — acceptable
    # for word/excel/powerpoint, which have no separate Linux binaries.
    return {
        "notepad": "gedit",
        "calculator": "gnome-calculator",
        "paint": "gimp",
        "explorer": "xdg-open",
        "cmd": "x-terminal-emulator",
        "chrome": "google-chrome",
        "edge": "microsoft-edge",
        "firefox": "firefox",
        "code": "code",
        "word": "libreoffice",
        "excel": "libreoffice",
        "powerpoint": "libreoffice",
        "slack": "slack",
        "spotify": "spotify",
        "zoom": "zoom",
        "vlc": "vlc",
    }


ALLOWED_APPLICATIONS = _build_app_allowlist()

# Commands that only run after the user approved them in the Companion.
# The server never delivers an unapproved one, but the bridge records the
# rule here so the log makes the gate visible.
REQUIRES_CONFIRMATION = frozenset({"create_note", "open_application", "capture_screenshot"})

# Device types accepted by --pair (same set the server allows).
DEVICE_TYPES = ("laptop", "phone", "tablet", "other")

# Phone command types the bridge can SEND (Universal Phase 2, reverse
# direction: laptop -> phone). The server allowlists the same set; the
# server is the authority — this list is only a friendly early check.
PHONE_COMMAND_TYPES = ("ping", "create_reminder", "show_notification", "open_view")

# Phone commands that wait for approval on the phone before they run.
PHONE_GATED_COMMANDS = frozenset({"create_reminder"})

# --send --to routing: a value in UUID form (8-4-4-4-12 hex) is sent as
# device_id, anything else as device_name. The server takes exactly one.
_DEVICE_ID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _utcnow() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _log(msg: str) -> None:
    print(f"[{_utcnow()}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Config (0600 file; secret never printed)
# ---------------------------------------------------------------------------

def load_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        _log(f"Could not read config {CONFIG_PATH}: {exc}")
        return {}


def save_config(cfg: dict) -> None:
    fd = os.open(str(CONFIG_PATH), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# HTTP helpers (urllib only)
# ---------------------------------------------------------------------------

def _request(method: str, base_url: str, path: str, device_id: str = "",
             secret: str = "", body: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base_url.rstrip("/") + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if device_id:
        req.add_header("X-Device-Id", device_id)
    if secret:
        req.add_header("Authorization", f"Bearer {secret}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"HTTP {exc.code} on {method} {path}: {detail[:300]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error on {method} {path}: {exc}") from exc


# ---------------------------------------------------------------------------
# Pairing
# ---------------------------------------------------------------------------

def do_pair(base_url: str, code: str, name: str, device_type: str,
            platform_name: str, app_version: str) -> None:
    if len(code) != 6 or not code.isdigit():
        print("Pairing code must be exactly 6 digits.", file=sys.stderr)
        raise SystemExit(2)
    body = {
        "pairing_code": code,
        "name": name,
        "device_type": device_type,
        "platform": platform_name or platform.system(),
        "app_version": app_version,
    }
    resp = _request("POST", base_url, "/api/devices/pair-exchange", body=body)
    cfg = {
        "device_id": resp["device_id"],
        "device_secret": resp["device_secret"],
        "base_url": base_url,
        "name": resp.get("name", name),
    }
    save_config(cfg)
    print("Paired as device:", resp["device_id"])
    print("Status: pending — approve this device in the Jarvis Companion "
          "(Devices) before it can run commands.")
    print(f"Config saved to {CONFIG_PATH} (0600).")
    print("Your device secret was saved to that file and is never printed.")


def do_heartbeat(base_url: str, device_id: str, secret: str) -> None:
    resp = _request("POST", base_url, "/api/devices/heartbeat",
                    device_id=device_id, secret=secret)
    _log(f"Heartbeat ok (last_seen_at={resp.get('last_seen_at')}).")


# ---------------------------------------------------------------------------
# Send — Phase 2 reverse direction (laptop -> phone)
# ---------------------------------------------------------------------------

def _plain_server_error(exc: RuntimeError) -> str:
    """Surface the server's own error detail from a _request failure.

    _request raises "HTTP <code> on <method> <path>: <raw body>"; when
    the body is {"detail": "..."} return just the detail string so the
    failure reads plainly. Falls back to the full message."""
    msg = str(exc)
    marker = ": {"
    if marker in msg:
        try:
            parsed = json.loads(msg[msg.index(marker) + 2:])
            if isinstance(parsed, dict) and parsed.get("detail"):
                return str(parsed["detail"])
        except Exception:
            pass
    return msg


def do_send(base_url: str, device_id: str, secret: str, target: str,
            command_type: str, arguments: dict) -> int:
    """Send one command to a phone/tablet via POST /api/devices/commands.

    `target` is a device id (UUID form) or a device name; the server
    takes exactly one of device_id / device_name. Returns 0 on 201,
    1 on request/server failure. Never prints the device secret."""
    body: dict = {"command_type": command_type, "arguments": arguments}
    if _DEVICE_ID_RE.match(target):
        body["device_id"] = target
    else:
        body["device_name"] = target
    try:
        resp = _request("POST", base_url, "/api/devices/commands",
                        device_id=device_id, secret=secret, body=body)
    except RuntimeError as exc:
        print(f"Send failed: {_plain_server_error(exc)}", file=sys.stderr)
        return 1
    cid = resp.get("command_id") or resp.get("id") or "unknown"
    status = resp.get("status", "unknown")
    print(f"Command sent: {cid}")
    print(f"  Type: {resp.get('command_type', command_type)}")
    print(f"  Target: {target}")
    print(f"  Status: {status}")
    if status == "pending_confirmation":
        print("  Awaiting approval on the phone — approve it in the "
              "Companion (Devices) for it to run.")
    return 0


# ---------------------------------------------------------------------------
# Device controls — Piece 12 (volume, brightness, Wi-Fi status)
# ---------------------------------------------------------------------------
# Every helper returns (payload_dict | None, error_str | None) and NEVER
# raises: a read/set that cannot be performed is a plain "not available"
# failure, never a fake value. OS branching happens at CALL time
# (sys.platform / os.name inside the helpers, never at import time) so
# tests can simulate each OS. All subprocess calls use a FIXED binary
# with FIXED argv and shell=False; the only interpolated value is a
# bridge-validated integer level (0-100), passed as a separate argv
# element wherever possible (the osascript and PowerShell cases embed
# it in a fixed script string — it is still only ever that int).
#
# Live-status reads use a shorter timeout so a hung helper can never
# slow the poll loop; a slow/failed read becomes null there.

_LIVE_STATUS_CMD_TIMEOUT = 5

# Windows wave-out mute remembers the level that was playing so unmute
# can restore it (waveOut has no mute concept of its own). None means
# "never muted by this bridge process" — unmute then restores 50.
_remembered_volume_level: int | None = None


def _validate_level(arguments: dict) -> tuple[int | None, str | None]:
    """Validate a set_* level argument: an int in 0-100, or an error."""
    raw = arguments.get("level")
    if raw is None or isinstance(raw, bool):
        return None, "Argument 'level' (an integer 0-100) is required."
    if isinstance(raw, float) and raw != int(raw):
        return None, "Argument 'level' must be an integer 0-100."
    try:
        level = int(raw)
    except (TypeError, ValueError):
        return None, "Argument 'level' must be an integer 0-100."
    if level < 0 or level > 100:
        return None, "Argument 'level' must be between 0 and 100."
    return level, None


def _result_from(payload: dict | None, error: str | None) -> dict:
    """Turn a (payload, error) helper result into an execute_command result."""
    if error is not None or payload is None:
        return {"status": "failed", "error": error or "Not available."}
    return {"status": "succeeded", "output": json.dumps(payload)}


def _run_fixed(argv: list, timeout: int = 10) -> tuple[str | None, str | None]:
    """Run a fixed command (fixed binary + fixed argv, shell=False).

    Returns (stdout, None) on exit code 0, (None, error) otherwise.
    Never raises."""
    try:
        proc = subprocess.Popen(argv, shell=False, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        out, _err = proc.communicate(timeout=timeout)
        if proc.returncode != 0:
            return None, f"command exited with code {proc.returncode}: {' '.join(argv)}"
        return out or "", None
    except FileNotFoundError:
        return None, f"command not found: {argv[0]}"
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


# --- Volume ---------------------------------------------------------------

def _win_volume_get(timeout: int = 10) -> tuple[dict | None, str | None]:
    """Windows volume via the legacy wave-out API (winmm).

    Honest limitation: this is the legacy wave-out master volume, not
    the per-app Core Audio endpoint volume. Mute is tracked by this
    bridge process (see _remembered_volume_level): muted is True only
    while a mute issued here has not been undone by a set/unmute.
    """
    try:
        winmm = ctypes.windll.winmm
        vol = ctypes.c_uint32(0)
        if winmm.waveOutGetVolume(0, ctypes.byref(vol)) != 0:
            return None, "Volume not available: waveOutGetVolume failed."
        pct = round((vol.value & 0xFFFF) / 0xFFFF * 100)
        return {"volume_percent": max(0, min(100, pct)),
                "muted": _remembered_volume_level is not None}, None
    except Exception as exc:
        return None, f"Volume not available: {type(exc).__name__}: {exc}"


def _win_volume_set(level: int, timeout: int = 10) -> tuple[dict | None, str | None]:
    global _remembered_volume_level
    try:
        winmm = ctypes.windll.winmm
        step = level * 0xFFFF // 100
        combined = step | (step << 16)  # left + right channels together
        if winmm.waveOutSetVolume(0, combined) != 0:
            return None, "Volume not available: waveOutSetVolume failed."
    except Exception as exc:
        return None, f"Volume not available: {type(exc).__name__}: {exc}"
    _remembered_volume_level = None
    return {"volume_percent": level, "muted": False}, None


def _mac_volume_get(timeout: int = 10) -> tuple[dict | None, str | None]:
    out, err = _run_fixed(
        ["osascript", "-e", "output volume of (get volume settings)"], timeout)
    if out is None:
        return None, f"Volume not available: osascript failed ({err})."
    try:
        pct = int(out.strip())
    except ValueError:
        return None, "Volume not available: could not parse osascript output."
    mute_out, err = _run_fixed(
        ["osascript", "-e", "output muted of (get volume settings)"], timeout)
    muted = bool(mute_out is not None and mute_out.strip().lower() == "true")
    return {"volume_percent": max(0, min(100, pct)), "muted": muted}, None


def _mac_volume_set(level: int, timeout: int = 10) -> tuple[dict | None, str | None]:
    # Level is a validated int; it is embedded in the fixed AppleScript
    # string because osascript takes the script as one argv element.
    _out, err = _run_fixed(
        ["osascript", "-e", f"set volume output volume {level}"], timeout)
    if err is not None:
        return None, f"Volume not available: osascript failed ({err})."
    _out, err = _run_fixed(
        ["osascript", "-e", "set volume without output muted"], timeout)
    if err is not None:
        return None, f"Volume not available: osascript failed ({err})."
    return _mac_volume_get(timeout)


def _mac_volume_mute(mute: bool, timeout: int = 10) -> tuple[dict | None, str | None]:
    script = ("set volume with output muted" if mute
              else "set volume without output muted")
    _out, err = _run_fixed(["osascript", "-e", script], timeout)
    if err is not None:
        return None, f"Volume not available: osascript failed ({err})."
    return _mac_volume_get(timeout)


def _linux_volume_get(timeout: int = 10) -> tuple[dict | None, str | None]:
    out, _err = _run_fixed(
        ["pactl", "get-sink-volume", "@DEFAULT_SINK@"], timeout)
    if out is not None:
        m = re.search(r"(\d+)%", out)
        if m:
            mute_out, _ = _run_fixed(
                ["pactl", "get-sink-mute", "@DEFAULT_SINK@"], timeout)
            muted = bool(mute_out is not None
                         and "yes" in mute_out.lower())
            return {"volume_percent": max(0, min(100, int(m.group(1)))),
                    "muted": muted}, None
    out, _err = _run_fixed(["amixer", "get", "Master"], timeout)
    if out is not None:
        m = re.search(r"\[(\d+)%\]", out)
        if m:
            return {"volume_percent": max(0, min(100, int(m.group(1)))),
                    "muted": "[off]" in out}, None
    return None, ("Volume not available: neither pactl nor amixer is "
                  "available on this Linux system.")


def _linux_volume_set(level: int, timeout: int = 10) -> tuple[dict | None, str | None]:
    _out, err = _run_fixed(
        ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{level}%"], timeout)
    if err is None:
        _out, err = _run_fixed(
            ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], timeout)
    if err is not None:
        _out, err = _run_fixed(
            ["amixer", "set", "Master", f"{level}%"], timeout)
        if err is None:
            _out, err = _run_fixed(["amixer", "set", "Master", "unmute"], timeout)
    if err is not None:
        return None, ("Volume not available: neither pactl nor amixer "
                      f"could set the volume ({err}).")
    payload, _err = _linux_volume_get(timeout)
    if payload is None:
        return {"volume_percent": level, "muted": False}, None
    return payload, None


def _linux_volume_mute(mute: bool, timeout: int = 10) -> tuple[dict | None, str | None]:
    _out, err = _run_fixed(
        ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if mute else "0"], timeout)
    if err is not None:
        _out, err = _run_fixed(
            ["amixer", "set", "Master", "mute" if mute else "unmute"], timeout)
    if err is not None:
        return None, ("Volume not available: neither pactl nor amixer "
                      f"could {'mute' if mute else 'unmute'} the volume ({err}).")
    return _linux_volume_get(timeout)


def _get_volume(timeout: int = 10) -> tuple[dict | None, str | None]:
    if os.name == "nt":
        return _win_volume_get(timeout)
    if sys.platform == "darwin":
        return _mac_volume_get(timeout)
    return _linux_volume_get(timeout)


def _set_volume(level: int, timeout: int = 10) -> tuple[dict | None, str | None]:
    if os.name == "nt":
        return _win_volume_set(level, timeout)
    if sys.platform == "darwin":
        return _mac_volume_set(level, timeout)
    return _linux_volume_set(level, timeout)


def _mute_volume(timeout: int = 10) -> tuple[dict | None, str | None]:
    global _remembered_volume_level
    if os.name == "nt":
        current, _err = _win_volume_get(timeout)
        _remembered_volume_level = (
            current["volume_percent"] if current else None)
        try:
            winmm = ctypes.windll.winmm
            if winmm.waveOutSetVolume(0, 0) != 0:
                _remembered_volume_level = None
                return None, "Volume not available: waveOutSetVolume failed."
        except Exception as exc:
            _remembered_volume_level = None
            return None, f"Volume not available: {type(exc).__name__}: {exc}"
        return {"volume_percent": 0, "muted": True}, None
    if sys.platform == "darwin":
        return _mac_volume_mute(True, timeout)
    return _linux_volume_mute(True, timeout)


def _unmute_volume(timeout: int = 10) -> tuple[dict | None, str | None]:
    global _remembered_volume_level
    if os.name == "nt":
        restore = (_remembered_volume_level
                   if _remembered_volume_level is not None else 50)
        payload, err = _win_volume_set(restore, timeout)
        if err is not None:
            return None, err
        _remembered_volume_level = None
        return payload, None
    if sys.platform == "darwin":
        return _mac_volume_mute(False, timeout)
    return _linux_volume_mute(False, timeout)


# --- Brightness -----------------------------------------------------------

def _win_brightness_get(timeout: int = 10) -> tuple[dict | None, str | None]:
    script = ("(Get-WmiObject -Namespace root/wmi "
              "-Class WmiMonitorBrightness).CurrentBrightness")
    out, err = _run_fixed(
        ["powershell", "-NoProfile", "-Command", script], timeout)
    if out is None:
        return None, f"Brightness not available: WMI query failed ({err})."
    try:
        pct = int(out.strip())
    except ValueError:
        return None, ("Brightness not available: could not parse the WMI "
                      "brightness value (is this a laptop with a built-in display?).")
    return {"brightness_percent": max(0, min(100, pct))}, None


def _win_brightness_set(level: int, timeout: int = 10) -> tuple[dict | None, str | None]:
    # Level is a validated int embedded in the fixed WMI script template.
    script = ("(Get-WmiObject -Namespace root/wmi "
              "-Class WmiMonitorBrightnessMethods).WmiSetBrightness(1, "
              f"{level})")
    out, err = _run_fixed(
        ["powershell", "-NoProfile", "-Command", script], timeout)
    if out is None:
        return None, f"Brightness not available: WMI set failed ({err})."
    return _win_brightness_get(timeout)


def _backlight_dirs(backlight_root: str) -> list:
    """Backlight device dirs under `backlight_root` that have both a
    `brightness` and a `max_brightness` file. Empty list when none."""
    try:
        names = sorted(os.listdir(backlight_root))
    except OSError:
        return []
    found = []
    for name in names:
        base = os.path.join(backlight_root, name)
        if (os.path.isfile(os.path.join(base, "brightness"))
                and os.path.isfile(os.path.join(base, "max_brightness"))):
            found.append(base)
    return found


def _linux_brightness_get(backlight_root: str = "/sys/class/backlight",
                          timeout: int = 10) -> tuple[dict | None, str | None]:
    for base in _backlight_dirs(backlight_root):
        try:
            cur = int(Path(os.path.join(base, "brightness")).read_text(
                encoding="utf-8").strip())
            mx = int(Path(os.path.join(base, "max_brightness")).read_text(
                encoding="utf-8").strip())
        except (OSError, ValueError):
            continue
        if mx <= 0:
            continue
        return {"brightness_percent": max(0, min(100, round(cur / mx * 100)))}, None
    return None, ("Brightness not available: no readable backlight device "
                  "found under /sys/class/backlight.")


def _linux_brightness_set(level: int,
                          backlight_root: str = "/sys/class/backlight",
                          timeout: int = 10) -> tuple[dict | None, str | None]:
    dirs = _backlight_dirs(backlight_root)
    if not dirs:
        return None, ("Brightness not available: no backlight device found "
                      "under /sys/class/backlight.")
    for base in dirs:
        try:
            mx = int(Path(os.path.join(base, "max_brightness")).read_text(
                encoding="utf-8").strip())
            if mx <= 0:
                continue
            value = int(round(level * mx / 100))
            Path(os.path.join(base, "brightness")).write_text(
                str(value), encoding="utf-8")
            return {"brightness_percent": level}, None
        except PermissionError:
            return None, ("Brightness not available: cannot write to "
                          f"{base}/brightness (permission denied — writing "
                          "brightness usually needs root; try running the "
                          "bridge with sudo).")
        except (OSError, ValueError):
            continue
    return None, ("Brightness not available: no writable backlight device "
                  "found under /sys/class/backlight.")


def _get_brightness(timeout: int = 10,
                    backlight_root: str = "/sys/class/backlight"
                    ) -> tuple[dict | None, str | None]:
    if os.name == "nt":
        return _win_brightness_get(timeout)
    if sys.platform == "darwin":
        return None, ("Brightness not available on macOS: no built-in "
                      "brightness control.")
    return _linux_brightness_get(backlight_root, timeout)


def _set_brightness(level: int, timeout: int = 10,
                    backlight_root: str = "/sys/class/backlight"
                    ) -> tuple[dict | None, str | None]:
    if os.name == "nt":
        return _win_brightness_set(level, timeout)
    if sys.platform == "darwin":
        return None, ("Brightness not available on macOS: no built-in "
                      "brightness control.")
    return _linux_brightness_set(level, backlight_root, timeout)


# --- Wi-Fi (READ-ONLY — deliberately no toggle) ---------------------------
# There is no set_wifi / toggle: turning Wi-Fi off could drop the
# bridge's own connection to Jarvis, leaving the laptop unreachable
# until someone turns it back on by hand. Status only.

def _win_wifi_status(timeout: int = 10) -> tuple[dict | None, str | None]:
    out, err = _run_fixed(["netsh", "wlan", "show", "interfaces"], timeout)
    if out is None:
        return None, f"Wi-Fi status not available: netsh failed ({err})."

    def _field(name: str) -> str | None:
        # netsh indents its "Name : value" lines with spaces.
        m = re.search(rf"^\s*{name}\s*:\s*(.+)$", out, re.MULTILINE)
        return m.group(1).strip() if m else None

    state = _field("State")
    connected = bool(state and state.lower() == "connected")
    if not connected:
        return {"connected": False, "ssid": None, "signal_percent": None}, None
    signal = None
    raw_signal = _field("Signal")
    if raw_signal:
        m = re.search(r"(\d+)", raw_signal)
        if m:
            signal = max(0, min(100, int(m.group(1))))
    return {"connected": True, "ssid": _field("SSID"),
            "signal_percent": signal}, None


def _mac_wifi_status(timeout: int = 10) -> tuple[dict | None, str | None]:
    airport = ("/System/Library/PrivateFrameworks/Apple80211.framework"
               "/Versions/Current/Resources/airport")
    out, _err = _run_fixed([airport, "-I"], timeout)
    if out is None:
        # Fallback: networksetup knows the SSID but not the signal.
        out2, err2 = _run_fixed(
            ["networksetup", "-getairportnetwork", "en0"], timeout)
        if out2 is None:
            return None, ("Wi-Fi status not available: airport and "
                          f"networksetup are both unavailable ({err2}).")
        m = re.search(r"Current Wi-Fi Network:\s*(.+)", out2)
        if m:
            return {"connected": True, "ssid": m.group(1).strip(),
                    "signal_percent": None}, None
        return {"connected": False, "ssid": None, "signal_percent": None}, None

    def _field(name: str) -> str | None:
        m = re.search(rf"^\s*{name}:\s*(.+)$", out, re.MULTILINE)
        return m.group(1).strip() if m else None

    ssid = _field("agrCtlSSID")
    state = _field("state")
    connected = bool(ssid and state and state.lower() == "running")
    signal = None
    raw_rssi = _field("agrCtlRSSI")
    if raw_rssi:
        try:
            # Standard dBm -> percent approximation: 2 * (rssi + 100).
            signal = max(0, min(100, 2 * (int(raw_rssi) + 100)))
        except ValueError:
            signal = None
    if not connected:
        return {"connected": False, "ssid": None, "signal_percent": None}, None
    return {"connected": True, "ssid": ssid, "signal_percent": signal}, None


def _linux_wifi_status(proc_wireless: str = "/proc/net/wireless",
                       timeout: int = 10) -> tuple[dict | None, str | None]:
    out, _err = _run_fixed(
        ["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL", "dev", "wifi"], timeout)
    if out is not None:
        for line in out.splitlines():
            parts = line.split(":", 2)
            if len(parts) == 3 and parts[0].strip().lower() == "yes":
                try:
                    signal = int(parts[2].strip())
                except ValueError:
                    signal = None
                if signal is not None:
                    signal = max(0, min(100, signal))
                return {"connected": True,
                        "ssid": parts[1].strip() or None,
                        "signal_percent": signal}, None
        return {"connected": False, "ssid": None, "signal_percent": None}, None
    # nmcli missing: /proc/net/wireless for signal + iwgetid for SSID.
    try:
        text = Path(proc_wireless).read_text(encoding="utf-8")
    except OSError:
        return None, ("Wi-Fi status not available: neither nmcli nor "
                      "/proc/net/wireless is available on this Linux system.")
    signal = None
    for line in text.splitlines():
        if ":" not in line or line.strip().startswith(("Inter-", " face")):
            continue
        fields = line.split(":", 1)[1].split()
        if len(fields) >= 2:
            try:
                # Link quality is out of 70: scale to percent.
                signal = max(0, min(100, round(float(fields[1]) / 70 * 100)))
            except ValueError:
                signal = None
            break
    ssid = None
    ssid_out, _ = _run_fixed(["iwgetid", "-r"], timeout)
    if ssid_out:
        ssid = ssid_out.strip() or None
    if signal is None and ssid is None:
        return {"connected": False, "ssid": None, "signal_percent": None}, None
    # Without iwgetid the SSID is unknown; a link quality above zero
    # still means the interface is associated with a network.
    connected = ssid is not None or (signal is not None and signal > 0)
    return {"connected": connected, "ssid": ssid,
            "signal_percent": signal}, None


def _get_wifi_status(timeout: int = 10,
                     proc_wireless: str = "/proc/net/wireless"
                     ) -> tuple[dict | None, str | None]:
    if os.name == "nt":
        return _win_wifi_status(timeout)
    if sys.platform == "darwin":
        return _mac_wifi_status(timeout)
    return _linux_wifi_status(proc_wireless, timeout)


# Safe read wrappers for live status: never raise, None on any failure.
def _safe_get_volume() -> dict | None:
    try:
        payload, _err = _get_volume(timeout=_LIVE_STATUS_CMD_TIMEOUT)
        return payload
    except Exception:
        return None


def _safe_get_brightness() -> dict | None:
    try:
        payload, _err = _get_brightness(timeout=_LIVE_STATUS_CMD_TIMEOUT)
        return payload
    except Exception:
        return None


def _safe_get_wifi() -> dict | None:
    try:
        payload, _err = _get_wifi_status(timeout=_LIVE_STATUS_CMD_TIMEOUT)
        return payload
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Live status — aggregates only, never raises
# ---------------------------------------------------------------------------

def collect_live_status(workspace: Path) -> dict:
    """Collect a live snapshot of this machine for the Companion.

    Shape matches the server's live_status object: platform, battery,
    memory, storage, top processes by memory, workspace file count,
    bridge_version and reported_at. Missing optional deps (psutil) or
    unreadable values are reported as null — never a fake number, never
    an exception. Never includes command lines, environment variables,
    or file contents.
    """
    status = {
        "platform": platform.platform(),
        "battery_percent": None,
        "power_plugged": None,
        "memory_percent": None,
        "memory_total_bytes": None,
        "memory_available_bytes": None,
        "storage_total_bytes": None,
        "storage_free_bytes": None,
        "processes": [],
        "workspace_files": None,
        "volume_percent": None,
        "volume_muted": None,
        "brightness_percent": None,
        "wifi": None,
        "bridge_version": BRIDGE_VERSION,
        "reported_at": _utcnow(),
    }
    psutil = _optional_dep("psutil")
    if psutil is not None:
        try:
            battery = psutil.sensors_battery()
            if battery is not None:
                status["battery_percent"] = battery.percent
                status["power_plugged"] = bool(battery.power_plugged)
        except Exception:
            pass
        try:
            mem = psutil.virtual_memory()
            status["memory_percent"] = mem.percent
            status["memory_total_bytes"] = int(mem.total)
            status["memory_available_bytes"] = int(mem.available)
        except Exception:
            pass
        try:
            mem_total = status["memory_total_bytes"]
            procs = []
            for proc in psutil.process_iter(["name"]):
                try:
                    name = proc.info.get("name")
                    if not name:
                        continue
                    if mem_total:
                        # rss / total is exact on first call; memory_percent()
                        # returns 0.0 until a baseline exists, so prefer rss.
                        pct = proc.memory_info().rss / mem_total * 100.0
                    else:
                        pct = proc.memory_percent()
                    procs.append({"name": str(name),
                                  "memory_percent": round(float(pct), 1)})
                except Exception:
                    continue
            procs.sort(key=lambda p: p["memory_percent"], reverse=True)
            status["processes"] = procs[:MAX_LIVE_PROCESSES]
        except Exception:
            pass
    try:
        usage = shutil.disk_usage(workspace.anchor or os.sep)
        status["storage_total_bytes"] = int(usage.total)
        status["storage_free_bytes"] = int(usage.free)
    except Exception:
        pass
    try:
        count = 0
        if workspace.is_dir():
            for _entry in workspace.iterdir():
                count += 1
                if count >= MAX_WORKSPACE_FILE_COUNT:
                    break
        status["workspace_files"] = count
    except Exception:
        pass
    # Device controls (Piece 12): each read is one quick call with a
    # short timeout; a slow/failed read stays null and never breaks
    # the snapshot or the poll loop.
    vol = _safe_get_volume()
    if vol is not None:
        status["volume_percent"] = vol.get("volume_percent")
        status["volume_muted"] = vol.get("muted")
    bright = _safe_get_brightness()
    if bright is not None:
        status["brightness_percent"] = bright.get("brightness_percent")
    status["wifi"] = _safe_get_wifi()
    return status


def _post_live_status(base_url: str, device_id: str, secret: str,
                      workspace: Path) -> bool:
    """Send one live-status snapshot. Returns True on success; never
    raises — a failed POST is logged and the caller carries on."""
    try:
        status = collect_live_status(workspace)
    except Exception as exc:  # collect_live_status should not raise, but be safe
        _log(f"Live status collection failed: {exc}")
        return False
    try:
        _request("POST", base_url, f"/api/devices/{device_id}/status",
                 device_id=device_id, secret=secret, body=status)
        _log("Live status sent.")
        return True
    except RuntimeError as exc:
        _log(f"Live status POST failed (continuing): {exc}")
        return False


def _format_live_status(status: dict) -> str:
    """Short human summary of a live-status snapshot for --status."""
    def _gb(n):
        return f"{n / (1024 ** 3):.1f} GB" if isinstance(n, (int, float)) else "n/a"

    lines = [f"Live status ({status.get('bridge_version', 'unknown version')}):",
             f"  Platform: {status.get('platform', 'unknown')}"]
    if status.get("battery_percent") is not None:
        plugged = status.get("power_plugged")
        lines.append("  Battery: {}%{}".format(
            status["battery_percent"],
            " (plugged in)" if plugged is True else
            " (on battery)" if plugged is False else ""))
    else:
        lines.append("  Battery: not available (psutil is not installed on this laptop)")
    if status.get("memory_percent") is not None:
        lines.append("  Memory: {}% used ({} free of {})".format(
            status["memory_percent"],
            _gb(status.get("memory_available_bytes")),
            _gb(status.get("memory_total_bytes"))))
    else:
        lines.append("  Memory: not available (psutil is not installed on this laptop)")
    if status.get("storage_free_bytes") is not None:
        lines.append("  Storage: {} free of {}".format(
            _gb(status["storage_free_bytes"]), _gb(status["storage_total_bytes"])))
    else:
        lines.append("  Storage: not available")
    lines.append("  Running apps: {}".format(len(status.get("processes") or [])))
    lines.append("  Workspace files: {}".format(
        status.get("workspace_files") if status.get("workspace_files") is not None else "not available"))
    if status.get("volume_percent") is not None:
        lines.append("  Volume: {}%{}".format(
            status["volume_percent"],
            " (muted)" if status.get("volume_muted") else ""))
    else:
        lines.append("  Volume: not available")
    if status.get("brightness_percent") is not None:
        lines.append("  Brightness: {}%".format(status["brightness_percent"]))
    else:
        lines.append("  Brightness: not available")
    wifi = status.get("wifi")
    if isinstance(wifi, dict):
        if wifi.get("connected"):
            sig = wifi.get("signal_percent")
            lines.append('  Wi-Fi: connected to "{}"{}'.format(
                wifi.get("ssid") or "unknown network",
                f" ({sig}% signal)" if sig is not None else ""))
        else:
            lines.append("  Wi-Fi: not connected")
    else:
        lines.append("  Wi-Fi: not available")
    return "\n".join(lines)


def do_status(base_url: str, device_id: str, secret: str, workspace: Path) -> None:
    """One-off live-status report: collect, POST once, print a summary."""
    status = collect_live_status(workspace)
    _request("POST", base_url, f"/api/devices/{device_id}/status",
             device_id=device_id, secret=secret, body=status)
    print(_format_live_status(status))


# ---------------------------------------------------------------------------
# Local execution — the fixed allowlist
# ---------------------------------------------------------------------------

def _sandboxed_path(workspace: Path, rel: str) -> Path:
    target = (workspace / rel).resolve()
    if target != workspace.resolve() and workspace.resolve() not in target.parents:
        raise ValueError(f"Path '{rel}' is outside the bridge workspace.")
    return target


def _optional_dep(name: str):
    try:
        return __import__(name)
    except ImportError:
        return None


def execute_command(command_type: str, arguments: dict, workspace: Path) -> dict:
    """Run one allowlisted command. Returns {"status": ..., "output": ...}
    or {"status": "failed", "error": ...}. Never raises for a bad command:
    failures are reported to the server, not crashed on."""
    if command_type not in ALLOWED_COMMANDS:
        return {"status": "failed",
                "error": f"Command type '{command_type}' is not in the bridge allowlist."}
    try:
        if command_type == "ping":
            return {"status": "succeeded",
                    "output": json.dumps({"device_id": "pong", "timestamp": _utcnow()})}
        if command_type == "get_battery_status":
            psutil = _optional_dep("psutil")
            if psutil is None or not hasattr(psutil, "sensors_battery"):
                return {"status": "failed",
                        "error": "Battery status not available: psutil is not installed on this laptop."}
            battery = psutil.sensors_battery()
            if battery is None:
                return {"status": "failed", "error": "Battery status not available on this device."}
            return {"status": "succeeded", "output": json.dumps({
                "percent": battery.percent, "power_plugged": battery.power_plugged,
                "secsleft": battery.secsleft})}
        if command_type == "get_storage_status":
            drive = str(arguments.get("drive", "C:"))
            path = Path(drive) if os.name == "nt" else Path("/")
            usage = shutil.disk_usage(path)
            return {"status": "succeeded", "output": json.dumps({
                "drive": drive, "total_bytes": usage.total,
                "used_bytes": usage.used, "free_bytes": usage.free})}
        if command_type == "get_memory_status":
            psutil = _optional_dep("psutil")
            if psutil is None:
                return {"status": "failed",
                        "error": "Memory status not available: psutil is not installed on this laptop."}
            mem = psutil.virtual_memory()
            return {"status": "succeeded", "output": json.dumps({
                "total_bytes": mem.total, "available_bytes": mem.available,
                "used_bytes": mem.used, "percent": mem.percent})}
        if command_type == "list_files":
            subfolder = str(arguments.get("subfolder", "") or "")
            target = _sandboxed_path(workspace, subfolder) if subfolder else workspace
            if not target.is_dir():
                return {"status": "failed", "error": f"Folder '{subfolder}' does not exist in the workspace."}
            names = sorted(p.name for p in target.iterdir())
            return {"status": "succeeded", "output": json.dumps({"files": names})}
        if command_type == "read_text_file":
            filename = str(arguments.get("filename", "") or "")
            if not filename:
                return {"status": "failed", "error": "Argument 'filename' is required."}
            target = _sandboxed_path(workspace, filename)
            if not target.is_file():
                return {"status": "failed", "error": f"File '{filename}' does not exist in the workspace."}
            text = target.read_text(encoding="utf-8", errors="replace")
            return {"status": "succeeded", "output": text[:MAX_OUTPUT_CHARS]}
        if command_type == "create_note":
            title = str(arguments.get("title", "") or "").strip()
            content = str(arguments.get("content", "") or "")
            if not title:
                return {"status": "failed", "error": "Argument 'title' is required."}
            safe = "".join(c for c in title if c.isalnum() or c in " _-").strip() or "note"
            target = workspace / f"{safe}.md"
            target.write_text(f"# {title}\n\n{content}\n", encoding="utf-8")
            return {"status": "succeeded",
                    "output": json.dumps({"message": f"Note saved as {target.name}."})}
        if command_type == "open_application":
            app_key = str(arguments.get("app_name", "") or "").strip().lower()
            if app_key not in ALLOWED_APPLICATIONS:
                return {"status": "failed",
                        "error": f"Application '{app_key}' is not in the allowlist: "
                                 f"{', '.join(sorted(ALLOWED_APPLICATIONS))}."}
            exe = ALLOWED_APPLICATIONS[app_key]
            try:
                proc = subprocess.Popen([exe], shell=False)
            except FileNotFoundError:
                return {"status": "failed", "error": f"Executable '{exe}' was not found on this laptop."}
            return {"status": "succeeded", "output": json.dumps(
                {"message": f"Launched {app_key}.", "pid": proc.pid})}
        if command_type == "capture_screenshot":
            pil = _optional_dep("PIL")
            if pil is None:
                return {"status": "failed",
                        "error": "Screenshot not available: Pillow (PIL) is not installed on this laptop."}
            try:
                from PIL import ImageGrab
            except Exception:
                return {"status": "failed",
                        "error": "Screenshot not available on this platform (ImageGrab unsupported)."}
            shot = ImageGrab.grab()
            out_path = workspace / f"screenshot_{int(time.time())}.png"
            shot.save(out_path)
            return {"status": "succeeded", "output": json.dumps(
                {"message": f"Screenshot saved as {out_path.name}."})}
        if command_type == "get_volume":
            payload, err = _get_volume()
            return _result_from(payload, err)
        if command_type == "set_volume":
            level, err = _validate_level(arguments)
            if err is not None:
                return {"status": "failed", "error": err}
            payload, err = _set_volume(level)
            return _result_from(payload, err)
        if command_type == "mute_volume":
            payload, err = _mute_volume()
            return _result_from(payload, err)
        if command_type == "unmute_volume":
            payload, err = _unmute_volume()
            return _result_from(payload, err)
        if command_type == "get_brightness":
            payload, err = _get_brightness()
            return _result_from(payload, err)
        if command_type == "set_brightness":
            level, err = _validate_level(arguments)
            if err is not None:
                return {"status": "failed", "error": err}
            payload, err = _set_brightness(level)
            return _result_from(payload, err)
        if command_type == "get_wifi_status":
            payload, err = _get_wifi_status()
            return _result_from(payload, err)
    except Exception as exc:  # every failure is a reportable result
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    return {"status": "failed", "error": f"Unhandled command type '{command_type}'."}


# ---------------------------------------------------------------------------
# Poll loop
# ---------------------------------------------------------------------------

def do_poll(base_url: str, device_id: str, secret: str,
            interval: int, workspace: Path) -> None:
    interval = max(POLL_INTERVAL_MIN_SECONDS, interval)
    workspace.mkdir(parents=True, exist_ok=True)
    _log(f"Bridge polling {base_url} every {interval}s (workspace: {workspace}). "
         "Press Ctrl+C to stop.")
    cycle = 0
    while True:
        # Live status: once at start, then every 12th cycle (~60s at the
        # 5s interval). A failed POST never breaks the loop.
        if cycle % LIVE_STATUS_INTERVAL_CYCLES == 0:
            _post_live_status(base_url, device_id, secret, workspace)
        cycle += 1
        try:
            resp = _request("GET", base_url, "/api/devices/commands/pending",
                            device_id=device_id, secret=secret)
        except RuntimeError as exc:
            _log(f"Poll failed: {exc}")
            time.sleep(interval)
            continue
        for cmd in resp.get("commands", []):
            cid = cmd.get("command_id")
            ctype = cmd.get("command_type")
            args = cmd.get("arguments") or {}
            gate = " (confirmation-gated — approved in Companion)" \
                if ctype in REQUIRES_CONFIRMATION else ""
            _log(f"Claimed command {cid}: {ctype}{gate}")
            result = execute_command(ctype, args, workspace)
            body = {"status": result["status"]}
            if result.get("output"):
                body["output"] = str(result["output"])[:MAX_OUTPUT_CHARS]
            if result.get("error"):
                body["error"] = str(result["error"])[:MAX_OUTPUT_CHARS]
            try:
                _request("POST", base_url, f"/api/devices/commands/{cid}/result",
                         device_id=device_id, secret=secret, body=body)
                _log(f"Reported {cid}: {result['status']}.")
            except RuntimeError as exc:
                _log(f"Failed to report {cid}: {exc}")
        time.sleep(interval)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jarvis laptop bridge (Universal Phase 1 + Phase 2 send).")
    parser.add_argument("--base-url", default=None,
                        help="Jarvis base URL (default: saved config, else the live Vercel URL).")
    parser.add_argument("--config", default=None, help="Config file path (default ~/.jarvis_bridge.json).")
    parser.add_argument("--workspace", default=None,
                        help="Sandboxed workspace dir for file commands (default ~/JarvisBridge).")
    parser.add_argument("--pair", action="store_true", help="Pair this laptop with a 6-digit code.")
    parser.add_argument("--code", default="", help="6-digit pairing code (with --pair).")
    parser.add_argument("--name", default="", help="Device name (with --pair).")
    parser.add_argument("--type", default="laptop",
                        choices=list(DEVICE_TYPES) + list(PHONE_COMMAND_TYPES),
                        help="Device type (with --pair: laptop/phone/tablet/other) "
                             "or phone command type (with --send: ping/create_reminder/"
                             "show_notification/open_view).")
    parser.add_argument("--platform", default="", help="Platform string (with --pair).")
    parser.add_argument("--app-version", default=BRIDGE_VERSION, help="Bridge version (with --pair).")
    parser.add_argument("--poll", action="store_true", help="Run the poll loop.")
    parser.add_argument("--heartbeat", action="store_true", help="Send one heartbeat and exit.")
    parser.add_argument("--status", action="store_true", help="Send one live-status report and exit.")
    parser.add_argument("--send", action="store_true",
                        help="Send one command to a phone/tablet and exit "
                             "(reverse direction; needs --to and --type).")
    parser.add_argument("--to", default="",
                        help="Target device for --send: a device id (UUID, e.g. "
                             "550e8400-e29b-41d4-a716-446655440000) or a device name "
                             "(e.g. \"My Phone\"). A UUID value is sent as device_id, "
                             "anything else as device_name.")
    parser.add_argument("--args", default="{}",
                        help="JSON object of arguments for --send (default {}).")
    parser.add_argument("--interval", type=int, default=5, help="Poll interval in seconds (min 5).")
    args = parser.parse_args(argv)

    global CONFIG_PATH
    if args.config:
        CONFIG_PATH = Path(args.config).expanduser()
    cfg = load_config()
    base_url = args.base_url or cfg.get("base_url") or DEFAULT_BASE_URL
    workspace = Path(args.workspace).expanduser() if args.workspace else Path.home() / "JarvisBridge"

    if args.pair:
        if args.type not in DEVICE_TYPES:
            print(f"--pair --type must be one of: {', '.join(DEVICE_TYPES)}.",
                  file=sys.stderr)
            return 2
        if not args.code or not args.name:
            print("Pairing needs --code <6-digit code> and --name <device name>.", file=sys.stderr)
            return 2
        do_pair(base_url, args.code, args.name, args.type, args.platform, args.app_version)
        return 0

    device_id = cfg.get("device_id", "")
    secret = cfg.get("device_secret", "")
    if not device_id or not secret:
        print("This laptop is not paired yet. Run --pair first:\n"
              "  python jarvis_bridge.py --pair --code 123456 --name \"My Laptop\"",
              file=sys.stderr)
        return 2
    if args.send:
        # --send does its one send and exits; it never falls through
        # to the poll loop, even if --poll was also given.
        if not args.to:
            print("--send needs --to <device id or name>.", file=sys.stderr)
            return 2
        if args.type not in PHONE_COMMAND_TYPES:
            print(f"--send --type must be one of: {', '.join(PHONE_COMMAND_TYPES)}.",
                  file=sys.stderr)
            return 2
        try:
            send_args = json.loads(args.args)
        except json.JSONDecodeError as exc:
            print(f"--args is not valid JSON: {exc}", file=sys.stderr)
            return 2
        if not isinstance(send_args, dict):
            print("--args must be a JSON object, e.g. '{\"title\": \"Call Amma\"}'.",
                  file=sys.stderr)
            return 2
        return do_send(base_url, device_id, secret, args.to, args.type, send_args)
    if args.heartbeat:
        do_heartbeat(base_url, device_id, secret)
        return 0
    if args.status:
        try:
            do_status(base_url, device_id, secret, workspace)
        except RuntimeError as exc:
            print(f"Live status failed: {exc}", file=sys.stderr)
            return 1
        return 0
    # Default action is the poll loop.
    try:
        do_poll(base_url, device_id, secret, args.interval, workspace)
    except KeyboardInterrupt:
        _log("Bridge stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Piece 12 — bridge device controls (volume, brightness, Wi-Fi status).

Loads bridge/jarvis_bridge.py as a standalone module via importlib (it is
a standalone script, not a package — never imported as bridge.jarvis_bridge).
OS paths are simulated by patching sys.platform / os.name at call time,
plus subprocess.Popen, ctypes and temp sysfs trees.
"""
import ctypes
import importlib.util
import json
import os
import re
import sys
import types
from pathlib import Path
from unittest import mock

import pytest

BRIDGE_PATH = Path(__file__).resolve().parents[2] / "bridge" / "jarvis_bridge.py"


def _load_bridge():
    spec = importlib.util.spec_from_file_location(
        "jarvis_bridge_piece12", BRIDGE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bridge = _load_bridge()

NEW_COMMANDS = {
    "get_volume", "set_volume", "mute_volume", "unmute_volume",
    "get_brightness", "set_brightness", "get_wifi_status",
}


@pytest.fixture(autouse=True)
def _reset_mute_memory():
    bridge._remembered_volume_level = None
    yield
    bridge._remembered_volume_level = None


@pytest.fixture
def on_windows():
    with mock.patch.object(os, "name", "nt"), \
            mock.patch.object(sys, "platform", "win32"):
        yield


@pytest.fixture
def on_macos():
    with mock.patch.object(os, "name", "posix"), \
            mock.patch.object(sys, "platform", "darwin"):
        yield


@pytest.fixture
def on_linux():
    with mock.patch.object(os, "name", "posix"), \
            mock.patch.object(sys, "platform", "linux"):
        yield


class FakeProc:
    """Minimal stand-in for a subprocess.Popen result."""

    def __init__(self, returncode=0, stdout=""):
        self.returncode = returncode
        self._stdout = stdout

    def communicate(self, timeout=None):
        return (self._stdout, "")


def _assert_fixed_call(kwargs):
    assert kwargs.get("shell") is False, "bridge must use shell=False"


# --- allowlist / version ---------------------------------------------------

def test_new_commands_in_allowlist_and_version_bumped():
    assert NEW_COMMANDS <= set(bridge.ALLOWED_COMMANDS)
    assert bridge.BRIDGE_VERSION == "bridge-1.2"
    text = BRIDGE_PATH.read_text(encoding="utf-8")
    assert "bridge-1.1" not in text
    assert "bridge-1.2" in text


def test_unknown_command_refused(tmp_path):
    res = bridge.execute_command("explode", {}, tmp_path)
    assert res["status"] == "failed"
    assert "not in the bridge allowlist" in res["error"]
    res = bridge.execute_command("toggle_wifi", {}, tmp_path)
    assert res["status"] == "failed"
    res = bridge.execute_command("set_wifi", {}, tmp_path)
    assert res["status"] == "failed"


def test_validate_level():
    assert bridge._validate_level({"level": 0}) == (0, None)
    assert bridge._validate_level({"level": 100}) == (100, None)
    assert bridge._validate_level({"level": "50"}) == (50, None)
    for bad in ({"level": 101}, {"level": -1}, {"level": "abc"},
                {"level": None}, {}, {"level": True}, {"level": 4.5}):
        level, err = bridge._validate_level(bad)
        assert level is None and err, bad


def test_set_commands_reject_bad_level_bridge_side(tmp_path, on_linux):
    with mock.patch.object(bridge.subprocess, "Popen") as popen:
        for ctype, args in (("set_volume", {"level": 150}),
                            ("set_volume", {}),
                            ("set_brightness", {"level": -1}),
                            ("set_brightness", {"level": "loud"})):
            res = bridge.execute_command(ctype, args, tmp_path)
            assert res["status"] == "failed", (ctype, args)
        popen.assert_not_called()


# --- Linux volume: pactl, then amixer fallback ------------------------------

class PactlStub:
    """Stateful pactl + nmcli stub (Linux)."""

    def __init__(self, volume=40, muted=False, wifi_lines=None):
        self.volume = volume
        self.muted = muted
        self.wifi_lines = wifi_lines
        self.calls = []

    def __call__(self, argv, **kwargs):
        # Unknown binaries (e.g. stdlib platform.platform() running
        # `uname` inside collect_live_status) are not bridge commands:
        # refuse them without the shell=False assertion, which only
        # applies to commands the bridge itself issues.
        if argv[0] not in ("pactl", "nmcli"):
            raise FileNotFoundError(argv[0])
        _assert_fixed_call(kwargs)
        self.calls.append(list(argv))
        if argv[0] == "pactl":
            if "get-sink-volume" in argv:
                return FakeProc(0, "Volume: front-left: 26214 /  "
                                f"{self.volume}% / -23.77 dB,   front-right: "
                                f"26214 /  {self.volume}% / -23.77 dB\n")
            if "get-sink-mute" in argv:
                return FakeProc(0, "Mute: yes\n" if self.muted else "Mute: no\n")
            if "set-sink-volume" in argv:
                self.volume = int(argv[-1].rstrip("%"))
                return FakeProc(0, "")
            if "set-sink-mute" in argv:
                self.muted = argv[-1] == "1"
                return FakeProc(0, "")
        if argv[0] == "nmcli":
            if self.wifi_lines is None:
                raise FileNotFoundError("nmcli")
            return FakeProc(0, self.wifi_lines)
        raise FileNotFoundError(argv[0])


def test_linux_volume_pactl_happy_path(tmp_path, on_linux):
    stub = PactlStub(volume=40, muted=False)
    with mock.patch.object(bridge.subprocess, "Popen", stub):
        res = bridge.execute_command("get_volume", {}, tmp_path)
        assert res == {"status": "succeeded",
                       "output": json.dumps({"volume_percent": 40, "muted": False})}
        res = bridge.execute_command("set_volume", {"level": 55}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 55, "muted": False}
        res = bridge.execute_command("mute_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 55, "muted": True}
        res = bridge.execute_command("get_volume", {}, tmp_path)
        assert json.loads(res["output"])["muted"] is True
        res = bridge.execute_command("unmute_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 55, "muted": False}


class AmixerStub:
    """Stateful amixer stub; pactl is absent."""

    def __init__(self, volume=70, muted=False):
        self.volume = volume
        self.muted = muted

    def __call__(self, argv, **kwargs):
        _assert_fixed_call(kwargs)
        if argv[0] == "pactl":
            raise FileNotFoundError("pactl")
        if argv[0] == "amixer":
            if argv[1:3] == ["get", "Master"]:
                state = "[off]" if self.muted else "[on]"
                return FakeProc(0, "Simple mixer control 'Master',0\n"
                                f"  Mono: Playback 70 [{self.volume}%] {state}\n")
            if argv[1:3] == ["set", "Master"]:
                if argv[3].endswith("%"):
                    self.volume = int(argv[3].rstrip("%"))
                elif argv[3] == "mute":
                    self.muted = True
                elif argv[3] == "unmute":
                    self.muted = False
                return FakeProc(0, "")
        raise FileNotFoundError(argv[0])


def test_linux_volume_amixer_fallback(tmp_path, on_linux):
    stub = AmixerStub(volume=70, muted=False)
    with mock.patch.object(bridge.subprocess, "Popen", stub):
        res = bridge.execute_command("get_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 70, "muted": False}
        res = bridge.execute_command("set_volume", {"level": 33}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 33, "muted": False}
        res = bridge.execute_command("mute_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 33, "muted": True}


def test_linux_volume_neither_tool_available(tmp_path, on_linux):
    def _popen(argv, **kwargs):
        _assert_fixed_call(kwargs)
        raise FileNotFoundError(argv[0])

    with mock.patch.object(bridge.subprocess, "Popen", _popen):
        for ctype in ("get_volume", "set_volume", "mute_volume", "unmute_volume"):
            res = bridge.execute_command(
                ctype, {"level": 50} if ctype == "set_volume" else {}, tmp_path)
            assert res["status"] == "failed", ctype
            assert "not available" in res["error"].lower(), res
            assert "fake" not in json.dumps(res).lower()


# --- macOS volume: osascript -------------------------------------------------

class MacAudioStub:
    """Stateful osascript stub."""

    def __init__(self, volume=63, muted=False):
        self.volume = volume
        self.muted = muted
        self.calls = []

    def __call__(self, argv, **kwargs):
        _assert_fixed_call(kwargs)
        assert argv[0] == "osascript"
        self.calls.append(list(argv))
        script = argv[2]
        if script.startswith("output volume"):
            return FakeProc(0, f"{self.volume}\n")
        if script.startswith("output muted"):
            return FakeProc(0, "true\n" if self.muted else "false\n")
        if script.startswith("set volume output volume"):
            self.volume = int(script.rsplit(" ", 1)[1])
            return FakeProc(0, "")
        if script == "set volume with output muted":
            self.muted = True
            return FakeProc(0, "")
        if script == "set volume without output muted":
            self.muted = False
            return FakeProc(0, "")
        raise AssertionError(f"unexpected osascript: {script}")


def test_macos_volume_happy_path(tmp_path, on_macos):
    stub = MacAudioStub(volume=63, muted=False)
    with mock.patch.object(bridge.subprocess, "Popen", stub):
        res = bridge.execute_command("get_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 63, "muted": False}
        res = bridge.execute_command("set_volume", {"level": 20}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 20, "muted": False}
        res = bridge.execute_command("mute_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 20, "muted": True}
        res = bridge.execute_command("unmute_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 20, "muted": False}


def test_macos_volume_osascript_missing(tmp_path, on_macos):
    def _popen(argv, **kwargs):
        raise FileNotFoundError("osascript")

    with mock.patch.object(bridge.subprocess, "Popen", _popen):
        res = bridge.execute_command("get_volume", {}, tmp_path)
        assert res["status"] == "failed"
        assert "not available" in res["error"].lower()


# --- Windows volume: ctypes winmm --------------------------------------------

class FakeWinMM:
    """Stateful waveOut stub: volume is a 0-100 level, both channels."""

    def __init__(self, level=50):
        self.level = level
        self.set_calls = []

    def waveOutGetVolume(self, dev, ref):
        step = self.level * 0xFFFF // 100
        ref.value = step | (step << 16)
        return 0

    def waveOutSetVolume(self, dev, value):
        self.set_calls.append(value)
        self.level = round((value & 0xFFFF) / 0xFFFF * 100)
        return 0


def _fake_ctypes(winmm):
    return types.SimpleNamespace(
        windll=types.SimpleNamespace(winmm=winmm),
        c_uint32=ctypes.c_uint32,
        byref=lambda x: x,
    )


def test_windows_volume_mute_remembers_and_restores(tmp_path, on_windows):
    winmm = FakeWinMM(level=50)
    with mock.patch.object(bridge, "ctypes", _fake_ctypes(winmm)):
        res = bridge.execute_command("get_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 50, "muted": False}
        res = bridge.execute_command("set_volume", {"level": 30}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 30, "muted": False}
        assert winmm.set_calls[-1] == 0x4CCC4CCC  # 30% on both channels
        res = bridge.execute_command("mute_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 0, "muted": True}
        assert winmm.set_calls[-1] == 0
        res = bridge.execute_command("get_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 0, "muted": True}
        res = bridge.execute_command("unmute_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 30, "muted": False}


def test_windows_volume_unmute_with_nothing_remembered_restores_50(tmp_path, on_windows):
    winmm = FakeWinMM(level=80)
    with mock.patch.object(bridge, "ctypes", _fake_ctypes(winmm)):
        res = bridge.execute_command("unmute_volume", {}, tmp_path)
        assert json.loads(res["output"]) == {"volume_percent": 50, "muted": False}


def test_windows_volume_winmm_failure_is_not_available(tmp_path, on_windows):
    winmm = mock.Mock()
    winmm.waveOutGetVolume.return_value = 1  # MMSYSERR_ERROR
    with mock.patch.object(bridge, "ctypes", _fake_ctypes(winmm)):
        res = bridge.execute_command("get_volume", {}, tmp_path)
        assert res["status"] == "failed"
        assert "not available" in res["error"].lower()


# --- Brightness -----------------------------------------------------------------

def test_brightness_macos_not_available(tmp_path, on_macos):
    for ctype, args in (("get_brightness", {}), ("set_brightness", {"level": 80})):
        res = bridge.execute_command(ctype, args, tmp_path)
        assert res["status"] == "failed", ctype
        assert "macOS" in res["error"]
        assert "no built-in brightness control" in res["error"]


def _powershell_stub(state):
    def _popen(argv, **kwargs):
        _assert_fixed_call(kwargs)
        assert argv[0] == "powershell"
        assert argv[1:3] == ["-NoProfile", "-Command"]
        script = argv[3]
        if "WmiSetBrightness" in script:
            m = re.search(r"WmiSetBrightness\(1,\s*(\d+)\)", script)
            assert m, script
            state["brightness"] = int(m.group(1))
            return FakeProc(0, "")
        if "WmiMonitorBrightness).CurrentBrightness" in script:
            return FakeProc(0, f"{state['brightness']}\n")
        raise AssertionError(f"unexpected powershell script: {script}")

    return _popen


def test_windows_brightness_happy_path(tmp_path, on_windows):
    state = {"brightness": 80}
    with mock.patch.object(bridge.subprocess, "Popen", _powershell_stub(state)):
        res = bridge.execute_command("get_brightness", {}, tmp_path)
        assert json.loads(res["output"]) == {"brightness_percent": 80}
        res = bridge.execute_command("set_brightness", {"level": 42}, tmp_path)
        assert json.loads(res["output"]) == {"brightness_percent": 42}


def test_windows_brightness_wmi_failure(tmp_path, on_windows):
    def _popen(argv, **kwargs):
        return FakeProc(1, "")

    with mock.patch.object(bridge.subprocess, "Popen", _popen):
        res = bridge.execute_command("get_brightness", {}, tmp_path)
        assert res["status"] == "failed"
        assert "not available" in res["error"].lower()


def _make_backlight(root, name="intel_backlight", brightness=400, max_brightness=1000):
    dev = root / name
    dev.mkdir(parents=True)
    (dev / "brightness").write_text(str(brightness))
    (dev / "max_brightness").write_text(str(max_brightness))
    return dev


def test_linux_brightness_sysfs_happy_path(tmp_path, on_linux):
    backlight = tmp_path / "backlight"
    _make_backlight(backlight, brightness=400, max_brightness=1000)
    payload, err = bridge._linux_brightness_get(str(backlight))
    assert err is None
    assert payload == {"brightness_percent": 40}
    payload, err = bridge._linux_brightness_set(75, str(backlight))
    assert err is None
    assert payload == {"brightness_percent": 75}
    assert (backlight / "intel_backlight" / "brightness").read_text() == "750"


def test_linux_brightness_no_backlight_device(tmp_path, on_linux):
    payload, err = bridge._linux_brightness_get(str(tmp_path / "empty"))
    assert payload is None
    assert "no readable backlight device" in err
    payload, err = bridge._linux_brightness_set(50, str(tmp_path / "empty"))
    assert payload is None
    assert "no backlight device" in err


def test_linux_brightness_unwritable_mentions_permissions(tmp_path, on_linux):
    backlight = tmp_path / "backlight"
    _make_backlight(backlight, brightness=400, max_brightness=1000)
    with mock.patch.object(Path, "write_text",
                           side_effect=PermissionError("denied")):
        payload, err = bridge._linux_brightness_set(50, str(backlight))
    assert payload is None
    assert "permission denied" in err.lower()


def test_linux_brightness_via_execute_command_uses_real_sysfs(tmp_path, on_linux):
    # execute_command uses the real /sys/class/backlight: on a machine
    # without one it must fail honestly, never fake a value.
    res = bridge.execute_command("get_brightness", {}, tmp_path)
    if Path("/sys/class/backlight").is_dir() and any(
            Path("/sys/class/backlight").iterdir()):
        assert res["status"] == "succeeded"
    else:
        assert res["status"] == "failed"
        assert "not available" in res["error"].lower()


# --- Wi-Fi (read-only) ------------------------------------------------------------

NETSH_CONNECTED = (
    "There is 1 interface on the system:\n\n"
    "    Name                   : Wi-Fi\n"
    "    Description            : Intel(R) Wi-Fi 6 AX201\n"
    "    GUID                   : 00000000-0000-0000-0000-000000000000\n"
    "    Physical address       : aa:bb:cc:dd:ee:ff\n"
    "    State                  : connected\n"
    "    SSID                   : HomeNet\n"
    "    BSSID                  : 11:22:33:44:55:66\n"
    "    Network type           : Infrastructure\n"
    "    Radio type             : 802.11ac\n"
    "    Authentication         : WPA2-Personal\n"
    "    Cipher                 : CCMP\n"
    "    Connection mode        : Auto Connect\n"
    "    Channel                : 36\n"
    "    Receive rate (Mbps)    : 866.7\n"
    "    Transmit rate (Mbps)   : 866.7\n"
    "    Signal                 : 80%\n"
    "    Profile                : HomeNet\n"
)

NETSH_DISCONNECTED = NETSH_CONNECTED.replace(
    "    State                  : connected\n",
    "    State                  : disconnected\n")


def _netsh_stub(output):
    def _popen(argv, **kwargs):
        _assert_fixed_call(kwargs)
        assert argv == ["netsh", "wlan", "show", "interfaces"]
        return FakeProc(0, output)

    return _popen


def test_windows_wifi_connected_and_disconnected(tmp_path, on_windows):
    with mock.patch.object(bridge.subprocess, "Popen", _netsh_stub(NETSH_CONNECTED)):
        res = bridge.execute_command("get_wifi_status", {}, tmp_path)
        assert json.loads(res["output"]) == {
            "connected": True, "ssid": "HomeNet", "signal_percent": 80}
    with mock.patch.object(bridge.subprocess, "Popen", _netsh_stub(NETSH_DISCONNECTED)):
        res = bridge.execute_command("get_wifi_status", {}, tmp_path)
        assert json.loads(res["output"]) == {
            "connected": False, "ssid": None, "signal_percent": None}


def test_windows_wifi_netsh_missing(tmp_path, on_windows):
    def _popen(argv, **kwargs):
        raise FileNotFoundError("netsh")

    with mock.patch.object(bridge.subprocess, "Popen", _popen):
        res = bridge.execute_command("get_wifi_status", {}, tmp_path)
        assert res["status"] == "failed"
        assert "not available" in res["error"].lower()


AIRPORT_CONNECTED = (
    "     agrCtlRSSI: -60\n"
    "     agrCtlNoise: -90\n"
    "            state: running\n"
    "         op mode: station\n"
    "      lastTxRate: 866\n"
    "         maxRate: 866\n"
    "lastAssocStatus: 0\n"
    "    802.11 auth: open\n"
    "      link auth: wpa2-psk\n"
    "          BSSID: 11:22:33:44:55:66\n"
    "           SSID: HomeNet\n"
    "            MCS: 9\n"
    "        channel: 36\n"
    "     agrCtlSSID: HomeNet\n"
)


def _airport_stub(output=None, networksetup_output=None):
    def _popen(argv, **kwargs):
        _assert_fixed_call(kwargs)
        if argv[0].endswith("/airport"):
            if output is None:
                raise FileNotFoundError("airport")
            return FakeProc(0, output)
        if argv[0] == "networksetup":
            assert argv[1:] == ["-getairportnetwork", "en0"]
            if networksetup_output is None:
                raise FileNotFoundError("networksetup")
            return FakeProc(0, networksetup_output)
        raise FileNotFoundError(argv[0])

    return _popen


def test_macos_wifi_airport_rssi_to_percent(tmp_path, on_macos):
    # -60 dBm -> 2 * (-60 + 100) = 80%.
    with mock.patch.object(bridge.subprocess, "Popen",
                           _airport_stub(AIRPORT_CONNECTED)):
        res = bridge.execute_command("get_wifi_status", {}, tmp_path)
        assert json.loads(res["output"]) == {
            "connected": True, "ssid": "HomeNet", "signal_percent": 80}


def test_macos_wifi_networksetup_fallback(tmp_path, on_macos):
    with mock.patch.object(
            bridge.subprocess, "Popen",
            _airport_stub(None, "Current Wi-Fi Network: CafeWifi\n")):
        res = bridge.execute_command("get_wifi_status", {}, tmp_path)
        assert json.loads(res["output"]) == {
            "connected": True, "ssid": "CafeWifi", "signal_percent": None}
    with mock.patch.object(
            bridge.subprocess, "Popen",
            _airport_stub(None, "You are not associated with an AirPort network.\n")):
        res = bridge.execute_command("get_wifi_status", {}, tmp_path)
        assert json.loads(res["output"]) == {
            "connected": False, "ssid": None, "signal_percent": None}


def test_macos_wifi_both_tools_missing(tmp_path, on_macos):
    with mock.patch.object(bridge.subprocess, "Popen",
                           _airport_stub(None, None)):
        res = bridge.execute_command("get_wifi_status", {}, tmp_path)
        assert res["status"] == "failed"
        assert "not available" in res["error"].lower()


def test_linux_wifi_nmcli_happy_path(tmp_path, on_linux):
    stub = PactlStub(wifi_lines="yes:HomeNet:72\nno:Neighbour:40\n")
    with mock.patch.object(bridge.subprocess, "Popen", stub):
        res = bridge.execute_command("get_wifi_status", {}, tmp_path)
        assert json.loads(res["output"]) == {
            "connected": True, "ssid": "HomeNet", "signal_percent": 72}


def test_linux_wifi_nmcli_no_active_network(tmp_path, on_linux):
    stub = PactlStub(wifi_lines="no:Neighbour:40\n")
    with mock.patch.object(bridge.subprocess, "Popen", stub):
        res = bridge.execute_command("get_wifi_status", {}, tmp_path)
        assert json.loads(res["output"]) == {
            "connected": False, "ssid": None, "signal_percent": None}


def test_linux_wifi_proc_wireless_fallback(tmp_path, on_linux):
    proc = tmp_path / "wireless"
    proc.write_text(
        "Inter-| sta-|   Quality        |   Discarded packets               | Missed | WE\n"
        " face | tus | link level noise |  nwid  crypt   frag  retry   misc | beacon | 22\n"
        " wlan0: 0000   35.  -70.  -256        0      0      0      0      0        0\n")

    def _popen(argv, **kwargs):
        _assert_fixed_call(kwargs)
        if argv[0] == "nmcli":
            raise FileNotFoundError("nmcli")
        if argv[0] == "iwgetid":
            return FakeProc(0, "CafeWifi\n")
        raise FileNotFoundError(argv[0])

    with mock.patch.object(bridge.subprocess, "Popen", _popen):
        # 35/70 link quality -> 50%.
        payload, err = bridge._linux_wifi_status(str(proc))
        assert err is None
        assert payload == {"connected": True, "ssid": "CafeWifi",
                           "signal_percent": 50}


def test_linux_wifi_no_source_available(tmp_path, on_linux):
    def _popen(argv, **kwargs):
        raise FileNotFoundError(argv[0])

    with mock.patch.object(bridge.subprocess, "Popen", _popen):
        payload, err = bridge._linux_wifi_status(str(tmp_path / "no-such-file"))
        assert payload is None
        assert "not available" in err.lower()


# --- Live status -------------------------------------------------------------------

def test_live_status_carries_control_values(tmp_path, on_linux):
    stub = PactlStub(volume=40, muted=False,
                     wifi_lines="yes:HomeNet:72\n")
    with mock.patch.object(bridge.subprocess, "Popen", stub), \
            mock.patch.object(bridge, "_get_brightness",
                              return_value=({"brightness_percent": 70}, None)):
        status = bridge.collect_live_status(tmp_path)
    assert status["volume_percent"] == 40
    assert status["volume_muted"] is False
    assert status["brightness_percent"] == 70
    assert status["wifi"] == {"connected": True, "ssid": "HomeNet",
                              "signal_percent": 72}
    assert status["bridge_version"] == "bridge-1.2"


def test_live_status_nulls_when_unavailable_and_never_raises(tmp_path, on_linux):
    def _popen(argv, **kwargs):
        raise FileNotFoundError(argv[0])

    with mock.patch.object(bridge.subprocess, "Popen", _popen), \
            mock.patch.object(bridge, "_get_brightness",
                              side_effect=RuntimeError("boom")), \
            mock.patch.object(bridge, "_get_wifi_status",
                              side_effect=RuntimeError("boom")):
        status = bridge.collect_live_status(tmp_path)
    assert status["volume_percent"] is None
    assert status["volume_muted"] is None
    assert status["brightness_percent"] is None
    assert status["wifi"] is None


def test_live_status_helpers_never_raise():
    with mock.patch.object(bridge, "_get_volume",
                           side_effect=RuntimeError("boom")), \
            mock.patch.object(bridge, "_get_brightness",
                              side_effect=RuntimeError("boom")), \
            mock.patch.object(bridge, "_get_wifi_status",
                              side_effect=RuntimeError("boom")):
        assert bridge._safe_get_volume() is None
        assert bridge._safe_get_brightness() is None
        assert bridge._safe_get_wifi() is None


def test_format_live_status_shows_controls():
    status = {"bridge_version": "bridge-1.2", "platform": "Linux",
              "battery_percent": None, "memory_percent": None,
              "storage_free_bytes": None, "processes": [],
              "workspace_files": 3, "volume_percent": 40,
              "volume_muted": True, "brightness_percent": 70,
              "wifi": {"connected": True, "ssid": "HomeNet",
                       "signal_percent": 72}}
    text = bridge._format_live_status(status)
    assert "Volume: 40% (muted)" in text
    assert "Brightness: 70%" in text
    assert 'Wi-Fi: connected to "HomeNet" (72% signal)' in text

    status.update({"volume_percent": None, "brightness_percent": None,
                   "wifi": None})
    text = bridge._format_live_status(status)
    assert "Volume: not available" in text
    assert "Brightness: not available" in text
    assert "Wi-Fi: not available" in text

    status["wifi"] = {"connected": False, "ssid": None, "signal_percent": None}
    assert "Wi-Fi: not connected" in bridge._format_live_status(status)


def test_run_fixed_uses_shell_false_and_reports_failures(tmp_path):
    seen = {}

    def _popen(argv, **kwargs):
        seen.update(kwargs)
        return FakeProc(1, "")

    with mock.patch.object(bridge.subprocess, "Popen", _popen):
        out, err = bridge._run_fixed(["true"])
        assert out is None and "code 1" in err
        assert seen.get("shell") is False

    def _missing(argv, **kwargs):
        raise FileNotFoundError("nope")

    with mock.patch.object(bridge.subprocess, "Popen", _missing):
        out, err = bridge._run_fixed(["nope"])
        assert out is None and "not found" in err

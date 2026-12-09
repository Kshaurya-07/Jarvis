# Jarvis Laptop Bridge — Universal Phase 1 + Phase 2 + Piece 12 (reference client)

A small Python client that runs on your laptop, polls Jarvis for commands
you send from the Companion on your phone, runs them locally, and reports
the results back — and, since Phase 2, can also **send commands the other
way, from the laptop to your phone**. Since Piece 12 it can also report
and change **volume and brightness** and report **Wi-Fi status**.
**Stdlib only** — no packages to install, just Python 3.10+.

This bridge is a **reference client, not part of the Vercel deployment**:
it lives in `bridge/` at the repo root, never under `backend/app/`, so the
serverless app never imports it.

## How pairing works

1. On your phone, open the Jarvis Companion → **Devices** → **Pair a device**.
   You get a **6-digit code**, valid for 5 minutes. Generating a new code
   invalidates the old one.
2. On your laptop, run:
   ```bash
   python jarvis_bridge.py --pair --code 123456 --name "My Laptop" --type laptop
   ```
   The bridge exchanges the code for a **device secret**, saves
   `{device_id, device_secret, base_url}` to `~/.jarvis_bridge.json`
   (mode `0600`), and **never prints the secret**.
3. Back in the Companion → **Devices**, approve the new device
   (it starts as `pending`). Until you approve it, the bridge can
   heartbeat but cannot receive commands — polling returns `403
   device_not_approved`.
4. Start the poll loop:
   ```bash
   python jarvis_bridge.py --poll
   ```
   It polls `GET /api/devices/commands/pending` (at least every 5 s),
   runs each claimed command, and reports the result with
   `POST /api/devices/commands/{id}/result`.

To stop pairing a laptop, delete it in the Companion → **Devices**.
Its secret stops working immediately and its open commands are cancelled.
To re-pair, delete the config file (`~/.jarvis_bridge.json`) and pair again.

## What the bridge can (and cannot) do

The bridge executes **only** the allowlist (Phase 1 commands plus the
Piece 12 device controls — 16 commands in total), through a fixed
handler dict — there is no shell, no `eval`/`exec`, and no free-form
command string from the server:

| Command | What it does on the laptop |
| --- | --- |
| `ping` | Replies `succeeded` immediately (connectivity check). |
| `get_battery_status` | Battery % / charging (needs `psutil`, else reports "not available"). |
| `get_storage_status` | Disk total/used/free. |
| `get_memory_status` | RAM total/available/used (needs `psutil`, else "not available"). |
| `list_files` | Lists files in the bridge workspace (default `~/JarvisBridge`). |
| `read_text_file` | Reads one text file inside the workspace. |
| `create_note` | Writes a `.md` note into the workspace. |
| `open_application` | Launches one of `notepad`, `calculator`, `paint`, `explorer`, `cmd` — with `shell=False` and no arguments. |
| `capture_screenshot` | Saves a PNG into the workspace (needs Pillow, else "not available"). |
| `get_volume` | Current volume % and muted state (see Device controls below). |
| `set_volume` | Sets the volume to a level 0–100 (also unmutes). |
| `mute_volume` | Mutes. On Windows, remembers the level so unmute can restore it. |
| `unmute_volume` | Unmutes (on Windows, restores the remembered level, or 50 if none). |
| `get_brightness` | Current screen brightness % (not available on macOS). |
| `set_brightness` | Sets the screen brightness to a level 0–100 (not available on macOS). |
| `get_wifi_status` | Wi-Fi connection state: connected, SSID, signal % (**read-only**). |

File commands are **sandboxed to the workspace dir** (`--workspace` to
change it): paths outside it are refused.

**Confirmation-gated commands** — `create_note`, `open_application`,
`capture_screenshot` — only run after **you approve that exact command**
in the Companion. The server never delivers an unapproved gated command,
and one approval covers exactly one command.

**Not in v1:** arbitrary shell/Python, remote deletion, browser control.
If the server ever sent anything outside the allowlist, the bridge would
refuse it and report a failure.

## Device controls (Piece 12 — volume, brightness, Wi-Fi)

`set_volume` / `set_brightness` take `{"level": <int 0–100>}`; every
other control command takes `{}`. The bridge validates the level
itself (integer, 0–100) before doing anything, and a read or set that
cannot be performed fails with a plain "not available" message — it
never invents a value. All control commands use a fixed binary with
fixed arguments and `shell=False`; the only interpolated value is the
validated level, passed as a separate argument wherever possible
(it is embedded in a fixed AppleScript / PowerShell script string on
macOS / Windows, because those tools take the script as one argument).

### Volume

| OS | How it works |
| --- | --- |
| Windows | Legacy wave-out API (`waveOutGetVolume` / `waveOutSetVolume`, left + right together). **Honest limitation: this is the legacy wave-out master volume, not the per-app Core Audio endpoint volume**, so it may not match the volume slider for a single app. Mute sets the level to 0 and remembers the previous level in the bridge process; unmute restores it (50 if nothing was remembered, e.g. after a bridge restart). |
| macOS | `osascript` volume settings: `output volume` / `output muted`, `set volume output volume N`, `set volume with/without output muted`. |
| Linux | `pactl` on the default sink first (`get/set-sink-volume`, `get/set-sink-mute`), `amixer` (`Master`) as fallback. If neither tool exists, the command fails with "not available". |

### Brightness

| OS | How it works |
| --- | --- |
| Windows | PowerShell WMI: `WmiMonitorBrightness.CurrentBrightness` to read, `WmiMonitorBrightnessMethods.WmiSetBrightness(1, N)` to set. Fails with "not available" on a desktop with no built-in display / missing WMI class. |
| macOS | **Not available** — macOS has no built-in command-line brightness control, so both commands fail honestly instead of faking it. |
| Linux | sysfs `/sys/class/backlight/*`: reads `brightness` + `max_brightness` from the first backlight device that has both; sets by writing to the `brightness` file. **Writing usually needs root** — if the file is not writable the command fails and says so (try running the bridge with `sudo`). |

### Wi-Fi — read-only, deliberately no toggle

`get_wifi_status` reports `{"connected": bool, "ssid": str|null,
"signal_percent": int 0–100|null}`:

| OS | How it works |
| --- | --- |
| Windows | `netsh wlan show interfaces` (SSID, Signal %, State). |
| macOS | `airport -I` (`agrCtlSSID`, `agrCtlRSSI` → % via the standard `2 × (rssi + 100)` approximation, clamped 0–100); falls back to `networksetup -getairportnetwork en0` for the SSID only (no signal) if `airport` is missing. |
| Linux | `nmcli -t -f ACTIVE,SSID,SIGNAL dev wifi` (the `ACTIVE:yes` line); if `nmcli` is missing, `/proc/net/wireless` link quality (out of 70, scaled to %) + `iwgetid -r` for the SSID. |

There is **no Wi-Fi toggle on purpose**: turning Wi-Fi off could drop
the bridge's own connection to Jarvis, leaving the laptop unreachable
until someone turns it back on by hand. Status only.

### Live status

Since bridge-1.2 the live-status snapshot (`--status`, and the periodic
report while polling) also carries `volume_percent` (int 0–100 or
null), `volume_muted` (bool or null), `brightness_percent` (int 0–100
or null) and `wifi` (null, or the same object as `get_wifi_status`).
Each read is one quick call; a slow or failed read becomes null and
never slows the poll loop or breaks the snapshot.

Optional extras (only if you want live status): `pip install psutil
pillow`. Without them the bridge still runs — battery/memory/screenshot
just report a clear "not available" failure instead of faking a result.

## Sending commands to the phone (Phase 2 — reverse direction)

The bridge can also send a command **from the laptop to a phone/tablet**.
This needs the same paired config (`~/.jarvis_bridge.json`) as polling —
run `--pair` first if you have not.

```bash
# Set a reminder on the phone (gated: waits for approval on the phone)
python jarvis_bridge.py --send --to "My Phone" --type create_reminder \
    --args '{"title": "Call Amma", "due_time": "today 6pm"}'

# Show a notification on the phone
python jarvis_bridge.py --send --to "My Phone" --type show_notification \
    --args '{"title": "Build finished", "body": "Jarvis Piece 10 is live."}'

# Ping the phone, by device id instead of by name
python jarvis_bridge.py --send --to 550e8400-e29b-41d4-a716-446655440000 --type ping

# Open a view in the Companion
python jarvis_bridge.py --send --to "My Phone" --type open_view \
    --args '{"view": "reminders"}'
```

`--to` takes a device id **or** a device name: a value in UUID form
(`8-4-4-4-12` hex) is sent as `device_id`, anything else as
`device_name`. `--type` must be one of `ping`, `create_reminder`,
`show_notification`, `open_view`. `--args` is a JSON object (default `{}`).

On success the bridge prints the created command's id, type, target and
status. If the status is `pending_confirmation`, the command is **waiting
for approval on the phone** — approve it in the Companion (Devices) for
it to run. `--send` does its one send and exits; it never starts the
poll loop.

### What the phone can (and cannot) do

The phone runs only its own small allowlist — the same four types above:

| Command | What it does on the phone |
| --- | --- |
| `ping` | Replies `succeeded` immediately (connectivity check). |
| `create_reminder` | Creates a reminder. **Gated** — runs only after you approve that exact command on the phone. |
| `show_notification` | Shows a notification. |
| `open_view` | Opens a view in the Companion (e.g. `reminders`). |

**It cannot:** launch native apps, change system settings (Wi-Fi,
volume, brightness), or send SMS/calls. If the server ever received
anything outside the allowlist, it would refuse it — the bridge checks
the type client-side too, but the server is the authority.

## Commands

```bash
python jarvis_bridge.py --pair --code 123456 --name "My Laptop" --type laptop
python jarvis_bridge.py --poll [--interval 5] [--base-url https://jarvis-kumar-shaurya.vercel.app]
python jarvis_bridge.py --heartbeat        # one-off last-seen refresh
python jarvis_bridge.py --poll --workspace ~/Documents/JarvisBridge
python jarvis_bridge.py --send --to "My Phone" --type ping   # send one command to the phone
```

Config: `~/.jarvis_bridge.json` (or `--config <path>`). Keep it private —
it holds the device secret, which is the laptop's only credential.

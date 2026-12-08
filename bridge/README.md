# Jarvis Laptop Bridge — Universal Phase 1 (reference client)

A small Python client that runs on your laptop, polls Jarvis for commands
you send from the Companion on your phone, runs them locally, and reports
the results back. **Stdlib only** — no packages to install, just Python 3.10+.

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

The bridge executes **only** the Phase 1 allowlist, through a fixed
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

File commands are **sandboxed to the workspace dir** (`--workspace` to
change it): paths outside it are refused.

**Confirmation-gated commands** — `create_note`, `open_application`,
`capture_screenshot` — only run after **you approve that exact command**
in the Companion. The server never delivers an unapproved gated command,
and one approval covers exactly one command.

**Not in v1:** arbitrary shell/Python, remote deletion, browser control,
Wi-Fi/volume/brightness. If the server ever sent anything outside the
allowlist, the bridge would refuse it and report a failure.

Optional extras (only if you want live status): `pip install psutil
pillow`. Without them the bridge still runs — battery/memory/screenshot
just report a clear "not available" failure instead of faking a result.

## Commands

```bash
python jarvis_bridge.py --pair --code 123456 --name "My Laptop" --type laptop
python jarvis_bridge.py --poll [--interval 5] [--base-url https://jarvis-kumar-shaurya.vercel.app]
python jarvis_bridge.py --heartbeat        # one-off last-seen refresh
python jarvis_bridge.py --poll --workspace ~/Documents/JarvisBridge
```

Config: `~/.jarvis_bridge.json` (or `--config <path>`). Keep it private —
it holds the device secret, which is the laptop's only credential.

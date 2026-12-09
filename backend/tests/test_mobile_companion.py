from unittest.mock import patch, AsyncMock

from app.core.config import settings
from app.services.agent_service import AgentResponse, ToolExecutionRecord


def test_mobile_companion_served(client):
    """Verify the mobile web app HTML is served with proper PWA and mobile tags."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    # Mobile viewport tag
    assert 'meta name="viewport"' in html
    assert "width=device-width" in html

    # Title & PWA manifest link
    assert "Jarvis Companion" in html
    assert 'rel="manifest" href="manifest.webmanifest"' in html

    # Essential UI elements
    assert 'id="connection-pill"' in html
    assert 'id="command-input"' in html
    assert 'id="send-btn"' in html
    assert 'id="stop-btn"' in html
    assert 'id="chat-stream"' in html
    assert 'id="voice-btn"' in html

    # Sidebar navigation + SPA views (modern redesign)
    assert 'id="sidebar"' in html
    assert 'id="menu-btn"' in html
    assert 'id="sidebar-back-btn"' in html
    for nav_id in ("nav-chat", "nav-ideas", "nav-library", "nav-connectors", "nav-activity", "nav-devices", "nav-status", "nav-capabilities", "nav-settings"):
        assert f'id="{nav_id}"' in html
    for view_id in ("view-chat", "view-ideas", "view-library", "view-connectors", "view-activity", "view-devices", "view-status", "view-capabilities", "view-settings"):
        assert f'id="{view_id}"' in html
    # Piece 3 adds the Devices nav item and view (Universal Phase 1).
    # Piece 23 adds the Status nav item and view.
    # Piece 24 adds the Capabilities nav item and view.


def test_mobile_manifest_served(client):
    """Verify PWA manifest is served with correct JSON metadata."""
    res = client.get("/mobile/manifest.webmanifest")
    assert res.status_code == 200
    manifest = res.json()

    assert manifest["name"] == "Jarvis Mobile Companion"
    assert manifest["short_name"] == "Jarvis"
    assert manifest["display"] == "standalone"
    assert len(manifest["icons"]) >= 2
    assert any(i["sizes"] == "192x192" for i in manifest["icons"])
    assert any(i["sizes"] == "512x512" for i in manifest["icons"])


def test_mobile_service_worker_served(client):
    """Verify service worker script is served with cache rules."""
    res = client.get("/mobile/service-worker.js")
    assert res.status_code == 200
    sw_code = res.text

    # Caches app shell (v28: Piece 28 Today's briefing card in the
    # Companion — bump on each shell change so the new shell reaches
    # users instead of the old cached one).
    assert "jarvis-mobile-v28" in sw_code
    assert "jarvis-mobile-v27" not in sw_code
    assert "manifest.webmanifest" in sw_code

    # Live network for API routes
    assert 'url.pathname.startsWith("/api")' in sw_code
    assert 'url.pathname.startsWith("/health")' in sw_code

    # Piece 8: push + notification-click handlers for reminder notifications.
    # Piece 15: the same generic push handler also carries briefing pushes.
    assert 'addEventListener("push"' in sw_code
    assert 'addEventListener("notificationclick"' in sw_code
    assert "showNotification" in sw_code

    # Piece 9: a push is also forwarded to open Companion tabs (avatar
    # attention cue), and acting on / dismissing a notification clears it.
    assert "postMessage" in sw_code
    assert "jarvis-push" in sw_code
    assert "jarvis-push-acted" in sw_code
    assert 'addEventListener("notificationclose"' in sw_code
    assert "reminder_id" in sw_code


def test_mobile_css_responsive_design(client):
    """Verify mobile CSS includes responsive breakpoints and touch target sizing."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    # Touch-target sizing (48px standard)
    assert "--touch-target: 48px" in css or "48px" in css

    # Responsive media query for mobile/tablet
    assert "@media" in css
    assert "max-width: 480px" in css

    # Safe area insets for mobile gesture bars & notches
    assert "safe-area-inset-bottom" in css


def test_mobile_js_functionality_and_stop_control(client):
    """Verify mobile app script implements AbortController and privacy controls."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # AbortController for Stop / Pause control
    assert "AbortController" in js
    assert "activeAbortController.abort()" in js

    # Push-to-Talk voice integration
    assert "SpeechRecognition" in js or "webkitSpeechRecognition" in js

    # Command History privacy control (opt-in by default)
    assert "jarvis_history_opt_in" in js
    assert "jarvis_command_history" in js
    assert "localStorage" in js

    # Confirmation flow integration
    assert "/api/confirm" in js


def test_landing_root_redirect(client):
    """Verify root / redirects to the landing page (the homepage)."""
    res = client.get("/", follow_redirects=False)
    assert res.status_code == 307
    assert res.headers["location"] == "/landing/"


def test_companion_alias_redirect(client):
    """Verify /companion/ redirects to the mobile companion interface."""
    res = client.get("/companion", follow_redirects=False)
    assert res.status_code == 307
    assert res.headers["location"] == "/mobile/"


def test_mobile_notifications_settings_section(client):
    """Piece 8: the Notifications settings section renders honestly."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    for el_id in (
        "notifications-status",
        "notifications-enable-btn",
        "notifications-disable-btn",
        "notifications-test-btn",
        "notifications-test-status",
        # Piece 15: briefing-notifications preference + manual send.
        "briefing-notifications-toggle",
        "briefing-send-btn",
        "briefing-send-status",
    ):
        assert f'id="{el_id}"' in html

    # Piece 18: honest subtext — a scheduled check runs even while closed.
    assert "A scheduled check runs every 20 minutes" in html
    assert "even when Jarvis is closed" in html
    # Piece 19: briefing notifications are off by default, sent on a
    # fixed morning schedule (7:00 AM India time), manual send still
    # available. The old "no schedule yet" copy is gone.
    assert "Off by default" in html
    assert "Send today's briefing" in html
    assert "every morning at 7:00 AM (India time)" in html
    assert "You can also send today's briefing now" in html
    assert "There is no automatic schedule yet" not in html


def test_mobile_extension_tokens_settings_section(client):
    """Piece 20: the Browser extension settings section renders honestly."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    for el_id in (
        "extension-status",
        "extension-token-name-input",
        "extension-generate-btn",
        "extension-new-token",
        "extension-new-token-value",
        "extension-copy-token-btn",
        "extension-copy-status",
        "extension-tokens-refresh-btn",
        "extension-tokens-list",
    ):
        assert f'id="{el_id}"' in html

    # Honest cloud copy: no local backend, token shown once, revocable.
    assert "Browser extension" in html
    assert "connects to the Jarvis cloud" in html
    assert "chrome://extensions" in html
    assert "Load unpacked" in html
    assert "it will not be shown again" in html
    assert "Revoking a token here immediately stops the extension" in html


def test_mobile_extension_tokens_js(client):
    """Piece 20: app.js wires the extension-token API end to end."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    for fn_name in (
        "loadExtensionTokens",
        "generateExtensionToken",
        "revokeExtensionToken",
        "copyExtensionToken",
        "renderExtensionTokens",
    ):
        assert fn_name in js

    for endpoint in (
        "/api/extension/tokens",
    ):
        assert endpoint in js

    # The new-token value is shown once in a readonly field for copying
    # only; the generate flow never writes it to local storage.
    assert "extension-new-token-value" in js
    assert "extensionNewTokenValueEl.value = data.token" in js


def test_mobile_notifications_js(client):
    """Piece 8: app.js wires the notifications API end to end."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    for fn_name in (
        "loadNotificationsStatus",
        "enableNotifications",
        "disableNotifications",
        "sendTestNotification",
        "checkDueReminders",
        "urlBase64ToUint8Array",
        # Piece 15: briefing preference + manual send.
        "setBriefingNotificationsPreference",
        "sendTodaysBriefing",
    ):
        assert fn_name in js

    for endpoint in (
        "/api/notifications/status",
        "/api/notifications/subscribe",
        "/api/notifications/subscriptions",
        "/api/notifications/test",
        "/api/notifications/check-due",
        "/api/notifications/briefing-preference",
        "/api/notifications/send-briefing",
    ):
        assert endpoint in js

    # Piece 19: the toggle-on status line states the fixed morning
    # schedule — the old manual-only wording is gone.
    assert "every morning at 7:00 AM (India time)" in js
    assert "when you send one" not in js


def test_mobile_network_option_b_guard(client):
    """
    SECURITY CHECK (cloud-first):
    Local dev still binds localhost by default, but the Companion's main
    path is now cloud sign-in — the old "Localhost-Only mode (Option B)"
    copy was replaced. Tailscale pairing survives only as a labelled
    legacy section, not the main path.
    """
    assert settings.HOST == "127.0.0.1"

    res = client.get("/mobile/")
    assert res.status_code == 200
    # Cloud sign-in is the main path offered by the UI.
    assert "Sign in with Google" in res.text
    assert "Localhost-Only mode (Option B)" not in res.text
    # Tailscale is still present, but explicitly labelled legacy.
    assert "Legacy: laptop pairing (Tailscale)" in res.text


def test_mobile_command_history_privacy_controls(client):
    """Verify the UI includes clear command history toggle and deletion controls."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    # Opt-in toggle is present
    assert 'id="opt-in-history-toggle"' in html
    # Clear history button is present
    assert 'id="clear-history-btn"' in html
    # Discloses that passwords/keys are never stored
    assert "Never stores credentials, keys, or passwords" in html


def test_mobile_actions_feed_endpoint(client):
    """Verify recent actions feed provides non-sensitive audit logs for mobile drawer."""
    res = client.get("/api/actions?limit=10")
    assert res.status_code == 200
    actions = res.json()
    assert isinstance(actions, list)
    for act in actions:
        assert "tool_name" in act
        assert "status" in act
        assert "timestamp" in act


def test_mobile_chat_api_interaction(client):
    """Verify /api/chat behaves as expected when consumed by mobile companion."""
    mock_agent_response = AgentResponse(
        message="I found 2 files in your workspace.",
        tools_executed=[
            ToolExecutionRecord(
                tool_name="list_files",
                arguments={"subfolder": ""},
                success=True,
                output={"count": 2, "items": ["notes.txt", "tasks.txt"]},
            )
        ],
        success=True,
    )

    with patch("app.api.routes.agent_service.chat", new=AsyncMock(return_value=mock_agent_response)):
        res = client.post("/api/chat", json={"message": "List my workspace files"})
        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        assert data["reply"] == "I found 2 files in your workspace."
        assert len(data["tools_executed"]) == 1
        assert data["tools_executed"][0]["tool_name"] == "list_files"

        assert data["tools_executed"][0]["tool_name"] == "list_files"


def test_companion_chat_shows_friendly_message_on_504():
    """A Vercel gateway timeout (HTTP 504) on chat must show the friendly
    message in the Companion, never a raw 'Server returned HTTP 504'
    (live bug, 2026-11-11: a slow chat showed the raw 504 in chat)."""
    from pathlib import Path

    app_js = (Path(__file__).resolve().parents[2] / "frontend" / "mobile" / "app.js").read_text()
    assert "That took too long — please try again." in app_js
    assert "response.status === 504" in app_js
    # A fetch that never gets a response maps to the same friendly message.
    assert 'err.name === "TypeError"' in app_js


def test_mobile_sidebar_views_content(client):
    """Verify the six sidebar views exist with their real (non-invented) content."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    # Ideas: prompt launcher from real data (empty state is JS-rendered;
    # its copy is asserted in test_mobile_js_sidebar_routing_and_views).
    assert 'id="ideas-list"' in html
    assert 'id="ideas-status"' in html
    assert "Suggested next steps" in html

    # Library: Notes / Memories / Reminders tabs + honest notes fallback.
    assert 'id="library-tab-notes"' in html
    assert 'id="library-tab-memories"' in html
    assert 'id="library-tab-reminders"' in html
    assert 'id="notes-list"' in html
    assert 'id="memories-list"' in html
    assert 'id="reminders-list"' in html
    assert 'id="notes-fallback-btn"' in html

    # Connectors catalog (Piece 4): dynamic catalogue driven by
    # GET /api/connectors/catalog — search + category chips + sections
    # rendered from the API, never hardcoded service names in the HTML.
    assert 'id="connectors-catalog"' in html
    assert 'id="connectors-search-input"' in html
    assert 'id="connectors-category-chips"' in html
    assert 'id="connectors-catalog-list"' in html
    assert 'id="connectors-machines-summary"' in html
    assert 'id="connectors-machines-open-btn"' in html
    # Fallback: the previous static Gmail + Calendar cards, shown only if
    # the catalogue can't load. Same copy, same buttons.
    assert 'id="connector-gmail-state"' in html
    assert 'id="connector-calendar-state"' in html
    assert "More connectors are coming." in html
    assert "Gmail and Calendar share one Google connection" in html

    # Activity: pending confirmations on top, then the audit list.
    assert 'id="pending-confirmations-list"' in html
    assert "Waiting for approval" in html
    assert 'id="actions-list"' in html

    # Non-chat views offer "Ask Jarvis about this" (switches to Chat).
    assert "Ask Jarvis about this" in html
    # Footer input bar is Chat-only (hidden on other views by showView).
    assert 'id="app-footer"' in html


def test_mobile_link_panel_lock_and_key(client):
    """Verify the Link a device panel (lock-and-key, supersedes the old
    bridge step-by-step panel): one device generates a code, the other
    enters it — no terminal, no downloads, no copy buttons. The bridge is
    only an advanced <details> note."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    # Lock-and-key: generate on this device, enter from the other one.
    assert "Link a device" in html
    assert 'id="pair-device-btn"' in html
    assert 'id="pairing-code-display"' in html
    assert 'id="pairing-code-value"' in html
    assert 'id="pairing-code-expiry"' in html
    assert 'id="link-code-input"' in html
    assert 'id="link-device-name-input"' in html
    assert 'id="link-device-btn"' in html
    assert 'id="linked-device-banner"' in html
    assert 'id="unlink-device-btn"' in html
    assert "Generate a code" in html
    assert "Enter a code" in html
    # The 123456 placeholder must not appear anywhere in the served panel.
    assert "123456" not in html
    # No step-by-step bridge instructions, no copy buttons, no download
    # link as the main flow — the bridge is an advanced note only.
    assert 'class="pair-steps"' not in html
    assert 'id="pairing-code-copy-btn"' not in html
    assert 'id="pair-command-text"' not in html
    assert 'id="pair-command-copy-btn"' not in html
    assert 'id="poll-command-text"' not in html
    assert 'id="poll-command-copy-btn"' not in html
    assert 'id="pairing-code-regenerate-btn"' not in html
    assert "Download jarvis_bridge.py" not in html
    assert "python jarvis_bridge.py --poll" not in html
    assert "Advanced: full laptop control (bridge)" in html
    assert "bridge/README.md" in html

    js_res = client.get("/mobile/app.js")
    assert js_res.status_code == 200
    js = js_res.text
    # Lock-and-key flow: link endpoint, local linked identity, receiver
    # poller that answers ping only. The old copy-button helpers are gone.
    assert "linkThisDevice" in js
    assert "/api/devices/link" in js
    assert "loadLinkedDevice" in js
    assert "jarvis_linked_device" in js
    assert "pollLinkedCommands" in js
    assert "companion-web-1.0" in js
    assert "pairCommandFor" not in js
    assert "copyTextWithFeedback" not in js
    assert "currentPairingCode" not in js
    assert "unlinkThisBrowser" in js

    css_res = client.get("/mobile/style.css")
    assert css_res.status_code == 200
    css = css_res.text
    assert ".link-method" in css
    assert ".bridge-advanced" in css
    assert ".pair-steps" not in css
    assert ".cmd-row" not in css
    assert ".copy-btn" not in css


def test_mobile_js_sidebar_routing_and_views(client):
    """Verify the Companion JS implements sidebar SPA routing + view loaders."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # SPA routing: showView + hash deep links, footer Chat-only.
    assert "function showView" in js
    assert "hashchange" in js
    assert "/api/reminders" in js
    assert "/api/memories" in js
    assert "/api/notes?limit=50" in js
    assert "/api/notes/search?q=" in js
    assert "/api/confirm/pending" in js
    # Ideas is a prompt launcher (real chat commands), not an ideas engine.
    assert "Give me my daily briefing." in js
    assert "Sign in to see suggestions based on your reminders and notes." in js
    # Retired drawers are gone; the sidebar owns navigation now.
    assert "actions-drawer" not in js
    assert "settings-drawer" not in js
    # Removed desktop-only clutter stays removed.
    assert "cursor-glow" not in js
    assert "is-tilting" not in js


def test_mobile_css_modern_tokens(client):
    """Verify the redesigned CSS uses the landing-inspired flat tokens."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    # Landing tokens: pure black, card, accent, subtle/medium borders.
    assert "--bg-card: rgba(10, 10, 14" in css
    assert "--border-subtle: rgba(242, 237, 228, 0.08)" in css
    assert "--border-medium: rgba(242, 237, 228, 0.16)" in css
    assert "--radius-sm: 4px" in css
    assert "--radius-md: 8px" in css
    # Flat header/footer (no gradient/blur), sidebar shell, mobile drawer.
    assert "#sidebar" in css
    assert ".sidebar-item" in css
    assert "max-width: 1023px" in css
    assert "linear-gradient" not in css
    assert "backdrop-filter" not in css
    # Status colours: amber permission, green ok, purple in-development.
    assert "#e8b339" in css
    assert "#39e87b" in css
    assert "#a78bfa" in css


def test_mobile_wizard_three_steps(client):
    """Verify the onboarding wizard: steps 1-2 necessary (no skip),
    step 3 Connectors skippable — with professional English notes, and
    forced sequential popups (step 1 -> verify -> step 2 forced ->
    complete -> step 3). The old informal notes are gone."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    # Three steps exist; the old "You're good to start" done panel is gone.
    assert 'id="wizard-step-1"' in html
    assert 'id="wizard-step-2"' in html
    assert 'id="wizard-step-3"' in html
    assert 'id="wizard-step-done"' not in html
    assert "You're good to start" not in html

    # Professional English notes (exact wording, all three steps).
    assert "Signing in with Google is necessary to run Jarvis." in html
    assert "Adding your Gemini API key is necessary to run Jarvis." in html
    assert "For a better experience, connect as many apps as you can." in html
    # The old informal notes must not appear anywhere.
    assert "its necessary to run Jarvis" not in html
    assert "for better experience add as much connectors you can" not in html

    # Only one "Skip for now" in the whole wizard — the step-3 one.
    # Steps 1-2 have no skip link/button at all.
    assert html.count("Skip for now") == 1
    assert 'id="wizard-skip-connectors-btn"' in html
    assert 'id="wizard-connectors-btn"' in html

    js_res = client.get("/mobile/app.js")
    assert js_res.status_code == 200
    js = js_res.text

    # Step 3 is gated on a connectors-seen flag; the old blanket
    # "dismiss the whole wizard" flag is gone, so steps 1-2 cannot be skipped.
    assert "jarvis_connectors_onboarded" in js
    assert "jarvis_setup_dismissed" not in js
    assert "completeConnectorsStep" in js
    assert "wizard-step-3" in js
    # Forced sequential popups: the wizard re-evaluates after a
    # back-forward-cache restore and on tab visibility, so a pending step
    # force-appears; step 2's popup is driven by updateWizard() alone.
    assert '"pageshow"' in js
    assert '"visibilitychange"' in js
    assert "updateWizard();" in js


def test_mobile_devices_view(client):
    """Verify the Devices view (Universal Phase 1): link a device
    (lock-and-key), device list, command composer, pending confirmations,
    recent commands — plus the Settings 'Your devices' summary row."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    # Sidebar nav + view section exist; Settings is now view 07.
    assert 'id="nav-devices"' in html
    assert 'id="view-devices"' in html
    assert 'data-view="devices"' in html
    assert "Devices" in html
    assert '<span class="eyebrow-num">07</span>' in html

    # Link a device (lock-and-key): generate a code + enter a code from
    # the other device; the bridge is an advanced note only.
    assert 'id="pair-device-btn"' in html
    assert 'id="pairing-code-display"' in html
    assert 'id="pairing-code-value"' in html
    assert 'id="link-code-input"' in html
    assert 'id="link-device-btn"' in html
    assert 'id="pairing-code-regenerate-btn"' not in html
    assert "bridge/README.md" in html

    # Device list, command composer, confirmations, recent commands.
    assert 'id="devices-status"' in html
    assert 'id="devices-list"' in html
    assert 'id="command-device-select"' in html
    assert 'id="command-type-select"' in html
    assert 'id="command-args"' in html
    assert 'id="send-command-btn"' in html
    assert 'id="device-pending-confirmations-list"' in html
    assert 'id="device-commands-list"' in html
    assert 'id="device-commands-refresh-btn"' in html
    assert 'id="device-command-detail"' in html

    # Settings "Your devices" summary row links to the Devices view.
    assert 'id="settings-devices-summary"' in html
    assert 'id="settings-devices-open-btn"' in html

    js_res = client.get("/mobile/app.js")
    assert js_res.status_code == 200
    js = js_res.text

    # SPA routing includes devices; loaders hit the real endpoints.
    assert '"devices"' in js
    assert "loadDevices" in js
    assert "/api/devices" in js
    assert "/api/devices/pairing-code" in js
    assert "/api/commands" in js
    assert "pending_confirmation" in js
    # All nine Phase 1 allowlisted command types are offered, plus the
    # seven Piece 12 device-control types.
    for command_type in (
        "ping", "get_battery_status", "get_storage_status",
        "get_memory_status", "list_files", "read_text_file",
        "create_note", "open_application", "capture_screenshot",
        "get_volume", "set_volume", "mute_volume", "unmute_volume",
        "get_brightness", "set_brightness", "get_wifi_status",
    ):
        assert command_type in js
    # Gated types are flagged in the UI; approval is per command.
    assert "needs approval" in js
    assert "loadDevicesSummary" in js

    css_res = client.get("/mobile/style.css")
    assert css_res.status_code == 200
    css = css_res.text
    assert ".pairing-code-value" in css
    assert ".result-output" in css


def test_mobile_companion_presence(client):
    """Verify the Companion presence (Piece 5): a living avatar in the
    Chat view that reflects Jarvis's real state only — idle / listening /
    thinking / speaking. Pure CSS/SVG, no images, no fake human face."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    # Presence strip exists, starts idle, and sits in the Chat view above
    # the scrollable chat stream (pinned, never blocking input/messages).
    assert 'id="companion-presence"' in html
    assert 'data-state="idle"' in html
    assert 'id="presence-state"' in html
    assert ">Ready<" in html
    assert html.index('id="companion-presence"') < html.index('id="chat-stream"')
    assert html.index('id="companion-presence"') < html.index('id="command-input"')

    # The avatar is inline SVG (rings + core + orbit dot), not an image
    # and not a photo of a person. The Companion uses no <img> at all.
    assert 'class="presence-svg"' in html
    assert 'class="presence-ring presence-ring-outer"' in html
    assert 'class="presence-ring presence-ring-mid"' in html
    assert 'class="presence-core"' in html
    assert 'class="presence-orbit"' in html
    assert "presence-core-grad" in html
    assert "<img" not in html
    # Honest label: the name plus the current state in plain words.
    assert 'class="presence-name">Jarvis<' in html


def test_mobile_companion_presence_states(client):
    """Verify the presence state machine in app.js: the avatar is driven
    by real Companion state (recording, TTS, in-flight chat) with a
    clear priority — listening > speaking > thinking > waiting > error
    > offline > idle (Piece 7 adds waiting and offline below the
    active-conversation states)."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # State machine: element refs, flags, labels, single updater.
    assert "companion-presence" in js
    assert "presence-state" in js
    assert "updatePresence" in js
    assert "presenceThinking" in js
    assert "presenceSpeaking" in js
    assert "presenceError" in js
    assert "presenceDeviceWaiting" in js
    assert "presenceToolWaiting" in js
    assert "presenceDeviceOffline" in js
    assert "PRESENCE_LABELS" in js
    for label in ("Ready", "Listening…", "Thinking…", "Speaking…", "Waiting for approval", "Something went wrong", "Device offline"):
        assert label in js
    for state in ('"listening"', '"speaking"', '"thinking"', '"waiting"', '"error"', '"offline"', '"idle"'):
        assert state in js
    assert 'setAttribute("data-state"' in js

    # Priority order in the updater: listening > speaking > thinking >
    # waiting > error > offline > idle. An active conversation always
    # takes precedence over the Piece 7 attention cues.
    updater = js.split("function updatePresence()")[1].split("function clearPresenceError")[0]
    order = ['"listening"', '"speaking"', '"thinking"', '"waiting"', '"error"', '"offline"', '"idle"']
    positions = [updater.index(s) for s in order]
    assert positions == sorted(positions)

    # Thinking: set where the chat request starts/finishes.
    assert "setOperationActive" in js
    assert "presenceThinking = active" in js

    # Listening: set on recognition start and cleared on stop.
    assert "recognitionInstance.onstart" in js
    assert "updatePresence()" in js

    # Speaking: real TTS activity only — utterance onstart/onend/onerror.
    assert "utterance.onstart" in js
    assert "utterance.onend" in js
    assert "utterance.onerror" in js
    assert "presenceSpeaking = true" in js
    assert "presenceSpeaking = false" in js


def test_mobile_companion_presence_css(client):
    """Verify the presence styles: one animation per state, state colours
    from the existing status palette, and no animation for reduced motion."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    assert ".presence" in css
    assert ".presence-avatar" in css
    assert ".presence-core" in css
    assert ".presence-state" in css
    # One distinct animation per state.
    for selector in (
        '.presence[data-state="idle"]',
        '.presence[data-state="listening"]',
        '.presence[data-state="thinking"]',
        '.presence[data-state="speaking"]',
        '.presence[data-state="waiting"]',
        '.presence[data-state="offline"]',
    ):
        assert selector in css
    for keyframes in (
        "presence-breathe",
        "presence-ring-pulse",
        "presence-rotate",
        "presence-speak",
    ):
        assert f"@keyframes {keyframes}" in css
    # Reduced motion: the avatar stays static.
    assert "prefers-reduced-motion" in css
    assert ".presence-ring" in css.split("prefers-reduced-motion")[1]


def test_mobile_companion_presence_phase2_js(client):
    """Verify the Piece 6 presence wiring in app.js: word-timed speaking
    pulses, a brief "task done" celebration on a completed turn, and a
    distinct error state driven by real chat failures only."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Word-timed speaking: onboundary pulses the core per spoken word.
    assert "utterance.onboundary" in js
    assert "pulsePresenceWord" in js
    assert "presence-word" in js
    assert 'event.name === "word"' in js
    # Honest scope: word-timed only — never claimed as waveform lip-sync.
    assert "NOT waveform" in js
    assert "waveform lip-sync" in js
    # The base speaking rhythm is still there as the fallback when a
    # browser never fires onboundary (the comment says so explicitly).
    assert "never freezes" in js

    # "Task done": a short celebration when a turn completes; if the reply
    # is spoken, it fires when speaking ends instead.
    assert "showPresenceDone" in js
    assert "presence-done" in js
    assert "presenceDoneAfterSpeaking" in js

    # Error state: set only by a real failed chat request. A user stop
    # (AbortError) is not a failure, so it never sets the error state.
    assert "setPresenceError" in js
    assert "clearPresenceError" in js
    assert "Something went wrong" in js
    abort_branch = js.split("async function handleSendCommand")[1].split('"AbortError"')[1].split("} else if")[0]
    assert "setPresenceError" not in abort_branch


def test_mobile_companion_presence_phase2_css(client):
    """Verify the Piece 6 presence styles: a muted error state, a per-word
    pulse, and a "task done" pop — all disabled under reduced motion."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    # Error state: muted rings/core, caption in danger red.
    assert '.presence[data-state="error"]' in css
    assert ".presence-word" in css
    assert ".presence-done" in css
    for keyframes in ("presence-word-pulse", "presence-done-pop"):
        assert f"@keyframes {keyframes}" in css
    # Reduced motion: the new transient animations are off too — the
    # reduced-motion block already switches off .presence-core and
    # .presence-ring, which the word/done animations target.
    reduced = css.split("prefers-reduced-motion")[1]
    assert ".presence-core" in reduced
    assert ".presence-ring" in reduced


def test_mobile_companion_presence_phase7_js(client):
    """Verify the Piece 7 presence wiring in app.js: a distinct waiting
    state while anything awaits approval, and a distinct offline cue
    while a paired device's live status is stale — both driven by the
    real data the Companion already fetches, never faked."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Signals + single refresh: the waiting flag is the OR of the two
    # pending lists (device commands + tool confirmations), so one loader
    # can never clear the other's signal.
    assert "refreshPresenceSignals" in js
    assert "setPresenceDeviceOfflineFromList" in js
    assert "isDeviceLiveStale" in js
    assert "PRESENCE_OFFLINE_AFTER_MS" in js
    assert "5 * 60 * 1000" in js
    assert "/api/commands?status=pending_confirmation&limit=1" in js
    assert '"/api/confirm/pending"' in js
    assert '"/api/devices"' in js
    # Stale rule mirrors the Devices view exactly: an approved device
    # whose live-status timestamp is older than 5 minutes. A device with
    # no live status at all is NOT stale (the Devices view says "No live
    # status yet" for those).
    assert 'device.status !== "approved"' in js
    assert "live_updated_at" in js
    assert "reported_at" in js

    # Loader hooks: the views update the same flags when they load.
    assert "presenceDeviceWaiting = Array.isArray(items) && items.length > 0" in js
    assert "presenceToolWaiting = Array.isArray(items) && items.length > 0" in js
    assert "presenceToolWaiting = Array.isArray(pendingList) && pendingList.length > 0" in js
    assert "setPresenceDeviceOfflineFromList" in js

    # Refresh triggers: boot + every 60s, after a chat send, after an
    # approve/deny, and when the tab becomes visible again.
    assert "setInterval(refreshPresenceSignals, 60000)" in js
    assert "refreshPresenceSignals()" in js
    resolve_device = js.split("async function resolveDeviceCommand")[1].split("async function loadDeviceCommands")[0]
    assert "refreshPresenceSignals" in resolve_device
    resolve_activity = js.split("async function resolveActivityConfirmation")[1].split("async function loadRecentActions")[0]
    assert "refreshPresenceSignals" in resolve_activity

    # Signed out: the signals clear (nothing can be pending, no device
    # can be stale) instead of showing another user's leftovers.
    assert "if (!meState.authenticated)" in js


def test_mobile_companion_presence_phase7_css(client):
    """Verify the Piece 7 presence styles: an amber waiting state and a
    muted offline cue, both distinct from the other states and both
    disabled under reduced motion."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    # Waiting: amber ring + caption, slower ring pulse than listening.
    assert '.presence[data-state="waiting"]' in css
    assert '.presence[data-state="waiting"] .presence-ring-outer' in css
    assert "var(--warning)" in css.split('.presence[data-state="waiting"]')[1].split("}")[0]
    assert "2.2s" in css
    # Offline: muted rings/core, caption in muted grey — never danger red.
    assert '.presence[data-state="offline"]' in css
    offline_section = css.split('.presence[data-state="offline"]', 1)[1].split("/* Word-timed")[0]
    assert "var(--text-secondary)" in offline_section
    assert "var(--danger)" not in offline_section
    # Reduced motion: the waiting pulse is off too — the reduced-motion
    # block switches off .presence-ring, which the waiting pulse targets.
    reduced = css.split("prefers-reduced-motion")[1]
    assert ".presence-ring" in reduced


def test_mobile_companion_presence_phase9_js(client):
    """Verify the Piece 9 presence wiring in app.js: a distinct attention
    state for due reminders / arriving pushes, driven only by real
    events — the check-due response and the service worker's forwarded
    push — with the real event wording as its caption, a tap that goes
    somewhere real, and a 10-minute auto-clear."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Attention data + setters: null or {kind, reminderId/title} /
    # {kind:"push", title, body}; 10-minute auto-clear, restarted per set.
    assert "presenceAttention" in js
    assert "setPresenceAttention" in js
    assert "clearPresenceAttention" in js
    assert "presenceAttentionTimer" in js
    assert "PRESENCE_ATTENTION_CLEAR_MS" in js
    assert "10 * 60 * 1000" in js
    assert '"attention"' in js
    assert "presenceAttentionCaption" in js
    # Dynamic caption: the real event wording, truncated to ~48 chars;
    # plain fallbacks per kind — never invented text.
    assert "Reminder due" in js
    assert "Something needs you" in js
    assert "48" in js
    assert "PRESENCE_LABELS" in js

    # Priority order in the updater: listening > speaking > thinking >
    # waiting > attention > error > offline > idle. Attention sits below
    # waiting (waiting blocks work) and above error (attention is
    # persistent; error is transient).
    updater = js.split("function updatePresence()")[1].split("function clearPresenceError")[0]
    order = ['"listening"', '"speaking"', '"thinking"', '"waiting"', '"attention"', '"error"', '"offline"', '"idle"']
    positions = [updater.index(s) for s in order]
    assert positions == sorted(positions)

    # Trigger 1 — check-due reads the response: only when resp.ok, only
    # a non-empty notified array lights the cue, from the first item.
    assert "checkDueReminders" in js
    check_due = js.split("async function checkDueReminders()")[1].split("if (notificationsEnableBtn)")[0]
    assert "resp.ok" in check_due
    assert "data.notified" in check_due
    assert "setPresenceAttention" in check_due
    assert 'kind: "reminder"' in check_due
    assert "notified[0]" in check_due
    # And it runs on the 60s tick alongside the presence-signals refresh.
    assert "setInterval(checkDueReminders, 60000)" in js
    assert "setInterval(refreshPresenceSignals, 60000)" in js

    # Trigger 2 — push while open: the service-worker "message" listener
    # sets attention (reminder_id -> reminder kind with the payload body
    # as title; otherwise push kind) and clears it on "jarvis-push-acted".
    assert "serviceWorker" in js
    assert 'addEventListener("message"' in js
    assert "jarvis-push" in js
    assert "jarvis-push-acted" in js
    assert "reminder_id" in js

    # Tap goes somewhere real: the strip is a button only while attention
    # is shown (click + Enter/Space); a reminder opens the Reminders tab,
    # a push is acknowledged by clearing the cue.
    assert 'setAttribute("role", "button")' in js
    assert '"Reminder due — open reminders"' in js
    assert 'presenceEl.addEventListener("click"' in js
    assert 'ev.key === "Enter"' in js
    assert 'setLibraryTab("reminders")' in js
    assert 'showView("library")' in js
    # Opening the Reminders tab through any path clears a reminder cue.
    tab_fn = js.split("function setLibraryTab(tab)")[1].split("function loadLibraryTab(tab)")[0]
    assert "clearPresenceAttention" in tab_fn


def test_mobile_companion_presence_phase9_css(client):
    """Verify the Piece 9 presence styles: a gentle accent attention
    state, distinct from waiting's amber pulse and thinking's rotating
    orbit, tappable only in this state, and covered by reduced motion."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    assert '.presence[data-state="attention"]' in css
    attention_section = css.split('.presence[data-state="attention"]', 1)[1].split("/* Word-timed")[0]
    # Tappable only in this state.
    assert "cursor: pointer" in attention_section
    # Slow soft outer-ring pulse in accent (2.8s — slower than waiting's
    # 2.2s amber pulse) and a slow core breathe; no new keyframes.
    assert '.presence[data-state="attention"] .presence-ring-outer' in css
    assert "2.8s" in attention_section
    assert "presence-ring-pulse" in attention_section
    assert "presence-breathe" in attention_section
    assert "var(--accent)" in attention_section
    # Orbit dot VISIBLE but NOT rotating — a steady dot, unlike
    # thinking's rotating orbit.
    assert '.presence[data-state="attention"] .presence-orbit' in css
    assert "opacity: 1" in attention_section
    assert "presence-rotate" not in attention_section
    # Caption in accent.
    assert '.presence[data-state="attention"] .presence-state' in css
    # Reduced motion: the attention animations target .presence-ring /
    # .presence-core / .presence-orbit, all switched off by the block.
    reduced = css.split("prefers-reduced-motion")[1]
    assert ".presence-ring" in reduced
    assert ".presence-core" in reduced
    assert ".presence-orbit" in reduced


def test_mobile_companion_piece10_phone_commands(client):
    """Verify Piece 10 (Universal Phase 2 — laptop-to-phone actions):
    the linked Companion executes the phone allowlist (create_reminder,
    show_notification, open_view) in pollLinkedCommands, the composer
    offers the phone menu only for companion targets, recent commands
    are labelled by direction, and the presence waiting signal is still
    the single unfiltered pending_confirmation query (no second signal
    was built for gated laptop-to-phone commands)."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Phone allowlist: same shape as DEVICE_COMMAND_TYPES, offered only
    # when the target is a companion (app_version companion-web-1.0).
    assert "PHONE_COMMAND_TYPES" in js
    assert "Set a reminder on this phone" in js
    assert "Show a notification on this phone" in js
    assert "Open a view on this phone" in js
    assert "Ping — check the phone is reachable" in js
    assert "activeCommandTypes" in js
    assert "isCompanionTarget" in js
    assert "approvedCommandDevices" in js
    # The menu is rebuilt when the target changes, and the bridge list
    # is untouched for non-companion targets.
    assert 'commandDeviceSelect.addEventListener("change"' in js
    assert "buildCommandTypeOptions" in js

    # pollLinkedCommands dispatch: each phone command executes and
    # reports via the existing result endpoint with device auth.
    poller = js.split("async function pollLinkedCommands()")[1].split("function startLinkedPoller()")[0]
    assert 'cmd.command_type === "create_reminder"' in poller
    assert '"/api/reminders"' in poller
    assert "reminder_id" in poller
    assert "loadReminders" in poller
    assert 'cmd.command_type === "show_notification"' in poller
    assert "showPhoneNotificationInApp" in poller
    assert 'Notification.permission === "granted"' in poller
    assert '"in-app+system"' in poller
    assert '"in-app"' in poller
    assert "new Notification(title" in poller
    assert 'cmd.command_type === "open_view"' in poller
    assert "VIEWS.includes(view)" in poller
    assert "showView(view)" in poller
    assert 'cmd.command_type === "ping"' in poller
    assert '"/api/devices/commands/" + encodeURIComponent(cid) + "/result"' in poller
    assert "setInterval(pollLinkedCommands, 10000)" in js
    # In-app notice: a visible Jarvis message in Chat showing title +
    # body; permission is never requested while executing a command.
    assert "Notification from your laptop" in js
    assert "requestPermission" not in poller

    # Recent commands: direction label + status/result shown. The
    # existing Approve/Deny flow is reused, not rebuilt.
    assert "Incoming — from your laptop" in js
    assert '"Outgoing"' in js
    assert "loadLinkedDevice()" in js
    assert "cmd.device_id === linked.device_id" in js
    assert "result_output" in js
    assert "action-result" in js
    assert "resolveDeviceCommand" in js

    # Composer note: honest phone limits, shown only for a phone target.
    html_res = client.get("/mobile/")
    assert html_res.status_code == 200
    html = html_res.text
    assert 'id="command-phone-note"' in html
    assert "This phone can only: set reminders, show notifications, open views, ping" in html
    assert "no app launching or system changes" in html

    css_res = client.get("/mobile/style.css")
    assert css_res.status_code == 200
    assert ".action-result" in css_res.text

    # Piece 7 waiting signal, unchanged: refreshPresenceSignals queries
    # pending_confirmation with NO device filter, so a gated
    # laptop-to-phone command lights the avatar's waiting state as-is.
    assert "/api/commands?status=pending_confirmation&limit=1" in js
    presence = js.split("async function refreshPresenceSignals()")[1].split("// Phase 11")[0]
    assert "/api/commands?status=pending_confirmation&limit=1" in presence
    assert "device_id" not in presence
    assert "deviceId" not in presence


def test_mobile_companion_piece11_tablet_command_source(client):
    """Verify Piece 11 (Universal Phase 3 — tablet as a command source):
    tablets are detected as their own device kind (iPad, iPadOS 13+
    as Mac, Android without Mobi), the link flow defaults to "My
    Tablet", and the companion menu labels + capability note follow
    the SELECTED TARGET's device_type (tablet/phone/neutral) while the
    menu list itself is still decided by the target's app_version
    alone. The server remains the source of truth for what a command
    may do — these are UI wording hooks only."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # guessDeviceType: tablet branches, phone kept, laptop fallback.
    guess = js.split("function guessDeviceType()")[1].split("function updateLinkedBanner()")[0]
    assert '/iPad/i.test(ua)' in guess
    assert '/Macintosh/i.test(ua)' in guess
    assert 'navigator.maxTouchPoints > 1' in guess
    assert '/Android/i.test(ua)' in guess
    assert '/Mobi/i.test(ua)' in guess
    assert '/iPhone|iPod/i.test(ua)' in guess
    assert '"tablet"' in guess
    assert '"phone"' in guess
    assert '"laptop"' in guess
    assert "catch" in guess

    # linkThisDevice: "My Tablet" default for tablets, phone/laptop kept.
    assert '"My Tablet"' in js
    assert '"My Phone"' in js
    assert '"My Laptop"' in js
    link = js.split("async function linkThisDevice()")[1].split("async function unlinkThisBrowser()")[0]
    assert "deviceType === \"tablet\" ? \"My Tablet\"" in link
    assert "device_type: deviceType" in link

    # Companion labels are derived from the selected target's
    # device_type — never hardcoded to the sender's kind, and the menu
    # list is untouched (app_version still decides it).
    assert "function companionLabelText(label)" in js
    assert "selectedTargetDevice().device_type" in js or "target.device_type" in js
    # The tablet/device wording is produced by replacing the phone
    # wording in the base label at runtime — assert the replace calls.
    assert '.replace(/the phone/g, "the tablet")' in js
    assert '.replace(/this phone/g, "this tablet")' in js
    assert '.replace(/the phone/g, "the device")' in js
    assert '.replace(/this phone/g, "this device")' in js
    assert "companionLabelText(c.label)" in js
    assert "function activeCommandTypes()" in js
    assert "isCompanionTarget() ? PHONE_COMMAND_TYPES : DEVICE_COMMAND_TYPES" in js
    # Base phone labels still exist as the phone-target wording.
    assert "Set a reminder on this phone" in js
    assert "Show a notification on this phone" in js
    assert "Open a view on this phone" in js
    assert "Ping — check the phone is reachable" in js

    # Capability note: dynamic per target kind, capability list text
    # itself unchanged, set in buildCommandTypeOptions.
    build = js.split("function buildCommandTypeOptions()")[1].split("buildCommandTypeOptions();")[0]
    assert "commandPhoneNote.textContent" in build
    assert '"This tablet"' in build
    assert '"This phone"' in build
    assert '"This device"' in build
    assert "can only: set reminders, show notifications, open views, ping" in build
    assert "no app launching or system changes" in build

    # Served HTML still carries the phone default as the pre-JS text.
    html_res = client.get("/mobile/")
    assert html_res.status_code == 200
    assert 'id="command-phone-note"' in html_res.text
    assert "This phone can only: set reminders, show notifications, open views, ping" in html_res.text


def test_mobile_companion_linked_banner_no_tdz(client):
    """Regression test (Piece 11): the linked-device banner/poller resume
    must not throw a ReferenceError on load.

    app.js is one DOMContentLoaded callback. Piece 4 called
    updateLinkedBanner() / startLinkedPoller() mid-init, BEFORE the
    `const linkedDeviceBanner` and `let linkedPollTimer` declarations
    they touch — a temporal-dead-zone ReferenceError that aborted the
    rest of init (sidebar/menu wiring, Devices wiring, deep links)
    on every page load. The calls now run last, after every
    declaration. This test pins that ordering: the single init-time
    call pair must come AFTER both declarations, and the pointer
    comment at the old call site must explain why.
    """
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    decl_banner = js.index('const linkedDeviceBanner = document.getElementById("linked-device-banner")')
    decl_timer = js.index("let linkedPollTimer = null;")
    resume = js.index("// Resume a linked Companion (lock-and-key) after a reload")
    # The init-time pair occurs exactly once, at the end of the handler.
    assert js.count("updateLinkedBanner();\n  startLinkedPoller();") == 1
    assert decl_banner < resume
    assert decl_timer < resume
    # The resume block is the pair, and it sits after the declarations.
    resume_block = js[resume:resume + 600]
    assert "updateLinkedBanner();" in resume_block
    assert "startLinkedPoller();" in resume_block
    # The old call site now carries a pointer, not the calls.
    assert "see the end of this handler" in js
    assert "temporal dead zone" in js


def test_mobile_companion_tablet_layout_hooks(client):
    """Verify Piece 11 (tablet layout): the served CSS carries the
    tablet-width hooks the layout was verified against by rendering
    (820x1180, 1024x768, 1180x820 — no overlap, no clipped input, no
    horizontal overflow). The drawer below 1024px, the persistent rail
    at/above it, and the chat input bar / presence strip must stay.
    """
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    # Sidebar as an overlay drawer below 1024px (tablet portrait + phone).
    assert "@media (max-width: 1023px)" in css
    drawer = css.split("@media (max-width: 1023px)")[1].split("@media")[0]
    assert "#sidebar" in drawer
    assert "translateX(-100%)" in drawer
    assert "body.sidebar-open #sidebar" in drawer
    assert "#menu-btn" in drawer
    # Rail on desktop (1024px and up) — the sidebar rule outside the
    # drawer block keeps its fixed width.
    assert "#sidebar" in css
    assert "width: 264px" in css or "width:264px" in css
    # Chat input bar and presence strip selectors exist (rendered and
    # checked at tablet widths; the test pins the hooks, the render
    # proved the layout).
    assert ".app-footer" in css
    assert ".presence" in css
    # No horizontal overflow at tablet widths is a render property, not
    # a string — the render evidence lives with the Piece 11 report.


def test_mobile_companion_piece12_device_controls(client):
    """Verify Piece 12 (device controls): the composer offers the seven
    volume / brightness / Wi-Fi command types (numeric Level arg for
    the two setters, none of them gated, none offered to a linked
    Companion phone), device cards show the new live-status fields
    only when the bridge reported them, and approved bridge cards get
    a "Device controls" block with volume + brightness sliders and a
    Mute/Unmute button that sends on change via POST /api/commands."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Composer: the seven new types, exact entries — all ungated.
    composer = js.split("const DEVICE_COMMAND_TYPES = [")[1].split("];")[0]
    for entry in (
        '{ type: "get_volume", label: "Volume status", gated: false, args: [] }',
        '{ type: "set_volume", label: "Set volume", gated: false, args: [{ key: "level", label: "Level (0–100)", number: true, required: true }] }',
        '{ type: "mute_volume", label: "Mute volume", gated: false, args: [] }',
        '{ type: "unmute_volume", label: "Unmute volume", gated: false, args: [] }',
        '{ type: "get_brightness", label: "Brightness status", gated: false, args: [] }',
        '{ type: "set_brightness", label: "Set brightness", gated: false, args: [{ key: "level", label: "Level (0–100)", number: true, required: true }] }',
        '{ type: "get_wifi_status", label: "Wi-Fi status", gated: false, args: [] }',
    ):
        assert entry in composer
    # Number args render as <input type="number" min 0 max 100 step 1>.
    assert "arg.number" in js
    assert 'input.type = "number"' in js
    assert 'input.min = "0"' in js
    assert 'input.max = "100"' in js
    assert 'input.step = "1"' in js

    # A linked Companion phone/tablet cannot change system state: the
    # phone allowlist must not contain any of the seven types.
    phone = js.split("const PHONE_COMMAND_TYPES = [")[1].split("];")[0]
    for command_type in (
        "get_volume", "set_volume", "mute_volume", "unmute_volume",
        "get_brightness", "set_brightness", "get_wifi_status",
    ):
        assert command_type not in phone

    # Live status: volume (with muted suffix), brightness, Wi-Fi
    # (SSID + signal when connected, "Not connected" otherwise) plus
    # the one-line read-only note — all only when reported.
    live = js.split("function renderLiveStatusHtml(device)")[1].split("let devicesRefreshTimer")[0]
    assert "volume_percent" in live
    assert "volume_muted" in live
    assert '" · muted"' in live
    assert "brightness_percent" in live
    assert "live.wifi" in live
    assert "signal_percent" in live
    assert '"Not connected"' in live
    assert "Wi-Fi is read-only — switch networks on the device itself." in live

    # Controls block: bridge + approved only, volume + brightness
    # sliders, Mute/Unmute button, "not available" notes, send on
    # `change` (not on every `input` tick).
    controls = js.split("function buildDeviceControls(device)")[1].split("async function sendDeviceControlCommand")[0]
    assert '"Device controls"' in controls
    assert "device.app_version === COMPANION_APP_VERSION" in controls
    assert 'device.status !== "approved"' in controls
    assert 'dataset.deviceControl = "volume"' in controls
    assert 'dataset.deviceControl = "brightness"' in controls
    assert 'dataset.deviceControl = "mute"' in controls
    assert '"Volume not available on this device."' in controls
    assert '"Brightness not available on this device."' in controls
    assert '"Unmute"' in controls
    assert 'addEventListener("change"' in controls
    assert 'addEventListener("input"' in controls
    # renderDevices inserts the block before the card actions.
    assert "buildDeviceControls(device)" in js
    assert "card.insertBefore(controls, actions)" in js

    # Sender: same POST /api/commands shape as the composer, in-flight
    # guard, status line, then a list refresh for fresh live values.
    sender = js.split("async function sendDeviceControlCommand")[1].split("function renderDevices")[0]
    assert '"/api/commands"' in sender
    assert '"POST"' in sender
    assert "deviceControlBusy" in sender
    assert '"Setting volume…"' in sender
    assert '"Volume set to "' in sender
    assert '"Volume muted"' in sender
    assert "loadDevicesList(true)" in sender

    # CSS: controls block + sliders in the existing design system.
    css_res = client.get("/mobile/style.css")
    assert css_res.status_code == 200
    css = css_res.text
    assert ".device-controls" in css
    assert ".device-control-slider" in css
    assert "accent-color: var(--accent)" in css


def test_mobile_companion_piece13_pause_spoken_reply(client):
    """Verify Piece 13 (Pause — suspend and resume the spoken reply):
    the chat fetch is never paused (it cannot be — one awaited request,
    no resumable run state), only the spoken reply's DELIVERY is. While
    speaking, Pause suspends the utterance at its exact position via
    speechSynthesis.pause() and is shown only if the pause really took
    effect (speechSynthesis.paused reads true). While thinking, Pause
    holds the reply's delivery — the request keeps running and the
    reply is shown as text, spoken on Resume. The Pause control appears
    only when speech is involved (TTS on + speechSynthesis available).
    The avatar gets a distinct frozen "paused" state that overrides
    speaking/thinking but not listening, and Stop / a new send clear
    the pause. If the utterance ends or is dropped while paused, the
    paused state clears with no fake resume and no "task done"."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Presence: a real paused flag, set only when a pause took effect,
    # with the two kinds (suspended utterance vs held reply delivery).
    assert "let presencePaused = false;" in js
    assert 'let pauseKind = null;' in js
    assert "let heldReplyText = null;" in js
    assert 'paused: "Paused"' in js
    # Priority: listening > paused > speaking > thinking — paused
    # overrides the two states it suspends, never listening.
    assert js.index('isRecording ? "listening"') < js.index('presencePaused ? "paused"')
    assert js.index('presencePaused ? "paused"') < js.index('presenceSpeaking ? "speaking"')
    assert js.index('presenceSpeaking ? "speaking"') < js.index('presenceThinking ? "thinking"')
    # Caption: plain "Paused" for a suspended utterance; a held reply
    # says the reply is held — never that thinking stopped.
    assert "function presencePausedCaption()" in js
    assert '"Reply held — resume to hear it"' in js
    assert '"Paused — reply will play on resume"' in js
    assert "thinking paused" not in js.lower()
    assert "pause the fetch" not in js.lower()
    assert "suspend the request" not in js.lower()

    # Pause / Resume entry points + the real Web Speech API calls.
    assert "function pauseSpeech()" in js
    assert "function resumeSpeech()" in js
    assert "function clearPausedState()" in js
    assert "window.speechSynthesis.pause()" in js
    assert "window.speechSynthesis.resume()" in js
    assert "window.speechSynthesis.paused" in js
    # Pause is offered only where speech is involved.
    assert "function speechPauseAvailable()" in js
    pause_gate = js.split("function speechPauseAvailable()")[1].split("function refreshOperationBar()")[0]
    assert "ttsToggle.checked" in pause_gate
    assert '"speechSynthesis" in window' in pause_gate
    # The pause is verified before any paused state is shown — a
    # browser that ignores pause() must not produce a fake pause.
    pause_fn = js.split("function pauseSpeech()")[1].split("function resumeSpeech()")[0]
    assert "speechSynthesis.paused" in pause_fn
    assert "pauseVerifyTimer" in pause_fn
    assert "never show a fake paused state" in pause_fn
    # The thinking case holds delivery only — the request is not
    # touched (no abort, no claim it was suspended).
    assert 'pauseKind = "held"' in pause_fn
    assert "The request cannot be suspended" in pause_fn
    assert "abort()" not in pause_fn
    # Resume: speech continues from the same position (browser state,
    # not re-spoken), with a watchdog so the UI never sticks in
    # "Paused" if resume() does not restart speech.
    resume_fn = js.split("function resumeSpeech()")[1].split('if (pauseBtn) pauseBtn.addEventListener("click", pauseSpeech);')[0]
    assert "clearPausedState();" in resume_fn
    assert "resumeWatchdogTimer" in resume_fn
    assert "speakResponse(held)" in resume_fn
    assert "continues from the same position" in resume_fn

    # Operation bar: visible while thinking, speaking, or paused; the
    # Pause button only while speaking/thinking with speech involved;
    # Resume only while paused; honest labels for each paused case.
    assert "function refreshOperationBar()" in js
    bar_fn = js.split("function refreshOperationBar()")[1].split("function clearPausedState()")[0]
    assert "presenceThinking || presenceSpeaking || presencePaused" in bar_fn
    assert "speechPauseAvailable() && !presencePaused" in bar_fn
    assert "(presenceSpeaking || presenceThinking)" in bar_fn
    assert "Speaking reply…" in bar_fn
    assert '"Reply held — resume to hear it."' in bar_fn
    assert '"Paused — your reply will play when you resume."' in bar_fn
    assert '"Speech paused — resume to continue from the same place."' in bar_fn
    # The bar is refreshed from updatePresence, so speaking/paused
    # changes (driven by utterance events) update it too.
    assert "refreshOperationBar();" in js.split("function updatePresence()")[1].split("function setPresenceAttention")[0]
    # setOperationActive no longer hides the bar outright — the bar
    # stays up while the reply is being spoken.
    assert "activeOpBar.style.display = \"none\";" not in js.split("function setOperationActive(active)")[1].split("// --- Stop / Pause Control ---")[0]

    # Held reply: the reply arrives while paused, is shown as text,
    # and is held for Resume instead of being spoken. Empty /
    # cleaned-to-empty replies have nothing to hold — the pause clears
    # and the turn completes normally. (Piece 17: the post-reply block
    # lives in the shared finishTurn helper, called by
    # handleSendCommand for both the streaming and the non-streaming
    # path — same behaviour, one copy.)
    send_fn = js.split("async function handleSendCommand()")[1].split("function setOperationActive(active)")[0]
    assert "clearPausedState();" in send_fn
    assert "finishTurn(streamResult.data)" in send_fn
    assert "finishTurn(data)" in send_fn
    finish_fn = js.split("async function finishTurn(data)")[1].split("async function throwChatHttpError")[0]
    assert 'presencePaused && pauseKind === "held"' in finish_fn
    assert "heldReplyText = data.reply;" in finish_fn
    assert "if (!cleanSpeechText(data.reply))" in finish_fn
    assert "function cleanSpeechText(text)" in js
    # A new send clears the pause AND cancels any spoken reply still
    # in flight — a paused utterance must not sit frozen in the
    # browser while the new turn runs (or forever, if it fails).
    assert "window.speechSynthesis.cancel();" in send_fn
    assert "presenceSpeaking = false;" in send_fn
    # A held pause ends when no reply can ever arrive: a failed request,
    # or a reply with nothing speakable (or TTS switched off mid-flight).
    assert "No reply is coming, so a held pause ends here" in js
    assert "if (presencePaused) clearPausedState();" in js

    # Stop cancels everything, including a pause — and a stopped turn
    # is never celebrated.
    stop_fn = js.split('stopBtn.addEventListener("click"')[1].split("// --- Chat Message Rendering ---")[0]
    assert "clearPausedState();" in stop_fn

    # speakResponse: returns whether speech started; an utterance that
    # ends (or errors, e.g. Chrome dropping a long-paused utterance)
    # while paused clears the pause with no fake resume and no "task
    # done" — the reply text is already in the chat.
    speak_fn = js.split("function speakResponse(text)")[1].split("// --- Motion engine")[0]
    assert "return false;" in speak_fn
    assert "return true;" in speak_fn
    assert "if (presencePaused) {" in speak_fn
    assert "Chrome can drop a long-paused utterance" in speak_fn
    assert "clearPausedState();" in speak_fn

    # Served HTML: Pause / Resume buttons in the operation bar.
    html_res = client.get("/mobile/")
    assert html_res.status_code == 200
    html = html_res.text
    assert 'id="pause-btn"' in html
    assert 'id="resume-btn"' in html
    assert 'id="active-op-spinner"' in html
    assert 'class="active-op-actions"' in html
    assert ">Pause<" in html
    assert ">Resume<" in html
    assert ">Stop<" in html

    # CSS: Pause / Resume buttons in the design system, and a distinct
    # frozen paused avatar state (core stops moving but keeps its
    # glow — held in place; rings dim; caption in primary text).
    css_res = client.get("/mobile/style.css")
    assert css_res.status_code == 200
    css = css_res.text
    assert ".pause-control-btn" in css
    assert ".resume-control-btn" in css
    assert ".active-op-actions" in css
    assert '.presence[data-state="paused"]' in css
    paused_section = css.split('.presence[data-state="paused"]', 1)[1].split("/* Word-timed")[0]
    assert "animation: none" in paused_section
    assert "var(--text-primary)" in paused_section
    # No new keyframes: the paused state is stillness, not motion.
    assert css.count("@keyframes presence-") == 6
    # Reduced motion: the paused animations target .presence-ring /
    # .presence-core / .presence-orbit, all switched off by the block.
    reduced = css.split("prefers-reduced-motion")[1]
    assert ".presence-ring" in reduced
    assert ".presence-core" in reduced
    assert ".presence-orbit" in reduced


def test_mobile_companion_piece14_replay_and_speech_progress(client):
    """Verify Piece 14 (Replay + per-word progress for spoken replies):
    Replay re-speaks the most recent assistant reply — the SAME text
    already shown in the chat, never invented — and is offered only when
    there is a reply to replay, it cleans to something speakable, TTS is
    on, and speechSynthesis is available; otherwise the button stays
    hidden, never a dead button. While a reply is spoken, progress comes
    ONLY from real onboundary charIndex values (charIndex / total cleaned
    characters) as a thin bar + percentage; if the browser never fires
    onboundary, no progress is shown — never faked from a timer. Any
    remaining-time figure is an estimate from the observed speaking rate
    and is always labelled approximate ("~") — never a precise
    countdown. Progress resets on end / error / stop / new send, and a
    stale (cancelled) utterance's late events cannot move or clear the
    current utterance's progress. All Piece 13 behaviour (Pause/Resume,
    Stop, avatar states) is untouched."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Replay state: the most recent assistant reply + the message element
    # it lives in, and the progress bookkeeping for the utterance being
    # spoken (total cleaned chars, onstart clock, sequence token).
    assert "let lastReplayableReplyText = null;" in js
    assert "let lastAssistantMessageEl = null;" in js
    assert "let speechProgressTotal = 0;" in js
    assert "let speechProgressStartMs = 0;" in js
    assert "let speechUtteranceSeq = 0;" in js
    assert "let speechProgressCurrentSeq = 0;" in js

    # Replay entry points.
    assert "function replayAvailable()" in js
    assert "function refreshReplayButton()" in js
    assert "function markReplayableReply(text)" in js
    assert "function replayLastReply()" in js
    # The gate: a reply exists, it cleans to something speakable, TTS
    # is on, and the browser has the speech API.
    gate_fn = js.split("function replayAvailable()")[1].split("function refreshReplayButton()")[0]
    assert "lastReplayableReplyText" in gate_fn
    assert "cleanSpeechText(lastReplayableReplyText)" in gate_fn
    assert "ttsToggle.checked" in gate_fn
    assert '"speechSynthesis" in window' in gate_fn
    # Only one Replay in the stream: shown on the message holding the
    # most recent reply, hidden everywhere else.
    refresh_fn = js.split("function refreshReplayButton()")[1].split("function markReplayableReply(text)")[0]
    assert 'querySelectorAll(".replay-btn")' in refresh_fn
    assert "host === lastAssistantMessageEl" in refresh_fn
    # Toggling TTS refreshes the button — it appears/disappears with
    # the toggle, never stale.
    assert 'ttsToggle.addEventListener("change", refreshReplayButton)' in js
    # Replay speaks the stored reply text itself — it fetches no new
    # reply and invents no text. A held pause ends first; speakResponse
    # cancels any speech still in flight, exactly as a new turn does.
    replay_fn = js.split("function replayLastReply()")[1].split("function resetSpeechProgress()")[0]
    assert "if (!replayAvailable()) return;" in replay_fn
    assert "if (presencePaused) clearPausedState();" in replay_fn
    assert "speakResponse(lastReplayableReplyText);" in replay_fn
    assert "data.reply" not in replay_fn
    # The replayable reply is set from the live chat reply only — error
    # / stop messages never become the replay target. (Piece 17: the
    # post-reply block lives in the shared finishTurn helper, called by
    # handleSendCommand after the reply bubble is up — streaming and
    # non-streaming alike.)
    send_fn = js.split("async function handleSendCommand()")[1].split("function setOperationActive(active)")[0]
    assert "finishTurn(streamResult.data)" in send_fn
    assert "finishTurn(data)" in send_fn
    finish_fn = js.split("async function finishTurn(data)")[1].split("async function throwChatHttpError")[0]
    assert "markReplayableReply(data.reply);" in finish_fn
    # The non-streaming path still appends the live reply bubble
    # (with its tool pills) before finishTurn marks it replayable.
    non_stream_fn = js.split("async function sendChatNonStreaming(text)")[1].split("async function sendChatStream")[0]
    assert 'appendMessage("assistant", data.reply, data.tools_executed);' in non_stream_fn
    # Every assistant message carries a hidden Replay button; only the
    # most recent reply's is ever shown.
    assert 'class="replay-btn"' in js
    assert ">Replay<" in js
    assert '"Hear the last reply again"' in js
    assert 'replayBtn.addEventListener("click", replayLastReply)' in js
    assert 'sender === "assistant"' in js.split('const replayBtnHtml')[1].split("msgEl.innerHTML")[0]
    # A new send and a Stop both clear in-flight speech progress, so no
    # stale fraction lingers into the next reply.
    assert "resetSpeechProgress();" in send_fn
    stop_fn = js.split('stopBtn.addEventListener("click"')[1].split("// --- Chat Message Rendering ---")[0]
    assert "resetSpeechProgress();" in stop_fn

    # Progress: reset + update entry points, driven only by onboundary.
    assert "function resetSpeechProgress()" in js
    assert "function updateSpeechProgress(charIndex, seq)" in js
    update_fn = js.split("function updateSpeechProgress(charIndex, seq)")[1].split("if (ttsToggle)")[0]
    assert "charIndex / speechProgressTotal" in update_fn
    assert "Math.round(fraction * 100)" in update_fn
    # Stale utterances and non-numeric indexes are ignored; the bar
    # appears only after a real boundary (display set inside the update,
    # never anywhere else in the progress wiring).
    assert "if (seq !== speechProgressCurrentSeq) return;" in update_fn
    assert 'typeof charIndex !== "number"' in update_fn
    assert 'speechProgressEl.style.display = "";' in update_fn
    assert "never a fake one" in update_fn
    # No timer-based progress anywhere in the progress wiring: no
    # setInterval / setTimeout inventing a fraction.
    assert "setInterval" not in update_fn
    assert "setTimeout" not in update_fn
    # Remaining time is an estimate from the observed rate, gated on
    # enough of the reply having been heard, and always "~"-labelled.
    assert "elapsedSec * (1 - fraction) / fraction" in update_fn
    assert 'fraction >= 0.05' in update_fn
    assert '" · ~" + remainingSec + "s left"' in update_fn
    assert "precise countdown" in update_fn
    # The remaining-time clock starts when the voice actually begins
    # (onstart), never when speak() was called.
    speak_fn = js.split("function speakResponse(text)")[1].split("// --- Motion engine")[0]
    assert "speechProgressStartMs = Date.now();" in speak_fn
    assert speak_fn.index("speechProgressStartMs = Date.now();") > speak_fn.index("utterance.onstart")
    # A fresh utterance gets fresh progress + a new sequence token; the
    # total is the cleaned text actually spoken.
    assert "const seq = ++speechUtteranceSeq;" in speak_fn
    assert "speechProgressCurrentSeq = seq;" in speak_fn
    assert "resetSpeechProgress();" in speak_fn
    assert "speechProgressTotal = cleanText.length;" in speak_fn
    # onboundary feeds the real charIndex into the progress update (and
    # only word boundaries — the per-word pulse is unchanged).
    assert 'if (event && event.name === "word")' in speak_fn
    assert "updateSpeechProgress(event.charIndex, seq)" in speak_fn
    assert 'typeof event.charIndex === "number"' in speak_fn
    # onend / onerror clear the progress of the current utterance only —
    # a stale utterance's late events cannot clear the new one's.
    assert speak_fn.count("if (seq === speechProgressCurrentSeq) resetSpeechProgress();") == 2

    # Served HTML: the progress row lives in the operation bar (visible
    # while speaking, never blocking input or messages), with honest
    # progressbar semantics; the Replay button is built by the JS.
    html_res = client.get("/mobile/")
    assert html_res.status_code == 200
    html = html_res.text
    assert 'id="speech-progress"' in html
    assert 'id="speech-progress-fill"' in html
    assert 'id="speech-progress-text"' in html
    assert 'role="progressbar"' in html
    assert 'aria-label="Spoken reply progress"' in html
    bar_html = html.split('id="active-operation-bar"')[1].split('id="recording-banner"')[0]
    assert 'id="speech-progress"' in bar_html
    assert 'id="pause-btn"' in bar_html
    assert 'id="resume-btn"' in bar_html
    assert 'id="stop-btn"' in bar_html

    # CSS: progress row + fill + text in the design system, the Replay
    # ghost button, and reduced-motion switching the fill's movement off.
    css_res = client.get("/mobile/style.css")
    assert css_res.status_code == 200
    css = css_res.text
    assert ".speech-progress" in css
    assert ".speech-progress-track" in css
    assert ".speech-progress-fill" in css
    assert ".speech-progress-text" in css
    assert ".replay-btn" in css
    assert ".active-operation-bar" in css
    assert "flex-wrap: wrap" in css
    assert "var(--accent)" in css.split(".speech-progress-fill")[1].split("}")[0]
    assert "var(--text-secondary)" in css.split(".speech-progress-text")[1].split("}")[0]
    assert "var(--text-primary)" in css.split(".replay-btn:hover")[1].split("}")[0]
    # Reduced motion: the fill never animates.
    reduced_blocks = css.split("prefers-reduced-motion")
    assert any(
        ".speech-progress-fill" in block and "transition: none" in block
        for block in reduced_blocks[1:]
    )
    # No new keyframes: progress is a thin bar, not motion.
    assert css.count("@keyframes presence-") == 6


def test_mobile_companion_piece16_wake_word_settings(client):
    """Verify the Piece 16 wake-word setting: opt-in, OFF by default,
    honest state line, and honest copy — listening uses the browser's
    speech recognition, nothing is recorded or sent while listening,
    and it is not a background service."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    assert 'id="wake-word-toggle"' in html
    assert 'id="wake-word-status"' in html
    assert 'id="wake-word-indicator"' in html
    assert "Listen for “Hey Jarvis” (wake word)" in html
    assert "Listening for “Hey Jarvis”…" in html
    # OFF by default: the toggle carries no checked attribute, and the
    # status line says so in plain words.
    toggle_html = html.split('id="wake-word-toggle"')[1].split(">")[0]
    assert "checked" not in toggle_html
    assert "Wake word is off." in html
    # Honest scope, in the settings copy itself.
    assert "using your browser's speech recognition" in html
    assert "Nothing is recorded or sent anywhere while listening" in html
    assert "only your spoken command after “Hey Jarvis” goes through the normal chat flow" in html
    assert "not a background service" in html
    assert "while this tab is open" in html
    # The toggle lives in the Voice & Audio settings section, next to TTS.
    assert html.index('id="tts-toggle"') < html.index('id="wake-word-toggle"')
    # The indicator lives in the Chat view, under the presence strip.
    assert html.index('id="companion-presence"') < html.index('id="wake-word-indicator"')
    assert html.index('id="wake-word-indicator"') < html.index('id="chat-stream"')
    # No on-device processing claim for the wake word, and no fake
    # always-on / background claim anywhere in the served HTML.
    assert "on-device keyword" not in html
    assert "always listening" not in html.lower()


def test_mobile_companion_piece16_wake_word_js(client):
    """Verify the Piece 16 wake-word wiring in app.js: continuous
    SpeechRecognition, a real transcript match (never a timer), the
    toggle as the only way listening starts, a restart loop with
    backoff for Chrome's self-stopping recognition, honest failure
    states, and the handoff to normal voice recording on detection."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Phrase + real transcript match (case-insensitive, punctuation
    # tolerant, "hey jarvis" and the bare word "jarvis").
    assert 'WAKE_WORD_PHRASE = "hey jarvis"' in js
    assert "wakeWordHeard" in js
    assert "toLowerCase()" in js
    assert '" jarvis "' in js
    # Never a timer trigger: the only detection path is the match
    # function called from recognition onresult.
    assert "wakeWordHeard(transcript)" in js
    assert "recognition.onresult" in js
    # Continuous listening while the toggle is on.
    assert "recognition.continuous = true" in js
    assert "recognition.interimResults = true" in js
    # The toggle is the only start path: listening starts only when the
    # user enables it, and the start is guarded on that intent.
    assert "wakeWordEnabled" in js
    assert "setWakeWordEnabled" in js
    assert "wakeWordToggle" in js
    assert 'addEventListener("change"' in js
    assert "if (!wakeWordEnabled" in js
    # Detection hands off to the normal voice flow (same as tapping the
    # voice button): the avatar's real "listening" state comes from
    # startVoiceRecording, not from a wake-word invention.
    assert "onWakeWordDetected" in js
    assert "stopWakeWordListening();" in js
    assert "startVoiceRecording();" in js
    # Restart loop with backoff for Chrome stopping recognition by
    # itself; repeated failures stop honestly instead of pretending.
    assert "scheduleWakeWordRestart" in js
    assert "WAKE_WORD_RESTART_BASE_MS" in js
    assert "WAKE_WORD_RESTART_MAX_MS" in js
    assert "WAKE_WORD_MAX_FAILURES" in js
    assert "Wake-word listening stopped after repeated errors" in js
    assert "turn it on again to retry" in js
    # Denied microphone: stop for real, uncheck the toggle, say so —
    # never silently retry a denied permission.
    assert '"not-allowed"' in js
    assert '"service-not-allowed"' in js
    assert "Microphone access was denied" in js
    # Stopping releases the microphone and clears the indicator.
    assert "recognition.stop()" in js
    assert "updateWakeWordIndicator" in js
    assert "wakeWordListening" in js
    # Push-to-talk and wake-word share the one recogniser: recording
    # pauses wake-word listening, and stopping resumes it when on.
    assert "if (wakeWordListening) stopWakeWordListening();" in js
    assert "if (wakeWordEnabled && !wakeWordListening) startWakeWordListening();" in js
    # Honest states, not invented ones: no new avatar state, and the
    # indicator is driven by the real listening flag only.
    assert "wakeWordListening ? " in js
    assert "Listening for “Hey Jarvis”…" in js
    assert "Wake word is off." in js


def test_mobile_companion_piece16_wake_word_css(client):
    """Verify the Piece 16 wake-word indicator styles: a muted,
    static pill — visually distinct from the recording banner's
    pulsing red, because waiting for the wake word is not recording."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    assert ".wake-word-indicator" in css
    assert ".wake-word-dot" in css
    indicator_block = css.split(".wake-word-indicator")[1].split("}")[0]
    assert "var(--text-muted)" in indicator_block
    # Static by design: no pulse animation on the waiting indicator.
    assert "animation" not in indicator_block
    assert "animation" not in css.split(".wake-word-dot")[1].split("}")[0]
    # The recording banner keeps its own distinct pulsing style.
    assert ".recording-banner" in css
    assert "pulse" in css


def test_mobile_companion_piece17_trace_panel_html(client):
    """Verify the Piece 17 trace panel ("Watch it think") in the Chat
    view: between the wake-word indicator and the chat stream, with
    its header, live status, steps list, and honest empty state."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    assert 'id="trace-panel"' in html
    assert 'id="trace-toggle-btn"' in html
    assert 'id="trace-status"' in html
    assert 'id="trace-steps"' in html
    assert "Watch it think" in html
    assert "Nothing running yet — send a message and watch Jarvis think." in html
    # Placement: after the wake-word indicator, before the chat stream.
    assert html.index('id="wake-word-indicator"') < html.index('id="trace-panel"') < html.index('id="chat-stream"')
    # Collapsed by default; expands while a request is in flight.
    assert "trace-collapsed" in html


def test_mobile_companion_piece17_streaming_chat_js(client):
    """Verify the Piece 17 streaming chat wiring in app.js: the stream
    is tried first via /api/chat/stream with SSE parsing, the reply
    bubble fills in as text events arrive, tool events drive the
    trace, `done` finalises the turn, and a no-event failure falls
    back once to the plain /api/chat path."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Stream first, same body + abort signal as /api/chat.
    assert '"/api/chat/stream"' in js
    assert "sendChatStream" in js
    # SSE parsing: ReadableStream reader + TextDecoder + line buffer
    # split on blank lines, `event:` / `data:` lines, JSON per event.
    assert "getReader" in js
    assert "TextDecoder" in js
    assert 'startsWith("event:")' in js
    assert 'startsWith("data:")' in js
    assert "JSON.parse(raw)" in js
    # Every event type in the contract is handled.
    assert '"meta"' in js
    assert '"text"' in js
    assert '"tool_call"' in js
    assert '"tool_result"' in js
    assert '"done"' in js
    assert '"error"' in js
    # The streaming bubble is created before the fetch and filled in
    # as text arrives; `done` finalises it with the authoritative
    # reply and the same tool pills as the non-streaming path.
    assert 'appendMessage("assistant", "")' in js
    assert "attachToolPills" in js
    assert "toolPillsHtml" in js
    # Post-reply behaviour is shared, not duplicated, across paths.
    assert "finishTurn" in js
    assert "finishTurn(streamResult.data)" in js
    # Fallback: exactly once, only when no event arrived yet.
    assert '"/api/chat"' in js
    assert "sendChatNonStreaming" in js
    assert '"fallback"' in js
    assert "error-shown" in js
    # A mid-stream death after events arrived keeps the partial text
    # and shows the timeout message — never a silent retry.
    assert "That took too long — please try again." in js
    assert "showStreamTimeout" in js
    assert "showStreamError" in js


def test_mobile_companion_stream_error_before_content_falls_back(client):
    """Regression (2026-12-10 00:15 IST): the stream endpoint died
    with a TypeError before the first chunk, so every chat showed
    'Something went wrong talking to Gemini' even though the
    non-streaming path worked. An `error` event that arrives before
    any reply text or tool work must fall back once to /api/chat —
    the `meta` trace step does not count as content. An error after
    text/tool events still shows the error with the partial text
    kept (no fallback once content arrived)."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # The stream tracks whether any reply content arrived yet.
    assert "let sawContent = false;" in js
    # Text and tool events mark content as arrived.
    assert "if (data.text) sawContent = true;" in js
    # The `error` branch falls back when nothing arrived yet, and
    # only shows the error once content exists.
    error_branch = js.split('} else if (type === "error") {')[1].split("streamOutcome = { outcome:")[0]
    assert "if (!sawContent)" in error_branch
    assert "showStreamError(message)" in js
    # The fallback outcome is still the single retry via /api/chat,
    # and the caller still removes the empty bubble first.
    assert '"fallback"' in js
    assert "sendChatNonStreaming" in js
    assert "if (streamBubble) streamBubble.remove();" in js


def test_mobile_companion_piece17_trace_panel_js(client):
    """Verify the Piece 17 trace panel wiring in app.js: steps come
    only from real SSE events (meta first step, tool calls pending
    until their result, done last), with real durations, auto-expand
    while thinking, and a header toggle afterwards."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    assert "trace-panel" in js
    assert "trace-steps" in js
    assert "traceResetTurn" in js
    assert "traceFinishTurn" in js
    assert "traceAddStep" in js
    assert "traceCompleteStep" in js
    # First step from `meta` only — fast path vs tool path, never guessed.
    assert "Direct answer — no tools needed" in js
    assert "Checking what tools are needed…" in js
    # tool_call → pending step; tool_result → done/failed + real ms.
    assert '"Called " + toolName' in js
    assert "tracePendingToolSteps" in js
    assert "Done in " in js
    # Auto-expand while a request is in flight; header toggles after.
    assert "traceSetExpanded" in js
    assert "trace-collapsed" in js
    # No new avatar state: thinking still comes from the existing
    # operation flag while the stream is open.
    assert "setOperationActive(true)" in js


def test_mobile_companion_piece17_trace_panel_css(client):
    """Verify the Piece 17 trace panel styles: token-driven, flat,
    static steps (no animation — reduced-motion safe), with pending
    amber, done green and failed red status dots."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    assert ".trace-panel" in css
    assert ".trace-toggle" in css
    assert ".trace-status" in css
    assert ".trace-steps" in css
    assert ".trace-step" in css
    assert ".trace-step-dot" in css
    assert ".trace-empty" in css
    # Status dots use the design tokens: amber pending, green done,
    # red failed.
    assert "var(--warning)" in css.split(".trace-step-dot")[1].split("}")[0]
    assert "var(--success)" in css.split(".trace-step-done .trace-step-dot")[1].split("}")[0]
    assert "var(--danger)" in css.split(".trace-step-failed .trace-step-dot")[1].split("}")[0]
    # Steps appear statically: no animation in any trace rule.
    trace_rules = [part.split("}")[0] for part in css.split(".trace-")[1:]]
    assert trace_rules
    assert all("animation" not in rule for rule in trace_rules)


def test_mobile_companion_piece21_extension_source_badge_js(client):
    """Piece 21: both confirmation renderers (Activity list and chat card)
    show a "via Browser extension" chip only for extension-staged
    actions (source === "extension")."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    assert "via Browser extension" in js
    assert js.count("via Browser extension") == 2
    assert 'action.source === "extension"' in js
    assert js.count('action.source === "extension"') == 2
    assert "confirmation-source" in js


def test_mobile_companion_piece21_extension_source_badge_css(client):
    """Piece 21: the source chip is a muted, static pill — no animation,
    design tokens only."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    assert ".confirmation-source" in css
    rule = css.split(".confirmation-source")[1].split("}")[0]
    assert "var(--text-secondary)" in rule
    assert "var(--radius-pill)" in rule
    assert "animation" not in rule


# --- Piece 22: real agent benchmarks + honest accuracy-vs-time chart ---
# The backend endpoint GET /api/benchmarks is built by a separate worker in
# parallel; these tests assert the frontend is written against its exact
# contract and shows honest empty/error states instead of invented numbers.


def test_mobile_companion_piece22_benchmarks_html(client):
    """Piece 22: the Activity view has a Benchmarks section after Recent
    actions, with the ids the loader needs."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    assert 'id="benchmarks-section"' in html
    assert 'id="benchmarks-content"' in html
    # Section sits inside the Activity view, after the actions list.
    activity = html.split('id="view-activity"')[1].split('id="view-devices"')[0]
    assert "Benchmarks" in activity
    assert activity.index("benchmarks-section") > activity.index('id="actions-list"')
    # Honest framing: real measured runs, not estimates.
    assert "real runs, not estimates" in activity
    # No hardcoded benchmark numbers in the served HTML.
    assert "benchmarks-content" in html


def test_mobile_companion_piece22_benchmarks_js(client):
    """Piece 22: the Companion fetches GET /api/benchmarks when the Activity
    view loads, renders a static inline-SVG step chart, and shows honest
    signed-out / error / empty states — never a fake chart."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Fetched exactly once per Activity load, via the shared apiFetch.
    # (Piece 23 fetches the same endpoint a second time, once per Status
    # load, through fetchStatusJson — hence the count of 2 below.)
    assert 'apiFetch("/api/benchmarks"' in js
    assert js.count('"/api/benchmarks"') == 2
    assert "loadBenchmarks" in js
    assert "renderBenchmarkChart" in js
    assert "renderBenchmarks" in js

    # Chart: inline SVG, step path, log-scaled time axis, no chart library.
    assert 'class="benchmark-chart"' in js
    assert "viewBox" in js
    assert "benchmark-chart-line" in js
    assert "benchmark-chart-dot" in js
    assert "Math.log10" in js

    # Honest states: signed-out, unavailable, load failure.
    assert "Sign in to see benchmarks." in js
    assert "Benchmarks are not available right now." in js
    assert "Benchmarks are not available right now — please try again." in js
    assert "No time-budget curve in this run." in js
    # 401 shows the signed-out state (no retry loop).
    assert "resp.status === 401" in js
    assert "benchmarksContent.innerHTML" in js

    # Every number rendered comes from the response: stats, tasks, excluded,
    # notes — all read off the payload, never a literal.
    assert "summary.accuracy_pct" in js
    assert "summary.succeeded" in js
    assert "data.total_tasks" in js
    assert "summary.mean_ms" in js
    assert "summary.median_ms" in js
    assert "data.generated_at" in js
    assert "by_time_budget_ms" in js
    assert "data.tasks" in js
    assert "data.excluded" in js
    assert "data.notes" in js


def test_mobile_companion_piece22_benchmarks_css(client):
    """Piece 22: Benchmarks styling uses design tokens only, is static
    (no animation), and stays fluid on phone widths."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    for cls in (".benchmark-card", ".benchmark-stats", ".benchmark-stat",
                ".benchmark-chart", ".benchmark-chart-line",
                ".benchmark-chart-dot", ".benchmark-grid-line",
                ".benchmark-axis-label", ".benchmark-task",
                ".benchmark-excluded", ".benchmark-notes"):
        assert cls in css
    # Tokens only: card background, accent line, muted labels.
    assert "var(--bg-card)" in css.split(".benchmark-card")[1].split("}")[0]
    assert "var(--accent)" in css.split(".benchmark-chart-line")[1].split("}")[0]
    # Static chart: no animation in any benchmark rule.
    bench_rules = [part.split("}")[0] for part in css.split(".benchmark-")[1:]]
    assert bench_rules
    assert all("animation" not in rule for rule in bench_rules)
    # Fluid width, no fixed pixel width that could overflow a phone.
    assert "width: 100%" in css.split(".benchmark-chart")[1].split("}")[0]
    assert "max-width: 720px" in css.split(".benchmark-card")[1].split("}")[0]


def test_mobile_companion_piece22_benchmarks_fixture_contract(client):
    """Piece 22: a FIXTURE payload in the exact GET /api/benchmarks contract
    shape (labelled as a fixture — NOT real data) is well-formed, and the
    served JS consumes every field of that contract. The endpoint itself is
    built by a parallel worker; this test pins the frontend to the contract
    so the two halves agree when they land."""
    fixture = {
        "suite": "jarvis-agent-benchmarks",
        "suite_version": 1,
        "generated_at": "2026-12-09T15:00:00+05:30",
        "total_tasks": 2,
        "tasks": [
            {"id": "fixture-task-1", "name": "Fixture task one", "category": "chat",
             "success": True, "duration_ms": 1200, "tool_calls": 2,
             "detail": "Fixture detail, not a real result."},
            {"id": "fixture-task-2", "name": "Fixture task two", "category": "tools",
             "success": False, "duration_ms": 800, "tool_calls": 1,
             "detail": "Fixture detail, not a real result."},
        ],
        "summary": {
            "accuracy_pct": 50.0,
            "succeeded": 1,
            "mean_ms": 1000.0,
            "median_ms": 1000.0,
            "by_time_budget_ms": [
                {"budget_ms": 1000, "accuracy_pct": 50.0},
                {"budget_ms": 5000, "accuracy_pct": 50.0},
            ],
        },
        "excluded": [{"id": "fixture-excluded-1", "reason": "Fixture exclusion reason."}],
        "notes": "Fixture note: this payload is test data only, not a real benchmark run.",
    }
    # The fixture itself is contract-shaped and internally consistent.
    assert fixture["suite"] == "jarvis-agent-benchmarks"
    assert fixture["suite_version"] == 1
    assert fixture["summary"]["succeeded"] <= fixture["total_tasks"]
    assert len(fixture["tasks"]) == fixture["total_tasks"]
    assert 0 <= fixture["summary"]["accuracy_pct"] <= 100
    budgets = [p["budget_ms"] for p in fixture["summary"]["by_time_budget_ms"]]
    assert budgets == sorted(budgets)
    assert all(0 <= p["accuracy_pct"] <= 100 for p in fixture["summary"]["by_time_budget_ms"])

    # The served JS reads every contract field the fixture carries.
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text
    for field in ("accuracy_pct", "succeeded", "mean_ms", "median_ms",
                  "by_time_budget_ms", "budget_ms", "generated_at",
                  "total_tasks", "tool_calls", "duration_ms", "excluded",
                  "notes", "detail", "category"):
        assert field in js


# --- Piece 23: Companion "System Status" view ---
# A dedicated Status sidebar view (not a section inside Activity) with one
# honest row per part of Jarvis, each fetched live from its real endpoint.
# The backend endpoints are built by a parallel worker; these tests assert
# the frontend is written against their exact contracts and shows honest
# per-endpoint failure / signed-out states instead of invented statuses.


def test_mobile_companion_piece23_status_html(client):
    """Piece 23: the Status nav item sits after Devices (Settings stays
    last), the Status view section exists with the ids the loader needs,
    and the Settings sections the Status rows link to have ids."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    assert 'id="nav-status"' in html
    assert 'data-view="status"' in html
    assert 'id="view-status"' in html
    assert 'id="status-list"' in html
    assert 'id="status-summary"' in html
    assert 'id="status-refresh-btn"' in html
    # Sidebar order: Status after Devices, before Settings (Settings last).
    assert html.index('id="nav-devices"') < html.index('id="nav-status"') < html.index('id="nav-settings"')
    # View order: Status section after Devices, before Settings.
    assert html.index('id="view-devices"') < html.index('id="view-status"') < html.index('id="view-settings"')
    # Eyebrow numbering follows the new order (Status 07, Capabilities 08,
    # Settings 09 — Piece 24 inserts Capabilities before Settings).
    status = html.split('id="view-status"')[1].split('id="view-capabilities"')[0]
    assert "Status" in status
    assert "checked live from the server" in status
    assert '<span class="eyebrow-num">07</span>' in status
    settings = html.split('id="view-settings"')[1]
    assert '<span class="eyebrow-num">09</span>' in settings
    # Jump targets for the Status rows' action buttons.
    for section_id in ("settings-key-section", "settings-devices-section",
                       "settings-notifications-section", "settings-extension-section"):
        assert f'id="{section_id}"' in html
    # Honest framing: nothing here is assumed.
    assert "nothing here is assumed" in status


def test_mobile_companion_piece23_status_js(client):
    """Piece 23: the Companion registers the status view, fetches each
    real endpoint independently when it is shown (plus on Refresh), and
    derives every row state from the response — never hardcoded."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Plumbing: "status" is a real view, loaded on show and on Refresh.
    assert '"status"' in js
    assert 'if (name === "status") loadStatus();' in js
    assert "loadStatus" in js
    assert "status-refresh-btn" in js
    assert "statusRefreshBtn" in js
    assert "statusListEl" in js

    # Every endpoint is fetched exactly once per Status load, through the
    # per-endpoint fetchStatusJson wrapper (which itself calls apiFetch).
    assert "async function fetchStatusJson" in js
    assert "apiFetch(endpoint" in js
    for endpoint in ("/api/health", "/api/auth/key/status",
                     "/api/connectors/catalog", "/api/notifications/status",
                     "/api/devices", "/api/extension/tokens", "/api/benchmarks"):
        assert f'fetchStatusJson("{endpoint}"' in js
    assert js.count('"/api/benchmarks"') == 2

    # All five honest states, and the per-endpoint failure wording.
    for state in ("Working", "Needs attention", "Off", "Not set up", "Unknown"):
        assert f'"{state}"' in js
    assert "Unknown — could not check" in js
    assert "STATUS_UNKNOWN_DETAIL" in js
    # Signed-out: plain sign-in wording, no fake statuses.
    assert "Sign in to see system status." in js
    assert "nothing is checked while you\\'re signed out" in js
    assert "Sign in to check" in js
    assert "Your session expired — sign in again" in js
    # 401 is handled per endpoint (signed-out), not as a generic failure.
    assert "signedOut" in js
    assert "resp.status === 401" in js

    # The chat row is honest about what Working means: key configured,
    # NOT a confirmed live reply.
    assert "Key configured — send a message to confirm a live reply" in js
    # The fallback key field is treated as optional (may be absent).
    assert "gemini_fallback_configured" in js
    assert "Fallback key: unknown." in js

    # Every contract field the rows read.
    for field in ("has_key", "valid", "hint", "search_configured",
                  "search_provider", "missing_scopes", "account_email",
                  "vapid_configured", "enabled", "subscriptions_count",
                  "briefing_notifications_enabled", "briefing_last_sent_date",
                  "last_seen_at", "tokens", "summary.accuracy_pct",
                  "data.total_tasks"):
        assert field in js

    # Devices reuse the Piece 7 five-minute staleness rule — no new
    # threshold invented here.
    assert "PRESENCE_OFFLINE_AFTER_MS" in js
    assert "5 * 60 * 1000" in js

    # Action buttons jump to the view / Settings section that can fix it.
    assert "goToStatusAction" in js
    assert "settings-key-section" in js
    assert "settings-notifications-section" in js
    assert "settings-extension-section" in js
    assert "Open Settings → Your Gemini key" in js
    assert "Open Connectors" in js
    assert "Open Devices" in js
    # Rows are rendered from data only: no token value is ever rendered
    # (the extension row shows a count, never a token).
    assert "extension tokens" in js.lower()
    assert "never a token value" in js.lower()


def test_mobile_companion_piece23_status_css(client):
    """Piece 23: Status styling uses design tokens only, is static
    (no animation), and stays fluid on phone widths."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    for cls in (".status-list", ".status-row", ".status-row-head",
                ".status-row-title", ".status-row-detail", ".status-row-note",
                ".status-row-action"):
        assert cls in css
    # Tokens only: card background, primary text, secondary detail text.
    assert "var(--bg-card)" in css.split(".status-row")[1].split("}")[0]
    assert "var(--text-primary)" in css.split(".status-row-title")[1].split("}")[0]
    assert "var(--text-secondary)" in css.split(".status-row-detail")[1].split("}")[0]
    # Radii follow the design system (8px cards), pills only for badges.
    assert "var(--radius-md)" in css.split(".status-row")[1].split("}")[0]
    # Static rows: no animation in the Piece 23 status rules.
    status_css = css.split("/* --- Piece 23")[1].split("/* --- Settings view ---")[0]
    assert "animation" not in status_css
    # Fluid width, no fixed pixel width that could overflow a phone.
    assert "max-width: 720px" in css.split(".status-list")[1].split("}")[0]


def test_mobile_companion_piece23_status_fixture_contract(client):
    """Piece 23: FIXTURE payloads in the exact shapes of the endpoints the
    Status view reads (labelled as fixtures — NOT real data) are
    well-formed, and the served JS consumes every field of those
    contracts. The backend endpoints are built by a parallel worker;
    this test pins the frontend to the contracts so the two halves
    agree when they land."""
    key_fixture = {"has_key": True, "hint": "…fixture-hint",
                   "created_at": "2026-12-09T00:00:00+00:00", "valid": True}
    health_fixture = {"status": "ok", "search_configured": True,
                      "search_provider": "tavily",
                      "gemini_fallback_configured": False}
    catalog_fixture = {"connectors": [
        {"id": "gmail", "name": "Gmail", "category": "Google",
         "provider": "google", "status": "connected", "description": "",
         "permission": "", "account_email": "fixture@example.com",
         "missing_scopes": []},
        {"id": "calendar", "name": "Google Calendar", "category": "Google",
         "provider": "google", "status": "available", "description": "",
         "permission": "", "account_email": "fixture@example.com",
         "missing_scopes": ["https://www.googleapis.com/auth/calendar.readonly"]},
    ], "counts": {"total": 2, "connected": 1, "available": 1, "coming_soon": 0}}
    notif_fixture = {"vapid_configured": True, "enabled": True,
                     "subscriptions_count": 1,
                     "briefing_notifications_enabled": False,
                     "briefing_last_sent_date": None}
    devices_fixture = [{"device_id": "fixture-device", "name": "Fixture laptop",
                        "device_type": "laptop", "status": "approved",
                        "last_seen_at": "2026-12-09T16:00:00+00:00"}]
    extension_fixture = {"tokens": [{"id": "fixture-token", "name": "Fixture Chrome",
                                     "hint": "exttok_…fixture",
                                     "created_at": "2026-12-09T00:00:00+00:00",
                                     "last_used_at": None}]}
    bench_fixture = {"suite": "jarvis-agent-benchmarks", "suite_version": 1,
                     "generated_at": "2026-12-09T15:00:00+05:30", "total_tasks": 2,
                     "summary": {"accuracy_pct": 50.0, "succeeded": 1,
                                 "mean_ms": 1000.0, "median_ms": 1000.0,
                                 "by_time_budget_ms": []}}

    # The fixtures themselves are contract-shaped and internally consistent.
    assert key_fixture["has_key"] is True
    assert health_fixture["search_configured"] is True
    google_items = [c for c in catalog_fixture["connectors"] if c["provider"] == "google"]
    assert len(google_items) == 2
    assert sum(1 for c in google_items if c["status"] == "connected") == 1
    assert catalog_fixture["counts"]["connected"] == 1
    assert notif_fixture["subscriptions_count"] == 1
    assert devices_fixture[0]["status"] == "approved"
    # The extension fixture carries metadata only: no full token value.
    assert extension_fixture["tokens"][0]["hint"].startswith("exttok_")
    assert "token" not in extension_fixture["tokens"][0]
    assert bench_fixture["summary"]["succeeded"] <= bench_fixture["total_tasks"]

    # The served JS reads every contract field the fixtures carry.
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text
    for field in ("has_key", "hint", "created_at", "valid",
                  "search_configured", "search_provider",
                  "gemini_fallback_configured", "provider", "status",
                  "missing_scopes", "account_email", "vapid_configured",
                  "enabled", "subscriptions_count",
                  "briefing_notifications_enabled", "briefing_last_sent_date",
                  "device_id", "last_seen_at", "tokens",
                  "summary.accuracy_pct", "succeeded", "total_tasks",
                  "generated_at"):
        assert field in js


def test_mobile_companion_piece24_capabilities_html(client):
    """Piece 24: the Capabilities nav item sits after Status (Settings
    stays last), the Capabilities view exists with the ids the loader
    needs, and the search box is present."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    assert 'id="nav-capabilities"' in html
    assert 'data-view="capabilities"' in html
    assert 'id="view-capabilities"' in html
    assert 'id="capabilities-list"' in html
    assert 'id="capabilities-summary"' in html
    assert 'id="capabilities-refresh-btn"' in html
    assert 'id="capabilities-search-input"' in html
    # Sidebar order: Capabilities after Status, before Settings.
    assert html.index('id="nav-status"') < html.index('id="nav-capabilities"') < html.index('id="nav-settings"')
    # View order: Capabilities section after Status, before Settings.
    assert html.index('id="view-status"') < html.index('id="view-capabilities"') < html.index('id="view-settings"')
    # Eyebrow numbering follows the new order (Capabilities 08, Settings 09).
    caps = html.split('id="view-capabilities"')[1].split('id="view-settings"')[0]
    assert "What Jarvis can do" in caps
    assert '<span class="eyebrow-num">08</span>' in caps
    # Honest framing: the list comes from the server, nothing hardcoded.
    assert "straight from the server" in caps


def test_mobile_companion_piece24_capabilities_js(client):
    """Piece 24: the Companion registers the capabilities view, fetches
    GET /api/tools when it is shown (plus on Refresh), groups tools by
    category, shows an honest chip for tools that need something, and
    lets an example prompt fill the chat input and switch to Chat."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Plumbing: "capabilities" is a real view, loaded on show and on Refresh.
    assert '"capabilities"' in js
    assert 'if (name === "capabilities") loadCapabilities();' in js
    assert "loadCapabilities" in js
    assert "capabilities-refresh-btn" in js
    assert "capabilitiesRefreshBtn" in js
    assert "capabilitiesListEl" in js
    assert "capabilitiesSearchInput" in js

    # The one real source: GET /api/tools, fetched through apiFetch.
    assert 'apiFetch("/api/tools"' in js
    assert '"/api/tools"' in js
    # Grouped by the response's category; tools rendered from data only.
    assert "renderCapabilities" in js
    assert "tool.category" in js
    assert "capabilities-group" in js
    assert "capability-card" in js
    assert "tool.description" in js
    # No hardcoded tool list, descriptions or counts in the shipped code:
    # the only per-tool data in the frontend is the example-prompt lookup.
    assert "CAPABILITY_EXAMPLES" in js
    assert "capability-example" in js
    # The example lookup is keyed by real registry tool names, and a tool
    # with no lookup entry renders with no example rather than an invented one.
    for tool_name in ("create_reminder", "list_gmail_messages",
                      "get_daily_briefing", "web_search", "list_memories"):
        assert f'"{tool_name}"' in js
    assert "Remind me to call Kunal at 6 pm" in js
    assert "no example" in js.lower()

    # Requires chip: known values in plain words, unknown values shown
    # as-is ("Needs: <value>"), never hidden; "none" shows no chip.
    assert "capabilityRequiresLabel" in js
    assert "Needs: Google connection" in js
    assert "Needs: paired device" in js
    assert '"Needs: " + requires' in js
    assert 'requires === "none"' in js

    # Search: client-side, instant, matches name / description / category.
    assert "capabilityMatches" in js
    assert "applyCapabilitiesFilter" in js
    assert 'addEventListener("input", applyCapabilitiesFilter)' in js
    assert "No tools match" in js

    # Signed-out: plain sign-in wording, no fake list. Endpoint failing
    # otherwise: plain unavailable wording, no fake list.
    assert "Sign in to see what Jarvis can do." in js
    assert "Capabilities are not available right now." in js
    assert "CAPABILITIES_SIGNIN" in js
    assert "CAPABILITIES_UNAVAILABLE" in js
    # 401 is handled as signed-out, not as a generic failure.
    assert "resp.status === 401" in js

    # Example tap: fills the real chat input (#command-input) and
    # switches to Chat — it fills, it does not send.
    assert 'showView("chat")' in js
    assert "commandInput.value = example" in js
    assert "commandInput.focus()" in js
    # The tap handler is bound per rendered example button, and the
    # handler does not call the send path.
    assert 'card.querySelector(".capability-example")' in js


def test_mobile_companion_piece24_capabilities_css(client):
    """Piece 24: Capabilities styling uses design tokens only, is static
    (no animation), and stays fluid on phone widths."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    for cls in (".capabilities-list", ".capabilities-group",
                ".capabilities-group-title", ".capability-card",
                ".capability-card-head", ".capability-name",
                ".capability-requires", ".capability-desc",
                ".capability-example"):
        assert cls in css
    # Tokens only: card background, primary name text, secondary desc text.
    assert "var(--bg-card)" in css.split(".capability-card")[1].split("}")[0]
    assert "var(--text-primary)" in css.split(".capability-name")[1].split("}")[0]
    assert "var(--text-secondary)" in css.split(".capability-desc")[1].split("}")[0]
    # Radii follow the design system (8px cards), pills only for chips.
    assert "var(--radius-md)" in css.split(".capability-card")[1].split("}")[0]
    # The requires chip is a badge pill (999px via the shared .badge rule).
    assert "capability-requires" in css
    # Static cards: no animation in the Piece 24 capabilities rules.
    caps_css = css.split("/* --- Piece 24")[1].split("/* --- Settings view ---")[0]
    assert "animation" not in caps_css
    # Fluid width, no fixed pixel width that could overflow a phone.
    assert "max-width: 720px" in css.split(".capabilities-list")[1].split("}")[0]


def test_mobile_companion_piece24_capabilities_fixture_contract(client):
    """Piece 24: a FIXTURE payload in the exact shape GET /api/tools
    returns (labelled as a fixture — NOT real data) is well-formed, and
    the served JS consumes every field of that contract. The backend
    endpoint is built by a parallel worker; this test pins the frontend
    to the contract so the two halves agree when they land."""
    tools_fixture = [
        {"name": "create_reminder", "description": "Create and store a local reminder on the laptop with title and due time.",
         "category": "Reminders", "requires": "none"},
        {"name": "list_gmail_messages", "description": "List recent Gmail message headers (sender, subject, date, snippet).",
         "category": "Google", "requires": "google"},
        {"name": "send_device_command", "description": "Send an allowlisted command to one of the user's approved devices.",
         "category": "Devices", "requires": "device"},
        {"name": "web_search", "description": "Search the web using an official search API to retrieve a small number of factual results.",
         "category": "Search", "requires": "none"},
        {"name": "future_fixture_tool", "description": "A fixture-only tool with a requires value the frontend has never seen.",
         "category": "Search", "requires": "pairing"},
    ]

    # The fixture itself is contract-shaped and internally consistent.
    assert all(set(t) == {"name", "description", "category", "requires"} for t in tools_fixture)
    assert len({t["name"] for t in tools_fixture}) == len(tools_fixture)
    categories = {t["category"] for t in tools_fixture}
    assert categories == {"Reminders", "Google", "Devices", "Search"}
    google_tools = [t for t in tools_fixture if t["requires"] == "google"]
    assert len(google_tools) == 1
    # A "Coming soon" connector tool never appears in the fixture: the
    # endpoint does not return them, and the frontend adds none.
    assert not any("coming soon" in t["description"].lower() for t in tools_fixture)

    # The served JS reads every contract field the fixture carries, and
    # renders unknown `requires` values as "Needs: <value>" (the fixture's
    # "pairing" value must survive, not be hidden).
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text
    for field in ("tool.name", "tool.description", "tool.category", "tool.requires"):
        assert field in js
    assert '"Needs: " + requires' in js
    # Every fixture tool name has an example prompt in the lookup except
    # the invented fixture-only tool — which must render with no example
    # rather than an invented one.
    for tool_name in ("create_reminder", "list_gmail_messages",
                      "send_device_command", "web_search"):
        assert f'"{tool_name}"' in js
    assert "future_fixture_tool" not in js


def test_mobile_reminders_recurring_frontend(client):
    """Piece 25: recurring reminders in the Companion — a creation form
    with a recurrence picker, a recurrence chip on recurring rows, and
    delete/complete wording that says what happens to the series."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    # New-reminder form at the top of the Library → Reminders tab.
    assert 'id="new-reminder-form"' in html
    assert 'id="new-reminder-title"' in html
    assert 'id="new-reminder-due"' in html
    assert 'id="new-reminder-notes"' in html
    assert 'id="new-reminder-status"' in html
    assert 'id="new-reminder-submit"' in html
    # Recurrence picker: None / Daily / Weekly, plus Mon–Sun weekday
    # chips (Mon=0..Sun=6) shown for Weekly.
    assert 'data-recurrence="none"' in html
    assert 'data-recurrence="daily"' in html
    assert 'data-recurrence="weekly"' in html
    assert 'id="new-reminder-weekdays"' in html
    for day, name in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
        assert f'data-day="{day}"' in html
        assert f">{name}</button>" in html

    js_res = client.get("/mobile/app.js")
    assert js_res.status_code == 200
    js = js_res.text

    # The form POSTs title + free-text due time + notes + recurrence,
    # with recurrence_days only for weekly.
    assert "function recurrenceLabel" in js
    assert "recurrence_days" in js
    assert "recurrence: newReminderRecurrence" in js
    assert 'body.recurrence_days = [...newReminderWeekdays]' in js
    assert '"Sign in to create reminders."' in js
    assert '"Reminder added."' in js
    # Weekly with no weekday picked is refused before any request.
    assert "Pick at least one weekday for a weekly reminder." in js

    # Recurrence display: a chip slot on library items, daily label and
    # Mon–Sun short day names joined with " · ". A missing recurrence
    # is one-time ("none") — no chip is rendered for it.
    assert "opts.chip" in js
    assert "library-item-chip" in js
    assert 'return "Daily"' in js
    assert '"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"' in js
    assert 'join(" · ")' in js
    assert "chip: recurrenceLabel(r)" in js

    # Delete says it stops the whole series for recurring reminders;
    # one-time reminders keep the existing confirm text.
    assert "Delete this recurring reminder ('" in js
    assert "This stops the whole series." in js
    assert "Delete this reminder ('" in js
    # Complete says the series continues, with the rescheduled next
    # due time from the PATCH response when the server returns one.
    assert "Done for this occurrence — the series continues" in js
    assert "(next: " in js
    assert "doneData.due_time" in js

    css_res = client.get("/mobile/style.css")
    assert css_res.status_code == 200
    css = css_res.text
    # 999px pill chip + form card, in the existing design tokens.
    assert ".new-reminder-form" in css
    assert ".library-item-chip" in css
    assert ".recurrence-picker" in css


def test_mobile_companion_piece26_chat_search_html(client):
    """Piece 26: the Chat view has a search row above the message list
    (form + input + Search + Clear) and a hidden results panel with a
    status line; the input never takes focus on load."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    assert 'id="chat-search-form"' in html
    assert 'id="chat-search-input"' in html
    assert 'id="chat-search-btn"' in html
    assert 'id="chat-search-clear-btn"' in html
    assert 'id="chat-search-results"' in html
    assert 'id="chat-search-status"' in html
    assert 'id="chat-search-list"' in html
    # Placement: inside the Chat view, above the message list.
    assert html.index('id="view-chat"') < html.index('id="chat-search-form"') < html.index('id="chat-stream"')
    # The form is a search form; the buttons are a submit and a plain
    # button (Clear must not submit anything).
    search_form = html.split('id="chat-search-form"')[1].split("</form>")[0]
    assert 'role="search"' in search_form
    assert 'placeholder="Search chat history…"' in search_form
    assert 'type="submit"' in search_form
    assert 'type="button"' in search_form
    assert "Clear" in search_form
    # Results start hidden; the input never autofocuses on load.
    assert 'id="chat-search-results" class="chat-search-results" hidden' in html
    assert "autofocus" not in search_form


def test_mobile_companion_piece26_chat_search_js(client):
    """Piece 26: the Companion debounces typing into
    GET /api/chat/history/search, renders results with a highlighted
    snippet and timestamp, jumps to the message in the loaded stream
    (or expands the full text when it is not loaded), and shows
    honest signed-out / unavailable / no-results states. Read-only:
    the search is a GET with no send path."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Plumbing: the search form, input and clear button are wired.
    assert "chatSearchForm" in js
    assert "chatSearchInput" in js
    assert "chatSearchClearBtn" in js
    assert "chatSearchResultsEl" in js
    assert "chatSearchStatusEl" in js
    assert "chatSearchListEl" in js

    # The one real source: GET /api/chat/history/search?q=...,
    # fetched through apiFetch, no method override (a plain GET).
    assert 'apiFetch("/api/chat/history/search?q=" + encodeURIComponent(q), { cache: "no-store" })' in js
    assert "runChatSearch" in js
    # Debounced typing (300 ms) + immediate search on submit.
    assert "CHAT_SEARCH_DEBOUNCE_MS = 300" in js
    assert "scheduleChatSearch" in js
    assert 'chatSearchInput.addEventListener("input"' in js
    assert 'chatSearchForm.addEventListener("submit"' in js
    assert "e.preventDefault()" in js
    # The search input is never focused on load, and typing in it
    # never sends a chat message.
    assert "chatSearchInput.focus()" not in js
    assert "scheduleChatSearch(chatSearchInput.value)" in js

    # Defensive field handling: both spellings of every field.
    assert "normalizeChatSearchResult" in js
    assert "data.results" in js
    assert "data.messages" in js
    assert "raw.content" in js
    assert "raw.text" in js
    assert "raw.message" in js
    assert "raw.role" in js
    assert "raw.sender" in js
    assert "raw.created_at" in js
    assert "raw.timestamp" in js
    assert "raw.id" in js
    assert "raw.message_id" in js
    assert "raw.index" in js
    assert "raw.position" in js
    # Total/count both accepted for the result count.
    assert "data.total" in js
    assert "data.count" in js

    # Rendering: snippet with the keyword highlighted, role + time.
    assert "chatSearchSnippet" in js
    assert "<mark>" in js
    assert "renderChatSearchResults" in js
    assert "chat-search-result-snippet" in js
    assert "chat-search-result-role" in js
    assert "chat-search-result-time" in js

    # Tap a result: jump to the message in the loaded stream.
    assert "jumpToChatSearchResult" in js
    assert "findLoadedChatMessageEl" in js
    assert "scrollIntoView" in js
    assert "chat-search-jump-highlight" in js
    assert "data-history-index" in js
    assert "loadedChatHistory" in js
    # History messages are tagged when rendered, so the jump has a
    # target; live chat messages are not.
    assert "dataset.historyIndex" in js
    assert "dataset.historyId" in js
    assert "dataset.createdAt" in js
    # Not loaded / not in the stream: the full text expands in place.
    assert "chat-search-result-full" in js
    assert "chat-search-result-expanded" in js

    # Honest states, no fake results.
    assert "Sign in to search your chat history." in js
    assert "Search is not available right now." in js
    assert 'No messages match "' in js
    assert "CHAT_SEARCH_SIGNIN" in js
    assert "CHAT_SEARCH_UNAVAILABLE" in js
    # 401 is signed-out, not a generic failure; a stale (superseded)
    # response is dropped, never rendered.
    assert "resp.status === 401" in js
    assert "seq !== chatSearchSeq" in js


def test_mobile_companion_piece26_chat_search_css(client):
    """Piece 26: search styling uses design tokens only, is static
    (no animation), and the match highlight reuses the accent tint."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    for cls in (".chat-history-search", ".chat-search-results",
                ".chat-search-list", ".chat-search-result",
                ".chat-search-result-head", ".chat-search-result-role",
                ".chat-search-result-time", ".chat-search-result-snippet",
                ".chat-search-result-full",
                ".chat-search-jump-highlight"):
        assert cls in css
    # Tokens only: card background, primary text, secondary snippet.
    # (Split on ".chat-search-result {" with the brace: the bare class
    # name is also a prefix of .chat-search-results and the other
    # .chat-search-result-* rules.)
    assert "var(--bg-card)" in css.split(".chat-search-result {")[1].split("}")[0]
    assert "var(--text-primary)" in css.split(".chat-search-result-role")[1].split("}")[0]
    assert "var(--text-secondary)" in css.split(".chat-search-result-snippet")[1].split("}")[0]
    # The <mark> highlight is the accent tint, not a new colour.
    assert "var(--accent-soft)" in css.split(".chat-search-result-snippet mark")[1].split("}")[0]
    # Radii follow the design system (8px cards).
    assert "var(--radius-md)" in css.split(".chat-search-result {")[1].split("}")[0]
    # Static: no animation in the Piece 26 rules; the jump highlight
    # is a plain accent outline.
    piece26_css = css.split("/* --- Piece 26")[1].split("/* --- Settings view ---")[0]
    assert "animation" not in piece26_css
    assert "var(--accent)" in css.split(".chat-search-jump-highlight")[1].split("}")[0]
    # The hidden results panel stays hidden until a search runs.
    assert ".chat-search-results[hidden]" in css
    assert ".chat-search-result-full[hidden]" in css


def test_mobile_companion_piece26_chat_search_fixture_contract(client):
    """Piece 26: FIXTURE payloads in the exact shapes
    GET /api/chat/history/search may return (labelled as fixtures —
    NOT real data) are well-formed, and the served JS consumes every
    field of the contract in both spellings. The backend endpoint is
    built by a parallel worker; this test pins the frontend to the
    contract so the two halves agree when they land."""
    # Spelling A: results / content / role / created_at / id.
    results_fixture_a = [
        {"content": "Remind me to call Kunal at 6 pm about the NEXA demo",
         "role": "user", "created_at": "2026-12-09T10:00:00+05:30", "id": "msg-1"},
        {"content": "Done — I will remind you to call Kunal at 6 pm.",
         "role": "assistant", "created_at": "2026-12-09T10:00:05+05:30", "id": "msg-2"},
    ]
    # Spelling B: messages / text / sender / timestamp / message_id.
    results_fixture_b = [
        {"text": "What is the system status of my laptop?",
         "sender": "user", "timestamp": "2026-12-09T11:00:00+05:30",
         "message_id": "msg-3"},
    ]

    # Each fixture is contract-shaped: text + role + timestamp, and
    # the two spellings never mix inside one record.
    for r in results_fixture_a:
        assert set(r) == {"content", "role", "created_at", "id"}
        assert r["role"] in ("user", "assistant")
    for r in results_fixture_b:
        assert set(r) == {"text", "sender", "timestamp", "message_id"}
        assert r["sender"] in ("user", "assistant")
    # The keyword the UI highlights is present in the fixture text.
    assert "Kunal" in results_fixture_a[0]["content"]
    assert "status" in results_fixture_b[0]["text"]
    # The cap is server-side (20): fixtures stay well under it.
    assert len(results_fixture_a) + len(results_fixture_b) <= 20

    # The served JS reads every contract field in both spellings.
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text
    for field in ("raw.content", "raw.text", "raw.role", "raw.sender",
                  "raw.created_at", "raw.timestamp", "raw.id",
                  "raw.message_id", "data.results", "data.messages",
                  "data.total", "data.count"):
        assert field in js
    # The fixture ids are not hardcoded anywhere in the frontend.
    assert "msg-1" not in js
    assert "msg-3" not in js


def test_mobile_companion_piece27_shortcuts_html(client):
    """Piece 27: the Chat-view footer has a shortcuts row above the
    input (header + note + Add affordance, chips container, status
    line, hidden add form with label + prompt fields). The note makes
    the send-on-tap difference from the Capabilities examples visible."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    assert 'id="shortcuts-row"' in html
    assert 'id="shortcuts-chips"' in html
    assert 'id="shortcuts-status"' in html
    assert 'id="shortcuts-add-btn"' in html
    assert 'id="shortcuts-add-form"' in html
    assert 'id="shortcuts-label-input"' in html
    assert 'id="shortcuts-prompt-input"' in html
    assert 'id="shortcuts-save-btn"' in html
    assert 'id="shortcuts-cancel-btn"' in html
    # Placement: inside the footer, above the input row — and below
    # the Piece 26 search box, which lives in the chat content.
    assert html.index('id="app-footer"') < html.index('id="shortcuts-row"') < html.index('class="input-row"')
    assert html.index('id="chat-search-form"') < html.index('id="shortcuts-row"')
    # The note states the send-on-tap behaviour plainly.
    assert "Tap a shortcut to send it" in html
    # The add form starts hidden and is a real form (submit saves).
    assert 'id="shortcuts-add-form" class="shortcuts-add-form" hidden' in html
    add_form = html.split('id="shortcuts-add-form"')[1].split("</form>")[0]
    assert 'type="submit"' in add_form
    assert 'type="button"' in add_form
    assert "Cancel" in add_form
    assert 'aria-expanded="false"' in html
    assert 'aria-controls="shortcuts-add-form"' in html
    assert "+ Add shortcut" in html


def test_mobile_companion_piece27_shortcuts_js(client):
    """Piece 27: the Companion fetches GET /api/shortcuts when the
    Chat view is shown (and after auth resolves / add / delete),
    renders label-only chips, sends a tapped chip through the same
    send path as typing, adds via POST, deletes via DELETE with a ×
    that cannot trigger a send, and shows honest empty / signed-out /
    unavailable states. No shortcut is hardcoded."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # Plumbing: row, chips, status, add affordance + form fields.
    assert "shortcutsRow" in js
    assert "shortcutsChipsEl" in js
    assert "shortcutsStatusEl" in js
    assert "shortcutsAddBtn" in js
    assert "shortcutsAddForm" in js
    assert "shortcutsLabelInput" in js
    assert "shortcutsPromptInput" in js
    assert "shortcutsCancelBtn" in js

    # The one real source: GET /api/shortcuts through apiFetch.
    assert 'apiFetch("/api/shortcuts", { cache: "no-store" })' in js
    assert "loadShortcuts" in js
    assert "renderShortcuts" in js
    assert "normalizeShortcut" in js
    # Loaded when the Chat view is shown and once auth resolves.
    assert 'if (name === "chat") { loadShortcuts();' in js
    assert "loadShortcuts();" in js
    # The list accepts a bare array or {shortcuts: [...]} / {items: [...]}.
    assert "data.shortcuts" in js
    assert "data.items" in js
    assert "Array.isArray(data)" in js

    # Tap a chip = SEND through the same path as typing (askJarvis
    # fills the input and calls handleSendCommand); the send logic
    # is not duplicated in the shortcuts code.
    assert "askJarvis(sc.prompt)" in js
    assert "shortcut-chip-send" in js
    assert "handleSendCommand" in js
    # The × deletes (DELETE /api/shortcuts/{id}) and stops the click
    # from reaching the send button.
    assert "deleteShortcut" in js
    assert 'apiFetch("/api/shortcuts/" + encodeURIComponent(id), { method: "DELETE" })' in js
    assert "shortcut-chip-delete" in js
    assert "e.stopPropagation()" in js
    # Add: POST /api/shortcuts {label, prompt}; empty label/prompt
    # refused client-side before any fetch.
    assert "saveShortcut" in js
    assert 'method: "POST"' in js
    assert 'body: JSON.stringify({ label: label, prompt: prompt })' in js
    assert "Add a label and a prompt to save a shortcut." in js
    assert 'shortcutsAddForm.addEventListener("submit"' in js
    assert "e.preventDefault()" in js
    # The list reloads after a successful add and after a delete.
    assert js.count("await loadShortcuts()") >= 2

    # Honest states, no fake chips.
    assert "Sign in to use shortcuts." in js
    assert "Shortcuts are not available right now." in js
    assert "No shortcuts yet — save a prompt you use often." in js
    assert "SHORTCUTS_SIGNIN" in js
    assert "SHORTCUTS_UNAVAILABLE" in js
    assert "SHORTCUTS_EMPTY" in js
    # 401 is signed-out, not a generic failure; the cap error is the
    # server's wording, shown plainly (built from the SHORTCUTS_CAP
    # constant, so the literal is split across the concatenation).
    assert "resp.status === 401" in js
    assert '"You can save up to " + SHORTCUTS_CAP + " shortcuts."' in js
    assert "SHORTCUTS_CAP = 20" in js
    # A 404 on delete resyncs instead of leaving a stale chip.
    assert "resp.status === 404" in js
    assert "That shortcut is no longer saved." in js


def test_mobile_companion_piece27_shortcuts_css(client):
    """Piece 27: shortcuts styling uses design tokens only, is static
    (no animation), and chips are 999px pills like the quick chips."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    for cls in (".shortcuts-row", ".shortcuts-head", ".shortcuts-title",
                ".shortcuts-note", ".shortcuts-add-btn",
                ".shortcuts-chips", ".shortcut-chip",
                ".shortcut-chip-send", ".shortcut-chip-delete",
                ".shortcuts-status", ".shortcuts-add-form",
                ".shortcuts-add-actions"):
        assert cls in css
    # Tokens only: elevated chip background, secondary label text.
    assert "var(--bg-elevated)" in css.split(".shortcut-chip {")[1].split("}")[0]
    assert "var(--text-secondary)" in css.split(".shortcut-chip-send {")[1].split("}")[0]
    # Radii follow the design system (999px pills).
    assert "var(--radius-pill)" in css.split(".shortcut-chip {")[1].split("}")[0]
    # Static: no animation in the Piece 27 rules.
    piece27_css = css.split("/* --- Piece 27")[1].split("/* --- Settings view ---")[0]
    assert "animation" not in piece27_css
    # The hidden add form stays hidden.
    assert ".shortcuts-add-form[hidden]" in css


def test_mobile_companion_piece27_shortcuts_fixture_contract(client):
    """Piece 27: FIXTURE payloads in the exact shapes
    GET /api/shortcuts may return (labelled as fixtures — NOT real
    data) are well-formed, and the served JS consumes every field of
    the contract. The backend endpoint is built by a parallel worker;
    this test pins the frontend to the contract so the two halves
    agree when they land."""
    # Spelling A: a bare array of {id, label, prompt}.
    shortcuts_fixture_a = [
        {"id": "sc-1", "label": "Morning briefing",
         "prompt": "Give me my daily briefing."},
        {"id": "sc-2", "label": "System status",
         "prompt": "What is the system status?"},
    ]
    # Spelling B: {shortcuts: [...]} with the same record shape.
    shortcuts_fixture_b = {"shortcuts": [
        {"id": "sc-3", "label": "Reminders",
         "prompt": "List my upcoming reminders."},
    ]}

    for sc in shortcuts_fixture_a + shortcuts_fixture_b["shortcuts"]:
        assert set(sc) == {"id", "label", "prompt"}
        assert sc["label"] and sc["prompt"]
    # The cap is server-side (20): fixtures stay well under it.
    assert len(shortcuts_fixture_a) + len(shortcuts_fixture_b["shortcuts"]) <= 20

    # The served JS reads every contract field.
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text
    for field in ("raw.label", "raw.prompt", "raw.id",
                  "data.shortcuts", "data.items"):
        assert field in js
    # The fixture ids/labels are not hardcoded anywhere in the frontend.
    assert "sc-1" not in js
    assert "sc-3" not in js
    assert "Morning briefing" not in js


def test_mobile_companion_piece28_briefing_html(client):
    """Piece 28: the Library view has a Today's briefing card above the
    tabs, with date, status, content and Listen / Pause / Resume /
    Stop / Refresh controls."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    assert 'id="briefing-card"' in html
    assert 'id="briefing-date"' in html
    assert 'id="briefing-status"' in html
    assert 'id="briefing-content"' in html
    assert 'id="briefing-listen-btn"' in html
    assert 'id="briefing-pause-btn"' in html
    assert 'id="briefing-resume-btn"' in html
    assert 'id="briefing-stop-btn"' in html
    assert 'id="briefing-refresh-btn"' in html
    assert "Today's briefing" in html
    # The card lives in the Library view, above the Notes / Memories /
    # Reminders tabs — not in Chat, and not in the push-briefing
    # Settings section.
    assert html.index('id="view-library"') < html.index('id="briefing-card"') < html.index('id="library-tab-notes"')
    assert html.index('id="briefing-card"') < html.index('id="view-connectors"')
    # Read-only card: its own markup never claims to send a briefing.
    card = html.split('id="briefing-card"')[1].split('<div class="tabs"')[0]
    assert "Send" not in card
    assert "send-briefing" not in card


def test_mobile_companion_piece28_briefing_js(client):
    """Piece 28: the Companion fetches GET /api/notifications/briefing
    when the Library view is shown (and on Refresh), renders only what
    the response holds, and reads it aloud through the EXISTING
    spoken-reply path — no second TTS path."""
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text

    # The one real source: GET /api/notifications/briefing through apiFetch.
    assert 'apiFetch("/api/notifications/briefing", { cache: "no-store" })' in js
    assert "loadBriefing" in js
    assert "renderBriefing" in js
    # Loaded when the Library view is shown, and on Refresh.
    assert 'if (name === "library") { loadLibraryTab(libraryTab); loadBriefing(); }' in js
    assert 'briefingRefreshBtn.addEventListener("click", loadBriefing)' in js

    # Listen reuses the EXISTING spoken-reply path: speakResponse, the
    # same function chat replies and Replay use. There is exactly one
    # SpeechSynthesisUtterance construction and one speak() call in the
    # whole file — both inside speakResponse — so the briefing builds
    # no parallel TTS.
    assert "speakResponse(briefingSpeakableText)" in js
    assert js.count("new SpeechSynthesisUtterance") == 1
    assert js.count("window.speechSynthesis.speak") == 1
    # The speakable string is built from the response fields only.
    assert "buildBriefingSpeakableText" in js
    assert "briefingSpeakableText" in js
    # Pause / Resume are the existing chat controls, wired directly —
    # the briefing code does not reimplement pausing.
    assert 'briefingPauseBtn.addEventListener("click", pauseSpeech)' in js
    assert 'briefingResumeBtn.addEventListener("click", resumeSpeech)' in js
    # Stop cancels through speechSynthesis.cancel, like the chat Stop.
    assert "stopBriefingSpeech" in js
    assert 'briefingStopBtn.addEventListener("click", stopBriefingSpeech)' in js
    assert "window.speechSynthesis.cancel()" in js
    # The avatar's speaking state comes from speakResponse's own
    # onstart/onend: the Piece 28 block never sets presenceSpeaking
    # true itself, and never fakes a "task done" celebration.
    piece28_js = js.split("// --- Piece 28")[1].split("// --- Activity view")[0]
    assert "presenceSpeaking = true" not in piece28_js
    assert "presenceDoneAfterSpeaking = true" not in piece28_js
    assert "showPresenceDone" not in piece28_js

    # The contract fields are all consumed: build_daily_briefing's
    # output AS-IS (local_reminders / local_notes with items), plus the
    # top-level date / empty, plus the plain {text} shape.
    for field in ("data.date", "data.empty", "b.local_reminders",
                  "b.local_notes", "local_reminders.items",
                  "local_notes.items", "r.recurrence_label",
                  "r.priority_status", "r.due_time", "n.tasks_preview",
                  "b.text"):
        assert field in js

    # Honest states, no invented briefing items.
    assert "Sign in to see your briefing." in js
    assert "Briefing is not available right now." in js
    assert "Nothing to brief today — add a reminder or a note." in js
    assert "Your browser doesn't support speech" in js
    assert "Listen unavailable" in js
    assert "BRIEFING_SIGNIN" in js
    assert "BRIEFING_UNAVAILABLE" in js
    assert "BRIEFING_EMPTY" in js
    # 401 is signed-out, not a generic failure.
    assert "resp.status === 401" in js


def test_mobile_companion_piece28_briefing_css(client):
    """Piece 28: briefing-card styling uses design tokens only and is
    static (no animation)."""
    res = client.get("/mobile/style.css")
    assert res.status_code == 200
    css = res.text

    for cls in (".briefing-card", ".briefing-card-head", ".briefing-date",
                ".briefing-content", ".briefing-section-title",
                ".briefing-text", ".briefing-actions"):
        assert cls in css
    # Tokens only: secondary label text, mono date.
    piece28_css = css.split("/* --- Piece 28")[1].split("/* --- Connectors view --- */")[0]
    assert "var(--text-secondary)" in piece28_css
    assert "var(--font-mono)" in piece28_css
    # Static: no animation, no hardcoded palette in the Piece 28 rules.
    assert "animation" not in piece28_css
    assert "#000000" not in piece28_css
    assert "#4d6bff" not in piece28_css


def test_mobile_companion_piece28_briefing_fixture_contract(client):
    """Piece 28: FIXTURE payloads in the exact shapes GET
    /api/notifications/briefing may return (labelled as fixtures — NOT
    real data) are well-formed, and the served JS consumes every field
    of the contract. The backend endpoint is built by a parallel
    worker; this test pins the frontend to the contract so the two
    halves agree when they land."""
    # Spelling A: build_daily_briefing output AS-IS plus date/empty,
    # with a daily and a weekly recurring reminder.
    briefing_fixture_a = {
        "briefing_type": "On-Demand Daily Briefing",
        "on_demand": True,
        "generated_at": "2026-12-09 18:00 UTC",
        "local_reminders": {
            "source": "Your Jarvis account (reminders)",
            "count": 2,
            "items": [
                {"id": "rem-1", "title": "Gym", "due_time": "Today at 7am",
                 "priority_status": "Due Today", "notes": "",
                 "recurrence": "daily", "recurrence_days": [],
                 "recurrence_label": "Daily"},
                {"id": "rem-2", "title": "Call home", "due_time": "Tomorrow at 6pm",
                 "priority_status": "Upcoming", "notes": "Ask about tickets",
                 "recurrence": "weekly", "recurrence_days": [0, 2, 4],
                 "recurrence_label": "Mon · Wed · Fri"},
            ],
        },
        "local_notes": {
            "source": "Your Jarvis account (notes)",
            "count": 1,
            "items": [
                {"filename": "ideas.md", "title": "App ideas",
                 "tasks_preview": ["- [ ] Sketch the onboarding flow"]},
            ],
        },
        "web_overview": None,
        "attribution": "Attribution: Reminders and Notes come from your Jarvis account.",
        "date": "2026-12-09",
        "empty": False,
    }
    # Spelling B: plain-text wrap.
    briefing_fixture_b = {
        "text": "You have 2 reminders due today.",
        "date": "2026-12-09",
        "empty": False,
    }
    # Spelling C: empty briefing.
    briefing_fixture_empty = {
        "local_reminders": {"count": 0, "items": []},
        "local_notes": {"count": 0, "items": []},
        "date": "2026-12-09",
        "empty": True,
    }

    for rem in briefing_fixture_a["local_reminders"]["items"]:
        assert set(rem) == {"id", "title", "due_time", "priority_status",
                            "notes", "recurrence", "recurrence_days",
                            "recurrence_label"}
        assert rem["title"] and rem["due_time"]
    for note in briefing_fixture_a["local_notes"]["items"]:
        assert set(note) == {"filename", "title", "tasks_preview"}
        assert note["title"]
    assert briefing_fixture_a["local_reminders"]["count"] == 2
    assert briefing_fixture_a["local_notes"]["count"] == 1
    assert briefing_fixture_a["date"] == "2026-12-09"
    assert briefing_fixture_a["empty"] is False
    assert briefing_fixture_b["text"] and briefing_fixture_b["empty"] is False
    assert briefing_fixture_empty["empty"] is True
    assert briefing_fixture_empty["local_reminders"]["items"] == []
    assert briefing_fixture_empty["local_notes"]["items"] == []

    # The served JS reads every contract field.
    res = client.get("/mobile/app.js")
    assert res.status_code == 200
    js = res.text
    for field in ("data.date", "data.empty", "b.local_reminders",
                  "b.local_notes", "local_reminders.items",
                  "local_notes.items", "r.recurrence_label",
                  "r.priority_status", "r.due_time", "n.tasks_preview",
                  "b.text"):
        assert field in js
    # The fixture ids/titles are not hardcoded anywhere in the frontend.
    assert "rem-1" not in js
    assert "Call home" not in js
    assert "App ideas" not in js

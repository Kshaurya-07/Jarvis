// Jarvis Mobile Companion Application Logic (Phase 7)
document.addEventListener("DOMContentLoaded", () => {
  // Elements
  const connectionPill = document.getElementById("connection-pill");
  const connectionText = document.getElementById("connection-text");
  const networkNotice = document.getElementById("network-notice");
  const closeNoticeBtn = document.getElementById("close-notice-btn");
  const activeOpBar = document.getElementById("active-operation-bar");
  const stopBtn = document.getElementById("stop-btn");
  const recordingBanner = document.getElementById("recording-banner");
  const cancelVoiceBtn = document.getElementById("cancel-voice-btn");
  const chatStream = document.getElementById("chat-stream");
  const commandInput = document.getElementById("command-input");
  const sendBtn = document.getElementById("send-btn");
  const voiceBtn = document.getElementById("voice-btn");
  const quickChips = document.querySelectorAll(".chip");

  // Drawers & Settings
  const navActionsBtn = document.getElementById("nav-actions-btn");
  const closeActionsBtn = document.getElementById("close-actions-btn");
  const refreshActionsBtn = document.getElementById("refresh-actions-btn");
  const actionsDrawer = document.getElementById("actions-drawer");
  const actionsList = document.getElementById("actions-list");

  const navSettingsBtn = document.getElementById("nav-settings-btn");
  const closeSettingsBtn = document.getElementById("close-settings-btn");
  const settingsDrawer = document.getElementById("settings-drawer");
  const drawerBackdrop = document.getElementById("drawer-backdrop");


  const optInHistoryToggle = document.getElementById("opt-in-history-toggle");
  const clearHistoryBtn = document.getElementById("clear-history-btn");
  const ttsToggle = document.getElementById("tts-toggle");

  // Metadata elements
  const sysVersion = document.getElementById("sys-version");
  const sysPlatform = document.getElementById("sys-platform");
  const sysGemini = document.getElementById("sys-gemini");
  const sysGoogle = document.getElementById("sys-google");
  const sysToolsCount = document.getElementById("sys-tools-count");

  // Phase 11 Remote Pairing Elements
  const noticePairBtn = document.getElementById("notice-pair-btn");
  const remoteGatewayUrlInput = document.getElementById("remote-gateway-url");
  const pairingCodeInput = document.getElementById("pairing-code-input");
  const pairSubmitBtn = document.getElementById("pair-submit-btn");
  const pairControlsContainer = document.getElementById("pair-controls-container");
  const pairedStatusContainer = document.getElementById("paired-status-container");
  const disconnectBtn = document.getElementById("disconnect-btn");
  const localPairHelper = document.getElementById("local-pair-helper");
  const generatePairingCodeBtn = document.getElementById("generate-pairing-code-btn");
  const generatedCodeDisplay = document.getElementById("generated-code-display");
  const displayedCode = document.getElementById("displayed-code");

  // State
  let activeAbortController = null;
  let recognitionInstance = null;
  let isRecording = false;

  // Phase 11: In-Memory Session Token ONLY (Never stored in localStorage, cookies, or logs!)
  let remoteSessionToken = null;
  const GATEWAY_URL_KEY = "jarvis_tailscale_gateway_url";
  const API_BASE_URL_KEY = "jarvis_api_base_url";

  // localStorage can throw (private mode, disabled storage) — never let a
  // settings read break boot. Reads return "" and writes no-op on failure.
  function safeLocalGet(key) {
    try { return localStorage.getItem(key) || ""; } catch (_) { return ""; }
  }
  function safeLocalSet(key, value) {
    try { localStorage.setItem(key, value); } catch (_) {}
  }
  function safeLocalRemove(key) {
    try { localStorage.removeItem(key); } catch (_) {}
  }

  // Cloud-first: the backend is usually same-origin (Vercel hosts the app
  // and the backend together), so the default base URL is "".
  // window.JARVIS_CONFIG.apiBaseUrl (config.js) or the Settings field below
  // overrides it only when the backend lives somewhere else.
  function configuredApiBaseUrl() {
    const fromConfig = (window.JARVIS_CONFIG && window.JARVIS_CONFIG.apiBaseUrl || "").trim();
    if (fromConfig) return fromConfig.replace(/\/+$/, "");
    const fromSettings = safeLocalGet(API_BASE_URL_KEY).trim();
    return fromSettings ? fromSettings.replace(/\/+$/, "") : "";
  }

  // Initialize PWA Service Worker
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("./service-worker.js").catch((err) => {
      console.warn("ServiceWorker registration failed:", err);
    });
  }

  // --- Legacy network verification (local mode / Tailscale pairing) ---
  const isLocalhostHost = (
    window.location.hostname === "localhost" ||
    window.location.hostname === "127.0.0.1" ||
    window.location.hostname === "[::1]"
  );

  // Cloud endpoints always use the configured/same-origin base. The legacy
  // Tailscale gateway URL must NEVER leak into cloud calls: a stale gateway
  // saved in Settings used to hijack every /api/* request (live bug).
  function getBaseUrl() {
    return configuredApiBaseUrl();
  }

  // Legacy pairing endpoints only (/api/remote/*). The gateway exists
  // solely to reach a laptop backend over Tailscale in local mode.
  function getRemoteBaseUrl() {
    const custom = (remoteGatewayUrlInput?.value || safeLocalGet(GATEWAY_URL_KEY)).trim();
    if (custom) return custom.replace(/\/+$/, "");
    return getBaseUrl();
  }

  async function apiFetch(endpoint, options = {}) {
    // Only legacy /api/remote/* pairing calls may go to the Tailscale
    // gateway; every other cloud endpoint stays on the configured base.
    const baseUrl = endpoint.startsWith("/api/remote/") ? getRemoteBaseUrl() : getBaseUrl();
    const url = baseUrl ? `${baseUrl}${endpoint}` : endpoint;
    options.headers = options.headers || {};
    if (remoteSessionToken) {
      options.headers["Authorization"] = `Bearer ${remoteSessionToken}`;
      options.headers["X-Session-Token"] = remoteSessionToken;
    }
    return fetch(url, options);
  }

  async function checkHealth() {
    try {
      // NOTE: /api/health, not /health. The backend is a Vercel serverless
      // function that only receives /api/* requests (see vercel.json); a
      // bare /health hits the static site, 404s, and the pill wrongly shows
      // "Offline" even though the backend is up. /api/health works locally
      // and on Vercel.
      const resp = await apiFetch("/api/health", { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();

      if (isLocalhostHost) {
        connectionPill.className = "connection-pill online";
        connectionText.textContent = "Online (Local)";
      } else if (remoteSessionToken) {
        connectionPill.className = "connection-pill online";
        connectionText.textContent = "Paired (Tailscale)";
      } else {
        // Cloud backend answered: the user is online. "Unpaired" is a
        // local-mode concept only — healthy signed-in cloud users used to
        // sit here on an amber "Reachable (Unpaired)" pill forever.
        connectionPill.className = "connection-pill online";
        connectionText.textContent = "Online";
      }
      syncSignInPrompts();

      if (sysVersion) sysVersion.textContent = data.version || "1.0.0";
      if (sysPlatform) sysPlatform.textContent = data.platform || "—";
      if (sysGemini) sysGemini.textContent = data.gemini_configured ? "Ready" : "No API Key";
      if (sysGoogle) sysGoogle.textContent = data.google_connected ? "Connected" : "Not Connected";
      if (sysToolsCount) sysToolsCount.textContent = (data.active_tools || []).length;
    } catch (e) {
      connectionPill.className = "connection-pill offline";
      connectionText.textContent = "Offline — retrying";

      // The sign-in notice is owned by auth state (syncSignInPrompts), not
      // by the health check: a transient outage must never tell a
      // signed-in user "You're not signed in yet". The 15s interval
      // retries the health check.
      syncSignInPrompts();
    }
  }

  // --- Cloud account: Google sign-in + your own Gemini key (BYOK) ---
  const signinBtn = document.getElementById("signin-btn");
  const logoutBtn = document.getElementById("logout-btn");
  const accountSignedOut = document.getElementById("account-signed-out");
  const accountSignedIn = document.getElementById("account-signed-in");
  const accountEmailEl = document.getElementById("account-email");
  const onboardBanner = document.getElementById("onboarding-banner");
  const onboardSigninBtn = document.getElementById("onboard-signin-btn");
  const keyStatusEl = document.getElementById("key-status");
  const keyInput = document.getElementById("gemini-key-input");
  const saveKeyBtn = document.getElementById("save-key-btn");
  const deleteKeyBtn = document.getElementById("delete-key-btn");
  const keyMessageEl = document.getElementById("key-message");
  const apiBaseUrlInput = document.getElementById("api-base-url-input");
  let meState = { authenticated: false, has_key: false };
  let meResolved = false; // true once /api/auth/me has answered at least once
  let noticeDismissed = false; // user closed the sign-in notice this session
  let historyLoaded = false;

  function goSignIn() {
    window.location.href = (getBaseUrl() || "") + "/api/auth/login";
  }
  if (signinBtn) signinBtn.addEventListener("click", goSignIn);
  if (onboardSigninBtn) onboardSigninBtn.addEventListener("click", goSignIn);
  if (noticePairBtn) noticePairBtn.addEventListener("click", goSignIn);

  async function refreshMe() {
    try {
      const resp = await apiFetch("/api/auth/me", { cache: "no-store" });
      if (!resp.ok) return;
      meState = await resp.json();
      meResolved = true;
      // A fresh sign-in clears any earlier "skip setup" dismissal, so the
      // step-2 (add key) wizard can still reach a user who skipped step 1.
      if (meState.authenticated) safeLocalRemove(WIZARD_DISMISSED_KEY);
      if (accountSignedOut) accountSignedOut.style.display = meState.authenticated ? "none" : "block";
      if (accountSignedIn) accountSignedIn.style.display = meState.authenticated ? "block" : "none";
      if (accountEmailEl && meState.email) accountEmailEl.textContent = meState.email;
      if (keyStatusEl) {
        keyStatusEl.innerHTML = meState.has_key
          ? "Saved — key ending <strong>" + escapeHtml(meState.key_hint || "") + "</strong>. It is encrypted and never shown again."
          : "No key saved yet — add yours below to start chatting.";
      }
      const step1 = document.getElementById("onboard-step-1");
      const step2 = document.getElementById("onboard-step-2");
      if (step1) step1.classList.toggle("done", !!meState.authenticated);
      if (step2) step2.classList.toggle("done", !!meState.has_key);
      updateWizard();
      syncSignInPrompts();
      if (meState.authenticated && !historyLoaded) {
        historyLoaded = true;
        loadChatHistory();
      }
    } catch (e) {
      /* Offline — the health check already shows the state. */
    }
  }

  async function loadChatHistory() {
    try {
      const resp = await apiFetch("/api/chat/history?limit=30", { cache: "no-store" });
      if (!resp.ok) return;
      const data = await resp.json();
      const messages = Array.isArray(data.messages) ? data.messages : [];
      // Only render history into an empty stream (the welcome card counts as empty).
      const existing = chatStream.querySelectorAll(".message:not(.welcome-card)").length;
      if (existing > 0 || messages.length === 0) return;
      const welcome = chatStream.querySelector(".welcome-card");
      if (welcome) welcome.remove();
      messages.forEach((m) => appendMessage(m.role === "user" ? "user" : "assistant", m.content || ""));
    } catch (e) {
      console.debug("Chat history load failed:", e);
    }
  }

  if (logoutBtn) {
    logoutBtn.addEventListener("click", async () => {
      try { await apiFetch("/api/auth/logout", { method: "POST" }); } catch (_) {}
      historyLoaded = false;
      refreshMe();
      checkHealth();
    });
  }

  // Shared Gemini-key save (Settings button and wizard step 2 both use it).
  async function saveGeminiKey(value) {
    const key = (value || "").trim();
    if (!key) throw new Error("Paste your Gemini key first.");
    const resp = await apiFetch("/api/auth/key", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_key: key }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't save that key — please try again."));
  }

  // --- Guided setup wizard: one popup step at a time. ---
  const wizardOverlay = document.getElementById("setup-wizard");
  const wizardStep1 = document.getElementById("wizard-step-1");
  const wizardStep2 = document.getElementById("wizard-step-2");
  const wizardStepDone = document.getElementById("wizard-step-done");
  const wizardEyebrowNum = document.getElementById("wizard-eyebrow-num");
  const wizardEyebrow = document.getElementById("wizard-eyebrow");
  const wizardSigninBtn = document.getElementById("wizard-signin-btn");
  const wizardSaveKeyBtn = document.getElementById("wizard-save-key-btn");
  const wizardKeyInput = document.getElementById("wizard-key-input");
  const wizardKeyMessageEl = document.getElementById("wizard-key-message");
  const wizardOkBtn = document.getElementById("wizard-ok-btn");
  const wizardCloseBtn = document.getElementById("wizard-close-btn");
  const WIZARD_DISMISSED_KEY = "jarvis_setup_dismissed";
  let wizardVisible = false;

  function wizardWantedStep() {
    if (meState.authenticated && meState.has_key) return 0; // done: never show
    if (meState.authenticated) return 2;
    return 1;
  }
  function showWizardStep(n) {
    if (wizardStep1) wizardStep1.style.display = n === 1 ? "block" : "none";
    if (wizardStep2) wizardStep2.style.display = n === 2 ? "block" : "none";
    if (wizardStepDone) wizardStepDone.style.display = n === 3 ? "block" : "none";
    if (wizardEyebrowNum) wizardEyebrowNum.textContent = n === 3 ? "03" : ("0" + n);
    if (wizardEyebrow) wizardEyebrow.textContent = "Step " + n + " of 3";
  }
  function updateWizard() {
    if (!wizardOverlay) return;
    const step = wizardWantedStep();
    let dismissed = false;
    try { dismissed = localStorage.getItem(WIZARD_DISMISSED_KEY) === "1"; } catch (_) {}
    if (step === 0 || dismissed) {
      wizardVisible = false;
      wizardOverlay.style.display = "none";
      return;
    }
    wizardVisible = true;
    wizardOverlay.style.display = "flex";
    showWizardStep(step);
  }
  function dismissWizard() {
    safeLocalSet(WIZARD_DISMISSED_KEY, "1");
    wizardVisible = false;
    if (wizardOverlay) wizardOverlay.style.display = "none";
    syncSignInPrompts();
  }

  // Single owner for every sign-in prompt: wizard, onboarding banner and
  // network notice are mutually exclusive, priority wizard > banner >
  // notice. Exactly one shows at a time; after the wizard is dismissed
  // only the banner shows (never notice + banner stacked).
  function syncSignInPrompts() {
    if (wizardVisible) {
      if (wizardOverlay) wizardOverlay.style.display = "flex";
      if (onboardBanner) onboardBanner.style.display = "none";
      if (networkNotice) networkNotice.style.display = "none";
      return;
    }
    if (wizardOverlay) wizardOverlay.style.display = "none";
    // The static banner is the fallback when the wizard is dismissed or
    // not wanted; it never shows once setup is complete or on localhost.
    const setupIncomplete = !(meState.authenticated && meState.has_key);
    const showBanner = setupIncomplete && !isLocalhostHost;
    if (onboardBanner) onboardBanner.style.display = showBanner ? "block" : "none";
    // The notice only shows when the banner is not showing, auth has
    // confirmed the user is signed out, and the user has not closed it.
    const showNotice = !showBanner && meResolved && !meState.authenticated && !isLocalhostHost && !remoteSessionToken && !noticeDismissed;
    if (networkNotice) networkNotice.style.display = showNotice ? "flex" : "none";
  }
  if (wizardSigninBtn) wizardSigninBtn.addEventListener("click", goSignIn);
  if (wizardCloseBtn) wizardCloseBtn.addEventListener("click", dismissWizard);
  document.querySelectorAll("[data-wizard-dismiss]").forEach(function (btn) {
    btn.addEventListener("click", dismissWizard);
  });
  if (wizardOkBtn) wizardOkBtn.addEventListener("click", function () {
    wizardVisible = false;
    if (wizardOverlay) wizardOverlay.style.display = "none";
    syncSignInPrompts();
    if (commandInput) commandInput.focus();
  });
  if (wizardSaveKeyBtn) wizardSaveKeyBtn.addEventListener("click", async function () {
    if (!wizardKeyInput || !(wizardKeyInput.value || "").trim()) {
      if (wizardKeyMessageEl) wizardKeyMessageEl.textContent = "Paste your Gemini key first.";
      return;
    }
    wizardSaveKeyBtn.disabled = true;
    try {
      await saveGeminiKey(wizardKeyInput.value);
      wizardKeyInput.value = "";
      if (wizardKeyMessageEl) wizardKeyMessageEl.textContent = "";
      await refreshMe();
      // Setup just completed: show the "You're good to start" panel.
      // Step 3 is a one-time post-completion state, shown only here.
      if (meState.authenticated && meState.has_key) {
        wizardVisible = true;
        if (wizardOverlay) wizardOverlay.style.display = "flex";
        showWizardStep(3);
        syncSignInPrompts();
      }
    } catch (err) {
      if (wizardKeyMessageEl) wizardKeyMessageEl.textContent = "Couldn't save that key: " + err.message;
    } finally {
      wizardSaveKeyBtn.disabled = false;
    }
  });
  if (wizardKeyInput) wizardKeyInput.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter" && wizardSaveKeyBtn) wizardSaveKeyBtn.click();
  });

  if (saveKeyBtn) {
    saveKeyBtn.addEventListener("click", async () => {
      if (!keyInput || !(keyInput.value || "").trim()) {
        if (keyMessageEl) keyMessageEl.textContent = "Paste your Gemini key first.";
        return;
      }
      saveKeyBtn.disabled = true;
      try {
        await saveGeminiKey(keyInput.value);
        if (keyInput) keyInput.value = "";
        if (keyMessageEl) keyMessageEl.textContent = "Key saved — you're ready to chat.";
        refreshMe();
      } catch (err) {
        if (keyMessageEl) keyMessageEl.textContent = "Couldn't save that key: " + err.message;
      } finally {
        saveKeyBtn.disabled = false;
      }
    });
  }

  if (deleteKeyBtn) {
    deleteKeyBtn.addEventListener("click", async () => {
      try { await apiFetch("/api/auth/key", { method: "DELETE" }); } catch (_) {}
      if (keyMessageEl) keyMessageEl.textContent = "Key removed. Add a new one to keep chatting.";
      refreshMe();
    });
  }

  // --- Connectors: Gmail + Google Calendar (Settings) ---
  // One Google connection serves both connectors (same read-only scopes).
  // GET /api/auth/google/url -> Google's own sign-in page; Google redirects
  // back to /api/auth/google/callback, which sends the browser to
  // /mobile/?google=connected (or ?google=error). Status + disconnect go
  // through /api/auth/google/status and /api/auth/google/disconnect.
  const connectorsStatusEl = document.getElementById("connectors-status");
  const connectorGmailStateEl = document.getElementById("connector-gmail-state");
  const connectorCalendarStateEl = document.getElementById("connector-calendar-state");
  const connectorGmailConnectBtn = document.getElementById("connector-gmail-connect-btn");
  const connectorGmailDisconnectBtn = document.getElementById("connector-gmail-disconnect-btn");
  const connectorCalendarConnectBtn = document.getElementById("connector-calendar-connect-btn");
  const connectorCalendarDisconnectBtn = document.getElementById("connector-calendar-disconnect-btn");

  function setConnectorsStatus(msg) {
    if (connectorsStatusEl) connectorsStatusEl.textContent = msg || "";
  }

  function setConnectorState(connected, accountEmail) {
    const label = connected
      ? "Connected as " + (accountEmail || "your Google account") + "."
      : "Not connected";
    if (connectorGmailStateEl) connectorGmailStateEl.textContent = label;
    if (connectorCalendarStateEl) connectorCalendarStateEl.textContent = label;
    const showConnect = !connected;
    [connectorGmailConnectBtn, connectorCalendarConnectBtn].forEach((b) => {
      if (b) b.style.display = showConnect ? "block" : "none";
    });
    [connectorGmailDisconnectBtn, connectorCalendarDisconnectBtn].forEach((b) => {
      if (b) b.style.display = showConnect ? "none" : "block";
    });
  }

  async function loadConnectorsStatus() {
    if (!connectorsStatusEl) return;
    try {
      const resp = await apiFetch("/api/auth/google/status", { cache: "no-store" });
      if (resp.status === 401) {
        setConnectorsStatus("Sign in with Google above to connect apps.");
        setConnectorState(false);
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      if (data.connected) {
        setConnectorsStatus("Connected — Jarvis can read Gmail and Calendar when you ask it to.");
        setConnectorState(true, data.account_email);
      } else {
        setConnectorsStatus("No apps connected yet.");
        setConnectorState(false);
      }
    } catch (e) {
      setConnectorsStatus("Couldn't check your connections — please try again.");
    }
  }

  async function connectGoogle() {
    setConnectorsStatus("Opening Google…");
    try {
      const resp = await apiFetch("/api/auth/google/url", { cache: "no-store" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't start the Google connection — please try again."));
      if (!data.auth_url) throw new Error("Couldn't start the Google connection — please try again.");
      window.location.href = data.auth_url;
    } catch (e) {
      setConnectorsStatus(e.message || "Couldn't start the Google connection — please try again.");
    }
  }

  async function disconnectGoogle() {
    if (!window.confirm("Disconnect Google? Jarvis will no longer be able to read your Gmail or Calendar. You can reconnect any time.")) return;
    setConnectorsStatus("Disconnecting…");
    try {
      const resp = await apiFetch("/api/auth/google/disconnect", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't disconnect — please try again."));
      setConnectorsStatus("Disconnected — Gmail and Calendar are no longer connected.");
      setConnectorState(false);
    } catch (e) {
      setConnectorsStatus(e.message || "Couldn't disconnect — please try again.");
    }
  }

  [connectorGmailConnectBtn, connectorCalendarConnectBtn].forEach((b) => {
    if (b) b.addEventListener("click", connectGoogle);
  });
  [connectorGmailDisconnectBtn, connectorCalendarDisconnectBtn].forEach((b) => {
    if (b) b.addEventListener("click", disconnectGoogle);
  });

  // After Google redirects back, the callback lands here with
  // ?google=connected or ?google=error — show it once, then clean the URL.
  (function handleGoogleConnectResult() {
    let result = null;
    try { result = new URLSearchParams(window.location.search).get("google"); } catch (_) {}
    if (result === "connected") {
      setConnectorsStatus("Google connected — Gmail and Calendar are ready.");
      loadConnectorsStatus();
    } else if (result === "error") {
      setConnectorsStatus("Couldn't connect Google — please try again.");
    }
    if (result) {
      try {
        const url = new URL(window.location.href);
        url.searchParams.delete("google");
        window.history.replaceState({}, "", url.pathname + url.search + url.hash);
      } catch (_) {}
    }
  })();

  // --- Your data: export, backup, restore & delete (Settings) ---
  // Wired to the existing backend endpoints in backend/app/api/routes.py:
  // GET /api/data/export, POST /api/data/backup, GET /api/data/backups,
  // POST /api/data/restore, POST /api/data/clear. All calls go through
  // apiFetch so the session headers are attached.
  const dataExportBtn = document.getElementById("data-export-btn");
  const dataExportStatus = document.getElementById("data-export-status");
  const dataBackupBtn = document.getElementById("data-backup-btn");
  const dataBackupNameInput = document.getElementById("data-backup-name-input");
  const dataBackupStatus = document.getElementById("data-backup-status");
  const dataBackupsList = document.getElementById("data-backups-list");
  const dataBackupsStatus = document.getElementById("data-backups-status");
  const dataBackupsRefreshBtn = document.getElementById("data-backups-refresh-btn");
  const dataRestoreStatus = document.getElementById("data-restore-status");
  const dataClearBtn = document.getElementById("data-clear-btn");
  const dataClearConfirmInput = document.getElementById("data-clear-confirm-input");
  const dataClearStatus = document.getElementById("data-clear-status");

  function setDataStatus(el, msg) {
    if (el) el.textContent = msg || "";
  }

  // Read the error body of a data-endpoint response into a plain message.
  // 401 means the user is signed out; anything else surfaces the server's
  // own detail (e.g. "File backups are not available in cloud mode…").
  async function dataErrorMessage(resp, fallback) {
    if (resp.status === 401) return "Please sign in with Google first — tap Settings, then Sign in with Google.";
    const data = await resp.json().catch(() => ({}));
    return friendlyDetail(data.detail, fallback);
  }

  function formatItemCounts(summary) {
    if (!summary || typeof summary !== "object") return "";
    const parts = [];
    if (typeof summary.notes_count === "number") parts.push(summary.notes_count + " notes");
    if (typeof summary.reminders_count === "number") parts.push(summary.reminders_count + " reminders");
    if (typeof summary.memories_count === "number") parts.push(summary.memories_count + " memories");
    // Restore / clear responses use plain keys instead of *_count.
    if (typeof summary.notes === "number") parts.push(summary.notes + " notes");
    if (typeof summary.reminders === "number") parts.push(summary.reminders + " reminders");
    if (typeof summary.memories === "number") parts.push(summary.memories + " memories");
    if (typeof summary.screenshots === "number") parts.push(summary.screenshots + " screenshots");
    return parts.join(", ");
  }

  if (dataExportBtn) {
    dataExportBtn.addEventListener("click", async () => {
      dataExportBtn.disabled = true;
      setDataStatus(dataExportStatus, "Exporting…");
      try {
        const resp = await apiFetch("/api/data/export", { cache: "no-store" });
        if (!resp.ok) throw new Error(await dataErrorMessage(resp, "Couldn't export your data — please try again."));
        const data = await resp.json();
        const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const date = (data.exported_at || new Date().toISOString()).slice(0, 10);
        const a = document.createElement("a");
        a.href = url;
        a.download = "jarvis-export-" + date + ".json";
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        const counts = formatItemCounts(data.summary);
        setDataStatus(dataExportStatus, "Exported" + (counts ? " (" + counts + ")" : "") + " — download started.");
      } catch (err) {
        setDataStatus(dataExportStatus, "Couldn't export your data: " + err.message);
      } finally {
        dataExportBtn.disabled = false;
      }
    });
  }

  async function loadDataBackups() {
    if (!dataBackupsList) return;
    setDataStatus(dataBackupsStatus, "Loading backups…");
    dataBackupsList.innerHTML = "";
    try {
      const resp = await apiFetch("/api/data/backups", { cache: "no-store" });
      if (!resp.ok) throw new Error(await dataErrorMessage(resp, "Couldn't load your backups — please try again."));
      const data = await resp.json();
      const backups = Array.isArray(data.backups) ? data.backups : [];
      if (backups.length === 0) {
        setDataStatus(dataBackupsStatus, "No backups yet.");
        return;
      }
      setDataStatus(dataBackupsStatus, backups.length + (backups.length === 1 ? " backup" : " backups") + ".");
      backups.forEach((b) => {
        const item = document.createElement("div");
        item.className = "action-item";
        const created = b.created_at ? new Date(b.created_at).toLocaleString() : "Unknown date";
        const size = typeof b.size_bytes === "number"
          ? (b.size_bytes >= 1024 ? (b.size_bytes / 1024).toFixed(1) + " KB" : b.size_bytes + " B")
          : "";
        const checksum = b.checksum ? String(b.checksum).slice(0, 12) + "…" : "";
        item.innerHTML =
          '<div class="action-header">' +
            '<span class="action-tool">' + escapeHtml(b.filename || "backup") + "</span>" +
            '<span class="action-status ' + (b.is_valid ? "success" : "failure") + '">' +
              (b.is_valid ? "Verified" : "Not verified") +
            "</span>" +
          "</div>" +
          '<div class="action-time">' + escapeHtml(created) +
            (size ? " · " + escapeHtml(size) : "") +
            (checksum ? " · " + escapeHtml(checksum) : "") +
          "</div>" +
          '<div style="margin-top:6px;">' +
            '<button class="btn-secondary" data-restore-filename="' + escapeHtml(b.filename || "") + '"' +
            (b.is_valid ? "" : " disabled title=\"This backup failed its integrity check, so it can't be restored.\"") +
            ' style="padding:0.3rem 0.7rem; min-height:0; font-size:0.78rem;">Restore</button>' +
          "</div>";
        const restoreBtn = item.querySelector("[data-restore-filename]");
        if (restoreBtn) restoreBtn.addEventListener("click", () => restoreDataBackup(b.filename));
        dataBackupsList.appendChild(item);
      });
    } catch (err) {
      setDataStatus(dataBackupsStatus, err.message);
    }
  }

  async function restoreDataBackup(filename) {
    if (!filename) return;
    if (!window.confirm("Restore '" + filename + "'? This will overwrite your current notes, reminders and memories with the backup.")) return;
    setDataStatus(dataRestoreStatus, "Restoring '" + filename + "'…");
    try {
      const resp = await apiFetch("/api/data/restore", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ backup_filename: filename, confirm_overwrite: true }),
      });
      if (!resp.ok) throw new Error(await dataErrorMessage(resp, "Couldn't restore that backup — please try again."));
      const data = await resp.json();
      const counts = formatItemCounts(data.restored_items);
      setDataStatus(dataRestoreStatus, (data.message || "Backup restored.") + (counts ? " Restored " + counts + "." : ""));
    } catch (err) {
      setDataStatus(dataRestoreStatus, "Couldn't restore that backup: " + err.message);
    }
  }

  if (dataBackupBtn) {
    dataBackupBtn.addEventListener("click", async () => {
      dataBackupBtn.disabled = true;
      setDataStatus(dataBackupStatus, "Creating backup…");
      try {
        const body = {};
        const name = (dataBackupNameInput && dataBackupNameInput.value || "").trim();
        if (name) body.backup_name = name;
        const resp = await apiFetch("/api/data/backup", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        if (!resp.ok) throw new Error(await dataErrorMessage(resp, "Couldn't create a backup — please try again."));
        const data = await resp.json();
        const counts = formatItemCounts(data.summary);
        setDataStatus(dataBackupStatus, "Backup created: " + (data.backup_filename || "backup") + (counts ? " (" + counts + ")" : "") + ".");
        if (dataBackupNameInput) dataBackupNameInput.value = "";
        loadDataBackups();
      } catch (err) {
        setDataStatus(dataBackupStatus, "Couldn't create a backup: " + err.message);
      } finally {
        dataBackupBtn.disabled = false;
      }
    });
  }

  if (dataBackupsRefreshBtn) dataBackupsRefreshBtn.addEventListener("click", loadDataBackups);
  // Refresh the list each time Settings is opened, so it never goes stale.
  if (navSettingsBtn) navSettingsBtn.addEventListener("click", loadDataBackups);

  // Delete: the button stays disabled until the exact confirmation text is
  // typed, then a second confirm() stands between the tap and the request.
  function syncDataClearButton() {
    if (!dataClearBtn || !dataClearConfirmInput) return;
    dataClearBtn.disabled = dataClearConfirmInput.value.trim() !== "DELETE ALL DATA";
  }
  if (dataClearConfirmInput) dataClearConfirmInput.addEventListener("input", syncDataClearButton);
  syncDataClearButton();

  if (dataClearBtn) {
    dataClearBtn.addEventListener("click", async () => {
      if ((dataClearConfirmInput && dataClearConfirmInput.value.trim()) !== "DELETE ALL DATA") return;
      if (!window.confirm("This permanently deletes all your notes, reminders, memories and screenshots. This cannot be undone. Delete everything?")) return;
      dataClearBtn.disabled = true;
      setDataStatus(dataClearStatus, "Deleting…");
      try {
        const resp = await apiFetch("/api/data/clear", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ confirm: true, confirmation_text: "DELETE ALL DATA" }),
        });
        if (!resp.ok) throw new Error(await dataErrorMessage(resp, "Couldn't delete your data — please try again."));
        const data = await resp.json();
        const counts = formatItemCounts(data.deleted_items);
        setDataStatus(dataClearStatus, (data.message || "Your data was deleted.") + (counts ? " Deleted " + counts + "." : ""));
        if (dataClearConfirmInput) dataClearConfirmInput.value = "";
        loadDataBackups();
      } catch (err) {
        setDataStatus(dataClearStatus, "Couldn't delete your data: " + err.message);
      } finally {
        syncDataClearButton();
      }
    });
  }

  if (apiBaseUrlInput) {
    apiBaseUrlInput.value = safeLocalGet(API_BASE_URL_KEY);
    apiBaseUrlInput.addEventListener("change", () => {
      safeLocalSet(API_BASE_URL_KEY, apiBaseUrlInput.value.trim());
      checkHealth();
      refreshMe();
    });
  }

  // Login redirect landing: ?login=success / ?login=error on /mobile/.
  (function handleLoginReturn() {
    const params = new URLSearchParams(window.location.search);
    const result = params.get("login");
    if (!result) return;
    if (result === "success") {
      appendMessage("assistant", "Signed in — welcome back. Your chats, notes and reminders are in sync on this device.");
    } else {
      appendMessage("assistant", "Sign-in didn't complete. Please try signing in with Google again from Settings.");
    }
    window.history.replaceState({}, "", window.location.pathname);
  })();

  // Show the setup wizard promptly (~1s) while auth is still pending:
  // updateWizard() only runs after /api/auth/me resolves, and on a cold
  // start that can take seconds. The timer shows the shell from the
  // default (signed-out, no-key) state; refreshMe() corrects the step
  // when auth lands. Skipped once auth has resolved.
  setTimeout(function () {
    if (!meResolved) {
      updateWizard();
      syncSignInPrompts();
    }
  }, 1000);

  // Initial health check and periodic ping
  checkHealth();
  refreshMe();
  loadConnectorsStatus();
  setInterval(checkHealth, 15000);

  // Load saved gateway URL on initialization (non-sensitive host config)
  if (remoteGatewayUrlInput) {
    const savedGateway = safeLocalGet(GATEWAY_URL_KEY);
    remoteGatewayUrlInput.value = savedGateway;
    remoteGatewayUrlInput.addEventListener("change", () => {
      safeLocalSet(GATEWAY_URL_KEY, remoteGatewayUrlInput.value.trim());
      checkHealth();
    });
  }

  // Show local pairing helper only when accessed on localhost
  if (localPairHelper && isLocalhostHost) {
    localPairHelper.style.display = "block";
  }

  // Generate pairing code locally
  if (generatePairingCodeBtn) {
    generatePairingCodeBtn.addEventListener("click", async () => {
      generatePairingCodeBtn.disabled = true;
      try {
        const resp = await apiFetch("/api/remote/pair/generate", { method: "POST" });
        if (!resp.ok) {
          const err = await resp.json().catch(() => ({}));
          throw new Error(err.detail || `HTTP ${resp.status}`);
        }
        const data = await resp.json();
        displayedCode.textContent = data.pairing_code;
        generatedCodeDisplay.style.display = "block";
        if (pairingCodeInput) pairingCodeInput.value = data.pairing_code;
      } catch (err) {
        alert("Failed to generate code: " + err.message);
      } finally {
        generatePairingCodeBtn.disabled = false;
      }
    });
  }

  // Connect & Pair
  if (pairSubmitBtn) {
    pairSubmitBtn.addEventListener("click", async () => {
      const code = (pairingCodeInput?.value || "").trim();
      const gateway = (remoteGatewayUrlInput?.value || "").trim();

      if (!isLocalhostHost && !gateway) {
        alert("Please enter your laptop's Tailscale address (e.g. https://laptop-name.tailnet-xyz.ts.net).");
        return;
      }
      if (!code) {
        alert("Please enter the 6-digit one-time pairing code from your laptop.");
        return;
      }

      if (gateway) {
        safeLocalSet(GATEWAY_URL_KEY, gateway);
      }

      pairSubmitBtn.disabled = true;
      pairSubmitBtn.textContent = "Pairing...";

      try {
        const targetUrl = (getRemoteBaseUrl() || "") + "/api/remote/pair/exchange";
        const resp = await fetch(targetUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pairing_code: code }),
        });

        if (!resp.ok) {
          const errData = await resp.json().catch(() => ({}));
          throw new Error(errData.detail || `Server returned HTTP ${resp.status}`);
        }

        const data = await resp.json();
        // Store in volatile memory ONLY!
        remoteSessionToken = data.session_token;

        if (pairingCodeInput) pairingCodeInput.value = "";
        pairControlsContainer.style.display = "none";
        pairedStatusContainer.style.display = "block";

        appendMessage("assistant", "**Secure Tailscale Pairing Active:** Connected to laptop backend. Session token held in volatile memory.");
        closeAllDrawers();
        checkHealth();
      } catch (err) {
        alert("Pairing failed: " + err.message);
      } finally {
        pairSubmitBtn.disabled = false;
        pairSubmitBtn.textContent = "Connect & Pair";
      }
    });
  }

  // Disconnect & Revoke
  if (disconnectBtn) {
    disconnectBtn.addEventListener("click", async () => {
      if (remoteSessionToken) {
        try {
          await apiFetch("/api/remote/session/revoke", { method: "POST" });
        } catch (_) {}
      }
      remoteSessionToken = null;
      pairedStatusContainer.style.display = "none";
      pairControlsContainer.style.display = "block";
      appendMessage("assistant", "Disconnected from laptop. In-memory session token has been revoked.");
      checkHealth();
    });
  }

  if (closeNoticeBtn) {
    closeNoticeBtn.addEventListener("click", () => {
      noticeDismissed = true;
      syncSignInPrompts();
    });
  }

  // --- Command History Privacy Settings ---
  const HISTORY_KEY = "jarvis_command_history";
  const HISTORY_OPT_IN_KEY = "jarvis_history_opt_in";

  // Initialize history toggle state (default: OFF / false)
  const isHistoryOptedIn = safeLocalGet(HISTORY_OPT_IN_KEY) === "true";
  optInHistoryToggle.checked = isHistoryOptedIn;

  optInHistoryToggle.addEventListener("change", (e) => {
    safeLocalSet(HISTORY_OPT_IN_KEY, e.target.checked ? "true" : "false");
    if (!e.target.checked) {
      safeLocalRemove(HISTORY_KEY);
    }
  });

  clearHistoryBtn.addEventListener("click", () => {
    safeLocalRemove(HISTORY_KEY);
    alert("Local command history has been cleared.");
  });

  function recordHistoryIfAllowed(cmd) {
    if (localStorage.getItem(HISTORY_OPT_IN_KEY) === "true" && cmd) {
      try {
        const hist = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
        hist.unshift(cmd);
        if (hist.length > 50) hist.pop();
        localStorage.setItem(HISTORY_KEY, JSON.stringify(hist));
      } catch (e) {
        console.warn("Could not save history:", e);
      }
    }
  }

  // --- Auto-expanding Textarea ---
  commandInput.addEventListener("input", () => {
    commandInput.style.height = "auto";
    commandInput.style.height = Math.min(commandInput.scrollHeight, 120) + "px";
  });

  commandInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSendCommand();
    }
  });

  sendBtn.addEventListener("click", handleSendCommand);

  // --- Quick Command Chips ---
  quickChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      commandInput.value = chip.dataset.cmd;
      commandInput.style.height = "auto";
      commandInput.focus();
    });
  });

  // Backend error details can be a string, an object, or missing entirely.
  // Coerce to a readable string with a friendly fallback — never surface
  // raw "[object Object]" or "HTTP 5xx" text to the user.
  function friendlyDetail(detail, fallback) {
    if (typeof detail === "string" && detail.trim()) return detail;
    if (detail && typeof detail === "object") {
      const msg = detail.message || detail.error;
      if (typeof msg === "string" && msg.trim()) return msg;
    }
    return fallback;
  }

  // --- Send Command Workflow ---
  async function handleSendCommand() {
    const text = commandInput.value.trim();
    if (!text || activeAbortController) return;

    recordHistoryIfAllowed(text);

    // Append User Message to Chat
    appendMessage("user", text);
    commandInput.value = "";
    commandInput.style.height = "auto";

    // Setup AbortController for Stop/Pause control
    activeAbortController = new AbortController();
    setOperationActive(true);

    try {
      const response = await apiFetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
        signal: activeAbortController.signal,
      });

      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        if (response.status === 401) {
          throw new Error("Please sign in with Google first — tap Settings, then Sign in with Google.");
        }
        if (response.status === 429) {
          throw new Error(friendlyDetail(errData.detail, "Too many requests — please wait a little and try again."));
        }
        if (response.status === 504 || response.status === 408) {
          // Vercel gateway timeout: the chat function ran past its 10s
          // limit (usually Gemini being slow/overloaded). Never show the
          // raw "HTTP 504" to the user.
          throw new Error("That took too long — please try again.");
        }
        throw new Error(friendlyDetail(errData.detail, "Something went wrong — please try again."));
      }

      const data = await response.json();
      appendMessage("assistant", data.reply, data.tools_executed);

      // Optional Text-to-Speech
      if (ttsToggle.checked && "speechSynthesis" in window && data.reply) {
        speakResponse(data.reply);
      }

      // Check if any confirmation was requested
      await checkForPendingConfirmations();
    } catch (err) {
      if (err.name === "AbortError") {
        appendMessage("assistant", "Operation stopped by user.");
      } else if (err.name === "TypeError") {
        // The request never got a response (network dropped / fetch timed
        // out). Same friendly wording as a 504 — never "Failed to fetch".
        appendMessage("assistant", "That took too long — please try again.");
      } else {
        appendMessage("assistant", `Error: ${err.message}`);
      }
    } finally {
      activeAbortController = null;
      setOperationActive(false);
    }
  }

  function setOperationActive(active) {
    if (active) {
      activeOpBar.style.display = "flex";
      sendBtn.disabled = true;
    } else {
      activeOpBar.style.display = "none";
      sendBtn.disabled = false;
    }
  }

  // --- Stop / Pause Control ---
  stopBtn.addEventListener("click", async () => {
    if (activeAbortController) {
      activeAbortController.abort();
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    try {
      await apiFetch("/api/remote/stop", { method: "POST" });
    } catch (_) {}
  });

  // --- Chat Message Rendering ---
  function appendMessage(sender, text, toolsExecuted = []) {
    const msgEl = document.createElement("div");
    msgEl.className = `message ${sender}-message`;

    const nowStr = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const senderName = sender === "user" ? "You" : "Jarvis";

    let toolsHtml = "";
    if (toolsExecuted && toolsExecuted.length > 0) {
      const pills = toolsExecuted.map((t) => {
        const statusClass = t.success ? "tool-success" : "tool-failure";
        return `<span class="tool-pill ${statusClass}">${escapeHtml(t.tool_name)}</span>`;
      }).join("");
      toolsHtml = `<div class="tool-pill-group"><span class="tool-pill-label">Tools:</span> ${pills}</div>`;
    }

    msgEl.innerHTML = `
      <div class="message-header">
        <span class="sender-name">${escapeHtml(senderName)}</span>
        <span class="timestamp">${nowStr}</span>
      </div>
      <div class="message-body">${formatMessageBody(text)}</div>
      ${toolsHtml}
    `;

    chatStream.appendChild(msgEl);
    chatStream.scrollTop = chatStream.scrollHeight;
  }

  function formatMessageBody(raw) {
    if (!raw) return "";
    // Basic escaping and formatting (links and paragraphs)
    const escaped = escapeHtml(raw);
    const withLinks = escaped.replace(
      /\[(.*?)\]\((https?:\/\/[^\s]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
    );
    return `<p>${withLinks.replace(/\n\n/g, "</p><p>").replace(/\n/g, "<br>")}</p>`;
  }

  function escapeHtml(str) {
    if (typeof str !== "string") return "";
    const div = document.createElement("div");
    div.textContent = str;
    return div.innerHTML;
  }

  // --- Confirmation Workflow Integration ---
  async function checkForPendingConfirmations() {
    try {
      const resp = await apiFetch("/api/confirm/pending");
      if (!resp.ok) return;
      const pendingList = await resp.json();
      if (!Array.isArray(pendingList) || pendingList.length === 0) return;

      for (const item of pendingList) {
        renderConfirmationCard(item);
      }
    } catch (e) {
      console.debug("Pending confirmation check failed:", e);
    }
  }

  function renderConfirmationCard(action) {
    const existing = document.getElementById(`conf-${action.confirmation_id}`);
    if (existing) return;

    const card = document.createElement("div");
    card.id = `conf-${action.confirmation_id}`;
    card.className = "confirmation-card";
    card.innerHTML = `
      <h4>Action Confirmation Required</h4>
      <p class="confirmation-desc">${escapeHtml(action.description || action.tool_name)}</p>
      <div class="confirmation-buttons">
        <button class="btn-confirm" data-id="${action.confirmation_id}">Approve</button>
        <button class="btn-deny" data-id="${action.confirmation_id}">Deny</button>
      </div>
    `;

    chatStream.appendChild(card);
    chatStream.scrollTop = chatStream.scrollHeight;

    card.querySelector(".btn-confirm").addEventListener("click", () => resolveConfirmation(action.confirmation_id, true, card));
    card.querySelector(".btn-deny").addEventListener("click", () => resolveConfirmation(action.confirmation_id, false, card));
  }

  async function resolveConfirmation(confId, approve, cardEl) {
    try {
      const resp = await apiFetch("/api/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirmation_id: confId, approve }),
      });
      // Check ok BEFORE parsing: a non-JSON error page used to surface a
      // raw SyntaxError in the alert below.
      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(friendlyDetail(errData.detail, "Couldn't submit that confirmation — please try again."));
      }
      const res = await resp.json();
      cardEl.innerHTML = `
        <p class="confirmation-desc"><strong>Action ${approve ? "Approved" : "Denied"}:</strong> ${escapeHtml(res.message || "Completed.")}</p>
      `;
    } catch (e) {
      alert("Failed to submit confirmation: " + e.message);
    }
  }

  // --- Voice Push-to-Talk (Web Speech API) ---
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

  if (SpeechRecognition) {
    voiceBtn.addEventListener("click", toggleVoiceRecording);
    cancelVoiceBtn.addEventListener("click", cancelVoiceRecording);
  } else {
    voiceBtn.title = "Voice recognition not supported in this browser";
    voiceBtn.style.opacity = "0.4";
  }

  function toggleVoiceRecording() {
    if (isRecording) {
      stopVoiceRecording();
    } else {
      startVoiceRecording();
    }
  }

  function startVoiceRecording() {
    if (!SpeechRecognition) return;
    try {
      recognitionInstance = new SpeechRecognition();
      recognitionInstance.lang = "en-US";
      recognitionInstance.interimResults = true;
      recognitionInstance.maxAlternatives = 1;

      recognitionInstance.onstart = () => {
        isRecording = true;
        recordingBanner.style.display = "flex";
        voiceBtn.classList.add("recording");
      };

      recognitionInstance.onresult = (event) => {
        let transcript = "";
        for (let i = event.resultIndex; i < event.results.length; ++i) {
          transcript += event.results[i][0].transcript;
        }
        commandInput.value = transcript;
        commandInput.style.height = "auto";
        commandInput.style.height = Math.min(commandInput.scrollHeight, 120) + "px";
      };

      recognitionInstance.onerror = (event) => {
        console.warn("Speech recognition error:", event.error);
        stopVoiceRecording();
      };

      recognitionInstance.onend = () => {
        stopVoiceRecording();
      };

      recognitionInstance.start();
    } catch (e) {
      console.warn("Speech recognition start failed:", e);
      stopVoiceRecording();
    }
  }

  function stopVoiceRecording() {
    isRecording = false;
    recordingBanner.style.display = "none";
    voiceBtn.classList.remove("recording");
    if (recognitionInstance) {
      try { recognitionInstance.stop(); } catch (e) {}
      recognitionInstance = null;
    }
  }

  function cancelVoiceRecording() {
    stopVoiceRecording();
    commandInput.value = "";
    commandInput.style.height = "auto";
  }

  function speakResponse(text) {
    if (!("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    // Clean text of markdown before speaking
    const cleanText = text.replace(/\[(.*?)\]\(.*?\)/g, "$1").replace(/[*#`_]/g, "").trim();
    if (!cleanText) return;

    const utterance = new SpeechSynthesisUtterance(cleanText);
    utterance.rate = 1.0;
    utterance.pitch = 1.0;
    window.speechSynthesis.speak(utterance);
  }

  // --- Motion engine: pointer glow + ring, magnetic buttons, 3D tilt,
  // per-pixel scroll (progress bar + wordmark). Same patterns as
  // frontend/landing/landing.js. Fine pointers only; native cursor stays
  // visible; touch and reduced-motion users get none of it.
  (function initMotion() {
    const motionOK = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const finePointer = window.matchMedia("(pointer: fine)").matches;
    if (!motionOK || !finePointer) return;
    document.body.classList.add("has-fine-pointer");
    const glowEl = document.getElementById("cursor-glow");
    const ringEl = document.getElementById("cursor-ring");
    const orbEls = Array.prototype.slice.call(document.querySelectorAll("#ambient-3d .orb i")).map(function (el) {
      const host = el.parentElement;
      return { el: el, depth: parseFloat((host && host.getAttribute("data-depth")) || "20") };
    });
    const wordmarkEl = document.getElementById("chat-wordmark");
    const progressFill = document.getElementById("scroll-progress-fill");
    let gxT = -200, gyT = -200, gx = -200, gy = -200;
    let rxT = -200, ryT = -200, rx = -200, ry = -200;
    let ticking = false;
    function applyFrame() {
      gx += (gxT - gx) * 0.2; gy += (gyT - gy) * 0.2;
      rx += (rxT - rx) * 0.35; ry += (ryT - ry) * 0.35;
      if (glowEl) glowEl.style.transform = "translate3d(" + gx.toFixed(1) + "px," + gy.toFixed(1) + "px,0)";
      if (ringEl) ringEl.style.transform = "translate3d(" + rx.toFixed(1) + "px," + ry.toFixed(1) + "px,0)";
      // Ambient orbs drift with the pointer at different depths (parallax).
      // The CSS drift animation lives on the outer .orb; this moves the
      // inner circle, so the two transforms never fight.
      if (orbEls.length) {
        const nx = (gx / Math.max(1, window.innerWidth) - 0.5) * 2;
        const ny = (gy / Math.max(1, window.innerHeight) - 0.5) * 2;
        orbEls.forEach(function (o) {
          o.el.style.transform = "translate3d(" + (nx * o.depth).toFixed(1) + "px," + (ny * o.depth).toFixed(1) + "px,0)";
        });
      }
      ticking = false;
      if (Math.abs(gxT - gx) > 0.5 || Math.abs(gyT - gy) > 0.5 || Math.abs(rxT - rx) > 0.5 || Math.abs(ryT - ry) > 0.5) {
        requestTick();
      }
    }
    function requestTick() {
      if (!ticking) { ticking = true; requestAnimationFrame(applyFrame); }
    }
    document.addEventListener("pointermove", function (ev) {
      gxT = ev.clientX; gyT = ev.clientY; rxT = ev.clientX; ryT = ev.clientY;
      requestTick();
    }, { passive: true });
    document.addEventListener("pointerover", function (ev) {
      if (!ringEl) return;
      const t = ev.target && ev.target.closest ? ev.target.closest("a, button, input, textarea, .chip") : null;
      ringEl.classList.toggle("is-hover", !!t);
    });
    // Magnetic send / voice buttons drift a few px toward the pointer.
    [sendBtn, voiceBtn].forEach(function (btn) {
      if (!btn) return;
      btn.addEventListener("pointermove", function (ev) {
        const r = btn.getBoundingClientRect();
        const dx = (ev.clientX - (r.left + r.width / 2)) / r.width;
        const dy = (ev.clientY - (r.top + r.height / 2)) / r.height;
        btn.style.transform = "translate(" + (dx * 6).toFixed(1) + "px, " + (dy * 6).toFixed(1) + "px)";
      });
      btn.addEventListener("pointerleave", function () { btn.style.transform = ""; });
    });
    // 3D tilt on message cards (delegated — messages are added dynamically).
    chatStream.addEventListener("pointermove", function (ev) {
      const card = ev.target && ev.target.closest ? ev.target.closest(".message") : null;
      if (!card) return;
      const r = card.getBoundingClientRect();
      const trx = -((ev.clientY - r.top) / r.height - 0.5) * 6;
      const try_ = ((ev.clientX - r.left) / r.width - 0.5) * 6;
      card.style.setProperty("--rx", trx.toFixed(2) + "deg");
      card.style.setProperty("--ry", try_.toFixed(2) + "deg");
      card.classList.add("is-tilting");
    });
    chatStream.addEventListener("pointerleave", function (ev) {
      const card = ev.target && ev.target.closest ? ev.target.closest(".message") : null;
      if (!card) return;
      card.classList.remove("is-tilting");
    }, true);
    // Per-pixel scroll: progress bar + wordmark drift/fade as you scroll.
    // Throttled through requestAnimationFrame (same pattern as the
    // pointermove path) — the unthrottled version wrote transform/opacity
    // on every scroll event.
    let scrollTicking = false;
    chatStream.addEventListener("scroll", function () {
      if (scrollTicking) return;
      scrollTicking = true;
      requestAnimationFrame(function () {
        scrollTicking = false;
        const max = chatStream.scrollHeight - chatStream.clientHeight;
        const p = max > 0 ? chatStream.scrollTop / max : 0;
        if (progressFill) progressFill.style.width = (p * 100).toFixed(1) + "%";
        if (wordmarkEl) {
          wordmarkEl.style.transform = "translateY(" + (chatStream.scrollTop * -0.08).toFixed(1) + "px)";
          wordmarkEl.style.opacity = Math.max(0.25, 1 - p * 0.6).toFixed(2);
        }
      });
    }, { passive: true });
  })();

  // --- Drawers Management (Actions & Settings) ---
  function openDrawer(drawer) {
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
    drawerBackdrop.style.display = "block";
  }

  function closeAllDrawers() {
    actionsDrawer.classList.remove("open");
    actionsDrawer.setAttribute("aria-hidden", "true");
    settingsDrawer.classList.remove("open");
    settingsDrawer.setAttribute("aria-hidden", "true");
    drawerBackdrop.style.display = "none";
  }

  navActionsBtn.addEventListener("click", () => {
    openDrawer(actionsDrawer);
    loadRecentActions();
  });
  closeActionsBtn.addEventListener("click", closeAllDrawers);
  refreshActionsBtn.addEventListener("click", loadRecentActions);

  navSettingsBtn.addEventListener("click", () => {
    openDrawer(settingsDrawer);
    loadConnectorsStatus();
  });
  closeSettingsBtn.addEventListener("click", closeAllDrawers);
  drawerBackdrop.addEventListener("click", closeAllDrawers);

  async function loadRecentActions() {
    actionsList.innerHTML = '<div class="actions-empty">Loading audit actions...</div>';
    try {
      const resp = await apiFetch("/api/actions?limit=25");
      if (!resp.ok) {
        if (resp.status === 401) throw new Error("SIGNIN_REQUIRED");
        throw new Error("LOAD_FAILED");
      }
      const actions = await resp.json();

      if (!Array.isArray(actions) || actions.length === 0) {
        actionsList.innerHTML = '<div class="actions-empty">No recent actions logged yet.</div>';
        return;
      }

      actionsList.innerHTML = "";
      actions.reverse().forEach((act) => {
        const item = document.createElement("div");
        item.className = "action-item";

        const statusClass = act.status === "success" ? "success" : "failure";
        const dateObj = new Date(act.timestamp);
        const timeStr = dateObj.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

        item.innerHTML = `
          <div class="action-header">
            <span class="action-tool">${escapeHtml(act.tool_name)}</span>
            <span class="action-status ${statusClass}">${escapeHtml(act.status)}</span>
          </div>
          <div class="action-time">${timeStr} (${act.execution_time_ms ? act.execution_time_ms.toFixed(1) + "ms" : "N/A"})</div>
        `;
        actionsList.appendChild(item);
      });
    } catch (e) {
      const msg = e.message === "SIGNIN_REQUIRED"
        ? "Sign in to see your recent actions"
        : "Couldn't load recent actions — please try again.";
      actionsList.innerHTML = `<div class="actions-empty">${escapeHtml(msg)}</div>`;
    }
  }
});

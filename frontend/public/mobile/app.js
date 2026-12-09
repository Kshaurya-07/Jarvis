// Jarvis Mobile Companion Application Logic (Phase 7)
document.addEventListener("DOMContentLoaded", () => {
  // Elements
  const connectionPill = document.getElementById("connection-pill");
  const connectionText = document.getElementById("connection-text");
  const networkNotice = document.getElementById("network-notice");
  const closeNoticeBtn = document.getElementById("close-notice-btn");
  const activeOpBar = document.getElementById("active-operation-bar");
  const activeOpLabel = document.getElementById("active-op-label");
  const activeOpSpinner = document.getElementById("active-op-spinner");
  const pauseBtn = document.getElementById("pause-btn");
  const resumeBtn = document.getElementById("resume-btn");
  const stopBtn = document.getElementById("stop-btn");
  const speechProgressEl = document.getElementById("speech-progress");
  const speechProgressFill = document.getElementById("speech-progress-fill");
  const speechProgressText = document.getElementById("speech-progress-text");
  const recordingBanner = document.getElementById("recording-banner");
  const cancelVoiceBtn = document.getElementById("cancel-voice-btn");
  const chatStream = document.getElementById("chat-stream");
  const commandInput = document.getElementById("command-input");
  const sendBtn = document.getElementById("send-btn");
  // Piece 17: trace panel ("Watch it think") — Chat view only.
  const tracePanel = document.getElementById("trace-panel");
  const traceToggleBtn = document.getElementById("trace-toggle-btn");
  const traceStatusEl = document.getElementById("trace-status");
  const traceEmptyEl = document.getElementById("trace-empty");
  const traceStepsEl = document.getElementById("trace-steps");
  const voiceBtn = document.getElementById("voice-btn");
  const quickChips = document.querySelectorAll(".chip");
  const appFooter = document.getElementById("app-footer");

  // Sidebar & views (SPA routing)
  const sidebar = document.getElementById("sidebar");
  const menuBtn = document.getElementById("menu-btn");
  const sidebarBackBtn = document.getElementById("sidebar-back-btn");
  const sidebarAccountEmail = document.getElementById("sidebar-account-email");
  const drawerBackdrop = document.getElementById("drawer-backdrop");
  const sidebarItems = document.querySelectorAll(".sidebar-item");
  const views = document.querySelectorAll(".view");
  const VIEWS = ["chat", "ideas", "library", "connectors", "activity", "devices", "status", "capabilities", "settings"];
  let currentView = "chat";

  // Activity view
  const refreshActionsBtn = document.getElementById("refresh-actions-btn");
  const actionsList = document.getElementById("actions-list");
  const pendingConfirmationsList = document.getElementById("pending-confirmations-list");
  const benchmarksContent = document.getElementById("benchmarks-content");

  // Ideas view
  const ideasList = document.getElementById("ideas-list");
  const ideasStatusEl = document.getElementById("ideas-status");

  // Library view
  const libraryTabs = document.querySelectorAll(".tab");
  const notesSearchInput = document.getElementById("notes-search-input");
  const notesSearchBtn = document.getElementById("notes-search-btn");
  const notesSearchWrap = document.getElementById("notes-search-wrap");
  const libraryFilesBtn = document.getElementById("library-files-btn");
  const notesStatusEl = document.getElementById("notes-status");
  const notesListEl = document.getElementById("notes-list");
  const notesFallbackEl = document.getElementById("notes-fallback");
  const notesFallbackBtn = document.getElementById("notes-fallback-btn");
  const memoriesStatusEl = document.getElementById("memories-status");
  const memoriesListEl = document.getElementById("memories-list");
  const remindersStatusEl = document.getElementById("reminders-status");
  const remindersListEl = document.getElementById("reminders-list");
  // Piece 25: new-reminder form (Library → Reminders tab).
  const newReminderForm = document.getElementById("new-reminder-form");
  const newReminderTitleEl = document.getElementById("new-reminder-title");
  const newReminderDueEl = document.getElementById("new-reminder-due");
  const newReminderNotesEl = document.getElementById("new-reminder-notes");
  const newReminderWeekdaysEl = document.getElementById("new-reminder-weekdays");
  const newReminderStatusEl = document.getElementById("new-reminder-status");
  let libraryTab = "notes";
  let libraryLoaded = { notes: false, memories: false, reminders: false };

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

  // Companion presence (Piece 5 + 6 + 7 + 9 + 13): the avatar reflects real state only.
  // Priority: listening > paused > speaking > thinking > waiting > attention >
  // error > offline > idle. Paused (Piece 13) sits below listening — the user
  // actively recording voice takes precedence — and above speaking/thinking,
  // the two states it suspends: a paused utterance is still the live
  // conversation, just held. Thinking is set by setOperationActive (a chat request in
  // flight); speaking is set by the TTS utterance events in speakResponse;
  // listening is isRecording; error is set only by a real failed chat
  // request (never by a user stop) and clears on the next send or after a
  // few seconds. Piece 7 adds two more signals, both driven by data the
  // Companion already fetches: waiting is true while anything awaits the
  // user's approval (a gated device command, or a tool confirmation);
  // offline is true while a paired device's live status is stale (>5 min
  // — the same rule the Devices view uses for "bridge may be offline").
  // Waiting sits below the active-conversation states (a conversation
  // takes precedence) and above error: it is persistent and actionable,
  // while error is transient (8s) and already visible in the chat
  // stream. Offline is informational and lowest. Piece 9 adds attention:
  // Jarvis wants to tell the user something — a reminder that was
  // actually push-notified (check-due response) or a push that arrived
  // while the app was open (service-worker message). Attention sits below
  // waiting (waiting blocks work) and above error (attention is
  // persistent; error is transient). It carries the real event wording
  // as its caption — never a generic fake — and clears when the user
  // acts on it or after 10 minutes. Transient accents
  // (never states): a per-word pulse while speaking (Piece 6,
  // onboundary) and a short "task done" pop when a turn completes
  // successfully.
  const presenceEl = document.getElementById("companion-presence");
  const presenceStateEl = document.getElementById("presence-state");
  let presenceThinking = false;
  let presenceSpeaking = false;
  let presenceError = false;
  let presenceDeviceWaiting = false;
  let presenceToolWaiting = false;
  let presenceDeviceOffline = false;
  // Piece 13 (Pause): the spoken reply can genuinely be suspended and
  // resumed with its state preserved — the Web Speech API's
  // speechSynthesis.pause() / resume() hold the utterance at its exact
  // position. Nothing else can be paused honestly: the chat fetch is one
  // awaited request with no resumable run state, voice recording cannot
  // be resumed, so Pause is scoped to the spoken reply only.
  // presencePaused is set ONLY when a pause actually took effect
  // (speechSynthesis.paused reads true, or a reply's delivery was held
  // while its request was still running) — never a fake paused state.
  // pauseKind is "speech" (utterance suspended mid-speech) or "held"
  // (reply arrived / arriving while paused — shown as text, spoken on
  // resume). heldReplyText holds that reply's text until Resume speaks
  // it. A new send, a Stop, or the utterance ending/dropping while
  // paused clears all three.
  let presencePaused = false;
  let pauseKind = null;
  let heldReplyText = null;
  let pauseVerifyTimer = null;
  let resumeWatchdogTimer = null;
  const PAUSE_VERIFY_MS = 200;
  const RESUME_WATCHDOG_MS = 500;
  // Piece 14 (Replay + per-word progress): the most recent assistant
  // reply that can be re-spoken, and the live progress of the utterance
  // being spoken — both driven by real speech state only. Replay is
  // offered only when there is a reply to replay, it cleans to something
  // speakable, TTS is on, and the browser has speechSynthesis; otherwise
  // the button stays hidden — never a dead button. Progress comes only
  // from real onboundary charIndex values: fraction = charIndex / total
  // cleaned characters. If the browser never fires onboundary, no
  // progress is shown — never faked from a timer. speechUtteranceSeq is
  // a token so a stale (cancelled) utterance's late events cannot move
  // or clear the current utterance's progress.
  let lastReplayableReplyText = null;
  let lastAssistantMessageEl = null;
  // Piece 17: streaming trace — real SSE events only, never invented.
  // tracePendingToolSteps holds tool_call steps still awaiting their
  // tool_result, matched by tool name (most recent first).
  let traceTurnStartMs = 0;
  let tracePendingToolSteps = [];
  let speechProgressTotal = 0;
  let speechProgressStartMs = 0;
  let speechUtteranceSeq = 0;
  let speechProgressCurrentSeq = 0;
  // Piece 9: null, or {kind:"reminder", reminderId, title} or
  // {kind:"push", title, body}. Set only from real events (see
  // setPresenceAttention); never invented.
  let presenceAttention = null;
  let presenceAttentionTimer = null;
  // A due-reminder / push cue stops nagging after 10 minutes — the
  // notification itself is still in the notification tray / Reminders.
  const PRESENCE_ATTENTION_CLEAR_MS = 10 * 60 * 1000;
  // A paired device's live status counts as stale after 5 minutes — the
  // same threshold the Devices view uses for "bridge may be offline".
  const PRESENCE_OFFLINE_AFTER_MS = 5 * 60 * 1000;
  let presenceErrorTimer = null;
  let presenceDoneTimer = null;
  let presenceWordTimer = null;
  let presenceDoneAfterSpeaking = false;
  const PRESENCE_LABELS = {
    idle: "Ready",
    listening: "Listening…",
    thinking: "Thinking…",
    speaking: "Speaking…",
    paused: "Paused",
    waiting: "Waiting for approval",
    attention: "Reminder due",
    error: "Something went wrong",
    offline: "Device offline",
  };
  function presencePausedCaption() {
    // Plain words, and honest about what is held: a held reply says the
    // reply is held — never that thinking stopped (the request keeps
    // running). A suspended utterance just says "Paused".
    if (pauseKind === "held") {
      return heldReplyText
        ? "Reply held — resume to hear it"
        : "Paused — reply will play on resume";
    }
    return PRESENCE_LABELS.paused;
  }
  function presenceAttentionCaption() {
    // The actual event wording, truncated to ~48 chars so it fits the
    // strip. Falls back to a plain label per kind — never invented text.
    if (!presenceAttention) return PRESENCE_LABELS.attention;
    const text = (presenceAttention.title || "").trim();
    if (text) {
      return text.length > 48 ? text.slice(0, 47).trimEnd() + "…" : text;
    }
    return presenceAttention.kind === "reminder" ? "Reminder due" : "Something needs you";
  }
  function updatePresence() {
    if (!presenceEl) return;
    const state = isRecording ? "listening"
      : presencePaused ? "paused"
      : presenceSpeaking ? "speaking"
      : presenceThinking ? "thinking"
      : (presenceDeviceWaiting || presenceToolWaiting) ? "waiting"
      : presenceAttention ? "attention"
      : presenceError ? "error"
      : presenceDeviceOffline ? "offline" : "idle";
    // A new turn cancels the "task done" celebration.
    if (state !== "idle") presenceEl.classList.remove("presence-done");
    presenceEl.setAttribute("data-state", state);
    if (presenceStateEl) {
      presenceStateEl.textContent = state === "attention"
        ? presenceAttentionCaption()
        : state === "paused"
        ? presencePausedCaption()
        : PRESENCE_LABELS[state];
    }
    // Piece 9: the strip is a real control ONLY while attention is
    // shown — otherwise it stays a plain status region.
    if (state === "attention") {
      presenceEl.setAttribute("role", "button");
      presenceEl.setAttribute("tabindex", "0");
      presenceEl.setAttribute("aria-label",
        presenceAttention && presenceAttention.kind === "reminder"
          ? "Reminder due — open reminders"
          : "Jarvis has an update — tap to dismiss");
    } else {
      presenceEl.setAttribute("role", "status");
      presenceEl.removeAttribute("tabindex");
      presenceEl.removeAttribute("aria-label");
    }
    // Piece 13: the operation bar tracks the same live state — it is
    // visible while thinking, speaking, or paused, and its Pause /
    // Resume buttons follow the real pause state.
    refreshOperationBar();
  }

  // --- Pause / Resume (Piece 13) ---
  function speechPauseAvailable() {
    // Pause is offered only where speech is involved: the TTS toggle
    // is on and the browser has the Web Speech API. With TTS off (or
    // no speechSynthesis) there is nothing to pause — the bar shows
    // only Stop, exactly as before.
    return !!(ttsToggle && ttsToggle.checked && "speechSynthesis" in window);
  }
  function refreshOperationBar() {
    if (!activeOpBar) return;
    const showBar = presenceThinking || presenceSpeaking || presencePaused;
    activeOpBar.style.display = showBar ? "flex" : "none";
    if (!showBar) return;
    // Pause: only while speaking or thinking, only when speech is
    // involved, and never while already paused.
    const canPause = speechPauseAvailable() && !presencePaused
      && (presenceSpeaking || presenceThinking);
    if (pauseBtn) pauseBtn.style.display = canPause ? "" : "none";
    if (resumeBtn) resumeBtn.style.display = presencePaused ? "" : "none";
    // Spinner runs only while the request is actually in flight and
    // not paused; a paused bar is still, and a speaking bar has no
    // request to spin for.
    if (activeOpSpinner) {
      activeOpSpinner.style.display = (presenceThinking && !presencePaused) ? "" : "none";
    }
    if (activeOpLabel) {
      if (presencePaused) {
        // Honest wording: a held reply says the reply is held — the
        // request was never suspended. A suspended utterance says
        // speech is paused and Resume continues from the same place.
        activeOpLabel.textContent = pauseKind === "held"
          ? (heldReplyText
            ? "Reply held — resume to hear it."
            : "Paused — your reply will play when you resume.")
          : "Speech paused — resume to continue from the same place.";
      } else if (presenceSpeaking) {
        activeOpLabel.textContent = "Speaking reply…";
      } else {
        activeOpLabel.textContent = "Assistant is thinking & running tools...";
      }
    }
  }
  function clearPausedState() {
    // The paused state is gone: no more held reply, no more suspended
    // utterance. Called on Stop, on a new send, and when an utterance
    // ends or is dropped while paused.
    presencePaused = false;
    pauseKind = null;
    heldReplyText = null;
    if (pauseVerifyTimer) { clearTimeout(pauseVerifyTimer); pauseVerifyTimer = null; }
    if (resumeWatchdogTimer) { clearTimeout(resumeWatchdogTimer); resumeWatchdogTimer = null; }
    updatePresence();
  }
  function pauseSpeech() {
    if (!speechPauseAvailable() || presencePaused) return;
    if (presenceSpeaking) {
      // Suspend the utterance at its exact position. Verify the pause
      // really took effect — some browsers ignore pause() — and show
      // a paused state ONLY if speechSynthesis.paused reads true.
      window.speechSynthesis.pause();
      const checkPaused = () => {
        pauseVerifyTimer = null;
        if (!presenceSpeaking || presencePaused) return;
        if (window.speechSynthesis.paused) {
          presencePaused = true;
          pauseKind = "speech";
          updatePresence();
        }
        // Otherwise the browser did not honour the pause: leave the
        // state as speaking, never show a fake paused state.
      };
      if (window.speechSynthesis.paused) {
        checkPaused();
      } else {
        // pause() can apply a tick late in some browsers — one
        // re-check, then give up honestly.
        pauseVerifyTimer = setTimeout(checkPaused, PAUSE_VERIFY_MS);
      }
    } else if (presenceThinking) {
      // The request cannot be suspended — it keeps running. Only the
      // reply's DELIVERY is held: when it arrives it is shown as text
      // and not spoken until Resume.
      presencePaused = true;
      pauseKind = "held";
      heldReplyText = null;
      updatePresence();
    }
    // Otherwise there is nothing speaking or in flight to pause.
  }
  function resumeSpeech() {
    if (!presencePaused) return;
    if (pauseKind === "speech") {
      window.speechSynthesis.resume();
      // The utterance continues from the same position — state is
      // preserved by the browser, not re-spoken from the start.
      clearPausedState();
      // Watchdog: if resume() did not actually restart speech, do not
      // leave the UI stuck in "Paused" — the state is already cleared
      // above. One retry, then the user can Stop; the reply text is
      // already in the chat, so nothing is lost.
      resumeWatchdogTimer = setTimeout(() => {
        resumeWatchdogTimer = null;
        if (presenceSpeaking && window.speechSynthesis.paused) {
          window.speechSynthesis.resume();
        }
      }, RESUME_WATCHDOG_MS);
    } else if (pauseKind === "held") {
      const held = heldReplyText;
      clearPausedState();
      if (held) {
        // The held reply is spoken now — the turn completes as usual.
        presenceDoneAfterSpeaking = true;
        speakResponse(held);
      }
      // No held text yet (reply still in flight): clearing the pause
      // is enough — the reply will be spoken normally on arrival.
    } else {
      clearPausedState();
    }
  }
  if (pauseBtn) pauseBtn.addEventListener("click", pauseSpeech);
  if (resumeBtn) resumeBtn.addEventListener("click", resumeSpeech);

  // --- Replay + per-word speech progress (Piece 14) ---
  function replayAvailable() {
    // A reply to replay, speakable after cleaning, TTS on, and a speech
    // API to speak it with. The reply itself is the text already shown
    // in the chat — Replay never invents text.
    return !!(lastReplayableReplyText
      && cleanSpeechText(lastReplayableReplyText)
      && ttsToggle && ttsToggle.checked
      && "speechSynthesis" in window);
  }
  function refreshReplayButton() {
    // One Replay button, on the message holding the most recent
    // assistant reply. Every other assistant message's button stays
    // hidden, so there is never more than one Replay in the stream.
    if (!chatStream) return;
    const show = replayAvailable();
    chatStream.querySelectorAll(".replay-btn").forEach((btn) => {
      const host = btn.closest(".assistant-message");
      btn.style.display = (show && host && host === lastAssistantMessageEl) ? "" : "none";
    });
  }
  function markReplayableReply(text) {
    // The most recent assistant reply is the replayable one — even an
    // empty one, which hides Replay (nothing speakable). Error / stop
    // messages never call this, so they never become the replay target.
    lastReplayableReplyText = text || null;
    const all = chatStream ? chatStream.querySelectorAll(".assistant-message") : [];
    lastAssistantMessageEl = all.length ? all[all.length - 1] : null;
    refreshReplayButton();
  }
  function replayLastReply() {
    if (!replayAvailable()) return;
    // A replay is a fresh listen: a held pause ends first (its text is
    // the same reply, or superseded by it) and speakResponse cancels
    // any speech still in flight, exactly as a new turn does.
    if (presencePaused) clearPausedState();
    presenceDoneAfterSpeaking = true;
    speakResponse(lastReplayableReplyText);
  }
  function resetSpeechProgress() {
    // The progress display is gone: no bar, no percentage, no estimate.
    // Called when an utterance starts (fresh progress), ends, errors,
    // or is stopped — never left showing a stale fraction.
    speechProgressTotal = 0;
    speechProgressStartMs = 0;
    if (speechProgressEl) {
      speechProgressEl.style.display = "none";
      speechProgressEl.setAttribute("aria-valuenow", "0");
    }
    if (speechProgressFill) speechProgressFill.style.width = "0%";
    if (speechProgressText) speechProgressText.textContent = "";
  }
  function updateSpeechProgress(charIndex, seq) {
    // Real onboundary data only: the fraction spoken so far is
    // charIndex / total cleaned characters. A stale utterance's events
    // (wrong token) and non-numeric indexes are ignored. The bar appears
    // only after the first real boundary — a browser that never fires
    // onboundary shows no progress at all, by design, never a fake one.
    if (seq !== speechProgressCurrentSeq) return;
    if (!speechProgressTotal || typeof charIndex !== "number") return;
    const fraction = Math.min(1, Math.max(0, charIndex / speechProgressTotal));
    const pct = Math.round(fraction * 100);
    if (speechProgressFill) speechProgressFill.style.width = pct + "%";
    let label = pct + "%";
    // Remaining time is an ESTIMATE from the observed speaking rate
    // (elapsed / fraction spoken), shown only once enough of the reply
    // has been heard for the rate to mean anything, and always labelled
    // approximate ("~") — never a precise countdown.
    if (fraction >= 0.05 && fraction < 1 && speechProgressStartMs) {
      const elapsedSec = (Date.now() - speechProgressStartMs) / 1000;
      if (elapsedSec > 0) {
        const remainingSec = Math.round(elapsedSec * (1 - fraction) / fraction);
        label += " · ~" + remainingSec + "s left";
      }
    }
    if (speechProgressText) speechProgressText.textContent = label;
    if (speechProgressEl) {
      speechProgressEl.style.display = "";
      speechProgressEl.setAttribute("aria-valuenow", String(pct));
    }
  }
  // Toggling TTS changes whether Replay can be offered — refresh the
  // button so it appears/disappears with the toggle, never stale.
  if (ttsToggle) ttsToggle.addEventListener("change", refreshReplayButton);
  function setPresenceAttention(item) {
    // Real events only: a due reminder from check-due, or a push the
    // service worker forwarded while the app was open. Each new cue
    // restarts the 10-minute auto-clear timer.
    if (!item || (item.kind !== "reminder" && item.kind !== "push")) return;
    presenceAttention = item;
    if (presenceAttentionTimer) clearTimeout(presenceAttentionTimer);
    presenceAttentionTimer = setTimeout(() => {
      presenceAttention = null;
      presenceAttentionTimer = null;
      updatePresence();
    }, PRESENCE_ATTENTION_CLEAR_MS);
    updatePresence();
  }
  function clearPresenceAttention() {
    presenceAttention = null;
    if (presenceAttentionTimer) { clearTimeout(presenceAttentionTimer); presenceAttentionTimer = null; }
    updatePresence();
  }
  function handlePresenceActivate() {
    // Tapping the strip goes somewhere real — only when attention is
    // shown (the handler no-ops otherwise). A reminder opens the
    // Reminders tab; a push is simply acknowledged by clearing the cue.
    if (!presenceAttention) return;
    const item = presenceAttention;
    clearPresenceAttention();
    if (item.kind === "reminder") {
      setLibraryTab("reminders");
      showView("library");
    }
  }
  if (presenceEl) {
    presenceEl.addEventListener("click", handlePresenceActivate);
    presenceEl.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        handlePresenceActivate();
      }
    });
  }
  function clearPresenceError() {
    presenceError = false;
    if (presenceErrorTimer) { clearTimeout(presenceErrorTimer); presenceErrorTimer = null; }
  }
  function setPresenceError() {
    // Real failure only — called from the send catch path, never for a
    // user stop (AbortError). Softens back to idle after 8s so the avatar
    // does not sit in error forever; the next send clears it too.
    clearPresenceError();
    presenceError = true;
    updatePresence();
    presenceErrorTimer = setTimeout(() => {
      presenceError = false;
      presenceErrorTimer = null;
      updatePresence();
    }, 8000);
  }
  function showPresenceDone() {
    // Brief "task done" pop when a chat turn completes successfully.
    // Only over idle (updatePresence clears it when a new turn starts).
    if (!presenceEl || presenceError) return;
    presenceEl.classList.remove("presence-done");
    void presenceEl.offsetWidth;
    presenceEl.classList.add("presence-done");
    if (presenceDoneTimer) clearTimeout(presenceDoneTimer);
    presenceDoneTimer = setTimeout(() => presenceEl.classList.remove("presence-done"), 1400);
  }
  function pulsePresenceWord() {
    // One short core pulse per spoken word. Word-timed only — NOT
    // waveform lip-sync: SpeechSynthesis gives us word boundaries, not
    // audio samples. If the browser never fires onboundary, nothing
    // breaks: the base speaking rhythm keeps the avatar moving.
    if (!presenceEl) return;
    presenceEl.classList.remove("presence-word");
    void presenceEl.offsetWidth;
    presenceEl.classList.add("presence-word");
    if (presenceWordTimer) clearTimeout(presenceWordTimer);
    presenceWordTimer = setTimeout(() => presenceEl.classList.remove("presence-word"), 220);
  }

  // Piece 7: the two attention signals behind the waiting/offline
  // avatar states. Both come from data the Companion already fetches —
  // nothing is invented, and a failed fetch leaves the flags untouched
  // (stale data beats flashing the avatar on a network blip). A 401
  // (signed out) clears them: with no user, nothing can be pending and
  // no device can be stale.
  function isDeviceLiveStale(device) {
    // Mirrors the Devices view's "bridge may be offline" rule exactly:
    // an approved device whose live-status timestamp is older than 5
    // minutes. A device with no live status at all is NOT stale here —
    // the Devices view says "No live status yet — start the bridge with
    // --poll" for those, and the avatar must not nag about a device the
    // user has only just linked.
    if (!device || device.status !== "approved") return false;
    const stamp = device.live_updated_at
      || (device.live_status && device.live_status.reported_at) || null;
    if (!stamp) return false;
    const t = new Date(stamp).getTime();
    return !Number.isNaN(t) && (Date.now() - t) > PRESENCE_OFFLINE_AFTER_MS;
  }
  function setPresenceDeviceOfflineFromList(devices) {
    const list = Array.isArray(devices) ? devices : [];
    presenceDeviceOffline = list.some(isDeviceLiveStale);
    updatePresence();
  }
  async function refreshPresenceSignals() {
    // One light refresh of all three presence signals, for the Chat view
    // (the Devices/Activity loaders update the same flags when those
    // views load). Runs on a 60s timer, after a chat send, after an
    // approve/deny, and when the tab becomes visible again. Cheap by
    // design: the pending-commands call asks for 1 item (only "any?"
    // matters), and the device list is capped at 10 per user.
    if (!meState.authenticated) {
      presenceDeviceWaiting = false;
      presenceToolWaiting = false;
      presenceDeviceOffline = false;
      updatePresence();
      return;
    }
    try {
      const resp = await apiFetch("/api/commands?status=pending_confirmation&limit=1", { cache: "no-store" });
      if (resp.status === 401) { presenceDeviceWaiting = false; }
      else if (resp.ok) {
        const items = await resp.json();
        presenceDeviceWaiting = Array.isArray(items) && items.length > 0;
      }
    } catch (_) { /* leave the flag as-is on a network error */ }
    try {
      const resp = await apiFetch("/api/confirm/pending", { cache: "no-store" });
      if (resp.status === 401) { presenceToolWaiting = false; }
      else if (resp.ok) {
        const items = await resp.json();
        presenceToolWaiting = Array.isArray(items) && items.length > 0;
      }
    } catch (_) { /* leave the flag as-is on a network error */ }
    try {
      const resp = await apiFetch("/api/devices", { cache: "no-store" });
      if (resp.status === 401) { presenceDeviceOffline = false; }
      else if (resp.ok) {
        const devices = await resp.json();
        presenceDeviceOffline = (Array.isArray(devices) ? devices : []).some(isDeviceLiveStale);
      }
    } catch (_) { /* leave the flag as-is on a network error */ }
    updatePresence();
  }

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
  // Piece 26: the history rows loadChatHistory rendered, in stream
  // order — the tap-to-jump target lookup for search results.
  // Reset on sign-out.
  let loadedChatHistory = [];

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
      if (accountSignedOut) accountSignedOut.style.display = meState.authenticated ? "none" : "block";
      if (accountSignedIn) accountSignedIn.style.display = meState.authenticated ? "block" : "none";
      if (accountEmailEl && meState.email) accountEmailEl.textContent = meState.email;
      if (sidebarAccountEmail) {
        sidebarAccountEmail.textContent = meState.authenticated
          ? (meState.email || "Signed in")
          : "Not signed in";
      }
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
      // Piece 7: auth just resolved — sync the avatar's waiting/offline
      // cues now, so a signed-in user sees them at a glance instead of
      // waiting for the next 60s tick.
      refreshPresenceSignals();
      // Piece 8: auth just resolved — refresh the notification state and
      // check for due reminders. Only when signed in; both are silent
      // no-ops otherwise. Boot and visibilitychange both flow through
      // refreshMe(), so this covers both.
      if (meState.authenticated) {
        loadNotificationsStatus();
        loadExtensionTokens();
        checkDueReminders();
      }
      // Piece 27: auth just resolved — (re)load the shortcuts row
      // (signed-out shows its honest string; signed-in fetches).
      loadShortcuts();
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
      // Piece 26: keep the loaded records (in stream order) so a
      // search result can be matched back to its message element.
      loadedChatHistory = messages;
      messages.forEach((m, i) => appendMessage(m.role === "user" ? "user" : "assistant", m.content || "", [], {
        historyIndex: i,
        historyId: m.id || m.message_id || null,
        createdAt: m.created_at || m.timestamp || null,
      }));
    } catch (e) {
      console.debug("Chat history load failed:", e);
    }
  }

  // --- Piece 26: chat history search (read-only) ---
  // Searches the signed-in user's chat history through
  // GET /api/chat/history/search?q=... (built by a parallel worker;
  // the endpoint is auth-gated, caps results at 20, and returns 400
  // for an empty query and 401 when signed out). The search is
  // debounced as you type (300 ms) and also runs immediately on
  // submit; it never modifies, deletes or reorders history and never
  // touches the chat send flow. The search input is never focused on
  // load and typing in it never sends a chat message.
  const chatSearchForm = document.getElementById("chat-search-form");
  const chatSearchInput = document.getElementById("chat-search-input");
  const chatSearchClearBtn = document.getElementById("chat-search-clear-btn");
  const chatSearchResultsEl = document.getElementById("chat-search-results");
  const chatSearchStatusEl = document.getElementById("chat-search-status");
  const chatSearchListEl = document.getElementById("chat-search-list");
  const CHAT_SEARCH_SIGNIN = "Sign in to search your chat history.";
  const CHAT_SEARCH_UNAVAILABLE = "Search is not available right now.";
  const CHAT_SEARCH_DEBOUNCE_MS = 300;
  const CHAT_SEARCH_SNIPPET_CHARS = 160;
  let chatSearchTimer = null;
  let chatSearchSeq = 0;

  // The search endpoint's exact field names are owned by the backend
  // worker; accept both spellings of every field so the UI works
  // either way: results/messages, content/text/message,
  // role/sender, created_at/timestamp, id/message_id,
  // index/position. A result with no usable text is dropped.
  function normalizeChatSearchResult(raw) {
    if (!raw || typeof raw !== "object") return null;
    const text = raw.content || raw.text || raw.message || raw.snippet || "";
    if (typeof text !== "string" || !text) return null;
    const roleRaw = raw.role || raw.sender || "assistant";
    const role = roleRaw === "user" ? "user" : "assistant";
    return {
      text: text,
      role: role,
      createdAt: raw.created_at || raw.timestamp || raw.time || raw.date || null,
      id: raw.id || raw.message_id || null,
      index: (typeof raw.index === "number") ? raw.index : ((typeof raw.position === "number") ? raw.position : null),
    };
  }

  function chatSearchSnippet(text, query) {
    // A window of ~160 chars centred on the first match, so the
    // keyword shows in context. The three parts are escaped
    // separately and only then joined with a <mark> around the
    // matched keyword — the keyword itself is never injected as HTML.
    const lower = text.toLowerCase();
    const q = (query || "").toLowerCase();
    const at = q ? lower.indexOf(q) : -1;
    if (at < 0) {
      const head = text.length > CHAT_SEARCH_SNIPPET_CHARS ? text.slice(0, CHAT_SEARCH_SNIPPET_CHARS) + "…" : text;
      return escapeHtml(head);
    }
    const half = Math.floor((CHAT_SEARCH_SNIPPET_CHARS - q.length) / 2);
    const start = Math.max(0, at - half);
    const end = Math.min(text.length, at + q.length + half);
    const before = (start > 0 ? "…" : "") + text.slice(start, at);
    const match = text.slice(at, at + q.length);
    const after = text.slice(at + q.length, end) + (end < text.length ? "…" : "");
    return escapeHtml(before) + "<mark>" + escapeHtml(match) + "</mark>" + escapeHtml(after);
  }

  function findLoadedChatMessageEl(result) {
    // 1. A stable id from the server, if it sent one.
    if (result.id !== null && result.id !== undefined) {
      const byId = chatStream.querySelector('[data-history-id="' + String(result.id).replace(/"/g, "") + '"]');
      if (byId) return byId;
    }
    // 2. A position in the loaded history, if the server sent one.
    if (typeof result.index === "number") {
      const byIndex = chatStream.querySelector('[data-history-index="' + result.index + '"]');
      if (byIndex) return byIndex;
    }
    // 3. No id/index: match the loaded record by timestamp + text,
    // then take that record's position in the stream.
    if (result.createdAt) {
      for (let i = 0; i < loadedChatHistory.length; i++) {
        const rec = loadedChatHistory[i];
        const recTs = rec.created_at || rec.timestamp || null;
        const recText = rec.content || rec.text || rec.message || "";
        if (recTs === result.createdAt && recText === result.text) {
          return chatStream.querySelector('[data-history-index="' + i + '"]');
        }
      }
    }
    return null;
  }

  function jumpToChatSearchResult(itemEl, result) {
    const target = findLoadedChatMessageEl(result);
    if (!target) {
      // The message is not in the loaded stream (history not loaded
      // yet, or older than the 30 messages shown) — show the full
      // message text in the result instead of jumping nowhere.
      const full = itemEl.querySelector(".chat-search-result-full");
      if (full) {
        const expanded = full.hidden;
        full.hidden = !expanded;
        itemEl.classList.toggle("chat-search-result-expanded", expanded);
      }
      return;
    }
    // Scroll the chat stream to the message and flash it briefly so
    // the jump lands visibly. Static outline only, no animation, so
    // reduced-motion needs nothing special.
    chatStream.querySelectorAll(".chat-search-jump-highlight").forEach((el) => el.classList.remove("chat-search-jump-highlight"));
    target.scrollIntoView({ behavior: "auto", block: "center" });
    target.classList.add("chat-search-jump-highlight");
    window.setTimeout(() => target.classList.remove("chat-search-jump-highlight"), 2500);
  }

  function renderChatSearchResults(results, query, total) {
    if (!chatSearchListEl || !chatSearchStatusEl || !chatSearchResultsEl) return;
    chatSearchResultsEl.hidden = false;
    chatSearchListEl.innerHTML = "";
    const count = (typeof total === "number") ? total : results.length;
    if (results.length === 0) {
      chatSearchStatusEl.textContent = 'No messages match "' + query + '".';
      return;
    }
    chatSearchStatusEl.textContent = count + (count === 1 ? " message" : " messages") + " match.";
    results.forEach((result) => {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "chat-search-result";
      const who = result.role === "user" ? "You" : "Jarvis";
      const when = result.createdAt ? formatDateTime(result.createdAt) : "";
      item.innerHTML = '<span class="chat-search-result-head"><span class="chat-search-result-role">'
        + escapeHtml(who) + "</span>"
        + (when ? '<span class="chat-search-result-time">' + escapeHtml(when) + "</span>" : "")
        + '</span><span class="chat-search-result-snippet">' + chatSearchSnippet(result.text, query) + "</span>"
        + '<span class="chat-search-result-full" hidden>' + escapeHtml(result.text) + "</span>";
      item.addEventListener("click", () => jumpToChatSearchResult(item, result));
      chatSearchListEl.appendChild(item);
    });
  }

  async function runChatSearch(query) {
    const q = (query || "").trim();
    if (!chatSearchResultsEl || !chatSearchStatusEl || !chatSearchListEl) return;
    if (!q) {
      // Empty query: the endpoint would 400 — show nothing instead
      // of calling it.
      chatSearchResultsEl.hidden = true;
      chatSearchListEl.innerHTML = "";
      chatSearchStatusEl.textContent = "";
      return;
    }
    // A newer search supersedes an older in-flight one: stale
    // responses are dropped, never rendered.
    const seq = ++chatSearchSeq;
    chatSearchResultsEl.hidden = false;
    chatSearchStatusEl.textContent = "Searching…";
    chatSearchListEl.innerHTML = "";
    try {
      const resp = await apiFetch("/api/chat/history/search?q=" + encodeURIComponent(q), { cache: "no-store" });
      if (seq !== chatSearchSeq) return;
      if (resp.status === 401) {
        chatSearchStatusEl.textContent = CHAT_SEARCH_SIGNIN;
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      const rawList = Array.isArray(data) ? data : (data && Array.isArray(data.results) ? data.results : (data && Array.isArray(data.messages) ? data.messages : null));
      if (!rawList) throw new Error("Unexpected /api/chat/history/search response");
      const total = (typeof data.total === "number") ? data.total : ((typeof data.count === "number") ? data.count : rawList.length);
      const results = rawList.map(normalizeChatSearchResult).filter(Boolean);
      renderChatSearchResults(results, q, total);
    } catch (_) {
      if (seq !== chatSearchSeq) return;
      chatSearchStatusEl.textContent = CHAT_SEARCH_UNAVAILABLE;
      chatSearchListEl.innerHTML = "";
    }
  }

  function scheduleChatSearch(query) {
    if (chatSearchTimer) window.clearTimeout(chatSearchTimer);
    chatSearchTimer = window.setTimeout(() => runChatSearch(query), CHAT_SEARCH_DEBOUNCE_MS);
  }

  // Submit (Search button / Enter) searches immediately; typing
  // searches debounced. The form's submit is the only submit here —
  // it never reaches the chat send flow.
  if (chatSearchForm) chatSearchForm.addEventListener("submit", (e) => { e.preventDefault(); runChatSearch(chatSearchInput ? chatSearchInput.value : ""); });
  if (chatSearchInput) chatSearchInput.addEventListener("input", () => scheduleChatSearch(chatSearchInput.value));
  if (chatSearchClearBtn) chatSearchClearBtn.addEventListener("click", () => {
    if (chatSearchInput) chatSearchInput.value = "";
    if (chatSearchResultsEl) chatSearchResultsEl.hidden = true;
    if (chatSearchListEl) chatSearchListEl.innerHTML = "";
    if (chatSearchStatusEl) chatSearchStatusEl.textContent = "";
  });

  // --- Piece 27: quick-action shortcuts (per-user saved prompts) ---
  // The list comes from GET /api/shortcuts (auth-gated, returns
  // {id, label, prompt} per shortcut; the backend worker owns the
  // exact shape — both a bare array and {shortcuts: [...]} /
  // {items: [...]} are accepted). Tapping a chip SENDS its prompt
  // through the same send path as typing: askJarvis(prompt) fills
  // the input and calls handleSendCommand() — the send logic is
  // never duplicated here. That is the deliberate difference from
  // the Capabilities examples and the quick chips, which only fill
  // the input. The row lives in the footer above the input, so it
  // never clashes with the Piece 26 search box up in the chat
  // content. No shortcut is ever hardcoded; an empty list shows the
  // honest empty state, never fake chips.
  const shortcutsRow = document.getElementById("shortcuts-row");
  const shortcutsChipsEl = document.getElementById("shortcuts-chips");
  const shortcutsStatusEl = document.getElementById("shortcuts-status");
  const shortcutsAddBtn = document.getElementById("shortcuts-add-btn");
  const shortcutsAddForm = document.getElementById("shortcuts-add-form");
  const shortcutsLabelInput = document.getElementById("shortcuts-label-input");
  const shortcutsPromptInput = document.getElementById("shortcuts-prompt-input");
  const shortcutsCancelBtn = document.getElementById("shortcuts-cancel-btn");
  const SHORTCUTS_SIGNIN = "Sign in to use shortcuts.";
  const SHORTCUTS_UNAVAILABLE = "Shortcuts are not available right now.";
  const SHORTCUTS_EMPTY = "No shortcuts yet — save a prompt you use often.";
  const SHORTCUTS_CAP = 20;
  let shortcutsList = [];

  function normalizeShortcut(raw) {
    if (!raw || typeof raw !== "object") return null;
    const label = raw.label || raw.name || raw.title || "";
    const prompt = raw.prompt || raw.text || raw.command || raw.cmd || "";
    if (typeof label !== "string" || !label.trim()) return null;
    if (typeof prompt !== "string" || !prompt.trim()) return null;
    return { id: raw.id != null ? String(raw.id) : null, label: label.trim(), prompt: prompt.trim() };
  }

  function renderShortcuts(list) {
    if (!shortcutsChipsEl || !shortcutsStatusEl) return;
    shortcutsList = list;
    shortcutsChipsEl.innerHTML = "";
    if (list.length === 0) {
      shortcutsStatusEl.textContent = SHORTCUTS_EMPTY;
      return;
    }
    shortcutsStatusEl.textContent = "";
    list.forEach((sc) => {
      // A wrapper span (not a button) holds two real buttons: the
      // label button sends, the × deletes. Siblings, never nested —
      // the × can never trigger a send.
      const chip = document.createElement("span");
      chip.className = "shortcut-chip";
      chip.setAttribute("role", "listitem");
      const sendBtnEl = document.createElement("button");
      sendBtnEl.type = "button";
      sendBtnEl.className = "shortcut-chip-send";
      sendBtnEl.textContent = sc.label;
      sendBtnEl.setAttribute("aria-label", "Send shortcut: " + sc.label);
      sendBtnEl.addEventListener("click", () => askJarvis(sc.prompt));
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "shortcut-chip-delete";
      delBtn.textContent = "×";
      delBtn.setAttribute("aria-label", "Delete shortcut " + sc.label);
      delBtn.setAttribute("title", "Delete shortcut");
      delBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        deleteShortcut(sc.id);
      });
      chip.appendChild(sendBtnEl);
      chip.appendChild(delBtn);
      shortcutsChipsEl.appendChild(chip);
    });
  }

  async function loadShortcuts() {
    if (!shortcutsChipsEl || !shortcutsStatusEl) return;
    // Auth not resolved yet (boot): say nothing — refreshMe() calls
    // loadShortcuts() again once /api/auth/me has answered, so a
    // signed-in user never flashes the signed-out string.
    if (!meResolved) return;
    if (!meState.authenticated) {
      shortcutsChipsEl.innerHTML = "";
      shortcutsList = [];
      shortcutsStatusEl.textContent = SHORTCUTS_SIGNIN;
      return;
    }
    shortcutsStatusEl.textContent = "Loading shortcuts…";
    shortcutsChipsEl.innerHTML = "";
    try {
      const resp = await apiFetch("/api/shortcuts", { cache: "no-store" });
      if (resp.status === 401) {
        shortcutsStatusEl.textContent = SHORTCUTS_SIGNIN;
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      const rawList = Array.isArray(data) ? data : (data && Array.isArray(data.shortcuts) ? data.shortcuts : (data && Array.isArray(data.items) ? data.items : null));
      if (!rawList) throw new Error("Unexpected /api/shortcuts response");
      renderShortcuts(rawList.map(normalizeShortcut).filter(Boolean));
    } catch (_) {
      shortcutsChipsEl.innerHTML = "";
      shortcutsList = [];
      shortcutsStatusEl.textContent = SHORTCUTS_UNAVAILABLE;
    }
  }

  function setShortcutsAddFormVisible(visible) {
    if (!shortcutsAddForm) return;
    shortcutsAddForm.hidden = !visible;
    if (shortcutsAddBtn) shortcutsAddBtn.setAttribute("aria-expanded", visible ? "true" : "false");
    if (visible && shortcutsLabelInput) shortcutsLabelInput.focus();
    if (!visible) {
      if (shortcutsLabelInput) shortcutsLabelInput.value = "";
      if (shortcutsPromptInput) shortcutsPromptInput.value = "";
    }
  }

  async function saveShortcut(label, prompt) {
    if (!shortcutsStatusEl) return;
    try {
      const resp = await apiFetch("/api/shortcuts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ label: label, prompt: prompt }),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.status === 401) {
        shortcutsStatusEl.textContent = SHORTCUTS_SIGNIN;
        return;
      }
      if (!resp.ok) {
        // The server's error, plainly: a 422 is the cap ("You can
        // save up to 20 shortcuts") or an empty label/prompt.
        shortcutsStatusEl.textContent = friendlyDetail(
          data.detail,
          resp.status === 422 ? "You can save up to " + SHORTCUTS_CAP + " shortcuts." : "Could not save this shortcut."
        );
        return;
      }
      setShortcutsAddFormVisible(false);
      await loadShortcuts();
    } catch (_) {
      shortcutsStatusEl.textContent = SHORTCUTS_UNAVAILABLE;
    }
  }

  async function deleteShortcut(id) {
    if (!id || !shortcutsStatusEl) return;
    try {
      const resp = await apiFetch("/api/shortcuts/" + encodeURIComponent(id), { method: "DELETE" });
      if (resp.status === 401) {
        shortcutsStatusEl.textContent = SHORTCUTS_SIGNIN;
        return;
      }
      if (resp.status === 404) {
        // Already gone (deleted elsewhere): resync the list rather
        // than leaving a stale chip behind.
        shortcutsStatusEl.textContent = "That shortcut is no longer saved.";
        await loadShortcuts();
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      await loadShortcuts();
    } catch (_) {
      shortcutsStatusEl.textContent = "Could not delete this shortcut.";
    }
  }

  if (shortcutsAddBtn) shortcutsAddBtn.addEventListener("click", () => {
    setShortcutsAddFormVisible(shortcutsAddForm ? shortcutsAddForm.hidden : false);
  });
  if (shortcutsCancelBtn) shortcutsCancelBtn.addEventListener("click", () => setShortcutsAddFormVisible(false));
  if (shortcutsAddForm) shortcutsAddForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const label = shortcutsLabelInput ? shortcutsLabelInput.value.trim() : "";
    const prompt = shortcutsPromptInput ? shortcutsPromptInput.value.trim() : "";
    // Refused client-side (the server also rejects it): never send
    // an empty label or prompt.
    if (!label || !prompt) {
      if (shortcutsStatusEl) shortcutsStatusEl.textContent = "Add a label and a prompt to save a shortcut.";
      return;
    }
    saveShortcut(label, prompt);
  });

  if (logoutBtn) {
    logoutBtn.addEventListener("click", async () => {
      try { await apiFetch("/api/auth/logout", { method: "POST" }); } catch (_) {}
      historyLoaded = false;
      loadedChatHistory = [];
      libraryLoaded = { notes: false, memories: false, reminders: false };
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

  // --- Guided setup wizard: three steps, one popup at a time. ---
  // Step 1 (Gmail connection) and Step 2 (Gemini key) are necessary to
  // run Jarvis — they have no skip. Step 3 (Connectors) is optional and
  // can be skipped. Never shown on localhost (local owners need no cloud
  // onboarding) and never once the Connectors step has been seen.
  const wizardOverlay = document.getElementById("setup-wizard");
  const wizardStep1 = document.getElementById("wizard-step-1");
  const wizardStep2 = document.getElementById("wizard-step-2");
  const wizardStep3 = document.getElementById("wizard-step-3");
  const wizardEyebrowNum = document.getElementById("wizard-eyebrow-num");
  const wizardEyebrow = document.getElementById("wizard-eyebrow");
  const wizardSigninBtn = document.getElementById("wizard-signin-btn");
  const wizardSaveKeyBtn = document.getElementById("wizard-save-key-btn");
  const wizardKeyInput = document.getElementById("wizard-key-input");
  const wizardKeyMessageEl = document.getElementById("wizard-key-message");
  const wizardConnectorsBtn = document.getElementById("wizard-connectors-btn");
  const wizardSkipConnectorsBtn = document.getElementById("wizard-skip-connectors-btn");
  const wizardCloseBtn = document.getElementById("wizard-close-btn");
  const CONNECTORS_ONBOARDED_KEY = "jarvis_connectors_onboarded";
  let wizardVisible = false;

  function connectorsOnboarded() {
    try { return localStorage.getItem(CONNECTORS_ONBOARDED_KEY) === "1"; } catch (_) { return false; }
  }
  function wizardWantedStep() {
    if (!meState.authenticated) return 1;
    if (!meState.has_key) return 2;
    if (!connectorsOnboarded()) return 3;
    return 0; // setup complete and Connectors step seen: never show
  }
  function showWizardStep(n) {
    if (wizardStep1) wizardStep1.style.display = n === 1 ? "block" : "none";
    if (wizardStep2) wizardStep2.style.display = n === 2 ? "block" : "none";
    if (wizardStep3) wizardStep3.style.display = n === 3 ? "block" : "none";
    if (wizardEyebrowNum) wizardEyebrowNum.textContent = "0" + n;
    if (wizardEyebrow) wizardEyebrow.textContent = "Step " + n + " of 3";
    // The X closes only the skippable step 3. Steps 1-2 are necessary
    // to run Jarvis, so they have no close button in cloud mode.
    if (wizardCloseBtn) wizardCloseBtn.style.display = n === 3 ? "" : "none";
  }
  function updateWizard() {
    if (!wizardOverlay) return;
    // Local owners need no cloud onboarding.
    if (isLocalhostHost) {
      wizardVisible = false;
      wizardOverlay.style.display = "none";
      return;
    }
    const step = wizardWantedStep();
    if (step === 0) {
      wizardVisible = false;
      wizardOverlay.style.display = "none";
      return;
    }
    wizardVisible = true;
    wizardOverlay.style.display = "flex";
    showWizardStep(step);
  }
  // Step 3 (Connectors) is the only skippable step: mark it seen and
  // hide the wizard. Steps 1-2 have no path here — they are necessary.
  function completeConnectorsStep() {
    safeLocalSet(CONNECTORS_ONBOARDED_KEY, "1");
    wizardVisible = false;
    if (wizardOverlay) wizardOverlay.style.display = "none";
    syncSignInPrompts();
  }

  // Single owner for every sign-in prompt: wizard, onboarding banner and
  // network notice are mutually exclusive, priority wizard > banner >
  // notice. Exactly one shows at a time. The wizard cannot be dismissed
  // on steps 1-2 (necessary); the banner is the fallback when the wizard
  // is not wanted (never notice + banner stacked).
  function syncSignInPrompts() {
    if (wizardVisible) {
      if (wizardOverlay) wizardOverlay.style.display = "flex";
      if (onboardBanner) onboardBanner.style.display = "none";
      if (networkNotice) networkNotice.style.display = "none";
      return;
    }
    if (wizardOverlay) wizardOverlay.style.display = "none";
    // The static banner is the fallback when the wizard is not wanted;
    // it never shows once setup is complete or on localhost.
    const setupIncomplete = !(meState.authenticated && meState.has_key);
    const showBanner = setupIncomplete && !isLocalhostHost;
    if (onboardBanner) onboardBanner.style.display = showBanner ? "block" : "none";
    // The notice only shows when the banner is not showing, auth has
    // confirmed the user is signed out, and the user has not closed it.
    const showNotice = !showBanner && meResolved && !meState.authenticated && !isLocalhostHost && !remoteSessionToken && !noticeDismissed;
    if (networkNotice) networkNotice.style.display = showNotice ? "flex" : "none";
  }
  if (wizardSigninBtn) wizardSigninBtn.addEventListener("click", goSignIn);
  if (wizardCloseBtn) wizardCloseBtn.addEventListener("click", completeConnectorsStep);
  if (wizardSkipConnectorsBtn) wizardSkipConnectorsBtn.addEventListener("click", completeConnectorsStep);
  if (wizardConnectorsBtn) wizardConnectorsBtn.addEventListener("click", function () {
    completeConnectorsStep();
    showView("connectors");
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
      // Step 2 verified: re-evaluate through the single source of truth
      // (updateWizard) so step 3's popup force-appears. refreshMe()
      // already called updateWizard(); this keeps the forced sequence
      // (step 1 -> verify -> step 2 forced -> complete -> step 3) in one
      // place instead of a manual show-step-3 block.
      updateWizard();
      syncSignInPrompts();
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

  // --- Connectors catalogue (Piece 4) ---
  // GET /api/connectors/catalog drives the catalogue: a search input, category
  // chips built from the data returned, and Connected / Available / Coming
  // soon sections. No app names are hardcoded here — cards render from the
  // API response only. Google connectors share one Google connection:
  // connecting one connects all of them, disconnecting (POST
  // /api/auth/google/disconnect) disconnects all of them. The "machines"
  // entry (provider "device") opens the Devices view instead of connecting.
  // Coming-soon entries get a badge and no working Connect button — a
  // connection is never faked. If the catalogue can't load, the static
  // Gmail + Calendar fallback cards are shown instead (same endpoints,
  // same copy as before) — never an empty catalogue.
  // Connect flow: GET /api/auth/google/url -> Google's own sign-in page;
  // Google redirects back to /api/auth/google/callback, which sends the
  // browser to /mobile/?google=connected (or ?google=error). Status +
  // disconnect go through /api/auth/google/status and
  // /api/auth/google/disconnect.
  const connectorsStatusEl = document.getElementById("connectors-status");
  const connectorsCatalogEl = document.getElementById("connectors-catalog");
  const connectorsCatalogListEl = document.getElementById("connectors-catalog-list");
  const connectorsSearchInput = document.getElementById("connectors-search-input");
  const connectorsCategoryChipsEl = document.getElementById("connectors-category-chips");
  const connectorsFallbackEl = document.getElementById("connectors-fallback");
  const connectorsMachinesSummaryEl = document.getElementById("connectors-machines-summary");
  const connectorsMachinesCountEl = document.getElementById("connectors-machines-count");
  const connectorsMachinesTextEl = document.getElementById("connectors-machines-text");
  const connectorsMachinesOpenBtn = document.getElementById("connectors-machines-open-btn");
  // Fallback static cards (shown only when the catalogue can't load).
  const connectorGmailStateEl = document.getElementById("connector-gmail-state");
  const connectorCalendarStateEl = document.getElementById("connector-calendar-state");
  const connectorGmailBadgeEl = document.getElementById("connector-gmail-badge");
  const connectorCalendarBadgeEl = document.getElementById("connector-calendar-badge");
  const connectorGmailConnectBtn = document.getElementById("connector-gmail-connect-btn");
  const connectorGmailDisconnectBtn = document.getElementById("connector-gmail-disconnect-btn");
  const connectorCalendarConnectBtn = document.getElementById("connector-calendar-connect-btn");
  const connectorCalendarDisconnectBtn = document.getElementById("connector-calendar-disconnect-btn");

  let catalogConnectors = [];
  let catalogSearch = "";
  let catalogCategory = "All";

  function setConnectorsStatus(msg) {
    if (connectorsStatusEl) connectorsStatusEl.textContent = msg || "";
  }

  function catalogBadge(connector) {
    if (connector.status === "connected") return '<span class="badge badge-green">Connected</span>';
    if (connector.status === "available") return '<span class="badge badge-blue">Available</span>';
    return '<span class="badge badge-grey">Coming soon</span>';
  }

  function renderConnectorCard(connector) {
    const card = document.createElement("div");
    card.className = "card connector-card";
    const desc = connector.description || connector.permission || "";
    let html = '<div class="connector-head"><h4>' + escapeHtml(connector.name || connector.id || "Connector") + "</h4>" + catalogBadge(connector) + "</div>";
    if (desc) html += '<p class="settings-subtext">' + escapeHtml(desc) + "</p>";
    if (connector.status === "connected" && connector.account_email) {
      html += '<p class="key-status">Connected as ' + escapeHtml(connector.account_email) + ".</p>";
    }
    if (connector.status === "available" && connector.provider === "google"
        && Array.isArray(connector.missing_scopes) && connector.missing_scopes.length > 0) {
      html += '<p class="key-status">Reconnect to enable — this needs extra Google permissions.</p>';
    }
    card.innerHTML = html;
    const actions = document.createElement("div");
    actions.className = "device-card-actions";
    if (connector.provider === "device") {
      const openBtn = document.createElement("button");
      openBtn.className = "btn-secondary";
      openBtn.type = "button";
      openBtn.textContent = "Open Devices";
      openBtn.style.cssText = "width:100%; padding:0.5rem; cursor:pointer;";
      openBtn.addEventListener("click", () => showView("devices"));
      actions.appendChild(openBtn);
    } else if (connector.status === "connected") {
      const disconnectBtn = document.createElement("button");
      disconnectBtn.className = "btn-secondary";
      disconnectBtn.type = "button";
      disconnectBtn.textContent = connector.provider === "google"
        ? "Disconnect all Google connectors"
        : "Disconnect";
      disconnectBtn.style.cssText = "width:100%; padding:0.5rem; cursor:pointer;";
      disconnectBtn.addEventListener("click", disconnectGoogle);
      actions.appendChild(disconnectBtn);
    } else if (connector.status === "available") {
      const connectBtn = document.createElement("button");
      connectBtn.className = "btn-primary";
      connectBtn.type = "button";
      connectBtn.textContent = "Connect " + (connector.name || "connector");
      connectBtn.style.cssText = "width:100%; padding:0.6rem; border:none; cursor:pointer;";
      connectBtn.addEventListener("click", () => connectConnector(connector));
      actions.appendChild(connectBtn);
    }
    // "coming_soon": badge only, no button — never fake a connection.
    if (actions.childNodes.length > 0) card.appendChild(actions);
    return card;
  }

  function renderCatalog() {
    if (!connectorsCatalogListEl) return;
    const q = catalogSearch.trim().toLowerCase();
    const filtered = catalogConnectors.filter((c) => {
      if (catalogCategory !== "All" && (c.category || "Other") !== catalogCategory) return false;
      if (q && !(c.name || "").toLowerCase().includes(q)) return false;
      return true;
    });
    connectorsCatalogListEl.innerHTML = "";
    const sections = [["connected", "Connected"], ["available", "Available"], ["coming_soon", "Coming soon"]];
    let any = false;
    sections.forEach(([status, title]) => {
      const items = filtered.filter((c) => c.status === status);
      if (items.length === 0) return;
      any = true;
      const heading = document.createElement("h3");
      heading.className = "view-group-title";
      heading.textContent = title;
      connectorsCatalogListEl.appendChild(heading);
      items.forEach((c) => connectorsCatalogListEl.appendChild(renderConnectorCard(c)));
    });
    if (!any) {
      connectorsCatalogListEl.innerHTML = '<div class="empty-state">No connectors match that search.</div>';
    }
  }

  function buildCategoryChips() {
    if (!connectorsCategoryChipsEl) return;
    const categories = [];
    catalogConnectors.forEach((c) => {
      const cat = c.category || "Other";
      if (!categories.includes(cat)) categories.push(cat);
    });
    connectorsCategoryChipsEl.innerHTML = "";
    ["All"].concat(categories).forEach((cat) => {
      const chip = document.createElement("button");
      chip.className = "chip-btn" + (catalogCategory === cat ? " active" : "");
      chip.type = "button";
      chip.textContent = cat;
      chip.setAttribute("aria-pressed", catalogCategory === cat ? "true" : "false");
      chip.addEventListener("click", () => {
        catalogCategory = cat;
        buildCategoryChips();
        renderCatalog();
      });
      connectorsCategoryChipsEl.appendChild(chip);
    });
  }

  if (connectorsSearchInput) {
    connectorsSearchInput.addEventListener("input", () => {
      catalogSearch = connectorsSearchInput.value || "";
      renderCatalog();
    });
  }

  if (connectorsMachinesOpenBtn) {
    connectorsMachinesOpenBtn.addEventListener("click", () => showView("devices"));
  }

  // Machines summary at the top of the Connectors view: paired count +
  // how many are online (approved + last_seen_at within the last 2
  // minutes). If none are online but some were seen within 10 minutes,
  // say so honestly instead. Hidden entirely if the list can't load.
  async function loadConnectorsMachinesSummary() {
    if (!connectorsMachinesSummaryEl) return;
    try {
      const resp = await apiFetch("/api/devices", { cache: "no-store" });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const devices = await resp.json();
      const list = Array.isArray(devices) ? devices : [];
      const now = Date.now();
      const isRecent = (d, minutes) => {
        if (d.status !== "approved" || !d.last_seen_at) return false;
        const seen = new Date(d.last_seen_at).getTime();
        return !Number.isNaN(seen) && (now - seen) <= minutes * 60 * 1000;
      };
      const online = list.filter((d) => isRecent(d, 2)).length;
      const seenRecently = list.filter((d) => isRecent(d, 10)).length;
      let text = list.length + (list.length === 1 ? " machine" : " machines")
        + " paired · " + online + " online";
      if (online === 0 && seenRecently > 0) {
        text += " · " + seenRecently + " seen recently";
      }
      if (connectorsMachinesCountEl) connectorsMachinesCountEl.textContent = String(list.length);
      if (connectorsMachinesTextEl) connectorsMachinesTextEl.textContent = text;
      connectorsMachinesSummaryEl.style.display = "block";
    } catch (_) {
      connectorsMachinesSummaryEl.style.display = "none";
    }
  }

  function showConnectorsFallback(msg) {
    if (connectorsCatalogEl) connectorsCatalogEl.style.display = "none";
    if (connectorsFallbackEl) connectorsFallbackEl.style.display = "block";
    setConnectorsStatus(msg);
  }

  function showConnectorsCatalog(counts) {
    if (connectorsFallbackEl) connectorsFallbackEl.style.display = "none";
    if (connectorsCatalogEl) connectorsCatalogEl.style.display = "block";
    if (counts) {
      setConnectorsStatus(counts.total + " connectors · " + counts.connected + " connected · "
        + counts.available + " available · " + counts.coming_soon + " coming soon.");
    } else {
      setConnectorsStatus("");
    }
  }

  async function loadConnectorsCatalog() {
    if (!connectorsStatusEl) return;
    loadConnectorsMachinesSummary();
    try {
      const resp = await apiFetch("/api/connectors/catalog", { cache: "no-store" });
      if (resp.status === 401) {
        showConnectorsFallback("Sign in with Google above to connect apps.");
        setConnectorState(false);
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      catalogConnectors = Array.isArray(data.connectors) ? data.connectors : [];
      catalogSearch = "";
      catalogCategory = "All";
      if (connectorsSearchInput) connectorsSearchInput.value = "";
      buildCategoryChips();
      renderCatalog();
      showConnectorsCatalog(data.counts || null);
    } catch (e) {
      showConnectorsFallback("Couldn't load the full catalogue — showing Gmail and Calendar.");
      await loadConnectorsStatus();
      // loadConnectorsStatus sets its own status line; keep the fallback
      // notice visible so the user knows the full catalogue didn't load.
      setConnectorsStatus("Couldn't load the full catalogue — showing Gmail and Calendar.");
    }
  }

  // --- Fallback static cards: existing Gmail/Calendar flow, unchanged ---
  function setConnectorBadge(el, connected) {
    if (!el) return;
    el.textContent = connected ? "Available" : "Requires permission";
    el.className = "badge " + (connected ? "badge-blue" : "badge-amber");
  }

  function setConnectorState(connected, accountEmail) {
    const label = connected
      ? "Connected as " + (accountEmail || "your Google account") + "."
      : "Not connected";
    if (connectorGmailStateEl) connectorGmailStateEl.textContent = label;
    if (connectorCalendarStateEl) connectorCalendarStateEl.textContent = label;
    setConnectorBadge(connectorGmailBadgeEl, connected);
    setConnectorBadge(connectorCalendarBadgeEl, connected);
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

  async function connectConnector(connector) {
    const connectUrl = (connector && connector.connect_url) || "/api/auth/google/url";
    setConnectorsStatus("Opening Google…");
    try {
      const resp = await apiFetch(connectUrl, { cache: "no-store" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't start the Google connection — please try again."));
      if (!data.auth_url) throw new Error("Couldn't start the Google connection — please try again.");
      window.location.href = data.auth_url;
    } catch (e) {
      setConnectorsStatus(e.message || "Couldn't start the Google connection — please try again.");
    }
  }

  function connectGoogle() {
    connectConnector(null);
  }

  async function disconnectGoogle() {
    if (!window.confirm("Disconnect Google? Jarvis will no longer be able to read any of your connected Google apps — Gmail, Calendar and the rest. You can reconnect any time.")) return;
    setConnectorsStatus("Disconnecting…");
    try {
      const resp = await apiFetch("/api/auth/google/disconnect", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't disconnect — please try again."));
      setConnectorsStatus("Disconnected — your Google apps are no longer connected.");
      setConnectorState(false);
      loadConnectorsCatalog();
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
      setConnectorsStatus("Google connected — your Google apps are ready.");
      loadConnectorsCatalog();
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

  // --- Piece 8: proactive push notifications (Phase 1) ---
  // Opt-in reminders only. Real state only: the status line always shows
  // what is actually true (enabled / disabled / unsupported / blocked /
  // not set up on the server) and never claims notifications are on
  // when they are not. Nothing sensitive is stored here.
  const notificationsStatusEl = document.getElementById("notifications-status");
  const notificationsEnableBtn = document.getElementById("notifications-enable-btn");
  const notificationsDisableBtn = document.getElementById("notifications-disable-btn");
  const notificationsTestBtn = document.getElementById("notifications-test-btn");
  const notificationsTestStatusEl = document.getElementById("notifications-test-status");
  // Piece 15: daily-briefing notifications — a separate opt-in (off by
  // default) on top of general push, plus a manual "send today's
  // briefing" action. Real state only, like the rest of this section.
  const briefingToggleEl = document.getElementById("briefing-notifications-toggle");
  const briefingSendBtn = document.getElementById("briefing-send-btn");
  const briefingSendStatusEl = document.getElementById("briefing-send-status");
  let notificationsStatus = null; // last /api/notifications/status response

  function setNotificationsStatus(msg) {
    if (notificationsStatusEl) notificationsStatusEl.textContent = msg || "";
  }

  function setNotificationsTestStatus(msg) {
    if (notificationsTestStatusEl) notificationsTestStatusEl.textContent = msg || "";
  }

  function setBriefingSendStatus(msg) {
    if (briefingSendStatusEl) briefingSendStatusEl.textContent = msg || "";
  }

  function showBriefingSendButton(show) {
    if (briefingSendBtn) briefingSendBtn.style.display = show ? "" : "none";
  }

  function showNotificationsButtons(enable, disable, test) {
    if (notificationsEnableBtn) notificationsEnableBtn.style.display = enable ? "" : "none";
    if (notificationsDisableBtn) notificationsDisableBtn.style.display = disable ? "" : "none";
    if (notificationsTestBtn) notificationsTestBtn.style.display = test ? "" : "none";
  }

  function notificationsSupported() {
    return ("serviceWorker" in navigator) && ("PushManager" in window) && ("Notification" in window);
  }

  // Standard VAPID public-key conversion for pushManager.subscribe().
  function urlBase64ToUint8Array(base64String) {
    const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
    const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
    const rawData = window.atob(base64);
    const outputArray = new Uint8Array(rawData.length);
    for (let i = 0; i < rawData.length; ++i) {
      outputArray[i] = rawData.charCodeAt(i);
    }
    return outputArray;
  }

  async function loadNotificationsStatus() {
    if (!meState.authenticated) {
      setNotificationsStatus("Sign in to manage notifications.");
      showNotificationsButtons(false, false, false);
      showBriefingSendButton(false);
      return;
    }
    if (!notificationsSupported()) {
      setNotificationsStatus("Push notifications are not supported in this browser.");
      showNotificationsButtons(false, false, false);
      showBriefingSendButton(false);
      return;
    }
    if (Notification.permission === "denied") {
      setNotificationsStatus("Notifications are blocked for this site — allow them in your browser settings.");
      showNotificationsButtons(false, false, false);
      showBriefingSendButton(false);
      return;
    }
    setNotificationsStatus("Checking…");
    try {
      const resp = await apiFetch("/api/notifications/status", { cache: "no-store" });
      if (resp.status === 401) {
        setNotificationsStatus("Sign in to manage notifications.");
        showNotificationsButtons(false, false, false);
        showBriefingSendButton(false);
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      notificationsStatus = await resp.json();
      if (!notificationsStatus.vapid_configured) {
        setNotificationsStatus("Notifications are not set up on the server yet.");
        showNotificationsButtons(false, false, false);
        showBriefingSendButton(false);
        return;
      }
      // Piece 15: reflect the real briefing preference (default off) and
      // only offer the manual send when a push subscription exists.
      if (briefingToggleEl) briefingToggleEl.checked = !!notificationsStatus.briefing_notifications_enabled;
      if (notificationsStatus.enabled) {
        setNotificationsStatus("Notifications are on — Jarvis will notify you when a reminder is due.");
        showNotificationsButtons(false, true, true);
        showBriefingSendButton(true);
      } else {
        setNotificationsStatus("Notifications are off.");
        showNotificationsButtons(true, false, false);
        showBriefingSendButton(false);
      }
    } catch (err) {
      setNotificationsStatus("Couldn't check notification status — please try again.");
      showNotificationsButtons(false, false, false);
      showBriefingSendButton(false);
    }
  }

  // Piece 15: save the per-user briefing-notification preference. The
  // checkbox is reverted if the save fails, so it never shows a state
  // the server does not have.
  async function setBriefingNotificationsPreference(enabled) {
    setBriefingSendStatus("Saving…");
    try {
      const resp = await apiFetch("/api/notifications/briefing-preference", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: !!enabled }),
      });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      if (briefingToggleEl) briefingToggleEl.checked = !!data.briefing_notifications_enabled;
      setBriefingSendStatus(data.briefing_notifications_enabled
        ? "Briefing notifications are on — every morning at 7:00 AM (India time), at most once a day."
        : "Briefing notifications are off.");
    } catch (err) {
      if (briefingToggleEl) briefingToggleEl.checked = !enabled;
      setBriefingSendStatus("Couldn't save that setting — please try again.");
    }
  }

  // Piece 15: send today's real briefing as a push notification. Reports
  // the server's real result — sent, already sent today, briefing
  // notifications off, no devices subscribed, nothing to send, or a
  // generation/send failure — and never claims a send that did not happen.
  async function sendTodaysBriefing() {
    setBriefingSendStatus("Sending…");
    try {
      const resp = await apiFetch("/api/notifications/send-briefing", { method: "POST" });
      if (resp.status === 503) {
        let detail = "";
        try { detail = (await resp.json()).detail || ""; } catch (_) { /* plain 503 */ }
        setBriefingSendStatus(detail || "No devices subscribed — enable notifications first.");
        return;
      }
      if (resp.status === 500) {
        setBriefingSendStatus("Couldn't generate the briefing — please try again.");
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      if (data.status === "sent") {
        setBriefingSendStatus("Briefing sent — check your notifications.");
      } else if (data.status === "already_sent") {
        setBriefingSendStatus("Today's briefing was already sent.");
      } else if (data.status === "disabled") {
        setBriefingSendStatus("Briefing notifications are off — turn them on above first.");
      } else if (data.status === "empty") {
        setBriefingSendStatus("Nothing to send: your briefing has no reminders or notes today.");
      } else if (data.status === "failed") {
        setBriefingSendStatus("Couldn't send the briefing — please try again.");
      } else {
        setBriefingSendStatus("Couldn't send the briefing — please try again.");
      }
    } catch (err) {
      setBriefingSendStatus("Couldn't send the briefing — please try again.");
    }
  }

  async function enableNotifications() {
    if (!notificationsSupported()) {
      setNotificationsStatus("Push notifications are not supported in this browser.");
      return;
    }
    if (!notificationsStatus || !notificationsStatus.vapid_public_key) {
      await loadNotificationsStatus();
      if (!notificationsStatus || !notificationsStatus.vapid_public_key) return;
    }
    try {
      if (Notification.permission === "default") {
        const permission = await Notification.requestPermission();
        if (permission !== "granted") {
          loadNotificationsStatus();
          return;
        }
      } else if (Notification.permission !== "granted") {
        loadNotificationsStatus();
        return;
      }
      setNotificationsStatus("Enabling…");
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(notificationsStatus.vapid_public_key),
      });
      const resp = await apiFetch("/api/notifications/subscribe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(sub.toJSON()),
      });
      if (resp.status === 503) {
        setNotificationsStatus("Notifications are not set up on the server yet.");
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      loadNotificationsStatus();
    } catch (err) {
      setNotificationsStatus("Couldn't enable notifications — please try again.");
    }
  }

  async function disableNotifications() {
    try {
      setNotificationsStatus("Disabling…");
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.getSubscription();
      if (sub) await sub.unsubscribe();
      const resp = await apiFetch("/api/notifications/subscriptions", { method: "DELETE" });
      if (!resp.ok && resp.status !== 401) throw new Error("HTTP " + resp.status);
      loadNotificationsStatus();
    } catch (err) {
      setNotificationsStatus("Couldn't disable notifications — please try again.");
    }
  }

  async function sendTestNotification() {
    setNotificationsTestStatus("Sending…");
    try {
      const resp = await apiFetch("/api/notifications/test", { method: "POST" });
      if (resp.status === 503) {
        setNotificationsTestStatus("No devices subscribed.");
        return;
      }
      if (resp.status === 429) {
        setNotificationsTestStatus("Too many test notifications — please wait a bit and try again.");
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      if (data.sent > 0) {
        setNotificationsTestStatus("Test sent — check your notifications.");
      } else {
        setNotificationsTestStatus("No devices subscribed.");
      }
    } catch (err) {
      setNotificationsTestStatus("Couldn't send a test notification — please try again.");
    }
  }

  // Fire-and-forget: asks the server to notify about reminders that are
  // due. Never shows UI and never throws — a failure here is silent.
  // Piece 9: reads the response (only when resp.ok; silent on a 503 /
  // throttle / network error, as before). If the server actually
  // push-notified a reminder, its first item lights the avatar's
  // attention cue with the real reminder title — so the cue only ever
  // fires for reminders that were really notified, never on a guess.
  async function checkDueReminders() {
    if (!meState.authenticated) return;
    try {
      const resp = await apiFetch("/api/notifications/check-due", { method: "POST" });
      if (!resp.ok) return;
      const data = await resp.json();
      const notified = Array.isArray(data.notified) ? data.notified : [];
      if (notified.length > 0) {
        const first = notified[0];
        setPresenceAttention({ kind: "reminder", reminderId: first.id, title: first.title || "" });
      }
    } catch (_) {
      /* Silent — due checks must never disturb chat or any other view. */
    }
  }

  // Piece 9: a push that arrives while the Companion is open also lights
  // the avatar — the service worker forwards the payload to this page
  // (see service-worker.js "push" handler). A reminder push carries its
  // reminder_id and the notification body as its title; any other push
  // is a plain update. "jarvis-push-acted" means the user tapped or
  // dismissed the notification, so the cue clears.
  if ("serviceWorker" in navigator && navigator.serviceWorker) {
    navigator.serviceWorker.addEventListener("message", (event) => {
      const data = (event && event.data) || {};
      if (data.type === "jarvis-push") {
        if (data.reminder_id) {
          setPresenceAttention({ kind: "reminder", reminderId: data.reminder_id, title: data.body || "" });
        } else {
          setPresenceAttention({ kind: "push", title: data.body || "", body: data.body || "" });
        }
      } else if (data.type === "jarvis-push-acted") {
        clearPresenceAttention();
      }
    });
  }

  if (notificationsEnableBtn) notificationsEnableBtn.addEventListener("click", enableNotifications);
  if (notificationsDisableBtn) notificationsDisableBtn.addEventListener("click", disableNotifications);
  if (notificationsTestBtn) notificationsTestBtn.addEventListener("click", sendTestNotification);
  // Piece 15: briefing preference toggle + manual send.
  if (briefingToggleEl) briefingToggleEl.addEventListener("change", () => setBriefingNotificationsPreference(briefingToggleEl.checked));
  if (briefingSendBtn) briefingSendBtn.addEventListener("click", sendTodaysBriefing);

  // --- Piece 20: browser extension tokens ---
  // The Chrome extension connects to the Jarvis cloud with a token
  // issued here. The token value is shown once, when created, and is
  // never stored in the page, in localStorage, or in any log — only
  // shown in the readonly field for copying. Revoking a token stops
  // the extension using it immediately.
  const extensionStatusEl = document.getElementById("extension-status");
  const extensionGenerateBtn = document.getElementById("extension-generate-btn");
  const extensionTokenNameInput = document.getElementById("extension-token-name-input");
  const extensionNewTokenBox = document.getElementById("extension-new-token");
  const extensionNewTokenValueEl = document.getElementById("extension-new-token-value");
  const extensionCopyTokenBtn = document.getElementById("extension-copy-token-btn");
  const extensionCopyStatusEl = document.getElementById("extension-copy-status");
  const extensionTokensListEl = document.getElementById("extension-tokens-list");
  const extensionTokensRefreshBtn = document.getElementById("extension-tokens-refresh-btn");

  function setExtensionStatus(msg) {
    if (extensionStatusEl) extensionStatusEl.textContent = msg || "";
  }

  function setExtensionCopyStatus(msg) {
    if (extensionCopyStatusEl) extensionCopyStatusEl.textContent = msg || "";
  }

  function formatTokenDate(value) {
    if (!value) return "—";
    const d = new Date(value);
    return isNaN(d.getTime()) ? "—" : d.toLocaleString();
  }

  function renderExtensionTokens(tokens) {
    if (!extensionTokensListEl) return;
    extensionTokensListEl.innerHTML = "";
    if (!tokens || tokens.length === 0) {
      const empty = document.createElement("p");
      empty.className = "key-status";
      empty.textContent = "No extension tokens yet — generate one above to connect the Chrome extension.";
      extensionTokensListEl.appendChild(empty);
      return;
    }
    tokens.forEach((t) => {
      const row = document.createElement("div");
      row.className = "action-item";
      const header = document.createElement("div");
      header.style.display = "flex";
      header.style.alignItems = "center";
      header.style.justifyContent = "space-between";
      header.style.gap = "8px";
      const nameEl = document.createElement("strong");
      nameEl.textContent = t.name || "Unnamed token";
      header.appendChild(nameEl);
      const revokeBtn = document.createElement("button");
      revokeBtn.className = "btn-secondary";
      revokeBtn.textContent = "Revoke";
      revokeBtn.addEventListener("click", () => revokeExtensionToken(t.id));
      header.appendChild(revokeBtn);
      row.appendChild(header);
      const meta = document.createElement("div");
      meta.className = "key-status";
      meta.textContent = "…"
        + (t.hint || "????")
        + " · Created " + formatTokenDate(t.created_at)
        + " · Last used " + (t.last_used_at ? formatTokenDate(t.last_used_at) : "never");
      row.appendChild(meta);
      extensionTokensListEl.appendChild(row);
    });
  }

  async function loadExtensionTokens() {
    if (!meState.authenticated) {
      setExtensionStatus("Sign in to manage extension tokens.");
      renderExtensionTokens([]);
      return;
    }
    setExtensionStatus("Checking…");
    try {
      const resp = await apiFetch("/api/extension/tokens", { cache: "no-store" });
      if (resp.status === 401) {
        setExtensionStatus("Sign in to manage extension tokens.");
        renderExtensionTokens([]);
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      renderExtensionTokens(data.tokens || []);
      setExtensionStatus("");
    } catch (err) {
      setExtensionStatus("Couldn't load extension tokens — please try again.");
      renderExtensionTokens([]);
    }
  }

  async function generateExtensionToken() {
    if (!meState.authenticated) {
      setExtensionStatus("Sign in to manage extension tokens.");
      return;
    }
    setExtensionStatus("Generating…");
    if (extensionCopyStatusEl) extensionCopyStatusEl.textContent = "";
    try {
      const name = (extensionTokenNameInput?.value || "").trim();
      const resp = await apiFetch("/api/extension/tokens", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(name ? { name } : {}),
      });
      if (resp.status === 401) {
        setExtensionStatus("Sign in to manage extension tokens.");
        return;
      }
      if (resp.status === 400) {
        setExtensionStatus("Token limit reached — revoke an old token before generating a new one (5 max).");
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      // Show the token value once, for copying only. It is never
      // stored anywhere and never logged.
      if (extensionNewTokenValueEl) extensionNewTokenValueEl.value = data.token || "";
      if (extensionNewTokenBox) extensionNewTokenBox.style.display = "";
      if (extensionTokenNameInput) extensionTokenNameInput.value = "";
      setExtensionStatus("Token created — copy it now, it will not be shown again.");
      loadExtensionTokens();
    } catch (err) {
      setExtensionStatus("Couldn't generate a token — please try again.");
    }
  }

  async function revokeExtensionToken(tokenId) {
    if (!tokenId) return;
    setExtensionStatus("Revoking…");
    try {
      const resp = await apiFetch("/api/extension/tokens/" + encodeURIComponent(tokenId), { method: "DELETE" });
      if (resp.status === 401) {
        setExtensionStatus("Sign in to manage extension tokens.");
        return;
      }
      if (resp.status === 404) {
        setExtensionStatus("That token was already revoked.");
        loadExtensionTokens();
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      setExtensionStatus("Token revoked — the extension using it is stopped.");
      loadExtensionTokens();
    } catch (err) {
      setExtensionStatus("Couldn't revoke that token — please try again.");
    }
  }

  async function copyExtensionToken() {
    const value = extensionNewTokenValueEl?.value || "";
    if (!value) {
      setExtensionCopyStatus("No token to copy — generate one first.");
      return;
    }
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(value);
      } else {
        extensionNewTokenValueEl.select();
        document.execCommand("copy");
      }
      setExtensionCopyStatus("Copied — save it somewhere safe, it will not be shown again.");
    } catch (err) {
      setExtensionCopyStatus("Couldn't copy automatically — select the token above and copy it manually.");
    }
  }

  if (extensionGenerateBtn) extensionGenerateBtn.addEventListener("click", generateExtensionToken);
  if (extensionCopyTokenBtn) extensionCopyTokenBtn.addEventListener("click", copyExtensionToken);
  if (extensionTokensRefreshBtn) extensionTokensRefreshBtn.addEventListener("click", loadExtensionTokens);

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
  // Piece 7: keep the avatar's waiting/offline cues fresh in the Chat
  // view — a light refresh every 60s (see refreshPresenceSignals).
  refreshPresenceSignals();
  setInterval(refreshPresenceSignals, 60000);
  // Piece 9: also re-check due reminders every 60s so the avatar's
  // attention cue fires while the app sits open. check-due is throttled
  // server-side to 1 call per 30s, so a 60s tick is safe; it stays
  // fire-and-forget and silent on failure.
  setInterval(checkDueReminders, 60000);

  // The wizard must force-appear whenever a step is pending — including
  // after a back-forward-cache restore or a tab switch, which do not
  // reload the page. Re-evaluate on pageshow and on becoming visible:
  // step 1 -> verify -> step 2 forced -> complete -> step 3, with no way
  // to skip steps 1-2.
  window.addEventListener("pageshow", function () { refreshMe(); });
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) refreshMe();
  });

  // A linked Companion (lock-and-key) resumes receiving relayed commands
  // after a reload — see the end of this handler: updateLinkedBanner()
  // and startLinkedPoller() must run AFTER the linked-device element
  // refs and linkedPollTimer are declared below, or the call throws a
  // ReferenceError (temporal dead zone) and aborts the rest of init.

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
        closeSidebar();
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

  // --- Streaming trace panel (Piece 17) ---
  // Every step comes from a real SSE event — meta, tool_call,
  // tool_result, done — never invented or scripted. Durations are real
  // milliseconds since the turn started.
  function traceSetStatus(text) {
    if (traceStatusEl) traceStatusEl.textContent = text;
  }
  function traceSetExpanded(expanded) {
    if (!tracePanel) return;
    tracePanel.classList.toggle("trace-collapsed", !expanded);
    if (traceToggleBtn) traceToggleBtn.setAttribute("aria-expanded", expanded ? "true" : "false");
  }
  function traceShowEmptyIfIdle() {
    // Idle with no steps yet: the honest empty state. Never shown while
    // steps exist — a completed trace stays visible after done.
    if (traceEmptyEl) {
      traceEmptyEl.style.display = (!traceStepsEl || traceStepsEl.children.length === 0) ? "" : "none";
    }
  }
  function traceResetTurn() {
    traceTurnStartMs = Date.now();
    tracePendingToolSteps = [];
    if (traceStepsEl) traceStepsEl.innerHTML = "";
    if (traceEmptyEl) traceEmptyEl.style.display = "none";
    traceSetStatus("Thinking…");
    traceSetExpanded(true); // auto-expand while a request is in flight
  }
  function traceElapsedMs() {
    return Date.now() - traceTurnStartMs;
  }
  function traceAddStep(label, status, durationMs) {
    if (!traceStepsEl) return null;
    const li = document.createElement("li");
    li.className = "trace-step"
      + (status === "done" ? " trace-step-done" : status === "failed" ? " trace-step-failed" : "");
    const dot = document.createElement("span");
    dot.className = "trace-step-dot";
    dot.setAttribute("aria-hidden", "true");
    const labelEl = document.createElement("span");
    labelEl.className = "trace-step-label";
    labelEl.textContent = label;
    const durEl = document.createElement("span");
    durEl.className = "trace-step-duration";
    if (typeof durationMs === "number") durEl.textContent = durationMs + " ms";
    li.appendChild(dot);
    li.appendChild(labelEl);
    li.appendChild(durEl);
    traceStepsEl.appendChild(li);
    if (traceEmptyEl) traceEmptyEl.style.display = "none";
    return li;
  }
  function traceCompleteStep(stepEl, success) {
    if (!stepEl) return;
    stepEl.classList.remove("trace-step-done", "trace-step-failed");
    stepEl.classList.add(success ? "trace-step-done" : "trace-step-failed");
    const durEl = stepEl.querySelector(".trace-step-duration");
    if (durEl) durEl.textContent = traceElapsedMs() + " ms";
  }
  function traceFailPendingSteps() {
    // The turn ended before these tool calls reported back — they did
    // not complete, so they are failed, not left pending forever.
    for (const pending of tracePendingToolSteps) {
      traceCompleteStep(pending.stepEl, false);
    }
    tracePendingToolSteps = [];
  }
  function traceFinishTurn() {
    const ms = traceElapsedMs();
    traceAddStep("Done in " + ms + " ms", "done", ms);
    traceSetStatus("Done in " + ms + " ms");
  }
  // The header button toggles the panel collapsed/expanded afterwards
  // (session-only, no persistence). While a request is in flight the
  // panel auto-expands on send; the user can still collapse it.
  if (traceToggleBtn) {
    traceToggleBtn.addEventListener("click", () => {
      traceSetExpanded(tracePanel ? tracePanel.classList.contains("trace-collapsed") : true);
    });
  }

  // Shared post-reply block for the streaming and non-streaming paths:
  // Replay, TTS (with the Piece 13 held-pause logic), presence, then
  // the confirmation / presence-signal refresh. One copy, so the two
  // paths cannot drift — behaviour unchanged from the old inline block.
  async function finishTurn(data) {
    // Piece 14: this is now the most recent assistant reply — the
    // one Replay offers. (Error / stop messages never reach here.)
    markReplayableReply(data.reply);

    // Optional Text-to-Speech
    if (ttsToggle.checked && "speechSynthesis" in window && data.reply) {
      if (presencePaused && pauseKind === "held") {
        // Piece 13: the user paused while the request was in flight.
        // The request was NOT suspended — it just finished. Only the
        // reply's DELIVERY is held: it is already shown as text above
        // and is spoken when the user resumes. If there is nothing
        // speakable, there is nothing to hold — clear the pause and
        // complete the turn normally.
        if (!cleanSpeechText(data.reply)) {
          clearPausedState();
          showPresenceDone();
        } else {
          heldReplyText = data.reply;
          updatePresence();
        }
      } else {
        // The reply will be spoken: celebrate when speaking ends.
        presenceDoneAfterSpeaking = true;
        speakResponse(data.reply);
      }
    } else {
      // No speech: celebrate the completed turn right away. A held
      // pause ends here too — the reply arrived with nothing to
      // speak (or TTS was switched off mid-flight), so there is
      // nothing left to hold for Resume.
      if (presencePaused) clearPausedState();
      showPresenceDone();
    }

    // Check if any confirmation was requested
    await checkForPendingConfirmations();
    // Piece 7: a turn can also leave a gated device command waiting —
    // re-sync all presence signals now, not just on the next 60s tick.
    await refreshPresenceSignals();
  }

  // Map a non-ok chat response to the same friendly errors as before.
  // Shared by the stream attempt (no fallback on HTTP errors) and the
  // non-streaming path — one mapping, so the two cannot drift.
  async function throwChatHttpError(response) {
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

  async function sendChatNonStreaming(text) {
    // Today's /api/chat path, unchanged: the stream fallback calls this
    // when no SSE event has arrived yet, and it runs the same error
    // mapping as the stream's non-ok responses.
    const response = await apiFetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
      signal: activeAbortController.signal,
    });
    if (!response.ok) await throwChatHttpError(response);
    const data = await response.json();
    appendMessage("assistant", data.reply, data.tools_executed);
    return data;
  }

  async function sendChatStream(text, streamBubble, streamBody) {
    // Piece 17: POST /api/chat/stream and parse its SSE events
    // (`event: <type>\ndata: <json>\n\n`). Returns:
    //   { outcome: "done", data } — `done` arrived; the bubble is
    //     finalised with the authoritative reply + tool pills.
    //   { outcome: "fallback" } — nothing arrived yet and the stream
    //     could not be read (network drop / no readable body), OR an
    //     `error` event arrived before any reply text or tool work;
    //     the caller retries once via /api/chat. Usage is recorded
    //     only on `done`, so this cannot double-charge. The `meta`
    //     trace step does not count as content — it is not a reply.
    //   { outcome: "error-shown" } — an `error` event, or the stream
    //     died, AFTER reply text or tool work arrived; the failure
    //     is already in the chat (partial text kept, or the error
    //     shown as the reply).
    // Non-ok HTTP responses throw via the shared mapping (no
    // fallback — an HTTP error is a real answer from the server).
    // AbortError propagates to the caller's stop handling.
    let response;
    try {
      response = await apiFetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
        signal: activeAbortController.signal,
      });
    } catch (err) {
      if (err.name === "AbortError") throw err;
      if (err.name === "TypeError") return { outcome: "fallback" };
      if (streamBubble) streamBubble.remove();
      throw err;
    }
    if (!response.ok) {
      if (streamBubble) streamBubble.remove();
      await throwChatHttpError(response);
    }
    if (!response.body) return { outcome: "fallback" };

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let eventName = "";
    let dataLines = [];
    let eventsSeen = false;
    let sawContent = false;
    let streamedText = "";
    let streamOutcome = null;

    const showStreamError = (message) => {
      // An `error` event: the partial text stays in the bubble; the
      // error is a separate assistant message, exactly like today's
      // error path. With no text yet, the error IS the assistant
      // reply (the empty bubble is removed first, so no stray empty
      // bubble remains).
      if (!streamedText && streamBubble) streamBubble.remove();
      appendMessage("assistant", "Error: " + message);
      traceFailPendingSteps();
      traceSetStatus("Error");
      setPresenceError();
      clearPausedState();
    };

    const showStreamTimeout = () => {
      // The stream died after events arrived: keep the partial text
      // and say so, exactly like today's TypeError path — never a
      // silent retry, never a fallback once an event has arrived.
      appendMessage("assistant", "That took too long — please try again.");
      traceFailPendingSteps();
      traceSetStatus("Error");
      setPresenceError();
      clearPausedState();
    };

    const handleSseEvent = (type, data) => {
      if (type === "meta") {
        // First event: the trace's first step comes from this, never
        // guessed — fast path skips tools, tool path needs them.
        traceAddStep(
          data && data.fast_path
            ? "Direct answer — no tools needed"
            : "Checking what tools are needed…",
          "done",
          traceElapsedMs()
        );
      } else if (type === "text") {
        if (data && typeof data.text === "string") {
          if (data.text) sawContent = true;
          streamedText += data.text;
          if (streamBody) {
            streamBody.innerHTML = formatMessageBody(streamedText);
            chatStream.scrollTop = chatStream.scrollHeight;
          }
        }
      } else if (type === "tool_call") {
        sawContent = true;
        const toolName = (data && data.tool_name) || "tool";
        const stepEl = traceAddStep("Called " + toolName, "pending");
        tracePendingToolSteps.push({ toolName, stepEl });
      } else if (type === "tool_result") {
        sawContent = true;
        const toolName = data && data.tool_name;
        for (let i = tracePendingToolSteps.length - 1; i >= 0; i--) {
          if (tracePendingToolSteps[i].toolName === toolName) {
            const pending = tracePendingToolSteps.splice(i, 1)[0];
            traceCompleteStep(pending.stepEl, data ? data.success !== false : true);
            break;
          }
        }
      } else if (type === "done") {
        // Authoritative reply, in case the streamed text drifted.
        if (streamBody) streamBody.innerHTML = formatMessageBody(data.reply || streamedText);
        attachToolPills(streamBubble, data.tools_executed);
        traceFinishTurn();
        streamOutcome = { outcome: "done", data };
      } else if (type === "error") {
        if (!sawContent) {
          // The stream died before producing any reply text or tool
          // work (the `meta` trace step does not count): fall back
          // once to the plain /api/chat path, exactly like a stream
          // that never started. This is the safety net for a broken
          // stream endpoint — the non-streaming path is the same
          // model, same key, same budget. The caller removes the
          // empty bubble and retries; nothing is shown yet.
          streamOutcome = { outcome: "fallback" };
        } else {
          const message = (data && typeof data.message === "string" && data.message.trim())
            ? data.message
            : "Something went wrong — please try again.";
          showStreamError(message);
          streamOutcome = { outcome: "error-shown" };
        }
      }
      // Unknown event types are ignored — never rendered as steps.
    };

    try {
      for (;;) {
        const { done: readerDone, value } = await reader.read();
        if (readerDone || streamOutcome) break;
        buffer += decoder.decode(value, { stream: true });
        let newlineIdx;
        while ((newlineIdx = buffer.indexOf("\n")) !== -1) {
          let line = buffer.slice(0, newlineIdx);
          buffer = buffer.slice(newlineIdx + 1);
          if (line.endsWith("\r")) line = line.slice(0, -1);
          if (line === "") {
            // Blank line: dispatch the buffered event. A chunk may
            // split a line mid-way — the buffer keeps the remainder
            // until its newline arrives, so partial lines never parse.
            if (dataLines.length > 0) {
              eventsSeen = true;
              const type = eventName;
              const raw = dataLines.join("\n");
              eventName = "";
              dataLines = [];
              let parsed = null;
              try { parsed = JSON.parse(raw); } catch (_) { parsed = null; }
              if (parsed) handleSseEvent(type, parsed);
            } else {
              eventName = "";
            }
            if (streamOutcome) break;
          } else if (line.startsWith("event:")) {
            eventName = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).replace(/^ /, ""));
          }
          // Lines starting with ":" are SSE comments — ignored.
        }
        if (streamOutcome) break;
      }
    } catch (err) {
      if (err.name === "AbortError") throw err;
      if (eventsSeen) {
        // The stream died mid-turn: keep the partial text and say so
        // honestly — never fall back once an event has arrived.
        showStreamTimeout();
        return { outcome: "error-shown" };
      }
      return { outcome: "fallback" };
    }
    if (streamOutcome) return streamOutcome;
    // The stream ended without `done`:
    if (eventsSeen) {
      showStreamTimeout();
      return { outcome: "error-shown" };
    }
    return { outcome: "fallback" };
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
    // A new send clears any stale error tint and any pending
    // "task done" from the previous turn — and any paused state: a
    // fresh turn starts unpaused (its reply will be spoken normally).
    clearPresenceError();
    clearPausedState();
    // A new turn also supersedes any spoken reply still in flight:
    // cancel it outright. A paused utterance would otherwise sit
    // frozen in the browser, unheard, until the new reply arrives —
    // or forever, if this request fails — while the avatar wrongly
    // kept saying "Speaking…".
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    presenceSpeaking = false;
    presenceDoneAfterSpeaking = false;
    // Piece 14: a new turn also clears any in-flight speech progress —
    // the old utterance's fraction must not linger into the new reply.
    resetSpeechProgress();
    setOperationActive(true);
    // Piece 17: the trace resets for this turn and auto-expands.
    traceResetTurn();

    try {
      // The empty assistant bubble goes up before the fetch so the
      // user sees it immediately; `text` events fill it in.
      appendMessage("assistant", "");
      const streamBubble = chatStream.lastElementChild;
      const streamBody = streamBubble ? streamBubble.querySelector(".message-body") : null;
      const streamResult = await sendChatStream(text, streamBubble, streamBody);
      if (streamResult.outcome === "done") {
        await finishTurn(streamResult.data);
      } else if (streamResult.outcome === "fallback") {
        // No reply content arrived and the stream could not be read,
        // or an `error` event arrived before any text/tool work: one
        // retry over the plain /api/chat path, unchanged. Usage is
        // recorded only on `done`, so this cannot double-charge.
        if (streamBubble) streamBubble.remove();
        const data = await sendChatNonStreaming(text);
        traceFinishTurn();
        await finishTurn(data);
      }
      // "error-shown": the failure is already in the chat (partial
      // text kept, or the error message shown as the reply) — the
      // turn ends here, with no TTS and no confirmation refresh,
      // exactly like today's error path.
    } catch (err) {
      if (err.name === "AbortError") {
        appendMessage("assistant", "Operation stopped by user.");
        traceSetStatus("Stopped");
      } else if (err.name === "TypeError") {
        // The request never got a response (network dropped / fetch timed
        // out). Same friendly wording as a 504 — never "Failed to fetch".
        appendMessage("assistant", "That took too long — please try again.");
        setPresenceError();
        traceSetStatus("Error");
        // No reply is coming, so a held pause ends here — Resume would
        // have nothing to play.
        clearPausedState();
      } else {
        appendMessage("assistant", `Error: ${err.message}`);
        setPresenceError();
        traceSetStatus("Error");
        clearPausedState();
      }
    } finally {
      activeAbortController = null;
      setOperationActive(false);
      traceShowEmptyIfIdle();
    }
  }

  // Send a real chat command from any view (idea cards, library rows,
  // "Ask Jarvis about this" buttons): switch to Chat and send it.
  function askJarvis(cmd) {
    showView("chat");
    const text = (cmd || "").trim();
    if (!text) {
      if (commandInput) commandInput.focus();
      return;
    }
    commandInput.value = text;
    commandInput.style.height = "auto";
    handleSendCommand();
  }

  function setOperationActive(active) {
    presenceThinking = active;
    updatePresence();
    refreshOperationBar();
    if (active) {
      sendBtn.disabled = true;
    } else {
      sendBtn.disabled = false;
    }
  }

  // --- Stop / Pause Control ---
  stopBtn.addEventListener("click", async () => {
    // Stop cancels everything — including a paused state. A stopped
    // turn is never celebrated as "task done", and a held reply is
    // dropped (its text is already in the chat).
    clearPausedState();
    if (activeAbortController) {
      activeAbortController.abort();
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    // Cancelling speech ends the speaking state even if the utterance
    // onend event does not fire. A cancelled reply is not a completed
    // turn, so no "task done" celebration for it either.
    presenceSpeaking = false;
    presenceDoneAfterSpeaking = false;
    // Piece 14: a stopped reply leaves no progress behind either.
    resetSpeechProgress();
    updatePresence();
    try {
      await apiFetch("/api/remote/stop", { method: "POST" });
    } catch (_) {}
  });

  // Tool pills, shared by appendMessage and the Piece 17 streaming
  // bubble (finalised on `done`): one rendering, so the two paths
  // cannot drift.
  function toolPillsHtml(toolsExecuted) {
    if (!toolsExecuted || toolsExecuted.length === 0) return "";
    const pills = toolsExecuted.map((t) => {
      const statusClass = t.success ? "tool-success" : "tool-failure";
      return `<span class="tool-pill ${statusClass}">${escapeHtml(t.tool_name)}</span>`;
    }).join("");
    return `<div class="tool-pill-group"><span class="tool-pill-label">Tools:</span> ${pills}</div>`;
  }

  function attachToolPills(msgEl, toolsExecuted) {
    // Apply toolPillsHtml to a bubble that already exists (the
    // streaming bubble, finalised on `done`).
    if (!msgEl) return;
    const existing = msgEl.querySelector(".tool-pill-group");
    if (existing) existing.remove();
    const html = toolPillsHtml(toolsExecuted);
    if (html) msgEl.insertAdjacentHTML("beforeend", html);
  }

  // --- Chat Message Rendering ---
  function appendMessage(sender, text, toolsExecuted = [], opts = {}) {
    const msgEl = document.createElement("div");
    msgEl.className = `message ${sender}-message`;

    // Piece 26: history messages carry their position in the loaded
    // history (and the server timestamp when known) so a search
    // result can jump to them. Live chat messages have none of these.
    if (opts && typeof opts.historyIndex === "number") msgEl.dataset.historyIndex = String(opts.historyIndex);
    if (opts && opts.historyId !== null && opts.historyId !== undefined) msgEl.dataset.historyId = String(opts.historyId);
    if (opts && opts.createdAt) msgEl.dataset.createdAt = String(opts.createdAt);

    const nowStr = (opts && opts.createdAt) ? formatDateTime(opts.createdAt) : new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const senderName = sender === "user" ? "You" : "Jarvis";

    const toolsHtml = toolPillsHtml(toolsExecuted);

    // Piece 14: every assistant message carries a Replay button, hidden
    // by default. refreshReplayButton() shows it only on the message
    // holding the most recent replayable reply — never a dead button.
    const replayBtnHtml = sender === "assistant"
      ? `<button type="button" class="replay-btn" style="display: none;" title="Hear the last reply again"><span aria-hidden="true">↻</span> <span>Replay</span></button>`
      : "";

    msgEl.innerHTML = `
      <div class="message-header">
        <span class="sender-name">${escapeHtml(senderName)}</span>
        ${replayBtnHtml}
        <span class="timestamp">${nowStr}</span>
      </div>
      <div class="message-body">${formatMessageBody(text)}</div>
      ${toolsHtml}
    `;

    const replayBtn = msgEl.querySelector(".replay-btn");
    if (replayBtn) replayBtn.addEventListener("click", replayLastReply);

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

  function formatDateTime(iso) {
    if (!iso) return "";
    try {
      return new Date(iso).toLocaleString([], {
        month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
      });
    } catch (_) {
      return String(iso);
    }
  }

  // --- Confirmation Workflow Integration (Chat) ---
  async function checkForPendingConfirmations() {
    try {
      const resp = await apiFetch("/api/confirm/pending");
      if (!resp.ok) return;
      const pendingList = await resp.json();
      // Piece 7: the same list drives the avatar's waiting state.
      presenceToolWaiting = Array.isArray(pendingList) && pendingList.length > 0;
      updatePresence();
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
      ${action.source === "extension" ? '<span class="confirmation-source">via Browser extension</span>' : ""}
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
      // Piece 7: the pending list changed — re-sync the avatar's waiting state.
      await refreshPresenceSignals();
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
    // Piece 16: push-to-talk and wake-word listening share the one
    // SpeechRecognition — pause wake-word listening while the user
    // records, so the two never fight over the microphone.
    if (wakeWordListening) stopWakeWordListening();
    try {
      recognitionInstance = new SpeechRecognition();
      recognitionInstance.lang = "en-US";
      recognitionInstance.interimResults = true;
      recognitionInstance.maxAlternatives = 1;

      recognitionInstance.onstart = () => {
        isRecording = true;
        recordingBanner.style.display = "flex";
        voiceBtn.classList.add("recording");
        updatePresence();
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
    updatePresence();
    if (recognitionInstance) {
      try { recognitionInstance.stop(); } catch (e) {}
      recognitionInstance = null;
    }
    // Piece 16: resume wake-word listening now that recording is over,
    // if the user still has it on.
    if (wakeWordEnabled && !wakeWordListening) startWakeWordListening();
  }

  function cancelVoiceRecording() {
    stopVoiceRecording();
    commandInput.value = "";
    commandInput.style.height = "auto";
  }

  // --- Wake word "Hey Jarvis" (Piece 16, Phase 1) ---
  // Browser SpeechRecognition only — no keyword-spotting model, no
  // external service, no audio sent anywhere. The toggle is opt-in and
  // OFF by default: wake-word listening never starts without the user
  // explicitly turning it on, and it stops the moment the toggle goes
  // off (the microphone is released) or this tab closes. Listening uses
  // the browser's speech recognition (Chrome, in practice) — this is
  // NOT on-device keyword spotting and NOT a background service: it
  // works only while this tab is open and the toggle is on.
  const wakeWordToggle = document.getElementById("wake-word-toggle");
  const wakeWordStatusEl = document.getElementById("wake-word-status");
  const wakeWordIndicatorEl = document.getElementById("wake-word-indicator");
  // wakeWordEnabled is the user's intent (toggle on); wakeWordListening
  // is the real state (a recognition instance is actually running).
  // The two differ while starting, while paused for push-to-talk, and
  // after repeated failures — the status line always shows the real one.
  let wakeWordEnabled = false;
  let wakeWordListening = false;
  let wakeWordRecognition = null;
  let wakeWordRestartTimer = null;
  let wakeWordFailures = 0;
  const WAKE_WORD_PHRASE = "hey jarvis";
  const WAKE_WORD_MAX_FAILURES = 3;
  const WAKE_WORD_RESTART_BASE_MS = 500;
  const WAKE_WORD_RESTART_MAX_MS = 5000;

  function wakeWordHeard(transcript) {
    // Real transcript match only — never a timer or a fake trigger.
    // Case-insensitive; "hey jarvis", and the bare word "jarvis" also
    // wakes it (the common variant without "hey"). Punctuation and
    // extra spacing are ignored so "Hey, Jarvis!" still matches.
    const text = " " + String(transcript || "").toLowerCase().replace(/[^a-z0-9\s]/g, " ").replace(/\s+/g, " ").trim() + " ";
    return text.includes(" " + WAKE_WORD_PHRASE + " ") || text.includes(" jarvis ");
  }

  function setWakeWordStatus(msg) {
    if (wakeWordStatusEl) wakeWordStatusEl.textContent = msg || "";
  }

  function updateWakeWordIndicator() {
    // The indicator shows ONLY while recognition is actually running —
    // never while the toggle is on but listening has stopped. It is
    // visually distinct from active recording (muted pill, no pulsing
    // ring): waiting for the wake word is not the same as recording.
    if (wakeWordIndicatorEl) {
      wakeWordIndicatorEl.style.display = wakeWordListening ? "" : "none";
    }
  }

  function scheduleWakeWordRestart() {
    if (!wakeWordEnabled || wakeWordRestartTimer) return;
    // Small backoff that grows with consecutive failures, capped —
    // Chrome can stop continuous recognition by itself after silence
    // or an error, so restart while the toggle is on, but never spin.
    const delay = Math.min(
      WAKE_WORD_RESTART_BASE_MS * Math.pow(2, Math.max(0, wakeWordFailures - 1)),
      WAKE_WORD_RESTART_MAX_MS
    );
    setWakeWordStatus("Wake-word listening paused — restarting…");
    wakeWordRestartTimer = setTimeout(() => {
      wakeWordRestartTimer = null;
      if (wakeWordEnabled && !isRecording) startWakeWordListening();
    }, delay);
  }

  function stopWakeWordListening() {
    if (wakeWordRestartTimer) {
      clearTimeout(wakeWordRestartTimer);
      wakeWordRestartTimer = null;
    }
    const recognition = wakeWordRecognition;
    // Clear first: the recognition's own onend must see that this
    // instance is no longer current, so it never restarts after a stop.
    wakeWordRecognition = null;
    wakeWordListening = false;
    updateWakeWordIndicator();
    if (recognition) {
      try { recognition.stop(); } catch (e) {}
    }
  }

  function startWakeWordListening() {
    if (!wakeWordEnabled || wakeWordListening || isRecording) return;
    if (!SpeechRecognition) {
      setWakeWordStatus("Voice recognition is not supported in this browser — try Chrome.");
      return;
    }
    try {
      const recognition = new SpeechRecognition();
      recognition.lang = "en-US";
      recognition.continuous = true;
      recognition.interimResults = true;
      recognition.maxAlternatives = 1;
      wakeWordRecognition = recognition;

      recognition.onstart = () => {
        wakeWordListening = true;
        wakeWordFailures = 0;
        setWakeWordStatus("Listening for “Hey Jarvis”…");
        updateWakeWordIndicator();
      };

      recognition.onresult = (event) => {
        let transcript = "";
        for (let i = event.resultIndex; i < event.results.length; ++i) {
          transcript += event.results[i][0].transcript;
        }
        if (wakeWordHeard(transcript)) {
          onWakeWordDetected();
        }
      };

      recognition.onerror = (event) => {
        // "not-allowed" / "service-not-allowed": the user denied the
        // microphone (or the browser blocked it) — stop for real and
        // say so; never silently retry a denied permission.
        if (event.error === "not-allowed" || event.error === "service-not-allowed") {
          wakeWordEnabled = false;
          if (wakeWordToggle) wakeWordToggle.checked = false;
          stopWakeWordListening();
          setWakeWordStatus("Microphone access was denied — allow the microphone for this site in your browser settings, then turn the wake word on again.");
          return;
        }
        // Other errors (no-speech, network, audio-capture, aborted)
        // end this recognition run; onend below restarts it while the
        // toggle is on, with backoff, until repeated failures stop it.
        wakeWordFailures += 1;
      };

      recognition.onend = () => {
        // onend also fires after a clean stop() — only restart when the
        // toggle is still on and this instance is still the current one.
        if (wakeWordRecognition !== recognition) return;
        wakeWordRecognition = null;
        wakeWordListening = false;
        updateWakeWordIndicator();
        if (!wakeWordEnabled || isRecording) return;
        if (wakeWordFailures >= WAKE_WORD_MAX_FAILURES) {
          wakeWordEnabled = false;
          if (wakeWordToggle) wakeWordToggle.checked = false;
          setWakeWordStatus("Wake-word listening stopped after repeated errors — turn it on again to retry.");
          return;
        }
        scheduleWakeWordRestart();
      };

      recognition.start();
    } catch (e) {
      console.warn("Wake-word recognition start failed:", e);
      wakeWordRecognition = null;
      wakeWordListening = false;
      updateWakeWordIndicator();
      scheduleWakeWordRestart();
    }
  }

  function onWakeWordDetected() {
    // A real transcript match: stop wake-word listening, then start
    // the normal voice interaction — exactly as if the user had tapped
    // the voice button. The avatar switches to the real "listening"
    // state via startVoiceRecording (isRecording), not via a fake cue.
    stopWakeWordListening();
    startVoiceRecording();
  }

  function setWakeWordEnabled(enabled) {
    wakeWordEnabled = enabled;
    if (enabled) {
      if (!SpeechRecognition) {
        wakeWordEnabled = false;
        if (wakeWordToggle) wakeWordToggle.checked = false;
        setWakeWordStatus("Voice recognition is not supported in this browser — try Chrome.");
        return;
      }
      if (isRecording) {
        setWakeWordStatus("Wake word will start when this recording stops.");
        return;
      }
      setWakeWordStatus("Starting wake-word listening…");
      startWakeWordListening();
    } else {
      stopWakeWordListening();
      setWakeWordStatus("Wake word is off.");
    }
  }

  if (wakeWordToggle) {
    wakeWordToggle.addEventListener("change", () => setWakeWordEnabled(wakeWordToggle.checked));
  }
  // Initial state: OFF by default; if the browser has no speech
  // recognition at all, say so up front instead of offering a dead toggle.
  if (!SpeechRecognition) {
    if (wakeWordToggle) wakeWordToggle.disabled = true;
    setWakeWordStatus("Voice recognition is not supported in this browser — try Chrome.");
  }

  function cleanSpeechText(text) {
    // Clean text of markdown before speaking. Shared with the
    // held-reply path in handleSendCommand so "nothing speakable"
    // means the same thing in both places.
    return (text || "").replace(/\[(.*?)\]\(.*?\)/g, "$1").replace(/[*#`_]/g, "").trim();
  }

  function speakResponse(text) {
    // Returns true when an utterance was actually started, false when
    // there is nothing speakable (or no speech API) — the caller uses
    // this to decide whether there is anything to hold or celebrate.
    if (!("speechSynthesis" in window)) return false;
    window.speechSynthesis.cancel();
    const cleanText = cleanSpeechText(text);
    if (!cleanText) return false;
    // Piece 14: a fresh utterance gets fresh progress. The sequence
    // token keeps a stale (cancelled) utterance's late onboundary /
    // onend from moving or clearing the new utterance's progress.
    const seq = ++speechUtteranceSeq;
    speechProgressCurrentSeq = seq;
    resetSpeechProgress();
    speechProgressTotal = cleanText.length;

    const utterance = new SpeechSynthesisUtterance(cleanText);
    utterance.rate = 1.0;
    utterance.pitch = 1.0;
    // The speaking state is real TTS activity only: onstart when the
    // voice actually begins, onend/onerror when it stops.
    utterance.onstart = () => {
      presenceSpeaking = true;
      // The clock starts when the voice actually begins — the remaining
      // estimate is measured from real speaking time, never from the
      // moment speak() was called.
      if (seq === speechProgressCurrentSeq) speechProgressStartMs = Date.now();
      updatePresence();
    };
    // Word-timed speaking (Piece 6): onboundary fires per word as the
    // reply is spoken — pulse the core on each word. This is word-timed,
    // NOT waveform lip-sync (SpeechSynthesis exposes no audio samples).
    // Browsers that never fire onboundary simply keep the base speaking
    // rhythm, so the avatar never freezes mid-sentence.
    utterance.onboundary = (event) => {
      if (event && event.name === "word") {
        pulsePresenceWord();
        // Piece 14: the ONLY source of progress — the real character
        // index of the word being spoken. Browsers that never fire
        // onboundary simply never update the bar, so no progress shows.
        if (typeof event.charIndex === "number") updateSpeechProgress(event.charIndex, seq);
      }
    };
    utterance.onend = () => {
      presenceSpeaking = false;
      // Piece 14: the utterance is over — its progress goes with it.
      // (Stale-utterance guard: a cancelled utterance's late onend
      // must not clear the new utterance's progress.)
      if (seq === speechProgressCurrentSeq) resetSpeechProgress();
      // Piece 13: if the utterance ended while paused (a known browser
      // quirk — Chrome can drop a long-paused utterance), the pause is
      // over but no resume happened: clear the paused state and do NOT
      // claim a resume or celebrate a completed spoken turn. The reply
      // text is already in the chat, so nothing is lost.
      if (presencePaused) {
        clearPausedState();
        presenceDoneAfterSpeaking = false;
        return;
      }
      updatePresence();
      if (presenceDoneAfterSpeaking) {
        presenceDoneAfterSpeaking = false;
        showPresenceDone();
      }
    };
    utterance.onerror = () => {
      presenceSpeaking = false;
      presenceDoneAfterSpeaking = false;
      // Piece 14: a failed utterance leaves no progress behind either.
      if (seq === speechProgressCurrentSeq) resetSpeechProgress();
      // Piece 13: an error while paused ends the pause too — same
      // rule as onend, no stuck "Paused" state.
      if (presencePaused) clearPausedState();
      updatePresence();
    };
    window.speechSynthesis.speak(utterance);
    return true;
  }

  // --- Motion engine: per-pixel scroll (progress bar + wordmark) and
  // ambient-orb pointer parallax. Same patterns as
  // frontend/landing/landing.js. Fine pointers only; touch and
  // reduced-motion users get none of it. (Cursor glow/ring, magnetic
  // buttons and 3D message tilt were removed in the modern redesign.)
  (function initMotion() {
    const motionOK = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const finePointer = window.matchMedia("(pointer: fine)").matches;
    if (!motionOK) return;
    const orbEls = Array.prototype.slice.call(document.querySelectorAll("#ambient-3d .orb i")).map(function (el) {
      const host = el.parentElement;
      return { el: el, depth: parseFloat((host && host.getAttribute("data-depth")) || "20") };
    });
    const wordmarkEl = document.getElementById("chat-wordmark");
    const progressFill = document.getElementById("scroll-progress-fill");
    let gxT = -200, gyT = -200, gx = -200, gy = -200;
    let ticking = false;
    function applyFrame() {
      gx += (gxT - gx) * 0.2; gy += (gyT - gy) * 0.2;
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
      if (Math.abs(gxT - gx) > 0.5 || Math.abs(gyT - gy) > 0.5) {
        requestTick();
      }
    }
    function requestTick() {
      if (!ticking) { ticking = true; requestAnimationFrame(applyFrame); }
    }
    if (finePointer) {
      document.addEventListener("pointermove", function (ev) {
        gxT = ev.clientX; gyT = ev.clientY;
        requestTick();
      }, { passive: true });
    }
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

  // --- Sidebar & SPA routing ---
  function isMobileLayout() {
    return window.matchMedia("(max-width: 1023px)").matches;
  }

  function openSidebar() {
    document.body.classList.add("sidebar-open");
    if (drawerBackdrop) drawerBackdrop.style.display = "block";
  }

  function closeSidebar() {
    document.body.classList.remove("sidebar-open");
    if (drawerBackdrop) drawerBackdrop.style.display = "none";
  }

  if (menuBtn) menuBtn.addEventListener("click", openSidebar);
  if (sidebarBackBtn) {
    sidebarBackBtn.addEventListener("click", () => {
      if (isMobileLayout()) {
        closeSidebar();
      } else {
        // Desktop: collapse to an icon rail (and back).
        document.body.classList.toggle("sidebar-collapsed");
      }
    });
  }
  if (drawerBackdrop) drawerBackdrop.addEventListener("click", closeSidebar);
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") closeSidebar();
  });

  function showView(name, opts) {
    opts = opts || {};
    if (!VIEWS.includes(name)) name = "chat";
    currentView = name;
    views.forEach((v) => {
      v.classList.toggle("active", v.dataset.view === name);
    });
    sidebarItems.forEach((item) => {
      const active = item.dataset.view === name;
      item.classList.toggle("active", active);
      if (active) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    });
    // The footer input bar lives on Chat only.
    if (appFooter) appFooter.style.display = name === "chat" ? "flex" : "none";
    if (opts.updateHash !== false) {
      try {
        const hash = "#" + name;
        if (window.location.hash !== hash) {
          window.history.pushState(null, "", hash);
        }
      } catch (_) {}
    }
    closeSidebar();
    // Lazy-load each view's data when it is first shown.
    if (name === "ideas") loadIdeas();
    if (name === "library") { loadLibraryTab(libraryTab); loadBriefing(); }
    if (name === "connectors") loadConnectorsCatalog();
    if (name === "activity") loadActivity();
    if (name === "devices") { loadDevices(); startDevicesAutoRefresh(); }
    else stopDevicesAutoRefresh();
    if (name === "status") loadStatus();
    if (name === "capabilities") loadCapabilities();
    if (name === "settings") { loadDataBackups(); loadDevicesSummary(); if (meState.authenticated) { loadNotificationsStatus(); loadExtensionTokens(); } }
    if (name === "chat") { loadShortcuts(); chatStream.scrollTop = chatStream.scrollHeight; }
  }

  sidebarItems.forEach((item) => {
    item.addEventListener("click", () => showView(item.dataset.view));
  });

  window.addEventListener("hashchange", () => {
    const hash = (window.location.hash || "").replace(/^#/, "");
    if (VIEWS.includes(hash) && hash !== currentView) {
      showView(hash, { updateHash: false });
    }
  });

  // "Ask Jarvis about this" buttons on non-chat views: switch to Chat with
  // a prefilled real command (empty data-cmd just focuses the input).
  document.querySelectorAll(".ask-about-btn").forEach((btn) => {
    btn.addEventListener("click", () => askJarvis(btn.dataset.cmd || ""));
  });

  // --- Ideas view: prompt launcher from real loaded data only ---
  function renderIdeaCard(card) {
    const btn = document.createElement("button");
    btn.className = "idea-card";
    btn.type = "button";
    btn.innerHTML =
      "<h3>" + escapeHtml(card.title) + "</h3>" +
      "<p>" + escapeHtml(card.desc) + "</p>" +
      '<span class="idea-cta">Ask Jarvis →</span>';
    btn.addEventListener("click", () => askJarvis(card.cmd));
    return btn;
  }

  async function loadIdeas() {
    if (!ideasList) return;
    if (!meState.authenticated) {
      if (ideasStatusEl) ideasStatusEl.textContent = "";
      ideasList.innerHTML = '<div class="empty-state">Sign in to see suggestions based on your reminders and notes.</div>';
      return;
    }
    if (ideasStatusEl) ideasStatusEl.textContent = "Loading suggestions…";
    ideasList.innerHTML = "";
    const cards = [];
    // Daily briefing: a real feature launcher (chat command, not data).
    cards.push({
      title: "Daily briefing",
      desc: "A summary of your reminders, notes and tasks for today.",
      cmd: "Give me my daily briefing.",
    });
    // Today's reminders (GET /api/reminders).
    try {
      const resp = await apiFetch("/api/reminders", { cache: "no-store" });
      if (resp.ok) {
        const items = await resp.json();
        const upcoming = (Array.isArray(items) ? items : []).filter((r) => !r.completed);
        if (upcoming.length > 0) {
          cards.push({
            title: upcoming.length + (upcoming.length === 1 ? " upcoming reminder" : " upcoming reminders"),
            desc: "See what's due and when.",
            cmd: "List my upcoming reminders.",
          });
        }
      }
    } catch (_) {}
    // Recent notes count (GET /api/notes?limit=50).
    try {
      const resp = await apiFetch("/api/notes?limit=50", { cache: "no-store" });
      if (resp.ok) {
        const data = await resp.json();
        const arr = Array.isArray(data) ? data : data.notes;
        if (Array.isArray(arr) && arr.length > 0) {
          cards.push({
            title: "Summarize your latest note",
            desc: arr.length + (arr.length === 1 ? " note" : " notes") + " saved.",
            cmd: "Show my most recent note and summarize it.",
          });
        }
      }
    } catch (_) {}
    // Memories count (GET /api/memories).
    try {
      const resp = await apiFetch("/api/memories", { cache: "no-store" });
      if (resp.ok) {
        const items = await resp.json();
        if (Array.isArray(items) && items.length > 0) {
          cards.push({
            title: "What Jarvis remembers",
            desc: items.length + (items.length === 1 ? " memory" : " memories") + " saved.",
            cmd: "What do you remember about me?",
          });
        }
      }
    } catch (_) {}
    // Gmail / Calendar prompt cards, only when actually connected.
    try {
      const resp = await apiFetch("/api/auth/google/status", { cache: "no-store" });
      if (resp.ok) {
        const data = await resp.json();
        if (data.connected) {
          cards.push({
            title: "Summarize today's Gmail",
            desc: "Catch up on your inbox.",
            cmd: "Summarize today's Gmail.",
          });
          cards.push({
            title: "What's on my calendar today?",
            desc: "Today's events at a glance.",
            cmd: "What's on my calendar today?",
          });
        }
      }
    } catch (_) {}
    if (ideasStatusEl) ideasStatusEl.textContent = "";
    cards.forEach((c) => ideasList.appendChild(renderIdeaCard(c)));
  }

  // --- Library view: Notes / Memories / Reminders ---
  function setLibraryTab(tab) {
    libraryTab = tab;
    libraryTabs.forEach((t) => {
      const active = t.dataset.tab === tab;
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", active ? "true" : "false");
    });
    ["notes", "memories", "reminders"].forEach((t) => {
      const panel = document.getElementById("library-panel-" + t);
      if (panel) panel.style.display = t === tab ? "block" : "none";
    });
    // Piece 9: opening Reminders through any path acknowledges a
    // reminder attention cue — the user is now looking at the reminders.
    if (tab === "reminders" && presenceAttention && presenceAttention.kind === "reminder") {
      clearPresenceAttention();
    }
    loadLibraryTab(tab);
  }

  libraryTabs.forEach((t) => {
    t.addEventListener("click", () => setLibraryTab(t.dataset.tab));
  });

  function loadLibraryTab(tab) {
    if (tab === "notes") loadNotes();
    else if (tab === "memories") loadMemories();
    else if (tab === "reminders") loadReminders();
  }

  function renderLibraryItem(opts) {
    const item = document.createElement("div");
    item.className = "library-item";
    item.innerHTML =
      '<div class="library-item-head">' +
        '<span class="library-item-title-wrap">' +
          '<span class="library-item-title">' + escapeHtml(opts.title || "") + "</span>" +
          (opts.chip ? '<span class="library-item-chip">' + escapeHtml(opts.chip) + "</span>" : "") +
        "</span>" +
        (opts.meta ? '<span class="library-item-meta">' + escapeHtml(opts.meta) + "</span>" : "") +
      "</div>" +
      (opts.body ? '<div class="library-item-body">' + escapeHtml(opts.body) + "</div>" : "") +
      '<div class="library-item-actions"></div>';
    const actions = item.querySelector(".library-item-actions");
    (opts.actions || []).forEach((a) => {
      const btn = document.createElement("button");
      btn.className = "btn-ghost";
      btn.textContent = a.label;
      btn.addEventListener("click", a.onClick);
      actions.appendChild(btn);
    });
    if (!opts.actions || opts.actions.length === 0) actions.remove();
    return item;
  }

  async function loadNotes(query) {
    if (!notesListEl) return;
    const searching = !!(query && query.trim());
    if (notesStatusEl) notesStatusEl.textContent = searching ? "Searching notes…" : "Loading notes…";
    notesListEl.innerHTML = "";
    if (notesFallbackEl) notesFallbackEl.style.display = "none";
    const endpoint = searching
      ? "/api/notes/search?q=" + encodeURIComponent(query.trim())
      : "/api/notes?limit=50";
    try {
      const resp = await apiFetch(endpoint, { cache: "no-store" });
      if (resp.status === 404) {
        // The notes endpoints are not deployed yet: fall back to a
        // clearly-labelled chat command. Never render fake note rows.
        if (notesSearchWrap) notesSearchWrap.style.display = "none";
        if (notesFallbackEl) notesFallbackEl.style.display = "block";
        if (notesStatusEl) notesStatusEl.textContent = "";
        return;
      }
      if (resp.status === 401) {
        if (notesStatusEl) notesStatusEl.textContent = "Sign in to see your notes.";
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      let items = [];
      if (searching) {
        // Search shape: [{filename, snippets: [{text}]}].
        items = (Array.isArray(data) ? data : []).map((m) => ({
          title: (m.filename || "").replace(/\.md$/, ""),
          body: (m.snippets || []).map((s) => s.text).join(" … ").slice(0, 200),
          meta: (m.total_matches_in_file || 0) + " match" + ((m.total_matches_in_file || 0) === 1 ? "" : "es"),
          filename: m.filename,
        }));
      } else {
        // List shape: [{filename, title, content, modified_at}].
        const arr = Array.isArray(data) ? data : data.notes;
        items = (Array.isArray(arr) ? arr : []).map((n) => ({
          title: n.title || n.filename,
          body: (n.content || "").split("\n").filter(Boolean).slice(0, 2).join(" ").slice(0, 200),
          meta: formatDateTime(n.modified_at),
          filename: n.filename,
        }));
      }
      if (items.length === 0) {
        if (notesStatusEl) notesStatusEl.textContent = searching ? "No notes matched that search." : "No notes yet — create one by asking Jarvis in Chat.";
        return;
      }
      if (notesStatusEl) notesStatusEl.textContent = "";
      items.forEach((n) => {
        notesListEl.appendChild(renderLibraryItem({
          title: n.title,
          body: n.body,
          meta: n.meta,
          actions: [{
            label: "Summarize in Chat",
            onClick: () => askJarvis("Summarize my note '" + n.title + "'."),
          }],
        }));
      });
      libraryLoaded.notes = true;
    } catch (e) {
      if (notesStatusEl) notesStatusEl.textContent = "Couldn't load your notes — please try again.";
    }
  }

  if (notesSearchBtn) {
    notesSearchBtn.addEventListener("click", () => loadNotes(notesSearchInput ? notesSearchInput.value : ""));
  }
  if (notesSearchInput) {
    notesSearchInput.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") loadNotes(notesSearchInput.value);
    });
  }
  if (libraryFilesBtn) {
    // No direct files endpoint: route to Chat (list_files tool).
    libraryFilesBtn.addEventListener("click", () => askJarvis("List my workspace files."));
  }
  if (notesFallbackBtn) {
    notesFallbackBtn.addEventListener("click", () => askJarvis("List my recent notes."));
  }

  async function loadMemories() {
    if (!memoriesListEl) return;
    if (memoriesStatusEl) memoriesStatusEl.textContent = "Loading memories…";
    memoriesListEl.innerHTML = "";
    try {
      const resp = await apiFetch("/api/memories", { cache: "no-store" });
      if (resp.status === 401) {
        if (memoriesStatusEl) memoriesStatusEl.textContent = "Sign in to see your memories.";
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const items = await resp.json();
      if (!Array.isArray(items) || items.length === 0) {
        if (memoriesStatusEl) memoriesStatusEl.textContent = "No memories saved yet.";
        return;
      }
      if (memoriesStatusEl) memoriesStatusEl.textContent = "";
      items.forEach((m) => {
        memoriesListEl.appendChild(renderLibraryItem({
          title: m.key,
          body: m.content,
          meta: formatDateTime(m.updated_at),
          actions: [{
            label: "Delete",
            onClick: async () => {
              if (!window.confirm("Delete this memory ('" + m.key + "')?")) return;
              try {
                const del = await apiFetch("/api/memories/" + encodeURIComponent(m.key), { method: "DELETE" });
                if (!del.ok) throw new Error("HTTP " + del.status);
                loadMemories();
              } catch (_) {
                alert("Couldn't delete that memory — please try again.");
              }
            },
          }],
        }));
      });
      libraryLoaded.memories = true;
    } catch (e) {
      if (memoriesStatusEl) memoriesStatusEl.textContent = "Couldn't load your memories — please try again.";
    }
  }

  // --- Piece 25: recurring reminders ---
  // Short day names in Mon–Sun order; recurrence_days uses Mon=0..Sun=6.
  const RECURRENCE_DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

  // Human label for a reminder's recurrence, from the server's fields.
  // A missing recurrence means a one-time reminder ("none") — never
  // invent a repeat. Weekly with no usable days falls back to "Weekly".
  function recurrenceLabel(r) {
    const recurrence = r && typeof r.recurrence === "string" ? r.recurrence : "none";
    if (recurrence === "daily") return "Daily";
    if (recurrence === "weekly") {
      const days = Array.isArray(r.recurrence_days)
        ? r.recurrence_days.filter((d) => Number.isInteger(d) && d >= 0 && d <= 6).sort((a, b) => a - b)
        : [];
      if (days.length === 0) return "Weekly";
      return days.map((d) => RECURRENCE_DAY_NAMES[d]).join(" · ");
    }
    return null;
  }

  function isRecurring(r) {
    return !!r && (r.recurrence === "daily" || r.recurrence === "weekly");
  }

  // New-reminder form state: "none" | "daily" | "weekly", plus the
  // selected weekday numbers (weekly only).
  let newReminderRecurrence = "none";
  const newReminderWeekdays = new Set();

  function setNewReminderRecurrence(recurrence) {
    newReminderRecurrence = recurrence;
    document.querySelectorAll("#new-reminder-form [data-recurrence]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.recurrence === recurrence);
    });
    if (newReminderWeekdaysEl) {
      newReminderWeekdaysEl.style.display = recurrence === "weekly" ? "" : "none";
    }
    if (recurrence !== "weekly") {
      newReminderWeekdays.clear();
      document.querySelectorAll("#new-reminder-weekdays [data-day]").forEach((btn) => btn.classList.remove("active"));
    }
  }

  document.querySelectorAll("#new-reminder-form [data-recurrence]").forEach((btn) => {
    btn.addEventListener("click", () => setNewReminderRecurrence(btn.dataset.recurrence));
  });
  document.querySelectorAll("#new-reminder-weekdays [data-day]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const day = Number(btn.dataset.day);
      if (newReminderWeekdays.has(day)) {
        newReminderWeekdays.delete(day);
        btn.classList.remove("active");
      } else {
        newReminderWeekdays.add(day);
        btn.classList.add("active");
      }
    });
  });
  if (newReminderForm) {
    newReminderForm.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const title = newReminderTitleEl ? newReminderTitleEl.value.trim() : "";
      const dueTime = newReminderDueEl ? newReminderDueEl.value.trim() : "";
      const notes = newReminderNotesEl ? newReminderNotesEl.value.trim() : "";
      if (!title || !dueTime) {
        if (newReminderStatusEl) newReminderStatusEl.textContent = "Add a title and a due time.";
        return;
      }
      if (newReminderRecurrence === "weekly" && newReminderWeekdays.size === 0) {
        if (newReminderStatusEl) newReminderStatusEl.textContent = "Pick at least one weekday for a weekly reminder.";
        return;
      }
      const body = { title, due_time: dueTime, notes: notes || null, recurrence: newReminderRecurrence };
      if (newReminderRecurrence === "weekly") body.recurrence_days = [...newReminderWeekdays].sort((a, b) => a - b);
      if (newReminderStatusEl) newReminderStatusEl.textContent = "Adding reminder…";
      try {
        const resp = await apiFetch("/api/reminders", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        const data = await resp.json().catch(() => ({}));
        if (resp.status === 401) {
          if (newReminderStatusEl) newReminderStatusEl.textContent = "Sign in to create reminders.";
          return;
        }
        if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't create that reminder — please try again."));
        // Success: clear the form (back to a one-time reminder) and
        // reload the list. The status lives on the form's own line, so
        // the list reload can't wipe it. The repeat label comes from
        // the server's echo when present, else from what was sent.
        newReminderForm.reset();
        setNewReminderRecurrence("none");
        const created = data && typeof data.recurrence === "string" ? data : body;
        const label = recurrenceLabel(created);
        if (newReminderStatusEl) newReminderStatusEl.textContent = label ? "Reminder added — repeats " + label + "." : "Reminder added.";
        loadReminders();
      } catch (err) {
        if (newReminderStatusEl) newReminderStatusEl.textContent = "Couldn't create that reminder: " + err.message;
      }
    });
  }

  async function loadReminders() {
    if (!remindersListEl) return;
    if (remindersStatusEl) remindersStatusEl.textContent = "Loading reminders…";
    remindersListEl.innerHTML = "";
    try {
      const resp = await apiFetch("/api/reminders?include_completed=true", { cache: "no-store" });
      if (resp.status === 401) {
        if (remindersStatusEl) remindersStatusEl.textContent = "Sign in to see your reminders.";
        if (newReminderStatusEl) newReminderStatusEl.textContent = "Sign in to create reminders.";
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const items = await resp.json();
      if (!Array.isArray(items) || items.length === 0) {
        if (remindersStatusEl) remindersStatusEl.textContent = "No reminders yet — create one by asking Jarvis in Chat.";
        return;
      }
      if (remindersStatusEl) remindersStatusEl.textContent = "";
      items.forEach((r) => {
        const actions = [];
        if (!r.completed) {
          actions.push({
            label: "Complete",
            onClick: async () => {
              try {
                const done = await apiFetch("/api/reminders/" + encodeURIComponent(r.id) + "/complete", { method: "PATCH" });
                if (!done.ok) throw new Error("HTTP " + done.status);
                const doneData = await done.json().catch(() => ({}));
                // Completing a recurring reminder finishes this
                // occurrence only — the server reschedules the series.
                const recurring = isRecurring(doneData) || isRecurring(r);
                await loadReminders();
                if (recurring && remindersStatusEl && !remindersStatusEl.textContent) {
                  const next = doneData.due_time || (doneData.due_at ? formatDateTime(doneData.due_at) : "");
                  remindersStatusEl.textContent = next
                    ? "Done for this occurrence — the series continues (next: " + next + ")."
                    : "Done for this occurrence — the series continues.";
                }
              } catch (_) {
                alert("Couldn't complete that reminder — please try again.");
              }
            },
          });
        }
        actions.push({
          label: "Delete",
          onClick: async () => {
            // Deleting a recurring reminder stops the whole series.
            const confirmText = isRecurring(r)
              ? "Delete this recurring reminder ('" + r.title + "')? This stops the whole series."
              : "Delete this reminder ('" + r.title + "')?";
            if (!window.confirm(confirmText)) return;
            try {
              const del = await apiFetch("/api/reminders/" + encodeURIComponent(r.id), { method: "DELETE" });
              const data = await del.json().catch(() => ({}));
              if (!del.ok) throw new Error(friendlyDetail(data.detail, "HTTP " + del.status));
              if (data.requires_confirmation) {
                if (remindersStatusEl) remindersStatusEl.textContent = "Delete needs your approval — check Activity to approve it.";
              }
              loadReminders();
            } catch (err) {
              if (remindersStatusEl) remindersStatusEl.textContent = "Couldn't delete that reminder: " + err.message;
            }
          },
        });
        remindersListEl.appendChild(renderLibraryItem({
          title: (r.completed ? "✓ " : "") + r.title,
          body: r.notes || "",
          meta: r.due_time || "",
          chip: recurrenceLabel(r),
          actions,
        }));
      });
      libraryLoaded.reminders = true;
    } catch (e) {
      if (remindersStatusEl) remindersStatusEl.textContent = "Couldn't load your reminders — please try again.";
    }
  }

  // --- Piece 28: Today's briefing card (Library view) ---
  // Reads the same real briefing the 07:00 push sends — GET
  // /api/notifications/briefing returns build_daily_briefing's output
  // AS-IS plus top-level `date` and `empty` — and shows it on a card
  // above the Library tabs. Read-only: it never sends a briefing, and
  // it never shows an item that is not in the response.
  //
  // Listen reads the briefing aloud through the EXISTING spoken-reply
  // path (speakResponse → speechSynthesis, with the avatar's speaking
  // state from its onstart/onend). No second TTS path exists: Pause /
  // Resume are the existing pauseSpeech()/resumeSpeech(), and Stop is
  // the same cancel sequence as the chat Stop button. The chat
  // operation bar lives in the Chat view, so the card carries its own
  // Pause / Resume / Stop buttons while the briefing is being read.
  const BRIEFING_SIGNIN = "Sign in to see your briefing.";
  const BRIEFING_UNAVAILABLE = "Briefing is not available right now.";
  const BRIEFING_EMPTY = "Nothing to brief today — add a reminder or a note.";
  const BRIEFING_NO_TTS = "Your browser doesn't support speech — the briefing is shown as text above.";
  const BRIEFING_NOTHING_SPEAKABLE = "There's nothing to read aloud today.";
  const briefingCardEl = document.getElementById("briefing-card");
  const briefingDateEl = document.getElementById("briefing-date");
  const briefingStatusEl = document.getElementById("briefing-status");
  const briefingContentEl = document.getElementById("briefing-content");
  const briefingListenBtn = document.getElementById("briefing-listen-btn");
  const briefingPauseBtn = document.getElementById("briefing-pause-btn");
  const briefingResumeBtn = document.getElementById("briefing-resume-btn");
  const briefingStopBtn = document.getElementById("briefing-stop-btn");
  const briefingRefreshBtn = document.getElementById("briefing-refresh-btn");
  // Plain-words text built from the loaded briefing, or null when there
  // is nothing to read. The live utterance is tracked by its speech
  // sequence token: a newer utterance (a chat reply, a Replay) ends
  // the listen, and the watch below ends it when the speech API
  // reports nothing speaking and nothing queued.
  let briefingSpeakableText = null;
  let briefingListening = false;
  let briefingSpeechSeq = 0;
  let briefingListenTimer = null;
  const BRIEFING_LISTEN_POLL_MS = 400;

  function briefingDateWords(isoDate) {
    // "2026-12-09" -> "9 December 2026", for speaking in plain words.
    // Anything unparseable is omitted from speech, never guessed.
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate || "");
    if (!m) return "";
    const months = ["January", "February", "March", "April", "May", "June",
      "July", "August", "September", "October", "November", "December"];
    const month = months[parseInt(m[2], 10) - 1];
    const day = parseInt(m[3], 10);
    if (!month || !day) return "";
    return day + " " + month + " " + m[1];
  }

  function buildBriefingSpeakableText(parts) {
    // Plain words only — speakResponse strips markdown itself, so this
    // builds from the response fields and nothing else.
    if (parts.textShape) return "Today's briefing. " + parts.textShape;
    const lines = [];
    const dateWords = briefingDateWords(parts.date);
    lines.push(dateWords ? "Today's briefing for " + dateWords + "." : "Today's briefing.");
    if (parts.reminders.length) {
      lines.push("Reminders:");
      parts.reminders.forEach((r) => {
        let line = (r.title || "Untitled reminder").trim();
        if (r.due_time) line += ", due " + r.due_time;
        const label = (r.recurrence_label || "").trim();
        if (label) line += ", " + label;
        lines.push(line + ".");
      });
    }
    if (parts.notes.length) {
      lines.push("Notes:");
      parts.notes.forEach((n) => {
        let line = (n.title || "Untitled note").trim();
        const tasks = (n.tasks_preview || []).filter(Boolean);
        if (tasks.length) line += ": " + tasks.join(", ");
        lines.push(line + ".");
      });
    }
    return lines.join(" ");
  }

  function refreshBriefingListenButtons() {
    if (!briefingListenBtn) return;
    // Listen doubles as Stop while the briefing is being read. With no
    // speech API the button says so plainly instead of failing silently.
    if (!("speechSynthesis" in window)) {
      briefingListenBtn.textContent = "Listen unavailable";
      briefingListenBtn.disabled = true;
    } else {
      briefingListenBtn.textContent = briefingListening ? "Stop" : "Listen";
      briefingListenBtn.disabled = !briefingListening && !briefingSpeakableText;
    }
    // Pause / Resume are the existing chat controls, offered only while
    // the briefing is the live utterance — and Pause only where the
    // existing pause path is available (TTS toggle on + speech API).
    // The watch below refreshes these every tick, so a pause that takes
    // effect a tick late is still reflected.
    const showPauseResume = briefingListening && speechPauseAvailable();
    if (briefingPauseBtn) briefingPauseBtn.style.display = (showPauseResume && !presencePaused) ? "" : "none";
    if (briefingResumeBtn) briefingResumeBtn.style.display = (showPauseResume && presencePaused) ? "" : "none";
    if (briefingStopBtn) briefingStopBtn.style.display = briefingListening ? "" : "none";
  }

  function stopBriefingListenWatch() {
    if (briefingListenTimer) { clearInterval(briefingListenTimer); briefingListenTimer = null; }
  }

  function setBriefingListening(listening) {
    briefingListening = listening;
    if (!listening) stopBriefingListenWatch();
    refreshBriefingListenButtons();
  }

  function startBriefingListenWatch() {
    stopBriefingListenWatch();
    briefingListenTimer = setInterval(() => {
      if (!briefingListening) { stopBriefingListenWatch(); return; }
      // A newer utterance superseded the briefing read.
      if (speechProgressCurrentSeq !== briefingSpeechSeq) { setBriefingListening(false); return; }
      // The read is over when the speech API reports nothing speaking
      // and nothing queued. Paused counts as speaking (speaking stays
      // true while paused), so a pause never ends the listen early;
      // the not-yet-started gap is covered by pending.
      if ("speechSynthesis" in window) {
        const synth = window.speechSynthesis;
        if (!synth.speaking && !synth.pending) { setBriefingListening(false); return; }
      }
      refreshBriefingListenButtons();
    }, BRIEFING_LISTEN_POLL_MS);
  }

  function stopBriefingSpeech() {
    // Same stop sequence as the chat Stop button (Piece 13): cancel
    // the utterance, clear any pause, drop the speaking state and any
    // per-word progress. A stopped read-aloud is never celebrated as
    // a completed turn.
    clearPausedState();
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    presenceSpeaking = false;
    presenceDoneAfterSpeaking = false;
    resetSpeechProgress();
    setBriefingListening(false);
    updatePresence();
  }

  function onBriefingListenClick() {
    // Listen doubles as Stop while the briefing is being read.
    if (briefingListening) { stopBriefingSpeech(); return; }
    if (!("speechSynthesis" in window)) {
      if (briefingStatusEl) briefingStatusEl.textContent = BRIEFING_NO_TTS;
      return;
    }
    if (!briefingSpeakableText || !cleanSpeechText(briefingSpeakableText)) {
      if (briefingStatusEl) briefingStatusEl.textContent = BRIEFING_NOTHING_SPEAKABLE;
      return;
    }
    // A fresh listen supersedes a paused chat reply exactly as Replay
    // does: the pause ends first, then speakResponse cancels any speech
    // still in flight. The avatar's speaking state comes from
    // speakResponse's own onstart/onend — nothing here sets it.
    if (presencePaused) clearPausedState();
    if (speakResponse(briefingSpeakableText)) {
      briefingListening = true;
      briefingSpeechSeq = speechProgressCurrentSeq;
      startBriefingListenWatch();
      refreshBriefingListenButtons();
    }
  }

  function renderBriefing(data) {
    // The endpoint returns build_daily_briefing's output AS-IS plus
    // top-level date/empty; tolerate a {output: ...} wrap and a plain
    // {text} shape, and never render an item that is not in the
    // response.
    const b = (data && data.output && typeof data.output === "object") ? data.output : (data || {});
    const date = (data && data.date) || b.date || "";
    if (briefingDateEl) briefingDateEl.textContent = date || "";
    const emptyFlag = (data && data.empty === true) || b.empty === true;
    const textShape = typeof b.text === "string" ? b.text.trim() : "";
    const reminders = (b.local_reminders && Array.isArray(b.local_reminders.items)) ? b.local_reminders.items : [];
    const notes = (b.local_notes && Array.isArray(b.local_notes.items)) ? b.local_notes.items : [];
    const hasItems = reminders.length > 0 || notes.length > 0 || !!textShape;
    if (emptyFlag || !hasItems) {
      if (briefingStatusEl) briefingStatusEl.textContent = BRIEFING_EMPTY;
      if (briefingContentEl) briefingContentEl.innerHTML = "";
      briefingSpeakableText = null;
      refreshBriefingListenButtons();
      return;
    }
    if (briefingStatusEl) briefingStatusEl.textContent = "";
    if (briefingContentEl) {
      briefingContentEl.innerHTML = "";
      if (textShape) {
        const p = document.createElement("p");
        p.className = "briefing-text";
        p.textContent = textShape;
        briefingContentEl.appendChild(p);
      }
      if (reminders.length) {
        const h = document.createElement("h4");
        h.className = "briefing-section-title";
        h.textContent = "Reminders";
        briefingContentEl.appendChild(h);
        reminders.forEach((r) => {
          const label = (r.recurrence_label || "").trim();
          const meta = [r.due_time || "", label].filter(Boolean).join(" · ");
          briefingContentEl.appendChild(renderLibraryItem({
            title: r.title || "Untitled reminder",
            chip: r.priority_status || "",
            meta: meta,
            body: r.notes || "",
          }));
        });
      }
      if (notes.length) {
        const h = document.createElement("h4");
        h.className = "briefing-section-title";
        h.textContent = "Notes";
        briefingContentEl.appendChild(h);
        notes.forEach((n) => {
          const tasks = (n.tasks_preview || []).filter(Boolean);
          briefingContentEl.appendChild(renderLibraryItem({
            title: n.title || "Untitled note",
            meta: n.filename || "",
            body: tasks.join(" "),
          }));
        });
      }
    }
    briefingSpeakableText = buildBriefingSpeakableText({ date, textShape, reminders, notes });
    refreshBriefingListenButtons();
  }

  async function loadBriefing() {
    if (!briefingCardEl) return;
    // A refresh while the briefing is being read stops the old read —
    // its text is about to be replaced.
    if (briefingListening) stopBriefingSpeech();
    if (briefingStatusEl) briefingStatusEl.textContent = "Loading today's briefing…";
    if (briefingContentEl) briefingContentEl.innerHTML = "";
    try {
      const resp = await apiFetch("/api/notifications/briefing", { cache: "no-store" });
      if (resp.status === 401) {
        if (briefingStatusEl) briefingStatusEl.textContent = BRIEFING_SIGNIN;
        if (briefingContentEl) briefingContentEl.innerHTML = "";
        briefingSpeakableText = null;
        refreshBriefingListenButtons();
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      renderBriefing(await resp.json());
    } catch (e) {
      if (briefingStatusEl) briefingStatusEl.textContent = BRIEFING_UNAVAILABLE;
      if (briefingContentEl) briefingContentEl.innerHTML = "";
      briefingSpeakableText = null;
      refreshBriefingListenButtons();
    }
  }

  if (briefingListenBtn) briefingListenBtn.addEventListener("click", onBriefingListenClick);
  if (briefingPauseBtn) briefingPauseBtn.addEventListener("click", pauseSpeech);
  if (briefingResumeBtn) briefingResumeBtn.addEventListener("click", resumeSpeech);
  if (briefingStopBtn) briefingStopBtn.addEventListener("click", stopBriefingSpeech);
  if (briefingRefreshBtn) briefingRefreshBtn.addEventListener("click", loadBriefing);

  // --- Activity view: pending confirmations + audit trail ---
  async function loadActivity() {
    loadPendingConfirmationsActivity();
    loadRecentActions();
    loadBenchmarks();
  }

  async function loadPendingConfirmationsActivity() {
    if (!pendingConfirmationsList) return;
    pendingConfirmationsList.innerHTML = '<div class="actions-empty">Loading…</div>';
    try {
      const resp = await apiFetch("/api/confirm/pending");
      if (resp.status === 401) {
        pendingConfirmationsList.innerHTML = '<div class="actions-empty">Sign in to see confirmations.</div>';
        presenceToolWaiting = false;
        updatePresence();
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const items = await resp.json();
      // Piece 7: the same list drives the avatar's waiting state.
      presenceToolWaiting = Array.isArray(items) && items.length > 0;
      updatePresence();
      if (!Array.isArray(items) || items.length === 0) {
        pendingConfirmationsList.innerHTML = '<div class="actions-empty">Nothing waiting for approval.</div>';
        return;
      }
      pendingConfirmationsList.innerHTML = "";
      items.forEach((item) => renderActivityConfirmation(item));
    } catch (e) {
      pendingConfirmationsList.innerHTML = '<div class="actions-empty">Couldn\'t load confirmations — please try again.</div>';
    }
  }

  function renderActivityConfirmation(action) {
    const existing = document.getElementById(`act-conf-${action.confirmation_id}`);
    if (existing) return;
    const card = document.createElement("div");
    card.id = `act-conf-${action.confirmation_id}`;
    card.className = "confirmation-card";
    card.innerHTML = `
      <h4>Action Confirmation Required</h4>
      ${action.source === "extension" ? '<span class="confirmation-source">via Browser extension</span>' : ""}
      <p class="confirmation-desc">${escapeHtml(action.description || action.tool_name)}</p>
      <div class="confirmation-buttons">
        <button class="btn-confirm" data-id="${action.confirmation_id}">Approve</button>
        <button class="btn-deny" data-id="${action.confirmation_id}">Deny</button>
      </div>
    `;
    pendingConfirmationsList.appendChild(card);
    card.querySelector(".btn-confirm").addEventListener("click", () => resolveActivityConfirmation(action.confirmation_id, true, card));
    card.querySelector(".btn-deny").addEventListener("click", () => resolveActivityConfirmation(action.confirmation_id, false, card));
  }

  async function resolveActivityConfirmation(confId, approve, cardEl) {
    try {
      const resp = await apiFetch("/api/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirmation_id: confId, approve }),
      });
      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(friendlyDetail(errData.detail, "Couldn't submit that confirmation — please try again."));
      }
      const res = await resp.json();
      cardEl.innerHTML = `
        <p class="confirmation-desc"><strong>Action ${approve ? "Approved" : "Denied"}:</strong> ${escapeHtml(res.message || "Completed.")}</p>
      `;
      // Piece 7: the pending list changed — re-sync the avatar's waiting state.
      await refreshPresenceSignals();
    } catch (e) {
      alert("Failed to submit confirmation: " + e.message);
    }
  }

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

  // --- Piece 22: real agent benchmarks (GET /api/benchmarks) ---
  // Every number shown comes from the endpoint response — nothing is
  // hardcoded. If the endpoint fails, returns nothing usable, or the user
  // is signed out, an honest empty/error state is shown instead of a chart.
  // The chart is static inline SVG (no animation, no external library).
  const BENCHMARKS_UNAVAILABLE = "Benchmarks are not available right now.";

  function fmtBenchmarkMs(ms) {
    if (!Number.isFinite(ms)) return null;
    if (ms >= 1000) return (ms / 1000).toFixed(1).replace(/\.0$/, "") + " s";
    return Math.round(ms) + " ms";
  }

  function fmtBenchmarkPct(pct) {
    if (!Number.isFinite(pct)) return null;
    return (Math.round(pct * 10) / 10) + "%";
  }

  function fmtBenchmarkBudget(ms) {
    if (!Number.isFinite(ms)) return "";
    if (ms >= 1000) return (ms / 1000).toFixed(1).replace(/\.0$/, "") + "s";
    return Math.round(ms) + "ms";
  }

  // Step chart of accuracy_pct (0–100%) vs time budget (log scale, ms).
  // A step is the honest shape here: the accuracy measured at budget B is
  // what the agent achieves when allowed up to B per task. Returns an SVG
  // string, or "" when there are no usable budget points.
  function renderBenchmarkChart(points) {
    const usable = (Array.isArray(points) ? points : [])
      .filter((p) => p && Number.isFinite(p.budget_ms) && p.budget_ms > 0 && Number.isFinite(p.accuracy_pct))
      .map((p) => ({ budget_ms: p.budget_ms, accuracy_pct: Math.max(0, Math.min(100, p.accuracy_pct)) }))
      .sort((a, b) => a.budget_ms - b.budget_ms);
    if (usable.length === 0) return "";
    const W = 320, H = 190, PL = 36, PR = 10, PT = 12, PB = 30;
    const plotW = W - PL - PR, plotH = H - PT - PB;
    const minLog = Math.log10(usable[0].budget_ms);
    const maxLog = Math.log10(usable[usable.length - 1].budget_ms);
    const logSpan = Math.max(maxLog - minLog, 0.0001);
    const x = (b) => PL + ((Math.log10(b) - minLog) / logSpan) * plotW;
    const y = (a) => PT + (1 - a / 100) * plotH;
    let grid = "";
    [0, 25, 50, 75, 100].forEach((v) => {
      grid += `<line x1="${PL}" y1="${y(v)}" x2="${W - PR}" y2="${y(v)}" class="benchmark-grid-line"/>` +
        `<text x="${PL - 5}" y="${y(v) + 3}" class="benchmark-axis-label" text-anchor="end">${v}%</text>`;
    });
    let stepPath = "";
    let dots = "";
    let labels = "";
    usable.forEach((p, i) => {
      const px = x(p.budget_ms), py = y(p.accuracy_pct);
      if (i === 0) {
        stepPath += `M ${px.toFixed(1)} ${py.toFixed(1)}`;
      } else {
        // Step: hold the previous accuracy until this budget, then rise.
        const prevY = y(usable[i - 1].accuracy_pct);
        stepPath += ` L ${px.toFixed(1)} ${prevY.toFixed(1)} L ${px.toFixed(1)} ${py.toFixed(1)}`;
      }
      dots += `<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="3.5" class="benchmark-chart-dot"/>`;
      labels += `<text x="${px.toFixed(1)}" y="${H - 10}" class="benchmark-axis-label" text-anchor="middle">${escapeHtml(fmtBenchmarkBudget(p.budget_ms))}</text>`;
    });
    return `<svg class="benchmark-chart" viewBox="0 0 ${W} ${H}" role="img" ` +
      `aria-label="Accuracy versus time budget chart: accuracy rises with the time allowed per task.">` +
      grid +
      `<path d="${stepPath}" class="benchmark-chart-line" fill="none"/>` +
      dots + labels +
      `</svg>`;
  }

  function renderBenchmarks(data) {
    const summary = (data && data.summary) || {};
    const accuracy = fmtBenchmarkPct(summary.accuracy_pct);
    const succeeded = Number.isFinite(summary.succeeded) ? summary.succeeded : null;
    const total = Number.isFinite(data.total_tasks) ? data.total_tasks : null;
    // Core numbers missing entirely: do not invent a chart or stats.
    if (accuracy === null || succeeded === null || total === null) {
      benchmarksContent.innerHTML = `<div class="actions-empty">${BENCHMARKS_UNAVAILABLE}</div>`;
      return;
    }
    const mean = fmtBenchmarkMs(summary.mean_ms);
    const median = fmtBenchmarkMs(summary.median_ms);
    let generated = null;
    if (data.generated_at) {
      const d = new Date(data.generated_at);
      if (!Number.isNaN(d.getTime())) generated = d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
    }
    const chartSvg = renderBenchmarkChart(summary.by_time_budget_ms);
    let statsHtml = `<div class="benchmark-stats">` +
      `<div class="benchmark-stat"><span class="benchmark-stat-value">${escapeHtml(accuracy)}</span><span class="benchmark-stat-label">Accuracy</span></div>` +
      `<div class="benchmark-stat"><span class="benchmark-stat-value">${succeeded} / ${total}</span><span class="benchmark-stat-label">Tasks succeeded</span></div>`;
    if (mean !== null) statsHtml += `<div class="benchmark-stat"><span class="benchmark-stat-value">${escapeHtml(mean)}</span><span class="benchmark-stat-label">Mean turn time</span></div>`;
    if (median !== null) statsHtml += `<div class="benchmark-stat"><span class="benchmark-stat-value">${escapeHtml(median)}</span><span class="benchmark-stat-label">Median turn time</span></div>`;
    statsHtml += `</div>`;
    let metaHtml = "";
    if (generated !== null) metaHtml += `<p class="benchmark-meta">Benchmark run: ${escapeHtml(generated)} · ${total} task${total === 1 ? "" : "s"}</p>`;
    else metaHtml += `<p class="benchmark-meta">${total} task${total === 1 ? "" : "s"} in this run</p>`;
    const chartHtml = chartSvg
      ? `<div class="benchmark-chart-wrap">${chartSvg}<p class="benchmark-chart-caption">Accuracy vs time budget per task</p></div>`
      : `<div class="actions-empty">No time-budget curve in this run.</div>`;
    let tasksHtml = "";
    if (Array.isArray(data.tasks) && data.tasks.length > 0) {
      tasksHtml = `<h4 class="benchmark-subhead">Tasks</h4><div class="benchmark-tasks">` +
        data.tasks.map((t) => {
          const dur = fmtBenchmarkMs(t.duration_ms);
          const calls = Number.isFinite(t.tool_calls) ? t.tool_calls : null;
          return `<div class="benchmark-task">` +
            `<div class="benchmark-task-head"><span class="benchmark-task-name">${escapeHtml(t.name || t.id || "Unnamed task")}</span>` +
            `<span class="action-status ${t.success ? "success" : "failure"}">${t.success ? "Passed" : "Failed"}</span></div>` +
            `<div class="benchmark-task-meta">${escapeHtml(t.category || "")}` +
            (dur !== null ? ` · ${escapeHtml(dur)}` : "") +
            (calls !== null ? ` · ${calls} tool call${calls === 1 ? "" : "s"}` : "") + `</div>` +
            (t.detail ? `<div class="benchmark-task-detail">${escapeHtml(t.detail)}</div>` : "") +
            `</div>`;
        }).join("") + `</div>`;
    }
    let excludedHtml = "";
    if (Array.isArray(data.excluded) && data.excluded.length > 0) {
      excludedHtml = `<h4 class="benchmark-subhead">Excluded from this run</h4><ul class="benchmark-excluded">` +
        data.excluded.map((e) => `<li><span class="benchmark-excluded-id">${escapeHtml(e.id || "")}</span> — ${escapeHtml(e.reason || "No reason given")}</li>`).join("") +
        `</ul>`;
    }
    const notesHtml = (typeof data.notes === "string" && data.notes.trim())
      ? `<p class="benchmark-notes">${escapeHtml(data.notes)}</p>` : "";
    benchmarksContent.innerHTML =
      `<div class="benchmark-card">${statsHtml}${metaHtml}${chartHtml}${tasksHtml}${excludedHtml}${notesHtml}</div>`;
  }

  async function loadBenchmarks() {
    if (!benchmarksContent) return;
    if (!meState.authenticated) {
      benchmarksContent.innerHTML = '<div class="actions-empty">Sign in to see benchmarks.</div>';
      return;
    }
    benchmarksContent.innerHTML = '<div class="actions-empty">Loading benchmarks…</div>';
    try {
      const resp = await apiFetch("/api/benchmarks", { cache: "no-store" });
      if (resp.status === 401) {
        benchmarksContent.innerHTML = '<div class="actions-empty">Sign in to see benchmarks.</div>';
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      if (!data || typeof data !== "object" || !data.summary || typeof data.summary !== "object") {
        benchmarksContent.innerHTML = `<div class="actions-empty">${BENCHMARKS_UNAVAILABLE}</div>`;
        return;
      }
      renderBenchmarks(data);
    } catch (e) {
      benchmarksContent.innerHTML = '<div class="actions-empty">Benchmarks are not available right now — please try again.</div>';
    }
  }

  if (refreshActionsBtn) refreshActionsBtn.addEventListener("click", loadActivity);

  // --- Piece 23: System Status view ---
  // One honest row per part of Jarvis, from real endpoints, fetched when
  // the view is shown (and on Refresh). Every endpoint is fetched
  // independently: a failed endpoint makes only its own row
  // "Unknown — could not check" and never blocks the other rows.
  // States are derived from the real data, never hardcoded:
  //   Working — the source says this part is set up and usable.
  //   Needs attention — set up but something is wrong or incomplete.
  //   Off — deliberately off (a real off state, not a failure).
  //   Not set up — nothing configured yet.
  //   Unknown — the check itself failed, or the user is signed out.
  // Field-name notes: /api/auth/key/status serves `hint` / `created_at`
  // (KeyStatusResponse); `key_hint` / `key_created_at` are accepted too
  // so the row keeps working if the contract renames them. /api/health
  // may carry `gemini_fallback_configured` (added by a parallel backend
  // change) — it is OPTIONAL: when absent the fallback is Unknown, never
  // a fake state. Devices reuse the Piece 7 staleness rule:
  // PRESENCE_OFFLINE_AFTER_MS (5 minutes) — no new threshold invented.
  const statusSummaryEl = document.getElementById("status-summary");
  const statusListEl = document.getElementById("status-list");
  const statusRefreshBtn = document.getElementById("status-refresh-btn");
  const STATUS_UNKNOWN_DETAIL = "Unknown — could not check";
  const STATUS_SIGNIN_DETAIL = "Sign in to check";
  const STATUS_BADGE_CLASS = {
    "Working": "badge-green",
    "Needs attention": "badge-amber",
    "Off": "badge-grey",
    "Not set up": "badge-blue",
    "Unknown": "badge-grey",
  };
  const STATUS_ACTION_KEY = { label: "Open Settings → Your Gemini key", view: "settings", section: "settings-key-section" };
  const STATUS_ACTION_CONNECTORS = { label: "Open Connectors", view: "connectors" };
  const STATUS_ACTION_NOTIFICATIONS = { label: "Open Settings → Notifications", view: "settings", section: "settings-notifications-section" };
  const STATUS_ACTION_DEVICES = { label: "Open Devices", view: "devices" };
  const STATUS_ACTION_EXTENSION = { label: "Open Settings → Browser extension", view: "settings", section: "settings-extension-section" };
  const STATUS_ACTION_BENCHMARKS = { label: "See benchmarks in Activity", view: "activity" };

  // Fetch one status endpoint independently. Returns { data } on success,
  // { failed: true, status } on any non-OK / network failure, and
  // { signedOut: true } on 401 — the caller decides the row's state.
  async function fetchStatusJson(endpoint) {
    try {
      const resp = await apiFetch(endpoint, { cache: "no-store" });
      if (resp.status === 401) return { signedOut: true };
      if (!resp.ok) return { failed: true, status: resp.status };
      return { data: await resp.json() };
    } catch (_) {
      return { failed: true, status: 0 };
    }
  }

  function statusUnknownRow(id, title, action) {
    return { id, title, state: "Unknown", detail: STATUS_UNKNOWN_DETAIL, action: action || null };
  }

  function statusSignedOutRow(id, title, action) {
    return { id, title, state: "Unknown", detail: STATUS_SIGNIN_DETAIL, action: action || null };
  }

  // (a) Chat / Gemini key. A green Working means the key is configured —
  // NOT that a real reply was received; the note under the row says so.
  function statusChatRow(keyRes, healthRes) {
    const fallback = healthRes.data && typeof healthRes.data.gemini_fallback_configured === "boolean"
      ? healthRes.data.gemini_fallback_configured : null;
    const fallbackText = fallback === true ? "Fallback key: configured."
      : fallback === false ? "Fallback key: not configured." : "Fallback key: unknown.";
    if (keyRes.signedOut) return statusSignedOutRow("chat", "Chat (Gemini)", STATUS_ACTION_KEY);
    if (keyRes.failed || !keyRes.data || typeof keyRes.data !== "object") {
      return statusUnknownRow("chat", "Chat (Gemini)", STATUS_ACTION_KEY);
    }
    const hint = keyRes.data.hint || keyRes.data.key_hint || null;
    const hintText = hint ? " (" + hint + ")" : "";
    if (!keyRes.data.has_key) {
      return { id: "chat", title: "Chat (Gemini)", state: "Not set up",
        detail: "No Gemini key saved yet — add your free key to chat. " + fallbackText,
        action: STATUS_ACTION_KEY };
    }
    if (keyRes.data.valid === false) {
      return { id: "chat", title: "Chat (Gemini)", state: "Needs attention",
        detail: "Key saved" + hintText + " but Google reported it invalid — check the key. " + fallbackText,
        action: STATUS_ACTION_KEY };
    }
    return { id: "chat", title: "Chat (Gemini)", state: "Working",
      detail: "Key saved" + hintText + ". " + fallbackText,
      note: "Key configured — send a message to confirm a live reply" };
  }

  // (b) Web search, from the public /api/health payload.
  function statusSearchRow(healthRes) {
    if (healthRes.failed || !healthRes.data || typeof healthRes.data !== "object") {
      return statusUnknownRow("search", "Web search");
    }
    if (healthRes.data.search_configured) {
      const provider = typeof healthRes.data.search_provider === "string" && healthRes.data.search_provider
        ? " (provider: " + healthRes.data.search_provider + ")" : "";
      return { id: "search", title: "Web search", state: "Working",
        detail: "Web search is configured" + provider + "." };
    }
    return { id: "search", title: "Web search", state: "Off",
      detail: "Web search is not configured — Jarvis can't search the web yet." };
  }

  // (c) Google connectors, from GET /api/connectors/catalog. Only the 9
  // provider:"google" entries count; "connected" means the stored scopes
  // cover that connector, "available" with missing_scopes means it needs
  // a re-connect, and account_email tells whether Google is connected
  // at all.
  function statusConnectorsRow(catalogRes) {
    if (catalogRes.signedOut) return statusSignedOutRow("connectors", "Google connectors", STATUS_ACTION_CONNECTORS);
    if (catalogRes.failed || !catalogRes.data || !Array.isArray(catalogRes.data.connectors)) {
      return statusUnknownRow("connectors", "Google connectors", STATUS_ACTION_CONNECTORS);
    }
    const google = catalogRes.data.connectors.filter((c) => c && c.provider === "google");
    if (google.length === 0) {
      return { id: "connectors", title: "Google connectors", state: "Unknown",
        detail: "The catalogue returned no Google connectors.", action: STATUS_ACTION_CONNECTORS };
    }
    const connected = google.filter((c) => c.status === "connected");
    const needReconnect = google.filter((c) => c.status === "available"
      && Array.isArray(c.missing_scopes) && c.missing_scopes.length > 0);
    const accountConnected = google.some((c) => !!c.account_email);
    if (connected.length === google.length) {
      return { id: "connectors", title: "Google connectors", state: "Working",
        detail: "All " + google.length + " Google connectors connected." };
    }
    if (connected.length > 0) {
      let detail = connected.length + " of " + google.length + " Google connectors connected.";
      if (needReconnect.length > 0) {
        detail += " " + needReconnect.length + " need" + (needReconnect.length === 1 ? "s" : "")
          + " a re-connect for missing scopes.";
      }
      return { id: "connectors", title: "Google connectors", state: "Needs attention",
        detail, action: STATUS_ACTION_CONNECTORS };
    }
    if (accountConnected) {
      return { id: "connectors", title: "Google connectors", state: "Needs attention",
        detail: "Google account connected, but no connector has its scopes yet — re-connect to enable them.",
        action: STATUS_ACTION_CONNECTORS };
    }
    return { id: "connectors", title: "Google connectors", state: "Not set up",
      detail: "No Google apps connected yet — connect Gmail and Calendar to let Jarvis read them.",
      action: STATUS_ACTION_CONNECTORS };
  }

  // (d) Push notifications, from GET /api/notifications/status.
  function statusNotificationsRow(notifRes) {
    if (notifRes.signedOut) return statusSignedOutRow("notifications", "Push notifications", STATUS_ACTION_NOTIFICATIONS);
    if (notifRes.failed || !notifRes.data || typeof notifRes.data !== "object") {
      return statusUnknownRow("notifications", "Push notifications", STATUS_ACTION_NOTIFICATIONS);
    }
    if (!notifRes.data.vapid_configured) {
      return { id: "notifications", title: "Push notifications", state: "Not set up",
        detail: "Push notifications are not set up on the server yet." };
    }
    if (notifRes.data.enabled) {
      const subs = Number.isFinite(notifRes.data.subscriptions_count) ? notifRes.data.subscriptions_count : 0;
      return { id: "notifications", title: "Push notifications", state: "Working",
        detail: "Notifications on — " + subs + (subs === 1 ? " device" : " devices") + " subscribed." };
    }
    return { id: "notifications", title: "Push notifications", state: "Off",
      detail: "Notifications are set up, but no device is subscribed yet — enable them in Settings.",
      action: STATUS_ACTION_NOTIFICATIONS };
  }

  // (e) Daily briefing, from the same /api/notifications/status payload.
  function statusBriefingRow(notifRes) {
    if (notifRes.signedOut) return statusSignedOutRow("briefing", "Daily briefing", STATUS_ACTION_NOTIFICATIONS);
    if (notifRes.failed || !notifRes.data || typeof notifRes.data !== "object") {
      return statusUnknownRow("briefing", "Daily briefing", STATUS_ACTION_NOTIFICATIONS);
    }
    const lastSent = notifRes.data.briefing_last_sent_date || null;
    const lastSentText = lastSent ? "Last sent " + lastSent + "." : "Not sent yet.";
    if (notifRes.data.briefing_notifications_enabled) {
      return { id: "briefing", title: "Daily briefing", state: "Working",
        detail: "Briefing notifications on — every morning at 7:00 AM (India time), at most once a day. " + lastSentText };
    }
    let detail = "Briefing notifications are off — turn them on in Settings → Notifications. " + lastSentText;
    if (!notifRes.data.enabled) detail += " Push notifications are off too.";
    return { id: "briefing", title: "Daily briefing", state: "Off",
      detail, action: STATUS_ACTION_NOTIFICATIONS };
  }

  // (f) Devices, from GET /api/devices. Online means approved and seen
  // within the last 5 minutes (PRESENCE_OFFLINE_AFTER_MS, Piece 7).
  function statusDevicesRow(devicesRes) {
    if (devicesRes.signedOut) return statusSignedOutRow("devices", "Devices", STATUS_ACTION_DEVICES);
    if (devicesRes.failed || !Array.isArray(devicesRes.data)) {
      return statusUnknownRow("devices", "Devices", STATUS_ACTION_DEVICES);
    }
    const list = devicesRes.data;
    if (list.length === 0) {
      return { id: "devices", title: "Devices", state: "Not set up",
        detail: "No devices paired yet — link a device to run commands on it.",
        action: STATUS_ACTION_DEVICES };
    }
    const now = Date.now();
    const isOnline = (d) => {
      if (!d || d.status !== "approved" || !d.last_seen_at) return false;
      const seen = new Date(d.last_seen_at).getTime();
      return !Number.isNaN(seen) && (now - seen) <= PRESENCE_OFFLINE_AFTER_MS;
    };
    const online = list.filter(isOnline).length;
    const pending = list.filter((d) => d && d.status !== "approved").length;
    const offline = list.length - online - pending;
    let detail = list.length + (list.length === 1 ? " device" : " devices")
      + " paired · " + online + " online";
    if (offline > 0) detail += " · " + offline + " offline";
    if (pending > 0) detail += " · " + pending + " waiting for approval";
    if (online > 0) {
      return { id: "devices", title: "Devices", state: "Working", detail };
    }
    return { id: "devices", title: "Devices", state: "Needs attention",
      detail: detail + " — none seen in the last 5 minutes, check the device is awake.",
      action: STATUS_ACTION_DEVICES };
  }

  // (g) Browser extension, from GET /api/extension/tokens. Metadata only
  // (count) — never a token value.
  function statusExtensionRow(extRes) {
    if (extRes.signedOut) return statusSignedOutRow("extension", "Browser extension", STATUS_ACTION_EXTENSION);
    if (extRes.failed || !extRes.data || !Array.isArray(extRes.data.tokens)) {
      return statusUnknownRow("extension", "Browser extension", STATUS_ACTION_EXTENSION);
    }
    const count = extRes.data.tokens.length;
    if (count > 0) {
      return { id: "extension", title: "Browser extension", state: "Working",
        detail: count + (count === 1 ? " extension token" : " extension tokens") + " issued." };
    }
    return { id: "extension", title: "Browser extension", state: "Not set up",
      detail: "No extension token issued yet — generate one to connect the Chrome extension.",
      action: STATUS_ACTION_EXTENSION };
  }

  // (h) Benchmarks, from GET /api/benchmarks (Piece 22 summary). A 404
  // means no run has been recorded yet — "Not set up", not a failure.
  function statusBenchmarksRow(benchRes) {
    if (benchRes.signedOut) return statusSignedOutRow("benchmarks", "Benchmarks", STATUS_ACTION_BENCHMARKS);
    if (benchRes.failed) {
      if (benchRes.status === 404) {
        return { id: "benchmarks", title: "Benchmarks", state: "Not set up",
          detail: "No benchmark run has been recorded yet.", action: STATUS_ACTION_BENCHMARKS };
      }
      return statusUnknownRow("benchmarks", "Benchmarks", STATUS_ACTION_BENCHMARKS);
    }
    const summary = (benchRes.data && benchRes.data.summary) || {};
    const accuracy = fmtBenchmarkPct(summary.accuracy_pct);
    const succeeded = Number.isFinite(summary.succeeded) ? summary.succeeded : null;
    const total = Number.isFinite(benchRes.data.total_tasks) ? benchRes.data.total_tasks : null;
    if (accuracy === null || succeeded === null || total === null) {
      return { id: "benchmarks", title: "Benchmarks", state: "Unknown",
        detail: "The benchmark endpoint returned no usable summary.", action: STATUS_ACTION_BENCHMARKS };
    }
    let runText = "";
    if (benchRes.data.generated_at) {
      const d = new Date(benchRes.data.generated_at);
      if (!Number.isNaN(d.getTime())) {
        runText = " · run " + d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
      }
    }
    if (succeeded === total) {
      return { id: "benchmarks", title: "Benchmarks", state: "Working",
        detail: succeeded + "/" + total + " tasks passed · " + accuracy + " accuracy" + runText + "." };
    }
    return { id: "benchmarks", title: "Benchmarks", state: "Needs attention",
      detail: succeeded + "/" + total + " tasks passed · " + accuracy + " accuracy" + runText
        + " — some tasks failed in the last run.",
      action: STATUS_ACTION_BENCHMARKS };
  }

  function renderStatusRows(rows) {
    if (!statusListEl) return;
    statusListEl.innerHTML = "";
    rows.forEach((row) => {
      const card = document.createElement("div");
      card.className = "status-row";
      let html = '<div class="status-row-head"><span class="status-row-title">'
        + escapeHtml(row.title) + '</span>'
        + '<span class="badge ' + (STATUS_BADGE_CLASS[row.state] || "badge-grey") + '">'
        + escapeHtml(row.state) + "</span></div>"
        + '<p class="status-row-detail">' + escapeHtml(row.detail) + "</p>";
      if (row.note) {
        html += '<p class="status-row-note">' + escapeHtml(row.note) + "</p>";
      }
      if (row.action) {
        html += '<button type="button" class="btn-ghost status-row-action">'
          + escapeHtml(row.action.label) + "</button>";
      }
      card.innerHTML = html;
      const btn = card.querySelector(".status-row-action");
      if (btn && row.action) {
        btn.addEventListener("click", () => goToStatusAction(row.action));
      }
      statusListEl.appendChild(card);
    });
  }

  // Jump to the view (and Settings section) where a status can be fixed.
  function goToStatusAction(action) {
    showView(action.view);
    if (action.section) {
      setTimeout(() => {
        const el = document.getElementById(action.section);
        if (el && el.scrollIntoView) el.scrollIntoView({ behavior: "auto", block: "start" });
      }, 50);
    }
  }

  async function loadStatus() {
    if (!statusListEl) return;
    if (!meState.authenticated) {
      if (statusSummaryEl) statusSummaryEl.textContent = "Sign in to see system status.";
      statusListEl.innerHTML = '<div class="empty-state">Sign in to see system status — nothing is checked while you\'re signed out.</div>';
      return;
    }
    if (statusSummaryEl) statusSummaryEl.textContent = "Checking…";
    statusListEl.innerHTML = "";
    // Each endpoint is fetched independently (Promise.all over
    // per-endpoint try/catch in fetchStatusJson) — one failure never
    // blocks the other rows.
    const [healthRes, keyRes, catalogRes, notifRes, devicesRes, extRes, benchRes] = await Promise.all([
      fetchStatusJson("/api/health"),
      fetchStatusJson("/api/auth/key/status"),
      fetchStatusJson("/api/connectors/catalog"),
      fetchStatusJson("/api/notifications/status"),
      fetchStatusJson("/api/devices"),
      fetchStatusJson("/api/extension/tokens"),
      fetchStatusJson("/api/benchmarks"),
    ]);
    const rows = [
      statusChatRow(keyRes, healthRes),
      statusSearchRow(healthRes),
      statusConnectorsRow(catalogRes),
      statusNotificationsRow(notifRes),
      statusBriefingRow(notifRes),
      statusDevicesRow(devicesRes),
      statusExtensionRow(extRes),
      statusBenchmarksRow(benchRes),
    ];
    renderStatusRows(rows);
    const signedOut = [keyRes, catalogRes, notifRes, devicesRes, extRes, benchRes]
      .some((r) => r.signedOut);
    if (signedOut) {
      if (statusSummaryEl) statusSummaryEl.textContent = "Your session expired — sign in again to check the parts that need your account.";
      return;
    }
    if (statusSummaryEl) {
      const counts = {};
      rows.forEach((r) => { counts[r.state] = (counts[r.state] || 0) + 1; });
      const parts = ["Working", "Needs attention", "Off", "Not set up", "Unknown"]
        .filter((s) => counts[s])
        .map((s) => counts[s] + " " + s.toLowerCase());
      statusSummaryEl.textContent = "Checked just now — " + parts.join(" · ") + ".";
    }
  }

  if (statusRefreshBtn) statusRefreshBtn.addEventListener("click", loadStatus);

  // --- Piece 24: Capabilities view ---
  // Every tool Jarvis can actually use, from GET /api/tools, fetched
  // when the view is shown (and on Refresh). The endpoint is the only
  // source of the list: tool names, descriptions, categories and
  // `requires` values all come from the server — nothing is hardcoded
  // here except the example prompts below (UI copy, keyed by tool
  // name). A tool with no entry in CAPABILITY_EXAMPLES shows its
  // description with no example rather than an invented one. Tools
  // marked "Coming soon" in the Connectors catalogue are never added
  // in the frontend — the endpoint simply does not return them.
  // Response shape: an array of {name, description, category,
  // requires} entries, or {tools: [...]} — both are accepted.
  // `requires` is "none" for tools that need nothing; anything else
  // gets an honest "Needs: …" chip (known values mapped to plain
  // words, unknown values shown as-is, never hidden).
  const capabilitiesSummaryEl = document.getElementById("capabilities-summary");
  const capabilitiesListEl = document.getElementById("capabilities-list");
  const capabilitiesRefreshBtn = document.getElementById("capabilities-refresh-btn");
  const capabilitiesSearchInput = document.getElementById("capabilities-search-input");
  const CAPABILITIES_SIGNIN = "Sign in to see what Jarvis can do.";
  const CAPABILITIES_UNAVAILABLE = "Capabilities are not available right now.";
  const CAPABILITY_REQUIRES_LABEL = {
    "google": "Needs: Google connection",
    "device": "Needs: paired device",
    "extension": "Needs: browser extension",
    "laptop": "Needs: laptop (local only)",
  };
  // One example prompt per tool, written from the tool's real
  // description in backend/app/tools/registry.py — something the tool
  // can actually do. Keys are the registry tool names; the list itself
  // is never built from this lookup.
  const CAPABILITY_EXAMPLES = {
    "list_files": "What files are in my workspace?",
    "read_text_file": "Read my notes/todo.md file.",
    "create_note": "Save a note titled Shopping list with milk, eggs and bread.",
    "search_notes": "Search my notes for dentist.",
    "open_application": "Open Notepad on my laptop.",
    "get_battery_status": "What is my laptop's battery level?",
    "get_storage_status": "How much free space is on my C: drive?",
    "get_memory_status": "How much RAM is my laptop using?",
    "capture_screenshot": "Take a screenshot of my laptop screen.",
    "analyze_screenshot": "What is shown in my latest screenshot?",
    "create_reminder": "Remind me to call Kunal at 6 pm",
    "list_reminders": "List my upcoming reminders.",
    "complete_reminder": "Mark my dentist reminder as done.",
    "delete_reminder": "Delete my old gym reminder.",
    "remember_item": "Remember that my favourite language is Hindi.",
    "forget_item": "Forget what you remember about my favourite language.",
    "list_memories": "What do you remember about me?",
    "web_search": "Search the web for the latest AI news.",
    "get_daily_briefing": "Give me my daily briefing.",
    "list_gmail_messages": "Show my recent unread emails.",
    "summarize_gmail_messages": "Summarise my 3 most recent emails.",
    "list_calendar_events": "What is on my calendar this week?",
    "summarize_calendar_events": "Summarise my schedule for this week.",
    "list_drive_files": "Show my recently changed Drive files.",
    "read_google_doc": "Read my Google Doc about the project plan.",
    "read_google_sheet": "Read the first rows of my budget spreadsheet.",
    "read_google_slides": "Read my presentation slides.",
    "list_google_contacts": "Who is in my Google contacts?",
    "list_google_tasks": "List my Google Tasks.",
    "list_google_forms": "List my Google Forms.",
    "get_device_live_status": "What is the live status of my laptop?",
    "send_device_command": "Ping my laptop.",
    "browser_navigate": "Open wikipedia.org in my browser.",
    "browser_read_page": "Read the Wikipedia page about black holes.",
    "browser_fill_field": "Type black holes into the Wikipedia search box.",
  };
  // The last tools fetched from the server; the search box filters
  // this in memory, it never re-fetches.
  let capabilitiesTools = [];

  function capabilityRequiresLabel(requires) {
    if (!requires || requires === "none") return null;
    if (CAPABILITY_REQUIRES_LABEL[requires]) return CAPABILITY_REQUIRES_LABEL[requires];
    return "Needs: " + requires;
  }

  function capabilityMatches(tool, query) {
    if (!query) return true;
    const haystack = ((tool.name || "") + " " + (tool.description || "") + " " + (tool.category || "")).toLowerCase();
    return query.toLowerCase().split(/\s+/).every((word) => word && haystack.includes(word));
  }

  function renderCapabilities(tools) {
    if (!capabilitiesListEl) return;
    capabilitiesListEl.innerHTML = "";
    // Group by category, keeping the server's order: categories in
    // first-seen order, tools in the order the server returned them.
    const groups = [];
    const byCategory = {};
    tools.forEach((tool) => {
      const category = (tool.category && String(tool.category).trim()) || "Other";
      if (!byCategory[category]) {
        byCategory[category] = [];
        groups.push(category);
      }
      byCategory[category].push(tool);
    });
    groups.forEach((category) => {
      const groupEl = document.createElement("div");
      groupEl.className = "capabilities-group";
      const heading = document.createElement("h3");
      heading.className = "capabilities-group-title";
      heading.textContent = category;
      groupEl.appendChild(heading);
      byCategory[category].forEach((tool) => {
        const card = document.createElement("div");
        card.className = "capability-card";
        const name = tool.name || "Unnamed tool";
        let html = '<div class="capability-card-head"><span class="capability-name">'
          + escapeHtml(name) + "</span>";
        const requiresLabel = capabilityRequiresLabel(tool.requires);
        if (requiresLabel) {
          html += '<span class="badge badge-grey capability-requires">'
            + escapeHtml(requiresLabel) + "</span>";
        }
        html += "</div>";
        if (tool.description) {
          html += '<p class="capability-desc">' + escapeHtml(tool.description) + "</p>";
        }
        const example = CAPABILITY_EXAMPLES[name];
        if (example) {
          html += '<button type="button" class="capability-example">Try it: &ldquo;'
            + escapeHtml(example) + "&rdquo;</button>";
        }
        card.innerHTML = html;
        const exampleBtn = card.querySelector(".capability-example");
        if (exampleBtn) {
          // Tapping an example fills it into the chat input (#command-input)
          // and switches to Chat — it does not send; the user taps Send.
          exampleBtn.addEventListener("click", () => {
            showView("chat");
            if (commandInput) {
              commandInput.value = example;
              commandInput.style.height = "auto";
              commandInput.focus();
            }
          });
        }
        groupEl.appendChild(card);
      });
      capabilitiesListEl.appendChild(groupEl);
    });
  }

  function applyCapabilitiesFilter() {
    const query = (capabilitiesSearchInput ? capabilitiesSearchInput.value : "").trim();
    const filtered = capabilitiesTools.filter((t) => capabilityMatches(t, query));
    renderCapabilities(filtered);
    if (capabilitiesSummaryEl) {
      if (filtered.length === 0 && capabilitiesTools.length > 0) {
        capabilitiesSummaryEl.textContent = 'No tools match "' + query + '".';
      } else if (query) {
        capabilitiesSummaryEl.textContent = filtered.length + (filtered.length === 1 ? " tool" : " tools") + " match.";
      } else {
        capabilitiesSummaryEl.textContent = capabilitiesTools.length + (capabilitiesTools.length === 1 ? " tool" : " tools") + " — grouped by what they do.";
      }
    }
  }

  async function loadCapabilities() {
    if (!capabilitiesListEl) return;
    if (!meState.authenticated) {
      capabilitiesTools = [];
      if (capabilitiesSummaryEl) capabilitiesSummaryEl.textContent = CAPABILITIES_SIGNIN;
      capabilitiesListEl.innerHTML = '<div class="empty-state">' + escapeHtml(CAPABILITIES_SIGNIN) + " Nothing is listed while you're signed out.</div>";
      return;
    }
    if (capabilitiesSummaryEl) capabilitiesSummaryEl.textContent = "Loading capabilities…";
    capabilitiesListEl.innerHTML = "";
    try {
      const resp = await apiFetch("/api/tools", { cache: "no-store" });
      if (resp.status === 401) {
        capabilitiesTools = [];
        if (capabilitiesSummaryEl) capabilitiesSummaryEl.textContent = CAPABILITIES_SIGNIN;
        capabilitiesListEl.innerHTML = '<div class="empty-state">' + escapeHtml(CAPABILITIES_SIGNIN) + "</div>";
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      const tools = Array.isArray(data) ? data : (data && Array.isArray(data.tools) ? data.tools : null);
      if (!tools) throw new Error("Unexpected /api/tools response");
      capabilitiesTools = tools;
      applyCapabilitiesFilter();
    } catch (_) {
      capabilitiesTools = [];
      if (capabilitiesSummaryEl) capabilitiesSummaryEl.textContent = CAPABILITIES_UNAVAILABLE;
      capabilitiesListEl.innerHTML = '<div class="empty-state">' + escapeHtml(CAPABILITIES_UNAVAILABLE) + " Please try again.</div>";
    }
  }

  if (capabilitiesRefreshBtn) capabilitiesRefreshBtn.addEventListener("click", loadCapabilities);
  if (capabilitiesSearchInput) capabilitiesSearchInput.addEventListener("input", applyCapabilitiesFilter);

  // --- Devices view: paired machines + command relay (Universal Phase 1) ---
  // Backend endpoints in backend/app/api/routes.py: POST /api/devices/
  // pairing-code, GET /api/devices, POST /api/devices/{id}/approve,
  // DELETE /api/devices/{id}, POST /api/commands, GET /api/commands,
  // GET /api/commands/{id}, POST /api/commands/{id}/confirm,
  // POST /api/commands/{id}/cancel. All calls go through apiFetch.
  // A device is paired with a one-time 6-digit code, starts pending, and
  // only receives commands after the user approves it here. Commands are
  // allowlisted server-side; gated types wait for one explicit approval
  // each (pending_confirmation) and are never delivered unapproved.
  const devicesStatusEl = document.getElementById("devices-status");
  const devicesListEl = document.getElementById("devices-list");
  const pairDeviceBtn = document.getElementById("pair-device-btn");
  const pairingCodeDisplay = document.getElementById("pairing-code-display");
  const pairingCodeValue = document.getElementById("pairing-code-value");
  const pairingCodeExpiry = document.getElementById("pairing-code-expiry");
  const pairingCodeStatus = document.getElementById("pairing-code-status");
  const linkedDeviceBanner = document.getElementById("linked-device-banner");
  const linkedDeviceText = document.getElementById("linked-device-text");
  const unlinkDeviceBtn = document.getElementById("unlink-device-btn");
  const linkCodeInput = document.getElementById("link-code-input");
  const linkDeviceNameInput = document.getElementById("link-device-name-input");
  const linkDeviceBtn = document.getElementById("link-device-btn");
  const linkDeviceStatus = document.getElementById("link-device-status");
  const commandDeviceSelect = document.getElementById("command-device-select");
  const commandTypeSelect = document.getElementById("command-type-select");
  const commandArgsEl = document.getElementById("command-args");
  const commandGatedNote = document.getElementById("command-gated-note");
  const commandPhoneNote = document.getElementById("command-phone-note");
  const sendCommandBtn = document.getElementById("send-command-btn");
  const commandStatusEl = document.getElementById("command-status");
  const devicePendingList = document.getElementById("device-pending-confirmations-list");
  const deviceCommandsList = document.getElementById("device-commands-list");
  const deviceCommandsRefreshBtn = document.getElementById("device-commands-refresh-btn");
  const deviceCommandDetail = document.getElementById("device-command-detail");
  const deviceCommandDetailOutput = document.getElementById("device-command-detail-output");
  const settingsDevicesSummary = document.getElementById("settings-devices-summary");
  const settingsDevicesOpenBtn = document.getElementById("settings-devices-open-btn");

  // The Phase 1 command allowlist, mirrored from
  // backend/app/core/devices.py (DEVICE_COMMAND_ALLOWLIST). The server
  // validates every command — this list is only the UI's menu.
  const DEVICE_COMMAND_TYPES = [
    { type: "ping", label: "Ping — check the device is reachable", gated: false, args: [] },
    { type: "get_battery_status", label: "Battery status", gated: false, args: [] },
    { type: "get_storage_status", label: "Storage status", gated: false, args: [{ key: "drive", label: "Drive", placeholder: "C:", optional: true }] },
    { type: "get_memory_status", label: "Memory status", gated: false, args: [] },
    { type: "list_files", label: "List files in the bridge workspace", gated: false, args: [{ key: "subfolder", label: "Subfolder (optional)", placeholder: "", optional: true }] },
    { type: "read_text_file", label: "Read a text file", gated: false, args: [{ key: "filename", label: "Filename", placeholder: "notes/todo.md", required: true }] },
    { type: "create_note", label: "Create a note on the device", gated: true, args: [{ key: "title", label: "Note title", placeholder: "Shopping list", required: true }, { key: "content", label: "Note text", placeholder: "", textarea: true }] },
    { type: "open_application", label: "Open an application", gated: true, args: [{ key: "app_name", label: "Application", select: ["notepad", "calculator", "paint", "explorer", "cmd", "chrome", "edge", "firefox", "code", "word", "excel", "powerpoint", "slack", "spotify", "zoom", "vlc"], required: true }] },
    { type: "capture_screenshot", label: "Capture a screenshot", gated: true, args: [] },
    // Piece 12 (device controls): volume / brightness / Wi-Fi status.
    // set/mute/unmute are NOT gated — user-initiated, instantly
    // reversible changes on the user's own approved device. None of
    // these go in PHONE_COMMAND_TYPES: a linked Companion cannot
    // change system state.
    { type: "get_volume", label: "Volume status", gated: false, args: [] },
    { type: "set_volume", label: "Set volume", gated: false, args: [{ key: "level", label: "Level (0–100)", number: true, required: true }] },
    { type: "mute_volume", label: "Mute volume", gated: false, args: [] },
    { type: "unmute_volume", label: "Unmute volume", gated: false, args: [] },
    { type: "get_brightness", label: "Brightness status", gated: false, args: [] },
    { type: "set_brightness", label: "Set brightness", gated: false, args: [{ key: "level", label: "Level (0–100)", number: true, required: true }] },
    { type: "get_wifi_status", label: "Wi-Fi status", gated: false, args: [] },
  ];

  const DEVICE_COMMAND_LABELS = {};
  DEVICE_COMMAND_TYPES.forEach((c) => { DEVICE_COMMAND_LABELS[c.type] = c.label; });

  // Piece 10 (Universal Phase 2): what a laptop may ask a linked
  // Companion phone to do — the phone allowlist, mirrored from
  // backend/app/core/devices.py (PHONE_COMMAND_ALLOWLIST). The server
  // validates every command; this list is only the UI's menu. A phone
  // cannot launch apps or change system state, so those types are
  // simply not offered for a companion target.
  const PHONE_COMMAND_TYPES = [
    { type: "ping", label: "Ping — check the phone is reachable", gated: false, args: [] },
    { type: "create_reminder", label: "Set a reminder on this phone", gated: true, args: [{ key: "title", label: "Reminder title", placeholder: "Call the dentist", required: true }, { key: "due_time", label: "When it's due", placeholder: "tomorrow at 9am", required: true }, { key: "notes", label: "Notes", placeholder: "", textarea: true }] },
    { type: "show_notification", label: "Show a notification on this phone", gated: false, args: [{ key: "title", label: "Notification title", placeholder: "Dinner is ready", required: true }, { key: "body", label: "Notification text", placeholder: "", textarea: true }] },
    { type: "open_view", label: "Open a view on this phone", gated: false, args: [{ key: "view", label: "View", select: VIEWS.map((v) => ({ value: v, label: v.charAt(0).toUpperCase() + v.slice(1) })), required: true }] },
  ];
  PHONE_COMMAND_TYPES.forEach((c) => { DEVICE_COMMAND_LABELS[c.type] = c.label; });

  // The approved devices behind the target select, kept in sync by
  // renderCommandDeviceSelect — the select itself only stores ids, and
  // the composer needs each target's app_version to pick its menu.
  let approvedCommandDevices = [];

  function selectedTargetDevice() {
    if (!commandDeviceSelect) return null;
    return approvedCommandDevices.find((d) => d.device_id === commandDeviceSelect.value) || null;
  }

  function isCompanionTarget() {
    const target = selectedTargetDevice();
    return !!target && target.app_version === COMPANION_APP_VERSION;
  }

  // The command menu for the current target: the phone allowlist for a
  // linked Companion, the bridge list for everything else.
  function activeCommandTypes() {
    return isCompanionTarget() ? PHONE_COMMAND_TYPES : DEVICE_COMMAND_TYPES;
  }

  function activeCommandSpec() {
    const types = activeCommandTypes();
    return types.find((c) => c.type === commandTypeSelect.value) || types[0];
  }

  let pairingCountdownTimer = null;

  function setDevicesStatus(msg) {
    if (devicesStatusEl) devicesStatusEl.textContent = msg || "";
  }

  function deviceStatusBadge(status) {
    if (status === "approved") return '<span class="badge badge-green">Approved</span>';
    if (status === "pending") return '<span class="badge badge-amber">Waiting for approval</span>';
    return '<span class="badge badge-grey">' + escapeHtml(status || "Unknown") + "</span>";
  }

  function formatLastSeen(iso) {
    if (!iso) return "Never seen";
    try {
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return "Never seen";
      return "Last seen " + d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    } catch (_) { return "Never seen"; }
  }

  async function loadDevices() {
    if (!devicesListEl) return;
    if (!meState.authenticated) {
      setDevicesStatus("Sign in with Google first — tap Settings, then Sign in with Google.");
      devicesListEl.innerHTML = '<div class="empty-state">Sign in to see your paired devices.</div>';
      if (devicePendingList) devicePendingList.innerHTML = '<div class="actions-empty">Sign in to see confirmations.</div>';
      if (deviceCommandsList) deviceCommandsList.innerHTML = '<div class="actions-empty">Sign in to see commands.</div>';
      return;
    }
    setDevicesStatus("Loading your devices…");
    await Promise.all([
      loadDevicesList(),
      loadDevicePendingConfirmations(),
      loadDeviceCommands(),
    ]);
    setDevicesStatus("");
  }

  async function loadDevicesList(quiet) {
    if (!devicesListEl) return;
    if (!quiet) devicesListEl.innerHTML = '<div class="empty-state">Loading…</div>';
    try {
      const resp = await apiFetch("/api/devices", { cache: "no-store" });
      if (resp.status === 401) {
        devicesListEl.innerHTML = '<div class="empty-state">Sign in to see your paired devices.</div>';
        renderCommandDeviceSelect([]);
        presenceDeviceOffline = false;
        updatePresence();
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const devices = await resp.json();
      // Piece 7: the same list drives the avatar's offline cue.
      setPresenceDeviceOfflineFromList(Array.isArray(devices) ? devices : []);
      renderDevices(Array.isArray(devices) ? devices : []);
      renderCommandDeviceSelect(Array.isArray(devices) ? devices : []);
    } catch (e) {
      if (!quiet) devicesListEl.innerHTML = '<div class="empty-state">Couldn\'t load your devices — please try again.</div>';
    }
  }

  // Live status helpers (Piece 4): the devices list may carry live_status
  // + live_updated_at per device, reported by the bridge's --poll loop.
  // Only fields that are present are shown; nothing is invented.
  function formatBytes(bytes) {
    if (typeof bytes !== "number" || !isFinite(bytes) || bytes < 0) return null;
    const units = ["B", "KB", "MB", "GB", "TB"];
    let value = bytes;
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit++; }
    return (value >= 100 || unit === 0 ? value.toFixed(0) : value.toFixed(1)) + " " + units[unit];
  }

  function formatLiveUpdatedAgo(iso) {
    if (!iso) return null;
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return null;
    const secs = Math.max(0, Math.round((Date.now() - d.getTime()) / 1000));
    if (secs < 60) return { text: "last updated " + secs + "s ago", ageMs: secs * 1000 };
    const mins = Math.floor(secs / 60);
    if (mins < 60) return { text: "last updated " + mins + "m ago", ageMs: mins * 60 * 1000 };
    return { text: "last updated " + Math.floor(mins / 60) + "h ago", ageMs: mins * 60 * 1000 };
  }

  function renderLiveStatusHtml(device) {
    const live = device.live_status;
    if (!live) return '<p class="settings-subtext">No live status yet — start the bridge with --poll.</p>';
    const stats = [];
    if (typeof live.battery_percent === "number") {
      stats.push({ label: "Battery", value: live.battery_percent + "%"
        + (live.power_plugged === true ? " · plugged in" : live.power_plugged === false ? " · on battery" : "") });
    }
    if (typeof live.memory_percent === "number") {
      stats.push({ label: "Memory", value: live.memory_percent + "% used" });
    }
    if (typeof live.storage_free_bytes === "number") {
      const free = formatBytes(live.storage_free_bytes);
      if (free) stats.push({ label: "Free storage", value: free });
    }
    if (Array.isArray(live.processes)) {
      stats.push({ label: "Running apps", value: String(live.processes.length) });
    }
    // Piece 12 (device controls): volume / brightness / Wi-Fi, shown
    // only when the bridge actually reported them — never invented.
    if (typeof live.volume_percent === "number") {
      stats.push({ label: "Volume", value: live.volume_percent + "%"
        + (live.volume_muted === true ? " · muted" : "") });
    }
    if (typeof live.brightness_percent === "number") {
      stats.push({ label: "Brightness", value: live.brightness_percent + "%" });
    }
    let wifiNote = "";
    if (live.wifi && typeof live.wifi === "object") {
      let wifiValue = null;
      if (live.wifi.connected === true) {
        wifiValue = (typeof live.wifi.ssid === "string" && live.wifi.ssid) ? live.wifi.ssid : "Connected";
        if (typeof live.wifi.signal_percent === "number") wifiValue += " · " + live.wifi.signal_percent + "%";
      } else if (live.wifi.connected === false) {
        wifiValue = "Not connected";
      }
      if (wifiValue) {
        stats.push({ label: "Wi-Fi", value: wifiValue });
        // Wi-Fi is read-only in this piece: status only, no toggle.
        wifiNote = "Wi-Fi is read-only — switch networks on the device itself.";
      }
    }
    let html = "";
    if (stats.length > 0) {
      html += '<div class="live-status-grid">' + stats.map((s) =>
        '<div class="live-stat"><div class="live-stat-label">' + escapeHtml(s.label) + '</div><div class="live-stat-value">' + escapeHtml(s.value) + "</div></div>").join("") + "</div>";
    }
    if (wifiNote) html += '<p class="settings-subtext">' + escapeHtml(wifiNote) + "</p>";
    const ago = formatLiveUpdatedAgo(device.live_updated_at || live.reported_at);
    if (ago) {
      let note = ago.text;
      if (ago.ageMs > 5 * 60 * 1000) note += " — bridge may be offline";
      html += '<p class="settings-subtext">' + escapeHtml(note) + ".</p>";
    }
    return html;
  }

  // Auto-refresh the devices list every 30s while the Devices view is
  // open; the timer stops as soon as the view is left (see showView).
  let devicesRefreshTimer = null;
  function startDevicesAutoRefresh() {
    stopDevicesAutoRefresh();
    devicesRefreshTimer = setInterval(() => { loadDevicesList(true); }, 30000);
  }
  function stopDevicesAutoRefresh() {
    if (devicesRefreshTimer) { clearInterval(devicesRefreshTimer); devicesRefreshTimer = null; }
  }

  // Piece 12 (device controls): volume / brightness sliders on a
  // device card. Bridge devices only — never a linked Companion
  // (app_version companion-web-1.0, which cannot change system
  // state) — and never unless the device is approved. Sliders send
  // on the `change` event only, never on every `input` tick, via the
  // same POST /api/commands path as the composer. While a control
  // command for a device is in flight its controls stay disabled
  // (tracked in deviceControlBusy, so a 30s auto-refresh rebuild
  // cannot re-enable them mid-flight).
  const deviceControlBusy = new Set();
  // Last outcome per device ("Volume set to 62%", or the server's
  // error text), shown once in the rebuilt card after the list
  // refresh that follows a control command.
  const deviceControlStatus = new Map();

  function buildDeviceControls(device) {
    if (!device || device.app_version === COMPANION_APP_VERSION) return null;
    if (device.status !== "approved") return null;
    const live = (device.live_status && typeof device.live_status === "object") ? device.live_status : {};
    const busy = deviceControlBusy.has(device.device_id);
    const volumeAvailable = typeof live.volume_percent === "number";
    const brightnessAvailable = typeof live.brightness_percent === "number";

    const wrap = document.createElement("div");
    wrap.className = "device-controls";
    wrap.dataset.deviceId = device.device_id;

    const title = document.createElement("h5");
    title.className = "device-controls-title";
    title.textContent = "Device controls";
    wrap.appendChild(title);

    const statusEl = document.createElement("p");
    statusEl.className = "device-controls-status settings-subtext";
    if (deviceControlStatus.has(device.device_id)) {
      statusEl.textContent = deviceControlStatus.get(device.device_id);
      deviceControlStatus.delete(device.device_id);
    }
    wrap.appendChild(statusEl);

    // Volume row: slider + live value + Mute/Unmute.
    const volumeRow = document.createElement("div");
    volumeRow.className = "device-control-row";
    const volumeLabel = document.createElement("label");
    volumeLabel.className = "device-control-label";
    volumeLabel.textContent = "Volume";
    volumeRow.appendChild(volumeLabel);
    const volumeSlider = document.createElement("input");
    volumeSlider.type = "range";
    volumeSlider.className = "device-control-slider";
    volumeSlider.min = "0";
    volumeSlider.max = "100";
    volumeSlider.step = "1";
    volumeSlider.dataset.deviceControl = "volume";
    volumeSlider.dataset.deviceId = device.device_id;
    volumeSlider.setAttribute("aria-label", "Volume");
    if (volumeAvailable) volumeSlider.value = String(live.volume_percent);
    volumeSlider.disabled = !volumeAvailable || busy;
    volumeRow.appendChild(volumeSlider);
    const volumeValue = document.createElement("span");
    volumeValue.className = "device-control-value";
    volumeValue.textContent = volumeAvailable ? live.volume_percent + "%" : "—";
    volumeRow.appendChild(volumeValue);
    const muteBtn = document.createElement("button");
    muteBtn.type = "button";
    muteBtn.className = "btn-secondary device-control-mute";
    muteBtn.dataset.deviceControl = "mute";
    muteBtn.dataset.deviceId = device.device_id;
    muteBtn.textContent = live.volume_muted === true ? "Unmute" : "Mute";
    muteBtn.disabled = !volumeAvailable || busy;
    volumeRow.appendChild(muteBtn);
    wrap.appendChild(volumeRow);
    if (!volumeAvailable) {
      const note = document.createElement("p");
      note.className = "device-control-note settings-subtext";
      note.textContent = "Volume not available on this device.";
      wrap.appendChild(note);
    }

    // Brightness row: slider + live value (no mute equivalent).
    const brightnessRow = document.createElement("div");
    brightnessRow.className = "device-control-row";
    const brightnessLabel = document.createElement("label");
    brightnessLabel.className = "device-control-label";
    brightnessLabel.textContent = "Brightness";
    brightnessRow.appendChild(brightnessLabel);
    const brightnessSlider = document.createElement("input");
    brightnessSlider.type = "range";
    brightnessSlider.className = "device-control-slider";
    brightnessSlider.min = "0";
    brightnessSlider.max = "100";
    brightnessSlider.step = "1";
    brightnessSlider.dataset.deviceControl = "brightness";
    brightnessSlider.dataset.deviceId = device.device_id;
    brightnessSlider.setAttribute("aria-label", "Brightness");
    if (brightnessAvailable) brightnessSlider.value = String(live.brightness_percent);
    brightnessSlider.disabled = !brightnessAvailable || busy;
    brightnessRow.appendChild(brightnessSlider);
    const brightnessValue = document.createElement("span");
    brightnessValue.className = "device-control-value";
    brightnessValue.textContent = brightnessAvailable ? live.brightness_percent + "%" : "—";
    brightnessRow.appendChild(brightnessValue);
    wrap.appendChild(brightnessRow);
    if (!brightnessAvailable) {
      const note = document.createElement("p");
      note.className = "device-control-note settings-subtext";
      note.textContent = "Brightness not available on this device.";
      wrap.appendChild(note);
    }

    // Display-only updates while dragging; the command goes out on
    // `change`, when the user releases the slider.
    volumeSlider.addEventListener("input", () => { volumeValue.textContent = volumeSlider.value + "%"; });
    volumeSlider.addEventListener("change", () => {
      sendDeviceControlCommand(device, "set_volume", { level: Number(volumeSlider.value) }, statusEl, volumeSlider, volumeValue);
    });
    brightnessSlider.addEventListener("input", () => { brightnessValue.textContent = brightnessSlider.value + "%"; });
    brightnessSlider.addEventListener("change", () => {
      sendDeviceControlCommand(device, "set_brightness", { level: Number(brightnessSlider.value) }, statusEl, brightnessSlider, brightnessValue);
    });
    muteBtn.addEventListener("click", () => {
      const muted = live.volume_muted === true;
      sendDeviceControlCommand(device, muted ? "unmute_volume" : "mute_volume", {}, statusEl, null, null);
    });
    return wrap;
  }

  async function sendDeviceControlCommand(device, commandType, args, statusEl, slider, valueEl) {
    if (!device || device.status !== "approved") return;
    if (deviceControlBusy.has(device.device_id)) return;
    deviceControlBusy.add(device.device_id);
    // Disable this card's controls until the command settles.
    const card = statusEl ? statusEl.closest(".device-controls") : null;
    const controls = card ? card.querySelectorAll("input, button") : [];
    controls.forEach((el) => { el.disabled = true; });
    const doing = { set_volume: "Setting volume…", set_brightness: "Setting brightness…", mute_volume: "Muting volume…", unmute_volume: "Unmuting volume…" }[commandType] || "Sending…";
    if (statusEl) statusEl.textContent = doing;
    try {
      const resp = await apiFetch("/api/commands", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ device_id: device.device_id, command_type: commandType, arguments: args }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't change that setting — please try again."));
      let done;
      if (commandType === "set_volume") done = "Volume set to " + args.level + "%";
      else if (commandType === "set_brightness") done = "Brightness set to " + args.level + "%";
      else if (commandType === "mute_volume") done = "Volume muted";
      else if (commandType === "unmute_volume") done = "Volume unmuted";
      else done = "Sent — waiting for the device to run it…";
      // The enqueue response carries no result (it arrives later via
      // the device poll); the slider already shows the requested level,
      // and the list refresh below corrects it from live status.
      if (statusEl) statusEl.textContent = done;
      deviceControlStatus.set(device.device_id, done);
      deviceControlBusy.delete(device.device_id);
      // Let the confirmation be seen, then refresh so the card shows
      // the fresh live values the bridge reports.
      await new Promise((r) => setTimeout(r, 1200));
      await loadDevicesList(true);
    } catch (e) {
      const msg = (e && e.message) || "Couldn't change that setting — please try again.";
      if (statusEl) statusEl.textContent = msg;
      deviceControlStatus.set(device.device_id, msg);
      deviceControlBusy.delete(device.device_id);
      await loadDevicesList(true);
    } finally {
      deviceControlBusy.delete(device.device_id);
    }
  }

  function renderDevices(devices) {
    if (!devicesListEl) return;
    if (devices.length === 0) {
      devicesListEl.innerHTML = '<div class="empty-state">No devices linked yet. Generate a code above, or enter a code from your other device.</div>';
      return;
    }
    devicesListEl.innerHTML = "";
    devices.forEach((device) => {
      const card = document.createElement("div");
      card.className = "card device-card";
      const typeLabel = device.device_type ? device.device_type.charAt(0).toUpperCase() + device.device_type.slice(1) : "Device";
      // Linked via Companion (this browser, lock-and-key) vs a bridge
      // machine: the server sets app_version, never the client.
      const kindBadge = device.app_version === COMPANION_APP_VERSION
        ? '<span class="badge badge-blue">Linked via Companion</span>'
        : '<span class="badge badge-grey">Bridge</span>';
      card.innerHTML =
        '<div class="connector-head"><h4>' + escapeHtml(device.name || "Unnamed device") + "</h4>" + deviceStatusBadge(device.status) + kindBadge + "</div>" +
        '<p class="settings-subtext">' + escapeHtml(typeLabel) +
        (device.platform ? " · " + escapeHtml(device.platform) : "") +
        " · " + escapeHtml(formatLastSeen(device.last_seen_at)) + "</p>" +
        renderLiveStatusHtml(device) +
        (device.token_hint ? '<p class="settings-subtext">Secret ends in …' + escapeHtml(device.token_hint) + "</p>" : "") +
        '<div class="device-card-actions"></div>';
      const actions = card.querySelector(".device-card-actions");
      // Piece 12: volume / brightness controls, bridge + approved only.
      const controls = buildDeviceControls(device);
      if (controls) card.insertBefore(controls, actions);
      if (device.status === "pending") {
        const approveBtn = document.createElement("button");
        approveBtn.className = "btn-primary";
        approveBtn.type = "button";
        approveBtn.textContent = "Approve this device";
        approveBtn.style.cssText = "width:100%; padding:0.5rem; border:none; cursor:pointer;";
        approveBtn.addEventListener("click", () => approveDevice(device.device_id, approveBtn));
        actions.appendChild(approveBtn);
      }
      const removeBtn = document.createElement("button");
      removeBtn.className = "btn-secondary";
      removeBtn.type = "button";
      removeBtn.textContent = "Remove device";
      removeBtn.style.cssText = "width:100%; margin-top:0.5rem; padding:0.5rem; cursor:pointer; color:#f87171; border-color:rgba(239,68,68,0.5);";
      removeBtn.addEventListener("click", () => removeDevice(device.device_id, device.name));
      actions.appendChild(removeBtn);
      devicesListEl.appendChild(card);
    });
  }

  function renderCommandDeviceSelect(devices) {
    if (!commandDeviceSelect) return;
    const approved = devices.filter((d) => d.status === "approved");
    approvedCommandDevices = approved;
    commandDeviceSelect.innerHTML = "";
    if (approved.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No approved devices yet";
      commandDeviceSelect.appendChild(opt);
    } else {
      approved.forEach((device) => {
        const opt = document.createElement("option");
        opt.value = device.device_id;
        opt.textContent = device.name + " (" + (device.device_type || "device") + ")";
        commandDeviceSelect.appendChild(opt);
      });
    }
    if (sendCommandBtn) sendCommandBtn.disabled = approved.length === 0;
    // A new target list can change the target — rebuild the menu for it.
    buildCommandTypeOptions();
    renderCommandArgs();
  }

  async function approveDevice(deviceId, btn) {
    if (btn) btn.disabled = true;
    try {
      const resp = await apiFetch("/api/devices/" + encodeURIComponent(deviceId) + "/approve", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't approve that device — please try again."));
      setDevicesStatus("Device approved — it can now receive commands.");
      await loadDevicesList();
    } catch (e) {
      setDevicesStatus(e.message || "Couldn't approve that device — please try again.");
      if (btn) btn.disabled = false;
    }
  }

  async function removeDevice(deviceId, name) {
    if (!window.confirm("Remove '" + (name || "this device") + "'? Its secret stops working immediately and its open commands are cancelled. You can link it again any time.")) return;
    try {
      const resp = await apiFetch("/api/devices/" + encodeURIComponent(deviceId), { method: "DELETE" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't remove that device — please try again."));
      setDevicesStatus("Device removed.");
      const linked = loadLinkedDevice();
      if (linked && linked.device_id === deviceId) {
        clearLinkedDevice();
        stopLinkedPoller();
        updateLinkedBanner();
      }
      await loadDevices();
    } catch (e) {
      setDevicesStatus(e.message || "Couldn't remove that device — please try again.");
    }
  }

  // --- Lock-and-key linking (one-time 6-digit code, 5 minutes) ---
  // One device generates a code (POST /api/devices/pairing-code); the
  // other device enters it here (POST /api/devices/link). The code is
  // single-use and scoped to this user, and the new device starts
  // 'pending' until it is approved — on the device that generated the
  // code — so a mistyped code cannot link silently. No terminal, no
  // downloads: the bridge is only the advanced path for full laptop
  // control (see the <details> in the panel).
  // This browser's linked identity lives in localStorage
  // (jarvis_linked_device): {device_id, device_secret, name}. The secret
  // is per-device and revocable (removing the device kills it); it is the
  // only credential that lets this browser poll for relayed commands.
  const LINKED_DEVICE_KEY = "jarvis_linked_device";
  const COMPANION_APP_VERSION = "companion-web-1.0";

  function loadLinkedDevice() {
    try {
      const raw = localStorage.getItem(LINKED_DEVICE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object" || !parsed.device_id || !parsed.device_secret) return null;
      return parsed;
    } catch (_) { return null; }
  }

  function saveLinkedDevice(identity) {
    try { localStorage.setItem(LINKED_DEVICE_KEY, JSON.stringify(identity)); } catch (_) {}
  }

  function clearLinkedDevice() {
    try { localStorage.removeItem(LINKED_DEVICE_KEY); } catch (_) {}
  }

  // Piece 11 (Universal Phase 3): tablets are their own kind — an
  // iPad used to be mis-detected as a phone. iPadOS 13+ reports as
  // Macintosh in the UA, but still has touch, so a Mac UA with
  // touch points is a tablet; Android without "Mobi" is a tablet too.
  function guessDeviceType() {
    try {
      const ua = navigator.userAgent || "";
      if (/iPad/i.test(ua)) return "tablet";
      if (/Macintosh/i.test(ua) && navigator.maxTouchPoints > 1) return "tablet";
      if (/Android/i.test(ua)) return /Mobi/i.test(ua) ? "phone" : "tablet";
      if (/iPhone|iPod/i.test(ua)) return "phone";
      return "laptop";
    } catch (_) { return "laptop"; }
  }

  function updateLinkedBanner() {
    const linked = loadLinkedDevice();
    if (!linkedDeviceBanner) return;
    if (!linked) { linkedDeviceBanner.style.display = "none"; return; }
    linkedDeviceBanner.style.display = "block";
    if (linkedDeviceText) linkedDeviceText.textContent = "This browser is linked as \u201c" + (linked.name || "Unnamed device") + "\u201d. Approve it in Your devices below — until then it cannot receive commands.";
  }

  function stopPairingCountdown() {
    if (pairingCountdownTimer) { clearInterval(pairingCountdownTimer); pairingCountdownTimer = null; }
  }

  async function generatePairingCode() {
    if (pairDeviceBtn) pairDeviceBtn.disabled = true;
    if (pairingCodeStatus) pairingCodeStatus.textContent = "Generating a code…";
    try {
      const resp = await apiFetch("/api/devices/pairing-code", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't generate a pairing code — please try again."));
      if (!data.pairing_code) throw new Error("Couldn't generate a pairing code — please try again.");
      if (pairingCodeValue) pairingCodeValue.textContent = data.pairing_code;
      if (pairingCodeDisplay) pairingCodeDisplay.style.display = "block";
      if (pairingCodeStatus) pairingCodeStatus.textContent = "";
      const expiresIn = typeof data.expires_in_seconds === "number" ? data.expires_in_seconds : 300;
      const deadline = Date.now() + expiresIn * 1000;
      stopPairingCountdown();
      const tick = () => {
        const remaining = Math.max(0, Math.round((deadline - Date.now()) / 1000));
        if (pairingCodeExpiry) {
          pairingCodeExpiry.textContent = remaining > 0
            ? "Valid for " + Math.floor(remaining / 60) + ":" + String(remaining % 60).padStart(2, "0") + " — a new code invalidates this one"
            : "Expired — generate a new code";
        }
        if (remaining <= 0) stopPairingCountdown();
      };
      tick();
      pairingCountdownTimer = setInterval(tick, 1000);
    } catch (e) {
      if (pairingCodeStatus) pairingCodeStatus.textContent = e.message || "Couldn't generate a pairing code — please try again.";
    } finally {
      if (pairDeviceBtn) pairDeviceBtn.disabled = false;
    }
  }

  async function linkThisDevice() {
    const code = (linkCodeInput ? linkCodeInput.value : "").replace(/\D/g, "").trim();
    if (code.length !== 6) {
      if (linkDeviceStatus) linkDeviceStatus.textContent = "Enter the 6-digit code shown on your other device.";
      return;
    }
    const deviceType = guessDeviceType();
    const name = (linkDeviceNameInput && linkDeviceNameInput.value.trim()) || (deviceType === "phone" ? "My Phone" : deviceType === "tablet" ? "My Tablet" : "My Laptop");
    if (linkDeviceBtn) linkDeviceBtn.disabled = true;
    if (linkDeviceStatus) linkDeviceStatus.textContent = "Linking…";
    try {
      const resp = await apiFetch("/api/devices/link", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pairing_code: code,
          name: name,
          device_type: deviceType,
          platform: (navigator.platform || "web"),
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't link this device — please check the code and try again."));
      saveLinkedDevice({ device_id: data.device_id, device_secret: data.device_secret, name: data.name });
      if (linkCodeInput) linkCodeInput.value = "";
      if (linkDeviceStatus) linkDeviceStatus.textContent = "Linked — approve it in Your devices below, on the device that generated the code.";
      updateLinkedBanner();
      startLinkedPoller();
      await loadDevices();
    } catch (e) {
      if (linkDeviceStatus) linkDeviceStatus.textContent = e.message || "Couldn't link this device — please try again.";
    } finally {
      if (linkDeviceBtn) linkDeviceBtn.disabled = false;
    }
  }

  async function unlinkThisBrowser() {
    const linked = loadLinkedDevice();
    if (!linked) return;
    if (!window.confirm("Unlink this browser from '" + (linked.name || "this device") + "'? It will stop receiving commands.")) return;
    try {
      await apiFetch("/api/devices/" + encodeURIComponent(linked.device_id), { method: "DELETE" });
    } catch (_) { /* already gone server-side; clear locally anyway */ }
    clearLinkedDevice();
    stopLinkedPoller();
    updateLinkedBanner();
    await loadDevices();
  }

  // --- This browser as a command receiver (lock-and-key relay) ---
  // A linked Companion polls the same pending-commands endpoint the
  // bridge uses, with its own device secret. The browser answers ping
  // plus the phone allowlist (Piece 10: create_reminder, show_notification,
  // open_view) — everything else still needs the bridge on the laptop,
  // so those commands fail with a clear message instead of a fake
  // result. Polls every 10s, only while this browser is linked.
  // Piece 7 note: a gated laptop→phone command waits in
  // pending_confirmation, and refreshPresenceSignals already queries
  // that list with NO device filter — so it lights the avatar's
  // "Waiting for approval" state with no second signal needed.
  // Piece 10: the in-app channel for a laptop-sent notification — a
  // Jarvis message in the Chat view, the Companion's existing visible
  // notice pattern. Shows the real title + body, nothing invented.
  function showPhoneNotificationInApp(title, noteBody) {
    appendMessage("assistant", "Notification from your laptop — " + title + (noteBody ? "\n" + noteBody : ""));
  }

  let linkedPollTimer = null;

  async function pollLinkedCommands() {
    const linked = loadLinkedDevice();
    if (!linked) return;
    let resp;
    try {
      resp = await fetch((getBaseUrl() || "") + "/api/devices/commands/pending", {
        headers: { "X-Device-Id": linked.device_id, "Authorization": "Bearer " + linked.device_secret },
        cache: "no-store",
      });
    } catch (_) { return; /* offline — retry next cycle */ }
    if (resp.status === 403) return; // not approved yet — wait for approval
    if (!resp.ok) return;
    const data = await resp.json().catch(() => ({}));
    for (const cmd of (data.commands || [])) {
      const cid = cmd.command_id;
      if (!cid) continue;
      const args = (cmd.arguments && typeof cmd.arguments === "object") ? cmd.arguments : {};
      let body;
      if (cmd.command_type === "ping") {
        body = { status: "succeeded", output: JSON.stringify({ device_id: "pong", timestamp: new Date().toISOString() }) };
      } else if (cmd.command_type === "create_reminder") {
        // Piece 10 (Universal Phase 2): a laptop can set a reminder on
        // this phone. The reminder is created for the signed-in user via
        // the normal reminders API, so it shows up in Library exactly
        // like one created in Chat. due_time is free text on the server
        // ("tomorrow at 9am"), parsed there — nothing is invented here.
        try {
          if (!args.title || !args.due_time) throw new Error("A reminder needs a title and a due time.");
          const resp = await apiFetch("/api/reminders", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ title: args.title, due_time: args.due_time, notes: args.notes || null }),
          });
          const created = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(friendlyDetail(created.detail, "Couldn't create that reminder — please try again."));
          body = { status: "succeeded", output: JSON.stringify({ reminder_id: created.id, title: created.title || args.title }) };
          if (typeof loadReminders === "function") loadReminders();
        } catch (e) {
          body = { status: "failed", error: e.message || "Couldn't create that reminder — please try again." };
        }
      } else if (cmd.command_type === "show_notification") {
        // Piece 10: show the notification in the app (a Jarvis message
        // in Chat — the Companion's existing visible notice pattern) and,
        // only if permission is already granted, as a system
        // notification too. Never request permission as a side effect
        // of running a command.
        const title = args.title || "Jarvis";
        const noteBody = args.body || "";
        showPhoneNotificationInApp(title, noteBody);
        let channel = "in-app";
        if (typeof Notification !== "undefined" && Notification.permission === "granted") {
          try {
            new Notification(title, { body: noteBody });
            channel = "in-app+system";
          } catch (_) { /* system channel failed — the in-app notice stands */ }
        }
        body = { status: "succeeded", output: JSON.stringify({ channel: channel, title: title }) };
      } else if (cmd.command_type === "open_view") {
        const view = args.view;
        if (!VIEWS.includes(view)) {
          body = { status: "failed", error: "Unknown view '" + String(view) + "' — this Companion has: " + VIEWS.join(", ") + "." };
        } else {
          showView(view);
          body = { status: "succeeded", output: JSON.stringify({ view: view }) };
        }
      } else {
        body = { status: "failed", error: "Not available in this browser — install the bridge on this laptop for full control." };
      }
      try {
        await fetch((getBaseUrl() || "") + "/api/devices/commands/" + encodeURIComponent(cid) + "/result", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Device-Id": linked.device_id, "Authorization": "Bearer " + linked.device_secret },
          body: JSON.stringify(body),
        });
      } catch (_) { /* report failed — the command will expire server-side */ }
    }
  }

  function startLinkedPoller() {
    if (linkedPollTimer) return;
    if (!loadLinkedDevice()) return;
    linkedPollTimer = setInterval(pollLinkedCommands, 10000);
    pollLinkedCommands();
  }

  function stopLinkedPoller() {
    if (linkedPollTimer) { clearInterval(linkedPollTimer); linkedPollTimer = null; }
  }

  if (pairDeviceBtn) pairDeviceBtn.addEventListener("click", generatePairingCode);
  if (linkDeviceBtn) linkDeviceBtn.addEventListener("click", linkThisDevice);
  if (unlinkDeviceBtn) unlinkDeviceBtn.addEventListener("click", unlinkThisBrowser);
  if (linkCodeInput) linkCodeInput.addEventListener("keydown", function (ev) { if (ev.key === "Enter" && linkDeviceBtn) linkDeviceBtn.click(); });

  // --- Command composer ---
  // The menu follows the target: a linked Companion (phone or tablet)
  // offers only the phone allowlist; a bridge keeps the full list.
  // Rebuilt whenever the target changes (or the target list reloads),
  // so the menu can never offer a bridge command to a Companion.
  // Piece 11 (Universal Phase 3): the companion menu labels follow
  // the SELECTED TARGET's kind, never this browser's own kind — a
  // tablet Companion says "on this tablet", a phone "on this phone",
  // anything else neutral "on this device". Only the wording changes;
  // the menu list itself is still decided by the target's app_version
  // alone (activeCommandTypes), never by the sender.
  function companionLabelText(label) {
    const target = selectedTargetDevice();
    const kind = target && target.device_type;
    if (kind === "tablet") return label.replace(/the phone/g, "the tablet").replace(/this phone/g, "this tablet");
    if (kind === "phone") return label;
    return label.replace(/the phone/g, "the device").replace(/this phone/g, "this device");
  }

  function buildCommandTypeOptions() {
    if (!commandTypeSelect) return;
    commandTypeSelect.innerHTML = "";
    const companion = isCompanionTarget();
    activeCommandTypes().forEach((c) => {
      const opt = document.createElement("option");
      opt.value = c.type;
      const label = companion ? companionLabelText(c.label) : c.label;
      opt.textContent = label + (c.gated ? " (needs approval)" : "");
      commandTypeSelect.appendChild(opt);
    });
    if (commandPhoneNote) {
      commandPhoneNote.style.display = companion ? "block" : "none";
      if (companion) {
        const target = selectedTargetDevice();
        const kind = target && target.device_type;
        const who = kind === "tablet" ? "This tablet" : kind === "phone" ? "This phone" : "This device";
        commandPhoneNote.textContent = who + " can only: set reminders, show notifications, open views, ping — no app launching or system changes.";
      }
    }
  }
  buildCommandTypeOptions();

  if (commandDeviceSelect) {
    commandDeviceSelect.addEventListener("change", () => {
      buildCommandTypeOptions();
      renderCommandArgs();
    });
  }

  function renderCommandArgs() {
    if (!commandTypeSelect || !commandArgsEl) return;
    const spec = activeCommandSpec();
    if (commandGatedNote) commandGatedNote.style.display = spec.gated ? "block" : "none";
    commandArgsEl.innerHTML = "";
    spec.args.forEach((arg) => {
      const group = document.createElement("div");
      group.className = "form-group";
      group.style.marginTop = "0.5rem";
      const label = document.createElement("label");
      label.setAttribute("for", "cmd-arg-" + arg.key);
      label.style.cssText = "display:block; font-size:0.8rem; font-weight:600; margin-bottom:0.25rem;";
      label.textContent = arg.label + (arg.required ? "" : " (optional)");
      group.appendChild(label);
      let input;
      if (arg.select) {
        input = document.createElement("select");
        arg.select.forEach((v) => {
          const opt = document.createElement("option");
          // Select entries may be plain strings or {value, label}.
          opt.value = (v && typeof v === "object") ? v.value : v;
          opt.textContent = (v && typeof v === "object") ? (v.label || v.value) : v;
          input.appendChild(opt);
        });
      } else if (arg.textarea) {
        input = document.createElement("textarea");
        input.rows = 3;
      } else if (arg.number) {
        // Piece 12: numeric args (volume / brightness level 0–100).
        // collectCommandArgs still reads the value as a string — the
        // server coerces a numeric string, so nothing else changes.
        input = document.createElement("input");
        input.type = "number";
        input.min = "0";
        input.max = "100";
        input.step = "1";
        input.placeholder = arg.placeholder || "";
      } else {
        input = document.createElement("input");
        input.type = "text";
        input.placeholder = arg.placeholder || "";
      }
      input.id = "cmd-arg-" + arg.key;
      input.dataset.argKey = arg.key;
      input.className = "settings-input";
      input.style.cssText = "width:100%; padding:0.5rem; background:#121215; border:1px solid var(--line); border-radius:6px; color:#f5f1e8; font-size:0.85rem;";
      input.autocomplete = "off";
      group.appendChild(input);
      commandArgsEl.appendChild(group);
    });
  }

  if (commandTypeSelect) {
    commandTypeSelect.addEventListener("change", renderCommandArgs);
    renderCommandArgs();
  }

  function collectCommandArgs() {
    const spec = activeCommandSpec();
    const args = {};
    spec.args.forEach((arg) => {
      const input = document.getElementById("cmd-arg-" + arg.key);
      if (!input) return;
      const value = (input.value || "").trim();
      if (value) args[arg.key] = value;
      else if (arg.required) throw new Error("Please fill in: " + arg.label + ".");
    });
    return args;
  }

  async function sendDeviceCommand() {
    if (!commandDeviceSelect || !commandTypeSelect) return;
    const deviceId = commandDeviceSelect.value;
    if (!deviceId) {
      if (commandStatusEl) commandStatusEl.textContent = "Approve a device first — only approved devices can receive commands.";
      return;
    }
    let args;
    try {
      args = collectCommandArgs();
    } catch (e) {
      if (commandStatusEl) commandStatusEl.textContent = e.message;
      return;
    }
    const commandType = commandTypeSelect.value;
    if (sendCommandBtn) sendCommandBtn.disabled = true;
    if (commandStatusEl) commandStatusEl.textContent = "Sending…";
    try {
      const resp = await apiFetch("/api/commands", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ device_id: deviceId, command_type: commandType, arguments: args }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't send that command — please try again."));
      if (data.status === "pending_confirmation") {
        if (commandStatusEl) commandStatusEl.textContent = "Waiting for your approval — approve it below and the device will run it.";
      } else {
        if (commandStatusEl) commandStatusEl.textContent = "Sent — waiting for the device to run it…";
        pollCommandUntilTerminal(data.command_id);
      }
      await loadDevicePendingConfirmations();
      await loadDeviceCommands();
    } catch (e) {
      if (commandStatusEl) commandStatusEl.textContent = e.message || "Couldn't send that command — please try again.";
    } finally {
      if (sendCommandBtn) sendCommandBtn.disabled = false;
    }
  }

  // Poll one command's detail until it reaches a terminal status
  // (succeeded/failed/expired/cancelled/denied), then refresh the lists.
  async function pollCommandUntilTerminal(commandId) {
    const terminal = ["succeeded", "failed", "expired", "cancelled", "denied"];
    for (let i = 0; i < 20; i++) {
      await new Promise((r) => setTimeout(r, 3000));
      try {
        const resp = await apiFetch("/api/commands/" + encodeURIComponent(commandId), { cache: "no-store" });
        if (!resp.ok) break;
        const detail = await resp.json();
        if (terminal.includes(detail.status)) {
          if (commandStatusEl) {
            commandStatusEl.textContent = detail.status === "succeeded"
              ? "Done — see the result in Recent commands below."
              : "Command " + detail.status + " — see Recent commands below.";
          }
          showCommandDetail(detail);
          break;
        }
      } catch (_) { break; }
    }
    await loadDevicePendingConfirmations();
    await loadDeviceCommands();
  }

  if (sendCommandBtn) sendCommandBtn.addEventListener("click", sendDeviceCommand);

  // --- Pending device-command confirmations (one approval per command) ---
  async function loadDevicePendingConfirmations() {
    if (!devicePendingList) return;
    devicePendingList.innerHTML = '<div class="actions-empty">Loading…</div>';
    try {
      const resp = await apiFetch("/api/commands?status=pending_confirmation&limit=20", { cache: "no-store" });
      if (resp.status === 401) {
        devicePendingList.innerHTML = '<div class="actions-empty">Sign in to see confirmations.</div>';
        presenceDeviceWaiting = false;
        updatePresence();
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const items = await resp.json();
      // Piece 7: the same list drives the avatar's waiting state.
      presenceDeviceWaiting = Array.isArray(items) && items.length > 0;
      updatePresence();
      if (!Array.isArray(items) || items.length === 0) {
        devicePendingList.innerHTML = '<div class="actions-empty">Nothing waiting for approval.</div>';
        return;
      }
      devicePendingList.innerHTML = "";
      items.forEach((cmd) => {
        const card = document.createElement("div");
        card.className = "confirmation-card";
        const label = DEVICE_COMMAND_LABELS[cmd.command_type] || cmd.command_type;
        const argsSummary = cmd.arguments && Object.keys(cmd.arguments).length > 0
          ? Object.entries(cmd.arguments).map(([k, v]) => k + ": " + String(v)).join(", ")
          : "No arguments";
        card.innerHTML =
          "<h4>Device command needs approval</h4>" +
          '<p class="confirmation-desc">' + escapeHtml(label) + "</p>" +
          '<p class="confirmation-desc">' + escapeHtml(argsSummary) + "</p>" +
          '<div class="confirmation-buttons">' +
          '<button class="btn-confirm">Approve</button>' +
          '<button class="btn-deny">Deny</button>' +
          "</div>";
        card.querySelector(".btn-confirm").addEventListener("click", () => resolveDeviceCommand(cmd.command_id, true, card));
        card.querySelector(".btn-deny").addEventListener("click", () => resolveDeviceCommand(cmd.command_id, false, card));
        devicePendingList.appendChild(card);
      });
    } catch (e) {
      devicePendingList.innerHTML = '<div class="actions-empty">Couldn\'t load confirmations — please try again.</div>';
    }
  }

  async function resolveDeviceCommand(commandId, approve, cardEl) {
    try {
      const resp = await apiFetch("/api/commands/" + encodeURIComponent(commandId) + "/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approve }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(friendlyDetail(data.detail, "Couldn't submit that confirmation — please try again."));
      cardEl.innerHTML = '<p class="confirmation-desc"><strong>Command ' + (approve ? "approved" : "denied") + ".</strong>" + (approve ? " The device will run it next time it polls." : "") + "</p>";
      if (approve) pollCommandUntilTerminal(commandId);
      await loadDeviceCommands();
      // Piece 7: the pending list changed — re-sync the avatar's waiting state.
      await refreshPresenceSignals();
    } catch (e) {
      alert("Failed to submit confirmation: " + e.message);
    }
  }

  // --- Recent device commands + result detail ---
  async function loadDeviceCommands() {
    if (!deviceCommandsList) return;
    deviceCommandsList.innerHTML = '<div class="actions-empty">Loading…</div>';
    try {
      const resp = await apiFetch("/api/commands?limit=25", { cache: "no-store" });
      if (resp.status === 401) {
        deviceCommandsList.innerHTML = '<div class="actions-empty">Sign in to see commands.</div>';
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const items = await resp.json();
      if (!Array.isArray(items) || items.length === 0) {
        deviceCommandsList.innerHTML = '<div class="actions-empty">No commands sent yet.</div>';
        return;
      }
      deviceCommandsList.innerHTML = "";
      // Direction: a command aimed at this browser's own linked device
      // arrived from another device (e.g. the laptop); anything else
      // was sent from here. The existing Approve/Deny flow above is
      // untouched — this only labels the list.
      const linked = loadLinkedDevice();
      items.forEach((cmd) => {
        const item = document.createElement("div");
        item.className = "action-item";
        const statusClass = cmd.status === "succeeded" ? "success" : (cmd.status === "failed" ? "failure" : "");
        const label = DEVICE_COMMAND_LABELS[cmd.command_type] || cmd.command_type;
        const timeStr = cmd.created_at ? new Date(cmd.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
        const direction = (linked && cmd.device_id === linked.device_id) ? "Incoming — from your laptop" : "Outgoing";
        const resultText = (cmd.result_output || cmd.result_error || "").trim();
        item.innerHTML =
          '<div class="action-header">' +
          '<span class="action-tool">' + escapeHtml(label) + "</span>" +
          '<span class="action-status ' + statusClass + '">' + escapeHtml(cmd.status) + "</span>" +
          "</div>" +
          '<div class="action-time">' + escapeHtml(timeStr) + (cmd.requires_confirmation ? " · needed approval" : "") + " · " + escapeHtml(direction) + "</div>" +
          (resultText ? '<div class="action-result">' + escapeHtml(resultText.slice(0, 200)) + "</div>" : "");
        item.style.cursor = "pointer";
        item.addEventListener("click", async () => {
          try {
            const resp2 = await apiFetch("/api/commands/" + encodeURIComponent(cmd.command_id), { cache: "no-store" });
            if (resp2.ok) showCommandDetail(await resp2.json());
          } catch (_) {}
        });
        deviceCommandsList.appendChild(item);
      });
    } catch (e) {
      deviceCommandsList.innerHTML = '<div class="actions-empty">Couldn\'t load commands — please try again.</div>';
    }
  }

  function showCommandDetail(detail) {
    if (!deviceCommandDetail || !deviceCommandDetailOutput) return;
    const label = DEVICE_COMMAND_LABELS[detail.command_type] || detail.command_type;
    let text = label + " — " + detail.status + "\n";
    if (detail.result_output) text += "\n" + detail.result_output;
    if (detail.result_error) text += "\nError: " + detail.result_error;
    if (!detail.result_output && !detail.result_error) text += "\nNo result yet — the device hasn't reported back.";
    deviceCommandDetailOutput.textContent = text;
    deviceCommandDetail.style.display = "block";
  }

  if (deviceCommandsRefreshBtn) deviceCommandsRefreshBtn.addEventListener("click", () => { loadDevicePendingConfirmations(); loadDeviceCommands(); });

  // --- Settings "Your devices" summary row (links to the Devices view) ---
  async function loadDevicesSummary() {
    if (!settingsDevicesSummary) return;
    try {
      const resp = await apiFetch("/api/devices", { cache: "no-store" });
      if (resp.status === 401) {
        settingsDevicesSummary.textContent = "Sign in to see your devices.";
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const devices = await resp.json();
      const list = Array.isArray(devices) ? devices : [];
      const approved = list.filter((d) => d.status === "approved").length;
      settingsDevicesSummary.textContent = list.length === 0
        ? "No devices linked yet."
        : list.length + (list.length === 1 ? " device" : " devices") + " linked — " + approved + " approved.";
    } catch (e) {
      settingsDevicesSummary.textContent = "Couldn't check your devices — please try again.";
    }
  }

  if (settingsDevicesOpenBtn) settingsDevicesOpenBtn.addEventListener("click", () => showView("devices"));

  // --- Initial view from the URL hash (deep links + back button) ---
  (function initViewFromHash() {
    const hash = (window.location.hash || "").replace(/^#/, "");
    if (VIEWS.includes(hash)) {
      showView(hash, { updateHash: false });
    } else {
      showView("chat", { updateHash: false });
    }
  })();

  // Resume a linked Companion (lock-and-key) after a reload: show its
  // banner and restart the poller. Runs last so every element ref and
  // timer it touches is already declared (see the note above).
  updateLinkedBanner();
  startLinkedPoller();
});

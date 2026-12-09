from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_validator


class ChatRequest(BaseModel):
    """Incoming user chat request payload."""
    message: str = Field(
        ...,
        min_length=1,
        max_length=4096,
        description="The user's text message or command for Jarvis.",
        examples=["List the files in my workspace folder.", "Create a note about my morning goals."]
    )


class ToolExecutionInfo(BaseModel):
    """Information regarding a tool invocation during the chat request."""
    tool_name: str
    arguments: Dict[str, Any]
    success: bool
    output: Optional[Any] = None
    error: Optional[str] = None


class ChatResponse(BaseModel):
    """Response returned to the client from the chat endpoint."""
    reply: str
    tools_executed: List[ToolExecutionInfo] = Field(default_factory=list)
    success: bool
    error: Optional[str] = None


class ChatHistorySearchResult(BaseModel):
    """One message matching a chat-history search (Piece 26).

    ``role`` is ``"user"`` for the user's own message and ``"assistant"``
    for a Jarvis reply. ``index`` is the message's 0-based position in
    the signed-in user's full history, oldest first, so the caller can
    locate the turn it belongs to.
    """
    role: str
    content: str
    created_at: Optional[str] = None
    index: int


class ChatHistorySearchResponse(BaseModel):
    """Response for GET /api/chat/history/search (Piece 26).

    ``limit`` is the hard cap on returned results (20); ``total`` is how
    many of the user's messages matched overall, so ``has_more`` tells
    the caller more matches exist beyond the returned page.
    """
    query: str
    results: List[ChatHistorySearchResult] = Field(default_factory=list)
    total: int
    limit: int
    has_more: bool


class HealthResponse(BaseModel):
    """System health check status."""
    status: str
    version: str
    gemini_configured: bool
    gemini_fallback_configured: bool = False
    search_configured: bool = False
    search_provider: str = "tavily"
    platform: str
    reminders_count: int = 0
    memories_count: int = 0
    memory_enabled: bool = True
    google_connected: bool = False
    active_tools: List[str]


class ToolInfo(BaseModel):
    """Information about an active tool.

    Piece 24: ``category`` and ``requires`` are derived from the live
    registry (see ``app.tools.capabilities``) — the group the tool
    belongs to, and what it needs before it can run.
    """
    name: str
    description: str
    parameters: Dict[str, Any]
    category: str
    requires: str


class ConfirmationRequest(BaseModel):
    """Payload to confirm or deny a pending sensitive action."""
    confirmation_id: str = Field(..., description="Unique confirmation token.")
    approve: bool = Field(True, description="True to approve and execute, False to deny.")


class ConfirmationResponse(BaseModel):
    """Response after processing a confirmation request."""
    success: bool
    message: str
    tool_result: Optional[Dict[str, Any]] = None


class PendingActionInfo(BaseModel):
    """Information about an action currently awaiting user confirmation."""
    confirmation_id: str
    tool_name: str
    description: str
    arguments: Dict[str, Any]
    created_at: float
    expires_at: float
    # Piece 21: where the action was staged from — "companion",
    # "extension", or "local" — so the Companion can label
    # extension-staged actions ("via Browser extension").
    source: str = "local"


class PageReadRequest(BaseModel):
    """Request payload from the Jarvis Chrome extension when inspecting an active tab."""
    url: str = Field(..., max_length=2048, description="URL of the active tab.")
    title: str = Field(..., max_length=512, description="Title of the active tab.")
    page_text: str = Field(
        ...,
        min_length=1,
        max_length=50000,
        description="Extracted visible text from the active tab (max 50,000 characters).",
    )
    question: Optional[str] = Field(
        None,
        max_length=2000,
        description="Optional user question or practice quiz inquiry regarding page content.",
    )
    mode: str = Field(
        "summary",
        pattern=r"^(summary|quiz_help)$",
        description="Operation mode: 'summary' or 'quiz_help'.",
    )


class PageReadResponse(BaseModel):
    """Response returned to the Jarvis Chrome extension."""
    reply: str
    mode: str
    disclosure: str
    chars_processed: int
    success: bool
    error: Optional[str] = None


# --- Piece 20 Schemas (Browser-Extension Tokens) ---

class ExtensionTokenCreateRequest(BaseModel):
    """Request to issue a browser-extension token (signed-in Companion user only)."""
    name: Optional[str] = Field(
        None,
        max_length=50,
        description="Display name for the token (max 50 chars). Defaults to 'Chrome extension'.",
    )


class ExtensionTokenCreateResponse(BaseModel):
    """An issued extension token — the token value is returned ONLY here, once."""
    id: str
    name: str
    token: str
    created_at: str


class ExtensionTokenInfo(BaseModel):
    """Public metadata for one extension token — never the token value or hash."""
    id: str
    name: str
    hint: str
    created_at: str
    last_used_at: Optional[str] = None


class ExtensionTokenListResponse(BaseModel):
    """The user's extension tokens (metadata only)."""
    tokens: List[ExtensionTokenInfo]


class ExtensionTokenDeleteResponse(BaseModel):
    """Result of revoking an extension token."""
    deleted: bool


# --- Phase 4 Schemas ---

class ReminderCreateRequest(BaseModel):
    """Payload to create a new reminder."""
    title: str = Field(..., min_length=1, max_length=200, description="Title of the reminder.")
    due_time: str = Field(..., min_length=1, max_length=100, description="When the reminder is due.")
    notes: Optional[str] = Field(None, max_length=1000, description="Optional extra details.")
    # Piece 25: recurrence — "none" (one-time, default), "daily", or
    # "weekly" on the given weekdays (Monday=0 .. Sunday=6).
    recurrence: str = Field("none", description="Recurrence cadence: 'none', 'daily', or 'weekly'.")
    recurrence_days: Optional[List[int]] = Field(
        None, description="Weekdays for weekly recurrence (Monday=0 .. Sunday=6). Required for 'weekly'.")

    @model_validator(mode="after")
    def _validate_recurrence(self):
        # Shared validation with the create_reminder tool: weekly needs
        # valid weekdays; anything invalid is a 422, never a silent
        # default to another cadence. Normalised values are stored back
        # (daily/none record no days).
        from app.tools.reminders_tools import validate_recurrence

        rec, days = validate_recurrence(self.recurrence, self.recurrence_days)
        self.recurrence = rec
        self.recurrence_days = days
        return self


class ReminderResponse(BaseModel):
    """Reminder item representation."""
    id: str
    title: str
    due_time: str
    notes: Optional[str] = None
    completed: bool
    created_at: str
    completed_at: Optional[str] = None
    # Parsed due time (ISO-8601 UTC, Asia/Kolkata interpretation) or None
    # when the free-text due_time could not be parsed. Added in Piece 8.
    due_at: Optional[str] = None
    # Piece 25: recurrence cadence + weekly weekdays (Mon=0..Sun=6).
    # Old reminders without these fields load as one-time ("none", []).
    recurrence: str = "none"
    recurrence_days: List[int] = Field(default_factory=list)


# --- Piece 27 Schemas (Quick-action shortcuts) ---

class ShortcutCreateRequest(BaseModel):
    """Payload to create a quick-action shortcut: a short label plus the
    full prompt text it expands to."""
    label: str = Field(..., min_length=1, max_length=100, description="Short label shown on the shortcut chip.")
    prompt: str = Field(..., min_length=1, max_length=4000, description="Full prompt text the shortcut expands to.")

    @model_validator(mode="after")
    def _strip_and_reject_blank(self):
        # min_length=1 alone accepts whitespace-only strings; strip and
        # reject those too, so "" and "   " are both a 422, never a
        # stored blank shortcut. Stripped values are stored back.
        label = self.label.strip()
        prompt = self.prompt.strip()
        if not label:
            raise ValueError("Shortcut 'label' is required and must be non-empty.")
        if not prompt:
            raise ValueError("Shortcut 'prompt' is required and must be non-empty.")
        self.label = label
        self.prompt = prompt
        return self


class ShortcutResponse(BaseModel):
    """Shortcut item representation."""
    id: str
    label: str
    prompt: str
    created_at: str


class ShortcutDeleteResponse(BaseModel):
    """Result of deleting a shortcut."""
    deleted: bool
    id: str


# --- Piece 8 Schemas (Push Notifications) ---

class PushSubscriptionKeys(BaseModel):
    """Web Push subscription keys (public key material only — the VAPID
    private key never leaves the server). Fields are deliberately
    Optional so the endpoint can answer 400, not FastAPI's 422, for
    every invalid shape."""
    p256dh: Optional[str] = None
    auth: Optional[str] = None


class PushSubscribeRequest(BaseModel):
    """Payload to subscribe a browser/device to push notifications."""
    endpoint: Optional[str] = None
    keys: Optional[PushSubscriptionKeys] = None


class MemoryCreateRequest(BaseModel):
    """Payload to store or update user-approved memory."""
    key: str = Field(..., min_length=1, max_length=100, description="Memory key or category.")
    content: str = Field(..., min_length=1, max_length=2000, description="Information to remember.")


class MemoryResponse(BaseModel):
    """Memory item representation."""
    key: str
    content: str
    created_at: str
    updated_at: str


class MemoryStatusResponse(BaseModel):
    """Memory system status."""
    enabled: bool
    count: int


class MemoryToggleRequest(BaseModel):
    """Payload to toggle memory feature state."""
    enabled: bool


# --- Phase 5 Schemas ---

class DailyBriefingResponse(BaseModel):
    """Structured response for on-demand daily briefing."""
    briefing_type: str
    generated_at: str
    local_reminders: Dict[str, Any]
    local_notes: Dict[str, Any]
    web_overview: Optional[Dict[str, Any]] = None
    attribution: str
    formatting_instructions: str


# --- Phase 6 Schemas (Google OAuth, Gmail & Calendar) ---

class GoogleAuthUrlResponse(BaseModel):
    """Response containing Google OAuth authorization URL and state token."""
    auth_url: str
    state: str
    scopes: List[str]


class GoogleAuthStatusResponse(BaseModel):
    """Google OAuth connection status and storage backend metadata."""
    connected: bool
    account_email: Optional[str] = None
    scopes: List[str]
    storage_backend: str
    connected_at: Optional[str] = None
    read_only: bool = True


class GoogleDisconnectResponse(BaseModel):
    """Response from disconnecting and revoking Google OAuth account."""
    status: str
    message: str
    revoked_remotely: bool
    revocation_guide: str = (
        "Tokens have been deleted from local storage. To review or manually revoke Jarvis "
        "permissions from your Google Account at any time, visit: https://myaccount.google.com/permissions"
    )


class GmailListResponse(BaseModel):
    """Response from listing recent Gmail messages."""
    count: int
    messages: List[Dict[str, Any]]
    filter_query: Optional[str] = None
    read_only: bool = True


class GmailSummarizeRequest(BaseModel):
    """Request payload to summarize Gmail messages."""
    message_ids: Optional[List[str]] = None
    max_results: int = 3
    query: Optional[str] = None
    custom_instructions: Optional[str] = None


class GmailSummarizeResponse(BaseModel):
    """Response containing Gemini summary of email messages."""
    count: int
    summary: str
    analyzed_messages: Optional[List[Dict[str, Any]]] = None
    disclosure: str
    read_only: bool = True


class CalendarListResponse(BaseModel):
    """Response from listing Google Calendar events."""
    count: int
    events: List[Dict[str, Any]]
    time_min: str
    time_max: str
    read_only: bool = True


class CalendarSummarizeRequest(BaseModel):
    """Request payload to summarize calendar events for a date range."""
    time_min: Optional[str] = None
    time_max: Optional[str] = None
    calendar_id: str = "primary"


class CalendarSummarizeResponse(BaseModel):
    """Response containing Gemini summary of calendar events."""
    count: int
    summary: str
    disclosure: str
    time_min: Optional[str] = None
    time_max: Optional[str] = None
    read_only: bool = True


# --- Phase 8 Schemas (Limited Browser Automation) ---

class ApprovedDomainsResponse(BaseModel):
    """List of user-approved domains for browser automation."""
    approved_domains: List[str]


class ApproveDomainRequest(BaseModel):
    """Request payload to add a domain to the user-approved list."""
    domain: str = Field(..., min_length=3, max_length=150, description="Domain to approve, e.g. 'wikipedia.org'.")


class BrowserPlanActionRequest(BaseModel):
    """Payload to validate and plan a low-risk browser action."""
    action_type: str = Field(..., description="'navigate', 'read_page', or 'fill_field'")
    approved_domain: str = Field(..., description="The user-approved domain.")
    url: Optional[str] = Field(None, description="Target URL for navigation or reading.")
    selector: Optional[str] = Field(None, description="CSS selector for target field.")
    value: Optional[str] = Field(None, description="Non-sensitive value to fill.")
    field_description: Optional[str] = Field(None, description="Human description of target field.")


class BrowserPlanActionResponse(BaseModel):
    """Response from planning a browser action with safety validation & confirmation."""
    allowed: bool
    action_type: str
    approved_domain: str
    requires_confirmation: bool
    confirmation_id: Optional[str] = None
    description: Optional[str] = None
    warning: Optional[str] = None
    error: Optional[str] = None


# --- Phase 9 Schemas (User Data Controls, Backup & Recovery) ---

class DataLocationsResponse(BaseModel):
    """Information on local filesystem data storage locations."""
    locations: Dict[str, Any]
    oauth_storage: Dict[str, Any]
    disclosure: str


class DataExportResponse(BaseModel):
    """User data export containing notes, reminders, and memories."""
    export_format_version: str
    exported_at: str
    app_version: str
    data: Dict[str, Any]
    summary: Dict[str, int]
    privacy_notice: str


class DataClearRequest(BaseModel):
    """Payload to confirm clearing all local user data."""
    confirm: bool = Field(..., description="Must be true to authorize deletion.")
    confirmation_text: str = Field(..., description="Must exactly match 'DELETE ALL DATA'.")


class DataClearResponse(BaseModel):
    """Response confirming deletion of user data."""
    status: str
    message: str
    deleted_items: Dict[str, int]
    timestamp: str


class BackupCreateRequest(BaseModel):
    """Optional payload to create a named local backup."""
    backup_name: Optional[str] = Field(None, max_length=50, description="Optional custom name for backup file.")


class BackupCreateResponse(BaseModel):
    """Response confirming backup creation with integrity checksum."""
    status: str
    backup_filename: str
    backup_path: str
    created_at: str
    checksum: str
    summary: Dict[str, int]


class BackupRestoreRequest(BaseModel):
    """Payload to restore data from a validated local backup."""
    backup_filename: str = Field(..., description="Name of the backup file in backups/ to restore.")
    confirm_overwrite: bool = Field(False, description="Must be true to authorize overwriting existing local data.")


class BackupRestoreResponse(BaseModel):
    """Response confirming restoration of data from backup."""
    status: str
    message: str
    restored_items: Dict[str, int]
    timestamp: str


class BackupListResponse(BaseModel):
    """List of all local backup files with verification status."""
    count: int
    backups: List[Dict[str, Any]]


# --- Phase 11 Schemas (Tailscale Phone-to-Laptop Control) ---

class PairingGenerateResponse(BaseModel):
    """Response containing newly generated one-time pairing code for remote device pairing."""
    pairing_code: str
    expires_in_seconds: int
    instructions: str


class PairingExchangeRequest(BaseModel):
    """Request payload from remote client exchanging one-time pairing code for in-memory session token."""
    pairing_code: str = Field(..., min_length=4, max_length=16)


class PairingExchangeResponse(BaseModel):
    """Response containing in-memory session token for authenticated remote calls."""
    session_token: str
    expires_in_seconds: int
    token_type: str = "Bearer"


class SessionStatusResponse(BaseModel):
    """Response verifying whether the currently held session token is active."""
    valid: bool
    expires_in_seconds: Optional[int] = None
    detail: Optional[str] = None


class SessionRevokeResponse(BaseModel):
    """Response from revoking an active session token upon user disconnect."""
    revoked: bool
    message: str


class RemoteStopResponse(BaseModel):
    """Response from halting active tasks via remote stop control."""
    stopped: bool
    message: str







# --- Phase 12 Schemas (Google sign-in, BYOK key) ---

class ApiKeyRequest(BaseModel):
    """Payload carrying the user's own Gemini API key (BYOK)."""
    api_key: str = Field(..., min_length=10, max_length=200, description="The user's own Gemini API key from Google AI Studio.")


class KeyStatusResponse(BaseModel):
    """Public status of the user's saved Gemini key. Never contains the key."""
    has_key: bool
    hint: Optional[str] = None
    created_at: Optional[str] = None
    valid: Optional[bool] = None


# --- Universal Phase 1 Schemas (Paired devices + device commands) ---

class DevicePairingCodeResponse(BaseModel):
    """A fresh one-time 6-digit pairing code for the Companion."""
    pairing_code: str
    expires_in_seconds: int = 300


class DevicePairExchangeRequest(BaseModel):
    """Bridge exchanging a pairing code for a device secret (public)."""
    pairing_code: str = Field(..., min_length=6, max_length=6, description="6-digit pairing code from the Companion.")
    name: str = Field(..., min_length=1, max_length=100, description="Device name, e.g. 'Shaurya's Laptop'.")
    device_type: str = Field(..., description="'laptop', 'phone', 'tablet', or 'other'.")
    platform: Optional[str] = Field(None, max_length=100, description="OS/platform, e.g. 'Windows 11'.")
    app_version: Optional[str] = Field(None, max_length=50, description="Bridge app version.")


class DevicePairExchangeResponse(BaseModel):
    """A newly paired device. device_secret is shown exactly once."""
    device_id: str
    name: str
    device_type: str
    status: str = "pending"
    device_secret: str
    created_at: Optional[str] = None


class DeviceLinkRequest(BaseModel):
    """A signed-in Companion linking THIS browser as a device, using a
    lock-and-key code generated on another device of the same user."""
    pairing_code: str = Field(..., min_length=6, max_length=6, description="6-digit code shown on the other device.")
    name: str = Field(..., min_length=1, max_length=100, description="This device's name, e.g. 'My Laptop'.")
    device_type: str = Field(..., description="'laptop', 'phone', 'tablet', or 'other'.")
    platform: Optional[str] = Field(None, max_length=100, description="This browser's platform, e.g. 'Windows'.")


class DeviceLinkResponse(BaseModel):
    """This browser linked as a device. device_secret is shown exactly
    once — the Companion stores it locally to poll for relayed commands.
    The device starts 'pending' until approved on the other device."""
    device_id: str
    name: str
    device_type: str
    status: str = "pending"
    device_secret: str
    created_at: Optional[str] = None


class DeviceResponse(BaseModel):
    """A paired device (public fields only — never the secret or its hash)."""
    device_id: str
    name: str
    device_type: str
    platform: Optional[str] = None
    app_version: Optional[str] = None
    status: str
    token_hint: Optional[str] = None
    last_seen_at: Optional[str] = None
    created_at: Optional[str] = None
    # Piece 4: last bridge-reported live status (None until first report).
    live_status: Optional[Dict[str, Any]] = None
    live_updated_at: Optional[str] = None


class DeviceCommandCreateRequest(BaseModel):
    """Enqueue a command for one of the caller's approved devices."""
    device_id: str = Field(..., description="Target device id.")
    command_type: str = Field(..., description="One of the Phase 1 allowlisted command types.")
    arguments: Dict[str, Any] = Field(default_factory=dict, description="Command arguments (validated server-side).")


class DeviceCommandSendRequest(BaseModel):
    """A device (bridge) addressing a command to a linked Companion of
    the same user. Exactly one of device_id / device_name is required;
    fields are Optional so a missing/extra pair answers 400, not 422."""
    device_id: Optional[str] = Field(None, description="Target Companion device id.")
    device_name: Optional[str] = Field(None, description="Target Companion device name (exact match).")
    command_type: str = Field(..., description="One of the phone allowlisted command types.")
    arguments: Dict[str, Any] = Field(default_factory=dict, description="Command arguments (validated server-side).")


class DeviceCommandResponse(BaseModel):
    """A device command (list/create shape)."""
    command_id: str
    device_id: str
    command_type: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    status: str
    requires_confirmation: bool
    created_at: Optional[str] = None
    expires_at: Optional[str] = None


class DeviceCommandDetailResponse(DeviceCommandResponse):
    """A device command with delivery/result detail."""
    result_output: Optional[str] = None
    result_error: Optional[str] = None
    delivered_at: Optional[str] = None
    completed_at: Optional[str] = None
    updated_at: Optional[str] = None


class DeviceCommandConfirmRequest(BaseModel):
    """Approve (queue) or deny one pending_confirmation command."""
    approve: bool = Field(..., description="True to queue the command, False to deny it.")


class DeviceCommandResultRequest(BaseModel):
    """A bridge reporting the outcome of a delivered command."""
    status: str = Field(..., pattern=r"^(succeeded|failed)$")
    output: Optional[str] = Field(None, max_length=20000, description="Short result output (truncated to 4096 chars).")
    error: Optional[str] = Field(None, max_length=20000, description="Short error text (truncated to 4096 chars).")


class DeviceCommandResultResponse(BaseModel):
    """Acknowledgement of a reported command result."""
    command_id: str
    status: str


class PendingDeviceCommand(BaseModel):
    """One command claimed by a polling bridge."""
    command_id: str
    command_type: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    enqueued_at: Optional[str] = None


class PendingDeviceCommandsResponse(BaseModel):
    """Commands claimed by this poll (max 10, oldest first)."""
    commands: List[PendingDeviceCommand] = Field(default_factory=list)


class DeviceHeartbeatResponse(BaseModel):
    """Bridge heartbeat acknowledgement."""
    last_seen_at: Optional[str] = None


class NoteListItem(BaseModel):
    """One note for the Library view (read-only via API)."""
    filename: str
    title: str
    content: str = ""
    modified_at: Optional[str] = None


# --- Piece 4 Schemas (Connectors catalogue + Google Workspace + live status) ---

class ConnectorCatalogItem(BaseModel):
    """One Connectors catalogue entry with the caller's live status."""
    id: str
    name: str
    category: str
    provider: str  # "google" | "device" | "coming_soon"
    status: str  # "connected" | "available" | "coming_soon"
    description: str = ""
    permission: str = ""
    account_email: Optional[str] = None
    missing_scopes: List[str] = Field(default_factory=list)
    connect_url: Optional[str] = None


class ConnectorsCatalogResponse(BaseModel):
    """The full catalogue + counts."""
    connectors: List[ConnectorCatalogItem] = Field(default_factory=list)
    counts: Dict[str, int] = Field(default_factory=dict)


class DriveFileItem(BaseModel):
    """One Drive file (read-only listing)."""
    id: str
    name: Optional[str] = None
    mime_type: Optional[str] = None
    modified_time: Optional[str] = None
    size_bytes: Optional[int] = None


class DriveFilesResponse(BaseModel):
    """Recently modified Drive files."""
    count: int
    files: List[DriveFileItem] = Field(default_factory=list)
    read_only: bool = True


class GoogleDocResponse(BaseModel):
    """A Google Doc as plain text."""
    doc_id: str
    title: Optional[str] = None
    text: str = ""
    read_only: bool = True


class GoogleSheetResponse(BaseModel):
    """A Google Sheet's values."""
    sheet_id: str
    title: Optional[str] = None
    range: Optional[str] = None
    values: List[List[str]] = Field(default_factory=list)
    read_only: bool = True


class GoogleSlidesResponse(BaseModel):
    """A Google Slides deck as plain text."""
    presentation_id: str
    title: Optional[str] = None
    text: str = ""
    read_only: bool = True


class GoogleContactItem(BaseModel):
    """One Google contact."""
    name: Optional[str] = None
    email: Optional[str] = None


class GoogleContactsResponse(BaseModel):
    """The caller's Google contacts."""
    count: int
    contacts: List[GoogleContactItem] = Field(default_factory=list)
    read_only: bool = True


class GoogleTaskItem(BaseModel):
    """One Google Task."""
    title: Optional[str] = None
    due: Optional[str] = None
    status: Optional[str] = None
    list: Optional[str] = None


class GoogleTasksResponse(BaseModel):
    """The caller's Google Tasks."""
    count: int
    tasks: List[GoogleTaskItem] = Field(default_factory=list)
    read_only: bool = True


class GoogleFormItem(BaseModel):
    """One Google Form."""
    id: str
    name: Optional[str] = None
    modified_time: Optional[str] = None


class GoogleFormsResponse(BaseModel):
    """The caller's Google Forms."""
    count: int
    forms: List[GoogleFormItem] = Field(default_factory=list)
    read_only: bool = True


class DeviceLiveStatusResponse(BaseModel):
    """One device's live status as last reported by its bridge."""
    device_id: str
    name: str
    status: str
    last_seen_at: Optional[str] = None
    live_status: Optional[Dict[str, Any]] = None
    live_updated_at: Optional[str] = None
    live_age_seconds: Optional[int] = None


class DeviceStatusReportResponse(BaseModel):
    """Acknowledgement of a bridge live-status report."""
    status: str = "ok"
    device_id: str
    received_at: str

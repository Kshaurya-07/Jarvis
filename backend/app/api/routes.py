import datetime
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse

from app import __version__
from app.api.schemas import (
    ChatRequest,
    ChatResponse,
    ChatHistorySearchResponse,
    HealthResponse,
    ToolInfo,
    ToolExecutionInfo,
    ConfirmationRequest,
    ConfirmationResponse,
    PendingActionInfo,
    PageReadRequest,
    PageReadResponse,
    ExtensionTokenCreateRequest,
    ExtensionTokenCreateResponse,
    ExtensionTokenInfo,
    ExtensionTokenListResponse,
    ExtensionTokenDeleteResponse,
    ReminderCreateRequest,
    ReminderResponse,
    ShortcutCreateRequest,
    ShortcutResponse,
    ShortcutDeleteResponse,
    PushSubscribeRequest,
    MemoryCreateRequest,
    MemoryResponse,
    MemoryStatusResponse,
    MemoryToggleRequest,
    GoogleAuthUrlResponse,
    GoogleAuthStatusResponse,
    GoogleDisconnectResponse,
    GmailListResponse,
    GmailSummarizeRequest,
    GmailSummarizeResponse,
    CalendarListResponse,
    CalendarSummarizeRequest,
    CalendarSummarizeResponse,
    ApprovedDomainsResponse,
    ApproveDomainRequest,
    BrowserPlanActionRequest,
    BrowserPlanActionResponse,
    DataLocationsResponse,
    DataExportResponse,
    DataClearRequest,
    DataClearResponse,
    BackupCreateRequest,
    BackupCreateResponse,
    BackupRestoreRequest,
    BackupRestoreResponse,
    BackupListResponse,
    PairingGenerateResponse,
    PairingExchangeRequest,
    PairingExchangeResponse,
    SessionStatusResponse,
    SessionRevokeResponse,
    RemoteStopResponse,
    ApiKeyRequest,
    KeyStatusResponse,
    DevicePairingCodeResponse,
    DevicePairExchangeRequest,
    DevicePairExchangeResponse,
    DeviceLinkRequest,
    DeviceLinkResponse,
    DeviceResponse,
    DeviceCommandCreateRequest,
    DeviceCommandResponse,
    DeviceCommandDetailResponse,
    DeviceCommandConfirmRequest,
    DeviceCommandResultRequest,
    DeviceCommandResultResponse,
    DeviceCommandSendRequest,
    PendingDeviceCommandsResponse,
    DeviceHeartbeatResponse,
    NoteListItem,
    ConnectorCatalogItem,
    ConnectorsCatalogResponse,
    DriveFilesResponse,
    GoogleDocResponse,
    GoogleSheetResponse,
    GoogleSlidesResponse,
    GoogleContactsResponse,
    GoogleTasksResponse,
    GoogleFormsResponse,
    DeviceLiveStatusResponse,
    DeviceStatusReportResponse,
)
from app.core.byok import (
    ByokError,
    delete_user_key,
    key_status,
    store_user_key,
    validate_user_key,
)
from app.core.config import settings
from app.core.confirmation import confirmation_manager
from app.core.data_manager import user_data_manager
from app.core.session import (
    create_oauth_state_token,
    create_session_token,
    verify_oauth_state_token,
    verify_session_token,
)
from app.core.store import get_user_store, memory_enabled_for, set_memory_enabled
from app.core.user_context import LOCAL_OWNER, UserIdentity, set_current_user
from app.core.rate_limiter import (
    auth_rate_limiter,
    device_auth_rate_limiter,
    device_pairing_rate_limiter,
    get_client_ip,
)
from app.core.devices import (
    COMPANION_APP_VERSION,
    DEVICE_COMMAND_ALLOWLIST,
    DEVICE_TYPES,
    PHONE_COMMAND_ALLOWLIST,
    DeviceIdentity,
    generate_device_secret,
    hash_device_secret,
    hash_pairing_code,
    requires_confirmation_for,
    require_device,
    sanitize_live_status,
    target_kind_for_device,
    token_hint_for_secret,
    validate_device_command_args,
    validate_phone_command_args,
    LIVE_STATUS_MAX_JSON_BYTES,
)
from app.core.remote_auth import remote_session_manager
from app.core.extension_tokens import (
    EXTENSION_TOKEN_PREFIX,
    issue_extension_token,
    list_extension_tokens,
    revoke_extension_token,
    verify_extension_token,
)
from app.core.browser_automation import (
    browser_manager,
    validate_approved_url,
    is_sensitive_field,
    check_forbidden_action,
    BrowserSecurityViolation,
    DomainSecurityViolation,
)
from app.core.google_auth import (
    google_auth_manager,
    GoogleConfigError,
    GoogleAuthError,
)
from app.core.logger import action_logger, ActionLogEntry
from app.services.agent_service import agent_service
from app.services.extension_service import extension_service
from app.tools.capabilities import tool_category, tool_requires
from app.tools.registry import tool_registry
from app.tools.reminders_tools import delete_reminder
from app.tools.memory_tools import detect_sensitive_data
from app.tools.briefing_tools import build_daily_briefing
from app.tools.gmail_tools import list_gmail_messages, summarize_gmail_messages
from app.tools.calendar_tools import list_calendar_events, summarize_calendar_events
from app.core.connectors_catalog import build_catalog, catalog_counts
from app.core.push_notifications import (
    DeadSubscriptionError,
    add_subscription,
    briefing_notifications_enabled,
    check_due_reminders,
    check_test_throttle,
    format_briefing_push_body,
    last_briefing_sent_date,
    list_subscriptions,
    mark_briefing_sent,
    remove_all_subscriptions,
    remove_subscription,
    send_briefing_notification,
    send_push,
    set_briefing_notifications_enabled,
    sweep_daily_briefings_for_opted_in_users,
    sweep_due_reminders_for_all_subscribed_users,
    today_kolkata_date,
    valid_cron_token,
    vapid_configured,
)
from app.tools.google_workspace_tools import (
    list_drive_files,
    list_google_contacts,
    list_google_forms,
    list_google_tasks,
    read_google_doc,
    read_google_sheet,
    read_google_slides,
)

def extract_token_from_request(request: Request) -> Optional[str]:
    """Extract session token from Authorization: Bearer <token> or X-Session-Token header."""
    auth_header = request.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    x_token = request.headers.get("x-session-token")
    if x_token:
        return x_token.strip()
    return None


def is_remote_request(request: Request) -> bool:
    """
    Determine whether a request originates from a remote client.
    Evaluates:
    1. Origin header (e.g. Vercel hosted PWA origin)
    2. Host header (e.g. *.ts.net Tailscale Serve proxy)
    3. Client IP (non-loopback network address)
    """
    origin = request.headers.get("origin")
    if origin:
        clean_origin = origin.strip().rstrip("/")
        if not (
            clean_origin.startswith("http://localhost")
            or clean_origin.startswith("http://127.0.0.1")
            or clean_origin.startswith("chrome-extension://")
        ):
            return True

    host = request.headers.get("host")
    if host:
        from app.main import TAILSCALE_HOST_REGEX
        if TAILSCALE_HOST_REGEX.match(host.strip()):
            return True

    if request.client and request.client.host:
        if request.client.host not in ("127.0.0.1", "::1", "localhost", "testclient"):
            return True

    return False


async def require_remote_session(request: Request) -> Optional[str]:
    """
    FastAPI dependency: Enforces valid in-memory session token for any remote requests.
    Direct local loopback calls without remote origin pass through (preserving local extension & tests).
    """
    token = extract_token_from_request(request)

    # If a token is provided (even locally), validate it
    if token:
        is_valid, reason = remote_session_manager.validate_session_token(token)
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Remote authentication failed: {reason}",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return token

    # If no token is provided, verify whether this request is remote
    if is_remote_request(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=(
                "Remote authentication required: A valid in-memory session token "
                "must be provided in Authorization: Bearer <token> or X-Session-Token header."
            ),
            headers={"WWW-Authenticate": "Bearer"},
        )

    return None


def _user_from_request(request: Request) -> Optional[UserIdentity]:
    """Resolve the signed-in Google user from a session JWT (cookie or
    Bearer header). Returns None when no valid session is presented."""
    token = extract_token_from_request(request)
    if token:
        user = verify_session_token(token)
        if user:
            return user
    cookie = request.cookies.get("jarvis_session")
    if cookie:
        user = verify_session_token(cookie)
        if user:
            return user
    return None


def _presented_invalid_token(request: Request) -> bool:
    """True when a token/cookie was presented but did not verify."""
    if extract_token_from_request(request) or request.cookies.get("jarvis_session"):
        return _user_from_request(request) is None
    return False


async def require_user(request: Request) -> UserIdentity:
    """
    FastAPI dependency: the caller of every AI/data endpoint.

    Cloud-first auth (Phase 12):
    1. Valid Google session JWT (cookie or Authorization: Bearer) -> that user.
    2. In LOCAL mode only: a valid Tailscale remote-session token, or a
       direct loopback request, -> the local owner (historical behaviour,
       keeps local dev and the existing test suite working).
    3. Otherwise -> 401. In CLOUD_MODE=true (Vercel) there is no step 2:
       unauthenticated requests to AI/data endpoints always 401.
    """
    user = _user_from_request(request)
    if user:
        set_current_user(user)
        return user
    if not settings.CLOUD_MODE:
        # Local mode: a valid Tailscale remote-session token also authenticates
        # (as the laptop owner). This check must come before the
        # invalid-token rejection below — a remote token is not a JWT.
        token = extract_token_from_request(request)
        if token:
            is_valid, _reason = remote_session_manager.validate_session_token(token)
            if is_valid:
                set_current_user(LOCAL_OWNER)
                return LOCAL_OWNER
        if not is_remote_request(request):
            set_current_user(LOCAL_OWNER)
            return LOCAL_OWNER
    if _presented_invalid_token(request):
        presented = extract_token_from_request(request) or ""
        if presented.count(".") == 2:
            detail = "Invalid or expired session. Please sign in with Google again."
        else:
            # Opaque token (e.g. a stale Tailscale pairing token).
            detail = "Remote authentication failed: invalid or expired session token."
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
            headers={"WWW-Authenticate": "Bearer"},
        )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=(
            "Sign-in required: please sign in with Google in the Jarvis app "
            "to use Jarvis. No laptop or local setup is needed."
        ),
        headers={"WWW-Authenticate": "Bearer"},
    )


async def require_extension_user(request: Request) -> UserIdentity:
    """
    FastAPI dependency: the caller of the five browser-extension
    endpoints (Piece 20). Accepts, in order:

    1. A valid Google session JWT (cookie or Authorization: Bearer) ->
       that user, exactly like ``require_user``. The signed-in Companion
       keeps working on these endpoints unchanged.
    2. A Bearer token with the ``exttok_`` prefix -> the extension-token
       owner (a namespace-only identity; the Google ``sub`` cannot be
       recovered from the namespace hash). The extension popup runs on a
       ``chrome-extension://`` origin, where the SameSite=Lax session
       cookie is never sent, so this is the extension's only auth path.
    3. Nothing else. A device secret, cron token, or Tailscale token
       presented here is a 401 — never accepted, and never passed on to
       ``require_user``'s local-mode fallbacks.
    4. No token presented at all -> ``require_user`` (loopback local
       owner in local mode, 401 in CLOUD_MODE).
    """
    user = _user_from_request(request)
    if user:
        set_current_user(user)
        return user
    presented = extract_token_from_request(request)
    if presented:
        if presented.startswith(EXTENSION_TOKEN_PREFIX):
            ext_user = verify_extension_token(presented)
            if ext_user is not None:
                set_current_user(ext_user)
                # A namespace-only identity satisfies every attribute the
                # extension endpoints use (.namespace, .email, .name,
                # .is_local_owner); confirmation scoping degrades to
                # unscoped, as for legacy/local actions (see
                # app/core/confirmation.py).
                return ext_user  # type: ignore[return-value]
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or revoked extension token.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if presented.count(".") == 2:
            detail = "Invalid or expired session. Please sign in with Google again."
        else:
            # Opaque token (device secret, cron token, Tailscale token).
            detail = "Remote authentication failed: invalid or expired session token."
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await require_user(request)


# Auth policy (Phase 12, cloud-first): every endpoint in this router
# requires a signed-in user (Depends(require_user)), except /health, the
# pairing endpoints, and the login flow itself (/auth/login,
# /auth/login/callback), which are public by design. In local mode the
# "user" is the laptop owner for loopback requests, preserving local use
# and the existing test suite.
router = APIRouter()


@router.get("/health", response_model=HealthResponse, tags=["System"])
async def health_check() -> HealthResponse:
    """System health-check verifying server readiness and active tools.

    The response intentionally contains no filesystem paths: /health is
    public, so absolute workspace/notes/screenshots directories are not
    disclosed to unauthenticated callers.
    """
    tools = [t.name for t in tool_registry.get_all_tools()]
    if settings.CLOUD_MODE:
        # Public endpoint: never leak per-user counts or the owner's
        # single-account Gmail connection state in cloud mode.
        rem_count = 0
        mem_count = 0
        google_connected = False
    else:
        store = get_user_store()
        rem_count = len(store.list_reminders(LOCAL_OWNER, include_completed=True))
        mem_count = len(store.list_memories(LOCAL_OWNER))
        google_connected = google_auth_manager.is_connected()
    search_ready = bool(settings.SEARCH_API_KEY and settings.SEARCH_API_KEY.strip() not in ("", "your_search_api_key_here"))
    return HealthResponse(
        status="ok",
        version=__version__,
        gemini_configured=False,  # BYOK: readiness is per-user, see /api/auth/key/status
        # Boolean only: never expose the fallback model name (or any key).
        gemini_fallback_configured=bool(
            settings.GEMINI_FALLBACK_MODEL and settings.GEMINI_FALLBACK_MODEL.strip()
        ),
        search_configured=search_ready,
        search_provider=settings.SEARCH_PROVIDER,
        platform=sys.platform,
        reminders_count=rem_count,
        memories_count=mem_count,
        memory_enabled=settings.MEMORY_ENABLED,
        google_connected=google_connected,
        active_tools=tools,
    )


def _require_local_pairing() -> None:
    """Remote pairing is a local-mode feature: pairing codes and session
    tokens live only in the laptop's memory, which does not exist (and
    does not persist) on Vercel. In cloud mode these endpoints are
    unavailable, not broken — 503 says so plainly."""
    if settings.CLOUD_MODE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Remote pairing is local mode only: pairing codes and session "
                "tokens live in the laptop's memory. In cloud mode, sign in "
                "with Google instead — no pairing is needed."
            ),
        )


# --- Phase 11 Remote Pairing & Control Endpoints (Tailscale Private Connection) ---

@router.post("/remote/pair/generate", response_model=PairingGenerateResponse, tags=["Remote Pairing"])
async def generate_pairing_code_endpoint(request: Request) -> PairingGenerateResponse:
    """
    Generate a 6-digit one-time remote pairing code.
    STRICT SECURITY: Can only be called from loopback/localhost directly on the laptop.
    Rejects remote calls to prevent attackers from generating codes remotely.
    """
    _require_local_pairing()
    if is_remote_request(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Pairing codes can only be generated directly on the local laptop."
        )
    code = remote_session_manager.generate_pairing_code()
    return PairingGenerateResponse(
        pairing_code=code,
        expires_in_seconds=settings.REMOTE_PAIRING_CODE_TIMEOUT_SECONDS,
        instructions="Enter this 6-digit code in the hosted Jarvis PWA on your phone within 5 minutes."
    )


@router.post("/remote/pair/exchange", response_model=PairingExchangeResponse, tags=["Remote Pairing"])
async def exchange_pairing_code_endpoint(req: PairingExchangeRequest, request: Request) -> PairingExchangeResponse:
    """
    Exchange a one-time pairing code for an in-memory revocable session token.
    Enforces rate limits, single-use, and expiration.
    """
    _require_local_pairing()
    client_ip = get_client_ip(request)
    session = remote_session_manager.exchange_pairing_code(req.pairing_code, client_ip)
    expires_in = max(1, int(session.expires_at - time.time()))
    return PairingExchangeResponse(
        session_token=session.token,
        expires_in_seconds=expires_in,
        token_type="Bearer"
    )


@router.get("/remote/session/status", response_model=SessionStatusResponse, tags=["Remote Pairing"])
async def session_status_endpoint(request: Request) -> SessionStatusResponse:
    """Check whether the provided session token is currently valid."""
    _require_local_pairing()
    token = extract_token_from_request(request)
    if not token:
        return SessionStatusResponse(valid=False, detail="No session token provided.")
    is_valid, reason = remote_session_manager.validate_session_token(token)
    if not is_valid:
        return SessionStatusResponse(valid=False, detail=reason)
    session = remote_session_manager.get_session(token)
    expires_in = max(0, int(session.expires_at - time.time())) if session else 0
    return SessionStatusResponse(valid=True, expires_in_seconds=expires_in)


@router.post("/remote/session/revoke", response_model=SessionRevokeResponse, tags=["Remote Pairing"])
async def session_revoke_endpoint(request: Request, _auth: Optional[str] = Depends(require_remote_session)) -> SessionRevokeResponse:
    """Revoke the current session token upon user disconnect."""
    _require_local_pairing()
    token = extract_token_from_request(request)
    if not token:
        return SessionRevokeResponse(revoked=False, message="No token provided to revoke.")
    success = remote_session_manager.revoke_session(token)
    return SessionRevokeResponse(
        revoked=success,
        message="Session revoked successfully. Device disconnected." if success else "Session not found."
    )


@router.post("/remote/stop", response_model=RemoteStopResponse, tags=["Remote Control"])
async def remote_stop_endpoint(
    request: Request,
    user: UserIdentity = Depends(require_user)
) -> RemoteStopResponse:
    """Halt any in-flight active assistant tasks or operations.

    Honest answer: there is no mechanism to cancel an in-flight Gemini
    call in this deployment, so Stop is not supported — this endpoint
    reports that instead of claiming a successful abort.
    """
    return RemoteStopResponse(
        stopped=False,
        message="Stop is not supported in this deployment: in-flight requests cannot be cancelled.",
    )


@router.post("/chat", response_model=ChatResponse, tags=["Agent"])
async def chat_endpoint(
    request: ChatRequest,
    user: UserIdentity = Depends(require_user)
) -> ChatResponse:
    """
    Accepts a user message, delegates to the Gemini-powered agent,
    executes approved tools safely, and returns the response.
    """
    if len(request.message) > settings.MAX_REQUEST_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Message exceeds maximum length of {settings.MAX_REQUEST_LENGTH} characters.",
        )

    response = await agent_service.chat(request.message, user=user)

    tool_infos = [
        ToolExecutionInfo(
            tool_name=t.tool_name,
            arguments=t.arguments,
            success=t.success,
            output=t.output,
            error=t.error,
        )
        for t in response.tools_executed
    ]

    body = ChatResponse(
        reply=response.message,
        tools_executed=tool_infos,
        success=response.success,
        error=response.error,
    )
    # Failures that are the caller's problem get real HTTP statuses while
    # keeping the success:false body for the UI: 400 when the user has no
    # Gemini key saved, 429 when they hit their usage cap. Transient
    # Gemini errors stay 200 with success:false, as before.
    if not response.success and response.error in ("no_user_gemini_key", "rate_limited"):
        from fastapi.responses import JSONResponse

        status_code = (
            status.HTTP_400_BAD_REQUEST
            if response.error == "no_user_gemini_key"
            else status.HTTP_429_TOO_MANY_REQUESTS
        )
        headers = {"Retry-After": "3600"} if response.error == "rate_limited" else None
        return JSONResponse(status_code=status_code, content=body.model_dump(), headers=headers)
    return body


@router.post("/chat/stream", tags=["Agent"])
async def chat_stream_endpoint(
    request: ChatRequest,
    user: UserIdentity = Depends(require_user),
) -> StreamingResponse:
    """
    Stream a chat reply as server-sent events (Piece 17).

    Same agent as POST /api/chat, but the reply arrives incrementally:
    ``meta`` (fast_path flag), ``text`` chunks, ``tool_call`` /
    ``tool_result`` pairs for tool turns, then terminal ``done`` — or a
    terminal ``error`` event when the request fails. Each event is one
    SSE frame: ``event: <type>\\ndata: <json>\\n\\n``. The non-streaming
    POST /api/chat is untouched and keeps working exactly as before.
    """
    if len(request.message) > settings.MAX_REQUEST_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Message exceeds maximum length of {settings.MAX_REQUEST_LENGTH} characters.",
        )

    async def _event_stream():
        async for event in agent_service.chat_stream(request.message, user=user):
            payload = json.dumps(event["data"])
            yield f"event: {event['event']}\ndata: {payload}\n\n"

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/tools", response_model=List[ToolInfo], tags=["Tools"])
async def list_tools(user: UserIdentity = Depends(require_user)) -> List[ToolInfo]:
    """Returns all currently active and approved tools.

    Piece 24 (Companion "Capabilities" view): each entry also carries
    ``category`` and ``requires``, derived from the live registry at
    request time by ``app.tools.capabilities`` — never a hardcoded list,
    so the view always matches what the chat actually registers. The
    ~278 "Coming soon" Connectors catalogue apps are not tools and do
    not appear here.
    """
    return [
        ToolInfo(
            name=t.name,
            description=t.description,
            parameters=t.parameters,
            category=tool_category(t),
            requires=tool_requires(t),
        )
        for t in tool_registry.get_all_tools()
    ]


@router.get("/benchmarks", tags=["Benchmarks"])
async def get_benchmarks(user: UserIdentity = Depends(require_user)):
    """Serve the recorded Piece 22 agent-benchmark results.

    The numbers are recorded by the pytest benchmark runner
    (``backend/tests/test_agent_benchmarks.py``) and committed as
    ``backend/benchmarks/results.json``. This endpoint reads that file
    and returns its content as-is — nothing is recomputed per request.
    """
    results_path = Path(__file__).resolve().parents[2] / "benchmarks" / "results.json"
    if not results_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Benchmark results have not been recorded yet.",
        )
    try:
        return json.loads(results_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Recorded benchmark results are not valid JSON.",
        )


@router.get("/actions", response_model=List[ActionLogEntry], tags=["Audit"])
async def get_recent_actions(
    limit: int = 50,
    user: UserIdentity = Depends(require_user)
) -> List[ActionLogEntry]:
    """Returns recent tool actions from the in-memory audit log."""
    safe_limit = max(1, min(limit, 100))
    return action_logger.get_recent_actions(limit=safe_limit, user=user)


# --- Confirmation Management Endpoints ---

@router.get("/confirm/pending", response_model=List[PendingActionInfo], tags=["Confirmation"])
async def get_pending_confirmations(
    user: UserIdentity = Depends(require_extension_user)
) -> List[PendingActionInfo]:
    """List all actions currently waiting for explicit user confirmation.

    Piece 21: accepts the extension token as well as a Google session,
    so an extension-token holder can list their own namespace's pending
    actions — and only their own (see ConfirmationManager.list_pending).
    """
    pending = confirmation_manager.list_pending(user=user)
    return [
        PendingActionInfo(
            confirmation_id=p.confirmation_id,
            tool_name=p.tool_name,
            description=p.description,
            arguments=p.arguments,
            created_at=p.created_at,
            expires_at=p.expires_at,
            source=p.source,
        )
        for p in pending
    ]


@router.post("/confirm", response_model=ConfirmationResponse, tags=["Confirmation"])
async def confirm_action(
    req: ConfirmationRequest,
    request: Request,
    user: UserIdentity = Depends(require_extension_user)
) -> ConfirmationResponse:
    """
    Explicitly approve or deny a pending action requiring confirmation.
    If approved, executes the tool safely and returns the output.
    Rate-limited against brute-force token enumeration.
    """
    auth_rate_limiter.check_request(request)

    if not req.approve:
        denied = confirmation_manager.deny_action(req.confirmation_id, user=user)
        if denied:
            return ConfirmationResponse(
                success=True,
                message=f"Action '{req.confirmation_id}' has been denied and cancelled.",
            )
        else:
            auth_rate_limiter.record_failure(request)
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Pending action '{req.confirmation_id}' not found or already expired.",
            )

    # Approve
    action = confirmation_manager.confirm_action(req.confirmation_id, user=user)
    if not action:
        auth_rate_limiter.record_failure(request)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pending action '{req.confirmation_id}' not found or expired.",
        )

    # Execute tool with confirmed token
    execution_args = dict(action.arguments)
    execution_args["confirmation_id"] = req.confirmation_id

    result = tool_registry.execute_tool(action.tool_name, execution_args, user=user)

    return ConfirmationResponse(
        success=result.success,
        message=f"Action '{action.tool_name}' executed: {'Success' if result.success else 'Failed'}.",
        tool_result=result.to_dict(),
    )


# --- Extension Endpoints ---

@router.post("/extension/read-page", response_model=PageReadResponse, tags=["Extension"])
async def read_page_endpoint(req: PageReadRequest, user: UserIdentity = Depends(require_extension_user)) -> PageReadResponse:
    """
    Endpoint for Jarvis Chrome extension.
    Accepts visible text extracted from user-selected active tab, analyzes with Gemini,
    and returns a grounded summary or practice quiz study assistance.
    """
    if len(req.page_text) > settings.MAX_PAGE_TEXT_CHARS:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Page text exceeds limit of {settings.MAX_PAGE_TEXT_CHARS} characters.",
        )

    result = await extension_service.analyze_page(
        url=req.url,
        title=req.title,
        page_text=req.page_text,
        question=req.question,
        mode=req.mode,
        user=user,
    )

    return PageReadResponse(
        reply=result.reply,
        mode=result.mode,
        disclosure=result.disclosure,
        chars_processed=result.chars_processed,
        success=result.success,
        error=result.error,
    )


# --- Extension Token Management (Piece 20) ---
# Signed-in Companion user ONLY (require_user): the extension itself
# never manages tokens — it only presents one. The token value is
# returned ONLY by the issue endpoint, once; list/revoke never expose
# token values or hashes.

@router.post("/extension/tokens", response_model=ExtensionTokenCreateResponse, status_code=status.HTTP_201_CREATED, tags=["Extension"])
async def create_extension_token_endpoint(
    req: ExtensionTokenCreateRequest, user: UserIdentity = Depends(require_user)
) -> ExtensionTokenCreateResponse:
    """Issue a browser-extension token for the signed-in user.

    The token value is returned ONLY here, once — show it to the user
    and never store or log it. 400 when the 5-token cap is hit.
    """
    try:
        issued = issue_extension_token(user, name=req.name)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except RuntimeError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Extension tokens are not configured on this server.",
        )
    return ExtensionTokenCreateResponse(**issued)


@router.get("/extension/tokens", response_model=ExtensionTokenListResponse, tags=["Extension"])
async def list_extension_tokens_endpoint(
    user: UserIdentity = Depends(require_user),
) -> ExtensionTokenListResponse:
    """List the signed-in user's extension tokens (metadata only)."""
    return ExtensionTokenListResponse(
        tokens=[ExtensionTokenInfo(**t) for t in list_extension_tokens(user)]
    )


@router.delete("/extension/tokens/{token_id}", response_model=ExtensionTokenDeleteResponse, tags=["Extension"])
async def delete_extension_token_endpoint(
    token_id: str, user: UserIdentity = Depends(require_user)
) -> ExtensionTokenDeleteResponse:
    """Revoke one extension token. Revocation invalidates it at once:
    a later extension call with it gets 401."""
    if not revoke_extension_token(user, token_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Extension token not found.",
        )
    return ExtensionTokenDeleteResponse(deleted=True)


# --- Phase 4: Reminders Endpoints ---

@router.get("/reminders", response_model=List[ReminderResponse], tags=["Reminders"])
async def get_reminders(include_completed: bool = False, user: UserIdentity = Depends(require_user)) -> List[ReminderResponse]:
    """List the signed-in user's reminders."""
    items = get_user_store().list_reminders(user, include_completed=include_completed)
    return [ReminderResponse(**r) for r in items]


@router.post("/reminders", response_model=ReminderResponse, status_code=status.HTTP_201_CREATED, tags=["Reminders"])
async def create_reminder_endpoint(req: ReminderCreateRequest, user: UserIdentity = Depends(require_user)) -> ReminderResponse:
    """Create a new reminder for the signed-in user."""
    r = get_user_store().add_reminder(
        user,
        title=req.title,
        due_time=req.due_time,
        notes=req.notes,
        recurrence=req.recurrence,
        recurrence_days=req.recurrence_days,
    )
    return ReminderResponse(**r)


@router.patch("/reminders/{reminder_id}/complete", response_model=ReminderResponse, tags=["Reminders"])
async def mark_reminder_completed(reminder_id: str, user: UserIdentity = Depends(require_user)) -> ReminderResponse:
    """Mark the signed-in user's reminder as completed."""
    r = get_user_store().complete_reminder(user, reminder_id.strip())
    if not r:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Reminder with ID '{reminder_id}' not found.",
        )
    return ReminderResponse(**r)


@router.delete("/reminders/{reminder_id}", tags=["Reminders"])
async def delete_reminder_endpoint(
    reminder_id: str,
    confirmation_id: Optional[str] = Query(None, description="Confirmation token for deleting the reminder."),
    user: UserIdentity = Depends(require_user),
):
    """
    Delete a local reminder. Requires explicit user confirmation.
    """
    res = delete_reminder(reminder_id=reminder_id, confirmation_id=confirmation_id, user=user)
    if not res.success:
        if res.output and res.output.get("requires_confirmation"):
            return res.output
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=res.error,
        )
    return res.output


# --- Piece 27: Quick-action Shortcuts Endpoints ---
# Saved prompts (short label + full prompt text) for the signed-in user.
# Cap: 20 per user — the 21st create is a 422 with the cap message.

@router.get("/shortcuts", response_model=List[ShortcutResponse], tags=["Shortcuts"])
async def get_shortcuts(user: UserIdentity = Depends(require_user)) -> List[ShortcutResponse]:
    """List the signed-in user's shortcuts, in creation order."""
    items = get_user_store().list_shortcuts(user)
    return [ShortcutResponse(**s) for s in items]


@router.post("/shortcuts", response_model=ShortcutResponse, status_code=status.HTTP_201_CREATED, tags=["Shortcuts"])
async def create_shortcut_endpoint(req: ShortcutCreateRequest, user: UserIdentity = Depends(require_user)) -> ShortcutResponse:
    """Create a shortcut for the signed-in user.

    ``label`` and ``prompt`` are both required and non-empty after
    stripping (blank values are a 422 from the schema). At most 20
    shortcuts per user — creating the 21st is a 422 with
    "You can save up to 20 shortcuts".
    """
    try:
        s = get_user_store().add_shortcut(user, label=req.label, prompt=req.prompt)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(e),
        )
    return ShortcutResponse(**s)


@router.delete("/shortcuts/{shortcut_id}", response_model=ShortcutDeleteResponse, tags=["Shortcuts"])
async def delete_shortcut_endpoint(shortcut_id: str, user: UserIdentity = Depends(require_user)) -> ShortcutDeleteResponse:
    """Delete one of the signed-in user's shortcuts by id.

    A shortcut that does not exist — or belongs to another user — is a
    404 (the two cases are indistinguishable by design, so no ownership
    information leaks). Deleting removes only that shortcut.
    """
    deleted = get_user_store().delete_shortcut(user, shortcut_id.strip())
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Shortcut with ID '{shortcut_id}' not found.",
        )
    return ShortcutDeleteResponse(deleted=True, id=shortcut_id.strip())


# --- Piece 8: Push Notifications Endpoints ---

@router.get("/notifications/status", tags=["Notifications"])
async def notifications_status(user: UserIdentity = Depends(require_user)):
    """Push notification status for the signed-in user.

    ``enabled`` is true only when VAPID is configured AND the user has
    at least one subscription. The public key is safe to expose — it is
    public by design; the private key never leaves the server.
    """
    subs = list_subscriptions(user)
    configured = vapid_configured()
    return {
        "vapid_configured": configured,
        "vapid_public_key": settings.VAPID_PUBLIC_KEY if configured else None,
        "enabled": configured and len(subs) > 0,
        "subscriptions_count": len(subs),
        # Piece 15: briefing notifications are a separate opt-in on top
        # of general push (default off), with the date a briefing was
        # last sent (Asia/Kolkata) for the once-per-day guard.
        "briefing_notifications_enabled": briefing_notifications_enabled(user),
        "briefing_last_sent_date": last_briefing_sent_date(user),
    }


@router.post("/notifications/subscribe", status_code=status.HTTP_201_CREATED, tags=["Notifications"])
async def notifications_subscribe(request: Request, user: UserIdentity = Depends(require_user)):
    """Subscribe this browser/device to push notifications.

    The body is parsed by hand (not a typed parameter) so every invalid
    shape — bad JSON, missing endpoint/keys, http:// endpoint — answers
    400, never FastAPI's 422.
    """
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Request body must be valid JSON.",
        )
    if not isinstance(body, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Request body must be a JSON object with endpoint and keys.",
        )
    try:
        req = PushSubscribeRequest.model_validate(body)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid push subscription: endpoint and keys.p256dh / keys.auth are required.",
        )
    if not vapid_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Push notifications are not configured on the server (VAPID keys missing).",
        )
    try:
        subs = add_subscription(user, {
            "endpoint": req.endpoint,
            "keys": {
                "p256dh": req.keys.p256dh if req.keys else None,
                "auth": req.keys.auth if req.keys else None,
            },
        })
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return {"subscriptions_count": len(subs)}


@router.delete("/notifications/subscriptions", tags=["Notifications"])
async def notifications_unsubscribe_all(user: UserIdentity = Depends(require_user)):
    """Remove all push subscriptions for the signed-in user."""
    remove_all_subscriptions(user)
    return {"deleted": True, "subscriptions_count": 0}


@router.post("/notifications/test", tags=["Notifications"])
async def notifications_test(user: UserIdentity = Depends(require_user)):
    """Send a test push to all of the user's subscriptions.

    Throttled to 1 call per 60 s per user (429 with Retry-After).
    Dead subscriptions (410/404 from the push service) are pruned.
    The 503 checks run before the throttle: a misconfigured service
    must not burn the user's throttle budget.
    """
    if not vapid_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Push notifications are not configured on the server (VAPID keys missing).",
        )
    subs = list_subscriptions(user)
    if not subs:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No push subscriptions: enable notifications in Settings → Notifications first.",
        )
    if not check_test_throttle(user, "test"):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Test notification throttled: try again in a minute.",
            headers={"Retry-After": "60"},
        )
    payload = {
        "title": "Jarvis",
        "body": "Test notification — push is working.",
        "tag": "jarvis-test",
        "url": "/mobile/",
        "type": "test",
    }
    sent = 0
    failed = 0
    pruned = 0
    for sub in list(subs):
        try:
            if send_push(sub, payload):
                sent += 1
            else:
                failed += 1
        except DeadSubscriptionError:
            remove_subscription(user, sub.get("endpoint", ""))
            pruned += 1
    return {"sent": sent, "failed": failed, "pruned": pruned}


@router.post("/notifications/check-due", tags=["Notifications"])
async def notifications_check_due(user: UserIdentity = Depends(require_user)):
    """Send pushes for the user's reminders whose due time has arrived.

    Throttled to 1 call per 30 s per user — a throttled call answers 200
    with ``throttled: true`` (never an error: the frontend calls this on
    load). With no subscriptions the sweep still runs and answers 200
    with an empty notified list — notifications simply being off must
    never look like a failure. The VAPID check runs before the throttle
    so a misconfigured service does not burn the throttle budget.
    """
    if not vapid_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Push notifications are not configured on the server (VAPID keys missing).",
        )
    if not check_test_throttle(user, "check-due"):
        return {"checked": 0, "notified": [], "failed": 0, "pruned": 0, "throttled": True}
    result = check_due_reminders(user)
    result["throttled"] = False
    return result


# --- Piece 18: Scheduled background due checks (Vercel cron backup) ---

@router.get("/notifications/scheduled-check-due", tags=["Notifications"])
@router.post("/notifications/scheduled-check-due", tags=["Notifications"])
async def notifications_scheduled_check_due(request: Request):
    """Scheduled due-reminder sweep for every push-subscribed user.

    Called by Vercel cron (once daily, 02:00 UTC) as a BACKUP to the
    20-minute runtime cron — never by a signed-in user, so there is no
    ``require_user`` here; the cron token is the only auth. Checks, in
    this order:

    * neither cron secret configured -> 503 (not configured);
    * missing/invalid ``Authorization: Bearer <token>`` -> 401
      (Bearer only — a bare token is not accepted);
    * VAPID unconfigured -> 503;
    * otherwise run the sweep and return aggregate counts only.

    The token and the secrets are never logged, and the response never
    carries per-user or per-reminder detail.
    """
    cron_secret = (settings.CRON_SECRET or "").strip()
    jarvis_cron_secret = (settings.JARVIS_CRON_SECRET or "").strip()
    if not cron_secret and not jarvis_cron_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Scheduled checks are not configured.",
        )
    auth_header = request.headers.get("authorization") or ""
    token = None
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip() or None
    if not token or not valid_cron_token(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing scheduled-check token.",
        )
    if not vapid_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Push notifications are not configured on the server (VAPID keys missing).",
        )
    counts = sweep_due_reminders_for_all_subscribed_users()
    return {"status": "ok", **counts}


# --- Piece 19: Scheduled daily-briefing send (Phase 2) ---

@router.get("/notifications/scheduled-send-briefing", tags=["Notifications"])
@router.post("/notifications/scheduled-send-briefing", tags=["Notifications"])
async def notifications_scheduled_send_briefing(request: Request):
    """Scheduled daily-briefing sweep for every opted-in subscribed user.

    Called by the runtime cron (and Vercel cron as backup) — never by a
    signed-in user, so there is no ``require_user`` here; the cron token
    is the only auth. The auth sequence is exactly the same as
    ``scheduled-check-due``:

    * neither cron secret configured -> 503 (not configured);
    * missing/invalid ``Authorization: Bearer <token>`` -> 401
      (Bearer only — a bare token is not accepted);
    * VAPID unconfigured -> 503;
    * otherwise run the sweep and return aggregate counts only.

    The sweep shares the manual send's once-per-day guard (Asia/Kolkata
    day), so a briefing already sent manually today is not re-sent by
    the sweep, and vice versa. The token and the secrets are never
    logged, and the response never carries per-user detail or briefing
    text.
    """
    cron_secret = (settings.CRON_SECRET or "").strip()
    jarvis_cron_secret = (settings.JARVIS_CRON_SECRET or "").strip()
    if not cron_secret and not jarvis_cron_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Scheduled checks are not configured.",
        )
    auth_header = request.headers.get("authorization") or ""
    token = None
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip() or None
    if not token or not valid_cron_token(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing scheduled-check token.",
        )
    if not vapid_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Push notifications are not configured on the server (VAPID keys missing).",
        )
    counts = await sweep_daily_briefings_for_opted_in_users()
    return {"status": "ok", **counts}


# --- Piece 15: Daily-Briefing Notifications (Phase 1 — manual send) ---

@router.post("/notifications/briefing-preference", tags=["Notifications"])
async def notifications_briefing_preference(request: Request, user: UserIdentity = Depends(require_user)):
    """Enable or disable daily-briefing notifications for this user.

    Briefing notifications are opt-in on top of general push and OFF by
    default; disabling them stops briefing notifications. The body is
    parsed by hand so a bad shape answers 400, never 422.
    """
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Request body must be valid JSON.",
        )
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Request body must be a JSON object with a boolean \"enabled\" field.",
        )
    enabled = set_briefing_notifications_enabled(user, body["enabled"])
    return {"briefing_notifications_enabled": enabled}


@router.post("/notifications/send-briefing", tags=["Notifications"])
async def notifications_send_briefing(user: UserIdentity = Depends(require_user)):
    """Generate the real daily briefing and send it as a push notification.

    Phase 1 is manual send only — there is no background scheduler in
    the serverless environment, so a briefing is delivered only when
    this endpoint is called. The body is the real briefing text
    (reminders + notes from the user's own account), truncated to a
    notification-safe length with an honest "open Jarvis for the full
    briefing" cue. Statuses (all 200 unless noted):

    * ``disabled`` — briefing notifications are off for this user.
    * ``already_sent`` — a briefing was already sent today (Asia/Kolkata).
    * ``empty`` — the briefing has no reminders or notes to send about.
    * ``sent`` — pushed to at least one subscription; the day is marked.
    * ``failed`` — every subscription failed; the day is NOT marked, so
      a retry is possible.

    No subscription answers 503 (enable notifications first), an
    unconfigured service answers 503, and a briefing that cannot be
    generated answers 500. In every failure case NO notification is
    sent — never a fake or empty briefing notification.
    """
    if not vapid_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Push notifications are not configured on the server (VAPID keys missing).",
        )
    if not briefing_notifications_enabled(user):
        return {
            "status": "disabled",
            "briefing_notifications_enabled": False,
            "detail": "Briefing notifications are off — turn them on in Settings → Notifications first.",
        }
    today = today_kolkata_date()
    last_sent = last_briefing_sent_date(user)
    if last_sent == today:
        return {"status": "already_sent", "date": today, "last_sent_date": last_sent}
    subs = list_subscriptions(user)
    if not subs:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No push subscriptions: enable notifications in Settings → Notifications first.",
        )
    result = await build_daily_briefing(user=user)
    if not result.success:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=result.error or "Failed to generate the daily briefing.",
        )
    body = format_briefing_push_body(result.output)
    if body is None:
        return {
            "status": "empty",
            "date": today,
            "detail": "Nothing to send: your briefing has no reminders or notes today.",
        }
    delivery = send_briefing_notification(user, body)
    if delivery["sent"] <= 0:
        return {"status": "failed", "date": today, **delivery}
    mark_briefing_sent(user, today)
    return {"status": "sent", "date": today, "last_sent_date": today, **delivery}


# --- Piece 28: Read-only today's-briefing endpoint (Companion card) ---

@router.get("/notifications/briefing", tags=["Notifications"])
async def notifications_get_briefing(user: UserIdentity = Depends(require_user)):
    """Read today's briefing without sending a push or consuming the guard.

    The Companion "Today's briefing" card reads this endpoint. It returns
    the briefing built by the SAME ``build_daily_briefing`` the push
    paths use — the signed-in user's real reminders/notes, nothing
    invented — AS-IS, plus two top-level fields:

    * ``date`` — today in Asia/Kolkata (YYYY-MM-DD), the same day basis
      as the once-per-day send guard.
    * ``empty`` — true when there is nothing to brief: no reminder items
      and no notes. Same notion of "empty" as
      ``format_briefing_push_body`` returning None.

    Read-only by construction: this handler never calls
    ``mark_briefing_sent``, never touches a push subscription and never
    sends anything, so reading never consumes the once-per-day SEND
    guard — a send afterwards is still allowed. If
    ``build_daily_briefing`` ever returned a plain string instead of a
    dict, it is wrapped as ``{"text": <string>, "date": ..., "empty":
    ...}``. A briefing that cannot be generated answers 500.
    """
    result = await build_daily_briefing(user=user)
    if not result.success:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=result.error or "Failed to generate the daily briefing.",
        )
    output = result.output
    if isinstance(output, str):
        briefing = {"text": output}
        empty = not output.strip()
    elif isinstance(output, dict):
        briefing = dict(output)  # copy: never mutate the ToolResult output
        reminders = output.get("local_reminders")
        notes = output.get("local_notes")
        rem_items = reminders.get("items") if isinstance(reminders, dict) else None
        notes_count = notes.get("count") if isinstance(notes, dict) else None
        empty = (not rem_items) and (not notes_count)
    else:
        briefing = {"text": str(output)}
        empty = True
    briefing["date"] = today_kolkata_date()
    briefing["empty"] = bool(empty)
    return briefing


# --- Phase 4: Memory Endpoints ---

@router.get("/memories", response_model=List[MemoryResponse], tags=["Memory"])
async def get_memories(user: UserIdentity = Depends(require_user)) -> List[MemoryResponse]:
    """List the signed-in user's approved memory items."""
    items = get_user_store().list_memories(user)
    return [MemoryResponse(**m) for m in items]


@router.post("/memories", response_model=MemoryResponse, status_code=status.HTTP_201_CREATED, tags=["Memory"])
async def add_or_update_memory(req: MemoryCreateRequest, user: UserIdentity = Depends(require_user)) -> MemoryResponse:
    """Store or update user-approved memory with sensitive credential screening."""
    if not memory_enabled_for(user):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Memory is currently disabled by user setting.",
        )

    sensitive_issue = detect_sensitive_data(req.key) or detect_sensitive_data(req.content)
    if sensitive_issue:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Privacy refusal: Memory cannot store a potential {sensitive_issue}.",
        )

    item = get_user_store().put_memory(user, key=req.key, content=req.content)
    return MemoryResponse(**item)


@router.delete("/memories/{key}", tags=["Memory"])
async def delete_memory_by_key(key: str, user: UserIdentity = Depends(require_user)):
    """Delete a memory item by its key."""
    deleted = get_user_store().delete_memory(user, key.strip())
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No memory found with key '{key}'.",
        )
    return {"message": f"Successfully deleted memory '{key}'."}


@router.delete("/memories", tags=["Memory"])
async def clear_all_memories(
    confirm: bool = Query(False, description="Set confirm=true to clear all memories."),
    user: UserIdentity = Depends(require_user),
):
    """Clear all memories from local persistent storage."""
    if not confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="To clear all memories, you must pass query parameter ?confirm=true.",
        )
    count = get_user_store().clear_memories(user)
    return {"message": f"Cleared all memories ({count} items removed)."}


@router.get("/memories/status", response_model=MemoryStatusResponse, tags=["Memory"])
async def get_memory_status(user: UserIdentity = Depends(require_user)) -> MemoryStatusResponse:
    """Get memory system status and item count."""
    return MemoryStatusResponse(
        enabled=memory_enabled_for(user),
        count=len(get_user_store().list_memories(user)),
    )


@router.post("/memories/toggle", response_model=MemoryStatusResponse, tags=["Memory"])
async def toggle_memory(req: MemoryToggleRequest, user: UserIdentity = Depends(require_user)) -> MemoryStatusResponse:
    """Enable or disable persistent memory storage for this user only."""
    set_memory_enabled(user, req.enabled)
    return MemoryStatusResponse(
        enabled=memory_enabled_for(user),
        count=len(get_user_store().list_memories(user)),
    )


# --- Phase 5: Daily Briefing Endpoint ---

@router.get("/briefing", tags=["Briefing"])
async def get_briefing_endpoint(
    include_web_summary: bool = Query(False, description="Whether to include external web search results in the briefing."),
    web_topics: Optional[str] = Query(None, description="General non-personal topics to search for web overview."),
    user: UserIdentity = Depends(require_user),
):
    """
    On-demand daily briefing summarizing today's reminders, recent notes/tasks,
    and optional web updates. Never schedules background jobs or broadcasts.
    """
    result = await build_daily_briefing(
        include_web_summary=include_web_summary,
        web_topics=web_topics,
        user=user,
    )
    if not result.success:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=result.error,
        )
    return result.output



# --- Phase 12: Google Sign-in (login), BYOK key, chat history ---
# This is the cloud login flow. It is a DIFFERENT purpose from the
# read-only Gmail/Calendar OAuth above (scopes: openid/email/profile only).
# No Google password is ever seen or stored. The session is a stateless
# HS256 JWT (cookie + Bearer), so it works across Vercel serverless
# instances and cold starts. The OAuth PKCE verifier travels in a signed
# cookie for the same reason (no server-side pending-state store).

def _session_cookie_kwargs() -> dict:
    secure = settings.CLOUD_MODE or settings.ENVIRONMENT == "production"
    return {"httponly": True, "secure": secure, "samesite": "lax"}


@router.get("/auth/login", tags=["Auth"])
async def login_start(
    request: Request,
    format: Optional[str] = Query(None, description="'json' returns the auth URL instead of redirecting."),
):
    """Start Google sign-in: redirect the browser to Google (or return the
    auth URL as JSON when ?format=json). Sets a short-lived signed cookie
    holding the PKCE verifier so the callback can complete the exchange
    even after a serverless cold start."""
    try:
        auth_url, state, code_verifier, redirect_uri = google_auth_manager.create_login_authorization_url()
        state_token = create_oauth_state_token(state, code_verifier, redirect_uri)
    except GoogleConfigError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if format == "json":
        from fastapi.responses import JSONResponse

        resp = JSONResponse({"auth_url": auth_url, "state": state})
    else:
        from fastapi.responses import RedirectResponse

        resp = RedirectResponse(url=auth_url, status_code=302)
    resp.set_cookie("jarvis_oauth_state", state_token, max_age=600,
                    path="/api/auth/login/callback", **_session_cookie_kwargs())
    return resp


@router.get("/auth/login/callback", tags=["Auth"])
async def login_callback(
    request: Request,
    code: Optional[str] = Query(None),
    state: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
    format: Optional[str] = Query(None),
):
    """Google sign-in callback: verify the signed state cookie, exchange the
    code for the user's Google identity, mint a Jarvis session JWT, and send
    the user back to the Companion app. With ?format=json the session token
    is returned as JSON (used by tests and API clients)."""
    from fastapi.responses import JSONResponse, RedirectResponse

    # Redirects stay on the SAME ORIGIN as this callback request (relative
    # URLs). The session cookie is a host-only cookie for that origin: an
    # absolute redirect to a configured FRONTEND_URL on a different host
    # (this project has two live Vercel domains — the plain domain and the
    # -alpha domain) would land the user where the cookie does not exist,
    # so sign-in would look like it never happened. A relative Location is
    # resolved by the browser against the callback's own origin, which is
    # exactly where the cookie was set. Same for local dev.
    fail_url = "/mobile/?login=error"

    def _fail(detail: str, status_code: int = 400):
        if format == "json":
            return JSONResponse({"detail": detail}, status_code=status_code)
        return RedirectResponse(url=fail_url, status_code=302)

    if error:
        return _fail(f"Google sign-in error: {error}")
    if not code or not state:
        return _fail("Missing 'code' or 'state' in sign-in callback.")
    payload = verify_oauth_state_token(request.cookies.get("jarvis_oauth_state") or "")
    if not payload or payload.get("state") != state:
        return _fail("Sign-in session expired or invalid. Please try signing in again.")
    try:
        identity = google_auth_manager.exchange_login_code(
            code=code,
            code_verifier=payload["code_verifier"],
            redirect_uri=payload["redirect_uri"],
        )
        user = UserIdentity(sub=identity["sub"], email=identity.get("email"), name=identity.get("name"))
        token = create_session_token(user)
    except GoogleAuthError as e:
        # A server-side failure talking to Google (code exchange) is not
        # the user's fault: 502 for API clients, error redirect for browsers.
        return _fail(str(e), status_code=502)
    except ValueError as e:
        return _fail(str(e))
    if format == "json":
        resp = JSONResponse({
            "status": "signed_in",
            "email": user.email,
            "name": user.name,
            "session_token": token,
        })
    else:
        resp = RedirectResponse(url="/mobile/?login=success", status_code=302)
    resp.set_cookie("jarvis_session", token, max_age=settings.SESSION_TIMEOUT_SECONDS,
                    path="/", **_session_cookie_kwargs())
    resp.delete_cookie("jarvis_oauth_state", path="/api/auth/login/callback")
    return resp


@router.get("/auth/me", tags=["Auth"])
async def auth_me(request: Request):
    """Who is signed in right now (plus whether they have a Gemini key).
    In local mode without a Google sign-in this reports the local owner as
    not signed in — the Companion uses this to decide whether to show the
    Google sign-in button."""
    user = _user_from_request(request)
    if user is None:
        if settings.CLOUD_MODE:
            # Unauthenticated in cloud mode: never report the local
            # owner's key status to a stranger.
            return {
                "authenticated": False,
                "email": None,
                "name": None,
                "cloud_mode": settings.CLOUD_MODE,
                "has_key": False,
                "key_hint": None,
            }
        status = key_status(LOCAL_OWNER)
        return {
            "authenticated": False,
            "email": None,
            "name": None,
            "cloud_mode": settings.CLOUD_MODE,
            "has_key": status["has_key"],
            "key_hint": status["hint"],
        }
    status = key_status(user)
    return {
        "authenticated": True,
        "email": user.email,
        "name": user.name,
        "cloud_mode": settings.CLOUD_MODE,
        "has_key": status["has_key"],
        "key_hint": status["hint"],
        "key_created_at": status["created_at"],
    }


@router.post("/auth/logout", tags=["Auth"])
async def auth_logout():
    """Sign out: clears the session cookie. (JWTs are stateless, so the
    token itself remains technically valid until expiry — it is simply no
    longer presented by this browser.)"""
    from fastapi.responses import JSONResponse

    resp = JSONResponse({"logged_out": True})
    resp.delete_cookie("jarvis_session", path="/")
    return resp


@router.get("/auth/key/status", response_model=KeyStatusResponse, tags=["Auth"])
async def get_key_status(user: UserIdentity = Depends(require_user)) -> KeyStatusResponse:
    """Key status for the Companion onboarding UI: has a key been saved,
    and its masked hint (last 4 chars). The key itself is never returned."""
    st = key_status(user)
    return KeyStatusResponse(
        has_key=st["has_key"],
        hint=st.get("hint"),
        created_at=st.get("created_at"),
        valid=st.get("valid"),
    )


@router.post("/auth/key", response_model=KeyStatusResponse, tags=["Auth"])
async def save_key(req: ApiKeyRequest, user: UserIdentity = Depends(require_user)) -> KeyStatusResponse:
    """Save the user's own Gemini key (BYOK), encrypted at rest. The key is
    never returned, never logged, and only ever sent to Google's Gemini API
    for this user's own calls."""
    try:
        st = store_user_key(user, req.api_key)
    except ByokError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return KeyStatusResponse(has_key=True, hint=st["hint"], created_at=None, valid=None)


@router.post("/auth/key/validate", tags=["Auth"])
async def validate_key(user: UserIdentity = Depends(require_user)):
    """Live-check the saved key against Google (list-models call, no
    generation, no charge). Returns valid=true/false/null (unknown)."""
    return validate_user_key(user)


@router.delete("/auth/key", tags=["Auth"])
async def delete_key(user: UserIdentity = Depends(require_user)):
    """Delete the user's saved Gemini key. Chatting stops working until a
    new key is added."""
    removed = delete_user_key(user)
    return {"deleted": removed, "has_key": False}


@router.get("/chat/history", tags=["Agent"])
async def chat_history(
    limit: int = Query(50, ge=1, le=100),
    user: UserIdentity = Depends(require_user),
):
    """The signed-in user's chat history (same on every device — it lives in
    the cloud store, not on any one device). Most recent ``limit`` turns,
    oldest first."""
    messages = get_user_store().list_chat(user, limit=limit)
    return {"messages": messages, "count": len(messages)}


# Piece 26: search the signed-in user's own chat history. Read-only — the
# endpoint never modifies, deletes, or reorders history.
CHAT_HISTORY_SEARCH_LIMIT = 20


@router.get("/chat/history/search", response_model=ChatHistorySearchResponse, tags=["Agent"])
async def search_chat_history(
    q: str = Query("", description="Keyword or phrase to search for in the signed-in user's own chat history."),
    user: UserIdentity = Depends(require_user),
) -> ChatHistorySearchResponse:
    """Search the signed-in user's own chat history for a keyword/phrase.

    Case-insensitive; matches both the user's messages and Jarvis replies.
    Results carry the message, who sent it (``user`` / ``assistant``), its
    timestamp, and its position (``index``) in the user's full history.
    Only the signed-in user's messages are ever searched — the query is
    scoped to their namespace (see ``UserStore.search_chat``).
    A missing or blank ``q`` is a 400, never a dump of all history.
    At most ``CHAT_HISTORY_SEARCH_LIMIT`` results are returned; ``total``
    and ``has_more`` say whether more matches exist.
    """
    query = (q or "").strip()
    if not query:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A search query is required: pass ?q=<keyword or phrase>.",
        )
    data = get_user_store().search_chat(user, query, limit=CHAT_HISTORY_SEARCH_LIMIT)
    return ChatHistorySearchResponse(
        query=query,
        results=data["results"],
        total=data["total"],
        limit=CHAT_HISTORY_SEARCH_LIMIT,
        has_more=data["total"] > len(data["results"]),
    )


# --- Phase 6: Google OAuth, Gmail & Google Calendar Endpoints ---

@router.get("/auth/google/url", response_model=GoogleAuthUrlResponse, tags=["Google Auth"])
async def get_google_auth_url(
    response: Response,
    redirect_uri: Optional[str] = Query(None),
    user: UserIdentity = Depends(require_user),
) -> GoogleAuthUrlResponse:
    """
    Generate a Google OAuth 2.0 authorization URL using PKCE (S256) and anti-CSRF state.
    User visits this URL in a browser to grant read-only Gmail and Calendar permissions.

    This is a separate, additional consent from sign-in: users who only
    want sign-in are never forced into Gmail access.

    Cloud mode stores the PKCE verifier + state in a signed cookie (the
    serverless function may cold-start before the callback); local mode
    keeps the existing in-memory pending state.
    """
    try:
        if settings.CLOUD_MODE:
            auth_url, state, code_verifier, effective_redirect_uri = (
                google_auth_manager.create_connect_authorization_url(redirect_uri=redirect_uri)
            )
            state_token = create_oauth_state_token(
                state, code_verifier, effective_redirect_uri, flow="gmail"
            )
            response.set_cookie(
                "jarvis_google_oauth_state", state_token, max_age=600,
                path="/api/auth/google/callback", httponly=True,
                secure=settings.CLOUD_MODE, samesite="lax",
            )
        else:
            auth_url, state = google_auth_manager.create_authorization_url(redirect_uri=redirect_uri)
        return GoogleAuthUrlResponse(
            auth_url=auth_url,
            state=state,
            scopes=settings.GOOGLE_OAUTH_SCOPES,
        )
    except GoogleConfigError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Failed to create auth URL: {e}")


@router.get("/auth/google/callback", tags=["Google Auth"])
async def google_auth_callback(
    request: Request,
    code: Optional[str] = Query(None),
    state: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
    format: Optional[str] = Query(None),
    user: UserIdentity = Depends(require_user),
):
    """
    OAuth 2.0 redirect callback endpoint.
    Verifies state token, exchanges code for tokens via PKCE, and stores refresh token securely.
    Rate-limited against brute-force state/code manipulation.

    In cloud mode the PKCE verifier comes from the signed state cookie
    (flow="gmail") and tokens are stored encrypted under the signed-in
    user's namespace. A browser flow redirects to the Companion with
    ``?google=connected`` (or ``?google=error``); ``?format=json`` keeps
    the JSON response for API callers. Local mode keeps the existing
    JSON behaviour.
    """
    from fastapi.responses import RedirectResponse

    auth_rate_limiter.check_request(request)

    def _fail(detail: str, status_code: int = status.HTTP_400_BAD_REQUEST):
        """Fail this callback: JSON for API callers, Companion redirect for browsers (cloud only)."""
        auth_rate_limiter.record_failure(request)
        if settings.CLOUD_MODE and format != "json":
            return RedirectResponse(url=f"{settings.FRONTEND_URL}/mobile/?google=error", status_code=303)
        raise HTTPException(status_code=status_code, detail=detail)

    if error:
        return _fail(f"Google authorization error returned: {error}")
    if not code or not state:
        return _fail("Missing required 'code' or 'state' parameter in OAuth callback.")

    try:
        if settings.CLOUD_MODE:
            payload = verify_oauth_state_token(
                request.cookies.get("jarvis_google_oauth_state") or "", flow="gmail"
            )
            if not payload or payload.get("state") != state:
                return _fail(
                    "Invalid or expired Google authorization state. "
                    "Please try connecting again."
                )
            result = google_auth_manager.exchange_connect_code(
                code=code,
                code_verifier=payload["code_verifier"],
                redirect_uri=payload["redirect_uri"],
                user=user,
            )
        else:
            result = google_auth_manager.exchange_code(code=code, state=state)

        body = {
            "status": "connected",
            "message": "Google account successfully connected with read-only Gmail and Calendar access.",
            "account_email": result.get("account_email"),
            "storage_backend": result.get("storage_backend"),
            "scopes": result.get("scopes"),
        }
        if settings.CLOUD_MODE and format != "json":
            resp = RedirectResponse(url=f"{settings.FRONTEND_URL}/mobile/?google=connected", status_code=303)
            resp.delete_cookie("jarvis_google_oauth_state", path="/api/auth/google/callback")
            return resp
        return body
    except HTTPException:
        # _fail() raises HTTPException for API callers; never wrap it again.
        raise
    except GoogleAuthError as e:
        return _fail(str(e))
    except RuntimeError as e:
        return _fail(str(e), status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)
    except Exception as e:
        return _fail(f"OAuth exchange failed: {e}", status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.post("/auth/google/disconnect", response_model=GoogleDisconnectResponse, tags=["Google Auth"])
async def disconnect_google(user: UserIdentity = Depends(require_user)) -> GoogleDisconnectResponse:
    """
    Disconnect Google account: revokes tokens with Google and erases credentials.
    In cloud mode only this user's tokens are revoked and deleted.
    """
    res = google_auth_manager.disconnect(user=user)
    return GoogleDisconnectResponse(
        status=res.get("status", "disconnected"),
        message=res.get("message", "Google account disconnected."),
        revoked_remotely=res.get("revoked_remotely", False),
    )


@router.get("/auth/google/status", response_model=GoogleAuthStatusResponse, tags=["Google Auth"])
async def get_google_status(user: UserIdentity = Depends(require_user)) -> GoogleAuthStatusResponse:
    """
    Check current Google account connection status and storage backend.
    In cloud mode this reads the signed-in user's own encrypted tokens.
    """
    st = google_auth_manager.get_status(user=user)
    return GoogleAuthStatusResponse(
        connected=st["connected"],
        account_email=st.get("account_email"),
        scopes=st.get("scopes", []),
        storage_backend=st.get("storage_backend", "Unknown"),
        connected_at=st.get("connected_at"),
        read_only=st.get("read_only", True),
    )


@router.get("/gmail/messages", response_model=GmailListResponse, tags=["Gmail"])
async def list_gmail_messages_endpoint(
    max_results: int = Query(5, ge=1, le=20, description="Max messages to retrieve."),
    query: Optional[str] = Query(None, max_length=150, description="Optional search filter."),
    user: UserIdentity = Depends(require_user),
) -> GmailListResponse:
    """
    List recent Gmail messages with metadata (Sender, Subject, Date, Snippet).
    Strictly read-only. Uses the signed-in user's own connected Gmail account.
    """
    res = list_gmail_messages(max_results=max_results, query=query, user=user)
    if not res.success:
        status_code = status.HTTP_400_BAD_REQUEST if "not connected" in res.error.lower() else status.HTTP_500_INTERNAL_SERVER_ERROR
        raise HTTPException(status_code=status_code, detail=res.error)

    output = res.output
    return GmailListResponse(
        count=output["count"],
        messages=output["messages"],
        filter_query=output.get("filter_query"),
        read_only=True,
    )


@router.post("/gmail/summarize", response_model=GmailSummarizeResponse, tags=["Gmail"])
async def summarize_gmail_endpoint(req: GmailSummarizeRequest, user: UserIdentity = Depends(require_user)) -> GmailSummarizeResponse:
    """
    Summarize selected or recent Gmail messages using Gemini.
    Discloses that email text is sent to Gemini. Never stores email bodies in memory or logs.
    Uses the signed-in user's own connected Gmail account.
    """
    res = summarize_gmail_messages(
        message_ids=req.message_ids,
        max_results=req.max_results,
        query=req.query,
        custom_instructions=req.custom_instructions,
        user=user,
    )
    if not res.success:
        status_code = status.HTTP_400_BAD_REQUEST if "not connected" in res.error.lower() else status.HTTP_500_INTERNAL_SERVER_ERROR
        raise HTTPException(status_code=status_code, detail=res.error)

    output = res.output
    return GmailSummarizeResponse(
        count=output["count"],
        summary=output["summary"],
        analyzed_messages=output.get("analyzed_messages"),
        disclosure=output["disclosure"],
        read_only=True,
    )


@router.get("/calendar/events", response_model=CalendarListResponse, tags=["Calendar"])
async def list_calendar_events_endpoint(
    time_min: Optional[str] = Query(None, description="Start datetime in ISO 8601."),
    time_max: Optional[str] = Query(None, description="End datetime in ISO 8601."),
    max_results: int = Query(10, ge=1, le=25, description="Max events to retrieve."),
    calendar_id: str = Query("primary", description="Calendar identifier."),
    user: UserIdentity = Depends(require_user),
) -> CalendarListResponse:
    """
    List upcoming Google Calendar events for a date range.
    Strictly read-only. Uses the signed-in user's own connected Calendar.
    """
    res = list_calendar_events(
        time_min=time_min,
        time_max=time_max,
        max_results=max_results,
        calendar_id=calendar_id,
        user=user,
    )
    if not res.success:
        status_code = status.HTTP_400_BAD_REQUEST if ("not connected" in res.error.lower() or "invalid" in res.error.lower()) else status.HTTP_500_INTERNAL_SERVER_ERROR
        raise HTTPException(status_code=status_code, detail=res.error)

    output = res.output
    return CalendarListResponse(
        count=output["count"],
        events=output["events"],
        time_min=output["time_min"],
        time_max=output["time_max"],
        read_only=True,
    )


@router.post("/calendar/summarize", response_model=CalendarSummarizeResponse, tags=["Calendar"])
async def summarize_calendar_endpoint(req: CalendarSummarizeRequest, user: UserIdentity = Depends(require_user)) -> CalendarSummarizeResponse:
    """
    Summarize Google Calendar events across a date range using Gemini.
    Discloses that event details are sent to Gemini. Never stores event titles in memory or logs.
    Uses the signed-in user's own connected Calendar.
    """
    res = summarize_calendar_events(
        time_min=req.time_min,
        time_max=req.time_max,
        calendar_id=req.calendar_id,
        user=user,
    )
    if not res.success:
        status_code = status.HTTP_400_BAD_REQUEST if "not connected" in res.error.lower() else status.HTTP_500_INTERNAL_SERVER_ERROR
        raise HTTPException(status_code=status_code, detail=res.error)

    output = res.output
    return CalendarSummarizeResponse(
        count=output["count"],
        summary=output["summary"],
        disclosure=output["disclosure"],
        time_min=output.get("time_min"),
        time_max=output.get("time_max"),
        read_only=True,
    )


# --- Piece 4: Connectors catalogue + Google Workspace (read-only) ---
# The catalogue lists every app from the connectors wishlist with the
# caller's live Google status; Workspace endpoints mirror the Gmail /
# Calendar endpoints (400 when the account is not connected or the
# scope was not granted, 500 otherwise). All read-only.

@router.get("/connectors/catalog", response_model=ConnectorsCatalogResponse, tags=["Connectors"])
async def get_connectors_catalog(user: UserIdentity = Depends(require_user)) -> ConnectorsCatalogResponse:
    """The full connectors catalogue with the caller's live Google status.

    A Google connector is "connected" only when the caller's stored
    scopes cover it, "available" when the account is connected without
    those scopes (reconnect to enable) or not connected at all. The
    ``machines`` entry is always "available" (provider "device"). Anything
    not built yet is honestly "coming_soon".
    """
    items = build_catalog(user)
    return ConnectorsCatalogResponse(
        connectors=[ConnectorCatalogItem(**item) for item in items],
        counts=catalog_counts(items),
    )


def _workspace_http_error(res) -> None:
    """Raise the Gmail-style error for a failed Workspace tool result:
    400 when not connected / scope not granted, else 500."""
    err = (res.error or "").lower()
    status_code = (
        status.HTTP_400_BAD_REQUEST
        if ("not connected" in err or "reconnect" in err)
        else status.HTTP_500_INTERNAL_SERVER_ERROR
    )
    raise HTTPException(status_code=status_code, detail=res.error)


@router.get("/drive/files", response_model=DriveFilesResponse, tags=["Google Workspace"])
async def list_drive_files_endpoint(
    max_results: int = Query(10, ge=1, le=10, description="Max files to retrieve."),
    user: UserIdentity = Depends(require_user),
) -> DriveFilesResponse:
    """List recently modified Google Drive files. Strictly read-only."""
    res = list_drive_files(max_results=max_results, user=user)
    if not res.success:
        _workspace_http_error(res)
    output = res.output
    return DriveFilesResponse(count=output["count"], files=output["files"], read_only=True)


@router.get("/docs/{doc_id}", response_model=GoogleDocResponse, tags=["Google Workspace"])
async def read_google_doc_endpoint(
    doc_id: str,
    user: UserIdentity = Depends(require_user),
) -> GoogleDocResponse:
    """Read a Google Doc as plain text. Strictly read-only."""
    res = read_google_doc(doc_id=doc_id.strip(), user=user)
    if not res.success:
        _workspace_http_error(res)
    output = res.output
    return GoogleDocResponse(doc_id=output["doc_id"], title=output.get("title"),
                             text=output.get("text", ""), read_only=True)


@router.get("/sheets/{sheet_id}", response_model=GoogleSheetResponse, tags=["Google Workspace"])
async def read_google_sheet_endpoint(
    sheet_id: str,
    range: str = Query("A1:Z50", max_length=50, description="Cell range to read."),
    user: UserIdentity = Depends(require_user),
) -> GoogleSheetResponse:
    """Read values from a Google Sheet. Strictly read-only."""
    res = read_google_sheet(sheet_id=sheet_id.strip(), range_=range, user=user)
    if not res.success:
        _workspace_http_error(res)
    output = res.output
    return GoogleSheetResponse(sheet_id=output["sheet_id"], title=output.get("title"),
                               range=output.get("range"), values=output.get("values", []),
                               read_only=True)


@router.get("/slides/{presentation_id}", response_model=GoogleSlidesResponse, tags=["Google Workspace"])
async def read_google_slides_endpoint(
    presentation_id: str,
    user: UserIdentity = Depends(require_user),
) -> GoogleSlidesResponse:
    """Read a Google Slides deck as plain text. Strictly read-only."""
    res = read_google_slides(presentation_id=presentation_id.strip(), user=user)
    if not res.success:
        _workspace_http_error(res)
    output = res.output
    return GoogleSlidesResponse(presentation_id=output["presentation_id"],
                                title=output.get("title"), text=output.get("text", ""),
                                read_only=True)


@router.get("/contacts", response_model=GoogleContactsResponse, tags=["Google Workspace"])
async def list_google_contacts_endpoint(
    max_results: int = Query(10, ge=1, le=10, description="Max contacts to retrieve."),
    user: UserIdentity = Depends(require_user),
) -> GoogleContactsResponse:
    """List the caller's Google contacts. Strictly read-only."""
    res = list_google_contacts(max_results=max_results, user=user)
    if not res.success:
        _workspace_http_error(res)
    output = res.output
    return GoogleContactsResponse(count=output["count"], contacts=output["contacts"],
                                  read_only=True)


@router.get("/tasks", response_model=GoogleTasksResponse, tags=["Google Workspace"])
async def list_google_tasks_endpoint(
    max_results: int = Query(10, ge=1, le=10, description="Max tasks to retrieve."),
    user: UserIdentity = Depends(require_user),
) -> GoogleTasksResponse:
    """List tasks from the caller's first Google Tasks list. Strictly read-only."""
    res = list_google_tasks(max_results=max_results, user=user)
    if not res.success:
        _workspace_http_error(res)
    output = res.output
    return GoogleTasksResponse(count=output["count"], tasks=output["tasks"], read_only=True)


@router.get("/forms", response_model=GoogleFormsResponse, tags=["Google Workspace"])
async def list_google_forms_endpoint(
    max_results: int = Query(10, ge=1, le=10, description="Max forms to retrieve."),
    user: UserIdentity = Depends(require_user),
) -> GoogleFormsResponse:
    """List the caller's Google Forms. Strictly read-only."""
    res = list_google_forms(max_results=max_results, user=user)
    if not res.success:
        _workspace_http_error(res)
    output = res.output
    return GoogleFormsResponse(count=output["count"], forms=output["forms"], read_only=True)


# --- Phase 8: Limited Browser Automation Endpoints ---

@router.get("/browser/approved-domains", response_model=ApprovedDomainsResponse, tags=["Browser Automation"])
async def get_approved_domains(user: UserIdentity = Depends(require_extension_user)) -> ApprovedDomainsResponse:
    """Get the current list of user-approved domains for browser automation."""
    return ApprovedDomainsResponse(approved_domains=browser_manager.get_approved_domains(user=user))


@router.post("/browser/approve-domain", response_model=ApprovedDomainsResponse, tags=["Browser Automation"])
async def approve_domain_endpoint(req: ApproveDomainRequest, user: UserIdentity = Depends(require_extension_user)) -> ApprovedDomainsResponse:
    """Explicitly approve a domain for browser automation."""
    try:
        browser_manager.approve_domain(req.domain, user=user)
        return ApprovedDomainsResponse(approved_domains=browser_manager.get_approved_domains(user=user))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/browser/plan-action", response_model=BrowserPlanActionResponse, tags=["Browser Automation"])
async def plan_browser_action(req: BrowserPlanActionRequest, user: UserIdentity = Depends(require_extension_user)) -> BrowserPlanActionResponse:
    """
    Validate and stage a low-risk browser action.
    Enforces domain restrictions, sensitive-field exclusion, and forbidden action rules.
    If action causes state changes, returns a confirmation_id requiring user approval.
    """
    act = req.action_type.strip().lower()

    # 1. Validate domain (per user)
    if not browser_manager.is_approved(req.approved_domain, user=user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Domain '{req.approved_domain}' is not approved. Please approve this domain "
                f"first via the extension or /api/browser/approve-domain."
            ),
        )

    # 2. Validate action specifics
    if act == "navigate":
        if not req.url:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Argument 'url' is required for navigation.")
        try:
            clean_url = validate_approved_url(req.url, req.approved_domain)
        except DomainSecurityViolation as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))

        desc = f"Navigate browser to '{clean_url}' within approved domain '{req.approved_domain}'"
        pending = confirmation_manager.create_pending_action(
            tool_name="browser_navigate",
            arguments={"url": clean_url, "approved_domain": req.approved_domain},
            description=desc,
            user=user,
        )
        return BrowserPlanActionResponse(
            allowed=True,
            action_type="navigate",
            approved_domain=req.approved_domain,
            requires_confirmation=True,
            confirmation_id=pending.confirmation_id,
            description=desc,
        )

    elif act == "fill_field":
        if not req.selector:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Argument 'selector' is required for fill_field.")
        if req.value is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Argument 'value' is required for fill_field.")

        # Check sensitive field
        if is_sensitive_field(selector=req.selector, label_or_desc=req.field_description):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Security Refusal: Field '{req.selector}' is sensitive (password, card, or auth). Cannot automate.",
            )

        # Check forbidden submit/purchase
        try:
            check_forbidden_action("fill_field", target_selector=req.selector, description=req.field_description)
        except BrowserSecurityViolation as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

        # Check sensitive value
        sensitive_reason = detect_sensitive_data(req.value)
        if sensitive_reason:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Privacy Refusal: Proposed value contains sensitive credentials ({sensitive_reason}). Cannot automate.",
            )

        desc = f"Fill field '{req.field_description or req.selector}' on approved domain '{req.approved_domain}'. (Manual submit required)"
        pending = confirmation_manager.create_pending_action(
            tool_name="browser_fill_field",
            arguments={
                "selector": req.selector.strip(),
                "value": req.value,
                "approved_domain": req.approved_domain,
            },
            description=desc,
            user=user,
        )
        return BrowserPlanActionResponse(
            allowed=True,
            action_type="fill_field",
            approved_domain=req.approved_domain,
            requires_confirmation=True,
            confirmation_id=pending.confirmation_id,
            description=desc,
            warning="Notice: The final submit button must be clicked manually by you; the agent does not submit forms.",
        )

    elif act == "read_page":
        if req.url:
            try:
                validate_approved_url(req.url, req.approved_domain)
            except DomainSecurityViolation as e:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))

        return BrowserPlanActionResponse(
            allowed=True,
            action_type="read_page",
            approved_domain=req.approved_domain,
            requires_confirmation=False,
            description="Read visible text from approved page. Page text is treated as untrusted reference data.",
        )

    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported browser action '{req.action_type}'. Approved actions: navigate, read_page, fill_field.",
        )


# --- Phase 9: User Data Controls, Backup & Recovery Endpoints ---

@router.get("/data/locations", response_model=DataLocationsResponse, tags=["Data Management"])
async def get_data_locations_endpoint(user: UserIdentity = Depends(require_user)) -> DataLocationsResponse:
    """View all local filesystem paths where user data is stored."""
    locs = user_data_manager.get_data_locations(user=user)
    return DataLocationsResponse(**locs)


@router.get("/data/export", response_model=DataExportResponse, tags=["Data Management"])
async def export_user_data_endpoint(user: UserIdentity = Depends(require_user)) -> DataExportResponse:
    """
    Export all user-owned notes, memories, and reminders in clean JSON format.
    Strictly excludes secrets, API keys, and credentials.
    """
    data = user_data_manager.export_user_data(user=user)
    return DataExportResponse(**data)


@router.post("/data/clear", response_model=DataClearResponse, tags=["Data Management"])
async def clear_all_data_endpoint(req: DataClearRequest, user: UserIdentity = Depends(require_user)) -> DataClearResponse:
    """
    Permanently wipe all user notes, memories, reminders, and screenshot images.
    Requires confirm=true and confirmation_text='DELETE ALL DATA'.
    """
    try:
        res = user_data_manager.clear_all_local_data(
            confirm=req.confirm,
            confirmation_text=req.confirmation_text,
            user=user,
        )
        return DataClearResponse(**res)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/data/backups", response_model=BackupListResponse, tags=["Data Management"])
async def list_backups_endpoint(user: UserIdentity = Depends(require_user)) -> BackupListResponse:
    """List all available local backup snapshots with verification status."""
    try:
        backups = user_data_manager.list_backups(user=user)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return BackupListResponse(count=len(backups), backups=backups)


@router.post("/data/backup", response_model=BackupCreateResponse, tags=["Data Management"])
async def create_backup_endpoint(req: BackupCreateRequest = BackupCreateRequest(), user: UserIdentity = Depends(require_user)) -> BackupCreateResponse:
    """
    Create a local validated backup snapshot of notes, reminders, and memories
    with a SHA-256 integrity checksum. Does NOT include secrets or credentials.
    """
    try:
        res = user_data_manager.create_backup(backup_name=req.backup_name, user=user)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return BackupCreateResponse(**res)


@router.post("/data/restore", response_model=BackupRestoreResponse, tags=["Data Management"])
async def restore_backup_endpoint(req: BackupRestoreRequest, user: UserIdentity = Depends(require_user)) -> BackupRestoreResponse:
    """
    Safely restore user data from a local backup file after checksum validation.
    Requires confirm_overwrite=true if existing data is present.
    """
    try:
        res = user_data_manager.restore_backup(
            backup_filename=req.backup_filename,
            confirm_overwrite=req.confirm_overwrite,
            user=user,
        )
        return BackupRestoreResponse(**res)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Restore failed: {e}")




# --- Universal Phase 1: Paired Devices + Device Commands ---
# A device is paired with a one-time 6-digit code, then talks to Jarvis
# with its own device secret (never a Google JWT). Commands are
# allowlisted server-side; gated commands wait for one explicit user
# confirmation each. All ids are 404 (never 403) when they belong to
# another user, so no endpoint leaks whether an id exists.

def _device_public(row: Dict[str, Any]) -> DeviceResponse:
    return DeviceResponse(
        device_id=str(row["id"]),
        name=row["name"],
        device_type=row["device_type"],
        platform=row.get("platform"),
        app_version=row.get("app_version"),
        status=row["status"],
        token_hint=row.get("token_hint"),
        last_seen_at=row.get("last_seen_at"),
        created_at=row.get("created_at"),
        live_status=row.get("last_status"),
        live_updated_at=row.get("last_updated_at"),
    )


def _command_public(row: Dict[str, Any]) -> DeviceCommandResponse:
    return DeviceCommandResponse(
        command_id=str(row["id"]),
        device_id=str(row["device_id"]),
        command_type=row["command_type"],
        arguments=row.get("arguments") or {},
        status=row["status"],
        requires_confirmation=bool(row.get("requires_confirmation")),
        created_at=row.get("created_at"),
        expires_at=row.get("expires_at"),
    )


def _command_detail(row: Dict[str, Any]) -> DeviceCommandDetailResponse:
    base = _command_public(row)
    return DeviceCommandDetailResponse(
        **base.model_dump(),
        result_output=row.get("result_output"),
        result_error=row.get("result_error"),
        delivered_at=row.get("delivered_at"),
        completed_at=row.get("completed_at"),
        updated_at=row.get("updated_at"),
    )


@router.post("/devices/pairing-code", response_model=DevicePairingCodeResponse,
             status_code=status.HTTP_201_CREATED, tags=["Devices"])
async def generate_device_pairing_code(
    request: Request,
    user: UserIdentity = Depends(require_user),
) -> DevicePairingCodeResponse:
    """Generate a one-time 6-digit pairing code (300 s). Issuing a new
    code invalidates the previous active one. Rate-limited per IP."""
    device_pairing_rate_limiter.check_request(request)
    info = get_user_store().create_pairing_code(user)
    device_pairing_rate_limiter.record_attempt(request)
    return DevicePairingCodeResponse(
        pairing_code=info["pairing_code"],
        expires_in_seconds=info["expires_in_seconds"],
    )


@router.post("/devices/pair-exchange", response_model=DevicePairExchangeResponse,
             status_code=status.HTTP_201_CREATED, tags=["Devices"])
async def exchange_device_pairing_code(
    req: DevicePairExchangeRequest,
    request: Request,
) -> DevicePairExchangeResponse:
    """Public: a bridge exchanges a pairing code for a device secret.
    The secret is returned exactly once — only its HMAC hash is stored.
    The device starts 'pending' until the user approves it."""
    device_pairing_rate_limiter.check_request(request)
    if req.device_type not in DEVICE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid device_type '{req.device_type}'. Allowed: {', '.join(sorted(DEVICE_TYPES))}.",
        )
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Device name is required.")
    store = get_user_store()
    user_ns = store.consume_pairing_code(req.pairing_code)
    if not user_ns:
        device_pairing_rate_limiter.record_failure(request)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid, expired, or already used pairing code. Please generate a fresh code.",
        )
    if len(store.list_devices(user_ns)) >= settings.DEVICE_MAX_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Device limit reached ({settings.DEVICE_MAX_PER_USER} devices per user).",
        )
    secret = generate_device_secret()
    try:
        row = store.register_device(
            user_ns, name, req.device_type,
            (req.platform.strip() if req.platform else None),
            (req.app_version.strip() if req.app_version else None),
            hash_device_secret(secret), token_hint_for_secret(secret),
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    return DevicePairExchangeResponse(
        device_id=str(row["id"]),
        name=row["name"],
        device_type=row["device_type"],
        status=row["status"],
        device_secret=secret,
        created_at=row.get("created_at"),
    )


@router.post("/devices/link", response_model=DeviceLinkResponse,
             status_code=status.HTTP_201_CREATED, tags=["Devices"])
async def link_companion_device(
    req: DeviceLinkRequest,
    request: Request,
    user: UserIdentity = Depends(require_user),
) -> DeviceLinkResponse:
    """Lock-and-key: a signed-in Companion links THIS browser as a device
    using a one-time code generated on another device of the SAME user
    (POST /api/devices/pairing-code). The code is single-use and short
    lived; it is consumed here, so a code from another user's device can
    never link (the code's owner must match the caller), and a guessed
    code is rate-limited like the bridge exchange. The device starts
    'pending' until the user approves it — on the device that generated
    the code — so a mistyped code cannot link silently. The device
    secret is returned exactly once; the Companion stores it locally to
    poll for relayed commands. app_version is set server-side to
    'companion-web-1.0' so linked browsers are distinguishable from
    bridge machines."""
    device_pairing_rate_limiter.check_request(request)
    if req.device_type not in DEVICE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid device_type '{req.device_type}'. Allowed: {', '.join(sorted(DEVICE_TYPES))}.",
        )
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Device name is required.")
    store = get_user_store()
    user_ns = store.consume_pairing_code(req.pairing_code)
    if not user_ns or user_ns != user.namespace:
        device_pairing_rate_limiter.record_failure(request)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid, expired, or already used code. Please generate a fresh code on your other device.",
        )
    if len(store.list_devices(user)) >= settings.DEVICE_MAX_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Device limit reached ({settings.DEVICE_MAX_PER_USER} devices per user).",
        )
    secret = generate_device_secret()
    try:
        row = store.register_device(
            user, name, req.device_type,
            (req.platform.strip() if req.platform else None),
            COMPANION_APP_VERSION,
            hash_device_secret(secret), token_hint_for_secret(secret),
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    return DeviceLinkResponse(
        device_id=str(row["id"]),
        name=row["name"],
        device_type=row["device_type"],
        status=row["status"],
        device_secret=secret,
        created_at=row.get("created_at"),
    )


@router.get("/devices", response_model=List[DeviceResponse], tags=["Devices"])
async def list_devices_endpoint(user: UserIdentity = Depends(require_user)) -> List[DeviceResponse]:
    """The caller's paired devices (public fields only)."""
    return [_device_public(r) for r in get_user_store().list_devices(user)]


@router.post("/devices/{device_id}/approve", response_model=DeviceResponse, tags=["Devices"])
async def approve_device_endpoint(
    device_id: str,
    user: UserIdentity = Depends(require_user),
) -> DeviceResponse:
    """Approve a pending device so it may poll for commands. 404 when the
    device is not yours, not found, or already approved."""
    row = get_user_store().approve_device(user, device_id.strip())
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found.")
    return _device_public(row)


@router.delete("/devices/{device_id}", tags=["Devices"])
async def delete_device_endpoint(
    device_id: str,
    user: UserIdentity = Depends(require_user),
):
    """Revoke a device: its secret stops working immediately and its open
    commands are cancelled. 404 when the device is not yours."""
    if not get_user_store().delete_device(user, device_id.strip()):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found.")
    return {"deleted": True}


@router.post("/devices/heartbeat", response_model=DeviceHeartbeatResponse, tags=["Devices"])
async def device_heartbeat_endpoint(
    device: DeviceIdentity = Depends(require_device),
) -> DeviceHeartbeatResponse:
    """Bridge heartbeat: refreshes last_seen_at. No approval needed."""
    row = get_user_store().touch_device_last_seen(device.user_ns, device.device_id)
    return DeviceHeartbeatResponse(last_seen_at=row.get("last_seen_at") if row else None)


@router.post("/devices/{device_id}/status", response_model=DeviceStatusReportResponse, tags=["Devices"])
async def report_device_status_endpoint(
    device_id: str,
    body: Dict[str, Any],
    device: DeviceIdentity = Depends(require_device),
) -> DeviceStatusReportResponse:
    """Bridge live-status report: store a sanitized snapshot for this device.

    The path device must be the authenticated bridge's own device (403
    otherwise). The body is capped at ~4KB; only the contract keys survive
    sanitization and ``reported_at`` is stamped server-side (any client
    timestamp is ignored). Also touches last_seen.
    """
    if str(device.device_id) != device_id.strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A device can only report status for itself.",
        )
    if not isinstance(body, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Live status must be a JSON object.")
    if len(json.dumps(body).encode("utf-8")) > LIVE_STATUS_MAX_JSON_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Live status is too large (max {LIVE_STATUS_MAX_JSON_BYTES} bytes).",
        )
    try:
        clean = sanitize_live_status(body)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    clean["reported_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    store = get_user_store()
    row = store.update_device_status(device.user_ns, device.device_id, clean)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found.")
    store.touch_device_last_seen(device.user_ns, device.device_id)
    return DeviceStatusReportResponse(status="ok", device_id=device.device_id,
                                      received_at=clean["reported_at"])


@router.get("/devices/{device_id}/status", response_model=DeviceLiveStatusResponse, tags=["Devices"])
async def get_device_status_endpoint(
    device_id: str,
    user: UserIdentity = Depends(require_user),
) -> DeviceLiveStatusResponse:
    """One of the caller's devices with its last reported live status.
    Another user's device is 404, never 403. ``live_status`` is null
    until the bridge reports once."""
    row = get_user_store().get_device(user, device_id.strip())
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found.")
    updated_at = row.get("last_updated_at")
    age = None
    if updated_at:
        try:
            dt = datetime.datetime.fromisoformat(str(updated_at))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            age = max(0, int((datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds()))
        except ValueError:
            age = None
    return DeviceLiveStatusResponse(
        device_id=str(row["id"]),
        name=row["name"],
        status=row["status"],
        last_seen_at=row.get("last_seen_at"),
        live_status=row.get("last_status"),
        live_updated_at=updated_at,
        live_age_seconds=age,
    )


@router.post("/commands", response_model=DeviceCommandResponse,
             status_code=status.HTTP_201_CREATED, tags=["Device Commands"])
async def enqueue_command_endpoint(
    req: DeviceCommandCreateRequest,
    user: UserIdentity = Depends(require_user),
) -> DeviceCommandResponse:
    """Enqueue a command for one of the caller's devices. Unknown types
    and bad arguments are 400; an unapproved device is 409; another
    user's device is 404. requires_confirmation is computed server-side.
    Caps: 100 open commands per device, 20 pending_confirmation per user.
    A linked Companion target only accepts the phone allowlist
    (``validate_phone_command_args``); a bridge target keeps the laptop
    allowlist (``validate_device_command_args``)."""
    store = get_user_store()
    device = store.get_device(user, req.device_id.strip())
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found.")
    if device["status"] != "approved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Device is not approved yet. Approve it before sending commands.",
        )
    if target_kind_for_device(device) == "companion":
        try:
            validated = validate_phone_command_args(req.command_type, req.arguments or {})
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    else:
        if req.command_type not in DEVICE_COMMAND_ALLOWLIST:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown command type '{req.command_type}'. Allowed: {', '.join(sorted(DEVICE_COMMAND_ALLOWLIST))}.",
            )
        try:
            validated = validate_device_command_args(req.command_type, req.arguments or {})
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    gated = requires_confirmation_for(req.command_type)
    open_cmds = store.list_commands(user, device_id=str(device["id"]))
    open_count = sum(1 for c in open_cmds
                     if c["status"] in ("pending_confirmation", "queued", "delivered"))
    if open_count >= settings.DEVICE_MAX_OPEN_COMMANDS_PER_DEVICE:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many open commands for this device ({settings.DEVICE_MAX_OPEN_COMMANDS_PER_DEVICE}).",
        )
    if gated:
        pending_count = sum(
            1 for c in store.list_commands(user, status="pending_confirmation")
            if c["status"] == "pending_confirmation"
        )
        if pending_count >= 20:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many commands awaiting confirmation (20). Confirm or cancel some first.",
            )
    row = store.enqueue_command(user, str(device["id"]), req.command_type, validated, gated)
    return _command_public(row)


@router.get("/commands", response_model=List[DeviceCommandResponse], tags=["Device Commands"])
async def list_commands_endpoint(
    device_id: Optional[str] = Query(None, description="Only this device's commands."),
    status_filter: Optional[str] = Query(None, alias="status", description="Filter by command status."),
    limit: int = Query(50, ge=1, le=100),
    user: UserIdentity = Depends(require_user),
) -> List[DeviceCommandResponse]:
    """The caller's commands, newest first. A device_id filter is
    ownership-checked (another user's device is 404)."""
    store = get_user_store()
    if device_id is not None:
        if not store.get_device(user, device_id.strip()):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found.")
    rows = store.list_commands(user, device_id=device_id, status=status_filter, limit=limit)
    return [_command_public(r) for r in rows]


@router.get("/commands/{command_id}", response_model=DeviceCommandDetailResponse, tags=["Device Commands"])
async def get_command_endpoint(
    command_id: str,
    user: UserIdentity = Depends(require_user),
) -> DeviceCommandDetailResponse:
    """One command with delivery/result detail. 404 when not yours."""
    row = get_user_store().get_command(user, command_id.strip())
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Command not found.")
    return _command_detail(row)


@router.post("/commands/{command_id}/confirm", response_model=DeviceCommandDetailResponse, tags=["Device Commands"])
async def confirm_command_endpoint(
    command_id: str,
    req: DeviceCommandConfirmRequest,
    user: UserIdentity = Depends(require_user),
) -> DeviceCommandDetailResponse:
    """Approve (queues) or deny exactly one pending_confirmation command.
    409 when the command is not awaiting confirmation. Deliberately
    separate from the in-memory POST /api/confirm flow."""
    store = get_user_store()
    row = store.get_command(user, command_id.strip())
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Command not found.")
    if row["status"] != "pending_confirmation":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Command is not awaiting confirmation (status: {row['status']}).",
        )
    updated = store.confirm_command(user, command_id.strip(), req.approve)
    if not updated:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Command is not awaiting confirmation.")
    return _command_detail(updated)


@router.post("/commands/{command_id}/cancel", response_model=DeviceCommandDetailResponse, tags=["Device Commands"])
async def cancel_command_endpoint(
    command_id: str,
    user: UserIdentity = Depends(require_user),
) -> DeviceCommandDetailResponse:
    """Cancel an open command. 409 when it is already terminal."""
    store = get_user_store()
    row = store.get_command(user, command_id.strip())
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Command not found.")
    if row["status"] in ("succeeded", "failed", "expired", "cancelled", "denied"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Command is already {row['status']} and cannot be cancelled.",
        )
    updated = store.cancel_command(user, command_id.strip())
    if not updated:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Command cannot be cancelled.")
    return _command_detail(updated)


@router.post("/devices/commands", response_model=DeviceCommandResponse,
             status_code=status.HTTP_201_CREATED, tags=["Devices"])
async def send_device_command_endpoint(
    req: DeviceCommandSendRequest,
    device: DeviceIdentity = Depends(require_device),
) -> DeviceCommandResponse:
    """Piece 10: an approved bridge addresses a command to a linked
    Companion of the SAME user (laptop-to-phone). The caller device must
    be approved (403); exactly one of device_id/device_name is required
    (400); the target must be a linked Companion (400 otherwise) and
    approved (409); only the phone allowlist is accepted (400 naming the
    allowed phone actions). Same caps as the user enqueue: 100 open
    commands per device, 20 pending_confirmation per user."""
    if not device.is_approved:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="device_not_approved: this device has not been approved yet.",
        )
    has_id = bool(req.device_id and req.device_id.strip())
    has_name = bool(req.device_name and req.device_name.strip())
    if has_id == has_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Exactly one of device_id or device_name is required.",
        )
    store = get_user_store()
    target = None
    if has_id:
        target = store.get_device(device.user_ns, req.device_id.strip())
        if not target:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found.")
    else:
        matches = [d for d in store.list_devices(device.user_ns)
                   if d.get("name") == req.device_name.strip()]
        if not matches:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found.")
        if len(matches) > 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Multiple devices named '{req.device_name.strip()}'. Use device_id instead.",
            )
        target = matches[0]
    if target_kind_for_device(target) != "companion":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This endpoint can only address a linked Companion (phone/browser).",
        )
    if target["status"] != "approved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Device is not approved yet. Approve it before sending commands.",
        )
    if req.command_type not in PHONE_COMMAND_ALLOWLIST:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown phone command type '{req.command_type}'. "
                   f"Allowed phone actions: {', '.join(sorted(PHONE_COMMAND_ALLOWLIST))}.",
        )
    try:
        validated = validate_phone_command_args(req.command_type, req.arguments or {})
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    gated = requires_confirmation_for(req.command_type)
    open_cmds = store.list_commands(device.user_ns, device_id=str(target["id"]))
    open_count = sum(1 for c in open_cmds
                     if c["status"] in ("pending_confirmation", "queued", "delivered"))
    if open_count >= settings.DEVICE_MAX_OPEN_COMMANDS_PER_DEVICE:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many open commands for this device ({settings.DEVICE_MAX_OPEN_COMMANDS_PER_DEVICE}).",
        )
    if gated:
        pending_count = sum(
            1 for c in store.list_commands(device.user_ns, status="pending_confirmation")
            if c["status"] == "pending_confirmation"
        )
        if pending_count >= 20:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many commands awaiting confirmation (20). Confirm or cancel some first.",
            )
    row = store.enqueue_command(device.user_ns, str(target["id"]), req.command_type, validated, gated)
    return _command_public(row)


@router.get("/devices/commands/pending", response_model=PendingDeviceCommandsResponse, tags=["Devices"])
async def poll_pending_commands_endpoint(
    device: DeviceIdentity = Depends(require_device),
) -> PendingDeviceCommandsResponse:
    """Bridge poll: atomically claims up to 10 queued commands (oldest
    first) as delivered. 403 until the device is approved. Never returns
    pending_confirmation commands. Also refreshes last_seen_at."""
    if not device.is_approved:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="device_not_approved: this device has not been approved yet.",
        )
    rows = get_user_store().claim_pending_commands(device.user_ns, device.device_id)
    return PendingDeviceCommandsResponse(commands=[
        {"command_id": str(r["id"]), "command_type": r["command_type"],
         "arguments": r.get("arguments") or {}, "enqueued_at": r.get("created_at")}
        for r in rows
    ])


@router.post("/devices/commands/{command_id}/result", response_model=DeviceCommandResultResponse, tags=["Devices"])
async def report_command_result_endpoint(
    command_id: str,
    req: DeviceCommandResultRequest,
    device: DeviceIdentity = Depends(require_device),
) -> DeviceCommandResultResponse:
    """A bridge reports the outcome of a command it claimed. Only the
    owning device, only from 'delivered' — anything else is 404/409.
    Output is truncated to 4096 chars by the store."""
    store = get_user_store()
    row = store.get_command(device.user_ns, command_id.strip())
    if not row or str(row["device_id"]) != device.device_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Command not found.")
    if row["status"] != "delivered":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Command cannot accept a result in status '{row['status']}' (must be delivered).",
        )
    updated = store.report_command_result(
        device.user_ns, device.device_id, command_id.strip(),
        req.status, req.output, req.error,
    )
    if not updated:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Command cannot accept a result.")
    return DeviceCommandResultResponse(command_id=str(updated["id"]), status=updated["status"])


# --- Library view: read-only notes API ---

@router.get("/notes", response_model=List[NoteListItem], tags=["Notes"])
async def list_notes_endpoint(
    limit: int = Query(50, ge=1, le=100),
    user: UserIdentity = Depends(require_user),
) -> List[NoteListItem]:
    """The caller's notes for the Library view (read-only via API)."""
    items = get_user_store().list_notes(user)[:limit]
    return [NoteListItem(
        filename=i["filename"], title=i.get("title") or i["filename"],
        content=i.get("content") or "", modified_at=i.get("modified_at"),
    ) for i in items]


@router.get("/notes/search", tags=["Notes"])
async def search_notes_endpoint(
    q: str = Query(..., min_length=1, max_length=200),
    user: UserIdentity = Depends(require_user),
):
    """Search the caller's notes (read-only via API)."""
    return get_user_store().search_notes(user, q)

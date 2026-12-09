from pathlib import Path
from typing import Optional
import difflib
import logging
import os
from pydantic_settings import BaseSettings, SettingsConfigDict


# .env lives at the repo root, but the server runs from backend/ (where `app`
# is a top-level package), so a plain env_file=".env" only loads when the
# working directory happens to be the repo root. Anchor the repo-root .env to
# this file's location so the documented `copy .env.example .env` flow works
# from either directory; a .env in the working directory is read after it
# and overrides it (pydantic-settings: later files win).
_REPO_ROOT = Path(__file__).resolve().parents[3]


class ConfigurationError(Exception):
    """Raised when application configuration contains unsafe or fatal values."""


class Settings(BaseSettings):
    """Application configuration loaded from environment variables and .env file."""

    model_config = SettingsConfigDict(
        env_file=(_REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Server settings (always bind to localhost by default)
    HOST: str = "127.0.0.1"
    PORT: int = 8000
    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"
    ALLOW_REMOTE_ACCESS: bool = False  # Strictly local-only by default

    # --- Cloud-first mode (Phase 12) -------------------------------------
    # CLOUD_MODE=true is how the backend runs on Vercel serverless:
    # Google sign-in is mandatory for every AI/data endpoint, and all user
    # data is namespaced per Google account. Local
    # mode (CLOUD_MODE=false, the default) keeps the old behaviour: loopback
    # requests from the owner's own laptop are trusted without sign-in, so
    # local development and the existing test suite keep working.
    CLOUD_MODE: bool = False
    # --- Cloud Run hybrid (2026-12-10) ---------------------------------
    # The chat service also runs as a persistent server on Cloud Run
    # (same FastAPI app, same routes/auth/Postgres). Cloud Run's host
    # is a single exact ``*.run.app`` hostname — configure it here so
    # ``is_allowed_host`` accepts exactly that host and no other
    # ``*.run.app`` host. Unset = no Cloud Run host is accepted.
    CLOUD_RUN_HOST: Optional[str] = None
    # Chat time budgets, env-driven so Vercel and Cloud Run differ:
    # Vercel Hobby kills functions at 10s, so the defaults keep one
    # request inside that wall (9s overall, 3s per model attempt).
    # Cloud Run has no 10s wall — set CHAT_TIME_BUDGET_SECONDS=60 and
    # CHAT_PER_MODEL_TIMEOUT_SECONDS=7 there (see
    # backend/deploy-cloudrun.sh). Read LIVE from settings by
    # gemini_errors / agent_service on every call; the module constants
    # in gemini_errors.py are only the documented Vercel defaults.
    CHAT_TIME_BUDGET_SECONDS: float = 9.0
    CHAT_PER_MODEL_TIMEOUT_SECONDS: float = 3.0
    # Secret used to sign Jarvis session JWTs (HS256) and, as a fallback, to
    # derive the BYOK encryption key. REQUIRED in cloud mode; generate a
    # long random value. Never
    # commit it, never log it. Rotating it signs everyone out and makes
    # previously stored BYOK keys undecryptable (users re-enter their key).
    SESSION_SECRET: Optional[str] = None
    SESSION_TIMEOUT_SECONDS: int = 86400  # 24 hours per sign-in session
    # Optional dedicated Fernet key (base64 urlsafe 32 bytes) for encrypting
    # stored BYOK Gemini keys. If unset, one is derived from SESSION_SECRET.
    KEY_ENCRYPTION_KEY: Optional[str] = None
    # Google sign-in (login) flow. Separate purpose from the read-only
    # Gmail/Calendar OAuth below: scopes are only openid/email/profile.
    GOOGLE_LOGIN_REDIRECT_URI: str = "http://127.0.0.1:8000/api/auth/login/callback"
    GOOGLE_LOGIN_SCOPES: list[str] = ["openid", "email", "profile"]
    # Public frontend origin users are sent back to after Google sign-in.
    FRONTEND_URL: str = "https://jarvis-kumar-shaurya.vercel.app"
    # Per-user Gemini usage caps (BYOK keys are the user's own, so these are
    # abuse/fat-finger guards, not billing controls). In-memory only: they
    # reset on restart/redeploy and do not sync across instances.
    GEMINI_CALLS_PER_USER_PER_HOUR: int = 30
    GEMINI_CALLS_PER_USER_PER_DAY: int = 100
    # Per-user web-search caps (the owner's shared SEARCH_API_KEY pays for
    # every search, so each user gets their own guard). Enforced by the
    # usage limiter with kind="search".
    SEARCH_CALLS_PER_USER_PER_HOUR: int = 30
    SEARCH_CALLS_PER_USER_PER_DAY: int = 100

    # --- External storage (Vercel serverless) ---------------------------
    # DATABASE_URL: Postgres connection string (Neon — see README).
    # REQUIRED in production on Vercel: serverless functions have no
    # persistent filesystem, so all per-user data (notes, memories,
    # reminders, encrypted BYOK keys, chat history, action log) lives in
    # Postgres. When unset, Jarvis uses local per-user files instead, so
    # local `uvicorn` dev and tests work with zero setup.
    DATABASE_URL: Optional[str] = None

    # Gemini API settings
    # NOTE (Phase 12, BYOK): GEMINI_API_KEY is NO LONGER USED. Every user
    # brings their own Gemini key, stored encrypted per user. A server/owner
    # key is deliberately not a fallback: one shared key would let any
    # signed-in user spend the owner's quota. Leave this unset.
    GEMINI_API_KEY: Optional[str] = None
    # gemini-3.8-flash is the current default: Google retired the previous
    # 2.5 default for new users (API 404 "model is no longer available").
    GEMINI_MODEL: str = "gemini-3.8-flash"
    # Optional fallback model. It is a member of the model chain
    # (backend/app/core/gemini_errors.py MODEL_CHAIN): a chat call walks
    # every currently-available model, fastest first, until one replies,
    # so the fallback is tried in its ordered position — not once, after
    # a retry, as before. Empty (default) = the chain is just the
    # curated list; when every model fails, the friendly busy message
    # is shown. Google's docs point new projects at
    # gemini-3.5-flash-lite as well as gemini-3.8-flash.
    GEMINI_FALLBACK_MODEL: str = ""

    # Storage paths
    WORKSPACE_DIR: Path = Path("./workspace")
    NOTES_DIR: Path = Path("./notes")
    SCREENSHOTS_DIR: Path = Path("./screenshots")
    DATA_DIR: Path = Path("./data")
    BACKUPS_DIR: Path = Path("./backups")
    REMINDERS_FILE: Path = Path("./data/reminders.json")
    MEMORIES_FILE: Path = Path("./data/memories.json")
    # Piece 27: per-user quick-action shortcuts (short label + full prompt).
    SHORTCUTS_FILE: Path = Path("./data/shortcuts.json")
    ACTION_LOG_FILE: Path = Path("./logs/actions.jsonl")

    # Feature Flags & Settings
    MEMORY_ENABLED: bool = True

    # Search Provider Settings (Phase 5)
    SEARCH_PROVIDER: str = "tavily"  # "tavily", "google_custom_search", or "brave"
    SEARCH_API_KEY: Optional[str] = None
    SEARCH_ENGINE_ID: Optional[str] = None  # Google Custom Search CX
    SEARCH_TIMEOUT_SECONDS: float = 8.0
    MAX_SEARCH_RESULTS: int = 5
    MAX_SEARCH_QUERY_LENGTH: int = 200

    # Upstash Redis (optional, chat-timeout work 2026-12-09) -------------
    # Serverless cache in front of Neon Postgres for the chat hot path:
    # the encrypted BYOK key blob (already Fernet-encrypted at rest — a
    # raw key NEVER goes in Redis) and the per-user usage counters. Both
    # env vars must be set or Redis is dormant and everything behaves
    # exactly as before (Postgres only). Same vars as StorageVault's
    # Upstash setup, but a SEPARATE database/token for Jarvis — never
    # reuse another project's token. If Redis is down or slow, every call
    # fails open to Postgres; a Redis outage never breaks chat.
    UPSTASH_REDIS_REST_URL: Optional[str] = None
    UPSTASH_REDIS_REST_TOKEN: Optional[str] = None

    # --- Push notifications (Piece 8, Phase 1) ---------------------------
    # VAPID keys for Web Push. The subject is the app URL
    # (https://jarvis-kumar-shaurya.vercel.app/) — a URL is a valid VAPID
    # subject; never a personal email. Keys come only from env vars, are
    # never committed, and are never logged.
    VAPID_PUBLIC_KEY: Optional[str] = None
    VAPID_PRIVATE_KEY: Optional[str] = None
    VAPID_SUBJECT: Optional[str] = None

    # --- Piece 18: scheduled background due checks -----------------------
    # CRON_SECRET is auto-generated by Vercel when cron jobs are
    # configured; Vercel cron sends it as
    # ``Authorization: Bearer <CRON_SECRET>`` on each scheduled call.
    # JARVIS_CRON_SECRET is set manually on Vercel and is used by the
    # runtime cron (the 20-minute check). Both come only from env vars,
    # are never committed, and are never logged.
    CRON_SECRET: Optional[str] = None
    JARVIS_CRON_SECRET: Optional[str] = None

    # Google OAuth & Integrations (Phase 6 - Read-Only Gmail & Calendar)
    GOOGLE_CLIENT_ID: Optional[str] = None
    GOOGLE_CLIENT_SECRET: Optional[str] = None
    GOOGLE_REDIRECT_URI: str = "http://127.0.0.1:8000/api/auth/google/callback"
    GOOGLE_CREDENTIAL_FALLBACK_OPT_IN: bool = False
    GOOGLE_FALLBACK_TOKEN_FILE: Path = Path("./data/protected_google_token.json")
    GOOGLE_OAUTH_SCOPES: list[str] = [
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/calendar.readonly",
        # Piece 4: Google Workspace read-only scopes. The existing two
        # stay first and in order. All scopes are read-only; existing
        # users must re-connect once to grant the new ones.
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/documents.readonly",
        "https://www.googleapis.com/auth/spreadsheets.readonly",
        "https://www.googleapis.com/auth/presentations.readonly",
        "https://www.googleapis.com/auth/contacts.readonly",
        "https://www.googleapis.com/auth/tasks.readonly",
        "https://www.googleapis.com/auth/forms.body.readonly",
        "https://www.googleapis.com/auth/forms.responses.readonly",
    ]
    MAX_GMAIL_RESULTS: int = 10
    MAX_CALENDAR_RESULTS: int = 25

    # Security limits & Rate limits (Phase 9 Hardening)
    MAX_FILE_READ_BYTES: int = 1024 * 1024  # 1 MB max file read size
    MAX_REQUEST_LENGTH: int = 4096  # Max user input text length
    MAX_REQUEST_BODY_BYTES: int = 2 * 1024 * 1024  # 2 MB max request body payload
    MAX_PAGE_TEXT_CHARS: int = 50000  # 50,000 max characters from browser page
    CONFIRMATION_TIMEOUT_SECONDS: int = 300  # 5 minutes validity for confirmations
    AUTH_FAILURE_RATE_LIMIT: int = 5  # Max authentication failures before temporary block
    AUTH_FAILURE_WINDOW_SECONDS: int = 60  # Rate limit window in seconds

    # Remote Pairing & Tailscale Private Connection (Phase 11)
    ALLOWED_ORIGINS: list[str] = []  # Extra origins permitted in addition to verified Vercel production/preview
    TAILSCALE_HOST: Optional[str] = None  # Optional explicit Tailscale machine domain (e.g. laptop.tailnet.ts.net)
    REMOTE_PAIRING_CODE_TIMEOUT_SECONDS: int = 300  # 5 minutes for short-lived pairing code
    REMOTE_SESSION_TIMEOUT_SECONDS: int = 3600  # 1 hour for in-memory session token
    PAIRING_RATE_LIMIT: int = 5  # Max 5 failed pairing attempts
    PAIRING_RATE_LIMIT_WINDOW_SECONDS: int = 60  # 60s window for pairing rate limit

    # --- Universal Phase 1: paired devices + device commands -----------
    # Device commands expire lazily (enforced at claim/list time; no cron).
    DEVICE_COMMAND_TTL_SECONDS: int = 3600  # 1 hour for a queued command
    DEVICE_MAX_PER_USER: int = 10  # Max paired devices per user
    DEVICE_MAX_OPEN_COMMANDS_PER_DEVICE: int = 100  # Max open commands per device

    def resolve_paths(self) -> None:
        """Resolve and initialize runtime directories."""
        self.WORKSPACE_DIR = self.WORKSPACE_DIR.resolve()
        self.NOTES_DIR = self.NOTES_DIR.resolve()
        self.SCREENSHOTS_DIR = self.SCREENSHOTS_DIR.resolve()
        self.DATA_DIR = self.DATA_DIR.resolve()
        self.BACKUPS_DIR = self.BACKUPS_DIR.resolve()
        self.REMINDERS_FILE = self.REMINDERS_FILE.resolve()
        self.MEMORIES_FILE = self.MEMORIES_FILE.resolve()
        self.SHORTCUTS_FILE = self.SHORTCUTS_FILE.resolve()
        self.GOOGLE_FALLBACK_TOKEN_FILE = self.GOOGLE_FALLBACK_TOKEN_FILE.resolve()
        self.ACTION_LOG_FILE = self.ACTION_LOG_FILE.resolve()

        # Best-effort only: Vercel serverless functions run on a read-only
        # filesystem (only /tmp is writable), and the local data dirs are
        # not in the deployment at all. Creating them must never crash the
        # import — in cloud mode all user data lives in Postgres anyway.
        # Locally these mkdirs succeed exactly as before.
        for _d in (
            self.WORKSPACE_DIR,
            self.NOTES_DIR,
            self.SCREENSHOTS_DIR,
            self.DATA_DIR,
            self.BACKUPS_DIR,
            self.ACTION_LOG_FILE.parent,
        ):
            try:
                _d.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass

    def validate_configuration(self) -> list[str]:
        """
        Validate application configuration for security and release readiness.
        Raises ConfigurationError for fatal misconfigurations;
        returns a list of informational warnings for non-fatal states.
        """
        warnings: list[str] = []

        # 1. Localhost binding security check
        loopback_hosts = {"127.0.0.1", "localhost", "::1"}
        if self.HOST not in loopback_hosts and not self.ALLOW_REMOTE_ACCESS and not self.CLOUD_MODE:
            raise ConfigurationError(
                f"Security Violation: Backend is configured to bind to '{self.HOST}'. "
                "Jarvis must bind strictly to 127.0.0.1 (localhost) by default to prevent "
                "unauthorized network access. Set ALLOW_REMOTE_ACCESS=true to explicitly override."
            )

        # 1b. Cloud mode: sign-in must be possible — a missing/short
        # SESSION_SECRET is fatal: without it no session JWT can be issued
        # and no BYOK key can be encrypted, so a cloud deploy would be
        # silently broken. (DATABASE_URL stays a loud warning, not fatal:
        # the test suite intentionally boots CLOUD_MODE with the file
        # backend, and raising here would make that impossible.)
        if self.CLOUD_MODE:
            if not self.SESSION_SECRET or len(self.SESSION_SECRET) < 32:
                raise ConfigurationError(
                    "CLOUD_MODE is on but SESSION_SECRET is missing or shorter "
                    "than 32 characters. Google sign-in sessions cannot be "
                    "issued until a long random SESSION_SECRET is set."
                )
            if not self.DATABASE_URL:
                warnings.append(
                    "Warning: CLOUD_MODE is on but DATABASE_URL is not set. User data "
                    "will be written to the local filesystem, which DOES NOT PERSIST on "
                    "Vercel serverless — set DATABASE_URL (Neon Postgres) before "
                    "deploying, or data will be lost between invocations."
                )
            # NOTE: no HOST check here. On Vercel serverless the platform
            # owns the listener — HOST binding does not apply — so a
            # loopback HOST default is expected and must not warn.

        # 2. Port validation
        if not (1 <= self.PORT <= 65535):
            raise ConfigurationError(f"Invalid PORT {self.PORT}: port must be between 1 and 65535.")

        # 3. Search provider validation
        allowed_providers = {"tavily", "google_custom_search", "brave"}
        if self.SEARCH_PROVIDER not in allowed_providers:
            raise ConfigurationError(
                f"Invalid SEARCH_PROVIDER '{self.SEARCH_PROVIDER}'. "
                f"Supported providers: {', '.join(sorted(allowed_providers))}."
            )

        # 4. Informational checks
        if self.GEMINI_API_KEY and self.GEMINI_API_KEY.strip() not in ("", "your_gemini_api_key_here"):
            warnings.append(
                "Notice: GEMINI_API_KEY is set but is IGNORED since Phase 12 (BYOK). "
                "Each user brings their own Gemini key; there is no server/owner key "
                "path. Remove it from your environment to avoid confusion."
            )

        if self.GOOGLE_CLIENT_ID and not self.GOOGLE_CLIENT_SECRET:
            warnings.append(
                "Warning: GOOGLE_CLIENT_ID is defined but GOOGLE_CLIENT_SECRET is missing. "
                "Google OAuth login will not complete without client secret."
            )

        return warnings


settings = Settings()
settings.resolve_paths()


def _warn_unknown_env_keys() -> None:
    """Log likely env-var typos at startup.

    ``extra="ignore"`` (kept deliberately: Vercel injects extra vars, and
    ``forbid`` would break deploys) silently swallows misspelled settings
    such as ``SESSION_SECRETT``. Warn about env keys that are close
    matches to a real setting name — without failing startup. (The
    sandbox's own ``JARVIS_*`` runtime variables are not settings and
    are deliberately not flagged.)
    """
    fields = {name.upper() for name in Settings.model_fields}
    suspects: list[str] = []
    for key in sorted(os.environ):
        upper = key.upper()
        if upper in fields:
            continue
        if difflib.get_close_matches(upper, fields, n=1, cutoff=0.75):
            suspects.append(key)
    if suspects:
        logging.getLogger("jarvis").warning(
            "Unknown environment variable(s) ignored (possible typo of a "
            "Jarvis setting): %s",
            ", ".join(suspects),
        )


_warn_unknown_env_keys()

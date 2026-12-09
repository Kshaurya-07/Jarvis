import secrets
import time
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.user_context import LOCAL_OWNER_SUB, resolve_user


class PendingAction(BaseModel):
    """Represents a state-changing action that requires explicit user confirmation."""
    confirmation_id: str
    tool_name: str
    arguments: Dict[str, Any]
    description: str
    created_at: float = Field(default_factory=time.time)
    expires_at: float
    confirmed: bool = False
    # Google `sub` namespace of the user who requested it (None = legacy/local).
    # A confirmation can only be approved by the user who created it.
    user_sub: Optional[str] = None
    # Piece 21: opaque namespace of the user who staged it — the same
    # namespace the user's data lives under (``user_<hash>`` for Google
    # users, the same value for their extension tokens, ``"local-owner"``
    # for the local owner). Extension-token identities carry no Google
    # `sub`, so without this the Companion could never list their
    # actions. None = staged before Piece 21 (treated as local-only).
    user_ns: Optional[str] = None
    # Where the action was staged from, so the Companion can label it:
    # "companion" (Google-signed-in Companion/chat), "extension"
    # (browser extension token), "local" (local owner / legacy).
    source: str = "local"


class ConfirmationManager:
    """Manages pending confirmations for state-changing tools (e.g. app opening, screenshots)."""

    def __init__(self, timeout_seconds: Optional[int] = None):
        self._timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.CONFIRMATION_TIMEOUT_SECONDS
        )
        self._pending: Dict[str, PendingAction] = {}

    def create_pending_action(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        description: str,
        user: Optional[Any] = None,
    ) -> PendingAction:
        """Create and store a pending action requiring confirmation."""
        self.cleanup_expired()

        # Safe arguments copy (remove any confirmation_id from comparison)
        safe_args = {k: v for k, v in arguments.items() if k != "confirmation_id"}

        conf_id = f"conf_{secrets.token_hex(16)}"
        # Piece 20: namespace-only identities (extension tokens) have no
        # `.sub`, so getattr degrades their actions to unscoped — the
        # same as legacy/local actions. For a Google UserIdentity this
        # returns .sub unchanged, so JWT behaviour is identical.
        # Piece 21: attribute the action to the staging user's namespace
        # as well, so the Companion can list it for that user even when
        # it was staged by their extension token (which carries no `sub`).
        # The explicit user wins; otherwise the request context (set by
        # require_user / require_extension_user) identifies the stager.
        staged_by = user if user is not None else resolve_user(user)
        sub = getattr(staged_by, "sub", None)
        user_ns = getattr(staged_by, "namespace", None)
        if sub is not None and sub != LOCAL_OWNER_SUB:
            source = "companion"
        elif sub is None and not resolve_user(user).is_local_owner:
            source = "extension"
        else:
            source = "local"
        action = PendingAction(
            confirmation_id=conf_id,
            tool_name=tool_name,
            arguments=safe_args,
            description=description,
            created_at=time.time(),
            expires_at=time.time() + self._timeout_seconds,
            confirmed=False,
            user_sub=sub,
            user_ns=user_ns,
            source=source,
        )
        self._pending[conf_id] = action
        return action

    def get_action(self, confirmation_id: str) -> Optional[PendingAction]:
        """Retrieve a pending action by its ID if not expired."""
        self.cleanup_expired()
        return self._pending.get(confirmation_id)

    @staticmethod
    def _is_not_owner(action: PendingAction, user: Optional[Any]) -> bool:
        """True when ``user`` may not act on ``action``.

        Ownership is checked on both identifiers, and either one
        failing refuses the caller (Piece 21):
        * ``user_sub`` — the Google `sub`, when the action has one. An
          extension-token caller has no `sub`, so a Google-staged
          action stays out of its reach, exactly as in Piece 20.
        * ``user_ns`` — the opaque namespace, when the action has one.
          This is what lets a Google-signed-in user approve an action
          their extension token staged (same namespace, no `sub`), and
          stops any other user — Google or extension — from touching
          it. Actions without either identifier (legacy/local) keep
          the old behaviour: anyone holding the id may act on them.
        """
        if user is None:
            return False
        if action.user_sub is not None and action.user_sub != getattr(user, "sub", None):
            return True
        caller_ns = getattr(user, "namespace", None)
        if (
            action.user_ns is not None
            and caller_ns is not None
            and action.user_ns != caller_ns
        ):
            return True
        return False

    def confirm_action(self, confirmation_id: str, user: Optional[Any] = None) -> Optional[PendingAction]:
        """Explicitly confirm a pending action (only its owner may confirm)."""
        action = self.get_action(confirmation_id)
        if action:
            if self._is_not_owner(action, user):
                return None
            action.confirmed = True
            return action
        return None

    def validate_and_consume(
        self,
        confirmation_id: str,
        tool_name: str,
        arguments: Dict[str, Any],
        user: Optional[Any] = None,
    ) -> bool:
        """
        Validates that a valid, unexpired, confirmed token exists and matches
        the tool and arguments exactly. Consumes the token upon verification (one-time use).
        """
        self.cleanup_expired()

        action = self._pending.get(confirmation_id)
        if not action:
            return False

        # Owner check: a confirmation belongs to the user who created it.
        if self._is_not_owner(action, user):
            return False

        # Verify tool name matches
        if action.tool_name != tool_name:
            return False

        # Verify arguments match (excluding confirmation_id)
        candidate_args = {k: v for k, v in arguments.items() if k != "confirmation_id"}
        if action.arguments != candidate_args:
            return False

        # Must be confirmed
        if not action.confirmed:
            return False

        # One-time use: consume and remove
        del self._pending[confirmation_id]
        return True

    def deny_action(self, confirmation_id: str, user: Optional[Any] = None) -> bool:
        """Deny and cancel a pending action (only its owner may deny)."""
        self.cleanup_expired()
        action = self._pending.get(confirmation_id)
        if action is not None and self._is_not_owner(action, user):
            return False
        if confirmation_id in self._pending:
            del self._pending[confirmation_id]
            return True
        return False

    def list_pending(self, user: Optional[Any] = None) -> List[PendingAction]:
        """List currently active pending actions (only the caller's own).

        Piece 21 listing semantics: an action belongs to the namespace
        of the user who staged it.
        * A Google-signed-in user sees their own Google-staged actions
          (matching `user_sub`) AND actions their extension token
          staged (matching `user_ns`, same namespace, no `sub`).
        * An extension-token holder sees only their own namespace's
          actions — never another user's.
        * The local owner sees local/legacy actions only (``user_ns``
          None or ``"local-owner"``). Legacy entries (``user_sub=None``)
          belong to the local owner only: any other signed-in user
          never sees them.
        """
        self.cleanup_expired()
        items = [act for act in self._pending.values() if not act.confirmed]
        if user is None:
            return items
        if resolve_user(user).is_local_owner:
            return [
                a
                for a in items
                if a.user_ns is None
                or a.user_ns == LOCAL_OWNER_SUB
                or a.user_sub == LOCAL_OWNER_SUB
            ]
        caller_sub = getattr(user, "sub", None)
        caller_ns = getattr(user, "namespace", None)

        def _visible(a: PendingAction) -> bool:
            if (
                a.user_sub is not None
                and caller_sub is not None
                and a.user_sub == caller_sub
            ):
                return True
            if (
                a.user_ns is not None
                and caller_ns is not None
                and a.user_ns == caller_ns
            ):
                return True
            return False

        return [a for a in items if _visible(a)]

    def cleanup_expired(self) -> None:
        """Remove expired confirmations."""
        now = time.time()
        expired_ids = [k for k, v in self._pending.items() if v.expires_at < now]
        for k in expired_ids:
            del self._pending[k]


# Global instance
confirmation_manager = ConfirmationManager()

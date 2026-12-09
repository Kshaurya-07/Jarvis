import time

from app.core.confirmation import ConfirmationManager
from app.core.user_context import NamespaceIdentity, UserIdentity

USER_A = UserIdentity(sub="google-oauth2|user-a", email="a@example.com", name="User A")
USER_B = UserIdentity(sub="google-oauth2|user-b", email="b@example.com", name="User B")


def _ext_user(user: UserIdentity) -> NamespaceIdentity:
    """The namespace-only identity an extension token resolves to for ``user``."""
    return NamespaceIdentity(namespace=user.namespace)


def test_confirmation_lifecycle():
    mgr = ConfirmationManager(timeout_seconds=60)

    # 1. Create action
    action = mgr.create_pending_action(
        tool_name="open_application",
        arguments={"app_name": "notepad"},
        description="Launch notepad",
    )
    conf_id = action.confirmation_id
    assert conf_id.startswith("conf_")
    # token_hex(16): 32 hex chars, 128 bits of entropy.
    assert len(conf_id) == len("conf_") + 32
    assert all(c in "0123456789abcdef" for c in conf_id[len("conf_"):])

    # 2. Before approval: consumption should fail
    assert mgr.validate_and_consume(conf_id, "open_application", {"app_name": "notepad"}) is False

    # 3. Approve action
    approved = mgr.confirm_action(conf_id)
    assert approved is not None
    assert approved.confirmed is True

    # 4. Consume with matching args
    assert mgr.validate_and_consume(conf_id, "open_application", {"app_name": "notepad"}) is True

    # 5. Double consumption must fail (single-use)
    assert mgr.validate_and_consume(conf_id, "open_application", {"app_name": "notepad"}) is False


def test_confirmation_rejects_argument_tampering():
    mgr = ConfirmationManager(timeout_seconds=60)
    action = mgr.create_pending_action(
        tool_name="open_application",
        arguments={"app_name": "notepad"},
        description="Launch notepad",
    )
    mgr.confirm_action(action.confirmation_id)

    # Attempt to consume with altered arguments (tampering)
    assert mgr.validate_and_consume(
        action.confirmation_id,
        "open_application",
        {"app_name": "cmd"},
    ) is False


def test_confirmation_denial():
    mgr = ConfirmationManager(timeout_seconds=60)
    action = mgr.create_pending_action(
        tool_name="capture_screenshot",
        arguments={},
        description="Take screenshot",
    )
    conf_id = action.confirmation_id

    assert mgr.deny_action(conf_id) is True
    assert mgr.get_action(conf_id) is None


def test_confirmation_expiration():
    # 0 second timeout for instant expiration
    mgr = ConfirmationManager(timeout_seconds=0)
    action = mgr.create_pending_action(
        tool_name="open_application",
        arguments={"app_name": "paint"},
        description="Launch paint",
    )
    time.sleep(0.01)
    mgr.cleanup_expired()

    assert mgr.get_action(action.confirmation_id) is None


# --- Piece 21: namespace scoping for extension-staged actions -----------

def test_source_labels():
    """Companion / extension / local staging is labelled at creation."""
    mgr = ConfirmationManager(timeout_seconds=60)
    companion = mgr.create_pending_action(
        tool_name="open_application", arguments={}, description="x", user=USER_A
    )
    assert companion.source == "companion"
    assert companion.user_sub == USER_A.sub
    assert companion.user_ns == USER_A.namespace

    extension = mgr.create_pending_action(
        tool_name="browser_navigate",
        arguments={"url": "https://example.com"},
        description="x",
        user=_ext_user(USER_A),
    )
    assert extension.source == "extension"
    assert extension.user_sub is None
    assert extension.user_ns == USER_A.namespace

    local = mgr.create_pending_action(
        tool_name="open_application", arguments={}, description="x"
    )
    assert local.source == "local"
    assert local.user_ns == "local-owner"


def test_extension_action_listed_for_same_user_only():
    """A Google user lists their own extension-staged actions; nobody else does."""
    mgr = ConfirmationManager(timeout_seconds=60)
    action = mgr.create_pending_action(
        tool_name="browser_navigate",
        arguments={"url": "https://example.com", "approved_domain": "example.com"},
        description="Navigate",
        user=_ext_user(USER_A),
    )
    # Same user, Google-signed-in Companion: sees it.
    assert [a.confirmation_id for a in mgr.list_pending(user=USER_A)] == [
        action.confirmation_id
    ]
    # Same user, extension token: sees it.
    assert [a.confirmation_id for a in mgr.list_pending(user=_ext_user(USER_A))] == [
        action.confirmation_id
    ]
    # Another Google user: never sees it.
    assert mgr.list_pending(user=USER_B) == []
    # Another user's extension token: never sees it.
    assert mgr.list_pending(user=_ext_user(USER_B)) == []


def test_google_user_can_approve_and_consume_extension_action():
    mgr = ConfirmationManager(timeout_seconds=60)
    action = mgr.create_pending_action(
        tool_name="browser_navigate",
        arguments={"url": "https://example.com", "approved_domain": "example.com"},
        description="Navigate",
        user=_ext_user(USER_A),
    )
    approved = mgr.confirm_action(action.confirmation_id, user=USER_A)
    assert approved is not None and approved.confirmed is True
    assert mgr.validate_and_consume(
        action.confirmation_id,
        "browser_navigate",
        {"url": "https://example.com", "approved_domain": "example.com"},
        user=USER_A,
    ) is True


def test_extension_token_can_approve_its_own_action():
    mgr = ConfirmationManager(timeout_seconds=60)
    action = mgr.create_pending_action(
        tool_name="browser_navigate",
        arguments={"url": "https://example.com", "approved_domain": "example.com"},
        description="Navigate",
        user=_ext_user(USER_A),
    )
    approved = mgr.confirm_action(action.confirmation_id, user=_ext_user(USER_A))
    assert approved is not None and approved.confirmed is True


def test_other_user_cannot_approve_or_deny_extension_action():
    mgr = ConfirmationManager(timeout_seconds=60)
    action = mgr.create_pending_action(
        tool_name="browser_navigate",
        arguments={"url": "https://example.com", "approved_domain": "example.com"},
        description="Navigate",
        user=_ext_user(USER_A),
    )
    assert mgr.confirm_action(action.confirmation_id, user=USER_B) is None
    assert mgr.deny_action(action.confirmation_id, user=USER_B) is False
    assert mgr.deny_action(action.confirmation_id, user=_ext_user(USER_B)) is False
    # The action is still there for its owner.
    assert mgr.get_action(action.confirmation_id) is not None


def test_extension_token_cannot_confirm_google_staged_action():
    """Piece 20 behaviour preserved: an extension token has no `sub`,
    so a Google-staged action (which carries one) stays out of its
    reach — only the Google-signed-in owner may confirm it."""
    mgr = ConfirmationManager(timeout_seconds=60)
    action = mgr.create_pending_action(
        tool_name="open_application",
        arguments={"app_name": "notepad"},
        description="Launch notepad",
        user=USER_A,
    )
    assert mgr.confirm_action(action.confirmation_id, user=_ext_user(USER_A)) is None
    assert mgr.deny_action(action.confirmation_id, user=_ext_user(USER_A)) is False
    assert mgr.confirm_action(action.confirmation_id, user=USER_A) is not None

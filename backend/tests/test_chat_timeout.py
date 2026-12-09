"""Chat timeout fixes (live 2026-12-09): "hello" still timed out on Vercel.

A cold bom1 invocation spent ~7s BEFORE the Gemini call even started
(Vercel runtime logs, deployment dpl_BHVg1SZsrfdtqhusTaCUx28Y7n87), so the
model call had ~3s left inside the 10s function timeout. The fixes:

1. The fast-path decision now happens BEFORE building tool declarations
   and loading chat history — "hello" needs neither.
2. The 9s chat budget starts at request entry, not after DB work.
3. The usage check is one query (``count_usage_both``) instead of two.
4. ``ensure_schema`` runs on the caller's connection (one Neon connection
   instead of two on a cold first access) and retries once on the
   concurrent-cold-start ``UniqueViolation`` race on ``pg_type``.
5. History save + usage record after a successful reply is one store
   call (one Neon connection) instead of three.

Cold-start connection count for a fast-path chat (Postgres):
before: schema conn + key conn + 2 usage conns + history conn = 5 pre-call,
plus 3 post-call. After: key conn + usage conn = 2 pre-call, 1 post-call.
"""
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from starlette.testclient import TestClient

from app.core.config import settings
from app.core.session import create_session_token
from app.core.store import PostgresUserStore, get_user_store
from app.core.user_context import UserIdentity
from app.main import app

USER_T = UserIdentity(sub="google-sub-timeout", email="t@example.com", name="User T")
TEST_KEY_T = "AIzaSyTestKeyForTimeout1234567890abcdefg"


def _auth_headers(user: UserIdentity) -> dict:
    return {"Authorization": f"Bearer {create_session_token(user)}"}


def _cloud_client(monkeypatch) -> TestClient:
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    return TestClient(app)


def _scripted_gemini_client(script, captured):
    """Fake Gemini client whose generate_content follows a script."""

    class FakeModels:
        def __init__(self):
            self._i = 0

        def generate_content(self, **kwargs):
            captured.setdefault("calls", []).append(kwargs)
            outcome = script[min(self._i, len(script) - 1)]
            self._i += 1
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

    class FakeClient:
        def __init__(self, api_key):
            self.models = FakeModels()

    return FakeClient


def _ok_response(text="Hi there!"):
    return SimpleNamespace(function_calls=None, text=text, candidates=None)


def _chat(monkeypatch, message, script, captured):
    """POST /api/chat as USER_T with a saved key and a scripted Gemini."""
    with _cloud_client(monkeypatch) as client:
        client.post("/api/auth/key", json={"api_key": TEST_KEY_T}, headers=_auth_headers(USER_T))
        with patch(
            "app.services.agent_service.AgentService._get_client",
            side_effect=lambda api_key=None: _scripted_gemini_client(script, captured)(api_key),
        ):
            return client.post("/api/chat", json={"message": message}, headers=_auth_headers(USER_T))


def test_fast_path_skips_history_and_tool_declarations(monkeypatch):
    """'hello' must not build tool declarations or load chat history.

    Before the fix both ran before the fast-path check — pure pre-call
    cost (plus one Neon connection for the history load) on the most
    common message. The fast-path contents are just the current message.
    """
    captured = {}
    with (
        patch(
            "app.services.agent_service.tool_registry.get_gemini_tool_declarations",
            side_effect=AssertionError("fast path must not build tool declarations"),
        ),
        patch(
            "app.core.store.FileUserStore.list_chat",
            side_effect=AssertionError("fast path must not load chat history"),
        ),
    ):
        resp = _chat(monkeypatch, "hello", [_ok_response("Hello!")], captured)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True
    assert resp.json()["reply"] == "Hello!"
    assert len(captured["calls"]) == 1
    assert not captured["calls"][0]["config"].tools
    contents = captured["calls"][0]["contents"]
    assert len(contents) == 1  # only the current message, no history
    assert contents[0].parts[0].text == "hello"


def test_tool_path_loads_history_and_declarations(monkeypatch):
    """A message with tool intent still gets history + declarations."""
    captured = {}
    store = get_user_store()
    store.append_chat(USER_T, "user", "remind me to call mom")
    store.append_chat(USER_T, "assistant", "Done.")
    resp = _chat(monkeypatch, "List my reminders", [_ok_response("You have no reminders.")], captured)
    assert resp.status_code == 200, resp.text
    assert resp.json()["reply"] == "You have no reminders."
    assert captured["calls"][0]["config"].tools  # tool declarations present
    contents = captured["calls"][0]["contents"]
    assert len(contents) == 3  # 2 history turns + the current message
    assert contents[-1].parts[0].text == "List my reminders"


def test_chat_budget_starts_at_request_entry(monkeypatch):
    """The 9s budget must start when the request arrives, not after DB work.

    A slow key lookup (0.5s here, standing in for a cold Neon round-trip)
    must eat into the budget: the deadline passed to the model call is
    ~9.0s after chat start, not ~9.5s. Before the fix the deadline was
    set after history load, silently giving the model a full 9s on top of
    slow pre-call work — which is what pushed cold calls past Vercel's 10s.
    """
    import asyncio

    import app.services.agent_service as agent_service_mod
    from app.core.config import settings as _settings

    # Effective budget is the env-driven setting (default 9.0s), not the
    # module constant — the constant is only the documented default.

    captured = {}
    import app.core.byok as byok

    real_load_key = byok.load_user_key

    def _slow_load_key(user=None):
        time.sleep(0.5)
        return real_load_key(user)

    real_gcr = agent_service_mod.generate_content_with_retry

    async def _capturing_gcr(client, **kwargs):
        captured["deadline"] = kwargs.get("deadline")
        return await real_gcr(client, **kwargs)

    with (
        patch("app.core.byok.load_user_key", side_effect=_slow_load_key),
        patch("app.services.agent_service.generate_content_with_retry", side_effect=_capturing_gcr),
    ):
        start = time.monotonic()
        resp = _chat(monkeypatch, "hello", [_ok_response("Hello!")], captured)
    assert resp.status_code == 200, resp.text
    assert len(captured["calls"]) == 1
    # The deadline must be ~9s from request entry (within 0.3s), not 9s
    # from after the 0.5s lookup (which would read ~9.5s).
    deadline = captured.get("deadline")
    assert deadline is not None
    assert abs((deadline - start) - _settings.CHAT_TIME_BUDGET_SECONDS) < 0.3


def test_count_usage_both_postgres_single_query():
    """Postgres counts both windows with ONE query (one connection)."""
    store = PostgresUserStore("postgresql://fake:fake@localhost/fake")
    seen = {}

    def _fake_fetch(sql, params=()):
        seen["sql"] = sql
        seen["calls"] = seen.get("calls", 0) + 1
        return [{"hour_n": 2, "day_n": 5}]

    with patch.object(store, "_fetch", side_effect=_fake_fetch):
        assert store.count_usage_both(USER_T, "gemini", 1000.0, 2000.0) == (2, 5)
    assert seen["calls"] == 1
    assert "FILTER" in seen["sql"] and "COUNT(*)" in seen["sql"]


def test_count_usage_both_file_backend_matches_two_counts(monkeypatch):
    """The default (file backend) counts agree with count_usage_since."""
    store = get_user_store()
    now = time.time()
    for _ in range(3):
        store.record_usage(USER_T, "gemini")
    assert store.count_usage_both(USER_T, "gemini", now - 3600, now - 86400) == (3, 3)
    assert store.count_usage_both(USER_T, "gemini", now + 3600, now - 86400) == (0, 3)


def test_record_chat_turn_and_usage_file_backend():
    """One call saves the turn AND records usage (file backend)."""
    store = get_user_store()
    store.record_chat_turn_and_usage(USER_T, "hello", "Hi there!")
    history = store.list_chat(USER_T)
    assert [(h["role"], h["content"]) for h in history] == [
        ("user", "hello"),
        ("assistant", "Hi there!"),
    ]
    assert store.count_usage_since(USER_T, "gemini", time.time() - 3600) == 1


def test_ensure_schema_retries_unique_violation_race():
    """Two concurrent cold starts racing the DDL: the loser retries once.

    ``CREATE TABLE IF NOT EXISTS`` is not atomic against Postgres'
    ``pg_type`` unique index (each new table also creates a composite
    type), so the loser raises UniqueViolation on pg_type_typname_nsp_index.
    ensure_schema must survive that and succeed on retry — before the fix
    it 500'd the endpoint that first touched the DB.
    """
    import psycopg.errors

    store = PostgresUserStore("postgresql://fake:fake@localhost/fake")
    calls = {"n": 0}

    class _FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql):
            calls["n"] += 1
            if calls["n"] == 1:
                raise psycopg.errors.UniqueViolation(
                    'duplicate key value violates unique constraint "pg_type_typname_nsp_index"'
                )

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

    store.ensure_schema(conn=_FakeConn())
    assert store._schema_ready is True
    assert calls["n"] == 2


def test_ensure_schema_reraises_persistent_unique_violation():
    """A UniqueViolation that survives the retry is a real problem: raise."""
    import psycopg.errors

    store = PostgresUserStore("postgresql://fake:fake@localhost/fake")

    class _FailingCursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql):
            raise psycopg.errors.UniqueViolation("duplicate key")

    class _FailingConn:
        def cursor(self):
            return _FailingCursor()

    with pytest.raises(psycopg.errors.UniqueViolation):
        store.ensure_schema(conn=_FailingConn())
    assert store._schema_ready is False

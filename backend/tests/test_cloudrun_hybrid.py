"""Cloud Run Hybrid (2026-12-10): the same FastAPI app as a persistent
server on Cloud Run — env-driven chat budgets, exact-host allowance,
auth-gating of the chat routes, and Redis wiring status.

Covers only the hybrid changes:
- Settings defaults are the Vercel values (9s overall / 3s per model);
  the effective values are read LIVE from settings, so Cloud Run's
  60s/7s env vars are honored without a redeploy of code.
- is_allowed_host accepts exactly the configured CLOUD_RUN_HOST and
  rejects every other *.run.app host.
- POST /api/chat and POST /api/chat/stream still 401 without sign-in
  in CLOUD_MODE (so --allow-unauthenticated at the platform level is
  safe — the app itself gates).
- Redis: the BYOK key-blob cache is used when configured and skipped
  cleanly when not (mocked redis_cache — never a real token).
"""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from starlette.testclient import TestClient

from app.core import redis_cache
from app.core.byok import load_user_key, store_user_key
from app.core.config import settings
from app.core.gemini_errors import (
    CHAT_TIME_BUDGET_SECONDS,
    GEMINI_CALL_TIMEOUT_SECONDS,
    _call_generate,
    chat_time_budget_seconds,
    generate_content_with_retry,
    gemini_call_timeout_seconds,
)
from app.core.session import create_session_token
from app.core.store import get_user_store
from app.core.user_context import UserIdentity
from app.main import app, is_allowed_host

USER_H = UserIdentity(sub="google-sub-hybrid", email="h@example.com", name="User H")
TEST_KEY_H = "AIzaSyTestKeyForHybrid1234567890abcdefg"
RUN_HOST = "jarvis-chat-abc123-uc.a.run.app"


# --- Settings defaults (Vercel values) ------------------------------------

def test_cloudrun_settings_defaults():
    """Vercel defaults: 9s overall (inside the 10s wall), 3s per model,
    no Cloud Run host configured — so no run.app host is accepted."""
    assert settings.CHAT_TIME_BUDGET_SECONDS == 9.0
    assert settings.CHAT_PER_MODEL_TIMEOUT_SECONDS == 3.0
    assert settings.CLOUD_RUN_HOST is None
    # The module constants are only the documented Vercel defaults.
    assert CHAT_TIME_BUDGET_SECONDS == 9.0
    assert GEMINI_CALL_TIMEOUT_SECONDS == 3.0
    assert chat_time_budget_seconds() == 9.0
    assert gemini_call_timeout_seconds() == 3.0


# --- Env-driven budgets are honored live -----------------------------------

def test_overall_budget_read_live_from_settings(monkeypatch):
    """A tiny env-driven budget stops the chain before any model call;
    the default budget lets the call through. Proves the value is read
    from settings on every call, not from the module constant."""
    calls = []

    class FakeModels:
        def generate_content(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(function_calls=None, text="hi", candidates=None)

    client = SimpleNamespace(models=FakeModels())

    async def _drive():
        return await generate_content_with_retry(
            client, model="gemini-3.8-flash", contents=[], config=None
        )

    # Budget 0.5s: deadline - 1.0s is already past, so the chain raises
    # TimeoutError without calling any model.
    monkeypatch.setattr(settings, "CHAT_TIME_BUDGET_SECONDS", 0.5)
    with pytest.raises(TimeoutError, match="chat time budget"):
        asyncio.run(_drive())
    assert calls == []

    # Default budget: the model is called and replies.
    monkeypatch.setattr(settings, "CHAT_TIME_BUDGET_SECONDS", 9.0)
    assert asyncio.run(_drive()).text == "hi"
    assert len(calls) == 1


def test_per_model_timeout_read_live_from_settings(monkeypatch):
    """One slow model call: a 0.5s env-driven per-model cap aborts it
    fast; a 7s cap (the Cloud Run value) lets the same 2s call finish.
    Proves _call_generate reads settings, not the 3.0 constant."""
    class FakeModels:
        def generate_content(self, **kwargs):
            time.sleep(2.0)
            return SimpleNamespace(function_calls=None, text="slow hi", candidates=None)

    client = SimpleNamespace(models=FakeModels())

    async def _drive():
        return await _call_generate(client, "gemini-3.8-flash", [], None, None)

    monkeypatch.setattr(settings, "CHAT_PER_MODEL_TIMEOUT_SECONDS", 0.5)
    # NOTE: the blocking SDK call runs in a thread, so a cancelled
    # wait_for only surfaces the TimeoutError once the thread returns
    # (~2s here) — the cap is still enforced as an error, not a reply.
    # The proof the live value is read is the OUTCOME, not the clock:
    # 0.5s cap -> TimeoutError; 7s cap -> the same call succeeds.
    with pytest.raises(TimeoutError, match="per-call time budget"):
        asyncio.run(_drive())

    monkeypatch.setattr(settings, "CHAT_PER_MODEL_TIMEOUT_SECONDS", 7.0)
    assert asyncio.run(_drive()).text == "slow hi"


# --- Cloud Run host allowance -----------------------------------------------

def test_cloudrun_host_accepted_only_when_configured(monkeypatch):
    """Exactly the configured host is accepted (with or without a port);
    every other *.run.app host is still rejected, and with no host
    configured (Vercel) no run.app host is accepted at all."""
    monkeypatch.setattr(settings, "CLOUD_MODE", True)

    monkeypatch.setattr(settings, "CLOUD_RUN_HOST", None)
    assert is_allowed_host(RUN_HOST) is False
    assert is_allowed_host("other-service-xyz.a.run.app") is False

    monkeypatch.setattr(settings, "CLOUD_RUN_HOST", RUN_HOST)
    assert is_allowed_host(RUN_HOST) is True
    assert is_allowed_host(f"{RUN_HOST}:443") is True
    assert is_allowed_host("jarvis-chat-other-xyz.a.run.app") is False
    assert is_allowed_host("evil.run.app") is False
    assert is_allowed_host("jarvis-chat-abc123-uc.a.run.app.evil.com") is False
    # A lookalike that merely starts with the configured host is not it.
    assert is_allowed_host(f"{RUN_HOST}-extra.a.run.app") is False


def test_cloudrun_host_requires_cloud_mode(monkeypatch):
    """The Cloud Run host is only accepted in CLOUD_MODE — a local-mode
    server must not suddenly trust a run.app Host header."""
    monkeypatch.setattr(settings, "CLOUD_MODE", False)
    monkeypatch.setattr(settings, "CLOUD_RUN_HOST", RUN_HOST)
    assert is_allowed_host(RUN_HOST) is False


# --- Auth gating (why --allow-unauthenticated is safe) -----------------------

def _cloud_client(monkeypatch) -> TestClient:
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    return TestClient(app)


def test_chat_routes_require_sign_in_in_cloud_mode(monkeypatch):
    """Unauthenticated POST /api/chat and /api/chat/stream both 401 in
    CLOUD_MODE — the platform-level --allow-unauthenticated only lets
    the request reach the app; the app itself still gates chat."""
    with _cloud_client(monkeypatch) as client:
        assert client.post("/api/chat", json={"message": "hello"}).status_code == 401
        assert client.post("/api/chat/stream", json={"message": "hello"}).status_code == 401


def test_chat_routes_accept_signed_in_user(monkeypatch):
    """The same routes accept a valid Google session JWT (no Gemini key
    saved yet, so the reply is the no-key message — but NOT a 401)."""
    headers = {"Authorization": f"Bearer {create_session_token(USER_H)}"}
    with _cloud_client(monkeypatch) as client:
        resp = client.post("/api/chat", json={"message": "hello"}, headers=headers)
        # 400 (not 401): signed in, but no Gemini key saved yet — the
        # request got past auth and failed on the missing key instead.
        assert resp.status_code == 400, resp.text
        assert resp.json()["error"] == "no_user_gemini_key"


# --- Redis: used when configured, skipped cleanly when not ------------------

def test_byok_key_cache_used_when_configured(monkeypatch):
    """Redis configured: load_user_key takes the encrypted blob from
    the cache and never touches the store. (Mocked redis_cache — no
    real Upstash client or token.)"""
    store_user_key(USER_H, TEST_KEY_H)
    blob = get_user_store().load_key(USER_H)
    assert blob is not None

    monkeypatch.setattr(settings, "UPSTASH_REDIS_REST_URL", "https://fake.upstash.io")
    monkeypatch.setattr(settings, "UPSTASH_REDIS_REST_TOKEN", "fake-token-for-tests")
    assert redis_cache.is_configured() is True

    with (
        patch.object(redis_cache, "get_key_blob", return_value=blob) as get_blob,
        patch.object(get_user_store(), "load_key", side_effect=AssertionError("store must not be read")),
    ):
        assert load_user_key(USER_H) == TEST_KEY_H
    get_blob.assert_called_once_with(USER_H.namespace)


def test_byok_key_cache_skipped_when_unconfigured(monkeypatch):
    """Redis unconfigured (the default): load_user_key falls back to
    the store cleanly — chat works exactly as before, Postgres only."""
    store_user_key(USER_H, TEST_KEY_H)

    monkeypatch.setattr(settings, "UPSTASH_REDIS_REST_URL", None)
    monkeypatch.setattr(settings, "UPSTASH_REDIS_REST_TOKEN", None)
    assert redis_cache.is_configured() is False

    with patch.object(redis_cache, "get_key_blob", return_value=None) as get_blob:
        assert load_user_key(USER_H) == TEST_KEY_H
    get_blob.assert_called_once_with(USER_H.namespace)

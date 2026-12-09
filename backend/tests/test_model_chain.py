"""Model chain (2026-12-10): every chat call walks the ordered chain of
currently-available Gemini text models, fastest first, until one replies.

Replaces "primary, retry once, fallback once": a model that is gone
(404), overloaded (503), slow (timeout) or rate-limited (429) is skipped
for the next model — no delay, so 2-3 models fit inside one request's
~9s budget (Vercel Hobby kills functions at 10s; the 9s budget is a
code cap, NOT the removal of that wall — only Cloud Run removes it).

The fakes here mirror the real google-genai 3.0.0 SDK call shape
(keyword-only ``model``; the stream call is a coroutine returning an
async generator), the same shape the stream fix (2026-12-10) proved
matters: a fake that accepts ``model`` positionally would mask a
production TypeError.
"""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from google import genai
from google.genai import errors as genai_errors
from starlette.testclient import TestClient

from app.core.config import settings
from app.core.gemini_errors import (
    CHAT_TIME_BUDGET_SECONDS,
    GEMINI_CALL_TIMEOUT_SECONDS,
    GEMINI_HTTP_TIMEOUT_SECONDS,
    MODEL_CHAIN,
    build_model_chain,
)
from app.core.session import create_session_token
from app.core.user_context import UserIdentity
from app.main import app

USER_C = UserIdentity(sub="google-sub-chain", email="c@example.com", name="User C")
TEST_KEY_C = "AIzaSyTestKeyForChain1234567890abcdefg"


def _auth_headers(user: UserIdentity) -> dict:
    return {"Authorization": f"Bearer {create_session_token(user)}"}


def _cloud_client(monkeypatch) -> TestClient:
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    return TestClient(app)


class _FakeGeminiError(Exception):
    """SDK-shaped error: classify_gemini_error reads ``.code``."""

    def __init__(self, code, message=""):
        super().__init__(message or f"fake Gemini error {code}")
        self.code = code


def _chunk(text=None, function_calls=None):
    return SimpleNamespace(text=text, function_calls=function_calls, candidates=None)


def _ok_response(text="Hi there!"):
    return SimpleNamespace(function_calls=None, text=text, candidates=None)


def _scripted_gemini_client(sync_script, stream_script, captured):
    """Fake Gemini client: sync generate_content + async-generator stream."""

    class FakeModels:
        def __init__(self):
            self._i = 0

        def generate_content(self, **kwargs):
            captured.setdefault("calls", []).append(kwargs)
            outcome = sync_script[min(self._i, len(sync_script) - 1)]
            self._i += 1
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

    class FakeAioModels:
        def __init__(self):
            self._i = 0

        async def generate_content_stream(self, *, model=None, contents=None, config=None, **kwargs):
            # Keyword-only after ``self``, coroutine returning an async
            # generator — the real SDK 3.0.0 shape. A chain that passed
            # ``model`` positionally would raise TypeError here.
            captured.setdefault("stream_calls", []).append(
                {"model": model, "contents": contents, "config": config}
            )
            outcome = stream_script[min(self._i, len(stream_script) - 1)]
            self._i += 1

            async def _gen():
                if isinstance(outcome, BaseException):
                    raise outcome
                for chunk in outcome:
                    yield chunk

            return _gen()

    class FakeClient:
        def __init__(self, api_key):
            self.models = FakeModels()
            self.aio = SimpleNamespace(models=FakeAioModels())

    return FakeClient


def _chat(monkeypatch, message, sync_script, captured):
    with _cloud_client(monkeypatch) as client:
        client.post("/api/auth/key", json={"api_key": TEST_KEY_C}, headers=_auth_headers(USER_C))
        with patch(
            "app.services.agent_service.AgentService._get_client",
            side_effect=lambda api_key=None: _scripted_gemini_client(
                sync_script, [], captured
            )(api_key),
        ):
            return client.post("/api/chat", json={"message": message}, headers=_auth_headers(USER_C))


def _stream(monkeypatch, message, stream_script, captured):
    with _cloud_client(monkeypatch) as client:
        client.post("/api/auth/key", json={"api_key": TEST_KEY_C}, headers=_auth_headers(USER_C))
        with patch(
            "app.services.agent_service.AgentService._get_client",
            side_effect=lambda api_key=None: _scripted_gemini_client(
                [], stream_script, captured
            )(api_key),
        ):
            return client.post("/api/chat/stream", json={"message": message}, headers=_auth_headers(USER_C))


def _parse_sse(body: str):
    import json

    events = []
    for block in body.strip().split("\n\n"):
        if not block.strip():
            continue
        event = data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        events.append((event, data))
    return events


# --- The chain itself -------------------------------------------------------

def test_model_chain_order_and_contents():
    """The curated chain: fastest first, only current text models.

    Source: Google's official models page (ai.google.dev/gemini-api/
    docs/models), read 2026-12-10. No retired model (2.0/2.5), no
    deprecated gemini-4-argon, no Live/TTS/image/transcribe model."""
    assert MODEL_CHAIN[0] == "gemini-3.5-flash-lite"  # fastest, known working
    assert "gemini-3.8-flash" in MODEL_CHAIN  # the configured primary
    assert "gemini-3.5-flash-lite" in MODEL_CHAIN  # the configured fallback
    assert len(MODEL_CHAIN) == len(set(MODEL_CHAIN))  # no duplicates
    for model in MODEL_CHAIN:
        assert not model.startswith("gemini-2"), f"retired model in chain: {model}"
        assert "argon" not in model, "deprecated gemini-4-argon in chain"
        assert not any(
            banned in model for banned in ("live", "tts", "image", "transcribe", "banana", "omni", "genie")
        ), f"non-text model in chain: {model}"


def test_build_model_chain_keeps_configured_models():
    """The configured primary and fallback are never ignored.

    A primary that is NOT in the curated list goes first (the owner
    explicitly chose it); one that IS in the list stays in its
    speed-ordered position. A fallback not in the list is appended.
    Dedup is preserved throughout."""
    chain = build_model_chain("gemini-3.8-flash", "gemini-3.5-flash-lite")
    assert chain == list(MODEL_CHAIN)  # both are in the curated list already
    chain = build_model_chain("gemini-9-future", "")
    assert chain[0] == "gemini-9-future"
    assert chain[1:] == list(MODEL_CHAIN)
    chain = build_model_chain("", "gemini-9-fallback")
    assert chain[-1] == "gemini-9-fallback"
    assert chain[:-1] == list(MODEL_CHAIN)
    assert len(build_model_chain("gemini-3.5-flash-lite", "gemini-3.5-flash-lite")) == len(MODEL_CHAIN)


def test_chain_timeouts_fit_inside_vercel_wall():
    """The budget math (Vercel defaults): 9s overall (just under
    Vercel's 10s kill), 3s per model attempt (so 2-3 models fit in one
    request), and the SDK's declared deadline stays >= 10s (Google
    rejects anything lower). The values are env-driven settings, not
    hardcoded: the module constants are only the documented defaults,
    and Cloud Run overrides them (60s/7s) — see
    test_cloudrun_hybrid.py for the override proof."""
    assert settings.CHAT_TIME_BUDGET_SECONDS == 9.0
    assert settings.CHAT_TIME_BUDGET_SECONDS < 10.0  # Vercel Hobby kills at 10s
    assert settings.CHAT_PER_MODEL_TIMEOUT_SECONDS == 3.0
    assert settings.CHAT_PER_MODEL_TIMEOUT_SECONDS < settings.CHAT_TIME_BUDGET_SECONDS
    assert settings.CHAT_TIME_BUDGET_SECONDS // settings.CHAT_PER_MODEL_TIMEOUT_SECONDS >= 2  # >= 2 models fit
    assert GEMINI_HTTP_TIMEOUT_SECONDS >= 10.0
    # Module constants stay as the documented Vercel defaults.
    assert CHAT_TIME_BUDGET_SECONDS == 9.0
    assert GEMINI_CALL_TIMEOUT_SECONDS == 3.0


# --- Non-streaming chain ----------------------------------------------------

def test_chain_skips_retired_model_404(monkeypatch):
    """A 404 (model retired) on the first model skips it for the next
    one, which replies. The user never sees the model-unavailable
    message when another model in the chain works."""
    captured = {}
    script = [
        genai_errors.ClientError(
            404, {"error": {"code": 404, "message": "Model not found.", "status": "NOT_FOUND"}}
        ),
        _ok_response("Hi from the second model!"),
    ]
    resp = _chat(monkeypatch, "hello", script, captured)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True
    assert resp.json()["reply"] == "Hi from the second model!"
    assert len(captured["calls"]) == 2
    assert captured["calls"][0]["model"] == MODEL_CHAIN[0]
    assert captured["calls"][1]["model"] == MODEL_CHAIN[1]


def test_chain_stops_immediately_on_bad_key_401(monkeypatch):
    """A bad key stops the chain at once: no model can fix it, so the
    budget is not burned trying all nine — one call, key message."""
    captured = {}
    script = [
        genai_errors.ClientError(
            401, {"error": {"code": 401, "message": "API key not valid.", "status": "UNAUTHENTICATED"}}
        )
    ]
    resp = _chat(monkeypatch, "hello", script, captured)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is False
    assert resp.json()["error"] == "gemini_invalid_key"
    assert "Gemini key" in resp.json()["reply"]
    assert len(captured["calls"]) == 1


def test_chain_all_models_fail_shows_busy_message(monkeypatch):
    """Every model 503: the chain is walked in full, then the honest
    busy message — never a crash, never a fake reply."""
    from app.core.gemini_errors import build_model_chain

    captured = {}
    script = [genai_errors.ServerError(503, {"error": {"code": 503, "message": "overloaded", "status": "UNAVAILABLE"}})]
    resp = _chat(monkeypatch, "hello", script, captured)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is False
    assert resp.json()["reply"] == "Gemini is busy, please try again in a few minutes"
    assert resp.json()["error"] == "gemini_overloaded"
    chain = build_model_chain(settings.GEMINI_MODEL, settings.GEMINI_FALLBACK_MODEL)
    assert [c["model"] for c in captured["calls"]] == chain


def test_fast_path_stays_fast_first_model_only(monkeypatch):
    """The greeting fast path must stay fast: when the first (fastest)
    model replies, the chain stops there — exactly one model call, no
    walking, no extra latency for 'hello'."""
    captured = {}
    resp = _chat(monkeypatch, "hello", [_ok_response("Hello!")], captured)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True
    assert resp.json()["reply"] == "Hello!"
    assert len(captured["calls"]) == 1
    assert captured["calls"][0]["model"] == MODEL_CHAIN[0]


# --- Streaming chain ---------------------------------------------------------

def test_stream_chain_skips_retired_model_404(monkeypatch):
    """Streaming: a 404 before the first chunk skips to the next model,
    which streams. The user sees the reply, not an error."""
    captured = {}
    resp = _stream(
        monkeypatch, "hello",
        [_FakeGeminiError(404, "model not found"), [_chunk("Hi from model two")]],
        captured,
    )
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    assert [e for e, _ in events] == ["meta", "text", "done"]
    assert events[-1][1]["reply"] == "Hi from model two"
    assert len(captured["stream_calls"]) == 2
    assert captured["stream_calls"][0]["model"] == MODEL_CHAIN[0]
    assert captured["stream_calls"][1]["model"] == MODEL_CHAIN[1]


def test_stream_chain_all_fail_before_first_chunk(monkeypatch):
    """Streaming: every model 503s before a first chunk — the chain is
    walked, then the error event carries the honest busy message."""
    captured = {}
    resp = _stream(
        monkeypatch, "hello",
        [_FakeGeminiError(503, "model overloaded")],
        captured,
    )
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    assert [e for e, _ in events] == ["meta", "error"]
    assert events[-1][1]["error"] == "gemini_overloaded"
    assert events[-1][1]["message"] == "Gemini is busy, please try again in a few minutes"
    assert len(captured["stream_calls"]) == len(MODEL_CHAIN)


def test_stream_chain_stops_on_bad_key_401(monkeypatch):
    """Streaming: a 401 stops the chain at once — one stream call, then
    the key message as the error event."""
    captured = {}
    resp = _stream(
        monkeypatch, "hello",
        [_FakeGeminiError(401, "API key not valid")],
        captured,
    )
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    assert [e for e, _ in events] == ["meta", "error"]
    assert events[-1][1]["error"] == "gemini_invalid_key"
    assert len(captured["stream_calls"]) == 1


# --- Real SDK (no network) ---------------------------------------------------

def test_chain_with_real_sdk_client_expired_deadline():
    """The chain with the REAL SDK client and an already-expired
    deadline raises TimeoutError — never TypeError — without invoking
    the SDK at all (the budget check runs before any model call, so no
    network request is made). The SDK call shape itself is proven by
    test_chat_stream.test_stream_one_call_with_real_sdk_client, which
    drives _stream_one_call directly; the chain only ever calls that
    helper, so the shape is proven by composition."""
    from app.services.agent_service import _stream_generate_with_retry
    from google.genai import types

    async def _drive():
        client = genai.Client(api_key="AIzaFakeKeyForChainCheck1234567890")
        contents = [types.Content(role="user", parts=[types.Part.from_text(text="hi")])]
        config = types.GenerateContentConfig(temperature=0.2)
        agen = _stream_generate_with_retry(
            client, model="gemini-3.8-flash", contents=contents, config=config,
            fallback_model="gemini-3.5-flash-lite",
            deadline=time.monotonic() - 1.0,  # already expired: no network
        )
        try:
            await agen.__anext__()
        except TypeError:
            raise AssertionError(
                "chain raised TypeError with the real SDK client — a model "
                "must be passed keyword-only through _stream_one_call"
            )
        finally:
            try:
                await agen.aclose()
            except Exception:
                pass

    with pytest.raises(TimeoutError, match="chat time budget"):
        asyncio.run(_drive())

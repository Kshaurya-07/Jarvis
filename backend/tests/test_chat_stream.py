"""Streaming chat (Piece 17): POST /api/chat/stream as SSE.

Backend contract under test (see agent_service.chat_stream):
meta -> text* -> (tool_call / tool_result)* -> done | error, one SSE frame
per event (``event: <type>\\ndata: <json>\\n\\n``). The fake Gemini client
exposes BOTH ``.models.generate_content`` (non-streaming, for the
regression test) and ``.aio.models.generate_content_stream`` as an ASYNC
GENERATOR function yielding scripted chunk objects — the same shape the
real google-genai 3.0.0 SDK yields (``.text`` / ``.function_calls``).
"""
import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import patch

from starlette.testclient import TestClient

from app.core.config import settings
from app.core.session import create_session_token
from app.core.store import get_user_store
from app.core.user_context import UserIdentity
from app.main import app

USER_S = UserIdentity(sub="google-sub-stream", email="s@example.com", name="User S")
USER_NOKEY = UserIdentity(sub="google-sub-stream-nokey", email="n@example.com", name="User N")
TEST_KEY_S = "AIzaSyTestKeyForStream1234567890abcdefg"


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


def _fc(name, args=None):
    return SimpleNamespace(name=name, args=args or {})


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

        async def generate_content_stream(self, model=None, contents=None, config=None, **kwargs):
            # Async generator function: the body only runs on first __anext__,
            # like the real SDK — a scripted error is a before-first-chunk error.
            captured.setdefault("stream_calls", []).append(
                {"model": model, "contents": contents, "config": config}
            )
            outcome = stream_script[min(self._i, len(stream_script) - 1)]
            self._i += 1
            if isinstance(outcome, BaseException):
                raise outcome
            if callable(outcome):
                async for chunk in outcome():
                    yield chunk
                return
            for chunk in outcome:
                yield chunk

    class FakeClient:
        def __init__(self, api_key):
            self.models = FakeModels()
            self.aio = SimpleNamespace(models=FakeAioModels())

    return FakeClient


def _parse_sse(body: str):
    """Parse an SSE body into [(event, data-dict), ...] in order."""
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
        assert event is not None and data is not None, f"malformed SSE block: {block!r}"
        events.append((event, data))
    return events


def _stream(monkeypatch, user, message, sync_script, stream_script, captured, save_key=True):
    """POST /api/chat/stream as ``user`` with a scripted Gemini client."""
    with _cloud_client(monkeypatch) as client:
        if save_key:
            client.post("/api/auth/key", json={"api_key": TEST_KEY_S}, headers=_auth_headers(user))
        with patch(
            "app.services.agent_service.AgentService._get_client",
            side_effect=lambda api_key=None: _scripted_gemini_client(
                sync_script, stream_script, captured
            )(api_key),
        ):
            return client.post(
                "/api/chat/stream", json={"message": message}, headers=_auth_headers(user)
            )


def _usage_count(user):
    return get_user_store().count_usage_since(user, "gemini", time.time() - 3600)


def test_fast_path_stream_meta_text_done(monkeypatch):
    """(a) Fast path: meta/text/done in order, reply = concatenated chunks,
    usage recorded once, history saved."""
    captured = {}
    resp = _stream(
        monkeypatch, USER_S, "hello", [],
        [[_chunk("Hello"), _chunk(" there!")]], captured,
    )
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    assert [e for e, _ in events] == ["meta", "text", "text", "done"]
    assert events[0][1] == {"fast_path": True}
    assert events[1][1] == {"text": "Hello"}
    assert events[2][1] == {"text": " there!"}
    done = events[3][1]
    assert done == {"reply": "Hello there!", "tools_executed": [], "success": True}
    assert _usage_count(USER_S) == 1
    history = get_user_store().list_chat(USER_S)
    assert [(h["role"], h["content"]) for h in history] == [
        ("user", "hello"),
        ("assistant", "Hello there!"),
    ]
    assert len(captured["stream_calls"]) == 1
    assert not captured["stream_calls"][0]["config"].tools


def test_tool_path_stream_executes_tool(monkeypatch):
    """(b) Tool path: a turn yielding function_calls produces tool_call +
    tool_result, the tool REALLY executes (note saved), done carries
    tools_executed."""
    captured = {}
    resp = _stream(
        monkeypatch, USER_S, "Create a note about testing", [],
        [
            [_chunk(function_calls=[_fc("create_note", {"title": "Test", "content": "streamed note"})])],
            [_chunk("Note saved.")],
        ],
        captured,
    )
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    assert [e for e, _ in events] == ["meta", "tool_call", "tool_result", "text", "done"]
    assert events[0][1] == {"fast_path": False}
    assert events[1][1] == {
        "tool_name": "create_note",
        "arguments": {"title": "Test", "content": "streamed note"},
    }
    assert events[2][1] == {"tool_name": "create_note", "success": True, "error": None}
    assert events[3][1] == {"text": "Note saved."}
    done = events[4][1]
    assert done["reply"] == "Note saved."
    assert done["tools_executed"] == [
        {"tool_name": "create_note", "success": True, "error": None}
    ]
    assert done["success"] is True
    # The tool really ran: the note is in the store.
    notes = get_user_store().list_notes(USER_S)
    assert any(n.get("title") == "Test" for n in notes)
    assert len(captured["stream_calls"]) == 2  # one stream per turn
    assert _usage_count(USER_S) == 1


def test_503_before_first_chunk_retries_once(monkeypatch):
    """(c) A 503 raised before the first chunk retries once, then streams."""
    captured = {}
    resp = _stream(
        monkeypatch, USER_S, "hello", [],
        [_FakeGeminiError(503, "model overloaded"), [_chunk("Hi"), _chunk(" there")]],
        captured,
    )
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    assert [e for e, _ in events] == ["meta", "text", "text", "done"]
    assert events[-1][1]["reply"] == "Hi there"
    assert len(captured["stream_calls"]) == 2  # failed attempt + retry


def test_deadline_expiry_mid_stream_yields_timeout(monkeypatch):
    """(d) The budget expiring mid-stream ends the stream with error
    gemini_timeout — and records no usage / saves no history."""
    async def _slow_stream():
        yield _chunk("Hello ")
        await asyncio.sleep(5)  # past the patched 2s budget; sleep is cancellable
        yield _chunk("world")

    monkeypatch.setattr("app.services.agent_service.CHAT_TIME_BUDGET_SECONDS", 2.0)
    captured = {}
    resp = _stream(monkeypatch, USER_S, "hello", [], [_slow_stream], captured)
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    assert [e for e, _ in events] == ["meta", "text", "error"]
    assert events[1][1] == {"text": "Hello "}
    code, data = events[2]
    assert data["error"] == "gemini_timeout"
    assert data["message"] == "That took too long — please try again."
    assert _usage_count(USER_S) == 0
    assert get_user_store().list_chat(USER_S) == []


def test_no_key_yields_error_and_no_usage(monkeypatch):
    """(e) No saved Gemini key: a single error event, no usage recorded."""
    captured = {}
    resp = _stream(
        monkeypatch, USER_NOKEY, "hello", [], [[_chunk("Hi")]], captured, save_key=False
    )
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    assert len(events) == 1
    assert events[0][0] == "error"
    assert events[0][1]["error"] == "no_user_gemini_key"
    assert "Gemini key" in events[0][1]["message"]
    assert "stream_calls" not in captured  # the model was never called
    assert _usage_count(USER_NOKEY) == 0


def test_stream_requires_sign_in(monkeypatch):
    """(f) 401 without sign-in (cloud mode)."""
    with _cloud_client(monkeypatch) as client:
        resp = client.post("/api/chat/stream", json={"message": "hello"})
    assert resp.status_code == 401


def test_stream_response_is_sse(monkeypatch):
    """(g) The raw response is text/event-stream with ``event: text`` lines."""
    captured = {}
    resp = _stream(
        monkeypatch, USER_S, "hello", [],
        [[_chunk("Hello"), _chunk("!")]], captured,
    )
    assert resp.status_code == 200, resp.text
    assert "text/event-stream" in resp.headers["content-type"]
    assert "event: text" in resp.text
    assert "event: meta" in resp.text
    assert "event: done" in resp.text
    # Frames are exactly ``event: <type>\\ndata: <single-line json>\\n\\n``.
    for block in resp.text.strip().split("\n\n"):
        lines = block.splitlines()
        assert len(lines) == 2
        assert lines[0].startswith("event: ")
        assert lines[1].startswith("data: ")
        json.loads(lines[1][len("data: "):])  # single-line JSON


def test_chat_post_regression(monkeypatch):
    """(h) POST /api/chat is untouched: same fake returns the full reply."""
    captured = {}
    with _cloud_client(monkeypatch) as client:
        client.post("/api/auth/key", json={"api_key": TEST_KEY_S}, headers=_auth_headers(USER_S))
        with patch(
            "app.services.agent_service.AgentService._get_client",
            side_effect=lambda api_key=None: _scripted_gemini_client(
                [_ok_response("Hello!")], [], captured
            )(api_key),
        ):
            resp = client.post("/api/chat", json={"message": "hello"}, headers=_auth_headers(USER_S))
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True
    assert resp.json()["reply"] == "Hello!"
    assert len(captured["calls"]) == 1
    assert "stream_calls" not in captured  # non-streaming path never streams


def test_stream_rejects_overlong_message(monkeypatch):
    """Route-level 400 when the message exceeds MAX_REQUEST_LENGTH
    (500 in tests via conftest)."""
    with _cloud_client(monkeypatch) as client:
        resp = client.post(
            "/api/chat/stream", json={"message": "x" * 501}, headers=_auth_headers(USER_S)
        )
    assert resp.status_code == 400

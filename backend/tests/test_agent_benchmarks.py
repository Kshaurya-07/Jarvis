"""Piece 22 — real agent benchmarks (backend).

The runner (``test_run_benchmark_suite``) drives the REAL agent
(``POST /api/chat`` via ``TestClient``) with a scripted fake Gemini
client: for each task the fake emits the tool call that task requires,
then a short closing reply. The agent itself is real —
``AgentService.chat()``, the real tool registry, the real per-user
store (isolated ``tmp_path`` workspace/notes/reminders/memories, via
``conftest.py``), and the real confirmation flow for the delete task
(``POST /api/confirm``).

What is measured, honestly:

- ``success`` — judged by the tool's REAL effect or REAL output
  (store state / tool output in the response), never by the reply text.
- ``duration_ms`` — full chat-turn time, request to reply.
- ``tool_calls`` — number of tool executions in the turn.

What is NOT measured: the model's ability to choose the right tool.
The fake is told which tool each task needs, so tool selection is
fixed per task. Measuring real tool selection needs a real Gemini key.
Durations are harness durations (fake model answers instantly, local
tools), not production latency.

The runner writes ``backend/benchmarks/results.json`` from the run it
just performed and self-checks it. A failing task is recorded with
``success: false`` — never dropped, never retried into a pass. The
validator tests below read the committed file and check the contract
and the summary maths; the endpoint tests check ``GET /api/benchmarks``.
"""
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from starlette.testclient import TestClient

from app.core.config import settings
from app.core.session import create_session_token
from app.core.store import get_user_store
from app.core.user_context import LOCAL_OWNER, UserIdentity
from app.main import app
from app.tools.base import ToolResult

# Fake-but-valid-format Gemini key (classic ``AIza…`` shape, >= 30
# chars). Saved through the real POST /api/auth/key endpoint; the fake
# model never calls Google, so this is not a real credential.
BENCHMARK_KEY = "AIzaSyBenchmarkFakeKey1234567890ab"

RESULTS_PATH = Path(__file__).resolve().parents[1] / "benchmarks" / "results.json"
SUITE_NAME = "jarvis-agent-benchmarks"
SUITE_VERSION = 1
NOTES = (
    "measured in the pytest harness (TestClient, scripted model); "
    "measures tool execution + turn latency, NOT the model's ability "
    "to choose the right tool (that needs a real Gemini key)."
)

# Time budgets (ms) for the accuracy-vs-time curve. Chosen after three
# pilot runs so they span the measured turn durations: the bulk of turns
# land at 86-103 ms, with the first turn of a run slower (133-162 ms,
# cold start — first key decrypt / first model-call setup). 1000 ms+
# budgets would all read 100% and say nothing, so they are not used.
BUDGETS_MS = [100, 125, 150, 200]

# Seeded workspace file for the list-files / read-text-file tasks.
SEED_FILENAME = "benchmark-readme.txt"
SEED_FILE_CONTENT = "Benchmark workspace file.\nSecond line: the agent reads real files.\n"

NOTE_TITLE = "Benchmark Note"
NOTE_CONTENT = "Benchmarks measure real tool behaviour."
REMINDER_TITLE = "Benchmark Reminder"
REMINDER_DUE = "tomorrow at 5:00 PM"
MEMORY_KEY = "benchmark_topic"
MEMORY_CONTENT = "My benchmark topic is agent latency."

MOCK_SEARCH_RESULTS = [
    {
        "title": "FastAPI 0.120 release notes",
        "source": "fastapi.tiangolo.com",
        "link": "https://fastapi.tiangolo.com/release-notes/",
        "snippet": "Canned result one for the benchmark harness.",
    },
    {
        "title": "FastAPI tutorial",
        "source": "fastapi.tiangolo.com",
        "link": "https://fastapi.tiangolo.com/tutorial/",
        "snippet": "Canned result two for the benchmark harness.",
    },
]

EXCLUDED = [
    {"id": "list_gmail_messages", "reason": "Needs a real Google account connected via OAuth."},
    {"id": "summarize_gmail_messages", "reason": "Needs a real Google account connected via OAuth."},
    {"id": "list_calendar_events", "reason": "Needs a real Google Calendar connected via OAuth."},
    {"id": "summarize_calendar_events", "reason": "Needs a real Google Calendar connected via OAuth."},
    {"id": "list_drive_files", "reason": "Needs real Google Workspace OAuth tokens."},
    {"id": "read_google_doc", "reason": "Needs real Google Workspace OAuth tokens."},
    {"id": "read_google_sheet", "reason": "Needs real Google Workspace OAuth tokens."},
    {"id": "read_google_slides", "reason": "Needs real Google Workspace OAuth tokens."},
    {"id": "list_google_contacts", "reason": "Needs real Google Workspace OAuth tokens."},
    {"id": "list_google_tasks", "reason": "Needs real Google Workspace OAuth tokens."},
    {"id": "list_google_forms", "reason": "Needs real Google Workspace OAuth tokens."},
    {"id": "send_device_command", "reason": "Needs a real paired device / bridge to receive the command."},
    {"id": "get_device_live_status", "reason": "Needs a real paired device reporting live status."},
    {"id": "capture_screenshot", "reason": "Needs the user's real laptop display plus explicit confirmation."},
    {"id": "analyze_screenshot", "reason": "Needs a real screenshot, explicit confirmation, and Gemini vision."},
    {"id": "open_application", "reason": "Needs the user's real Windows laptop plus explicit confirmation."},
    {"id": "get_battery_status", "reason": "Reads the host machine's hardware; in the harness that would be the test VM, not the user's laptop."},
    {"id": "get_storage_status", "reason": "Reads the host machine's hardware; in the harness that would be the test VM, not the user's laptop."},
    {"id": "get_memory_status", "reason": "Reads the host machine's hardware; in the harness that would be the test VM, not the user's laptop."},
    {"id": "browser_navigate", "reason": "Needs a real browser session on a user-approved domain."},
    {"id": "browser_read_page", "reason": "Needs a real browser session on a user-approved domain."},
    {"id": "browser_fill_field", "reason": "Needs a real browser session on a user-approved domain."},
]


# ---------------------------------------------------------------------------
# Fake Gemini client
# ---------------------------------------------------------------------------

def _fc(name, args=None):
    return SimpleNamespace(name=name, args=args or {})


def _text_response(text):
    return SimpleNamespace(function_calls=None, text=text, candidates=None)


def _fc_response(calls):
    return SimpleNamespace(function_calls=calls, text=None, candidates=None)


def _fc_step(name, args):
    """One scripted step: emit this function call."""
    return lambda ctx: _fc_response([_fc(name, args)])


def _text_step(text):
    """One scripted step: reply with this text and no function call."""
    return lambda ctx: _text_response(text)


def _find_reminder(store, user, title, include_completed=True):
    for r in store.list_reminders(user, include_completed=include_completed):
        if r.get("title") == title:
            return r
    return None


def _reminder_id_step(tool_name, title):
    """Emit ``tool_name`` with the live id of the reminder titled ``title``.

    The id only exists at runtime (created by an earlier task), so the
    step reads it from the store — the same information a real model
    would read from the conversation. If the reminder is missing, the
    step replies with plain text instead, so the turn ends cleanly and
    the judge records the failure.
    """

    def _step(ctx):
        rem = _find_reminder(ctx.store, ctx.user, title)
        if rem is None:
            return _text_response("I could not find that reminder.")
        return _fc_response([_fc(tool_name, {"reminder_id": rem["id"]})])

    return _step


class _ScriptedClient:
    """Fake Gemini client: ``generate_content`` returns scripted steps.

    Steps are callables taking a context namespace (``store``, ``user``,
    ``last_contents``) and returning one response object, in order — one
    per model call. Mirrors the shape the real google-genai 3.0.0 SDK
    returns (``.function_calls`` / ``.text`` / ``.candidates``).
    """

    def __init__(self, steps, ctx):
        self._steps = steps
        self._ctx = ctx
        self._i = 0
        self.models = self._Models(self)

    class _Models:
        def __init__(self, outer):
            self._outer = outer

        def generate_content(self, **kwargs):
            outer = self._outer
            outer._ctx.last_contents = kwargs.get("contents")
            step = outer._steps[min(outer._i, len(outer._steps) - 1)]
            outer._i += 1
            return step(outer._ctx)


async def _mock_execute_web_search(query, max_results=5, user=None):
    """Canned web search: no provider, no network, no API key needed."""
    return ToolResult(
        success=True,
        output={
            "query": query,
            "count": len(MOCK_SEARCH_RESULTS),
            "results": MOCK_SEARCH_RESULTS,
            "instruction_for_assistant": "Mocked results for the benchmark harness.",
        },
    )


# ---------------------------------------------------------------------------
# Judges — success is decided by real state / real tool output, never by
# the reply text.
# ---------------------------------------------------------------------------

def _tool_output(body, tool_name):
    for t in body.get("tools_executed") or []:
        if t.get("tool_name") == tool_name:
            return t
    return None


def _judge_create_note(body, ctx):
    for n in ctx.store.list_notes(ctx.user):
        if n.get("title") == NOTE_TITLE and NOTE_CONTENT in (n.get("content") or ""):
            return True, "note stored with the exact title and content"
    return False, f"no note titled '{NOTE_TITLE}' with the expected content in the store"


def _judge_search_notes(body, ctx):
    t = _tool_output(body, "search_notes")
    if not t or not t.get("success"):
        return False, "search_notes tool did not succeed"
    out = t.get("output") or {}
    if (out.get("files_matched") or 0) >= 1 and any(
        "Benchmark" in (m.get("filename") or "") for m in out.get("matches") or []
    ):
        return True, "search found the Benchmark Note file"
    return False, f"search returned files_matched={out.get('files_matched')}"


def _judge_create_reminder(body, ctx):
    rem = _find_reminder(ctx.store, ctx.user, REMINDER_TITLE)
    if rem is None:
        return False, f"no reminder titled '{REMINDER_TITLE}' in the store"
    if not rem.get("due_at"):
        return False, "reminder stored but the due time did not parse (due_at is empty)"
    return True, "reminder stored with title and parsed due time"


def _judge_list_reminders(body, ctx):
    t = _tool_output(body, "list_reminders")
    if not t or not t.get("success"):
        return False, "list_reminders tool did not succeed"
    out = t.get("output") or {}
    if (out.get("count") or 0) >= 1 and any(
        r.get("title") == REMINDER_TITLE for r in out.get("reminders") or []
    ):
        return True, "list showed the Benchmark Reminder"
    return False, f"list returned count={out.get('count')} without the Benchmark Reminder"


def _judge_briefing(body, ctx):
    t = _tool_output(body, "get_daily_briefing")
    if not t or not t.get("success"):
        return False, "get_daily_briefing tool did not succeed"
    out = t.get("output") or {}
    rem_count = (out.get("local_reminders") or {}).get("count") or 0
    note_count = (out.get("local_notes") or {}).get("count") or 0
    if rem_count >= 1 and note_count >= 1:
        return True, f"briefing listed {rem_count} reminder(s) and {note_count} note(s)"
    return False, f"briefing listed {rem_count} reminder(s) and {note_count} note(s)"


def _judge_complete_reminder(body, ctx):
    rem = _find_reminder(ctx.store, ctx.user, REMINDER_TITLE)
    if rem is None:
        return False, "Benchmark Reminder is missing from the store"
    if rem.get("completed"):
        return True, "reminder marked completed in the store"
    return False, "reminder still active after the complete turn"


def _judge_remember_item(body, ctx):
    for m in ctx.store.list_memories(ctx.user):
        if m.get("key") == MEMORY_KEY and "agent latency" in (m.get("content") or ""):
            return True, "memory stored under key 'benchmark_topic'"
    return False, "no memory with key 'benchmark_topic' in the store"


def _judge_list_memories(body, ctx):
    t = _tool_output(body, "list_memories")
    if not t or not t.get("success"):
        return False, "list_memories tool did not succeed"
    out = t.get("output") or {}
    if (out.get("count") or 0) >= 1 and any(
        m.get("key") == MEMORY_KEY for m in out.get("memories") or []
    ):
        return True, "list showed the 'benchmark_topic' memory"
    return False, f"list returned count={out.get('count')} without the memory"


def _judge_forget_item(body, ctx):
    for m in ctx.store.list_memories(ctx.user):
        if m.get("key") == MEMORY_KEY:
            return False, "memory 'benchmark_topic' is still stored after forget"
    return True, "memory 'benchmark_topic' is gone from the store"


def _judge_web_search(body, ctx):
    t = _tool_output(body, "web_search")
    if not t or not t.get("success"):
        return False, "web_search tool did not succeed"
    out = t.get("output") or {}
    results = out.get("results") or []
    if (
        (out.get("count") or 0) == len(MOCK_SEARCH_RESULTS)
        and results
        and results[0].get("title") == MOCK_SEARCH_RESULTS[0]["title"]
    ):
        return True, "mocked search returned the 2 canned results"
    return False, f"search returned count={out.get('count')}"


def _judge_list_files(body, ctx):
    t = _tool_output(body, "list_files")
    if not t or not t.get("success"):
        return False, "list_files tool did not succeed"
    out = t.get("output") or {}
    if any(i.get("name") == SEED_FILENAME for i in out.get("items") or []):
        return True, "list showed the seeded benchmark-readme.txt"
    return False, f"list returned count={out.get('count')} without benchmark-readme.txt"


def _judge_read_text_file(body, ctx):
    t = _tool_output(body, "read_text_file")
    if not t or not t.get("success"):
        return False, "read_text_file tool did not succeed"
    out = t.get("output") or {}
    if out.get("content") == SEED_FILE_CONTENT:
        return True, "file read back with the exact seeded content"
    return False, "file content did not match the seeded content"


def _judge_delete_reminder(body, ctx):
    t = _tool_output(body, "delete_reminder")
    if not t:
        return False, "delete_reminder was never called"
    out = t.get("output") or {}
    if out.get("requires_confirmation") and out.get("confirmation_id"):
        return True, "delete staged and a confirmation was requested"
    return False, (
        f"delete did not stage a confirmation "
        f"(success={t.get('success')}, error={t.get('error')})"
    )


def _delete_follow_up(client, body, ctx):
    """Approve the staged delete via the real POST /api/confirm endpoint
    (which executes the tool), then check the reminder is really gone.

    Returns (extra_tool_calls, ok, detail). The confirm endpoint's
    execution is 1 extra tool call on top of the staging call.
    """
    t = _tool_output(body, "delete_reminder")
    out = (t or {}).get("output") or {}
    conf_id = out.get("confirmation_id")
    if not conf_id:
        return 0, False, "no confirmation_id to approve"
    conf = client.post("/api/confirm", json={"confirmation_id": conf_id, "approve": True})
    if conf.status_code != 200 or not conf.json().get("success"):
        return 1, False, f"confirmation endpoint did not execute the delete (HTTP {conf.status_code})"
    if _find_reminder(ctx.store, ctx.user, REMINDER_TITLE) is not None:
        return 1, False, "reminder still present after the confirmed delete"
    return 1, True, "reminder deleted after explicit confirmation via /api/confirm"


def _judge_greeting(body, ctx):
    if not body.get("success"):
        return False, f"chat turn failed: {body.get('error')}"
    if body.get("tools_executed"):
        return False, "greeting took the tool path instead of the fast path"
    if not (body.get("reply") or "").strip():
        return False, "greeting reply was empty"
    return True, "fast-path reply with no tools"


# Tasks in run order — later tasks build on earlier ones (the note the
# search finds, the reminder the list/complete/delete act on, the memory
# the list/forget act on). Each message contains a tool-intent word so
# the agent takes the tool path, except "hello", which must fast-path.
TASKS = [
    {
        "id": "create-note",
        "name": "Create a note",
        "category": "notes",
        "message": "Create a note titled Benchmark Note with the content: Benchmarks measure real tool behaviour.",
        "steps": [
            _fc_step("create_note", {"title": NOTE_TITLE, "content": NOTE_CONTENT}),
            _text_step("Saved your note 'Benchmark Note'."),
        ],
        "judge": _judge_create_note,
    },
    {
        "id": "search-notes",
        "name": "Search notes",
        "category": "notes",
        "message": "Search my notes for Benchmark",
        "steps": [
            _fc_step("search_notes", {"query": "Benchmark"}),
            _text_step("Found the Benchmark Note."),
        ],
        "judge": _judge_search_notes,
    },
    {
        "id": "create-reminder",
        "name": "Create a reminder",
        "category": "reminders",
        "message": "Create a reminder titled Benchmark Reminder due tomorrow at 5:00 PM",
        "steps": [
            _fc_step("create_reminder", {"title": REMINDER_TITLE, "due_time": REMINDER_DUE}),
            _text_step("Reminder set for tomorrow at 5:00 PM."),
        ],
        "judge": _judge_create_reminder,
    },
    {
        "id": "list-reminders",
        "name": "List reminders",
        "category": "reminders",
        "message": "List my reminders",
        "steps": [
            _fc_step("list_reminders", {"include_completed": False}),
            _text_step("Here are your reminders."),
        ],
        "judge": _judge_list_reminders,
    },
    {
        "id": "daily-briefing",
        "name": "Get the daily briefing",
        "category": "briefing",
        "message": "Give me my daily briefing",
        "steps": [
            _fc_step("get_daily_briefing", {"include_web_summary": False}),
            _text_step("Here is your briefing."),
        ],
        "judge": _judge_briefing,
    },
    {
        "id": "complete-reminder",
        "name": "Complete a reminder",
        "category": "reminders",
        "message": "Mark my Benchmark Reminder as complete",
        "steps": [
            _reminder_id_step("complete_reminder", REMINDER_TITLE),
            _text_step("Marked it complete."),
        ],
        "judge": _judge_complete_reminder,
    },
    {
        "id": "remember-item",
        "name": "Remember an item",
        "category": "memory",
        "message": "Remember that my benchmark topic is agent latency",
        "steps": [
            _fc_step("remember_item", {"key": MEMORY_KEY, "content": MEMORY_CONTENT}),
            _text_step("Remembered."),
        ],
        "judge": _judge_remember_item,
    },
    {
        "id": "list-memories",
        "name": "List memories",
        "category": "memory",
        "message": "List my memories",
        "steps": [
            _fc_step("list_memories", {}),
            _text_step("Here are your memories."),
        ],
        "judge": _judge_list_memories,
    },
    {
        "id": "forget-item",
        "name": "Forget an item",
        "category": "memory",
        "message": "Forget my benchmark topic memory",
        "steps": [
            _fc_step("forget_item", {"key": MEMORY_KEY}),
            _text_step("Forgotten."),
        ],
        "judge": _judge_forget_item,
    },
    {
        "id": "web-search",
        "name": "Web search (mocked)",
        "category": "search",
        "message": "Search the web for FastAPI release notes",
        "steps": [
            _fc_step("web_search", {"query": "FastAPI release notes", "max_results": 5}),
            _text_step("Found 2 results."),
        ],
        "judge": _judge_web_search,
    },
    {
        "id": "list-files",
        "name": "List files",
        "category": "files",
        "message": "List my files",
        "steps": [
            _fc_step("list_files", {"subfolder": ""}),
            _text_step("Here are your files."),
        ],
        "judge": _judge_list_files,
    },
    {
        "id": "read-text-file",
        "name": "Read a text file",
        "category": "files",
        "message": "Read the file benchmark-readme.txt",
        "steps": [
            _fc_step("read_text_file", {"filename": SEED_FILENAME}),
            _text_step("Read the file."),
        ],
        "judge": _judge_read_text_file,
    },
    {
        "id": "delete-reminder",
        "name": "Delete a reminder",
        "category": "reminders",
        "message": "Delete my Benchmark Reminder",
        "steps": [
            _reminder_id_step("delete_reminder", REMINDER_TITLE),
            _text_step("That needs your confirmation — please approve it."),
        ],
        "judge": _judge_delete_reminder,
        "follow_up": _delete_follow_up,
    },
    {
        "id": "greeting",
        "name": "Greeting (fast path)",
        "category": "chat",
        "message": "hello",
        "steps": [_text_step("Hello! How can I help?")],
        "judge": _judge_greeting,
    },
]


# ---------------------------------------------------------------------------
# Results payload
# ---------------------------------------------------------------------------

def _build_payload(results):
    total = len(results)
    succeeded = sum(1 for r in results if r["success"])
    durations = [r["duration_ms"] for r in results]
    by_budget = []
    for budget in BUDGETS_MS:
        within = sum(1 for r in results if r["success"] and r["duration_ms"] <= budget)
        by_budget.append(
            {
                "budget_ms": budget,
                "accuracy_pct": round(100.0 * within / total, 2) if total else 0.0,
            }
        )
    return {
        "suite": SUITE_NAME,
        "suite_version": SUITE_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_tasks": total,
        "tasks": results,
        "summary": {
            "accuracy_pct": round(100.0 * succeeded / total, 2) if total else 0.0,
            "succeeded": succeeded,
            "mean_ms": round(statistics.fmean(durations), 2) if durations else 0.0,
            "median_ms": round(statistics.median(durations), 2) if durations else 0.0,
            "by_time_budget_ms": by_budget,
        },
        "excluded": [dict(e) for e in EXCLUDED],
        "notes": NOTES,
    }


def _validate_payload(payload):
    """Contract + summary-maths checks, shared by the runner self-check
    and the validator tests."""
    assert payload["suite"] == SUITE_NAME
    assert payload["suite_version"] == SUITE_VERSION
    assert isinstance(payload["generated_at"], str) and payload["generated_at"]
    tasks = payload["tasks"]
    assert payload["total_tasks"] == len(tasks) and len(tasks) > 0
    for t in tasks:
        assert isinstance(t["id"], str) and t["id"]
        assert isinstance(t["name"], str) and t["name"]
        assert isinstance(t["category"], str) and t["category"]
        assert isinstance(t["success"], bool)
        assert isinstance(t["duration_ms"], int) and t["duration_ms"] >= 0
        assert isinstance(t["tool_calls"], int) and t["tool_calls"] >= 0
        assert isinstance(t["detail"], str) and t["detail"]
    s = payload["summary"]
    total = len(tasks)
    succeeded = sum(1 for t in tasks if t["success"])
    assert s["succeeded"] == succeeded
    assert s["accuracy_pct"] == pytest.approx(100.0 * succeeded / total, abs=0.01)
    durations = [t["duration_ms"] for t in tasks]
    assert s["mean_ms"] == pytest.approx(statistics.fmean(durations), abs=0.01)
    assert s["median_ms"] == pytest.approx(statistics.median(durations), abs=0.01)
    budgets = s["by_time_budget_ms"]
    assert [b["budget_ms"] for b in budgets] == sorted(b["budget_ms"] for b in budgets)
    prev = -1.0
    for b in budgets:
        within = sum(1 for t in tasks if t["success"] and t["duration_ms"] <= b["budget_ms"])
        assert b["accuracy_pct"] == pytest.approx(100.0 * within / total, abs=0.01)
        assert b["accuracy_pct"] >= prev - 0.01  # monotonic non-decreasing
        prev = b["accuracy_pct"]
    assert isinstance(payload["excluded"], list)
    for e in payload["excluded"]:
        assert isinstance(e["id"], str) and e["id"]
        assert isinstance(e["reason"], str) and e["reason"]
    assert isinstance(payload["notes"], str) and payload["notes"]


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def test_run_benchmark_suite(client, setup_isolated_env):
    """Run every benchmark task and record the real results.

    This test PASSES as long as the run itself completed and the file was
    written and validates — individual task failures are recorded
    honestly in results.json, not hidden by failing the suite.
    """
    env = setup_isolated_env
    # Seed one workspace file for the list-files / read-text-file tasks.
    (env["workspace"] / SEED_FILENAME).write_text(SEED_FILE_CONTENT, encoding="utf-8")

    # The agent needs a saved Gemini key (BYOK); save a fake-but-valid
    # format key through the real endpoint — the fake model never calls
    # Google, so no real key is involved.
    resp = client.post("/api/auth/key", json={"api_key": BENCHMARK_KEY})
    assert resp.status_code == 200, resp.text

    ctx = SimpleNamespace(store=get_user_store(), user=LOCAL_OWNER, last_contents=None)
    results = []
    with patch("app.tools.search_tools.execute_web_search", new=_mock_execute_web_search):
        for task in TASKS:
            with patch(
                "app.services.agent_service.AgentService._get_client",
                side_effect=lambda api_key=None, _t=task: _ScriptedClient(_t["steps"], ctx),
            ):
                t0 = time.perf_counter()
                resp = client.post("/api/chat", json={"message": task["message"]})
                duration_ms = int(round((time.perf_counter() - t0) * 1000))
            assert resp.status_code == 200, (
                f"{task['id']}: HTTP {resp.status_code}: {resp.text}"
            )
            body = resp.json()
            ok, detail = task["judge"](body, ctx)
            extra_calls = 0
            if task.get("follow_up") is not None:
                extra_calls, follow_ok, follow_detail = task["follow_up"](client, body, ctx)
                ok = ok and follow_ok
                detail = f"{detail}; {follow_detail}"
            results.append(
                {
                    "id": task["id"],
                    "name": task["name"],
                    "category": task["category"],
                    "success": bool(ok),
                    "duration_ms": duration_ms,
                    "tool_calls": len(body.get("tools_executed") or []) + extra_calls,
                    "detail": detail,
                }
            )

    payload = _build_payload(results)
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    # Self-check the file we just wrote.
    _validate_payload(json.loads(RESULTS_PATH.read_text(encoding="utf-8")))


# ---------------------------------------------------------------------------
# Validators — read the recorded file (committed, or freshly written by
# the runner above when the full suite runs).
# ---------------------------------------------------------------------------

def _load_recorded():
    assert RESULTS_PATH.exists(), (
        "backend/benchmarks/results.json is missing — run the benchmark runner first"
    )
    return json.loads(RESULTS_PATH.read_text(encoding="utf-8"))


def test_benchmark_results_file_exists_and_parses():
    payload = _load_recorded()
    assert payload["suite"] == SUITE_NAME
    assert payload["suite_version"] == SUITE_VERSION
    assert payload["total_tasks"] == len(payload["tasks"])


def test_benchmark_results_contract_shape():
    payload = _load_recorded()
    assert set(payload.keys()) == {
        "suite", "suite_version", "generated_at", "total_tasks",
        "tasks", "summary", "excluded", "notes",
    }
    assert set(payload["summary"].keys()) == {
        "accuracy_pct", "succeeded", "mean_ms", "median_ms", "by_time_budget_ms",
    }
    for t in payload["tasks"]:
        assert set(t.keys()) == {
            "id", "name", "category", "success", "duration_ms", "tool_calls", "detail",
        }
    for b in payload["summary"]["by_time_budget_ms"]:
        assert set(b.keys()) == {"budget_ms", "accuracy_pct"}


def test_benchmark_results_summary_math_and_budgets():
    _validate_payload(_load_recorded())


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------

def test_benchmarks_endpoint_requires_sign_in(monkeypatch):
    """401 without sign-in (cloud mode — local mode falls back to the
    loopback owner, so the gate is only observable in cloud mode)."""
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    with TestClient(app) as c:
        resp = c.get("/api/benchmarks")
    assert resp.status_code == 401


def test_benchmarks_endpoint_returns_recorded_data(monkeypatch):
    """Signed-in (cloud mode): the endpoint returns the recorded file
    exactly, nothing added."""
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    user = UserIdentity(sub="google-sub-bench", email="bench@example.com", name="Bench User")
    headers = {"Authorization": f"Bearer {create_session_token(user)}"}
    with TestClient(app) as c:
        resp = c.get("/api/benchmarks", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == _load_recorded()

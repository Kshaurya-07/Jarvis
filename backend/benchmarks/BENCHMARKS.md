# Jarvis Agent Benchmarks (Piece 22)

A small, deterministic benchmark suite that measures what the Jarvis agent
actually does — real tool execution and real turn latency — through the
same `POST /api/chat` endpoint the Companion uses.

## How it runs

- Runner: `backend/tests/test_agent_benchmarks.py`
  (`test_run_benchmark_suite`). It drives the agent via `TestClient`
  with a **scripted fake Gemini client**: for each task the fake emits
  the tool call that task requires, then a short closing reply. The
  fake is scripted per task, but it reads **real runtime ids** from the
  live store (for example the reminder id created by an earlier task)
  — the same information a real model would read from the conversation.
- The agent itself is real: `AgentService.chat()`, the real tool
  registry, the real per-user store (isolated `tmp_path` workspace /
  notes / reminders / memories per run, via `conftest.py`), and the
  real confirmation flow for the delete task (`POST /api/confirm`).
- The Gemini key is a fake-but-valid-format key saved through the real
  `POST /api/auth/key` endpoint. No request ever reaches Google, and
  no real key or credential is used anywhere in the suite.
- Web search is mocked: `app.tools.search_tools.execute_web_search`
  is patched to return 2 canned results, so the task measures the
  agent's handling of search results, not the Tavily/Google/Brave
  provider or the network.
- Results: `backend/benchmarks/results.json`, written by the runner
  from the run it just performed. Served read-only by
  `GET /api/benchmarks` (auth-gated, `require_user`).

## What each number means

- `success` — judged by the tool's **real effect or real output**,
  never by the reply text:
  - create/list/search tasks: the item is present in the store, or the
    tool's own output lists it.
  - complete/delete: the reminder's stored status actually changed /
    the reminder is actually gone.
  - briefing: the tool's output really contains the reminder and the
    note created earlier in the suite.
  - web search: the tool's output really contains the 2 canned results.
  - greeting: the turn took the fast path (no tools) and returned a
    non-empty reply.
- `duration_ms` — full chat-turn time, `TestClient` request to reply.
  For the delete task it is the staging chat turn only; the
  confirmation (`POST /api/confirm`, the user approving) is not agent
  latency and is not timed. The delete's `tool_calls` counts both
  executions: the staging call in the chat turn and the confirmed
  execution by `/api/confirm`.
- `tool_calls` — number of tool executions in the turn.
- `summary.by_time_budget_ms` — cumulative accuracy: the percentage
  of tasks that **succeeded within** each budget. Budgets are 100 /
  125 / 150 / 200 ms, chosen after three pilot runs so they span the
  measured turn durations (the bulk of turns land at 86–103 ms, the
  first turn of a run slower at 133–162 ms, cold start); they are
  not production latency targets.

## Tasks (in run order — later tasks build on earlier ones)

| id | Task | Success criterion |
|----|------|-------------------|
| `create-note` | Create a note titled "Benchmark Note" | Note exists in the store with the exact title and content |
| `search-notes` | Search notes for "Benchmark" | `search_notes` output matches the Benchmark Note file |
| `create-reminder` | Create "Benchmark Reminder", due tomorrow at 5:00 PM | Reminder exists with the title and a parsed `due_at` |
| `list-reminders` | List reminders | `list_reminders` output contains the Benchmark Reminder |
| `daily-briefing` | Get the daily briefing (no web summary) | Briefing output lists ≥1 reminder and ≥1 note |
| `complete-reminder` | Mark the Benchmark Reminder complete | Stored reminder has `completed: true` |
| `remember-item` | Remember `benchmark_topic` = "My benchmark topic is agent latency." | Memory stored under that key with that content (no secrets used) |
| `list-memories` | List memories | `list_memories` output contains `benchmark_topic` |
| `forget-item` | Forget `benchmark_topic` | The key is gone from the store |
| `web-search` | Search the web for "FastAPI release notes" (mocked) | `web_search` output contains the 2 canned results |
| `list-files` | List files | `list_files` output contains `benchmark-readme.txt` (seeded by the harness) |
| `read-text-file` | Read `benchmark-readme.txt` | `read_text_file` output equals the exact seeded content |
| `delete-reminder` | Delete the Benchmark Reminder | Delete staged with a confirmation, approved via `POST /api/confirm`, reminder gone from the store |
| `greeting` | Say "hello" | Fast-path reply, no tools, non-empty reply |

## Honest limits

- **The benchmark measures tool execution + turn latency, NOT the
  model's ability to choose the right tool.** The fake model is told
  which tool each task needs. Whether a real Gemini model picks the
  right tool for a free-form message needs a real Gemini key and is
  not measured here.
- **Durations are harness durations, not production durations.** The
  fake model answers instantly and everything runs on localhost, so
  turns take milliseconds. A real turn adds real model latency (and
  network), so these numbers say nothing about how fast a live chat
  feels.
- **One user, one run, one machine.** Results vary run to run with
  machine load. The committed `results.json` is the recording of one
  real run, not a performance guarantee.
- **Failing tasks stay in the suite.** A task that fails is recorded
  with `success: false` and its reason in `detail`; tasks are never
  dropped to inflate accuracy.

## Excluded (cannot be measured honestly in this harness)

| Tool / area | Why |
|----|-----|
| Gmail (`list_gmail_messages`, `summarize_gmail_messages`) | Needs a real Google account connected via OAuth |
| Calendar (`list_calendar_events`, `summarize_calendar_events`) | Needs a real Google Calendar via OAuth |
| Google Workspace (`list_drive_files`, `read_google_doc`, `read_google_sheet`, `read_google_slides`, `list_google_contacts`, `list_google_tasks`, `list_google_forms`) | Needs real Google Workspace OAuth tokens |
| `send_device_command`, `get_device_live_status` | Needs a real paired device / bridge reporting live |
| `capture_screenshot`, `analyze_screenshot` | Needs the user's real laptop display, explicit confirmation, and Gemini vision |
| `open_application` | Needs the user's real Windows laptop + explicit confirmation |
| `get_battery_status`, `get_storage_status`, `get_memory_status` | Reads the host machine's hardware; in the harness that would be the test VM, not the user's laptop |
| Browser automation (`browser_navigate`, `browser_read_page`, `browser_fill_field`) | Needs a real browser session on a user-approved domain |

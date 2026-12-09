
from app.core.confirmation import confirmation_manager
from app.tools.reminders_tools import (
    create_reminder,
    list_reminders,
    complete_reminder,
    delete_reminder,
    reminders_storage,
)


def test_create_reminder_success():
    result = create_reminder(
        title="Dentist Appointment",
        due_time="Tomorrow at 3:00 PM",
        notes="Bring medical card",
    )
    assert result.success is True
    assert result.output["reminder"]["title"] == "Dentist Appointment"
    assert result.output["reminder"]["due_time"] == "Tomorrow at 3:00 PM"
    assert result.output["reminder"]["completed"] is False
    assert "cloud account" in result.output["notice"]


def test_create_reminder_validation_errors():
    assert create_reminder(title="", due_time="Tomorrow").success is False
    assert create_reminder(title="Test", due_time="").success is False


def test_list_and_complete_reminders():
    r1 = create_reminder(title="Task 1", due_time="Today").output["reminder"]
    r2 = create_reminder(title="Task 2", due_time="Tomorrow").output["reminder"]

    # Active list
    list_res = list_reminders(include_completed=False)
    assert list_res.success is True
    assert list_res.output["count"] == 2

    # Complete Task 1
    comp_res = complete_reminder(r1["id"])
    assert comp_res.success is True
    assert comp_res.output["reminder"]["completed"] is True

    # Active list should now show 1
    active_res = list_reminders(include_completed=False)
    assert active_res.output["count"] == 1
    assert active_res.output["reminders"][0]["id"] == r2["id"]

    # List including completed should show 2
    all_res = list_reminders(include_completed=True)
    assert all_res.output["count"] == 2


def test_delete_reminder_requires_confirmation():
    r = create_reminder(title="To be deleted", due_time="Soon").output["reminder"]
    rem_id = r["id"]

    # Missing confirmation_id
    del_res1 = delete_reminder(rem_id)
    assert del_res1.success is False
    assert "Confirmation required" in del_res1.error
    assert del_res1.output["requires_confirmation"] is True
    conf_id = del_res1.output["confirmation_id"]

    # Confirm action
    confirmation_manager.confirm_action(conf_id)

    # Perform confirmed deletion
    del_res2 = delete_reminder(rem_id, confirmation_id=conf_id)
    assert del_res2.success is True
    assert "successfully deleted" in del_res2.output["message"]

    # Verify gone
    assert reminders_storage.get_by_id(rem_id) is None


def test_reminders_api_endpoints(client):
    # 1. Create reminder via API
    res = client.post(
        "/api/reminders",
        json={
            "title": "Study FastAPI",
            "due_time": "Friday at 5 PM",
            "notes": "Chapter 4",
        },
    )
    assert res.status_code == 201
    data = res.json()
    rem_id = data["id"]
    assert data["title"] == "Study FastAPI"

    # 2. List reminders via API
    list_res = client.get("/api/reminders")
    assert list_res.status_code == 200
    assert len(list_res.json()) >= 1

    # 3. Mark complete via API
    comp_res = client.patch(f"/api/reminders/{rem_id}/complete")
    assert comp_res.status_code == 200
    assert comp_res.json()["completed"] is True

    # 4. Request delete via API (returns confirmation requirement)
    del_req = client.delete(f"/api/reminders/{rem_id}")
    assert del_req.status_code == 200
    del_data = del_req.json()
    assert del_data["requires_confirmation"] is True
    conf_id = del_data["confirmation_id"]

    # 5. Confirm deletion via confirm API
    confirm_res = client.post("/api/confirm", json={"confirmation_id": conf_id, "approve": True})
    assert confirm_res.status_code == 200
    assert confirm_res.json()["success"] is True


# --- Piece 25: recurring reminders ---

def test_create_daily_reminder_via_tool():
    result = create_reminder(
        title="Morning gym", due_time="2026-12-09T07:00", recurrence="daily")
    assert result.success is True
    rem = result.output["reminder"]
    assert rem["recurrence"] == "daily"
    assert rem["recurrence_days"] == []
    assert rem["completed"] is False
    assert rem["due_at"] is not None


def test_create_weekly_reminder_via_api(client):
    res = client.post("/api/reminders", json={
        "title": "Team standup", "due_time": "2026-12-09T10:00",
        "recurrence": "weekly", "recurrence_days": [0, 2, 4],
    })
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["recurrence"] == "weekly"
    assert data["recurrence_days"] == [0, 2, 4]
    # The list endpoint returns the recurrence fields too.
    listed = client.get("/api/reminders").json()
    assert any(r["id"] == data["id"] and r["recurrence"] == "weekly"
               and r["recurrence_days"] == [0, 2, 4] for r in listed)


def test_create_reminder_defaults_to_one_time(client):
    res = client.post("/api/reminders", json={
        "title": "One-off", "due_time": "2026-12-09T10:00"})
    assert res.status_code == 201, res.text
    assert res.json()["recurrence"] == "none"
    assert res.json()["recurrence_days"] == []


def test_create_reminder_invalid_recurrence_rejected():
    # Unknown cadence.
    bad = create_reminder(title="X", due_time="Tomorrow", recurrence="yearly")
    assert bad.success is False
    assert "yearly" in bad.error
    # Weekly without days.
    bad = create_reminder(title="X", due_time="Tomorrow", recurrence="weekly")
    assert bad.success is False
    assert "recurrence_days" in bad.error
    # Weekly with an out-of-range weekday.
    bad = create_reminder(title="X", due_time="Tomorrow",
                          recurrence="weekly", recurrence_days=[0, 7])
    assert bad.success is False
    assert "7" in bad.error
    # Weekly with a non-integer weekday.
    bad = create_reminder(title="X", due_time="Tomorrow",
                          recurrence="weekly", recurrence_days=["Mon"])
    assert bad.success is False
    # Daily ignores (records no) days instead of erroring.
    ok = create_reminder(title="X", due_time="Tomorrow",
                         recurrence="daily", recurrence_days=[0, 1])
    assert ok.success is True
    assert ok.output["reminder"]["recurrence_days"] == []


def test_create_reminder_invalid_recurrence_rejected_by_api(client):
    res = client.post("/api/reminders", json={
        "title": "X", "due_time": "Tomorrow", "recurrence": "monthly"})
    assert res.status_code == 422
    res = client.post("/api/reminders", json={
        "title": "X", "due_time": "Tomorrow", "recurrence": "weekly"})
    assert res.status_code == 422
    res = client.post("/api/reminders", json={
        "title": "X", "due_time": "Tomorrow",
        "recurrence": "weekly", "recurrence_days": [8]})
    assert res.status_code == 422


def test_old_reminder_without_recurrence_loads_as_one_time():
    from app.tools.reminders_tools import Reminder

    rem = Reminder(id="rem_old", title="Legacy", due_time="Tomorrow")
    assert rem.recurrence == "none"
    assert rem.recurrence_days == []
    # A stored row with a junk recurrence value never breaks loading.
    rem = Reminder(id="rem_old2", title="Legacy 2", due_time="Tomorrow",
                   recurrence="yearly", recurrence_days=[9])
    assert rem.recurrence == "none"
    assert rem.recurrence_days == []


def test_complete_recurring_keeps_series_via_tool():
    import datetime

    r = create_reminder(title="Daily meds", due_time="2020-01-01T00:00",
                        recurrence="daily").output["reminder"]
    old_due_at = r["due_at"]
    assert old_due_at is not None
    comp = complete_reminder(r["id"])
    assert comp.success is True
    rem = comp.output["reminder"]
    # The series survives: still active, due time advanced, not completed.
    assert rem["completed"] is False
    assert rem["completed_at"] is None
    assert rem["recurrence"] == "daily"
    new_due = datetime.datetime.fromisoformat(rem["due_at"])
    assert new_due > datetime.datetime.now(datetime.timezone.utc)
    assert new_due > datetime.datetime.fromisoformat(old_due_at)
    # Same wall-clock time as the fired occurrence (18:30 UTC = midnight IST).
    assert (new_due.hour, new_due.minute) == (18, 30)
    assert "next due" in comp.output["message"]
    # It is still listed as active.
    assert any(x["id"] == r["id"] for x in list_reminders().output["reminders"])


def test_complete_recurring_keeps_series_via_api(client):
    import datetime

    res = client.post("/api/reminders", json={
        "title": "Weekly report", "due_time": "2020-01-01T00:00",
        "recurrence": "weekly", "recurrence_days": [2]})
    assert res.status_code == 201, res.text
    rem_id = res.json()["id"]
    comp = client.patch(f"/api/reminders/{rem_id}/complete")
    assert comp.status_code == 200
    data = comp.json()
    assert data["completed"] is False
    assert data["recurrence"] == "weekly"
    new_due = datetime.datetime.fromisoformat(data["due_at"])
    assert new_due > datetime.datetime.now(datetime.timezone.utc)
    assert new_due.weekday() == 2  # a Wednesday, like the fired occurrence


def test_complete_recurring_without_parseable_due_time_completes():
    r = create_reminder(title="Vague daily", due_time="soon",
                        recurrence="daily").output["reminder"]
    assert r["due_at"] is None
    comp = complete_reminder(r["id"])
    assert comp.success is True
    # No next occurrence can be computed, so it completes like a one-off.
    assert comp.output["reminder"]["completed"] is True


def test_delete_recurring_reminder_mentions_series():
    r = create_reminder(title="Gym", due_time="Tomorrow",
                        recurrence="weekly", recurrence_days=[0, 2, 4]).output["reminder"]
    del_res = delete_reminder(r["id"])
    assert del_res.success is False
    assert "recurring series" in del_res.error
    assert del_res.output["requires_confirmation"] is True

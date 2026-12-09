import datetime
import json
import secrets
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_validator

from app.core.config import settings
from app.core.confirmation import confirmation_manager
from app.tools.base import ToolResult


# Piece 25: recurring reminders. A reminder repeats on a fixed cadence:
# "none" (one-time, the default), "daily", or "weekly" on chosen weekdays
# (Monday=0 .. Sunday=6, matching datetime.date.weekday()).
RECURRENCE_VALUES = ("none", "daily", "weekly")
WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def validate_recurrence(recurrence, recurrence_days):
    """Validate/normalise recurrence inputs; returns (recurrence, days).

    * ``recurrence`` defaults to ``"none"`` when omitted; anything other
      than "none" / "daily" / "weekly" raises ValueError.
    * ``"weekly"`` REQUIRES a non-empty list of valid weekdays 0-6.
    * ``"daily"`` and ``"none"`` ignore any days and record none.
    * Invalid values raise a clear ValueError — never a silent default
      to daily (or any other cadence).
    """
    rec = "none" if recurrence is None else str(recurrence).strip().lower()
    if rec not in RECURRENCE_VALUES:
        raise ValueError(
            f"Invalid recurrence '{recurrence}': must be one of "
            "'none', 'daily', or 'weekly'."
        )
    if rec != "weekly":
        return rec, []
    if not isinstance(recurrence_days, list) or not recurrence_days:
        raise ValueError(
            "Weekly recurrence requires 'recurrence_days': a non-empty "
            "list of weekdays (Monday=0 .. Sunday=6)."
        )
    days = []
    for d in recurrence_days:
        if isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 6:
            raise ValueError(
                f"Invalid weekday {d!r} in 'recurrence_days': weekdays "
                "must be integers from 0 (Monday) to 6 (Sunday)."
            )
        if d not in days:
            days.append(d)
    return rec, sorted(days)


class Reminder(BaseModel):
    """Model representing a locally stored reminder."""
    id: str
    title: str
    due_time: str
    notes: Optional[str] = None
    completed: bool = False
    created_at: str = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )
    completed_at: Optional[str] = None
    # Parsed due time (ISO-8601 UTC) or None when due_time is unparseable.
    # Piece 8: computed in RemindersStorage.add via parse_due_time.
    due_at: Optional[str] = None
    # Piece 25: recurrence cadence. Old rows without these fields load as
    # "none" via the defaults below (backwards compatible).
    recurrence: str = "none"
    recurrence_days: List[int] = Field(default_factory=list)

    @classmethod
    def _normalise_recurrence(cls, values):
        # Load-time leniency only: stored data is never rejected for a
        # bad recurrence value (creation still validates strictly via
        # validate_recurrence). An unknown cadence loads as one-time.
        rec = values.get("recurrence")
        rec = "none" if rec is None else str(rec).strip().lower()
        if rec not in RECURRENCE_VALUES:
            rec = "none"
        days = values.get("recurrence_days") or []
        if rec != "weekly" or not isinstance(days, list):
            days = []
        else:
            days = sorted({d for d in days
                           if isinstance(d, int) and not isinstance(d, bool)
                           and 0 <= d <= 6})
        values["recurrence"] = rec
        values["recurrence_days"] = days
        return values

    @model_validator(mode="before")
    @classmethod
    def _validate_recurrence_fields(cls, values):
        if isinstance(values, dict):
            return cls._normalise_recurrence(dict(values))
        return values


class RemindersStorage:
    """Thread-safe, local JSON storage manager for user reminders."""

    def __init__(self, file_path: Optional[Path] = None):
        self.file_path = file_path or settings.REMINDERS_FILE

    def _load_raw(self) -> List[Dict[str, Any]]:
        if not self.file_path.exists():
            return []
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_raw(self, reminders: List[Dict[str, Any]]) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.file_path, "w", encoding="utf-8") as f:
            json.dump(reminders, f, indent=2, ensure_ascii=False)

    def list_all(self, include_completed: bool = False) -> List[Reminder]:
        raw = self._load_raw()
        results: List[Reminder] = []
        for item in raw:
            try:
                rem = Reminder(**item)
                if include_completed or not rem.completed:
                    results.append(rem)
            except Exception:
                continue
        return results

    def get_by_id(self, reminder_id: str) -> Optional[Reminder]:
        raw = self._load_raw()
        for item in raw:
            if item.get("id") == reminder_id:
                try:
                    return Reminder(**item)
                except Exception:
                    return None
        return None

    def add(self, title: str, due_time: str, notes: Optional[str] = None,
            recurrence: str = "none", recurrence_days: Optional[List[int]] = None) -> Reminder:
        # Local import: parse_due_time lives in app.core, which imports
        # the store — importing it at module level would be a cycle
        # (store imports this module for RemindersStorage).
        from app.core.push_notifications import parse_due_time

        rec, days = validate_recurrence(recurrence, recurrence_days)
        raw = self._load_raw()
        new_id = f"rem_{secrets.token_hex(4)}"
        reminder = Reminder(
            id=new_id,
            title=title.strip(),
            due_time=due_time.strip(),
            notes=notes.strip() if notes else None,
            completed=False,
            due_at=parse_due_time(due_time.strip()),
            recurrence=rec,
            recurrence_days=days,
        )
        raw.append(reminder.model_dump())
        self._save_raw(raw)
        return reminder

    def reschedule(self, reminder_id: str, next_due_at_iso: str) -> Optional[Reminder]:
        """Move a recurring reminder to its next occurrence.

        Sets BOTH ``due_at`` and ``due_time`` to the next occurrence ISO
        string, so the list shows the next due time honestly. Leaves the
        reminder active (completed=False). Returns the updated reminder,
        or None when the id is unknown.
        """
        raw = self._load_raw()
        found = None
        for item in raw:
            if item.get("id") == reminder_id:
                item["due_at"] = next_due_at_iso
                item["due_time"] = next_due_at_iso
                item["completed"] = False
                item["completed_at"] = None
                found = Reminder(**item)
                break
        if found:
            self._save_raw(raw)
        return found

    def complete(self, reminder_id: str) -> Optional[Reminder]:
        # Piece 25: completing a recurring reminder finishes THIS
        # occurrence only — the series keeps going. It is rescheduled to
        # its next occurrence and stays active (completed=False), because
        # setting completed=True would kill the whole series. A recurring
        # reminder whose due time cannot be parsed has no next occurrence
        # to advance to, so it completes like a one-time reminder.
        raw = self._load_raw()
        found = None
        for item in raw:
            if item.get("id") == reminder_id:
                reminder = Reminder(**item)
                if reminder.recurrence in ("daily", "weekly") and reminder.due_at:
                    from app.core.push_notifications import next_occurrence

                    nxt = next_occurrence(
                        reminder.due_at, reminder.recurrence,
                        reminder.recurrence_days,
                    )
                    if nxt:
                        item["due_at"] = nxt
                        item["due_time"] = nxt
                        item["completed"] = False
                        item["completed_at"] = None
                        found = Reminder(**item)
                        break
                item["completed"] = True
                item["completed_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                found = Reminder(**item)
                break
        if found:
            self._save_raw(raw)
        return found

    def delete(self, reminder_id: str) -> bool:
        raw = self._load_raw()
        initial_len = len(raw)
        filtered = [item for item in raw if item.get("id") != reminder_id]
        if len(filtered) < initial_len:
            self._save_raw(filtered)
            return True
        return False


reminders_storage = RemindersStorage()

DISCLAIMER_TEXT = (
    "Note: Reminders are stored in your Jarvis cloud account and shown when you open the app. "
    "Push notifications are opt-in — enable them in Settings → Notifications. "
    "Reminders with a clear date/time can notify you when they are due; "
    "natural-language due times that can't be parsed into a date/time won't notify."
)


def create_reminder(title: str, due_time: str, notes: Optional[str] = None,
                    recurrence: str = "none", recurrence_days: Optional[List[int]] = None,
                    user=None) -> ToolResult:
    """
    Create and store a local reminder on the laptop.

    Args:
        title: Short title or subject of the reminder.
        due_time: When the reminder is due (e.g. 'Tomorrow at 10 AM', '2026-11-10 14:00').
        notes: Optional extra details or context.
        recurrence: 'none' (default, one-time), 'daily', or 'weekly'.
        recurrence_days: Weekdays for weekly recurrence (Monday=0 ..
            Sunday=6); required for 'weekly', ignored otherwise.
    """
    if not isinstance(title, str) or not title.strip():
        return ToolResult(success=False, error="Argument 'title' is required and must be non-empty.")
    if not isinstance(due_time, str) or not due_time.strip():
        return ToolResult(success=False, error="Argument 'due_time' is required and must be non-empty.")
    try:
        rec, days = validate_recurrence(recurrence, recurrence_days)
    except ValueError as e:
        return ToolResult(success=False, error=str(e))

    try:
        from app.core.store import get_user_store
        from app.core.user_context import get_current_user, resolve_user

        u = resolve_user(user or get_current_user())
        reminder = get_user_store().add_reminder(
            u, title=title, due_time=due_time, notes=str(notes) if notes else None,
            recurrence=rec, recurrence_days=days,
        )
        return ToolResult(
            success=True,
            output={
                "reminder": reminder,
                "notice": DISCLAIMER_TEXT,
            },
        )
    except Exception as e:
        return ToolResult(success=False, error=f"Failed to save reminder: {str(e)}")


def list_reminders(include_completed: bool = False, user=None) -> ToolResult:
    """
    List local reminders.
    
    Args:
        include_completed: Whether to include already completed reminders (default False).
    """
    try:
        from app.core.store import get_user_store
        from app.core.user_context import get_current_user, resolve_user

        u = resolve_user(user or get_current_user())
        reminders = get_user_store().list_reminders(u, include_completed=include_completed)
        return ToolResult(
            success=True,
            output={
                "count": len(reminders),
                "reminders": reminders,
                "notice": DISCLAIMER_TEXT,
            },
        )
    except Exception as e:
        return ToolResult(success=False, error=f"Failed to list reminders: {str(e)}")


def complete_reminder(reminder_id: str, user=None) -> ToolResult:
    """
    Mark a local reminder as completed.
    
    Args:
        reminder_id: The unique ID of the reminder (e.g. 'rem_1a2b3c4d').
    """
    if not isinstance(reminder_id, str) or not reminder_id.strip():
        return ToolResult(success=False, error="Argument 'reminder_id' is required.")

    clean_id = reminder_id.strip()
    try:
        from app.core.store import get_user_store
        from app.core.user_context import get_current_user, resolve_user

        u = resolve_user(user or get_current_user())
        reminder = get_user_store().complete_reminder(u, clean_id)
        if not reminder:
            return ToolResult(success=False, error=f"Reminder with ID '{clean_id}' was not found.")
        if not reminder.get("completed") and reminder.get("recurrence") in ("daily", "weekly"):
            # Piece 25: a recurring reminder was rescheduled to its next
            # occurrence, not finished — say so honestly.
            return ToolResult(
                success=True,
                output={
                    "message": (
                        f"Reminder '{reminder['title']}' done for this occurrence — "
                        f"next due {reminder.get('due_time')}."
                    ),
                    "reminder": reminder,
                },
            )
        return ToolResult(
            success=True,
            output={
                "message": f"Reminder '{reminder['title']}' marked as completed.",
                "reminder": reminder,
            },
        )
    except Exception as e:
        return ToolResult(success=False, error=f"Failed to complete reminder: {str(e)}")


def delete_reminder(reminder_id: str, confirmation_id: Optional[str] = None, user=None) -> ToolResult:
    """
    Delete a local reminder. Requires explicit confirmation before deletion.
    
    Args:
        reminder_id: The unique ID of the reminder to delete.
        confirmation_id: Optional confirmation token if already approved.
    """
    if not isinstance(reminder_id, str) or not reminder_id.strip():
        return ToolResult(success=False, error="Argument 'reminder_id' is required.")

    from app.core.store import get_user_store
    from app.core.user_context import get_current_user, resolve_user

    u = resolve_user(user or get_current_user())
    clean_id = reminder_id.strip()
    reminder = get_user_store().get_reminder(u, clean_id)
    if not reminder:
        return ToolResult(success=False, error=f"Reminder with ID '{clean_id}' was not found.")

    action_args = {"reminder_id": clean_id}

    # Piece 25: deleting a recurring reminder stops the whole series
    # (the row IS the series), so the confirmation says so.
    if (reminder.get("recurrence") or "none") in ("daily", "weekly"):
        series_note = " This is a recurring series — deleting it stops the whole series."
    else:
        series_note = ""
    if confirmation_id:
        is_valid = confirmation_manager.validate_and_consume(
            confirmation_id=confirmation_id.strip(),
            tool_name="delete_reminder",
            arguments=action_args,
            user=u,
        )
        if not is_valid:
            return ToolResult(
                success=False,
                error=(
                    f"Confirmation token '{confirmation_id}' is invalid, expired, or has not been approved yet. "
                    "Please approve the confirmation or request a new one."
                ),
            )
    else:
        pending = confirmation_manager.create_pending_action(
            tool_name="delete_reminder",
            arguments=action_args,
            description=(
                f"Delete reminder '{reminder['title']}' ({clean_id})"
                + (f" — recurring series; deleting stops the whole series"
                   if series_note else "")
            ),
            user=u,
        )
        return ToolResult(
            success=False,
            error=(
                f"Confirmation required: Deleting reminder '{reminder['title']}' cannot be undone.{series_note} "
                f"Please confirm this action with confirmation_id '{pending.confirmation_id}'."
            ),
            output={
                "requires_confirmation": True,
                "confirmation_id": pending.confirmation_id,
                "action": "delete_reminder",
                "reminder_id": clean_id,
                "title": reminder["title"],
            },
        )

    # Perform deletion
    deleted = get_user_store().delete_reminder(u, clean_id)
    if deleted:
        return ToolResult(
            success=True,
            output={
                "message": f"Reminder '{reminder['title']}' ({clean_id}) was successfully deleted.",
                "reminder_id": clean_id,
            },
        )
    return ToolResult(success=False, error=f"Failed to delete reminder '{clean_id}'.")

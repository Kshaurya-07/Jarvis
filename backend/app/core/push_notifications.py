"""Proactive push notifications (Piece 8, Phase 1).

Web Push (VAPID) reminders: the browser subscribes once (Settings ->
Notifications), and the server sends a push when a reminder's due time
arrives. The frontend polls ``POST /api/notifications/check-due`` on load
(no service-worker background sync in Phase 1 — the check runs while the
app is open).

Privacy rules, enforced here and in the routes:
* No key material, subscription endpoint, or push key is ever logged.
* The VAPID private key comes only from the ``VAPID_PRIVATE_KEY`` env var
  (set on the Vercel project) — never from the repo, never from a test.
* A data wipe deletes the user's subscriptions, so push stops with it.
* Push is opt-in: no subscription, no notification, no error.

All due times are interpreted in the user's timezone, Asia/Kolkata:
Jarvis's user base is in India and due_time is free text ("tomorrow at
10 AM"), so a bare time with no offset means Kolkata wall-clock time.
Parsed values are stored/returned as ISO-8601 UTC strings.
"""
from __future__ import annotations

import base64
import datetime
import hmac
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.core.config import settings

logger = logging.getLogger("jarvis.push")

USER_TZ = ZoneInfo("Asia/Kolkata")
_MAX_SUBSCRIPTIONS_PER_USER = 10
_PUSH_SUBSCRIPTIONS_KEY = "push_subscriptions"
_PUSH_NOTIFIED_KEY = "push_notified_reminder_ids"
# Piece 15: daily-briefing notifications. The preference is opt-in on top
# of general push (default OFF, per user); the sent-date is the
# once-per-day guard, stored as an Asia/Kolkata calendar date (YYYY-MM-DD).
_BRIEFING_ENABLED_KEY = "briefing_notifications_enabled"
_BRIEFING_LAST_SENT_KEY = "briefing_last_sent_date"
# Notification bodies stay short: a summary plus an honest cue to open
# Jarvis for the full briefing. Never the whole briefing, never invented.
_BRIEFING_BODY_MAX_CHARS = 200

# In-memory per-user throttle for the test/check endpoints: (namespace,
# kind) -> monotonic timestamp of the last allowed call. Process-local
# and reset on redeploy — a throttle is a spam guard, not durable state.
_THROTTLE: Dict[Tuple[str, str], float] = {}
_THROTTLE_WINDOWS = {"test": 60.0, "check-due": 30.0}


class DeadSubscriptionError(Exception):
    """The push service says this subscription is gone (410 Gone / 404).

    Raised (not returned) by :func:`send_push` so the caller can prune the
    subscription instead of retrying it forever.
    """


# ---------------------------------------------------------------------------
# VAPID keypair
# ---------------------------------------------------------------------------

def _b64url(data: bytes) -> str:
    """Base64url without padding, as the Web Push spec requires."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def generate_vapid_keypair() -> Tuple[str, str]:
    """Generate a fresh VAPID (EC P-256) keypair.

    Returns ``(public_b64url, private_b64url)``: the public key is the raw
    65-byte uncompressed point (``0x04 || X || Y``), the private key is
    the raw 32-byte scalar — both base64url-encoded, no PEM, no padding.
    Used by tests to mint throwaway keys at runtime; in production the
    pair lives in the ``VAPID_PUBLIC_KEY`` / ``VAPID_PRIVATE_KEY`` env
    vars and is never generated or logged by the server.
    """
    from cryptography.hazmat.primitives.asymmetric import ec

    private_key = ec.generate_private_key(ec.SECP256R1())
    numbers = private_key.private_numbers()
    private_raw = numbers.private_value.to_bytes(32, "big")
    public_numbers = private_key.public_key().public_numbers()
    public_raw = (
        b"\x04"
        + public_numbers.x.to_bytes(32, "big")
        + public_numbers.y.to_bytes(32, "big")
    )
    return _b64url(public_raw), _b64url(private_raw)


def vapid_configured() -> bool:
    """True when both VAPID keys are set (non-empty) in settings."""
    return bool(
        settings.VAPID_PUBLIC_KEY and settings.VAPID_PUBLIC_KEY.strip()
        and settings.VAPID_PRIVATE_KEY and settings.VAPID_PRIVATE_KEY.strip()
    )


# ---------------------------------------------------------------------------
# Due-time parsing (deterministic, conservative — never guesses)
# ---------------------------------------------------------------------------

_ISO_DATE_RE = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})"
    r"(?:[T ](?P<time>\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?)"
    r"(?P<offset>Z|[+-]\d{2}:?\d{2})?)?$"
)
_TIME_RE = re.compile(
    r"^(?P<hour>\d{1,2}):(?P<minute>\d{2})\s*(?P<ampm>[aA][mM]|[pP][mM])?$"
)
_DAY_AT_RE = re.compile(
    r"^(?P<day>today|tomorrow)\s+at\s+"
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2})\s*(?P<ampm>[aA][mM]|[pP][mM])?$"
)
_IN_RE = re.compile(r"^in\s+(?P<n>\d+)\s+(?P<unit>minutes?|hours?|days?)$")


def _parse_hhmm(hour_s: str, minute_s: str, ampm: Optional[str]) -> Optional[Tuple[int, int]]:
    """Validate a clock time; returns (hour24, minute) or None."""
    try:
        hour = int(hour_s)
        minute = int(minute_s)
    except ValueError:
        return None
    if not 0 <= minute <= 59:
        return None
    if ampm:
        if not 1 <= hour <= 12:
            return None
        if ampm.lower() == "pm" and hour != 12:
            hour += 12
        elif ampm.lower() == "am" and hour == 12:
            hour = 0
    elif not 0 <= hour <= 23:
        return None
    return hour, minute


def _to_utc_iso(dt: datetime.datetime) -> str:
    """Naive datetimes are Kolkata wall-clock; aware ones are honoured."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=USER_TZ)
    return dt.astimezone(datetime.timezone.utc).isoformat()


def parse_due_time(due_time: Any, now: Optional[datetime.datetime] = None) -> Optional[str]:
    """Parse free-text ``due_time`` into an ISO-8601 UTC string, or None.

    All times are interpreted in Asia/Kolkata (see module docstring).
    Supported forms (case-insensitive where words are involved):

    * ISO 8601: ``2026-12-09T10:00``, ``2026-12-09 10:00:00``,
      ``2026-12-09`` (midnight); an explicit ``Z`` or ``±HH:MM`` offset
      is honoured, otherwise the time is Kolkata wall-clock.
    * ``HH:MM`` or ``HH:MM AM/PM`` — today at that time; if already past,
      tomorrow.
    * ``today at HH:MM [AM/PM]`` / ``tomorrow at HH:MM [AM/PM]``.
    * ``in N minutes`` / ``in N hours`` / ``in N days`` (N a positive int).

    Anything else (``"soon"``, ``"later"``, ``"tomorrow"`` with no time,
    ``"next week"``, empty, non-string) returns None. Never raises.
    """
    if not isinstance(due_time, str):
        return None
    text = due_time.strip()
    if not text:
        return None
    try:
        if now is None:
            now = datetime.datetime.now(datetime.timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=datetime.timezone.utc)
        now_local = now.astimezone(USER_TZ)

        lowered = text.lower()

        m = _IN_RE.match(lowered)
        if m:
            n = int(m.group("n"))
            if n <= 0:
                return None
            unit = m.group("unit")
            if unit.startswith("minute"):
                delta = datetime.timedelta(minutes=n)
            elif unit.startswith("hour"):
                delta = datetime.timedelta(hours=n)
            else:
                delta = datetime.timedelta(days=n)
            return (now + delta).astimezone(datetime.timezone.utc).isoformat()

        m = _DAY_AT_RE.match(lowered)
        if m:
            parsed = _parse_hhmm(m.group("hour"), m.group("minute"), m.group("ampm"))
            if parsed is None:
                return None
            hour, minute = parsed
            base = now_local.date()
            if m.group("day") == "tomorrow":
                base = base + datetime.timedelta(days=1)
            dt = datetime.datetime.combine(base, datetime.time(hour, minute), tzinfo=USER_TZ)
            return dt.astimezone(datetime.timezone.utc).isoformat()

        m = _TIME_RE.match(lowered)
        if m:
            parsed = _parse_hhmm(m.group("hour"), m.group("minute"), m.group("ampm"))
            if parsed is None:
                return None
            hour, minute = parsed
            dt = datetime.datetime.combine(
                now_local.date(), datetime.time(hour, minute), tzinfo=USER_TZ)
            if dt <= now_local:
                dt = dt + datetime.timedelta(days=1)
            return dt.astimezone(datetime.timezone.utc).isoformat()

        m = _ISO_DATE_RE.match(text)
        if m:
            date_part = m.group("date")
            time_part = m.group("time") or "00:00:00"
            offset = m.group("offset")
            iso = f"{date_part}T{time_part}"
            if offset:
                iso += "Z" if offset == "Z" else offset
            dt = datetime.datetime.fromisoformat(iso)
            return _to_utc_iso(dt)

        return None
    except Exception:
        # Conservative by design: an unparseable due_time is "no due
        # date", never a crash in the reminder or push path.
        return None


# ---------------------------------------------------------------------------
# Piece 25: recurring reminders — next-occurrence computation
# ---------------------------------------------------------------------------

_WEEKDAY_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def recurrence_label(recurrence, recurrence_days) -> str:
    """Short human label for a reminder's recurrence: "" (one-time),
    "Daily", or e.g. "Mon · Wed · Fri" for weekly. Never raises."""
    try:
        rec = "none" if recurrence is None else str(recurrence).strip().lower()
        if rec == "daily":
            return "Daily"
        if rec == "weekly" and isinstance(recurrence_days, list):
            days = sorted({d for d in recurrence_days
                           if isinstance(d, int) and not isinstance(d, bool)
                           and 0 <= d <= 6})
            if days:
                return " · ".join(_WEEKDAY_SHORT[d] for d in days)
        return ""
    except Exception:
        return ""


def next_occurrence(due_at_iso, recurrence, recurrence_days,
                    now: Optional[datetime.datetime] = None) -> Optional[str]:
    """Next occurrence of a recurring reminder, as ISO-8601 UTC.

    ``due_at_iso`` is the occurrence that just fired (or the current
    due time, when completing an occurrence early). Rules:

    * daily — the fired due time + 1 day, same wall-clock time.
    * weekly — the next date whose weekday (Mon=0..Sun=6) is in
      ``recurrence_days``, strictly after the fired occurrence's date
      (so the same weekday means next week, not today), same
      wall-clock time.
    * If the computed next occurrence is still in the past relative to
      ``now`` (a sweep ran late), keep stepping forward until it is in
      the future.

    Returns None for a non-recurring cadence, an unparseable due time,
    or an invalid weekly day list. Never raises.
    """
    try:
        rec = "none" if recurrence is None else str(recurrence).strip().lower()
        if rec not in ("daily", "weekly"):
            return None
        if not isinstance(due_at_iso, str) or not due_at_iso.strip():
            return None
        due_dt = datetime.datetime.fromisoformat(due_at_iso.strip())
        if due_dt.tzinfo is None:
            due_dt = due_dt.replace(tzinfo=datetime.timezone.utc)
        if now is None:
            now = datetime.datetime.now(datetime.timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=datetime.timezone.utc)

        if rec == "daily":
            nxt = due_dt + datetime.timedelta(days=1)
            if nxt <= now:
                # Step forward in whole days instead of one at a time,
                # so a reminder missed for months still lands quickly.
                days = (now - nxt).days + 1
                nxt = nxt + datetime.timedelta(days=days)
            return nxt.astimezone(datetime.timezone.utc).isoformat()

        # weekly
        if not isinstance(recurrence_days, list) or not recurrence_days:
            return None
        days = sorted({d for d in recurrence_days
                       if isinstance(d, int) and not isinstance(d, bool)
                       and 0 <= d <= 6})
        if not days:
            return None
        base_date = due_dt.date()
        best = None
        for d in days:
            ahead = (d - base_date.weekday()) % 7
            if ahead == 0:
                ahead = 7  # strictly after the fired occurrence's date
            candidate = base_date + datetime.timedelta(days=ahead)
            if best is None or candidate < best:
                best = candidate
        nxt = datetime.datetime.combine(
            best, due_dt.time(), tzinfo=datetime.timezone.utc)
        if nxt <= now:
            weeks = ((now - nxt).days // 7) + 1
            nxt = nxt + datetime.timedelta(weeks=weeks)
        return nxt.astimezone(datetime.timezone.utc).isoformat()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Subscription storage (per-user settings in the store)
# ---------------------------------------------------------------------------

def _get_store():
    # Local import: store.py imports this module lazily for due_at, so a
    # top-level import here would be a cycle.
    from app.core.store import get_user_store

    return get_user_store()


def list_subscriptions(user) -> List[Dict[str, Any]]:
    """The user's stored push subscriptions (never contains key material
    in logs — callers must not log the returned dicts)."""
    try:
        subs = _get_store().get_setting(user, _PUSH_SUBSCRIPTIONS_KEY)
    except Exception:
        return []
    if not isinstance(subs, list):
        return []
    out = []
    for s in subs:
        if isinstance(s, dict) and isinstance(s.get("endpoint"), str):
            out.append(s)
    return out


def _valid_subscription(sub: Any) -> Optional[Dict[str, Any]]:
    """Validate a raw subscription dict; returns a clean copy or None."""
    if not isinstance(sub, dict):
        return None
    endpoint = sub.get("endpoint")
    keys = sub.get("keys")
    if not isinstance(endpoint, str) or not endpoint.strip():
        return None
    if not endpoint.startswith("https://"):
        return None
    if not isinstance(keys, dict):
        return None
    p256dh = keys.get("p256dh")
    auth = keys.get("auth")
    if not isinstance(p256dh, str) or not p256dh.strip():
        return None
    if not isinstance(auth, str) or not auth.strip():
        return None
    return {
        "endpoint": endpoint.strip(),
        "keys": {"p256dh": p256dh.strip(), "auth": auth.strip()},
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }


def add_subscription(user, sub: Any) -> List[Dict[str, Any]]:
    """Store a subscription; returns the user's updated subscription list.

    Raises ValueError on an invalid subscription. Dedups by endpoint
    (re-subscribing refreshes the keys); caps at 10 per user, dropping
    the oldest when exceeded.
    """
    clean = _valid_subscription(sub)
    if clean is None:
        raise ValueError(
            "Invalid push subscription: endpoint must be a non-empty "
            "https:// URL and keys.p256dh / keys.auth must be non-empty strings."
        )
    subs = list_subscriptions(user)
    subs = [s for s in subs if s.get("endpoint") != clean["endpoint"]]
    subs.append(clean)
    subs = subs[-_MAX_SUBSCRIPTIONS_PER_USER:]
    _get_store().set_setting(user, _PUSH_SUBSCRIPTIONS_KEY, subs)
    return subs


def remove_subscription(user, endpoint: str) -> List[Dict[str, Any]]:
    """Remove one subscription by endpoint (dead-subscription pruning)."""
    subs = [s for s in list_subscriptions(user) if s.get("endpoint") != endpoint]
    _get_store().set_setting(user, _PUSH_SUBSCRIPTIONS_KEY, subs)
    return subs


def remove_all_subscriptions(user) -> None:
    """Delete every push subscription for the user (unsubscribe)."""
    _get_store().set_setting(user, _PUSH_SUBSCRIPTIONS_KEY, [])


def notified_reminder_ids(user) -> List[str]:
    """Reminder ids this user has already been push-notified about."""
    try:
        ids = _get_store().get_setting(user, _PUSH_NOTIFIED_KEY)
    except Exception:
        return []
    if not isinstance(ids, list):
        return []
    return [i for i in ids if isinstance(i, str)]


def mark_reminder_notified(user, reminder_id: str) -> None:
    """Record that a reminder id has been notified (never notify twice)."""
    ids = notified_reminder_ids(user)
    if reminder_id not in ids:
        ids.append(reminder_id)
        _get_store().set_setting(user, _PUSH_NOTIFIED_KEY, ids)


def clear_reminder_notified(user, reminder_id: str) -> None:
    """Remove a reminder id from the notified list, so a later occurrence
    of the same (rescheduled) reminder may fire again. Idempotent: a
    no-op when the id is not in the list. Never raises."""
    try:
        ids = notified_reminder_ids(user)
        if reminder_id in ids:
            ids = [i for i in ids if i != reminder_id]
            _get_store().set_setting(user, _PUSH_NOTIFIED_KEY, ids)
    except Exception:
        return


# ---------------------------------------------------------------------------
# Piece 15: daily-briefing notifications (Phase 1 — manual send only)
# ---------------------------------------------------------------------------

def today_kolkata_date(now: Optional[datetime.datetime] = None) -> str:
    """Today's calendar date in Asia/Kolkata, as YYYY-MM-DD.

    The day boundary is Kolkata wall-clock, consistent with the due-time
    handling above. An aware ``now`` may be passed by tests; naive values
    are treated as UTC.
    """
    if now is None:
        now = datetime.datetime.now(datetime.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=datetime.timezone.utc)
    return now.astimezone(USER_TZ).date().isoformat()


def briefing_notifications_enabled(user) -> bool:
    """Per-user briefing-notification preference. Default OFF: briefing
    notifications are opt-in on top of general push, never on by default."""
    try:
        return bool(_get_store().get_setting(user, _BRIEFING_ENABLED_KEY))
    except Exception:
        return False


def set_briefing_notifications_enabled(user, enabled: bool) -> bool:
    """Store the per-user briefing-notification preference; returns it."""
    value = bool(enabled)
    _get_store().set_setting(user, _BRIEFING_ENABLED_KEY, value)
    return value


def last_briefing_sent_date(user) -> Optional[str]:
    """The Kolkata date (YYYY-MM-DD) a briefing notification was last
    sent for this user, or None if never sent."""
    try:
        value = _get_store().get_setting(user, _BRIEFING_LAST_SENT_KEY)
    except Exception:
        return None
    return value if isinstance(value, str) and value else None


def mark_briefing_sent(user, date_str: Optional[str] = None) -> str:
    """Record that a briefing notification was sent for ``date_str``
    (defaults to today in Asia/Kolkata). Returns the stored date."""
    date_str = date_str or today_kolkata_date()
    _get_store().set_setting(user, _BRIEFING_LAST_SENT_KEY, date_str)
    return date_str


def format_briefing_push_body(briefing_output: Any) -> Optional[str]:
    """Build the notification body from a REAL briefing output dict
    (the ``output`` of :func:`build_daily_briefing`).

    Returns None when there is no content worth notifying about (no
    reminders and no notes) — the caller must then send nothing, never
    a fake or empty briefing notification. The body is a short summary
    of the real briefing, truncated to a notification-safe length, with
    an honest "open Jarvis for the full briefing" cue. Never invents
    content: every word comes from the briefing's own items/counts.
    """
    if not isinstance(briefing_output, dict):
        return None
    reminders = briefing_output.get("local_reminders") or {}
    notes = briefing_output.get("local_notes") or {}
    if not isinstance(reminders, dict):
        reminders = {}
    if not isinstance(notes, dict):
        notes = {}
    items = reminders.get("items") or []
    if not isinstance(items, list):
        items = []
    due_today = []
    for i in items:
        if not isinstance(i, dict) or i.get("priority_status") != "Due Today":
            continue
        title = str(i.get("title", "")).strip()
        if not title:
            continue
        # Piece 25: a recurring reminder is shown with its cadence, not
        # as a one-off — "(repeats daily)" / "(repeats Mon, Wed, Fri)".
        label = recurrence_label(i.get("recurrence"), i.get("recurrence_days"))
        if label == "Daily":
            title = f"{title} (repeats daily)"
        elif label:
            title = f"{title} (repeats {label.replace(' · ', ', ')})"
        due_today.append(title)
    upcoming = len(items) - len(due_today)
    notes_count = notes.get("count") or 0
    if isinstance(notes_count, str):
        try:
            notes_count = int(notes_count)
        except ValueError:
            notes_count = 0
    if not due_today and not items and not notes_count:
        return None
    parts: List[str] = []
    if due_today:
        parts.append("Due today: " + ", ".join(due_today))
    if upcoming > 0:
        parts.append(f"{upcoming} more reminder{'s' if upcoming != 1 else ''} upcoming")
    elif items and not due_today:
        parts.append(f"{len(items)} reminder{'s' if len(items) != 1 else ''} upcoming")
    if notes_count:
        parts.append(f"{notes_count} recent note{'s' if notes_count != 1 else ''}")
    summary = ". ".join(parts)
    body = f"Your daily briefing — {summary}. Open Jarvis for the full briefing."
    if len(body) > _BRIEFING_BODY_MAX_CHARS:
        body = body[: _BRIEFING_BODY_MAX_CHARS - 1].rstrip() + "…"
    return body


def send_briefing_notification(user, body: str) -> Dict[str, Any]:
    """Send a briefing push to all of the user's subscriptions.

    Same delivery rules as the reminder/test paths: dead subscriptions
    (410/404) are pruned, failures are counted, and the caller decides
    whether the send counts as "sent today" (only when ``sent > 0``).
    Returns ``{"sent": int, "failed": int, "pruned": int}``.
    """
    subs = list_subscriptions(user)
    date_str = today_kolkata_date()
    payload = {
        "title": "Jarvis — your daily briefing",
        "body": body,
        "tag": f"jarvis-briefing-{date_str}",
        "url": "/mobile/",
        "type": "briefing",
    }
    sent = 0
    failed = 0
    pruned = 0
    for sub in list(subs):
        try:
            if send_push(sub, payload):
                sent += 1
            else:
                failed += 1
        except DeadSubscriptionError:
            remove_subscription(user, sub.get("endpoint", ""))
            pruned += 1
    return {"sent": sent, "failed": failed, "pruned": pruned}


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------

def send_push(subscription: Dict[str, Any], payload_dict: Dict[str, Any]) -> bool:
    """Send one Web Push message. True on success, False on failure.

    Raises :class:`DeadSubscriptionError` when the push service answers
    410 Gone / 404 — the subscription is dead and must be pruned.
    Returns False (never raises) when VAPID is not configured, pywebpush
    is not installed, or the send fails for any other reason. The
    subscription endpoint and keys are never logged.
    """
    if not vapid_configured():
        return False
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        logger.warning("pywebpush is not installed; push notification skipped.")
        return False
    subscription_info = {
        "endpoint": subscription.get("endpoint"),
        "keys": {
            "p256dh": subscription.get("keys", {}).get("p256dh"),
            "auth": subscription.get("keys", {}).get("auth"),
        },
    }
    try:
        webpush(
            subscription_info,
            data=json.dumps(payload_dict),
            vapid_private_key=settings.VAPID_PRIVATE_KEY,
            vapid_claims={
                "sub": settings.VAPID_SUBJECT
                or "https://jarvis-kumar-shaurya.vercel.app/"
            },
        )
        return True
    except WebPushException as e:
        response = getattr(e, "response", None)
        status_code = getattr(response, "status_code", None)
        if status_code in (404, 410):
            raise DeadSubscriptionError(
                f"Push service returned {status_code}; subscription is dead."
            )
        logger.warning("Push send failed (push service error).")
        return False
    except Exception:
        logger.warning("Push send failed.", exc_info=True)
        return False


# ---------------------------------------------------------------------------
# Due-reminder sweep
# ---------------------------------------------------------------------------

def check_due_reminders(user) -> Dict[str, Any]:
    """Send pushes for the user's incomplete reminders whose due time has
    arrived and that have not been notified before.

    Returns ``{"checked": int, "notified": [{"id", "title"}], "failed":
    int, "pruned": int}``. ``checked`` counts every incomplete reminder
    examined, including ones with no parseable due time (skipped, never
    notified). A reminder is marked notified only after at least one
    subscription accepted the push, so a total failure retries later.
    """
    store = _get_store()
    reminders = store.list_reminders(user, include_completed=False)
    checked = len(reminders)
    notified: List[Dict[str, str]] = []
    failed = 0
    pruned = 0
    already = set(notified_reminder_ids(user))
    subs = list_subscriptions(user)
    now = datetime.datetime.now(datetime.timezone.utc)
    for reminder in reminders:
        rid = reminder.get("id")
        due_at = reminder.get("due_at")
        if not due_at or rid in already:
            continue
        try:
            due_dt = datetime.datetime.fromisoformat(str(due_at))
        except Exception:
            continue
        if due_dt.tzinfo is None:
            due_dt = due_dt.replace(tzinfo=datetime.timezone.utc)
        if due_dt > now:
            continue
        if not subs:
            continue
        title = reminder.get("title") or "Reminder"
        notes = reminder.get("notes")
        body = title if not notes else f"{title} — {notes}"
        payload = {
            "title": "Jarvis",
            "body": body,
            "tag": f"jarvis-reminder-{rid}",
            "url": "/mobile/",
            "type": "reminder",
            "reminder_id": rid,
        }
        sent_any = False
        for sub in list(subs):
            try:
                if send_push(sub, payload):
                    sent_any = True
                else:
                    failed += 1
            except DeadSubscriptionError:
                remove_subscription(user, sub.get("endpoint", ""))
                subs = list_subscriptions(user)
                pruned += 1
        if sent_any:
            # Piece 25: a recurring reminder is rescheduled to its next
            # occurrence instead of being marked done. How the once-only
            # guard distinguishes occurrences: the guard is keyed by
            # reminder id, and a rescheduled reminder has a NEW future
            # due_at, so clearing the id from the notified list after
            # rescheduling makes the next occurrence a distinct firing —
            # the guard still blocks a second push for the same
            # occurrence, and the next occurrence fires when it is due.
            # If no next occurrence can be computed, fall back to the
            # one-time path (mark notified). If the reschedule itself
            # fails, do NOT mark: the reminder stays due and unmarked,
            # so the next sweep retries it (same as a failed send).
            recurrence = (reminder.get("recurrence") or "none")
            rescheduled = False
            reschedule_failed = False
            if recurrence in ("daily", "weekly"):
                nxt = next_occurrence(
                    due_at, recurrence, reminder.get("recurrence_days"))
                if nxt:
                    try:
                        store.reschedule_reminder(user, rid, nxt)
                        clear_reminder_notified(user, rid)
                        already.discard(rid)
                        rescheduled = True
                    except Exception:
                        logger.warning("Recurring reminder reschedule failed.")
                        reschedule_failed = True
            if not rescheduled and not reschedule_failed:
                mark_reminder_notified(user, rid)
                already.add(rid)
            notified.append({"id": rid, "title": title})
    return {"checked": checked, "notified": notified, "failed": failed, "pruned": pruned}


# ---------------------------------------------------------------------------
# Piece 18: scheduled background due checks
# ---------------------------------------------------------------------------

def valid_cron_token(token) -> bool:
    """True when ``token`` matches a configured cron secret.

    Constant-time comparison against both ``CRON_SECRET`` (Vercel
    auto-generated, sent by Vercel cron) and ``JARVIS_CRON_SECRET``
    (manually set, used by the runtime cron). Each secret must be a
    non-empty string; False when neither is configured or the token is
    empty / not a string. Neither the token nor any secret is logged.
    """
    if not isinstance(token, str) or not token:
        return False
    for secret in (settings.CRON_SECRET, settings.JARVIS_CRON_SECRET):
        if isinstance(secret, str) and secret and hmac.compare_digest(token, secret):
            return True
    return False


def sweep_due_reminders_for_all_subscribed_users() -> Dict[str, Any]:
    """Check due reminders for every push-subscribed user.

    Enumerates subscribed namespaces from the store and runs the
    EXISTING :func:`check_due_reminders` for each — same once-only
    guard, same delivery and pruning — so a reminder notified by the
    scheduled sweep is never re-notified by the per-user check (and
    vice versa). Aggregates ONLY counts: no namespaces, emails,
    endpoints, reminder titles, or any user data in the result. A
    per-user exception counts as failed and never aborts the sweep.
    """
    counts = {
        "users_checked": 0,
        "users_notified": 0,
        "notified": 0,
        "failed": 0,
        "pruned": 0,
    }
    try:
        namespaces = _get_store().list_push_subscribed_namespaces()
    except Exception:
        logger.warning("Scheduled due-reminder sweep could not list subscribed users.")
        return counts
    from app.core.user_context import NamespaceIdentity

    for namespace in namespaces or []:
        counts["users_checked"] += 1
        try:
            result = check_due_reminders(NamespaceIdentity(namespace=str(namespace)))
        except Exception:
            # Never log the namespace or any user data.
            logger.warning("Scheduled due-reminder check failed for one user.", exc_info=True)
            counts["failed"] += 1
            continue
        notified = result.get("notified") or []
        counts["notified"] += len(notified)
        counts["failed"] += int(result.get("failed") or 0)
        counts["pruned"] += int(result.get("pruned") or 0)
        if notified:
            counts["users_notified"] += 1
    return counts


# ---------------------------------------------------------------------------
# Piece 19: scheduled daily-briefing notifications (Phase 2)
# ---------------------------------------------------------------------------

async def send_scheduled_briefing_for_user(user) -> Dict[str, Any]:
    """Generate and send the daily briefing for one user, scheduled path.

    Mirrors the manual ``POST /api/notifications/send-briefing`` route
    logic for a given user identity (a ``NamespaceIdentity`` in the
    sweep), with one difference: it never raises and never answers with
    an HTTP error — every outcome is a status dict the sweep can count:

    * ``disabled`` — briefing toggle OFF; skipped, nothing sent or marked.
    * ``already_sent`` — a briefing was already sent today (Kolkata).
    * ``no_subscriptions`` — toggle ON but no push subscription.
    * ``empty`` — the briefing has no reminders or notes; the day is
      NOT marked, so a later send (once content exists) still works.
    * ``failed`` — generation failed, or every subscription failed;
      the day is NOT marked. ``failed`` is 1 for a generation failure
      (no delivery was attempted) and the delivery failure count
      otherwise, so the sweep's aggregate ``failed`` counts failed
      users/deliveries, never briefing text.
    * ``sent`` — pushed to at least one subscription; the day is
      marked, with the delivery counts (``sent`` / ``failed`` /
      ``pruned``).

    A per-user problem never raises: an unexpected exception is caught
    and reported as ``failed`` (``failed`` = 1). No user data — no
    namespace, email, endpoint, title, or briefing text — is ever
    returned or logged here.
    """
    try:
        if not briefing_notifications_enabled(user):
            return {"status": "disabled", "sent": 0, "failed": 0, "pruned": 0}
        today = today_kolkata_date()
        if last_briefing_sent_date(user) == today:
            return {"status": "already_sent", "sent": 0, "failed": 0, "pruned": 0}
        subs = list_subscriptions(user)
        if not subs:
            return {"status": "no_subscriptions", "sent": 0, "failed": 0, "pruned": 0}
        # Lazy import: briefing_tools pulls in the reminders/search tool
        # modules, and store.py imports this module lazily for due-time
        # parsing — a top-level import here would risk a cycle. The
        # import is resolved at call time, so tests may monkeypatch
        # ``app.tools.briefing_tools.build_daily_briefing``.
        from app.tools.briefing_tools import build_daily_briefing

        result = await build_daily_briefing(user=user)
        if not result.success:
            logger.warning("Scheduled briefing generation failed for one user.")
            return {"status": "failed", "sent": 0, "failed": 1, "pruned": 0}
        body = format_briefing_push_body(result.output)
        if body is None:
            return {"status": "empty", "sent": 0, "failed": 0, "pruned": 0}
        delivery = send_briefing_notification(user, body)
        if delivery["sent"] <= 0:
            return {"status": "failed", **delivery}
        mark_briefing_sent(user, today)
        return {"status": "sent", **delivery}
    except Exception:
        # Never log the user identity or any user data.
        logger.warning("Scheduled briefing failed for one user.", exc_info=True)
        return {"status": "failed", "sent": 0, "failed": 1, "pruned": 0}


async def sweep_daily_briefings_for_opted_in_users() -> Dict[str, Any]:
    """Send the daily briefing to every opted-in push-subscribed user.

    Enumerates subscribed namespaces from the store and runs
    :func:`send_scheduled_briefing_for_user` for each — same
    once-per-day guard (Kolkata day), same delivery and pruning as the
    manual send, so a briefing sent by the scheduled sweep is never
    re-sent by the manual endpoint (and vice versa). Aggregates ONLY
    counts: no namespaces, emails, endpoints, titles, or briefing
    text in the result. A per-user exception counts as failed and
    never aborts the sweep.

    Namespaces come from push subscriptions, so a user with the toggle
    ON but no subscription is correctly never enumerated (and never
    counted as checked) — no separate enumeration is needed.
    """
    counts = {
        "users_checked": 0,
        "users_notified": 0,
        "sent": 0,
        "failed": 0,
        "pruned": 0,
    }
    try:
        namespaces = _get_store().list_push_subscribed_namespaces()
    except Exception:
        logger.warning("Scheduled briefing sweep could not list subscribed users.")
        return counts
    from app.core.user_context import NamespaceIdentity

    for namespace in namespaces or []:
        counts["users_checked"] += 1
        try:
            result = await send_scheduled_briefing_for_user(
                NamespaceIdentity(namespace=str(namespace))
            )
        except Exception:
            # Never log the namespace or any user data.
            logger.warning("Scheduled briefing failed for one user.", exc_info=True)
            counts["failed"] += 1
            continue
        counts["sent"] += int(result.get("sent") or 0)
        counts["failed"] += int(result.get("failed") or 0)
        counts["pruned"] += int(result.get("pruned") or 0)
        if result.get("status") == "sent":
            counts["users_notified"] += 1
    return counts


# ---------------------------------------------------------------------------
# Throttle (test / check-due endpoints)
# ---------------------------------------------------------------------------

def check_test_throttle(user, kind: str) -> bool:
    """Per-user rate guard for the push test/check endpoints.

    ``kind`` is ``"test"`` (1 per 60 s) or ``"check-due"`` (1 per 30 s).
    Returns True when the call is allowed (and records it), False when
    throttled. ``user`` is a UserIdentity (``.namespace``) or a bare
    namespace string.
    """
    window = _THROTTLE_WINDOWS.get(kind)
    if window is None:
        return True
    ns = getattr(user, "namespace", user)
    key = (str(ns), kind)
    now = time.monotonic()
    last = _THROTTLE.get(key)
    if last is not None and now - last < window:
        return False
    _THROTTLE[key] = now
    return True

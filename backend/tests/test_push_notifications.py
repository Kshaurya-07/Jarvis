"""Piece 8, Phase 1: proactive push notifications (backend).

Covers: the conservative due-time parser, VAPID keypair generation,
reminder due_at storage, the /api/notifications endpoints (status,
subscribe, delete, test, check-due), per-user isolation, dead-subscription
pruning, the once-only notification guarantee, throttling, and push
removal on data wipe.

Test keys are generated at runtime with generate_vapid_keypair() — no
key material ever appears as a literal in this file.
"""
import datetime

import pytest

import app.core.push_notifications as pn
from app.core.config import settings
from app.core.push_notifications import (
    DeadSubscriptionError,
    generate_vapid_keypair,
    parse_due_time,
)
from app.core.session import create_session_token
from app.core.store import get_user_store
from app.core.user_context import UserIdentity

USER_A = UserIdentity(sub="google-oauth2|user-a", email="a@example.com", name="User A")
USER_B = UserIdentity(sub="google-oauth2|user-b", email="b@example.com", name="User B")

# Fixed "now" for parser tests: 2026-12-09 04:30 UTC == 10:00 Asia/Kolkata.
NOW = datetime.datetime(2026, 12, 9, 4, 30, tzinfo=datetime.timezone.utc)

GOOD_SUB = {
    "endpoint": "https://push.example.com/sub/abc123",
    "keys": {"p256dh": "p256dh-key-material", "auth": "auth-secret"},
}
GOOD_SUB_2 = {
    "endpoint": "https://push.example.com/sub/def456",
    "keys": {"p256dh": "other-p256dh", "auth": "other-auth"},
}


@pytest.fixture
def cloud(monkeypatch):
    """Cloud mode on (file store backend — DATABASE_URL stays None)."""
    monkeypatch.setattr(settings, "CLOUD_MODE", True)
    yield


@pytest.fixture
def vapid(monkeypatch):
    """VAPID configured with keys generated at runtime (never literals)."""
    public, private = generate_vapid_keypair()
    monkeypatch.setattr(settings, "VAPID_PUBLIC_KEY", public)
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", private)
    monkeypatch.setattr(settings, "VAPID_SUBJECT", "https://jarvis-kumar-shaurya.vercel.app/")
    return public


@pytest.fixture(autouse=True)
def _reset_push_throttle():
    pn._THROTTLE.clear()
    yield
    pn._THROTTLE.clear()


def _auth_headers(user: UserIdentity) -> dict:
    return {"Authorization": f"Bearer {create_session_token(user)}"}


def _subscribe(client, user: UserIdentity, sub=None):
    res = client.post("/api/notifications/subscribe",
                      headers=_auth_headers(user), json=sub or GOOD_SUB)
    assert res.status_code == 201, res.text
    return res.json()


def _create_reminder(client, user: UserIdentity, title: str, due_time: str, notes=None):
    res = client.post("/api/reminders", headers=_auth_headers(user), json={
        "title": title, "due_time": due_time, "notes": notes})
    assert res.status_code == 201, res.text
    return res.json()


# --- VAPID keypair ---

def test_generate_vapid_keypair_shape():
    import base64

    pub1, priv1 = generate_vapid_keypair()
    pub2, priv2 = generate_vapid_keypair()
    assert pub1 != pub2 and priv1 != priv2
    raw_pub = base64.urlsafe_b64decode(pub1 + "=" * (-len(pub1) % 4))
    raw_priv = base64.urlsafe_b64decode(priv1 + "=" * (-len(priv1) % 4))
    assert len(raw_pub) == 65 and raw_pub[0] == 0x04  # uncompressed point
    assert len(raw_priv) == 32
    assert "=" not in pub1 and "=" not in priv1  # no padding


def test_vapid_configured_flag(monkeypatch):
    monkeypatch.setattr(settings, "VAPID_PUBLIC_KEY", None)
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", None)
    assert pn.vapid_configured() is False
    monkeypatch.setattr(settings, "VAPID_PUBLIC_KEY", "pub")
    assert pn.vapid_configured() is False
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", "priv")
    assert pn.vapid_configured() is True


# --- parse_due_time ---

def test_parse_iso_forms():
    assert parse_due_time("2026-12-09T10:00", now=NOW) == "2026-12-09T04:30:00+00:00"
    assert parse_due_time("2026-12-09T10:00:00", now=NOW) == "2026-12-09T04:30:00+00:00"
    assert parse_due_time("2026-12-09 10:00", now=NOW) == "2026-12-09T04:30:00+00:00"
    assert parse_due_time("2026-12-09 10:00:00", now=NOW) == "2026-12-09T04:30:00+00:00"
    # Date only = midnight Kolkata.
    assert parse_due_time("2026-12-09", now=NOW) == "2026-12-08T18:30:00+00:00"
    # Explicit offset is honoured, not reinterpreted as Kolkata.
    assert parse_due_time("2026-12-09T10:00:00Z", now=NOW) == "2026-12-09T10:00:00+00:00"
    assert parse_due_time("2026-12-09T10:00:00+05:30", now=NOW) == "2026-12-09T04:30:00+00:00"
    assert parse_due_time("2026-12-09T15:30:00+02:00", now=NOW) == "2026-12-09T13:30:00+00:00"


def test_parse_hhmm_today_and_rollover():
    # Now is 10:00 IST: 11:00 is later today, 09:00 already passed.
    assert parse_due_time("11:00", now=NOW) == "2026-12-09T05:30:00+00:00"
    assert parse_due_time("09:00", now=NOW) == "2026-12-10T03:30:00+00:00"
    assert parse_due_time("10:30 AM", now=NOW) == "2026-12-09T05:00:00+00:00"
    assert parse_due_time("9:00 am", now=NOW) == "2026-12-10T03:30:00+00:00"
    assert parse_due_time("2:30 pm", now=NOW) == "2026-12-09T09:00:00+00:00"
    assert parse_due_time("12:00 AM", now=NOW) == "2026-12-09T18:30:00+00:00"


def test_parse_today_tomorrow_at():
    assert parse_due_time("today at 15:00", now=NOW) == "2026-12-09T09:30:00+00:00"
    # "today at" is explicit: a past time today stays today (due already).
    assert parse_due_time("today at 09:00", now=NOW) == "2026-12-09T03:30:00+00:00"
    assert parse_due_time("tomorrow at 9:00 AM", now=NOW) == "2026-12-10T03:30:00+00:00"
    assert parse_due_time("Tomorrow at 11:30 PM", now=NOW) == "2026-12-10T18:00:00+00:00"


def test_parse_in_relative():
    assert parse_due_time("in 30 minutes", now=NOW) == "2026-12-09T05:00:00+00:00"
    assert parse_due_time("in 1 minute", now=NOW) == "2026-12-09T04:31:00+00:00"
    assert parse_due_time("in 2 hours", now=NOW) == "2026-12-09T06:30:00+00:00"
    assert parse_due_time("in 1 day", now=NOW) == "2026-12-10T04:30:00+00:00"
    assert parse_due_time("In 3 Days", now=NOW) == "2026-12-12T04:30:00+00:00"


def test_parse_unparseable_returns_none():
    for bad in ("soon", "later", "tomorrow", "", "   ", "next week",
                "Friday at 5 PM", "in five minutes", "in 0 minutes",
                "in -5 minutes", "25:00", "10:60", "13:00 PM",
                "2026-13-01", "2026-12-09T25:00", "yesterday at 10:00",
                None, 123, ["2026-12-09"]):
        assert parse_due_time(bad, now=NOW) is None, bad


# --- due_at stored on reminder creation ---

def test_reminder_due_at_stored_via_api(client, cloud):
    created = _create_reminder(client, USER_A, "Call mum", "2026-12-09T10:00")
    assert created["due_at"] == "2026-12-09T04:30:00+00:00"
    unparsed = _create_reminder(client, USER_A, "Call dad", "soon")
    assert unparsed["due_at"] is None
    listed = client.get("/api/reminders", headers=_auth_headers(USER_A)).json()
    by_title = {r["title"]: r for r in listed}
    assert by_title["Call mum"]["due_at"] == "2026-12-09T04:30:00+00:00"
    assert by_title["Call dad"]["due_at"] is None


# --- status ---

def test_status_requires_auth(client, cloud):
    assert client.get("/api/notifications/status").status_code == 401


def test_status_unconfigured(client, cloud):
    res = client.get("/api/notifications/status", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json() == {
        "vapid_configured": False,
        "vapid_public_key": None,
        "enabled": False,
        "subscriptions_count": 0,
        "briefing_notifications_enabled": False,
        "briefing_last_sent_date": None,
    }


def test_status_configured_no_subs(client, cloud, vapid):
    res = client.get("/api/notifications/status", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    data = res.json()
    assert data["vapid_configured"] is True
    assert data["vapid_public_key"] == vapid
    assert data["enabled"] is False
    assert data["subscriptions_count"] == 0


# --- subscribe ---

def test_subscribe_requires_auth(client, cloud, vapid):
    assert client.post("/api/notifications/subscribe", json=GOOD_SUB).status_code == 401


def test_subscribe_503_when_vapid_unset(client, cloud):
    res = client.post("/api/notifications/subscribe",
                      headers=_auth_headers(USER_A), json=GOOD_SUB)
    assert res.status_code == 503


def test_subscribe_bad_shapes_return_400(client, cloud, vapid):
    headers = _auth_headers(USER_A)
    bad_bodies = [
        {"endpoint": "http://push.example.com/sub/x", "keys": GOOD_SUB["keys"]},
        {"endpoint": "", "keys": GOOD_SUB["keys"]},
        {"endpoint": "not-a-url", "keys": GOOD_SUB["keys"]},
        {"endpoint": "https://push.example.com/sub/x"},
        {"endpoint": "https://push.example.com/sub/x", "keys": {}},
        {"endpoint": "https://push.example.com/sub/x",
         "keys": {"p256dh": "k"}},
        {"endpoint": "https://push.example.com/sub/x",
         "keys": {"p256dh": "", "auth": "a"}},
        {"keys": GOOD_SUB["keys"]},
        {},
        {"endpoint": 123, "keys": GOOD_SUB["keys"]},
    ]
    for body in bad_bodies:
        res = client.post("/api/notifications/subscribe", headers=headers, json=body)
        assert res.status_code == 400, (body, res.status_code, res.text)


def test_subscribe_stores_and_dedups(client, cloud, vapid):
    _subscribe(client, USER_A)
    _subscribe(client, USER_A, GOOD_SUB_2)
    res = client.get("/api/notifications/status", headers=_auth_headers(USER_A))
    assert res.json()["subscriptions_count"] == 2
    assert res.json()["enabled"] is True
    # Same endpoint again: dedup, count stays 2.
    _subscribe(client, USER_A)
    res = client.get("/api/notifications/status", headers=_auth_headers(USER_A))
    assert res.json()["subscriptions_count"] == 2


def test_subscribe_isolation_between_users(client, cloud, vapid):
    _subscribe(client, USER_A)
    res_b = client.get("/api/notifications/status", headers=_auth_headers(USER_B))
    assert res_b.json()["subscriptions_count"] == 0
    assert res_b.json()["enabled"] is False


def test_add_subscription_caps_at_ten(client, cloud):
    store = get_user_store()
    for i in range(11):
        pn.add_subscription(USER_A, {
            "endpoint": f"https://push.example.com/sub/{i}",
            "keys": {"p256dh": f"k{i}", "auth": f"a{i}"},
        })
    subs = pn.list_subscriptions(USER_A)
    assert len(subs) == 10
    endpoints = [s["endpoint"] for s in subs]
    assert "https://push.example.com/sub/0" not in endpoints  # oldest dropped
    assert "https://push.example.com/sub/10" in endpoints


# --- delete subscriptions ---

def test_delete_subscriptions(client, cloud, vapid):
    _subscribe(client, USER_A)
    res = client.delete("/api/notifications/subscriptions", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json() == {"deleted": True, "subscriptions_count": 0}
    assert client.get("/api/notifications/status",
                      headers=_auth_headers(USER_A)).json()["subscriptions_count"] == 0
    assert client.delete("/api/notifications/subscriptions").status_code == 401


# --- check-due ---

def test_check_due_requires_auth(client, cloud, vapid):
    assert client.post("/api/notifications/check-due").status_code == 401


def test_check_due_503_when_vapid_unset(client, cloud):
    res = client.post("/api/notifications/check-due", headers=_auth_headers(USER_A))
    assert res.status_code == 503


def test_check_due_no_subscriptions_is_200_not_error(client, cloud, vapid):
    _create_reminder(client, USER_A, "Past due", "2020-01-01T00:00")
    res = client.post("/api/notifications/check-due", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    data = res.json()
    assert data["checked"] == 1
    assert data["notified"] == []
    assert data["failed"] == 0 and data["pruned"] == 0


def test_check_due_notifies_only_past_due_once(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    past = _create_reminder(client, USER_A, "Past due", "2020-01-01T00:00", notes="urgent")
    _create_reminder(client, USER_A, "Future", "2999-01-01T00:00")
    _create_reminder(client, USER_A, "Vague", "soon")
    calls = []

    def fake_send(subscription, payload):
        calls.append((subscription["endpoint"], payload))
        return True

    monkeypatch.setattr(pn, "send_push", fake_send)
    res = client.post("/api/notifications/check-due", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    data = res.json()
    assert data["checked"] == 3
    assert data["notified"] == [{"id": past["id"], "title": "Past due"}]
    assert data["failed"] == 0 and data["pruned"] == 0
    assert len(calls) == 1
    endpoint, payload = calls[0]
    assert endpoint == GOOD_SUB["endpoint"]
    assert payload["title"] == "Jarvis"
    assert payload["body"] == "Past due — urgent"
    assert payload["tag"] == f"jarvis-reminder-{past['id']}"
    assert payload["url"] == "/mobile/"
    assert payload["type"] == "reminder"
    assert payload["reminder_id"] == past["id"]
    # Second call notifies nothing: already notified (and the future /
    # vague ones still do not qualify).
    pn._THROTTLE.clear()
    res2 = client.post("/api/notifications/check-due", headers=_auth_headers(USER_A))
    assert res2.json()["notified"] == []
    assert len(calls) == 1


def test_check_due_skips_completed_reminders(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    done = _create_reminder(client, USER_A, "Done already", "2020-01-01T00:00")
    res = client.patch(f"/api/reminders/{done['id']}/complete",
                       headers=_auth_headers(USER_A))
    assert res.status_code == 200
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = client.post("/api/notifications/check-due", headers=_auth_headers(USER_A))
    assert res.json()["checked"] == 0  # completed reminders are not examined
    assert res.json()["notified"] == []
    assert calls == []


def test_check_due_throttled_returns_200(client, cloud, vapid):
    _subscribe(client, USER_A)
    first = client.post("/api/notifications/check-due", headers=_auth_headers(USER_A))
    assert first.status_code == 200
    assert first.json()["throttled"] is False
    second = client.post("/api/notifications/check-due", headers=_auth_headers(USER_A))
    assert second.status_code == 200
    assert second.json() == {"checked": 0, "notified": [], "failed": 0,
                             "pruned": 0, "throttled": True}


def test_check_due_failed_send_counts_and_retries(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    past = _create_reminder(client, USER_A, "Flaky", "2020-01-01T00:00")
    monkeypatch.setattr(pn, "send_push", lambda s, p: False)
    res = client.post("/api/notifications/check-due", headers=_auth_headers(USER_A))
    assert res.json()["failed"] == 1
    assert res.json()["notified"] == []
    # Not marked notified, so a later successful sweep still notifies it.
    pn._THROTTLE.clear()
    monkeypatch.setattr(pn, "send_push", lambda s, p: True)
    res2 = client.post("/api/notifications/check-due", headers=_auth_headers(USER_A))
    assert res2.json()["notified"] == [{"id": past["id"], "title": "Flaky"}]


# --- test endpoint ---

def test_test_endpoint_sends_to_all_subs(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    _subscribe(client, USER_A, GOOD_SUB_2)
    calls = []
    monkeypatch.setattr("app.api.routes.send_push",
                        lambda s, p: calls.append((s["endpoint"], p)) or True)
    res = client.post("/api/notifications/test", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json() == {"sent": 2, "failed": 0, "pruned": 0}
    assert len(calls) == 2
    assert calls[0][1]["body"] == "Test notification — push is working."
    assert calls[0][1]["tag"] == "jarvis-test"
    assert calls[0][1]["type"] == "test"


def test_test_endpoint_prunes_dead_subscription(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    _subscribe(client, USER_A, GOOD_SUB_2)

    def flaky_send(subscription, payload):
        if subscription["endpoint"] == GOOD_SUB["endpoint"]:
            raise DeadSubscriptionError("410 Gone")
        return True

    monkeypatch.setattr("app.api.routes.send_push", flaky_send)
    res = client.post("/api/notifications/test", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json() == {"sent": 1, "failed": 0, "pruned": 1}
    remaining = client.get("/api/notifications/status", headers=_auth_headers(USER_A)).json()
    assert remaining["subscriptions_count"] == 1


def test_test_endpoint_throttled_429(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    monkeypatch.setattr("app.api.routes.send_push", lambda s, p: True)
    assert client.post("/api/notifications/test",
                       headers=_auth_headers(USER_A)).status_code == 200
    res = client.post("/api/notifications/test", headers=_auth_headers(USER_A))
    assert res.status_code == 429
    assert res.headers.get("Retry-After") == "60"


def test_test_endpoint_503_states(client, cloud, vapid):
    # No subscriptions yet.
    res = client.post("/api/notifications/test", headers=_auth_headers(USER_A))
    assert res.status_code == 503
    # VAPID unset.
    pn._THROTTLE.clear()
    res = client.post("/api/notifications/test", headers=_auth_headers(USER_A))
    assert res.status_code == 503


def test_test_endpoint_503_when_vapid_unset(client, cloud, monkeypatch):
    monkeypatch.setattr(settings, "VAPID_PUBLIC_KEY", None)
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", None)
    res = client.post("/api/notifications/test", headers=_auth_headers(USER_A))
    assert res.status_code == 503


# --- send_push unit level (pywebpush stubbed) ---

def _stub_pywebpush(monkeypatch, behaviour):
    """Replace the pywebpush module with a stub whose webpush() behaves
    per ``behaviour``: "ok", "gone" (410), or "boom" (generic error)."""
    import sys
    import types

    class FakeResponse:
        status_code = 410

    class FakeWebPushException(Exception):
        def __init__(self, message, response=None):
            super().__init__(message)
            self.response = response

    def fake_webpush(*args, **kwargs):
        if behaviour == "ok":
            return None
        if behaviour == "gone":
            raise FakeWebPushException("gone", response=FakeResponse())
        raise RuntimeError("network down")

    stub = types.ModuleType("pywebpush")
    stub.webpush = fake_webpush
    stub.WebPushException = FakeWebPushException
    monkeypatch.setitem(sys.modules, "pywebpush", stub)


def test_send_push_success_and_dead_and_failure(vapid, monkeypatch):
    sub = GOOD_SUB
    _stub_pywebpush(monkeypatch, "ok")
    assert pn.send_push(sub, {"title": "Jarvis"}) is True
    _stub_pywebpush(monkeypatch, "gone")
    with pytest.raises(DeadSubscriptionError):
        pn.send_push(sub, {"title": "Jarvis"})
    _stub_pywebpush(monkeypatch, "boom")
    assert pn.send_push(sub, {"title": "Jarvis"}) is False


def test_send_push_returns_false_when_vapid_unset(monkeypatch):
    monkeypatch.setattr(settings, "VAPID_PUBLIC_KEY", None)
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", None)
    assert pn.send_push(GOOD_SUB, {"title": "Jarvis"}) is False


# --- data wipe removes push subscriptions ---

def test_data_wipe_removes_push_subscriptions(client, cloud, vapid):
    _subscribe(client, USER_A)
    assert pn.list_subscriptions(USER_A)
    store = get_user_store()
    store.set_setting(USER_A, "push_notified_reminder_ids", ["rem_x"])
    store.clear_all_user_data(USER_A)
    assert pn.list_subscriptions(USER_A) == []
    assert pn.notified_reminder_ids(USER_A) == []
    assert store.get_setting(USER_A, "push_subscriptions") is None
    assert store.get_setting(USER_A, "push_notified_reminder_ids") is None
    # The other user is untouched.
    _subscribe(client, USER_B)
    store.clear_all_user_data(USER_A)
    assert pn.list_subscriptions(USER_B) != []


def test_data_wipe_endpoint_removes_push_subscriptions(client, cloud, vapid):
    _subscribe(client, USER_A)
    res = client.post("/api/data/clear", headers=_auth_headers(USER_A), json={
        "confirm": True, "confirmation_text": "DELETE ALL DATA"})
    assert res.status_code == 200, res.text
    assert pn.list_subscriptions(USER_A) == []


# --- Piece 15: daily-briefing notifications (Phase 1 — manual send) ---

def _enable_briefing(client, user: UserIdentity):
    res = client.post("/api/notifications/briefing-preference",
                      headers=_auth_headers(user), json={"enabled": True})
    assert res.status_code == 200, res.text
    assert res.json() == {"briefing_notifications_enabled": True}
    return res.json()


def test_briefing_formatter_real_content_and_truncation():
    out = {
        "local_reminders": {"count": 3, "items": [
            {"title": "Call Amma", "priority_status": "Due Today"},
            {"title": "Buy milk", "priority_status": "Due Today"},
            {"title": "Read chapter 5", "priority_status": "Upcoming"},
        ]},
        "local_notes": {"count": 2, "items": []},
    }
    body = pn.format_briefing_push_body(out)
    assert body is not None
    assert "Call Amma" in body and "Buy milk" in body
    assert "1 more reminder upcoming" in body
    assert "2 recent notes" in body
    assert body.endswith("Open Jarvis for the full briefing.")
    assert len(body) <= pn._BRIEFING_BODY_MAX_CHARS
    # A very long briefing is truncated, never sent in full.
    long_out = {
        "local_reminders": {"count": 1, "items": [
            {"title": "x" * 500, "priority_status": "Due Today"}]},
        "local_notes": {"count": 0, "items": []},
    }
    long_body = pn.format_briefing_push_body(long_out)
    assert long_body is not None
    assert len(long_body) <= pn._BRIEFING_BODY_MAX_CHARS


def test_briefing_formatter_empty_returns_none():
    assert pn.format_briefing_push_body({
        "local_reminders": {"count": 0, "items": []},
        "local_notes": {"count": 0, "items": []},
    }) is None
    assert pn.format_briefing_push_body({}) is None
    assert pn.format_briefing_push_body(None) is None
    assert pn.format_briefing_push_body("not a dict") is None


def test_briefing_preference_default_off_and_toggle(client, cloud, vapid):
    assert pn.briefing_notifications_enabled(USER_A) is False
    res = client.get("/api/notifications/status", headers=_auth_headers(USER_A))
    assert res.json()["briefing_notifications_enabled"] is False
    assert res.json()["briefing_last_sent_date"] is None
    _enable_briefing(client, USER_A)
    assert pn.briefing_notifications_enabled(USER_A) is True
    # Toggling off again stops briefing notifications.
    res = client.post("/api/notifications/briefing-preference",
                      headers=_auth_headers(USER_A), json={"enabled": False})
    assert res.status_code == 200
    assert res.json() == {"briefing_notifications_enabled": False}
    assert pn.briefing_notifications_enabled(USER_A) is False
    # Per-user isolation.
    _enable_briefing(client, USER_B)
    assert pn.briefing_notifications_enabled(USER_A) is False
    assert pn.briefing_notifications_enabled(USER_B) is True


def test_briefing_preference_requires_auth_and_valid_body(client, cloud, vapid):
    assert client.post("/api/notifications/briefing-preference",
                       json={"enabled": True}).status_code == 401
    assert client.post("/api/notifications/briefing-preference",
                       headers=_auth_headers(USER_A), json={}).status_code == 400
    assert client.post("/api/notifications/briefing-preference",
                       headers=_auth_headers(USER_A),
                       json={"enabled": "yes"}).status_code == 400


def test_send_briefing_requires_auth(client, cloud, vapid):
    assert client.post("/api/notifications/send-briefing").status_code == 401


def test_send_briefing_503_when_vapid_unset(client, cloud):
    _enable_briefing(client, USER_A)
    res = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 503


def test_send_briefing_disabled_when_preference_off(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json()["status"] == "disabled"
    assert calls == []  # nothing sent while the preference is off


def test_send_briefing_no_subscription_is_503(client, cloud, vapid):
    _enable_briefing(client, USER_A)
    res = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 503
    assert "enable notifications" in res.json()["detail"].lower()


def test_send_briefing_sends_real_briefing_once_per_day(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    calls = []

    def fake_send(subscription, payload):
        calls.append((subscription["endpoint"], payload))
        return True

    monkeypatch.setattr(pn, "send_push", fake_send)
    res = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "sent"
    assert data["sent"] == 1 and data["failed"] == 0 and data["pruned"] == 0
    assert len(calls) == 1
    endpoint, payload = calls[0]
    assert endpoint == GOOD_SUB["endpoint"]
    assert payload["type"] == "briefing"
    assert payload["url"] == "/mobile/"
    assert payload["tag"].startswith("jarvis-briefing-")
    assert "Call Amma" in payload["body"]
    assert "Open Jarvis for the full briefing" in payload["body"]
    # The day is marked: a second send the same day is refused, with no
    # second push.
    res2 = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res2.status_code == 200
    assert res2.json()["status"] == "already_sent"
    assert len(calls) == 1
    # Status reports the sent date.
    status = client.get("/api/notifications/status", headers=_auth_headers(USER_A)).json()
    assert status["briefing_last_sent_date"] == data["date"]


def test_send_briefing_guard_uses_kolkata_day(client, cloud, vapid, monkeypatch):
    """A briefing sent on a previous Kolkata date does not block today."""
    import app.core.push_notifications as pnmod
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    yesterday = (datetime.datetime.now(pnmod.USER_TZ)
                 - datetime.timedelta(days=1)).date().isoformat()
    pnmod.mark_briefing_sent(USER_A, yesterday)
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "sent"
    assert len(calls) == 1


def test_send_briefing_empty_briefing_sends_nothing(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json()["status"] == "empty"
    assert calls == []
    assert pn.last_briefing_sent_date(USER_A) is None  # day not marked


# --- Piece 28: read-only GET /api/notifications/briefing ---

def _create_note_for(user: UserIdentity, title: str, content: str):
    from app.tools.notes_tools import create_note
    res = create_note(title=title, content=content, user=user)
    assert res.success, res.error
    return res.output


def test_get_briefing_returns_real_briefing(client, cloud):
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    _create_note_for(USER_A, "Weekly Sprint",
                     "# Tasks\n- [ ] Review PRs\n- [ ] Update docs")
    res = client.get("/api/notifications/briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 200, res.text
    data = res.json()
    # build_daily_briefing's output is returned AS-IS, plus date + empty.
    assert data["briefing_type"] == "On-Demand Daily Briefing"
    assert data["on_demand"] is True
    assert "generated_at" in data
    assert "attribution" in data
    assert data["date"] == pn.today_kolkata_date()
    assert data["empty"] is False
    reminders = data["local_reminders"]
    assert reminders["count"] == 1
    assert any("Call Amma" in item["title"] for item in reminders["items"])
    notes = data["local_notes"]
    assert notes["count"] == 1
    assert any("Weekly Sprint" in item["title"] for item in notes["items"])
    assert data["web_overview"] is None


def test_get_briefing_does_not_consume_send_guard(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    # Reading twice leaves the guard untouched and sends nothing.
    for _ in range(2):
        res = client.get("/api/notifications/briefing", headers=_auth_headers(USER_A))
        assert res.status_code == 200, res.text
        assert res.json()["empty"] is False
    assert calls == []
    assert pn.last_briefing_sent_date(USER_A) is None
    # A send afterwards is still allowed — the read did not consume the
    # once-per-day guard — and the send then marks the day as usual.
    res = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "sent"
    assert len(calls) == 1
    assert pn.last_briefing_sent_date(USER_A) == pn.today_kolkata_date()
    res2 = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res2.json()["status"] == "already_sent"
    assert len(calls) == 1


def test_get_briefing_empty_when_nothing_to_brief(client, cloud):
    res = client.get("/api/notifications/briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["empty"] is True
    assert data["date"] == pn.today_kolkata_date()
    # Honest empty state: no invented items.
    assert data["local_reminders"]["count"] == 0
    assert data["local_reminders"]["items"] == []
    assert data["local_notes"]["count"] == 0
    assert data["local_notes"]["items"] == []


def test_get_briefing_requires_auth(client, cloud):
    assert client.get("/api/notifications/briefing").status_code == 401


def test_get_briefing_per_user_isolation(client, cloud):
    _create_reminder(client, USER_B, "B secret task", "today at 6:00 PM")
    _create_note_for(USER_B, "B private note", "do not show this to anyone else")
    # USER_A sees an honest empty briefing — none of B's items leak.
    res_a = client.get("/api/notifications/briefing", headers=_auth_headers(USER_A))
    assert res_a.status_code == 200, res_a.text
    data_a = res_a.json()
    assert data_a["empty"] is True
    assert data_a["local_reminders"]["items"] == []
    assert data_a["local_notes"]["items"] == []
    assert "B secret task" not in res_a.text
    assert "B private note" not in res_a.text
    # USER_B sees exactly their own items.
    res_b = client.get("/api/notifications/briefing", headers=_auth_headers(USER_B))
    assert res_b.status_code == 200, res_b.text
    data_b = res_b.json()
    assert data_b["empty"] is False
    assert any("B secret task" in item["title"]
               for item in data_b["local_reminders"]["items"])
    assert any("B private note" in item["title"]
               for item in data_b["local_notes"]["items"])


def test_get_briefing_generation_failure_is_500(client, cloud, monkeypatch):
    import app.api.routes as routes
    from app.tools.base import ToolResult

    async def failing_briefing(**kwargs):
        return ToolResult(success=False, error="briefing boom")

    monkeypatch.setattr(routes, "build_daily_briefing", failing_briefing)
    res = client.get("/api/notifications/briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 500


def test_send_briefing_generation_failure_sends_nothing(client, cloud, vapid, monkeypatch):
    import app.api.routes as routes
    from app.tools.base import ToolResult
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)

    async def failing_briefing(**kwargs):
        return ToolResult(success=False, error="briefing boom")

    monkeypatch.setattr(routes, "build_daily_briefing", failing_briefing)
    res = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 500
    assert calls == []
    assert pn.last_briefing_sent_date(USER_A) is None


def test_send_briefing_all_failed_does_not_mark_day(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    monkeypatch.setattr(pn, "send_push", lambda s, p: False)
    res = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json()["status"] == "failed"
    assert res.json()["sent"] == 0
    assert pn.last_briefing_sent_date(USER_A) is None  # retry stays possible


def test_send_briefing_prunes_dead_subscription(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")

    def dead_send(subscription, payload):
        raise pn.DeadSubscriptionError("gone")

    monkeypatch.setattr(pn, "send_push", dead_send)
    res = client.post("/api/notifications/send-briefing", headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert res.json()["status"] == "failed"
    assert res.json()["pruned"] == 1
    assert pn.list_subscriptions(USER_A) == []
    assert pn.last_briefing_sent_date(USER_A) is None


# --- Piece 18: scheduled background due checks ---

@pytest.fixture
def cron_secret(monkeypatch):
    """A runtime-generated cron token (never a literal that looks like a
    real credential), installed as JARVIS_CRON_SECRET only."""
    import secrets

    token = secrets.token_urlsafe(32)
    monkeypatch.setattr(settings, "JARVIS_CRON_SECRET", token)
    monkeypatch.setattr(settings, "CRON_SECRET", None)
    return token


def _scheduled(client, token=None, method="post"):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    call = client.get if method == "get" else client.post
    return call("/api/notifications/scheduled-check-due", headers=headers)


def test_valid_cron_token_matches_either_secret(monkeypatch):
    import secrets

    token_a = secrets.token_urlsafe(32)
    token_b = secrets.token_urlsafe(32)
    monkeypatch.setattr(settings, "CRON_SECRET", token_a)
    monkeypatch.setattr(settings, "JARVIS_CRON_SECRET", token_b)
    assert pn.valid_cron_token(token_a) is True
    assert pn.valid_cron_token(token_b) is True
    assert pn.valid_cron_token("wrong-token") is False
    assert pn.valid_cron_token("") is False
    assert pn.valid_cron_token(None) is False
    # An empty-string secret is not a configured secret.
    monkeypatch.setattr(settings, "CRON_SECRET", "")
    monkeypatch.setattr(settings, "JARVIS_CRON_SECRET", "")
    assert pn.valid_cron_token(token_a) is False
    assert pn.valid_cron_token("") is False


def test_namespace_identity_attrs():
    from app.core.user_context import NamespaceIdentity

    ident = NamespaceIdentity(namespace=USER_A.namespace,
                              email="a@example.com", name="User A")
    assert ident.namespace == USER_A.namespace
    assert ident.email == "a@example.com"
    assert ident.name == "User A"
    assert ident.is_local_owner is False
    assert NamespaceIdentity(namespace="local-owner").is_local_owner is True


def test_scheduled_check_no_token_is_401(client, cloud, vapid, cron_secret):
    assert _scheduled(client).status_code == 401
    assert _scheduled(client, method="get").status_code == 401


def test_scheduled_check_wrong_and_bare_token_is_401(client, cloud, vapid, cron_secret):
    assert _scheduled(client, "wrong-token").status_code == 401
    # Bearer only: a bare token with no scheme is not accepted.
    res = client.post("/api/notifications/scheduled-check-due",
                      headers={"Authorization": cron_secret})
    assert res.status_code == 401


def test_scheduled_check_valid_jarvis_secret_returns_counts_only(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_A)
    _create_reminder(client, USER_A, "Dentist appointment secret-title",
                     "2020-01-01T00:00")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = _scheduled(client, cron_secret)
    assert res.status_code == 200, res.text
    data = res.json()
    assert set(data) == {"status", "users_checked", "users_notified",
                         "notified", "failed", "pruned"}
    assert data == {"status": "ok", "users_checked": 1, "users_notified": 1,
                    "notified": 1, "failed": 0, "pruned": 0}
    assert len(calls) == 1
    # Aggregate-only: no namespace, email, endpoint or reminder title
    # anywhere in the response body.
    for leaked in (USER_A.namespace, "a@example.com", GOOD_SUB["endpoint"],
                   "Dentist appointment secret-title"):
        assert leaked not in res.text
    # GET works the same as POST (Vercel cron uses GET by default).
    res_get = _scheduled(client, cron_secret, method="get")
    assert res_get.status_code == 200
    assert res_get.json()["notified"] == 0  # already notified above


def test_scheduled_check_valid_vercel_cron_secret(client, cloud, vapid, monkeypatch):
    import secrets

    token = secrets.token_urlsafe(32)
    monkeypatch.setattr(settings, "CRON_SECRET", token)
    monkeypatch.setattr(settings, "JARVIS_CRON_SECRET", None)
    res = _scheduled(client, token)
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_scheduled_check_503_when_no_secret_configured(client, cloud, vapid, monkeypatch):
    monkeypatch.setattr(settings, "CRON_SECRET", None)
    monkeypatch.setattr(settings, "JARVIS_CRON_SECRET", None)
    # Config check comes first: 503 even with no token, and even with
    # a token-shaped header.
    assert _scheduled(client).status_code == 503
    assert _scheduled(client, "some-token").status_code == 503


def test_scheduled_check_503_when_vapid_unset(client, cloud, cron_secret):
    res = _scheduled(client, cron_secret)
    assert res.status_code == 503


def test_scheduled_sweep_notifies_once_then_check_due_is_empty(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_A)
    past = _create_reminder(client, USER_A, "Past due", "2020-01-01T00:00")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = _scheduled(client, cron_secret)
    assert res.status_code == 200
    assert res.json()["notified"] == 1
    assert len(calls) == 1
    # The per-user check afterwards notifies nothing: the once-only
    # guard is shared across both paths.
    res2 = client.post("/api/notifications/check-due", headers=_auth_headers(USER_A))
    assert res2.status_code == 200
    assert res2.json()["notified"] == []
    assert len(calls) == 1


def test_scheduled_sweep_after_check_due_notifies_nothing(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_B)
    _create_reminder(client, USER_B, "Past due", "2020-01-01T00:00")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = client.post("/api/notifications/check-due", headers=_auth_headers(USER_B))
    assert res.status_code == 200
    assert len(res.json()["notified"]) == 1
    assert len(calls) == 1
    res2 = _scheduled(client, cron_secret)
    assert res2.status_code == 200
    assert res2.json() == {"status": "ok", "users_checked": 1,
                           "users_notified": 0, "notified": 0,
                           "failed": 0, "pruned": 0}
    assert len(calls) == 1


def test_list_push_subscribed_namespaces_file_backend(client, cloud, vapid):
    from app.core.user_context import LOCAL_OWNER

    store = get_user_store()
    assert store.list_push_subscribed_namespaces() == []
    _subscribe(client, USER_A)
    namespaces = store.list_push_subscribed_namespaces()
    assert USER_A.namespace in namespaces
    assert USER_B.namespace not in namespaces  # never subscribed
    # The local owner is included when it has subscriptions.
    pn.add_subscription(LOCAL_OWNER, GOOD_SUB)
    assert "local-owner" in store.list_push_subscribed_namespaces()
    pn.remove_all_subscriptions(LOCAL_OWNER)
    assert "local-owner" not in store.list_push_subscribed_namespaces()
    # After deleting A's subscriptions it disappears too.
    res = client.delete("/api/notifications/subscriptions",
                        headers=_auth_headers(USER_A))
    assert res.status_code == 200
    assert store.list_push_subscribed_namespaces() == []
    # A malformed settings file is skipped, never raised.
    broken = settings.DATA_DIR / "users" / "user_broken" / "settings.json"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("{not json", encoding="utf-8")
    assert store.list_push_subscribed_namespaces() == []


def test_sweep_skips_unsubscribed_users(client, cloud, vapid, cron_secret, monkeypatch):
    _create_reminder(client, USER_B, "Past due, no subscription", "2020-01-01T00:00")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = _scheduled(client, cron_secret)
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "users_checked": 0,
                          "users_notified": 0, "notified": 0,
                          "failed": 0, "pruned": 0}
    assert calls == []


def test_sweep_per_user_failure_counts_and_continues(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_A)
    _subscribe(client, USER_B)
    _create_reminder(client, USER_A, "Past due A", "2020-01-01T00:00")
    _create_reminder(client, USER_B, "Past due B", "2020-01-01T00:00")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    original_check = pn.check_due_reminders

    def flaky_check(user):
        if user.namespace == USER_A.namespace:
            raise RuntimeError("boom for one user")
        return original_check(user)

    monkeypatch.setattr(pn, "check_due_reminders", flaky_check)
    res = _scheduled(client, cron_secret)
    assert res.status_code == 200
    data = res.json()
    assert data["users_checked"] == 2
    assert data["users_notified"] == 1  # B still notified
    assert data["notified"] == 1
    assert data["failed"] == 1  # A's failure counted, sweep continued
    assert len(calls) == 1


def test_list_push_subscribed_namespaces_base_raises():
    from app.core.store import UserStore

    with pytest.raises(NotImplementedError):
        UserStore().list_push_subscribed_namespaces()


def test_postgres_list_push_subscribed_namespaces_parses_and_skips_bad_rows(monkeypatch):
    from app.core.store import PostgresUserStore

    store = PostgresUserStore("postgresql://dummy/dummy")
    monkeypatch.setattr(store, "_fetch", lambda sql: [
        {"user_ns": "user_abc",
         "setting_value": '[{"endpoint": "https://push.example.com/x"}]'},
        {"user_ns": "user_bad", "setting_value": "not-json{"},
        {"user_ns": "user_empty", "setting_value": "[]"},
        {"user_ns": "user_null", "setting_value": "null"},
    ])
    assert store.list_push_subscribed_namespaces() == ["user_abc"]


def test_postgres_list_push_subscribed_namespaces_db_error_returns_empty(monkeypatch):
    from app.core.store import PostgresUserStore

    store = PostgresUserStore("postgresql://dummy/dummy")

    def _boom(sql):
        raise RuntimeError("db down")

    monkeypatch.setattr(store, "_fetch", _boom)
    assert store.list_push_subscribed_namespaces() == []


# --- Piece 19: scheduled daily-briefing send (Phase 2) ---

def _scheduled_briefing(client, token=None, method="post"):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    call = client.get if method == "get" else client.post
    return call("/api/notifications/scheduled-send-briefing", headers=headers)


def test_scheduled_briefing_no_token_is_401(client, cloud, vapid, cron_secret):
    assert _scheduled_briefing(client).status_code == 401
    assert _scheduled_briefing(client, method="get").status_code == 401


def test_scheduled_briefing_wrong_and_bare_token_is_401(
        client, cloud, vapid, cron_secret):
    assert _scheduled_briefing(client, "wrong-token").status_code == 401
    # Bearer only: a bare token with no scheme is not accepted.
    res = client.post("/api/notifications/scheduled-send-briefing",
                      headers={"Authorization": cron_secret})
    assert res.status_code == 401


def test_scheduled_briefing_valid_jarvis_secret_returns_counts_only(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma secret-title", "today at 6:00 PM")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = _scheduled_briefing(client, cron_secret)
    assert res.status_code == 200, res.text
    data = res.json()
    assert set(data) == {"status", "users_checked", "users_notified",
                         "sent", "failed", "pruned"}
    assert data == {"status": "ok", "users_checked": 1, "users_notified": 1,
                    "sent": 1, "failed": 0, "pruned": 0}
    assert len(calls) == 1
    assert calls[0]["type"] == "briefing"
    assert "Call Amma secret-title" in calls[0]["body"]
    # Aggregate-only: no namespace, email, endpoint, reminder title or
    # briefing text anywhere in the response body.
    for leaked in (USER_A.namespace, "a@example.com", GOOD_SUB["endpoint"],
                   "Call Amma secret-title"):
        assert leaked not in res.text


def test_scheduled_briefing_valid_vercel_cron_secret(client, cloud, vapid, monkeypatch):
    import secrets

    token = secrets.token_urlsafe(32)
    monkeypatch.setattr(settings, "CRON_SECRET", token)
    monkeypatch.setattr(settings, "JARVIS_CRON_SECRET", None)
    res = _scheduled_briefing(client, token)
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_scheduled_briefing_503_when_no_secret_configured(
        client, cloud, vapid, monkeypatch):
    monkeypatch.setattr(settings, "CRON_SECRET", None)
    monkeypatch.setattr(settings, "JARVIS_CRON_SECRET", None)
    # Config check comes first: 503 even with no token, and even with
    # a token-shaped header.
    assert _scheduled_briefing(client).status_code == 503
    assert _scheduled_briefing(client, "some-token").status_code == 503


def test_scheduled_briefing_503_when_vapid_unset(client, cloud, cron_secret):
    res = _scheduled_briefing(client, cron_secret)
    assert res.status_code == 503


def test_scheduled_briefing_toggle_off_user_skipped(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = _scheduled_briefing(client, cron_secret)
    assert res.status_code == 200, res.text
    # The toggle-OFF user is still counted as checked, but not notified.
    assert res.json() == {"status": "ok", "users_checked": 1,
                          "users_notified": 0, "sent": 0,
                          "failed": 0, "pruned": 0}
    assert calls == []
    assert pn.last_briefing_sent_date(USER_A) is None


def test_scheduled_briefing_sends_once_per_day(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = _scheduled_briefing(client, cron_secret)
    assert res.status_code == 200
    assert res.json()["users_notified"] == 1
    assert res.json()["sent"] == 1
    assert len(calls) == 1
    # A second scheduled call the same day sends nothing (already_sent).
    res2 = _scheduled_briefing(client, cron_secret, method="get")
    assert res2.status_code == 200
    assert res2.json() == {"status": "ok", "users_checked": 1,
                           "users_notified": 0, "sent": 0,
                           "failed": 0, "pruned": 0}
    assert len(calls) == 1


def test_scheduled_briefing_after_manual_send_sends_nothing(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    manual = client.post("/api/notifications/send-briefing",
                         headers=_auth_headers(USER_A))
    assert manual.status_code == 200
    assert manual.json()["status"] == "sent"
    assert len(calls) == 1
    # The once-per-day guard is shared: the scheduled sweep sends
    # nothing after the manual send.
    res = _scheduled_briefing(client, cron_secret)
    assert res.status_code == 200
    assert res.json()["users_notified"] == 0
    assert res.json()["sent"] == 0
    assert len(calls) == 1


def test_scheduled_briefing_then_manual_send_is_already_sent(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = _scheduled_briefing(client, cron_secret)
    assert res.status_code == 200
    assert res.json()["users_notified"] == 1
    assert len(calls) == 1
    # The manual send afterwards is refused by the same guard.
    manual = client.post("/api/notifications/send-briefing",
                         headers=_auth_headers(USER_A))
    assert manual.status_code == 200
    assert manual.json()["status"] == "already_sent"
    assert len(calls) == 1


def test_scheduled_briefing_empty_sends_nothing_and_day_not_marked(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = _scheduled_briefing(client, cron_secret)
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "users_checked": 1,
                          "users_notified": 0, "sent": 0,
                          "failed": 0, "pruned": 0}
    assert calls == []
    assert pn.last_briefing_sent_date(USER_A) is None  # day not marked
    # A later manual send after adding a reminder still works.
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    manual = client.post("/api/notifications/send-briefing",
                         headers=_auth_headers(USER_A))
    assert manual.status_code == 200
    assert manual.json()["status"] == "sent"
    assert len(calls) == 1


def test_scheduled_briefing_generation_failure_sends_nothing(
        client, cloud, vapid, cron_secret, monkeypatch):
    import app.tools.briefing_tools as briefing_tools
    from app.tools.base import ToolResult
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)

    async def failing_briefing(**kwargs):
        return ToolResult(success=False, error="briefing boom")

    # The helper imports build_daily_briefing lazily at call time, so
    # patching the source module takes effect for the scheduled path.
    monkeypatch.setattr(briefing_tools, "build_daily_briefing", failing_briefing)
    res = _scheduled_briefing(client, cron_secret)
    assert res.status_code == 200
    data = res.json()
    assert data["users_checked"] == 1
    assert data["users_notified"] == 0
    assert data["sent"] == 0
    assert data["failed"] == 1
    assert calls == []
    assert pn.last_briefing_sent_date(USER_A) is None  # day not marked


def test_scheduled_briefing_all_failed_does_not_mark_day(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_A)
    _enable_briefing(client, USER_A)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    monkeypatch.setattr(pn, "send_push", lambda s, p: False)
    res = _scheduled_briefing(client, cron_secret)
    assert res.status_code == 200
    data = res.json()
    assert data["users_checked"] == 1
    assert data["users_notified"] == 0
    assert data["sent"] == 0
    assert data["failed"] == 1
    assert pn.last_briefing_sent_date(USER_A) is None  # retry stays possible


def test_scheduled_briefing_per_user_failure_counts_and_continues(
        client, cloud, vapid, cron_secret, monkeypatch):
    _subscribe(client, USER_A)
    _subscribe(client, USER_B)
    _enable_briefing(client, USER_A)
    _enable_briefing(client, USER_B)
    _create_reminder(client, USER_A, "Call Amma", "today at 6:00 PM")
    _create_reminder(client, USER_B, "Buy milk", "today at 6:00 PM")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    original_helper = pn.send_scheduled_briefing_for_user

    async def flaky_helper(user):
        if user.namespace == USER_A.namespace:
            raise RuntimeError("boom for one user")
        return await original_helper(user)

    monkeypatch.setattr(pn, "send_scheduled_briefing_for_user", flaky_helper)
    res = _scheduled_briefing(client, cron_secret)
    assert res.status_code == 200
    data = res.json()
    assert data["users_checked"] == 2
    assert data["users_notified"] == 1  # B still notified
    assert data["sent"] == 1
    assert data["failed"] == 1  # A's failure counted, sweep continued
    assert len(calls) == 1


def test_scheduled_briefing_skips_unsubscribed_users(
        client, cloud, vapid, cron_secret, monkeypatch):
    # Toggle ON and content, but no push subscription: never enumerated
    # and never counted as checked.
    _enable_briefing(client, USER_B)
    _create_reminder(client, USER_B, "Call Amma", "today at 6:00 PM")
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)
    res = _scheduled_briefing(client, cron_secret)
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "users_checked": 0,
                          "users_notified": 0, "sent": 0,
                          "failed": 0, "pruned": 0}
    assert calls == []


# --- Piece 25: recurring reminders ---

# Fixed "now" for next-occurrence tests: Wed 2026-12-09 05:00 UTC.
NOW25 = datetime.datetime(2026, 12, 9, 5, 0, tzinfo=datetime.timezone.utc)


def test_next_occurrence_daily():
    from app.core.push_notifications import next_occurrence

    assert next_occurrence("2026-12-09T04:30:00+00:00", "daily", [], NOW25) == \
        "2026-12-10T04:30:00+00:00"


def test_next_occurrence_daily_late_sweep_steps_forward():
    from app.core.push_notifications import next_occurrence

    # Fired 8 days ago; +1 day would still be past, so it steps forward
    # to the next future day at the same time — never the past.
    assert next_occurrence("2026-12-01T04:30:00+00:00", "daily", [], NOW25) == \
        "2026-12-10T04:30:00+00:00"


def test_next_occurrence_weekly_next_chosen_day():
    from app.core.push_notifications import next_occurrence

    # Fired Wed 2026-12-09 04:30 UTC; Mon/Wed/Fri -> next is Fri 12-11.
    assert next_occurrence("2026-12-09T04:30:00+00:00", "weekly", [0, 2, 4], NOW25) == \
        "2026-12-11T04:30:00+00:00"
    # Only Monday chosen -> Mon 12-14.
    assert next_occurrence("2026-12-09T04:30:00+00:00", "weekly", [0], NOW25) == \
        "2026-12-14T04:30:00+00:00"


def test_next_occurrence_weekly_same_weekday_is_next_week():
    from app.core.push_notifications import next_occurrence

    # Fired on a Wednesday and Wednesday is the only chosen day: the
    # next occurrence is next Wednesday, not today.
    assert next_occurrence("2026-12-09T04:30:00+00:00", "weekly", [2], NOW25) == \
        "2026-12-16T04:30:00+00:00"


def test_next_occurrence_weekly_late_sweep_steps_forward():
    from app.core.push_notifications import next_occurrence

    # Fired Wed 2026-11-04; Wednesdays only; the sweep is 5 weeks late,
    # so it steps forward whole weeks to the next future Wednesday.
    assert next_occurrence("2026-11-04T04:30:00+00:00", "weekly", [2], NOW25) == \
        "2026-12-16T04:30:00+00:00"


def test_next_occurrence_invalid_returns_none_never_raises():
    from app.core.push_notifications import next_occurrence

    assert next_occurrence("2026-12-09T04:30:00+00:00", "none", [], NOW25) is None
    assert next_occurrence("2026-12-09T04:30:00+00:00", "yearly", [], NOW25) is None
    assert next_occurrence("not a date", "daily", [], NOW25) is None
    assert next_occurrence(None, "daily", [], NOW25) is None
    assert next_occurrence("2026-12-09T04:30:00+00:00", "weekly", [], NOW25) is None
    assert next_occurrence("2026-12-09T04:30:00+00:00", "weekly", [7], NOW25) is None
    assert next_occurrence("2026-12-09T04:30:00+00:00", "weekly", None, NOW25) is None
    assert next_occurrence(None, None, None, None) is None
    # A naive due time is read as UTC.
    assert next_occurrence("2026-12-09T04:30:00", "daily", [], NOW25) == \
        "2026-12-10T04:30:00+00:00"


def test_recurrence_label():
    from app.core.push_notifications import recurrence_label

    assert recurrence_label("daily", []) == "Daily"
    assert recurrence_label("weekly", [0, 2, 4]) == "Mon · Wed · Fri"
    assert recurrence_label("weekly", [4, 0, 2, 2]) == "Mon · Wed · Fri"
    assert recurrence_label("none", []) == ""
    assert recurrence_label(None, None) == ""
    assert recurrence_label("yearly", []) == ""


def _create_recurring(client, user, title, due_time, recurrence, days=None):
    body = {"title": title, "due_time": due_time, "recurrence": recurrence}
    if days is not None:
        body["recurrence_days"] = days
    res = client.post("/api/reminders", headers=_auth_headers(user), json=body)
    assert res.status_code == 201, res.text
    return res.json()


def _check_due(client, user):
    pn._THROTTLE.clear()
    res = client.post("/api/notifications/check-due", headers=_auth_headers(user))
    assert res.status_code == 200, res.text
    return res.json()


def test_check_due_reschedules_daily_and_fires_again(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    rem = _create_recurring(client, USER_A, "Daily meds", "2020-01-01T00:00", "daily")
    assert rem["due_at"] == "2019-12-31T18:30:00+00:00"
    calls = []
    monkeypatch.setattr(pn, "send_push", lambda s, p: calls.append(p) or True)

    first = _check_due(client, USER_A)
    assert first["notified"] == [{"id": rem["id"], "title": "Daily meds"}]
    assert len(calls) == 1

    # Rescheduled, not completed: due_at is now in the future, same time.
    after = client.get("/api/reminders", headers=_auth_headers(USER_A)).json()
    assert len(after) == 1
    assert after[0]["completed"] is False
    assert after[0]["recurrence"] == "daily"
    new_due = datetime.datetime.fromisoformat(after[0]["due_at"])
    assert new_due > datetime.datetime.now(datetime.timezone.utc)
    assert (new_due.hour, new_due.minute) == (18, 30)
    # The once-only guard does NOT hold the id after rescheduling.
    assert rem["id"] not in pn.notified_reminder_ids(USER_A)

    # Second sweep notifies nothing: the next occurrence is not due yet.
    assert _check_due(client, USER_A)["notified"] == []
    assert len(calls) == 1

    # Simulate time passing: force the next occurrence due again, and it
    # fires a second time — the guard never blocks a new occurrence.
    get_user_store().reschedule_reminder(USER_A, rem["id"], "2020-01-01T00:00:00+00:00")
    second = _check_due(client, USER_A)
    assert second["notified"] == [{"id": rem["id"], "title": "Daily meds"}]
    assert len(calls) == 2


def test_check_due_reschedules_weekly_to_chosen_day(client, cloud, vapid, monkeypatch):
    _subscribe(client, USER_A)
    rem = _create_recurring(client, USER_A, "Standup", "2020-01-01T00:00",
                            "weekly", [0, 2, 4])
    assert rem["due_at"] == "2019-12-31T18:30:00+00:00"  # a Tuesday
    monkeypatch.setattr(pn, "send_push", lambda s, p: True)
    assert _check_due(client, USER_A)["notified"] == [{"id": rem["id"], "title": "Standup"}]
    after = client.get("/api/reminders", headers=_auth_headers(USER_A)).json()[0]
    assert after["completed"] is False
    nxt = datetime.datetime.fromisoformat(after["due_at"])
    assert nxt > datetime.datetime.now(datetime.timezone.utc)
    assert nxt.weekday() in (0, 2, 4)
    assert (nxt.hour, nxt.minute) == (18, 30)


def test_check_due_no_subscriptions_does_not_reschedule(client, cloud, vapid, monkeypatch):
    rem = _create_recurring(client, USER_A, "Daily meds", "2020-01-01T00:00", "daily")
    monkeypatch.setattr(pn, "send_push", lambda s, p: True)
    data = _check_due(client, USER_A)
    assert data["notified"] == []
    # Still due with its original due_at: the next sweep retries it.
    after = client.get("/api/reminders", headers=_auth_headers(USER_A)).json()[0]
    assert after["due_at"] == "2019-12-31T18:30:00+00:00"
    assert after["completed"] is False


def test_delete_recurring_stops_series(client, cloud, vapid, monkeypatch):
    from app.core.confirmation import confirmation_manager

    _subscribe(client, USER_A)
    rem = _create_recurring(client, USER_A, "Daily meds", "2020-01-01T00:00", "daily")
    monkeypatch.setattr(pn, "send_push", lambda s, p: True)
    assert _check_due(client, USER_A)["notified"] == [{"id": rem["id"], "title": "Daily meds"}]
    # Delete with confirmation.
    req = client.delete(f"/api/reminders/{rem['id']}", headers=_auth_headers(USER_A))
    assert req.status_code == 200
    assert req.json()["requires_confirmation"] is True
    confirmation_manager.confirm_action(req.json()["confirmation_id"])
    done = client.delete(
        f"/api/reminders/{rem['id']}",
        headers=_auth_headers(USER_A),
        params={"confirmation_id": req.json()["confirmation_id"]})
    assert done.status_code == 200
    # Row gone: nothing left to fire.
    assert client.get("/api/reminders", headers=_auth_headers(USER_A)).json() == []
    assert _check_due(client, USER_A) == {
        "checked": 0, "notified": [], "failed": 0, "pruned": 0, "throttled": False}


def test_briefing_push_body_shows_recurrence():
    out = {
        "local_reminders": {"count": 3, "items": [
            {"title": "Gym", "priority_status": "Due Today",
             "recurrence": "daily", "recurrence_days": []},
            {"title": "Standup", "priority_status": "Due Today",
             "recurrence": "weekly", "recurrence_days": [0, 2, 4]},
            {"title": "Dentist", "priority_status": "Due Today",
             "recurrence": "none", "recurrence_days": []},
        ]},
        "local_notes": {"count": 0, "items": []},
    }
    body = pn.format_briefing_push_body(out)
    assert body is not None
    assert "Gym (repeats daily)" in body
    assert "Standup (repeats Mon, Wed, Fri)" in body
    assert "Dentist (repeats" not in body

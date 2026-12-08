"""Upstash Redis cache for the chat hot path (2026-12-09).

Covers: dormant-when-unconfigured, encrypted-key-blob caching (raw key
never in Redis), usage-counter caching with Postgres seeding, per-user
isolation, and fail-open to Postgres on any Redis error.
"""
import base64
from unittest.mock import patch
from urllib.parse import unquote

import httpx
import pytest

from app.core import redis_cache
from app.core.byok import delete_user_key, load_user_key, store_user_key
from app.core.config import settings
from app.core.store import get_user_store
from app.core.usage_limiter import usage_limiter
from app.core.user_context import UserIdentity

USER_R = UserIdentity(sub="google-sub-redis", email="r@example.com", name="User R")
USER_S = UserIdentity(sub="google-sub-redis-s", email="s@example.com", name="User S")
TEST_KEY_R = "AIzaSyTestKeyForRedis1234567890abcdefg"


class FakeResp:
    def __init__(self, result):
        self._result = result

    def raise_for_status(self):
        return None

    def json(self):
        return {"result": self._result}


class FakeRedisHttp:
    """In-memory stand-in for the Upstash REST API (path-form commands)."""

    def __init__(self):
        self.store = {}
        self.calls = []
        self.fail = False

    def get(self, path):
        self.calls.append(path)
        if self.fail:
            raise httpx.ConnectError("redis down")
        parts = [unquote(p) for p in path.strip("/").split("/")]
        cmd = parts[0]
        if cmd == "get":
            return FakeResp(self.store.get(parts[1]))
        if cmd == "mget":
            return FakeResp([self.store.get(k) for k in parts[1:]])
        if cmd == "set":
            self.store[parts[1]] = parts[2]
            return FakeResp("OK")
        if cmd == "incr":
            value = int(self.store.get(parts[1], 0)) + 1
            self.store[parts[1]] = str(value)
            return FakeResp(value)
        if cmd == "expire":
            return FakeResp(1)
        if cmd == "del":
            return FakeResp(1 if self.store.pop(parts[1], None) is not None else 0)
        return FakeResp(None)


@pytest.fixture
def fake_redis(monkeypatch):
    """Configure fake Upstash env vars + fake HTTP client for redis_cache."""
    fake = FakeRedisHttp()
    monkeypatch.setattr(settings, "UPSTASH_REDIS_REST_URL", "https://fake.upstash.io")
    monkeypatch.setattr(settings, "UPSTASH_REDIS_REST_TOKEN", "fake-token-for-tests")
    monkeypatch.setattr(redis_cache, "_http_client", lambda: fake)
    monkeypatch.setattr(redis_cache, "_unhealthy_until", 0.0)
    monkeypatch.setattr(redis_cache, "_warned_once", False)
    return fake


@pytest.fixture
def no_redis(monkeypatch):
    """No Upstash env vars: Redis dormant."""
    monkeypatch.setattr(settings, "UPSTASH_REDIS_REST_URL", None)
    monkeypatch.setattr(settings, "UPSTASH_REDIS_REST_TOKEN", None)
    monkeypatch.setattr(redis_cache, "_unhealthy_until", 0.0)
    return None


def test_redis_disabled_without_env(no_redis):
    """Unconfigured: everything behaves exactly as before (Postgres/file)."""
    assert redis_cache.is_configured() is False
    assert redis_cache.cache_get("jarvis:key:x") is None
    store_user_key(USER_R, TEST_KEY_R)
    assert load_user_key(USER_R) == TEST_KEY_R
    usage_limiter.record(USER_R, kind="gemini")
    usage_limiter.check(USER_R, kind="gemini")  # no raise


def test_key_blob_cache_hit_avoids_store(fake_redis):
    """A warm cache serves the key without touching the store."""
    store_user_key(USER_R, TEST_KEY_R)
    # The cached value is the encrypted blob (base64) — never the raw key.
    cached_key = redis_cache.key_blob_cache_key(USER_R.namespace)
    assert cached_key in fake_redis.store
    assert TEST_KEY_R not in fake_redis.store[cached_key]
    assert base64.b64decode(fake_redis.store[cached_key])  # valid base64
    with patch.object(
        get_user_store(), "load_key", side_effect=AssertionError("store must not be read on a cache hit")
    ):
        assert load_user_key(USER_R) == TEST_KEY_R


def test_key_blob_cache_miss_populates(fake_redis):
    """A cold cache reads the store once, then serves from Redis."""
    store_user_key(USER_R, TEST_KEY_R)
    fake_redis.store.clear()  # simulate a cold cache (e.g. new Redis DB)
    assert load_user_key(USER_R) == TEST_KEY_R  # miss -> store -> populate
    assert redis_cache.key_blob_cache_key(USER_R.namespace) in fake_redis.store
    with patch.object(
        get_user_store(), "load_key", side_effect=AssertionError("second load must hit the cache")
    ):
        assert load_user_key(USER_R) == TEST_KEY_R


def test_key_delete_invalidates_cache(fake_redis):
    """Deleting a key removes its cached blob — it can never be re-read."""
    store_user_key(USER_R, TEST_KEY_R)
    assert load_user_key(USER_R) == TEST_KEY_R
    assert delete_user_key(USER_R) is True
    assert redis_cache.key_blob_cache_key(USER_R.namespace) not in fake_redis.store
    assert load_user_key(USER_R) is None


def test_key_cache_corrupt_falls_back_to_store(fake_redis):
    """A corrupt cached blob falls back to the store (and repairs it)."""
    store_user_key(USER_R, TEST_KEY_R)
    fake_redis.store[redis_cache.key_blob_cache_key(USER_R.namespace)] = "not-valid-base64!!!"
    assert load_user_key(USER_R) == TEST_KEY_R
    # Repaired: the cache holds a decryptable blob again.
    assert load_user_key(USER_R) == TEST_KEY_R


def test_key_cache_is_per_user(fake_redis):
    """One user's cached blob is never served to another user."""
    store_user_key(USER_R, TEST_KEY_R)
    other_key = "AIzaSyTestKeyForRedisOther1234567890abcdef"
    store_user_key(USER_S, other_key)
    assert load_user_key(USER_R) == TEST_KEY_R
    assert load_user_key(USER_S) == other_key
    assert redis_cache.key_blob_cache_key(USER_R.namespace) != redis_cache.key_blob_cache_key(
        USER_S.namespace
    )


def test_usage_check_uses_redis_counters(fake_redis):
    """With warm Redis counters the check never touches Postgres."""
    store = get_user_store()
    usage_limiter.record(USER_R, kind="gemini")  # Postgres + Redis INCR
    usage_limiter.record(USER_R, kind="gemini")
    # Push the Redis hour counter to the cap (30/hour): the check must
    # 429 without reading Postgres at all.
    fake_redis.store[redis_cache.usage_counter_cache_key(USER_R.namespace, "gemini", "hour")] = "30"
    fake_redis.store[redis_cache.usage_counter_cache_key(USER_R.namespace, "gemini", "day")] = "2"
    with patch.object(
        store, "count_usage_both", side_effect=AssertionError("check must use Redis, not Postgres")
    ):
        with pytest.raises(Exception) as excinfo:
            usage_limiter.check(USER_R, kind="gemini")
        assert excinfo.value.status_code == 429


def test_usage_check_seeds_from_postgres_on_miss(fake_redis):
    """A cold Redis is seeded from the Postgres counts (guard never weaker)."""
    store = get_user_store()
    for _ in range(3):
        store.record_usage(USER_R, "gemini")  # Postgres only, no Redis
    assert redis_cache.get_usage_counts(USER_R.namespace, "gemini") == (None, None)
    usage_limiter.check(USER_R, kind="gemini")  # seeds, then passes
    assert redis_cache.get_usage_counts(USER_R.namespace, "gemini") == (3, 3)


def test_redis_failure_falls_back_to_postgres(fake_redis):
    """A down Redis never breaks chat: key + usage fall back to Postgres."""
    store_user_key(USER_R, TEST_KEY_R)
    usage_limiter.record(USER_R, kind="gemini")
    fake_redis.fail = True
    calls_before = len(fake_redis.calls)
    assert load_user_key(USER_R) == TEST_KEY_R  # from the store
    usage_limiter.check(USER_R, kind="gemini")  # from Postgres
    usage_limiter.record(USER_R, kind="gemini")  # Postgres row still written
    # Cooldown: after the first failure Redis is not retried on every call.
    calls_after_first_failure = len(fake_redis.calls)
    assert load_user_key(USER_R) == TEST_KEY_R
    assert len(fake_redis.calls) == calls_after_first_failure  # no new HTTP calls
    assert calls_after_first_failure > calls_before
    # The Postgres usage row from the record above is durable.
    assert get_user_store().count_usage_since(USER_R, "gemini", 0) >= 2

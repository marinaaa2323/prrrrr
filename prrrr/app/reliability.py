import asyncio
import hashlib
import json
import random
import sqlite3
import time
from collections import deque
from pathlib import Path


class CircuitBreaker:
    def __init__(self, failure_threshold=3, recovery_seconds=30):
        self.failure_threshold = failure_threshold
        self.recovery_seconds = recovery_seconds
        self.failures = 0
        self.opened_at = None
        self.state = "closed"

    def snapshot(self):
        return {
            "state": self.state,
            "failures": self.failures,
            "since": self.opened_at,
        }

    def allow_request(self):
        if self.state != "open":
            return True
        if time.monotonic() - self.opened_at >= self.recovery_seconds:
            self.state = "half_open"
            return True
        return False

    def record_success(self):
        self.failures = 0
        self.opened_at = None
        self.state = "closed"

    def record_failure(self, kind):
        if kind not in {"timeout", "unavailable", "provider_unavailable", "rate_limit", "mid_stream"}:
            return
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.opened_at = time.monotonic()
            self.state = "open"


class UserRateLimit:
    def __init__(self, limit=10, window_seconds=60):
        self.limit = limit
        self.window_seconds = window_seconds
        self.events = {}

    def check(self, owner="local"):
        now = time.monotonic()
        events = self.events.setdefault(owner, deque())
        while events and now - events[0] >= self.window_seconds:
            events.popleft()
        if len(events) >= self.limit:
            retry_after = max(1, int(self.window_seconds - (now - events[0])) + 1)
            return False, retry_after
        events.append(now)
        return True, 0


class TTLCache:
    def __init__(self, db_path, ttl_seconds=300):
        self.db_path = db_path
        self.ttl_seconds = ttl_seconds
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS listing_cache (
                    cache_key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )

    @staticmethod
    def make_key(owner, model, template_version, schema_version, parameters):
        payload = {
            "owner": owner,
            "model": model,
            "template_version": template_version,
            "schema_version": schema_version,
            "parameters": parameters,
        }
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()

    def get(self, key):
        with sqlite3.connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT value_json, expires_at FROM listing_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        if not row or row[1] <= time.time():
            return None
        return json.loads(row[0])

    def set(self, key, value):
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                "INSERT OR REPLACE INTO listing_cache(cache_key, value_json, expires_at) VALUES (?, ?, ?)",
                (key, json.dumps(value, ensure_ascii=False), time.time() + self.ttl_seconds),
            )

    def bypass(self, key):
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("DELETE FROM listing_cache WHERE cache_key = ?", (key,))

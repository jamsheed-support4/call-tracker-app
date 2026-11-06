"""In-memory throttles for failed attempts, keyed by client IP (or another key).

Each Limiter is its own bucket: after `max_failures` failed attempts within
`window`, the key is blocked for `cooldown`. A success clears the key's record.

- `login`: /auth/login, 5 failures per IP per 15 minutes. /admin/change-password
  also uses this bucket, under change_password_key(user_id), whose prefix keeps
  it apart from every IP.
- `connect`: /devices/connect, 20 failures per IP per 15 minutes. Separate from
  login, so a phone mistyping its connect code can't lock an office IP out of
  the dashboard (and the other way round).

Any string works as a key. State is per-process: it resets on restart and
isn't shared across instances — fine for slowing brute force.
"""
import threading
import time

from fastapi import Request

WINDOW = 15 * 60    # seconds in which failures are counted
COOLDOWN = 15 * 60  # seconds a key stays blocked
PRUNE_EVERY = 60    # seconds between sweeps of stale entries


def client_ip(request: Request) -> str:
    # Behind Render's proxy request.client is the proxy itself. Render appends the
    # address it saw to X-Forwarded-For, so the LAST entry is the real client.
    # Earlier entries come from the client and can be forged, so never use them.
    # Local dev has no header.
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        last = forwarded.split(",")[-1].strip()
        if last:
            return last
    return request.client.host if request.client else "unknown"


def change_password_key(user_id: str) -> str:
    """Throttle key (in the login bucket) for one admin's failed current-password attempts."""
    return f"change-password:{user_id}"


class Limiter:
    def __init__(self, max_failures: int, window: float = WINDOW, cooldown: float = COOLDOWN):
        self.max_failures = max_failures
        self.window = window
        self.cooldown = cooldown
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}  # key -> timestamps of recent failures
        self._blocked_until: dict[str, float] = {}   # key -> unblock time
        self._last_prune = 0.0

    def _prune(self, now: float) -> None:
        # Caller holds _lock. Drops expired blocks and keys with no recent failures.
        if now - self._last_prune < PRUNE_EVERY:
            return
        self._last_prune = now
        for key in [k for k, until in self._blocked_until.items() if until <= now]:
            del self._blocked_until[key]
        for key in list(self._failures):
            recent = [t for t in self._failures[key] if now - t < self.window]
            if recent:
                self._failures[key] = recent
            else:
                del self._failures[key]

    def retry_after(self, key: str) -> int:
        """Seconds until this key may try again; 0 if it isn't blocked."""
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            until = self._blocked_until.get(key, 0.0)
            return max(0, int(until - now + 0.999)) if until > now else 0

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            recent = [t for t in self._failures.get(key, []) if now - t < self.window]
            recent.append(now)
            if len(recent) >= self.max_failures:
                self._blocked_until[key] = now + self.cooldown
                self._failures.pop(key, None)
            else:
                self._failures[key] = recent

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._blocked_until.pop(key, None)

    def clear(self) -> None:
        """Forget every key (tests)."""
        with self._lock:
            self._failures.clear()
            self._blocked_until.clear()


login = Limiter(max_failures=5)
connect = Limiter(max_failures=20)

ALL = (login, connect)

"""In-memory throttle for failed logins, keyed by client IP.

After MAX_FAILURES failed attempts within WINDOW, the IP is blocked for COOLDOWN.
A successful login clears the IP's record. Any string works as a key: login
and connect use the IP; /admin/change-password uses change_password_key(user_id),
whose prefix keeps it apart from every IP. State is per-process: it resets on
restart and isn't shared across instances — fine for slowing brute force.
"""
import threading
import time

from fastapi import Request

MAX_FAILURES = 5
WINDOW = 15 * 60    # seconds in which failures are counted
COOLDOWN = 15 * 60  # seconds an IP stays blocked
PRUNE_EVERY = 60    # seconds between sweeps of stale entries

_lock = threading.Lock()
_failures: dict[str, list[float]] = {}  # ip -> timestamps of recent failures
_blocked_until: dict[str, float] = {}   # ip -> unblock time
_last_prune = 0.0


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
    """Throttle key for one admin's failed current-password attempts."""
    return f"change-password:{user_id}"


def _prune(now: float) -> None:
    # Caller holds _lock. Drops expired blocks and IPs with no recent failures.
    global _last_prune
    if now - _last_prune < PRUNE_EVERY:
        return
    _last_prune = now
    for ip in [ip for ip, until in _blocked_until.items() if until <= now]:
        del _blocked_until[ip]
    for ip in list(_failures):
        recent = [t for t in _failures[ip] if now - t < WINDOW]
        if recent:
            _failures[ip] = recent
        else:
            del _failures[ip]


def retry_after(ip: str) -> int:
    """Seconds until this IP may try again; 0 if it isn't blocked."""
    now = time.monotonic()
    with _lock:
        _prune(now)
        until = _blocked_until.get(ip, 0.0)
        return max(0, int(until - now + 0.999)) if until > now else 0


def record_failure(ip: str) -> None:
    now = time.monotonic()
    with _lock:
        _prune(now)
        recent = [t for t in _failures.get(ip, []) if now - t < WINDOW]
        recent.append(now)
        if len(recent) >= MAX_FAILURES:
            _blocked_until[ip] = now + COOLDOWN
            _failures.pop(ip, None)
        else:
            _failures[ip] = recent


def reset(ip: str) -> None:
    with _lock:
        _failures.pop(ip, None)
        _blocked_until.pop(ip, None)

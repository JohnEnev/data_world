"""
Tiny in-memory guards for DataWorld: per-IP sliding-window rate limits, a global
budget for paid upstream calls (Espresso / Tavily), and the ADMIN_TOKEN check.

State is per process (per Vercel warm instance), which is enough to stop casual
credit-burning; it is not a substitute for a platform firewall.
Pure stdlib.
"""

from __future__ import annotations

import hmac
import os
import threading
import time
from collections import defaultdict, deque

# (max calls, window seconds). Override with env, e.g. DW_RL_PAID_IP="8/600".
_DEFAULTS = {
    "heavy": (40, 60),         # any POST / ClickHouse-hitting route, per IP
    "paid_ip": (8, 600),       # live Espresso / Tavily calls, per IP
    "paid_global": (80, 3600), # live Espresso / Tavily calls, whole instance
}


class RateLimitError(RuntimeError):
    def __init__(self, message: str, retry_after: int = 30) -> None:
        super().__init__(message)
        self.retry_after = int(max(1, retry_after))


class _Ctx(threading.local):
    ip: str = "local"
    admin: bool = False


# Set by the HTTP handler for the duration of one request (one thread per request).
request_ctx = _Ctx()


def _limit_from_env(name: str) -> tuple[int, int]:
    raw = os.environ.get(f"DW_RL_{name.upper()}", "").strip()
    if raw and "/" in raw:
        try:
            n, w = raw.split("/", 1)
            return max(1, int(n)), max(1, int(w))
        except ValueError:
            pass
    return _DEFAULTS[name]


class RateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def hit(self, bucket: str, key: str, limit: int, window_s: int, now: float | None = None) -> int:
        """Record a hit. Returns 0 if allowed, else seconds until a slot frees up."""
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits[(bucket, key)]
            while q and now - q[0] >= window_s:
                q.popleft()
            if len(q) >= limit:
                return int(window_s - (now - q[0])) + 1
            q.append(now)
            if len(self._hits) > 5000:  # opportunistic GC of idle keys
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] >= 3600]:
                    self._hits.pop(k, None)
            return 0


LIMITER = RateLimiter()


def check_heavy(ip: str | None = None) -> None:
    """Raise RateLimitError when this client is hammering heavy routes."""
    if request_ctx.admin:
        return
    limit, window = _limit_from_env("heavy")
    wait = LIMITER.hit("heavy", ip or request_ctx.ip, limit, window)
    if wait:
        raise RateLimitError("Too many requests - slow down a little.", wait)


def check_paid(ip: str | None = None) -> None:
    """Gate every live paid upstream call (Espresso, Tavily). Admins bypass."""
    if request_ctx.admin:
        return
    limit, window = _limit_from_env("paid_ip")
    wait = LIMITER.hit("paid_ip", ip or request_ctx.ip, limit, window)
    if wait:
        raise RateLimitError("Live generation limit reached for your connection; cached results still work.", wait)
    g_limit, g_window = _limit_from_env("paid_global")
    wait = LIMITER.hit("paid_global", "*", g_limit, g_window)
    if wait:
        raise RateLimitError("Live generation budget for this deployment is used up; cached results still work.", wait)


def is_admin_token(provided: str | None) -> bool:
    expected = os.environ.get("ADMIN_TOKEN", "").strip()
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided.strip().encode("utf-8"), expected.encode("utf-8"))

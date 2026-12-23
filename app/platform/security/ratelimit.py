"""Thread-safe in-memory token bucket rate limiter for sensitive AI endpoints."""

from __future__ import annotations

import threading
import time
from typing import Callable

from fastapi import Request

from app.errors import AppError


class TokenBucket:
    def __init__(self, capacity: float, refill_per_second: float) -> None:
        self.capacity = float(capacity)
        self.refill_per_second = float(refill_per_second)
        self._tokens: dict[str, float] = {}
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        with self._lock:
            prev = self._tokens.get(key, self.capacity)
            last = self._last.get(key, ts)
            tokens = min(self.capacity, prev + max(0.0, ts - last) * self.refill_per_second)
            self._last[key] = ts
            if tokens < 1.0:
                self._tokens[key] = tokens
                return False
            self._tokens[key] = tokens - 1.0
            return True


def rate_limit_dependency(scope: str, *, capacity: float = 20.0, refill_per_second: float = 1.0) -> Callable:
    """Create a FastAPI dependency with per-app bucket storage (isolated between test apps)."""

    def _dep(request: Request) -> None:
        store = getattr(request.app.state, "rate_limit_buckets", None)
        if store is None:
            store = {}
            request.app.state.rate_limit_buckets = store
        limiter = store.get(scope)
        if limiter is None:
            limiter = TokenBucket(capacity, refill_per_second)
            store[scope] = limiter
        host = request.client.host if request.client else "local"
        if not limiter.allow(f"{host}"):
            raise AppError("rate_limited", "请求过于频繁，请稍后重试", 429)

    return _dep

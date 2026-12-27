"""Thread-safe in-memory rate limiting and conservative public demo budget controls."""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from dataclasses import dataclass

from fastapi import Request

from backend.app.contracts.errors import ErrorCode
from backend.app.core.errors import TrustMemoryError


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, value)


def client_ip_of(request: Request) -> str:
    """Resolve caller IP safely, preferring Caddy's overwritten X-Real-IP header."""
    real_ip = (request.headers.get("X-Real-IP") or "").strip()
    if real_ip:
        return real_ip[:64]
    if request.client and request.client.host:
        return request.client.host[:64]
    return "unknown"


class SlidingWindowLimiter:
    """Sliding log rate limiter safe across worker threads."""

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def allow(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            self._prune(bucket, now)
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            # Evict stale idle keys so memory stays bounded under IP churn.
            if len(self._buckets) > 2048:
                stale = [k for k, q in self._buckets.items() if not q or q[-1] <= now - self.window_seconds]
                for k in stale:
                    self._buckets.pop(k, None)
            return True, 0

    def remaining(self, key: str) -> int:
        now = time.monotonic()
        with self._lock:
            bucket = self._buckets.get(key)
            if not bucket:
                return self.max_requests
            self._prune(bucket, now)
            return max(0, self.max_requests - len(bucket))


@dataclass
class PublicDemoLimits:
    """Coordinated concurrency, per-IP, and global Groq budget guardrails."""

    max_concurrent: int
    ip_per_minute: int
    ip_per_hour: int
    global_per_minute: int
    global_per_day: int

    def __post_init__(self) -> None:
        self.semaphore = threading.BoundedSemaphore(self.max_concurrent)
        self.ip_minute_limiter = SlidingWindowLimiter(self.ip_per_minute, 60)
        self.ip_hour_limiter = SlidingWindowLimiter(self.ip_per_hour, 3600)
        self.global_minute_limiter = SlidingWindowLimiter(self.global_per_minute, 60)
        self.global_daily_limiter = SlidingWindowLimiter(self.global_per_day, 86400)
        self._active_lock = threading.Lock()
        self._active_count = 0

    @classmethod
    def from_env(cls) -> "PublicDemoLimits":
        return cls(
            max_concurrent=_env_int("PUBLIC_DEMO_MAX_CONCURRENT", 2),
            ip_per_minute=_env_int("PUBLIC_DEMO_IP_PER_MINUTE", 3),
            ip_per_hour=_env_int("PUBLIC_DEMO_IP_PER_HOUR", 10),
            global_per_minute=_env_int("PUBLIC_DEMO_GLOBAL_PER_MINUTE", 6),
            global_per_day=_env_int("PUBLIC_DEMO_GLOBAL_PER_DAY", 60),
        )

    def acquire_or_raise(self, client_ip: str) -> None:
        if not self.semaphore.acquire(blocking=False):
            raise TrustMemoryError(
                "Public demo capacity reached (2 concurrent runs). Please retry in a few seconds.",
                code=ErrorCode.PROVIDER_RATE_LIMITED,
                http_status=429,
                retryable=True,
                stage="RATE_LIMIT",
            )
        try:
            for limiter, key, label in (
                (self.ip_minute_limiter, f"ip_m:{client_ip}", "Per-visitor minute limit"),
                (self.ip_hour_limiter, f"ip_h:{client_ip}", "Per-visitor hourly limit"),
                (self.global_minute_limiter, "global_m", "Public demo minute limit"),
                (self.global_daily_limiter, "global_d", "Public demo daily Groq budget"),
            ):
                allowed, retry_after = limiter.allow(key)
                if not allowed:
                    raise TrustMemoryError(
                        f"{label} reached. Retry in {retry_after}s or authenticate with an API key in Connection settings.",
                        code=ErrorCode.PROVIDER_RATE_LIMITED,
                        http_status=429,
                        retryable=True,
                        stage="RATE_LIMIT",
                        details={"retry_after_seconds": retry_after},
                    )
            with self._active_lock:
                self._active_count += 1
        except Exception:
            self.semaphore.release()
            raise

    def release(self) -> None:
        with self._active_lock:
            self._active_count = max(0, self._active_count - 1)
        self.semaphore.release()

    def snapshot(self) -> dict[str, int]:
        with self._active_lock:
            active = self._active_count
        return {
            "max_concurrent": self.max_concurrent,
            "active_runs": active,
            "ip_per_minute_limit": self.ip_per_minute,
            "ip_per_hour_limit": self.ip_per_hour,
            "global_per_minute_limit": self.global_per_minute,
            "global_per_day_limit": self.global_per_day,
            "remaining_today": self.global_daily_limiter.remaining("global_d"),
        }


_INIT_LOCK = threading.Lock()


def get_public_demo_limits(request: Request) -> PublicDemoLimits:
    limits = getattr(request.app.state, "public_demo_limits", None)
    if isinstance(limits, PublicDemoLimits):
        return limits
    with _INIT_LOCK:
        limits = getattr(request.app.state, "public_demo_limits", None)
        if not isinstance(limits, PublicDemoLimits):
            limits = PublicDemoLimits.from_env()
            request.app.state.public_demo_limits = limits
    return limits


def enforce_live_mode_rate_limit(request: Request, principal_id: str) -> None:
    """Conservative sliding-window cap on authenticated live-model mode/task calls."""
    limiter = getattr(request.app.state, "live_mode_limiter", None)
    if not isinstance(limiter, SlidingWindowLimiter):
        with _INIT_LOCK:
            limiter = getattr(request.app.state, "live_mode_limiter", None)
            if not isinstance(limiter, SlidingWindowLimiter):
                limiter = SlidingWindowLimiter(
                    _env_int("LIVE_MODE_RATE_LIMIT_PER_MINUTE", 30),
                    60,
                )
                request.app.state.live_mode_limiter = limiter
    key = f"{principal_id}:{client_ip_of(request)}"
    allowed, retry_after = limiter.allow(key)
    if not allowed:
        raise TrustMemoryError(
            f"Live mode rate limit reached for this credential. Retry in {retry_after}s.",
            code=ErrorCode.PROVIDER_RATE_LIMITED,
            http_status=429,
            retryable=True,
            stage="RATE_LIMIT",
            details={"retry_after_seconds": retry_after},
        )

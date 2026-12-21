import asyncio
import hashlib
import time
from collections import deque
from dataclasses import dataclass, field


@dataclass
class _KeyBucket:
    timestamps: deque[float] = field(default_factory=deque)
    cooldown_until: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class KeyRateLimiterRegistry:
    """Async per-API-key sliding window + Retry-After cooldown limiter."""

    def __init__(self, max_requests_per_minute: int = 26, window_seconds: float = 60.0):
        self.max_requests_per_minute = max_requests_per_minute
        self.window_seconds = window_seconds
        self._buckets: dict[str, _KeyBucket] = {}

    @staticmethod
    def _key_id(api_key: str) -> str:
        return hashlib.sha256((api_key or "anonymous").encode("utf-8")).hexdigest()[:16]

    def _bucket(self, api_key: str) -> _KeyBucket:
        kid = self._key_id(api_key)
        if kid not in self._buckets:
            self._buckets[kid] = _KeyBucket()
        return self._buckets[kid]

    async def acquire(self, api_key: str) -> float:
        if self.max_requests_per_minute <= 0:
            return 0.0
        bucket = self._bucket(api_key)
        waited = 0.0
        async with bucket.lock:
            while True:
                now = time.monotonic()
                if bucket.cooldown_until > now:
                    delay = bucket.cooldown_until - now
                    waited += delay
                    await asyncio.sleep(delay)
                    continue

                cutoff = now - self.window_seconds
                while bucket.timestamps and bucket.timestamps[0] <= cutoff:
                    bucket.timestamps.popleft()

                if len(bucket.timestamps) < self.max_requests_per_minute:
                    bucket.timestamps.append(now)
                    return waited

                oldest = bucket.timestamps[0]
                delay = max(0.05, (oldest + self.window_seconds) - now + 0.02)
                waited += delay
                await asyncio.sleep(delay)

    def notify_rate_limited(self, api_key: str, retry_after_seconds: float) -> None:
        bucket = self._bucket(api_key)
        target = time.monotonic() + max(0.1, retry_after_seconds)
        if target > bucket.cooldown_until:
            bucket.cooldown_until = target

    def clear(self) -> None:
        self._buckets.clear()


rate_limiter_registry = KeyRateLimiterRegistry()

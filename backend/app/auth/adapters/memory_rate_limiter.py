"""RateLimiter kept in process memory. Per process: with several server instances the limits multiply
(see design.md Risks); a store-backed limiter can replace it behind the same port."""

import math
import threading
from collections import defaultdict, deque

from ..ports import Clock


class InMemoryRateLimiter:
    def __init__(self, clock: Clock):
        self._clock = clock
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._locks: dict[str, float] = {}
        self._mutex = threading.Lock()

    def _trim(self, key: str, window_seconds: int) -> deque[float]:
        events = self._events[key]
        cutoff = self._clock.now() - window_seconds
        while events and events[0] <= cutoff:
            events.popleft()
        return events

    def hit(self, key: str, window_seconds: int) -> int:
        with self._mutex:
            events = self._trim(key, window_seconds)
            events.append(self._clock.now())
            return len(events)

    def count(self, key: str, window_seconds: int) -> int:
        with self._mutex:
            return len(self._trim(key, window_seconds))

    def lock(self, key: str, seconds: int) -> None:
        with self._mutex:
            self._locks[key] = self._clock.now() + seconds

    def retry_after(self, key: str) -> int:
        with self._mutex:
            until = self._locks.get(key)
            if until is None:
                return 0
            remaining = until - self._clock.now()
            if remaining <= 0:
                del self._locks[key]
                return 0
            return math.ceil(remaining)

    def reset(self, key: str) -> None:
        with self._mutex:
            self._events.pop(key, None)
            self._locks.pop(key, None)

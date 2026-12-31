"""A limit on how often something may happen."""

from __future__ import annotations

import time
from collections import deque


class RateLimit:
    """Counted for everyone together: behind a proxy, addresses are easy to get wrong."""

    def __init__(self, *, times: int, seconds: float) -> None:
        self._times, self._seconds = times, seconds
        self._taken: deque[float] = deque()

    def take(self) -> bool:
        """False when the limit is reached. A refused try does not count."""
        now = time.monotonic()
        while self._taken and now - self._taken[0] > self._seconds:
            self._taken.popleft()
        if len(self._taken) >= self._times:
            return False
        self._taken.append(now)
        return True

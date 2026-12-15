"""The real clock. Tests use `FakeClock` from tests/fakes.py."""

import time


class SystemClock:
    def now(self) -> float:
        return time.time()

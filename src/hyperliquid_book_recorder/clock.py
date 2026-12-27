import time
from typing import NewType, Protocol

WallTimeNanoseconds = NewType("WallTimeNanoseconds", int)
MonotonicNanoseconds = NewType("MonotonicNanoseconds", int)

NANOSECONDS_PER_SECOND = 1_000_000_000
NANOSECONDS_PER_MILLISECOND = 1_000_000
NANOSECONDS_PER_MICROSECOND = 1_000


class Clock(Protocol):
    def wall_time_ns(self) -> WallTimeNanoseconds: ...

    def monotonic_ns(self) -> MonotonicNanoseconds: ...


class SystemClock:
    def wall_time_ns(self) -> WallTimeNanoseconds:
        return WallTimeNanoseconds(time.time_ns())

    def monotonic_ns(self) -> MonotonicNanoseconds:
        return MonotonicNanoseconds(time.monotonic_ns())

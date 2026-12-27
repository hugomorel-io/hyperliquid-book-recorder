from hyperliquid_book_recorder.clock import (
    NANOSECONDS_PER_SECOND,
    MonotonicNanoseconds,
    WallTimeNanoseconds,
)

FAKE_CLOCK_START_NS = 1_798_390_631_000_000_000
FAKE_CLOCK_TICK_NS = 1_000_000


class FakeClock:
    def __init__(self) -> None:
        self._elapsed_ns = 0

    def wall_time_ns(self) -> WallTimeNanoseconds:
        self._elapsed_ns += FAKE_CLOCK_TICK_NS
        return WallTimeNanoseconds(FAKE_CLOCK_START_NS + self._elapsed_ns)

    def monotonic_ns(self) -> MonotonicNanoseconds:
        return MonotonicNanoseconds(self._elapsed_ns)

    def advance_seconds(self, seconds: float) -> None:
        self._elapsed_ns += int(seconds * NANOSECONDS_PER_SECOND)


class RecordedSleeps:
    def __init__(self) -> None:
        self.delays_seconds: list[float] = []

    async def __call__(self, delay_seconds: float) -> None:
        self.delays_seconds.append(delay_seconds)

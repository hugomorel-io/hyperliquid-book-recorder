import asyncio
import socket
import ssl
from collections.abc import Iterator

import pytest
from fakes import FakeClock, RecordedSleeps
from hypothesis import given
from hypothesis import strategies as st
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosedError, ConnectionClosedOK, InvalidStatus
from websockets.http11 import Response

from hyperliquid_book_recorder.resilience import (
    ReconnectAttemptsExhaustedError,
    backoff_delay_seconds,
    reconnect_on_connection_loss,
)
from hyperliquid_book_recorder.settings import ReconnectSettings

RECONNECT_SETTINGS = ReconnectSettings(
    initial_delay_seconds=1.0,
    maximum_delay_seconds=30.0,
    delay_multiplier=2.0,
    jitter_fraction=0.25,
    stable_connection_seconds=60.0,
    maximum_consecutive_failures=5,
)
NO_JITTER = 0.0
FULL_JITTER = 1.0

CONNECTION_FAILURES: list[Exception] = [
    ConnectionClosedError(None, None),
    ConnectionClosedOK(None, None),
    InvalidStatus(Response(502, "Bad Gateway", Headers())),
    TimeoutError(),
    ConnectionResetError(),
    ConnectionRefusedError(),
    socket.gaierror("name resolution failed"),
    ssl.SSLError("handshake failed"),
    OSError("network is unreachable"),
]


class ScriptedConnections:
    def __init__(self, outcomes: list[BaseException | None], clock: FakeClock) -> None:
        self._outcomes: Iterator[BaseException | None] = iter(outcomes)
        self._clock = clock
        self.connection_count = 0
        self.seconds_each_connection_lasts = 0.0

    async def run_connection(self) -> None:
        self.connection_count += 1
        self._clock.advance_seconds(self.seconds_each_connection_lasts)
        outcome = next(self._outcomes)
        if outcome is not None:
            raise outcome


def run_with_reconnects(
    connections: ScriptedConnections, clock: FakeClock, sleeps: RecordedSleeps
) -> None:
    reconnect = reconnect_on_connection_loss(
        RECONNECT_SETTINGS, clock, sleeps, jitter_sample=lambda: NO_JITTER
    )
    asyncio.run(reconnect(connections.run_connection)())


def test_delay_doubles_after_every_consecutive_failure_until_the_maximum() -> None:
    delays_seconds = [
        backoff_delay_seconds(RECONNECT_SETTINGS, consecutive_failures, NO_JITTER)
        for consecutive_failures in range(1, 8)
    ]

    assert delays_seconds == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]


def test_full_jitter_sample_shortens_the_delay_by_the_jitter_fraction() -> None:
    assert backoff_delay_seconds(RECONNECT_SETTINGS, 3, FULL_JITTER) == 3.0


@given(
    consecutive_failures=st.integers(min_value=1, max_value=1000),
    jitter_sample=st.floats(min_value=0, max_value=1),
)
def test_delay_stays_between_the_jittered_minimum_and_the_maximum(
    consecutive_failures: int, jitter_sample: float
) -> None:
    delay_seconds = backoff_delay_seconds(RECONNECT_SETTINGS, consecutive_failures, jitter_sample)

    assert 0.75 <= delay_seconds <= 30.0


@pytest.mark.parametrize("connection_failure", CONNECTION_FAILURES, ids=repr)
def test_connection_failure_is_followed_by_a_new_connection(
    connection_failure: Exception,
) -> None:
    clock = FakeClock()
    sleeps = RecordedSleeps()
    connections = ScriptedConnections([connection_failure, None], clock)

    run_with_reconnects(connections, clock, sleeps)

    assert connections.connection_count == 2
    assert sleeps.delays_seconds == [1.0]


def test_connection_failure_raised_by_a_task_group_is_followed_by_a_new_connection() -> None:
    clock = FakeClock()
    sleeps = RecordedSleeps()
    grouped_failure = ExceptionGroup("unhandled errors in a TaskGroup", [ConnectionResetError()])
    connections = ScriptedConnections([grouped_failure, None], clock)

    run_with_reconnects(connections, clock, sleeps)

    assert connections.connection_count == 2


def test_reconnect_delays_grow_while_connections_keep_failing_quickly() -> None:
    clock = FakeClock()
    sleeps = RecordedSleeps()
    connections = ScriptedConnections([TimeoutError()] * 4 + [None], clock)

    run_with_reconnects(connections, clock, sleeps)

    assert sleeps.delays_seconds == [1.0, 2.0, 4.0, 8.0]


def test_stable_connection_resets_the_delay_and_the_failure_count() -> None:
    clock = FakeClock()
    sleeps = RecordedSleeps()
    connections = ScriptedConnections([TimeoutError()] * 8 + [None], clock)
    connections.seconds_each_connection_lasts = RECONNECT_SETTINGS.stable_connection_seconds

    run_with_reconnects(connections, clock, sleeps)

    assert sleeps.delays_seconds == [1.0] * 8


def test_gives_up_after_the_maximum_number_of_consecutive_failures() -> None:
    clock = FakeClock()
    sleeps = RecordedSleeps()
    connections = ScriptedConnections([ConnectionResetError()] * 6, clock)

    with pytest.raises(ReconnectAttemptsExhaustedError, match="5 consecutive"):
        run_with_reconnects(connections, clock, sleeps)

    assert connections.connection_count == 6
    assert sleeps.delays_seconds == [1.0, 2.0, 4.0, 8.0, 16.0]


def test_error_that_is_not_a_connection_failure_is_not_retried() -> None:
    clock = FakeClock()
    sleeps = RecordedSleeps()
    connections = ScriptedConnections([ValueError("unexpected data")], clock)

    with pytest.raises(ValueError, match="unexpected data"):
        run_with_reconnects(connections, clock, sleeps)

    assert connections.connection_count == 1
    assert sleeps.delays_seconds == []


def test_other_error_raised_together_with_a_connection_failure_is_not_retried() -> None:
    clock = FakeClock()
    sleeps = RecordedSleeps()
    mixed_failure = ExceptionGroup("mixed", [ConnectionResetError(), ValueError("unexpected")])
    connections = ScriptedConnections([mixed_failure], clock)

    with pytest.raises(ExceptionGroup) as raised:
        run_with_reconnects(connections, clock, sleeps)

    assert [type(error) for error in raised.value.exceptions] == [ValueError]
    assert connections.connection_count == 1


def test_cancellation_is_not_retried() -> None:
    clock = FakeClock()
    sleeps = RecordedSleeps()
    connections = ScriptedConnections([asyncio.CancelledError()], clock)

    with pytest.raises(asyncio.CancelledError):
        run_with_reconnects(connections, clock, sleeps)

    assert connections.connection_count == 1

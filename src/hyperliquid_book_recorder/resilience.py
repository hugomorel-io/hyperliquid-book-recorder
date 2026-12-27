import functools
import logging
from collections.abc import Awaitable, Callable

from websockets.exceptions import ConnectionClosed, InvalidHandshake

from hyperliquid_book_recorder.clock import NANOSECONDS_PER_SECOND, Clock
from hyperliquid_book_recorder.settings import ReconnectSettings

logger = logging.getLogger(__name__)

# OSError covers refused, reset and unreachable connections, DNS and TLS failures, and
# TimeoutError, which is what a silent connection and a slow handshake both raise.
CONNECTION_EXCEPTIONS = (ConnectionClosed, InvalidHandshake, OSError)

type ConnectionErrors = ExceptionGroup[ConnectionClosed | InvalidHandshake | OSError]
type Sleep = Callable[[float], Awaitable[None]]
type JitterSample = Callable[[], float]


class ReconnectAttemptsExhaustedError(RuntimeError):
    pass


def backoff_delay_seconds(
    settings: ReconnectSettings, consecutive_failures: int, jitter_sample: float
) -> float:
    exponential_delay_seconds = settings.initial_delay_seconds * settings.delay_multiplier ** (
        consecutive_failures - 1
    )
    capped_delay_seconds = min(exponential_delay_seconds, settings.maximum_delay_seconds)
    return capped_delay_seconds * (1 - settings.jitter_fraction * jitter_sample)


def reconnect_on_connection_loss[**Parameters](
    settings: ReconnectSettings, clock: Clock, sleep: Sleep, jitter_sample: JitterSample
) -> Callable[[Callable[Parameters, Awaitable[None]]], Callable[Parameters, Awaitable[None]]]:
    stable_connection_ns = settings.stable_connection_seconds * NANOSECONDS_PER_SECOND

    def decorate(
        run_connection: Callable[Parameters, Awaitable[None]],
    ) -> Callable[Parameters, Awaitable[None]]:
        @functools.wraps(run_connection)
        async def run_with_reconnects(*args: Parameters.args, **kwargs: Parameters.kwargs) -> None:
            consecutive_failures = 0
            while True:
                started_at_ns = clock.monotonic_ns()
                connection_errors = await _connection_errors_from(
                    functools.partial(run_connection, *args, **kwargs)
                )
                if connection_errors is None:
                    return
                connection_was_stable = clock.monotonic_ns() - started_at_ns >= stable_connection_ns
                consecutive_failures = 1 if connection_was_stable else consecutive_failures + 1
                if consecutive_failures > settings.maximum_consecutive_failures:
                    raise ReconnectAttemptsExhaustedError(
                        f"gave up after {settings.maximum_consecutive_failures} consecutive "
                        f"connection failures, the last being {connection_errors.exceptions!r}"
                    ) from connection_errors
                delay_seconds = backoff_delay_seconds(
                    settings, consecutive_failures, jitter_sample()
                )
                logger.warning(
                    "connection lost (%r), consecutive failure %d, reconnecting in %.2f s",
                    connection_errors.exceptions,
                    consecutive_failures,
                    delay_seconds,
                )
                await sleep(delay_seconds)

        return run_with_reconnects

    return decorate


async def _connection_errors_from(
    run_connection: Callable[[], Awaitable[None]],
) -> ConnectionErrors | None:
    connection_errors = None
    try:
        await run_connection()
    except* CONNECTION_EXCEPTIONS as caught_connection_errors:
        connection_errors = caught_connection_errors
    return connection_errors

import asyncio
import functools
import itertools
import logging
import random
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from types import TracebackType
from typing import Protocol

from hyperliquid_book_recorder.clock import Clock, SystemClock
from hyperliquid_book_recorder.connection import open_subscribed_connection, subscriptions_for
from hyperliquid_book_recorder.records import (
    ConnectionClosed,
    ConnectionId,
    ConnectionOpened,
    MessageReceived,
    Record,
)
from hyperliquid_book_recorder.resilience import reconnect_on_connection_loss
from hyperliquid_book_recorder.settings import RecorderSettings, Settings
from hyperliquid_book_recorder.storage import RecordingWriter

logger = logging.getLogger(__name__)

FIRST_CONNECTION_ID = 1


class Connection(Protocol):
    async def send_heartbeats(self) -> None: ...

    async def receive(self) -> str: ...


type OpenConnection = Callable[[], AbstractAsyncContextManager[Connection]]
type RunConnection = Callable[[], Awaitable[None]]
type Reconnect = Callable[[RunConnection], RunConnection]


class PendingRecordsOverflowError(RuntimeError):
    pass


class PendingRecords:
    def __init__(self, maximum_pending_records: int) -> None:
        self._maximum_pending_records = maximum_pending_records
        self._records: deque[Record] = deque()

    def add(self, record: Record) -> None:
        if len(self._records) >= self._maximum_pending_records:
            raise PendingRecordsOverflowError(
                f"{self._maximum_pending_records} records are waiting to be written: "
                "the writer is not keeping up, so recording stops instead of dropping messages"
            )
        self._records.append(record)

    def take_all(self) -> tuple[Record, ...]:
        records = tuple(self._records)
        self._records.clear()
        return records


class _FlushOnExit:
    def __init__(self, pending_records: PendingRecords, writer: RecordingWriter) -> None:
        self._pending_records = pending_records
        self._writer = writer

    def __enter__(self) -> None:
        pass

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._writer.write(self._pending_records.take_all())


class _RecordedConnectionBoundaries:
    def __init__(
        self, pending_records: PendingRecords, clock: Clock, connection_id: ConnectionId
    ) -> None:
        self._pending_records = pending_records
        self._clock = clock
        self._connection_id = connection_id

    def __enter__(self) -> None:
        self._pending_records.add(ConnectionOpened(self._connection_id, self._clock.wall_time_ns()))

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        closing_error = None if exception is None else repr(exception)
        self._pending_records.add(
            ConnectionClosed(self._connection_id, self._clock.wall_time_ns(), closing_error)
        )


class Recorder:
    def __init__(
        self,
        *,
        settings: RecorderSettings,
        open_connection: OpenConnection,
        reconnect: Reconnect,
        writer: RecordingWriter,
        clock: Clock,
    ) -> None:
        self._settings = settings
        self._open_connection = open_connection
        self._record_with_reconnects = reconnect(self._record_one_connection)
        self._writer = writer
        self._clock = clock
        self._pending_records = PendingRecords(settings.maximum_pending_records)
        self._connection_ids = itertools.count(FIRST_CONNECTION_ID)

    async def run(self) -> None:
        with self._writer, _FlushOnExit(self._pending_records, self._writer):
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(self._flush_periodically())
                tasks.create_task(self._record_connections())

    async def _flush_periodically(self) -> None:
        while True:
            await asyncio.sleep(self._settings.flush_interval_seconds)
            self._writer.write(self._pending_records.take_all())

    async def _record_connections(self) -> None:
        await self._record_with_reconnects()

    async def _record_one_connection(self) -> None:
        async with self._open_connection() as connection:
            connection_id = ConnectionId(next(self._connection_ids))
            logger.info("connection %d opened", connection_id)
            with _RecordedConnectionBoundaries(self._pending_records, self._clock, connection_id):
                async with asyncio.TaskGroup() as tasks:
                    tasks.create_task(connection.send_heartbeats())
                    tasks.create_task(self._record_messages(connection, connection_id))

    async def _record_messages(self, connection: Connection, connection_id: ConnectionId) -> None:
        while True:
            raw_message = await connection.receive()
            self._pending_records.add(
                MessageReceived(connection_id, self._clock.wall_time_ns(), raw_message)
            )


def build_recorder(settings: Settings) -> Recorder:
    clock = SystemClock()
    return Recorder(
        settings=settings.recorder,
        open_connection=functools.partial(
            open_subscribed_connection,
            settings.connection,
            subscriptions_for(settings.subscriptions),
        ),
        reconnect=reconnect_on_connection_loss(
            settings.reconnect, clock, asyncio.sleep, random.random
        ),
        writer=RecordingWriter(settings.storage),
        clock=clock,
    )


async def record_until_stopped(recorder: Recorder, stop_requested: asyncio.Event) -> None:
    recording = asyncio.create_task(recorder.run())
    stop_request = asyncio.create_task(stop_requested.wait())
    await asyncio.wait({recording, stop_request}, return_when=asyncio.FIRST_COMPLETED)
    stop_request.cancel()
    logger.info("stopping: writing pending records and closing the recording")
    # Cancelling lets every context manager inside the recording flush and close before the
    # task ends, so a requested stop finishes without an exception to catch.
    recording.cancel()
    await asyncio.wait({recording})
    if not recording.cancelled():
        recording.result()

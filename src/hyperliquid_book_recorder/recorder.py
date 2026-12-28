import asyncio
import functools
import itertools
import logging
import random
from collections import deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from types import TracebackType
from typing import Protocol

import msgspec

from hyperliquid_book_recorder.clock import Clock, SystemClock
from hyperliquid_book_recorder.connection import (
    l2_subscription_for,
    open_subscribed_connection,
    subscriptions_for,
)
from hyperliquid_book_recorder.instruments import ResolvedInstrument
from hyperliquid_book_recorder.messages import Coin, Subscription
from hyperliquid_book_recorder.order_book import OrderBook
from hyperliquid_book_recorder.pipeline import (
    ExchangeErrorReceived,
    InconsistentDiff,
    InvariantsViolated,
    PipelineEvent,
    ReferenceMismatch,
    TimedPipeline,
    build_timed_pipeline,
)
from hyperliquid_book_recorder.records import (
    ConnectionClosed,
    ConnectionId,
    ConnectionOpened,
    FeedRecord,
    MessageReceived,
    instrument_records,
)
from hyperliquid_book_recorder.resilience import reconnect_on_connection_loss
from hyperliquid_book_recorder.settings import RecorderSettings, Settings
from hyperliquid_book_recorder.statistics import FeedCounts, format_status
from hyperliquid_book_recorder.storage import RecordingWriter

logger = logging.getLogger(__name__)

FIRST_CONNECTION_ID = 1


class Connection(Protocol):
    async def send_heartbeats(self) -> None: ...

    async def receive(self) -> str: ...

    async def resubscribe(self, subscription: Subscription) -> None: ...


class Recording(Protocol):
    async def run(self) -> None: ...

    def report(self) -> str: ...


type OpenConnection = Callable[[], AbstractAsyncContextManager[Connection]]
type RunConnection = Callable[[], Awaitable[None]]
type Reconnect = Callable[[RunConnection], RunConnection]
type RecordAndProcess = Callable[[FeedRecord], tuple[PipelineEvent, ...]]


class PendingRecordsOverflowError(RuntimeError):
    pass


class PendingRecords:
    def __init__(self, maximum_pending_records: int) -> None:
        self._maximum_pending_records = maximum_pending_records
        self._records: deque[FeedRecord] = deque()

    def add(self, record: FeedRecord) -> None:
        if len(self._records) >= self._maximum_pending_records:
            raise PendingRecordsOverflowError(
                f"{self._maximum_pending_records} records are waiting to be written: "
                "the writer is not keeping up, so recording stops instead of dropping messages"
            )
        self._records.append(record)

    def take_all(self) -> tuple[FeedRecord, ...]:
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
        self, record_and_process: RecordAndProcess, clock: Clock, connection_id: ConnectionId
    ) -> None:
        self._record_and_process = record_and_process
        self._clock = clock
        self._connection_id = connection_id

    def __enter__(self) -> None:
        self._record_and_process(ConnectionOpened(self._connection_id, self._clock.wall_time_ns()))

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        closing_error = None if exception is None else repr(exception)
        self._record_and_process(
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
        pipeline: TimedPipeline,
    ) -> None:
        self._settings = settings
        self._open_connection = open_connection
        self._record_with_reconnects = reconnect(self._record_one_connection)
        self._writer = writer
        self._clock = clock
        self._pipeline = pipeline
        self._pending_records = PendingRecords(settings.maximum_pending_records)
        self._connection_ids = itertools.count(FIRST_CONNECTION_ID)

    async def run(self) -> None:
        with self._writer, _FlushOnExit(self._pending_records, self._writer):
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(self._flush_periodically())
                tasks.create_task(self._log_status_periodically())
                tasks.create_task(self._record_connections())

    def report(self) -> str:
        return self._pipeline.report()

    @property
    def books(self) -> Mapping[Coin, OrderBook]:
        return self._pipeline.books

    def counts(self) -> FeedCounts:
        return self._pipeline.counts()

    async def _flush_periodically(self) -> None:
        while True:
            await asyncio.sleep(self._settings.flush_interval_seconds)
            self._writer.write(self._pending_records.take_all())

    async def _log_status_periodically(self) -> None:
        while True:
            await asyncio.sleep(self._settings.status_interval_seconds)
            logger.info("%s", format_status(self._pipeline.counts()))

    async def _record_connections(self) -> None:
        await self._record_with_reconnects()

    async def _record_one_connection(self) -> None:
        async with self._open_connection() as connection:
            connection_id = ConnectionId(next(self._connection_ids))
            logger.info("connection %d opened", connection_id)
            with _RecordedConnectionBoundaries(
                self._record_and_process, self._clock, connection_id
            ):
                async with asyncio.TaskGroup() as tasks:
                    tasks.create_task(connection.send_heartbeats())
                    tasks.create_task(self._record_messages(connection, connection_id))

    async def _record_messages(self, connection: Connection, connection_id: ConnectionId) -> None:
        while True:
            raw_message = await connection.receive()
            record = MessageReceived(connection_id, self._clock.wall_time_ns(), raw_message)
            for event in self._record_and_process(record):
                await self._react_to(event, connection)

    def _record_and_process(self, record: FeedRecord) -> tuple[PipelineEvent, ...]:
        self._pending_records.add(record)
        return self._pipeline.process(record)

    async def _react_to(self, event: PipelineEvent, connection: Connection) -> None:
        match event:
            case ExchangeErrorReceived(description):
                logger.warning("the exchange reported an error: %s", description)
            case ReferenceMismatch() | InvariantsViolated() | InconsistentDiff():
                logger.error(
                    "book of %s invalidated, requesting a new snapshot: %s",
                    event.coin,
                    msgspec.json.encode(event).decode(),
                )
                await connection.resubscribe(l2_subscription_for(event.coin))


def build_recorder(settings: Settings, instruments: Sequence[ResolvedInstrument]) -> Recorder:
    clock = SystemClock()
    file_header = instrument_records(instruments, clock.wall_time_ns())
    return Recorder(
        settings=settings.recorder,
        open_connection=functools.partial(
            open_subscribed_connection,
            settings.connection,
            subscriptions_for(resolved.exchange_coin for resolved in instruments),
        ),
        reconnect=reconnect_on_connection_loss(
            settings.reconnect, clock, asyncio.sleep, random.random
        ),
        writer=RecordingWriter(settings.storage, file_header),
        clock=clock,
        pipeline=build_timed_pipeline(settings.verification, clock),
    )


async def record_until_stopped(recording: Recording, stop_requested: asyncio.Event) -> None:
    recording_task = asyncio.create_task(recording.run())
    stop_request = asyncio.create_task(stop_requested.wait())
    await asyncio.wait({recording_task, stop_request}, return_when=asyncio.FIRST_COMPLETED)
    stop_request.cancel()
    logger.info("stopping: writing pending records and closing the recording")
    # Cancelling lets every context manager inside the recording flush and close before the
    # task ends, so a requested stop finishes without an exception to catch.
    recording_task.cancel()
    await asyncio.wait({recording_task})
    logger.info("statistics of this run\n%s", recording.report())
    if not recording_task.cancelled():
        recording_task.result()

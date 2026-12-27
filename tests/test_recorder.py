import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from captured_messages import load_raw_messages
from fakes import FAKE_CLOCK_START_NS, FAKE_CLOCK_TICK_NS, FakeClock, RecordedSleeps

from hyperliquid_book_recorder.clock import WallTimeNanoseconds
from hyperliquid_book_recorder.recorder import (
    Connection,
    PendingRecordsOverflowError,
    Recorder,
    record_until_stopped,
)
from hyperliquid_book_recorder.records import (
    ConnectionClosed,
    ConnectionId,
    ConnectionOpened,
    MessageReceived,
    Record,
)
from hyperliquid_book_recorder.resilience import (
    ReconnectAttemptsExhaustedError,
    reconnect_on_connection_loss,
)
from hyperliquid_book_recorder.settings import (
    ReconnectSettings,
    RecorderSettings,
    StorageSettings,
)
from hyperliquid_book_recorder.storage import (
    RecordingFileContents,
    RecordingWriter,
    read_recording_file,
    recording_file_paths,
)

type ConnectionEvent = str | BaseException

LONG_FLUSH_INTERVAL_SECONDS = 3600.0
SHORT_FLUSH_INTERVAL_SECONDS = 0.01
MAXIMUM_FLUSH_INTERVALS_TO_WAIT = 500
MAXIMUM_CONSECUTIVE_FAILURES = 3
BTC_MESSAGES = load_raw_messages("btc_first_messages.jsonl")
THIN_BOOK_MESSAGES = load_raw_messages("thin_book.jsonl")


class ScriptedConnection:
    def __init__(self, events: Iterator[ConnectionEvent], script_finished: asyncio.Event) -> None:
        self._events = events
        self._script_finished = script_finished

    async def send_heartbeats(self) -> None:
        await asyncio.Event().wait()

    async def receive(self) -> str:
        event = next(self._events, None)
        if event is None:
            self._script_finished.set()
            await asyncio.Event().wait()
        if isinstance(event, BaseException):
            raise event
        assert event is not None
        return event


class ScriptedExchange:
    def __init__(self, connection_scripts: list[list[ConnectionEvent] | BaseException]) -> None:
        self._connection_scripts = iter(connection_scripts)
        self.script_finished = asyncio.Event()

    @asynccontextmanager
    async def open_connection(self) -> AsyncIterator[Connection]:
        script = next(self._connection_scripts)
        if isinstance(script, BaseException):
            raise script
        yield ScriptedConnection(iter(script), self.script_finished)


def recorder_for(
    exchange: ScriptedExchange,
    directory: Path,
    *,
    flush_interval_seconds: float = LONG_FLUSH_INTERVAL_SECONDS,
    maximum_pending_records: int = 1000,
) -> Recorder:
    clock = FakeClock()
    reconnect_settings = ReconnectSettings(
        initial_delay_seconds=1.0,
        maximum_delay_seconds=30.0,
        delay_multiplier=2.0,
        jitter_fraction=0.25,
        stable_connection_seconds=60.0,
        maximum_consecutive_failures=MAXIMUM_CONSECUTIVE_FAILURES,
    )
    return Recorder(
        settings=RecorderSettings(flush_interval_seconds, maximum_pending_records),
        open_connection=exchange.open_connection,
        reconnect=reconnect_on_connection_loss(
            reconnect_settings, clock, RecordedSleeps(), jitter_sample=lambda: 0.0
        ),
        writer=RecordingWriter(
            StorageSettings(str(directory), rotation_period_seconds=3600.0, compression_level=3)
        ),
        clock=clock,
    )


async def record_until_script_finished(recorder: Recorder, exchange: ScriptedExchange) -> None:
    stop_requested = asyncio.Event()
    recording = asyncio.create_task(record_until_stopped(recorder, stop_requested))
    script_finished = asyncio.create_task(exchange.script_finished.wait())
    await asyncio.wait({recording, script_finished}, return_when=asyncio.FIRST_COMPLETED)
    script_finished.cancel()
    stop_requested.set()
    await recording


def only_recording(directory: Path) -> RecordingFileContents:
    (path,) = recording_file_paths(directory)
    return read_recording_file(path)


def fake_time(tick: int) -> WallTimeNanoseconds:
    return WallTimeNanoseconds(FAKE_CLOCK_START_NS + tick * FAKE_CLOCK_TICK_NS)


def test_every_message_is_recorded_unmodified_with_receive_time_and_connection_id(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        exchange = ScriptedExchange([list(BTC_MESSAGES)])
        await record_until_script_finished(recorder_for(exchange, tmp_path), exchange)

    asyncio.run(scenario())

    recorded_messages = [
        record for record in only_recording(tmp_path).records if isinstance(record, MessageReceived)
    ]
    assert recorded_messages == [
        MessageReceived(ConnectionId(1), fake_time(position + 2), raw_message)
        for position, raw_message in enumerate(BTC_MESSAGES)
    ]


def test_connection_is_bracketed_by_opened_and_closed_records(tmp_path: Path) -> None:
    async def scenario() -> None:
        exchange = ScriptedExchange([list(THIN_BOOK_MESSAGES)])
        await record_until_script_finished(recorder_for(exchange, tmp_path), exchange)

    asyncio.run(scenario())

    first_record, *_, last_record = only_recording(tmp_path).records
    assert first_record == ConnectionOpened(ConnectionId(1), fake_time(1))
    assert last_record == ConnectionClosed(
        ConnectionId(1), fake_time(len(THIN_BOOK_MESSAGES) + 2), "CancelledError()"
    )


def test_lost_connection_is_closed_in_the_recording_and_a_new_one_opened(tmp_path: Path) -> None:
    async def scenario() -> None:
        exchange = ScriptedExchange(
            [
                [BTC_MESSAGES[0], BTC_MESSAGES[1], ConnectionResetError("peer reset")],
                [THIN_BOOK_MESSAGES[0]],
            ]
        )
        await record_until_script_finished(recorder_for(exchange, tmp_path), exchange)

    asyncio.run(scenario())

    records = only_recording(tmp_path).records
    assert [(type(record), record.connection_id) for record in records] == [
        (ConnectionOpened, 1),
        (MessageReceived, 1),
        (MessageReceived, 1),
        (ConnectionClosed, 1),
        (ConnectionOpened, 2),
        (MessageReceived, 2),
        (ConnectionClosed, 2),
    ]
    first_connection_closed = records[3]
    assert isinstance(first_connection_closed, ConnectionClosed)
    assert first_connection_closed.closing_error is not None
    assert "ConnectionResetError('peer reset')" in first_connection_closed.closing_error


def test_failed_connection_attempt_is_retried_without_recording_a_connection(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        exchange = ScriptedExchange([OSError("network is unreachable"), [BTC_MESSAGES[0]]])
        await record_until_script_finished(recorder_for(exchange, tmp_path), exchange)

    asyncio.run(scenario())

    records = only_recording(tmp_path).records
    assert [(type(record), record.connection_id) for record in records] == [
        (ConnectionOpened, 1),
        (MessageReceived, 1),
        (ConnectionClosed, 1),
    ]


def test_requested_stop_writes_pending_records_and_ends_the_file_cleanly(tmp_path: Path) -> None:
    async def scenario() -> None:
        exchange = ScriptedExchange([list(BTC_MESSAGES)])
        recorder = recorder_for(
            exchange, tmp_path, flush_interval_seconds=LONG_FLUSH_INTERVAL_SECONDS
        )
        await record_until_script_finished(recorder, exchange)

    asyncio.run(scenario())

    recording = only_recording(tmp_path)
    assert len(recording.records) == len(BTC_MESSAGES) + 2
    assert recording.ended_cleanly


def test_records_reach_the_disk_at_every_flush_interval_while_recording(tmp_path: Path) -> None:
    async def records_on_disk() -> tuple[Record, ...]:
        for _ in range(MAXIMUM_FLUSH_INTERVALS_TO_WAIT):
            if recording_file_paths(tmp_path):
                break
            await asyncio.sleep(SHORT_FLUSH_INTERVAL_SECONDS)
        return only_recording(tmp_path).records

    async def scenario() -> tuple[Record, ...]:
        exchange = ScriptedExchange([list(THIN_BOOK_MESSAGES)])
        recorder = recorder_for(
            exchange, tmp_path, flush_interval_seconds=SHORT_FLUSH_INTERVAL_SECONDS
        )
        stop_requested = asyncio.Event()
        recording = asyncio.create_task(record_until_stopped(recorder, stop_requested))
        records_before_stop = await records_on_disk()
        stop_requested.set()
        await recording
        return records_before_stop

    records_before_stop = asyncio.run(scenario())

    assert len(records_before_stop) == len(THIN_BOOK_MESSAGES) + 1


def test_unexpected_error_stops_the_recorder_and_keeps_what_was_received(tmp_path: Path) -> None:
    async def scenario() -> None:
        exchange = ScriptedExchange([[BTC_MESSAGES[0], ValueError("unexpected frame")]])
        await record_until_script_finished(recorder_for(exchange, tmp_path), exchange)

    with pytest.raises(ExceptionGroup) as raised:
        asyncio.run(scenario())

    assert raised.group_contains(ValueError, match="unexpected frame")
    recording = only_recording(tmp_path)
    assert [type(record) for record in recording.records] == [
        ConnectionOpened,
        MessageReceived,
        ConnectionClosed,
    ]
    assert recording.ended_cleanly


def test_recording_stops_with_an_error_when_too_many_records_are_pending(tmp_path: Path) -> None:
    async def scenario() -> None:
        exchange = ScriptedExchange([list(BTC_MESSAGES)])
        recorder = recorder_for(exchange, tmp_path, maximum_pending_records=5)
        await record_until_script_finished(recorder, exchange)

    with pytest.raises(ExceptionGroup) as raised:
        asyncio.run(scenario())

    assert raised.group_contains(PendingRecordsOverflowError, match="5 records are waiting")
    assert only_recording(tmp_path).records[:5] == (
        ConnectionOpened(ConnectionId(1), fake_time(1)),
        *(
            MessageReceived(ConnectionId(1), fake_time(position + 2), raw_message)
            for position, raw_message in enumerate(BTC_MESSAGES[:4])
        ),
    )


def test_recorder_gives_up_when_connections_keep_failing(tmp_path: Path) -> None:
    async def scenario() -> None:
        connection_attempts = MAXIMUM_CONSECUTIVE_FAILURES + 1
        exchange = ScriptedExchange([ConnectionRefusedError()] * connection_attempts)
        await record_until_script_finished(recorder_for(exchange, tmp_path), exchange)

    with pytest.raises(ExceptionGroup) as raised:
        asyncio.run(scenario())

    assert raised.group_contains(ReconnectAttemptsExhaustedError)

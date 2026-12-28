import asyncio
from pathlib import Path

from captured_messages import load_raw_messages
from websockets.asyncio.server import ServerConnection, serve

from hyperliquid_book_recorder.instruments import ResolvedInstrument, parse_instrument
from hyperliquid_book_recorder.messages import Coin
from hyperliquid_book_recorder.recorder import build_recorder, record_until_stopped
from hyperliquid_book_recorder.records import (
    ConnectionClosed,
    ConnectionOpened,
    InstrumentResolved,
    MessageReceived,
    Record,
)
from hyperliquid_book_recorder.settings import (
    ConnectionSettings,
    DisplaySettings,
    LoggingSettings,
    LogLevel,
    MetadataSettings,
    ReconnectSettings,
    RecorderSettings,
    Settings,
    StorageSettings,
    SubscriptionSettings,
    VerificationSettings,
)
from hyperliquid_book_recorder.storage import read_recording_file, recording_file_paths

FLUSH_INTERVAL_SECONDS = 0.01
MAXIMUM_FLUSH_INTERVALS_TO_WAIT = 500
BTC_MESSAGES = load_raw_messages("btc_first_messages.jsonl")
BTC_PERPETUAL = ResolvedInstrument(
    parse_instrument("PERP:BTC/USDC"), parse_instrument("PERP:BTC/USDC"), Coin("BTC")
)
THIN_BOOK_MESSAGES = load_raw_messages("thin_book.jsonl")


class LocalExchange:
    def __init__(self) -> None:
        self.requests_by_connection: list[list[str]] = []

    async def serve_connection(self, server_connection: ServerConnection) -> None:
        requests = [str(await server_connection.recv()) for _ in range(3)]
        self.requests_by_connection.append(requests)
        if len(self.requests_by_connection) == 1:
            for raw_message in BTC_MESSAGES:
                await server_connection.send(raw_message)
            await server_connection.drain()
            server_connection.transport.abort()
            return
        for raw_message in THIN_BOOK_MESSAGES:
            await server_connection.send(raw_message)
        await server_connection.wait_closed()


def settings_for(port: int, directory: Path) -> Settings:
    return Settings(
        connection=ConnectionSettings(
            websocket_url=f"ws://127.0.0.1:{port}",
            open_timeout_seconds=5.0,
            close_timeout_seconds=1.0,
            heartbeat_interval_seconds=0.05,
            receive_timeout_seconds=5.0,
        ),
        subscriptions=SubscriptionSettings(instruments=("PERP:BTC/USDC",)),
        instrument_map=(),
        metadata=MetadataSettings("https://127.0.0.1/info", request_timeout_seconds=5.0),
        reconnect=ReconnectSettings(
            initial_delay_seconds=0.01,
            maximum_delay_seconds=0.02,
            delay_multiplier=2.0,
            jitter_fraction=0.25,
            stable_connection_seconds=60.0,
            maximum_consecutive_failures=3,
        ),
        verification=VerificationSettings(book_history_size=64, maximum_levels_per_side=20),
        storage=StorageSettings(
            str(directory), rotation_period_seconds=3600.0, compression_level=3
        ),
        recorder=RecorderSettings(
            FLUSH_INTERVAL_SECONDS, maximum_pending_records=1000, status_interval_seconds=0.05
        ),
        display=DisplaySettings(refresh_interval_seconds=0.5, levels_per_side=5, column_width=14),
        logging=LoggingSettings(LogLevel.INFO),
    )


def records_on_disk(directory: Path) -> tuple[Record, ...]:
    return tuple(
        record
        for path in recording_file_paths(directory)
        for record in read_recording_file(path).records
    )


async def record_both_connections(exchange: LocalExchange, directory: Path) -> None:
    expected_message_count = len(BTC_MESSAGES) + len(THIN_BOOK_MESSAGES)
    async with serve(exchange.serve_connection, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        stop_requested = asyncio.Event()
        recording = asyncio.create_task(
            record_until_stopped(
                build_recorder(settings_for(port, directory), [BTC_PERPETUAL]), stop_requested
            )
        )
        for _ in range(MAXIMUM_FLUSH_INTERVALS_TO_WAIT):
            received = [r for r in records_on_disk(directory) if isinstance(r, MessageReceived)]
            if len(received) == expected_message_count:
                break
            await asyncio.sleep(FLUSH_INTERVAL_SECONDS)
        stop_requested.set()
        await recording


def test_recorder_survives_a_dropped_connection_and_records_both_connections(
    tmp_path: Path,
) -> None:
    exchange = LocalExchange()

    asyncio.run(record_both_connections(exchange, tmp_path))

    records = records_on_disk(tmp_path)
    assert [record.raw_message for record in records if isinstance(record, MessageReceived)] == [
        *BTC_MESSAGES,
        *THIN_BOOK_MESSAGES,
    ]
    assert [
        (type(record), record.connection_id)
        for record in records
        if isinstance(record, ConnectionOpened | ConnectionClosed)
    ] == [
        (ConnectionOpened, 1),
        (ConnectionClosed, 1),
        (ConnectionOpened, 2),
        (ConnectionClosed, 2),
    ]
    assert (
        exchange.requests_by_connection
        == [
            [
                '{"method":"subscribe","subscription":{"type":"l2","c":"BTC"}}',
                '{"method":"subscribe","subscription":{"type":"l2Book","coin":"BTC"}}',
                '{"method":"subscribe","subscription":{"type":"trades","coin":"BTC"}}',
            ]
        ]
        * 2
    )


def test_receive_times_never_go_backwards(tmp_path: Path) -> None:
    asyncio.run(record_both_connections(LocalExchange(), tmp_path))

    receive_times_ns = [
        record.received_at_ns
        for record in records_on_disk(tmp_path)
        if isinstance(record, MessageReceived)
    ]
    assert receive_times_ns == sorted(receive_times_ns)


def test_recording_starts_with_the_instruments_it_holds(tmp_path: Path) -> None:
    asyncio.run(record_both_connections(LocalExchange(), tmp_path))

    first_record = records_on_disk(tmp_path)[0]

    assert isinstance(first_record, InstrumentResolved)
    assert (
        first_record.instrument,
        first_record.exchange_instrument,
        first_record.exchange_coin,
    ) == ("PERP:BTC/USDC", "PERP:BTC/USDC", "BTC")

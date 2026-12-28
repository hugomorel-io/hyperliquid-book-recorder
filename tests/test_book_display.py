import asyncio
import io
from collections.abc import Mapping

import pytest
from book_builders import COIN, order_book
from captured_messages import load_raw_messages, message_records
from captured_metadata import CAPTURED_METADATA
from fakes import FakeClock

from hyperliquid_book_recorder.book_display import (
    RecordingWithBookDisplay,
    TerminalControl,
    format_books,
    terminal_frame,
)
from hyperliquid_book_recorder.exchange_metadata import MetadataInstrumentService
from hyperliquid_book_recorder.instruments import (
    ResolvedInstrument,
    parse_instrument,
    resolve_instruments,
)
from hyperliquid_book_recorder.messages import Coin
from hyperliquid_book_recorder.order_book import OrderBook
from hyperliquid_book_recorder.pipeline import TimedPipeline, build_timed_pipeline
from hyperliquid_book_recorder.settings import DisplaySettings, VerificationSettings
from hyperliquid_book_recorder.statistics import FeedCounts, FeedStatistics, format_status

(
    BTC_PERPETUAL,
    ETH_PERPETUAL,
    SPOT_PAIR_WITH_ONLY_ASKS,
    SPOT_PAIR_WITH_AN_EMPTY_BOOK,
) = resolve_instruments(
    ["PERP:BTC/USDC", "PERP:ETH/USDC", "SPOT:ZEC1/USDC", "SPOT:REX/USDC"],
    MetadataInstrumentService(CAPTURED_METADATA, instrument_map=()),
)
TEST_INSTRUMENT = ResolvedInstrument(
    parse_instrument("PERP:TEST/USDC"), parse_instrument("PERP:TEST/USDC"), COIN
)
DISPLAY_SETTINGS = DisplaySettings(
    refresh_interval_seconds=0.001, levels_per_side=5, column_width=14
)
VERIFICATION_SETTINGS = VerificationSettings(book_history_size=64, maximum_levels_per_side=20)
MAXIMUM_REFRESHES_TO_WAIT = 2000


def pipeline_after(*fixture_names: str) -> TimedPipeline:
    pipeline = build_timed_pipeline(VERIFICATION_SETTINGS, FakeClock())
    for fixture_name in fixture_names:
        for record in message_records(load_raw_messages(fixture_name)):
            pipeline.process(record)
    return pipeline


def displayed_lines(
    pipeline: TimedPipeline,
    *instruments: ResolvedInstrument,
    settings: DisplaySettings = DISPLAY_SETTINGS,
) -> list[str]:
    return format_books(instruments, pipeline.books, pipeline.counts(), settings).splitlines()


def test_first_row_holds_the_best_bid_on_the_left_and_the_best_ask_on_the_right() -> None:
    lines = displayed_lines(pipeline_after("btc_first_messages.jsonl"), BTC_PERPETUAL)

    assert lines[1].split() == ["bid", "size", "bid", "price", "ask", "price", "ask", "size"]
    assert lines[2].split() == ["1.68528", "49924.0", "49925.0", "10.51683"]


def test_rows_follow_the_book_from_the_best_price_outwards() -> None:
    pipeline = pipeline_after("btc_first_messages.jsonl")

    lines = displayed_lines(pipeline, BTC_PERPETUAL)

    book = pipeline.books[BTC_PERPETUAL.exchange_coin]
    assert [line.split() for line in lines[2:7]] == [
        [str(bid.size), str(bid.price), str(ask.price), str(ask.size)]
        for bid, ask in zip(book.bids[:5], book.asks[:5], strict=True)
    ]


def test_only_the_configured_number_of_levels_is_shown() -> None:
    three_levels = DisplaySettings(
        refresh_interval_seconds=0.001, levels_per_side=3, column_width=14
    )

    lines = displayed_lines(
        pipeline_after("btc_first_messages.jsonl"), BTC_PERPETUAL, settings=three_levels
    )

    assert [line.split()[:1] for line in lines] == [
        ["PERP:BTC/USDC"],
        ["bid"],
        ["1.68528"],
        ["0.17452"],
        ["0.592"],
        [],
        ["messages"],
    ]


def test_title_shows_the_instrument_the_exchange_time_and_the_spread() -> None:
    lines = displayed_lines(pipeline_after("btc_first_messages.jsonl"), BTC_PERPETUAL)

    assert lines[0] == "PERP:BTC/USDC  2026-12-27 16:57:16.405+00:00  spread 1.0"


def test_columns_keep_the_same_width_on_every_row() -> None:
    lines = displayed_lines(pipeline_after("btc_first_messages.jsonl"), BTC_PERPETUAL)

    assert {len(line) for line in lines[1:7]} == {4 * 14 + 3 * len("  ")}


def test_instrument_without_a_book_is_shown_as_waiting() -> None:
    lines = displayed_lines(pipeline_after("btc_first_messages.jsonl"), ETH_PERPETUAL)

    assert lines[0] == "PERP:ETH/USDC  waiting for a snapshot"


def test_side_without_levels_is_left_blank_and_no_spread_is_shown() -> None:
    lines = displayed_lines(pipeline_after("empty_books.jsonl"), SPOT_PAIR_WITH_ONLY_ASKS)

    assert lines[0] == "SPOT:ZEC1/USDC  2026-12-27 17:02:04.765+00:00"
    assert [line.split() for line in lines[2:4]] == [["450.0", "1.8"], ["850.0", "0.1445"]]
    assert lines[2] == f"{'':>14}  {'':>14}  {'450.0':>14}  {'1.8':>14}"


def test_book_without_any_level_shows_only_its_title_and_headings() -> None:
    lines = displayed_lines(pipeline_after("empty_books.jsonl"), SPOT_PAIR_WITH_AN_EMPTY_BOOK)

    assert lines[0].startswith("SPOT:REX/USDC  ")
    assert lines[2] == ""


def test_tiny_sizes_are_written_without_an_exponent() -> None:
    book = order_book(bids=(("0.00000123", "0.0000001"),))

    lines = format_books(
        [TEST_INSTRUMENT], {COIN: book}, FeedStatistics().counts(), DISPLAY_SETTINGS
    ).splitlines()

    assert lines[2].split() == ["0.0000001", "0.00000123"]


def test_last_line_is_the_status_of_the_verification() -> None:
    pipeline = pipeline_after("btc_first_messages.jsonl")

    lines = displayed_lines(pipeline, BTC_PERPETUAL)

    assert lines[-1] == format_status(pipeline.counts())
    assert "matches 2, mismatches 0" in lines[-1]


def test_frame_overwrites_the_previous_one_from_the_top_left_corner() -> None:
    assert terminal_frame("first\nsecond") == (
        f"{TerminalControl.MOVE_CURSOR_TO_TOP_LEFT}"
        f"first{TerminalControl.ERASE_TO_END_OF_LINE}\n"
        f"second{TerminalControl.ERASE_TO_END_OF_LINE}\n"
        f"{TerminalControl.ERASE_TO_END_OF_SCREEN}"
    )


class ScriptedRecording:
    def __init__(self, failure: BaseException | None = None) -> None:
        self.books: Mapping[Coin, OrderBook] = {}
        self._failure = failure
        self.fail_now = asyncio.Event()

    def counts(self) -> FeedCounts:
        return FeedStatistics().counts()

    async def run(self) -> None:
        await self.fail_now.wait()
        if self._failure is not None:
            raise self._failure

    def report(self) -> str:
        return "report of the recording"


def displayed_recording(
    recording: ScriptedRecording, terminal: io.StringIO
) -> RecordingWithBookDisplay:
    return RecordingWithBookDisplay(recording, [TEST_INSTRUMENT], DISPLAY_SETTINGS, terminal)


def frames_written_to(terminal: io.StringIO) -> list[str]:
    return terminal.getvalue().split(TerminalControl.MOVE_CURSOR_TO_TOP_LEFT)[1:]


async def wait_for_a_frame_containing(text: str, terminal: io.StringIO) -> None:
    for _ in range(MAXIMUM_REFRESHES_TO_WAIT):
        if text in terminal.getvalue():
            return
        await asyncio.sleep(DISPLAY_SETTINGS.refresh_interval_seconds)


def test_display_follows_the_book_while_the_recording_runs() -> None:
    async def scenario() -> list[str]:
        recording = ScriptedRecording()
        terminal = io.StringIO()
        running = asyncio.create_task(displayed_recording(recording, terminal).run())
        await wait_for_a_frame_containing("waiting for a snapshot", terminal)
        recording.books = {COIN: order_book(bids=(("99", "1"),), asks=(("101", "2"),))}
        await wait_for_a_frame_containing("spread 2", terminal)
        running.cancel()
        await asyncio.wait({running})
        return frames_written_to(terminal)

    frames = asyncio.run(scenario())

    assert frames[0].startswith("PERP:TEST/USDC  waiting for a snapshot")
    last_frame_lines = frames[-1].replace(TerminalControl.ERASE_TO_END_OF_LINE, "").splitlines()
    assert last_frame_lines[2].split() == ["1", "99", "101", "2"]


def test_display_stops_when_the_recording_fails_and_the_failure_is_raised() -> None:
    async def scenario() -> None:
        recording = ScriptedRecording(failure=RuntimeError("recording failed"))
        terminal = io.StringIO()
        running = asyncio.create_task(displayed_recording(recording, terminal).run())
        await wait_for_a_frame_containing("waiting for a snapshot", terminal)
        recording.fail_now.set()
        await running

    with pytest.raises(ExceptionGroup) as raised:
        asyncio.run(scenario())

    assert raised.group_contains(RuntimeError, match="recording failed")


def test_report_is_the_report_of_the_recording() -> None:
    recording = ScriptedRecording()

    assert displayed_recording(recording, io.StringIO()).report() == "report of the recording"

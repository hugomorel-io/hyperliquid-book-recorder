import asyncio
import itertools
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol, TextIO

from hyperliquid_book_recorder.exchange_metadata import ResolvedInstrument
from hyperliquid_book_recorder.instruments import Instrument
from hyperliquid_book_recorder.messages import Coin, ExchangeTimeMilliseconds
from hyperliquid_book_recorder.order_book import Level, OrderBook
from hyperliquid_book_recorder.settings import DisplaySettings
from hyperliquid_book_recorder.statistics import FeedCounts, format_status

MILLISECONDS_PER_SECOND = 1_000
COLUMN_HEADINGS = ("bid size", "bid price", "ask price", "ask size")
COLUMN_SEPARATOR = "  "
EMPTY_CELLS = ("", "")


class TerminalControl(StrEnum):
    MOVE_CURSOR_TO_TOP_LEFT = "\x1b[H"
    ERASE_TO_END_OF_LINE = "\x1b[K"
    ERASE_TO_END_OF_SCREEN = "\x1b[J"


class ObservableRecording(Protocol):
    @property
    def books(self) -> Mapping[Coin, OrderBook]: ...

    def counts(self) -> FeedCounts: ...

    async def run(self) -> None: ...

    def report(self) -> str: ...


def format_books(
    instruments: Sequence[ResolvedInstrument],
    books: Mapping[Coin, OrderBook],
    counts: FeedCounts,
    settings: DisplaySettings,
) -> str:
    lines: list[str] = []
    for resolved in instruments:
        book = books.get(resolved.exchange_coin)
        lines.extend(_instrument_lines(resolved.instrument, book, settings))
        lines.append("")
    lines.append(format_status(counts))
    return "\n".join(lines)


def terminal_frame(text: str) -> str:
    # Lines are overwritten in place and only the leftovers of the previous frame are erased:
    # clearing the screen first would make it flicker at every refresh.
    overwritten_lines = "".join(
        f"{line}{TerminalControl.ERASE_TO_END_OF_LINE}\n" for line in text.splitlines()
    )
    return (
        f"{TerminalControl.MOVE_CURSOR_TO_TOP_LEFT}{overwritten_lines}"
        f"{TerminalControl.ERASE_TO_END_OF_SCREEN}"
    )


def _instrument_lines(
    instrument: Instrument, book: OrderBook | None, settings: DisplaySettings
) -> list[str]:
    if book is None:
        return [f"{instrument}  waiting for a snapshot"]
    rows = (COLUMN_HEADINGS, *_level_rows(book, settings.levels_per_side))
    return [_title(instrument, book), *(_aligned(row, settings.column_width) for row in rows)]


def _title(instrument: Instrument, book: OrderBook) -> str:
    exchange_time = _exchange_time(book.exchange_time_ms).isoformat(
        sep=" ", timespec="milliseconds"
    )
    title = f"{instrument}  {exchange_time}"
    if not (book.bids and book.asks):
        return title
    return f"{title}  spread {book.asks[0].price - book.bids[0].price:f}"


def _exchange_time(exchange_time_ms: ExchangeTimeMilliseconds) -> datetime:
    whole_seconds, milliseconds = divmod(exchange_time_ms, MILLISECONDS_PER_SECOND)
    return datetime.fromtimestamp(whole_seconds, UTC) + timedelta(milliseconds=milliseconds)


def _level_rows(book: OrderBook, levels_per_side: int) -> list[tuple[str, ...]]:
    best_bids = book.bids[:levels_per_side]
    best_asks = book.asks[:levels_per_side]
    return [
        (*reversed(_price_and_size(bid)), *_price_and_size(ask))
        for bid, ask in itertools.zip_longest(best_bids, best_asks)
    ]


def _price_and_size(level: Level | None) -> tuple[str, str]:
    if level is None:
        return EMPTY_CELLS
    # The "f" format never switches to exponent notation, which str() does for tiny sizes.
    return (f"{level.price:f}", f"{level.size:f}")


def _aligned(cells: Sequence[str], column_width: int) -> str:
    return COLUMN_SEPARATOR.join(cell.rjust(column_width) for cell in cells)


class RecordingWithBookDisplay:
    def __init__(
        self,
        recording: ObservableRecording,
        instruments: Sequence[ResolvedInstrument],
        settings: DisplaySettings,
        terminal: TextIO,
    ) -> None:
        self._recording = recording
        self._instruments = instruments
        self._settings = settings
        self._terminal = terminal

    async def run(self) -> None:
        # The display is the part that a stop interrupts first, so the last frame still shows
        # the books: closing the connection afterwards discards them.
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self._recording.run())
            await self._display_periodically()

    def report(self) -> str:
        return self._recording.report()

    async def _display_periodically(self) -> None:
        while True:
            books = format_books(
                self._instruments,
                self._recording.books,
                self._recording.counts(),
                self._settings,
            )
            self._terminal.write(terminal_frame(books))
            self._terminal.flush()
            await asyncio.sleep(self._settings.refresh_interval_seconds)

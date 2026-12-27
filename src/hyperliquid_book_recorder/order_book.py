from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from hyperliquid_book_recorder.messages import (
    BookDiff,
    BookSnapshot,
    Coin,
    ExchangeTimeMilliseconds,
    LevelUpdate,
    Price,
    Size,
    SnapshotLevel,
)


class BookSide(StrEnum):
    BIDS = "bids"
    ASKS = "asks"


@dataclass(frozen=True, slots=True)
class Level:
    price: Price
    size: Size


@dataclass(frozen=True, slots=True)
class OrderBook:
    coin: Coin
    exchange_time_ms: ExchangeTimeMilliseconds
    bids: tuple[Level, ...]
    asks: tuple[Level, ...]


@dataclass(frozen=True, slots=True)
class DiffApplied:
    book: OrderBook


@dataclass(frozen=True, slots=True)
class StaleDiffIgnored:
    book_exchange_time_ms: ExchangeTimeMilliseconds
    diff_exchange_time_ms: ExchangeTimeMilliseconds


@dataclass(frozen=True, slots=True)
class RemovedIndexOutOfRange:
    side: BookSide
    removed_index: int
    level_count: int


type DiffOutcome = DiffApplied | StaleDiffIgnored | RemovedIndexOutOfRange


class DiffForAnotherCoinError(ValueError):
    pass


def book_from_snapshot(snapshot: BookSnapshot) -> OrderBook:
    return OrderBook(
        coin=snapshot.coin,
        exchange_time_ms=snapshot.exchange_time_ms,
        bids=_levels_without_order_counts(snapshot.levels.bids),
        asks=_levels_without_order_counts(snapshot.levels.asks),
    )


def apply_diff(book: OrderBook, diff: BookDiff) -> DiffOutcome:
    if diff.coin != book.coin:
        raise DiffForAnotherCoinError(f"diff for {diff.coin} applied to the {book.coin} book")
    # The first diff after a snapshot can carry the snapshot's own timestamp: it describes the
    # change that produced the snapshot, and applying it again corrupts the book.
    if diff.exchange_time_ms <= book.exchange_time_ms:
        return StaleDiffIgnored(book.exchange_time_ms, diff.exchange_time_ms)
    out_of_range_removal = _first_out_of_range_removal(book, diff)
    if out_of_range_removal is not None:
        return out_of_range_removal
    return DiffApplied(
        OrderBook(
            coin=book.coin,
            exchange_time_ms=diff.exchange_time_ms,
            bids=_apply_side_diff(
                book.bids, diff.removed_indexes.bids, diff.updated_levels.bids, BookSide.BIDS
            ),
            asks=_apply_side_diff(
                book.asks, diff.removed_indexes.asks, diff.updated_levels.asks, BookSide.ASKS
            ),
        )
    )


def _levels_without_order_counts(levels: Iterable[SnapshotLevel]) -> tuple[Level, ...]:
    return tuple(Level(level.price, level.size) for level in levels)


def _first_out_of_range_removal(book: OrderBook, diff: BookDiff) -> RemovedIndexOutOfRange | None:
    removals_by_side = (
        (BookSide.BIDS, book.bids, diff.removed_indexes.bids),
        (BookSide.ASKS, book.asks, diff.removed_indexes.asks),
    )
    for side, levels, removed_indexes in removals_by_side:
        for removed_index in removed_indexes:
            if not 0 <= removed_index < len(levels):
                return RemovedIndexOutOfRange(side, removed_index, len(levels))
    return None


def _apply_side_diff(
    previous_levels: tuple[Level, ...],
    removed_indexes: tuple[int, ...],
    updated_levels: tuple[LevelUpdate, ...],
    side: BookSide,
) -> tuple[Level, ...]:
    # Every removed index is a position in the previous book, so all of them are resolved
    # before anything is removed: removing one at a time would shift the positions of the rest.
    removed_positions = frozenset(removed_indexes)
    size_by_price = {
        level.price: level.size
        for position, level in enumerate(previous_levels)
        if position not in removed_positions
    }
    for updated_level in updated_levels:
        size_by_price[updated_level.price] = updated_level.size
    best_price_first = sorted(size_by_price, reverse=side is BookSide.BIDS)
    return tuple(Level(price, size_by_price[price]) for price in best_price_first)

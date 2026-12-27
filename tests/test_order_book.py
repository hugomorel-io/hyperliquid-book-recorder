from decimal import Decimal

import msgspec
import pytest
from captured_messages import load_decoded_messages
from hypothesis import given
from hypothesis import strategies as st

from hyperliquid_book_recorder.messages import (
    BookDiff,
    BySide,
    Coin,
    ExchangeMessage,
    ExchangeTimeMilliseconds,
    L2BookMessage,
    L2DiffMessage,
    L2SnapshotMessage,
    LevelUpdate,
    Price,
    Size,
)
from hyperliquid_book_recorder.order_book import (
    BookSide,
    DiffApplied,
    DiffForAnotherCoinError,
    DiffOutcome,
    Level,
    OrderBook,
    RemovedIndexOutOfRange,
    StaleDiffIgnored,
    apply_diff,
    book_from_snapshot,
)

COIN = Coin("TEST")
BOOK_TIME_MS = ExchangeTimeMilliseconds(1_000)
DIFF_TIME_MS = ExchangeTimeMilliseconds(1_500)
MAXIMUM_GENERATED_LEVELS = 20

type PriceAndSize = tuple[str, str]


def level(price_and_size: PriceAndSize) -> Level:
    price, size = price_and_size
    return Level(Price(Decimal(price)), Size(Decimal(size)))


def level_update(price_and_size: PriceAndSize) -> LevelUpdate:
    price, size = price_and_size
    return LevelUpdate(Price(Decimal(price)), Size(Decimal(size)))


def order_book(
    bids: tuple[PriceAndSize, ...] = (), asks: tuple[PriceAndSize, ...] = ()
) -> OrderBook:
    return OrderBook(
        coin=COIN,
        exchange_time_ms=BOOK_TIME_MS,
        bids=tuple(level(bid) for bid in bids),
        asks=tuple(level(ask) for ask in asks),
    )


def book_diff(
    *,
    updated_bids: tuple[PriceAndSize, ...] = (),
    updated_asks: tuple[PriceAndSize, ...] = (),
    removed_bid_indexes: tuple[int, ...] = (),
    removed_ask_indexes: tuple[int, ...] = (),
    exchange_time_ms: ExchangeTimeMilliseconds = DIFF_TIME_MS,
) -> BookDiff:
    return BookDiff(
        coin=COIN,
        exchange_time_ms=exchange_time_ms,
        updated_levels=BySide(
            bids=tuple(level_update(bid) for bid in updated_bids),
            asks=tuple(level_update(ask) for ask in updated_asks),
        ),
        removed_indexes=BySide(bids=removed_bid_indexes, asks=removed_ask_indexes),
    )


def applied_book(outcome: DiffOutcome) -> OrderBook:
    assert isinstance(outcome, DiffApplied)
    return outcome.book


FIVE_BIDS = (("105", "1"), ("104", "2"), ("103", "3"), ("102", "4"), ("101", "5"))
FIVE_ASKS = (("106", "1"), ("107", "2"), ("108", "3"), ("109", "4"), ("110", "5"))


@pytest.mark.parametrize("removed_indexes", [(1, 3), (3, 1)])
def test_removed_indexes_are_positions_in_the_previous_book_in_any_order(
    removed_indexes: tuple[int, ...],
) -> None:
    book = order_book(bids=FIVE_BIDS, asks=FIVE_ASKS)

    updated_book = applied_book(
        apply_diff(
            book,
            book_diff(removed_bid_indexes=removed_indexes, removed_ask_indexes=removed_indexes),
        )
    )

    assert updated_book.bids == order_book(bids=(("105", "1"), ("103", "3"), ("101", "5"))).bids
    assert updated_book.asks == order_book(asks=(("106", "1"), ("108", "3"), ("110", "5"))).asks


def test_added_levels_are_inserted_best_price_first_on_each_side() -> None:
    book = order_book(bids=(("105", "1"), ("103", "3")), asks=(("106", "1"), ("108", "3")))

    updated_book = applied_book(
        apply_diff(
            book,
            book_diff(
                updated_bids=(("102", "7"), ("104", "8"), ("106", "9")),
                updated_asks=(("109", "7"), ("107", "8"), ("105", "9")),
            ),
        )
    )

    assert (
        updated_book.bids
        == order_book(
            bids=(("106", "9"), ("105", "1"), ("104", "8"), ("103", "3"), ("102", "7"))
        ).bids
    )
    assert (
        updated_book.asks
        == order_book(
            asks=(("105", "9"), ("106", "1"), ("107", "8"), ("108", "3"), ("109", "7"))
        ).asks
    )


def test_updated_level_replaces_the_size_at_an_existing_price() -> None:
    book = order_book(bids=(("105.0", "1"), ("104.0", "2")), asks=(("106.0", "1"),))

    updated_book = applied_book(
        apply_diff(book, book_diff(updated_bids=(("104", "9.5"),), updated_asks=(("106", "0.25"),)))
    )

    assert updated_book.bids == order_book(bids=(("105", "1"), ("104", "9.5"))).bids
    assert updated_book.asks == order_book(asks=(("106", "0.25"),)).asks


def test_level_removed_by_index_and_level_added_by_price_in_the_same_diff() -> None:
    book = order_book(bids=FIVE_BIDS)

    updated_book = applied_book(
        apply_diff(book, book_diff(removed_bid_indexes=(0,), updated_bids=(("100", "6"),)))
    )

    assert (
        updated_book.bids
        == order_book(
            bids=(("104", "2"), ("103", "3"), ("102", "4"), ("101", "5"), ("100", "6"))
        ).bids
    )


def test_diff_adds_levels_to_an_empty_book() -> None:
    updated_book = applied_book(
        apply_diff(
            order_book(), book_diff(updated_bids=(("99", "1"),), updated_asks=(("101", "2"),))
        )
    )

    assert updated_book.bids == (level(("99", "1")),)
    assert updated_book.asks == (level(("101", "2")),)


def test_removing_every_level_leaves_an_empty_side() -> None:
    book = order_book(bids=(("99", "1"), ("98", "2")), asks=(("101", "2"),))

    updated_book = applied_book(apply_diff(book, book_diff(removed_bid_indexes=(0, 1))))

    assert updated_book.bids == ()
    assert updated_book.asks == book.asks


def test_applied_diff_moves_the_book_to_the_exchange_time_of_the_diff() -> None:
    book = order_book(bids=FIVE_BIDS)

    updated_book = applied_book(apply_diff(book, book_diff(removed_bid_indexes=(0,))))

    assert updated_book.exchange_time_ms == DIFF_TIME_MS
    assert updated_book.coin == COIN


def test_applying_a_diff_leaves_the_previous_book_untouched() -> None:
    book = order_book(bids=FIVE_BIDS, asks=FIVE_ASKS)

    apply_diff(book, book_diff(removed_bid_indexes=(0,), updated_asks=(("106", "9"),)))

    assert book == order_book(bids=FIVE_BIDS, asks=FIVE_ASKS)


@pytest.mark.parametrize("stale_time_ms", [BOOK_TIME_MS, BOOK_TIME_MS - 1])
def test_diff_not_newer_than_the_book_is_ignored(stale_time_ms: int) -> None:
    book = order_book(bids=FIVE_BIDS)
    stale_diff = book_diff(
        removed_bid_indexes=(0,), exchange_time_ms=ExchangeTimeMilliseconds(stale_time_ms)
    )

    assert apply_diff(book, stale_diff) == StaleDiffIgnored(
        book_exchange_time_ms=BOOK_TIME_MS,
        diff_exchange_time_ms=ExchangeTimeMilliseconds(stale_time_ms),
    )


@pytest.mark.parametrize("removed_index", [5, -1])
def test_removed_index_outside_the_previous_book_is_reported_not_applied(
    removed_index: int,
) -> None:
    book = order_book(bids=FIVE_BIDS, asks=FIVE_ASKS)

    outcome = apply_diff(book, book_diff(removed_ask_indexes=(removed_index,)))

    assert outcome == RemovedIndexOutOfRange(
        side=BookSide.ASKS, removed_index=removed_index, level_count=5
    )


def test_diff_for_another_coin_is_rejected() -> None:
    with pytest.raises(DiffForAnotherCoinError):
        apply_diff(order_book(), msgspec.structs.replace(book_diff(), coin=Coin("OTHER")))


def test_book_from_snapshot_keeps_prices_and_sizes_in_exchange_order() -> None:
    snapshot_message = load_decoded_messages("btc_first_messages.jsonl")[1]
    assert isinstance(snapshot_message, L2SnapshotMessage)

    book = book_from_snapshot(snapshot_message.snapshot)

    assert book.coin == "BTC"
    assert book.exchange_time_ms == 1798390630465
    assert book.bids[:2] == (level(("49924.0", "0.24114")), level(("49922.0", "0.17452")))
    assert book.asks[:2] == (level(("49925.0", "15.68447")), level(("49926.0", "2.69145")))
    assert len(book.bids) == 20
    assert len(book.asks) == 20


def test_book_from_an_empty_snapshot_has_empty_sides() -> None:
    empty_snapshot_message = load_decoded_messages("empty_books.jsonl")[2]
    assert isinstance(empty_snapshot_message, L2SnapshotMessage)

    book = book_from_snapshot(empty_snapshot_message.snapshot)

    assert book.bids == ()
    assert book.asks == ()


def books_by_exchange_time(
    messages: tuple[ExchangeMessage, ...],
) -> dict[ExchangeTimeMilliseconds, OrderBook]:
    books: dict[ExchangeTimeMilliseconds, OrderBook] = {}
    book: OrderBook | None = None
    for message in messages:
        if isinstance(message, L2SnapshotMessage):
            book = book_from_snapshot(message.snapshot)
        if isinstance(message, L2DiffMessage):
            assert book is not None
            outcome = apply_diff(book, message.diff)
            assert not isinstance(outcome, RemovedIndexOutOfRange)
            book = outcome.book if isinstance(outcome, DiffApplied) else book
        if book is not None:
            books[book.exchange_time_ms] = book
    return books


@pytest.mark.parametrize(
    ("fixture_name", "expected_comparison_count"),
    [
        ("btc_first_messages.jsonl", 2),
        ("purr_usdc_stale_diff_after_snapshot.jsonl", 2),
        ("thin_book.jsonl", 2),
    ],
)
def test_book_built_from_captured_diffs_equals_every_reference_snapshot_with_the_same_timestamp(
    fixture_name: str, expected_comparison_count: int
) -> None:
    messages = load_decoded_messages(fixture_name)
    maintained_books = books_by_exchange_time(messages)
    reference_books = [
        book_from_snapshot(message.snapshot)
        for message in messages
        if isinstance(message, L2BookMessage)
    ]

    comparable_reference_books = [
        reference_book
        for reference_book in reference_books
        if reference_book.exchange_time_ms in maintained_books
    ]

    assert len(comparable_reference_books) == expected_comparison_count
    for reference_book in comparable_reference_books:
        assert maintained_books[reference_book.exchange_time_ms] == reference_book


def test_captured_diff_carrying_the_snapshot_timestamp_is_ignored() -> None:
    snapshot_message, _, first_diff_message, *_ = load_decoded_messages(
        "purr_usdc_stale_diff_after_snapshot.jsonl"
    )
    assert isinstance(snapshot_message, L2SnapshotMessage)
    assert isinstance(first_diff_message, L2DiffMessage)
    book = book_from_snapshot(snapshot_message.snapshot)

    outcome = apply_diff(book, first_diff_message.diff)

    assert outcome == StaleDiffIgnored(
        book_exchange_time_ms=ExchangeTimeMilliseconds(1798391065981),
        diff_exchange_time_ms=ExchangeTimeMilliseconds(1798391065981),
    )


@st.composite
def book_sides(draw: st.DrawFn, *, best_price_is_highest: bool) -> tuple[Level, ...]:
    price_ticks = draw(
        st.lists(
            st.integers(min_value=1, max_value=400),
            unique=True,
            max_size=MAXIMUM_GENERATED_LEVELS,
        )
    )
    size_units = draw(
        st.lists(
            st.integers(min_value=1, max_value=1_000_000),
            min_size=len(price_ticks),
            max_size=len(price_ticks),
        )
    )
    return tuple(
        Level(Price(Decimal(price_tick) / 10), Size(Decimal(size_unit) / 1000))
        for price_tick, size_unit in zip(
            sorted(price_ticks, reverse=best_price_is_highest), size_units, strict=True
        )
    )


@st.composite
def order_books(draw: st.DrawFn, exchange_time_ms: ExchangeTimeMilliseconds) -> OrderBook:
    return OrderBook(
        coin=COIN,
        exchange_time_ms=exchange_time_ms,
        bids=draw(book_sides(best_price_is_highest=True)),
        asks=draw(book_sides(best_price_is_highest=False)),
    )


@st.composite
def side_diffs(
    draw: st.DrawFn, previous_levels: tuple[Level, ...], target_levels: tuple[Level, ...]
) -> tuple[tuple[int, ...], tuple[LevelUpdate, ...]]:
    target_prices = {target_level.price for target_level in target_levels}
    removed_indexes = draw(
        st.permutations(
            [
                position
                for position, previous_level in enumerate(previous_levels)
                if previous_level.price not in target_prices
            ]
        )
    )
    updated_levels = draw(
        st.permutations(
            [
                LevelUpdate(target_level.price, target_level.size)
                for target_level in target_levels
                if target_level not in previous_levels
            ]
        )
    )
    return tuple(removed_indexes), tuple(updated_levels)


@st.composite
def books_with_diff_to_target(draw: st.DrawFn) -> tuple[OrderBook, BookDiff, OrderBook]:
    previous_book = draw(order_books(BOOK_TIME_MS))
    target_book = draw(order_books(DIFF_TIME_MS))
    removed_bid_indexes, updated_bids = draw(side_diffs(previous_book.bids, target_book.bids))
    removed_ask_indexes, updated_asks = draw(side_diffs(previous_book.asks, target_book.asks))
    diff = BookDiff(
        coin=COIN,
        exchange_time_ms=DIFF_TIME_MS,
        updated_levels=BySide(bids=updated_bids, asks=updated_asks),
        removed_indexes=BySide(bids=removed_bid_indexes, asks=removed_ask_indexes),
    )
    return previous_book, diff, target_book


@given(books_with_diff_to_target())
def test_applying_the_diff_between_two_books_gives_the_target_book(
    book_diff_and_target: tuple[OrderBook, BookDiff, OrderBook],
) -> None:
    previous_book, diff, target_book = book_diff_and_target

    assert apply_diff(previous_book, diff) == DiffApplied(target_book)

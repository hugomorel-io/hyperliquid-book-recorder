from captured_messages import (
    FIRST_RECEIVE_TIME_NS,
    connection_records,
    load_raw_messages,
    message_records,
)

from hyperliquid_book_recorder.clock import WallTimeNanoseconds
from hyperliquid_book_recorder.decoding import MessageDecoder
from hyperliquid_book_recorder.market_events import (
    BookDiscarded,
    BookUpdated,
    MarketEvent,
    MarketEventFeed,
    TradesReceived,
    build_market_event_feed,
)
from hyperliquid_book_recorder.messages import AggressorSide, Coin
from hyperliquid_book_recorder.pipeline import BookPipeline
from hyperliquid_book_recorder.records import ConnectionId, ConnectionOpened, FeedRecord
from hyperliquid_book_recorder.settings import VerificationSettings
from hyperliquid_book_recorder.statistics import DiffHandling

BTC = load_raw_messages("btc_first_messages.jsonl")
THIN_BOOK = load_raw_messages("thin_book.jsonl")
PURR_USDC = load_raw_messages("purr_usdc_stale_diff_after_snapshot.jsonl")
BTC_COIN = Coin("BTC")
THIN_BOOK_COIN = Coin("@255")
THIN_BOOK_FIRST_DIFF = 3
VERIFICATION = VerificationSettings(book_history_size=64, maximum_levels_per_side=20)


def events_of(feed: MarketEventFeed, records: tuple[FeedRecord, ...]) -> tuple[MarketEvent, ...]:
    return tuple(event for record in records for event in feed.events_from(record))


def events_from_records(records: tuple[FeedRecord, ...]) -> tuple[MarketEvent, ...]:
    return events_of(build_market_event_feed(VERIFICATION), records)


def test_every_new_book_state_is_an_event_holding_the_maintained_book() -> None:
    pipeline = BookPipeline(VERIFICATION, MessageDecoder())
    feed = MarketEventFeed(pipeline, MessageDecoder())

    events = events_of(feed, message_records(BTC))

    book_updates = [event for event in events if isinstance(event, BookUpdated)]
    counts = pipeline.counts()
    assert len(book_updates) == counts.l2_snapshots + counts.diffs_by_handling[DiffHandling.APPLIED]
    assert len(book_updates) == 12
    assert book_updates[-1].book is pipeline.books[BTC_COIN]
    book_times = [update.book.exchange_time_ms for update in book_updates]
    assert book_times == sorted(set(book_times))


def test_first_event_of_a_connection_is_the_book_of_the_snapshot() -> None:
    first_event = events_from_records(message_records(BTC))[0]

    assert isinstance(first_event, BookUpdated)
    assert first_event.book.exchange_time_ms == 1798390630465
    assert str(first_event.book.bids[0].price) == "49924.0"


def test_each_trades_message_is_one_event_with_its_trades_in_order() -> None:
    events = events_from_records(message_records(BTC))

    trades_events = [event for event in events if isinstance(event, TradesReceived)]
    assert [len(event.trades) for event in trades_events] == [30, 1, 1, 1, 1]
    second_message_trade = trades_events[1].trades[0]
    assert second_message_trade.coin == BTC_COIN
    assert second_message_trade.aggressor_side is AggressorSide.BUY
    assert (str(second_message_trade.price), str(second_message_trade.size)) == (
        "49925.0",
        "0.00024",
    )


def test_events_carry_the_local_time_of_their_record_and_keep_the_order_of_the_records() -> None:
    records = message_records(BTC)

    events = events_from_records(records)

    snapshot_record, first_trades_record = records[1], records[5]
    assert events[0].local_time_ns == snapshot_record.received_at_ns
    assert isinstance(events[1], TradesReceived)
    assert events[1].local_time_ns == first_trades_record.received_at_ns
    event_times = [event.local_time_ns for event in events]
    assert event_times == sorted(event_times)


def test_reference_snapshots_acknowledgements_and_pongs_are_not_market_events() -> None:
    events = events_from_records(message_records(THIN_BOOK))

    assert {type(event) for event in events} == {BookUpdated}
    assert len(events) == 1 + sum('"u":' in raw_message for raw_message in THIN_BOOK)


def test_diff_that_is_ignored_as_stale_is_not_a_book_update() -> None:
    snapshot, reference, stale_diff = PURR_USDC[:3]

    events = events_from_records(message_records((snapshot, reference, stale_diff)))

    assert [type(event) for event in events] == [BookUpdated]


def test_closing_the_connection_discards_the_book_at_the_close_time() -> None:
    records = connection_records(THIN_BOOK[:THIN_BOOK_FIRST_DIFF])

    *_, last_event = events_from_records(records)

    close_time_ns = FIRST_RECEIVE_TIME_NS + THIN_BOOK_FIRST_DIFF + 1
    assert last_event == BookDiscarded(WallTimeNanoseconds(close_time_ns), THIN_BOOK_COIN)


def test_book_is_discarded_once_when_a_connection_opens_after_a_close() -> None:
    reopened_at_ns = WallTimeNanoseconds(FIRST_RECEIVE_TIME_NS + 1_000_000)
    records = (
        *connection_records(THIN_BOOK[:THIN_BOOK_FIRST_DIFF]),
        ConnectionOpened(ConnectionId(2), reopened_at_ns),
        *message_records(THIN_BOOK[:1], connection_id=2, first_received_at_ns=reopened_at_ns + 1),
    )

    events = events_from_records(records)

    assert [type(event) for event in events] == [BookUpdated, BookDiscarded, BookUpdated]


def test_connection_opening_without_a_close_record_discards_the_book() -> None:
    reopened_at_ns = WallTimeNanoseconds(FIRST_RECEIVE_TIME_NS + 1_000_000)
    records: tuple[FeedRecord, ...] = (
        *message_records(THIN_BOOK[:THIN_BOOK_FIRST_DIFF]),
        ConnectionOpened(ConnectionId(2), reopened_at_ns),
    )

    *_, last_event = events_from_records(records)

    assert last_event == BookDiscarded(reopened_at_ns, THIN_BOOK_COIN)


def test_book_that_fails_verification_is_discarded_and_stays_silent_until_a_new_snapshot() -> None:
    corrupted_diff = THIN_BOOK[THIN_BOOK_FIRST_DIFF].replace('"s":"144.0"', '"s":"145.0"')
    assert corrupted_diff != THIN_BOOK[THIN_BOOK_FIRST_DIFF]
    corrupted_session = (
        *THIN_BOOK[:THIN_BOOK_FIRST_DIFF],
        corrupted_diff,
        *THIN_BOOK[THIN_BOOK_FIRST_DIFF + 1 :],
    )

    events = events_from_records(message_records(corrupted_session))

    event_types = [type(event) for event in events]
    discard_position = event_types.index(BookDiscarded)
    assert event_types.count(BookDiscarded) == 1
    assert discard_position > 1
    assert event_types[discard_position + 1 :] == []


def test_new_snapshot_for_a_coin_with_a_book_is_one_update_and_no_discard() -> None:
    snapshot = THIN_BOOK[0]

    events = events_from_records(message_records((snapshot, snapshot)))

    assert [type(event) for event in events] == [BookUpdated, BookUpdated]
    first_update, second_update = events
    assert isinstance(first_update, BookUpdated)
    assert isinstance(second_update, BookUpdated)
    assert first_update.book == second_update.book


def test_same_records_give_the_same_events() -> None:
    records: tuple[FeedRecord, ...] = (
        *connection_records(BTC),
        *connection_records(THIN_BOOK, connection_id=2),
    )

    assert events_from_records(records) == events_from_records(records)
    assert len(events_from_records(records)) > 30

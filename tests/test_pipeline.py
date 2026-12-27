import msgspec
import pytest
from captured_messages import FIRST_RECEIVE_TIME_NS, load_raw_messages, message_records
from fakes import ScriptedMonotonicClock

from hyperliquid_book_recorder.clock import WallTimeNanoseconds
from hyperliquid_book_recorder.decoding import MessageDecoder
from hyperliquid_book_recorder.messages import Channel, Coin
from hyperliquid_book_recorder.pipeline import (
    BookPipeline,
    ExchangeErrorReceived,
    InconsistentDiff,
    InvariantsViolated,
    PipelineEvent,
    ReferenceMismatch,
    TimedPipeline,
)
from hyperliquid_book_recorder.records import (
    ConnectionClosed,
    ConnectionId,
    ConnectionOpened,
    MessageReceived,
    Record,
)
from hyperliquid_book_recorder.settings import VerificationSettings
from hyperliquid_book_recorder.statistics import (
    DiffHandling,
    DurationSummary,
    FeedCounts,
)
from hyperliquid_book_recorder.verification import InvariantViolation, ReferenceOutcome

THIN_BOOK = load_raw_messages("thin_book.jsonl")
PURR_USDC = load_raw_messages("purr_usdc_stale_diff_after_snapshot.jsonl")
BTC = load_raw_messages("btc_first_messages.jsonl")
SUBSCRIPTION_ERRORS = load_raw_messages("subscription_errors.jsonl")
THIN_BOOK_COIN = Coin("@255")
THIN_BOOK_FIRST_DIFF = 3
THIN_BOOK_SECOND_REFERENCE_AFTER_FIRST_DIFF = 10
PURR_USDC_LAST_REFERENCE = 42
PURR_USDC_DIFF_WITH_THE_LAST_REFERENCE_TIMESTAMP = 43
CLOSE_TIME_NS = WallTimeNanoseconds(FIRST_RECEIVE_TIME_NS + 1_000_000)


def new_pipeline(book_history_size: int = 64) -> BookPipeline:
    return BookPipeline(
        VerificationSettings(book_history_size=book_history_size, maximum_levels_per_side=20),
        MessageDecoder(),
    )


def one_connection(raw_messages: tuple[str, ...], connection_id: int = 1) -> tuple[Record, ...]:
    return (
        ConnectionOpened(ConnectionId(connection_id), FIRST_RECEIVE_TIME_NS),
        *message_records(raw_messages, connection_id=connection_id),
        ConnectionClosed(ConnectionId(connection_id), CLOSE_TIME_NS, None),
    )


def process_all(pipeline: BookPipeline, records: tuple[Record, ...]) -> tuple[PipelineEvent, ...]:
    return tuple(event for record in records for event in pipeline.process(record))


def counts_after(records: tuple[Record, ...]) -> FeedCounts:
    pipeline = new_pipeline()
    process_all(pipeline, records)
    return pipeline.counts()


def with_replaced_text(
    raw_messages: tuple[str, ...], position: int, original: str, replacement: str
) -> tuple[str, ...]:
    assert original in raw_messages[position]
    corrupted_message = raw_messages[position].replace(original, replacement)
    return (*raw_messages[:position], corrupted_message, *raw_messages[position + 1 :])


def test_captured_liquid_session_matches_every_reference_snapshot() -> None:
    pipeline = new_pipeline()

    invalidations = process_all(pipeline, one_connection(PURR_USDC))

    summary = pipeline.counts()
    assert invalidations == ()
    assert summary.references_by_outcome == {
        ReferenceOutcome.MATCHED_AT_SAME_TIMESTAMP: 2,
        ReferenceOutcome.MATCHED_UNCHANGED_BOOK: 1,
    }
    assert summary.diffs_by_handling == {DiffHandling.APPLIED: 39, DiffHandling.STALE_IGNORED: 1}
    assert summary.books_invalidated == 0


def test_captured_quiet_session_matches_references_against_the_unchanged_book() -> None:
    summary = counts_after(one_connection(THIN_BOOK))

    assert summary.references_by_outcome == {
        ReferenceOutcome.MATCHED_AT_SAME_TIMESTAMP: 2,
        ReferenceOutcome.MATCHED_UNCHANGED_BOOK: 5,
    }
    assert summary.books_invalidated == 0


def test_every_kind_of_message_is_counted_by_channel() -> None:
    summary = counts_after(one_connection(BTC))

    assert summary.messages_by_channel == {
        Channel.SUBSCRIPTION_RESPONSE: 3,
        Channel.L2: 12,
        Channel.L2_BOOK: 2,
        Channel.TRADES: 5,
        Channel.PONG: 1,
    }
    assert summary.l2_snapshots == 1
    assert summary.trades == 34
    assert summary.connections_opened == 1


def test_reference_matches_whether_it_arrives_before_or_after_the_diff_with_its_timestamp() -> None:
    reference_first = PURR_USDC
    diff_first = (
        *PURR_USDC[:PURR_USDC_LAST_REFERENCE],
        PURR_USDC[PURR_USDC_DIFF_WITH_THE_LAST_REFERENCE_TIMESTAMP],
        PURR_USDC[PURR_USDC_LAST_REFERENCE],
    )

    assert (
        counts_after(one_connection(diff_first)).references_by_outcome
        == counts_after(one_connection(reference_first)).references_by_outcome
    )


def test_corrupted_diff_is_detected_at_the_next_reference_snapshot() -> None:
    corrupted_session = with_replaced_text(
        THIN_BOOK, THIN_BOOK_FIRST_DIFF, '"s":"144.0"', '"s":"145.0"'
    )
    pipeline = new_pipeline()

    invalidations = process_all(pipeline, one_connection(corrupted_session))

    (mismatch,) = invalidations
    assert isinstance(mismatch, ReferenceMismatch)
    assert mismatch.coin == THIN_BOOK_COIN
    assert mismatch.check.outcome is ReferenceOutcome.MISMATCHED_UNCHANGED_BOOK
    assert mismatch.check.maintained_book is not None
    assert mismatch.check.maintained_book.bids != mismatch.check.reference_book.bids
    assert mismatch.check.maintained_book.asks == mismatch.check.reference_book.asks
    assert pipeline.counts().books_invalidated == 1


def test_lost_diff_is_detected_at_the_next_reference_snapshot() -> None:
    session_missing_a_diff = (
        *THIN_BOOK[:THIN_BOOK_FIRST_DIFF],
        *THIN_BOOK[THIN_BOOK_FIRST_DIFF + 1 :],
    )

    invalidations = process_all(new_pipeline(), one_connection(session_missing_a_diff))

    assert [type(invalidation) for invalidation in invalidations] == [ReferenceMismatch]


def test_book_is_not_used_after_a_mismatch_until_a_new_snapshot_arrives() -> None:
    corrupted_session = with_replaced_text(
        THIN_BOOK, THIN_BOOK_FIRST_DIFF, '"s":"144.0"', '"s":"145.0"'
    )
    pipeline = new_pipeline()

    process_all(pipeline, one_connection(corrupted_session)[:-1])

    summary = pipeline.counts()
    assert THIN_BOOK_COIN not in pipeline.books
    assert summary.diffs_by_handling[DiffHandling.IGNORED_WITHOUT_BOOK] > 0
    assert summary.references_by_outcome[ReferenceOutcome.NOT_COMPARABLE_NO_MAINTAINED_BOOK] > 0
    assert summary.references_by_outcome[ReferenceOutcome.MISMATCHED_UNCHANGED_BOOK] == 1


def test_new_snapshot_after_a_mismatch_restores_the_book() -> None:
    corrupted_session = with_replaced_text(
        THIN_BOOK, THIN_BOOK_FIRST_DIFF, '"s":"144.0"', '"s":"145.0"'
    )
    pipeline = new_pipeline()
    process_all(pipeline, one_connection(corrupted_session)[:-1])

    invalidations = process_all(pipeline, message_records(THIN_BOOK[:2]))

    assert invalidations == ()
    assert THIN_BOOK_COIN in pipeline.books


def test_diff_removing_a_level_that_does_not_exist_invalidates_the_book() -> None:
    corrupted_session = with_replaced_text(
        THIN_BOOK, THIN_BOOK_FIRST_DIFF, '"r":[[3],[]]', '"r":[[30],[]]'
    )
    pipeline = new_pipeline()

    invalidations = process_all(pipeline, one_connection(corrupted_session))

    (inconsistent_diff,) = invalidations
    assert isinstance(inconsistent_diff, InconsistentDiff)
    assert inconsistent_diff.rejection.removed_index == 30
    assert pipeline.counts().diffs_by_handling[DiffHandling.REMOVED_INDEX_OUT_OF_RANGE] == 1


def test_diff_producing_a_level_without_size_invalidates_the_book() -> None:
    corrupted_session = with_replaced_text(
        THIN_BOOK, THIN_BOOK_FIRST_DIFF, '"s":"144.0"', '"s":"0.0"'
    )
    pipeline = new_pipeline()

    invalidations = process_all(pipeline, one_connection(corrupted_session))

    (invariants_violated,) = invalidations
    assert isinstance(invariants_violated, InvariantsViolated)
    assert invariants_violated.violations == (InvariantViolation.NON_POSITIVE_SIZE,)
    assert pipeline.counts().invariant_violations == {InvariantViolation.NON_POSITIVE_SIZE: 1}


def test_book_is_discarded_on_disconnect_and_diffs_wait_for_a_new_snapshot() -> None:
    before_disconnect = THIN_BOOK[:THIN_BOOK_FIRST_DIFF]
    after_reconnect = THIN_BOOK[THIN_BOOK_FIRST_DIFF:THIN_BOOK_SECOND_REFERENCE_AFTER_FIRST_DIFF]
    pipeline = new_pipeline()

    process_all(pipeline, one_connection(before_disconnect, connection_id=1))
    books_after_disconnect = dict(pipeline.books)
    invalidations = process_all(
        pipeline,
        (
            ConnectionOpened(ConnectionId(2), CLOSE_TIME_NS),
            *message_records(after_reconnect, connection_id=2),
        ),
    )

    summary = pipeline.counts()
    assert books_after_disconnect == {}
    assert invalidations == ()
    assert pipeline.books == {}
    assert summary.reconnects == 1
    assert summary.diffs_by_handling == {DiffHandling.IGNORED_WITHOUT_BOOK: 6}
    assert summary.references_by_outcome[ReferenceOutcome.NOT_COMPARABLE_NO_MAINTAINED_BOOK] == 1


def test_connection_opened_without_a_close_record_also_discards_the_book() -> None:
    pipeline = new_pipeline()
    process_all(pipeline, one_connection(THIN_BOOK)[:-1])
    assert THIN_BOOK_COIN in pipeline.books

    pipeline.process(ConnectionOpened(ConnectionId(2), CLOSE_TIME_NS))

    assert pipeline.books == {}


def test_new_snapshot_starts_a_new_history_so_a_waiting_reference_is_not_compared() -> None:
    snapshot, reference_at_snapshot_time, later_reference = THIN_BOOK[:3]
    session = (snapshot, reference_at_snapshot_time, later_reference, snapshot, THIN_BOOK[3])

    counts = counts_after(message_records(session))

    assert counts.references_by_outcome == {
        ReferenceOutcome.MATCHED_AT_SAME_TIMESTAMP: 1,
        ReferenceOutcome.NOT_COMPARABLE_BOOK_DISCARDED: 1,
    }
    assert counts.l2_snapshots == 2
    assert counts.books_invalidated == 0


def test_reference_older_than_the_book_history_is_counted_as_not_compared() -> None:
    late_reference_session = (
        *PURR_USDC[:1],
        *PURR_USDC[2:PURR_USDC_LAST_REFERENCE],
        PURR_USDC[1],
    )
    pipeline = new_pipeline(book_history_size=4)

    process_all(pipeline, one_connection(late_reference_session))

    assert (
        pipeline.counts().references_by_outcome[ReferenceOutcome.NOT_COMPARABLE_OLDER_THAN_HISTORY]
        == 1
    )


def test_delay_is_the_receive_time_minus_the_exchange_time_of_each_applied_diff() -> None:
    diff_exchange_time_ms = 1798390941805
    records = (
        *message_records(THIN_BOOK[:THIN_BOOK_FIRST_DIFF]),
        MessageReceived(
            ConnectionId(1),
            WallTimeNanoseconds((diff_exchange_time_ms + 250) * 1_000_000),
            THIN_BOOK[THIN_BOOK_FIRST_DIFF],
        ),
    )

    pipeline = new_pipeline()
    process_all(pipeline, records)
    delay = pipeline.exchange_to_local_delay()

    assert delay is not None
    assert delay.sample_count == 1
    assert delay.maximum_ns == 250_000_000


def test_error_reported_by_the_exchange_is_returned_and_counted() -> None:
    pipeline = new_pipeline()

    events = process_all(pipeline, message_records(SUBSCRIPTION_ERRORS[:1]))

    assert events == (
        ExchangeErrorReceived('Already subscribed: {"type":"l2","c":"BTC","s":null,"m":null}'),
    )
    assert pipeline.counts().messages_by_channel == {Channel.ERROR: 1}


def test_processing_time_of_each_record_is_measured_with_the_monotonic_clock() -> None:
    clock = ScriptedMonotonicClock([1_000, 1_040, 2_000, 2_010, 3_000, 3_500])
    timed_pipeline = TimedPipeline(new_pipeline(), clock)

    for record in message_records(THIN_BOOK[:3]):
        timed_pipeline.process(record)

    assert timed_pipeline.processing_time() == DurationSummary(
        sample_count=3, p50_ns=40, p99_ns=500, maximum_ns=500
    )
    assert timed_pipeline.counts().messages == 3
    assert THIN_BOOK_COIN in timed_pipeline.books


def test_undecodable_message_fails_loudly() -> None:
    records = message_records(('{"channel":"l3Book","data":{}}',))

    with pytest.raises(msgspec.ValidationError):
        process_all(new_pipeline(), records)


def test_processing_the_same_records_twice_gives_identical_books_and_statistics() -> None:
    records = (*one_connection(BTC), *one_connection(PURR_USDC, connection_id=2)[:-1])
    first_pipeline = new_pipeline()
    second_pipeline = new_pipeline()

    process_all(first_pipeline, records)
    process_all(second_pipeline, records)

    assert first_pipeline.books == second_pipeline.books
    assert first_pipeline.counts() == second_pipeline.counts()
    assert first_pipeline.exchange_to_local_delay() == second_pipeline.exchange_to_local_delay()
    assert len(first_pipeline.books) == 1

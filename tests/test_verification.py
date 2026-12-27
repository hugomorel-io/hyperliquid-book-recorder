import pytest
from book_builders import order_book

from hyperliquid_book_recorder.order_book import OrderBook
from hyperliquid_book_recorder.verification import (
    InvariantViolation,
    ReferenceCheck,
    ReferenceOutcome,
    ReferenceVerifier,
    find_invariant_violations,
)

MAXIMUM_LEVELS_PER_SIDE = 3
BOOK_HISTORY_SIZE = 3


def book_at(exchange_time_ms: int, best_bid_size: str = "1") -> OrderBook:
    return order_book(
        bids=(("100", best_bid_size), ("99", "2")),
        asks=(("101", "3"),),
        exchange_time_ms=exchange_time_ms,
    )


def verifier_with_books(*books: OrderBook) -> ReferenceVerifier:
    verifier = ReferenceVerifier(BOOK_HISTORY_SIZE)
    for book in books:
        assert verifier.book_updated(book) == ()
    return verifier


def test_valid_book_has_no_invariant_violations() -> None:
    book = order_book(bids=(("100", "1"), ("99", "2")), asks=(("101", "1"), ("102", "2")))

    assert find_invariant_violations(book, MAXIMUM_LEVELS_PER_SIDE) == ()


def test_empty_and_one_sided_books_have_no_invariant_violations() -> None:
    assert find_invariant_violations(order_book(), MAXIMUM_LEVELS_PER_SIDE) == ()
    assert find_invariant_violations(order_book(asks=(("5", "1"),)), MAXIMUM_LEVELS_PER_SIDE) == ()


@pytest.mark.parametrize(
    ("book", "expected_violation"),
    [
        (order_book(bids=(("99", "1"), ("100", "1"))), InvariantViolation.BIDS_NOT_DESCENDING),
        (order_book(asks=(("102", "1"), ("101", "1"))), InvariantViolation.ASKS_NOT_ASCENDING),
        (order_book(bids=(("100", "1"), ("100.0", "2"))), InvariantViolation.DUPLICATE_PRICE),
        (order_book(asks=(("101", "1"), ("101", "2"))), InvariantViolation.DUPLICATE_PRICE),
        (order_book(bids=(("100", "0"),)), InvariantViolation.NON_POSITIVE_SIZE),
        (order_book(asks=(("101", "-1"),)), InvariantViolation.NON_POSITIVE_SIZE),
        (
            order_book(bids=(("101", "1"),), asks=(("101", "1"),)),
            InvariantViolation.CROSSED,
        ),
        (
            order_book(bids=(("102", "1"),), asks=(("101", "1"),)),
            InvariantViolation.CROSSED,
        ),
        (
            order_book(asks=(("101", "1"), ("102", "1"), ("103", "1"), ("104", "1"))),
            InvariantViolation.TOO_MANY_LEVELS,
        ),
    ],
)
def test_broken_invariant_is_reported(
    book: OrderBook, expected_violation: InvariantViolation
) -> None:
    assert find_invariant_violations(book, MAXIMUM_LEVELS_PER_SIDE) == (expected_violation,)


def test_every_broken_invariant_is_reported_together() -> None:
    book = order_book(bids=(("100", "0"), ("101", "1")), asks=(("100", "1"),))

    assert set(find_invariant_violations(book, MAXIMUM_LEVELS_PER_SIDE)) == {
        InvariantViolation.BIDS_NOT_DESCENDING,
        InvariantViolation.NON_POSITIVE_SIZE,
        InvariantViolation.CROSSED,
    }


def test_reference_arriving_after_the_book_with_its_timestamp_is_compared_with_it() -> None:
    verifier = verifier_with_books(book_at(1_000), book_at(2_000))

    checks = verifier.reference_received(book_at(2_000))

    assert checks == (
        ReferenceCheck(ReferenceOutcome.MATCHED_AT_SAME_TIMESTAMP, book_at(2_000), book_at(2_000)),
    )


def test_reference_arriving_before_the_book_with_its_timestamp_waits_for_it() -> None:
    verifier = verifier_with_books(book_at(1_000))

    checks_on_arrival = verifier.reference_received(book_at(2_000))
    checks_after_the_book = verifier.book_updated(book_at(2_000))

    assert checks_on_arrival == ()
    assert checks_after_the_book == (
        ReferenceCheck(ReferenceOutcome.MATCHED_AT_SAME_TIMESTAMP, book_at(2_000), book_at(2_000)),
    )


def test_reference_is_compared_with_an_older_book_still_in_the_history() -> None:
    verifier = verifier_with_books(book_at(1_000), book_at(2_000, "5"), book_at(3_000, "6"))

    checks = verifier.reference_received(book_at(1_000))

    assert [check.outcome for check in checks] == [ReferenceOutcome.MATCHED_AT_SAME_TIMESTAMP]


def test_levels_that_differ_at_the_same_timestamp_are_a_mismatch_with_both_books() -> None:
    verifier = verifier_with_books(book_at(1_000, best_bid_size="1"))

    checks = verifier.reference_received(book_at(1_000, best_bid_size="1.5"))

    assert checks == (
        ReferenceCheck(
            ReferenceOutcome.MISMATCHED_AT_SAME_TIMESTAMP,
            reference_book=book_at(1_000, best_bid_size="1.5"),
            maintained_book=book_at(1_000, best_bid_size="1"),
        ),
    )
    assert checks[0].is_mismatch


def test_difference_on_the_ask_side_alone_is_a_mismatch() -> None:
    maintained_book = order_book(bids=(("100", "1"),), asks=(("101", "3"),))
    reference_book = order_book(bids=(("100", "1"),), asks=(("101", "3"), ("102", "1")))
    verifier = verifier_with_books(maintained_book)

    checks = verifier.reference_received(reference_book)

    assert [check.outcome for check in checks] == [ReferenceOutcome.MISMATCHED_AT_SAME_TIMESTAMP]


def test_reference_between_two_books_is_compared_with_the_book_in_effect_at_its_time() -> None:
    verifier = verifier_with_books(book_at(1_000, "1"), book_at(3_000, "9"))

    matching_checks = verifier.reference_received(book_at(2_000, "1"))
    mismatching_checks = verifier.reference_received(book_at(2_500, "9"))

    assert [check.outcome for check in matching_checks] == [ReferenceOutcome.MATCHED_UNCHANGED_BOOK]
    assert [check.outcome for check in mismatching_checks] == [
        ReferenceOutcome.MISMATCHED_UNCHANGED_BOOK
    ]


def test_pending_reference_skipped_by_a_newer_book_is_compared_with_the_previous_book() -> None:
    verifier = verifier_with_books(book_at(1_000, "1"))
    verifier.reference_received(book_at(2_000, "1"))

    checks = verifier.book_updated(book_at(3_000, "9"))

    assert checks == (
        ReferenceCheck(
            ReferenceOutcome.MATCHED_UNCHANGED_BOOK, book_at(2_000, "1"), book_at(1_000, "1")
        ),
    )


def test_pending_reference_is_compared_with_the_latest_book_when_the_next_reference_arrives() -> (
    None
):
    verifier = verifier_with_books(book_at(1_000, "1"))
    verifier.reference_received(book_at(2_000, "1"))

    checks = verifier.reference_received(book_at(3_000, "1"))
    checks_after_a_missed_change = verifier.reference_received(book_at(4_000, "9"))
    checks_from_the_last_reference = verifier.reference_received(book_at(5_000, "9"))

    assert [check.outcome for check in checks] == [ReferenceOutcome.MATCHED_UNCHANGED_BOOK]
    assert [check.outcome for check in checks_after_a_missed_change] == [
        ReferenceOutcome.MATCHED_UNCHANGED_BOOK
    ]
    assert [check.outcome for check in checks_from_the_last_reference] == [
        ReferenceOutcome.MISMATCHED_UNCHANGED_BOOK
    ]


def test_book_older_than_a_pending_reference_does_not_decide_it() -> None:
    verifier = verifier_with_books(book_at(1_000))
    verifier.reference_received(book_at(3_000, "7"))

    checks_after_older_book = verifier.book_updated(book_at(2_000, "7"))
    checks_after_newer_book = verifier.book_updated(book_at(4_000, "8"))

    assert checks_after_older_book == ()
    assert checks_after_newer_book == (
        ReferenceCheck(
            ReferenceOutcome.MATCHED_UNCHANGED_BOOK, book_at(3_000, "7"), book_at(2_000, "7")
        ),
    )


def test_reference_without_any_maintained_book_is_not_comparable() -> None:
    verifier = ReferenceVerifier(BOOK_HISTORY_SIZE)

    checks = verifier.reference_received(book_at(1_000))

    assert checks == (
        ReferenceCheck(ReferenceOutcome.NOT_COMPARABLE_NO_MAINTAINED_BOOK, book_at(1_000), None),
    )
    assert not checks[0].is_mismatch


def test_reference_older_than_the_whole_history_is_not_comparable() -> None:
    verifier = verifier_with_books(book_at(1_000), book_at(2_000), book_at(3_000), book_at(4_000))

    checks = verifier.reference_received(book_at(1_000))

    assert [check.outcome for check in checks] == [
        ReferenceOutcome.NOT_COMPARABLE_OLDER_THAN_HISTORY
    ]


def test_discarding_the_book_makes_a_pending_reference_not_comparable() -> None:
    verifier = verifier_with_books(book_at(1_000))
    verifier.reference_received(book_at(2_000))

    checks = verifier.book_discarded()

    assert checks == (
        ReferenceCheck(ReferenceOutcome.NOT_COMPARABLE_BOOK_DISCARDED, book_at(2_000), None),
    )


def test_books_from_before_a_discard_are_never_compared() -> None:
    verifier = verifier_with_books(book_at(1_000))
    verifier.book_discarded()

    checks = verifier.reference_received(book_at(1_000))

    assert [check.outcome for check in checks] == [
        ReferenceOutcome.NOT_COMPARABLE_NO_MAINTAINED_BOOK
    ]

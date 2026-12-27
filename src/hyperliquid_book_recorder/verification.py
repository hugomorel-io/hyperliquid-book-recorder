from collections import deque
from dataclasses import dataclass
from enum import StrEnum

from hyperliquid_book_recorder.order_book import OrderBook


class InvariantViolation(StrEnum):
    BIDS_NOT_DESCENDING = "bids_not_descending"
    ASKS_NOT_ASCENDING = "asks_not_ascending"
    DUPLICATE_PRICE = "duplicate_price"
    NON_POSITIVE_SIZE = "non_positive_size"
    CROSSED = "crossed"
    TOO_MANY_LEVELS = "too_many_levels"


class ReferenceOutcome(StrEnum):
    MATCHED_AT_SAME_TIMESTAMP = "matched_at_same_timestamp"
    MATCHED_UNCHANGED_BOOK = "matched_unchanged_book"
    MISMATCHED_AT_SAME_TIMESTAMP = "mismatched_at_same_timestamp"
    MISMATCHED_UNCHANGED_BOOK = "mismatched_unchanged_book"
    NOT_COMPARABLE_NO_MAINTAINED_BOOK = "not_comparable_no_maintained_book"
    NOT_COMPARABLE_OLDER_THAN_HISTORY = "not_comparable_older_than_history"
    NOT_COMPARABLE_BOOK_DISCARDED = "not_comparable_book_discarded"


MATCHES = frozenset(
    {ReferenceOutcome.MATCHED_AT_SAME_TIMESTAMP, ReferenceOutcome.MATCHED_UNCHANGED_BOOK}
)
MISMATCHES = frozenset(
    {ReferenceOutcome.MISMATCHED_AT_SAME_TIMESTAMP, ReferenceOutcome.MISMATCHED_UNCHANGED_BOOK}
)


@dataclass(frozen=True, slots=True)
class ReferenceCheck:
    outcome: ReferenceOutcome
    reference_book: OrderBook
    maintained_book: OrderBook | None

    @property
    def is_mismatch(self) -> bool:
        return self.outcome in MISMATCHES


def find_invariant_violations(
    book: OrderBook, maximum_levels_per_side: int
) -> tuple[InvariantViolation, ...]:
    bid_prices = [level.price for level in book.bids]
    ask_prices = [level.price for level in book.asks]
    violated_by_invariant = {
        InvariantViolation.BIDS_NOT_DESCENDING: bid_prices != sorted(bid_prices, reverse=True),
        InvariantViolation.ASKS_NOT_ASCENDING: ask_prices != sorted(ask_prices),
        InvariantViolation.DUPLICATE_PRICE: len(set(bid_prices)) != len(bid_prices)
        or len(set(ask_prices)) != len(ask_prices),
        InvariantViolation.NON_POSITIVE_SIZE: any(
            level.size <= 0 for level in (*book.bids, *book.asks)
        ),
        InvariantViolation.CROSSED: bool(bid_prices and ask_prices)
        and max(bid_prices) >= min(ask_prices),
        InvariantViolation.TOO_MANY_LEVELS: max(len(book.bids), len(book.asks))
        > maximum_levels_per_side,
    }
    return tuple(
        invariant for invariant, is_violated in violated_by_invariant.items() if is_violated
    )


class ReferenceVerifier:
    def __init__(self, book_history_size: int) -> None:
        self._recent_books: deque[OrderBook] = deque(maxlen=book_history_size)
        self._pending_reference: OrderBook | None = None

    def book_updated(self, book: OrderBook) -> tuple[ReferenceCheck, ...]:
        checks = self._pending_reference_checks_decided_by(book)
        self._recent_books.append(book)
        return checks

    def reference_received(self, reference_book: OrderBook) -> tuple[ReferenceCheck, ...]:
        # The diff feed is silent while a book does not change. A reference still waiting for
        # its diff when the next reference arrives is therefore taken to describe an unchanged
        # book: no diff with its timestamp is expected any more.
        earlier_checks = self._pending_reference_checked_against_latest_book()
        if not self._recent_books:
            return (
                *earlier_checks,
                ReferenceCheck(
                    ReferenceOutcome.NOT_COMPARABLE_NO_MAINTAINED_BOOK, reference_book, None
                ),
            )
        if reference_book.exchange_time_ms > self._recent_books[-1].exchange_time_ms:
            self._pending_reference = reference_book
            return earlier_checks
        return (*earlier_checks, self._check_against_history(reference_book))

    def book_discarded(self) -> tuple[ReferenceCheck, ...]:
        pending_reference = self._pending_reference
        self._pending_reference = None
        self._recent_books.clear()
        if pending_reference is None:
            return ()
        return (
            ReferenceCheck(ReferenceOutcome.NOT_COMPARABLE_BOOK_DISCARDED, pending_reference, None),
        )

    def _pending_reference_checks_decided_by(
        self, new_book: OrderBook
    ) -> tuple[ReferenceCheck, ...]:
        pending_reference = self._pending_reference
        if (
            pending_reference is None
            or new_book.exchange_time_ms < pending_reference.exchange_time_ms
        ):
            return ()
        if new_book.exchange_time_ms == pending_reference.exchange_time_ms:
            self._pending_reference = None
            return (_same_timestamp_check(pending_reference, new_book),)
        return self._pending_reference_checked_against_latest_book()

    def _pending_reference_checked_against_latest_book(self) -> tuple[ReferenceCheck, ...]:
        pending_reference = self._pending_reference
        if pending_reference is None:
            return ()
        self._pending_reference = None
        return (_unchanged_book_check(pending_reference, self._recent_books[-1]),)

    def _check_against_history(self, reference_book: OrderBook) -> ReferenceCheck:
        book_in_effect = next(
            (
                book
                for book in reversed(self._recent_books)
                if book.exchange_time_ms <= reference_book.exchange_time_ms
            ),
            None,
        )
        if book_in_effect is None:
            return ReferenceCheck(
                ReferenceOutcome.NOT_COMPARABLE_OLDER_THAN_HISTORY, reference_book, None
            )
        if book_in_effect.exchange_time_ms == reference_book.exchange_time_ms:
            return _same_timestamp_check(reference_book, book_in_effect)
        return _unchanged_book_check(reference_book, book_in_effect)


def _same_timestamp_check(reference_book: OrderBook, maintained_book: OrderBook) -> ReferenceCheck:
    outcome = (
        ReferenceOutcome.MATCHED_AT_SAME_TIMESTAMP
        if _levels_are_equal(reference_book, maintained_book)
        else ReferenceOutcome.MISMATCHED_AT_SAME_TIMESTAMP
    )
    return ReferenceCheck(outcome, reference_book, maintained_book)


def _unchanged_book_check(reference_book: OrderBook, maintained_book: OrderBook) -> ReferenceCheck:
    outcome = (
        ReferenceOutcome.MATCHED_UNCHANGED_BOOK
        if _levels_are_equal(reference_book, maintained_book)
        else ReferenceOutcome.MISMATCHED_UNCHANGED_BOOK
    )
    return ReferenceCheck(outcome, reference_book, maintained_book)


def _levels_are_equal(reference_book: OrderBook, maintained_book: OrderBook) -> bool:
    return (
        reference_book.bids == maintained_book.bids and reference_book.asks == maintained_book.asks
    )

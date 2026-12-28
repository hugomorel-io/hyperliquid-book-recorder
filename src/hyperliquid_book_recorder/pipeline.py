from collections.abc import Mapping
from dataclasses import dataclass

from hyperliquid_book_recorder.clock import NANOSECONDS_PER_MILLISECOND, Clock
from hyperliquid_book_recorder.decoding import MessageDecoder
from hyperliquid_book_recorder.messages import (
    BookDiff,
    BookSnapshot,
    Channel,
    Coin,
    ErrorMessage,
    L2BookMessage,
    L2DiffMessage,
    L2SnapshotMessage,
    PongMessage,
    SubscriptionResponseMessage,
    TradesMessage,
)
from hyperliquid_book_recorder.order_book import (
    DiffApplied,
    OrderBook,
    RemovedIndexOutOfRange,
    StaleDiffIgnored,
    apply_diff,
    book_from_snapshot,
)
from hyperliquid_book_recorder.records import (
    ConnectionClosed,
    ConnectionOpened,
    FeedRecord,
    MessageReceived,
)
from hyperliquid_book_recorder.settings import VerificationSettings
from hyperliquid_book_recorder.statistics import (
    DiffHandling,
    DurationSamples,
    DurationSummary,
    FeedCounts,
    FeedStatistics,
    format_report,
)
from hyperliquid_book_recorder.verification import (
    InvariantViolation,
    ReferenceCheck,
    ReferenceVerifier,
    find_invariant_violations,
)


@dataclass(frozen=True, slots=True)
class ReferenceMismatch:
    coin: Coin
    check: ReferenceCheck


@dataclass(frozen=True, slots=True)
class InvariantsViolated:
    coin: Coin
    book: OrderBook
    violations: tuple[InvariantViolation, ...]


@dataclass(frozen=True, slots=True)
class InconsistentDiff:
    coin: Coin
    book: OrderBook
    diff: BookDiff
    rejection: RemovedIndexOutOfRange


type BookInvalidation = ReferenceMismatch | InvariantsViolated | InconsistentDiff


@dataclass(frozen=True, slots=True)
class ExchangeErrorReceived:
    description: str


type PipelineEvent = BookInvalidation | ExchangeErrorReceived


class _TrackedCoin:
    def __init__(self, book_history_size: int) -> None:
        self.book: OrderBook | None = None
        self.verifier = ReferenceVerifier(book_history_size)


class BookPipeline:
    def __init__(self, settings: VerificationSettings, decoder: MessageDecoder) -> None:
        self._settings = settings
        self._decoder = decoder
        self._tracked_coins: dict[Coin, _TrackedCoin] = {}
        self._statistics = FeedStatistics()

    def counts(self) -> FeedCounts:
        return self._statistics.counts()

    def exchange_to_local_delay(self) -> DurationSummary | None:
        return self._statistics.exchange_to_local_delay()

    @property
    def books(self) -> Mapping[Coin, OrderBook]:
        return {
            coin: tracked_coin.book
            for coin, tracked_coin in self._tracked_coins.items()
            if tracked_coin.book is not None
        }

    def process(self, record: FeedRecord) -> tuple[PipelineEvent, ...]:
        match record:
            case ConnectionOpened():
                self._statistics.connection_opened()
                self._discard_every_book()
                return ()
            case ConnectionClosed():
                self._discard_every_book()
                return ()
            case MessageReceived():
                return self._process_message(record)

    def _process_message(self, record: MessageReceived) -> tuple[PipelineEvent, ...]:
        match self._decoder.decode(record.raw_message):
            case L2SnapshotMessage(snapshot):
                self._statistics.message_received(Channel.L2)
                return self._restart_book(snapshot)
            case L2DiffMessage(diff):
                self._statistics.message_received(Channel.L2)
                return self._apply_diff(diff, record)
            case L2BookMessage(snapshot):
                self._statistics.message_received(Channel.L2_BOOK)
                return self._check_reference(snapshot)
            case TradesMessage(trades):
                self._statistics.message_received(Channel.TRADES)
                self._statistics.trades_received(len(trades))
            case SubscriptionResponseMessage():
                self._statistics.message_received(Channel.SUBSCRIPTION_RESPONSE)
            case PongMessage():
                self._statistics.message_received(Channel.PONG)
            case ErrorMessage(description):
                self._statistics.message_received(Channel.ERROR)
                return (ExchangeErrorReceived(description),)
        return ()

    def _restart_book(self, snapshot: BookSnapshot) -> tuple[PipelineEvent, ...]:
        self._statistics.l2_snapshot_received()
        self._discard_book(snapshot.coin)
        return self._accept_book(book_from_snapshot(snapshot))

    def _apply_diff(self, diff: BookDiff, record: MessageReceived) -> tuple[PipelineEvent, ...]:
        book = self._tracked(diff.coin).book
        if book is None:
            self._statistics.diff_handled(DiffHandling.IGNORED_WITHOUT_BOOK)
            return ()
        match apply_diff(book, diff):
            case StaleDiffIgnored():
                self._statistics.diff_handled(DiffHandling.STALE_IGNORED)
                return ()
            case RemovedIndexOutOfRange() as rejection:
                self._statistics.diff_handled(DiffHandling.REMOVED_INDEX_OUT_OF_RANGE)
                self._invalidate_book(diff.coin)
                return (InconsistentDiff(diff.coin, book, diff, rejection),)
            case DiffApplied(updated_book):
                self._statistics.diff_handled(DiffHandling.APPLIED)
                self._statistics.exchange_to_local_delay_measured(
                    record.received_at_ns - diff.exchange_time_ms * NANOSECONDS_PER_MILLISECOND
                )
                return self._accept_book(updated_book)

    def _accept_book(self, book: OrderBook) -> tuple[PipelineEvent, ...]:
        violations = find_invariant_violations(book, self._settings.maximum_levels_per_side)
        if violations:
            self._statistics.invariants_violated(violations)
            self._invalidate_book(book.coin)
            return (InvariantsViolated(book.coin, book, violations),)
        tracked_coin = self._tracked(book.coin)
        tracked_coin.book = book
        return self._invalidations_from(book.coin, tracked_coin.verifier.book_updated(book))

    def _check_reference(self, snapshot: BookSnapshot) -> tuple[PipelineEvent, ...]:
        checks = self._tracked(snapshot.coin).verifier.reference_received(
            book_from_snapshot(snapshot)
        )
        return self._invalidations_from(snapshot.coin, checks)

    def _invalidations_from(
        self, coin: Coin, checks: tuple[ReferenceCheck, ...]
    ) -> tuple[PipelineEvent, ...]:
        for check in checks:
            self._statistics.reference_checked(check.outcome)
        mismatches = tuple(ReferenceMismatch(coin, check) for check in checks if check.is_mismatch)
        if mismatches:
            self._invalidate_book(coin)
        return mismatches

    def _invalidate_book(self, coin: Coin) -> None:
        self._statistics.book_invalidated()
        self._discard_book(coin)

    def _discard_every_book(self) -> None:
        for coin in self._tracked_coins:
            self._discard_book(coin)

    def _discard_book(self, coin: Coin) -> None:
        tracked_coin = self._tracked(coin)
        tracked_coin.book = None
        for check in tracked_coin.verifier.book_discarded():
            self._statistics.reference_checked(check.outcome)

    def _tracked(self, coin: Coin) -> _TrackedCoin:
        if coin not in self._tracked_coins:
            self._tracked_coins[coin] = _TrackedCoin(self._settings.book_history_size)
        return self._tracked_coins[coin]


class TimedPipeline:
    def __init__(self, pipeline: BookPipeline, clock: Clock) -> None:
        self._pipeline = pipeline
        self._clock = clock
        self._processing_times = DurationSamples()

    @property
    def books(self) -> Mapping[Coin, OrderBook]:
        return self._pipeline.books

    def process(self, record: FeedRecord) -> tuple[PipelineEvent, ...]:
        started_at_ns = self._clock.monotonic_ns()
        events = self._pipeline.process(record)
        self._processing_times.add(self._clock.monotonic_ns() - started_at_ns)
        return events

    def counts(self) -> FeedCounts:
        return self._pipeline.counts()

    def exchange_to_local_delay(self) -> DurationSummary | None:
        return self._pipeline.exchange_to_local_delay()

    def report(self) -> str:
        return format_report(
            self._pipeline.counts(),
            self._pipeline.exchange_to_local_delay(),
            self._processing_times.summary(),
        )

    def processing_time(self) -> DurationSummary | None:
        return self._processing_times.summary()


def build_timed_pipeline(settings: VerificationSettings, clock: Clock) -> TimedPipeline:
    return TimedPipeline(BookPipeline(settings, MessageDecoder()), clock)

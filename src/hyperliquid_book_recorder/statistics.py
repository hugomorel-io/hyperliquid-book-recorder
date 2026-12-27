import math
from array import array
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from hyperliquid_book_recorder.clock import NANOSECONDS_PER_MICROSECOND, NANOSECONDS_PER_MILLISECOND
from hyperliquid_book_recorder.messages import Channel
from hyperliquid_book_recorder.verification import (
    MATCHES,
    MISMATCHES,
    InvariantViolation,
    ReferenceOutcome,
)

SIGNED_64_BIT_TYPECODE = "q"
MEDIAN_FRACTION = 0.5
NINETY_NINTH_PERCENTILE_FRACTION = 0.99
REPORT_LABEL_WIDTH = 44


class DiffHandling(StrEnum):
    APPLIED = "applied"
    STALE_IGNORED = "stale_ignored"
    IGNORED_WITHOUT_BOOK = "ignored_without_book"
    REMOVED_INDEX_OUT_OF_RANGE = "removed_index_out_of_range"


@dataclass(frozen=True, slots=True)
class DurationSummary:
    sample_count: int
    p50_ns: int
    p99_ns: int
    maximum_ns: int


@dataclass(frozen=True, slots=True)
class FeedCounts:
    connections_opened: int
    reconnects: int
    messages_by_channel: Mapping[Channel, int]
    l2_snapshots: int
    trades: int
    diffs_by_handling: Mapping[DiffHandling, int]
    references_by_outcome: Mapping[ReferenceOutcome, int]
    invariant_violations: Mapping[InvariantViolation, int]
    books_invalidated: int

    @property
    def messages(self) -> int:
        return sum(self.messages_by_channel.values())

    @property
    def matches(self) -> int:
        return sum(self.references_by_outcome.get(outcome, 0) for outcome in MATCHES)

    @property
    def mismatches(self) -> int:
        return sum(self.references_by_outcome.get(outcome, 0) for outcome in MISMATCHES)

    @property
    def uncompared_references(self) -> int:
        return sum(self.references_by_outcome.values()) - self.matches - self.mismatches


def percentile(sorted_samples: Sequence[int], fraction: float) -> int:
    nearest_rank = max(math.ceil(fraction * len(sorted_samples)), 1)
    return sorted_samples[nearest_rank - 1]


class DurationSamples:
    def __init__(self) -> None:
        self._samples_ns = array(SIGNED_64_BIT_TYPECODE)

    def add(self, duration_ns: int) -> None:
        self._samples_ns.append(duration_ns)

    def summary(self) -> DurationSummary | None:
        if not self._samples_ns:
            return None
        sorted_samples_ns = sorted(self._samples_ns)
        return DurationSummary(
            sample_count=len(sorted_samples_ns),
            p50_ns=percentile(sorted_samples_ns, MEDIAN_FRACTION),
            p99_ns=percentile(sorted_samples_ns, NINETY_NINTH_PERCENTILE_FRACTION),
            maximum_ns=sorted_samples_ns[-1],
        )


class FeedStatistics:
    def __init__(self) -> None:
        self._connections_opened = 0
        self._messages_by_channel: Counter[Channel] = Counter()
        self._l2_snapshots = 0
        self._trades = 0
        self._diffs_by_handling: Counter[DiffHandling] = Counter()
        self._references_by_outcome: Counter[ReferenceOutcome] = Counter()
        self._invariant_violations: Counter[InvariantViolation] = Counter()
        self._books_invalidated = 0
        self._exchange_to_local_delays = DurationSamples()

    def connection_opened(self) -> None:
        self._connections_opened += 1

    def message_received(self, channel: Channel) -> None:
        self._messages_by_channel[channel] += 1

    def l2_snapshot_received(self) -> None:
        self._l2_snapshots += 1

    def trades_received(self, trade_count: int) -> None:
        self._trades += trade_count

    def diff_handled(self, handling: DiffHandling) -> None:
        self._diffs_by_handling[handling] += 1

    def reference_checked(self, outcome: ReferenceOutcome) -> None:
        self._references_by_outcome[outcome] += 1

    def invariants_violated(self, violations: Sequence[InvariantViolation]) -> None:
        self._invariant_violations.update(violations)

    def book_invalidated(self) -> None:
        self._books_invalidated += 1

    def exchange_to_local_delay_measured(self, delay_ns: int) -> None:
        self._exchange_to_local_delays.add(delay_ns)

    def counts(self) -> FeedCounts:
        return FeedCounts(
            connections_opened=self._connections_opened,
            reconnects=max(self._connections_opened - 1, 0),
            messages_by_channel=dict(self._messages_by_channel),
            l2_snapshots=self._l2_snapshots,
            trades=self._trades,
            diffs_by_handling=dict(self._diffs_by_handling),
            references_by_outcome=dict(self._references_by_outcome),
            invariant_violations=dict(self._invariant_violations),
            books_invalidated=self._books_invalidated,
        )

    def exchange_to_local_delay(self) -> DurationSummary | None:
        return self._exchange_to_local_delays.summary()


def format_status(feed: FeedCounts) -> str:
    return (
        f"messages {feed.messages}, reconnects {feed.reconnects}, matches {feed.matches}, "
        f"mismatches {feed.mismatches}, not compared {feed.uncompared_references}, "
        f"books invalidated {feed.books_invalidated}"
    )


def format_report(
    feed: FeedCounts,
    exchange_to_local_delay: DurationSummary | None,
    processing_time: DurationSummary | None,
) -> str:
    lines = [
        _count_line("connections opened", feed.connections_opened),
        _count_line("reconnects", feed.reconnects),
        "messages by channel",
        *(
            _count_line(f"  {channel}", feed.messages_by_channel.get(channel, 0))
            for channel in Channel
        ),
        _count_line("l2 snapshots", feed.l2_snapshots),
        _count_line("trades", feed.trades),
        "l2 diffs",
        *(
            _count_line(f"  {handling}", feed.diffs_by_handling.get(handling, 0))
            for handling in DiffHandling
        ),
        "reference snapshots (l2Book)",
        _count_line("  matches", feed.matches),
        _count_line("  mismatches", feed.mismatches),
        _count_line("  not compared", feed.uncompared_references),
        "reference snapshots by outcome",
        *(
            _count_line(f"  {outcome}", feed.references_by_outcome.get(outcome, 0))
            for outcome in ReferenceOutcome
        ),
        "book invariant violations",
        *(
            _count_line(f"  {violation}", feed.invariant_violations.get(violation, 0))
            for violation in InvariantViolation
        ),
        _count_line("books invalidated", feed.books_invalidated),
        "exchange-to-local delay of applied l2 diffs (depends on clock synchronisation)",
        _duration_line(exchange_to_local_delay, NANOSECONDS_PER_MILLISECOND, "ms"),
        "processing time per record (monotonic clock, machine dependent)",
        _duration_line(processing_time, NANOSECONDS_PER_MICROSECOND, "us"),
    ]
    return "\n".join(lines)


def _count_line(label: str, count: int) -> str:
    return f"{label:<{REPORT_LABEL_WIDTH}}{count}"


def _duration_line(summary: DurationSummary | None, nanoseconds_per_unit: int, unit: str) -> str:
    if summary is None:
        return "  no samples"
    return (
        f"  samples {summary.sample_count}"
        f", p50 {summary.p50_ns / nanoseconds_per_unit:.1f} {unit}"
        f", p99 {summary.p99_ns / nanoseconds_per_unit:.1f} {unit}"
        f", max {summary.maximum_ns / nanoseconds_per_unit:.1f} {unit}"
    )

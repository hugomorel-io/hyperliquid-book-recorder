from hyperliquid_book_recorder.messages import Channel
from hyperliquid_book_recorder.statistics import (
    DiffHandling,
    DurationSamples,
    DurationSummary,
    FeedStatistics,
    format_report,
    format_status,
    percentile,
)
from hyperliquid_book_recorder.verification import InvariantViolation, ReferenceOutcome


def test_percentile_is_the_nearest_rank_sample() -> None:
    one_to_hundred = list(range(1, 101))

    assert percentile(one_to_hundred, 0.5) == 50
    assert percentile(one_to_hundred, 0.99) == 99
    assert percentile([7], 0.99) == 7
    assert percentile([1, 2, 3], 0.5) == 2


def test_duration_summary_reports_count_median_99th_percentile_and_maximum() -> None:
    samples = DurationSamples()
    for duration_ns in (*range(200, 0, -1), 10_000):
        samples.add(duration_ns)

    assert samples.summary() == DurationSummary(
        sample_count=201, p50_ns=101, p99_ns=199, maximum_ns=10_000
    )


def test_duration_summary_is_absent_without_samples() -> None:
    assert DurationSamples().summary() is None


def test_summary_counts_what_was_reported() -> None:
    statistics = FeedStatistics()
    for _ in range(3):
        statistics.connection_opened()
    statistics.message_received(Channel.L2)
    statistics.message_received(Channel.L2)
    statistics.message_received(Channel.TRADES)
    statistics.l2_snapshot_received()
    statistics.trades_received(30)
    statistics.diff_handled(DiffHandling.APPLIED)
    statistics.reference_checked(ReferenceOutcome.MATCHED_AT_SAME_TIMESTAMP)
    statistics.reference_checked(ReferenceOutcome.MISMATCHED_UNCHANGED_BOOK)
    statistics.invariants_violated([InvariantViolation.CROSSED, InvariantViolation.CROSSED])
    statistics.book_invalidated()
    statistics.exchange_to_local_delay_measured(250_000_000)

    summary = statistics.counts()

    assert summary.connections_opened == 3
    assert summary.reconnects == 2
    assert summary.messages_by_channel == {Channel.L2: 2, Channel.TRADES: 1}
    assert summary.l2_snapshots == 1
    assert summary.trades == 30
    assert summary.diffs_by_handling == {DiffHandling.APPLIED: 1}
    assert summary.references_by_outcome == {
        ReferenceOutcome.MATCHED_AT_SAME_TIMESTAMP: 1,
        ReferenceOutcome.MISMATCHED_UNCHANGED_BOOK: 1,
    }
    assert summary.invariant_violations == {InvariantViolation.CROSSED: 2}
    assert summary.books_invalidated == 1
    assert statistics.exchange_to_local_delay() == DurationSummary(
        sample_count=1, p50_ns=250_000_000, p99_ns=250_000_000, maximum_ns=250_000_000
    )


def test_recorder_that_never_connected_has_no_reconnects() -> None:
    assert FeedStatistics().counts().reconnects == 0


def test_report_never_counts_an_uncompared_reference_as_a_match() -> None:
    statistics = FeedStatistics()
    for outcome, count in {
        ReferenceOutcome.MATCHED_AT_SAME_TIMESTAMP: 5,
        ReferenceOutcome.MATCHED_UNCHANGED_BOOK: 3,
        ReferenceOutcome.MISMATCHED_AT_SAME_TIMESTAMP: 2,
        ReferenceOutcome.NOT_COMPARABLE_NO_MAINTAINED_BOOK: 4,
        ReferenceOutcome.NOT_COMPARABLE_OLDER_THAN_HISTORY: 1,
        ReferenceOutcome.NOT_COMPARABLE_BOOK_DISCARDED: 1,
    }.items():
        for _ in range(count):
            statistics.reference_checked(outcome)

    report_lines = [
        line.split() for line in format_report(statistics.counts(), None, None).splitlines()
    ]

    assert ["matches", "8"] in report_lines
    assert ["mismatches", "2"] in report_lines
    assert ["not", "compared", "6"] in report_lines


def test_status_line_keeps_uncompared_references_apart_from_matches() -> None:
    statistics = FeedStatistics()
    statistics.connection_opened()
    statistics.connection_opened()
    statistics.message_received(Channel.L2_BOOK)
    statistics.message_received(Channel.L2_BOOK)
    statistics.message_received(Channel.L2_BOOK)
    statistics.reference_checked(ReferenceOutcome.MATCHED_UNCHANGED_BOOK)
    statistics.reference_checked(ReferenceOutcome.MISMATCHED_AT_SAME_TIMESTAMP)
    statistics.reference_checked(ReferenceOutcome.NOT_COMPARABLE_NO_MAINTAINED_BOOK)
    statistics.book_invalidated()

    assert format_status(statistics.counts()) == (
        "messages 3, reconnects 1, matches 1, mismatches 1, not compared 1, books invalidated 1"
    )


def test_report_states_that_delay_depends_on_clock_synchronisation() -> None:
    statistics = FeedStatistics()
    statistics.exchange_to_local_delay_measured(388_000_000)
    processing_time = DurationSummary(
        sample_count=4, p50_ns=21_500, p99_ns=90_000, maximum_ns=95_000
    )

    report = format_report(
        statistics.counts(), statistics.exchange_to_local_delay(), processing_time
    )

    assert "depends on clock synchronisation" in report
    assert "samples 1, p50 388.0 ms, p99 388.0 ms, max 388.0 ms" in report
    assert "samples 4, p50 21.5 us, p99 90.0 us, max 95.0 us" in report

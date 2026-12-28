import itertools
from pathlib import Path

import pytest
from captured_messages import (
    FIRST_RECEIVE_TIME_NS,
    connection_records,
    load_raw_messages,
)
from fakes import ScriptedMonotonicClock

from hyperliquid_book_recorder.clock import NANOSECONDS_PER_SECOND
from hyperliquid_book_recorder.messages import Coin
from hyperliquid_book_recorder.pipeline import ReferenceMismatch, build_timed_pipeline
from hyperliquid_book_recorder.records import InstrumentResolved, Record
from hyperliquid_book_recorder.replay import (
    NoRecordingFilesError,
    ReplayResult,
    format_replay_result,
    replay_recording,
)
from hyperliquid_book_recorder.settings import StorageSettings, VerificationSettings
from hyperliquid_book_recorder.statistics import DiffHandling, DurationSummary
from hyperliquid_book_recorder.storage import RecordingWriter, recording_file_paths

BTC = load_raw_messages("btc_first_messages.jsonl")
THIN_BOOK = load_raw_messages("thin_book.jsonl")
PURR_USDC = load_raw_messages("purr_usdc_stale_diff_after_snapshot.jsonl")
THIN_BOOK_FIRST_DIFF = 3
THIN_BOOK_WITH_A_CORRUPTED_DIFF = (
    *THIN_BOOK[:THIN_BOOK_FIRST_DIFF],
    THIN_BOOK[THIN_BOOK_FIRST_DIFF].replace('"s":"144.0"', '"s":"145.0"'),
    *THIN_BOOK[THIN_BOOK_FIRST_DIFF + 1 :],
)
ONE_HOUR_SECONDS = 3600.0
RECORDED_INSTRUMENTS = (
    InstrumentResolved("PERP:BTC/USDC", "PERP:BTC/USDC", Coin("BTC"), FIRST_RECEIVE_TIME_NS),
    InstrumentResolved("SPOT:BTC/USDC", "SPOT:UBTC/USDC", Coin("@142"), FIRST_RECEIVE_TIME_NS),
)
SECONDS_BETWEEN_CONNECTIONS = 10
PROCESSING_TIME_OF_EVERY_RECORD_NS = 250
RECORDS_PER_FLUSH = 4


def session(*connections: tuple[str, ...]) -> tuple[Record, ...]:
    return tuple(
        record
        for position, raw_messages in enumerate(connections)
        for record in connection_records(
            raw_messages,
            connection_id=position + 1,
            opened_at_ns=FIRST_RECEIVE_TIME_NS
            + position * SECONDS_BETWEEN_CONNECTIONS * NANOSECONDS_PER_SECOND,
        )
    )


def write_recording(
    directory: Path,
    records: tuple[Record, ...],
    rotation_period_seconds: float = ONE_HOUR_SECONDS,
    file_header: tuple[Record, ...] = (),
) -> None:
    settings = StorageSettings(str(directory), rotation_period_seconds, compression_level=3)
    with RecordingWriter(settings, file_header) as writer:
        for flushed_together in itertools.batched(records, RECORDS_PER_FLUSH, strict=False):
            writer.write(flushed_together)


def replay(directory: Path) -> ReplayResult:
    clock = ScriptedMonotonicClock(itertools.count(0, PROCESSING_TIME_OF_EVERY_RECORD_NS))
    settings = VerificationSettings(book_history_size=64, maximum_levels_per_side=20)
    return replay_recording(directory, build_timed_pipeline(settings, clock))


def test_replaying_the_same_recording_twice_gives_identical_books_and_statistics(
    tmp_path: Path,
) -> None:
    recording_without_a_final_close = session(BTC, THIN_BOOK_WITH_A_CORRUPTED_DIFF, PURR_USDC)[:-1]
    write_recording(tmp_path, recording_without_a_final_close)

    first_result = replay(tmp_path)
    second_result = replay(tmp_path)

    assert first_result == second_result
    assert set(first_result.final_books) == {Coin("PURR/USDC")}
    assert first_result.book_state_count == 55
    assert first_result.counts.reconnects == 2
    assert first_result.counts.mismatches == 1
    assert first_result.processing_time == DurationSummary(
        sample_count=len(recording_without_a_final_close),
        p50_ns=PROCESSING_TIME_OF_EVERY_RECORD_NS,
        p99_ns=PROCESSING_TIME_OF_EVERY_RECORD_NS,
        maximum_ns=PROCESSING_TIME_OF_EVERY_RECORD_NS,
    )


def test_replay_discards_books_at_the_recorded_connection_boundaries(tmp_path: Path) -> None:
    diffs_without_a_snapshot = THIN_BOOK[THIN_BOOK_FIRST_DIFF : THIN_BOOK_FIRST_DIFF + 2]
    write_recording(tmp_path, session(THIN_BOOK[:THIN_BOOK_FIRST_DIFF], diffs_without_a_snapshot))

    result = replay(tmp_path)

    assert result.counts.diffs_by_handling == {DiffHandling.IGNORED_WITHOUT_BOOK: 2}
    assert result.final_books == {}
    assert result.book_state_count == 1


def test_recording_split_over_rotated_files_replays_like_a_single_file(tmp_path: Path) -> None:
    records = session(BTC, THIN_BOOK, PURR_USDC)
    write_recording(tmp_path / "single", records)
    write_recording(
        tmp_path / "rotated", records, rotation_period_seconds=SECONDS_BETWEEN_CONNECTIONS
    )

    single_file_result = replay(tmp_path / "single")
    rotated_result = replay(tmp_path / "rotated")

    assert [replayed_file.record_count for replayed_file in rotated_result.files] == [
        len(BTC) + 2,
        len(THIN_BOOK) + 2,
        len(PURR_USDC) + 2,
    ]
    assert len(single_file_result.files) == 1
    assert rotated_result.counts == single_file_result.counts
    assert rotated_result.book_states_sha256 == single_file_result.book_states_sha256
    assert rotated_result.exchange_to_local_delay == single_file_result.exchange_to_local_delay


def test_recording_cut_short_by_a_crash_is_replayed_up_to_its_last_complete_record(
    tmp_path: Path,
) -> None:
    write_recording(tmp_path, session(THIN_BOOK))
    (path,) = recording_file_paths(tmp_path)
    complete_file = path.read_bytes()
    path.write_bytes(complete_file[: len(complete_file) // 2])

    result = replay(tmp_path)

    (replayed_file,) = result.files
    assert not replayed_file.ended_cleanly
    assert 0 < replayed_file.record_count < len(THIN_BOOK) + 2
    assert result.counts.messages == replayed_file.record_count - 1
    assert result.counts.mismatches == 0


def test_corrupted_diff_in_a_recording_is_reported_with_both_books(tmp_path: Path) -> None:
    write_recording(tmp_path, session(THIN_BOOK_WITH_A_CORRUPTED_DIFF))

    result = replay(tmp_path)

    (mismatch,) = result.events
    assert isinstance(mismatch, ReferenceMismatch)
    assert mismatch.check.maintained_book != mismatch.check.reference_book
    assert result.counts.books_invalidated == 1


def test_a_single_changed_size_changes_the_digest_of_book_states(tmp_path: Path) -> None:
    messages_before_the_next_reference = THIN_BOOK_FIRST_DIFF + 2
    write_recording(tmp_path / "original", session(THIN_BOOK[:messages_before_the_next_reference]))
    write_recording(
        tmp_path / "corrupted",
        session(THIN_BOOK_WITH_A_CORRUPTED_DIFF[:messages_before_the_next_reference]),
    )

    original_result = replay(tmp_path / "original")
    corrupted_result = replay(tmp_path / "corrupted")

    assert original_result.book_state_count == corrupted_result.book_state_count == 3
    assert original_result.counts == corrupted_result.counts
    assert original_result.book_states_sha256 != corrupted_result.book_states_sha256


def test_directory_without_recording_files_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(NoRecordingFilesError, match="no recording files"):
        replay(tmp_path)


def test_report_lists_files_marks_a_cut_file_and_shows_each_invalidation(tmp_path: Path) -> None:
    write_recording(tmp_path, session(THIN_BOOK_WITH_A_CORRUPTED_DIFF))
    (path,) = recording_file_paths(tmp_path)
    bytes_without_the_end_of_the_zstd_frame = path.read_bytes()[:-1]
    path.write_bytes(bytes_without_the_end_of_the_zstd_frame)

    result = replay(tmp_path)
    report_lines = format_replay_result(result).splitlines()

    assert f"  {path.name}: {len(THIN_BOOK) + 2} records, cut short before a clean close" in (
        report_lines
    )
    assert f"sha256 of every book state in order: {result.book_states_sha256}" in report_lines
    assert "book invalidations and exchange errors: 1" in report_lines
    assert any(line.startswith('  {"coin":"@255","check":{"outcome":') for line in report_lines)
    assert "  mismatches                                1" in report_lines


def test_instruments_repeated_at_the_start_of_every_file_are_reported_once(tmp_path: Path) -> None:
    write_recording(
        tmp_path,
        session(BTC, THIN_BOOK),
        rotation_period_seconds=SECONDS_BETWEEN_CONNECTIONS,
        file_header=RECORDED_INSTRUMENTS,
    )

    result = replay(tmp_path)

    assert len(result.files) == 2
    assert result.instruments == RECORDED_INSTRUMENTS


def test_recorded_instruments_change_nothing_in_the_books_and_statistics(tmp_path: Path) -> None:
    records = session(BTC, THIN_BOOK)
    write_recording(tmp_path / "plain", records)
    write_recording(tmp_path / "with_instruments", records, file_header=RECORDED_INSTRUMENTS)

    plain_result = replay(tmp_path / "plain")
    result_with_instruments = replay(tmp_path / "with_instruments")

    assert result_with_instruments.counts == plain_result.counts
    assert result_with_instruments.book_states_sha256 == plain_result.book_states_sha256
    assert result_with_instruments.processing_time == plain_result.processing_time


def test_report_names_each_instrument_with_its_exchange_identifier(tmp_path: Path) -> None:
    write_recording(tmp_path, session(BTC), file_header=RECORDED_INSTRUMENTS)

    report_lines = format_replay_result(replay(tmp_path)).splitlines()

    assert report_lines[2:5] == [
        "instruments",
        "  PERP:BTC/USDC: PERP:BTC/USDC on the exchange, coin BTC",
        "  SPOT:BTC/USDC: SPOT:UBTC/USDC on the exchange, coin @142",
    ]


def test_report_says_so_when_a_recording_names_no_instrument(tmp_path: Path) -> None:
    write_recording(tmp_path, session(BTC))

    assert "instruments: none recorded" in format_replay_result(replay(tmp_path)).splitlines()

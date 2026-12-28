import hashlib
from compression import zstd
from pathlib import Path

import pytest
from captured_messages import load_raw_messages, message_records

from hyperliquid_book_recorder.clock import NANOSECONDS_PER_SECOND, WallTimeNanoseconds
from hyperliquid_book_recorder.messages import Coin
from hyperliquid_book_recorder.records import (
    ConnectionClosed,
    ConnectionId,
    ConnectionOpened,
    InstrumentResolved,
    MessageReceived,
    Record,
)
from hyperliquid_book_recorder.settings import StorageSettings
from hyperliquid_book_recorder.storage import (
    CorruptRecordingError,
    RecordingWriter,
    read_recording_file,
    recording_file_paths,
)

FIRST_RECORD_TIME_NS = WallTimeNanoseconds(1_798_390_631_340_979_000)
FIRST_RECORD_FILE_NAME = "recording-20261227T165711Z.jsonl.zst"
ROTATION_PERIOD_SECONDS = 60.0
CONNECTION_ID = ConnectionId(1)
SPOT_BITCOIN_RESOLVED = InstrumentResolved(
    instrument="SPOT:BTC/USDC",
    exchange_instrument="SPOT:UBTC/USDC",
    exchange_coin=Coin("@142"),
    resolved_at_ns=FIRST_RECORD_TIME_NS,
)


def storage_settings(directory: Path) -> StorageSettings:
    return StorageSettings(
        directory=str(directory),
        rotation_period_seconds=ROTATION_PERIOD_SECONDS,
        compression_level=3,
    )


def seconds_after_first_record(seconds: float) -> WallTimeNanoseconds:
    return WallTimeNanoseconds(FIRST_RECORD_TIME_NS + int(seconds * NANOSECONDS_PER_SECOND))


def fixture_records(
    fixture_name: str, first_received_at_ns: WallTimeNanoseconds = FIRST_RECORD_TIME_NS
) -> tuple[Record, ...]:
    return message_records(
        load_raw_messages(fixture_name), first_received_at_ns=first_received_at_ns
    )


def only_recording_path(directory: Path) -> Path:
    (path,) = recording_file_paths(directory)
    return path


def test_written_records_are_read_back_unchanged(tmp_path: Path) -> None:
    records: tuple[Record, ...] = (
        ConnectionOpened(CONNECTION_ID, FIRST_RECORD_TIME_NS),
        *fixture_records("btc_first_messages.jsonl"),
        MessageReceived(CONNECTION_ID, seconds_after_first_record(1), 'line\nbreak "quoted" é'),
        ConnectionClosed(CONNECTION_ID, seconds_after_first_record(2), "ConnectionClosedError()"),
    )

    with RecordingWriter(storage_settings(tmp_path)) as writer:
        writer.write(records)

    contents = read_recording_file(only_recording_path(tmp_path))
    assert contents.records == records
    assert contents.ended_cleanly


def test_recording_file_is_named_after_the_utc_time_of_its_first_record(tmp_path: Path) -> None:
    with RecordingWriter(storage_settings(tmp_path)) as writer:
        writer.write(fixture_records("thin_book.jsonl"))

    assert only_recording_path(tmp_path).name == FIRST_RECORD_FILE_NAME


def test_recording_directory_is_created_when_missing(tmp_path: Path) -> None:
    directory = tmp_path / "nested" / "recordings"

    with RecordingWriter(storage_settings(directory)) as writer:
        writer.write(fixture_records("thin_book.jsonl"))

    assert len(recording_file_paths(directory)) == 1


def test_new_file_starts_once_the_rotation_period_has_elapsed(tmp_path: Path) -> None:
    records_by_second = {
        seconds: MessageReceived(CONNECTION_ID, seconds_after_first_record(seconds), "{}")
        for seconds in (0, 59.9, 60, 119.9, 120)
    }

    with RecordingWriter(storage_settings(tmp_path)) as writer:
        writer.write(records_by_second.values())

    first_file, second_file, third_file = (
        read_recording_file(path) for path in recording_file_paths(tmp_path)
    )
    assert first_file.records == (records_by_second[0], records_by_second[59.9])
    assert second_file.records == (records_by_second[60], records_by_second[119.9])
    assert third_file.records == (records_by_second[120],)
    assert first_file.ended_cleanly
    assert second_file.ended_cleanly
    assert third_file.ended_cleanly


def test_file_header_opens_every_file_including_those_started_by_a_rotation(
    tmp_path: Path,
) -> None:
    first_message, message_after_rotation = (
        MessageReceived(CONNECTION_ID, seconds_after_first_record(seconds), "{}")
        for seconds in (0, 60)
    )

    with RecordingWriter(storage_settings(tmp_path), [SPOT_BITCOIN_RESOLVED]) as writer:
        writer.write([first_message, message_after_rotation])

    first_file, second_file = (read_recording_file(path) for path in recording_file_paths(tmp_path))
    assert first_file.records == (SPOT_BITCOIN_RESOLVED, first_message)
    assert second_file.records == (SPOT_BITCOIN_RESOLVED, message_after_rotation)


def test_no_file_is_created_for_a_header_alone(tmp_path: Path) -> None:
    with RecordingWriter(storage_settings(tmp_path), [SPOT_BITCOIN_RESOLVED]):
        pass

    assert recording_file_paths(tmp_path) == ()


def test_flushed_records_are_readable_before_the_file_is_closed(tmp_path: Path) -> None:
    records = fixture_records("thin_book.jsonl")

    with RecordingWriter(storage_settings(tmp_path)) as writer:
        writer.write(records)
        contents_before_close = read_recording_file(only_recording_path(tmp_path))

    assert contents_before_close.records == records
    assert not contents_before_close.ended_cleanly


def test_truncated_final_file_keeps_every_record_up_to_the_last_complete_flush(
    tmp_path: Path,
) -> None:
    first_batch = fixture_records("thin_book.jsonl")
    second_batch = fixture_records("empty_books.jsonl", seconds_after_first_record(1))
    third_batch = fixture_records("btc_first_messages.jsonl", seconds_after_first_record(2))
    with RecordingWriter(storage_settings(tmp_path)) as writer:
        writer.write(first_batch)
        writer.write(second_batch)
        path = only_recording_path(tmp_path)
        size_after_second_flush = path.stat().st_size
        writer.write(third_batch)
        size_after_third_flush = path.stat().st_size
    size_in_the_middle_of_the_third_batch = (size_after_second_flush + size_after_third_flush) // 2

    path.write_bytes(path.read_bytes()[:size_in_the_middle_of_the_third_batch])

    contents = read_recording_file(path)
    assert contents.records == first_batch + second_batch
    assert not contents.ended_cleanly


def test_record_cut_in_half_by_a_crash_is_dropped(tmp_path: Path) -> None:
    incompressible_message = b"".join(
        hashlib.sha256(str(block_number).encode()).digest() for block_number in range(10_000)
    ).hex()
    with RecordingWriter(storage_settings(tmp_path)) as writer:
        writer.write([MessageReceived(CONNECTION_ID, FIRST_RECORD_TIME_NS, incompressible_message)])
    path = only_recording_path(tmp_path)
    first_half_of_the_file = path.read_bytes()[: path.stat().st_size // 2]
    assert zstd.ZstdDecompressor().decompress(first_half_of_the_file)

    path.write_bytes(first_half_of_the_file)

    contents = read_recording_file(path)
    assert contents.records == ()
    assert not contents.ended_cleanly


def test_earlier_files_stay_readable_when_the_final_file_is_truncated(tmp_path: Path) -> None:
    first_file_records = fixture_records("thin_book.jsonl")
    second_file_records = fixture_records(
        "btc_first_messages.jsonl", seconds_after_first_record(ROTATION_PERIOD_SECONDS)
    )
    with RecordingWriter(storage_settings(tmp_path)) as writer:
        writer.write(first_file_records + second_file_records)
    first_path, second_path = recording_file_paths(tmp_path)

    second_path.write_bytes(second_path.read_bytes()[:10])

    assert read_recording_file(first_path).records == first_file_records
    assert read_recording_file(first_path).ended_cleanly
    assert read_recording_file(second_path).records == ()
    assert not read_recording_file(second_path).ended_cleanly


def test_empty_file_left_by_a_crash_reads_as_no_records(tmp_path: Path) -> None:
    path = tmp_path / FIRST_RECORD_FILE_NAME
    path.write_bytes(b"")

    contents = read_recording_file(path)

    assert contents.records == ()
    assert not contents.ended_cleanly


def test_existing_recording_file_is_never_overwritten(tmp_path: Path) -> None:
    records = fixture_records("thin_book.jsonl")
    with RecordingWriter(storage_settings(tmp_path)) as writer:
        writer.write(records)

    with RecordingWriter(storage_settings(tmp_path)) as writer, pytest.raises(FileExistsError):
        writer.write(records)

    assert read_recording_file(only_recording_path(tmp_path)).records == records


def test_corrupted_file_fails_loudly(tmp_path: Path) -> None:
    with RecordingWriter(storage_settings(tmp_path)) as writer:
        writer.write(fixture_records("btc_first_messages.jsonl"))
    path = only_recording_path(tmp_path)
    recorded = bytearray(path.read_bytes())
    middle = len(recorded) // 2
    recorded[middle : middle + 64] = bytes(64)

    path.write_bytes(recorded)

    with pytest.raises(zstd.ZstdError):
        read_recording_file(path)


def test_data_after_the_end_of_a_closed_file_fails_loudly(tmp_path: Path) -> None:
    with RecordingWriter(storage_settings(tmp_path)) as writer:
        writer.write(fixture_records("thin_book.jsonl"))
    path = only_recording_path(tmp_path)

    path.write_bytes(path.read_bytes() + b"unexpected")

    with pytest.raises(CorruptRecordingError):
        read_recording_file(path)

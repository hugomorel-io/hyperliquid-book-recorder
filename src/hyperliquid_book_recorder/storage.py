import os
from collections.abc import Iterable, Sequence
from compression import zstd
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

import msgspec

from hyperliquid_book_recorder.clock import NANOSECONDS_PER_SECOND, WallTimeNanoseconds
from hyperliquid_book_recorder.records import (
    ConnectionClosed,
    ConnectionOpened,
    InstrumentResolved,
    MessageReceived,
    Record,
    local_time_ns,
)
from hyperliquid_book_recorder.settings import StorageSettings

RECORD_SEPARATOR = b"\n"
RECORDING_FILE_PREFIX = "recording-"
RECORDING_FILE_SUFFIX = ".jsonl.zst"
RECORDING_FILE_TIME_FORMAT = "%Y%m%dT%H%M%SZ"


class CorruptRecordingError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RecordingFileContents:
    records: tuple[Record, ...]
    ended_cleanly: bool


class _OpenRecordingFile:
    def __init__(
        self, path: Path, compression_level: int, first_record_time_ns: WallTimeNanoseconds
    ) -> None:
        self.first_record_time_ns = first_record_time_ns
        self._resources = ExitStack()
        self._file = self._resources.enter_context(path.open("xb"))
        self._compressor = zstd.ZstdCompressor(level=compression_level)

    def append(self, encoded_record: bytes) -> None:
        self._file.write(self._compressor.compress(encoded_record))

    def flush_to_disk(self) -> None:
        self._write_through(self._compressor.flush(zstd.ZstdCompressor.FLUSH_BLOCK))

    def close(self) -> None:
        self._write_through(self._compressor.flush(zstd.ZstdCompressor.FLUSH_FRAME))
        self._resources.close()

    def _write_through(self, compressed_records: bytes) -> None:
        self._file.write(compressed_records)
        self._file.flush()
        os.fsync(self._file.fileno())


class RecordingWriter:
    def __init__(self, settings: StorageSettings, file_header: Sequence[Record] = ()) -> None:
        self._directory = Path(settings.directory)
        self._rotation_period_ns = int(settings.rotation_period_seconds * NANOSECONDS_PER_SECOND)
        self._compression_level = settings.compression_level
        self._encoder = msgspec.json.Encoder()
        self._encoded_file_header = [self._encoded(record) for record in file_header]
        self._current_file: _OpenRecordingFile | None = None

    def __enter__(self) -> Self:
        self._directory.mkdir(parents=True, exist_ok=True)
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._close_current_file()

    def write(self, records: Iterable[Record]) -> None:
        for record in records:
            self._file_for(local_time_ns(record)).append(self._encoded(record))
        if self._current_file is not None:
            self._current_file.flush_to_disk()

    def _file_for(self, record_time_ns: WallTimeNanoseconds) -> _OpenRecordingFile:
        current_file = self._current_file
        if (
            current_file is not None
            and record_time_ns - current_file.first_record_time_ns < self._rotation_period_ns
        ):
            return current_file
        self._close_current_file()
        self._current_file = _OpenRecordingFile(
            self._directory / recording_file_name(record_time_ns),
            self._compression_level,
            record_time_ns,
        )
        # The header opens every file, not only the first: after a rotation each file still
        # says on its own which instruments it holds.
        for encoded_record in self._encoded_file_header:
            self._current_file.append(encoded_record)
        return self._current_file

    def _encoded(self, record: Record) -> bytes:
        return self._encoder.encode(record) + RECORD_SEPARATOR

    def _close_current_file(self) -> None:
        if self._current_file is not None:
            self._current_file.close()
            self._current_file = None


def recording_file_name(first_record_time_ns: WallTimeNanoseconds) -> str:
    first_record_time = datetime.fromtimestamp(first_record_time_ns // NANOSECONDS_PER_SECOND, UTC)
    return (
        RECORDING_FILE_PREFIX
        + first_record_time.strftime(RECORDING_FILE_TIME_FORMAT)
        + RECORDING_FILE_SUFFIX
    )


def recording_file_paths(directory: Path) -> tuple[Path, ...]:
    return tuple(sorted(directory.glob(f"{RECORDING_FILE_PREFIX}*{RECORDING_FILE_SUFFIX}")))


def read_recording_file(path: Path) -> RecordingFileContents:
    # A file cut short by a crash never reaches the end of its zstd frame. Everything up to the
    # last flush still decompresses, and only a record cut in half is dropped.
    decompressor = zstd.ZstdDecompressor()
    decompressed_records = decompressor.decompress(path.read_bytes())
    complete_lines, _, unterminated_line = decompressed_records.rpartition(RECORD_SEPARATOR)
    if decompressor.eof and (unterminated_line or decompressor.unused_data):
        raise CorruptRecordingError(f"{path} has data after its last complete record")
    record_decoder: msgspec.json.Decoder[Record] = msgspec.json.Decoder(
        ConnectionOpened | MessageReceived | ConnectionClosed | InstrumentResolved
    )
    return RecordingFileContents(
        records=tuple(record_decoder.decode(line) for line in complete_lines.splitlines()),
        ended_cleanly=decompressor.eof,
    )

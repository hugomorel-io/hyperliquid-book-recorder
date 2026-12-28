import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import msgspec

from hyperliquid_book_recorder.messages import Coin
from hyperliquid_book_recorder.order_book import OrderBook
from hyperliquid_book_recorder.pipeline import PipelineEvent, TimedPipeline
from hyperliquid_book_recorder.records import InstrumentResolved
from hyperliquid_book_recorder.statistics import DurationSummary, FeedCounts, format_report
from hyperliquid_book_recorder.storage import read_recording_file, recording_file_paths


class NoRecordingFilesError(FileNotFoundError):
    pass


@dataclass(frozen=True, slots=True)
class ReplayedFile:
    name: str
    record_count: int
    ended_cleanly: bool


@dataclass(frozen=True, slots=True)
class ReplayResult:
    files: tuple[ReplayedFile, ...]
    instruments: tuple[InstrumentResolved, ...]
    events: tuple[PipelineEvent, ...]
    book_state_count: int
    book_states_sha256: str
    final_books: Mapping[Coin, OrderBook]
    counts: FeedCounts
    exchange_to_local_delay: DurationSummary | None
    processing_time: DurationSummary | None


class _BookStatesDigest:
    def __init__(self) -> None:
        self._sha256 = hashlib.sha256()
        self._latest_books: Mapping[Coin, OrderBook] = {}
        self.book_state_count = 0

    def add_new_states(self, books: Mapping[Coin, OrderBook]) -> None:
        # Books are immutable: a book that changed is a new object, so identity tells whether
        # this record produced a new state without comparing forty levels after every record.
        for coin, book in books.items():
            if self._latest_books.get(coin) is not book:
                self._sha256.update(msgspec.json.encode(book))
                self.book_state_count += 1
        self._latest_books = books

    def hexdigest(self) -> str:
        return self._sha256.hexdigest()


def replay_recording(directory: Path, pipeline: TimedPipeline) -> ReplayResult:
    paths = recording_file_paths(directory)
    if not paths:
        raise NoRecordingFilesError(f"no recording files in {directory}")
    files: list[ReplayedFile] = []
    instruments: list[InstrumentResolved] = []
    events: list[PipelineEvent] = []
    digest = _BookStatesDigest()
    for path in paths:
        contents = read_recording_file(path)
        files.append(ReplayedFile(path.name, len(contents.records), contents.ended_cleanly))
        for record in contents.records:
            if isinstance(record, InstrumentResolved):
                instruments.append(record)
                continue
            events.extend(pipeline.process(record))
            digest.add_new_states(pipeline.books)
    return ReplayResult(
        files=tuple(files),
        # Every file of a run repeats its instruments: each one is reported once.
        instruments=tuple(dict.fromkeys(instruments)),
        events=tuple(events),
        book_state_count=digest.book_state_count,
        book_states_sha256=digest.hexdigest(),
        final_books=pipeline.books,
        counts=pipeline.counts(),
        exchange_to_local_delay=pipeline.exchange_to_local_delay(),
        processing_time=pipeline.processing_time(),
    )


def format_replay_result(result: ReplayResult) -> str:
    lines = [
        "recording files",
        *(_file_line(replayed_file) for replayed_file in result.files),
        *_instrument_lines(result.instruments),
        f"book states maintained: {result.book_state_count}",
        f"sha256 of every book state in order: {result.book_states_sha256}",
        f"book invalidations and exchange errors: {len(result.events)}",
        *(f"  {msgspec.json.encode(event).decode()}" for event in result.events),
        format_report(result.counts, result.exchange_to_local_delay, result.processing_time),
    ]
    return "\n".join(lines)


def _file_line(replayed_file: ReplayedFile) -> str:
    ending = "" if replayed_file.ended_cleanly else ", cut short before a clean close"
    return f"  {replayed_file.name}: {replayed_file.record_count} records{ending}"


def _instrument_lines(instruments: tuple[InstrumentResolved, ...]) -> list[str]:
    if not instruments:
        return ["instruments: none recorded"]
    return [
        "instruments",
        *(
            f"  {resolved.instrument}: {resolved.exchange_instrument} on the exchange, "
            f"coin {resolved.exchange_coin}"
            for resolved in instruments
        ),
    ]

import argparse
import asyncio
import logging
import signal
import sys
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

from hyperliquid_book_recorder.book_display import RecordingWithBookDisplay
from hyperliquid_book_recorder.clock import SystemClock
from hyperliquid_book_recorder.exchange_metadata import MetadataInstrumentService
from hyperliquid_book_recorder.instruments import ResolvedInstrument, resolve_instruments
from hyperliquid_book_recorder.metadata_client import fetch_exchange_metadata, post_json_over_http
from hyperliquid_book_recorder.pipeline import build_timed_pipeline
from hyperliquid_book_recorder.recorder import Recording, build_recorder, record_until_stopped
from hyperliquid_book_recorder.replay import format_replay_result, replay_recording
from hyperliquid_book_recorder.settings import Settings, load_settings

logger = logging.getLogger(__name__)

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)


class Command(StrEnum):
    RECORD = "record"
    REPLAY = "replay"


class _Arguments(argparse.Namespace):
    command: Command
    settings_path: Path
    recording_directory: Path | None
    show_books: bool


def main() -> None:
    arguments = _parse_arguments()
    settings = load_settings(arguments.settings_path)
    logging.basicConfig(level=settings.logging.level.value, format=LOG_FORMAT)
    match arguments.command:
        case Command.RECORD:
            instruments = _resolved_instruments(settings)
            recording = _recording(settings, instruments, show_books=arguments.show_books)
            asyncio.run(_record_until_interrupted(recording))
        case Command.REPLAY:
            recording_directory = arguments.recording_directory or Path(settings.storage.directory)
            sys.stdout.write(_replay(settings, recording_directory) + "\n")


def _parse_arguments() -> _Arguments:
    parser = argparse.ArgumentParser(
        description="Record and verify Hyperliquid public order book data."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    record = commands.add_parser(
        Command.RECORD.value, help="record market data until interrupted with Ctrl+C"
    )
    record.add_argument(
        "--show-books",
        action="store_true",
        help="show the maintained books in the terminal while recording",
    )
    replay = commands.add_parser(
        Command.REPLAY.value, help="rebuild and verify the books of a recording, then report"
    )
    replay.add_argument(
        "--recording",
        dest="recording_directory",
        type=Path,
        help="directory of recording files (default: the storage directory of the settings)",
    )
    for command_parser in (record, replay):
        command_parser.add_argument(
            "--settings", dest="settings_path", type=Path, required=True, help="path to a TOML file"
        )
    return parser.parse_args(namespace=_Arguments())


def _replay(settings: Settings, recording_directory: Path) -> str:
    pipeline = build_timed_pipeline(settings.verification, SystemClock())
    return format_replay_result(replay_recording(recording_directory, pipeline))


def _resolved_instruments(settings: Settings) -> tuple[ResolvedInstrument, ...]:
    metadata = fetch_exchange_metadata(settings.metadata, post_json_over_http)
    instrument_service = MetadataInstrumentService(metadata, settings.instrument_map)
    instruments = resolve_instruments(settings.subscriptions.instruments, instrument_service)
    for resolved in instruments:
        logger.info(
            "recording %s: %s on the exchange, coin %s",
            resolved.instrument,
            resolved.exchange_instrument,
            resolved.exchange_coin,
        )
    return instruments


def _recording(
    settings: Settings, instruments: Sequence[ResolvedInstrument], *, show_books: bool
) -> Recording:
    recorder = build_recorder(settings, [resolved.exchange_coin for resolved in instruments])
    if not show_books:
        return recorder
    return RecordingWithBookDisplay(recorder, instruments, settings.display, sys.stdout)


async def _record_until_interrupted(recording: Recording) -> None:
    stop_requested = asyncio.Event()
    event_loop = asyncio.get_running_loop()
    for stop_signal in STOP_SIGNALS:
        event_loop.add_signal_handler(stop_signal, stop_requested.set)
    await record_until_stopped(recording, stop_requested)

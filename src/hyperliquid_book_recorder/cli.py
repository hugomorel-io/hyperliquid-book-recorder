import argparse
import asyncio
import logging
import signal
from enum import StrEnum
from pathlib import Path

from hyperliquid_book_recorder.recorder import build_recorder, record_until_stopped
from hyperliquid_book_recorder.settings import Settings, load_settings

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)


class Command(StrEnum):
    RECORD = "record"


class _Arguments(argparse.Namespace):
    command: Command
    settings_path: Path


def main() -> None:
    arguments = _parse_arguments()
    settings = load_settings(arguments.settings_path)
    logging.basicConfig(level=settings.logging.level.value, format=LOG_FORMAT)
    asyncio.run(_record_until_interrupted(settings))


def _parse_arguments() -> _Arguments:
    parser = argparse.ArgumentParser(
        description="Record and verify Hyperliquid public order book data."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    record = commands.add_parser(
        Command.RECORD.value, help="record market data until interrupted with Ctrl+C"
    )
    record.add_argument(
        "--settings", dest="settings_path", type=Path, required=True, help="path to a TOML file"
    )
    return parser.parse_args(namespace=_Arguments())


async def _record_until_interrupted(settings: Settings) -> None:
    stop_requested = asyncio.Event()
    event_loop = asyncio.get_running_loop()
    for stop_signal in STOP_SIGNALS:
        event_loop.add_signal_handler(stop_signal, stop_requested.set)
    await record_until_stopped(build_recorder(settings), stop_requested)

from pathlib import Path

from hyperliquid_book_recorder.decoding import MessageDecoder
from hyperliquid_book_recorder.messages import ExchangeMessage

FIXTURES_DIRECTORY = Path(__file__).parent / "fixtures"


def load_raw_messages(fixture_name: str) -> tuple[str, ...]:
    return tuple((FIXTURES_DIRECTORY / fixture_name).read_text().splitlines())


def load_decoded_messages(fixture_name: str) -> tuple[ExchangeMessage, ...]:
    decoder = MessageDecoder()
    return tuple(decoder.decode(raw_message) for raw_message in load_raw_messages(fixture_name))

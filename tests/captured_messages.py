from pathlib import Path

from hyperliquid_book_recorder.clock import WallTimeNanoseconds
from hyperliquid_book_recorder.decoding import MessageDecoder
from hyperliquid_book_recorder.messages import ExchangeMessage
from hyperliquid_book_recorder.records import ConnectionId, MessageReceived

FIXTURES_DIRECTORY = Path(__file__).parent / "fixtures"
FIRST_RECEIVE_TIME_NS = WallTimeNanoseconds(1_798_390_631_340_979_000)


def load_raw_messages(fixture_name: str) -> tuple[str, ...]:
    return tuple((FIXTURES_DIRECTORY / fixture_name).read_text().splitlines())


def load_decoded_messages(fixture_name: str) -> tuple[ExchangeMessage, ...]:
    decoder = MessageDecoder()
    return tuple(decoder.decode(raw_message) for raw_message in load_raw_messages(fixture_name))


def message_records(
    raw_messages: tuple[str, ...],
    *,
    connection_id: int = 1,
    first_received_at_ns: int = FIRST_RECEIVE_TIME_NS,
) -> tuple[MessageReceived, ...]:
    return tuple(
        MessageReceived(
            ConnectionId(connection_id),
            WallTimeNanoseconds(first_received_at_ns + position),
            raw_message,
        )
        for position, raw_message in enumerate(raw_messages)
    )

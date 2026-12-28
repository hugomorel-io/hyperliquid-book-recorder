from collections.abc import Iterable
from enum import StrEnum
from typing import NewType

import msgspec

from hyperliquid_book_recorder.clock import WallTimeNanoseconds
from hyperliquid_book_recorder.instruments import ResolvedInstrument
from hyperliquid_book_recorder.messages import Coin

ConnectionId = NewType("ConnectionId", int)


class RecordType(StrEnum):
    CONNECTION_OPENED = "connection_opened"
    MESSAGE_RECEIVED = "message_received"
    CONNECTION_CLOSED = "connection_closed"
    INSTRUMENT_RESOLVED = "instrument_resolved"


class ConnectionOpened(
    msgspec.Struct,
    frozen=True,
    forbid_unknown_fields=True,
    tag_field="type",
    tag=RecordType.CONNECTION_OPENED.value,
):
    connection_id: ConnectionId
    opened_at_ns: WallTimeNanoseconds


class MessageReceived(
    msgspec.Struct,
    frozen=True,
    forbid_unknown_fields=True,
    tag_field="type",
    tag=RecordType.MESSAGE_RECEIVED.value,
):
    connection_id: ConnectionId
    received_at_ns: WallTimeNanoseconds
    raw_message: str


class ConnectionClosed(
    msgspec.Struct,
    frozen=True,
    forbid_unknown_fields=True,
    tag_field="type",
    tag=RecordType.CONNECTION_CLOSED.value,
):
    connection_id: ConnectionId
    closed_at_ns: WallTimeNanoseconds
    closing_error: str | None


class InstrumentResolved(
    msgspec.Struct,
    frozen=True,
    forbid_unknown_fields=True,
    tag_field="type",
    tag=RecordType.INSTRUMENT_RESOLVED.value,
):
    instrument: str
    exchange_instrument: str
    exchange_coin: Coin
    resolved_at_ns: WallTimeNanoseconds


type FeedRecord = ConnectionOpened | MessageReceived | ConnectionClosed
type Record = FeedRecord | InstrumentResolved


def instrument_records(
    instruments: Iterable[ResolvedInstrument], resolved_at_ns: WallTimeNanoseconds
) -> tuple[InstrumentResolved, ...]:
    return tuple(
        InstrumentResolved(
            instrument=str(resolved.instrument),
            exchange_instrument=str(resolved.exchange_instrument),
            exchange_coin=resolved.exchange_coin,
            resolved_at_ns=resolved_at_ns,
        )
        for resolved in instruments
    )


def local_time_ns(record: Record) -> WallTimeNanoseconds:
    match record:
        case InstrumentResolved():
            return record.resolved_at_ns
        case ConnectionOpened():
            return record.opened_at_ns
        case MessageReceived():
            return record.received_at_ns
        case ConnectionClosed():
            return record.closed_at_ns

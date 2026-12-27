from enum import StrEnum
from typing import NewType

import msgspec

from hyperliquid_book_recorder.clock import WallTimeNanoseconds

ConnectionId = NewType("ConnectionId", int)


class RecordType(StrEnum):
    CONNECTION_OPENED = "connection_opened"
    MESSAGE_RECEIVED = "message_received"
    CONNECTION_CLOSED = "connection_closed"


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


type Record = ConnectionOpened | MessageReceived | ConnectionClosed


def local_time_ns(record: Record) -> WallTimeNanoseconds:
    match record:
        case ConnectionOpened():
            return record.opened_at_ns
        case MessageReceived():
            return record.received_at_ns
        case ConnectionClosed():
            return record.closed_at_ns

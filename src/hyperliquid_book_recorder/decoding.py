import base64
import zlib

import msgspec

from hyperliquid_book_recorder.messages import (
    BookDiff,
    BookSnapshot,
    Channel,
    ErrorMessage,
    ExchangeMessage,
    L2BookMessage,
    L2DiffMessage,
    L2SnapshotMessage,
    PongMessage,
    SubscriptionResponse,
    SubscriptionResponseMessage,
    Trade,
    TradesMessage,
)

RAW_DEFLATE_WINDOW_BITS = -zlib.MAX_WBITS


class MalformedL2PayloadError(ValueError):
    pass


class _Envelope(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    channel: Channel
    data: msgspec.Raw = msgspec.Raw(b"null")


class _L2Payload(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    snapshot: BookSnapshot | None = msgspec.field(name="s", default=None)
    plain_diff: BookDiff | None = msgspec.field(name="u", default=None)
    compressed_diff: str | None = msgspec.field(name="c", default=None)


class MessageDecoder:
    def __init__(self) -> None:
        self._envelope_decoder = msgspec.json.Decoder(_Envelope)
        self._l2_payload_decoder = msgspec.json.Decoder(_L2Payload)
        self._diff_decoder = msgspec.json.Decoder(BookDiff)
        self._snapshot_decoder = msgspec.json.Decoder(BookSnapshot)
        self._trades_decoder = msgspec.json.Decoder(tuple[Trade, ...])
        self._subscription_response_decoder = msgspec.json.Decoder(SubscriptionResponse)
        self._error_description_decoder = msgspec.json.Decoder(str)

    def decode(self, raw_message: str) -> ExchangeMessage:
        envelope = self._envelope_decoder.decode(raw_message)
        match envelope.channel:
            case Channel.L2:
                return self._decode_l2(envelope.data)
            case Channel.L2_BOOK:
                return L2BookMessage(self._snapshot_decoder.decode(envelope.data))
            case Channel.TRADES:
                return TradesMessage(self._trades_decoder.decode(envelope.data))
            case Channel.SUBSCRIPTION_RESPONSE:
                return SubscriptionResponseMessage(
                    self._subscription_response_decoder.decode(envelope.data)
                )
            case Channel.PONG:
                return PongMessage()
            case Channel.ERROR:
                return ErrorMessage(self._error_description_decoder.decode(envelope.data))

    def _decode_l2(self, raw_payload: msgspec.Raw) -> L2SnapshotMessage | L2DiffMessage:
        payload = self._l2_payload_decoder.decode(raw_payload)
        match (payload.snapshot, payload.plain_diff, payload.compressed_diff):
            case (BookSnapshot() as snapshot, None, None):
                return L2SnapshotMessage(snapshot)
            case (None, BookDiff() as diff, None):
                return L2DiffMessage(diff)
            case (None, None, str() as compressed_diff):
                return L2DiffMessage(self._decode_compressed_diff(compressed_diff))
            case _:
                raise MalformedL2PayloadError(
                    "expected exactly one of the keys s, u and c in an l2 payload"
                )

    def _decode_compressed_diff(self, compressed_diff: str) -> BookDiff:
        deflated_diff = base64.b64decode(compressed_diff, validate=True)
        return self._diff_decoder.decode(
            zlib.decompress(deflated_diff, wbits=RAW_DEFLATE_WINDOW_BITS)
        )

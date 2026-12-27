import zlib
from decimal import Decimal

import msgspec
import pytest
from captured_messages import load_decoded_messages, load_raw_messages

from hyperliquid_book_recorder.decoding import MalformedL2PayloadError, MessageDecoder
from hyperliquid_book_recorder.messages import (
    AggressorSide,
    BookDiff,
    BySide,
    Coin,
    ErrorMessage,
    ExchangeTimeMilliseconds,
    L2BookMessage,
    L2BookSubscription,
    L2DiffMessage,
    L2SnapshotMessage,
    L2Subscription,
    LevelUpdate,
    Method,
    PongMessage,
    Price,
    Size,
    SnapshotLevel,
    SubscriptionRequest,
    SubscriptionResponseMessage,
    Trade,
    TradeId,
    TradesMessage,
    TradesSubscription,
)

BTC_L2_ACKNOWLEDGEMENT = 0
BTC_L2_SNAPSHOT = 1
BTC_L2_BOOK_ACKNOWLEDGEMENT = 2
BTC_L2_BOOK = 3
BTC_TRADES_ACKNOWLEDGEMENT = 4
BTC_TRADES_BACKLOG = 5
BTC_PONG = 6
BTC_COMPRESSED_DIFF = 7
THIN_BOOK_PLAIN_DIFF = 3


@pytest.mark.parametrize(
    "fixture_name",
    [
        "btc_first_messages.jsonl",
        "purr_usdc_stale_diff_after_snapshot.jsonl",
        "thin_book.jsonl",
        "empty_books.jsonl",
        "subscription_errors.jsonl",
    ],
)
def test_every_captured_message_decodes(fixture_name: str) -> None:
    decoded_messages = load_decoded_messages(fixture_name)

    assert len(decoded_messages) == len(load_raw_messages(fixture_name))


def test_l2_snapshot_keeps_every_level_with_exact_decimal_prices_and_sizes() -> None:
    message = load_decoded_messages("btc_first_messages.jsonl")[BTC_L2_SNAPSHOT]

    assert isinstance(message, L2SnapshotMessage)
    assert message.snapshot.coin == "BTC"
    assert message.snapshot.exchange_time_ms == 1798390630465
    assert len(message.snapshot.levels.bids) == 20
    assert len(message.snapshot.levels.asks) == 20
    assert message.snapshot.levels.bids[0] == SnapshotLevel(
        price=Price(Decimal("49924.0")), size=Size(Decimal("0.24114")), order_count=1
    )
    assert message.snapshot.levels.asks[0] == SnapshotLevel(
        price=Price(Decimal("49925.0")), size=Size(Decimal("15.68447")), order_count=58
    )


def test_l2_book_message_decodes_to_a_reference_snapshot() -> None:
    messages = load_decoded_messages("btc_first_messages.jsonl")
    l2_snapshot_message = messages[BTC_L2_SNAPSHOT]
    l2_book_message = messages[BTC_L2_BOOK]

    assert isinstance(l2_snapshot_message, L2SnapshotMessage)
    assert isinstance(l2_book_message, L2BookMessage)
    assert l2_book_message.snapshot == l2_snapshot_message.snapshot


def test_plain_diff_decodes_removed_indexes_and_updated_levels_per_side() -> None:
    message = load_decoded_messages("thin_book.jsonl")[THIN_BOOK_PLAIN_DIFF]

    assert message == L2DiffMessage(
        BookDiff(
            coin=Coin("@255"),
            exchange_time_ms=ExchangeTimeMilliseconds(1798390941805),
            updated_levels=BySide(
                bids=(LevelUpdate(Price(Decimal("69.353")), Size(Decimal("144.0"))),), asks=()
            ),
            removed_indexes=BySide(bids=(3,), asks=()),
        )
    )


def test_compressed_diff_is_inflated_and_decoded_like_a_plain_diff() -> None:
    message = load_decoded_messages("btc_first_messages.jsonl")[BTC_COMPRESSED_DIFF]

    assert isinstance(message, L2DiffMessage)
    assert message.diff.coin == "BTC"
    assert message.diff.exchange_time_ms == 1798390631063
    assert len(message.diff.updated_levels.bids) == 9
    assert len(message.diff.updated_levels.asks) == 5
    assert message.diff.removed_indexes == BySide(bids=(), asks=())


def test_empty_book_sides_decode_to_empty_tuples() -> None:
    one_sided_snapshot_message, _, empty_snapshot_message, *_ = load_decoded_messages(
        "empty_books.jsonl"
    )

    assert isinstance(one_sided_snapshot_message, L2SnapshotMessage)
    assert one_sided_snapshot_message.snapshot.levels.bids == ()
    assert len(one_sided_snapshot_message.snapshot.levels.asks) == 2
    assert isinstance(empty_snapshot_message, L2SnapshotMessage)
    assert empty_snapshot_message.snapshot.levels == BySide(bids=(), asks=())


def test_trades_backlog_decodes_every_trade() -> None:
    message = load_decoded_messages("btc_first_messages.jsonl")[BTC_TRADES_BACKLOG]

    assert isinstance(message, TradesMessage)
    assert len(message.trades) == 30
    assert message.trades[0] == Trade(
        coin=Coin("BTC"),
        aggressor_side=AggressorSide.BUY,
        price=Price(Decimal("49925.0")),
        size=Size(Decimal("0.1467")),
        exchange_time_ms=ExchangeTimeMilliseconds(1798390619148),
        transaction_hash="0x8a3582be7dd9ceb68baf044be586ea01ab009aa418dced882dfe2e113cdda8a1",
        trade_id=TradeId(560530727883738),
        buyer_and_seller=(
            "0x1ee7a73cb5b0b6b056d8138085b2009e6a6bedf5",
            "0x7d65ea6c187d6219ab6a1335cd2fe09f12e818fa",
        ),
    )


def test_subscription_acknowledgements_decode_to_the_acknowledged_subscription() -> None:
    messages = load_decoded_messages("btc_first_messages.jsonl")

    assert messages[BTC_L2_ACKNOWLEDGEMENT] == SubscriptionResponseMessage(
        SubscriptionRequest(Method.SUBSCRIBE, L2Subscription(Coin("BTC")))
    )
    assert messages[BTC_L2_BOOK_ACKNOWLEDGEMENT] == SubscriptionResponseMessage(
        SubscriptionRequest(Method.SUBSCRIBE, L2BookSubscription(Coin("BTC"), fast=False))
    )
    assert messages[BTC_TRADES_ACKNOWLEDGEMENT] == SubscriptionResponseMessage(
        SubscriptionRequest(Method.SUBSCRIBE, TradesSubscription(Coin("BTC")))
    )


def test_pong_decodes_without_a_payload() -> None:
    assert load_decoded_messages("btc_first_messages.jsonl")[BTC_PONG] == PongMessage()


def test_exchange_errors_and_unsubscribe_acknowledgements_decode() -> None:
    already_subscribed, already_unsubscribed, unsubscribed = load_decoded_messages(
        "subscription_errors.jsonl"
    )

    assert already_subscribed == ErrorMessage(
        'Already subscribed: {"type":"l2","c":"BTC","s":null,"m":null}'
    )
    assert already_unsubscribed == ErrorMessage(
        'Already unsubscribed: {"type":"trades","coin":"ETH"}'
    )
    assert unsubscribed == SubscriptionResponseMessage(
        SubscriptionRequest(Method.UNSUBSCRIBE, L2Subscription(Coin("BTC")))
    )


def test_message_on_an_unknown_channel_fails_loudly() -> None:
    raw_l2_book_message = load_raw_messages("btc_first_messages.jsonl")[BTC_L2_BOOK]
    raw_message = raw_l2_book_message.replace('"channel":"l2Book"', '"channel":"l3Book"')

    with pytest.raises(msgspec.ValidationError, match="Invalid enum value 'l3Book'"):
        MessageDecoder().decode(raw_message)


def test_captured_fast_l2_book_snapshot_with_its_undocumented_field_fails_loudly() -> None:
    acknowledgement, fast_snapshot = load_raw_messages("fast_l2_book.jsonl")

    assert MessageDecoder().decode(acknowledgement) == SubscriptionResponseMessage(
        SubscriptionRequest(Method.SUBSCRIBE, L2BookSubscription(Coin("@255"), fast=True))
    )
    with pytest.raises(msgspec.ValidationError, match="unknown field `fast`"):
        MessageDecoder().decode(fast_snapshot)


def test_price_that_is_not_a_number_fails_loudly() -> None:
    raw_l2_book_message = load_raw_messages("btc_first_messages.jsonl")[BTC_L2_BOOK]
    raw_message = raw_l2_book_message.replace('"px":"49924.0"', '"px":"unknown"')

    with pytest.raises(msgspec.ValidationError, match="Invalid decimal string"):
        MessageDecoder().decode(raw_message)


def test_l2_payload_without_snapshot_or_diff_fails_loudly() -> None:
    with pytest.raises(MalformedL2PayloadError):
        MessageDecoder().decode('{"channel":"l2","data":{}}')


def test_truncated_compressed_diff_fails_loudly() -> None:
    raw_compressed_diff = load_raw_messages("btc_first_messages.jsonl")[BTC_COMPRESSED_DIFF]
    encoded_start = raw_compressed_diff.index('"c":"') + len('"c":"')
    raw_message = raw_compressed_diff[:encoded_start] + raw_compressed_diff[encoded_start + 8 :]

    with pytest.raises(zlib.error):
        MessageDecoder().decode(raw_message)

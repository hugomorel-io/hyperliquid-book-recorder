from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import NamedTuple, NewType

import msgspec

Coin = NewType("Coin", str)
Price = NewType("Price", Decimal)
Size = NewType("Size", Decimal)
ExchangeTimeMilliseconds = NewType("ExchangeTimeMilliseconds", int)
TradeId = NewType("TradeId", int)


class Channel(StrEnum):
    L2 = "l2"
    L2_BOOK = "l2Book"
    TRADES = "trades"
    SUBSCRIPTION_RESPONSE = "subscriptionResponse"
    PONG = "pong"
    ERROR = "error"


class SubscriptionType(StrEnum):
    L2 = "l2"
    L2_BOOK = "l2Book"
    TRADES = "trades"


class Method(StrEnum):
    SUBSCRIBE = "subscribe"
    UNSUBSCRIBE = "unsubscribe"
    PING = "ping"


class AggressorSide(StrEnum):
    BUY = "B"
    SELL = "A"


class BySide[T](NamedTuple):
    bids: tuple[T, ...]
    asks: tuple[T, ...]


class SnapshotLevel(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    price: Price = msgspec.field(name="px")
    size: Size = msgspec.field(name="sz")
    order_count: int = msgspec.field(name="n")


class BookSnapshot(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    coin: Coin
    exchange_time_ms: ExchangeTimeMilliseconds = msgspec.field(name="time")
    levels: BySide[SnapshotLevel]


class LevelUpdate(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    price: Price = msgspec.field(name="p")
    size: Size = msgspec.field(name="s")


class BookDiff(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    coin: Coin = msgspec.field(name="c")
    exchange_time_ms: ExchangeTimeMilliseconds = msgspec.field(name="t")
    updated_levels: BySide[LevelUpdate] = msgspec.field(name="l")
    removed_indexes: BySide[int] = msgspec.field(name="r")


class Trade(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    coin: Coin
    aggressor_side: AggressorSide = msgspec.field(name="side")
    price: Price = msgspec.field(name="px")
    size: Size = msgspec.field(name="sz")
    exchange_time_ms: ExchangeTimeMilliseconds = msgspec.field(name="time")
    transaction_hash: str = msgspec.field(name="hash")
    trade_id: TradeId = msgspec.field(name="tid")
    buyer_and_seller: tuple[str, str] = msgspec.field(name="users")


class L2Subscription(
    msgspec.Struct,
    frozen=True,
    forbid_unknown_fields=True,
    omit_defaults=True,
    tag_field="type",
    tag=SubscriptionType.L2.value,
):
    coin: Coin = msgspec.field(name="c")
    significant_figures: int | None = msgspec.field(name="s", default=None)
    mantissa: int | None = msgspec.field(name="m", default=None)


class L2BookSubscription(
    msgspec.Struct,
    frozen=True,
    forbid_unknown_fields=True,
    omit_defaults=True,
    tag_field="type",
    tag=SubscriptionType.L2_BOOK.value,
):
    coin: Coin
    significant_figures: int | None = msgspec.field(name="nSigFigs", default=None)
    mantissa: int | None = None
    # Undocumented: the exchange echoes this field in every l2Book acknowledgement. It is
    # never requested: with it, snapshots hold only 5 levels per side, too few to verify a book.
    fast: bool | None = None


class TradesSubscription(
    msgspec.Struct,
    frozen=True,
    forbid_unknown_fields=True,
    tag_field="type",
    tag=SubscriptionType.TRADES.value,
):
    coin: Coin


type Subscription = L2Subscription | L2BookSubscription | TradesSubscription


class SubscriptionRequest(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    method: Method
    subscription: Subscription


class PingRequest(msgspec.Struct, frozen=True, tag_field="method", tag=Method.PING.value):
    pass


@dataclass(frozen=True, slots=True)
class L2SnapshotMessage:
    snapshot: BookSnapshot


@dataclass(frozen=True, slots=True)
class L2DiffMessage:
    diff: BookDiff


@dataclass(frozen=True, slots=True)
class L2BookMessage:
    snapshot: BookSnapshot


@dataclass(frozen=True, slots=True)
class TradesMessage:
    trades: tuple[Trade, ...]


@dataclass(frozen=True, slots=True)
class SubscriptionResponseMessage:
    acknowledged_request: SubscriptionRequest


@dataclass(frozen=True, slots=True)
class PongMessage:
    pass


@dataclass(frozen=True, slots=True)
class ErrorMessage:
    description: str


type ExchangeMessage = (
    L2SnapshotMessage
    | L2DiffMessage
    | L2BookMessage
    | TradesMessage
    | SubscriptionResponseMessage
    | PongMessage
    | ErrorMessage
)

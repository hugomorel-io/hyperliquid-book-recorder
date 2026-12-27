from decimal import Decimal

from hyperliquid_book_recorder.messages import Coin, ExchangeTimeMilliseconds, Price, Size
from hyperliquid_book_recorder.order_book import Level, OrderBook

COIN = Coin("TEST")
BOOK_TIME_MS = ExchangeTimeMilliseconds(1_000)

type PriceAndSize = tuple[str, str]


def level(price_and_size: PriceAndSize) -> Level:
    price, size = price_and_size
    return Level(Price(Decimal(price)), Size(Decimal(size)))


def order_book(
    bids: tuple[PriceAndSize, ...] = (),
    asks: tuple[PriceAndSize, ...] = (),
    *,
    exchange_time_ms: int = BOOK_TIME_MS,
) -> OrderBook:
    return OrderBook(
        coin=COIN,
        exchange_time_ms=ExchangeTimeMilliseconds(exchange_time_ms),
        bids=tuple(level(bid) for bid in bids),
        asks=tuple(level(ask) for ask in asks),
    )

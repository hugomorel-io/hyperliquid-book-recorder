from collections.abc import Mapping
from dataclasses import dataclass

from hyperliquid_book_recorder.clock import WallTimeNanoseconds
from hyperliquid_book_recorder.decoding import MessageDecoder
from hyperliquid_book_recorder.messages import Coin, Trade, TradesMessage
from hyperliquid_book_recorder.order_book import OrderBook
from hyperliquid_book_recorder.pipeline import BookPipeline
from hyperliquid_book_recorder.records import FeedRecord, MessageReceived, local_time_ns
from hyperliquid_book_recorder.settings import VerificationSettings


@dataclass(frozen=True, slots=True)
class BookUpdated:
    local_time_ns: WallTimeNanoseconds
    book: OrderBook


@dataclass(frozen=True, slots=True)
class BookDiscarded:
    local_time_ns: WallTimeNanoseconds
    coin: Coin


@dataclass(frozen=True, slots=True)
class TradesReceived:
    local_time_ns: WallTimeNanoseconds
    trades: tuple[Trade, ...]


type MarketEvent = BookUpdated | BookDiscarded | TradesReceived


class MarketEventFeed:
    def __init__(self, pipeline: BookPipeline, decoder: MessageDecoder) -> None:
        self._pipeline = pipeline
        self._decoder = decoder
        self._books_before: Mapping[Coin, OrderBook] = {}

    def events_from(self, record: FeedRecord) -> tuple[MarketEvent, ...]:
        self._pipeline.process(record)
        books = self._pipeline.books
        book_changes = _book_changes(self._books_before, books, local_time_ns(record))
        self._books_before = books
        return (*book_changes, *self._trades_in(record))

    def _trades_in(self, record: FeedRecord) -> tuple[TradesReceived, ...]:
        if not isinstance(record, MessageReceived):
            return ()
        # The pipeline keeps its decoded messages to itself, so a message is decoded a second
        # time here. That costs less than widening what the pipeline returns for every record.
        message = self._decoder.decode(record.raw_message)
        if not isinstance(message, TradesMessage):
            return ()
        return (TradesReceived(record.received_at_ns, message.trades),)


def build_market_event_feed(settings: VerificationSettings) -> MarketEventFeed:
    decoder = MessageDecoder()
    return MarketEventFeed(BookPipeline(settings, decoder), decoder)


def _book_changes(
    books_before: Mapping[Coin, OrderBook],
    books: Mapping[Coin, OrderBook],
    local_time_ns: WallTimeNanoseconds,
) -> tuple[BookUpdated | BookDiscarded, ...]:
    discarded = tuple(
        BookDiscarded(local_time_ns, coin) for coin in books_before if coin not in books
    )
    # Books are immutable: a book that changed is a new object, so identity tells a new state
    # from an unchanged one without comparing every level.
    updated = tuple(
        BookUpdated(local_time_ns, book)
        for coin, book in books.items()
        if books_before.get(coin) is not book
    )
    return (*discarded, *updated)

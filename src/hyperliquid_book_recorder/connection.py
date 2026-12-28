import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager

import msgspec
from websockets.asyncio.client import ClientConnection, connect

from hyperliquid_book_recorder.messages import (
    Coin,
    L2BookSubscription,
    L2Subscription,
    Method,
    PingRequest,
    Subscription,
    SubscriptionRequest,
    TradesSubscription,
)
from hyperliquid_book_recorder.settings import ConnectionSettings, SubscriptionSettings


class UnexpectedBinaryFrameError(ValueError):
    pass


class ExchangeConnection:
    def __init__(self, websocket: ClientConnection, settings: ConnectionSettings) -> None:
        self._websocket = websocket
        self._settings = settings
        self._encoder = msgspec.json.Encoder()

    async def subscribe(self, subscriptions: Iterable[Subscription]) -> None:
        for subscription in subscriptions:
            await self._send(SubscriptionRequest(Method.SUBSCRIBE, subscription))

    async def resubscribe(self, subscription: Subscription) -> None:
        await self._send(SubscriptionRequest(Method.UNSUBSCRIBE, subscription))
        await self._send(SubscriptionRequest(Method.SUBSCRIBE, subscription))

    async def send_heartbeats(self) -> None:
        while True:
            await asyncio.sleep(self._settings.heartbeat_interval_seconds)
            await self._send(PingRequest())

    async def receive(self) -> str:
        async with asyncio.timeout(self._settings.receive_timeout_seconds):
            frame = await self._websocket.recv()
        if isinstance(frame, bytes):
            raise UnexpectedBinaryFrameError(f"received {len(frame)} bytes in a binary frame")
        return frame

    async def _send(self, request: SubscriptionRequest | PingRequest) -> None:
        await self._websocket.send(self._encoder.encode(request).decode())


@asynccontextmanager
async def open_subscribed_connection(
    settings: ConnectionSettings, subscriptions: tuple[Subscription, ...]
) -> AsyncIterator[ExchangeConnection]:
    # The exchange documents its own JSON heartbeat and does not say whether it answers
    # WebSocket ping frames, so the library's keepalive is switched off.
    async with connect(
        settings.websocket_url,
        open_timeout=settings.open_timeout_seconds,
        close_timeout=settings.close_timeout_seconds,
        ping_interval=None,
    ) as websocket:
        connection = ExchangeConnection(websocket, settings)
        await connection.subscribe(subscriptions)
        yield connection


def l2_subscription_for(coin: Coin) -> L2Subscription:
    return L2Subscription(coin)


def subscriptions_for(settings: SubscriptionSettings) -> tuple[Subscription, ...]:
    return tuple(
        subscription
        for coin in (
            instrument_settings.exchange_coin for instrument_settings in settings.instruments
        )
        for subscription in (
            l2_subscription_for(coin),
            L2BookSubscription(coin),
            TradesSubscription(coin),
        )
    )

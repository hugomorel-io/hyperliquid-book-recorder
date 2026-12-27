import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import pytest
from captured_messages import load_raw_messages
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from hyperliquid_book_recorder.connection import (
    ExchangeConnection,
    UnexpectedBinaryFrameError,
    l2_subscription_for,
    open_subscribed_connection,
    subscriptions_for,
)
from hyperliquid_book_recorder.messages import (
    Coin,
    L2BookSubscription,
    L2Subscription,
    Subscription,
    TradesSubscription,
)
from hyperliquid_book_recorder.settings import ConnectionSettings, SubscriptionSettings

type ServerBehaviour = Callable[[ServerConnection], Awaitable[None]]

HEARTBEAT_INTERVAL_SECONDS = 0.02
RECEIVE_TIMEOUT_SECONDS = 0.2


@asynccontextmanager
async def connection_to_local_server(
    behaviour: ServerBehaviour, subscriptions: tuple[Subscription, ...] = ()
) -> AsyncIterator[ExchangeConnection]:
    async with serve(behaviour, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        settings = ConnectionSettings(
            websocket_url=f"ws://127.0.0.1:{port}",
            open_timeout_seconds=5.0,
            close_timeout_seconds=1.0,
            heartbeat_interval_seconds=HEARTBEAT_INTERVAL_SECONDS,
            receive_timeout_seconds=RECEIVE_TIMEOUT_SECONDS,
        )
        async with open_subscribed_connection(settings, subscriptions) as connection:
            yield connection


async def echo_every_frame(server_connection: ServerConnection) -> None:
    async for frame in server_connection:
        await server_connection.send(frame)


async def stay_silent(server_connection: ServerConnection) -> None:
    await server_connection.wait_closed()


def test_opening_a_connection_sends_one_documented_request_per_subscription() -> None:
    subscriptions: tuple[Subscription, ...] = (
        L2Subscription(Coin("BTC")),
        L2BookSubscription(Coin("BTC")),
        L2BookSubscription(Coin("ETH"), fast=True),
        TradesSubscription(Coin("BTC")),
    )

    async def scenario() -> list[str]:
        async with connection_to_local_server(echo_every_frame, subscriptions) as connection:
            return [await connection.receive() for _ in subscriptions]

    assert asyncio.run(scenario()) == [
        '{"method":"subscribe","subscription":{"type":"l2","c":"BTC"}}',
        '{"method":"subscribe","subscription":{"type":"l2Book","coin":"BTC"}}',
        '{"method":"subscribe","subscription":{"type":"l2Book","coin":"ETH","fast":true}}',
        '{"method":"subscribe","subscription":{"type":"trades","coin":"BTC"}}',
    ]


def test_resubscribing_unsubscribes_then_subscribes_again() -> None:
    async def scenario() -> list[str]:
        async with connection_to_local_server(echo_every_frame) as connection:
            await connection.resubscribe(l2_subscription_for(Coin("BTC")))
            return [await connection.receive() for _ in range(2)]

    assert asyncio.run(scenario()) == [
        '{"method":"unsubscribe","subscription":{"type":"l2","c":"BTC"}}',
        '{"method":"subscribe","subscription":{"type":"l2","c":"BTC"}}',
    ]


def test_heartbeats_send_the_documented_ping_at_every_interval() -> None:
    async def scenario() -> list[str]:
        async with connection_to_local_server(echo_every_frame) as connection:
            heartbeats = asyncio.create_task(connection.send_heartbeats())
            echoed_pings = [await connection.receive() for _ in range(3)]
            heartbeats.cancel()
            return echoed_pings

    assert asyncio.run(scenario()) == ['{"method":"ping"}'] * 3


def test_received_text_frames_are_returned_unmodified() -> None:
    captured_messages = load_raw_messages("btc_first_messages.jsonl")

    async def send_captured_messages(server_connection: ServerConnection) -> None:
        for captured_message in captured_messages:
            await server_connection.send(captured_message)
        await server_connection.wait_closed()

    async def scenario() -> list[str]:
        async with connection_to_local_server(send_captured_messages) as connection:
            return [await connection.receive() for _ in captured_messages]

    assert asyncio.run(scenario()) == list(captured_messages)


def test_silent_connection_times_out() -> None:
    async def scenario() -> None:
        async with connection_to_local_server(stay_silent) as connection:
            await connection.receive()

    with pytest.raises(TimeoutError):
        asyncio.run(scenario())


def test_receiving_from_a_connection_closed_by_the_server_fails() -> None:
    async def close_immediately(server_connection: ServerConnection) -> None:
        await server_connection.close()

    async def scenario() -> None:
        async with connection_to_local_server(close_immediately) as connection:
            await connection.receive()

    with pytest.raises(ConnectionClosed):
        asyncio.run(scenario())


def test_binary_frame_fails_loudly() -> None:
    async def send_binary_frame(server_connection: ServerConnection) -> None:
        await server_connection.send(b"\x00\x01")
        await server_connection.wait_closed()

    async def scenario() -> None:
        async with connection_to_local_server(send_binary_frame) as connection:
            await connection.receive()

    with pytest.raises(UnexpectedBinaryFrameError):
        asyncio.run(scenario())


def test_connecting_to_a_closed_port_fails_with_an_operating_system_error() -> None:
    async def unused_local_port() -> int:
        async with serve(stay_silent, "127.0.0.1", 0) as server:
            port: int = server.sockets[0].getsockname()[1]
        return port

    async def scenario() -> None:
        settings = ConnectionSettings(
            websocket_url=f"ws://127.0.0.1:{await unused_local_port()}",
            open_timeout_seconds=5.0,
            close_timeout_seconds=1.0,
            heartbeat_interval_seconds=HEARTBEAT_INTERVAL_SECONDS,
            receive_timeout_seconds=RECEIVE_TIMEOUT_SECONDS,
        )
        async with open_subscribed_connection(settings, ()):
            pass

    with pytest.raises(OSError, match="Connect call failed"):
        asyncio.run(scenario())


def test_every_coin_is_subscribed_to_l2_l2_book_and_trades() -> None:
    settings = SubscriptionSettings(coins=(Coin("BTC"), Coin("ETH")), request_fast_l2_book=False)

    assert subscriptions_for(settings) == (
        L2Subscription(Coin("BTC")),
        L2BookSubscription(Coin("BTC")),
        TradesSubscription(Coin("BTC")),
        L2Subscription(Coin("ETH")),
        L2BookSubscription(Coin("ETH")),
        TradesSubscription(Coin("ETH")),
    )


def test_fast_l2_book_is_requested_only_when_enabled() -> None:
    settings = SubscriptionSettings(coins=(Coin("BTC"),), request_fast_l2_book=True)

    assert L2BookSubscription(Coin("BTC"), fast=True) in subscriptions_for(settings)

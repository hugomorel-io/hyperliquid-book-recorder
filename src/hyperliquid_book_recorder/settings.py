from enum import StrEnum
from pathlib import Path
from typing import Annotated

import msgspec

from hyperliquid_book_recorder.instruments import check_exchange_coin, parse_instrument
from hyperliquid_book_recorder.messages import Coin

type SecureWebSocketUrl = Annotated[str, msgspec.Meta(pattern=r"^wss://\S+$")]
type NonEmptyText = Annotated[str, msgspec.Meta(min_length=1)]
type NonEmptyCoin = Annotated[Coin, msgspec.Meta(min_length=1)]
type PositiveSeconds = Annotated[float, msgspec.Meta(gt=0)]
type PositiveCount = Annotated[int, msgspec.Meta(gt=0)]


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class ConnectionSettings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    websocket_url: SecureWebSocketUrl
    open_timeout_seconds: PositiveSeconds
    close_timeout_seconds: PositiveSeconds
    heartbeat_interval_seconds: PositiveSeconds
    receive_timeout_seconds: PositiveSeconds

    def __post_init__(self) -> None:
        if self.heartbeat_interval_seconds >= self.receive_timeout_seconds:
            raise ValueError("heartbeat_interval_seconds must be below receive_timeout_seconds")


class InstrumentSettings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    instrument: NonEmptyText
    exchange_coin: NonEmptyCoin

    def __post_init__(self) -> None:
        check_exchange_coin(parse_instrument(self.instrument), self.exchange_coin)


class SubscriptionSettings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    instruments: Annotated[tuple[InstrumentSettings, ...], msgspec.Meta(min_length=1)]

    def __post_init__(self) -> None:
        names = [instrument_settings.instrument for instrument_settings in self.instruments]
        exchange_coins = [
            instrument_settings.exchange_coin for instrument_settings in self.instruments
        ]
        if len(set(names)) != len(names):
            raise ValueError(f"instruments must be unique, got {names}")
        if len(set(exchange_coins)) != len(exchange_coins):
            raise ValueError(f"exchange coins must be unique, got {exchange_coins}")


class ReconnectSettings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    initial_delay_seconds: PositiveSeconds
    maximum_delay_seconds: PositiveSeconds
    delay_multiplier: Annotated[float, msgspec.Meta(ge=1)]
    jitter_fraction: Annotated[float, msgspec.Meta(ge=0, le=1)]
    stable_connection_seconds: PositiveSeconds
    maximum_consecutive_failures: Annotated[int, msgspec.Meta(gt=0, le=1000)]

    def __post_init__(self) -> None:
        if self.initial_delay_seconds > self.maximum_delay_seconds:
            raise ValueError("initial_delay_seconds must not exceed maximum_delay_seconds")


class VerificationSettings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    book_history_size: PositiveCount
    maximum_levels_per_side: PositiveCount


class StorageSettings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    directory: NonEmptyText
    rotation_period_seconds: Annotated[float, msgspec.Meta(ge=1)]
    compression_level: Annotated[int, msgspec.Meta(ge=1, le=22)]


class RecorderSettings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    flush_interval_seconds: PositiveSeconds
    maximum_pending_records: PositiveCount
    status_interval_seconds: PositiveSeconds


class DisplaySettings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    refresh_interval_seconds: PositiveSeconds
    levels_per_side: PositiveCount
    column_width: PositiveCount


class LoggingSettings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    level: LogLevel


class Settings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    connection: ConnectionSettings
    subscriptions: SubscriptionSettings
    reconnect: ReconnectSettings
    verification: VerificationSettings
    storage: StorageSettings
    recorder: RecorderSettings
    display: DisplaySettings
    logging: LoggingSettings


def load_settings(settings_path: Path) -> Settings:
    return msgspec.toml.decode(settings_path.read_bytes(), type=Settings)

from pathlib import Path
from typing import Annotated

import msgspec

from hyperliquid_book_recorder.messages import Coin

type SecureWebSocketUrl = Annotated[str, msgspec.Meta(pattern=r"^wss://\S+$")]
type NonEmptyCoin = Annotated[Coin, msgspec.Meta(min_length=1)]


class ExchangeSettings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    websocket_url: SecureWebSocketUrl
    coins: Annotated[tuple[NonEmptyCoin, ...], msgspec.Meta(min_length=1)]

    def __post_init__(self) -> None:
        if len(set(self.coins)) != len(self.coins):
            raise ValueError(f"coins must be unique, got {list(self.coins)}")


class Settings(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    exchange: ExchangeSettings


def load_settings(settings_path: Path) -> Settings:
    return msgspec.toml.decode(settings_path.read_bytes(), type=Settings)

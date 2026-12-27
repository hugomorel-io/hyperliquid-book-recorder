from pathlib import Path

import msgspec
import pytest

from hyperliquid_book_recorder.settings import load_settings

DEFAULT_SETTINGS_PATH = Path(__file__).parent.parent / "config" / "default.toml"


def write_settings(directory: Path, content: str) -> Path:
    settings_path = directory / "settings.toml"
    settings_path.write_text(content)
    return settings_path


def test_shipped_default_settings_are_valid() -> None:
    settings = load_settings(DEFAULT_SETTINGS_PATH)

    assert settings.exchange.websocket_url.startswith("wss://")
    assert len(settings.exchange.coins) > 0


def test_loaded_settings_cannot_be_modified() -> None:
    settings = load_settings(DEFAULT_SETTINGS_PATH)

    setting_name = "coins"
    with pytest.raises(AttributeError):
        setattr(settings.exchange, setting_name, ())


def test_unknown_setting_is_rejected(tmp_path: Path) -> None:
    settings_path = write_settings(
        tmp_path,
        '[exchange]\nwebsocket_url = "wss://example.test/ws"\ncoins = ["BTC"]\ncoin = "ETH"\n',
    )

    with pytest.raises(msgspec.ValidationError, match="unknown field `coin`"):
        load_settings(settings_path)


def test_missing_setting_is_rejected(tmp_path: Path) -> None:
    settings_path = write_settings(tmp_path, '[exchange]\ncoins = ["BTC"]\n')

    with pytest.raises(msgspec.ValidationError, match="websocket_url"):
        load_settings(settings_path)


def test_unencrypted_websocket_url_is_rejected(tmp_path: Path) -> None:
    settings_path = write_settings(
        tmp_path, '[exchange]\nwebsocket_url = "ws://example.test/ws"\ncoins = ["BTC"]\n'
    )

    with pytest.raises(msgspec.ValidationError, match="websocket_url"):
        load_settings(settings_path)


def test_empty_coin_list_is_rejected(tmp_path: Path) -> None:
    settings_path = write_settings(
        tmp_path, '[exchange]\nwebsocket_url = "wss://example.test/ws"\ncoins = []\n'
    )

    with pytest.raises(msgspec.ValidationError, match="coins"):
        load_settings(settings_path)


def test_duplicate_coins_are_rejected(tmp_path: Path) -> None:
    settings_path = write_settings(
        tmp_path, '[exchange]\nwebsocket_url = "wss://example.test/ws"\ncoins = ["BTC", "BTC"]\n'
    )

    with pytest.raises(msgspec.ValidationError, match="coins must be unique"):
        load_settings(settings_path)

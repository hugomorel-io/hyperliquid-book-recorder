from pathlib import Path

import msgspec
import pytest

from hyperliquid_book_recorder.settings import load_settings

DEFAULT_SETTINGS_PATH = Path(__file__).parent.parent / "config" / "default.toml"


def default_settings_with(directory: Path, default_line: str, replacement_line: str) -> Path:
    default_content = DEFAULT_SETTINGS_PATH.read_text()
    assert default_content.count(default_line) == 1
    settings_path = directory / "settings.toml"
    settings_path.write_text(default_content.replace(default_line, replacement_line))
    return settings_path


def test_shipped_default_settings_are_valid() -> None:
    settings = load_settings(DEFAULT_SETTINGS_PATH)

    assert settings.connection.websocket_url.startswith("wss://")
    assert settings.subscriptions.instruments == ("PERP:BTC/USDC", "PERP:ETH/USDC")
    assert settings.metadata.info_url.startswith("https://")
    assert [(entry.internal, entry.exchange) for entry in settings.instrument_map] == [
        ("SPOT:BTC/USDC", "SPOT:UBTC/USDC"),
        ("SPOT:ETH/USDC", "SPOT:UETH/USDC"),
    ]


def test_loaded_settings_cannot_be_modified() -> None:
    settings = load_settings(DEFAULT_SETTINGS_PATH)

    setting_name = "instruments"
    with pytest.raises(AttributeError):
        setattr(settings.subscriptions, setting_name, ())


def test_unknown_setting_is_rejected(tmp_path: Path) -> None:
    settings_path = default_settings_with(
        tmp_path, 'directory = "recordings"', 'directory = "recordings"\nfolder = "elsewhere"'
    )

    with pytest.raises(msgspec.ValidationError, match="unknown field `folder`"):
        load_settings(settings_path)


def test_missing_setting_is_rejected(tmp_path: Path) -> None:
    settings_path = default_settings_with(tmp_path, "compression_level = 3", "")

    with pytest.raises(msgspec.ValidationError, match="compression_level"):
        load_settings(settings_path)


@pytest.mark.parametrize(
    ("default_line", "invalid_line", "expected_error"),
    [
        (
            'websocket_url = "wss://api.hyperliquid.xyz/ws"',
            'websocket_url = "ws://api.hyperliquid.xyz/ws"',
            "websocket_url",
        ),
        ('instruments = ["PERP:BTC/USDC", "PERP:ETH/USDC"]', "instruments = []", "instruments"),
        (
            'instruments = ["PERP:BTC/USDC", "PERP:ETH/USDC"]',
            'instruments = ["PERP:BTC/USDC", "PERP:BTC/USDC"]',
            "instruments must be unique",
        ),
        (
            'instruments = ["PERP:BTC/USDC", "PERP:ETH/USDC"]',
            'instruments = ["BTC", "ETH"]',
            "is not an instrument",
        ),
        (
            'instruments = ["PERP:BTC/USDC", "PERP:ETH/USDC"]',
            'instruments = ["FUTURE:BTC/USDC"]',
            "is not an instrument",
        ),
        ('internal = "SPOT:ETH/USDC"', 'internal = "SPOT:BTC/USDC"', "internal name twice"),
        ('internal = "SPOT:ETH/USDC"', 'internal = "PERP:ETH/USDC"', "not of the same kind"),
        ('internal = "SPOT:ETH/USDC"', 'internal = "ETH"', "is not an instrument"),
        ('exchange = "SPOT:UETH/USDC"', 'exchange = "@151"', "is not an instrument"),
        (
            'info_url = "https://api.hyperliquid.xyz/info"',
            'info_url = "http://api.hyperliquid.xyz/info"',
            "info_url",
        ),
        ("request_timeout_seconds = 10.0", "request_timeout_seconds = 0.0", "request_timeout"),
        (
            "heartbeat_interval_seconds = 20.0",
            "heartbeat_interval_seconds = 45.0",
            "heartbeat_interval_seconds must be below receive_timeout_seconds",
        ),
        (
            "initial_delay_seconds = 1.0",
            "initial_delay_seconds = 31.0",
            "initial_delay_seconds must not exceed maximum_delay_seconds",
        ),
        ("jitter_fraction = 0.25", "jitter_fraction = 1.5", "jitter_fraction"),
        ("flush_interval_seconds = 1.0", "flush_interval_seconds = 0.0", "flush_interval_seconds"),
        ("maximum_pending_records = 100000", "maximum_pending_records = 0", "maximum_pending"),
        ("rotation_period_seconds = 3600.0", "rotation_period_seconds = 0.5", "rotation_period"),
        ("refresh_interval_seconds = 0.5", "refresh_interval_seconds = 0.0", "refresh_interval"),
        ("levels_per_side = 15", "levels_per_side = 0", "levels_per_side"),
        ("column_width = 14", "column_width = 0", "column_width"),
        ('level = "INFO"', 'level = "LOUD"', "level"),
    ],
)
def test_invalid_setting_is_rejected(
    tmp_path: Path, default_line: str, invalid_line: str, expected_error: str
) -> None:
    settings_path = default_settings_with(tmp_path, default_line, invalid_line)

    with pytest.raises(msgspec.ValidationError, match=expected_error):
        load_settings(settings_path)

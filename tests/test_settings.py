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
    assert [
        (instrument_settings.instrument, instrument_settings.exchange_coin)
        for instrument_settings in settings.subscriptions.instruments
    ] == [("PERP:BTC/USDC", "BTC"), ("PERP:ETH/USDC", "ETH")]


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
        ('instrument = "PERP:ETH/USDC"', 'instrument = "ETH"', "is not an instrument"),
        ('instrument = "PERP:ETH/USDC"', 'instrument = "SPOT:ETH/USDC"', "spot pair"),
        ('instrument = "PERP:ETH/USDC"', 'instrument = "PERP:ETH/USDT"', "quoted in USDC"),
        ('exchange_coin = "ETH"', 'exchange_coin = "BTC"', "by its base asset"),
        ('exchange_coin = "ETH"', 'exchange_coin = ""', "exchange_coin"),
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


def test_at_least_one_instrument_is_required(tmp_path: Path) -> None:
    default_content = DEFAULT_SETTINGS_PATH.read_text()
    first_instrument = default_content.index("[[subscriptions.instruments]]")
    after_instruments = default_content.index("[reconnect]")
    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        default_content[:first_instrument]
        + "[subscriptions]\ninstruments = []\n\n"
        + default_content[after_instruments:]
    )

    with pytest.raises(msgspec.ValidationError, match="instruments"):
        load_settings(settings_path)


def test_spot_pair_is_accepted_with_its_index_on_the_exchange(tmp_path: Path) -> None:
    settings_path = default_settings_with(
        tmp_path,
        'instrument = "PERP:ETH/USDC"\nexchange_coin = "ETH"',
        'instrument = "SPOT:UBTC/USDC"\nexchange_coin = "@142"',
    )

    spot_bitcoin = load_settings(settings_path).subscriptions.instruments[1]

    assert (spot_bitcoin.instrument, spot_bitcoin.exchange_coin) == ("SPOT:UBTC/USDC", "@142")


def test_instrument_listed_twice_is_rejected(tmp_path: Path) -> None:
    settings_path = default_settings_with(
        tmp_path,
        'instrument = "PERP:ETH/USDC"\nexchange_coin = "ETH"',
        'instrument = "PERP:BTC/USDC"\nexchange_coin = "BTC"',
    )

    with pytest.raises(msgspec.ValidationError, match="instruments must be unique"):
        load_settings(settings_path)


def test_two_instruments_with_the_same_exchange_coin_are_rejected(tmp_path: Path) -> None:
    default_content = DEFAULT_SETTINGS_PATH.read_text()
    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        default_content.replace(
            'instrument = "PERP:BTC/USDC"\nexchange_coin = "BTC"',
            'instrument = "SPOT:UBTC/USDC"\nexchange_coin = "@142"',
        ).replace(
            'instrument = "PERP:ETH/USDC"\nexchange_coin = "ETH"',
            'instrument = "SPOT:UETH/USDC"\nexchange_coin = "@142"',
        )
    )

    with pytest.raises(msgspec.ValidationError, match="exchange coins must be unique"):
        load_settings(settings_path)

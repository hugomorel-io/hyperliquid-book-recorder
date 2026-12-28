import pytest

from hyperliquid_book_recorder.instruments import (
    InconsistentExchangeCoinError,
    Instrument,
    InstrumentKind,
    InvalidInstrumentError,
    check_exchange_coin,
    parse_instrument,
)
from hyperliquid_book_recorder.messages import Coin


def test_perpetual_is_parsed_into_kind_base_and_quote() -> None:
    assert parse_instrument("PERP:BTC/USDC") == Instrument(InstrumentKind.PERP, "BTC", "USDC")


def test_spot_pair_is_parsed_into_kind_base_and_quote() -> None:
    assert parse_instrument("SPOT:UBTC/USDC") == Instrument(InstrumentKind.SPOT, "UBTC", "USDC")


@pytest.mark.parametrize("text", ["PERP:BTC/USDC", "SPOT:UBTC/USDC", "PERP:kPEPE/USDC"])
def test_instrument_is_written_the_way_it_is_parsed(text: str) -> None:
    assert str(parse_instrument(text)) == text


@pytest.mark.parametrize(
    "text",
    [
        "BTC",
        "BTC/USDC",
        "PERP:BTC",
        "PERP:BTC/",
        "PERP:/USDC",
        "FUTURE:BTC/USDC",
        "perp:BTC/USDC",
        "PERP:BTC/USDC ",
        "PERP:BTC/USDC/USDT",
        "PERP:BTC-USDC",
        "",
    ],
)
def test_text_that_does_not_name_kind_base_and_quote_is_rejected(text: str) -> None:
    with pytest.raises(InvalidInstrumentError, match="is not an instrument"):
        parse_instrument(text)


def test_perpetual_is_identified_on_the_exchange_by_its_base_asset() -> None:
    check_exchange_coin(parse_instrument("PERP:BTC/USDC"), Coin("BTC"))


@pytest.mark.parametrize("exchange_coin", ["ETH", "@142", "BTC/USDC", "btc"])
def test_perpetual_with_another_exchange_coin_is_rejected(exchange_coin: str) -> None:
    with pytest.raises(InconsistentExchangeCoinError, match="by its base asset"):
        check_exchange_coin(parse_instrument("PERP:BTC/USDC"), Coin(exchange_coin))


def test_perpetual_quoted_in_another_asset_than_usdc_is_rejected() -> None:
    with pytest.raises(InconsistentExchangeCoinError, match="quoted in USDC"):
        check_exchange_coin(parse_instrument("PERP:BTC/USDT"), Coin("BTC"))


@pytest.mark.parametrize(
    ("instrument", "exchange_coin"),
    [("SPOT:UBTC/USDC", "@142"), ("SPOT:HYPE/USDE", "@255"), ("SPOT:PURR/USDC", "PURR/USDC")],
)
def test_spot_pair_is_identified_by_its_index_or_by_its_name(
    instrument: str, exchange_coin: str
) -> None:
    check_exchange_coin(parse_instrument(instrument), Coin(exchange_coin))


@pytest.mark.parametrize("exchange_coin", ["UBTC", "BTC", "142", "@", "@142x", "USDC/UBTC"])
def test_spot_pair_with_an_exchange_coin_of_another_form_is_rejected(exchange_coin: str) -> None:
    with pytest.raises(InconsistentExchangeCoinError, match="spot pair"):
        check_exchange_coin(parse_instrument("SPOT:UBTC/USDC"), Coin(exchange_coin))

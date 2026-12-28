import pytest

from hyperliquid_book_recorder.instruments import (
    Instrument,
    InstrumentKind,
    InvalidInstrumentError,
    parse_instrument,
)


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

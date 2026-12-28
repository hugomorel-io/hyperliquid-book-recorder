import pytest
from captured_metadata import CAPTURED_METADATA

from hyperliquid_book_recorder.exchange_metadata import (
    AmbiguousInstrumentError,
    ExchangeMetadata,
    InconsistentExchangeMetadataError,
    PerpetualAsset,
    PerpetualsMetadata,
    ResolvedInstrument,
    SpotMetadata,
    SpotPair,
    SpotToken,
    UnknownInstrumentError,
    resolve_instrument,
    resolve_instruments,
)
from hyperliquid_book_recorder.instruments import parse_instrument
from hyperliquid_book_recorder.messages import Coin


def exchange_coin_of(instrument: str, metadata: ExchangeMetadata = CAPTURED_METADATA) -> Coin:
    return resolve_instrument(parse_instrument(instrument), metadata).exchange_coin


@pytest.mark.parametrize(
    ("instrument", "exchange_coin"),
    [("PERP:BTC/USDC", "BTC"), ("PERP:ETH/USDC", "ETH"), ("PERP:kPEPE/USDC", "kPEPE")],
)
def test_perpetual_is_identified_by_its_base_asset(instrument: str, exchange_coin: str) -> None:
    assert exchange_coin_of(instrument) == exchange_coin


@pytest.mark.parametrize(
    ("instrument", "exchange_coin"),
    [
        ("SPOT:UBTC/USDC", "@142"),
        ("SPOT:UETH/USDC", "@151"),
        ("SPOT:UBTC/USDH", "@234"),
        ("SPOT:HYPE/USDE", "@255"),
    ],
)
def test_spot_pair_is_identified_by_the_index_of_its_base_and_quote_tokens(
    instrument: str, exchange_coin: str
) -> None:
    assert exchange_coin_of(instrument) == exchange_coin


def test_the_one_spot_pair_the_exchange_names_keeps_its_name() -> None:
    assert exchange_coin_of("SPOT:PURR/USDC") == "PURR/USDC"


def test_spot_bitcoin_does_not_exist_under_the_name_of_the_perpetual() -> None:
    with pytest.raises(UnknownInstrumentError, match="SPOT:BTC/USDC is not listed"):
        exchange_coin_of("SPOT:BTC/USDC")


@pytest.mark.parametrize(
    "instrument", ["PERP:NOTLISTED/USDC", "PERP:UBTC/USDC", "SPOT:USDC/UBTC", "SPOT:UBTC/USDE"]
)
def test_instrument_the_exchange_does_not_list_is_rejected(instrument: str) -> None:
    with pytest.raises(UnknownInstrumentError, match="is not listed"):
        exchange_coin_of(instrument)


def test_perpetual_quoted_in_another_asset_than_the_collateral_is_rejected() -> None:
    with pytest.raises(UnknownInstrumentError, match="quotes its perpetuals in USDC"):
        exchange_coin_of("PERP:BTC/USDH")


def test_delisted_perpetual_is_rejected() -> None:
    with pytest.raises(UnknownInstrumentError, match="PERP:MATIC/USDC is delisted"):
        exchange_coin_of("PERP:MATIC/USDC")


def test_two_tokens_with_the_same_name_make_the_spot_pair_ambiguous() -> None:
    metadata = ExchangeMetadata(
        perpetuals=PerpetualsMetadata(universe=(), collateral_token_index=0),
        spot=SpotMetadata(
            tokens=(SpotToken("USDC", 0), SpotToken("TWIN", 1), SpotToken("TWIN", 2)),
            universe=(SpotPair(Coin("@1"), (1, 0)), SpotPair(Coin("@2"), (2, 0))),
        ),
    )

    with pytest.raises(AmbiguousInstrumentError, match=r"SPOT:TWIN/USDC matches .*@1.*@2"):
        exchange_coin_of("SPOT:TWIN/USDC", metadata)


def test_collateral_token_missing_from_the_spot_tokens_is_reported() -> None:
    metadata = ExchangeMetadata(
        perpetuals=PerpetualsMetadata(
            universe=(PerpetualAsset(Coin("BTC")),), collateral_token_index=7
        ),
        spot=SpotMetadata(tokens=(SpotToken("USDC", 0),), universe=()),
    )

    with pytest.raises(InconsistentExchangeMetadataError, match="collateral token 7"):
        exchange_coin_of("PERP:BTC/USDC", metadata)


def test_configured_instruments_are_resolved_in_their_order() -> None:
    resolved = resolve_instruments(["SPOT:UBTC/USDC", "PERP:BTC/USDC"], CAPTURED_METADATA)

    assert resolved == (
        ResolvedInstrument(parse_instrument("SPOT:UBTC/USDC"), Coin("@142")),
        ResolvedInstrument(parse_instrument("PERP:BTC/USDC"), Coin("BTC")),
    )

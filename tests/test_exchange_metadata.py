from pathlib import Path

import pytest
from captured_metadata import CAPTURED_METADATA

from hyperliquid_book_recorder.exchange_metadata import (
    AmbiguousInstrumentError,
    ExchangeMetadata,
    InconsistentExchangeMetadataError,
    MetadataInstrumentService,
    PerpetualAsset,
    PerpetualsMetadata,
    SpotMetadata,
    SpotPair,
    SpotToken,
    UnknownInstrumentError,
)
from hyperliquid_book_recorder.instruments import (
    ResolvedInstrument,
    parse_instrument,
    resolve_instruments,
)
from hyperliquid_book_recorder.messages import Coin
from hyperliquid_book_recorder.settings import InstrumentMapEntrySettings, load_settings

SPOT_BITCOIN_UNDER_ITS_INTERNAL_NAME = InstrumentMapEntrySettings(
    internal="SPOT:BTC/USDC", exchange="SPOT:UBTC/USDC"
)


def exchange_coin_of(
    instrument: str,
    metadata: ExchangeMetadata = CAPTURED_METADATA,
    *instrument_map: InstrumentMapEntrySettings,
) -> Coin:
    instrument_service = MetadataInstrumentService(metadata, instrument_map)
    return instrument_service.resolve(parse_instrument(instrument)).exchange_coin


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


def test_spot_bitcoin_does_not_exist_on_the_exchange_under_the_name_of_the_perpetual() -> None:
    with pytest.raises(UnknownInstrumentError, match="SPOT:BTC/USDC is not listed"):
        exchange_coin_of("SPOT:BTC/USDC")


def test_internal_name_is_resolved_through_the_instrument_map() -> None:
    instrument_service = MetadataInstrumentService(
        CAPTURED_METADATA, [SPOT_BITCOIN_UNDER_ITS_INTERNAL_NAME]
    )

    assert instrument_service.resolve(parse_instrument("SPOT:BTC/USDC")) == ResolvedInstrument(
        instrument=parse_instrument("SPOT:BTC/USDC"),
        exchange_instrument=parse_instrument("SPOT:UBTC/USDC"),
        exchange_coin=Coin("@142"),
    )


def test_instrument_absent_from_the_map_is_looked_up_under_its_own_name() -> None:
    coin = exchange_coin_of(
        "PERP:BTC/USDC", CAPTURED_METADATA, SPOT_BITCOIN_UNDER_ITS_INTERNAL_NAME
    )

    assert coin == "BTC"


def test_internal_name_mapped_to_an_instrument_the_exchange_does_not_list_is_rejected() -> None:
    wrong_entry = InstrumentMapEntrySettings(internal="SPOT:BTC/USDC", exchange="SPOT:WBTC/USDC")

    with pytest.raises(UnknownInstrumentError, match="SPOT:WBTC/USDC is not listed"):
        exchange_coin_of("SPOT:BTC/USDC", CAPTURED_METADATA, wrong_entry)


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
    instrument_service = MetadataInstrumentService(
        CAPTURED_METADATA, [SPOT_BITCOIN_UNDER_ITS_INTERNAL_NAME]
    )

    resolved = resolve_instruments(["SPOT:BTC/USDC", "PERP:BTC/USDC"], instrument_service)

    assert [(str(each.instrument), each.exchange_coin) for each in resolved] == [
        ("SPOT:BTC/USDC", "@142"),
        ("PERP:BTC/USDC", "BTC"),
    ]


def test_instrument_map_of_the_default_settings_resolves_against_the_captured_metadata() -> None:
    default_settings = load_settings(Path(__file__).parent.parent / "config" / "default.toml")
    instrument_service = MetadataInstrumentService(
        CAPTURED_METADATA, default_settings.instrument_map
    )

    resolved = resolve_instruments(
        [*default_settings.subscriptions.instruments, "SPOT:BTC/USDC", "SPOT:ETH/USDC"],
        instrument_service,
    )

    assert [(str(each.instrument), each.exchange_coin) for each in resolved] == [
        ("PERP:BTC/USDC", "BTC"),
        ("PERP:ETH/USDC", "ETH"),
        ("SPOT:BTC/USDC", "@142"),
        ("SPOT:ETH/USDC", "@151"),
    ]

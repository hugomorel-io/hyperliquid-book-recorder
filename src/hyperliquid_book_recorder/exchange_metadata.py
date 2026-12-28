from collections.abc import Sequence
from dataclasses import dataclass

import msgspec

from hyperliquid_book_recorder.instruments import (
    Instrument,
    InstrumentKind,
    ResolvedInstrument,
    parse_instrument,
)
from hyperliquid_book_recorder.messages import Coin
from hyperliquid_book_recorder.settings import InstrumentMapEntrySettings

# Only the fields that identify an instrument are read, and unknown ones are accepted: the
# exchange adds optional fields to its metadata, some present on a few entries only.


class PerpetualAsset(msgspec.Struct, frozen=True):
    name: Coin
    is_delisted: bool = msgspec.field(name="isDelisted", default=False)


class PerpetualsMetadata(msgspec.Struct, frozen=True):
    universe: tuple[PerpetualAsset, ...]
    collateral_token_index: int = msgspec.field(name="collateralToken")


class SpotToken(msgspec.Struct, frozen=True):
    name: str
    index: int


class SpotPair(msgspec.Struct, frozen=True):
    name: Coin
    base_and_quote_token_indexes: tuple[int, int] = msgspec.field(name="tokens")


class SpotMetadata(msgspec.Struct, frozen=True):
    tokens: tuple[SpotToken, ...]
    universe: tuple[SpotPair, ...]


@dataclass(frozen=True, slots=True)
class ExchangeMetadata:
    perpetuals: PerpetualsMetadata
    spot: SpotMetadata


class UnknownInstrumentError(LookupError):
    pass


class AmbiguousInstrumentError(LookupError):
    pass


class InconsistentExchangeMetadataError(ValueError):
    pass


class MetadataInstrumentService:
    def __init__(
        self, metadata: ExchangeMetadata, instrument_map: Sequence[InstrumentMapEntrySettings]
    ) -> None:
        self._metadata = metadata
        self._exchange_instruments = {
            parse_instrument(entry.internal): parse_instrument(entry.exchange)
            for entry in instrument_map
        }

    def resolve(self, instrument: Instrument) -> ResolvedInstrument:
        exchange_instrument = self._exchange_instruments.get(instrument, instrument)
        return ResolvedInstrument(
            instrument, exchange_instrument, exchange_coin_of(exchange_instrument, self._metadata)
        )


def exchange_coin_of(exchange_instrument: Instrument, metadata: ExchangeMetadata) -> Coin:
    match exchange_instrument.kind:
        case InstrumentKind.PERP:
            return _perpetual_coin(exchange_instrument, metadata)
        case InstrumentKind.SPOT:
            return _spot_coin(exchange_instrument, metadata.spot)


def _perpetual_coin(instrument: Instrument, metadata: ExchangeMetadata) -> Coin:
    collateral = _collateral_token_name(metadata)
    if instrument.quote != collateral:
        raise UnknownInstrumentError(
            f"{instrument} is not listed: the exchange quotes its perpetuals in {collateral}"
        )
    assets = [asset for asset in metadata.perpetuals.universe if asset.name == instrument.base]
    if any(asset.is_delisted for asset in assets):
        raise UnknownInstrumentError(f"{instrument} is delisted")
    return _only_identifier(instrument, [asset.name for asset in assets])


def _collateral_token_name(metadata: ExchangeMetadata) -> str:
    collateral_token_index = metadata.perpetuals.collateral_token_index
    names = [token.name for token in metadata.spot.tokens if token.index == collateral_token_index]
    if len(names) != 1:
        raise InconsistentExchangeMetadataError(
            f"collateral token {collateral_token_index} of the perpetuals matches {names} "
            "in the spot tokens"
        )
    return names[0]


def _spot_coin(instrument: Instrument, spot: SpotMetadata) -> Coin:
    base_indexes = _token_indexes(instrument.base, spot)
    quote_indexes = _token_indexes(instrument.quote, spot)
    pairs = [
        pair
        for pair in spot.universe
        if pair.base_and_quote_token_indexes[0] in base_indexes
        and pair.base_and_quote_token_indexes[1] in quote_indexes
    ]
    return _only_identifier(instrument, [pair.name for pair in pairs])


def _token_indexes(token_name: str, spot: SpotMetadata) -> frozenset[int]:
    return frozenset(token.index for token in spot.tokens if token.name == token_name)


def _only_identifier(instrument: Instrument, exchange_coins: Sequence[Coin]) -> Coin:
    if not exchange_coins:
        raise UnknownInstrumentError(f"{instrument} is not listed on the exchange")
    if len(exchange_coins) > 1:
        raise AmbiguousInstrumentError(
            f"{instrument} matches several listings on the exchange: {list(exchange_coins)}"
        )
    return exchange_coins[0]

import re
from dataclasses import dataclass
from enum import StrEnum

from hyperliquid_book_recorder.messages import Coin


class InstrumentKind(StrEnum):
    PERP = "PERP"
    SPOT = "SPOT"


# The exchange margins every perpetual of its own order book in USDC: its perpetuals
# metadata names a single collateral token.
PERPETUAL_QUOTE_ASSET = "USDC"
INSTRUMENT_PATTERN = re.compile(
    rf"(?P<kind>{'|'.join(InstrumentKind)}):(?P<base>[A-Za-z0-9]+)/(?P<quote>[A-Za-z0-9]+)"
)
SPOT_PAIR_INDEX_PATTERN = re.compile(r"@[0-9]+")


class InvalidInstrumentError(ValueError):
    pass


class InconsistentExchangeCoinError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Instrument:
    kind: InstrumentKind
    base: str
    quote: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.base}/{self.quote}"


def parse_instrument(text: str) -> Instrument:
    match = INSTRUMENT_PATTERN.fullmatch(text)
    if match is None:
        raise InvalidInstrumentError(
            f"{text!r} is not an instrument: expected KIND:BASE/QUOTE with KIND one of "
            f"{list(InstrumentKind)}, for example PERP:BTC/USDC"
        )
    return Instrument(InstrumentKind(match["kind"]), match["base"], match["quote"])


def check_exchange_coin(instrument: Instrument, exchange_coin: Coin) -> None:
    match instrument.kind:
        case InstrumentKind.PERP:
            _check_perpetual_coin(instrument, exchange_coin)
        case InstrumentKind.SPOT:
            _check_spot_coin(instrument, exchange_coin)


def _check_perpetual_coin(instrument: Instrument, exchange_coin: Coin) -> None:
    if instrument.quote != PERPETUAL_QUOTE_ASSET:
        raise InconsistentExchangeCoinError(
            f"{instrument}: perpetuals are quoted in {PERPETUAL_QUOTE_ASSET}"
        )
    if exchange_coin != instrument.base:
        raise InconsistentExchangeCoinError(
            f"{instrument}: the exchange identifies a perpetual by its base asset, "
            f"{instrument.base!r}, not {exchange_coin!r}"
        )


def _check_spot_coin(instrument: Instrument, exchange_coin: Coin) -> None:
    pair_name = f"{instrument.base}/{instrument.quote}"
    if exchange_coin != pair_name and SPOT_PAIR_INDEX_PATTERN.fullmatch(exchange_coin) is None:
        raise InconsistentExchangeCoinError(
            f"{instrument}: the exchange identifies a spot pair by '@' and its index in the "
            f"spot metadata, or by its name {pair_name!r}, not {exchange_coin!r}"
        )

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from hyperliquid_book_recorder.messages import Coin


class InstrumentKind(StrEnum):
    PERP = "PERP"
    SPOT = "SPOT"


INSTRUMENT_PATTERN = re.compile(
    rf"(?P<kind>{'|'.join(InstrumentKind)}):(?P<base>[A-Za-z0-9]+)/(?P<quote>[A-Za-z0-9]+)"
)


class InvalidInstrumentError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Instrument:
    kind: InstrumentKind
    base: str
    quote: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.base}/{self.quote}"


@dataclass(frozen=True, slots=True)
class ResolvedInstrument:
    instrument: Instrument
    exchange_instrument: Instrument
    exchange_coin: Coin


class InstrumentService(Protocol):
    def resolve(self, instrument: Instrument) -> ResolvedInstrument: ...


def parse_instrument(text: str) -> Instrument:
    match = INSTRUMENT_PATTERN.fullmatch(text)
    if match is None:
        raise InvalidInstrumentError(
            f"{text!r} is not an instrument: expected KIND:BASE/QUOTE with KIND one of "
            f"{list(InstrumentKind)}, for example PERP:BTC/USDC"
        )
    return Instrument(InstrumentKind(match["kind"]), match["base"], match["quote"])


def resolve_instruments(
    instruments: Sequence[str], instrument_service: InstrumentService
) -> tuple[ResolvedInstrument, ...]:
    return tuple(
        instrument_service.resolve(parse_instrument(instrument)) for instrument in instruments
    )

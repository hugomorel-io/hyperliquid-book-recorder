import re
from dataclasses import dataclass
from enum import StrEnum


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


def parse_instrument(text: str) -> Instrument:
    match = INSTRUMENT_PATTERN.fullmatch(text)
    if match is None:
        raise InvalidInstrumentError(
            f"{text!r} is not an instrument: expected KIND:BASE/QUOTE with KIND one of "
            f"{list(InstrumentKind)}, for example PERP:BTC/USDC"
        )
    return Instrument(InstrumentKind(match["kind"]), match["base"], match["quote"])

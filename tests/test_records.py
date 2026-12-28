from hyperliquid_book_recorder.clock import WallTimeNanoseconds
from hyperliquid_book_recorder.instruments import ResolvedInstrument, parse_instrument
from hyperliquid_book_recorder.messages import Coin
from hyperliquid_book_recorder.records import InstrumentResolved, instrument_records

RESOLVED_AT_NS = WallTimeNanoseconds(1_798_390_631_340_979_000)


def test_resolved_instrument_is_recorded_with_both_names_the_coin_and_the_time() -> None:
    spot_bitcoin = ResolvedInstrument(
        instrument=parse_instrument("SPOT:BTC/USDC"),
        exchange_instrument=parse_instrument("SPOT:UBTC/USDC"),
        exchange_coin=Coin("@142"),
    )

    assert instrument_records([spot_bitcoin], RESOLVED_AT_NS) == (
        InstrumentResolved(
            instrument="SPOT:BTC/USDC",
            exchange_instrument="SPOT:UBTC/USDC",
            exchange_coin=Coin("@142"),
            resolved_at_ns=RESOLVED_AT_NS,
        ),
    )

from compression import zstd
from pathlib import Path

import msgspec

from hyperliquid_book_recorder.exchange_metadata import (
    ExchangeMetadata,
    PerpetualsMetadata,
    SpotMetadata,
)

FIXTURES_DIRECTORY = Path(__file__).parent / "fixtures"


def load_raw_metadata(fixture_name: str) -> bytes:
    return zstd.decompress((FIXTURES_DIRECTORY / fixture_name).read_bytes())


RAW_PERPETUALS_METADATA = load_raw_metadata("perpetuals_metadata.json.zst")
RAW_SPOT_METADATA = load_raw_metadata("spot_metadata.json.zst")
CAPTURED_METADATA = ExchangeMetadata(
    perpetuals=msgspec.json.decode(RAW_PERPETUALS_METADATA, type=PerpetualsMetadata),
    spot=msgspec.json.decode(RAW_SPOT_METADATA, type=SpotMetadata),
)

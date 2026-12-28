# hyperliquid-book-recorder

Records Hyperliquid's public market data, maintains a local order book from the
exchange's incremental updates, and checks that book against the full snapshots the
exchange publishes separately. Recordings can be replayed offline with the same result.

It only reads public data: no wallet, no API key, no orders.

## What it does

For each configured instrument (the BTC and ETH perpetuals by default) it:

- writes every WebSocket message to disk exactly as received, with a local receive time;
- builds the order book from the first snapshot and applies each update to it;
- compares the book with every reference snapshot of the same exchange timestamp;
- discards the book and asks for a new snapshot after a mismatch or a disconnect;
- reports message counts, reconnects, matches, mismatches and processing time.

## Requirements

- Python 3.14
- [uv](https://docs.astral.sh/uv/)

Runtime dependencies: `msgspec` and `websockets`. Development tools: `ruff`, `mypy`,
`pytest` and `hypothesis`. `uv sync` installs all of them.

## Usage

```
uv sync
```

Record until Ctrl+C. Files go to `recordings/`:

```
uv run hyperliquid-book-recorder record --settings config/default.toml
```

Record and show the live books in the terminal. Log lines go to a file so they do not
overwrite the display:

```
uv run hyperliquid-book-recorder record --settings config/default.toml --show-books 2> recorder.log
```

Replay a recording offline and print the same report as the live run:

```
uv run hyperliquid-book-recorder replay --settings config/default.toml
```

Instruments, timeouts, file rotation and display depth are set in `config/default.toml`.

An instrument is written `KIND:BASE/QUOTE` with `KIND` either `PERP` or `SPOT`, for
example `PERP:BTC/USDC`. At startup the recorder reads the exchange's public metadata and
looks each instrument up there to get the identifier it subscribes with; an instrument
the exchange does not list stops it with an error.

Every recording file starts with the instruments it holds, each with its name on the
exchange and its identifier, and `replay` prints them.

The exchange has no spot asset called BTC: spot bitcoin is listed as `UBTC/USDC`. The
`[[instrument_map]]` entries of the settings translate an internal name such as
`SPOT:BTC/USDC` into the exchange's name before the lookup.

Other Python code can read a recording as market events. `MarketEventFeed` in
`market_events.py` takes the records of a recording one at a time and returns what each
one changed: an updated book, a discarded book, or the trades received.

Run every check (format, lint, types, tests):

```
make check
```

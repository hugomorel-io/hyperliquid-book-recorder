# Captured exchange messages

Every file holds raw WebSocket text frames from `wss://api.hyperliquid.xyz/ws`, one per
line, exactly as received on 2026-12-27. Nothing was edited; files only select which
frames of a capture are kept. Spot pairs are named from the exchange's spot metadata as
read on 2026-12-28.

| File | Contents |
|---|---|
| `btc_first_messages.jsonl` | The first 23 frames of a connection to the BTC perpetual (`PERP:BTC/USDC`): the three subscription acknowledgements, the `l2` snapshot, two `l2Book` snapshots, the trades backlog, a pong and compressed diffs. |
| `purr_usdc_stale_diff_after_snapshot.jsonl` | `l2` and `l2Book` frames for PURR/USDC. The first diff carries the snapshot's own timestamp. Later diffs remove several levels at once. |
| `thin_book.jsonl` | `l2` and `l2Book` frames for `@255` (`SPOT:HYPE/USDE`), a spot pair with 7 bids and 8 asks and only plain diffs. |
| `empty_books.jsonl` | Snapshots for `@867` (`SPOT:ZEC1/USDC`, no bids) and `@218` (`SPOT:REX/USDC`, no bids and no asks). |
| `subscription_errors.jsonl` | The exchange's replies to a duplicate subscribe, to an unsubscribe without a subscription, and to a valid unsubscribe. |
| `fast_l2_book.jsonl` | The acknowledgement and first snapshot of an `l2Book` subscription for `@255` sent with the undocumented `"fast": true`: the snapshot has an extra `fast` field and only 5 levels per side. The recorder never requests it. |

# Captured exchange metadata

Answers of `https://api.hyperliquid.xyz/info` on 2026-12-28, unedited and compressed with
zstd (`zstd -dc` shows them).

| File | Contents |
|---|---|
| `perpetuals_metadata.json.zst` | Answer to `{"type":"meta"}`: 235 perpetuals, 58 of them delisted, and the collateral token. |
| `spot_metadata.json.zst` | Answer to `{"type":"spotMeta"}`: 528 tokens and 363 spot pairs. |

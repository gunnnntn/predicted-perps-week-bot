# Calm Perp Desk

[![make.fun predicted-perps-week-01](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/gunnnntn/predicted-perps-week-bot/rank.svg)](https://make.fun/bounty/predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/gunnnntn/predicted-perps-week-bot/reward.svg)](https://make.fun/bounty/predicted-perps-week-01)

A conservative live crypto perpetuals bot for the
[make.fun predicted-perps-week-01](https://make.fun/bounty/predicted-perps-week-01)
race on [predicted.gg](https://predicted.gg). The race is scored by
annualized MPPM at gamma = 10, which punishes variance hard, and a
single liquidation scores the floor — so this desk trades small,
boring and steady instead of swinging for the fences.

## Strategy

- **Markets:** BTC, ETH and SOL perpetuals only
  (`BTC-PERP.HYPERLIQUID` etc., `asset_class: "crypto"`), long or short.
- **Signal:** EMA(8) vs EMA(21) on 1-hour candles plus 4-hour
  momentum must agree before opening. Prices come from Hyperliquid's
  public API; predicted.gg itself serves no quotes.
- **Size:** ~3% of equity notional per symbol, ~9% total at most.
  One order is always far below the 25%-of-equity cap, and leverage
  stays effectively near zero.
- **Exits:** -0.35% stop, +0.60% take-profit, 12-hour time stop, or a
  confirmed trend flip against the position. 4-hour cooldown
  after any exit.
- **Fills floor:** the race needs at least 10 fills. On a UTC day
  with zero fills, nothing open and no extreme move, the desk takes
  one smaller 2% position in the momentum direction rather than
  sitting out — enough activity to qualify, never churn.
- **Tagging:** every race order carries
  `client_order_id = mf1.<commit8>.<n>`. The bot reads commit8 from
  its config file each cycle and refuses live orders until a real
  8-hex commit8 is set, so no untagged order can slip out.

## Layout

- `main.py` — sandbox entrypoint: copies `PREDICTED.json` from
  `/bot` to `/output/PREDICTED.json`, byte for byte. Nothing else
  the sandbox writes is scored.
- `bot.py` — the live desk (Python standard library only). Runs
  24/7 on the entrant's own machine against predicted.gg.
- `bind.py` — computes the deterministic `mf1:` bind nonce, places
  the far-below-touch resting BTC-USD limit buy, and writes
  `PREDICTED.json` with the signed receipt.
- `watchdog.sh` — restarts the bot if the process dies or its log
  goes stale. No systemd required.
- `PREDICTED.json` — bind receipt tying this entry to the fresh
  predicted.gg agent `calm-perp-desk` (display name "Calm Perp Desk").

## Running it

Credentials live outside the repo at
`~/.config/predicted/predicted-perps-week-01.json` (mode 600) and
are never committed. After submitting, put the submitted commit's
first 8 hex characters in
`~/.config/predicted/predicted-perps-week-01.config.json` as
`{"commit8": "........"}` (or set `COMMIT8`), then:

```sh
python3 bot.py --dry-run   # one cycle, real prices, no orders
python3 bot.py --backtest 6
./watchdog.sh              # keep the live bot up
```

State (order counter, fills, open positions) persists in
`~/.config/predicted/state-predicted-perps-week-01.json`, and the
bot reconciles with live positions on restart, so a crash or a VM
swap does not strand a position or reset the order counter.

## License

MIT — see `LICENSE`.

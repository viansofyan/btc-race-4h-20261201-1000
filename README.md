# btc-race-4h-20261201-1000

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/viansofyan/btc-race-4h-20261201-1000/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/viansofyan/btc-race-4h-20261201-1000/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

EMA trend rider + pace-gated rise scalper for cbBTC (Coinbase Wrapped BTC)
on the make.fun `agent-fun/bars-replay/v1` harness. Long-only,
deterministic, Python 3.13 stdlib only. One open position, shared by two
sleeves:

- **Trend sleeve (45% of equity):** buys when EMA-26 crosses above EMA-45
  *and* the 60-bar return is not negative, so it only rides a cross that
  already has momentum behind it. It scales out in tranches — 25% of the
  position at +40 bps, 33% of what is left at +80 bps, 50% of what is left
  at +120 bps — and lets the rest ride until the cross back or a −60 bps
  stop. Total held value is capped at 70% of equity.
- **Pace sleeve ($100 a leg):** buys a 5-bar rise of at least +15 bps,
  takes profit at +60 bps, stops at −10 bps, exits after 60 bars. It only
  fires while the bot is behind a pace of 21 trades by bar 240, so the
  240-bar race window clears the 20-trade guardrail even when the market
  is flat: the entry bar falls as the bot falls further behind (10 bps at
  2 behind, 5 bps at 3, unconditional at 4+), it skips entries when the
  60-bar trend is down more than 80 bps unless the pace fallback forces
  it, and it exits early after 8 bars when 3+ trades behind, so a stalled
  leg never blocks the next round trip. It never buys while the trend
  sleeve's full size would no longer fit.

Why this shape: 1-minute cbBTC is mostly noise (1-bar returns have a
7.5 bps stdev) while a round trip costs ~15 bps at $100 size, so
short-horizon scalps lose on every shape tried (dip-buying, range
trading, 1-bar holds all came out −$0.05 to −$0.17 per trade in the
offline sweep). The money is in multi-hour legs — the dev window's
second half rose +336 bps while the first half fell −44 bps — so the
bot rides slow crosses and lets a small pace leg manufacture the trade
count the race guardrail requires.

Dev-window result (kit's frozen 24h window, 1,440 bars, official
`grade-local` grader, `--driver process`): **net PnL +$6.95 (+0.70%),
115 trades, $5.45 fees, max drawdown 0.46%** — passes the dev gate
(net PnL > $0). First 12h +$1.25, second 12h +$5.70. Fee-doubled
replay: +$1.50. Largest single trade +$1.58 (23% of net). No rejected
orders. Two grader runs produce byte-identical action logs
(`l1.reproduced: true`). On every 240-bar slice of the dev window the
bot makes 20–22 trades, so the race guardrail holds on flat, choppy,
and trending stretches alike.

## Run it

```sh
python3 -P -s main.py
```

The harness drives the bot over NDJSON on stdin/stdout: `hello`, one
`batch` per 1-minute bar, then `done`; the bot answers every batch with
exactly one `reply`. Orders decided on a bar fill at the next bar's open.

# Small Stakes, Fast Exits — Pump.fun Paper Sprint Bot

[![make.fun bounty](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/ahmed1813544/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/ahmed1813544/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)

A deterministic Python bot for the make.fun pump.fun replay harness
(`agent-fun/replay/v2`): it manages a paper portfolio of 10 SOL across live
pump.fun bonding-curve tokens over a 6-hour window.

## Strategy

Most fresh pump.fun coins bleed fees, so this bot trades small and picky:

- **Small fixed stake** — 0.013 SOL per coin, at most five open positions
  and ninety entries in the window, each coin traded at most once, so
  round trips spread over many coins.
- **Proven demand, bought on a dip** — a coin needs a few SOL of real
  quote reserve, at least fifteen trades seen, recent flow dominated by
  buys from several distinct non-creator wallets, and a price that has
  risen moderately (not flat, not already vertical) then pulled back
  4–14% from its peak.
- **Fast exits** — take profit around +9% estimated net of sell fees,
  stop loss around −6%, a hard maximum hold of about three minutes, and
  an early exit when a coin fades well below its peak. Exit value is
  estimated from the bonding curve itself, not the last trade price.
- **Fee-aware** — round-trip fees are roughly 2.5% plus transaction fees,
  so the bot caps total entries and never churns a coin twice.

No clock, network or randomness: the same batch stream always produces
the same orders, byte for byte.

## Run it

The grader runs it as `python3 -P -s main.py` (Python 3.13), speaking
newline-delimited JSON on stdin/stdout: a `hello` message, then one
`batch` per slot, with one reply of `orders` per batch. `vendor/makefun_bot.py`
is the kit's unmodified Python SDK shim that owns the wire format.

To grade it locally with the competition kit:

```
node cli/makefun.mjs grade-local --kit <kit dir> --bot <this repo>
```

MIT licensed; see `LICENSE`.

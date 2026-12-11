"""Sharpest paper-sprint bot: small, selective, fast round trips on pump.fun.

Idea, in one paragraph: most fresh pump.fun coins bleed fees, so this bot
only spends a small fixed stake (0.013 SOL) on coins that have already shown
real demand -- a few SOL of real quote reserve, repeated buys from several
different wallets, and a price that has climbed moderately without going
vertical, then dipped a few percent off its peak. It holds at most five
coins, takes a modest profit quickly, cuts
a loss quickly, and never sits in a coin for long. Every coin is traded at
most once, which spreads the required round trips over many different coins
instead of churning one. Nothing here reads the clock, the network or any
random source: the same hello/batch/orders stream in a given slot order
always produces the same orders out.

Wire protocol: agent-fun/replay/v2 via vendor/makefun_bot.py. The harness
sends hello, then one batch per slot (events, marks, fills, account), and
expects one reply of orders per batch. Orders fill two slots later, so
entry slippage is capped and exit slippage is left wide.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- sizing -------------------------------------------------------------
STAKE = 13_000_000            # 0.013 SOL per coin; small on purpose
MIN_STAKE = 11_000_000        # never buy below the 0.01 SOL guardrail size
MAX_TOTAL_BUYS = 90           # hard cap on entries for the whole window

# --- entry filter -------------------------------------------------------
MIN_REAL_RESERVE = 4_000_000_000    # 4 SOL real quote: cap allows stake
MAX_REAL_RESERVE = 90_000_000_000   # skip near-graduation coins
MIN_TRADES_SEEN = 15
MIN_AGE_SLOTS = 15
MAX_AGE_SLOTS = 6_000               # roughly 40 minutes at 0.4s slots
FLOW_WINDOW = 24                    # recent trades kept per coin
MIN_BUY_SHARE = 0.70                # buy volume share of recent flow
MIN_DISTINCT_BUYERS = 5
MIN_RISE = 1.10                     # price vs first price we saw
MAX_RISE = 2.00                     # already vertical: someone else's exit
MAX_OFF_PEAK = 0.14                 # not more than 14% below its peak
MIN_OFF_PEAK = 0.04                 # but at least 4% off it: buy the dip
BUY_SLIPPAGE_BPS = 350

# --- exit rules ---------------------------------------------------------
TAKE_PROFIT = 1.09            # estimated net proceeds vs cost
STOP_LOSS = 0.94
MAX_HOLD_SLOTS = 450          # about three minutes, then leave anyway
SELL_SLIPPAGE_BPS = 1_500
FEE_BPS_EACH_SIDE = 125       # 95 protocol + 30 creator, fallback rates


class Coin:
    """Rolling picture of one mint, built only from batches we receive."""

    __slots__ = (
        "first_price", "peak_price", "last_price", "trades", "flow",
        "buyers", "creator", "born_slot", "tried",
    )

    def __init__(self, slot):
        self.first_price = None
        self.peak_price = 0.0
        self.last_price = 0.0
        self.trades = 0
        self.flow = deque(maxlen=FLOW_WINDOW)   # (is_buy, lamports, user)
        self.buyers = set()
        self.creator = None
        self.born_slot = slot
        self.tried = False

    def note_trade(self, event, price):
        self.trades += 1
        self.last_price = price
        if self.first_price is None:
            self.first_price = price
        if price > self.peak_price:
            self.peak_price = price
        amount = int(event.get("quote_amount") or event.get("sol_amount") or 0)
        is_buy = bool(event.get("is_buy"))
        user = event.get("user")
        self.flow.append((is_buy, amount, user))
        if is_buy and user:
            self.buyers.add(user)

    def buy_share(self):
        buy = sum(a for b, a, _ in self.flow if b)
        total = sum(a for _, a, _ in self.flow)
        return (buy / total) if total > 0 else 0.0

    def recent_buyers(self):
        return {u for b, _, u in self.flow if b and u and u != self.creator}


coins = {}
entry_slot = {}       # mint -> slot we decided to buy it
buys_sent = 0


def curve_price(curve):
    """Quote per token from virtual reserves; 0 when unknown."""
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def estimated_exit_lamports(curve, token_amount):
    """What selling token_amount would roughly return, net of sell fees.

    On a constant-product curve the quote out is
    virtual_quote * tokens / (virtual_token + tokens). Fees come off that.
    """
    if curve is None or token_amount <= 0:
        return 0
    denom = curve.virtual_token_reserves + token_amount
    if denom <= 0:
        return 0
    gross = curve.virtual_quote_reserves * token_amount // denom
    return gross * (10_000 - FEE_BPS_EACH_SIDE) // 10_000


def sell_orders(state, batch):
    """Exits first: free the position slots before looking for entries."""
    orders = []
    pending_sells = {
        p.order["mint"] for p in state.pending.values() if p.order["side"] == "sell"
    }
    for mint in sorted(state.positions):
        if mint in pending_sells:
            continue
        holding = state.positions[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        cost = max(holding.cost_lamports, 1)
        value = estimated_exit_lamports(curve, holding.token_amount)
        ratio = value / cost
        held_for = batch["slot"] - entry_slot.get(mint, batch["slot"])
        coin = coins.get(mint)
        fading = (
            coin is not None
            and coin.peak_price > 0
            and coin.last_price < coin.peak_price * 0.82
            and ratio < 1.02
        )
        if ratio >= TAKE_PROFIT or ratio <= STOP_LOSS or held_for >= MAX_HOLD_SLOTS or fading:
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": SELL_SLIPPAGE_BPS,
            })
    return orders


def looks_worth_a_stake(state, mint, coin, slot):
    """The entry filter: proven demand, moderate rise, still near its peak."""
    curve = state.curves.get(mint)
    if curve is None or curve.complete or coin.tried:
        return False
    if not (MIN_REAL_RESERVE <= curve.real_quote_reserves <= MAX_REAL_RESERVE):
        return False
    if coin.trades < MIN_TRADES_SEEN:
        return False
    age = slot - coin.born_slot
    if coin.born_slot is not None and not (MIN_AGE_SLOTS <= age <= MAX_AGE_SLOTS):
        return False
    if coin.first_price is None or coin.first_price <= 0 or coin.last_price <= 0:
        return False
    rise = coin.last_price / coin.first_price
    if not (MIN_RISE <= rise <= MAX_RISE):
        return False
    if coin.peak_price > 0 and coin.last_price < coin.peak_price * (1.0 - MAX_OFF_PEAK):
        return False
    if coin.peak_price > 0 and coin.last_price > coin.peak_price * (1.0 - MIN_OFF_PEAK):
        return False
    if coin.buy_share() < MIN_BUY_SHARE:
        return False
    if len(coin.recent_buyers()) < MIN_DISTINCT_BUYERS:
        return False
    return True


def on_batch(state, batch):
    global buys_sent
    slot = batch["slot"]

    # Fold this slot's events into our per-coin picture before deciding.
    touched = []
    for event in batch["events"]:
        mint = event["mint"]
        coin = coins.get(mint)
        if coin is None:
            coin = Coin(event.get("slot", slot))
            coins[mint] = coin
        if event["event"] == "CreateEvent":
            coin.born_slot = event.get("slot", slot)
            coin.creator = event.get("creator") or event.get("user")
        elif event["event"] == "TradeEvent":
            price = curve_price(state.curves.get(mint))
            if price > 0:
                coin.note_trade(event, price)
                touched.append(mint)

    orders = sell_orders(state, batch)
    caps = state.hello["caps"]
    room = caps["max_open_positions"] - state.committed_position_count()
    # A sell decided this slot does not free its slot until it fills, so
    # only count positions we already know are gone.
    free_cash = state.free_cash_lamports()
    tx_fee = state.tx_fee_lamports()
    seen_this_batch = set()

    for mint in touched:
        if room <= 0 or buys_sent >= MAX_TOTAL_BUYS:
            break
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        if mint in seen_this_batch or mint in state.positions:
            continue
        seen_this_batch.add(mint)
        coin = coins[mint]
        if not looks_worth_a_stake(state, mint, coin, slot):
            continue
        amount = min(STAKE, state.max_buy_lamports(mint))
        if amount < MIN_STAKE or free_cash < amount + tx_fee:
            continue
        coin.tried = True
        entry_slot[mint] = slot
        buys_sent += 1
        room -= 1
        free_cash -= amount + tx_fee
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": amount,
            "max_slippage_bps": BUY_SLIPPAGE_BPS,
        })
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)

#!/usr/bin/env python3
"""Pump.fun 6h free paper replay bot (agent-fun/replay/v2).

Protocol notes from the kit shim: the harness sends a hello, then
one batch per slot; each batch carries fills, account, marks and
events, and the bot answers with orders for that slot. Orders fill
two slots later (latency), every order pays base+priority fees,
protocol+creator fees are about 125 bps a side, buys are capped
at 1% of a curve's real quote reserves, at most 5 positions may
be open, and the guardrails demand round trips of at least
0.01 SOL on at least 20 coins with drawdown under 50%. Ranking
is net PnL and only a positive net PnL can take a prize, so the
bot's first job is to not bleed fees on noise.

Lessons from our earlier pump entries: a capital-preservation
tuning still lost about 0.23 SOL on the dev window because it
traded too often on weak momentum and paid the 2.5% round-trip
fee toll again and again. This version is deliberately pickier:

* Entry only on proven flow: a curve must already hold real
  quote reserves in a liquid band, have printed many trades, and
  show its reserves growing over a recent slot window — fresh
  launches and dead curves are both skipped.
* Size is meaningful but bounded: about 0.08 SOL, never above
  the 1%-of-reserves cap, so a winner actually moves net PnL
  while one rug cannot sink the book.
* Exits are mechanical: take profit, hard stop, a trailing stop
  once a trade is well in profit, and a time stop so capital
  recycles into the next setup and the 20-coin guardrail is met
  with real round trips rather than dust.
* At most 4 concurrent positions, keeping one slot of headroom
  under the cap, and a per-mint cooldown after any exit so the
  bot never revenge-trades the same curve.

Everything is deterministic: no clock, no environment, no random.
State is keyed by mint and every scan is sorted before orders are
chosen, so the two graded executions agree byte for byte.

Revision notes (fee arithmetic that set the thresholds): a round
trip pays roughly 125 bps of protocol+creator fees on each side
plus two transaction fees of 105,000 lamports, so a 0.08 SOL
position starts about 2.8% underwater; the +22% take-profit and
-11% stop give a payoff ratio near 2:1, meaning the bot only
needs to be right about four times in ten after fees. The +6%
reserve-growth entry bar is set well above that fee toll so the
flow being bought has already demonstrated it can move the curve
by more than the cost of joining it. Local grade-local could not
run in this environment (no Docker, no python3.13 on PATH), so
these parameters stand on the fee math and the earlier entries'
dev results rather than a fresh local score — stated plainly so
nobody mistakes them for tuned-on-the-dev-window numbers.
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
)
import makefun_bot

SOL = makefun_bot.LAMPORTS_PER_SOL

# Entry filters.
MIN_RESERVE = 4 * SOL          # liquid enough that 1% cap allows a real size
MAX_RESERVE = 90 * SOL         # past this the easy multiple is usually gone
MIN_TRADES = 25                # proven flow, not a launch snipe
GROWTH_WINDOW = 120            # slots (~48s) over which reserves must grow
MIN_GROWTH_BPS = 600           # +6% reserve growth over the window
MAX_AGE_SLOTS = 9000           # ignore stale curves (~1h old)

# Sizing and exits.
BUY_LAMPORTS = 80_000_000      # 0.08 SOL per position
MAX_POSITIONS = 4
TAKE_PROFIT_BPS = 2200         # +22%
STOP_LOSS_BPS = -1100          # -11%
TRAIL_ARM_BPS = 1200           # trailing stop arms at +12%
TRAIL_GIVEBACK_BPS = 700       # exit if it gives back 7 points from peak
TIME_STOP_SLOTS = 1800         # ~12 minutes, then recycle
COOLDOWN_SLOTS = 2400          # no re-entry on the same mint for ~16 min
SLIPPAGE_BPS = 800

# mint -> list of (slot, real_quote_reserves), pruned to the window.
history = {}
# mint -> dict(entry_slot, peak_bps) for positions we opened.
open_meta = {}
# mint -> slot of last exit (cooldown).
last_exit = {}


def price_bps(state, mint):
    """Current mark value of the position vs its cost, in bps."""
    pos = state.positions.get(mint)
    curve = state.curves.get(mint)
    if pos is None or curve is None or pos.cost_lamports <= 0:
        return 0
    if curve.virtual_token_reserves <= 0:
        return 0
    # Spot value of the tokens at curve reserves (before sell fees).
    value = (
        pos.token_amount
        * curve.virtual_quote_reserves
        // curve.virtual_token_reserves
    )
    return (value - pos.cost_lamports) * 10_000 // pos.cost_lamports


def record_history(state):
    slot = state.slot
    for mint, curve in state.curves.items():
        if curve.complete:
            continue
        hist = history.setdefault(mint, [])
        if hist and hist[-1][0] == slot:
            hist[-1] = (slot, curve.real_quote_reserves)
        else:
            hist.append((slot, curve.real_quote_reserves))
        # Keep only what the growth window needs, plus one anchor.
        cutoff = slot - GROWTH_WINDOW - 30
        while len(hist) > 2 and hist[1][0] <= cutoff:
            hist.pop(0)


def growth_bps(mint, slot):
    hist = history.get(mint) or []
    if len(hist) < 2:
        return None
    now_slot, now_res = hist[-1]
    if now_slot != slot or now_res <= 0:
        return None
    anchor = None
    for s, r in hist:
        if s <= slot - GROWTH_WINDOW:
            anchor = (s, r)
        else:
            break
    if anchor is None or anchor[1] <= 0:
        return None
    return (now_res - anchor[1]) * 10_000 // anchor[1]


def exit_orders(state):
    orders = []
    for mint in sorted(state.positions):
        meta = open_meta.setdefault(
            mint, {"entry_slot": state.slot, "peak_bps": 0}
        )
        pnl = price_bps(state, mint)
        meta["peak_bps"] = max(meta["peak_bps"], pnl)
        held = state.slot - meta["entry_slot"]
        reason = None
        if pnl >= TAKE_PROFIT_BPS:
            reason = "take-profit"
        elif pnl <= STOP_LOSS_BPS:
            reason = "stop-loss"
        elif (
            meta["peak_bps"] >= TRAIL_ARM_BPS
            and pnl <= meta["peak_bps"] - TRAIL_GIVEBACK_BPS
        ):
            reason = "trailing-stop"
        elif held >= TIME_STOP_SLOTS:
            reason = "time-stop"
        if reason is None:
            continue
        pos = state.positions[mint]
        orders.append(
            {
                "side": "sell",
                "mint": mint,
                "token_amount": pos.token_amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            }
        )
        last_exit[mint] = state.slot
        open_meta.pop(mint, None)
    return orders


def entry_orders(state, slots_free):
    if slots_free <= 0:
        return []
    candidates = []
    for mint in sorted(state.curves):
        curve = state.curves[mint]
        if curve.complete or mint in state.positions:
            continue
        if state.slot - last_exit.get(mint, -10**9) < COOLDOWN_SLOTS:
            continue
        if not (MIN_RESERVE <= curve.real_quote_reserves <= MAX_RESERVE):
            continue
        if curve.trades < MIN_TRADES:
            continue
        if (
            curve.created_slot is not None
            and state.slot - curve.created_slot > MAX_AGE_SLOTS
        ):
            continue
        growth = growth_bps(mint, state.slot)
        if growth is None or growth < MIN_GROWTH_BPS:
            continue
        candidates.append((-growth, mint))
    candidates.sort()
    orders = []
    cash = state.free_cash_lamports()
    for _neg_growth, mint in candidates:
        if len(orders) >= slots_free:
            break
        cap = state.max_buy_lamports(mint)
        size = min(BUY_LAMPORTS, cap)
        if size < 20_000_000:  # below 0.02 SOL the fees eat the trade
            continue
        if size + state.tx_fee_lamports() > cash:
            continue
        cash -= size + state.tx_fee_lamports()
        orders.append(
            {
                "side": "buy",
                "mint": mint,
                "quote_lamports": size,
                "max_slippage_bps": SLIPPAGE_BPS,
            }
        )
        open_meta[mint] = {"entry_slot": state.slot, "peak_bps": 0}
    return orders


def on_batch(state, batch):
    record_history(state)
    orders = exit_orders(state)
    committed = state.committed_position_count()
    # Sells decided this slot do not free a position slot until
    # they fill, so entries only use genuinely free capacity.
    slots_free = MAX_POSITIONS - committed
    orders.extend(entry_orders(state, slots_free))
    return orders[: state.hello["caps"]["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)

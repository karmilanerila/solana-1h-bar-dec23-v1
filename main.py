"""Solana 1H bar paper sprint bot (Dec 23): vol-adjusted momentum, breadth-scaled.

Final window is 72 hourly bars, long-only, 25% per-symbol cap, 10 bps fee +
5 bps slippage + pool impact per side, fills at the next bar open, guardrails
>=8 trades and max drawdown <=25%, and a prize only for beating the equal-weight
buy-and-hold baseline. Design chosen from local simulation on the kit dev
window (sliding cold 72h windows, warmup+72h windows, and block-bootstrap
regimes; see REPORT.md):

- Rebalance every 12 scored bars. Rank the 7 assets by a 50/50 blend of 12h and
  48h returns (shorter lookbacks while history builds, so a cold start trades),
  divided by 24h realized volatility: in a 72h window a meme name that ran on
  huge hourly swings is a worse hold than a steadier name with the same return.
- Hold the top 3 positive-score names. Per-name weight is the 25% cap scaled
  by market breadth (fraction of the 7 assets up over the long lookback), so
  exposure is full only in a broad uptrend and near-cash in a broad downtrend,
  which is how the bot can beat buy-and-hold, fully invested in every regime.
- A small rotating 3% sleeve in a non-target name keeps the trade count safely
  above the 8-trade guardrail in any regime at trivial cost (~15 bps on 3%).
- Positions outside the target are sold whole; kept positions are adjusted only
  when off target by more than 2% of equity, to avoid paying costs on churn.
- Sells and buys are never sent in the same reply (sell proceeds do not fund
  same-reply buys in this harness): sells go first, buys on the next bar.
Deterministic: no clock, no randomness, no network.
"""

import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# Guardrail constants (bps = basis points of equity): CAP_BPS is the hard
# 25% per-symbol cap from the kit, SLEEVE_BPS the small rotating sleeve that
# keeps trade count above the >=8-trade guardrail, and NO_CHURN_BPS the band
# below which a kept position is left alone to avoid paying fees on churn.
REBALANCE_EVERY = 12
TOP_N = 3
CAP_BPS = 2500
SLEEVE_BPS = 300
MAX_SLIPPAGE_BPS = 300
NO_CHURN_BPS = 200
MIN_HISTORY = 7
LONG_LB = 48
SHORT_LB = 12
VOL_LB = 24

closes_by_symbol = {}
queued_buys = None
rebalance_index = 0


def _ranked(state):
    """[(score, long_return, symbol)] best first, or [] without enough history."""
    rows = []
    for symbol in state.symbols:
        closes = closes_by_symbol.get(symbol, [])
        long_lb = min(LONG_LB, len(closes) - 1)
        short_lb = min(SHORT_LB, len(closes) - 1)
        if long_lb < 6 or closes[-1 - long_lb] <= 0 or closes[-1 - short_lb] <= 0:
            continue
        r_long = closes[-1] / closes[-1 - long_lb] - 1.0
        r_short = closes[-1] / closes[-1 - short_lb] - 1.0
        window = closes[-(VOL_LB + 1):]
        log_rets = [math.log(window[i] / window[i - 1])
                    for i in range(1, len(window)) if window[i - 1] > 0]
        vol = statistics.pstdev(log_rets) if len(log_rets) > 2 else 0.01
        score = (0.5 * r_short + 0.5 * r_long) / max(vol, 0.002)
        rows.append((score, r_long, symbol))
    rows.sort(key=lambda row: (-row[0], row[2]))
    return rows


def _target(state):
    """Desired weights {symbol: bps of equity} for this rebalance."""
    global rebalance_index
    ranked = _ranked(state)
    if not ranked:
        return {}
    up = sum(1 for _, r_long, _ in ranked if r_long > 0)
    weight = CAP_BPS * up // len(ranked)
    target = {}
    if weight > 0:
        for score, _, symbol in ranked[:TOP_N]:
            if score > 0:
                target[symbol] = weight
    pool = [symbol for _, _, symbol in ranked if symbol not in target]
    if pool:
        pick = pool[rebalance_index % len(pool)]
        target[pick] = target.get(pick, 0) + SLEEVE_BPS
    rebalance_index += 1
    return target


def _sell_orders(state, target):
    orders = []
    band = state.equity * NO_CHURN_BPS // 10000
    for symbol, holding in sorted(state.positions.items()):
        have = state.value(symbol, holding.qty)
        if have <= 0:
            continue
        want = state.equity * target.get(symbol, 0) // 10000
        if want == 0:
            orders.append({"side": "sell", "symbol": symbol, "qty": holding.qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
        elif have - want > band:
            qty = holding.qty * (have - want) // have
            if qty > 0:
                orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
    return orders


def _buy_orders(state, target):
    orders = []
    cash = state.cash
    band = state.equity * NO_CHURN_BPS // 10000
    for symbol in sorted(target):
        want = state.equity * target[symbol] // 10000
        holding = state.positions.get(symbol)
        have = state.value(symbol, holding.qty) if holding else 0
        spend = min(want - have, cash, state.weight_room(symbol))
        if want - have <= band or spend < 1_000_000:
            continue
        orders.append({"side": "buy", "symbol": symbol,
                       "notional_quote_units": spend,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        cash -= spend
    return orders


def on_batch(state, batch):
    global queued_buys
    for symbol in state.symbols:
        close = state.close(symbol)
        if close is not None:
            closes_by_symbol.setdefault(symbol, []).append(close)
    if state.warming_up:
        return []
    if queued_buys is not None:
        target, queued_buys = queued_buys, None
        return _buy_orders(state, target)
    if (state.seq - state.warmup_bars) % REBALANCE_EVERY != 0:
        return []
    if max((len(v) for v in closes_by_symbol.values()), default=0) < MIN_HISTORY:
        return []
    # Rebalance point: compute the breadth-scaled target, send sells first,
    # and queue the buys for the next bar (sell proceeds cannot fund
    # same-reply buys in this harness, so the two sides never mix).
    target = _target(state)
    sells = _sell_orders(state, target)
    if sells:
        queued_buys = target
        return sells
    return _buy_orders(state, target)


makefun_bars.run(on_batch)

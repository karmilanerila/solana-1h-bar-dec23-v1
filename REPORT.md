# REPORT — Solana 1H Bar Paper Sprint Dec 23 (u-bryanphan-solana-1h-bar-paper-fa2d5333)

## Kit facts
$10,000 paper start, 7 assets (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF),
long-only, 25% max weight/symbol, fee 10 bps + slippage 5 bps + pool impact
per side, fill at next bar open, guardrails >=8 trades and max drawdown <=25%.
Final window: 72 hourly bars from the deadline (2026-12-25T00:00Z), ranked by
net PnL; a prize (top 10) requires net PnL above the equal-weight buy-and-hold
house baseline, and house bots hold any paid place they finish in. At entry
time only 3 submissions existed (dev scores +212, -306, 0).

## Design choice (local simulation, next-open fills, fee+slip+impact)
Variants were compared on the kit dev window (136 bars, broad downtrend,
buy-and-hold about -$864 over the full window) using sliding cold-start 72h
windows, warmup+72h windows, and block-bootstrap regimes (joint hourly
returns resampled in 12h blocks, drift -0.1%/0/+0.1% per hour). Rejected with
data: 6-8 bar rebalancing (churn costs), an equal-weight starter position
(sell-down churn), stop-losses (no gain), top-4 (worse than top-3), and
breadth scaling capped at 5-of-7 (worse than linear in the fraction up).
Chosen: rebalance every 12 bars, top 3 by 50/50 blended 12h/48h return divided
by 24h realized volatility, per-name weight = 25% cap x fraction of assets up
over the long lookback, only positive scores bought, plus a rotating 3%
sleeve in a non-target name as trade-count insurance.

## Numbers for the chosen design
- Sliding cold 72h dev windows (17 starts): mean PnL -$87 vs buy-and-hold
  -$265; beats buy-and-hold in 12/17; trades min 9, mean 17.8; max drawdown
  6.2% worst window.
- Warmup-48 + 72h dev windows (5 starts): beats buy-and-hold in 5/5
  (PnL -$95..-$157 vs buy-and-hold -$306..-$503).
- Block bootstrap, 300 paths/regime, 3 seeds: down drift mean PnL about -$95,
  beats buy-and-hold 98-100%; flat drift mean about -$138, beats 70-75%; up
  drift mean about +$78, beats 23%. Honest read: a defensive ticket that
  qualifies mainly in down/flat final windows; in a strong broad rally the
  fully-invested baseline is hard to beat from a cold start.
- Protocol replay of the actual bot (local harness replica): dev 136 bars
  PnL -$173, 33 trades; last-72 cold PnL $0.02, 14 trades; warmup64+72
  PnL -$75, 22 trades; two runs byte-identical replies (deterministic).

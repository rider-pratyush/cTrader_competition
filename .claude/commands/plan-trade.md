---
description: Chart a symbol (EMA 20/50, RSI, S/R), propose entry/SL/TP/size with R:R, place it only after "go"
argument-hint: <SYMBOL e.g. EURUSD>
---

Plan a trade on **$ARGUMENTS**.

## 0. Pre-checks
- If `$ARGUMENTS` is empty or not in `config/risk.json` → `allowed_symbols`, stop and list the allowed symbols.
- `get_accounts_list`: confirm `isLive: false`. If it isn't, stop.
- If the `HALT` file exists, say trading is halted (I can still analyse) and don't offer to place anything.

## 1. Chart (allowed chart tools only)
1. `open_chart` with symbolName=$ARGUMENTS, timeframe `h1`. Then `zoom_chart` to about 150 bars.
2. `listChartIndicators`. Add only what's missing:
   - `addChartIndicator` "Exponential Moving Average" twice. Then `listChartIndicators` to get their ids and
     parameter names, and `update_indicator_parameters` to set periods to **20** and **50** (the period
     parameter is usually named `Periods`; use the name `listChartIndicators` shows).
   - `addChartIndicator` "Relative Strength Index" (period 14).
3. `getIndicatorValues` for each one (count 5) to read the latest EMA20, EMA50 and RSI values.
4. `get_trendbars` h1 (last ~5 days) and h4 (last ~15 days). Find the 1-2 nearest support and resistance levels
   from swing highs/lows. Draw them with `add_chart_object` `horizontal_line`: support `#2E7D32`, resistance `#C62828`.

## 2. Proposal
- Decide: long, short, or **no trade**. Explain in 2-4 lines using trend (EMA20 vs EMA50 and price), RSI, and the levels.
- Choose entry (market, or limit/stop at a level), SL beyond the invalidation level, and TP at the next level.
- Compute everything with the ctrader-risk-math skill:
  - `rr <SYMBOL> <side> <entry> <sl> <tp>` → stopLossPips, takeProfitPips, R:R (must be ≥ 1.5)
  - `size <SYMBOL> <sl_pips> --balance <balance from get_balance> --risk-pct 1 --quote-to-account <rate>`
- Draw the plan with `add_chart_object` `risk_reward` (side, price1=entry, price2=SL, price3=TP, time1=now UTC).
- Show the trade ticket in the CLAUDE.md format, plus the exact tool call you will make
  (tool name + JSON args: symbolName, side, volume, volumeType "lots", stopLossPips, takeProfitPips, plus
  limitPrice/stopPrice if it's pending).

## 3. Wait
**Stop and wait.** Ask: `Say "go" to place this order.` Don't call any order tool until I reply "go".
If I change something, recompute and show the ticket again.

## 4. On "go"
- Call the order tool exactly as shown. If the risk guard blocks it, follow the CLAUDE.md block procedure.
- Confirm with `get_positions` / `get_pending_orders` and report the position or order id.
- Append the entry to `logs/journal.md` (the CLAUDE.md format, including the reasoning).

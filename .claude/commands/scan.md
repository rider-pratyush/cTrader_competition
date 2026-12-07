---
description: Scan the allowed symbols, compare price action, and pick the single best setup
---

Scan the market for the best setup. **Read-only:** don't place anything. `/plan-trade` does that.

1. Read `desk_symbols` from `config/risk.json` (the desk's working symbols, a subset of `allowed_symbols`).
2. Create or refresh a cTrader watchlist named **"AI Desk"** with exactly those symbols (`get_watchlists`;
   `create_watchlist` if it's missing; `add_symbol_to_watchlist` / `remove_symbol_from_watchlist` to sync).
3. For each symbol, collect:
   - `get_spot_prices` (bid, ask, spread)
   - `get_trendbars` h4 (last ~10 days) and h1 (last ~3 days)
   - From the bars compute: trend (EMA20 vs EMA50 from closes), momentum (RSI14 from closes), ATR14 in pips,
     distance to the nearest swing high/low in ATRs, and spread as % of ATR.
     Do the calculation in a short Python snippet over the bar data. Don't eyeball it.
4. Show a comparison table: symbol | trend | RSI | ATR (pips) | nearest S / R | spread%ATR | setup idea | score 1-5.
   Score on: clear trend or a clean level, a room-to-target of at least 1.5× the stop distance, and a low spread.
5. **Pick one** symbol and explain why in 3-4 lines (what the setup is, where it's invalidated, and the rough SL/TP
   distances in pips). If nothing scores 3 or more, say "no trade" and why. That's a valid answer.
6. End with: `Next: /plan-trade <SYMBOL>`.

Markets closed or quotes stale? Say so at the top. No financial advice, no profit promises.

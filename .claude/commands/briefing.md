---
description: Morning desk briefing - account, positions, exposure, news, key levels on the allowed symbols
---

Give me a desk briefing. **Read-only:** don't place, amend or close anything.

1. **Account**: `get_accounts_list` (confirm `isLive: false` and say "DEMO" in the header; if it's live, stop),
   `get_balance`, `get_server_time`. Say whether markets are open (weekend = stale quotes).
2. **Positions and orders**: `get_positions`, `get_pending_orders`. For each one give symbol, side, lots, entry,
   current price, SL/TP, P&L and pips.
3. **Exposure**: total lots per symbol, net long/short per currency (EUR, USD, GBP, JPY, XAU), margin used as %
   of equity, and the open risk to SL in € for each position (use the ctrader-risk-math skill). Flag any position
   without an SL.
4. **Guard status**: say whether the `HALT` file exists in the project root. Show the limits from `config/risk.json`
   in one line.
5. **News**: `get_news` (limit 10). Pick the 3-5 items relevant to EUR, USD, GBP, JPY or gold, one line each.
6. **Key levels**: for each symbol in `config/risk.json` → `allowed_symbols`: `get_spot_prices`, and `get_trendbars`
   d1 (last ~30 days) and h4 (last ~5 days). Report the previous day's high/low, the nearest support and resistance
   from recent swing points, and the trend (above or below the 20-bar average, higher highs or lower lows).

Output format: a short header line, then compact tables. Finish with **"Watch today:"** and 2-3 bullets. These
are observations, not trade recommendations. No financial advice and no profit promises.

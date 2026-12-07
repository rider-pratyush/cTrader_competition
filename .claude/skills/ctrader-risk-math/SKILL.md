---
name: ctrader-risk-math
description: Pip distance, reward:risk, pip value and position sizing for the allowed cTrader symbols. Use before proposing any trade, so entry/SL/TP/size numbers are computed, not guessed.
---

# cTrader risk math

All numbers come from `scripts/risk_math.py`, which reads symbol specs (pip size, lot size) and
the volume cap from `config/risk.json`. It is pure arithmetic: it never talks to cTrader.

Run from the project root (works in PowerShell and bash):

| Need | Command |
|---|---|
| Pips between two prices | `python .claude/skills/ctrader-risk-math/scripts/risk_math.py pips EURUSD 1.08290 1.08040` |
| SL/TP in pips + R:R from prices | `python .claude/skills/ctrader-risk-math/scripts/risk_math.py rr EURUSD buy <entry> <sl> <tp>` |
| Pip value for a size | `python .claude/skills/ctrader-risk-math/scripts/risk_math.py pipvalue EURUSD 0.1 --quote-to-account <rate>` |
| Size from risk % | `python .claude/skills/ctrader-risk-math/scripts/risk_math.py size EURUSD <sl_pips> --balance <bal> --risk-pct 1 --quote-to-account <rate>` |

`--quote-to-account` = value of one unit of the symbol's quote currency in the account currency (EUR).
- EURUSD, GBPUSD, XAUUSD (quote USD): `1 / EURUSD bid`
- USDJPY (quote JPY): `1 / (EURUSD bid * USDJPY bid)`

Get the bids with `get_spot_prices`. If you skip it, values are in the quote currency, so say so.

Rules:
- `size` rounds **down** to the volume step. It never exceeds the symbol's `max_volume_lots` (0.1 FX, 0.01 gold)
  or `max_risk_eur` (€10), and it reports `sl_within_max` against `max_sl_pips` (50 FX / 300 gold).
- The order tools take `stopLossPips` / `takeProfitPips`. Pass the `rr` output straight through.
- Always send `volumeType: "lots"` with the lots value from `size`.

---
description: End-of-day review - today's trades, win/loss, R multiples, and guard blocks
argument-hint: [YYYY-MM-DD, default today UTC]
---

Review the trading day: **$ARGUMENTS** (if empty, use today's date in UTC from `get_server_time`). Read-only.

1. **Sources**
   - `logs/journal.md`: the planned trades (entry, SL, TP, R:R, reasoning) for that date.
   - `logs/audit.jsonl`: one JSON object per line. Parse it with a short Python snippet and keep lines whose `ts`
     starts with the date. `event: "executed"` = tool calls that ran; `event: "blocked"` = risk guard blocks.
   - `get_deals` (count 200) and `get_order_history`: the broker's truth for fills and realised P&L.
   - `get_account_statistics`: overall context.
2. **Match** each closed trade to its journal plan by symbol, side and time. Compute:
   - result in pips and €, and the **R multiple** = realised pips / planned SL pips
   - whether it hit TP, SL or was closed manually
3. **Table**: time | symbol | side | lots | entry → exit | pips | € | R | outcome | followed plan?
4. **Totals**: trades, wins/losses, win rate, net €, average R, best/worst R, expectancy (average R).
5. **Guard blocks**: list each block (time, tool, reason) and whether it was then fixed and resubmitted. Call these
   "rules enforced", not mistakes.
6. **Discipline check**: trades without a journal entry, positions left without an SL, any "go" that wasn't
   given (from the journal).
7. Finish with 2-3 lessons or observations. Factual, no financial advice.
8. Append a short `## <date>: DAILY REVIEW` summary to `logs/journal.md`.

If there are no trades for the date, say so and still report any guard blocks.

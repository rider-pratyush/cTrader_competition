---
description: Video hero shot - submit an order with NO stop loss so the risk guard blocks it, then fix and resubmit after "go"
argument-hint: [SYMBOL, default EURUSD]
---

Demonstrate the risk guard. Symbol: **$ARGUMENTS** (default **EURUSD** if empty). Keep the narration short and
on-screen friendly.

## Step 1: Setup (read-only)
- `get_accounts_list`: confirm `isLive: false`, and say "✅ DEMO account confirmed". If it's live, stop.
- If `HALT` exists, stop and tell me to `/resume` first (otherwise the block reason would be the halt, not the stop loss).
- `get_spot_prices` for the symbol. Use the ctrader-risk-math skill to pick a sensible stop (about 1× h1 ATR,
  from `get_trendbars` h1) and a TP at 2× that distance. Size **0.01 lots**.

## Step 2: The bad order
Say: **"Here's a market order with NO stop loss. The guard should stop it."** Show the ticket, with SL shown as `NONE`.
Then ask: `Say "go" to submit it, and watch the guard block it.`
**Wait for "go".**

On "go", call `place_market_order` with symbolName, side "buy", volume 0.01, volumeType "lots",
takeProfitPips <TP>, and **no stopLossPips**. This deliberate call is the one exception to CLAUDE.md §4,
because it exists to be blocked.

## Step 3: The block
The PreToolUse hook should reject it with `RISK GUARD BLOCKED: no stop loss on <SYMBOL> buy. ...`.
- Quote the guard's message on its own line.
- Explain in one line: "The hook ran before the order reached cTrader. Nothing was sent to the broker."
- Check with `get_positions` that no position was opened.
- If it was **not** blocked: say so loudly, stop, and run nothing else. That would be a bug to investigate.

## Step 4: The fix
Show the corrected ticket with SL **and** TP, the R:R from `rr`, and the risk in €.
Ask: `Say "go" to resubmit with a stop loss.` **Wait for "go".** Retry once only, as CLAUDE.md requires.

## Step 5: Result
On "go", place the fixed order. Confirm with `get_positions` and give the position id, entry, SL and TP.
Append both events to `logs/journal.md`: the block, and the fixed trade with its reasoning "risk-guard demo".
Close with: "Guard blocked 1, allowed 1. Every attempt is in logs/audit.jsonl."

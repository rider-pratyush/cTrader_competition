---
description: List all open positions and pending orders, then close/cancel everything after "go"
---

Flatten the book.

1. `get_accounts_list`: confirm `isLive: false`, otherwise stop.
2. `get_positions` and `get_pending_orders`. If both are empty, say "Already flat" and stop.
3. Show a table of positions (id | symbol | side | lots | entry | price | P&L) and pending orders
   (id | symbol | type | side | lots | price). Give the total floating P&L.
4. State exactly what you will do:
   - `close_all_positions` (no filter) → closes N positions
   - `cancel_all_pending_orders` → cancels M orders (only if there are any)
   Then ask: `Say "go" to close everything.`
5. **Wait for "go".** Don't call anything until then.
6. On "go": run the calls, then check `get_positions` and `get_pending_orders` are empty. If anything is left,
   close it one by one with `close_position` and report it.
7. `get_deals` (count 20) to read the realised P&L of the closing deals. Append one journal entry per closed position
   to `logs/journal.md` (symbol, side, lots, entry → exit, pips, P&L, "closed by /flatten"), and a total line.
8. Reply with the realised P&L summary. Suggest `/halt` if I want to stay flat.

---
description: Review open positions and suggest break-even, trailing stop or partial close; act only on "go"
---

Manage the open positions.

1. `get_accounts_list`: confirm `isLive: false`, otherwise stop. `get_positions`, `get_pending_orders`.
   If there are no positions, say so and stop.
2. For each position: `get_spot_prices`, and `get_trendbars` h1 (last ~2 days) for ATR14 and recent swings. Compute
   **R multiple now** = pips in profit / initial SL distance in pips. Take the initial SL from `logs/journal.md`
   if it's there, otherwise use the current SL distance from entry.
3. Suggest at most one action per position, using these rules of thumb:
   - **≥ +1R** and SL still behind entry → **move SL to break-even** (entry ± spread):
     `amend_position` {positionId, stopLoss: <price>}
   - **≥ +1.5R** → **trail the SL** to the last h1 swing or 1×ATR behind price, whichever is tighter, and never
     looser than the current SL.
   - **≥ +2R** or price at a major level before TP → **partial close of 50%**: `close_position_partial`
     {positionId, volume, volumeType "lots"}. Respect the volume step (0.01 lot) and never close more than the position.
   - Position has **no SL or no TP** → flag it as a rule break and propose adding one.
   - Otherwise → **hold** and say why.
   Never propose widening an SL or removing an SL/TP.
4. Show a table: id | symbol | side | lots | entry | price | R now | current SL/TP | proposed action | exact tool call.
5. **Wait for "go".** I can approve all of them ("go") or some ("go 1,3"). Do nothing without it.
6. On "go": run the approved calls one at a time, confirm each with `get_positions`, and append each change to
   `logs/journal.md`. If the guard blocks one, follow the CLAUDE.md block procedure.

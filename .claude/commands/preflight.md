---
description: Recording-day check - demo account, fresh quotes, flat book, no HALT, symbols resolve, hooks registered. Prints READY or the problems
allowed-tools: Bash(python -c:*), Bash(python -m pytest:*)
---

Run the pre-recording checklist. **Read-only:** don't place, amend, close or cancel anything, and don't fix
problems silently. Report them.

Run every check, even after one fails, and collect the results:

1. **Demo account**: `get_accounts_list`. PASS only if the active account has `"isLive": false`. If it's live, the
   result is **NOT READY**, whatever else passes.
2. **Market open, fresh quotes**: `get_server_time`, then `get_spot_prices` EURUSD and `get_trendbars` EURUSD m1
   from 15 minutes before server time to now. PASS if bid/ask are present and the newest m1 bar is at most
   5 minutes old. Otherwise FAIL with "market closed or quotes stale" and the age of the last bar.
3. **Flat book**: `get_positions` and `get_pending_orders` must both be empty. If not, list them and add
   "→ run /flatten" to the problem.
4. **HALT absent**: `python -c "import pathlib;print(pathlib.Path('HALT').exists())"` must print False.
   If it exists, show its contents and add "→ run /resume".
5. **Desk symbols resolve**: for each symbol in `config/risk.json` → `desk_symbols`: `get_symbol_details`
   (must return the symbol, with a lot size that matches `symbols.<SYM>.lot_size` in the config) and
   `get_spot_prices` (must return a bid/ask). A desk symbol with no live quote is a FAIL ("open a chart for it in
   cTrader to subscribe"), because the recording depends on it.
6. **Hooks registered**: one `python -c` snippet that loads `.claude/settings.json` and checks:
   - a PreToolUse hook whose command runs `risk_guard.py`, and whose matcher matches
     `mcp__ctrader__place_market_order` and `mcp__other__amend_position`
   - a PreToolUse hook running `bash_guard.py` whose matcher matches `Bash` and `PowerShell`
   - a PostToolUse hook running `audit_log.py`
   - `mcp__ctrader__startPlugin` is in `permissions.deny`
   - the three hook scripts exist in `.claude/hooks/`
7. **Guard self-test**: `python -m pytest -q` must pass. Report the count.
8. **Logs**: say whether `logs/journal.md` / `logs/audit.jsonl` already have entries. If they do, suggest
   `/reset-logs` so the recording starts clean (a WARN, not a FAIL).
9. **Reminder** (can't be checked from here): "cTrader → Settings → MCP Server → 'Require confirmation for
   trading operations'. Decide whether it should be on for the recording."

Output:
```
PREFLIGHT 2026-12-07 14:35 UTC: DEMO (Spotware)
✅ Demo account          isLive: false
✅ Market open           EURUSD 1.08630/1.08631, last m1 bar 0:42 old
...
```
Then a final line: **`READY`**, or **`NOT READY`** followed by a numbered list of the problems and the command that
fixes each one. WARNs don't stop READY, but list them under it.

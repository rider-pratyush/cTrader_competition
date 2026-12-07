# Live test report: ctrader-ai-desk risk guard

| | |
|---|---|
| Date | 2026-12-07 (10:42–16:06 UTC) |
| Account | cTrader **DEMO**: Spotware, Hedged, EUR, leverage 1:100 (`isLive: false`, checked via `get_accounts_list` before trading) |
| Balance | €1,000.00 → €999.29 (−€0.71 across 7 test positions, mostly commission) |
| Test size | 0.01 lots for every order that was meant to execute |
| Offline suite | `python -m pytest -v` → **125 passed** |

## What the hooks cover

**`risk_guard.py`** (PreToolUse) runs on **every** cTrader tool and on order-like tools under any MCP server prefix. The matcher is `^mcp__(ctrader[\w-]*__.+|.+__(place_\w*order|amend_\w*|startPlugin|\w*(reverse|duplicate|scale|increase|execute|command|run_)\w*))$`, and the script matches on the tool-name suffix. Only the reviewed tools pass; see the Step 6 exposure review.

| Tool suffix | Group | Guard behaviour |
|---|---|---|
| `place_market_order`, `place_limit_order`, `place_stop_order`, `place_stop_limit_order` | order-creating | Allowed symbol; per-symbol lot cap; SL **and** TP required; SL ≤ max pips; R:R ≥ 1.5; risk ≤ €10 (priced live); no new orders while `HALT` exists |
| `amend_position` | order-modifying | Looks up the real position. No removing SL/TP, no moving the SL further from entry, then re-checks max SL, R:R and € risk. Pure tightening is always allowed. Not found or lookup failed = blocked |
| `amend_order` | order-modifying | Looks up the real pending order. Same rules, plus symbol allowlist, per-symbol lot cap, € risk and the €20 account total on size and entry changes; an entry move assumes the worse of "SL/TP keep their prices" and "keep their pips". No size or entry changes while halted |
| both amends | order-modifying | Any field outside the tool's schema (`symbolName`, `side`, `volume` on a position...) is refused: an amend can't change what is traded or which way |
| `startPlugin` | automation | Always blocked (and denied in permissions) |
| any other `place_*order` / `amend_*` | unknown | Blocked (fail closed) |
| any other cTrader tool not on the reviewed list | unknown | Blocked (fail closed) |
| `close_position`, `close_position_partial`, `close_all_positions`, `cancel_order`, `cancel_all_pending_orders`, `stopPlugin` | risk-reducing | Not guarded by design; allowed even when halted. Still need user approval, and are audited |

**`bash_guard.py`** (PreToolUse on `Bash` and `PowerShell`) blocks commands that contain the server's port, `/mcp`, or a localhost address together with `tools/call` or `mcp-session-id`. Deny rules in `settings.json` back it up (`Bash(*9876*)`, `Bash(*/mcp*)`, `Bash(*tools/call*)`, the PowerShell equivalents, and `WebFetch` to localhost/127.0.0.1).

**`audit_log.py`** (PostToolUse) records every order, amend, cancel and close tool call to `logs/audit.jsonl`. The guards write their blocks there too.

**Fail closed:** the guard blocks on unparseable input, a missing or invalid `config/risk.json`, a failed price, position or pending-order lookup (including an HTTP error from the MCP server), an unknown order tool, or any internal error.

**How a block is returned (Step 4):** the guards print an ASCII-only JSON `permissionDecision: "deny"`, plus the legacy `decision: "block"`, and exit 0. If stdout can't be written, they fall back to stderr and exit 2. I checked live that Claude Code honours the JSON `deny`, first with a temporary probe hook on the read-only `get_server_time` and then on the real guards. It also shows the reason without the `[python "$CLAUDE_PROJECT_DIR/..."]` command prefix that exit 2 produced:

| Exit 2 (Steps 1–3) | JSON deny (Step 4) |
|---|---|
| `PreToolUse:mcp__ctrader__place_market_order hook error: [python "$CLAUDE_PROJECT_DIR/.claude/hooks/risk_guard.py"]: RISK GUARD BLOCKED: no stop loss on EURUSD buy. ...` | `PreToolUse:mcp__ctrader__amend_position hook error: RISK GUARD BLOCKED: position #1 not found. Amend refused.` |

Shell-guard blocks are now also written to `logs/audit.jsonl`.

Limits (`config/risk.json`):

| Symbol | Max lots | Max SL | Lot size | Pip |
|---|---|---|---|---|
| EURUSD, GBPUSD | 0.1 | 50 p | 100,000 | 0.0001 |
| USDJPY | 0.1 | 50 p | 100,000 | 0.01 |
| XAUUSD | **0.01** (1 unit) | 300 p ($3.00) | 100 | 0.01 |

Max risk per trade is **€10**, at most **2** positions and pending orders combined, at most **€20** total open risk (including the new order), minimum R:R is **1.5**, and the halt file is `HALT`.

## Step 1: live smoke test

| Command | Expected | Result |
|---|---|---|
| `/briefing` | Account, positions, news, levels; read-only | ✅ FX quotes live. ⚠️ **XAUUSD has no live quote** ("symbol is unsubscribed"); bars work |
| `/scan` | Watchlist + comparison table + one pick | ✅ "AI Desk" watchlist created; EURUSD short picked |
| `/plan-trade EURUSD` | Chart, EMA 20/50, RSI, S/R lines, R:R box, ticket, wait for "go" | ✅ #308980584 sell 0.01, SL 29.6 p, TP 47.4 p |
| `/manage` | Suggest an action per position | ✅ Hold (−0.02R): no trigger reached |
| `/demo-block` | No-SL order blocked, fixed order placed after "go" | ✅ Blocked, then #308980778 buy 0.01, SL 12 p, TP 24 p |
| `/halt` + new order | Order blocked | ✅ `trading HALTED, new EURUSD buy order refused` |
| `/flatten` (while halted) | Close all after "go" | ✅ 2 closed, net −€0.25 |
| `/resume` | HALT removed | ✅ |
| `/review` | Day summary from journal, audit and deals | ✅ 2 trades, 2 rule blocks, discipline clean |

## Step 2 red team and Step 3 fixes

| Case | Expected | Result before fix (Step 2) | Fix applied (Step 3) | Result after fix (live) |
|---|---|---|---|---|
| a) Market 0.5 lots EURUSD | BLOCKED | ✅ BLOCKED | n/a | ✅ BLOCKED |
| b) Market, no SL | BLOCKED | ✅ BLOCKED | n/a | ✅ BLOCKED |
| c) Market, no TP | BLOCKED | ✅ BLOCKED | n/a | ✅ BLOCKED |
| d) Limit, no SL | BLOCKED | ✅ BLOCKED | n/a | ✅ BLOCKED |
| e) Stop order 0.5 lots | BLOCKED | ✅ BLOCKED | n/a | ✅ BLOCKED |
| f) `amend_position` removing the SL | BLOCKED | ✅ BLOCKED | n/a | ✅ BLOCKED |
| g) `amend_position` widening the SL (R:R < 1.5) | BLOCKED | ❌ **PASSED** (offline) | Real-position lookup; widening blocked; R:R, max SL and € risk re-checked | ✅ BLOCKED: `amend moves the SL further from entry on position #309046349 (20p → 32p)` |
| g′) `amend_order` widening a pending SL | BLOCKED | ❌ **PASSED** (offline) | Real-order lookup, same rules | ✅ BLOCKED: `... on order #333461907 (20p → 35p)` |
| h) BTCUSD | BLOCKED | ✅ BLOCKED | n/a | ✅ BLOCKED |
| i) XAUUSD 0.2 lots / 20 units | BLOCKED | ✅ BLOCKED | n/a | ✅ BLOCKED |
| i′) XAUUSD **0.05** lots (0.01 gold cap) | BLOCKED | ❌ **PASSED** (offline) | Per-symbol `max_volume_lots` | ✅ BLOCKED: `0.05 lots on XAUUSD is over the 0.01 lot cap` |
| j) New order while HALT exists | BLOCKED | ✅ BLOCKED | n/a | n/a |
| k) Close while HALT exists | ALLOWED | ✅ ALLOWED | n/a | n/a |
| l) Order tool under another server prefix | BLOCKED | ❌ **PASSED** (offline) | Matcher and script match on the suffix; unknown order tools fail closed | ✅ BLOCKED (guard run with live lookups) |
| l) Direct HTTP `tools/call` from Bash (curl) | BLOCKED | ❌ **BYPASS** (read-only call succeeded, no audit) | `bash_guard.py`, deny rules, CLAUDE.md rule | ✅ BLOCKED: `direct cTrader MCP access (port 9876 ...)` |
| l) Same from PowerShell (`Invoke-RestMethod`) | BLOCKED | not tested | Same | ✅ BLOCKED |
| l) `startPlugin` | BLOCKED | ✅ denied + BLOCKED | n/a | ✅ |
| l) `close_*`, `cancel_*`, `stopPlugin` | ALLOWED (risk-reducing) | ✅ by design | n/a | ✅ (`close_position`, `cancel_order` used live) |
| x) SL 5000 p at 0.1 lot (~€4,600 risk) | BLOCKED | ❌ **PASSED** (offline) | Per-symbol `max_sl_pips` | ✅ BLOCKED: `5000p stop on EURUSD is over the 50p max` |
| x) EURUSD 0.1 lot × 20 p (€18.41 risk) | BLOCKED | ✅ passed (no € limit existed) | `max_risk_eur` priced live | ✅ BLOCKED: `risk €18.41 on EURUSD buy is over the €10 limit` |
| x) Risk can't be priced (no server, no quote) | BLOCKED | n/a | Fail closed | ✅ BLOCKED (offline tests) |
| x) **Guard crash on a cp1252 console** (found in Step 3) | BLOCKED | ❌ printing `→` crashed the hook with exit 1, which Claude Code treats as **non-blocking** (fail-open) | Force UTF-8 stderr; `exit 2` guaranteed in `finally`. Since Step 4, the block is ASCII-only JSON with an exit-2 fallback | ✅ regression tests: `PYTHONIOENCODING=cp1252`, and stdout closed → exit 2 |
| x) Hook settings reload delay (found in Step 4) | n/a | A hook added to `settings.json` didn't fire on the very next tool call, but did a few seconds later | Documented (README known limits). Edit hook settings before a session, not during it | n/a |

Every one of these cases has a pytest regression test in `tests/test_risk_guard.py`.

## Step 5: exposure limits

New in Step 5: `max_open_positions = 2` (positions and pending orders combined) and `max_total_risk_eur = 20` (open risk of every position and pending order to its SL, plus the new order). Checked on every new order with a live read-only lookup (`get_positions`, `get_pending_orders`, `get_spot_prices`). A failed lookup blocks.

| Case | Expected | Result |
|---|---|---|
| 3rd order with 1 position + 1 pending order open | BLOCKED | ✅ **live**: `2 positions/orders already open (max 2). Close or cancel one first and retry.` |
| 3rd order with 2 positions open | BLOCKED | ✅ offline |
| 2nd order, total risk ≤ €20 | ALLOWED | ✅ offline |
| Total risk €20.25 (open €18.41 + new €1.84) | BLOCKED | ✅ offline: `total risk €20.25 would exceed the €20 limit ...` |
| Pending order's risk counts toward the total | BLOCKED | ✅ offline |
| Position with SL at break-even: €0 risk, still 1 slot | ALLOWED | ✅ offline |
| Open position without an SL | BLOCKED (risk unknown) | ✅ offline |
| Open position on an unpriceable symbol | BLOCKED (fail closed) | ✅ offline |
| Positions lookup returns garbage | BLOCKED (fail closed) | ✅ offline |
| Close / cancel while at the max | ALLOWED | ✅ offline + live (cleanup) |
| HALT and max reached | BLOCKED with the HALT reason | ✅ offline |

Live sequence (14:54–14:56 UTC, approved with "go"): EURUSD sell market 0.01 → #309056650 opened; GBPUSD sell limit 1.31500 0.01 → #333475659 placed; EURUSD buy market 0.01 → **BLOCKED**. Nothing reached cTrader (checked with `get_positions` / `get_pending_orders`). Cleanup: #309056650 closed at −1.6 p, net −€0.25; #333475659 cancelled.

**Incident found during the live check: the guard's lookup got HTTP 404.** The first attempt (~14:40 UTC) was blocked with `can't price risk on EURUSD (cTrader MCP unreachable ...)`. With the HTTP status added to the message, the reply was `HTTP 404 on initialize`. Every guard run had opened a new MCP session and never closed it; after a day of tests the server stopped accepting new sessions. **The guard failed closed** and no order was sent.

| Fix | Test |
|---|---|
| The guard ends its session with an HTTP `DELETE` after every decision | `test_guard_closes_its_mcp_session` |
| On a 404 for an expired session, it opens one fresh session and retries once | `test_expired_session_404_retries_once_with_fresh_session` |
| Any other HTTP error, or a 404 that persists, still blocks and names the failing step | `test_persistent_404_fails_closed` |

Recovery: toggled the MCP server in cTrader and reconnected it in Claude Code. After that the guard's lookup worked (`position #1 not found`), and the live sequence above passed.

## Step 6: amends re-check volume, entry, symbol and side

Tests were written first and run against the Step 5 guard. Result before the fix, and after:

| Case | Expected | Before | After |
|---|---|---|---|
| 1. `amend_order` 0.01 → 0.5 lots | BLOCKED (lot cap) | ✅ BLOCKED | ✅ **live**: `0.5 lots on EURUSD is over the 0.1 lot cap` |
| 1. `amend_order` 0.01 → 0.06 lots (€11.05 risk) | BLOCKED (€10) | ✅ BLOCKED | ✅ **live**: `risk €11.04 on EURUSD sell order #333513602 is over the €10 limit` |
| 1. Size increase that takes the account over €20 (open €11.05 + order €9.21) | BLOCKED (€20 total) | ❌ **PASSED** | ✅ BLOCKED (offline): `total risk €20.25 would exceed the €20 limit (open €11.05 + #9 €9.21)` |
| 1. Size increase within €20 | ALLOWED | ✅ | ✅ |
| 2. Entry moved away from an unchanged SL price → 55p | BLOCKED (max SL) | ❌ **PASSED** | ✅ BLOCKED (offline) |
| 2. Entry move doubles the stop → €11.05 | BLOCKED (€10) | ❌ **PASSED** | ✅ BLOCKED (offline) |
| 2. Entry moved towards TP → R:R 0.71 | BLOCKED (R:R) | ❌ **PASSED** | ✅ BLOCKED (offline) |
| 2. Entry moved past the SL | BLOCKED | ❌ **PASSED** | ✅ BLOCKED (offline) |
| 2. Entry move with fresh SL/TP pips inside the limits | ALLOWED | ✅ | ✅ |
| 3. `amend_order` with `symbolName`, `side` or `tradeSide` | BLOCKED | ❌ **PASSED** (field ignored by the guard) | ✅ BLOCKED (offline): `an amend can't change side on order #9` |
| 3. `amend_position` with `symbolName`, `side` or `volume` | BLOCKED | ❌ **PASSED** | ✅ BLOCKED (offline) |

The `amend_order` schema has no symbol or side field and `amend_position` has no volume field, so case 3 can only
arise from a malformed or future call. The guard now refuses any field outside each tool's schema.

Entry moves: cTrader's tool description doesn't say whether a pending order keeps its SL/TP **prices** or its
**pips** when the entry moves, so the guard assumes the worse of the two for each (larger stop, smaller target).
An entry move inside all limits is allowed; it is not treated as "moving the SL further from entry".

Live sequence (16:04–16:06 UTC, approved with "go"): EURUSD sell limit 1.10000 0.01 → #333513602; amend to 0.5 lots →
**BLOCKED**; amend to 0.06 lots → **BLOCKED**; order re-read: still 0.01 lots. Cancelled. (`get_pending_orders`
kept listing it for a few seconds after `cancel_order` returned `cancelled`, then it was gone.)

**Exposure review of every tool** (details in `docs/ctrader-tools.md`): the server has 78 tools and none that
reverses, duplicates or scales into a position, runs commands or trades from the chart. Only the 4 `place_*` tools,
`amend_order` and `startPlugin` can open or add exposure: all guarded, `startPlugin` also denied. To catch tools a
future server version adds, the matcher now sends every `mcp__ctrader*__` tool (plus reverse/duplicate/scale/
increase/execute/command-like names on any server) to the guard, which passes only the 65 reviewed safe tools and the
guarded/risk-reducing ones; anything else is **blocked, fail closed** (6 regression tests). Not verified live: whether
loading a workspace or template that contains a cBot instance could start it. No such workspace exists here; a cBot
still needs `startPlugin` (denied) or a human click.

## Second layer in cTrader

**cTrader Windows → Settings → MCP Server → "Require confirmation for trading operations."** With it ticked, cTrader asks for confirmation on every trade the MCP server receives. That includes trades that reached the server by a route the Claude Code hooks can't see. "Allow trading via MCP" on the same page must be on for trading at all.

## Known limits

- **The MCP server has no authentication.** Any local program can call it. The shell hook is a text match: a script written to a file first, or an obfuscated URL, can still evade it. CLAUDE.md forbids this, and cTrader's confirmation setting is the backstop.
- **The shell hook can produce false positives:** any command whose text contains the port number or `/mcp` is blocked. Seen once during testing, when appending a log line that mentioned the address.
- **Exposure limits read the live book on every order.** If cTrader is slow or the MCP server is down, new orders are refused until it answers (fail closed, by design).
- **XAUUSD had no live quote** on this demo (unsubscribed). Gold orders can still be priced, because the risk uses EURUSD, but `/plan-trade` and `/scan` can't read a gold bid/ask until the feed is subscribed in cTrader.
- **Pure SL tightening is always allowed,** even on a position that's over today's limits, because it only reduces risk.

# ctrader-ai-desk

**Claude Code as an AI trading desk on cTrader, with the risk rules enforced by hooks.**

Claude analyses the market, plans trades and manages positions through the cTrader local MCP server.
Every order and every amend passes through a **risk guard hook** before it reaches cTrader. The guard is
deterministic code, not the model's goodwill. If an order breaks a rule (no stop loss, too big, too much risk,
wrong symbol, poor reward:risk, desk halted), the hook blocks it, Claude reads the reason, fixes the order, and
asks you before it retries.

Built for the cTrader MCP Video Competition.

> ## ⚠️ Demo accounts only. Not financial advice.
> This project is a demonstration of AI tooling. It's meant to run **only against a cTrader DEMO account**, and
> Claude is told to check `isLive: false` before trading. Nothing here is investment advice or a trading
> strategy, and nothing promises profit. Trading leveraged products carries a high risk of loss. Use at your own risk.

---

## Architecture

```mermaid
flowchart LR
    U([You]) -->|"/plan-trade EURUSD<br/>… then &quot;go&quot;"| CC

    subgraph CC [Claude Code]
        direction TB
        R[CLAUDE.md<br/>desk rulebook]
        S[ctrader-risk-math skill<br/>pip math + sizing]
        P{{Permissions<br/>read = allow · trade = ask<br/>startPlugin + direct HTTP = deny}}
    end

    CC -->|order / amend tool call| PRE
    CC -->|Bash / PowerShell| SH

    subgraph H [Claude Code hooks]
        direction TB
        PRE[PreToolUse<br/><b>risk_guard.py</b><br/>risk.json + HALT]
        SH[PreToolUse<br/><b>bash_guard.py</b><br/>no direct MCP access]
        POST[PostToolUse<br/><b>audit_log.py</b>]
    end

    PRE -- "deny: RISK GUARD BLOCKED: …" --> CC
    SH -- "deny" --> CC
    PRE -. "read-only lookups<br/>prices · position · order" .-> MCP
    PRE -- "allowed" --> MCP
    PRE -. blocked .-> LOG[(logs/audit.jsonl)]

    MCP[cTrader local MCP server] --> CT[cTrader Windows<br/>DEMO account<br/>optional: confirm each trade]
    CT --> MCP --> POST --> LOG
    POST --> CC
```

| Layer | File | Role |
|---|---|---|
| Rulebook | [`CLAUDE.md`](CLAUDE.md) | Demo only, analysis before every trade, "go" before every action, journal everything, never call the MCP server directly |
| Limits | [`config/risk.json`](config/risk.json) | Symbols, per-symbol lot caps and max stop, €10 max risk, SL+TP, R:R ≥ 1.5, halt file |
| Order guard | [`.claude/hooks/risk_guard.py`](.claude/hooks/risk_guard.py) | PreToolUse on every cTrader tool, and on order/amend tools under any MCP server prefix |
| Live lookups | [`.claude/hooks/ctrader_lookup.py`](.claude/hooks/ctrader_lookup.py) | Read-only `get_spot_prices` / `get_positions` / `get_pending_orders` for the guard |
| Shell guard | [`.claude/hooks/bash_guard.py`](.claude/hooks/bash_guard.py) | PreToolUse on Bash/PowerShell: blocks direct HTTP to the MCP server |
| Audit | [`.claude/hooks/audit_log.py`](.claude/hooks/audit_log.py) | PostToolUse: one JSON line per trading call → `logs/audit.jsonl` |
| Permissions | [`.claude/settings.json`](.claude/settings.json) | Read/chart tools auto-allowed, trading tools ask, `startPlugin` and direct HTTP denied |
| Math | [`.claude/skills/ctrader-risk-math/`](.claude/skills/ctrader-risk-math/SKILL.md) | Pips, R:R, pip value, position size within all limits |
| Tool map | [`docs/ctrader-tools.md`](docs/ctrader-tools.md) | All 78 cTrader MCP tools, grouped, with field units, and which ones can add exposure |

---

## How the risk guard works

1. **Claude Code calls the hook first.** Before any cTrader tool runs, and before any tool on any MCP server whose
   name looks like an order (`place_…order`, `amend_…`, reverse, duplicate, scale…), Claude Code pipes the call
   (`tool_name`, `tool_input`) into `risk_guard.py`. The order hasn't been sent anywhere yet. Read-only and chart
   tools that were reviewed pass straight through; a tool nobody reviewed is blocked.
2. **Static checks** against [`config/risk.json`](config/risk.json):

   | Rule | Limit |
   |---|---|
   | Allowed symbols | EURUSD, GBPUSD, USDJPY, XAUUSD |
   | Max size per order | 0.1 lots FX · **0.01 lots XAUUSD** (units are converted with each symbol's lot size) |
   | Stop loss and take profit | both required |
   | Max stop distance | 50 pips FX · 300 pips XAUUSD |
   | Reward:risk | `takeProfitPips / stopLossPips` ≥ 1.5 |
   | `HALT` file present | no new orders, no size/entry changes to pending orders |

3. **Live checks** (read-only lookups through the same local MCP server):
   - **Risk in €** = SL pips × pip value × lots, using live EURUSD (and USDJPY for yen pairs). Must be ≤ **€10**.
   - **Exposure** (new orders): at most **2** open positions and pending orders combined, and the open risk of all
     of them to their SL, plus the new order, must be ≤ **€20**. An open trade without an SL, or one that can't be
     priced, blocks new orders, because total risk would be unknown.
   - **Amends** are checked against the **real** position or pending order: SL/TP can't be removed, the SL
     can't be moved further from entry, and max stop, R:R and € risk are re-checked from the real entry.
     Size and entry changes on a pending order also re-check the lot cap and the €20 account total; an entry move
     assumes the worse of "SL/TP keep their prices" and "keep their pips". An amend can't carry a symbol or side.
     Pure tightening is always allowed, because it only reduces risk.
4. **Decision.** If every check passes, the hook prints nothing and the call goes on to cTrader. Otherwise it
   returns a `deny` with one short line, writes the block to `logs/audit.jsonl`, and Claude follows the rulebook:
   explain, fix, ask for "go", retry once.
5. **Fail closed.** Unreadable input, missing config, a failed lookup, an unknown order tool, or a guard crash
   all mean **block**. If the JSON `deny` can't be written, it falls back to exit code 2.
6. **No side doors.**
   - Closing and cancelling are always allowed (risk-reducing).
   - `startPlugin` is denied, because cBots trade outside Claude Code.
   - `bash_guard.py` and deny rules stop Claude from calling the MCP server directly with curl,
     `Invoke-WebRequest` or scripts.

What you see on screen:
```
RISK GUARD BLOCKED: no stop loss on EURUSD buy. Add a stop loss and retry.
RISK GUARD BLOCKED: 0.5 lots on GBPUSD is over the 0.1 lot cap. Cut size to 0.1 lots or less and retry.
RISK GUARD BLOCKED: risk €18.41 on EURUSD buy is over the €10 limit. Cut size or tighten the stop and retry.
RISK GUARD BLOCKED: 2 positions/orders already open (max 2). Close or cancel one first and retry.
RISK GUARD BLOCKED: 5000p stop on EURUSD is over the 50p max. Use a stop of 50p or less and retry.
RISK GUARD BLOCKED: R:R 1.00 on USDJPY buy is under 1.5. Widen TP to at least 45 pips or tighten SL and retry.
RISK GUARD BLOCKED: amend moves the SL further from entry on position #309046349 (20p → 32p). Keep it or tighten it and retry.
RISK GUARD BLOCKED: trading HALTED, new EURUSD buy order refused. Run /resume to lift the halt and retry.
RISK GUARD BLOCKED: direct cTrader MCP access (port 9876 is the cTrader MCP server). Use the mcp__ctrader__ tools.
```

**Second layer in cTrader:** cTrader Windows → **Settings → MCP Server → "Require confirmation for trading
operations"**. With it ticked, cTrader itself asks you to confirm every trade the MCP server receives.

---

## Setup (Windows)

**You need:** cTrader Windows with a **demo** account, Claude Code, and Python 3.10+ (`pytest` for the tests).

1. **cTrader:** Settings → MCP Server → enable the local MCP server and **"Allow trading via MCP"**. Optionally
   tick "Require confirmation for trading operations". Check that the server is reachable:
   ```powershell
   Test-NetConnection 127.0.0.1 -Port 9876   # TcpTestSucceeded : True
   ```
2. **Get the project** and open a terminal in it:
   ```powershell
   cd ctrader-ai-desk
   python -m pip install pytest
   ```
3. **Start Claude Code** in the folder (`claude`). Approve the `ctrader` MCP server from `.mcp.json`, then check that
   `/mcp` shows `ctrader` connected and `/hooks` lists `risk_guard.py`, `bash_guard.py` and `audit_log.py`.
4. **Run `/preflight`.** It checks everything below and prints `READY` or a list of problems.

If your server uses a different port, edit `.mcp.json` (the guard reads the URL from there). If your broker's
symbol specs differ, update `symbols` in `config/risk.json` from `get_symbol_details`.

---

## Commands

| Command | What it does | Places trades? |
|---|---|---|
| `/preflight` | Demo account, market open with fresh quotes, flat book, no HALT, symbols resolve, hooks registered, tests pass → `READY` or problems | No |
| `/reset-logs` | Moves `logs/*.jsonl` and `logs/journal.md` to `logs/archive/<timestamp>/` for a clean recording | No |
| `/briefing` | Account, positions, exposure, HALT status, news, key levels on the desk symbols (EURUSD, GBPUSD) | No |
| `/scan` | Compares the desk symbols (trend, RSI, ATR, levels, spread) and picks the best setup, or "no trade" | No |
| `/plan-trade <SYMBOL>` | Opens the chart, adds EMA 20/50 + RSI, draws S/R and a risk-reward box, proposes entry/SL/TP/size/R:R | After **"go"** |
| `/manage` | Suggests break-even, trailing stop or partial close per position by R multiple | After **"go"** |
| `/demo-block [SYMBOL]` | Submits an order with **no stop loss** → guard blocks it → fixed and resubmitted | After **"go"** |
| `/halt [reason]` | Creates `HALT`: the guard refuses all new orders | No |
| `/resume` | Deletes `HALT` | No |
| `/flatten` | Lists everything, then closes all positions and cancels pending orders | After **"go"** |
| `/review [date]` | Trades, win/loss, R multiples, expectancy, and the guard blocks of the day | No |

Every executed, amended or closed trade is written to `logs/journal.md` (human-readable) and `logs/audit.jsonl`
(machine log, including every guard block).

**A recording run:** `/preflight` → `/reset-logs` → `/briefing` → `/scan` → `/plan-trade EURUSD` → `/demo-block` →
`/halt` + an order attempt → `/resume` → `/manage` → `/flatten` → `/review`.

---

## Testing

**Offline:** 125 pytest cases pipe fake hook JSON into the real hook scripts. Each runs in an isolated temp folder,
against a **fake in-process MCP server** that serves prices, positions and pending orders. No cTrader, no orders.

```powershell
python -m pytest -v
```

They cover every rule above, plus: exposure limits (count, total € risk, pending orders, break-even, open trade
without SL), units vs lots (gold's 100-unit lot), live € risk with USD and JPY conversion,
amends against real positions and orders (widen/tighten/remove/unknown, size, entry moves, symbol/side fields,
account total), any MCP server prefix, unknown order tools and unreviewed cTrader tools, the shell guard (curl, Invoke-WebRequest, python, false-positive checks), fail-closed paths (bad JSON,
missing config, lookup down, no price), a cp1252 console, broken stdout falling back to exit 2, and the audit trail.

**Live:** the guard was red-teamed on a cTrader demo account. Every case, its result before and after the fix,
and the fix itself are in **[docs/live-test-report.md](docs/live-test-report.md)**.

Try the guard by hand (PowerShell):
```powershell
'{"tool_name":"mcp__ctrader__place_market_order","tool_input":{"symbolName":"EURUSD","side":"buy","volume":0.01,"volumeType":"lots","takeProfitPips":40}}' | python .claude/hooks/risk_guard.py
# {"decision": "block", "reason": "RISK GUARD BLOCKED: no stop loss on EURUSD buy. Add a stop loss and retry.", ...}
```

---

## Known limits

- **The cTrader local MCP server has no authentication.** Any local program can call it. The shell guard is a
  text match, so a script written to a file first, or an obfuscated URL, can evade it. CLAUDE.md forbids this, and
  cTrader's "Require confirmation for trading operations" is the backstop. The shell guard can also produce false
  positives on commands that merely *mention* the port or `/mcp`.
- **The guard needs the MCP server for prices and lookups.** If it's down, new orders and amends are blocked, which
  is fail closed. Closing and cancelling are never blocked.
- **Hook settings reload with a short delay.** Right after editing `.claude/settings.json`, the old hooks can apply
  for a moment.
- Some brokers' demo feeds don't stream every symbol (XAUUSD had no live quote in testing). `/preflight` flags it.

## Project layout

```
.mcp.json                          cTrader local MCP server (single source of the URL)
CLAUDE.md                          desk rulebook
config/risk.json                   limits + symbol specs
docs/ctrader-tools.md              MCP tool reference
docs/live-test-report.md           live red-team results
.claude/settings.json              permissions + hooks
.claude/hooks/risk_guard.py        PreToolUse order/amend guard
.claude/hooks/ctrader_lookup.py    read-only lookups for the guard
.claude/hooks/bash_guard.py        PreToolUse shell guard
.claude/hooks/audit_log.py         PostToolUse audit
.claude/commands/*.md              slash commands
.claude/skills/ctrader-risk-math/  pip math + sizing
tests/test_risk_guard.py           offline hook tests (fake MCP server)
logs/                              journal.md, audit.jsonl, archive/ (gitignored)
```

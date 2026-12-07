# ctrader-ai-desk

**Claude Code as an AI trading desk on cTrader, with the risk rules enforced by hooks.**

Claude analyses the market, plans trades, and manages positions through the cTrader local MCP server.
Every order passes through a **risk guard hook** before it reaches cTrader. The hook is deterministic code, not
the model's goodwill. If an order breaks a rule (no stop loss, too big, wrong symbol, poor reward:risk, desk
halted), the hook blocks it, Claude reads the reason, fixes the order, and asks you before it retries.

Built for the cTrader MCP Video Competition.

> ## ⚠️ Demo accounts only. Not financial advice.
> This project is a demonstration of AI tooling. It's meant to run **only against a cTrader DEMO account**, and
> Claude is told to check `isLive: false` before trading. Nothing here is investment advice or a trading
> strategy, and nothing promises profit. Trading leveraged products carries a high risk of loss. Use at your own risk.

---

## How it works

```mermaid
flowchart LR
    U([You]) -->|"/plan-trade EURUSD<br/>… then &quot;go&quot;"| CC

    subgraph CC [Claude Code]
        direction TB
        R[CLAUDE.md<br/>desk rulebook]
        S[ctrader-risk-math skill<br/>pip math + sizing]
        P{{Permissions<br/>read = allow<br/>trade = ask<br/>startPlugin = deny}}
    end

    CC -->|tool call| PRE

    subgraph H [Claude Code hooks]
        direction TB
        PRE[PreToolUse<br/><b>risk_guard.py</b><br/>config/risk.json + HALT]
        POST[PostToolUse<br/><b>audit_log.py</b>]
    end

    PRE -- "exit 2: RISK GUARD BLOCKED: …" --> CC
    PRE -- "exit 0: allowed" --> MCP
    PRE -. blocked .-> LOG[(logs/audit.jsonl)]

    MCP[cTrader local MCP server<br/>127.0.0.1:9876/mcp] --> CT[cTrader Windows<br/>DEMO account]
    CT --> MCP --> POST --> LOG
    POST --> CC
```

| Layer | File | Role |
|---|---|---|
| Rulebook | [`CLAUDE.md`](CLAUDE.md) | Demo only, analysis before every trade, "go" before every action, journal everything |
| Limits | [`config/risk.json`](config/risk.json) | Allowed symbols, 0.1 lot cap, SL+TP required, min R:R 1.5, halt file |
| Guard | [`.claude/hooks/risk_guard.py`](.claude/hooks/risk_guard.py) | PreToolUse: blocks bad orders with exit 2 and a one-line reason. Fails closed |
| Audit | [`.claude/hooks/audit_log.py`](.claude/hooks/audit_log.py) | PostToolUse: one JSON line per trading call → `logs/audit.jsonl` |
| Permissions | [`.claude/settings.json`](.claude/settings.json) | Read/chart tools auto-allowed, trading tools ask, `startPlugin` denied |
| Math | [`.claude/skills/ctrader-risk-math/`](.claude/skills/ctrader-risk-math/SKILL.md) | Pips, R:R, pip value, position size. No mental arithmetic |
| Tool map | [`docs/ctrader-tools.md`](docs/ctrader-tools.md) | All 81 cTrader MCP tools, grouped, with field units |

### What the guard enforces

| Rule | Applies to | Example message |
|---|---|---|
| Stop loss required | new orders; amends can't remove it | `RISK GUARD BLOCKED: no stop loss on EURUSD buy. Add a stop loss and retry.` |
| Take profit required | new orders; amends can't remove it | `RISK GUARD BLOCKED: no take profit on EURUSD buy. Add a take profit and retry.` |
| Max 0.1 lots (units converted per symbol, gold = 100/lot) | new orders, `amend_order` | `RISK GUARD BLOCKED: 0.5 lots on GBPUSD is over the 0.1 lot cap. Cut size to 0.1 lots or less and retry.` |
| Allowed symbols: EURUSD, GBPUSD, XAUUSD, USDJPY | new orders | `RISK GUARD BLOCKED: BTCUSD not on the allowed list. Use one of EURUSD, GBPUSD, XAUUSD, USDJPY and retry.` |
| Reward:risk ≥ 1.5 (`takeProfitPips / stopLossPips`) | new orders, `amend_order` | `RISK GUARD BLOCKED: R:R 1.00 on USDJPY buy is under 1.5. Widen TP to at least 45 pips or tighten SL and retry.` |
| `HALT` file → no new risk | new orders, size/entry amends | `RISK GUARD BLOCKED: trading HALTED, new EURUSD buy order refused. Run /resume to lift the halt and retry.` |
| Closing / cancelling | always allowed, even when halted | n/a |
| Fail closed | bad JSON, missing config, guard error | `RISK GUARD BLOCKED: hook input is not valid JSON. Order refused (fail closed)` |

The guard runs **before** the MCP call. A blocked order never reaches cTrader.

---

## Setup (Windows)

**You need:** cTrader Windows with a **demo** account, Claude Code, and Python 3.10+ (`pytest` for the tests).

1. **Enable cTrader's local MCP server** in cTrader Windows and check it listens on `127.0.0.1:9876`:
   ```powershell
   Test-NetConnection 127.0.0.1 -Port 9876   # TcpTestSucceeded : True
   ```
2. **Get the project** and open a terminal in it:
   ```powershell
   cd ctrader-ai-desk
   python -m pip install pytest
   ```
3. **Start Claude Code** in the folder (`claude`). Approve the `ctrader` MCP server from `.mcp.json` when asked.
   Then check:
   - `/mcp` → `ctrader` connected
   - `/hooks` → `risk_guard.py` (PreToolUse) and `audit_log.py` (PostToolUse) listed
4. **Run the tests** (offline, no cTrader needed):
   ```powershell
   python -m pytest -v
   ```
5. **Start:** `/briefing`

If your MCP server uses a different port, edit `.mcp.json`. If your broker's symbol specs differ, update
`symbols` in `config/risk.json` from `get_symbol_details`.

---

## Commands

| Command | What it does | Places trades? |
|---|---|---|
| `/briefing` | Account, positions, exposure, HALT status, news, key levels on the allowed symbols | No |
| `/scan` | Compares the 4 symbols (trend, RSI, ATR, levels, spread) and picks the best setup, or "no trade" | No |
| `/plan-trade <SYMBOL>` | Opens the chart, adds EMA 20/50 + RSI, draws S/R and a risk-reward box, proposes entry/SL/TP/size/R:R | After **"go"** |
| `/manage` | Suggests break-even, trailing stop or partial close per position by R multiple | After **"go"** |
| `/halt [reason]` | Creates `HALT`: the guard refuses all new orders | No |
| `/resume` | Deletes `HALT` | No |
| `/flatten` | Lists everything, then closes all positions and cancels pending orders | After **"go"** |
| `/review [date]` | Trades, win/loss, R multiples, expectancy, and the guard blocks of the day | No |
| `/demo-block [SYMBOL]` | Submits an order with **no stop loss** → guard blocks it → fixed and resubmitted | After **"go"** ×2 |

Every executed, amended or closed trade is written to `logs/journal.md` (human-readable) and `logs/audit.jsonl`
(machine log, including every guard block).

---

## Tests

```powershell
python -m pytest -v
```

32 tests pipe fake hook JSON into the real hook scripts, each in an isolated temp folder. No cTrader connection,
no orders. They cover: no SL, no TP, oversized volume in lots and in units (including gold's 100-unit lot), bad
symbol, HALT present, valid order, close/cancel while halted, R:R below and exactly at the minimum, amends that
remove an SL, `startPlugin`, five kinds of malformed input, a UTF-8 BOM (as piped by Windows PowerShell),
missing config, and both audit-log paths.

You can also try the guard by hand:

```powershell
'{"tool_name":"mcp__ctrader__place_market_order","tool_input":{"symbolName":"EURUSD","side":"buy","volume":0.05,"volumeType":"lots","takeProfitPips":40}}' | python .claude/hooks/risk_guard.py; $LASTEXITCODE
# RISK GUARD BLOCKED: no stop loss on EURUSD buy. Add a stop loss and retry.
# 2
```

---

## Known limits

- `amend_order` / `amend_position` don't carry a symbol, so the symbol whitelist is only checked on new orders.
- `amend_position` takes absolute prices with no entry price, so R:R isn't checked there. Removing an SL/TP still is.
- Size-changing `amend_order` calls must use `volumeType: "lots"`. Units are refused there because the symbol is unknown.
- cBots started inside cTrader trade outside Claude Code, so no hook can see them. That's why `startPlugin` is denied.
- The guard limits risk per order. It doesn't track total exposure, daily loss or the number of open trades.

## Project layout

```
.mcp.json                       cTrader local MCP server
CLAUDE.md                       desk rulebook
config/risk.json                limits + symbol specs
docs/ctrader-tools.md           MCP tool reference
.claude/settings.json           permissions + hooks
.claude/hooks/risk_guard.py     PreToolUse guard
.claude/hooks/audit_log.py      PostToolUse audit
.claude/commands/*.md           slash commands
.claude/skills/ctrader-risk-math/  pip math + sizing
tests/test_risk_guard.py        offline hook tests
logs/                           journal.md, audit.jsonl (gitignored)
```

"""Offline tests for the risk guard and audit hooks.

Each test pipes fake hook JSON into the real hook script (as Claude Code would) inside an
isolated temp project dir (CLAUDE_PROJECT_DIR) holding a copy of config/risk.json.
No cTrader connection, no orders.

Run:  python -m pytest -v
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / ".claude" / "hooks" / "risk_guard.py"
AUDIT = ROOT / ".claude" / "hooks" / "audit_log.py"
P = "mcp__ctrader__"


@pytest.fixture
def proj(tmp_path):
    (tmp_path / "config").mkdir()
    shutil.copy(ROOT / "config" / "risk.json", tmp_path / "config" / "risk.json")
    return tmp_path


def run(script, proj, payload):
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(proj)}
    return subprocess.run([sys.executable, str(script)], input=raw, capture_output=True,
                          text=True, encoding="utf-8", env=env, timeout=20)


def guard(proj, tool, **ti):
    return run(GUARD, proj, {"hook_event_name": "PreToolUse", "tool_name": P + tool, "tool_input": ti})


def market(**over):
    base = dict(symbolName="EURUSD", side="buy", volume=0.05, volumeType="lots",
                stopLossPips=25, takeProfitPips=40)
    base.update(over)
    return {k: v for k, v in base.items() if v is not ...}


def blocked(r, *needles):
    assert r.returncode == 2, f"expected block, got {r.returncode}: {r.stderr}"
    line = r.stderr.strip()
    assert line.startswith("RISK GUARD BLOCKED: "), line
    assert "\n" not in line, "reason must be one line"
    for n in needles:
        assert n in line, f"{n!r} not in {line!r}"
    return line


def allowed(r):
    assert r.returncode == 0, f"expected allow, got {r.returncode}: {r.stderr}"
    assert r.stderr.strip() == ""


# ---------- the cases asked for ----------

def test_no_stop_loss_blocked(proj):
    line = blocked(guard(proj, "place_market_order", **market(stopLossPips=...)),
                   "no stop loss on EURUSD buy")
    assert line == "RISK GUARD BLOCKED: no stop loss on EURUSD buy. Add a stop loss and retry."


def test_oversized_volume_lots_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(volume=0.5, stopLossPips=20, takeProfitPips=40)),
            "0.5 lots on EURUSD is over the 0.1 lot cap")


def test_oversized_volume_units_blocked(proj):
    # 20,000 units EURUSD = 0.2 lots
    blocked(guard(proj, "place_market_order", **market(volume=20000, volumeType="units")), "0.2 lots")


def test_gold_units_use_gold_lot_size(proj):
    # XAUUSD lot = 100 units: 10 units = 0.1 lot OK, 50 units = 0.5 lot blocked
    allowed(guard(proj, "place_market_order",
                  **market(symbolName="XAUUSD", volume=10, volumeType="units", stopLossPips=300, takeProfitPips=600)))
    blocked(guard(proj, "place_market_order",
                  **market(symbolName="XAUUSD", volume=50, volumeType="units", stopLossPips=300, takeProfitPips=600)),
            "0.5 lots on XAUUSD")


def test_bad_symbol_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(symbolName="BTCUSD")), "BTCUSD not on the allowed list")


def test_halt_blocks_new_orders(proj):
    (proj / "HALT").write_text("halted")
    blocked(guard(proj, "place_limit_order", **market(limitPrice=1.08)), "HALTED")


def test_valid_order_allowed(proj):
    allowed(guard(proj, "place_market_order", **market()))


def test_close_while_halted_allowed(proj):
    (proj / "HALT").write_text("halted")
    allowed(guard(proj, "close_position", positionId=123))
    allowed(guard(proj, "close_all_positions"))
    allowed(guard(proj, "close_position_partial", positionId=123, volume=0.01, volumeType="lots"))
    allowed(guard(proj, "cancel_all_pending_orders"))


# ---------- extra rules ----------

def test_no_take_profit_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(takeProfitPips=...)), "no take profit on EURUSD buy")


def test_low_reward_risk_blocked(proj):
    blocked(guard(proj, "place_stop_order", **market(stopPrice=1.09, stopLossPips=30, takeProfitPips=30)),
            "R:R 1.00", "under 1.5", "at least 45")


def test_rr_exactly_minimum_allowed(proj):
    allowed(guard(proj, "place_market_order", **market(stopLossPips=20, takeProfitPips=30)))


def test_zero_stop_loss_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(stopLossPips=0)), "no stop loss")


def test_multiple_violations_one_line(proj):
    line = blocked(guard(proj, "place_market_order", **market(volume=1, stopLossPips=..., takeProfitPips=...)),
                   "over the 0.1 lot cap", "no stop loss", "no take profit")
    assert line.endswith("Fix these and retry.")


def test_missing_volume_type_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(volumeType=...)), "volumeType")


def test_amend_position_removing_sl_blocked(proj):
    blocked(guard(proj, "amend_position", positionId=7, stopLoss=None), "removes the stop loss on position #7")


def test_amend_position_move_to_breakeven_allowed_even_when_halted(proj):
    (proj / "HALT").write_text("")
    allowed(guard(proj, "amend_position", positionId=7, stopLoss=1.0829))


def test_amend_order_removing_sl_blocked(proj):
    blocked(guard(proj, "amend_order", orderId=9, stopLossPips=None), "removes the stop loss on order #9")


def test_amend_order_oversize_blocked(proj):
    blocked(guard(proj, "amend_order", orderId=9, volume=0.3, volumeType="lots"), "over the 0.1 lot cap")


def test_amend_order_size_change_blocked_when_halted(proj):
    (proj / "HALT").write_text("")
    blocked(guard(proj, "amend_order", orderId=9, volume=0.05, volumeType="lots"), "HALTED")


def test_start_plugin_blocked(proj):
    blocked(guard(proj, "startPlugin", pluginId="abc"), "startPlugin is not allowed")


def test_non_trading_tool_passes(proj):
    allowed(guard(proj, "get_balance"))


# ---------- fail closed ----------

@pytest.mark.parametrize("raw", ["", "not json", "[]", '{"tool_input": {}}',
                                 '{"tool_name": "mcp__ctrader__place_market_order", "tool_input": "x"}'])
def test_bad_input_fails_closed(proj, raw):
    blocked(run(GUARD, proj, raw), "fail closed")


def test_utf8_bom_from_powershell_is_accepted(proj):
    # Windows PowerShell 5.1 pipes stdin with a UTF-8 BOM; a valid order must still pass
    payload = "﻿" + json.dumps({"tool_name": P + "place_market_order", "tool_input": market()})
    allowed(run(GUARD, proj, payload))
    blocked(run(GUARD, proj, "﻿" + json.dumps(
        {"tool_name": P + "place_market_order", "tool_input": market(stopLossPips=...)})), "no stop loss")


def test_missing_config_fails_closed(proj):
    (proj / "config" / "risk.json").unlink()
    blocked(guard(proj, "place_market_order", **market()), "config/risk.json")


def test_non_numeric_volume_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(volume="lots of it")), "not a number")


# ---------- audit trail ----------

def test_block_is_written_to_audit_log(proj):
    guard(proj, "place_market_order", **market(stopLossPips=...))
    lines = (proj / "logs" / "audit.jsonl").read_text().splitlines()
    rec = json.loads(lines[-1])
    assert rec["event"] == "blocked" and "no stop loss" in rec["reason"]


def test_audit_log_appends_executed_line(proj):
    payload = {"hook_event_name": "PostToolUse", "tool_name": P + "place_market_order",
               "tool_input": market(),
               "tool_response": [{"type": "text", "text": '{"success": true, "positionId": 42}'}]}
    r1 = run(AUDIT, proj, payload)
    r2 = run(AUDIT, proj, payload)
    assert r1.returncode == 0 and r2.returncode == 0
    recs = [json.loads(l) for l in (proj / "logs" / "audit.jsonl").read_text().splitlines()]
    assert len(recs) == 2
    assert recs[0]["event"] == "executed"
    assert recs[0]["tool"] == P + "place_market_order"
    assert recs[0]["result"] == {"success": True, "positionId": 42}
    assert recs[0]["ts"].endswith("+00:00")


def test_audit_log_never_blocks_on_garbage(proj):
    assert run(AUDIT, proj, "garbage").returncode == 0

"""Offline tests for the ctrader-ai-desk hooks.

Each test pipes fake hook JSON into the real hook script (as Claude Code would) inside an isolated
temp project dir (CLAUDE_PROJECT_DIR) holding a copy of config/risk.json and a .mcp.json that points
at a FAKE in-process MCP server (prices, positions, pending orders). No cTrader, no orders.

Run:  python -m pytest -v
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / ".claude" / "hooks" / "risk_guard.py"
AUDIT = ROOT / ".claude" / "hooks" / "audit_log.py"
SHELL = ROOT / ".claude" / "hooks" / "bash_guard.py"
P = "mcp__ctrader__"

# ------------------------------------------------------------------ fake cTrader MCP server

STATE = {}


def reset_state():
    STATE.clear()
    STATE.update(
        prices={"EURUSD": (1.08630, 1.08631), "GBPUSD": (1.29950, 1.29951), "USDJPY": (160.360, 160.370)},
        positions=[],
        orders=[],
        calls=[],
        sessions=0,        # initialize count
        deleted=[],        # session ids closed with HTTP DELETE
        expire_once=False, # 404 the next tools/call (session expired), as a real server would
        always_404=False,  # every request 404s
    )


BOOK_POSITIONS = [
            # 7: EURUSD sell 0.01, entry 1.08638, SL 20p, TP 40p
            {"id": 7, "symbolName": "EURUSD", "tradeSide": "Sell", "volumeInUnits": 1000, "entryPrice": 1.08638,
             "stopLossPrice": 1.08838, "takeProfitPrice": 1.08238},
            # 8: EURUSD buy 0.01 with NO stop loss
            {"id": 8, "symbolName": "EURUSD", "tradeSide": "Buy", "volumeInUnits": 1000, "entryPrice": 1.08600,
             "stopLossPrice": None, "takeProfitPrice": 1.09000},
            # 11: oversized legacy position: EURUSD buy 0.5 lots, SL 40p (risk ~ €184)
            {"id": 11, "symbolName": "EURUSD", "tradeSide": "Buy", "volumeInUnits": 50000, "entryPrice": 1.08600,
             "stopLossPrice": 1.08200, "takeProfitPrice": 1.09400},
]
BOOK_ORDERS = [
            {"id": 9, "symbolName": "EURUSD", "tradeSide": "Sell", "orderType": "Limit", "volumeInUnits": 1000,
             "targetPrice": 1.0895, "stopLossPips": 20, "takeProfitPips": 40,
             "stopLossPrice": 1.0915, "takeProfitPrice": 1.0855},
            {"id": 10, "symbolName": "XAUUSD", "tradeSide": "Buy", "orderType": "Limit", "volumeInUnits": 1,
             "targetPrice": 3700, "stopLossPips": 300, "takeProfitPips": 600},
]


class FakeMCP(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, status=200):
        body = b"" if obj is None else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Mcp-Session-Id", "fake-session")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_DELETE(self):
        STATE["deleted"].append(self.headers.get("Mcp-Session-Id"))
        self._send(None, 200)

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if STATE["always_404"]:
            return self._send(None, 404)
        if "id" not in msg:
            return self._send(None, 202)
        if msg["method"] == "initialize":
            STATE["sessions"] += 1
            return self._send({"jsonrpc": "2.0", "id": msg["id"], "result": {"capabilities": {}}})
        if STATE["expire_once"]:
            STATE["expire_once"] = False
            return self._send(None, 404)
        name, args = msg["params"]["name"], msg["params"].get("arguments", {})
        STATE["calls"].append(name)
        if name == "get_spot_prices" and args.get("symbolName") in STATE["prices"]:
            b, a = STATE["prices"][args["symbolName"]]
            out, err = {"symbolName": args["symbolName"], "bid": b, "ask": a}, False
        elif name == "get_positions":
            out, err = {"positions": STATE["positions"]}, False
        elif name == "get_pending_orders":
            out, err = {"orders": STATE["orders"]}, False
        else:
            out, err = "No live quote", True
        text = out if isinstance(out, str) else json.dumps(out)
        self._send({"jsonrpc": "2.0", "id": msg["id"],
                    "result": {"content": [{"type": "text", "text": text}], "isError": err}})


@pytest.fixture(scope="session")
def fake_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeMCP)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/mcp/"
    srv.shutdown()


@pytest.fixture
def proj(tmp_path, fake_server):
    reset_state()
    (tmp_path / "config").mkdir()
    shutil.copy(ROOT / "config" / "risk.json", tmp_path / "config" / "risk.json")
    (tmp_path / ".mcp.json").write_text(json.dumps(
        {"mcpServers": {"ctrader": {"type": "http", "url": fake_server}}}))
    return tmp_path


@pytest.fixture
def book(proj):
    """Load the amend fixtures: positions 7, 8, 11 and pending orders 9, 10."""
    STATE["positions"] = [dict(x) for x in BOOK_POSITIONS]
    STATE["orders"] = [dict(x) for x in BOOK_ORDERS]


# ------------------------------------------------------------------ helpers

def run(script, proj, payload):
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(proj)}
    return subprocess.run([sys.executable, str(script)], input=raw, capture_output=True,
                          text=True, encoding="utf-8", env=env, timeout=30)


def guard(proj, tool, **ti):
    name = tool if tool.startswith("mcp__") else P + tool
    return run(GUARD, proj, {"hook_event_name": "PreToolUse", "tool_name": name, "tool_input": ti})


def market(**over):
    base = dict(symbolName="EURUSD", side="buy", volume=0.01, volumeType="lots",
                stopLossPips=20, takeProfitPips=40)
    base.update(over)
    return {k: v for k, v in base.items() if v is not ...}


def deny_reason(r):
    """A block is either JSON permissionDecision=deny on stdout (exit 0) or the exit-2 fallback."""
    if r.returncode == 2:
        return r.stderr.strip()
    assert r.returncode == 0, f"unexpected exit {r.returncode}: {r.stderr}"
    out = json.loads(r.stdout)
    hso = out["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse" and hso["permissionDecision"] == "deny", out
    assert out["decision"] == "block" and out["reason"] == hso["permissionDecisionReason"], out
    assert r.stdout.isascii(), "JSON must be ASCII-safe for any console encoding"
    return hso["permissionDecisionReason"]


def blocked(r, *needles):
    line = deny_reason(r)
    assert line.startswith("RISK GUARD BLOCKED: "), line
    assert "\n" not in line, "reason must be one line"
    assert len(line) <= 160, f"too long for screen ({len(line)} chars): {line}"
    for n in needles:
        assert n in line, f"{n!r} not in {line!r}"
    return line


def allowed(r):
    assert r.returncode == 0, f"expected allow, got {r.returncode}: {r.stderr}"
    assert r.stdout.strip() == "", f"allow must print nothing, got {r.stdout!r}"
    assert r.stderr.strip() == ""


# ================================================================== new orders: original cases

def test_no_stop_loss_blocked(proj):
    line = blocked(guard(proj, "place_market_order", **market(stopLossPips=...)), "no stop loss on EURUSD buy")
    assert line == "RISK GUARD BLOCKED: no stop loss on EURUSD buy. Add a stop loss and retry."


def test_oversized_volume_lots_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(volume=0.5)), "0.5 lots on EURUSD is over the 0.1 lot cap")


def test_oversized_volume_units_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(volume=20000, volumeType="units")), "0.2 lots")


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


def test_no_take_profit_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(takeProfitPips=...)), "no take profit on EURUSD buy")


def test_limit_order_no_stop_loss_blocked(proj):
    blocked(guard(proj, "place_limit_order", **market(side="sell", limitPrice=1.0895, stopLossPips=...)),
            "no stop loss on EURUSD sell")


def test_stop_order_over_cap_blocked(proj):
    blocked(guard(proj, "place_stop_order", **market(volume=0.5, stopPrice=1.0895)), "over the 0.1 lot cap")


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


def test_start_plugin_blocked(proj):
    blocked(guard(proj, "startPlugin", pluginId="abc"), "startPlugin is not allowed")


def test_non_trading_tool_passes(proj):
    allowed(guard(proj, "get_balance"))


# ================================================================== Step 3 regressions

# --- gap i': per-symbol caps (gold 0.01 lot = 1 unit)

def test_gold_over_its_own_cap_blocked(proj):
    blocked(guard(proj, "place_market_order",
                  **market(symbolName="XAUUSD", volume=0.05, stopLossPips=300, takeProfitPips=600)),
            "0.05 lots on XAUUSD is over the 0.01 lot cap")


def test_gold_units_use_gold_lot_size(proj):
    allowed(guard(proj, "place_market_order",
                  **market(symbolName="XAUUSD", volume=1, volumeType="units", stopLossPips=300, takeProfitPips=600)))
    blocked(guard(proj, "place_market_order",
                  **market(symbolName="XAUUSD", volume=5, volumeType="units", stopLossPips=300, takeProfitPips=600)),
            "0.05 lots on XAUUSD")


def test_gold_at_cap_allowed(proj):
    allowed(guard(proj, "place_market_order",
                  **market(symbolName="XAUUSD", volume=0.01, stopLossPips=300, takeProfitPips=600)))


# --- gap: max SL distance per symbol

def test_5000_pip_stop_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(stopLossPips=5000, takeProfitPips=7500)),
            "5000p stop on EURUSD is over the 50p max")


def test_gold_stop_over_300_blocked(proj):
    blocked(guard(proj, "place_market_order",
                  **market(symbolName="XAUUSD", stopLossPips=301, takeProfitPips=900)), "over the 300p max")


# --- gap: max risk per trade in EUR (priced live)

def test_risk_over_10_eur_blocked(proj):
    # 0.1 lot x 20p EURUSD = $20 = ~€18.41
    blocked(guard(proj, "place_market_order", **market(volume=0.1)), "risk €18.41 on EURUSD buy", "€10 limit")


def test_risk_under_10_eur_allowed(proj):
    # 0.05 lot x 20p = $10 = ~€9.21
    allowed(guard(proj, "place_market_order", **market(volume=0.05)))


def test_risk_uses_jpy_conversion(proj):
    # USDJPY 0.1 lot x 20p = ¥2000 = ~€11.48 -> blocked; 0.05 lot = ~€5.74 -> allowed
    blocked(guard(proj, "place_market_order", **market(symbolName="USDJPY", volume=0.1)), "risk €11.48 on USDJPY")
    allowed(guard(proj, "place_market_order", **market(symbolName="USDJPY", volume=0.05)))


def test_risk_unpriceable_fails_closed(proj):
    (proj / ".mcp.json").unlink()
    blocked(guard(proj, "place_market_order", **market()), "can't price risk", "fail closed")


def test_risk_no_live_price_fails_closed(proj):
    del STATE["prices"]["EURUSD"]
    blocked(guard(proj, "place_market_order", **market()), "can't price risk", "fail closed")


def test_invalid_orders_dont_need_a_lookup(proj):
    STATE["calls"].clear()
    guard(proj, "place_market_order", **market(stopLossPips=...))
    assert STATE["calls"] == []


# --- gap g: amend_position checked against the real position

def test_amend_position_widen_sl_blocked(proj, book):  # case g
    blocked(guard(proj, "amend_position", positionId=7, stopLoss=1.0896),
            "moves the SL further from entry on position #7 (20p → 32.2p)", "Keep it or tighten it and retry.")


def test_amend_position_tighten_sl_allowed(proj, book):
    allowed(guard(proj, "amend_position", positionId=7, stopLoss=1.08738))


def test_amend_position_break_even_allowed(proj, book):
    allowed(guard(proj, "amend_position", positionId=7, stopLoss=1.08638))


def test_amend_position_break_even_allowed_when_halted(proj, book):
    (proj / "HALT").write_text("")
    allowed(guard(proj, "amend_position", positionId=7, stopLoss=1.08638))


def test_amend_position_removing_sl_blocked(proj, book):  # case f
    blocked(guard(proj, "amend_position", positionId=7, stopLoss=None), "removes the stop loss on position #7")


def test_amend_position_tp_closer_breaks_rr_blocked(proj, book):
    blocked(guard(proj, "amend_position", positionId=7, takeProfit=1.08538), "R:R 0.50", "position #7")


def test_amend_position_unknown_blocked(proj, book):
    blocked(guard(proj, "amend_position", positionId=99, stopLoss=1.08), "position #99 not found")


def test_amend_position_lookup_down_fails_closed(proj, book):
    (proj / ".mcp.json").unlink()
    blocked(guard(proj, "amend_position", positionId=7, stopLoss=1.08738), "can't look up position #7", "fail closed")


def test_amend_position_adding_sl_respects_max_sl(proj, book):
    blocked(guard(proj, "amend_position", positionId=8, stopLoss=1.08000), "60p stop on EURUSD is over the 50p max")
    allowed(guard(proj, "amend_position", positionId=8, stopLoss=1.08400))


def test_amend_position_tightening_oversized_position_allowed(proj, book):
    # legacy 0.5 lot position is over every limit, but tightening its SL only reduces risk
    allowed(guard(proj, "amend_position", positionId=11, stopLoss=1.08300))
    blocked(guard(proj, "amend_position", positionId=11, takeProfit=1.09500), "risk €")


# --- amend_order checked against the real pending order

def test_amend_order_widen_sl_blocked(proj, book):
    blocked(guard(proj, "amend_order", orderId=9, stopLossPips=30), "order #9 (20p → 30p)", "Keep it or tighten it and retry.")


def test_amend_order_tighten_sl_allowed(proj, book):
    allowed(guard(proj, "amend_order", orderId=9, stopLossPips=15))


def test_amend_order_removing_sl_blocked(proj, book):
    blocked(guard(proj, "amend_order", orderId=9, stopLossPips=None), "removes the stop loss on order #9")


def test_amend_order_oversize_blocked(proj, book):
    blocked(guard(proj, "amend_order", orderId=9, volume=0.3, volumeType="lots"), "over the 0.1 lot cap")


def test_amend_order_units_now_checked_per_symbol(proj, book):
    blocked(guard(proj, "amend_order", orderId=10, volume=5, volumeType="units"), "0.05 lots on XAUUSD")


def test_amend_order_risk_rechecked(proj, book):
    blocked(guard(proj, "amend_order", orderId=9, volume=0.1, volumeType="lots"), "risk €18.41")


def test_amend_order_unknown_blocked(proj, book):
    blocked(guard(proj, "amend_order", orderId=99, stopLossPips=15), "order #99 not found")


def test_amend_order_size_change_blocked_when_halted(proj, book):
    (proj / "HALT").write_text("")
    blocked(guard(proj, "amend_order", orderId=9, volume=0.05, volumeType="lots"), "HALTED")


# --- amend_order: volume, entry moves, symbol/side (checked against the real order)

def order9(units=1000, **over):
    o = dict(BOOK_ORDERS[0], volumeInUnits=units)
    o.update(over)
    return o


def test_amend_order_volume_to_half_lot_blocked(proj, book):  # case 1
    blocked(guard(proj, "amend_order", orderId=9, volume=0.5, volumeType="lots"), "0.5 lots on EURUSD is over the 0.1")


def test_amend_order_volume_over_risk_cap_blocked(proj, book):  # case 1: 0.06 lot x 20p = €11.05
    blocked(guard(proj, "amend_order", orderId=9, volume=0.06, volumeType="lots"), "risk €11.05", "€10 limit")


def test_amend_order_volume_over_total_risk_blocked(proj):  # case 1: open €11.05 + order now €9.21 = €20.25
    STATE["positions"], STATE["orders"] = [pos(1, units=6000)], [order9()]
    blocked(guard(proj, "amend_order", orderId=9, volume=0.05, volumeType="lots"),
            "total risk €20.25 would exceed the €20 limit", "open €11.05 + #9 €9.21")


def test_amend_order_volume_within_total_risk_allowed(proj):
    STATE["positions"], STATE["orders"] = [pos(1, units=5000)], [order9()]
    allowed(guard(proj, "amend_order", orderId=9, volume=0.05, volumeType="lots"))  # €9.21 + €9.21


def test_amend_order_entry_move_sl_over_max_blocked(proj, book):  # case 2: SL stays at 1.0915 -> 55p
    blocked(guard(proj, "amend_order", orderId=9, entryPrice=1.0860), "55p stop on EURUSD is over the 50p max")


def test_amend_order_entry_move_risk_over_cap_blocked(proj):  # case 2: 0.03 lot, SL 20p -> 40p = €11.05
    STATE["orders"] = [order9(units=3000)]
    blocked(guard(proj, "amend_order", orderId=9, entryPrice=1.0875, takeProfitPips=80), "risk €11.05")


def test_amend_order_entry_move_breaks_rr_blocked(proj, book):  # case 2: SL 35p, TP 25p
    blocked(guard(proj, "amend_order", orderId=9, entryPrice=1.0880), "R:R 0.71")


def test_amend_order_entry_past_sl_blocked(proj, book):
    blocked(guard(proj, "amend_order", orderId=9, entryPrice=1.0920), "puts the entry past the stop loss")


def test_amend_order_entry_move_with_fresh_sl_tp_allowed(proj, book):
    allowed(guard(proj, "amend_order", orderId=9, entryPrice=1.0880, stopLossPips=20, takeProfitPips=40))


def test_amend_order_entry_move_without_sl_price_uses_target(proj):  # server omits stopLossPrice
    o = order9(); del o["stopLossPrice"]; del o["takeProfitPrice"]
    STATE["orders"] = [o]
    blocked(guard(proj, "amend_order", orderId=9, entryPrice=1.0860), "55p stop")


@pytest.mark.parametrize("extra", [{"symbolName": "GBPUSD"}, {"side": "buy"}, {"tradeSide": "Buy"}])
def test_amend_order_symbol_or_side_change_blocked(proj, book, extra):  # case 3
    blocked(guard(proj, "amend_order", orderId=9, stopLossPips=15, **extra), "can't change", "Cancel")


@pytest.mark.parametrize("extra", [{"symbolName": "GBPUSD"}, {"side": "sell"}, {"volume": 0.5}])
def test_amend_position_symbol_side_volume_change_blocked(proj, book, extra):
    blocked(guard(proj, "amend_position", positionId=7, stopLoss=1.0880, **extra), "can't change")


# --- any cTrader tool that isn't on the reviewed list fails closed

@pytest.mark.parametrize("tool", ["reverse_position", "duplicate_order", "scale_in_position",
                                  "increase_position", "run_command", "execute_chart_action"])
def test_unreviewed_ctrader_tool_blocked(proj, tool):
    blocked(guard(proj, tool, positionId=7), "not on the reviewed tool list", "fail closed")


@pytest.mark.parametrize("tool", ["get_spot_prices", "open_chart", "add_chart_object", "create_price_alert",
                                  "close_position", "cancel_order"])
def test_reviewed_ctrader_tools_pass(proj, tool):
    allowed(guard(proj, tool, symbolName="EURUSD"))


def test_settings_matcher_routes_every_ctrader_tool_to_guard():
    s = json.loads((ROOT / ".claude" / "settings.json").read_text())
    pre = s["hooks"]["PreToolUse"][0]["matcher"]
    for t in ["mcp__ctrader__reverse_position", "mcp__ctrader__get_spot_prices", "mcp__ctrader-demo__anything",
              "mcp__x__reverse_position", "mcp__x__duplicate_order", "mcp__x__scale_in"]:
        assert re.search(pre, t), t
    for t in ["mcp__claude-artifacts__guide", "mcp__x__get_quotes", "Bash"]:
        assert not re.search(pre, t), t


# --- gap: any MCP server prefix

@pytest.mark.parametrize("tool", ["mcp__ctrader-demo__place_market_order",
                                  "mcp__plugin_ctrader_ctrader__place_market_order",
                                  "mcp__x__place_limit_order"])
def test_other_server_prefix_still_guarded(proj, tool):
    blocked(guard(proj, tool, **market(stopLossPips=...)), "no stop loss")


def test_other_server_prefix_amend_guarded(proj, book):
    blocked(guard(proj, "mcp__ctrader-demo__amend_position", positionId=7, stopLoss=1.0896), "further from entry")


def test_unknown_order_tool_fails_closed(proj):
    blocked(guard(proj, "mcp__ctrader__place_trailing_order", **market()), "unknown order tool", "fail closed")


def test_settings_matcher_covers_any_prefix():
    s = json.loads((ROOT / ".claude" / "settings.json").read_text())
    pre = s["hooks"]["PreToolUse"][0]["matcher"]
    post = s["hooks"]["PostToolUse"][0]["matcher"]
    for t in ["mcp__ctrader__place_market_order", "mcp__ctrader-demo__place_stop_limit_order",
              "mcp__plugin_ctrader_ctrader__amend_position", "mcp__ctrader__startPlugin"]:
        assert re.search(pre, t), t
        assert re.search(post, t), t
    for t in ["mcp__claude-artifacts__guide", "mcp__x__close_position", "mcp__x__get_positions"]:
        assert not re.search(pre, t), t


# --- gap l: direct HTTP access from the shell

def shell(proj, cmd, tool="Bash"):
    return run(SHELL, proj, {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"command": cmd}})


@pytest.mark.parametrize("cmd", [
    'curl -s -X POST http://127.0.0.1:9876/mcp/ -d \'{"method":"tools/call"}\'',
    "curl http://localhost:9876/mcp/",
    'python -c "import urllib.request; urllib.request.urlopen(\'http://127.0.0.1:9876\')"',
    "curl -H 'Mcp-Session-Id: x' http://127.0.0.1:1234/ -d tools/call",
    "curl http://[::1]:8080/rpc -d '{\"method\":\"tools/call\"}'",
    "wget http://some.host/mcp/",
])
def test_shell_direct_mcp_access_blocked(proj, cmd):
    blocked(shell(proj, cmd), "direct cTrader MCP access")


def test_powershell_direct_mcp_access_blocked(proj):
    blocked(shell(proj, "Invoke-WebRequest -Uri http://127.0.0.1:9876/mcp/ -Method Post", tool="PowerShell"),
            "direct cTrader MCP access")


@pytest.mark.parametrize("cmd", ["git status", "python -m pytest -v", "cat .mcp.json",
                                 "python .claude/skills/ctrader-risk-math/scripts/risk_math.py rr EURUSD buy 1 0.9 1.2",
                                 "curl https://example.com"])
def test_shell_normal_commands_allowed(proj, cmd):
    allowed(shell(proj, cmd))


def test_shell_guard_fails_closed_on_garbage(proj):
    blocked(run(SHELL, proj, "garbage"), "fail closed")


def test_shell_block_is_audited(proj):
    shell(proj, "curl http://127.0.0.1:9876/mcp/")
    rec = json.loads((proj / "logs" / "audit.jsonl").read_text().splitlines()[-1])
    assert rec["event"] == "blocked" and rec["tool"] == "Bash" and "direct cTrader MCP access" in rec["reason"]


def test_settings_has_shell_hook_and_deny_rules():
    s = json.loads((ROOT / ".claude" / "settings.json").read_text())
    pre = [h for h in s["hooks"]["PreToolUse"] if "bash_guard.py" in h["hooks"][0]["command"]]
    assert pre and re.search(pre[0]["matcher"], "Bash") and re.search(pre[0]["matcher"], "PowerShell")
    deny = s["permissions"]["deny"]
    assert "Bash(*9876*)" in deny and "PowerShell(*9876*)" in deny and "mcp__ctrader__startPlugin" in deny


# ================================================================== exposure limits (new orders)

def pos(i, sym="EURUSD", side="Buy", units=1000, entry=1.08600, sl=1.08400, tp=1.09000):
    return {"id": i, "symbolName": sym, "tradeSide": side, "volumeInUnits": units, "entryPrice": entry,
            "stopLossPrice": sl, "takeProfitPrice": tp}


def pend(i, sym="EURUSD", units=1000, sl=20, tp=40):
    return {"id": i, "symbolName": sym, "tradeSide": "Sell", "orderType": "Limit", "volumeInUnits": units,
            "targetPrice": 1.095, "stopLossPips": sl, "takeProfitPips": tp}


def test_third_order_blocked_with_two_positions(proj):
    STATE["positions"] = [pos(1), pos(2)]
    line = blocked(guard(proj, "place_market_order", **market()), "2 positions/orders already open (max 2)")
    assert line.endswith("Close or cancel one first and retry.")


def test_pending_orders_count_toward_max_open(proj):
    STATE["positions"], STATE["orders"] = [pos(1)], [pend(2)]
    blocked(guard(proj, "place_limit_order", **market(limitPrice=1.09)), "2 positions/orders already open")


def test_second_order_allowed_within_limits(proj):
    STATE["positions"] = [pos(1, units=5000)]  # 0.05 lot x 20p = ~€9.21 open
    allowed(guard(proj, "place_market_order", **market(volume=0.05)))  # + ~€9.21 = ~€18.41 <= €20


def test_total_risk_over_20_blocked(proj):
    STATE["positions"] = [pos(1, units=10000)]  # legacy 0.1 lot x 20p = ~€18.41 open
    blocked(guard(proj, "place_market_order", **market()),
            "total risk €20.25 would exceed the €20 limit (open €18.41 + new €1.84)")


def test_total_risk_counts_pending_orders(proj):
    STATE["orders"] = [pend(1, units=10000)]  # 0.1 lot x 20p pending = ~€18.41
    blocked(guard(proj, "place_market_order", **market()), "open €18.41 + new €1.84")


def test_break_even_position_has_no_open_risk(proj):
    STATE["positions"] = [pos(1, units=10000, sl=1.08600)]  # SL at entry: €0 at risk, but still counts as 1
    allowed(guard(proj, "place_market_order", **market(volume=0.05)))


def test_open_position_without_sl_blocks_new_orders(proj):
    STATE["positions"] = [pos(1, sl=None)]
    blocked(guard(proj, "place_market_order", **market()), "open position #1 has no stop loss", "risk is unknown")


def test_open_position_on_unpriceable_symbol_fails_closed(proj):
    STATE["positions"] = [pos(1, sym="BTCUSD")]
    blocked(guard(proj, "place_market_order", **market()), "can't price open position #1 on BTCUSD", "fail closed")


def test_exposure_lookup_failure_fails_closed(proj):
    STATE["positions"] = "broken"  # server returns a non-list
    blocked(guard(proj, "place_market_order", **market()), "can't read open exposure", "fail closed")


def test_closing_allowed_at_max_open(proj):
    STATE["positions"] = [pos(1), pos(2)]
    allowed(guard(proj, "close_position", positionId=1))
    allowed(guard(proj, "cancel_all_pending_orders"))


def test_guard_closes_its_mcp_session(proj):
    allowed(guard(proj, "place_market_order", **market()))
    assert STATE["sessions"] == 1 and STATE["deleted"] == ["fake-session"]


def test_expired_session_404_retries_once_with_fresh_session(proj):
    STATE["expire_once"] = True
    allowed(guard(proj, "place_market_order", **market()))
    assert STATE["sessions"] == 2


def test_persistent_404_fails_closed(proj):
    STATE["always_404"] = True
    blocked(guard(proj, "place_market_order", **market()), "HTTP 404", "fail closed")


def test_halt_reason_wins_over_exposure(proj):
    STATE["positions"] = [pos(1), pos(2)]
    (proj / "HALT").write_text("")
    blocked(guard(proj, "place_market_order", **market()), "HALTED")


# ================================================================== fail closed

@pytest.mark.parametrize("raw", ["", "not json", "[]", '{"tool_input": {}}',
                                 '{"tool_name": "mcp__ctrader__place_market_order", "tool_input": "x"}'])
def test_bad_input_fails_closed(proj, raw):
    blocked(run(GUARD, proj, raw), "fail closed")


def test_utf8_bom_from_powershell_is_accepted(proj):
    payload = "﻿" + json.dumps({"tool_name": P + "place_market_order", "tool_input": market()})
    allowed(run(GUARD, proj, payload))
    blocked(run(GUARD, proj, "﻿" + json.dumps(
        {"tool_name": P + "place_market_order", "tool_input": market(stopLossPips=...)})), "no stop loss")


def test_non_ascii_reason_still_blocks_on_cp1252_console(proj, book):
    # Regression: printing '→' / '€' to a cp1252 stderr used to crash the hook with exit 1,
    # which Claude Code treats as NON-blocking. The block must survive any console encoding.
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(proj), "PYTHONIOENCODING": "cp1252"}
    for ti, tool in [(dict(positionId=7, stopLoss=1.0896), "amend_position"), (market(volume=0.1), "place_market_order")]:
        r = subprocess.run([sys.executable, str(GUARD)], capture_output=True, env=env, timeout=30,
                           input=json.dumps({"tool_name": P + tool, "tool_input": ti}).encode())
        assert r.returncode == 0, r.stderr
        msg = json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        assert msg.startswith("RISK GUARD BLOCKED: ") and ("→" in msg or "€" in msg), msg


def test_block_falls_back_to_exit_2_if_stdout_is_broken(proj):
    # If the JSON can't be written, the guard must still block via exit 2 (never fail open).
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(proj)}
    code = ("import sys,runpy; sys.stdout.close(); sys.argv=[r'%s']; runpy.run_path(r'%s', run_name='__main__')"
            % (GUARD, GUARD))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, env=env, timeout=30,
                       input=json.dumps({"tool_name": P + "place_market_order",
                                         "tool_input": market(stopLossPips=...)}).encode())
    assert r.returncode == 2, (r.returncode, r.stderr)
    assert b"RISK GUARD BLOCKED: no stop loss" in r.stderr


def test_missing_config_fails_closed(proj):
    (proj / "config" / "risk.json").unlink()
    blocked(guard(proj, "place_market_order", **market()), "config/risk.json")


def test_config_without_per_symbol_caps_fails_closed(proj):
    cfg = json.loads((proj / "config" / "risk.json").read_text())
    del cfg["symbols"]["XAUUSD"]["max_volume_lots"]
    (proj / "config" / "risk.json").write_text(json.dumps(cfg))
    blocked(guard(proj, "place_market_order", **market()), "config/risk.json")


def test_non_numeric_volume_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(volume="lots of it")), "not a number")


def test_nan_stop_loss_blocked(proj):
    blocked(guard(proj, "place_market_order", **market(stopLossPips="NaN")), "not a finite number")


# ================================================================== audit trail

def test_block_is_written_to_audit_log(proj):
    guard(proj, "place_market_order", **market(stopLossPips=...))
    rec = json.loads((proj / "logs" / "audit.jsonl").read_text().splitlines()[-1])
    assert rec["event"] == "blocked" and "no stop loss" in rec["reason"]


def test_audit_log_appends_executed_line(proj):
    payload = {"hook_event_name": "PostToolUse", "tool_name": P + "place_market_order",
               "tool_input": market(),
               "tool_response": [{"type": "text", "text": '{"success": true, "positionId": 42}'}]}
    assert run(AUDIT, proj, payload).returncode == 0
    assert run(AUDIT, proj, payload).returncode == 0
    recs = [json.loads(l) for l in (proj / "logs" / "audit.jsonl").read_text().splitlines()]
    assert len(recs) == 2 and recs[0]["event"] == "executed"
    assert recs[0]["result"] == {"success": True, "positionId": 42}
    assert recs[0]["ts"].endswith("+00:00")


def test_audit_log_never_blocks_on_garbage(proj):
    assert run(AUDIT, proj, "garbage").returncode == 0

#!/usr/bin/env python3
"""PreToolUse risk guard for ctrader-ai-desk.

Reads the Claude Code hook JSON on stdin ({"tool_name": ..., "tool_input": {...}, ...}),
checks it against config/risk.json, and:
  exit 0            -> allow
  exit 2 + stderr   -> block; Claude sees the one-line reason

Fail closed: unparseable input, a missing/broken config, or an unexpected error -> block.
Closing / cancelling is always allowed, even when HALT exists.
"""
import json
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

PREFIX = "mcp__ctrader__"
CREATE = {"place_market_order", "place_limit_order", "place_stop_order", "place_stop_limit_order"}
MODIFY = {"amend_order", "amend_position"}
RISK_REDUCING = {"close_position", "close_position_partial", "close_all_positions",
                 "cancel_order", "cancel_all_pending_orders", "stopPlugin"}
FORBIDDEN = {"startPlugin": "cBots trade outside the guard"}


def project_root() -> Path:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    return Path(env) if env else Path(__file__).resolve().parents[2]


class Block(Exception):
    pass


def audit_block(root: Path, tool: str, tool_input, reason: str) -> None:
    """Best-effort: record blocks in logs/audit.jsonl so /review can count them."""
    try:
        logs = root / "logs"
        logs.mkdir(exist_ok=True)
        rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "event": "blocked", "tool": tool, "input": tool_input, "reason": reason}
        with open(logs / "audit.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
    except Exception:
        pass


def num(v, field):
    if isinstance(v, bool):
        raise Block(f"{field} is not a number")
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise Block(f"{field} '{v}' is not a number")
    if not d.is_finite():
        raise Block(f"{field} is not a finite number")
    return d


def fmt(d: Decimal) -> str:
    s = format(d.normalize(), "f")
    return s


def to_lots(cfg, symbol, volume, vtype):
    vt = str(vtype or "").lower()
    if vt == "lots":
        return volume
    if vt == "units":
        spec = cfg["symbols"].get(symbol) if symbol else None
        if not spec:
            raise Block(f"volume in units can't be checked here. Resend with volumeType 'lots'")
        return volume / Decimal(str(spec["lot_size"]))
    raise Block(f"volumeType must be 'lots' or 'units', got '{vtype}'")


def check_create(cfg, name, ti, halted):
    sym = str(ti.get("symbolName") or "").upper()
    side = str(ti.get("side") or "").lower()
    label = f"{sym or '?'} {side or '?'}"
    v = []  # (problem, fix)

    if halted:
        return [(f"trading HALTED, new {label} order refused", "Run /resume to lift the halt")]

    if not sym:
        v.append(("no symbolName", "Add the symbol"))
    elif sym not in cfg["allowed_symbols"]:
        v.append((f"{sym} not on the allowed list", f"Use one of {', '.join(cfg['allowed_symbols'])}"))
    if side not in ("buy", "sell"):
        v.append((f"side must be buy or sell (got '{side}')", "Fix the side"))

    if "volume" not in ti or ti.get("volume") is None:
        v.append((f"no volume on {label}", "Add volume and volumeType 'lots'"))
    else:
        vol = num(ti["volume"], "volume")
        if vol <= 0:
            v.append((f"volume must be positive", "Fix the volume"))
        else:
            lots = to_lots(cfg, sym if sym in cfg["symbols"] else None, vol, ti.get("volumeType"))
            cap = Decimal(str(cfg["max_volume"]))
            if lots > cap:
                v.append((f"{fmt(lots)} lots on {sym} is over the {fmt(cap)} lot cap",
                          f"Cut size to {fmt(cap)} lots or less"))

    sl = ti.get("stopLossPips")
    tp = ti.get("takeProfitPips")
    sl_d = num(sl, "stopLossPips") if sl is not None else None
    tp_d = num(tp, "takeProfitPips") if tp is not None else None
    if cfg.get("require_stop_loss", True) and (sl_d is None or sl_d <= 0):
        v.append((f"no stop loss on {label}", "Add a stop loss"))
    if cfg.get("require_take_profit", True) and (tp_d is None or tp_d <= 0):
        v.append((f"no take profit on {label}", "Add a take profit"))
    v += rr_check(cfg, label, sl_d, tp_d)
    return v


def rr_check(cfg, label, sl_d, tp_d):
    minrr = cfg.get("min_reward_risk")
    if minrr is None or sl_d is None or tp_d is None or sl_d <= 0 or tp_d <= 0:
        return []
    rr = tp_d / sl_d
    minrr = Decimal(str(minrr))
    if rr < minrr:
        return [(f"R:R {rr:.2f} on {label} is under {fmt(minrr)}",
                 f"Widen TP to at least {fmt((sl_d * minrr).quantize(Decimal('0.1')))} pips or tighten SL")]
    return []


def check_amend(cfg, name, ti, halted):
    v = []
    if name == "amend_position":
        ref = f"position #{ti.get('positionId', '?')}"
        if "stopLoss" in ti and ti["stopLoss"] is None and cfg.get("require_stop_loss", True):
            v.append((f"amend removes the stop loss on {ref}", "Keep a stop loss"))
        if "takeProfit" in ti and ti["takeProfit"] is None and cfg.get("require_take_profit", True):
            v.append((f"amend removes the take profit on {ref}", "Keep a take profit"))
        for k in ("stopLoss", "takeProfit"):
            if ti.get(k) is not None and num(ti[k], k) <= 0:
                v.append((f"{k} must be a positive price on {ref}", f"Fix {k}"))
        return v

    # amend_order (pending order; pips)
    ref = f"order #{ti.get('orderId', '?')}"
    if halted and (ti.get("volume") is not None or ti.get("entryPrice") is not None):
        return [(f"trading HALTED, can't change size or entry on {ref}",
                 "Only SL/TP changes or cancels while halted")]
    if "stopLossPips" in ti and ti["stopLossPips"] is None and cfg.get("require_stop_loss", True):
        v.append((f"amend removes the stop loss on {ref}", "Keep a stop loss"))
    if "takeProfitPips" in ti and ti["takeProfitPips"] is None and cfg.get("require_take_profit", True):
        v.append((f"amend removes the take profit on {ref}", "Keep a take profit"))
    sl_d = num(ti["stopLossPips"], "stopLossPips") if ti.get("stopLossPips") is not None else None
    tp_d = num(ti["takeProfitPips"], "takeProfitPips") if ti.get("takeProfitPips") is not None else None
    if sl_d is not None and sl_d <= 0:
        v.append((f"stopLossPips must be positive on {ref}", "Fix the stop loss"))
    if tp_d is not None and tp_d <= 0:
        v.append((f"takeProfitPips must be positive on {ref}", "Fix the take profit"))
    v += rr_check(cfg, ref, sl_d, tp_d)
    if ti.get("volume") is not None:
        vol = num(ti["volume"], "volume")
        lots = to_lots(cfg, None, vol, ti.get("volumeType"))
        cap = Decimal(str(cfg["max_volume"]))
        if vol <= 0:
            v.append(("volume must be positive", "Fix the volume"))
        elif lots > cap:
            v.append((f"{fmt(lots)} lots on {ref} is over the {fmt(cap)} lot cap",
                      f"Cut size to {fmt(cap)} lots or less"))
    return v


def evaluate(raw: str, root: Path):
    """Return (allowed: bool, reason: str, tool: str, tool_input)."""
    try:
        data = json.loads(raw)
    except Exception:
        return False, "hook input is not valid JSON. Order refused (fail closed)", "?", None
    if not isinstance(data, dict) or not isinstance(data.get("tool_name"), str):
        return False, "hook input has no tool_name. Order refused (fail closed)", "?", None
    tool = data["tool_name"]
    ti = data.get("tool_input", {})
    if ti is None:
        ti = {}
    if not isinstance(ti, dict):
        return False, "tool_input is not an object. Order refused (fail closed)", tool, ti

    name = tool[len(PREFIX):] if tool.startswith(PREFIX) else tool
    if name in RISK_REDUCING:
        return True, "", tool, ti
    if name in FORBIDDEN:
        return False, f"{name} is not allowed ({FORBIDDEN[name]}). Trade via the order tools", tool, ti
    if name not in CREATE and name not in MODIFY:
        return True, "", tool, ti  # not a trading tool

    try:
        with open(root / "config" / "risk.json", encoding="utf-8") as f:
            cfg = json.load(f)
        cfg["allowed_symbols"] = [s.upper() for s in cfg["allowed_symbols"]]
        cfg["max_volume"]
        cfg.setdefault("symbols", {})
    except Exception:
        return False, "config/risk.json missing or unreadable. Order refused (fail closed)", tool, ti

    halted = (root / cfg.get("halt_file", "HALT")).exists()
    try:
        v = check_create(cfg, name, ti, halted) if name in CREATE else check_amend(cfg, name, ti, halted)
    except Block as b:
        v = [(str(b), "")]
    if not v:
        return True, "", tool, ti
    if len(v) == 1:
        p, fix = v[0]
        reason = f"{p}. {fix} and retry." if fix else f"{p}."
    else:
        reason = "; ".join(p for p, _ in v) + ". Fix these and retry."
    return False, reason, tool, ti


def main():
    root = project_root()
    try:
        # utf-8-sig: Windows PowerShell 5.1 prefixes piped stdin with a UTF-8 BOM
        raw = sys.stdin.buffer.read().decode("utf-8-sig", errors="strict")
        ok, reason, tool, ti = evaluate(raw, root)
    except Exception as e:  # anything unexpected -> fail closed
        ok, reason, tool, ti = False, f"guard error ({type(e).__name__}). Order refused (fail closed)", "?", None
    if ok:
        sys.exit(0)
    msg = f"RISK GUARD BLOCKED: {reason}"
    audit_block(root, tool, ti, msg)
    print(msg, file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()

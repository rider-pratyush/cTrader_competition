#!/usr/bin/env python3
"""PreToolUse risk guard for ctrader-ai-desk.

Reads the Claude Code hook JSON on stdin ({"tool_name": ..., "tool_input": {...}}), checks it against
config/risk.json and:
  exit 0            -> allow
  exit 2 + stderr   -> block; Claude sees the one-line reason

Tools are recognised by their SUFFIX, so the guard works under any MCP server name
(mcp__ctrader__place_market_order, mcp__ctrader-demo__place_market_order, ...).

New orders:  allowed symbol, per-symbol lot cap, SL + TP required, SL <= max_sl_pips, R:R >= min,
             risk in EUR <= max_risk_eur (priced live, read-only).
             Account: max_open_positions (positions + pending orders) and max_total_risk_eur.
Amends:      checked against the REAL position/order (read-only lookup): no removing SL/TP, no moving
             the SL further from entry, no symbol/side/foreign fields, and lot cap / max_sl_pips / R:R /
             max_risk_eur / max_total_risk_eur re-checked. An entry move on a pending order assumes the worse
             of "SL/TP keep their prices" and "SL/TP keep their pips". Pure SL tightening is always allowed.
Other tools: every cTrader tool reaches this hook; only the reviewed ones (REVIEWED_SAFE) pass. Unknown
             tools are refused (fail closed).
HALT file:   no new orders, no size/entry changes to pending orders. Closing/cancelling always allowed.
Fail closed: bad input, missing config, lookup failure, unknown order tool, or any error -> block.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ctrader_lookup import LookupFailed, Market  # noqa: E402

CREATE = {"place_market_order", "place_limit_order", "place_stop_order", "place_stop_limit_order"}
MODIFY = {"amend_order", "amend_position"}
RISK_REDUCING = {"close_position", "close_position_partial", "close_all_positions",
                 "cancel_order", "cancel_all_pending_orders", "stopPlugin"}
FORBIDDEN = {"startPlugin": "cBots trade outside the guard"}
ORDERISH = re.compile(r"^(place_\w*order|amend_\w*)$")  # unknown tools of this shape -> fail closed
# Fields each amend tool may carry. Anything else (symbolName, side, volume on a position...) is refused:
# an amend can never change what is traded or in which direction.
AMEND_FIELDS = {
    "amend_order": {"orderId", "entryPrice", "volume", "volumeType", "stopLossPips", "takeProfitPips", "expiration"},
    "amend_position": {"positionId", "stopLoss", "takeProfit"},
}
# cTrader MCP tools reviewed in docs/ctrader-tools.md that can't open or increase exposure.
# Every other tool that reaches this hook (a new or renamed server tool) is refused: fail closed.
REVIEWED_SAFE = {
    # read-only
    "get_accounts_list", "get_balance", "get_account_statistics", "get_positions", "get_pending_orders",
    "get_order_history", "get_deals", "get_spot_prices", "get_symbol_details", "get_symbol_sessions",
    "get_symbols", "get_trendbars", "calculate_margin", "get_news", "get_server_time", "get_price_alerts",
    "get_watchlists", "listAvailableIndicators", "listChartIndicators", "getIndicatorValues", "list_charts",
    "get_active_chart", "get_chart_objects", "get_chart_viewport", "list_chart_templates", "list_workspaces",
    "get_current_app", "get_layout_mode", "get_asp_tab", "get_trade_watch_tab", "get_market_watch_panel",
    "listPlugins",
    # chart / UI / watchlists / alerts (no order path)
    "open_chart", "close_chart", "focus_chart", "change_chart_symbol", "change_chart_timeframe", "zoom_chart",
    "scroll_chart", "addChartIndicator", "removeChartIndicator", "update_indicator_parameters",
    "add_chart_object", "update_chart_object", "delete_chart_object", "clear_chart_objects",
    "apply_chart_template", "save_chart_template", "delete_chart_template", "load_workspace", "save_workspace",
    "delete_workspace", "set_layout_mode", "set_asp_tab", "set_trade_watch_tab", "set_market_watch_panel",
    "switch_app", "show_notification", "create_watchlist", "add_symbol_to_watchlist",
    "remove_symbol_from_watchlist", "rename_watchlist", "delete_watchlist", "create_price_alert",
    "delete_price_alert",
}
EPS = Decimal("0.05")  # pips of tolerance when comparing SL distances (float noise from prices)


class Block(Exception):
    pass


def project_root() -> Path:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    return Path(env) if env else Path(__file__).resolve().parents[2]


def suffix(tool: str) -> str:
    return tool.rsplit("__", 1)[-1] if tool.startswith("mcp__") and tool.count("__") >= 2 else tool


def audit_block(root: Path, tool: str, tool_input, reason: str) -> None:
    try:
        logs = root / "logs"
        logs.mkdir(exist_ok=True)
        rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "event": "blocked", "tool": tool, "input": tool_input, "reason": reason}
        with open(logs / "audit.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
    except Exception:
        pass


def D(v, field):
    if isinstance(v, bool) or v is None:
        raise Block(f"{field} is not a number")
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise Block(f"{field} '{v}' is not a number")
    if not d.is_finite():
        raise Block(f"{field} is not a finite number")
    return d


def f(d, q="0.1"):
    return format(Decimal(d).quantize(Decimal(q)).normalize(), "f")


def load_cfg(root: Path):
    with open(root / "config" / "risk.json", encoding="utf-8") as fh:
        cfg = json.load(fh)
    cfg["allowed_symbols"] = [s.upper() for s in cfg["allowed_symbols"]]
    for s in cfg["allowed_symbols"]:
        spec = cfg["symbols"][s]
        for k in ("lot_size", "pip_size", "quote_ccy", "max_volume_lots", "max_sl_pips"):
            spec[k]  # KeyError -> fail closed
    D(cfg["max_risk_eur"], "max_risk_eur")
    return cfg


def to_lots(spec, volume, vtype):
    vt = str(vtype or "").lower()
    if vt == "lots":
        return volume
    if vt == "units":
        return volume / Decimal(str(spec["lot_size"]))
    raise Block(f"volumeType must be 'lots' or 'units', got '{vtype}'")


class Ctx:
    def __init__(self, root, cfg, halted):
        self.root, self.cfg, self.halted = root, cfg, halted
        self.market = Market(root)

    def spec(self, sym):
        s = self.cfg["symbols"].get(sym)
        if not s:
            raise Block(f"no risk spec for {sym}")
        return s

    def risk_eur(self, sym, sl_pips, lots):
        spec = self.spec(sym)
        try:
            eur = Decimal(str(self.market.eur_per_quote(spec["quote_ccy"])))
        except LookupFailed as e:
            raise Block(f"can't price risk on {sym} ({e}). Order refused (fail closed)")
        return sl_pips * Decimal(str(spec["pip_size"])) * Decimal(str(spec["lot_size"])) * lots * eur


# ---------------------------------------------------------------- shared limit checks

def limit_checks(ctx, sym, label, lots, sl, tp):
    """sl/tp are pip distances (Decimal) or None. Returns list of (problem, fix)."""
    cfg, spec, v = ctx.cfg, ctx.spec(sym), []
    cap = Decimal(str(spec["max_volume_lots"]))
    if lots is not None and lots > cap:
        v.append((f"{f(lots, '0.001')} lots on {sym} is over the {f(cap, '0.001')} lot cap",
                  f"Cut size to {f(cap, '0.001')} lots or less"))
    if cfg.get("require_stop_loss", True) and (sl is None or sl <= 0):
        v.append((f"no stop loss on {label}", "Add a stop loss"))
    if cfg.get("require_take_profit", True) and (tp is None or tp <= 0):
        v.append((f"no take profit on {label}", "Add a take profit"))
    maxsl = Decimal(str(spec["max_sl_pips"]))
    if sl is not None and sl > maxsl:
        v.append((f"{f(sl)}p stop on {sym} is over the {f(maxsl)}p max", f"Use a stop of {f(maxsl)}p or less"))
    minrr = cfg.get("min_reward_risk")
    if minrr is not None and sl and tp and sl > 0 and tp > 0:
        rr, minrr = tp / sl, Decimal(str(minrr))
        if rr < minrr:
            v.append((f"R:R {rr:.2f} on {label} is under {f(minrr)}",
                      f"Widen TP to at least {f(sl * minrr)} pips or tighten SL"))
    return v


def risk_check(ctx, sym, label, lots, sl):
    if lots is None or sl is None or sl <= 0:
        return []
    risk, cap = ctx.risk_eur(sym, sl, lots), D(ctx.cfg["max_risk_eur"], "max_risk_eur")
    if risk > cap:
        return [(f"risk €{f(risk, '0.01')} on {label} is over the €{f(cap, '0.01')} limit",
                 "Cut size or tighten the stop")]
    return []


# ---------------------------------------------------------------- new orders

def check_create(ctx, ti):
    cfg = ctx.cfg
    sym = str(ti.get("symbolName") or "").upper()
    side = str(ti.get("side") or "").lower()
    label = f"{sym or '?'} {side or '?'}"
    if ctx.halted:
        return [(f"trading HALTED, new {label} order refused", "Run /resume to lift the halt")]
    if not sym:
        return [("no symbolName", "Add the symbol")]
    if sym not in cfg["allowed_symbols"]:
        return [(f"{sym} not on the allowed list", f"Use one of {', '.join(cfg['allowed_symbols'])}")]
    v = []
    if side not in ("buy", "sell"):
        v.append((f"side must be buy or sell (got '{side}')", "Fix the side"))
    spec, lots = ctx.spec(sym), None
    if ti.get("volume") is None:
        v.append((f"no volume on {label}", "Add volume and volumeType 'lots'"))
    else:
        vol = D(ti["volume"], "volume")
        if vol <= 0:
            v.append(("volume must be positive", "Fix the volume"))
        else:
            lots = to_lots(spec, vol, ti.get("volumeType"))
    sl = D(ti["stopLossPips"], "stopLossPips") if ti.get("stopLossPips") is not None else None
    tp = D(ti["takeProfitPips"], "takeProfitPips") if ti.get("takeProfitPips") is not None else None
    v += limit_checks(ctx, sym, label, lots, sl, tp)
    if not v:  # only price risk for an otherwise-valid order
        v += risk_check(ctx, sym, label, lots, sl)
    if not v:
        v += exposure_check(ctx, sym, lots, sl)
    return v


# ---------------------------------------------------------------- account-level exposure (new orders)

def open_risk_eur(ctx, item, kind):
    """EUR at risk if this open position / pending order hits its SL. Blocks if it can't be computed."""
    ident = first(item, "id", "positionId", "orderId")
    sym = str(first(item, "symbolName", "symbol") or "").upper()
    if sym not in ctx.cfg["symbols"]:
        raise Block(f"can't price open {kind} #{ident} on {sym or '?'}. New orders refused (fail closed)")
    spec = ctx.spec(sym)
    lots = D(first(item, "volumeInUnits"), "volumeInUnits") / Decimal(str(spec["lot_size"]))
    if kind == "order":
        sl = first(item, "stopLossPips")
        if sl is None:
            raise Block(f"open order #{ident} has no stop loss, so total risk is unknown. Add one or cancel it")
        sl_pips = D(sl, "stopLossPips")
    else:
        sl = first(item, "stopLossPrice", "stopLoss")
        if sl is None:
            raise Block(f"open position #{ident} has no stop loss, so total risk is unknown. Add one or close it")
        side = str(first(item, "tradeSide", "side") or "").lower()
        if side not in ("buy", "sell"):
            raise Block(f"open position #{ident} has unknown side. New orders refused (fail closed)")
        entry = D(first(item, "entryPrice"), "entryPrice")
        sgn = 1 if side == "buy" else -1
        sl_pips = (entry - D(sl, "stopLoss")) * sgn / Decimal(str(spec["pip_size"]))
    return ctx.risk_eur(sym, sl_pips, lots) if sl_pips > 0 else Decimal(0)  # SL at/through entry = no risk


def read_book(ctx, what="New orders"):
    try:
        return ctx.market.positions(), ctx.market.orders()
    except LookupFailed as e:
        raise Block(f"can't read open exposure ({e}). {what} refused (fail closed)")


def total_risk_check(ctx, pos, ords, new_risk, skip_order=None, what="new"):
    max_total = ctx.cfg.get("max_total_risk_eur")
    if max_total is None:
        return []
    ords = [o for o in ords if skip_order is None or str(first(o, "id", "orderId")) != str(skip_order)]
    open_risk = sum((open_risk_eur(ctx, p, "position") for p in pos), Decimal(0)) + \
                sum((open_risk_eur(ctx, o, "order") for o in ords), Decimal(0))
    cap = D(max_total, "max_total_risk_eur")
    if open_risk + new_risk > cap:
        return [(f"total risk €{f(open_risk + new_risk, '0.01')} would exceed the €{f(cap, '0.01')} limit "
                 f"(open €{f(open_risk, '0.01')} + {what} €{f(new_risk, '0.01')})",
                 "Cut size or close a trade")]
    return []


def exposure_check(ctx, sym, lots, sl):
    cfg = ctx.cfg
    max_open = cfg.get("max_open_positions")
    if max_open is None and cfg.get("max_total_risk_eur") is None:
        return []
    pos, ords = read_book(ctx)
    n = len(pos) + len(ords)
    if max_open is not None and n >= int(max_open):
        return [(f"{n} positions/orders already open (max {int(max_open)})", "Close or cancel one first")]
    return total_risk_check(ctx, pos, ords, ctx.risk_eur(sym, sl, lots))


# ---------------------------------------------------------------- amends

def lookup(ctx, kind, ident):
    try:
        obj = ctx.market.position(ident) if kind == "position" else ctx.market.order(ident)
    except LookupFailed as e:
        raise Block(f"can't look up {kind} #{ident} ({e}). Amend refused (fail closed)")
    if obj is None:
        raise Block(f"{kind} #{ident} not found. Amend refused")
    return obj


def first(o, *keys):
    for k in keys:
        if o.get(k) is not None:
            return o[k]
    return None


def foreign_fields(tool, ti, ref, fix):
    extra = sorted(set(ti) - AMEND_FIELDS[tool])
    if extra:
        return [(f"an amend can't change {', '.join(extra)} on {ref}", fix)]
    return []


def check_amend_position(ctx, ti):
    pid = ti.get("positionId")
    ref = f"position #{pid}"
    bad = foreign_fields("amend_position", ti, ref, "Close it and open a new trade instead")
    if bad:
        return bad
    if "stopLoss" in ti and ti["stopLoss"] is None and ctx.cfg.get("require_stop_loss", True):
        return [(f"amend removes the stop loss on {ref}", "Keep a stop loss")]
    if "takeProfit" in ti and ti["takeProfit"] is None and ctx.cfg.get("require_take_profit", True):
        return [(f"amend removes the take profit on {ref}", "Keep a take profit")]
    if pid is None:
        return [("no positionId", "Add the position id")]

    p = lookup(ctx, "position", pid)
    sym = str(first(p, "symbolName", "symbol") or "").upper()
    spec = ctx.spec(sym)
    pip = Decimal(str(spec["pip_size"]))
    side = str(first(p, "tradeSide", "side") or "").lower()
    if side not in ("buy", "sell"):
        raise Block(f"{ref} has unknown side. Amend refused")
    entry = D(first(p, "entryPrice"), "entryPrice")
    units = D(first(p, "volumeInUnits"), "volumeInUnits")
    lots = units / Decimal(str(spec["lot_size"]))
    sgn = 1 if side == "buy" else -1
    sl_dist = lambda px: (entry - px) * sgn / pip  # pips at risk if hit (<= 0 = locked-in)
    tp_dist = lambda px: (px - entry) * sgn / pip

    cur_sl = first(p, "stopLossPrice", "stopLoss")
    cur_tp = first(p, "takeProfitPrice", "takeProfit")
    cur_sl_d = sl_dist(D(cur_sl, "stopLoss")) if cur_sl is not None else None
    new_sl = D(ti["stopLoss"], "stopLoss") if ti.get("stopLoss") is not None else None
    new_tp = D(ti["takeProfit"], "takeProfit") if ti.get("takeProfit") is not None else None
    for k, val in (("stopLoss", new_sl), ("takeProfit", new_tp)):
        if val is not None and val <= 0:
            return [(f"{k} must be a positive price on {ref}", f"Fix {k}")]

    label = f"{sym} {side} {ref}"
    if new_sl is not None and cur_sl_d is not None and sl_dist(new_sl) > cur_sl_d + EPS:
        return [(f"amend moves the SL further from entry on {ref} ({f(cur_sl_d)}p → {f(sl_dist(new_sl))}p)",
                 "Keep it or tighten it")]

    eff_sl_d = sl_dist(new_sl) if new_sl is not None else cur_sl_d
    eff_tp = new_tp if new_tp is not None else (D(cur_tp, "takeProfit") if cur_tp is not None else None)
    eff_tp_d = tp_dist(eff_tp) if eff_tp is not None else None

    # Pure SL tightening (TP untouched) only reduces risk: always allowed.
    if new_sl is not None and new_tp is None and cur_sl_d is not None and sl_dist(new_sl) < cur_sl_d:
        return []

    v = limit_checks(ctx, sym, label, None,
                     eff_sl_d if (eff_sl_d is None or eff_sl_d > 0) else Decimal("0.0001"),
                     eff_tp_d)
    # SL at/through entry (break-even or better): no risk and no meaningful R:R
    if eff_sl_d is not None and eff_sl_d <= 0:
        v = [x for x in v if not x[0].startswith("R:R")]
    if not v and eff_sl_d is not None and eff_sl_d > 0:
        v += risk_check(ctx, sym, label, lots, eff_sl_d)
    return v


def check_amend_order(ctx, ti):
    oid = ti.get("orderId")
    ref = f"order #{oid}"
    bad = foreign_fields("amend_order", ti, ref, "Cancel it and place a new order instead")
    if bad:
        return bad
    if ctx.halted and (ti.get("volume") is not None or ti.get("entryPrice") is not None):
        return [(f"trading HALTED, can't change size or entry on {ref}",
                 "Only SL/TP changes or cancels while halted")]
    if "stopLossPips" in ti and ti["stopLossPips"] is None and ctx.cfg.get("require_stop_loss", True):
        return [(f"amend removes the stop loss on {ref}", "Keep a stop loss")]
    if "takeProfitPips" in ti and ti["takeProfitPips"] is None and ctx.cfg.get("require_take_profit", True):
        return [(f"amend removes the take profit on {ref}", "Keep a take profit")]
    if oid is None:
        return [("no orderId", "Add the order id")]

    o = lookup(ctx, "order", oid)
    sym = str(first(o, "symbolName", "symbol") or "").upper()
    if sym not in ctx.cfg["allowed_symbols"]:
        return [(f"{sym or '?'} not on the allowed list", "Cancel this order instead")]
    spec = ctx.spec(sym)
    side = str(first(o, "tradeSide", "side") or "?").lower()
    label = f"{sym} {side} {ref}"

    cur_sl = first(o, "stopLossPips")
    cur_tp = first(o, "takeProfitPips")
    cur_sl = D(cur_sl, "stopLossPips") if cur_sl is not None else None
    new_sl = D(ti["stopLossPips"], "stopLossPips") if ti.get("stopLossPips") is not None else None
    new_tp = D(ti["takeProfitPips"], "takeProfitPips") if ti.get("takeProfitPips") is not None else None
    if new_sl is not None and new_sl <= 0:
        return [(f"stopLossPips must be positive on {ref}", "Fix the stop loss")]
    if new_tp is not None and new_tp <= 0:
        return [(f"takeProfitPips must be positive on {ref}", "Fix the take profit")]
    if new_sl is not None and cur_sl is not None and new_sl > cur_sl + EPS:
        return [(f"amend moves the SL further from entry on {ref} ({f(cur_sl)}p → {f(new_sl)}p)",
                 "Keep it or tighten it")]

    cur_lots = D(first(o, "volumeInUnits"), "volumeInUnits") / Decimal(str(spec["lot_size"]))
    if ti.get("volume") is not None:
        vol = D(ti["volume"], "volume")
        if vol <= 0:
            return [("volume must be positive", "Fix the volume")]
        lots = to_lots(spec, vol, ti.get("volumeType"))
    else:
        lots = cur_lots

    cur_tp = D(cur_tp, "takeProfitPips") if cur_tp is not None else None
    eff_sl = new_sl if new_sl is not None else cur_sl
    eff_tp = new_tp if new_tp is not None else cur_tp

    only_tighten = (new_sl is not None and cur_sl is not None and new_sl < cur_sl
                    and all(ti.get(k) is None for k in ("takeProfitPips", "volume", "entryPrice")))
    if only_tighten:
        return []

    # Entry move: the broker may keep the SL/TP at their PRICES (distance changes) or at their PIPS.
    # Assume the worse of the two for each: the larger stop distance and the smaller target distance.
    if ti.get("entryPrice") is not None:
        new_entry = D(ti["entryPrice"], "entryPrice")
        if new_entry <= 0:
            return [(f"entryPrice must be a positive price on {ref}", "Fix the entry")]
        if side not in ("buy", "sell"):
            raise Block(f"{ref} has unknown side. Amend refused (fail closed)")
        sgn, pip = (1 if side == "buy" else -1), Decimal(str(spec["pip_size"]))
        cur_entry = D(first(o, "targetPrice", "limitPrice", "stopPrice", "entryPrice"), "order entry price")
        if new_sl is None and cur_sl is not None:
            px = first(o, "stopLossPrice")
            px = D(px, "stopLossPrice") if px is not None else cur_entry - sgn * cur_sl * pip
            dist = (new_entry - px) * sgn / pip
            if dist <= 0:
                return [(f"moving entry to {new_entry} puts the entry past the stop loss on {ref}",
                         "Cancel it and place a new order")]
            eff_sl = max(cur_sl, dist)
        if new_tp is None and cur_tp is not None:
            px = first(o, "takeProfitPrice")
            px = D(px, "takeProfitPrice") if px is not None else cur_entry + sgn * cur_tp * pip
            dist = (px - new_entry) * sgn / pip
            if dist <= 0:
                return [(f"moving entry to {new_entry} puts the entry past the take profit on {ref}",
                         "Cancel it and place a new order")]
            eff_tp = min(cur_tp, dist)

    v = limit_checks(ctx, sym, label, lots, eff_sl, eff_tp)
    if not v:
        v += risk_check(ctx, sym, label, lots, eff_sl)
    if not v and eff_sl:
        new_risk = ctx.risk_eur(sym, eff_sl, lots)
        old_risk = ctx.risk_eur(sym, cur_sl, cur_lots) if cur_sl else None
        if old_risk is None or new_risk > old_risk:  # amend adds risk: re-check the account total
            pos, ords = read_book(ctx, "Amend")
            v += total_risk_check(ctx, pos, ords, new_risk, skip_order=oid, what=f"#{oid}")
    return v


# ---------------------------------------------------------------- entry point

def evaluate(raw: str, root: Path):
    """Return (allowed, reason, tool, tool_input)."""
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

    name = suffix(tool)
    if name in RISK_REDUCING:
        return True, "", tool, ti
    if name in FORBIDDEN:
        return False, f"{name} is not allowed ({FORBIDDEN[name]})", tool, ti
    if name in REVIEWED_SAFE:
        return True, "", tool, ti
    if name not in CREATE and name not in MODIFY:
        if ORDERISH.match(name):
            return False, f"unknown order tool {name}. Refused (fail closed)", tool, ti
        return False, f"{name} is not on the reviewed tool list. Refused (fail closed)", tool, ti

    try:
        cfg = load_cfg(root)
    except Exception:
        return False, "config/risk.json missing or invalid. Order refused (fail closed)", tool, ti

    ctx = Ctx(root, cfg, (root / cfg.get("halt_file", "HALT")).exists())
    try:
        if name in CREATE:
            v = check_create(ctx, ti)
        elif name == "amend_position":
            v = check_amend_position(ctx, ti)
        else:
            v = check_amend_order(ctx, ti)
    except Block as b:
        v = [(str(b), "")]
    finally:
        ctx.market.close()  # end the read-only MCP session; never affects the decision
    if not v:
        return True, "", tool, ti
    if len(v) == 1:
        p, fix = v[0]
        reason = f"{p}. {fix} and retry." if fix else (p if p.endswith(")") or p.endswith(".") else p + ".")
    else:
        reason = "; ".join(p for p, _ in v) + ". Fix these and retry."
    return False, reason, tool, ti


def main():
    root = project_root()
    try:
        raw = sys.stdin.buffer.read().decode("utf-8-sig", errors="strict")
        ok, reason, tool, ti = evaluate(raw, root)
    except Exception as e:
        ok, reason, tool, ti = False, f"guard error ({type(e).__name__}). Order refused (fail closed)", "?", None
    if ok:
        sys.exit(0)
    msg = f"RISK GUARD BLOCKED: {reason}"
    audit_block(root, tool, ti, msg)
    deny(msg)


def deny(msg: str):
    """Block the tool call and never fail open.

    Preferred: JSON permissionDecision "deny" on stdout + exit 0. Claude Code shows just the reason
    (no command-path prefix). "decision": "block" is included for older Claude Code versions.
    ensure_ascii keeps € / → safe on any console encoding.
    Fallback: if stdout can't be written, reason on stderr + exit 2 (the classic blocking exit code).
    """
    try:
        sys.stdout.write(json.dumps({
            "decision": "block", "reason": msg,
            "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": msg},
        }, ensure_ascii=True))
        sys.stdout.flush()
    except Exception:
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
            print(msg, file=sys.stderr)
        finally:
            os._exit(2)
    os._exit(0)


if __name__ == "__main__":
    main()

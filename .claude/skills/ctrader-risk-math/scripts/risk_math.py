#!/usr/bin/env python3
"""Pip math and position sizing for the ctrader-ai-desk.

Reads symbol specs and caps from config/risk.json. Pure arithmetic: no network, no orders.

Usage (PowerShell or bash, from the project root):
  python .claude/skills/ctrader-risk-math/scripts/risk_math.py pips   EURUSD 1.08290 1.08040
  python .claude/skills/ctrader-risk-math/scripts/risk_math.py rr     EURUSD buy 1.08290 1.08040 1.08690
  python .claude/skills/ctrader-risk-math/scripts/risk_math.py size   EURUSD 25 --balance 1000 --risk-pct 1 [--quote-to-account 0.92]
  python .claude/skills/ctrader-risk-math/scripts/risk_math.py pipvalue EURUSD 0.1 [--quote-to-account 0.92]

--quote-to-account: price of 1 unit of the symbol's QUOTE currency in the ACCOUNT currency
(e.g. account EUR, EURUSD quote=USD -> 1/EURUSD bid ~0.923). Default 1.0 (shows quote-currency values).
"""
import argparse
import json
import sys
from decimal import Decimal, ROUND_DOWN
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
CONFIG = ROOT / "config" / "risk.json"


def load_cfg():
    with open(CONFIG, encoding="utf-8") as f:
        return json.load(f)


def spec(cfg, symbol):
    s = cfg["symbols"].get(symbol.upper())
    if not s:
        sys.exit(f"Unknown symbol {symbol}. Known: {', '.join(cfg['symbols'])}")
    return {k: (v if isinstance(v, str) else Decimal(str(v))) for k, v in s.items()}


def d(x):
    return Decimal(str(x))


def cmd_pips(cfg, a):
    s = spec(cfg, a.symbol)
    pips = abs(d(a.price1) - d(a.price2)) / s["pip_size"]
    print(json.dumps({"symbol": a.symbol.upper(), "pips": float(pips.quantize(Decimal("0.1")))}))


def cmd_rr(cfg, a):
    s = spec(cfg, a.symbol)
    entry, sl, tp = d(a.entry), d(a.sl), d(a.tp)
    side = a.side.lower()
    if side == "buy" and not (sl < entry < tp):
        sys.exit("For a buy: SL < entry < TP")
    if side == "sell" and not (tp < entry < sl):
        sys.exit("For a sell: TP < entry < SL")
    sl_pips = abs(entry - sl) / s["pip_size"]
    tp_pips = abs(tp - entry) / s["pip_size"]
    rr = tp_pips / sl_pips
    minrr = d(cfg.get("min_reward_risk", 0))
    print(json.dumps({
        "symbol": a.symbol.upper(), "side": side,
        "stopLossPips": float(sl_pips.quantize(Decimal("0.1"))),
        "takeProfitPips": float(tp_pips.quantize(Decimal("0.1"))),
        "reward_risk": float(rr.quantize(Decimal("0.01"))),
        "meets_min_rr": rr >= minrr, "min_reward_risk": float(minrr),
    }))


def pip_value_quote(s, lots):
    """Value of 1 pip in the symbol's quote currency for the given lots."""
    return s["pip_size"] * s["lot_size"] * lots


def cmd_pipvalue(cfg, a):
    s = spec(cfg, a.symbol)
    lots = d(a.lots)
    pv = pip_value_quote(s, lots) * d(a.quote_to_account)
    print(json.dumps({"symbol": a.symbol.upper(), "lots": float(lots),
                      "units": float(lots * s["lot_size"]),
                      "pip_value_account_ccy": float(pv.quantize(Decimal("0.0001")))}))


def cmd_size(cfg, a):
    s = spec(cfg, a.symbol)
    risk_amt = d(a.balance) * d(a.risk_pct) / 100
    pv_per_lot = pip_value_quote(s, Decimal(1)) * d(a.quote_to_account)
    raw_lots = risk_amt / (d(a.sl_pips) * pv_per_lot)
    # also never exceed the guard's max_risk_eur (only meaningful when quote_to_account is a real EUR rate)
    max_risk = d(cfg.get("max_risk_eur", risk_amt))
    raw_lots = min(raw_lots, max_risk / (d(a.sl_pips) * pv_per_lot))
    # snap DOWN to the volume step (1000 units FX, 1 unit XAU) -> in lots
    step_lots = (Decimal(1000) if s["lot_size"] == 100000 else Decimal(1)) / s["lot_size"]
    lots = (raw_lots / step_lots).to_integral_value(rounding=ROUND_DOWN) * step_lots
    cap = s["max_volume_lots"]
    capped = lots > cap
    lots = min(lots, cap)
    sl_ok = d(a.sl_pips) <= s["max_sl_pips"]
    print(json.dumps({
        "symbol": a.symbol.upper(), "risk_amount": float(risk_amt),
        "stopLossPips": float(d(a.sl_pips)),
        "lots": float(lots), "units": float(lots * s["lot_size"]),
        "capped_by_max_volume": capped, "max_volume_lots": float(cap),
        "actual_risk": float((lots * d(a.sl_pips) * pv_per_lot).quantize(Decimal("0.01"))),
        "max_risk_eur": float(max_risk),
        "sl_within_max": sl_ok, "max_sl_pips": float(s["max_sl_pips"]),
    }))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    x = sub.add_parser("pips"); x.add_argument("symbol"); x.add_argument("price1"); x.add_argument("price2")
    x = sub.add_parser("rr"); x.add_argument("symbol"); x.add_argument("side")
    x.add_argument("entry"); x.add_argument("sl"); x.add_argument("tp")
    x = sub.add_parser("pipvalue"); x.add_argument("symbol"); x.add_argument("lots")
    x.add_argument("--quote-to-account", default="1")
    x = sub.add_parser("size"); x.add_argument("symbol"); x.add_argument("sl_pips")
    x.add_argument("--balance", required=True); x.add_argument("--risk-pct", default="1")
    x.add_argument("--quote-to-account", default="1")

    a = p.parse_args()
    cfg = load_cfg()
    {"pips": cmd_pips, "rr": cmd_rr, "pipvalue": cmd_pipvalue, "size": cmd_size}[a.cmd](cfg, a)


if __name__ == "__main__":
    main()

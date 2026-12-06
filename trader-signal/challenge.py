#!/usr/bin/env python3
"""Prop-firm challenge simulation log (phase 1 / phase 2 / funded), standard library only.

State: trader/state/challenge.json. Every trade Mouad executes from a card is logged here with its R
and dollar result at the challenge's risk per trade, and `status` says where the account stands
against the rules (profit target, daily loss, max loss, minimum trading days).

    python3 trader-signal/challenge.py start --account 10000 --risk-pct 0.5
    python3 trader-signal/challenge.py log --pair EURUSD --strategy "NY-open ORB" --side sell \
        --entry 1.08540 --sl 1.08600 --tp 1.08410 --result win            # or --result loss, or --result flat --exit P
    python3 trader-signal/challenge.py log ... --date 2026-12-08 --note "placed late"
    python3 trader-signal/challenge.py status [--email-json out.json]
"""
import argparse
import datetime as dt
import json
import os
import sys

STATE = "trader/state/challenge.json"
RULES = {"phase1_target": 0.10, "phase2_target": 0.05, "daily_loss": 0.05, "max_loss": 0.10, "min_days": 4,
         "max_trades_day": 3, "stop_day_after_r": -2.0}


def load():
    if not os.path.exists(STATE):
        raise SystemExit("no challenge started: challenge.py start --account 10000 --risk-pct 0.5")
    return json.load(open(STATE, encoding="utf-8"))


def save(s):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(s, open(STATE, "w", encoding="utf-8"), indent=1)


def cmd_start(a):
    s = {"started": dt.date.today().isoformat(), "account": a.account, "risk_pct": a.risk_pct,
         "phase": 1, "rules": RULES, "trades": [], "phases": []}
    save(s)
    print("challenge started: $%.0f, %.2f %% a trade = $%.2f risk" % (a.account, a.risk_pct, a.account * a.risk_pct / 100))
    return 0


def phase_start_equity(s):
    return s["phases"][-1]["end_equity"] if s["phases"] else s["account"]


def equity(s):
    return s["account"] + sum(t["pnl"] for t in s["trades"])


def cmd_log(a):
    s = load()
    risk_usd = s["account"] * s["risk_pct"] / 100.0
    rpu = abs(a.entry - a.sl)
    if rpu <= 0:
        raise SystemExit("SL on the entry")
    sign = 1 if a.side == "buy" else -1
    if a.result == "win":
        r = abs(a.tp - a.entry) / rpu
    elif a.result == "loss":
        r = -1.0
    else:
        if a.exit is None:
            raise SystemExit("--result flat needs --exit PRICE")
        r = sign * (a.exit - a.entry) / rpu
    r = round(r, 2)
    pnl = round(r * risk_usd, 2)
    date = a.date or dt.date.today().isoformat()
    today = [t for t in s["trades"] if t["date"] == date]
    warn = []
    if len(today) >= RULES["max_trades_day"]:
        warn.append("RULE: already %d trades today (max %d)" % (len(today), RULES["max_trades_day"]))
    if sum(t["r"] for t in today) <= RULES["stop_day_after_r"]:
        warn.append("RULE: the day was already at %.1fR, trading should have stopped" % sum(t["r"] for t in today))
    s["trades"].append({"date": date, "pair": a.pair, "strategy": a.strategy or "", "side": a.side, "entry": a.entry,
                        "sl": a.sl, "tp": a.tp, "exit": a.exit, "result": a.result, "r": r, "pnl": pnl,
                        "phase": s["phase"], "note": a.note or "", "warnings": warn})
    save(s)
    print("logged %s %s %s: %+.2fR = %+.2f $ (phase %d). %s" % (date, a.pair, a.result, r, pnl, s["phase"], "; ".join(warn)))
    return cmd_status(a)


def cmd_status(a):
    s = load()
    acct = s["account"]
    eq = equity(s)
    ph = s["phase"]
    start_eq = phase_start_equity(s)
    ph_trades = [t for t in s["trades"] if t["phase"] == ph]
    target = RULES["phase1_target"] if ph == 1 else RULES["phase2_target"] if ph == 2 else None
    days = sorted({t["date"] for t in ph_trades})
    # daily and max loss (from the phase start equity, like most firms)
    by_day = {}
    for t in ph_trades:
        by_day[t["date"]] = by_day.get(t["date"], 0.0) + t["pnl"]
    worst_day = min(by_day.values()) if by_day else 0.0
    run = start_eq
    peak = start_eq
    mdd = 0.0
    for t in ph_trades:
        run += t["pnl"]
        mdd = min(mdd, run - start_eq)
    gain = eq - start_eq
    lines = ["CHALLENGE %s, phase %s, risk %.2f %% ($%.0f a trade)" % (
        "$%.0f" % acct, ph if ph < 3 else "funded", s["risk_pct"], acct * s["risk_pct"] / 100)]
    lines.append("Equity $%.2f (%+.2f %% this phase), %d trades, %d trading days, net %+.1fR" % (
        eq, 100 * gain / start_eq, len(ph_trades), len(days), sum(t["r"] for t in ph_trades)))
    if target:
        lines.append("Target %+.0f %%: %.1f %% done, %.2f $ to go" % (100 * target, 100 * gain / (target * start_eq),
                                                                      max(0.0, target * start_eq - gain)))
    lines.append("Worst day %+.2f $ (limit -%.0f $), drawdown %+.2f $ (limit -%.0f $), min days %d/%d" % (
        worst_day, RULES["daily_loss"] * start_eq, mdd, RULES["max_loss"] * start_eq, len(days), RULES["min_days"]))
    status = "running"
    if worst_day <= -RULES["daily_loss"] * start_eq or mdd <= -RULES["max_loss"] * start_eq:
        status = "FAILED (loss limit hit)"
    elif target and gain >= target * start_eq and len(days) >= RULES["min_days"]:
        status = "PASSED phase %d" % ph
        if a and getattr(a, "advance", False):
            s["phases"].append({"phase": ph, "end_equity": eq, "trades": len(ph_trades), "ended": dt.date.today().isoformat()})
            s["phase"] = ph + 1
            save(s)
            status += ", advanced to phase %d" % s["phase"]
    lines.append("Status: " + status)
    wins = sum(1 for t in ph_trades if t["result"] == "win")
    losses = sum(1 for t in ph_trades if t["result"] == "loss")
    if ph_trades:
        lines.append("Wins %d, losses %d, flat %d; last 5: %s" % (
            wins, losses, len(ph_trades) - wins - losses,
            ", ".join("%s %s %+.1fR" % (t["pair"], t["result"], t["r"]) for t in ph_trades[-5:])))
    by_strat = {}
    for t in ph_trades:
        b = by_strat.setdefault(t["strategy"] or "?", [0, 0.0])
        b[0] += 1
        b[1] += t["r"]
    for k, (n, rr) in sorted(by_strat.items()):
        lines.append("  %-32s %2d trades %+.1fR" % (k, n, rr))
    text = "\n".join(lines)
    print(text)
    if a and getattr(a, "email_json", None):
        json.dump({"to": "lahrachmouad25@gmail.com", "subject": "[Trading desk] Challenge: %s" % lines[1],
                   "body": text}, open(a.email_json, "w", encoding="utf-8"), indent=1)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("--account", type=float, default=10000)
    s.add_argument("--risk-pct", type=float, default=0.5)
    s.set_defaults(fn=cmd_start)
    s = sub.add_parser("log")
    s.add_argument("--pair", required=True)
    s.add_argument("--strategy")
    s.add_argument("--side", choices=["buy", "sell"], required=True)
    s.add_argument("--entry", type=float, required=True)
    s.add_argument("--sl", type=float, required=True)
    s.add_argument("--tp", type=float, required=True)
    s.add_argument("--result", choices=["win", "loss", "flat"], required=True)
    s.add_argument("--exit", type=float)
    s.add_argument("--date")
    s.add_argument("--note")
    s.set_defaults(fn=cmd_log, advance=False, email_json=None)
    s = sub.add_parser("status")
    s.add_argument("--advance", action="store_true", help="move to the next phase when passed")
    s.add_argument("--email-json")
    s.set_defaults(fn=cmd_status)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())

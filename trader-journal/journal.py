#!/usr/bin/env python3
"""Trade journal for trader-journal. Standard library only, no network.

Every closed trade goes in one place, with its net result after costs, so
the numbers that matter are always one command away: win rate, average win,
average loss, expectancy per trade and per dollar risked, drawdown, streaks.
The journal is also the pack's go-live gate: trader-risk reads
trader/state/journal.json and refuses live orders until the paper record
has earned them.

    python3 journal.py log --symbol IAU --qty 0.321 --entry 62.30 --exit 62.90 --risk 0.62 --setup orb
    python3 journal.py log --symbol IAU --qty 0.321 --entry 62.30 --exit 61.70 --risk 0.62 --fees 0.02 --note "stopped"
    python3 journal.py import                    # round trips from trader/state/broker.json fills
    python3 journal.py stats                     # the numbers, all time
    python3 journal.py stats --days 30
    python3 journal.py ready                     # exit 0 when the go-live gate is met
    python3 journal.py list [--all]

Files
    trader/state/journal.json    the trades and the summary (written by log / import)
    trader/state/broker.json     trader-broker's fills, for import
    trader/config.json           go_live_min_trades (25), go_live_min_expectancy_usd (0), paper

A trade is one round trip: a buy and the sell that closed it, same symbol.
Net P&L = (exit - entry) x qty - fees. "Risk" is the dollars at risk at the
stop when the trade was opened (qty x (entry - stop)); R multiple = net / risk.
"""

import argparse
import datetime
import json
import math
import os
import sys

DEFAULT_MIN_TRADES = 25
DEFAULT_MIN_EXPECTANCY = 0.0


class JournalError(Exception):
    pass


# ---------------------------------------------------------------- time (New York, no tz files)

def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def eastern_offset(utc):
    y = utc.year
    start = datetime.datetime.combine(_nth_sunday(y, 3, 2), datetime.time(7, 0))
    end = datetime.datetime.combine(_nth_sunday(y, 11, 1), datetime.time(6, 0))
    naive = utc.replace(tzinfo=None)
    return -4 if start <= naive < end else -5


def to_eastern(utc):
    return utc.replace(tzinfo=None) + datetime.timedelta(hours=eastern_offset(utc))


def parse_now(text):
    if not text:
        return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)
    t = text.strip()
    if t.endswith("Z"):
        return datetime.datetime.strptime(t[:-1], "%Y-%m-%dT%H:%M:%S")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            local = datetime.datetime.strptime(t, fmt)
            break
        except ValueError:
            continue
    else:
        raise JournalError('--now wants "2026-10-19 15:55" (New York) or "2026-10-19T19:55:00Z"')
    for off in (-4, -5):
        utc = local - datetime.timedelta(hours=off)
        if eastern_offset(utc) == off:
            return utc
    return local + datetime.timedelta(hours=5)


# ---------------------------------------------------------------- files

def read_json(path, what, required=True):
    if not os.path.exists(path):
        if required:
            raise JournalError("no %s at %s" % (what, path))
        return None
    with open(path, encoding="utf-8") as fh:
        try:
            return json.load(fh)
        except ValueError as e:
            raise JournalError("%s is not valid JSON: %s" % (path, e))


def write_json(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def load_journal(path):
    doc = read_json(path, "journal", required=False) or {}
    doc.setdefault("created_by", "trader-journal")
    doc.setdefault("trades", [])
    return doc


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def money(x):
    x = float(x)
    sign = "-" if x < -0.005 else ""
    x = abs(x)
    if abs(x - round(x)) < 0.005:
        return sign + "$" + "{:,.0f}".format(round(x))
    return sign + "$" + "{:,.2f}".format(x)


def _num(x):
    x = float(x)
    return str(int(x)) if abs(x - round(x)) < 1e-9 else ("%.4f" % x).rstrip("0").rstrip(".")


# ---------------------------------------------------------------- the trade

def make_trade(symbol, qty, entry, exit_, risk=None, fees=0.0, setup="", note="", date=None,
               side="buy", paper=True, opened=None, closed=None, source="manual"):
    sym = str(symbol or "").strip().upper()
    if not sym:
        raise JournalError("a trade needs a symbol")
    qty, entry, exit_ = _f(qty), _f(entry), _f(exit_)
    if not qty or qty <= 0:
        raise JournalError("qty must be a positive number of shares (fractions are fine)")
    if not entry or entry <= 0 or not exit_ or exit_ <= 0:
        raise JournalError("entry and exit must be positive prices")
    fees = _f(fees) or 0.0
    gross = (exit_ - entry) * qty if side == "buy" else (entry - exit_) * qty
    net = round(gross - fees, 2)
    risk = _f(risk)
    r = round(net / risk, 2) if risk and risk > 0 else None
    return {
        "date": date, "symbol": sym, "side": side, "qty": qty, "entry": round(entry, 4), "exit": round(exit_, 4),
        "fees": round(fees, 2), "gross": round(gross, 2), "net": net, "risk": round(risk, 2) if risk else None,
        "r": r, "result": "win" if net > 0.005 else ("loss" if net < -0.005 else "flat"),
        "setup": setup or "", "note": note or "", "paper": bool(paper),
        "opened": opened, "closed": closed, "source": source,
    }


def trade_key(t):
    return (t.get("date"), t.get("symbol"), round(_f(t.get("qty")) or 0, 6), round(_f(t.get("entry")) or 0, 4),
            round(_f(t.get("exit")) or 0, 4))


# ---------------------------------------------------------------- stats

def stats(trades, days=None, today=None, paper=None):
    """Pure function. The numbers for the trades (optionally the last `days` days, paper or live only)."""
    rows = list(trades)
    if paper is not None:
        rows = [t for t in rows if bool(t.get("paper", True)) == paper]
    if days and today:
        cutoff = (datetime.date.fromisoformat(today) - datetime.timedelta(days=days)).isoformat()
        rows = [t for t in rows if (t.get("date") or "") >= cutoff]
    rows.sort(key=lambda t: (t.get("date") or "", t.get("closed") or ""))
    n = len(rows)
    out = {"trades": n, "wins": 0, "losses": 0, "flat": 0, "net": 0.0, "fees": 0.0, "win_rate": None,
           "avg_win": None, "avg_loss": None, "avg_trade": None, "expectancy_usd": None, "expectancy_r": None,
           "profit_factor": None, "max_drawdown": 0.0, "best": None, "worst": None,
           "longest_win_streak": 0, "longest_loss_streak": 0, "current_streak": 0, "days": days}
    if not n:
        return out
    wins = [t["net"] for t in rows if t["result"] == "win"]
    losses = [t["net"] for t in rows if t["result"] == "loss"]
    out["wins"], out["losses"], out["flat"] = len(wins), len(losses), n - len(wins) - len(losses)
    out["net"] = round(sum(t["net"] for t in rows), 2)
    out["fees"] = round(sum(_f(t.get("fees")) or 0 for t in rows), 2)
    out["win_rate"] = round(100.0 * len(wins) / n, 1)
    out["avg_win"] = round(sum(wins) / len(wins), 2) if wins else None
    out["avg_loss"] = round(sum(losses) / len(losses), 2) if losses else None
    out["avg_trade"] = round(out["net"] / n, 2)
    out["expectancy_usd"] = out["avg_trade"]
    rs = [t["r"] for t in rows if t.get("r") is not None]
    out["expectancy_r"] = round(sum(rs) / len(rs), 2) if rs else None
    gl = -sum(losses)
    out["profit_factor"] = round(sum(wins) / gl, 2) if gl > 0 else (None if not wins else math.inf)
    if out["profit_factor"] == math.inf:
        out["profit_factor"] = "inf"
    out["best"] = round(max(t["net"] for t in rows), 2)
    out["worst"] = round(min(t["net"] for t in rows), 2)
    peak = equity = 0.0
    dd = 0.0
    streak = 0
    for t in rows:
        equity += t["net"]
        peak = max(peak, equity)
        dd = max(dd, peak - equity)
        if t["result"] == "win":
            streak = streak + 1 if streak > 0 else 1
            out["longest_win_streak"] = max(out["longest_win_streak"], streak)
        elif t["result"] == "loss":
            streak = streak - 1 if streak < 0 else -1
            out["longest_loss_streak"] = max(out["longest_loss_streak"], -streak)
    out["max_drawdown"] = round(dd, 2)
    out["current_streak"] = streak
    return out


def gate(summary, cfg=None):
    """The go-live gate: enough paper trades and a positive expectancy. Returns (ok, reasons)."""
    c = cfg or {}
    need = int(c.get("go_live_min_trades", DEFAULT_MIN_TRADES) or 0)
    min_e = _f(c.get("go_live_min_expectancy_usd"))
    if min_e is None:
        min_e = DEFAULT_MIN_EXPECTANCY
    reasons = []
    n = summary.get("trades", 0)
    if n < need:
        reasons.append("%d closed paper trade%s in the journal, the gate wants %d" % (n, "" if n == 1 else "s", need))
    e = summary.get("expectancy_usd")
    if e is None or e <= min_e:
        reasons.append("expectancy %s a trade is not above %s" % (money(e) if e is not None else "n/a", money(min_e)))
    pf = summary.get("profit_factor")
    if isinstance(pf, (int, float)) and pf < 1.0:
        reasons.append("profit factor %.2f is under 1.0 (losses outweigh wins)" % pf)
    return (not reasons), reasons


def losses_today(trades, today):
    return [t for t in trades if t.get("date") == today and t.get("result") == "loss"]


# ---------------------------------------------------------------- import from the broker log

def round_trips(state, paper=True):
    """FIFO round trips from trader-broker's "filled" records: a buy, then the sell that closed it."""
    fills = [r for r in (state or {}).get("orders", []) if r.get("status") == "filled"]
    fills.sort(key=lambda r: r.get("at") or "")
    open_lots = {}
    trades = []
    for r in fills:
        sym = str(r.get("symbol") or "").upper()
        qty, price = _f(r.get("qty")), _f(r.get("price"))
        if not sym or not qty or price is None:
            continue
        side = str(r.get("side") or "").lower()
        lots = open_lots.setdefault(sym, [])
        if side == "buy":
            lots.append({"qty": qty, "price": price, "at": r.get("at"), "date": r.get("date"),
                         "stop": _f(r.get("stop"))})
            continue
        if side != "sell":
            continue
        left = qty
        while left > 1e-9 and lots:
            lot = lots[0]
            take = min(left, lot["qty"])
            risk = (lot["price"] - lot["stop"]) * take if lot.get("stop") and lot["stop"] < lot["price"] else None
            trades.append(make_trade(sym, take, lot["price"], price, risk=risk, date=r.get("date") or lot["date"],
                                     paper=paper, opened=lot["at"], closed=r.get("at"), source="broker"))
            lot["qty"] -= take
            left -= take
            if lot["qty"] <= 1e-9:
                lots.pop(0)
    return trades


# ---------------------------------------------------------------- report

def report(summary, label="all time"):
    s = summary
    lines = ["Journal, %s: %d trade%s" % (label, s["trades"], "" if s["trades"] == 1 else "s")]
    if not s["trades"]:
        lines.append("Nothing closed yet. Log a trade (journal.py log) or import the broker fills (journal.py import).")
        return "\n".join(lines)
    lines.append("  net %s after %s fees; %d win%s, %d loss%s%s; win rate %.1f%%"
                 % (money(s["net"]), money(s["fees"]), s["wins"], "" if s["wins"] == 1 else "s", s["losses"],
                    "" if s["losses"] == 1 else "es", (", %d flat" % s["flat"]) if s["flat"] else "", s["win_rate"]))
    lines.append("  average win %s, average loss %s, expectancy %s a trade%s"
                 % (money(s["avg_win"]) if s["avg_win"] is not None else "n/a",
                    money(s["avg_loss"]) if s["avg_loss"] is not None else "n/a",
                    money(s["expectancy_usd"]),
                    (" (%+.2fR)" % s["expectancy_r"]) if s["expectancy_r"] is not None else ""))
    lines.append("  profit factor %s, max drawdown %s, best %s, worst %s"
                 % (s["profit_factor"] if s["profit_factor"] is not None else "n/a", money(s["max_drawdown"]),
                    money(s["best"]), money(s["worst"])))
    cur = s["current_streak"]
    lines.append("  streaks: %d wins, %d losses in a row at most; now %s"
                 % (s["longest_win_streak"], s["longest_loss_streak"],
                    ("%d win%s" % (cur, "" if cur == 1 else "s")) if cur > 0 else
                    ("%d loss%s" % (-cur, "" if cur == -1 else "es")) if cur < 0 else "flat"))
    return "\n".join(lines)


# ---------------------------------------------------------------- commands

def _today(a):
    return to_eastern(parse_now(a.now)).date().isoformat()


def _save(a, doc, cfg):
    today = _today(a)
    paper_trades = [t for t in doc["trades"] if t.get("paper", True)]
    doc["summary"] = stats(doc["trades"])
    doc["summary_paper"] = stats(paper_trades)
    doc["summary_30d"] = stats(doc["trades"], 30, today)
    ok, why = gate(doc["summary_paper"], cfg)
    doc["go_live"] = {"ready": ok, "reasons": why, "as_of": today,
                      "rule": "%d paper trades with expectancy above %s a trade" % (
                          int(cfg.get("go_live_min_trades", DEFAULT_MIN_TRADES) or 0),
                          money(_f(cfg.get("go_live_min_expectancy_usd")) or DEFAULT_MIN_EXPECTANCY))}
    doc["losses_today"] = len(losses_today(doc["trades"], today))
    doc["updated_at"] = parse_now(a.now).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_json(a.journal, doc)


def cmd_log(a):
    cfg = read_json(a.config, "config", required=False) or {}
    doc = load_journal(a.journal)
    t = make_trade(a.symbol, a.qty, a.entry, a.exit, a.risk, a.fees or 0.0, a.setup or "", a.note or "",
                   a.date or _today(a), "buy", not a.live, source="manual")
    if any(trade_key(x) == trade_key(t) for x in doc["trades"]):
        raise JournalError("that trade is already in the journal (same date, symbol, qty, entry and exit)")
    doc["trades"].append(t)
    _save(a, doc, cfg)
    print("Logged %s %s %s: %s -> %s, net %s%s (%s%s)." % (
        t["date"], _num(t["qty"]), t["symbol"], "%.2f" % t["entry"], "%.2f" % t["exit"], money(t["net"]),
        (" = %+.2fR" % t["r"]) if t["r"] is not None else "", t["result"], "" if t["paper"] else ", LIVE"))
    print(report(doc["summary"]))
    return 0


def cmd_import(a):
    cfg = read_json(a.config, "config", required=False) or {}
    state = read_json(a.state, "broker log", required=False) or {}
    doc = load_journal(a.journal)
    have = {trade_key(t) for t in doc["trades"]}
    new = [t for t in round_trips(state, bool(cfg.get("paper", True))) if trade_key(t) not in have]
    doc["trades"].extend(new)
    _save(a, doc, cfg)
    print("Imported %d new round trip%s from %s." % (len(new), "" if len(new) == 1 else "s", a.state))
    for t in new:
        print("  %s %s %s: %.2f -> %.2f, net %s (%s)" % (t["date"], _num(t["qty"]), t["symbol"], t["entry"],
                                                        t["exit"], money(t["net"]), t["result"]))
    print(report(doc["summary"]))
    return 0


def cmd_stats(a):
    cfg = read_json(a.config, "config", required=False) or {}
    doc = load_journal(a.journal)
    rows = doc["trades"]
    label = "all time"
    if a.paper:
        rows = [t for t in rows if t.get("paper", True)]
        label = "paper"
    s = stats(rows, a.days, _today(a))
    if a.days:
        label = "last %d days" % a.days + (", paper" if a.paper else "")
    if a.json:
        print(json.dumps(s, indent=2))
        return 0
    print(report(s, label))
    ok, why = gate(stats([t for t in doc["trades"] if t.get("paper", True)]), cfg)
    print("Go-live gate: %s" % ("MET. The paper record has earned a live test." if ok else
                                "NOT MET: " + "; ".join(why) + "."))
    return 0


def cmd_ready(a):
    cfg = read_json(a.config, "config", required=False) or {}
    doc = load_journal(a.journal)
    ok, why = gate(stats([t for t in doc["trades"] if t.get("paper", True)]), cfg)
    print("READY" if ok else "NOT READY: " + "; ".join(why))
    return 0 if ok else 1


def cmd_list(a):
    doc = load_journal(a.journal)
    today = _today(a)
    rows = [t for t in doc["trades"] if a.all or t.get("date") == today]
    if not rows:
        print("No trades%s." % ("" if a.all else " today"))
        return 1
    for t in rows:
        print("%s %-6s %s @ %.2f -> %.2f  net %8s %s%s%s" % (
            t["date"], t["symbol"], _num(t["qty"]), t["entry"], t["exit"], money(t["net"]), t["result"],
            (" %+.2fR" % t["r"]) if t.get("r") is not None else "", (" " + t["setup"]) if t.get("setup") else ""))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="trader-journal: every closed trade, and the numbers.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--journal", default="trader/state/journal.json")
        sp.add_argument("--config", default="trader/config.json")
        sp.add_argument("--now", help='pin the clock ("2026-10-19 15:55" New York, or ...Z)')

    s = sub.add_parser("log", help="log one closed trade")
    common(s)
    s.add_argument("--symbol", required=True)
    s.add_argument("--qty", required=True, type=float)
    s.add_argument("--entry", required=True, type=float)
    s.add_argument("--exit", required=True, type=float)
    s.add_argument("--risk", type=float, help="dollars at risk at the stop when opened (qty x (entry - stop))")
    s.add_argument("--fees", type=float, default=0.0)
    s.add_argument("--setup")
    s.add_argument("--note")
    s.add_argument("--date", help="New York date (default today)")
    s.add_argument("--live", action="store_true", help="a real-money trade (default: paper)")
    s.set_defaults(fn=cmd_log)

    s = sub.add_parser("import", help="round trips from trader-broker's fills")
    common(s)
    s.add_argument("--state", default="trader/state/broker.json")
    s.set_defaults(fn=cmd_import)

    s = sub.add_parser("stats", help="the numbers")
    common(s)
    s.add_argument("--days", type=int)
    s.add_argument("--paper", action="store_true", help="paper trades only")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_stats)

    s = sub.add_parser("ready", help="exit 0 when the go-live gate is met")
    common(s)
    s.set_defaults(fn=cmd_ready)

    s = sub.add_parser("list", help="today's trades (--all for every trade)")
    common(s)
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_list)

    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except JournalError as e:
        print("journal.py: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

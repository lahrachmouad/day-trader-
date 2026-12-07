#!/usr/bin/env python3
"""Signal card for trader-signal. Standard library only, no network.

Turns the pack's plan (trader/plan.json from trader-exit) and the Time
Machine's odds (trader/timemachine.json) into ONE trade card for a
MetaTrader demo account: symbol, direction, entry, stop, target, the odds
the replay found, and the lot size for your balance and max loss. It
applies the signal gates first; when a gate fails the card says NO TRADE
and why. No odds are printed that the replay did not produce.

    python3 signal.py card                                    # from trader/plan.json + trader/timemachine.json
    python3 signal.py card --balance 1000 --max-loss 10        # your demo balance and the most you risk a trade
    python3 signal.py card --symbol XAUUSD --entry 4120.5 --stop 4112.0 --target 4135.0 --odds 0.58
    python3 signal.py lots --symbol EURUSD --entry 1.0850 --stop 1.0830 --max-loss 10
    python3 signal.py events                                  # today's news blackout windows (New York time)
    python3 signal.py events add --date 2026-12-10 --time 08:30 --name "CPI"
    python3 signal.py result --win     |  --loss  |  --flat   # after the trade, logs it in the journal

Gates (trader/config.json, "signal" block; defaults in brackets)
    min_odds          the replay's target-first share of decided replays  [0.55]
    min_reward_risk   after the spread                                   [1.5]
    max_per_day       signals a day                                      [1]
    news_blackout_min minutes before and after a listed event           [60]
    max_loss_usd      most you risk a trade, in account currency         [1 % of balance]

MT5 contract sizes (per 1.00 lot) and typical spreads, overridable in the config's "mt5" block:
    XAUUSD  100 oz,   $100 per $1.00 move, spread ~0.25
    XAGUSD  5000 oz
    EURUSD  100,000,  $10 per pip (0.0001), spread ~0.0001
    GBPUSD  100,000
    USDJPY  100,000 (pip value in JPY, converted at the entry price)
    US500 / NAS100 / USOIL: index and oil CFDs vary by broker; set them in the config.

Files
    trader/plan.json          the trade (trader-exit); symbol may be the analyse symbol (GC=F)
    trader/timemachine.json   the replay (trader-timemachine --write)
    trader/signal.json        the card, plus every card of the day (the max_per_day count)
    trader/events.json        news events you add; the first-Friday NFP 08:30 is built in
    trader/state/journal.json the journal (trader-journal); result writes there
"""

import argparse
import datetime
import json
import math
import os
import sys

DEFAULT_GATES = {"min_odds": 0.35, "min_reward_risk": 1.5, "min_expectancy_r": 0.15, "max_per_day": 1,
                 "news_blackout_min": 60, "max_loss_usd": None, "balance": None}
# contract: units per 1.00 lot; quote: what one unit of price move is worth per unit (1.0 = account currency)
MT5 = {
    "XAUUSD": {"contract": 100, "spread": 0.25, "digits": 2, "pip": 0.01},
    "XAGUSD": {"contract": 5000, "spread": 0.03, "digits": 3, "pip": 0.001},
    "EURUSD": {"contract": 100000, "spread": 0.0001, "digits": 5, "pip": 0.0001},
    "GBPUSD": {"contract": 100000, "spread": 0.00012, "digits": 5, "pip": 0.0001},
    "AUDUSD": {"contract": 100000, "spread": 0.00012, "digits": 5, "pip": 0.0001},
    "USDJPY": {"contract": 100000, "spread": 0.012, "digits": 3, "pip": 0.01, "quote_ccy": "JPY"},
    "USDCAD": {"contract": 100000, "spread": 0.00015, "digits": 5, "pip": 0.0001, "quote_ccy": "CAD"},
    "USDCHF": {"contract": 100000, "spread": 0.00015, "digits": 5, "pip": 0.0001, "quote_ccy": "CHF"},
    "BTCUSD": {"contract": 1, "spread": 20.0, "digits": 2, "pip": 1.0},
    "NAS100": {"contract": 10, "spread": 1.5, "digits": 1, "pip": 0.1},
    # Exness names US500 / USTEC: contract size varies by broker; set mt5.specs in trader/config.json from the
    # broker's contract specification before any card is sized. Left out on purpose so sizing fails loudly.
    "US30": {"contract": 10, "spread": 2.0, "digits": 1, "pip": 1.0},
    "USOIL": {"contract": 1000, "spread": 0.03, "digits": 2, "pip": 0.01},
}
# pack symbol (Yahoo, analyse) -> MT5 symbol
TO_MT5 = {"XAUUSD=X": "XAUUSD", "XAGUSD=X": "XAGUSD", "GC=F": "XAUUSD", "SI=F": "XAGUSD", "EURUSD=X": "EURUSD", "GBPUSD=X": "GBPUSD", "USDJPY=X": "USDJPY",
          "AUDUSD=X": "AUDUSD", "USDCAD=X": "USDCAD", "USDCHF=X": "USDCHF", "BTC-USD": "BTCUSD", "ES=F": "US500",
          "NQ=F": "USTEC", "YM=F": "US30", "CL=F": "USOIL", "IAU": "XAUUSD", "GLD": "XAUUSD", "GLDM": "XAUUSD",
          "FXE": "EURUSD", "SLV": "XAGUSD", "SPY": "US500", "QQQ": "USTEC", "DIA": "US30", "USO": "USOIL",
          "IBIT": "BTCUSD"}
MIN_LOT, LOT_STEP = 0.01, 0.01


class SignalError(Exception):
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
    return -4 if start <= utc.replace(tzinfo=None) < end else -5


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
        raise SignalError('--now wants "2026-10-19 10:15" (New York) or "2026-10-19T14:15:00Z"')
    for off in (-4, -5):
        utc = local - datetime.timedelta(hours=off)
        if eastern_offset(utc) == off:
            return utc
    return local + datetime.timedelta(hours=5)


# ---------------------------------------------------------------- files

def read_json(path, what, required=True):
    if not os.path.exists(path):
        if required:
            raise SignalError("no %s at %s" % (what, path))
        return None
    with open(path, encoding="utf-8") as fh:
        try:
            return json.load(fh)
        except ValueError as e:
            raise SignalError("%s is not valid JSON: %s" % (path, e))


def write_json(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def money(x):
    x = float(x)
    sign = "-" if x < -0.005 else ""
    return sign + "$" + "{:,.2f}".format(abs(x))


# ---------------------------------------------------------------- symbols and lots

def mt5_symbol(sym, cfg=None):
    s = str(sym or "").strip().upper()
    extra = ((cfg or {}).get("mt5") or {}).get("symbols") or {}
    if s in extra:
        return extra[s]
    return TO_MT5.get(s, s)


def spec(sym, cfg=None):
    s = str(sym or "").upper()
    table = dict(MT5)
    for k, v in (((cfg or {}).get("mt5") or {}).get("specs") or {}).items():
        table[str(k).upper()] = dict(table.get(str(k).upper(), {}), **v)
    if s not in table:
        raise SignalError("no MT5 contract size for %s. Add it to trader/config.json under mt5.specs, like "
                          "{\"%s\": {\"contract\": 100, \"spread\": 0.25, \"digits\": 2}}" % (s, s))
    return table[s]


def fmt_price(x, sp):
    return ("%." + str(int(sp.get("digits", 2))) + "f") % float(x)


def lots_for(max_loss, entry, stop, sp, usd_per_quote=1.0):
    """Lots so that the loss at the stop (spread included) is at most max_loss, rounded down to 0.01.
    usd_per_quote: account dollars per 1 unit of the quote currency (1.0 for a ...USD pair)."""
    dist = abs(float(entry) - float(stop)) + float(sp.get("spread") or 0)
    if dist <= 0:
        raise SignalError("the stop is on the entry")
    per_lot = dist * float(sp["contract"]) * usd_per_quote    # loss per 1.00 lot at the stop
    lots = math.floor(float(max_loss) / per_lot / LOT_STEP + 1e-9) * LOT_STEP
    lots = round(lots, 2)
    return lots, round(per_lot, 2), round(dist, 6)


def quote_rate(sp, entry):
    """Dollars per one unit of the quote currency. USD-quoted pairs: 1. USDJPY: 1/price."""
    if sp.get("quote_ccy") and sp["quote_ccy"] != "USD":
        return 1.0 / float(entry)
    return 1.0


# ---------------------------------------------------------------- news blackout

def first_friday(year, month):
    d = datetime.date(year, month, 1)
    return d + datetime.timedelta(days=(4 - d.weekday()) % 7)


def events_for(day, events_doc):
    """Events on `day` (New York date): the built-in first-Friday NFP, plus trader/events.json."""
    out = []
    ff = first_friday(day.year, day.month)
    if day == ff:
        out.append({"date": day.isoformat(), "time": "08:30", "name": "US jobs report (NFP)", "source": "built-in"})
    for e in (events_doc or {}).get("events", []):
        if e.get("date") == day.isoformat() and e.get("time"):
            out.append(dict(e, source="trader/events.json"))
    return out


def in_blackout(now_et, events, minutes):
    hits = []
    for e in events:
        try:
            hh, mm = [int(x) for x in e["time"].split(":")]
        except (ValueError, AttributeError):
            continue
        t = now_et.replace(hour=hh, minute=mm, second=0, microsecond=0)
        delta = abs((now_et - t).total_seconds()) / 60.0
        if delta <= minutes:
            hits.append((e, int(round(delta)), now_et < t))
    return hits


# ---------------------------------------------------------------- the card

def build_card(plan, tm, cfg, now_utc, balance=None, max_loss=None, odds=None, prior_today=0, events_doc=None,
               basis=None):
    """Pure function: the card dict. gates_failed non-empty means NO TRADE."""
    c = dict(DEFAULT_GATES)
    c.update((cfg or {}).get("signal") or {})
    now_et = to_eastern(now_utc)
    today = now_et.date()
    sym_pack = str(plan.get("symbol") or "").upper()
    sym = mt5_symbol(plan.get("mt5_symbol") or sym_pack, cfg)
    sp = spec(sym, cfg)
    side = str(plan.get("side") or "buy").lower()
    entry, stop, target = _f(plan.get("entry")), _f(plan.get("stop")), _f(plan.get("target"))
    if not entry or not stop or not target:
        raise SignalError("the plan needs entry, stop and target (trader-exit)")
    futures = sym_pack.endswith("=F")
    if basis is not None:
        entry, stop, target = entry + basis, stop + basis, target + basis
    long = side == "buy"
    if (long and not stop < entry < target) or (not long and not target < entry < stop):
        raise SignalError("entry %s, stop %s, target %s do not line up for a %s" % (entry, stop, target, side))
    spread = float(sp.get("spread") or 0)
    risk = abs(entry - stop) + spread
    reward = abs(target - entry) - spread
    rr = round(reward / risk, 2) if risk > 0 else 0.0

    # odds from the Time Machine: target-first share of the decided replays
    mc = (tm or {}).get("mc") or {}
    pt, ps = _f(mc.get("p_target")), _f(mc.get("p_stop"))
    if odds is not None:
        p_win, odds_from = float(odds), "given"
    elif pt is not None and ps is not None and (pt + ps) > 0:
        p_win, odds_from = round(pt / (pt + ps), 3), "time machine (%s)" % (tm.get("data", {}).get("symbol") or sym_pack)
    else:
        p_win, odds_from = None, "none"
    hist = (tm or {}).get("history") or {}
    expectancy_r = round(p_win * rr - (1 - p_win), 2) if p_win is not None else None

    gates = []
    if p_win is None:
        gates.append("no odds: run trader-timemachine --write first (or pass --odds)")
    elif p_win < float(c["min_odds"]):
        gates.append("odds %.0f %% target-first are under the %.0f %% gate" % (100 * p_win, 100 * float(c["min_odds"])))
    if rr < float(c["min_reward_risk"]):
        gates.append("reward:risk %.2f after the spread is under %.2f" % (rr, float(c["min_reward_risk"])))
    min_e = float(c.get("min_expectancy_r") or 0)
    if expectancy_r is not None and expectancy_r < min_e:
        gates.append("expectancy %+.2fR at these odds and this reward:risk is under the %+.2fR gate" % (expectancy_r, min_e))
    if prior_today >= int(c["max_per_day"] or 0) > 0:
        gates.append("%d signal%s already today, the limit is %d" % (prior_today, "" if prior_today == 1 else "s",
                                                                      int(c["max_per_day"])))
    evs = events_for(today, events_doc)
    black = in_blackout(now_et, evs, float(c["news_blackout_min"] or 0))
    for e, mins, before in black:
        gates.append("news blackout: %s at %s New York is %d min %s" % (e["name"], e["time"], mins,
                                                                        "away" if before else "ago"))
    if plan.get("date") and str(plan["date"]) != today.isoformat():
        gates.append("the plan is for %s, today is %s: plan again" % (plan["date"], today.isoformat()))

    balance = _f(balance if balance is not None else c.get("balance"))
    if max_loss is None:
        max_loss = _f(c.get("max_loss_usd"))
    if max_loss is None and balance:
        max_loss = round(balance * 0.01, 2)
    lots = per_lot = None
    if max_loss:
        lots, per_lot, dist = lots_for(max_loss, entry, stop, sp, quote_rate(sp, entry))
        if lots < MIN_LOT:
            gates.append("lot size: %s max loss buys under 0.01 lot (0.01 lot risks %s at this stop); widen the "
                         "max loss or trade a closer stop" % (money(max_loss), money(per_lot * MIN_LOT)))
    else:
        gates.append("no balance or max loss: pass --balance 1000 (1 %% risk) or --max-loss 10")

    loss_at_stop = round(lots * per_lot, 2) if lots else None
    gain_at_target = round(lots * (reward * float(sp["contract"]) * quote_rate(sp, entry)), 2) if lots else None
    return {
        "created_by": "trader-signal", "date": today.isoformat(), "time_ny": now_et.strftime("%H:%M"),
        "symbol": sym, "pack_symbol": sym_pack, "side": side, "direction": "BUY (long)" if long else "SELL (short)",
        "entry": entry, "stop": stop, "target": target, "spread": spread,
        "risk_per_unit": round(risk, 6), "reward_per_unit": round(reward, 6), "reward_risk": rr,
        "odds": p_win, "odds_from": odds_from, "expectancy_r": expectancy_r,
        "history": {k: hist.get(k) for k in ("fired", "target", "stop", "neither") if k in hist},
        "verdict": (tm or {}).get("verdict"),
        "balance": balance, "max_loss": max_loss, "lots": lots, "loss_at_stop": loss_at_stop,
        "gain_at_target": gain_at_target, "contract": sp["contract"],
        "events_today": evs, "gates_failed": gates, "trade": not gates,
        "setup": plan.get("setup"), "flat_by": plan.get("flat_by"), "pending": plan.get("pending"),
        "basis": basis, "basis_needed": bool(futures and basis is None),
        "analysis_last": _f((tm or {}).get("data", {}).get("last")) if tm else None,
    }


def render(card):
    """Short card, action first: pair, direction, lots, SL, TP. Then the why, in three lines."""
    sp = {"digits": 2}
    try:
        sp = spec(card["symbol"])
    except SignalError:
        pass
    P = lambda x: fmt_price(x, sp)  # noqa: E731
    L = []
    if card["trade"] and card.get("pending"):
        kind = "STOP" if "STOP" in str(card["pending"]).upper() else "LIMIT"
        L.append("SIGNAL  %s  %s %s %.2f lot at %s  |  SL %s  |  TP %s"
                 % (card["symbol"], "BUY" if card["side"] == "buy" else "SELL", kind, card["lots"], P(card["entry"]),
                    P(card["stop"]), P(card["target"])))
        L.append("  pending order: %s. Place it with SL and TP in the same ticket; delete it if unfilled by then."
                 % card["pending"])
    elif card["trade"]:
        L.append("SIGNAL  %s  %s %.2f lot  |  SL %s  |  TP %s  |  entry ~%s"
                 % (card["symbol"], "BUY" if card["side"] == "buy" else "SELL", card["lots"], P(card["stop"]),
                    P(card["target"]), P(card["entry"])))
        L.append("  risk %s, gain %s, R:R %.2f after spread; odds %s%s"
                 % (money(card["loss_at_stop"]), money(card["gain_at_target"]), card["reward_risk"],
                    ("%.0f %%" % (100 * card["odds"])) if card["odds"] is not None else "n/a",
                    (" (%s/%s hit target in %s fires)" % (card["history"].get("target"), card["history"].get("fired") and
                     (card["history"].get("target", 0) + card["history"].get("stop", 0)), card["history"].get("fired")))
                    if card.get("history", {}).get("fired") else ""))
        L.append("  %s session, %s New York; flat by %s NY" % (card.get("setup") or "manual", card["time_ny"],
                                                                 card.get("flat_by") or "15:55"))
    else:
        L.append("NO TRADE  %s  (%s New York)" % (card["symbol"], card["time_ny"]))
        for g in card["gates_failed"]:
            L.append("  x " + g)
        L.append("  plan was: %s entry %s, SL %s, TP %s, R:R %.2f%s"
                 % (card["direction"].split()[0], P(card["entry"]), P(card["stop"]), P(card["target"]),
                    card["reward_risk"], (", odds %.0f %%" % (100 * card["odds"])) if card["odds"] is not None else ""))
    if card.get("basis_needed"):
        L.append("  prices are %s (futures): basis = your Exness %s now - %s now; add it to SL, TP, entry"
                 % (card["pack_symbol"], card["symbol"], card["pack_symbol"]))
    elif card.get("basis") is not None:
        L.append("  (spot prices: basis %+.3f applied)" % card["basis"])
    if card["trade"]:
        L.append("Type SL and TP yourself. Then: signal.py result --win | --loss | --flat --exit P")
    if card.get("events_today"):
        L.append("  news today (NY): " + "; ".join("%s %s" % (e["time"], e["name"]) for e in card["events_today"]))
    L.append("  replay of 60 sessions, not a prediction. Demo. Not financial advice.")
    return "\n".join(L)


def render_email(card, session_label=None, note=None):
    """Structured HTML email for the card. Returns (subject, html, text)."""
    import html as H
    sp = {"digits": 2}
    try:
        sp = spec(card["symbol"])
    except SignalError:
        pass
    P = lambda x: fmt_price(x, sp)  # noqa: E731
    side = "BUY" if card["side"] == "buy" else "SELL"
    kind = ""
    if card.get("pending"):
        kind = " STOP" if "STOP" in str(card["pending"]).upper() else " LIMIT"
    label = session_label or (card.get("setup") or "manual")
    d_sl = abs(card["entry"] - card["stop"])
    d_tp = abs(card["target"] - card["entry"])
    sl_sign = "+" if card["side"] == "sell" else "-"
    tp_sign = "-" if card["side"] == "sell" else "+"
    odds = ("%.0f %%" % (100 * card["odds"])) if card["odds"] is not None else "n/a"
    exp = ("%+.2fR" % card["expectancy_r"]) if card.get("expectancy_r") is not None else "n/a"
    if card["trade"]:
        head = "SIGNAL %s %s%s %.2f lot" % (card["symbol"], side, kind, card["lots"])
        if card.get("basis_needed"):
            subject = "[Trading desk] %s | SL entry%s%s | TP entry%s%s" % (head, sl_sign, P(d_sl), tp_sign, P(d_tp))
        else:
            subject = "[Trading desk] %s | SL %s | TP %s" % (head, P(card["stop"]), P(card["target"]))
        color = "#0b6e4f"
    else:
        head = "NO TRADE %s" % card["symbol"]
        subject = "[Trading desk] %s, %s" % (head, label)
        color = "#8a1c1c"
    d_sl = abs(card["entry"] - card["stop"])
    d_tp = abs(card["target"] - card["entry"])
    sl_sign = "+" if card["side"] == "sell" else "-"
    tp_sign = "-" if card["side"] == "sell" else "+"
    if card.get("basis_needed"):
        # analysis prices are futures (GC=F); the broker's spot is lower, so give distances from the fill
        entry_txt = ("limit order %s below/above your current price: use the distances" % P(card["entry"])) if card.get("pending") \
            else "MARKET, at your Exness price (not %s, that is the futures price)" % P(card["entry"])
        sl_txt = "your entry %s %s  (e.g. %s on futures)" % (sl_sign, P(d_sl), P(card["stop"]))
        tp_txt = "your entry %s %s  (e.g. %s on futures)" % (tp_sign, P(d_tp), P(card["target"]))
    else:
        entry_txt = ("%s (place the order at this price)" % P(card["entry"])) if card.get("pending") \
            else ("~%s (market)" % P(card["entry"]))
        sl_txt, tp_txt = P(card["stop"]), P(card["target"])
    rows = [("Pair", card["symbol"]), ("Direction", side + kind), ("Lot", "%.2f" % card["lots"]),
            ("Entry", entry_txt), ("Stop loss", sl_txt), ("Take profit", tp_txt),
            ("Risk / gain", "%s / %s (R:R %.2f after spread)" % (money(card["loss_at_stop"]),
                                                                    money(card["gain_at_target"]), card["reward_risk"])),
            ("Odds / expectancy", "%s / %s" % (odds, exp)),
            ("Session", "%s, %s New York" % (label, card["time_ny"]))]
    if card.get("pending"):
        rows.append(("Pending order", card["pending"]))
    if card.get("flat_by") or card["trade"]:
        rows.append(("Flat by", "%s New York" % (card.get("flat_by") or "15:55")))
    if card.get("events_today"):
        rows.append(("News today (NY)", "; ".join("%s %s" % (e["time"], e["name"]) for e in card["events_today"])))
    steps = []
    if card["trade"] and card.get("pending"):
        steps = ["Open MT5, %s, New order, type: %s%s." % (card["symbol"], side.title(), kind.lower()),
                 "Price %s, SL %s, TP %s, volume %.2f, in the same ticket." % (P(card["entry"]), P(card["stop"]),
                                                                           P(card["target"]), card["lots"]),
                 "Reply in the Claude chat: placed. When it fills: filled at X. At the end: won / lost / closed at X.",
                 "If not filled by the time in the pending-order line, delete the order."]
    elif card["trade"]:
        steps = ["Open MT5, %s, market %s, volume %.2f." % (card["symbol"], side.lower(), card["lots"]),
                 "Type SL %s and TP %s yourself, then read the ticket back." % (P(card["stop"]), P(card["target"])),
                 "Reply in the Claude chat: in at X. At the end: won / lost / closed at X."]
    if card["trade"] and card.get("basis_needed"):
        steps = [("Open MT5, %s, market %s, volume %.2f. Note your fill price E." % (card["symbol"], side.lower(), card["lots"]))
                 if not card.get("pending") else
                 ("Open MT5, %s, %s%s, volume %.2f, at your current price shifted like the futures plan; note the order price E."
                  % (card["symbol"], side.title(), kind.lower(), card["lots"])),
                 "Type SL = E %s %s and TP = E %s %s yourself (distances, not the futures prices), then read the ticket back."
                 % (sl_sign, P(d_sl), tp_sign, P(d_tp)),
                 "Reply in the Claude chat: in at E. At the end: won / lost / closed at X."]
    why = []
    if not card["trade"]:
        why = ["Blocked: " + g for g in card["gates_failed"]]
        why.append("Plan was: %s entry %s, SL %s, TP %s, R:R %.2f, odds %s" % (side, P(card["entry"]), P(card["stop"]),
                                                                            P(card["target"]), card["reward_risk"], odds))
    h = card.get("history") or {}
    if h.get("fired"):
        why.append("Replay: %s fires, %s hit target first, %s hit stop first (last 60 sessions, not a prediction)."
                   % (h.get("fired"), h.get("target"), h.get("stop")))
    if note:
        why.append(note)
    td = "padding:6px 10px;border-bottom:1px solid #e5e5e5;font-size:15px"
    table = "".join("<tr><td style='%s;color:#666;white-space:nowrap'>%s</td><td style='%s'><b>%s</b></td></tr>"
                    % (td, H.escape(k), td, H.escape(str(v))) for k, v in rows)
    html = ("<div style='font-family:-apple-system,Helvetica,Arial,sans-serif;max-width:520px'>"
            "<table width='100%%' cellpadding='0' cellspacing='0'><tr><td bgcolor='%s' style='background-color:%s;"
            "color:#ffffff;padding:12px 14px;font-size:20px;font-weight:700'><font color='#ffffff'>%s</font></td></tr></table>"
            "<table style='border-collapse:collapse;width:100%%'>%s</table>"
            % (color, color, H.escape(head), table))
    if steps:
        html += "<h3 style='margin:14px 0 6px;font-size:16px'>What to do</h3><ol style='margin:0;padding-left:20px;font-size:15px'>"
        html += "".join("<li style='margin:4px 0'>%s</li>" % H.escape(x) for x in steps) + "</ol>"
    if why:
        html += "<h3 style='margin:14px 0 6px;font-size:16px'>Why</h3><ul style='margin:0;padding-left:20px;font-size:14px;color:#444'>"
        html += "".join("<li style='margin:4px 0'>%s</li>" % H.escape(x) for x in why) + "</ul>"
    html += "<p style='color:#888;font-size:12px;margin-top:14px'>Demo account. Replay statistics, not a prediction. Not financial advice.</p></div>"
    text = head + "\n" + "\n".join("%s: %s" % (k, v) for k, v in rows)
    if steps:
        text += "\n\nWhat to do:\n" + "\n".join("%d. %s" % (i + 1, x) for i, x in enumerate(steps))
    if why:
        text += "\n\nWhy:\n" + "\n".join("- " + x for x in why)
    return subject, html, text


def cmd_email(a):
    import json as J
    card = read_json(a.card, "card (signal.py card --json > file)")
    subject, html, text = render_email(card, a.session, a.note)
    out = {"to": a.to, "subject": subject, "htmlBody": html, "body": text}
    if a.out:
        write_json(a.out, out)
        print("wrote %s: %s" % (a.out, subject))
    else:
        print(J.dumps(out, indent=2))
    return 0


# ---------------------------------------------------------------- commands

def _today_cards(doc, today):
    return [x for x in (doc or {}).get("cards", []) if x.get("date") == today and x.get("trade")]


def cmd_card(a):
    cfg = read_json(a.config, "config", required=False) or {}
    now = parse_now(a.now)
    if a.symbol:
        plan = {"symbol": a.symbol, "side": a.side, "entry": a.entry, "stop": a.stop, "target": a.target,
                "setup": a.setup or "manual"}
        if None in (a.entry, a.stop, a.target):
            raise SignalError("--symbol needs --entry, --stop and --target")
    else:
        plan = read_json(a.plan, "plan (run trader-exit, or give --symbol --entry --stop --target)")
    tm = read_json(a.timemachine, "time machine", required=False)
    if tm and not a.symbol and str((tm.get("data") or {}).get("symbol") or "").upper() not in (
            str(plan.get("symbol") or "").upper(), ""):
        tm_sym = (tm.get("data") or {}).get("symbol")
        if mt5_symbol(tm_sym, cfg) != mt5_symbol(plan.get("symbol"), cfg):
            raise SignalError("trader/timemachine.json is for %s, the plan is for %s" % (tm_sym, plan.get("symbol")))
    doc = read_json(a.out, "signals", required=False) or {"created_by": "trader-signal", "cards": []}
    today = to_eastern(now).date().isoformat()
    prior = len(_today_cards(doc, today))
    events = read_json(a.events, "events", required=False)
    card = build_card(plan, tm, cfg, now, a.balance, a.max_loss, a.odds, prior, events, a.basis)
    doc["cards"].append(card)
    doc["latest"] = card
    if not a.no_write:
        write_json(a.out, doc)
    print(json.dumps(card, indent=2) if a.json else render(card))
    return 0 if card["trade"] else 1


def cmd_lots(a):
    cfg = read_json(a.config, "config", required=False) or {}
    sym = mt5_symbol(a.symbol, cfg)
    sp = spec(sym, cfg)
    max_loss = a.max_loss if a.max_loss is not None else (round(a.balance * 0.01, 2) if a.balance else None)
    if not max_loss:
        raise SignalError("pass --max-loss 10 or --balance 1000")
    lots, per_lot, dist = lots_for(max_loss, a.entry, a.stop, sp, quote_rate(sp, a.entry))
    print("%s: %.2f lots for a %s max loss. Stop distance %s (+%s spread) x %s per lot = %s a lot at the stop."
          % (sym, lots, money(max_loss), fmt_price(abs(a.entry - a.stop), sp), fmt_price(sp.get("spread", 0), sp),
             sp["contract"], money(per_lot)))
    if lots < MIN_LOT:
        print("Under 0.01 lot: widen the max loss or use a closer stop.")
        return 1
    return 0


def cmd_events(a):
    now = parse_now(a.now)
    today = to_eastern(now).date()
    path = a.events
    doc = read_json(path, "events", required=False) or {"events": []}
    if a.sub == "add":
        doc["events"].append({"date": a.date, "time": a.time, "name": a.name})
        doc["events"].sort(key=lambda e: (e.get("date", ""), e.get("time", "")))
        write_json(path, doc)
        print("Added %s %s %s to %s." % (a.date, a.time, a.name, path))
        return 0
    evs = events_for(today, doc)
    if not evs:
        print("No listed news events today (%s). Built in: the first-Friday US jobs report at 08:30 New York. Add "
              "CPI, Fed and others with: signal.py events add --date YYYY-MM-DD --time HH:MM --name CPI" % today)
        return 1
    for e in evs:
        print("%s %s  %s  (%s)" % (e["date"], e["time"], e["name"], e["source"]))
    return 0


def cmd_result(a):
    """Log the latest card's trade in the journal (trader-journal) with the exit the user reports."""
    doc = read_json(a.out, "signals")
    open_cards = [c for c in doc.get("cards", []) if c.get("trade") and not c.get("closed")]
    if not open_cards:
        raise SignalError("no open signal to close (every SIGNAL card has a result, or there was none)")
    card = open_cards[-1]
    sp = spec(card["symbol"], read_json(a.config, "config", required=False) or {})
    if a.exit is not None:
        exit_ = float(a.exit)
    elif a.win:
        exit_ = card["target"]
    elif a.loss:
        exit_ = card["stop"]
    elif a.flat:
        raise SignalError("--flat needs --exit PRICE (where it closed)")
    else:
        raise SignalError("say --win, --loss, or --flat --exit PRICE")
    sign = 1 if card["side"] == "buy" else -1
    gross = sign * (exit_ - card["entry"]) * card["lots"] * float(sp["contract"]) * quote_rate(sp, card["entry"])
    spread_cost = card["spread"] * card["lots"] * float(sp["contract"]) * quote_rate(sp, card["entry"])
    net = round(gross - spread_cost, 2)
    j = read_json(a.journal, "journal", required=False) or {"created_by": "trader-journal", "trades": []}
    t = {"date": card["date"], "symbol": card["symbol"], "side": card["side"], "qty": card["lots"],
         "entry": card["entry"], "exit": exit_, "fees": round(spread_cost, 2), "gross": round(gross, 2), "net": net,
         "risk": card["loss_at_stop"], "r": round(net / card["loss_at_stop"], 2) if card["loss_at_stop"] else None,
         "result": "win" if net > 0.005 else ("loss" if net < -0.005 else "flat"),
         "setup": card.get("setup") or "", "note": a.note or "", "paper": True, "opened": None, "closed": None,
         "source": "signal", "lots": card["lots"], "contract": sp["contract"], "odds": card["odds"]}
    j["trades"].append(t)
    # keep the journal's own summaries in step: trader-journal recomputes on its next command
    j["losses_today"] = sum(1 for x in j["trades"] if x.get("date") == card["date"] and x.get("result") == "loss")
    write_json(a.journal, j)
    card["closed"] = {"exit": exit_, "net": net, "result": t["result"]}
    write_json(a.out, doc)
    print("%s %s: entry %s -> exit %s, %.2f lots, net %s (%s%s). Logged in %s; run trader-journal stats for the "
          "numbers." % (card["symbol"], card["direction"], fmt_price(card["entry"], sp), fmt_price(exit_, sp),
                        card["lots"], money(net), t["result"], (" %+.2fR" % t["r"]) if t["r"] is not None else "",
                        a.journal))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="trader-signal: one trade card for a MetaTrader demo, gated.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(s):
        s.add_argument("--config", default="trader/config.json")
        s.add_argument("--now", help='pin the clock ("2026-10-19 10:15" New York, or ...Z)')

    s = sub.add_parser("card")
    common(s)
    s.add_argument("--plan", default="trader/plan.json")
    s.add_argument("--timemachine", default="trader/timemachine.json")
    s.add_argument("--events", default="trader/events.json")
    s.add_argument("--out", default="trader/signal.json")
    s.add_argument("--symbol", help="give the trade as flags instead of the plan file")
    s.add_argument("--side", default="buy", choices=["buy", "sell"])
    s.add_argument("--entry", type=float)
    s.add_argument("--stop", type=float)
    s.add_argument("--target", type=float)
    s.add_argument("--setup")
    s.add_argument("--odds", type=float, help="target-first probability 0..1 when there is no time machine file")
    s.add_argument("--balance", type=float, help="demo balance; max loss defaults to 1 %% of it")
    s.add_argument("--max-loss", type=float, help="most to lose on this trade, account currency")
    s.add_argument("--basis", type=float, help="spot minus analysis price (e.g. -138.4 when the plan is on GC=F "
                                                "and Exness XAUUSD trades 138.4 below it); shifts entry, SL and TP")
    s.add_argument("--no-write", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_card)

    s = sub.add_parser("email", help="turn a card JSON into a structured email (subject, htmlBody, body)")
    s.add_argument("--card", default="trader/card.json", help="file written by: signal.py card --json > trader/card.json")
    s.add_argument("--to", default="lahrachmouad25@gmail.com")
    s.add_argument("--session", help="label, e.g. 'New York open'")
    s.add_argument("--note", help="one extra line for the Why section (headline, etc.)")
    s.add_argument("--out", help="write the JSON here instead of printing")
    s.set_defaults(fn=cmd_email)

    s = sub.add_parser("lots")
    common(s)
    s.add_argument("--symbol", required=True)
    s.add_argument("--entry", type=float, required=True)
    s.add_argument("--stop", type=float, required=True)
    s.add_argument("--max-loss", type=float)
    s.add_argument("--balance", type=float)
    s.set_defaults(fn=cmd_lots)

    s = sub.add_parser("events")
    common(s)
    s.add_argument("--events", default="trader/events.json")
    s.add_argument("sub", nargs="?", choices=["add"])
    s.add_argument("--date")
    s.add_argument("--time")
    s.add_argument("--name")
    s.set_defaults(fn=cmd_events)

    s = sub.add_parser("result")
    common(s)
    s.add_argument("--out", default="trader/signal.json")
    s.add_argument("--journal", default="trader/state/journal.json")
    s.add_argument("--win", action="store_true")
    s.add_argument("--loss", action="store_true")
    s.add_argument("--flat", action="store_true")
    s.add_argument("--exit", type=float, help="the actual close price (default: target for --win, stop for --loss)")
    s.add_argument("--note")
    s.set_defaults(fn=cmd_result)

    a = p.parse_args(argv)
    if a.cmd == "events" and a.sub == "add" and not (a.date and a.time and a.name):
        print("signal.py: events add needs --date, --time and --name", file=sys.stderr)
        return 2
    try:
        return a.fn(a)
    except SignalError as e:
        print("signal.py: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Excel workbook from feed/simulate.py JSON output(s).

    python3 feed/sim_xlsx.py --out backtest.xlsx --sheet "Strategies as designed" sim_nogate.json \
        --sheet "Live gates applied" sim_gated.json
"""
import argparse
import json
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEAD = ["Date", "Time (UTC)", "Time (your clock)", "Strategy", "Pair", "Entry type", "Side", "Entry", "SL", "TP",
        "R:R after spread", "Lots", "Result", "R", "P&L $", "Balance $", "Taken", "Opinion"]
GREEN = PatternFill("solid", fgColor="DCEFDC")
RED = PatternFill("solid", fgColor="F6D5D5")
GREY = PatternFill("solid", fgColor="EEEEEE")
BOLD = Font(bold=True)


def add_sheet(wb, title, doc):
    ws = wb.create_sheet(title)
    ws.append(HEAD)
    for c in ws[1]:
        c.font = BOLD
    for r in doc["rows"]:
        h, m = r["time_utc"].split(":")
        ws.append([r["date"], r["time_utc"], "%02d:%s" % (int(h), m), r["strategy"], r["pair"], r["entry_type"],
                   r["side"], r["entry"], r["sl"], r["tp"], r["rr_after_spread"], r["lots"],
                   {"target": "WIN", "stop": "LOSS"}.get(r["result"], "FLAT"), r["r"], r["pnl"], r["balance"],
                   "yes" if r["taken"] else "skipped", r["note"]])
        row = ws.max_row
        fill = GREY if not r["taken"] else GREEN if r["result"] == "target" else RED if r["result"] == "stop" else None
        if fill:
            for c in ws[row]:
                c.fill = fill
    widths = [11, 10, 16, 40, 8, 12, 6, 11, 11, 11, 9, 6, 7, 6, 8, 10, 8, 90]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    # monthly block
    ws2 = wb.create_sheet(title[:20] + " by month")
    ws2.append(["Month", "Trades taken", "Wins", "Losses", "Flat", "Skipped", "P&L $", "Balance end $"])
    for c in ws2[1]:
        c.font = BOLD
    bal = doc["balance_start"]
    for m in sorted(doc["months"]):
        mm = doc["months"][m]
        bal += mm["pnl"]
        ws2.append([m, mm["trades"], mm["wins"], mm["losses"], mm["flat"], mm["skipped"], round(mm["pnl"], 2), round(bal, 2)])
    ws2.append([])
    ws2.append(["Start balance", doc["balance_start"]])
    ws2.append(["End balance", doc["balance_end"]])
    ws2.append(["Return %", round(100 * (doc["balance_end"] - doc["balance_start"]) / doc["balance_start"], 1)])
    # per strategy
    ws2.append([])
    ws2.append(["Strategy", "Trades", "Wins", "Losses", "P&L $", "Avg R"])
    for c in ws2[ws2.max_row]:
        c.font = BOLD
    strats = {}
    for r in doc["rows"]:
        if not r["taken"]:
            continue
        s = strats.setdefault(r["strategy"], {"n": 0, "w": 0, "l": 0, "pnl": 0.0, "r": 0.0})
        s["n"] += 1
        s["w"] += r["result"] == "target"
        s["l"] += r["result"] == "stop"
        s["pnl"] += r["pnl"]
        s["r"] += r["r"]
    for k, s in strats.items():
        ws2.append([k, s["n"], s["w"], s["l"], round(s["pnl"], 2), round(s["r"] / s["n"], 2) if s["n"] else 0])
    for i, w in enumerate([44, 13, 8, 8, 8, 10, 10, 14], 1):
        ws2.column_dimensions[get_column_letter(i)].width = w


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--sheet", nargs=2, action="append", metavar=("TITLE", "JSON"), required=True)
    ap.add_argument("--readme", help="text file whose lines go on a first README sheet")
    a = ap.parse_args(argv)
    wb = Workbook()
    wb.remove(wb.active)
    if a.readme:
        ws = wb.create_sheet("Read me")
        ws.column_dimensions["A"].width = 120
        for line in open(a.readme, encoding="utf-8").read().splitlines():
            ws.append([line])
            ws.cell(ws.max_row, 1).alignment = Alignment(wrap_text=True)
    for title, path in a.sheet:
        add_sheet(wb, title, json.load(open(path, encoding="utf-8")))
    wb.save(a.out)
    print("wrote", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

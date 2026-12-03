"""trader-signal: the card, its gates, the lot size and the result logging. All offline."""

import datetime
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from _load import load

signal = load("trader-signal", "signal")

GOLD = {"symbol": "GC=F", "side": "buy", "setup": "orb", "entry": 4120.5, "stop": 4112.0, "target": 4135.0,
        "date": "2026-12-02", "flat_by": "15:55"}
TM = {"data": {"symbol": "GC=F"}, "mc": {"p_target": 0.32, "p_stop": 0.23}, "history": {"fired": 30, "target": 14, "stop": 11},
      "verdict": "x"}
NOW = signal.parse_now("2026-12-02 10:15")


class Lots(unittest.TestCase):
    def test_gold(self):
        lots, per_lot, dist = signal.lots_for(10, 4120.5, 4112.0, signal.MT5["XAUUSD"])
        self.assertEqual((lots, per_lot, dist), (0.01, 875.0, 8.75))

    def test_eurusd(self):
        lots, per_lot, dist = signal.lots_for(10, 1.0850, 1.0835, signal.MT5["EURUSD"])
        self.assertEqual(lots, 0.06)
        self.assertEqual(per_lot, 160.0)

    def test_usdjpy_converts_the_quote(self):
        sp = signal.MT5["USDJPY"]
        lots, per_lot, _ = signal.lots_for(10, 150.0, 149.7, sp, signal.quote_rate(sp, 150.0))
        self.assertEqual(lots, 0.04)
        self.assertEqual(per_lot, 208.0)

    def test_symbol_map(self):
        self.assertEqual(signal.mt5_symbol("GC=F"), "XAUUSD")
        self.assertEqual(signal.mt5_symbol("EURUSD=X"), "EURUSD")
        self.assertEqual(signal.mt5_symbol("IAU"), "XAUUSD")
        self.assertEqual(signal.mt5_symbol("xauusd"), "XAUUSD")


class Card(unittest.TestCase):
    def test_signal(self):
        c = signal.build_card(GOLD, TM, {}, NOW, balance=1000)
        self.assertTrue(c["trade"], c["gates_failed"])
        self.assertEqual(c["symbol"], "XAUUSD")
        self.assertAlmostEqual(c["odds"], 0.582, 3)
        self.assertEqual(c["reward_risk"], 1.63)
        self.assertEqual((c["lots"], c["loss_at_stop"], c["gain_at_target"]), (0.01, 8.75, 14.25))
        self.assertEqual(c["max_loss"], 10.0)
        self.assertIn("XAUUSD  BUY 0.01 lot", signal.render(c))

    def test_odds_gate(self):
        tm = dict(TM, mc={"p_target": 0.15, "p_stop": 0.35})
        c = signal.build_card(GOLD, tm, {}, NOW, balance=1000)
        self.assertFalse(c["trade"])
        self.assertTrue(any(g.startswith("odds 30 %") for g in c["gates_failed"]))
        tm = dict(TM, mc={"p_target": 0.40, "p_stop": 0.60})     # 40 % at 1.63 R = +0.05R, under the 0.15R gate
        c = signal.build_card(GOLD, tm, {}, NOW, balance=1000)
        self.assertFalse(c["trade"])
        self.assertTrue(any("expectancy" in g for g in c["gates_failed"]))

    def test_no_odds_without_timemachine(self):
        c = signal.build_card(GOLD, None, {}, NOW, balance=1000)
        self.assertFalse(c["trade"])
        self.assertTrue(any(g.startswith("no odds") for g in c["gates_failed"]))
        c = signal.build_card(GOLD, None, {}, NOW, balance=1000, odds=0.6)
        self.assertTrue(c["trade"])

    def test_reward_risk_gate_counts_the_spread(self):
        plan = dict(GOLD, stop=4118.5, target=4123.5)        # 2.0 risk + 0.25 spread, 3.0 - 0.25 reward
        c = signal.build_card(plan, TM, {}, NOW, balance=1000)
        self.assertEqual(c["reward_risk"], 1.22)
        self.assertFalse(c["trade"])

    def test_one_a_day(self):
        c = signal.build_card(GOLD, TM, {}, NOW, balance=1000, prior_today=1)
        self.assertFalse(c["trade"])
        self.assertIn("1 signal already today", c["gates_failed"][0])

    def test_news_blackout(self):
        nfp = signal.parse_now("2026-12-04 08:50")               # first Friday of December 2026
        c = signal.build_card(dict(GOLD, date="2026-12-04"), TM, {}, nfp, balance=1000)
        self.assertFalse(c["trade"])
        self.assertTrue(any("news blackout" in g for g in c["gates_failed"]))
        later = signal.parse_now("2026-12-04 10:00")
        c = signal.build_card(dict(GOLD, date="2026-12-04"), TM, {}, later, balance=1000)
        self.assertTrue(c["trade"], c["gates_failed"])
        ev = {"events": [{"date": "2026-12-02", "time": "10:00", "name": "ISM"}]}
        c = signal.build_card(GOLD, TM, {}, NOW, balance=1000, events_doc=ev)
        self.assertFalse(c["trade"])

    def test_lot_too_small(self):
        c = signal.build_card(GOLD, TM, {}, NOW, max_loss=5)   # 0.01 lot risks 8.75
        self.assertFalse(c["trade"])
        self.assertTrue(any(g.startswith("lot size") for g in c["gates_failed"]))

    def test_sell_side(self):
        plan = {"symbol": "EURUSD=X", "side": "sell", "entry": 1.0850, "stop": 1.0865, "target": 1.0820}
        c = signal.build_card(plan, None, {}, NOW, balance=1000, odds=0.6)
        self.assertTrue(c["trade"], c["gates_failed"])
        self.assertEqual(c["direction"], "SELL (short)")
        self.assertEqual(c["lots"], 0.06)

    def test_first_friday(self):
        self.assertEqual(signal.first_friday(2026, 12), datetime.date(2026, 12, 4))
        self.assertEqual(signal.first_friday(2027, 1), datetime.date(2027, 1, 1))


class Cli(unittest.TestCase):
    def test_card_then_result(self):
        with tempfile.TemporaryDirectory() as d:
            cwd = os.getcwd()
            os.chdir(d)
            try:
                os.makedirs("trader/state")
                with open("trader/plan.json", "w") as fh:
                    json.dump(GOLD, fh)
                with open("trader/timemachine.json", "w") as fh:
                    json.dump(TM, fh)
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(signal.main(["card", "--balance", "1000", "--now", "2026-12-02 10:15"]), 0)
                    self.assertEqual(signal.main(["card", "--balance", "1000", "--now", "2026-12-02 11:15"]), 1)
                    self.assertEqual(signal.main(["result", "--loss"]), 0)
                    self.assertEqual(signal.main(["result", "--win"]), 2)       # nothing open any more
                with open("trader/state/journal.json") as fh:
                    j = json.load(fh)
                self.assertEqual(len(j["trades"]), 1)
                self.assertEqual(j["trades"][0]["net"], -8.75)
                self.assertEqual(j["trades"][0]["r"], -1.0)
                self.assertEqual(j["losses_today"], 1)
            finally:
                os.chdir(cwd)


if __name__ == "__main__":
    unittest.main()

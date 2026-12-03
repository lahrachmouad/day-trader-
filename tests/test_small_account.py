"""The $20 mode: fractional sizing with costs, the protective stop, the journal, the kill switch,
the go-live gate and the instrument resolver. All offline."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from _load import load, ROOT

size = load("trader-budget", "size")
check = load("trader-risk", "check")
journal = load("trader-journal", "journal")
instruments = load("trader-instruments", "instruments")

with open(os.path.join(ROOT, "trader-budget", "config.small.example.json")) as _fh:
    SMALL = json.load(_fh)
PLAN = {"symbol": "IAU", "side": "buy", "setup": "orb", "date": "2026-10-19", "entry_time": "10:15 AM",
        "entry": 62.30, "stop": 61.90, "target": 63.20, "flat_by": "15:55"}
TODAY = "2026-10-19"


class Sizing(unittest.TestCase):
    def test_twenty_dollars_of_iau(self):
        s = size.size_trade(PLAN, SMALL, today=TODAY)
        self.assertTrue(s["fractional"])
        self.assertEqual(s["qty"], 0.321)                       # floor(20 / 62.30, 3 dp)
        self.assertEqual(s["cost"], 20.0)
        self.assertEqual(s["bound_by"], "position cap")
        self.assertAlmostEqual(s["costs_per_share"], 0.0498, 4)   # 62.30 x 8 bps
        self.assertAlmostEqual(s["risk_per_share_net"], 0.4498, 4)
        self.assertEqual(s["max_loss"], 0.14)                    # 0.321 x 0.4498
        self.assertEqual(s["reward_risk"], 2.25)
        self.assertEqual(s["reward_risk_net"], 1.89)
        self.assertIsNone(s["refusal"])
        o = size.bracket_order(s)
        self.assertEqual(o["notional"], "20.00")
        self.assertNotIn("qty", o)
        self.assertEqual((o["type"], o["time_in_force"], o["order_class"]), ("market", "day", "simple"))
        self.assertNotIn("stop_loss_stop_price", o)
        self.assertEqual(o["plan"]["stop"], 61.90)

    def test_costs_can_refuse_a_thin_reward(self):
        plan = dict(PLAN, target=63.00)                          # 1.75 R gross, 1.45 after costs
        s = size.size_trade(plan, SMALL, today=TODAY)
        self.assertIn("after costs", s["refusal"])
        self.assertIsNone(size.bracket_order(s))
        s2 = size.size_trade(plan, dict(SMALL, spread_bps=0, slippage_bps=0), today=TODAY)
        self.assertIsNone(s2["refusal"])

    def test_max_loss_binds_when_the_stop_is_wide(self):
        plan = dict(PLAN, stop=58.00)                            # 4.30 risk a share
        s = size.size_trade(plan, SMALL, today=TODAY)
        self.assertEqual(s["bound_by"], "max loss")
        self.assertLessEqual(s["max_loss"], 1.0)
        self.assertEqual(s["qty"], 0.229)

    def test_whole_shares_unchanged(self):
        cfg = dict(SMALL, fractional=False, budget=5000, max_order_usd=4000, max_loss_per_trade_usd=50,
                   spread_bps=0, slippage_bps=0, min_reward_risk=1.0, cash_buffer_pct=10, max_position_pct=75)
        plan = dict(PLAN, symbol="TSLA", entry=364.18, stop=358.32, target=370.04)
        s = size.size_trade(plan, cfg, today=TODAY)
        self.assertEqual(s["qty"], 8)
        self.assertEqual(size.bracket_order(s)["order_class"], "bracket")

    def test_protect_order(self):
        pf = {"cash": 0, "positions": [{"ticker": "IAU", "shares": 0.321}]}
        o = size.protect_order(PLAN, pf, SMALL, TODAY)
        self.assertEqual((o["side"], o["qty"], o["type"], o["stop_price"]), ("sell", "0.321", "stop", "61.90"))
        with self.assertRaises(size.SizeError):
            size.protect_order(PLAN, {"positions": []}, SMALL, TODAY)

    def test_shares_for(self):
        self.assertEqual(size.shares_for(20, 62.30, True), 0.321)
        self.assertEqual(size.shares_for(20, 62.30, False), 0)
        self.assertEqual(size.shares_for(100, 10, True), 10.0)


class Risk(unittest.TestCase):
    def order(self):
        return size.bracket_order(size.size_trade(PLAN, SMALL, today=TODAY))

    def now(self, hhmm="10:15"):
        return check.parse_now("%s %s" % (TODAY, hhmm))

    def test_notional_order_passes_with_costs(self):
        res = check.check([self.order()], SMALL, {"cash": 20, "positions": []}, None, None, TODAY, self.now())
        r = res["results"][0]
        self.assertEqual(r["verdict"], "PASS", r)
        self.assertEqual(r["max_loss"], 0.14)
        self.assertEqual(r["reward_risk"], 1.89)
        self.assertTrue(any("size.py --protect" in w for w in r["warnings"]))
        self.assertFalse(any("advanced order" in w for w in r["warnings"]))

    def test_kill_switch_blocks_after_a_loss_today(self):
        j = {"trades": [{"date": TODAY, "symbol": "IAU", "result": "loss", "net": -0.13}]}
        res = check.check([self.order()], SMALL, {"cash": 20, "positions": []}, None, None, TODAY, self.now("11:05"), None, j)
        r = res["results"][0]
        self.assertEqual(r["verdict"], "BLOCK")
        self.assertTrue(any(x.startswith("kill switch") for x in r["reasons"]))
        j2 = {"trades": [{"date": "2026-10-16", "symbol": "IAU", "result": "loss", "net": -0.13}]}
        res = check.check([self.order()], SMALL, {"cash": 20, "positions": []}, None, None, TODAY, self.now("11:05"), None, j2)
        self.assertEqual(res["results"][0]["verdict"], "PASS")

    def test_go_live_gate(self):
        live = dict(SMALL, paper=False)
        res = check.check([self.order()], live, {"cash": 20, "positions": []}, None, None, TODAY, self.now(), None, None)
        self.assertEqual(res["results"][0]["verdict"], "BLOCK")
        self.assertTrue(any(x.startswith("go-live gate") for x in res["results"][0]["reasons"]))
        ok = {"trades": [], "go_live": {"ready": True, "rule": "25 paper trades"}}
        res = check.check([self.order()], live, {"cash": 20, "positions": []}, None, None, TODAY, self.now(), None, ok)
        self.assertEqual(res["results"][0]["verdict"], "PASS")


class Journal(unittest.TestCase):
    def test_trade_and_stats(self):
        t = journal.make_trade("iau", 0.321, 62.30, 62.90, risk=0.14, fees=0.01, date=TODAY)
        self.assertEqual((t["symbol"], t["net"], t["result"], t["r"]), ("IAU", 0.18, "win", 1.29))
        rows = [journal.make_trade("IAU", 1, 10, 11, risk=1, date="2026-10-%02d" % d) for d in range(1, 7)]
        rows += [journal.make_trade("IAU", 1, 10, 9.5, risk=1, date="2026-10-%02d" % d) for d in range(7, 11)]
        s = journal.stats(rows)
        self.assertEqual((s["trades"], s["wins"], s["losses"]), (10, 6, 4))
        self.assertEqual(s["net"], 4.0)
        self.assertEqual(s["expectancy_usd"], 0.4)
        self.assertEqual(s["expectancy_r"], 0.4)
        self.assertEqual(s["profit_factor"], 3.0)
        self.assertEqual(s["max_drawdown"], 2.0)
        self.assertEqual((s["longest_win_streak"], s["longest_loss_streak"], s["current_streak"]), (6, 4, -4))
        ok, why = journal.gate(s, {"go_live_min_trades": 25})
        self.assertFalse(ok)
        self.assertIn("wants 25", why[0])
        ok, why = journal.gate(s, {"go_live_min_trades": 10})
        self.assertTrue(ok, why)

    def test_gate_refuses_a_losing_record(self):
        rows = [journal.make_trade("IAU", 1, 10, 9.9, risk=0.1, date=TODAY) for _ in range(30)]
        ok, why = journal.gate(journal.stats(rows), {})
        self.assertFalse(ok)

    def test_round_trips_from_broker_log(self):
        state = {"orders": [
            {"at": "2026-10-19T10:16:00", "date": TODAY, "status": "filled", "symbol": "IAU", "side": "buy",
             "qty": "0.321", "price": 62.31, "stop": 61.90},
            {"at": "2026-10-19T14:02:00", "date": TODAY, "status": "filled", "symbol": "IAU", "side": "sell",
             "qty": "0.321", "price": 63.20},
        ]}
        trades = journal.round_trips(state)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["net"], 0.29)
        self.assertEqual(trades[0]["source"], "broker")
        self.assertAlmostEqual(trades[0]["risk"], 0.13, 2)

    def test_cli_log_import_stats(self):
        with tempfile.TemporaryDirectory() as d:
            cwd = os.getcwd()
            os.chdir(d)
            try:
                os.makedirs("trader/state")
                with open("trader/config.json", "w") as fh:
                    json.dump(SMALL, fh)
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(journal.main(["log", "--symbol", "IAU", "--qty", "0.321", "--entry", "62.30",
                                                   "--exit", "61.90", "--risk", "0.14", "--now", TODAY + " 11:00"]), 0)
                    with open("trader/state/journal.json") as fh:
                        doc = json.load(fh)
                    self.assertEqual(doc["losses_today"], 1)
                    self.assertFalse(doc["go_live"]["ready"])
                    self.assertEqual(journal.main(["ready"]), 1)
                    self.assertEqual(journal.main(["list", "--now", TODAY + " 11:00"]), 0)
            finally:
                os.chdir(cwd)


class Instruments(unittest.TestCase):
    def test_resolve(self):
        g = instruments.resolve("gold")
        self.assertEqual((g["analyse"], g["trade"], g["kind"]), ("XAUUSD=X", "IAU", "proxy"))
        self.assertEqual(instruments.resolve("gc=f")["analyse"], "GC=F")
        e = instruments.resolve("EUR/USD")
        self.assertEqual((e["analyse"], e["trade"]), ("EURUSD=X", "FXE"))
        self.assertEqual(instruments.resolve("IAU")["name"], "gold")
        t = instruments.resolve("tsla")
        self.assertEqual((t["analyse"], t["trade"], t["kind"]), ("TSLA", "TSLA", "direct"))
        self.assertIsNone(instruments.resolve("vix")["trade"])
        with self.assertRaises(instruments.InstrumentError):
            instruments.resolve("not a thing at all")

    def test_user_table_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "instruments.json")
            with open(p, "w") as fh:
                json.dump({"instruments": [{"name": "gold", "analyse": "GC=F", "trade": "GLD", "aliases": ["xau"]}]}, fh)
            g = instruments.resolve("xau", instruments.load_table(p))
            self.assertEqual(g["trade"], "GLD")


if __name__ == "__main__":
    unittest.main()

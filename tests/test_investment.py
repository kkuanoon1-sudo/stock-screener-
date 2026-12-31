import unittest
from datetime import date
import investment as inv
import update_data as u
from test_correctness import stock,NOW
from unittest.mock import patch
import json,subprocess

class InvestmentTests(unittest.TestCase):
    def test_missing_does_not_rank_as_high_quality(self):
        x=inv.evaluate({"s":"X","seg":"tech","roe":.4,"c":[10]*60}, {"USD":1},{},date(2026,12,31))
        self.assertLess(x["coverage"],75);self.assertFalse(x["eligible"])
        self.assertFalse(u.intelligence_ready({"seg":"tech","intelligence":x},u.DEF_RULES))

    def test_cagr_roic_currency(self):
        x=stock();x["fin"].update(opIncome=[10,20,30],taxRate=[.2,.2,.2],invested=[100,100,140])
        self.assertAlmostEqual(inv.roic(x),.2)
        self.assertAlmostEqual(inv.cagr(x,"rev"),(1.2**.5-1))
        x.update(fcur="THB",cur="USD",fcf=100,mcap=100)
        self.assertAlmostEqual(inv.fcf_yield(x,{"USD":1,"THB":.03}),.03)
        self.assertIsNone(inv.fcf_yield(x,{"USD":1}))

    def test_dividend_only_complete_years_and_split(self):
        x={"px":100,"dividendFrom":20220101,"dividends":[{"day":20230101,"amount":3},{"day":20240101,"amount":4},{"day":20250101,"amount":5},{"day":20260115,"amount":6}]}
        sums,g,stable=inv.dividend_history(x,date(2026,12,31))
        self.assertEqual(sums,[3,4,5]);self.assertTrue(stable);self.assertAlmostEqual(g,(5/3)**.5-1)
        self.assertAlmostEqual(inv.trailing_dividend_yield(x,date(2026,12,31)),.06)
        x["splitDays"]=[20250101,20260102]
        self.assertIsNone(inv.dividend_history(x,date(2026,12,31))[0])
        self.assertIsNone(inv.trailing_dividend_yield(x,date(2026,12,31)))

    def test_profiles_and_live_gating(self):
        etf={**stock(),"s":"VOO","seg":"etf"}
        self.assertIsNone(inv.evaluate(etf,{"USD":1},{},date(2026,12,31))["score"])
        self.assertFalse(u.fund_pass(etf,u.DEF_RULES,{"USD":1}))
        r={**stock(),"s":"O","seg":"reit"}
        self.assertEqual(inv.regime(r),"reit")
        self.assertFalse(u.fund_pass(r,u.DEF_RULES,{"USD":1}))
        r["verifiedMetrics"]={"affoPerShare":8,"occupancy":.98,"netDebtEbitda":4,"affoGrowth":.05}
        self.assertTrue(u.fund_pass(r,u.DEF_RULES,{"USD":1}))
        self.assertEqual(inv.regime({"s":"CPN.BK","seg":"reit","industry":"Real Estate Development"}),"company")
        self.assertFalse(u.confirm_technical(r,{**u.DEF_RULES,"confirmVolume":True}))
        r["intelligence"]={"score":80,"coverage":80,"technical":{"volumeRatio":1.4,"macd":2,"macdSignal":1}}
        self.assertTrue(u.intelligence_ready(r,u.DEF_RULES)); self.assertTrue(u.confirm_technical(r,{**u.DEF_RULES,"confirmVolume":True,"confirmMacd":True}))
        got=json.loads(subprocess.check_output(["node","tests/js_probe.js"],input=json.dumps({"stocks":[r,etf],"rules":u.DEF_RULES,"fx":{"USD":1},"now":NOW}).encode()))
        self.assertTrue(got[0]["fund"]);self.assertFalse(got[1]["fund"])

    def test_peer_median_and_volume(self):
        stocks=[{**stock(),"s":f"X{i}","fpe":p} for i,p in enumerate([10,20,30,40,50])]
        peers=inv.peer_medians(stocks);z=inv.evaluate(stocks[0],{"USD":1},peers,date(2026,12,31))
        self.assertEqual(z["peerMedian"],35);self.assertEqual(z["peerCount"],4)
        self.assertEqual(z["technical"]["volumeRatio"],1)
        self.assertEqual(sum(c["weight"] for c in z["categories"].values()),100)

if __name__=="__main__":unittest.main()

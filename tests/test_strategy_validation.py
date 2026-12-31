import unittest
from datetime import date,timedelta
from unittest.mock import patch
import strategy_validation as sv,backtest as bt,update_data as u
from test_backtest import history,LEVELS
class StrategyTests(unittest.TestCase):
    def test_disjoint_folds(self):
        fs=list(sv.folds(date(2026,12,31)))
        self.assertGreaterEqual(len(fs),3)
        for a,b,c in fs:self.assertEqual((b-a).days,365);self.assertEqual((c-b).days,182)
        self.assertTrue(all(x[2]==y[1] for x,y in zip(fs,fs[1:])))
    def test_choose_training_only(self):
        def m(r,e=.2,n=20):return {"trades":n,"symbols":100,"meanReturn":r,"meanDrawdown":.1,"earlyStopRate":e}
        train=dict(baseline=m(.02),macd=m(.05),macd_volume=m(.6,.3),two_closes=m(.9,n=2))
        self.assertEqual(sv.choose(train),"macd")
    def test_prepared_prefix_and_boundaries(self):
        h=history(420);i=300;h["c"][i]=98;h["l"][i]=97
        h["h"][i+1]=140
        with patch.object(u,"tech",side_effect=lambda s:{"last":s["c"][-1]}),patch.object(u,"status",side_effect=lambda t,r:"turn" if t["last"]==98 else "high"),patch.object(u,"levels",return_value=LEVELS):
            prepared=sv.prepare(h,u.DEF_RULES,h["d"][263])
        self.assertEqual(list(prepared["baseline"]),[h["d"][i]])
        # End immediately after signal; future next-open/target inaccessible.
        a=bt.daydate(h["d"][263]);end=bt.daydate(h["d"][i+1])
        r=sv.segment(h,a,end,u.DEF_RULES,prepared["baseline"],[],10)
        self.assertEqual(r["trades"],0);self.assertFalse(r["open"])
        end=bt.daydate(h["d"][i+2])
        r=sv.segment(h,a,end,u.DEF_RULES,prepared["baseline"],[],10)
        self.assertEqual(r["trades"],1);self.assertGreater(r["exposureSessions"],0)
    def test_summary_not_hidden_by_idle_periods(self):
        idle={"return":0.,"maxDrawdown":0.,"trades":0,"wins":0,"earlyStops":0,"exposureSessions":0,"sessions":100,"avgTrade":None,"benchmarkReturn":.05}
        hit={**idle,"return":.30,"maxDrawdown":.05,"trades":1,"wins":1,"avgTrade":.30,"exposureSessions":20}
        x=sv.summarise([idle,idle,hit])
        self.assertEqual(x["medianReturn"],0)
        self.assertAlmostEqual(x["meanReturn"],.10);self.assertAlmostEqual(x["avgTrade"],.30);self.assertEqual(x["symbolsWithTrades"],1)
        self.assertAlmostEqual(x["meanBenchmark"],.05)
    def test_no_data(self):
        r=sv.report([],{},u.DEF_RULES,date(2026,12,31));self.assertEqual(r["status"],"insufficient");self.assertEqual(r["baseline"]["symbols"],0)
if __name__=="__main__":unittest.main()

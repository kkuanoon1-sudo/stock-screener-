import unittest, subprocess, json
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
import backtest as bt
import update_data as u
from test_correctness import stock,NOW

def history(n=310):
    start_day=datetime(2025,1,1,tzinfo=timezone.utc)
    return {"d":[int((start_day+timedelta(days=i)).strftime("%Y%m%d")) for i in range(n)],
            "ts":[int((start_day+timedelta(days=i,hours=9)).timestamp()) for i in range(n)],
            "o":[100.]*n,"h":[101.]*n,"l":[99.]*n,"c":[100.]*n,"v":[1000.]*n}

LEVELS={"entry":95,"stop":90,"tp1":120,"tp2":130,"priorHigh":True}

class BacktestTests(unittest.TestCase):
    def test_no_lookahead_future_snapshot(self):
        h=history();i=295
        h["h"][i+1]=140;h["l"][i+1]=80
        sig={str(h["d"][i]):{"at":h["ts"][i+1]+1,"levels":LEVELS}}
        r=bt.simulate(h,u.DEF_RULES,start_day=h["d"][i],decisions=sig)
        self.assertEqual(r["trades"],0);self.assertFalse(r["open"]);self.assertEqual(r["return"],0)

    def test_next_open_same_bar_stop_first_and_costs(self):
        h=history();i=295
        h["h"][i+1]=140;h["l"][i+1]=80
        sig={str(h["d"][i]):{"at":h["ts"][i]+36000,"levels":LEVELS}}
        r=bt.simulate(h,u.DEF_RULES,start_day=h["d"][i],decisions=sig)
        self.assertEqual(r["trades"],1);t=r["recentTrades"][0]
        self.assertEqual(t["entryDay"],h["d"][i+1]);self.assertEqual(t["exitPrice"],90);self.assertEqual(t["reason"],"stop")
        self.assertAlmostEqual(r["return"],90*(1-bt.COST)/(100*(1+bt.COST))-1)
        self.assertGreater(r["maxDrawdown"],.10)

    def test_gap_stop_and_breakeven_next_bar(self):
        h=history();i=295
        h["h"][i+1]=125
        h["o"][i+2]=94;h["l"][i+2]=92;h["c"][i+2]=95
        sig={str(h["d"][i]):{"at":h["ts"][i]+36000,"levels":LEVELS}}
        r=bt.simulate(h,u.DEF_RULES,start_day=h["d"][i],decisions=sig)
        self.assertEqual(r["recentTrades"][0]["reason"],"gap_stop");self.assertEqual(r["recentTrades"][0]["exitPrice"],94)

    def test_skip_chasing_and_open_position_not_win(self):
        h=history();i=295;h["o"][i+1]=119;h["h"][i+1]=120
        sig={str(h["d"][i]):{"at":h["ts"][i]+36000,"levels":LEVELS}}
        r=bt.simulate(h,u.DEF_RULES,start_day=h["d"][i],decisions=sig)
        self.assertEqual(r["trades"],0);self.assertFalse(r["open"])
        h["o"][i+1]=100;h["h"][i+1]=101
        r=bt.simulate(h,u.DEF_RULES,start_day=h["d"][i],decisions=sig)
        self.assertEqual(r["trades"],0);self.assertTrue(r["open"]);self.assertIsNone(r["winRate"])

    def test_historical_replay_uses_only_prefix(self):
        h=history();h["c"][270]=98;h["l"][270]=97;h["h"][271]=135
        seen=[]
        def fake_tech(s):
            seen.append(len(s["c"]))
            return {"last":s["c"][-1]}
        with patch.object(u,"tech",side_effect=fake_tech),patch.object(u,"status",side_effect=lambda t,r:"turn" if t["last"]==98 else "high"),patch.object(u,"levels",return_value=LEVELS):
            r=bt.simulate(h,u.DEF_RULES)
        self.assertEqual(r["trades"],1);self.assertEqual(r["recentTrades"][0]["signalDay"],h["d"][270]);self.assertEqual(r["recentTrades"][0]["entryDay"],h["d"][271]);self.assertLess(min(seen),len(h["d"]))

    def test_no_history_no_fake_result_and_benchmark_missing(self):
        self.assertIsNone(bt.simulate({"d":[20250101]},u.DEF_RULES))
        self.assertIsNone(bt.benchmark_return(None,20250101,20251231))
        s=stock();r,cache=bt.report([s],{},u.DEF_RULES,{}, {},NOW)
        self.assertEqual(r["tested"],0);self.assertEqual(r["skipped"],1);self.assertEqual(r["mode"],"historical_technical_only")
        self.assertEqual(r["forward"]["closedTrades"],0)

    def test_actual_daily_bar_not_overwritten_intraday(self):
        n=300;base=datetime(2026,3,7,9,tzinfo=timezone.utc)
        ts=[(base+timedelta(days=i)).timestamp() for i in range(n)]
        now=ts[-1]+3*3600
        chart={"timestamp":ts,"meta":{"exchangeTimezoneName":"UTC","regularMarketTime":now-60,
            "regularMarketPrice":105,"currency":"USD","currentTradingPeriod":{"regular":{"end":ts[-1]+7*3600}}},
            "indicators":{"quote":[{"open":[100]*n,"high":[106]*n,"low":[98]*n,"close":[101]*n,"volume":[1000]*n}]}}
        class Y:
            def get_json(self,*a,**k):return {"chart":{"result":[chart]}}
        s=u.fetch_prices(Y(),"TEST",now)
        self.assertEqual(len(s["history"]["d"]),n-1);self.assertEqual(s["c"][-1],101);self.assertEqual(s["px"],105)
        self.assertEqual(s["history"]["ts"][-1],int(ts[-2]))

    def test_full_ui_dom_stub(self):
        import investment as inv
        s=stock()
        s["fAt"]=datetime.now(timezone.utc).date().isoformat()
        s["qAt"]=s["qCheckedAt"]=datetime.now(timezone.utc).timestamp()
        s["intelligence"]=inv.evaluate(s,{"USD":1},{},datetime.now(timezone.utc).date())
        s["history"]=history()
        r,_=bt.report([s],{},u.DEF_RULES,{}, {},NOW)
        payload={"schemaVersion":2,"source":"synthetic","builtAt":"2026-12-31 06:00",
                 "lastPriceDay":str(s["d"][-1]),"stocks":[s],"fx":{"USD":1},"alertRules":u.DEF_RULES,"backtest":r}
        result=subprocess.check_output(["node","tests/ui_smoke.js"],input=json.dumps(payload).encode())
        self.assertIn(b"DOM-stub smoke passed",result)

    def test_capture_immutable_per_rules_and_signal_day(self):
        s=stock();s["px"]=100
        t={"last":100}
        rules={**u.DEF_RULES,"intelligenceOn":False}
        archive={}
        with patch.object(u,"tech",return_value=t),patch.object(u,"status",return_value="turn"),patch.object(u,"levels",return_value=LEVELS):
            a=bt.capture_signals([s],{"USD":1},rules,archive,NOW)
            s.update(px=101,qAt=NOW+10,qCheckedAt=NOW+10)
            b=bt.capture_signals([s],{"USD":1},rules,archive,NOW+10)
        self.assertEqual(a,b);self.assertEqual(len(b["signals"]["TEST"]),1)
        sig=next(iter(b["signals"]["TEST"].values()));self.assertEqual(sig["at"],NOW);self.assertEqual(sig["observedQuote"],100)

if __name__=="__main__":unittest.main()

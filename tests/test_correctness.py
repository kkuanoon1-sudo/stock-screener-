import unittest, json, time, tempfile, subprocess, pathlib, math
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
import update_data as u

NOW = datetime(2026, 12, 31, 12, tzinfo=timezone.utc).timestamp()

def stock(c=None):
    c=c or [100.0+i*.05 for i in range(280)] + [114-i for i in range(25)] + [90+i*.8 for i in range(15)]
    d=[int((datetime.fromtimestamp(NOW,timezone.utc).date()-timedelta(days=len(c)-i)).strftime("%Y%m%d")) for i in range(len(c))]
    return {"s":"TEST","seg":"tech","cur":"USD","pcur":"USD","c":c,
            "o":c[:],"h":[x+2 for x in c],"l":[x-2 for x in c],"v":[1000]*len(c),
            "d":d,"d0":d[0],"px":c[-1],"qAt":NOW,"qCheckedAt":NOW,"quoteDay":d[-1],
            "priceSchema":2,"fundSchema":2,"fAt":"2026-12-31","roe":.2,"pm":.2,"revG":.1,"epsG":.2,
            "de":30,"cr":2,"fcf":100,"pe":15,"fpe":14,"mcap":5e9,
            "fin":{"years":[2023,2024,2025],"ni":[20,30,40],"rev":[100,110,120],"eps":[1,2,3],
                   "fcf":[10,20,30],"eq":[100,110,120],"debt":[10,10,10]}}

class Tests(unittest.TestCase):
    def test_missing_data_does_not_pass(self):
        s=stock(); self.assertTrue(u.fund_pass(s,u.DEF_RULES,{"USD":1}))
        s["fin"]["rev"]=[None]*3
        self.assertIsNone(u.hist_ok(s)); self.assertFalse(u.fund_pass(s,u.DEF_RULES,{"USD":1}))
        self.assertFalse(u.fund_pass({"mcap":5e9,"cur":"USD"},u.DEF_RULES,{"USD":1}))
        s["fin"]["rev"]=[100,110,120]; s["fin"]["ni"]=[10,None,20]
        self.assertIsNone(u.hist_ok(s))
        s["fin"]["ni"]=[10,11,12];s["fin"]["years"]=[2020,2022,2025]
        self.assertIsNone(u.hist_ok(s))
    def test_atr_and_rsi(self):
        c=[100.0]*35
        self.assertEqual(u.rsi_series(c)[-1],50)
        self.assertEqual(u.atr_wilder(c,[104]*35,[98]*35),6)
        self.assertIsNone(u.atr_wilder(c,[],[]))
        self.assertEqual(u.status(u.tech(stock(c)),u.DEF_RULES),"insufficient")
    def test_annual_retry(self):
        def series(name,vals):
            typ="annual"+name
            return {"meta":{"type":[typ]},typ:[{"asOfDate":f"202{i+2}-12-31","reportedValue":{"raw":v}} for i,v in enumerate(vals)]}
        class Yahoo:
            def get_json(self,url,**kw):
                if "type=annualTotalRevenue," in url:
                    a=[series("NetIncome",[10,20,30])]
                elif "type=annualTotalRevenue&" in url:
                    a=[series("TotalRevenue",[100,120,130])]
                elif "type=annualDilutedEPS&" in url:
                    a=[series("DilutedEPS",[1,2,3])]
                elif "type=annualOperatingIncome" in url:a=[]
                else: raise AssertionError(url)
                return {"timeseries":{"result":a}}
        x=u.fetch_annual_financials(Yahoo(),"X")
        self.assertEqual(x["rev"],[100,120,130]);self.assertEqual(x["eps"],[1,2,3]);self.assertTrue(u.hist_ok({"fin":x}))
    def test_quote_no_mutation_and_stale(self):
        s=stock(); before=s["c"][:]
        self.assertTrue(u.apply_quote(s,99,20261231,NOW+30,NOW+31))
        self.assertEqual(s["c"],before); self.assertEqual(s["px"],99)
        self.assertFalse(u.apply_quote(s,110,20261230,NOW-1,NOW+31))
        self.assertTrue(u.price_fresh(s,NOW+31));self.assertFalse(u.price_fresh(s,NOW+4*3600))
        self.assertTrue(u.fund_fresh(s,NOW));self.assertFalse(u.fund_fresh(s,NOW+4*86400))
    def test_no_fill_and_one_signal_per_day(self):
        s=stock(); t={"last":100,"sma20":95,"low20":90,"atr":2,"hi":130}
        with tempfile.TemporaryDirectory() as tmp, patch.object(u,"STATE_FILE",str(pathlib.Path(tmp)/"state.json")), patch.object(u,"tech",return_value=t),patch.object(u,"status",return_value="turn"),patch.object(u,"notify"):
            s["px"]=95.5
            st=u.run_alerts([s],{"USD":1},{**u.DEF_RULES,"intelligenceOn":False},{},NOW)
            self.assertEqual(st["active"]["TEST"]["entry"],95.5)
            self.assertEqual(st["active"]["TEST"]["trigger"],95)
            self.assertTrue(st["active"]["TEST"]["simulated"])
            s.update(px=80,qAt=NOW+60,qCheckedAt=NOW+60)
            st=u.run_alerts([s],{"USD":1},{**u.DEF_RULES,"intelligenceOn":False},{},NOW+60)
            self.assertFalse(st["active"])
            s.update(px=95.5,qAt=NOW+120,qCheckedAt=NOW+120)
            self.assertFalse(u.run_alerts([s],{"USD":1},{**u.DEF_RULES,"intelligenceOn":False},{},NOW+120)["active"])
    def test_rule_validation(self):
        r=u.normalize_rules({"rr":-2,"rsiLow":95,"rsiTurn":20,"strict":False,"minBounce":30,"maxBounce":3})
        for k in ("rr","rsiLow","rsiTurn","strict","minBounce","maxBounce"):self.assertEqual(r[k],u.DEF_RULES[k])
    def test_js_python_parity(self):
        s=stock(); cases=[s, {**s,"seg":"crypto"}, {**s,"h":[]}, {**s,"fin":{"years":[2020],"ni":[1],"rev":[1]}}, stock([100.]*280)]
        inp={"stocks":cases,"rules":u.DEF_RULES,"fx":{"USD":1},"now":NOW}
        got=json.loads(subprocess.check_output(["node","tests/js_probe.js"],input=json.dumps(inp).encode()))
        for x,j in zip(cases,got):
            t=u.tech(x);st=u.status(t,u.DEF_RULES);lv=u.levels(t,st,u.DEF_RULES);rr=u.actual_rr(lv,x["px"])
            self.assertEqual(st,j["st"]);self.assertEqual(u.hist_ok(x),j["hist"])
            self.assertEqual(u.fund_pass(x,u.DEF_RULES,{"USD":1}) and u.fund_fresh(x,NOW) and x["seg"]!="crypto",j["fund"])
            if rr is None:self.assertIsNone(j["rr"])
            else:self.assertAlmostEqual(rr,j["rr"],places=9)
            for k,v in lv.items():
                if isinstance(v,bool):self.assertEqual(v,j["lv"][k])
                else:self.assertAlmostEqual(v,j["lv"][k],places=9)

if __name__=="__main__":unittest.main()

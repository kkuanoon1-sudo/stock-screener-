import unittest,subprocess,json,copy
from datetime import datetime,timezone
from unittest.mock import patch
import update_data as u,backtest as bt
from test_correctness import stock,NOW
class LongTermTests(unittest.TestCase):
    def s(self):
        s=stock();s.update(px=100,filingAudit={"status":"verified"},intelligence={"score":90,"coverage":95},
            valuation={"version":1,"status":"verified_basis","currency":"USD","asOf":datetime.fromtimestamp(NOW,timezone.utc).date().isoformat(),"entryMax":105})
        return s
    def test_independent_from_technical_and_rr(self):
        s=self.s()
        with patch.object(u,"fund_pass",return_value=True):self.assertEqual(u.long_term_status(s,u.DEF_RULES,{"USD":1},NOW),"candidate")
        s["px"]=110
        with patch.object(u,"fund_pass",return_value=True):self.assertEqual(u.long_term_status(s,u.DEF_RULES,{"USD":1},NOW),"watch")
    def test_unverified_stale_conflict(self):
        s=self.s();s["valuation"]["status"]="provisional"
        with patch.object(u,"fund_pass",return_value=True):self.assertEqual(u.long_term_status(s,u.DEF_RULES,{"USD":1},NOW),"unverified_value")
        s=self.s();self.assertEqual(u.long_term_status(s,u.DEF_RULES,{"USD":1},NOW+4*3600),"stale")
        s["filingAudit"]["status"]="conflict";self.assertEqual(u.long_term_status(s,u.DEF_RULES,{"USD":1},NOW),"conflict")
    def test_opt_in_dedup_and_old_hash(self):
        s=self.s();r={**u.DEF_RULES,"longTermAlerts":True};old={k:v for k,v in r.items() if k not in ("longTermAlerts","minLongCoverage","minLongScore")}
        self.assertEqual(bt.rules_key(old),bt.rules_key(r))
        with patch.object(u,"fund_pass",return_value=True):
            prior,events=u.long_term_events([s],u.DEF_RULES,{"USD":1},{},NOW);self.assertFalse(events)
            prior,events=u.long_term_events([s],r,{"USD":1},prior,NOW);self.assertEqual(len(events),1)
            prior,events=u.long_term_events([s],r,{"USD":1},prior,NOW+10);self.assertFalse(events)
            s["px"]=110;prior,events=u.long_term_events([s],r,{"USD":1},prior,NOW+20);self.assertFalse(events)
            s["px"]=100;prior,events=u.long_term_events([s],r,{"USD":1},prior,NOW+30);self.assertFalse(events)
    def test_js_parity(self):
        s=self.s();b=copy.deepcopy(s);b["valuation"]["status"]="provisional";c=copy.deepcopy(s);c["filingAudit"]["status"]="conflict"
        # Use identical fixture+rules with all real checks; synthetic company data may fail quality.
        x={"stocks":[s,b,c],"rules":u.DEF_RULES,"fx":{"USD":1},"now":NOW}
        out=json.loads(subprocess.check_output(["node","tests/js_probe.js"],input=json.dumps(x).encode()))
        self.assertEqual([z["longTerm"] for z in out],[u.long_term_status(q,u.DEF_RULES,x["fx"],NOW) for q in x["stocks"]])
    def test_long_term_view(self):
        s=self.s();now=datetime.now(timezone.utc)
        s["qAt"]=s["qCheckedAt"]=now.timestamp();s["fAt"]=now.date().isoformat();s["valuation"]["asOf"]=now.date().isoformat()
        payload={"schemaVersion":2,"source":"synthetic","builtAt":now.isoformat(),"lastPriceDay":str(s["d"][-1]),"stocks":[s],"fx":{"USD":1},"alertRules":u.DEF_RULES,"expectLong":True}
        result=subprocess.check_output(["node","tests/ui_smoke.js"],input=json.dumps(payload).encode())
        self.assertIn(b"DOM-stub smoke passed",result)
if __name__=="__main__":unittest.main()

import json,unittest,copy
from datetime import date
from pathlib import Path
import filing_audit as f, update_data as u
D=date(2026,12,31)
REC=json.loads(Path("verified_filings.json").read_text())
class FilingTests(unittest.TestCase):
    def s(self,sym="NVDA"):
        return {"s":sym,"seg":"semi","fcur":"USD","cur":"USD","pcur":"USD","fin":{"periods":["2023-01-31","2024-01-31","2025-01-31","2026-01-31"],"years":[2023,2024,2025,2026],"rev":[26974000000,60922000000,130497000000,215938000000],"eps":[None]*4}}
    def test_real_fiscal_dates(self):
        s=self.s();a=f.audit(s,REC,D);self.assertEqual(a["status"],"verified");self.assertEqual(s["fin"]["eps"],[None,1.19,2.94,4.9])
    def test_conflict_blocks(self):
        s=self.s();s["fin"]["rev"][-1]=1;s["filingAudit"]=f.audit(s,REC,D)
        self.assertEqual(s["filingAudit"]["status"],"conflict");self.assertEqual(s["fin"]["eps"],[None]*4);self.assertFalse(u.fund_pass(s,u.DEF_RULES,{"USD":1}))
    def test_future_wrong_currency_split(self):
        s=self.s();self.assertEqual(f.audit(s,REC,date(2026,1,30))["status"],"unverified")
        s["pcur"]="THB";self.assertEqual(f.audit(s,REC,D)["status"],"unverified")
        s["pcur"]="USD";s["splitDays"]=[20260301];self.assertEqual(f.audit(s,REC,D)["status"],"unverified")
    def test_mismatch_eps_and_unmatched(self):
        s=self.s();s["fin"]["eps"][-1]=49;self.assertEqual(f.audit(s,REC,D)["status"],"conflict")
        s=self.s();s["fin"]["periods"][-1]="2026-02-01";self.assertEqual(f.audit(s,REC,D)["status"],"partial")
    def test_sec_same_filing_and_annual(self):
        def facts(unit,values):
            rows=[{"start":f"{y-1}-07-01","end":f"{y}-06-30","val":v,"filed":"2026-07-29","form":"10-K","accn":"0000789019-26-000001"} for y,v in zip((2024,2025,2026),values)]
            rows.append({**rows[-1],"start":"2026-04-01","val":999})
            rows.append({**rows[-1],"form":"10-Q","filed":"2026-12-31"})
            return {"units":{unit:rows}}
        p={"cik":789019,"facts":{"us-gaap":{"EarningsPerShareDiluted":facts("USD/shares",[11.8,13.64,17.95]),"Revenues":facts("USD",[245122e6,281724e6,331839e6])}}}
        r=f.extract_companyfacts(p,789019,D);self.assertEqual([x["eps"] for x in r["rows"]],[11.8,13.64,17.95]);self.assertIsNone(f.extract_companyfacts(p,1,D))
        self.assertIsNone(f.extract_companyfacts(p,789019,date(2026,7,1)))
if __name__=="__main__":unittest.main()

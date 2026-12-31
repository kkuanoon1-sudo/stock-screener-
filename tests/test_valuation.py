import unittest,copy
from datetime import date
import valuation as v
class ValuationTests(unittest.TestCase):
    def s(self):
        return {"s":"TEST","seg":"tech","cur":"USD","fcur":"USD","pcur":"USD","px":100,"pe":20,"fin":{"years":[2024,2025,2026],"periods":["2024-06-30","2025-06-30","2026-06-30"],"eps":[4,5,6],"rev":[100,110,121]},"filingAudit":{"status":"verified","source":"https://example.com"},"intelligence":{"dividendYield":.01}}
    def groups(self,s):return {v.comparable_key(s):[(x,20) for x in ("A","B","C","D")]}
    def test_discount_terminal_formula(self):
        s=self.s();r=v.estimate(s,self.groups(s),date(2026,12,31))
        self.assertEqual(r["status"],"verified_basis")
        self.assertAlmostEqual(r["mid"],v.pv(6,.10,20,.10,1))
        self.assertLess(r["low"],r["mid"]);self.assertLess(r["mid"],r["high"])
        self.assertAlmostEqual(r["entryMax"],.8*r["mid"])
        self.assertTrue(r["dividendIncluded"])
    def test_preliminary_and_no_invented_values(self):
        s=self.s();s["filingAudit"]={};s["trailingEps"]=6;s["epsG"]=.1;s["revG"]=.2;s["intelligence"]={}
        r=v.estimate(s,self.groups(s),date(2026,12,31));self.assertEqual(r["status"],"provisional");self.assertFalse(r["dividendIncluded"])
        s["trailingEps"]=None;self.assertEqual(v.estimate(s,self.groups(s),date(2026,12,31))["status"],"unavailable")
    def test_conflict_currency_and_peers(self):
        s=self.s();self.assertEqual(v.estimate(s,{},date(2026,12,31))["reason"],"insufficient_comparable_peers")
        s["pcur"]="THB";self.assertEqual(v.estimate(s,self.groups(s),date(2026,12,31))["status"],"unavailable")
        s["filingAudit"]["status"]="conflict";self.assertEqual(v.estimate(s,self.groups(s),date(2026,12,31))["reason"],"filing_conflict")
    def test_bank_and_reit(self):
        s=self.s();s.update(seg="bank",pb=1.2,bookValue=50,roe=.12,payout=.4)
        r=v.estimate(s,self.groups(s),date(2026,12,31));self.assertEqual(r["basis"],"P/B");self.assertEqual(r["status"],"provisional")
        s.update(seg="reit",industry="REIT - Retail",verifiedMetrics={"affoPerShare":4,"affoGrowth":.03,"source":"https://example.com"});r=v.estimate(s,self.groups(s),date(2026,12,31));self.assertEqual(r["basis"],"P/AFFO")
        s.update(seg="etf");self.assertEqual(v.estimate(s,{},date(2026,12,31))["status"],"unavailable")
if __name__=="__main__":unittest.main()

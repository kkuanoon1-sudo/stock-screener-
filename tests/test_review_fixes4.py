import unittest
from datetime import date
import valuation as v


class ReviewFixes4(unittest.TestCase):
    def stock(self):
        return {"s": "TEST", "seg": "health", "cur": "USD", "fcur": "USD", "pcur": "USD", "px": 100, "pe": 20,
                "trailingEps": 6, "epsG": -.96, "revG": .05, "filingAudit": {}, "intelligence": {},
                "fin": {"years": [2024, 2025, 2026], "periods": ["2024-12-31", "2025-12-31", "2026-12-31"],
                        "eps": [5, 5.5, 6], "rev": [100, 105, 110]}}

    def groups(self, s):
        return {v.comparable_key(s): [(x, 20) for x in ("A", "B", "C", "D")]}

    def test_provisional_growth_uses_annual_history_not_one_quarter(self):
        s = self.stock()
        r = v.estimate(s, self.groups(s), date(2026, 12, 31))
        self.assertEqual(r["status"], "provisional")
        self.assertAlmostEqual(r["growthInput"], (110 / 100) ** .5 - 1)

    def test_net_income_growth_when_annual_eps_missing(self):
        s = self.stock(); s["fin"]["eps"] = [None, None, None]; s["fin"]["ni"] = [50, 55, 60.5]
        r = v.estimate(s, self.groups(s), date(2026, 12, 31))
        self.assertAlmostEqual(r["growthInput"], (110 / 100) ** .5 - 1)

    def test_no_annual_history_no_estimate(self):
        s = self.stock(); s["fin"] = {"years": [], "eps": [], "rev": []}
        self.assertEqual(v.estimate(s, self.groups(s), date(2026, 12, 31))["reason"], "missing_growth_basis")


if __name__ == "__main__":
    unittest.main()

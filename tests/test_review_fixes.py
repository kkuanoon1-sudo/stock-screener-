import unittest, json, tempfile, pathlib
from unittest.mock import patch
import update_data as u
from test_correctness import stock, NOW


class ReviewFixes(unittest.TestCase):
    def test_turn_survives_small_rsi_pullback(self):
        t = {"atr": 1, "n": 300, "slope": .01, "dd": -.2, "bounce": .06, "rsi": 46, "rsi3": 50,
             "rsiMin": 25, "last": 101, "sma20": 100}
        self.assertEqual(u.status(t, u.DEF_RULES), "turn")
        self.assertEqual(u.status({**t, "rsi": 38}, u.DEF_RULES), "fall")   # below rsiTurn, not rising

    def test_stale_bars_are_not_fresh(self):
        s = stock()
        self.assertTrue(u.price_fresh(s, NOW))
        s["d"] = s["d"][:-10] + [s["d"][-11]] * 0  # keep only older bars
        s["c"] = s["c"][:-10]
        self.assertFalse(u.price_fresh(s, NOW))

    def test_browser_payload_has_no_server_only_arrays(self):
        s = stock(); s["d0"] = s["d"][0]; s["dg"] = u.gaps([str(x) for x in s["d"]]); s["history"] = {"d": []}
        with tempfile.TemporaryDirectory() as tmp, patch.object(u, "DATA_DIR", tmp), patch.object(u, "COPY_TO_ICLOUD", False):
            u.write_outputs([s], {"USD": 1}, None, quiet=True, rules=u.DEF_RULES)
            out = json.loads((pathlib.Path(tmp) / "stocks.json").read_text())["stocks"][0]
        for k in ("history", "o", "v", "d", "dividends"):
            self.assertNotIn(k, out)
        for k in ("c", "h", "l", "d0", "dg"):
            self.assertIn(k, out)


if __name__ == "__main__":
    unittest.main()

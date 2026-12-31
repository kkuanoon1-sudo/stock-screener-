"""Print the raw tail of Yahoo daily charts for symbols that looked wrong."""
import sys, json, time, datetime as dt
sys.path.insert(0, sys.argv[1])
import update_data as u
yf = u.Yahoo() if hasattr(u, "Yahoo") else None
for sym in ("BTC-USD", "ETH-USD", "^SET.BK", "^SET50.BK", "TDEX.BK", "BANPU.BK", "MSGS"):
    try:
        js = yf.get_json(f"{u.Q1}/v8/finance/chart/{sym}?range=5y&interval=1d&includePrePost=false")
        r = js["chart"]["result"][0]; q = r["indicators"]["quote"][0]; ts = r.get("timestamp") or []
        m = r["meta"]
        print("##", sym, "tz", m.get("exchangeTimezoneName"), "n", len(ts), "regTime",
              dt.datetime.fromtimestamp(m.get("regularMarketTime") or 0, dt.timezone.utc).isoformat(),
              "period", json.dumps((m.get("currentTradingPeriod") or {}).get("regular")))
        nulls = {k: sum(1 for x in (q.get(k) or []) if x is None) for k in ("open", "high", "low", "close", "volume")}
        print("   nulls", nulls, "lens", {k: len(q.get(k) or []) for k in q})
        for i in range(max(0, len(ts) - 4), len(ts)):
            print("  ", dt.datetime.fromtimestamp(ts[i], dt.timezone.utc).isoformat(),
                  [q.get(k, [None] * len(ts))[i] for k in ("open", "high", "low", "close", "volume")])
    except Exception as e:
        print("##", sym, "ERROR", repr(e)[:200])

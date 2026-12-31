#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
อัปเดตข้อมูลหุ้นสำหรับแอปคัดหุ้น (Stock Screener)

ดึงข้อมูลจาก Yahoo Finance บนเครื่อง Mac ของคุณเอง แล้วเขียนไฟล์
  data/data.js      ให้หน้าเว็บ index.html อ่าน (เปิดจากเครื่องได้เลย)
  data/stocks.json  ไฟล์เดียวกันแบบ JSON สำหรับเปิดบนมือถือ

ใช้แค่ Python 3 ที่มากับเครื่อง ไม่ต้องติดตั้งอะไรเพิ่ม
วิธีใช้:  python3 update_data.py            (ราคาใหม่ทุกครั้ง พื้นฐานใหม่ถ้าเก่ากว่า 3 วัน)
          python3 update_data.py --full     (ดึงพื้นฐานใหม่ทั้งหมด)
          python3 update_data.py AAPL 7203.T (ดึงเฉพาะหุ้นที่ระบุ แล้วรวมกับของเดิม)

ข้อมูลจาก Yahoo Finance ใช้เพื่อการศึกษาส่วนตัวเท่านั้น ไม่ใช่คำแนะนำการลงทุน
"""
import json, os, sys, time, ssl, shutil, threading, random, math
import urllib.request, urllib.parse, urllib.error, http.cookiejar
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import investment as inv
import backtest as bt
import filing_audit as faudit
import strategy_validation as sv
import valuation as val

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
TICKERS_FILE = os.path.join(HERE, "tickers.txt")

# ---- ตั้งค่า ----
FUND_MAX_AGE_DAYS = 3        # ข้อมูลพื้นฐานเก่ากว่านี้จะดึงใหม่
PRICE_DAYS_KEEP = 400        # เก็บราคาย้อนหลังกี่วันทำการ
DATA_SCHEMA = 2
MAX_QUOTE_AGE_HOURS = 96
MAX_CHECK_AGE_HOURS = 3
WORKERS = 3                  # ดึงพร้อมกันกี่ตัว (มากไป Yahoo จะบล็อกชั่วคราว)
COPY_TO_ICLOUD = True        # คัดลอก stocks.json ไป iCloud Drive/StockScreener เพื่อเปิดบนมือถือ

# ที่อยู่ของ Yahoo (เปลี่ยนได้ด้วยตัวแปรสภาพแวดล้อม ใช้ตอนทดสอบเท่านั้น)
FC_URL = os.environ.get("YF_FC_URL", "https://fc.yahoo.com")
Q1 = os.environ.get("YF_Q1", "https://query1.finance.yahoo.com")
Q2 = os.environ.get("YF_Q2", "https://query2.finance.yahoo.com")
HOME_URL = os.environ.get("YF_HOME", "https://finance.yahoo.com")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

SEG_KEYS = ["tech", "semi", "bank", "fin", "health", "staples", "discr",
            "comm", "energy", "indus", "util", "mat", "reit", "crypto", "etf"]
CRYPTO_NAMES = {"BTC-USD": "Bitcoin", "ETH-USD": "Ethereum"}


def is_crypto_sym(sym):
    return sym.endswith("-USD") or sym.endswith("-USDT")

# ---------------------------------------------------------------- network
def make_ssl_context():
    ctx = ssl.create_default_context()
    try:
        import certifi  # มีในบางเครื่อง
        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass
    return ctx


class Yahoo:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.ctx = make_ssl_context()
        handlers = [urllib.request.HTTPCookieProcessor(self.jar)]
        if self.ctx is not None:
            handlers.append(urllib.request.HTTPSHandler(context=self.ctx))
        self.opener = urllib.request.build_opener(*handlers)
        self.crumb = None
        self.lock = threading.Lock()
        self.pause_until = 0.0
        # ถ้ามี curl_cffi (ใช้บน GitHub) จะเชื่อมต่อแบบเดียวกับเบราว์เซอร์ Chrome ซึ่ง Yahoo บล็อกน้อยกว่า
        self.cs = None
        try:
            from curl_cffi import requests as creq
            self.cs = creq.Session(impersonate="chrome")
        except Exception:
            self.cs = None

    def _get(self, url, timeout=25):
        if self.cs is not None:
            r = self.cs.get(url, timeout=timeout, allow_redirects=True)
            if r.status_code >= 400:
                import io
                raise urllib.error.HTTPError(url, r.status_code, str(r.reason), None, io.BytesIO(r.content))
            return r.status_code, r.content
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9"})
        with self.opener.open(req, timeout=timeout) as r:
            return r.status, r.read()

    def get_crumb(self, force=False):
        with self.lock:
            if self.crumb and not force:
                return self.crumb
            # ขั้นที่ 1: รับคุกกี้
            for u in (FC_URL, HOME_URL):
                try:
                    self._get(u)
                except urllib.error.HTTPError:
                    pass  # fc.yahoo.com มักตอบ 404 แต่ให้คุกกี้มาแล้ว
                except Exception:
                    pass
                # ขั้นที่ 2: ขอ crumb
                for base in (Q1, Q2):
                    try:
                        st, body = self._get(base + "/v1/test/getcrumb")
                        c = body.decode("utf-8", "ignore").strip()
                        if c and "<" not in c and len(c) < 50:
                            self.crumb = c
                            return c
                    except Exception:
                        continue
            return None

    def get_json(self, url, need_crumb=False, tries=4):
        last = None
        for i in range(tries):
            wait = self.pause_until - time.time()
            if wait > 0:
                time.sleep(wait)
            u = url
            if need_crumb:
                c = self.get_crumb()
                if c:
                    u += ("&" if "?" in u else "?") + "crumb=" + urllib.parse.quote(c)
            try:
                st, body = self._get(u)
                return json.loads(body.decode("utf-8"))
            except urllib.error.HTTPError as e:
                last = e
                if e.code == 401 and need_crumb:
                    self.get_crumb(force=True)
                    continue
                if e.code == 404:
                    try:
                        return json.loads(e.read().decode("utf-8"))
                    except Exception:
                        return None
                if e.code in (429, 500, 502, 503, 504):
                    with self.lock:
                        self.pause_until = max(self.pause_until, time.time() + 5 * (i + 1))
                    continue
                raise
            except ssl.SSLError as e:
                raise SSLProblem(str(e))
            except urllib.error.URLError as e:
                if isinstance(getattr(e, "reason", None), ssl.SSLError) or "CERTIFICATE" in str(e):
                    raise SSLProblem(str(e))
                last = e
                time.sleep(2 * (i + 1))
            except Exception as e:
                last = e
                time.sleep(1 + i)
        raise RuntimeError(str(last))


class SSLProblem(Exception):
    pass

# ---------------------------------------------------------------- helpers
def raw(d, *keys):
    """อ่านค่า raw ใน dict ของ Yahoo"""
    for k in keys:
        v = (d or {}).get(k)
        if isinstance(v, dict):
            v = v.get("raw")
        if finite(v):
            return v
    return None


def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def sig(x, n=5):
    if not finite(x):
        return None
    if x == 0:
        return 0
    from math import log10, floor
    return round(x, max(0, n - 1 - int(floor(log10(abs(x))))))


def read_tickers(path):
    out = []
    seen = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split("|")]
            sym = parts[0].upper().replace(" ", "")
            seg = parts[1].lower() if len(parts) > 1 and parts[1] else ""
            if seg not in SEG_KEYS:
                seg = ""
            if sym and sym not in seen:
                seen.add(sym)
                out.append((sym, seg))
    return out


def guess_segment(sector, industry):
    s = (sector or "").lower()
    ind = (industry or "").lower()
    if "semiconductor" in ind:
        return "semi"
    if "bank" in ind:
        return "bank"
    if s == "technology":
        return "tech"
    if s == "financial services":
        return "fin"
    if s == "healthcare":
        return "health"
    if s == "consumer defensive":
        return "staples"
    if s == "consumer cyclical":
        return "discr"
    if s == "communication services":
        return "comm"
    if s == "energy":
        return "energy"
    if s == "industrials":
        return "indus"
    if s == "utilities":
        return "util"
    if s == "basic materials":
        return "mat"
    if s == "real estate":
        return "reit"
    return "indus" if not s else "fin" if "financ" in s else "tech"


def load_cache(sym):
    p = os.path.join(CACHE_DIR, sym.replace("/", "_") + ".json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_cache(sym, rec):
    os.makedirs(CACHE_DIR, exist_ok=True)
    p = os.path.join(CACHE_DIR, sym.replace("/", "_") + ".json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)
    os.replace(tmp, p)

# ---------------------------------------------------------------- fetchers
QS_MODULES = "price,summaryDetail,defaultKeyStatistics,financialData,assetProfile"
TS_FIELDS = ["TotalRevenue", "NetIncome", "NetIncomeCommonStockholders",
             "FreeCashFlow", "OperatingCashFlow", "StockholdersEquity",
             "TotalDebt", "DilutedEPS"]
TS_EXTRA = ["OperatingIncome", "TaxRateForCalcs", "InvestedCapital", "RepurchaseOfCapitalStock", "IssuanceOfCapitalStock"]
INTEL_SCHEMA = 2


def fetch_annual_financials(yf, sym):
    """Yahoo annual timeseries can omit fields in a batch. Retry missing critical
    series individually, then use annual income statements only for missing >actual< values."""
    q = urllib.parse.quote(sym)
    now = int(time.time())
    p1 = now - 6 * 366 * 86400
    series = {}

    def parse(payload):
        for item in (((payload or {}).get("timeseries") or {}).get("result") or []):
            for typ in ((item.get("meta") or {}).get("type") or []):
                if not isinstance(typ, str) or not typ.startswith("annual"):
                    continue
                rows = series.setdefault(typ[6:], {})
                for row in item.get(typ) or []:
                    if not isinstance(row, dict):
                        continue
                    date = row.get("asOfDate") or ""
                    val = raw(row, "reportedValue")
                    if len(date) == 10 and date[:4].isdigit() and finite(val):
                        rows[date] = val

    def request(fields):
        types = ",".join("annual" + f for f in fields)
        url = (f"{Q2}/ws/fundamentals-timeseries/v1/finance/timeseries/{q}"
               f"?symbol={q}&type={types}&period1={p1}&period2={now}")
        try:
            parse(yf.get_json(url, need_crumb=True))
        except SSLProblem:
            raise
        except Exception as e:
            print(f"  {sym}: annual {','.join(fields)}: {str(e)[:100]}")

    request(TS_FIELDS)
    request(TS_EXTRA)
    for field in ("TotalRevenue", "DilutedEPS"):
        if len(series.get(field, {})) < 3:
            request([field])
    if len(series.get("TotalRevenue", {})) < 3 or len(series.get("DilutedEPS", {})) < 3:
        try:
            payload = yf.get_json(f"{Q2}/v10/finance/quoteSummary/{q}?modules=incomeStatementHistory&formatted=false",
                                  need_crumb=True)
            result = (((payload or {}).get("quoteSummary") or {}).get("result") or [{}])[0]
            for row in ((result.get("incomeStatementHistory") or {}).get("incomeStatementHistory") or []):
                end = raw(row, "endDate")
                if end is None:
                    continue
                date = datetime.fromtimestamp(end, timezone.utc).date().isoformat()
                for field, key in (("TotalRevenue", "totalRevenue"), ("DilutedEPS", "dilutedEPS")):
                    val = raw(row, key)
                    if finite(val):
                        series.setdefault(field, {}).setdefault(date, val)
        except SSLProblem:
            raise
        except Exception as e:
            print(f"  {sym}: annual statement fallback: {str(e)[:100]}")
    # Exact fiscal period matching prevents joining unlike fiscal years.
    dates = sorted({d for rows in series.values() for d in rows})[-5:]

    def col(name, alt=None):
        rows = series.get(name) or {}
        fallback = series.get(alt) or {}
        return [sig(rows.get(d, fallback.get(d))) for d in dates]

    return {"years": [int(d[:4]) for d in dates], "periods": dates,
            "rev": col("TotalRevenue"), "ni": col("NetIncome", "NetIncomeCommonStockholders"),
            "fcf": col("FreeCashFlow"), "ocf": col("OperatingCashFlow"),
            "eq": col("StockholdersEquity"), "debt": col("TotalDebt"), "eps": col("DilutedEPS"),
            "opIncome": col("OperatingIncome"), "taxRate": col("TaxRateForCalcs"),
            "invested": col("InvestedCapital"), "repurchases": col("RepurchaseOfCapitalStock"), "issuance": col("IssuanceOfCapitalStock")}


def fetch_fundamentals(yf, sym):
    q = urllib.parse.quote(sym)
    js = yf.get_json(f"{Q2}/v10/finance/quoteSummary/{q}?modules={QS_MODULES}"
                     f"&corsDomain=finance.yahoo.com&formatted=false", need_crumb=True)
    res = (((js or {}).get("quoteSummary") or {}).get("result") or [None])[0]
    if not res:
        err = ((js or {}).get("quoteSummary") or {}).get("error") or {}
        raise RuntimeError(err.get("description") or "ไม่พบข้อมูล")
    pr = res.get("price") or {}
    sd = res.get("summaryDetail") or {}
    ks = res.get("defaultKeyStatistics") or {}
    fd = res.get("financialData") or {}
    ap = res.get("assetProfile") or {}
    f = {
        "quoteType": pr.get("quoteType") or "",
        "n": pr.get("longName") or pr.get("shortName") or sym,
        "ex": pr.get("exchangeName") or "",
        "cur": pr.get("currency") or sd.get("currency") or "",
        "fcur": fd.get("financialCurrency") or "",
        "sector": ap.get("sector") or "",
        "industry": ap.get("industry") or "",
        "country": ap.get("country") or "",
        "mcap": raw(pr, "marketCap") or raw(sd, "marketCap"),
        "pe": raw(sd, "trailingPE"),
        "trailingEps": raw(ks, "trailingEps"),
        "bookValue": raw(ks, "bookValue"),
        "fpe": raw(sd, "forwardPE") or raw(ks, "forwardPE"),
        "pb": raw(ks, "priceToBook"),
        "ps": raw(sd, "priceToSalesTrailing12Months"),
        "peg": raw(ks, "pegRatio", "trailingPegRatio"),
        "evEbitda": raw(ks, "enterpriseToEbitda"),
        "dy": raw(sd, "dividendYield", "trailingAnnualDividendYield"),
        "payout": raw(sd, "payoutRatio"),
        "roe": raw(fd, "returnOnEquity"),
        "roa": raw(fd, "returnOnAssets"),
        "pm": raw(fd, "profitMargins") or raw(ks, "profitMargins"),
        "om": raw(fd, "operatingMargins"),
        "gm": raw(fd, "grossMargins"),
        "revG": raw(fd, "revenueGrowth"),
        "epsG": raw(fd, "earningsGrowth"),
        "de": raw(fd, "debtToEquity"),
        "cr": raw(fd, "currentRatio"),
        "fcf": raw(fd, "freeCashflow"),
        "cash": raw(fd, "totalCash"),
        "debt": raw(fd, "totalDebt"),
        "rev": raw(fd, "totalRevenue"),
        "tgt": raw(fd, "targetMeanPrice"),
        "rec": raw(fd, "recommendationMean"),
        "nAn": raw(fd, "numberOfAnalystOpinions"),
        "beta": raw(sd, "beta"),
    }
    f["fin"] = fetch_annual_financials(yf, sym)
    f["fundSchema"] = DATA_SCHEMA
    f["intelSchema"] = INTEL_SCHEMA
    for k, v in list(f.items()):
        if isinstance(v, float):
            f[k] = sig(v)
    f["fAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return f


def exchange_day(epoch, meta):
    try:
        if not meta.get("exchangeTimezoneName"):
            raise ValueError("missing exchange timezone")
        return datetime.fromtimestamp(epoch, ZoneInfo(meta["exchangeTimezoneName"])).strftime("%Y%m%d")
    except Exception:
        return datetime.fromtimestamp(epoch + (meta.get("gmtoffset") or 0), timezone.utc).strftime("%Y%m%d")


def fetch_prices(yf, sym, now=None):
    now = time.time() if now is None else now
    q = urllib.parse.quote(sym)
    js = yf.get_json(f"{Q1}/v8/finance/chart/{q}?range=5y&interval=1d&includePrePost=false&events=div%2Csplit")
    res = (((js or {}).get("chart") or {}).get("result") or [None])[0]
    if not res:
        err = ((js or {}).get("chart") or {}).get("error") or {}
        raise RuntimeError(err.get("description") or "ไม่พบราคา")
    ts = res.get("timestamp") or []
    quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    meta = res.get("meta") or {}
    today = exchange_day(now, meta)
    regular_end = ((meta.get("currentTradingPeriod") or {}).get("regular") or {}).get("end")
    bars, starts = {}, {}
    for i, t in enumerate(ts):
        if not finite(t) or t > now:
            continue
        day = exchange_day(t, meta)
        # Never use a still-open daily bar; if the current session end is unknown,
        # be conservative and wait for the next exchange date.
        if day >= today and (is_crypto_sym(sym) or not finite(regular_end) or exchange_day(regular_end, meta) != today or now < regular_end):
            continue
        row = []
        for k in ("open", "high", "low", "close", "volume"):
            arr = quote.get(k) or []
            row.append(arr[i] if i < len(arr) else None)
        o, h, l, c, v = row
        if not all(finite(x) and x > 0 for x in (o, h, l, c)) or h < max(o, c, l) or l > min(o, c):
            continue
        bars[day] = (o, h, l, c, v if finite(v) and v >= 0 else None)
        starts[day] = int(t)
    all_days = sorted(bars)
    d = all_days[-PRICE_DAYS_KEEP:]
    if len(d) < 30:
        raise RuntimeError("ราคาปิด OHLC ย้อนหลังน้อยเกินไป")
    cols = list(zip(*(bars[day] for day in d)))
    qt = meta.get("regularMarketTime")
    px = meta.get("regularMarketPrice")
    observed = finite(qt) and qt <= now + 300 and finite(px) and px > 0
    # Keep raw prices on a common split-adjusted basis as supplied by Yahoo.
    # Do not use dividend-adjusted closes for executable levels.
    split_days = sorted({exchange_day(x.get("date"), meta) for x in
                         ((res.get("events") or {}).get("splits") or {}).values()
                         if finite(x.get("date"))})
    dividends = [{"day": int(exchange_day(x["date"], meta)), "amount": x["amount"]}
                 for x in ((res.get("events") or {}).get("dividends") or {}).values()
                 if finite(x.get("date")) and finite(x.get("amount")) and x["amount"] >= 0]
    out = {"d0": int(d[0]), "d": [int(x) for x in d], "dg": gaps(d),
           # Yahoo daily prices carry about 6 significant digits; more only adds float noise and size.
           **{k: [sig(v, 6 if k != "v" else 8) for v in col] for k, col in zip(("o","h","l","c","v"),cols)},
           "px": sig(px, 8) if observed else cols[3][-1],
           "qAt": int(qt) if observed else None, "qCheckedAt": int(now) if observed else None,
           "quoteDay": int(exchange_day(qt, meta)) if observed else None,
           "pcur": meta.get("currency") or "", "tz": meta.get("exchangeTimezoneName") or "",
           "splitDays": [int(x) for x in split_days], "dividends": sorted(dividends, key=lambda x:x["day"]),
           "dividendFrom": int(all_days[0]), "priceSchema": DATA_SCHEMA, "intelPriceSchema": INTEL_SCHEMA}
    hist_cols=list(zip(*(bars[day] for day in all_days)))
    out["history"]={"d":[int(day) for day in all_days],"ts":[starts[day] for day in all_days],
                    **{k:[sig(v,6 if k!="v" else 8) for v in col] for k,col in zip(("o","h","l","c","v"),hist_cols)}}
    return out

def gaps(days):
    """เก็บวันที่แบบย่อ: ระยะห่างเป็นวันระหว่างวันทำการ หนึ่งตัวอักษรต่อวัน"""
    al = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = []
    prev = None
    for x in days:
        dt = datetime.strptime(x, "%Y%m%d")
        if prev is not None:
            out.append(al[min(35, (dt - prev).days)])
        prev = dt
    return "".join(out)


def fetch_fx(yf, currencies):
    rates = {"USD": 1.0}
    for cur in sorted(currencies):
        base = cur
        div = 1.0
        if cur in ("GBp", "GBX"):
            base, div = "GBP", 100.0
        elif cur == "ZAc":
            base, div = "ZAR", 100.0
        elif cur == "ILA":
            base, div = "ILS", 100.0
        if base == "USD":
            rates[cur] = 1.0 / div
            continue
        try:
            js = yf.get_json(f"{Q1}/v8/finance/chart/{base}USD%3DX?range=5d&interval=1d")
            res = js["chart"]["result"][0]
            px = res["meta"].get("regularMarketPrice")
            if not px:
                px = [v for v in res["indicators"]["quote"][0]["close"] if v][-1]
            rates[cur] = px / div
        except Exception:
            pass
    return rates

# ---------------------------------------------------------------- main
def one(yf, sym, seg, full):
    old = load_cache(sym) or {}
    rec = dict(old)
    fresh_f = False
    fa = old.get("fAt")
    age_ok = False
    if fa and not full:
        try:
            age_ok = (datetime.now(timezone.utc).date() -
                      datetime.strptime(fa, "%Y-%m-%d").date()).days < FUND_MAX_AGE_DAYS
        except Exception:
            pass
    if is_crypto_sym(sym):
        # คริปโตไม่มีงบการเงิน ใช้แค่สัญญาณราคา
        rec.update({"n": CRYPTO_NAMES.get(sym, sym), "ex": "Crypto", "cur": "USD", "fcur": "USD",
                    "sector": "Crypto", "industry": "", "fin": {"years": []},
                    "fAt": datetime.now(timezone.utc).strftime("%Y-%m-%d")})
    elif not age_ok or old.get("fundSchema") != DATA_SCHEMA or old.get("intelSchema") != INTEL_SCHEMA or (seg!="etf" and hist_ok(old) is None):
        try:
            rec.update(fetch_fundamentals(yf, sym))
            fresh_f = True
        except SSLProblem:
            raise
        except Exception as e:
            print(f"  {sym}: fundamentals failed: {str(e)[:100]}")
    rec.update(fetch_prices(yf, sym))
    rec["s"] = sym
    rec["seg"] = "crypto" if is_crypto_sym(sym) else "etf" if seg=="etf" or rec.get("quoteType")=="ETF" else (seg or guess_segment(rec.get("sector"), rec.get("industry")))
    save_cache(sym, rec)
    return rec, fresh_f


# ---------------------------------------------------------------- screening logic (เหมือนในหน้าเว็บ)
DEF_RULES = {"minDrop": 15, "rsiLow": 35, "rsiTurn": 40, "minBounce": 3, "maxBounce": 15,
             "aboveSma20": True, "trendGuard": True, "maxSlope": 5,
             "roeOn": True, "roe": 12, "roeBank": 10, "pmOn": True, "pm": 8, "revGOn": True, "revG": 0,
             "epsGOn": False, "epsG": 0, "deOn": True, "de": 150, "crOn": False, "cr": 1, "fcfOn": True,
             "histOn": True, "valOn": True, "pe": 30, "pbBank": 2, "mcap": 2, "strict": True,
             "rr": 2, "atrMult": 1, "minActualRR": 1.5, "intelligenceOn": True, "minQualityScore": 70, "minCoverage": 75,
             "confirmVolume": False, "minVolumeRatio": 1.2, "confirmMacd": False,
             "minLongScore": 75, "minLongCoverage": 85, "longTermAlerts": False}
RULES_FILE = os.path.join(HERE, "alert_rules.json")
STATE_FILE = os.path.join(DATA_DIR, "alerts_state.json")
SETTINGS_FILE = os.path.join(HERE, "alert_settings.txt")
INFO_FILE = os.path.join(DATA_DIR, "build_info.json")


def rsi_series(c, p=14):
    r = [None] * len(c)
    if len(c) <= p:
        return r
    g = l = 0.0
    for i in range(1, p + 1):
        d = c[i] - c[i - 1]
        if d > 0:
            g += d
        else:
            l -= d
    g /= p
    l /= p
    r[p] = (50.0 if g == 0 else 100.0) if l == 0 else 100 - 100 / (1 + g / l)
    for i in range(p + 1, len(c)):
        d = c[i] - c[i - 1]
        g = (g * (p - 1) + (d if d > 0 else 0)) / p
        l = (l * (p - 1) + (-d if d < 0 else 0)) / p
        r[i] = (50.0 if g == 0 else 100.0) if l == 0 else 100 - 100 / (1 + g / l)
    return r


def sma_at(c, k, end):
    return None if end < k else sum(c[end - k:end]) / k


def atr_wilder(c, h, l, p=14):
    if len(c) < p + 1 or len(h) != len(c) or len(l) != len(c):
        return None
    if not all(finite(x) and x > 0 for x in c+h+l):
        return None
    tr = [max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1])) for i in range(1, len(c))]
    atr = sum(tr[:p]) / p
    for v in tr[p:]:
        atr = (atr * (p-1) + v) / p
    return atr


def tech(s):
    c = s["c"]
    n = len(c)
    last = c[-1]
    rs = rsi_series(c)
    hi = max(c[-252:])
    low20 = min(c[-20:])
    s200, s200p = sma_at(c, 200, n), sma_at(c, 200, n - 63)
    rv = [v for v in rs[-15:] if v is not None]
    atr = atr_wilder(c, s.get("h") or [], s.get("l") or [])
    return {"last": last, "hi": hi, "atr": atr, "dd": last / hi - 1, "low20": low20,
            "bounce": last / low20 - 1, "rsi": rs[-1], "rsi3": rs[-4] if n >= 4 else None,
            "rsiMin": min(rv) if rv else None, "sma20": sma_at(c, 20, n),
            "slope": (s200 / s200p - 1) if s200 and s200p else None, "n": n}


def status(t, R):
    if t["atr"] is None or t["n"] < 252 or (R["trendGuard"] and t["slope"] is None):
        return "insufficient"
    if t["dd"] > -R["minDrop"] / 100:
        return "high"
    if t["bounce"] > R["maxBounce"] / 100:
        return "ran"
    long_bad = R["trendGuard"] and t["slope"] < -R["maxSlope"] / 100
    rsi, rsi3, rmin = t["rsi"], t["rsi3"], t["rsiMin"]
    rising = rsi is not None and rsi3 is not None and rsi > rsi3
    # A confirmed turn (RSI back above rsiTurn, price above SMA20) stays a turn during a
    # small pullback; "rising" only qualifies the earlier "near" state.
    turned = (rmin is not None and rmin <= R["rsiLow"] and rsi is not None and rsi >= R["rsiTurn"]
              and t["bounce"] >= R["minBounce"] / 100 and (not R["aboveSma20"] or t["last"] > t["sma20"]))
    near = rmin is not None and rmin <= R["rsiLow"] + 5 and rising and t["bounce"] > 0
    if (turned or near) and long_bad:
        return "weak"
    return "turn" if turned else "near" if near else "fall"


def levels(t, st, R):
    if st == "insufficient":
        return {}
    if st == "high":
        return {"wait": t["hi"] * (1 - R["minDrop"] / 100)}
    trig = max(t["sma20"] if R["aboveSma20"] else 0, t["low20"] * (1 + R["minBounce"] / 100))
    stop = t["low20"] - R["atrMult"] * t["atr"]
    if not 0 < stop < trig:
        return {}
    risk = trig - stop
    tp1 = trig + R["rr"] * risk
    prior_high = t["hi"] > tp1 * 1.01
    tp2 = t["hi"] if prior_high else trig + (R["rr"] + 1) * risk
    return {"entry": trig, "stop": stop, "tp1": tp1, "tp2": tp2, "priorHigh": prior_high}


def actual_rr(lv, px):
    if "entry" not in lv or not finite(px) or not lv["stop"] < px < lv["tp1"]:
        return None
    return (lv["tp1"] - px) / (px - lv["stop"])


def bars_recent(s):
    """Indicators must come from recent completed bars, not a suspended or stale history."""
    try:
        gap = (datetime.strptime(str(s["quoteDay"]), "%Y%m%d") - datetime.strptime(str(last_date(s)), "%Y%m%d")).days
    except (KeyError, TypeError, ValueError):
        return False
    return gap <= (2 if s.get("seg") == "crypto" else 7)


def price_fresh(s, now=None):
    now = time.time() if now is None else now
    at, checked = s.get("qAt"), s.get("qCheckedAt")
    limit = 36 if s.get("seg") == "crypto" else MAX_QUOTE_AGE_HOURS
    return (s.get("priceSchema") == DATA_SCHEMA and finite(at) and finite(checked)
            and finite(s.get("quoteDay")) and s["quoteDay"] >= last_date(s)
            and bars_recent(s)
            and -300 <= now-at <= limit*3600 and -300 <= now-checked <= MAX_CHECK_AGE_HOURS*3600)


def fund_fresh(s, now=None):
    if s.get("seg") == "crypto":
        return True
    try:
        now = time.time() if now is None else now
        age = (datetime.fromtimestamp(now, timezone.utc).date() - datetime.strptime(s["fAt"], "%Y-%m-%d").date()).days
        return s.get("fundSchema") == DATA_SCHEMA and 0 <= age < FUND_MAX_AGE_DAYS
    except (ValueError, KeyError, TypeError):
        return False


def is_bank(s):
    return s.get("seg") == "bank" or "bank" in (s.get("industry") or "").lower()


def is_fin(s):
    return is_bank(s) or s.get("seg") == "fin" or "financial" in (s.get("sector") or "").lower()


def rate_of(cur, fx):
    if not cur:
        return None
    if cur in ("GBp", "GBX"):
        return fx.get("GBP") or (fx[cur] * 100 if cur in fx else None)
    if cur == "ZAc":
        return fx.get("ZAR") or (fx["ZAc"] * 100 if "ZAc" in fx else None)
    if cur == "ILA":
        return fx.get("ILS") or (fx["ILA"] * 100 if "ILA" in fx else None)
    return fx.get(cur)


def hist_ok(s):
    f = s.get("fin") or {}
    yrs = (f.get("years") or [])[-3:]
    ni = (f.get("ni") or [])[-3:]
    rv = (f.get("rev") or [])[-3:]
    if (len(yrs) != 3 or len(ni) != 3 or len(rv) != 3 or
            yrs[1] != yrs[0]+1 or yrs[2] != yrs[1]+1 or not all(finite(x) for x in ni+rv)):
        return None
    return all(v > 0 for v in ni) and all(v > 0 for v in rv) and rv[-1] >= rv[0]


def fund_pass(s, R, fx):
    if (s.get("filingAudit") or {}).get("status") == "conflict":
        return False
    if s.get("seg") == "crypto":
        return True  # คริปโตไม่มีพื้นฐานให้ตรวจ ใช้แค่จุดกลับตัวของราคา
    if inv.regime(s) == "etf":
        return False
    b, fi = is_bank(s), is_fin(s)
    nl = fi or s.get("seg") == "util" or inv.regime(s)=="reit"
    res = []
    g = s.get

    def add(v, ok):
        res.append(None if not finite(v) else bool(ok))
    if inv.regime(s) == "reit":
        # Corporate ROE/P-E do not describe REIT operating performance; require
        # company-sourced recurring earnings, leverage and occupancy.
        m=s.get("verifiedMetrics") or {}
        affo,occ,lev,g = (m.get(k) for k in ("affoPerShare","occupancy","netDebtEbitda","affoGrowth"))
        add(affo, finite(affo) and affo>0)
        add(occ, finite(occ) and occ>=.90)
        add(lev, finite(lev) and 0<=lev<=6.5)
        add(g, finite(g) and g>=0)
        if R["valOn"]:
            v=inv.ratio(s.get("px"),affo)
            add(v, finite(v) and 0<v<=R["pe"])
        r=rate_of(s.get("cur") or s.get("pcur"),fx)
        mu=s["mcap"]*r if finite(s.get("mcap")) and finite(r) else None
        add(mu,finite(mu) and mu>=R["mcap"]*1e9)
        return all(x is True for x in res)
    if R["roeOn"]:
        add(g("roe"), g("roe") is not None and g("roe") >= (R["roeBank"] if b else R["roe"]) / 100)
    if R["pmOn"] and not b:
        add(g("pm"), g("pm") is not None and g("pm") >= R["pm"] / 100)
    if R["revGOn"]:
        add(g("revG"), g("revG") is not None and g("revG") >= R["revG"] / 100)
    if R["epsGOn"]:
        add(g("epsG"), g("epsG") is not None and g("epsG") >= R["epsG"] / 100)
    if R["deOn"] and not nl:
        add(g("de"), g("de") is not None and 0 <= g("de") <= R["de"])
    if R["crOn"] and not nl:
        add(g("cr"), g("cr") is not None and g("cr") >= R["cr"])
    if R["fcfOn"] and not fi:
        add(g("fcf"), g("fcf") is not None and g("fcf") > 0)
    if R["histOn"]:
        h = hist_ok(s)
        res.append(h)
    if R["valOn"]:
        if b:
            add(g("pb"), g("pb") is not None and 0 < g("pb") <= R["pbBank"])
        else:
            fpe = g("fpe") if (g("fpe") or 0) > 0 else None
            tpe = g("pe") if (g("pe") or 0) > 0 else None
            p = fpe if fpe is not None else tpe
            if p is None:
                res.append(False if ((g("pe") or 0) < 0 or (g("fpe") or 0) < 0) else None)
            else:
                res.append(p <= R["pe"])
    r = rate_of(g("cur") or g("pcur"), fx)
    mu = g("mcap") * r if g("mcap") and r else None
    add(mu, mu is not None and mu >= R["mcap"] * 1e9)
    # Market cap alone is not a fundamental screen. Missing criteria never qualify a pick.
    return len(res) > 1 and all(x is True for x in res)


RULE_BOUNDS = {"minDrop": (0,95), "rsiLow": (0,100), "rsiTurn": (0,100), "minBounce": (0,100),
               "maxBounce": (0,100), "maxSlope": (0,100), "roe": (-100,200), "roeBank": (-100,200),
               "pm": (-100,100), "revG": (-100,1000), "epsG": (-100,1000), "de": (0,10000),
               "cr": (0,100), "pe": (0.01,1000), "pbBank": (0.01,100), "mcap": (0,100000),
               "rr": (.1,20), "atrMult": (0,20), "minActualRR": (.1,20), "minQualityScore": (0,100), "minCoverage": (75,100), "minVolumeRatio": (.1,20), "minLongScore": (70,100), "minLongCoverage": (85,100)}


def normalize_rules(user):
    R = dict(DEF_RULES)
    for k, v in (user.items() if isinstance(user, dict) else []):
        if k not in R:
            continue
        if isinstance(R[k], bool) and isinstance(v, bool):
            R[k] = v
        elif k in RULE_BOUNDS and finite(v) and RULE_BOUNDS[k][0] <= v <= RULE_BOUNDS[k][1]:
            R[k] = v
    R["strict"] = True
    if R["minBounce"] > R["maxBounce"]:
        R["minBounce"], R["maxBounce"] = DEF_RULES["minBounce"], DEF_RULES["maxBounce"]
    if R["rsiLow"] >= R["rsiTurn"]:
        R["rsiLow"], R["rsiTurn"] = DEF_RULES["rsiLow"], DEF_RULES["rsiTurn"]
    return R


def load_rules():
    try:
        with open(RULES_FILE, encoding="utf-8") as f:
            return normalize_rules(json.load(f))
    except (OSError, ValueError):
        return dict(DEF_RULES)


def pick_up_downloaded_rules():
    """ถ้ามี alert_rules.json ใหม่ในโฟลเดอร์ Downloads (กดปุ่มในหน้าเว็บ) ให้ย้ายเข้ามาในโฟลเดอร์แอป"""
    dl = os.path.expanduser("~/Downloads")
    try:
        cands = [os.path.join(dl, f) for f in os.listdir(dl) if f.startswith("alert_rules") and f.endswith(".json")]
    except Exception:
        return
    if not cands:
        return
    newest = max(cands, key=os.path.getmtime)
    cur = os.path.getmtime(RULES_FILE) if os.path.exists(RULES_FILE) else 0
    if os.path.getmtime(newest) > cur:
        try:
            with open(newest, encoding="utf-8") as f:
                json.load(f)
            shutil.copyfile(newest, RULES_FILE)
            print("ใช้เกณฑ์ใหม่จากหน้าเว็บสำหรับการแจ้งเตือนแล้ว")
        except Exception:
            pass

# ---------------------------------------------------------------- notifications
def read_settings():
    st = {"imessage": ""}
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                st[k.strip().lower()] = v.strip()
    except Exception:
        pass
    return st


def aq(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


NEW_ALERTS_FILE = os.path.join(DATA_DIR, "alerts_new.txt")


def notify(title, msg, settings):
    print(f"[แจ้งเตือน] {title}: {msg}")
    if os.environ.get("GITHUB_ACTIONS"):
        # บน GitHub: เก็บไว้ให้ขั้นตอนถัดไปสร้าง Issue ซึ่งจะเด้งแจ้งเตือนในแอป GitHub บนมือถือ
        try:
            with open(NEW_ALERTS_FILE, "a", encoding="utf-8") as f:
                f.write(f"{title}\t{msg}\n")
        except Exception:
            pass
        return
    if sys.platform != "darwin":
        return
    import subprocess
    try:
        subprocess.run(["osascript", "-e", f'display notification {aq(msg)} with title {aq(title)} sound name "Glass"'],
                       timeout=15, capture_output=True)
    except Exception:
        pass
    to = settings.get("imessage", "")
    if to:
        text = f"{title}\n{msg}"
        scripts = [
            f'tell application "Messages" to send {aq(text)} to participant {aq(to)} of (1st account whose service type = iMessage)',
            f'tell application "Messages" to send {aq(text)} to buddy {aq(to)} of (1st service whose service type = iMessage)',
        ]
        for sc in scripts:
            try:
                r = subprocess.run(["osascript", "-e", sc], timeout=30, capture_output=True)
                if r.returncode == 0:
                    break
            except Exception:
                pass


def fp(v):
    if v is None:
        return "-"
    a = abs(v)
    d = 4 if a < 1 else 2 if a < 20 else 1 if a < 1000 else 0
    return f"{v:,.{d}f}"


METRICS_FILE = os.path.join(HERE, "verified_metrics.json")

def enrich_stocks(stocks,fx,asof=None,fetch_filings=False):
    asof = asof or datetime.now(timezone.utc).date()
    try:
        with open(METRICS_FILE,encoding="utf-8") as f: manual=json.load(f)
    except (OSError,ValueError):
        manual={}
    for s in stocks:
        m=manual.get(s["s"],{}) if isinstance(manual,dict) else {}
        # Only explicitly sourced and dated public metrics; avoid stale/future values.
        try:
            age=(asof-datetime.strptime(m["asOf"],"%Y-%m-%d").date()).days
            if not 0<=age<=180 or not isinstance(m.get("source"),str) or not m["source"].startswith("https://"):
                m={}
        except (KeyError,TypeError,ValueError):
            m={}
        if m and m.get("currency") != (s.get("pcur") or s.get("cur")):
            # Per-share values cannot be compared across currencies/ADR ratios.
            m={k:v for k,v in m.items() if k not in ("affoPerShare","dividendPerShare","bookValuePerShare")}
        s["verifiedMetrics"]=m
    records=faudit.read(os.path.join(HERE,"verified_filings.json"))
    if fetch_filings:
        auto=faudit.automatic_records(stocks,os.path.join(DATA_DIR,"sec_annual_cache.json"),asof)
        for sym,r in auto.items():
            if sym not in records or r["filed"]>records[sym]["filed"]:records[sym]=r
    for s in stocks:
        s["filingAudit"]=faudit.audit(s,records,asof)
    peers=inv.peer_medians([s for s in stocks if fund_fresh(s) and (s.get("filingAudit") or {}).get("status")!="conflict"])
    for s in stocks:
        s["intelligence"]=inv.evaluate(s,fx,peers,asof)
    vg=val.peer_groups([s for s in stocks if fund_fresh(s)])
    for s in stocks:
        s["valuation"]=val.estimate(s,vg,asof)


def intelligence_ready(s,R):
    if inv.regime(s)=="crypto":return True
    if inv.regime(s)=="etf":return False
    if not R["intelligenceOn"]:return True
    x=s.get("intelligence") or {}
    return (finite(x.get("score")) and x["score"]>=R["minQualityScore"] and
            finite(x.get("coverage")) and x["coverage"]>=R["minCoverage"])


def confirm_technical(s,R):
    t=(s.get("intelligence") or {}).get("technical") or {}
    return (not R["confirmVolume"] or (finite(t.get("volumeRatio")) and t["volumeRatio"]>=R["minVolumeRatio"])) and (
            not R["confirmMacd"] or (finite(t.get("macd")) and finite(t.get("macdSignal")) and t["macd"]>t["macdSignal"]))


def long_term_status(s,R,fx,now=None):
    """Independent research watch state, never a trade, stop, or portfolio instruction."""
    now=time.time() if now is None else now
    k=inv.regime(s);v=s.get("valuation") or {};intel=s.get("intelligence") or {}
    if k in ("crypto","etf","financial"):return "not_applicable"
    if (s.get("filingAudit") or {}).get("status")=="conflict":return "conflict"
    if not price_fresh(s,now) or not fund_fresh(s,now):return "stale"
    if not fund_pass(s,R,fx) or not (finite(intel.get("score")) and intel["score"]>=R["minLongScore"] and finite(intel.get("coverage")) and intel["coverage"]>=R["minLongCoverage"]):return "quality"
    if v.get("version")!=1 or v.get("status")!="verified_basis" or v.get("currency")!=(s.get("pcur") or s.get("cur")):return "unverified_value"
    if k!="reit" and (s.get("filingAudit") or {}).get("status")!="verified":return "unverified_value"
    try:age=(datetime.fromtimestamp(now,timezone.utc).date()-datetime.strptime(v["asOf"],"%Y-%m-%d").date()).days
    except (KeyError,ValueError,TypeError):return "unverified_value"
    if not 0<=age<3 or not finite(v.get("entryMax")) or v["entryMax"]<=0 or not finite(s.get("px")) or s["px"]<=0:return "unverified_value"
    return "candidate" if s["px"]<=v["entryMax"] else "watch"


def long_term_events(stocks,R,fx,prior,now):
    """Opt-in, separate state; no pseudo-fill, SL or TP. Cooldown seven calendar days.
    Preserve last known qualification on stale/missing refresh instead of re-alerting.
    """
    if not R.get("longTermAlerts"):return prior,[]
    today=datetime.fromtimestamp(now,timezone.utc).date()
    events=[]
    for s in stocks:
        sym=s["s"];st=long_term_status(s,R,fx,now)
        if st in ("stale","unverified_value","not_applicable"):continue
        old=prior.get(sym,{})
        try:elapsed=(today-datetime.strptime(old.get("notified",""),"%Y-%m-%d").date()).days
        except (ValueError,TypeError):elapsed=999
        new=st=="candidate" and old.get("status")!="candidate" and elapsed>=7
        notified=today.isoformat() if new else old.get("notified")
        prior[sym]={"status":st,"notified":notified}
        if new:
            v=s["valuation"]
            events.append(("เฝ้าดูลงทุนระยะยาว (ไม่ใช่คำสั่งซื้อ)",f"{s.get('n') or sym} ({sym}) ราคาอ้างอิง {fp(s['px'])} {v['currency']} ไม่เกินเพดานสมมติ {fp(v['entryMax'])}; คะแนน {s['intelligence']['score']}. ตรวจงบและสมมติฐานก่อนตัดสินใจ"))
    return prior,events


def run_alerts(stocks, fx, R, settings, now=None):
    now = time.time() if now is None else now
    stamp = datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="minutes")
    today = datetime.fromtimestamp(now, timezone.utc).date()
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    active, closed, log = state.get("active", {}), state.get("closed", []), state.get("log", [])
    days = state.get("lastSignalDay", {})
    events = []
    long_seen,long_events=long_term_events(stocks,R,fx,state.get("longTermSeen",{}),now)
    available = {s["s"]: s for s in stocks}
    # Old signals claimed a hypothetical fill at a historical trigger. Archive rather
    # than mix legacy and new reference-price accounting or silently invent fills.
    if state.get("schemaVersion") != DATA_SCHEMA:
        for sym, old in list(active.items()):
            old.update(end="legacy_unverified", endAt=stamp)
            closed.insert(0, old)
            if sym in available:
                days[sym] = last_date(available[sym])
        active = {}
    for s in stocks:
        sym, name = s["s"], s.get("n") or s["s"]
        if not price_fresh(s, now) or len(s.get("c") or []) < 30:
            continue
        px, qt, day = s.get("px"), s.get("qAt"), last_date(s)
        if not finite(px) or px <= 0:
            continue
        sg = active.get(sym)
        if sg:
            if qt <= (sg.get("lastQuoteAt") or 0):
                continue
            sg["lastQuoteAt"], sg["last"] = qt, px
            done = None
            if any(d > sg["signalDay"] for d in s.get("splitDays", [])):
                done = "split_review"
            else:
                hit = sg.setdefault("hit", [])
                if "tp1" not in hit and px >= sg["tp1"]:
                    hit.append("tp1")
                    sg["stop0"], sg["stop"] = sg["stop"], sg["entry"]
                    events.append(("สัญญาณแตะ TP1 (จำลอง)", f"{name} ({sym}) ราคาที่ตรวจพบ {fp(px)} {sg['cur']} แตะเป้าหมาย {fp(sg['tp1'])}; ปรับ SL จำลองเป็นราคาอ้างอิง ไม่ใช่คำสั่งขายจริง"))
                if px >= sg["tp2"]:
                    done = "tp2"
                elif px <= sg["stop"]:
                    done = "stop"
                elif (today - datetime.fromisoformat(sg["at"]).date()).days > 120:
                    done = "expired"
            if done:
                sg.update(end=done, endAt=stamp, endPx=px)
                closed.insert(0, sg)
                del active[sym]
                events.append(("ปิดสัญญาณจำลอง", f"{name} ({sym}) {done}: ราคาที่ตรวจพบ {fp(px)} {sg['cur']} ไม่ใช่ราคาที่ขายจริง"))
            continue
        if days.get(sym, 0) >= day or not fund_fresh(s, now):
            continue
        t = tech(s)
        st = status(t, R)
        if st != "turn" or not fund_pass(s, R, fx) or not intelligence_ready(s,R) or not confirm_technical(s,R):
            continue
        lv = levels(t, st, R)
        r = actual_rr(lv, px)
        if r is None or px < lv["entry"] or r < R["minActualRR"]:
            continue
        # Reference price is the quote we actually observed, not a retroactive fill.
        sg = {"s": sym, "n": name, "at": stamp, "signalDay": day, "px": px,
              "entry": px, "trigger": lv["entry"], "stop": lv["stop"], "tp1": lv["tp1"],
              "tp2": lv["tp2"], "rr": r, "hit": [], "last": px, "lastQuoteAt": qt,
              "cur": s.get("pcur") or s.get("cur") or "", "simulated": True}
        active[sym] = sg
        days[sym] = day
        events.append(("สัญญาณเทรดกลับตัว (ไม่ใช่การซื้อจริง)",
                       f"{name} ({sym}) {'คริปโต: ราคาเท่านั้น | ' if s.get('seg') == 'crypto' else ''}อ้างอิง {fp(px)} {sg['cur']} | trigger {fp(lv['entry'])} | SL {fp(lv['stop'])} | TP1 {fp(lv['tp1'])} | R/R {r:.2f}"))
    # Missing from a partial refresh is not evidence the user removed a symbol.
    for title, msg in events:
        log.insert(0, {"at": stamp, "t": title, "m": msg})
    if len(events)>8:
        notify(f"{len(events)} เหตุการณ์สัญญาณจำลอง", " | ".join(f"{a}: {b}" for a,b in events[:8])+" | ดูเหตุการณ์ทั้งหมดในแอป",settings)
    else:
        for title,msg in events:notify(title,msg,settings)
    for title,msg in long_events:
        log.insert(0,{"at":stamp,"t":title,"m":msg});notify(title,msg,settings)
    state = {"schemaVersion": DATA_SCHEMA, "started": state.get("started") or stamp,
             "active": active, "closed": closed[:60], "log": log[:80],
             "lastSignalDay": days, "longTermSeen": long_seen, "checkedAt": stamp}
    with open(STATE_FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, allow_nan=False)
    os.replace(STATE_FILE + ".tmp", STATE_FILE)
    print(f"ตรวจแจ้งเตือนแล้ว ({stamp}) {len(events)} เหตุการณ์; ติดตาม {len(active)} สัญญาณจำลอง")
    return state


# ---------------------------------------------------------------- quick price check
def apply_quote(rec, px, day, tm, checked=None):
    checked = time.time() if checked is None else checked
    if not finite(px) or px <= 0 or not finite(tm) or tm > checked+300 or tm < (rec.get("qAt") or 0):
        return False
    rec.update(px=sig(px, 8), qAt=int(tm), qCheckedAt=int(checked), quoteDay=day)
    return True


def quick_prices(yf, syms):
    ok, refresh = 0, []
    for i in range(0, len(syms), 40):
        chunk = syms[i:i+40]
        q = ",".join(urllib.parse.quote(s) for s in chunk)
        try:
            js = yf.get_json(f"{Q1}/v7/finance/quote?symbols={q}"
                             "&fields=regularMarketPrice,regularMarketTime,gmtOffSetMilliseconds,currency,marketState,exchangeTimezoneName",
                             need_crumb=True)
        except Exception as e:
            print("ดึงราคาล่าสุดไม่สำเร็จบางส่วน:", str(e)[:80])
            continue
        for r in ((js or {}).get("quoteResponse") or {}).get("result") or []:
            sym, px, tm = r.get("symbol"), r.get("regularMarketPrice"), r.get("regularMarketTime")
            if sym not in chunk or not finite(px) or not finite(tm):
                continue
            rec = load_cache(sym)
            if not rec or not rec.get("c") or "d0" not in rec:
                continue
            meta = {"exchangeTimezoneName": r.get("exchangeTimezoneName") or rec.get("tz"),
                    "gmtoffset": (r.get("gmtOffSetMilliseconds") or 0)/1000}
            day = int(exchange_day(tm, meta))
            if not apply_quote(rec, px, day, tm):
                continue
            save_cache(sym, rec)
            ok += 1
            prev = last_date(rec)
            state = r.get("marketState")
            if is_crypto_sym(sym):
                # At UTC midnight the preceding crypto candle is complete.
                needs = datetime.strptime(str(day), "%Y%m%d") - datetime.strptime(str(prev), "%Y%m%d") > timedelta(days=1)
            else:
                needs = day > prev and (state in ("POST","POSTPOST","CLOSED","PRE","PREPRE") or
                                        day < int(exchange_day(time.time(), meta)))
            if needs:
                refresh.append((sym, rec.get("seg") or ""))
        time.sleep(.3)
    # Refresh daily OHLC only after a completed session; latest quote stays separate.
    if refresh:
        fetch_all(yf, refresh, False, prices_only=True)
    return ok


def fetch_all(yf, todo, full, prices_only=False):
    ok, bad = 0, []
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        def work(s, g):
            if not prices_only:
                return one(yf, s, g, full)
            rec = load_cache(s) or {}
            prices = fetch_prices(yf, s)
            if (rec.get("qAt") or 0) > (prices.get("qAt") or 0):
                for k in ("px","qAt","qCheckedAt","quoteDay"):
                    prices[k] = rec.get(k)
            rec.update(prices)
            save_cache(s, rec)
        futs = {ex.submit(work, s, g): s for s, g in todo}
        for i, fu in enumerate(as_completed(futs), 1):
            s = futs[fu]
            try:
                fu.result()
                ok += 1
            except SSLProblem:
                ex.shutdown(cancel_futures=True)
                raise
            except Exception as e:
                bad.append((s, str(e)[:80]))
                if i == 1 or len(bad) <= 3:
                    print(f"  {s}: {str(e)[:120]}", flush=True)
            if i >= 15 and ok == 0:
                print("15 ตัวแรกดึงไม่สำเร็จเลย หยุดก่อน (Yahoo อาจปฏิเสธการเชื่อมต่อชั่วคราว)", flush=True)
                ex.shutdown(cancel_futures=True)
                break
            if i % 10 == 0 or i == len(todo):
                print(f"  {i}/{len(todo)}  สำเร็จ {ok}  ไม่สำเร็จ {len(bad)}  ({int(time.time()-t0)} วินาที)")
            time.sleep(random.uniform(0.05, 0.2))
    return ok, bad


def collect(tick):
    stocks = []
    for s, g in tick:
        r = load_cache(s)
        if not r or not r.get("c"):
            continue
        if "d0" not in r and not r.get("d"):
            continue
        if g:
            r["seg"] = g
        stocks.append(r)
    return stocks


# The page only needs closes, highs and lows (dates are rebuilt from d0/dg).
SERVER_ONLY = {"history", "o", "v", "d", "dividends"}


def write_outputs(stocks, fx, alert_state, quiet=False, rules=None, backtest_report=None):
    last_day = max((last_date(r) for r in stocks if r.get("d0")), default=None)
    out = {
        "source": "Yahoo Finance",
        "schemaVersion": DATA_SCHEMA,
        "alertRules": rules or load_rules(),
        "builtAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "lastPriceDay": str(last_day) if last_day else "",
        "fx": fx,
        "stocks": [{k:v for k,v in r.items() if k not in SERVER_ONLY} for r in stocks],
        "backtest": backtest_report,
    }
    if alert_state:
        out["signals"] = {"active": list(alert_state.get("active", {}).values()),
                          "closed": alert_state.get("closed", [])[:30],
                          "log": alert_state.get("log", [])[:30],
                          "checkedAt": alert_state.get("checkedAt", "")}
    js = json.dumps(out, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    for name, body in (("stocks.json", js), ("data.js", "window.STOCK_DATA=" + js + ";\n")):
        p = os.path.join(DATA_DIR, name)
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            f.write(body)
        os.replace(p + ".tmp", p)
    if COPY_TO_ICLOUD:
        icloud = os.path.expanduser("~/Library/Mobile Documents/com~apple~CloudDocs")
        if os.path.isdir(icloud):
            dst = os.path.join(icloud, "StockScreener")
            try:
                os.makedirs(dst, exist_ok=True)
                shutil.copyfile(os.path.join(DATA_DIR, "stocks.json"), os.path.join(dst, "stocks.json"))
                if not quiet:
                    print("คัดลอก stocks.json ไปที่ iCloud Drive > StockScreener แล้ว (เปิดบนมือถือได้)")
            except Exception as e:
                if not quiet:
                    print("คัดลอกไป iCloud Drive ไม่ได้:", e)
    return last_day


BACKTEST_CACHE = os.path.join(DATA_DIR,"backtest_cache.json")
FORWARD_ARCHIVE = os.path.join(DATA_DIR,"forward_archive.json")
BACKTEST_REPORT = os.path.join(DATA_DIR,"backtest_report.json")
BENCHMARK_FILE = os.path.join(DATA_DIR,"benchmark_histories.json")
VALIDATION_FILE = os.path.join(DATA_DIR,"strategy_validation.json")


def read_json_file(path):
    try:
        with open(path,encoding="utf-8") as f:return json.load(f)
    except (OSError,ValueError):
        return {}


def write_json_file(path,data):
    with open(path+".tmp","w",encoding="utf-8") as f:json.dump(data,f,ensure_ascii=False,allow_nan=False)
    os.replace(path+".tmp",path)


def update_benchmarks(yf,now):
    bm=read_json_file(BENCHMARK_FILE)
    for symbol in bt.BENCHMARKS.values():
        old=bm.get(symbol) or {}
        # Refresh no more than once per 6 hours; never substitute another index.
        if old.get("history") and now-(old.get("checkedAt") or 0)<6*3600:continue
        try:
            b=fetch_prices(yf,symbol,now)
            bm[symbol]={"checkedAt":now,"history":b["history"]}
        except Exception as e:
            print(f"benchmark {symbol}: {str(e)[:120]}")
    write_json_file(BENCHMARK_FILE,bm)
    return {s:b.get("history") for s,b in bm.items()}


def build_backtest(stocks,fx,rules,yf=None,capture=False,validate=False):
    now=time.time()
    archive=read_json_file(FORWARD_ARCHIVE)
    if capture:
        bt.capture_signals(stocks,fx,rules,archive,now)
        write_json_file(FORWARD_ARCHIVE,archive)
    bm=update_benchmarks(yf,now) if yf else {s:b.get("history") for s,b in read_json_file(BENCHMARK_FILE).items()}
    report,cache=bt.report(stocks,bm,rules,read_json_file(BACKTEST_CACHE),archive,now)
    write_json_file(BACKTEST_CACHE,cache)
    validation=read_json_file(VALIDATION_FILE)
    today=datetime.fromtimestamp(now,timezone.utc).date()
    valid=validation.get("version")==sv.VERSION and validation.get("rulesKey")==bt.rules_key(rules)
    try: validation_age=(today-datetime.strptime(validation.get("asOf",""),"%Y-%m-%d").date()).days
    except (TypeError,ValueError):validation_age=999
    if validate and report["tested"] and (not valid or validation.get("status")!="available" or not 0<=validation_age<7):
        try:
            validation=sv.report(stocks,bm,rules,today);write_json_file(VALIDATION_FILE,validation);valid=True
        except Exception as e: print("Strategy validation unavailable:",type(e).__name__,str(e)[:100])
    report["validation"]=validation if valid else None
    write_json_file(BACKTEST_REPORT,report)
    return report


def main():
    args = [a for a in sys.argv[1:]]
    full = "--full" in args
    alerts_mode = "--alerts" in args
    only = [a.upper() for a in args if not a.startswith("--")]
    os.makedirs(DATA_DIR, exist_ok=True)
    if "--validate-strategy" in args:
        stocks=collect(read_tickers(TICKERS_FILE))
        bm={s:b.get("history") for s,b in read_json_file(BENCHMARK_FILE).items()}
        result=sv.report(stocks,bm,load_rules(),datetime.now(timezone.utc).date())
        write_json_file(VALIDATION_FILE,result)
        print(json.dumps({k:v for k,v in result.items() if k!="folds"},ensure_ascii=False))
        return 0 if result["status"]=="available" else 2
    try:
        os.remove(NEW_ALERTS_FILE)
    except OSError:
        pass
    settings = read_settings()
    if "--backtest-only" in args:
        stocks=collect(read_tickers(TICKERS_FILE))
        if not stocks:
            print("ไม่มี OHLC cache สำหรับ backtest; ต้องดึงข้อมูลจริงก่อน")
            return 1
        report=build_backtest(stocks,{},load_rules())
        print(f"Backtest: {report['tested']} symbols; {report['skipped']} insufficient; {BACKTEST_REPORT}")
        return 0 if report["tested"] else 1
    if "--test-notify" in args:
        notify("แอปคัดหุ้น", "การแจ้งเตือนทำงานแล้ว จะเตือนเมื่อหุ้นถึงจุดเข้า เป้าหมาย หรือจุดตัดขาดทุน", settings)
        return 0
    if not alerts_mode:
        pick_up_downloaded_rules()
    tick = read_tickers(TICKERS_FILE)
    segmap = dict(tick)
    try:
        with open(INFO_FILE, encoding="utf-8") as f:
            info = json.load(f)
    except Exception:
        info = {}
    yf = Yahoo()
    try:
        if not yf.get_crumb():
            print("คำเตือน: ขอรหัสเข้าใช้ (crumb) จาก Yahoo ไม่ได้ จะลองดึงต่อไป แต่ข้อมูลพื้นฐานอาจว่าง", flush=True)
        else:
            print("เชื่อมต่อ Yahoo Finance ได้" + (" (แบบ Chrome)" if yf.cs is not None else ""), flush=True)
    except SSLProblem:
        ssl_help()
        return 2

    quick = False
    if alerts_mode:
        try:
            age_h = (datetime.now() - datetime.strptime(info.get("fullAt", ""), "%Y-%m-%d %H:%M")).total_seconds() / 3600
        except Exception:
            age_h = 999
        quick = age_h < 20
    bad = []
    try:
        if quick:
            missing = [(s,g) for s,g in tick if (load_cache(s) or {}).get("priceSchema") != DATA_SCHEMA or not (load_cache(s) or {}).get("history")]
            if missing:
                print(f"มีหุ้นใหม่ในรายชื่อ {len(missing)} ตัว กำลังดึงข้อมูลเต็ม", flush=True)
                _, bad = fetch_all(yf, missing, False)
            syms = [s for s, _ in tick if (s, segmap.get(s, "")) not in missing]
            n = quick_prices(yf, syms)
            print(f"อัปเดตราคาล่าสุด {n} หุ้น ({datetime.now().strftime('%H:%M')})")
        else:
            if only:
                todo = [(s, segmap.get(s, "")) for s in only]
                for s, _ in todo:
                    if s not in segmap:
                        tick.append((s, ""))
            else:
                todo = tick
            print(f"กำลังดึงข้อมูล {len(todo)} หุ้นจาก Yahoo Finance ... (ใช้เวลาประมาณ {max(1, len(todo)//40)} ถึง {max(2, len(todo)//15)} นาที)")
            count, bad = fetch_all(yf, todo, full)
            if not only and count > 0:
                info["fullAt"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    except SSLProblem:
        ssl_help()
        return 2

    stocks = collect(tick)
    if not stocks:
        print("ไม่มีข้อมูลราคาที่ใช้ได้ ไม่สร้างเว็บข้อมูลเปล่า")
        return 1
    curs = {r.get("cur") or r.get("pcur") for r in stocks} | {r.get("fcur") for r in stocks}
    curs -= {"", None}
    if quick and info.get("fx") and all(c in info["fx"] for c in curs):
        fx = info["fx"]
    else:
        fx = fetch_fx(yf, curs)
        info["fx"] = fx
    with open(INFO_FILE, "w", encoding="utf-8") as f:
        json.dump(info, f)
    rules = load_rules()
    enrich_stocks(stocks,fx,fetch_filings=True)
    alert_state = run_alerts(stocks, fx, rules, settings) if stocks else None
    try:
        backtest_report = build_backtest(stocks,fx,rules,yf,capture=True,validate=not quick)
    except Exception as e:
        print(f"Backtest unavailable: {type(e).__name__}: {e}")
        backtest_report = None
    for s in stocks:s["longTermStatus"]=long_term_status(s,rules,fx)
    last_day = write_outputs(stocks, fx, alert_state, quiet=alerts_mode, rules=rules, backtest_report=backtest_report)
    if not alerts_mode:
        print(f"\nเสร็จแล้ว: มีข้อมูล {len(stocks)} หุ้น (ราคาล่าสุดวันที่ {last_day})")
    if bad:
        print(f"ดึงไม่สำเร็จ {len(bad)} ตัว (ตรวจสัญลักษณ์ใน tickers.txt):")
        for s, e in bad[:30]:
            print(f"   {s}: {e}")
    return 0


def last_date(r):
    if r.get("d"):
        return int(r["d"][-1])
    al = "0123456789abcdefghijklmnopqrstuvwxyz"
    dt = datetime.strptime(str(r["d0"]), "%Y%m%d")
    dt += timedelta(days=sum(al.index(ch) for ch in r.get("dg", "")))
    return int(dt.strftime("%Y%m%d"))


def ssl_help():
    print("\nเชื่อมต่อแบบปลอดภัย (SSL) ไม่ผ่าน มักเกิดกับ Python ที่ติดตั้งจาก python.org")
    print("วิธีแก้: เปิด Finder > Applications > โฟลเดอร์ Python 3.x > ดับเบิลคลิก 'Install Certificates.command'")
    print("แล้วลองใหม่อีกครั้ง")


if __name__ == "__main__":
    sys.exit(main())

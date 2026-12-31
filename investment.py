"""Transparent, weighted investment research scores (not a valuation model).
Unknown data remains unknown; peer comparisons use only a comparable group.
Scores are relative screening heuristics, not forecasts or buy instructions.
"""
from math import isfinite
from statistics import median
from datetime import date, timedelta

WEIGHTS = {"quality": 30, "growth": 25, "valuation": 25, "balance": 10, "returns": 10}
LABELS = {"quality": "คุณภาพธุรกิจ", "growth": "เติบโตระยะยาว", "valuation": "มูลค่าเทียบพื้นฐาน",
          "balance": "สถานะการเงิน", "returns": "ผลตอบแทนผู้ถือหุ้น"}

def finite(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and isfinite(x)

def ratio(a,b):
    return a/b if finite(a) and finite(b) and b>0 else None

def positive(x):
    return x if finite(x) and x>0 else None

def clamp(x):
    return min(100,max(0,x))

def scale(x, bad, good):
    return None if not finite(x) else clamp(100*(x-bad)/(good-bad))

def mean_known(xs):
    vals=[x for x in xs if finite(x)]
    return sum(vals)/len(vals) if vals else None

def history(s,k):
    f=s.get("fin") or {}
    y=f.get("years") or []
    a=f.get(k) or []
    if len(a)!=len(y) or len(y)<3:return []
    if any(y[i]!=y[i-1]+1 for i in range(1,len(y))):return []
    return a

def cagr(s,k):
    a=history(s,k)
    if len(a)<3 or not all(finite(x) and x>0 for x in a[-3:]):return None
    return (a[-1]/a[-3])**.5-1

def last(s,k):
    a=(s.get("fin") or {}).get(k) or []
    return a[-1] if a and finite(a[-1]) else None

def regime(s):
    if s.get("seg")=="crypto":return "crypto"
    if s.get("seg")=="etf" or s.get("quoteType")=="ETF":return "etf"
    if s.get("seg")=="bank" or "bank" in (s.get("industry") or "").lower():return "bank"
    if "reit" in (s.get("industry") or "").lower() or s.get("s") in ("O","AMT","PLD","EQIX"):return "reit"
    if s.get("seg")=="fin" or "financial" in (s.get("sector") or "").lower():return "financial"
    return "company"

def region(s):
    sym=s.get("s","")
    if sym.endswith(".BK"):return "TH"
    if sym.endswith(".HK"):return "HK"
    if sym.endswith((".SS",".SZ")):return "CN"
    if "." in sym:return "OTHER"
    return "US"

def fx_rate(c,fx,major=False):
    minor={"GBp":"GBP","GBX":"GBP","ZAc":"ZAR","ILA":"ILS"}
    if c in minor and major:
        return fx.get(minor[c]) or (fx[c]*100 if c in fx else None)
    return fx.get(c)

def fcf_yield(s,fx):
    # Cash flow in reporting currency and market cap in quote currency (major units).
    a=fx_rate(s.get("fcur"),fx,True);b=fx_rate(s.get("cur") or s.get("pcur"),fx,True)
    f=s.get("fcf");m=s.get("mcap")
    if not all(finite(x) for x in (a,b,f,m)) or min(a,b,m)<=0:return None
    return f*a/(m*b)

def roic(s):
    op=last(s,"opIncome");tax=last(s,"taxRate")
    cap=(s.get("fin") or {}).get("invested") or []
    if len(cap)<2 or not all(finite(x) and x>0 for x in cap[-2:]) or not finite(op) or not finite(tax) or not 0<=tax<=1:return None
    return op*(1-tax)/((cap[-1]+cap[-2])/2)

def manual_metric(s,key):
    # Optional, explicitly dated company-sourced figures; never assume data exists.
    m=s.get("verifiedMetrics") or {}
    return m.get(key) if finite(m.get(key)) else None

def valuation_multiple(s):
    kind=regime(s)
    if kind=="bank":return "P/B",positive(s.get("pb"))
    if kind=="reit":return "P/AFFO",ratio(s.get("px"), manual_metric(s,"affoPerShare"))
    return "P/E",positive(s.get("fpe")) or positive(s.get("pe"))

def group_key(s):
    return (region(s),s.get("seg"),regime(s),valuation_multiple(s)[0])

def peer_medians(stocks):
    # One observation per listed ticker. Exclude missing/nonpositive multiples.
    groups={}
    for s in stocks:
        if regime(s) in ("crypto","etf"):continue
        _,v=valuation_multiple(s)
        if finite(v) and v>0:groups.setdefault(group_key(s),[]).append(v)
    return groups

def dividend_history(s, asof):
    # Only complete calendar years and only if chart coverage starts before them.
    events=s.get("dividends")
    # Yahoo event split basis cannot be guaranteed for growth across a split.
    if not isinstance(events,list) or not s.get("dividendFrom"):return None,None,None
    years=list(range(asof.year-3,asof.year))
    if s["dividendFrom"]>years[0]*10000+101:return None,None,None
    if any(years[0]*10000+101<=d<asof.year*10000+101 for d in s.get("splitDays",[])):return None,None,None
    sums=[0.0]*3
    for e in events:
        if not isinstance(e,dict) or not finite(e.get("amount")) or e["amount"]<0:continue
        y=e.get("day",0)//10000
        if y in years:sums[years.index(y)]+=e["amount"]
    growth=(sums[-1]/sums[0])**.5-1 if min(sums)>0 else None
    return sums,growth,all(x>0 for x in sums)

def trailing_dividend_yield(s,asof):
    events=s.get("dividends")
    start=int((asof-timedelta(days=365)).strftime("%Y%m%d"))
    end=int(asof.strftime("%Y%m%d"))
    if not isinstance(events,list) or not s.get("dividendFrom") or s["dividendFrom"]>start:
        return None
    if any(start<=d<=end for d in s.get("splitDays",[])):
        return None
    paid=sum(e["amount"] for e in events if finite(e.get("amount")) and start<=e.get("day",0)<=end and e["amount"]>=0)
    return ratio(paid,s.get("px"))

def technical_confirmation(s):
    """Informational indicators based on confirmed closes only; no future bars."""
    c=s.get("c") or [];v=s.get("v") or []
    if len(c)<35:return {"macd":None,"macdSignal":None,"volumeRatio":None}
    def ema(arr,n):
        start=sum(arr[:n])/n;out=[start]
        for x in arr[n:]:out.append(start+(x-start)*2/(n+1));start=out[-1]
        return out
    e12,e26=ema(c,12),ema(c,26)
    macd=[a-b for a,b in zip(e12[-len(e26):],e26)]
    signal=ema(macd,9)
    prev=v[-21:-1]
    vol=ratio(v[-1],sum(prev)/20) if len(v)==len(c) and len(prev)==20 and all(finite(x) and x>=0 for x in prev) else None
    return {"macd":macd[-1],"macdSignal":signal[-1],"volumeRatio":vol,
            "support":min(c[-20:]),"resistance":max(c[-50:])}

def evaluate(s,fx,peers,asof):
    kind=regime(s)
    result={"profile":kind,"technical":technical_confirmation(s)}
    if kind in ("crypto","etf"):
        return {**result,"score":None,"coverage":0,"categories":{},"eligible":False}
    cats={k:[] for k in WEIGHTS}
    def add(k,label,val,pts):
        cats[k].append({"label":label,"value":val if finite(val) else None,"points":pts if finite(pts) else None})
    roe=s.get("roe");pm=s.get("pm")
    if kind=="bank":
        add("quality","ROE",roe,scale(roe,.04,.18))
        roa=s.get("roa");add("quality","ROA",roa,scale(roa,.002,.015))
        cet=manual_metric(s,"cet1");npl=manual_metric(s,"npl")
        add("balance","CET1 (company filing)",cet,scale(cet,.08,.16))
        add("balance","NPL (company filing)",npl,scale(npl,.08,.01))
    elif kind=="reit":
        affo=manual_metric(s,"affoPerShare")
        add("quality","AFFO/share (company filing)",affo,None if affo is None else (100 if affo>0 else 0))
        occ=manual_metric(s,"occupancy")
        add("quality","Occupancy",occ,scale(occ,.8,.99))
        lev=manual_metric(s,"netDebtEbitda")
        add("balance","Net debt / EBITDA",lev,scale(lev,8,3))
    else:
        add("quality","ROE",roe,scale(roe,.04,.25))
        add("quality","Net margin",pm,scale(pm,.03,.25))
        if kind=="company":
            ri=roic(s);add("quality","ROIC",ri,scale(ri,.03,.20))
            f=history(s,"fcf");quality=sum(x>0 for x in f[-3:])/3 if len(f)>=3 and all(finite(x) for x in f[-3:]) else None
            add("quality","Positive FCF (3 years)",quality,scale(quality,0,1))
            de=s.get("de");add("balance","Debt / equity (%)",de,scale(de,200,20) if finite(de) and de>=0 else None)
            cr=s.get("cr");add("balance","Current ratio",cr,scale(cr,.7,2) if finite(cr) and cr>=0 else None)
        else:
            solv=manual_metric(s,"solvencyRatio")
            add("balance","Verified solvency ratio",solv,scale(solv,1,2))
    for field,label in (("rev","Revenue CAGR"),("eps","Diluted EPS CAGR")):
        g=cagr(s,field);add("growth",label,g,scale(g,-.05,.20))
    if kind=="company":
        g=cagr(s,"fcf");add("growth","FCF CAGR",g,scale(g,-.1,.25))
    if kind=="reit":
        g=manual_metric(s,"affoGrowth");add("growth","AFFO/share growth",g,scale(g,-.05,.12))
    label,m=valuation_multiple(s)
    # Compare with median of OTHER candidates in same region/group/regime when possible.
    comparable=list(peers.get(group_key(s),[]))
    if finite(m) and m in comparable:comparable.remove(m)
    peer=median(comparable) if len(comparable)>=4 else None
    add("valuation",label,m,scale(m,4,1) if kind=="bank" else scale(m,40,12) if kind=="company" or kind=="financial" else scale(m,30,12))
    rel=ratio(m,peer);add("valuation",label+" / peer median",rel,scale(rel,1.5,.6))
    if kind=="company":
        fy=fcf_yield(s,fx);add("valuation","FCF yield",fy,scale(fy,.01,.08))
        peg=positive(s.get("peg"));add("valuation","PEG (provider estimate)",peg,scale(peg,3,.8))
    # Dividend scoring distinguishes explicit non-payers and missing data.
    dy=trailing_dividend_yield(s,asof);payout=s.get("payout")
    sums,dg,stable=dividend_history(s,asof)
    if finite(dy) and dy==0 and (sums is None or not any(sums)):
        rep=last(s,"repurchases");issuance=last(s,"issuance");net=(abs(rep)-abs(issuance)) if finite(rep) and finite(issuance) else None
        cash=last(s,"fcf");b=ratio(net,cash)
        add("returns","Net repurchases / FCF (non-dividend)",b,scale(b,0,.5))
    else:
        add("returns","Dividend yield",dy,scale(dy,0,.045) if finite(dy) and dy>=0 else None)
        add("returns","Dividend CAGR",dg,scale(dg,-.05,.12))
        add("returns","3 complete years of dividends",None if stable is None else int(stable),None if stable is None else 100 if stable else 0)
        if kind=="reit":payout=ratio(manual_metric(s,"dividendPerShare"),manual_metric(s,"affoPerShare"))
        add("returns","Payout / AFFO payout (REIT)" if kind=="reit" else "Payout ratio",payout,scale(payout,1.2,.4) if finite(payout) and payout>=0 else None)
    numerator=covered=0.0;summary={}
    for k,items in cats.items():
        w=WEIGHTS[k]/len(items)
        known=[v["points"] for v in items if v["points"] is not None]
        numerator+=sum(known)*w;covered+=len(known)*w
        summary[k]={"label":LABELS[k],"score":round(sum(known)/len(known),1) if known else None,
                    "coverage":round(100*len(known)/len(items),1),"weight":WEIGHTS[k],"metrics":items}
    score=round(numerator/covered,1) if covered else None
    return {**result,"score":score,"coverage":round(covered,1),"categories":summary,
            "peerMedian":peer,"peerCount":len(comparable),"multiple":label,
            "dividendYears":sums,"dividendGrowth":dg,"dividendYield":dy,"providerYield":s.get("dy"),"eligible":score is not None and covered>=75}

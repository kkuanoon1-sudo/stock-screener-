"""Scenario research valuation; not a target or intrinsic value claim.
All inputs and assumptions are surfaced; no estimate without a valid comparable basis.
"""
from datetime import date
from statistics import median
from investment import finite,regime,region,cagr,manual_metric

VERSION=1
HORIZON=5
MARGIN=.20

def clamp(v,lo,hi):return min(hi,max(lo,v))
def positive(v):return finite(v) and v>0

def multiple(s):
    k=regime(s)
    if k=="bank":return s.get("pb")
    if k=="reit":
        affo=manual_metric(s,"affoPerShare")
        return s["px"]/affo if positive(affo) and positive(s.get("px")) else None
    # Trailing reported P/E only; never mix forward and trailing multiples.
    return s.get("pe")

def comparable_key(s):
    return (region(s),s.get("seg"),regime(s))

def peer_groups(stocks):
    out={}
    for s in stocks:
        if regime(s) in ("crypto","etf","financial") or (s.get("filingAudit") or {}).get("status")=="conflict":continue
        m=multiple(s)
        if positive(m):out.setdefault(comparable_key(s),[]).append((s["s"],m))
    return out

def pv(base,g,exit_multiple,discount,dps):
    # Exit value at end of year 5 plus annual dividends, if validated and present.
    terminal=base*(1+g)**HORIZON*exit_multiple
    cash=sum(dps*(1+g)**y/(1+discount)**y for y in range(1,HORIZON+1)) if dps is not None else 0.
    return terminal/(1+discount)**HORIZON+cash

def estimate(s,groups,asof):
    k=regime(s);out={"version":VERSION,"status":"unavailable","profile":k,"currency":s.get("pcur") or s.get("cur"),"asOf":asof.isoformat(),"horizon":HORIZON,"margin":MARGIN}
    def reject(reason):return {**out,"reason":reason}
    if k in ("crypto","etf","financial"):return reject("different_asset_model")
    audit=s.get("filingAudit") or {}
    if audit.get("status")=="conflict":return reject("filing_conflict")
    cur=out["currency"]
    if not cur or cur!=s.get("fcur") or not positive(s.get("px")):return reject("currency_or_price")
    known=False;source=None;growth=None;basis=None
    if k=="bank":
        base=manual_metric(s,"bookValuePerShare");source=(s.get("verifiedMetrics") or {}).get("source")
        known=positive(base) and audit.get("status")=="verified" and bool(source)
        if not positive(base):base=s.get("bookValue");source="Yahoo provider book value/share"
        roe=s.get("roe");pay=s.get("payout")
        growth=roe*(1-pay) if finite(roe) and finite(pay) and 0<=pay<=1 else None
        basis="P/B";lo,hi=.4,2.5;growth_cap=.08
    elif k=="reit":
        base=manual_metric(s,"affoPerShare");growth=manual_metric(s,"affoGrowth");source=(s.get("verifiedMetrics") or {}).get("source")
        known=positive(base) and bool(source)
        basis="P/AFFO";lo,hi=8.,25.;growth_cap=.08
    else:
        eps=(s.get("fin") or {}).get("eps") or [];periods=(s.get("fin") or {}).get("periods") or []
        known=audit.get("status")=="verified" and bool(eps and positive(eps[-1])) and bool(periods)
        if known:
            try:known=0<=(asof-date.fromisoformat(periods[-1])).days<=550
            except (ValueError,TypeError):known=False
        base=eps[-1] if known else s.get("trailingEps")
        source=audit.get("source") if known else "Yahoo provider trailing EPS (not filing-verified)"
        # Use multi-year annual growth for both bases. Yahoo's epsG/revG compare one quarter
        # with the same quarter a year earlier, which swung JNJ to -96% and GOOGL to -26%.
        # Yahoo's annual diluted EPS is often missing; net income growth is the fallback.
        eg=cagr(s,"eps");rg=cagr(s,"rev")
        if not finite(eg):eg=cagr(s,"ni")
        if finite(eg) and finite(rg):growth=min(eg,rg)
        basis="P/E";lo,hi=6.,30.;growth_cap=.12
    if not positive(base):return reject("missing_positive_per_share_basis")
    if not finite(growth):return reject("missing_growth_basis")
    peers=[v for symbol,v in groups.get(comparable_key(s),[]) if symbol!=s.get("s")]
    if len(peers)<4:return reject("insufficient_comparable_peers")
    m=median(peers)
    # Avoid extrapolating extreme growth or an extreme peer market multiple.
    g=clamp(growth,-.10,growth_cap)
    dy=(s.get("intelligence") or {}).get("dividendYield")
    dps=s["px"]*dy if finite(dy) and 0<=dy<=.20 else None
    # No invented dividends. Known current non-payer can explicitly be 0.
    variants=[("conservative",clamp(g-.04,-.15,growth_cap),clamp(.8*m,lo,hi),.12),
              ("base",g,clamp(m,lo,hi),.10),
              ("optimistic",clamp(g+.04,-.10,growth_cap),clamp(1.2*m,lo,hi),.08)]
    rows=[{"name":name,"growth":gg,"exitMultiple":mm,"discount":dd,"price":pv(base,gg,mm,dd,dps)} for name,gg,mm,dd in variants]
    # Finite and ordered by construction, reject pathological inputs.
    if not all(positive(x["price"]) for x in rows):return reject("invalid_scenario")
    entry=rows[1]["price"]*(1-MARGIN)
    return {**out,"status":"verified_basis" if known else "provisional","basis":basis,"perShare":base,"source":source,
            "growthInput":growth,"peerMedian":m,"peerCount":len(peers),"dividendIncluded":dps is not None,"dividendPerShare":dps,
            "scenarios":rows,"low":rows[0]["price"],"mid":rows[1]["price"],"high":rows[2]["price"],"entryMax":entry,
            "price":s["px"],"discountToBase":1-s["px"]/rows[1]["price"]}

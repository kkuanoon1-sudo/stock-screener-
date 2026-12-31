"""Annual filing cross-checks. No fabricated EPS or currency conversion of per-share data."""
import json, math, os, re, time, urllib.request
from datetime import date, timedelta
from pathlib import Path
from collections import Counter

def finite(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)
def day(x):
    try:return date.fromisoformat(x)
    except (TypeError,ValueError):return None

def valid_record(r, asof):
    if not isinstance(r,dict):return False
    filed=day(r.get("filed")); rows=r.get("rows")
    if (not filed or not 0<=(asof-filed).days<=550 or not isinstance(rows,list) or len(rows)<3
        or not isinstance(r.get("source"),str) or not r["source"].startswith("https://")
        or not r.get("currency") or r.get("basis")!="diluted_common_same_filing"):return False
    if not all(isinstance(x,dict) and day(x.get("end")) and day(x["end"])<filed and finite(x.get("eps")) and finite(x.get("revenue")) and x["revenue"]>0 for x in rows):return False
    dates=sorted(day(x["end"]) for x in rows)
    return len(set(dates))==len(dates) and all(330<=(b-a).days<=400 for a,b in zip(dates,dates[1:]))

def audit(s, records, asof):
    """Return traceable verification; fill EPS only for matching comparable fiscal periods.
    Non-matching data remains in the original provider series; real conflicts block alerts.
    """
    f=s.get("fin") or {}; periods=f.get("periods") or []
    orig=list(f.get("eps") or []); revenue=f.get("rev") or []
    result={"status":"unverified","source":None,"filed":None,"epsSource":"Yahoo" if any(finite(v) for v in orig) else "missing","matched":0,"issues":[]}
    if s.get("seg") in ("crypto","etf") or s.get("quoteType")=="ETF":return {**result,"status":"not_applicable"}
    if not periods or len(periods)!=len(revenue) or not all(day(p) for p in periods):return result
    if len(orig)!=len(periods):orig=[None]*len(periods)
    r=records.get(s.get("s"))
    if not valid_record(r,asof):return result
    if r["currency"]!=s.get("fcur") or r["currency"]!=(s.get("pcur") or s.get("cur")):
        result["issues"].append("currency_or_share_basis_unverified");return result
    filed=day(r["filed"])
    if any(int(filed.strftime("%Y%m%d"))<d<=int(asof.strftime("%Y%m%d")) for d in s.get("splitDays",[]) if isinstance(d,int)):
        result["issues"].append("split_after_filing");return result
    result.update(source=r["source"],filed=r["filed"],epsSource="filing",issuer=r.get("issuer"),matchedPeriods=[])
    filled=[None]*len(periods);rev_conflicts=[];eps_conflicts=[]
    # A provider month-end may differ from the actual fiscal date by up to 7 days.
    # Only unique, same month/year matches, never align a quarterly or adjacent period.
    for i,p in enumerate(periods):
        end=day(p)
        matches=[x for x in r["rows"] if day(x["end"]).year==end.year and day(x["end"]).month==end.month and abs((day(x["end"])-end).days)<=7]
        if len(matches)!=1:continue
        row=matches[0];filled[i]=row["eps"]
        result["matchedPeriods"].append({"providerEnd":p,"filingEnd":row["end"],"filingRevenue":row["revenue"],"filingEPS":row["eps"]})
        if not finite(revenue[i]) or abs(revenue[i]-row["revenue"])/row["revenue"]>.01:rev_conflicts.append(p)
        # Rounding only; a unit/split difference must be reviewed, not silently accepted.
        if finite(orig[i]) and abs(orig[i]-row["eps"])>max(.02,.02*abs(row["eps"])):eps_conflicts.append(p)
    result["matched"]=sum(finite(v) for v in filled)
    if not any(finite(v) for v in filled):return {**result,"status":"unverified","epsSource":"Yahoo" if any(finite(v) for v in orig) else "missing"}
    # Do not combine EPS from different split bases; only use a same-filing series.
    f["eps"]=filled
    result["issues"] += ["revenue_mismatch:"+p for p in rev_conflicts]+["eps_mismatch:"+p for p in eps_conflicts]
    result["status"]="conflict" if rev_conflicts or eps_conflicts else "verified" if len(filled)>=3 and all(finite(v) for v in filled[-3:]) else "partial"
    if result["status"]=="conflict": f["eps"]=[None]*len(periods)
    return result

def extract_companyfacts(payload, cik, asof):
    """Only same-accession, full-year US-GAAP USD and USD/share rows; reject ambiguous facts."""
    if str(payload.get("cik","")).lstrip("0")!=str(cik).lstrip("0"):return None
    facts=(payload.get("facts") or {}).get("us-gaap") or {}
    def rows(tag,unit):
        out={}
        for x in ((facts.get(tag) or {}).get("units") or {}).get(unit,[]):
            a,b,fl=day(x.get("start")),day(x.get("end")),day(x.get("filed"))
            acc=x.get("accn")
            if (not a or not b or not fl or not b<fl<=asof or not 330<=(b-a).days<=400 or x.get("form")!="10-K" or not isinstance(acc,str)
                or not re.fullmatch(r"\d{10}-\d{2}-\d{6}",acc) or not finite(x.get("val"))):continue
            out.setdefault((acc,x["filed"],x["end"]),set()).add(x["val"])
        return {k:next(iter(v)) for k,v in out.items() if len(v)==1}
    eps=rows("EarningsPerShareDiluted","USD/shares")
    if not eps:return None
    # Never fall back to an older filing to disguise a missing latest-year comparative.
    acc,filed=max({(k[0],k[1]) for k in eps},key=lambda k:(k[1],k[0]))
    for tag in ("RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet"):
        rev=rows(tag,"USD")
        rr=[{"end":k[2],"eps":v,"revenue":rev[k]} for k,v in eps.items() if k[:2]==(acc,filed) and k in rev and rev[k]>0]
        rr.sort(key=lambda x:x["end"])
        record={"issuer":payload.get("entityName"),"currency":"USD","basis":"diluted_common_same_filing","filed":filed,
                "source":f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{acc}-index.htm","rows":rr[-3:]}
        if valid_record(record,asof):return record
    return None

def read(path):
    try:return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError,ValueError):return {}

def automatic_records(stocks, cache_file, asof, user_agent=None):
    """Optional SEC transport. Requires an operator-provided contact in User-Agent.
    Sequential <= 4 req/s, cached normalized records, stop on a network error.
    """
    ua=user_agent or os.getenv("SEC_USER_AGENT","")
    if "@" not in ua:return {}
    cache=read(cache_file)
    if not isinstance(cache,dict):cache={}
    result={}
    def get(url):
        time.sleep(.25)
        req=urllib.request.Request(url,headers={"User-Agent":ua,"Accept":"application/json"})
        with urllib.request.urlopen(req,timeout=12) as r:return json.load(r)
    symbols=[s for s in stocks if s.get("country")=="United States" and s.get("fcur")=="USD" and (s.get("pcur") or s.get("cur"))=="USD" and s.get("quoteType")=="EQUITY" and s.get("seg") not in ("bank","fin","reit","etf","crypto") and re.fullmatch(r"[A-Z]+",s.get("s",""))]
    # Only one request per CIK per week; limit first-run overhead to 20 per refresh.
    pending=[]
    for s in symbols:
        sym=s["s"];x=cache.get(sym,{})
        checked=day(x.get("checked"))
        if checked and 0<=(asof-checked).days<7:
            if valid_record(x.get("record"),asof):result[sym]=x["record"]
        else:pending.append(sym)
    if pending:
        try:
            mapping=get("https://www.sec.gov/files/company_tickers.json")
            by={str(x.get("ticker","")):x.get("cik_str") for x in mapping.values()}
            counts=Counter(by.values())
            for sym in pending[:20]:
                cik=by.get(sym)
                # Avoid multi-share-class ambiguity, foreign filings, ADRs.
                if not isinstance(cik,int) or counts[cik]!=1:
                    cache[sym]={"checked":asof.isoformat(),"record":None};continue
                payload=get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")
                rec=extract_companyfacts(payload,cik,asof)
                cache[sym]={"checked":asof.isoformat(),"record":rec}
                if rec:result[sym]=rec
        except Exception as exc:
            print("SEC annual verification unavailable:",type(exc).__name__)
    p=Path(cache_file);p.parent.mkdir(parents=True,exist_ok=True);temp=p.with_suffix(".tmp")
    temp.write_text(json.dumps(cache,allow_nan=False),encoding="utf-8");temp.replace(p)
    return result

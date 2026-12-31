"""Cross-check confirmed daily closes against Stooq (independent source), US tickers."""
import json, sys, csv, io, urllib.request, math
D=json.load(open(sys.argv[1])); out={}
syms=[s for s in D["stocks"] if "." not in s["s"] and "-" not in s["s"]][:25]
for s in syms:
    try:
        url=f"https://stooq.com/q/d/l/?s={s['s'].lower()}.us&i=d"
        txt=urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0"}),timeout=20).read().decode()
        rows={r["Date"].replace("-",""):float(r["Close"]) for r in csv.DictReader(io.StringIO(txt)) if r.get("Close") not in (None,"","N/D")}
        days=s.get("d") or []
        diffs=[]
        for dd,c in zip(days[-60:],s["c"][-60:]):
            x=rows.get(str(dd))
            if x: diffs.append(abs(c/x-1))
        missing=sum(1 for dd in days[-60:] if str(dd) not in rows)
        out[s["s"]]={"compared":len(diffs),"maxDiffPct":round(100*max(diffs),3) if diffs else None,
                     "medDiffPct":round(100*sorted(diffs)[len(diffs)//2],4) if diffs else None,"missingOnStooq":missing,
                     "lastYahoo":days[-1] if days else None,"lastStooq":max(rows) if rows else None}
    except Exception as e:
        out[s["s"]]={"error":str(e)[:120]}
print(json.dumps(out,indent=1))

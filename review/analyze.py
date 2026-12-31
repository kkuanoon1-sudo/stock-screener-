"""Independent review of each phase on the same day's real Yahoo data.
Usage: python analyze.py OUTDIR p0 p1 p2 p3   (p0 = current main)"""
import sys, os, json, importlib, subprocess, time, math, statistics, collections, traceback
OUT = sys.argv[1]; DIRS = sys.argv[2:]
NOW = time.time()

def mkt(sym):
    if sym.endswith("-USD"): return "CRYPTO"
    for suf, m in ((".BK","TH"),(".HK","HK"),(".SS","CN"),(".SZ","CN")):
        if sym.endswith(suf): return m
    return "US"

def fin(x): return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)

# ---- independent indicator implementations (not copied from the PRs) ----
def my_rsi(c,p=14):
    if len(c)<=p: return None
    gains=[max(c[i]-c[i-1],0) for i in range(1,len(c))]; losses=[max(c[i-1]-c[i],0) for i in range(1,len(c))]
    ag=sum(gains[:p])/p; al=sum(losses[:p])/p
    for g,l in zip(gains[p:],losses[p:]): ag=(ag*(p-1)+g)/p; al=(al*(p-1)+l)/p
    if al==0: return 100.0 if ag>0 else 50.0
    return 100-100/(1+ag/al)

def my_atr(c,h,l,p=14):
    if not h or len(h)!=len(c): return None
    tr=[max(h[i]-l[i],abs(h[i]-c[i-1]),abs(l[i]-c[i-1])) for i in range(1,len(c))]
    a=sum(tr[:p])/p
    for x in tr[p:]: a=(a*(p-1)+x)/p
    return a

def analyze(d):
    res={"dir":d}
    sys.path.insert(0,os.path.abspath(d)); cwd=os.getcwd(); os.chdir(d)
    for m in ("update_data","investment","backtest"): sys.modules.pop(m,None)
    try:
        u=importlib.import_module("update_data")
        D=json.load(open("data/stocks.json"))
        stocks=D["stocks"]; fx=D.get("fx") or {}
        R=u.load_rules()
        res["builtAt"]=D.get("builtAt"); res["lastPriceDay"]=D.get("lastPriceDay"); res["n"]=len(stocks)
        by=collections.defaultdict(lambda: collections.Counter())
        rows=[]
        new=hasattr(u,"price_fresh")
        for s in stocks:
            m=mkt(s["s"]); C=by[m]; C["n"]+=1
            try:
                t=u.tech(s) if new else u.tech(s["c"])
                st=u.status(t,R); lv=u.levels(t,st,R)
            except Exception as e:
                rows.append({"s":s["s"],"err":repr(e)}); C["err"]+=1; continue
            fp=u.fund_pass(s,R,fx)
            ff=u.fund_fresh(s,NOW) if new else True
            pf=u.price_fresh(s,NOW) if new else True
            fund=fp and ff and s.get("seg")!="crypto"
            ready=fund and st=="turn"
            rr=None
            if new:
                rr=u.actual_rr(lv,s.get("px"))
                timing=pf and st=="turn" and rr is not None and s["px"]>=lv["entry"] and rr>=R["minActualRR"]
                ready=fund and timing
                if hasattr(u,"intelligence_ready"):
                    ready=ready and u.intelligence_ready(s,R) and u.confirm_technical(s,R)
            h=u.hist_ok(s)
            C["st_"+st]+=1; C["fund"]+=fund; C["ready"]+=ready; C["priceFresh"]+=bool(pf); C["fundFresh"]+=bool(ff)
            C["hist_"+str(h)]+=1
            for k in ("roe","pm","revG","de","fcf","pe","fpe","pb","mcap"):
                if not fin(s.get(k)): C["miss_"+k]+=1
            intel=s.get("intelligence") or {}
            if intel:
                if fin(intel.get("score")): C["intelScored"]+=1
                if intel.get("eligible"): C["intelEligible"]+=1
                if fin(intel.get("score")) and intel["score"]>=R.get("minQualityScore",70) and (intel.get("coverage") or 0)>=R.get("minCoverage",75): C["intelPass"]+=1
            # indicator cross-check vs independent implementation
            c=s["c"]; my=my_rsi(c[-400:]) if new else my_rsi(c)
            if fin(my) and fin(t.get("rsi")) and abs(my-t["rsi"])>1e-6: C["rsiMismatch"]+=1
            if new:
                ma=my_atr(c,s.get("h") or [],s.get("l") or [])
                if fin(ma) and fin(t.get("atr")) and abs(ma-t["atr"])/ma>1e-9: C["atrMismatch"]+=1
                if fin(t.get("atr")) and fin(s.get("px")): pass
            rows.append({"s":s["s"],"m":m,"seg":s.get("seg"),"st":st,"fund":fund,"fundPassRaw":fp,"ready":ready,"hist":h,
                         "lv":{k:v for k,v in lv.items() if fin(v)},"rr":rr,"px":s.get("px"),"last":c[-1],
                         "lastDay":u.last_date(s),"qAt":s.get("qAt"),"quoteDay":s.get("quoteDay"),"fAt":s.get("fAt"),
                         "finYears":(s.get("fin") or {}).get("years"),"periods":(s.get("fin") or {}).get("periods"),
                         "rev":(s.get("fin") or {}).get("rev"),"ni":(s.get("fin") or {}).get("ni"),
                         "intelScore":intel.get("score"),"intelCov":intel.get("coverage"),"profile":intel.get("profile"),
                         "fcur":s.get("fcur"),"cur":s.get("cur"),"pcur":s.get("pcur"),"mcap":s.get("mcap"),"fcf":s.get("fcf"),
                         "pe":s.get("pe"),"fpe":s.get("fpe"),"roe":s.get("roe"),"pm":s.get("pm"),"de":s.get("de"),
                         "fcfYield":((intel.get("categories") or {}).get("valuation") or {}).get("metrics")})
        res["byMarket"]={k:dict(v) for k,v in by.items()}
        res["signals"]={"active":len((D.get("signals") or {}).get("active") or []),
                        "log":[x.get("t") for x in ((D.get("signals") or {}).get("log") or [])[:40]]}
        res["rules"]=R
        bt=D.get("backtest")
        if bt: res["backtest"]={k:bt.get(k) for k in ("tested","skipped","markets","forward","costPerSide")}
        # JS parity on the same data
        try:
            js=json.loads(subprocess.check_output(["node",os.path.join(cwd,"rv/review/probe.js"),"index.html","data/stocks.json",str(NOW)],timeout=300))
            jm={x["s"]:x for x in js}; diffs=[]
            for r in rows:
                j=jm.get(r["s"])
                if not j or "err" in r: continue
                for k in ("st","fund","ready"):
                    if j.get(k)!=r[k]: diffs.append((r["s"],k,r[k],j.get(k)))
                for k,v in r["lv"].items():
                    jv=(j.get("lv") or {}).get(k)
                    if not fin(jv) or abs(jv-v)>1e-9*max(1,abs(v)): diffs.append((r["s"],"lv."+k,v,jv))
            res["jsParityDiffs"]=diffs[:60]; res["jsParityDiffCount"]=len(diffs)
            unk=collections.Counter(); fail=collections.Counter(); onlyMissing=[]
            for j in js:
                for x in j.get("unknown") or []: unk[x]+=1
                for x in j.get("failed") or []: fail[x]+=1
                if j.get("app") and not j.get("failed") and j.get("unknown"): onlyMissing.append(j["s"])
            res["jsUnknownTop"]=unk.most_common(15); res["jsFailedTop"]=fail.most_common(15)
            res["excludedOnlyByMissing"]=onlyMissing
            res["jsReady"]=[j["s"] for j in js if j.get("ready")]
        except Exception as e:
            res["jsError"]=repr(e)[:500]
        res["rows"]=rows
    except Exception:
        res["error"]=traceback.format_exc()[-3000:]
    finally:
        os.chdir(cwd); sys.path.pop(0)
    return res

os.makedirs(OUT,exist_ok=True)
summary={}
for d in DIRS:
    r=analyze(d)
    json.dump(r,open(os.path.join(OUT,f"{d}.json"),"w"),ensure_ascii=False,default=str)
    summary[d]={k:v for k,v in r.items() if k!="rows"}
json.dump(summary,open(os.path.join(OUT,"summary.json"),"w"),ensure_ascii=False,indent=1,default=str)
print(json.dumps({d:{"n":s.get("n"),"err":bool(s.get("error")),"jsDiff":s.get("jsParityDiffCount"),"byMarket":s.get("byMarket")} for d,s in summary.items()},ensure_ascii=False)[:6000])

"""Price-only historical replay + forward-only archived stock-selection signals.

No today's fundamentals are used to select historical trades. Cash simulation per
symbol, not portfolio allocation; daily OHLC cannot reveal the intraday order.
"""
import hashlib, json, math
from datetime import datetime, timezone, timedelta
from statistics import median, mean

COST = .001  # assumed 0.10% per side, configurable in CLI/report, not broker quote
VERSION = 1
# Yahoo returns only one daily bar for ^SET.BK, so Thailand uses the SET50 ETF (TDEX.BK, price only).
BENCHMARKS = {"US":"SPY", "TH":"TDEX.BK", "HK":"2800.HK", "CN":"510300.SS"}

def rules_key(rules,cost=COST):
    trade_rules={k:v for k,v in rules.items() if k not in ("minLongScore","minLongCoverage","longTermAlerts")}
    return hashlib.sha256(json.dumps({"version":VERSION,"rules":trade_rules,"cost":cost},sort_keys=True).encode()).hexdigest()[:16]

def daydate(day):
    return datetime.strptime(str(day),"%Y%m%d").date()

def valid_history(h):
    if not isinstance(h,dict):return False
    d=h.get("d") or []
    if len(d)<264 or any(a>=b for a,b in zip(d,d[1:])):return False
    n=len(d)
    for k in ("o","h","l","c"):
        if len(h.get(k) or [])!=n or not all(isinstance(v,(int,float)) and math.isfinite(v) and v>0 for v in h[k]):return False
    return all(l<=min(o,c) and hi>=max(o,c) for o,hi,l,c in zip(h["o"],h["h"],h["l"],h["c"]))

def rr(lv,px):
    if not lv or "entry" not in lv or not lv["stop"]<px<lv["tp1"]:return None
    return (lv["tp1"]-px)/(px-lv["stop"])

def simulate(history,rules,cost=COST,start_day=None,decisions=None,split_days=None,prepared=None):
    """decisions=None runs historical technical-only replay. Otherwise only use
    actual archived signals and require observation BEFORE next daily bar open."""
    from update_data import tech,status,levels,PRICE_DAYS_KEEP
    from investment import technical_confirmation
    if not valid_history(history):return None
    if not 0<=cost<.05:raise ValueError("invalid per-side cost")
    d=history["d"];o,high,low,c=[history[k] for k in ("o","h","l","c")]
    v=history.get("v") or [];ts=history.get("ts") or []
    warm=263 if decisions is None else 1
    start=next((i for i in range(warm,len(d)) if start_day is None or d[i]>=start_day),len(d))
    if start>=len(d)-1:return None
    cash=1.;qty=0.;entry=None;pending=None;trades=[];peak=1.;mdd=0.;exposure=0
    split_days=set(split_days or [])

    def exit_trade(i,px,why):
        nonlocal cash,qty,entry
        cash=qty*px*(1-cost)
        net=cash/entry["capital"]-1
        trades.append({"signalDay":entry["signalDay"],"entryDay":entry["day"],"entryPrice":entry["px"],
                       "exitDay":d[i],"exitPrice":px,"reason":why,"netReturn":net,"barsHeld":i-entry["i"]+1})
        qty=0.;entry=None

    def mark(i):
        nonlocal peak,mdd
        equity=qty*c[i]*(1-cost) if qty else cash
        peak=max(peak,equity);mdd=max(mdd,1-equity/peak)

    for i in range(start,len(d)):
        if pending and not qty:
            lv,signal_day,observed=pending
            # A quote/filing recorded after today's open cannot authorize today's trade.
            known_before_open=decisions is None or (len(ts)==len(d) and isinstance(ts[i],(int,float)) and observed<ts[i])
            r=rr(lv,o[i])
            if known_before_open and d[i] not in split_days and r is not None and o[i]>=lv["entry"] and r>=rules["minActualRR"]:
                entry={"i":i,"day":d[i],"signalDay":signal_day,"px":o[i],"capital":cash,"stop":lv["stop"],
                       "tp1":lv["tp1"],"tp2":lv["tp2"],"tp1Hit":False}
                qty=cash/(o[i]*(1+cost));cash=0.
            pending=None
        if qty:
            exposure+=1
            if d[i] in split_days:
                exit_trade(i,o[i],"split_review")
            elif o[i]<=entry["stop"]:
                exit_trade(i,o[i],"gap_stop")
            elif o[i]>=entry["tp2"]:
                exit_trade(i,o[i],"gap_tp2")
            # Same-bar ambiguity: stop before TP. New break-even stop only next bar.
            elif low[i]<=entry["stop"]:
                exit_trade(i,entry["stop"],"stop")
            elif high[i]>=entry["tp2"]:
                exit_trade(i,entry["tp2"],"tp2")
            elif (daydate(d[i])-daydate(entry["day"])).days>=120:
                exit_trade(i,c[i],"expiry")
            elif not entry["tp1Hit"] and high[i]>=entry["tp1"]:
                entry["tp1Hit"]=True;entry["stop"]=entry["px"]
        mark(i)
        if qty or i==len(d)-1:
            continue
        if decisions is not None:
            sig=decisions.get(str(d[i]))
            if sig:
                lv=sig["levels"];observed=sig["at"]
                pending=(lv,d[i],observed)
            continue
        if prepared is not None:
            lv=prepared.get(d[i])
            if lv:pending=(lv,d[i],None)
            continue
        # All inputs end at i; fill can occur no earlier than the next open.
        a=max(0,i+1-PRICE_DAYS_KEEP)
        window={"c":c[a:i+1],"h":high[a:i+1],"l":low[a:i+1],"v":v[a:i+1] if len(v)==len(c) else []}
        t=tech(window)
        if status(t,rules)!="turn":continue
        if rules.get("confirmVolume") or rules.get("confirmMacd"):
            conf=technical_confirmation(window)
            vr=conf.get("volumeRatio");macd=conf.get("macd");ms=conf.get("macdSignal")
            if rules.get("confirmVolume") and (vr is None or vr<rules["minVolumeRatio"]):continue
            if rules.get("confirmMacd") and (macd is None or ms is None or macd<=ms):continue
        lv=levels(t,"turn",rules);r=rr(lv,c[i])
        if r is not None and c[i]>=lv["entry"] and r>=rules["minActualRR"]:
            pending=(lv,d[i],None)
    # Mark open positions to market; do not increase closed-trade counts or invent an exit.
    terminal=qty*c[-1]*(1-cost) if qty else cash
    n=len(trades);wins=sum(t["netReturn"]>0 for t in trades)
    return {"start":d[start],"end":d[-1],"sessions":len(d)-start,
            "return":terminal-1,"buyHold":c[-1]*(1-cost)/(o[start]*(1+cost))-1,
            "maxDrawdown":mdd,"trades":n,"wins":wins,"winRate":wins/n if n else None,
            "avgTrade":mean(t["netReturn"] for t in trades) if n else None,
            "earlyStops":sum(t["reason"] in ("stop","gap_stop") and t["netReturn"]<0 and t["barsHeld"]<=10 for t in trades),
            "exposureSessions":exposure,
            "open":bool(qty),"recentTrades":trades[-10:]}

def benchmark_return(history,start,end):
    if not valid_history(history):return None
    ds=history["d"];cs=history["c"]
    i=next((i for i,d in enumerate(ds) if d>=start),None)
    j=next((i for i in range(len(ds)-1,-1,-1) if ds[i]<=end),None)
    if i is None or j is None or i>=j:return None
    if (daydate(ds[i])-daydate(start)).days>7 or (daydate(end)-daydate(ds[j])).days>7:return None
    return cs[j]/history["o"][i]-1

def capture_signals(stocks,fx,rules,archive,now):
    from update_data import tech,status,levels,price_fresh,fund_fresh,fund_pass,intelligence_ready,confirm_technical,actual_rr,last_date
    from investment import regime
    key=rules_key(rules); group=archive.setdefault(key,{"startedAt":now,"rules":rules,"signals":{}})
    for s in stocks:
        if regime(s) in ("crypto","etf") or not price_fresh(s,now) or not fund_fresh(s,now):continue
        if not fund_pass(s,rules,fx) or not intelligence_ready(s,rules) or not confirm_technical(s,rules):continue
        if len(s.get("c") or [])<30:continue
        t=tech(s)
        if status(t,rules)!="turn":continue
        lv=levels(t,"turn",rules);px=s.get("px");r=actual_rr(lv,px)
        if r is None or px<lv["entry"] or r<rules["minActualRR"]:continue
        day=str(last_date(s));records=group["signals"].setdefault(s["s"],{})
        records.setdefault(day,{"at":now,"levels":lv,"observedQuote":px,"quality":(s.get("intelligence") or {}).get("score")})
    return group

def report(stocks,benchmark_histories,rules,cache,archive,now,cost=COST):
    from investment import region,regime
    key=rules_key(rules,cost); group=archive.get(key) or {}
    previous=cache if cache.get("key")==key else {}
    old=previous.get("results") or {}; current={}
    asof=datetime.fromtimestamp(now,timezone.utc).date()
    start_day=int((asof-timedelta(days=3*365)).strftime("%Y%m%d"))
    rows=[];forward=[];skipped=0
    for s in stocks:
        if regime(s) in ("crypto","etf"):continue
        h=s.get("history")
        if not valid_history(h):skipped+=1;continue
        sym=s["s"];last_day=h["d"][-1]
        # Recompute when a completed daily bar or rolling 3-year start changes.
        digest=hashlib.sha256(json.dumps([h,s.get("splitDays")],separators=(",",":"),sort_keys=True).encode()).hexdigest()[:16]
        tag=[key,last_day,start_day,digest]
        prev=old.get(sym,{})
        r=prev.get("result") if prev.get("tag")==tag else simulate(h,rules,cost,start_day=start_day,split_days=s.get("splitDays"))
        if not r:skipped+=1;continue
        current[sym]={"tag":tag,"result":r}
        reg=region(s);bench=BENCHMARKS.get(reg)
        bm=benchmark_return(benchmark_histories.get(bench),r["start"],r["end"]) if bench else None
        rows.append({"symbol":sym,"market":reg,"benchmark":bench,"benchmarkReturn":bm,**r})
        archived=(group.get("signals") or {}).get(sym,{})
        if archived:
            f=simulate(h,rules,cost,start_day=min(int(d) for d in archived),decisions=archived,split_days=s.get("splitDays"))
            if f:forward.append({"symbol":sym,"market":reg,**f})
    def med(rs,k):
        v=[r[k] for r in rs if r.get(k) is not None];return median(v) if v else None
    markets=[]
    for k in sorted(set(r["market"] for r in rows)):
        rs=[r for r in rows if r["market"]==k]
        paired=[r for r in rs if r.get("benchmarkReturn") is not None]
        trades=sum(r["trades"] for r in rs);wins=sum(r["wins"] for r in rs)
        markets.append({"market":k,"symbols":len(rs),"trades":trades,"winRate":wins/trades if trades else None,
            "medianReturn":med(rs,"return"),"medianBuyHold":med(rs,"buyHold"),
            "benchmark":BENCHMARKS.get(k),"medianBenchmark":med(paired,"benchmarkReturn"),
            "medianExcess":median([r["return"]-r["benchmarkReturn"] for r in paired]) if paired else None,
            "benchmarkCoverage":len(paired),"medianDrawdown":med(rs,"maxDrawdown"),
            # Symbols with no trade report 0% and pull the median toward zero; show traded ones separately.
            "symbolsWithTrades":sum(1 for r in rs if r["trades"]),
            "medianReturnTraded":med([r for r in rs if r["trades"]],"return"),
            "avgTradeReturn":(sum(r["avgTrade"]*r["trades"] for r in rs if r["trades"])/trades) if trades else None})
    out={"version":VERSION,"asOf":datetime.fromtimestamp(now,timezone.utc).isoformat(timespec="minutes"),
         "mode":"historical_technical_only","rulesKey":key,"rules":rules,"costPerSide":cost,"targetWindowYears":3,
         "tested":len(rows),"skipped":skipped,"markets":markets,"symbols":rows,
         "forward":{"startedAt":group.get("startedAt"),"recordedSignals":sum(len(x) for x in (group.get("signals") or {}).values()),
                    "testedSymbols":len(forward),"closedTrades":sum(r["trades"] for r in forward),"symbols":forward}}
    return out,{"key":key,"results":current}

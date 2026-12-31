"""Pre-registered price-only research. Chronological rolling train/test, no live rule switching.
Research inputs are completed OHLC, not current company fundamentals.
"""
from datetime import date,timedelta
from statistics import median
from bisect import bisect_right
import backtest as bt
from investment import regime,region,technical_confirmation,finite

VERSION=2
VARIANTS=("baseline","macd","macd_volume","two_closes")
MIN_TRADES=10

def folds(asof):
    begin=asof-timedelta(days=3*365)
    while begin+timedelta(days=365+182)<=asof:
        split=begin+timedelta(days=365);end=split+timedelta(days=182)
        yield begin,split,end
        begin+=timedelta(days=182)

def intday(d):return int(d.strftime("%Y%m%d"))

def prepare(h,rules,first_day):
    """One precompute per bar; only the prefix through that day's close is read."""
    from update_data import tech,status,levels,PRICE_DAYS_KEEP
    out={k:{} for k in VARIANTS};d=h["d"];v=h.get("v") or [];last_turn=False
    start=max(263,next((i for i,x in enumerate(d) if x>=first_day),len(d))-1)
    for i in range(start,len(d)):
        a=max(0,i+1-PRICE_DAYS_KEEP)
        w={k:h[k][a:i+1] for k in ("c","h","l")}
        w["v"]=v[a:i+1] if len(v)==len(d) else []
        t=tech(w);turned=status(t,rules)=="turn"
        prev=last_turn;last_turn=turned
        if not turned:continue
        lv=levels(t,"turn",rules);r=bt.rr(lv,w["c"][-1])
        if r is None or w["c"][-1]<lv["entry"] or r<rules["minActualRR"]:continue
        conf=technical_confirmation(w);macd=conf.get("macd");sig=conf.get("macdSignal");ratio=conf.get("volumeRatio")
        macd_ok=finite(macd) and finite(sig) and macd>sig
        vol_ok=finite(ratio) and ratio>=max(1.2,rules.get("minVolumeRatio",1.2))
        if (rules.get("confirmMacd") and not macd_ok) or (rules.get("confirmVolume") and not (finite(ratio) and ratio>=rules["minVolumeRatio"])):continue
        out["baseline"][d[i]]=lv
        if macd_ok:out["macd"][d[i]]=lv
        if macd_ok and vol_ok:out["macd_volume"][d[i]]=lv
        if prev:out["two_closes"][d[i]]=lv
    return out

def segment(h,start,end,rules,prepared,split_days,min_sessions):
    """[start, end). No entry/exit can cross a split boundary; cash reset each segment."""
    stop=bisect_right(h["d"],intday(end-timedelta(days=1)))
    hh={k:v[:stop] if isinstance(v,list) else v for k,v in h.items()}
    idx=next((i for i,d in enumerate(hh["d"]) if d>=intday(start)),stop)
    if idx<263 or stop-idx<min_sessions:return None
    # Match comparable windows, exclude late listings / missing large gaps.
    if (bt.daydate(hh["d"][idx])-start).days>10 or (end-bt.daydate(hh["d"][-1])).days>10:return None
    return bt.simulate(hh,rules,start_day=intday(start),prepared=prepared,split_days=split_days)

def summarise(rows):
    if not rows:return {"symbols":0,"trades":0,"medianReturn":None,"medianDrawdown":None,"meanReturn":None,"meanDrawdown":None,
                        "avgTrade":None,"symbolsWithTrades":0,"earlyStopRate":None,"winRate":None,"exposure":None,
                        "medianBenchmark":None,"meanBenchmark":None,"medianExcess":None,"benchmarkCoverage":0}
    n=sum(r["trades"] for r in rows);paired=[r for r in rows if finite(r.get("benchmarkReturn"))]
    # Most stock-periods have no trade (0%), so medians are usually 0 and hide the result.
    # Means over all stock-periods behave like an equal-weight basket that holds cash when idle.
    return {"symbols":len(rows),"trades":n,"medianReturn":median(r["return"] for r in rows),
            "meanReturn":sum(r["return"] for r in rows)/len(rows),"meanDrawdown":sum(r["maxDrawdown"] for r in rows)/len(rows),
            "avgTrade":sum(r["avgTrade"]*r["trades"] for r in rows if r["trades"])/n if n else None,
            "symbolsWithTrades":sum(1 for r in rows if r["trades"]),
            "meanBenchmark":sum(r["benchmarkReturn"] for r in paired)/len(paired) if paired else None,
            "medianDrawdown":median(r["maxDrawdown"] for r in rows),"earlyStopRate":sum(r["earlyStops"] for r in rows)/n if n else None,
            "winRate":sum(r["wins"] for r in rows)/n if n else None,"exposure":sum(r["exposureSessions"] for r in rows)/sum(r["sessions"] for r in rows),
            "medianBenchmark":median(r["benchmarkReturn"] for r in paired) if paired else None,
            "medianExcess":median(r["return"]-r["benchmarkReturn"] for r in paired) if paired else None,"benchmarkCoverage":len(paired)}

def choose(train):
    """Only training data; predeclared score mean return minus 0.5 x mean drawdown.
    Require a candidate not to worsen early stop rate and enough closed trades.
    If no evidence, retain baseline. Never choose with a holdout metric.
    """
    base=train["baseline"]
    if base["trades"]<MIN_TRADES:return "baseline"
    def objective(m):return m["meanReturn"]-.5*m["meanDrawdown"]
    best="baseline"
    for k in VARIANTS[1:]:
        a=train[k]
        if (a["trades"]>=MIN_TRADES and a["symbols"]==base["symbols"] and a["earlyStopRate"] is not None and base["earlyStopRate"] is not None
            and a["earlyStopRate"]<=base["earlyStopRate"] and objective(a)>objective(train[best])+1e-9):best=k
    return best

def report(stocks,benchmarks,rules,asof):
    fs=list(folds(asof))
    results=[{"train":{k:[] for k in VARIANTS},"test":{k:[] for k in VARIANTS}} for _ in fs]
    eligible=0
    for s in stocks:
        h=s.get("history")
        if regime(s) in ("crypto","etf") or not bt.valid_history(h) or not fs:continue
        eligible+=1
        prepared=prepare(h,rules,intday(fs[0][0]))
        for j,(start,split,end) in enumerate(fs):
            for key,a,b,min_s in (("train",start,split,180),("test",split,end,75)):
                rs={}
                for k in VARIANTS:
                    r=segment(h,a,b,rules,prepared[k],s.get("splitDays"),min_s)
                    if r is None:break
                    market=region(s);bm=bt.BENCHMARKS.get(market);r["benchmarkReturn"]=bt.benchmark_return(benchmarks.get(bm),r["start"],r["end"]) if bm else None
                    r["market"]=market;rs[k]=r
                if len(rs)==len(VARIANTS):
                    for k,r in rs.items():results[j][key][k].append(r)
    out=[];test_base=[];test_selected=[]
    for j,(start,split,end) in enumerate(fs):
        train={k:summarise(v) for k,v in results[j]["train"].items()}
        pick=choose(train);base=results[j]["test"]["baseline"];chosen=results[j]["test"][pick]
        test_base+=base;test_selected+=chosen
        out.append({"trainStart":start.isoformat(),"testStart":split.isoformat(),"testEndExclusive":end.isoformat(),"selected":pick,
                    "train":train,"testBaseline":summarise(base),"testSelected":summarise(chosen)})
    return {"version":VERSION,"asOf":asof.isoformat(),"rulesKey":bt.rules_key(rules),"mode":"technical_walk_forward","eligible":eligible,
            "status":"available" if any(r["testBaseline"]["symbols"] for r in out) else "insufficient",
            "folds":out,"baseline":summarise(test_base),"selected":summarise(test_selected),
            "markets":[{"market":m,"baseline":summarise([r for r in test_base if r["market"]==m]),"selected":summarise([r for r in test_selected if r["market"]==m])} for m in sorted({r["market"] for r in test_base})]}

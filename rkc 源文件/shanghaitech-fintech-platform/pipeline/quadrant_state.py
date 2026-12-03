"""Cross-market quadrants on the contest calendar, independent of GMM labels."""
import json
import math
import os
from typing import Literal

import numpy as np
import pandas as pd
from scipy.stats.contingency import association
from pipeline.database import DB_PATH, db_cursor, get_connection

Mode = Literal["2x2","gmm"]
DEFAULT = os.getenv("REGIME_MODEL", "2x2").lower()
if DEFAULT not in ("2x2","gmm"):
    raise ValueError("REGIME_MODEL must be 2x2 or gmm")
LABELS = ("复苏","过热","滞胀","衰退")
COLORS = ("#10b981","#f59e0b","#ef4444","#3b82f6")
ASSETS = ("沪深300","标普500","COMEX黄金","中债10Y","美债10Y")
WEIGHTS = ((.35,.40,.05,.10,.10),(.25,.25,.30,.10,.10),(.10,.10,.40,.20,.20),(.10,.15,.15,.30,.30))
TABLE = "ads_quadrant_daily"
THRESHOLD = .5


def direction(score, previous):
    if score >= THRESHOLD: return 1
    if score <= -THRESHOLD: return -1
    return previous


def classify(growth, inflation, previous):
    g=direction(growth,previous[0])
    i=direction(inflation,previous[1])
    if g is None or i is None:
        return None, (g,i)
    rid={(1,-1):0,(1,1):1,(-1,1):2,(-1,-1):3}[g,i]
    return rid,(g,i)


def evidence(growth,inflation):
    up=1/(1+math.exp(-max(-30,min(30,2*growth))))
    hot=1/(1+math.exp(-max(-30,min(30,2*inflation))))
    return [up*(1-hot),up*hot,(1-up)*hot,(1-up)*(1-hot)]


def simulate(overrides, row):
    if set(overrides)-{"growth","inflation"} or not all(math.isfinite(v) and abs(v)<=8 for v in overrides.values()):
        raise ValueError("2×2 接受 growth、inflation 两个标准化分数（−8 至 8）")
    g=overrides.get("growth",row["growth"])
    i=overrides.get("inflation",row["inflation"])
    rid,_=classify(g,i,(row["growth_sign"],row["inflation_sign"]))
    probs=evidence(g,i)
    return {"model":"2x2","predicted_regime_id":rid,"predicted_regime_label":LABELS[rid],
            "probabilities":{name:round(p*100,2) for name,p in zip(LABELS,probs)},
            "confidence":round(probs[rid],5),"recommended_allocation_pct":dict(zip(ASSETS,[100*x for x in WEIGHTS[rid]])),
            "applied_overrides":overrides,"as_of":row["trade_date"]}


def zscore(series):
    window=series.shift().rolling(756,min_periods=100)
    return ((series-window.mean())/window.std().replace(0,np.nan)).clip(-4,4)


def compute(conn):
    from pipeline.market_layers import observations, axis, REFERENCE
    from pipeline.feature_regime import _load_price_panel
    old=pd.read_sql("SELECT trade_date,regime_id FROM ads_market_regime WHERE model_version='v1.1' ORDER BY trade_date",conn,parse_dates=["trade_date"]).set_index("trade_date").regime_id
    if old.empty: raise ValueError("先运行原始行情和 GMM 画像流水线")
    panel=_load_price_panel(conn).loc["2002":old.index[-1]]
    days=panel.index
    releases=observations(conn,REFERENCE)
    ip=axis(releases,days,"ip").ip_score
    cpi=axis(releases,days,"cpi").cpi_score
    copper_gold=panel["COMEX铜期货"]/panel["COMEX黄金期货"]
    curve=panel["中国10年国债收益率"]-panel["中国1年国债收益率"]
    oil=panel["WTI原油"].where(panel["WTI原油"]>0)
    growth=pd.concat([zscore(copper_gold.pct_change(20,fill_method=None)),zscore(curve),zscore(ip)],axis=1)
    infl=pd.concat([zscore(oil.pct_change(20,fill_method=None)),zscore(cpi)],axis=1)
    axes=pd.DataFrame({"growth":growth.mean(axis=1),"inflation":infl.mean(axis=1)})
    smooth=axes.ewm(span=63,adjust=False,min_periods=20).mean().where(axes.notna())
    signs=(None,None)
    rows=[]
    for day,r in smooth.iterrows():
        if r.isna().any(): continue
        rid,signs=classify(r.growth,r.inflation,signs)
        if rid is None or day not in old.index: continue
        probs=evidence(r.growth,r.inflation)
        rows.append([day,rid,LABELS[rid],*probs,probs[rid],r.growth,r.inflation,*signs,
                     int(growth.loc[day].count()),int(infl.loc[day].count()),"train" if day.year<2022 else "test","2x2"])
    fields="trade_date regime_id regime_label prob_r0 prob_r1 prob_r2 prob_r3 confidence growth inflation growth_sign inflation_sign growth_inputs inflation_inputs dataset_split model".split()
    states=pd.DataFrame(rows,columns=fields).set_index("trade_date")
    if not states.index.equals(old.index): raise ValueError("存在无法识别的项目日期，检查预热、数据源与覆盖后再发布")
    panel=panel.loc[old.index]
    # Match the legacy portfolio's five-asset daily return conventions for the direct comparison.
    ret=pd.DataFrame({ASSETS[0]:panel[ASSETS[0]].pct_change(fill_method=None),ASSETS[1]:panel[ASSETS[1]].pct_change(fill_method=None),
                      ASSETS[2]:panel["COMEX黄金期货"].pct_change(fill_method=None),ASSETS[3]:-.08*panel["中国10年国债收益率"].diff(),
                      ASSETS[4]:-.08*panel["美国10年期国债收益率"].diff()}).fillna(0).clip(-.15,.15)
    rid=states.regime_id
    profiles=[]
    for k,name in enumerate(LABELS):
        sub=ret.loc[rid.eq(k)]
        profiles.append({"id":k,"label":name,"days":len(sub),"share_pct":round(100*len(sub)/len(ret),2),
                         "ann_return_pct":(sub.mean()*25200).round(2).to_dict()})
    w=pd.DataFrame(np.array(WEIGHTS)[rid],index=rid.index,columns=ASSETS).shift()
    benchmark=np.array([.30,.30,0,.20,.20])
    w.iloc[0]=benchmark
    net=(w*ret).sum(axis=1)-w.diff().abs().sum(axis=1)*.0005
    bench=ret@benchmark
    from pipeline.market_layers import us_price,block_indices
    rf=us_price(REFERENCE,"rates","observation_date","DGS3MO").reindex(net.index,method="ffill").shift()/100
    rf=(1+rf)**(net.index.to_series().diff().dt.days/365)-1
    split=net.index.year>=2022
    def metrics(series):
        excess=(series-rf.reindex(series.index)).dropna()
        ann=np.expm1(np.log1p(series).mean()*252)
        return {"legacy_ratio":round(float(ann/(series.std(ddof=0)*np.sqrt(252))),3),
                "excess_sharpe":round(float(excess.mean()/excess.std()*np.sqrt(252)),3)}
    eq=(panel["沪深300"]/panel["沪深300"].dropna().iloc[0]+panel["标普500"]/panel["标普500"].dropna().iloc[0])/2
    future=pd.concat([eq.shift(-j) for j in range(1,21)],axis=1).min(axis=1,skipna=False)/eq-1
    valid=future.dropna()
    hit=valid.le(-.03)
    def alert_stats(condition):
        mask=condition.loc[valid.index]
        n=int(mask.sum())
        prec=float(hit[mask].mean()) if n else None
        return {"eligible":len(valid),"hits":int(hit[mask].sum()),"triggers":n,"base_rate":round(hit.mean(),4),
                "precision":round(prec,4) if n else None,"lift":round(prec/hit.mean(),3) if n and hit.mean() else None}
    trailing_dd=eq.div(eq.rolling(20,min_periods=20).max()).sub(1)
    crossings=np.flatnonzero((trailing_dd.le(-.05)&trailing_dd.shift().gt(-.05)).to_numpy())
    episodes=[]
    for pos in crossings:
        if pos>=10 and (not episodes or pos-episodes[-1]>20):
            episodes.append(pos)
    def evidence_checks(condition):
        from scipy.stats import binomtest
        comparison=alert_stats(condition)
        mask=condition.loc[valid.index].to_numpy()
        flags=hit.to_numpy()
        rng=np.random.default_rng(123)
        # Resample calendar blocks first and then exclude incomplete outcome windows.
        idx=block_indices(len(rid),rng)
        eligible=rid.index.isin(valid.index)[idx]
        event=hit.reindex(rid.index,fill_value=False).to_numpy()[idx] & eligible
        on=condition.to_numpy()[idx] & eligible
        per=(on & event).sum(axis=1)/np.maximum(on.sum(axis=1),1)
        ratio=per/(event.sum(axis=1)/np.maximum(eligible.sum(axis=1),1))
        comparison["lift_ci"]=np.quantile(ratio,[.025,.975]).round(3).tolist()
        comparison["binom_p_iid_reference"]=float(binomtest(comparison["hits"],int(mask.sum()),flags.mean()).pvalue) if mask.any() else None
        leads=[]
        for pos in episodes:
            alerts=np.flatnonzero(condition.iloc[pos-10:pos].to_numpy())
            if len(alerts): leads.append(10-int(alerts[0]))
        comparison["episodes"]=len(episodes)
        comparison["early_warnings"]=len(leads)
        comparison["median_lead"]=float(np.median(leads)) if leads else None
        return comparison
    from pipeline.market_layers import block_indices
    alerts={name:evidence_checks(rid.eq(k)) for k,name in enumerate(LABELS)}
    alerts["GMM避险"]=evidence_checks(old.eq(3))
    # Reuse the original feature generator for the legacy alert definitions and masks.
    from pipeline.feature_regime import build_feature_matrix
    feats,_=build_feature_matrix(conn)
    shared_rules={"R_VOL_SPIKE_HS300":feats.hs300_vol20.gt(.28),"R_VOL_SPIKE_SPX":feats.spx_vol20.gt(.25),
                  "R_GOLD_SAFE_HAVEN":feats.gold_mom20.gt(.08)}
    shared_alerts={code:evidence_checks(flag.reindex(rid.index)) for code,flag in shared_rules.items()}
    split_returns={LABELS[k]:{"days":int(mask.sum()),"hs300_ann_pct":round(float(ret.loc[mask,ASSETS[0]].mean()*25200),2) if mask.any() else None}
                   for k in range(4) for mask in [old.eq(2)&rid.eq(k)]}
    changes=int(rid.ne(rid.shift()).sum()-1)
    # Only adjacent observed dates; off-diagonal changes in both axes are counted explicitly.
    counts=pd.crosstab(rid.shift(),rid).reindex(index=range(4),columns=range(4),fill_value=0)
    oos=rid.loc[split]
    sampled=block_indices(len(oos),np.random.default_rng(42))
    spreads=[]
    from itertools import combinations
    for asset in ASSETS:
        fwd=ret[asset].shift(-1).loc[oos.index]
        means=[]
        for k in range(4):
            arr=fwd.where(oos==k).to_numpy()[sampled]
            n=np.isfinite(arr).sum(axis=1)
            means.append(np.divide(np.nansum(arr,axis=1),n,out=np.full(len(n),np.nan),where=n>0))
        for a,b in combinations(range(4),2):
            delta=(means[a]-means[b])*10000
            ci=np.nanquantile(delta,[.025,.975]).round(2).tolist() if np.isfinite(delta).any() else None
            spreads.append({"asset":asset,"pair":[LABELS[a],LABELS[b]],"ci_bps":ci})
    diag={"labels":LABELS,"weights":dict(zip(LABELS,[dict(zip(ASSETS,w)) for w in WEIGHTS])),
          "rows":len(states),"start":str(states.index[0].date()),"end":str(states.index[-1].date()),
          "latest":states.iloc[-1].to_dict(),"profiles":profiles,"switches":changes,"mean_holding":round(len(rid)/(changes+1),2),
          "cramers_v":round(float(association(pd.crosstab(old,rid).to_numpy(),method="cramer")),4),
          "legacy_inflation_split":split_returns,"alert_validation":alerts,"shared_alerts":shared_alerts,"next_day_pairwise_ci":spreads,
          "annual_share":pd.crosstab(rid.index.year,rid,normalize="index").round(4).to_dict("index"),
          "transition_counts":counts.to_numpy().tolist(),"both_axes_switched":int(counts.loc[0,2]+counts.loc[2,0]+counts.loc[1,3]+counts.loc[3,1]),
          "backtest":{"strategy":metrics(net),"benchmark":metrics(bench),"oos_strategy":metrics(net[split]),"oos_benchmark":metrics(bench[split])},
          "available_components":states.groupby(["growth_inputs","inflation_inputs"]).size().rename("days").reset_index().to_dict("records")}
    diag["simulator"]={"model":"2x2","overrides":["growth","inflation"],"enter_z":THRESHOLD,"boundary_z":.3,
                       "method":"per-axis hysteresis; illustrative logistic evidence, not calibrated probabilities",
                       "anchor":{key:float(states.iloc[-1][key]) for key in ("growth","inflation","growth_sign","inflation_sign")}}
    corr_assets = ["沪深300","标普500","纳斯达克100","恒生指数","COMEX黄金期货","WTI原油","美元指数DXY","中国10年国债收益率","美国10年期国债收益率"]
    prices = panel[corr_assets]
    changes_daily = prices.where(prices > 0).pct_change(fill_method=None)
    for bond in corr_assets[-2:]:
        changes_daily[bond] = prices[bond].diff()
    def matrix_for(frame):
        result = frame.corr(min_periods=30).round(3)
        return result.astype(object).where(result.notna(), None).values.tolist()
    corr = {"latest_252d": matrix_for(changes_daily.tail(252))}
    for k in range(4):
        corr[f"regime_{k}"] = matrix_for(changes_daily.loc[rid.eq(k)])
    diag["correlation"] = {"assets": corr_assets, "matrix": corr["latest_252d"], "by_regime": corr}
    diag["days_per_switch"]=round(len(rid)/changes,2) if changes else None
    naive=np.argmax(states[["prob_r0","prob_r1","prob_r2","prob_r3"]].to_numpy(),axis=1)
    naive_w=pd.DataFrame(np.array(WEIGHTS)[naive],index=rid.index,columns=ASSETS).shift()
    naive_w.iloc[0]=benchmark
    naive_net=(naive_w*ret).sum(axis=1)-naive_w.diff().abs().sum(axis=1)*.0005
    diag["without_hysteresis"]={"switches":int((np.diff(naive)!=0).sum()),"recovery_share":round(float((naive==0).mean()),4),"strategy":metrics(naive_net)}
    train_counts=pd.crosstab(rid.loc[~split].shift(),rid.loc[~split]).reindex(index=range(4),columns=range(4),fill_value=0)
    matrix=train_counts.div(train_counts.sum(axis=1),axis=0).fillna(0).to_numpy()
    last=np.array([states.iloc[-1]["prob_r"+str(k)] for k in range(4)])
    diag["transition_matrix"]=matrix.round(5).tolist()
    diag["markov_forecast"]={"labels":LABELS,"t0":(100*last).round(2).tolist(),
                            "t5":(100*last@np.linalg.matrix_power(matrix,5)).round(2).tolist(),
                            "t20":(100*last@np.linalg.matrix_power(matrix,20)).round(2).tolist()}
    months=pd.crosstab(rid.index.strftime("%Y-%m"),rid,normalize="index").reindex(columns=range(4),fill_value=0)
    diag["regime_heatmap"]={"months":months.index.tolist(),"states":LABELS,"values":[[m,k,round(100*v,1)] for m,row in enumerate(months.to_numpy()) for k,v in enumerate(row)]}
    nav=pd.DataFrame({"strategy_nav":(1+net).cumprod(),"benchmark_nav":(1+bench).cumprod()})
    for key in ("strategy","benchmark"):
        balance=nav[key+"_nav"]
        nav[key+"_dd"]=100*(balance/balance.cummax()-1)
    weekly=nav.resample("W-FRI").last().dropna()
    diag["curves"]={**weekly.round(5).to_dict("list"),"dates":weekly.index.strftime("%Y-%m-%d").tolist()}
    diag["annualization"]="252 project dates/year; state profiles arithmetic mean daily return * 252"
    return states,diag


def rebuild(db=DB_PATH):
    conn=get_connection(db)
    try: states,diag=compute(conn)
    finally: conn.close()
    states=states.reset_index()
    states["trade_date"]=states.trade_date.dt.strftime("%Y-%m-%d")
    with db_cursor(db) as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS ads_quadrant_daily (trade_date TEXT PRIMARY KEY,regime_id INTEGER,regime_label TEXT,
             prob_r0 REAL,prob_r1 REAL,prob_r2 REAL,prob_r3 REAL,confidence REAL,growth REAL,inflation REAL,
             growth_sign INTEGER,inflation_sign INTEGER,growth_inputs INTEGER,inflation_inputs INTEGER,dataset_split TEXT,model TEXT)""")
        cur.execute("DELETE FROM ads_quadrant_daily")
        cur.executemany("INSERT INTO ads_quadrant_daily VALUES ("+",".join("?" for _ in states)+")",states.itertuples(index=False,name=None))
        cur.execute("INSERT OR REPLACE INTO ads_model_diagnostics(diag_key,payload_json) VALUES('quadrant',?)",(json.dumps(diag,ensure_ascii=False,allow_nan=False),))
        cur.execute("""INSERT OR IGNORE INTO alert_rule(rule_code,rule_name,severity,condition_json,enabled)
          VALUES ('R_QUADRANT_STAGFLATION','增长转弱、通胀上行（滞胀状态）','WARNING','{"metric":"quadrant_id","op":"==","threshold":2}',1)""")
    return diag


if __name__=="__main__":
    result=rebuild()
    print(json.dumps({key:result[key] for key in ("rows","profiles","switches","mean_holding","backtest","alert_validation","cramers_v","legacy_inflation_split")},ensure_ascii=False))


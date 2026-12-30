"""Build the U.S. growth/inflation and option-risk dashboard from dated releases."""
from __future__ import annotations

import argparse
from itertools import combinations
import json
import os
from pathlib import Path
import sqlite3
import tempfile

import numpy as np
import pandas as pd
from scipy.stats.contingency import association

from pipeline.database import DB_PATH, DATA_DIR
from pipeline.execution_validation import evaluate
from pipeline.market_events import event_study

LABELS = ["复苏", "过热", "衰退压力", "滞胀压力"]
REFERENCE = DATA_DIR / "reference"
DAY = pd.Timedelta(days=1)


def observations(conn, reference):
    sql = """SELECT occur_date AS release_date, indicator_name, fact_val AS value
             FROM dwd_macro_calendar WHERE fact_val IS NOT NULL AND
             (indicator_name LIKE '美国%工业产出月率%' OR indicator_name LIKE '美国%CPI月率%')"""
    rows = pd.read_sql(sql, conn, parse_dates=["release_date"])
    pattern = r"美国(\d{1,2})月(工业产出月率|CPI月率季调后|季调后CPI月率)(?:\(%\))?"
    parts = rows.indicator_name.str.extract("^" + pattern + "$")
    rows = rows.loc[parts[0].notna()].copy()
    month = parts.loc[rows.index, 0].astype(int)
    year = rows.release_date.dt.year - (month > rows.release_date.dt.month).astype(int)
    rows["period"] = year.astype(str) + "-" + month.astype(str).str.zfill(2)
    rows["series"] = np.where(parts.loc[rows.index, 1].eq("工业产出月率"), "ip", "cpi")
    rows["source"] = "竞赛经济日历"
    # The optional post-competition series starts in May 2026.
    if (reference / "releases.csv").is_file():
        extra = pd.read_csv(reference / "releases.csv", parse_dates=["release_date"])
        rows = pd.concat([rows, extra], ignore_index=True)
    rows = rows.sort_values("release_date")
    if rows.groupby(["series","period","release_date"]).value.nunique().gt(1).any():
        raise ValueError("同一指标、统计月和公布日有冲突值")
    return rows.drop_duplicates(["series","period"],keep="first")


def axis(rows, days, series):
    obs = rows.loc[rows.series.eq(series)].sort_values("period").copy()
    obs.index = pd.PeriodIndex(obs.period,freq="M")
    monthly = obs.value.reindex(pd.period_range(obs.index.min(),obs.index.max(),freq="M"))
    # Growth tracks output growth. Inflation tracks acceleration relative to the preceding quarter.
    score = monthly.rolling(3).mean()
    if series == "cpi":
        score = score - score.shift(3)
    score = score.round(8)
    # Enter a direction beyond a 0.10 percentage-point band, keep it within the band.
    direction = pd.Series(np.where(score >= .10,1.,np.where(score <= -.10,-1.,np.nan)),index=score.index)
    direction = direction.groupby(score.isna().cumsum()).ffill().where(score.notna())
    obs["score"], obs["direction"] = score, direction
    obs = obs.sort_values("release_date").set_index("release_date")
    obs["released"] = obs.index
    return obs[["value","score","direction","released"]].reindex(days,method="ffill",tolerance=45*DAY).add_prefix(series+"_")


def block_indices(n, rng, draws=600):
    starts = rng.integers(0,n,(draws,(n+19)//20))
    return ((starts[:,:,None]+np.arange(20))%n).reshape(draws,-1)[:,:n]


def validate(frame, regimes, close):
    sub=frame.loc["2022":regimes.index.max()].copy()
    sub["old"]=regimes.reindex(sub.index)
    known=sub.dropna(subset=["id","old"])
    tab=pd.crosstab(known.id,known.old)
    annual=pd.crosstab(sub.index.year,sub.label,normalize="index").round(4)
    transitions=pd.crosstab(sub.id.shift(),sub.id).reindex(index=range(4),columns=range(4),fill_value=0)
    switches=int(transitions.to_numpy().sum()-np.trace(transitions))
    # A one-day outcome, assigned to the preceding close. Do not cross the sample end.
    returns=close.loc[:regimes.index.max()].pct_change().shift(-1).reindex(sub.index)
    indices=block_indices(len(sub),np.random.default_rng(42))
    comparisons=[]
    ids=sub.id.to_numpy()
    for asset in returns.columns:
        r=returns[asset].to_numpy()
        means=[]
        for k in range(4):
            values=np.where(ids==k,r,np.nan)
            sampled=values[indices]
            count=np.isfinite(sampled).sum(axis=1)
            means.append(np.divide(np.nansum(sampled,axis=1),count,out=np.full(len(count),np.nan),where=count>0))
        for a,b in combinations(range(4),2):
            spread=(means[a]-means[b])*10000
            bounds=np.nanquantile(spread,[.025,.975])
            comparisons.append({"asset":asset,"pair":LABELS[a]+" − "+LABELS[b],"ci_bps":bounds.round(2).tolist()})
    return {"n":len(known),"cramers_v":round(float(association(tab.to_numpy(),method="cramer")),3),
            "annual_share":annual.to_dict("index"),"transition_counts":transitions.to_numpy().tolist(),
            "switches":switches,"two_axis_switches":int(sum(transitions.loc[k,3-k] for k in range(4))),
            "return_differences":comparisons}


def us_price(reference, name, date, value):
    raw=pd.read_csv(reference/(name+".csv"), encoding="utf-8-sig")
    idx=pd.to_datetime(raw[date],format="%m/%d/%Y" if date=="DATE" else "%Y-%m-%d")
    result=pd.Series(pd.to_numeric(raw[value],errors="coerce").to_numpy(),index=idx).dropna().sort_index()
    if not result.index.is_unique:
        raise ValueError("日期重复: "+name)
    return result


def risk_frame(reference, close):
    vix=us_price(reference,"VIX","DATE","CLOSE")
    term=us_price(reference,"VIX3M","DATE","CLOSE")
    short=us_price(reference,"VIX9D","DATE","CLOSE")
    days=close.index
    result=pd.DataFrame({"vix":vix,"vix_term_slope":vix/term-1,"vix9d_ratio":short/vix},index=days)
    result["rv20"]=close.pct_change().rolling(20).std()*np.sqrt(252)
    result["vrp_proxy"]=(result.vix/100)**2-result.rv20**2
    qvix=pd.read_csv(reference/"QVIX.csv",encoding="gbk",usecols=[0,4])
    qvix.columns=["date","value"]
    qvix.index=pd.to_datetime(qvix.date,errors="coerce")
    cn=pd.to_numeric(qvix.value,errors="coerce").dropna().sort_index()
    cn=cn.loc[cn.gt(0) & cn.index.notna()].groupby(level=0).last()
    cn=cn.to_frame("cn_qvix_50etf")
    cn["cn_qvix_percentile"]=cn.cn_qvix_50etf.rolling(756,min_periods=504).rank(pct=True)
    cn["cn_quote_date"]=cn.index
    for key in ("vix","vix_term_slope","vix9d_ratio","vrp_proxy"):
        result[key+"_percentile"]=result[key].rolling(756,min_periods=504).rank(pct=True)
    return result.join(cn.reindex(days,method="ffill",tolerance=5*DAY)),cn


def records(frame):
    frame=frame.copy()
    for col in frame.select_dtypes(include=["datetime","datetimetz"]):
        frame[col]=frame[col].dt.strftime("%Y-%m-%d")
    frame.index.name="date"
    frame=frame.reset_index()
    frame["date"]=frame.date.dt.strftime("%Y-%m-%d")
    return json.loads(frame.to_json(orient="records",double_precision=5))


def build(db, reference):
    with sqlite3.connect(Path(db).resolve().as_uri()+"?mode=ro",uri=True) as conn:
        rows=observations(conn,reference)
        raw=pd.read_sql("SELECT trade_date,asset_name,value FROM dwd_asset_price WHERE asset_name IN ('标普500','沪深300','COMEX黄金期货')",conn,parse_dates=["trade_date"])
        panel=raw.pivot(index="trade_date",columns="asset_name",values="value").sort_index()
        regimes=pd.read_sql("SELECT trade_date,regime_id FROM ads_market_regime WHERE model_version='v1.1'",conn,parse_dates=["trade_date"]).set_index("trade_date").regime_id.sort_index()
    spx=panel["标普500"].dropna()
    ext=us_price(reference,"sp500","observation_date","SP500")
    common=spx.index.intersection(ext.index)[-20:]
    if len(common)<10 or (spx.loc[common]/ext.loc[common]-1).abs().max()>.005:
        raise ValueError("标普续更源和官方样本衔接不一致")
    spx=pd.concat([spx,ext.loc[ext.index>spx.index.max()]]).loc["2005":]
    dates=spx.index
    frame=axis(rows,dates,"ip").join(axis(rows,dates,"cpi"))
    valid=frame.ip_direction.notna() & frame.cpi_direction.notna()
    frame["id"]=(2*frame.ip_direction.lt(0).astype(int)+frame.cpi_direction.gt(0).astype(int)).where(valid)
    frame["label"]=frame.id.map(dict(enumerate(LABELS))).fillna("资料不足")
    frame["boundary"]=(frame.ip_score.abs()<.10)|(frame.cpi_score.abs()<.10)
    risk,cn=risk_frame(reference,spx)
    frame=frame.join(risk)
    official=regimes.index.max()
    # Use native asset close-to-next-close outcomes, start dates aligned to U.S. observation grid.
    prices=panel.reindex(dates)
    result={"official_end":str(official.date()),"as_of":str(dates[-1].date()),"last_five":records(frame.tail(5)),
            "official_snapshot":records(frame.loc[:official].tail(1))[0],"cn_last":records(cn.tail(1))[0],
            "validation":validate(frame,regimes,prices),"labels":LABELS}
    with sqlite3.connect(Path(db).resolve().as_uri()+"?mode=ro",uri=True) as conn:
        result["event_study"]=event_study(conn,frame,official)
        result["execution"]=evaluate(conn,regimes,dates,risk,us_price(reference,"rates","observation_date","DGS3MO"),block_indices)
    return result,frame


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--db",type=Path,default=DB_PATH)
    parser.add_argument("--reference",type=Path,default=REFERENCE)
    parser.add_argument("--history",type=Path)
    args=parser.parse_args()
    payload,history=build(args.db,args.reference)
    if args.history: history.to_csv(args.history,encoding="utf-8-sig")
    with tempfile.NamedTemporaryFile("w",dir=args.reference,delete=False,encoding="utf-8") as f:
        json.dump(payload,f,ensure_ascii=False,allow_nan=False)
    os.replace(f.name,args.reference/"market_layers.json")
    print(payload["as_of"],payload["last_five"][-1],payload["validation"]["n"])


if __name__=="__main__":
    main()


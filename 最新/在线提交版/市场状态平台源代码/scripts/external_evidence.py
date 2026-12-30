"""One secondary test of lagged implied volatility versus the production price-only control.

Uses local reference files only. Does not update the warehouse, model, labels or website.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

from pipeline.alert_evidence import forward_loss
from pipeline.database import DB_PATH
from pipeline.feature_regime import build_feature_matrix
from pipeline.market_layers import us_price
from pipeline.portfolio import VERSION, asset_returns
from scripts.ablation_uncertainty import paired_auc

ROOT = Path(__file__).resolve().parents[1]
M1 = ["hs300_ret20", "spx_ret20", "ndx_ret20", "hsi_ret20", "hs300_vol20", "spx_vol20",
      "global_eq_dd60", "gold_mom20", "oil_mom20", "copper_gold_mom20", "dxy_mom20",
      "us10y_chg20", "cn10y_chg20", "cn_us_10y_spread", "cn_term_spread",
      "eq_bond_corr60", "cross_asset_disp20"]


def prior_quotes(values, days):
    """At least one calendar day late. Discard marks older than five calendar days."""
    previous = days - pd.Timedelta(days=1)
    valid = values.loc[values.gt(0)].dropna().sort_index()
    aligned = valid.reindex(previous, method="ffill", tolerance=pd.Timedelta(days=4))
    aligned.index = days
    return aligned


def external_features(ref, days):
    prices = pd.concat({name: us_price(ref, name, "DATE", "CLOSE")
                        for name in ("VIX", "VIX3M", "VIX9D")}, axis=1)
    prices = prices.where(prices > 0)
    cn = pd.read_csv(ref/"QVIX.csv", encoding="gbk", usecols=[0,4])
    cn.columns = ["date", "close"]
    cn.index = pd.to_datetime(cn.date, errors="coerce")
    qvix = pd.to_numeric(cn.close, errors="coerce").groupby(level=0).last()
    # Use same-date pairs to avoid creating slopes from closes on different dates.
    return pd.DataFrame({
        "vix": prior_quotes(prices.VIX, days),
        "vix_over_3m": prior_quotes(prices.VIX/prices.VIX3M, days)-1,
        "vix9d_over_vix": prior_quotes(prices.VIX9D/prices.VIX, days)-1,
        "qvix": prior_quotes(qvix, days),
    }, index=days)


def rolling_scores(x, y, dates):
    result = pd.Series(np.nan, index=dates)
    for i in range(0, len(dates), 40):
        group = dates[i:i+40]
        cutoff = min(group[0]-pd.Timedelta(days=29), x.index[x.index.get_loc(group[0])-21])
        training = x.loc[:cutoff]
        if y.loc[training.index].isna().any():
            raise ValueError("incomplete outcome in training")
        scaler = StandardScaler().fit(training)
        def convert(v):
            return np.nan_to_num(np.clip(scaler.transform(v), -4., 4.), nan=0.)
        model = LogisticRegression(C=.20, class_weight="balanced", max_iter=500)
        model.fit(convert(training), y.loc[training.index])
        result.loc[group] = model.predict_proba(convert(x.loc[group]))[:,1]
    return result


def compare(db=DB_PATH, ref=ROOT/"data/reference"):
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)) as con:
        x, panel = build_feature_matrix(con)
    x = x[M1]
    ret = asset_returns(panel)
    label = forward_loss((1 + .5 * ret["沪深300"] + .5 * ret["标普500"]).cumprod()).dropna().le(-.035).astype(int)
    dates = label.loc["2022-01-01":].index
    ext = external_features(ref, x.index)
    scores = pd.DataFrame({"price":rolling_scores(x,label,dates),
                           "external":rolling_scores(x.join(ext),label,dates)})
    test_y = label.loc[dates]
    result = paired_auc(test_y,scores,pairs=[("external","price")])
    previous = json.loads((ROOT/"docs/evidence/auc-paired.json").read_text(encoding="utf-8"))
    if (len(dates) != previous["n"] or int(test_y.sum()) != previous["positive"] or
            abs(result["auc"]["price"]-previous["auc"]["price"]) > .0001):
        raise ValueError("The price control differs from the published ablation. Reconcile inputs first.")
    result.update(version=VERSION, lag_calendar_days=[1,5],
                  availability={key:int(value) for key,value in ext.loc[dates].count().items()},
                  complete_external_days=int(ext.loc[dates].notna().all(axis=1).sum()),
                  years={})
    for year, subset in scores.groupby(scores.index.year):
        yy = test_y.loc[subset.index]
        result["years"][str(year)] = dict(n=len(yy),positive=int(yy.sum()),
            auc={k:float(roc_auc_score(yy,subset[k])) if yy.nunique()==2 else None for k in scores})
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path,default=ROOT/"docs/evidence/external-volatility.json")
    args=p.parse_args()
    experiment=compare()
    if args.output.suffix.lower()!=".json":
        p.error("expected a .json destination")
    args.output.write_text(json.dumps(experiment,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(experiment["auc"],experiment["blocks"])

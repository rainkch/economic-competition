"""Calendar surprise groups and news activity, for exploratory held-out event analysis."""
import numpy as np
import pandas as pd


def event_study(conn, frame, end):
    days=frame.loc[:end].index
    events=pd.read_sql("SELECT occur_date,indicator_name,fact_val,forecast_val FROM dwd_macro_calendar WHERE forecast_val IS NOT NULL AND fact_val IS NOT NULL ORDER BY occur_date",conn,parse_dates=["occur_date"])
    # A narrow consistent universe avoids mixing unlike releases/units in each factor.
    patterns={"增长":r"美国\d+月工业产出月率(?:\(%\))?","通胀":r"美国\d+月(?:CPI月率季调后|季调后CPI月率)(?:\(%\))?",
              "政策":r"美国(?:\d+月)?(?:联邦基金利率目标上限|联邦基金利率目标)(?:\(%\))?"}
    factors={}
    for name,pattern in patterns.items():
        event=events.loc[events.indicator_name.str.fullmatch(pattern)].copy()
        event["surprise"]=event.fact_val-event.forecast_val
        by_date=event.groupby("occur_date").surprise.mean()
        sd=by_date.shift().rolling(36,min_periods=12).std().replace(0,np.nan)
        normalized=(by_date/sd).clip(-4,4).dropna()
        # Aggregate on a calendar grid so holiday publications remain observable later.
        window=normalized.reindex(pd.date_range(days[0],days[-1]),fill_value=0).rolling(20).sum()
        factors[name]={"matched":len(by_date),"standardized_releases":len(normalized),
                       "last_release":by_date.index.max().strftime("%Y-%m-%d") if len(by_date) else None,
                       "last_20_calendar_days":round(float(window.iloc[-1]),3) if len(normalized) and (days[-1]-normalized.index[-1]).days<90 else None}
    raw=pd.read_sql("SELECT trade_date,doc_count,avg_sentiment,neg_ratio FROM dws_sentiment_daily WHERE source_type='news' ORDER BY trade_date",conn,parse_dates=["trade_date"]).set_index("trade_date")
    raw=raw.loc[:end]
    if raw.empty:
        return {"factors":factors,"news":{"sessions":0}}
    news=raw.reindex(pd.date_range(raw.index[0],end))
    count=news.doc_count.fillna(0.)
    def weighted(col,n):
        return (news[col]*count).rolling(n).sum()/count.rolling(n).sum().replace(0,np.nan)
    density=weighted("neg_ratio",5)
    shock=weighted("avg_sentiment",5)-weighted("avg_sentiment",60).shift(5)
    # One-day embargo on news; strong negativity relative to the preceding six months.
    flag=(shock.lt(shock.shift().rolling(180,min_periods=90).quantile(.1)) & density.gt(density.shift().rolling(180,min_periods=90).median()))
    valid=shock.shift().rolling(180,min_periods=90).count().ge(90)&shock.notna()&density.notna()
    is_switch=frame.id.ne(frame.id.shift()) & frame.id.notna() & frame.id.shift().notna()
    horizons=pd.concat([is_switch.shift(-k).where(frame.id.shift(-k).notna()) for k in range(1,11)],axis=1).reindex(days)
    eligible=valid.shift(1).reindex(days).eq(True)&horizons.notna().all(axis=1)&frame.id.reindex(days).notna()&(days>=pd.Timestamp("2022-01-01"))
    eligible &= days<=days[-11]
    selected=flag.shift(1).reindex(days).eq(True)&eligible
    outcome=horizons.eq(True).any(axis=1)
    base=outcome[eligible].mean()
    hit=outcome[selected].mean()
    return {"factors":factors,"news":{"sessions":int(eligible.sum()),"signals":int(selected.sum()),"hits":int(outcome[selected].sum()),
            "baseline":round(float(base),4) if pd.notna(base) else None,"lift":round(float(hit/base),3) if pd.notna(hit) and base>0 else None,
            "as_of":str(end.date()),"negative_share_5d":round(float(density.dropna().iloc[-1]),4) if density.notna().any() else None}}


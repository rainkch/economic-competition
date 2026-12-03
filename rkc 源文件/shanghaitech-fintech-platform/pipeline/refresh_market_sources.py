"""Refresh source snapshots; keep verified external asset closes separate from contest data."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from io import BytesIO
import json
import re
import os
from pathlib import Path
import sqlite3
import tempfile
from urllib.parse import quote

import httpx
import pandas as pd
from pipeline.database import DATA_DIR, DB_PATH

YAHOO = {
    "标普500":"^GSPC","纳斯达克100":"^NDX","道琼斯工业平均":"^DJI","日经225":"^N225",
    "英国富时100":"^FTSE","泛欧斯托克50":"^STOXX50E","恒生指数":"^HSI","恒生科技指数":"hkHSTECH",
    "沪深300":"000300.SS","中证500":"000905.SS","中证1000":"000852.SS","中证红利":"000922.SS",
    "创业板指":"399006.SZ","科创50":"000688.SS","新兴市场指数":"^MSCIEF",
    "美元指数DXY":"DX-Y.NYB","欧元兑美元":"EURUSD=X","澳元兑美元":"AUDUSD=X",
    "美元兑日元":"JPY=X","美元兑离岸人民币":"CNY=X","比特币BTC":"BTC-USD",
    "美国10年期国债收益率":"^TNX","COMEX黄金期货":"GC=F","COMEX白银期货":"SI=F",
    "COMEX铜期货":"HG=F","WTI原油":"CL=F","Brent原油":"BZ=F","NYMEX天然气":"NG=F"
}
STOOQ = {
    "伦敦金现货指数": ("xauusd", "price"),
    "德国10年期国债收益率": ("10ydey.b", "yield"),
    "日本10年期国债收益率": ("10yjpy.b", "yield"),
    "英国10年期国债收益率": ("10yuky.b", "yield"),
}
URLS={name:"https://cdn.cboe.com/api/global/us_indices/daily_prices/"+name+"_History.csv" for name in ("VIX","VIX9D","VIX3M")}
URLS.update(QVIX="https://1.optbbs.com/d/csv/d/k.csv",rates="https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS3MO",
            sp500="https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500")


def publish(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name,path)


def update_sources(folder):
    for name,url in URLS.items():
        res=httpx.get(url,timeout=25,follow_redirects=True)
        res.raise_for_status()
        sample=pd.read_csv(BytesIO(res.content),encoding="gbk" if name=="QVIX" else "utf-8-sig")
        value_col=4 if name=="QVIX" else (-1)
        numeric=pd.to_numeric(sample.iloc[:,value_col],errors="coerce")
        if numeric.count()<250: raise ValueError("无有效历史: "+name)
        publish(folder/(name+".csv"),res.content)


CHINABOND="https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/historyQuery"


def treasury_extensions(original, cutoff, get=httpx.get):
    """Official published par yields, checked against 20 overlapping observations."""
    tenors=(1,5,10,30)
    names={k:f"中国{k}年国债收益率" for k in tenors}
    old=original.loc[original.asset_name.isin(names.values())].pivot(index="trade_date",columns="asset_name",values="value")
    if old.empty: return {}
    start=pd.Timestamp(old.index[-1])-pd.Timedelta(days=65)
    end=pd.Timestamp(cutoff)-pd.Timedelta(days=1)
    published={}
    while start<=end:
        last=min(start+pd.Timedelta(days=330),end)
        r=get(CHINABOND,params={"startDate":str(start.date()),"endDate":str(last.date()),"gjqx":"0","qxId":"ycqx","locale":"cn_ZH"},timeout=30,follow_redirects=True)
        r.raise_for_status()
        html=re.sub(r"<!--.*?-->","",r.content.decode("utf-8"),flags=re.S)
        header=None
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>",html,re.S):
            cells=[v.strip() for v in re.findall(r"<td[^>]*>(.*?)</td>",tr,re.S)]
            if cells[:2]==["曲线名称","日期"]:
                header={v:i for i,v in enumerate(cells)}
            elif cells[:1]==["中债国债收益率曲线"] and header:
                published[cells[1]]={names[k]:float(cells[header[f"{k}年"]]) for k in tenors}
        start=last+pd.Timedelta(days=1)
    if not published: raise ValueError("官方曲线无可解析报价")
    fresh=pd.DataFrame.from_dict(published,orient="index").sort_index()
    result={}
    for k,name in names.items():
        overlap=old[name].dropna().index.intersection(fresh.index)[-20:]
        error=(old.loc[overlap,name]-fresh.loc[overlap,name]).abs()*100
        if len(error)<15 or error.max()>2 or error.median()>.5: continue
        increment=fresh.loc[fresh.index>old[name].last_valid_index(),name]
        if not increment.empty:
            result[name]={"status":"已核对","symbol":f"中债国债收益率曲线 {k}年","source":CHINABOND,
                          "overlap":len(overlap),"overlap_max_bp":float(error.max()),"end":increment.index[-1],"series":increment.to_dict()}
    return result


def refresh_assets(db, folder):
    with sqlite3.connect(Path(db).resolve().as_uri()+"?mode=ro",uri=True) as conn:
        original=pd.read_sql("SELECT asset_name,trade_date,value FROM dwd_asset_price",conn)
    cutoff=datetime.now(timezone.utc).date().isoformat()
    def fetch(item):
        name,grp=item
        stooq_cfg=STOOQ.get(name)
        symbol=YAHOO.get(name)
        if symbol is None and stooq_cfg is None: return name,{"status":"暂无已核准的同口径来源"}
        ref=grp.set_index("trade_date").value.sort_index()
        begin=pd.Timestamp(ref.index[-1],tz="UTC")-pd.Timedelta(days=65)
        basis_note=None
        try:
            if stooq_cfg is not None:
                stq_sym, stq_kind = stooq_cfg
                symbol = stq_sym
                source = f"https://stooq.com/q/d/l/?s={quote(stq_sym,safe='')}&i=d"
                resp = httpx.get(source, timeout=18, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
                resp.raise_for_status()
                df = pd.read_csv(BytesIO(resp.content))
                if "Date" not in df.columns or "Close" not in df.columns:
                    raise ValueError("Stooq 无有效行情列")
                q = pd.Series(pd.to_numeric(df["Close"], errors="coerce").to_numpy(), index=df["Date"].astype(str)).dropna().sort_index()
                q = q[q.index < cutoff].groupby(level=0).last().sort_index()
                overlap = ref.index.intersection(q.index)[-20:]
                if len(overlap) < 15: raise ValueError("重叠行情不足15日")
                if stq_kind == "yield":
                    err_bp = (q.loc[overlap] - ref.loc[overlap]).abs() * 100
                    if err_bp.max() > 15 or err_bp.median() > 5:
                        raise ValueError("重叠期收益率差异过大（中位 %.1fbp）" % err_bp.median())
                    more = q.loc[q.index > ref.index[-1]].round(6)
                    if more.empty: raise ValueError("尚无新增收盘")
                    return name, {"status": "已核对", "symbol": stq_sym, "source": source, "overlap": len(overlap),
                                  "overlap_max_bp": round(float(err_bp.max()), 2), "basis_note": "Stooq 10Y基准国债收盘收益率",
                                  "series": more.to_dict(), "end": more.index[-1]}
                error = (q.loc[overlap] / ref.loc[overlap] - 1).abs()
                if error.max() > 0.025 or error.median() > 0.008:
                    raise ValueError("重叠期价格差异过大（中位 %.2f%%）" % (error.median() * 100))
                more = q.loc[q.index > ref.index[-1]].round(6)
                if more.empty: raise ValueError("尚无新增收盘")
                return name, {"status": "已核对", "symbol": stq_sym, "source": source, "overlap": len(overlap),
                              "overlap_max_pct": round(error.max() * 100, 3), "basis_note": "现货收盘时区快照差异",
                              "series": more.to_dict(), "end": more.index[-1]}

            source="https://query1.finance.yahoo.com/v8/finance/chart/"+quote(symbol,safe="")
            if symbol.startswith("hk"):
                source="https://web.ifzq.gtimg.cn/appstock/app/hkfqkline/get"
                resp=httpx.get(source,params={"param":f"{symbol},day,{begin.date()},{cutoff},640,qfq"},timeout=15)
                resp.raise_for_status()
                rows=resp.json()["data"][symbol]["day"]
                q=pd.Series({row[0]:float(row[2]) for row in rows}).sort_index()
            elif symbol.endswith((".SS",".SZ")):
                ticker=("sh" if symbol.endswith(".SS") else "sz")+symbol[:6]
                source="https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
                resp=httpx.get(source,params={"param":f"{ticker},day,{begin.date()},{cutoff},640,qfq"},timeout=15)
                resp.raise_for_status()
                rows=resp.json()["data"][ticker]["day"]
                q=pd.Series({row[0]:float(row[2]) for row in rows}).sort_index()
            else:
                response=httpx.get(source,params={"period1":int(begin.timestamp()),"period2":int(pd.Timestamp(cutoff,tz="UTC").timestamp()),"interval":"1d"},
                                   headers={"User-Agent":"Mozilla/5.0"},timeout=14,follow_redirects=True)
                response.raise_for_status()
                quote_data=response.json()["chart"]["result"][0]
                meta=quote_data["meta"]
                if meta["symbol"].upper()!=symbol.upper(): raise ValueError("标的标识不符")
                dates=pd.to_datetime(quote_data["timestamp"],unit="s",utc=True).tz_convert(meta["exchangeTimezoneName"]).strftime("%Y-%m-%d")
                q=pd.Series(quote_data["indicators"]["quote"][0]["close"],index=dates,dtype=float).dropna()
            q=q[q.index<cutoff].groupby(level=0).last().sort_index()
            overlap=ref.index.intersection(q.index)[-20:]
            if len(overlap)<15: raise ValueError("重叠行情不足15日")
            error=(q.loc[overlap]/ref.loc[overlap]-1).abs()
            if symbol.endswith("=F"):
                max_tol, med_tol, basis_note = 0.045, 0.01, "期货收盘价与官方结算价基差"
            elif symbol.endswith("=X"):
                max_tol, med_tol, basis_note = 0.025, 0.006, "外汇跨时区收盘快照基差"
            else:
                max_tol, med_tol = 0.01, 0.002
            if error.max()>max_tol or error.median()>med_tol:
                raise ValueError("重叠期价格差异过大（中位 %.2f%%）"%(error.median()*100))
            more=q.loc[q.index>ref.index[-1]].round(6)
            if more.empty: raise ValueError("尚无新增收盘")
            payload={"status":"已核对","symbol":symbol,"source":source,"overlap":len(overlap),
                     "overlap_max_pct":round(error.max()*100,3),"series":more.to_dict(),"end":more.index[-1]}
            if basis_note: payload["basis_note"]=basis_note
            return name,payload
        except (ValueError,KeyError,TypeError,IndexError,httpx.HTTPError) as exc:
            return name,{"status":str(exc).split(" for url")[0],"symbol":symbol}
    dest=folder/"asset_extensions.json"
    old=json.loads(dest.read_text(encoding="utf-8")) if dest.exists() else {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        data=dict(pool.map(fetch,original.groupby("asset_name")))
    try:
        data.update(treasury_extensions(original,cutoff))
    except (ValueError,KeyError,IndexError,httpx.HTTPError) as exc:
        for tenor in (1,5,10,30):
            data[f"中国{tenor}年国债收益率"]={"status":"中债曲线："+str(exc).split(" for url")[0]}
    for name,row in data.items():
        if "series" not in row and old.get(name,{}).get("series"):
            data[name]={**old[name],"last_attempt":row["status"]}
    publish(dest,json.dumps(data,ensure_ascii=False,allow_nan=False).encode())
    print({k:v.get("end",v["status"]) for k,v in data.items()})


if __name__=="__main__":
    args=argparse.ArgumentParser()
    args.add_argument("--db",type=Path,default=DB_PATH)
    args.add_argument("--assets-only",action="store_true")
    opts=args.parse_args()
    folder=DATA_DIR/"reference"
    if not opts.assets_only: update_sources(folder)
    refresh_assets(opts.db,folder)


"""Live A-share market data connector (Eastmoney primary + Tencent Finance fallback).

Zero-API-key public quote & intraday 1-minute tape fetcher for the Panoramic Cockpit.
Strictly separates live polling from after-hours real intraday tape replay.
"""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

CST = timezone(timedelta(hours=8))

DEFAULT_WATCHLIST: List[Dict[str, str]] = [
    {"secid": "1.000001", "tx": "sh000001", "code": "000001", "name": "上证指数", "category": "index"},
    {"secid": "1.000300", "tx": "sh000300", "code": "000300", "name": "沪深300", "category": "index"},
    {"secid": "0.399001", "tx": "sz399001", "code": "399001", "name": "深证成指", "category": "index"},
    {"secid": "0.399006", "tx": "sz399006", "code": "399006", "name": "创业板指", "category": "index"},
    {"secid": "1.000688", "tx": "sh000688", "code": "000688", "name": "科创50", "category": "index"},
    {"secid": "1.000016", "tx": "sh000016", "code": "000016", "name": "上证50", "category": "index"},
    {"secid": "1.600519", "tx": "sh600519", "code": "600519", "name": "贵州茅台", "category": "stock"},
    {"secid": "1.000905", "tx": "sh000905", "code": "000905", "name": "中证500", "category": "index"},
]

_WATCHLIST_BY_SECID = {item["secid"]: item for item in DEFAULT_WATCHLIST}
_QUOTES_CACHE: Tuple[float, Optional[Dict[str, Any]]] = (0.0, None)
_INTRADAY_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
}


def get_ashare_session_status(now: Optional[datetime] = None) -> Dict[str, str]:
    """Determine A-share trading session status in Beijing time (UTC+8)."""
    dt = (now or datetime.now(CST)).astimezone(CST)
    wd = dt.weekday()  # 0=Mon .. 6=Sun
    hm = dt.hour * 100 + dt.minute
    if wd >= 5:
        return {"status": "closed", "label": "周末休市", "is_trading": "false"}
    if 915 <= hm < 930:
        return {"status": "auction", "label": "盘前集合竞价", "is_trading": "true"}
    if (930 <= hm <= 1130) or (1300 <= hm <= 1500):
        return {"status": "trading", "label": "盘中实时交易", "is_trading": "true"}
    if 1130 < hm < 1300:
        return {"status": "lunch_break", "label": "午间休市", "is_trading": "false"}
    return {"status": "closed", "label": "已收盘", "is_trading": "false"}


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "-" or val == "":
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _fetch_eastmoney_quotes(timeout: float = 4.0) -> List[Dict[str, Any]]:
    secids = ",".join(item["secid"] for item in DEFAULT_WATCHLIST)
    url = (
        "https://push2.eastmoney.com/api/qt/ulist.np/get"
        f"?fltt=2&fields=f12,f13,f14,f2,f3,f4,f5,f6,f7,f15,f16,f17,f18&secids={secids}"
    )
    req = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    diff = (payload.get("data") or {}).get("diff") or []
    if not diff:
        raise ValueError("Eastmoney returned empty diff")

    by_secid: Dict[str, Dict[str, Any]] = {}
    for row in diff:
        market = row.get("f13")
        code = str(row.get("f12", ""))
        secid = f"{market}.{code}"
        meta = _WATCHLIST_BY_SECID.get(secid, {})
        price = _safe_float(row.get("f2"))
        pre_close = _safe_float(row.get("f18"))
        by_secid[secid] = {
            "secid": secid,
            "code": code,
            "name": row.get("f14") or meta.get("name") or code,
            "category": meta.get("category", "stock"),
            "price": round(price, 2),
            "pct_chg": round(_safe_float(row.get("f3")), 2),
            "chg": round(_safe_float(row.get("f4")), 2),
            "volume": _safe_float(row.get("f5")),
            "amount": _safe_float(row.get("f6")),
            "amplitude": round(_safe_float(row.get("f7")), 2),
            "high": round(_safe_float(row.get("f15")), 2),
            "low": round(_safe_float(row.get("f16")), 2),
            "open": round(_safe_float(row.get("f17")), 2),
            "pre_close": round(pre_close, 2),
        }

    ordered = [by_secid[item["secid"]] for item in DEFAULT_WATCHLIST if item["secid"] in by_secid]
    if not ordered:
        raise ValueError("No matched watchlist quotes from Eastmoney")
    return ordered


def _fetch_tencent_quotes(timeout: float = 4.0) -> List[Dict[str, Any]]:
    codes = ",".join(item["tx"] for item in DEFAULT_WATCHLIST)
    url = f"https://qt.gtimg.cn/q={codes}"
    req = urllib.request.Request(url, headers={"User-Agent": _HEADERS["User-Agent"]})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        text = resp.read().decode("gbk", errors="replace")

    by_tx: Dict[str, Dict[str, Any]] = {}
    for line in text.strip().splitlines():
        if "=" not in line or '"' not in line:
            continue
        lhs, rhs = line.split("=", 1)
        tx_code = lhs.replace("v_", "").strip()
        parts = rhs.strip().strip(";").strip('"').split("~")
        if len(parts) < 38:
            continue
        meta = next((x for x in DEFAULT_WATCHLIST if x["tx"] == tx_code), None)
        if not meta:
            continue
        price = _safe_float(parts[3])
        pre_close = _safe_float(parts[4])
        open_p = _safe_float(parts[5])
        vol = _safe_float(parts[6])
        chg = _safe_float(parts[31])
        pct_chg = _safe_float(parts[32])
        high = _safe_float(parts[33])
        low = _safe_float(parts[34])
        # Tencent field 37 is turnover in 万元
        amount = _safe_float(parts[37]) * 10000.0
        amp = round((high - low) / pre_close * 100.0, 2) if pre_close > 0 else 0.0
        by_tx[tx_code] = {
            "secid": meta["secid"],
            "code": meta["code"],
            "name": parts[1] or meta["name"],
            "category": meta["category"],
            "price": round(price, 2),
            "pct_chg": round(pct_chg, 2),
            "chg": round(chg, 2),
            "volume": vol,
            "amount": amount,
            "amplitude": amp,
            "high": round(high, 2),
            "low": round(low, 2),
            "open": round(open_p, 2),
            "pre_close": round(pre_close, 2),
        }

    ordered = [by_tx[item["tx"]] for item in DEFAULT_WATCHLIST if item["tx"] in by_tx]
    if not ordered:
        raise ValueError("No matched watchlist quotes from Tencent")
    return ordered


def fetch_ashare_quotes(force_refresh: bool = False) -> Dict[str, Any]:
    """Fetch live A-share quotes with 2-second TTL cache and dual-source failover (Tencent primary + Eastmoney fallback)."""
    global _QUOTES_CACHE
    now_ts = time.time()
    cached_ts, cached_val = _QUOTES_CACHE
    if not force_refresh and cached_val is not None and (now_ts - cached_ts) < 2.0:
        return cached_val

    session = get_ashare_session_status()
    fetched_at = datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")

    quotes: List[Dict[str, Any]] = []
    source = "offline_unavailable"
    error_msg: Optional[str] = None

    try:
        quotes = _fetch_tencent_quotes()
        source = "tencent_live"
    except Exception as tx_err:
        try:
            quotes = _fetch_eastmoney_quotes()
            source = "eastmoney_live"
        except Exception as em_err:
            error_msg = f"Tencent: {tx_err}; Eastmoney: {em_err}"

    result = {
        "source": source,
        "source_label": (
            "腾讯行情直连" if source == "tencent_live"
            else "东方财富备源" if source == "eastmoney_live"
            else "外部行情暂不可达"
        ),
        "market_status": session["status"],
        "market_status_label": session["label"],
        "is_trading": session["is_trading"] == "true",
        "fetched_at": fetched_at,
        "quotes": quotes,
        "error": error_msg,
    }
    if quotes:
        _QUOTES_CACHE = (now_ts, result)
    return result


def _fetch_tencent_intraday(meta: Dict[str, str], pre_close: float, timeout: float = 4.5) -> Tuple[str, float, List[Dict[str, Any]]]:
    tx = meta["tx"]
    url = f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={tx}"
    req = urllib.request.Request(url, headers={"User-Agent": _HEADERS["User-Agent"]})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    node = ((payload.get("data") or {}).get(tx) or {})
    qt = ((node.get("qt") or {}).get(tx) or [])
    if pre_close <= 0 and len(qt) > 4:
        pre_close = _safe_float(qt[4])
    data_node = node.get("data") or {}
    raw_date = str(data_node.get("date") or "")
    trade_date = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}" if len(raw_date) == 8 else datetime.now(CST).strftime("%Y-%m-%d")
    rows = data_node.get("data") or []
    if not rows:
        raise ValueError("Tencent minute data empty")

    points: List[Dict[str, Any]] = []
    prev_vol = 0.0
    prev_amt = 0.0
    price_sum = 0.0
    for idx, line in enumerate(rows, start=1):
        parts = str(line).split()
        if len(parts) < 4:
            continue
        hhmm = parts[0]
        tm = f"{hhmm[:2]}:{hhmm[2:4]}" if len(hhmm) >= 4 else hhmm
        price = _safe_float(parts[1])
        cum_vol = _safe_float(parts[2])
        cum_amt = _safe_float(parts[3])
        vol = max(0.0, cum_vol - prev_vol)
        amt = max(0.0, cum_amt - prev_amt)
        prev_vol, prev_amt = cum_vol, cum_amt
        price_sum += price
        avg = price_sum / idx
        pct = round((price - pre_close) / pre_close * 100.0, 2) if pre_close > 0 else 0.0
        points.append({
            "time": tm,
            "price": round(price, 2),
            "avg": round(avg, 2),
            "pct": pct,
            "volume": vol,
            "amount": amt,
        })
    return trade_date, pre_close, points


def _fetch_eastmoney_intraday(secid: str, pre_close: float, timeout: float = 4.5) -> Tuple[str, float, List[Dict[str, Any]]]:
    url = (
        "https://push2.eastmoney.com/api/qt/stock/trends2/get"
        f"?fields1=f1,f2,f3,f4,f5,f6,f8&fields2=f51,f52,f53,f54,f55,f56,f57,f58&secid={secid}&ndays=1"
    )
    req = urllib.request.Request(url, headers={"User-Agent": _HEADERS["User-Agent"]})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    data = payload.get("data") or {}
    if pre_close <= 0:
        pre_close = _safe_float(data.get("preClose"))
    trends = data.get("trends") or []
    if not trends:
        raise ValueError("Eastmoney trends empty")
    points: List[Dict[str, Any]] = []
    trade_date = ""
    for item in trends:
        parts = str(item).split(",")
        if len(parts) < 8:
            continue
        dt_str = parts[0]
        if not trade_date and " " in dt_str:
            trade_date = dt_str.split(" ")[0]
        tm = dt_str.split(" ")[-1]
        price = _safe_float(parts[2])
        avg = _safe_float(parts[7])
        vol = _safe_float(parts[5])
        amt = _safe_float(parts[6])
        pct = round((price - pre_close) / pre_close * 100.0, 2) if pre_close > 0 else 0.0
        points.append({
            "time": tm,
            "price": round(price, 2),
            "avg": round(avg, 2) if avg > 0 else round(price, 2),
            "pct": pct,
            "volume": vol,
            "amount": amt,
        })
    return trade_date or datetime.now(CST).strftime("%Y-%m-%d"), pre_close, points


def fetch_ashare_intraday(secid: str = "1.000001") -> Dict[str, Any]:
    """Fetch today's real 1-minute A-share intraday curve (Tencent primary + Eastmoney fallback)."""
    secid = secid if secid in _WATCHLIST_BY_SECID else "1.000001"
    meta = _WATCHLIST_BY_SECID[secid]
    session = get_ashare_session_status()
    ttl = 8.0 if session["is_trading"] == "true" else 60.0

    now_ts = time.time()
    cached = _INTRADAY_CACHE.get(secid)
    if cached and (now_ts - cached[0]) < ttl:
        return cached[1]

    pre_close = 0.0
    try:
        snap = fetch_ashare_quotes()
        for q in snap.get("quotes") or []:
            if q["secid"] == secid:
                pre_close = _safe_float(q.get("pre_close"))
                break
    except Exception:
        pass

    source = "offline_unavailable"
    points: List[Dict[str, Any]] = []
    trade_date = datetime.now(CST).strftime("%Y-%m-%d")
    error_msg: Optional[str] = None

    try:
        trade_date, pre_close, points = _fetch_tencent_intraday(meta, pre_close)
        source = "tencent_intraday"
    except Exception as tx_err:
        try:
            trade_date, pre_close, points = _fetch_eastmoney_intraday(secid, pre_close)
            source = "eastmoney_intraday"
        except Exception as em_err:
            error_msg = f"Tencent: {tx_err}; Eastmoney: {em_err}"

    result = {
        "secid": secid,
        "code": meta["code"],
        "name": meta["name"],
        "trade_date": trade_date,
        "pre_close": round(pre_close, 2),
        "count": len(points),
        "source": source,
        "market_status": session["status"],
        "market_status_label": session["label"],
        "is_trading": session["is_trading"] == "true",
        "points": points,
        "error": error_msg,
    }
    if points:
        _INTRADAY_CACHE[secid] = (now_ts, result)
    return result

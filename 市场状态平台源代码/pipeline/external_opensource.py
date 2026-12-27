"""External Open-Source Alternative Data Connector:
1. Alternative.me Bitcoin / Crypto Fear & Greed Index
2. AKShare (akfamily/akshare) 财联社实时全球财经电报 + 实时中文金融情绪打分
"""
from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional

import httpx
import numpy as np
import pandas as pd

from pipeline.cleaner_core import score_sentiment_series
from pipeline.database import DATA_DIR, DB_PATH, get_connection


def _classify_fng(val: int) -> tuple[str, str, str]:
    if val <= 25:
        return "极度恐慌", "Extreme Fear", "短期情绪超卖、风险厌恶占主导，关注流动性冲击与底部修复信号"
    if val <= 45:
        return "恐慌偏谨慎", "Fear", "资金防御意愿较强，风险资产追高动能不足"
    if val <= 55:
        return "中性观望", "Neutral", "多空分歧均衡，等待宏观数据或流动性催化打破僵局"
    if val <= 75:
        return "贪婪偏乐观", "Greed", "风险偏好升温、动量资金占优，需跟踪波动率抬升风险"
    return "极度贪婪", "Extreme Greed", "市场情绪进入过热区，短期拥挤度偏高、警惕获利回吐"


def _load_extended_asset(conn, ext_data: Dict[str, Any], asset_name: str) -> pd.Series:
    rows = conn.execute(
        "SELECT trade_date, value FROM dwd_asset_price WHERE asset_name = ? AND trade_date >= '2021-01-01' ORDER BY trade_date",
        (asset_name,),
    ).fetchall()
    s = pd.Series({pd.Timestamp(r[0]): float(r[1]) for r in rows}, dtype=float).sort_index()
    ext_ser = (ext_data.get(asset_name) or {}).get("series") or {}
    if ext_ser:
        s_ext = pd.Series({pd.Timestamp(k): float(v) for k, v in ext_ser.items()}, dtype=float).sort_index()
        if not s.empty:
            s_ext = s_ext.loc[s_ext.index > s.index[-1]]
        if not s_ext.empty:
            s = pd.concat([s, s_ext]).sort_index()
    return s[~s.index.duplicated(keep="last")]


def _pct_score(series: pd.Series, window: int = 756, invert: bool = False) -> pd.Series:
    r = series.rolling(window, min_periods=120).rank(pct=True) * 100.0
    return (100.0 - r) if invert else r


def _compute_equity_fng_sync(cls_data: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """Compute A-Share (CN) and US Equity Fear & Greed Indices (0-100) with AI attribution."""
    ref_dir = DATA_DIR / "reference"
    ext_path = ref_dir / "asset_extensions.json"
    ext_data = json.loads(ext_path.read_text(encoding="utf-8")) if ext_path.exists() else {}

    conn = get_connection(DB_PATH)
    try:
        hs300 = _load_extended_asset(conn, ext_data, "沪深300")
        zz1000 = _load_extended_asset(conn, ext_data, "中证1000")
        zzhl = _load_extended_asset(conn, ext_data, "中证红利")
        cn10y = _load_extended_asset(conn, ext_data, "中国10年国债收益率")
        spx = _load_extended_asset(conn, ext_data, "标普500")
        ndx = _load_extended_asset(conn, ext_data, "纳斯达克100")
        dji = _load_extended_asset(conn, ext_data, "道琼斯工业平均")
        us10y = _load_extended_asset(conn, ext_data, "美国10年期国债收益率")
    finally:
        conn.close()

    # Load option IV series (50ETF QVIX & CBOE VIX / VIX3M)
    qvix_s = pd.Series(dtype=float)
    qvix_p = ref_dir / "QVIX.csv"
    if qvix_p.exists():
        try:
            qdf = pd.read_csv(qvix_p, encoding="gbk", usecols=[0, 4])
            qdf.columns = ["date", "val"]
            qdf["date"] = pd.to_datetime(qdf["date"], errors="coerce")
            qvix_s = pd.Series(pd.to_numeric(qdf["val"], errors="coerce").to_numpy(), index=qdf["date"]).dropna()
            qvix_s = qvix_s[qvix_s > 0].groupby(level=0).last().sort_index()
        except Exception:
            pass

    vix_s = pd.Series(dtype=float)
    vix3m_s = pd.Series(dtype=float)
    for fname, target in (("VIX.csv", "vix"), ("VIX3M.csv", "vix3m")):
        fp = ref_dir / fname
        if fp.exists():
            try:
                vdf = pd.read_csv(fp, encoding="utf-8-sig")
                idx = pd.to_datetime(vdf["DATE"], format="%m/%d/%Y", errors="coerce")
                ser = pd.Series(pd.to_numeric(vdf["CLOSE"], errors="coerce").to_numpy(), index=idx).dropna().sort_index()
                if target == "vix":
                    vix_s = ser
                else:
                    vix3m_s = ser
            except Exception:
                pass

    def _build_market(
        name: str,
        market_tag: str,
        factor_series: Dict[str, tuple[pd.Series, str]],
        include_cls: bool,
    ) -> Dict[str, Any]:
        score_df = pd.DataFrame({k: v[0] for k, v in factor_series.items() if not v[0].empty}).sort_index().ffill(limit=10)
        comp = score_df.mean(axis=1).dropna()
        if comp.empty:
            return {"name": name, "status": "UNAVAILABLE", "latest_value": None, "classification": "暂无数据", "history_7d": []}
        latest_dt = comp.index[-1].strftime("%Y-%m-%d")
        latest_val = int(round(float(comp.iloc[-1])))
        hist7 = [int(round(float(x))) for x in comp.tail(7).tolist()]
        d1 = latest_val - hist7[-2] if len(hist7) >= 2 else 0
        d7 = latest_val - hist7[0] if len(hist7) >= 2 else 0
        zone_cn, zone_en, stance = _classify_fng(latest_val)
        trend_word = "回升" if d7 > 3 else ("回落" if d7 < -3 else "震荡走平")

        drivers: List[Dict[str, str]] = [
            {"label": "7日情绪趋势", "value": f"{d7:+d} ({trend_word}，较昨日 {d1:+d})", "tone": "pos" if d7 > 3 else ("neg" if d7 < -3 else "neu")}
        ]
        top_pos, top_neg = [], []
        for fname, (ser, desc) in factor_series.items():
            if ser.dropna().empty:
                continue
            fv = float(ser.dropna().iloc[-1])
            tone = "pos" if fv >= 60 else ("neg" if fv <= 40 else "neu")
            drivers.append({"label": fname, "value": f"{fv:.0f}分 ({desc})", "tone": tone})
            if fv >= 60:
                top_pos.append(f"{fname}({fv:.0f}分)")
            elif fv <= 40:
                top_neg.append(f"{fname}({fv:.0f}分)")

        cls_clause = ""
        if include_cls and cls_data and cls_data.get("status") == "LIVE" and cls_data.get("latest_items"):
            avg_s = float(cls_data.get("avg_sentiment", 0.0))
            cls_tone = "偏正面" if avg_s > 0.05 else ("偏负面" if avg_s < -0.05 else "中性")
            drivers.append({"label": "财联社实时电报", "value": f"均分 {avg_s:+.2f}（{cls_tone}）", "tone": "pos" if avg_s > 0.05 else ("neg" if avg_s < -0.05 else "neu")})
            cls_clause = f"实时舆情方面，财联社快讯情绪均分为 {avg_s:+.2f}（{cls_tone}）。"

        driver_txt = ""
        if top_pos and top_neg:
            driver_txt = f"偏多支撑来自 {'、'.join(top_pos)}，拖累项主要为 {'、'.join(top_neg)}；"
        elif top_pos:
            driver_txt = f"多项因子形成偏多共振：{'、'.join(top_pos)}；"
        elif top_neg:
            driver_txt = f"多项防御/恐慌因子压制情绪：{'、'.join(top_neg)}；"

        summary = (
            f"截至 {latest_dt}，{market_tag}恐慌与贪婪指数报 {latest_val}（{zone_cn} / {zone_en}），近 7 日{trend_word} {d7:+d} 点。"
            f"{driver_txt}{cls_clause}综合研判：{stance}。"
        )
        return {
            "name": name,
            "status": "SNAPSHOT",
            "as_of": latest_dt,
            "latest_value": latest_val,
            "classification": zone_en,
            "history_7d": hist7,
            "ai_analysis": {
                "regime_tag": f"{zone_cn} · 7日{trend_word}({d7:+d})",
                "summary": summary,
                "drivers": drivers,
            },
        }

    # --- A-Share F&G ---
    cn_factors: Dict[str, tuple[pd.Series, str]] = {}
    if len(hs300) >= 130:
        mom120 = hs300 / hs300.rolling(120).mean() - 1.0
        cn_factors["大盘动量(HS300/MA120)"] = (_pct_score(mom120), f"{mom120.dropna().iloc[-1]*100:+.1f}%")
    if not qvix_s.empty:
        cn_factors["期权恐慌反向(50ETF QVIX)"] = (_pct_score(qvix_s, invert=True), f"QVIX {qvix_s.iloc[-1]:.1f}")
    if len(zz1000) >= 30 and len(zzhl) >= 30:
        style = (zz1000.pct_change(20) - zzhl.reindex(zz1000.index, method="ffill").pct_change(20)).dropna()
        if not style.empty:
            cn_factors["成长风格(中证1000-红利)"] = (_pct_score(style), f"20日 {style.iloc[-1]*100:+.1f}%")
    if len(hs300) >= 30 and len(cn10y) >= 30:
        bond_ret20 = -0.08 * cn10y.reindex(hs300.index, method="ffill").diff(20)
        eq_bond = (hs300.pct_change(20) - bond_ret20).dropna()
        if not eq_bond.empty:
            cn_factors["股债轮动(HS300-中债10Y)"] = (_pct_score(eq_bond), f"20日 {eq_bond.iloc[-1]*100:+.1f}%")

    # --- US Equity F&G ---
    us_factors: Dict[str, tuple[pd.Series, str]] = {}
    if len(spx) >= 130:
        smom = spx / spx.rolling(125).mean() - 1.0
        us_factors["大盘动量(SPX/MA125)"] = (_pct_score(smom), f"{smom.dropna().iloc[-1]*100:+.1f}%")
    if not vix_s.empty:
        us_factors["期权恐慌反向(CBOE VIX)"] = (_pct_score(vix_s, invert=True), f"VIX {vix_s.iloc[-1]:.1f}")
    if not vix_s.empty and not vix3m_s.empty:
        slope = (vix_s / vix3m_s.reindex(vix_s.index, method="ffill") - 1.0).dropna()
        if not slope.empty:
            us_factors["期限结构反向(VIX/VIX3M)"] = (_pct_score(slope, invert=True), f"{slope.iloc[-1]*100:+.1f}%")
    if len(ndx) >= 30 and len(dji) >= 30:
        tech = (ndx.pct_change(20) - dji.reindex(ndx.index, method="ffill").pct_change(20)).dropna()
        if not tech.empty:
            us_factors["科技偏好(NDX-道指)"] = (_pct_score(tech), f"20日 {tech.iloc[-1]*100:+.1f}%")
    if len(spx) >= 30 and len(us10y) >= 30:
        ubond20 = -0.08 * us10y.reindex(spx.index, method="ffill").diff(20)
        ueq_bond = (spx.pct_change(20) - ubond20).dropna()
        if not ueq_bond.empty:
            us_factors["股债轮动(SPX-美债10Y)"] = (_pct_score(ueq_bond), f"20日 {ueq_bond.iloc[-1]*100:+.1f}%")

    return {
        "cn": _build_market("A 股市场恐惧与贪婪指数（多因子合成 · 0–100）", "A 股", cn_factors, include_cls=True),
        "us": _build_market("美股市场恐惧与贪婪指数（类 CNN 多因子 · 0–100）", "美股", us_factors, include_cls=False),
    }


def _build_fng_ai_attribution(
    latest_val: int,
    classification: str,
    history_7d: List[int],
    cls_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Generate a data-backed AI attribution summary for the Fear & Greed Index.

    Combines 7-day F&G momentum, BTC realized return/volatility (Alternative.me's
    top 50% formula weights), US equity VIX option risk pricing, and live CLS newsflash.
    """
    ref_dir = DATA_DIR / "reference"
    d1 = latest_val - history_7d[-2] if len(history_7d) >= 2 else 0
    d7 = latest_val - history_7d[0] if len(history_7d) >= 2 else 0

    if latest_val <= 25:
        zone_cn, stance = "极度恐慌", "短期情绪超卖、风险厌恶占主导，关注流动性冲击与底部修复信号"
    elif latest_val <= 45:
        zone_cn, stance = "恐慌偏谨慎", "资金防御意愿较强，风险资产追高动能不足"
    elif latest_val <= 55:
        zone_cn, stance = "中性观望", "多空分歧均衡，等待宏观数据或流动性催化打破僵局"
    elif latest_val <= 75:
        zone_cn, stance = "贪婪偏乐观", "风险偏好升温、动量资金占优，需跟踪波动率抬升风险"
    else:
        zone_cn, stance = "极度贪婪", "市场情绪进入过热区，短期拥挤度偏高、警惕获利回吐"

    drivers: List[Dict[str, str]] = []
    trend_word = "回升" if d7 > 3 else ("回落" if d7 < -3 else "震荡走平")
    drivers.append({
        "label": "7日情绪趋势",
        "value": f"{d7:+d} ({trend_word}，较昨日 {d1:+d})",
        "tone": "pos" if d7 > 3 else ("neg" if d7 < -3 else "neu"),
    })

    btc_clause = ""
    ext_path = ref_dir / "asset_extensions.json"
    if ext_path.exists():
        try:
            ext = json.loads(ext_path.read_text(encoding="utf-8"))
            btc_ser = ext.get("比特币BTC", {}).get("series") or {}
            if len(btc_ser) >= 21:
                vals = [float(v) for _, v in sorted(btc_ser.items())]
                ret5 = (vals[-1] / vals[-6] - 1.0) * 100.0
                ret20 = (vals[-1] / vals[-21] - 1.0) * 100.0
                rets = np.diff(vals[-21:]) / np.array(vals[-21:-1])
                vol20 = float(np.std(rets, ddof=1) * math.sqrt(252.0) * 100.0)
                drivers.append({
                    "label": "BTC 动量驱动",
                    "value": f"5日 {ret5:+.1f}% · 20日 {ret20:+.1f}%",
                    "tone": "pos" if ret5 > 1.0 else ("neg" if ret5 < -1.0 else "neu"),
                })
                drivers.append({
                    "label": "BTC 20日年化波动",
                    "value": f"{vol20:.1f}%（{'高波放大情绪' if vol20 > 55 else '波动温和'}）",
                    "tone": "neg" if vol20 > 55 else "neu",
                })
                btc_clause = f"底层标的上，BTC 近 5 日涨跌 {ret5:+.1f}%、20 日涨跌 {ret20:+.1f}%、20 日年化波动率 {vol20:.1f}%，价格动量与波动率（占该指数官方权重 50%）是核心驱动；"
        except Exception:
            pass

    vix_clause = ""
    ml_path = ref_dir / "market_layers.json"
    if ml_path.exists():
        try:
            ml = json.loads(ml_path.read_text(encoding="utf-8"))
            last5 = ml.get("last_five") or []
            if last5:
                lv = last5[-1]
                vix = lv.get("vix")
                vpct = lv.get("vix_percentile")
                slope = lv.get("vix_term_slope")
                if vix is not None and vpct is not None:
                    vix_high = vpct >= 0.70 or (slope is not None and slope > 0)
                    fng_fear = latest_val < 45
                    if vix_high and fng_fear:
                        sync_txt, tone = "跨市场恐慌共振", "neg"
                    elif (not vix_high) and (not fng_fear):
                        sync_txt, tone = "跨市场风险偏好温和一致", "pos"
                    else:
                        sync_txt, tone = "与美股期权定价存在分化", "neu"
                    drivers.append({
                        "label": "美股 VIX 对照",
                        "value": f"VIX {vix:.1f} (P{int(vpct*100)}) · {sync_txt}",
                        "tone": tone,
                    })
                    vix_clause = f"跨市场验证方面，美股 VIX 报 {vix:.1f}（3 年分位 P{int(vpct*100)}），与加密情绪呈现「{sync_txt}」；"
        except Exception:
            pass

    cls_clause = ""
    if cls_data and cls_data.get("status") == "LIVE" and cls_data.get("latest_items"):
        avg_s = float(cls_data.get("avg_sentiment", 0.0))
        cls_tone = "偏正面" if avg_s > 0.05 else ("偏负面" if avg_s < -0.05 else "中性")
        drivers.append({
            "label": "财联社实时电报",
            "value": f"均分 {avg_s:+.2f}（{cls_tone}）",
            "tone": "pos" if avg_s > 0.05 else ("neg" if avg_s < -0.05 else "neu"),
        })
        cls_clause = f"同时财联社最新实时电报情绪均分为 {avg_s:+.2f}（{cls_tone}）。"

    summary = (
        f"当前加密恐惧与贪婪指数报 {latest_val}（{zone_cn} / {classification}），近 7 日{trend_word} {d7:+d} 点。"
        f"{btc_clause}{vix_clause}{cls_clause}"
        f"综合研判：{stance}。（注：该指数仅反映加密另类市场情绪，不直接替代 A 股/美股宏观状态判定。）"
    )
    return {
        "regime_tag": f"{zone_cn} · 7日{trend_word}({d7:+d})",
        "summary": summary,
        "drivers": drivers,
    }


_CLS_WORKER = Path(__file__).with_name("cls_feed_worker.py")
_CLS_TIMEOUT = 5.0
_cls_lock = threading.Lock()
_cls_frame = None
_cls_next_attempt = 0.0


def _get_cls_frame() -> pd.DataFrame:
    """Bound AKShare's own retries and coalesce calls from both dashboard views."""
    global _cls_frame, _cls_next_attempt
    if not _cls_lock.acquire(timeout=_CLS_TIMEOUT):
        raise TimeoutError("CLS fetch still in progress")
    try:
        if time.monotonic() < _cls_next_attempt:
            if _cls_frame is None:
                raise RuntimeError("CLS provider temporarily unavailable")
            return _cls_frame.copy()
        try:
            # A cancelled asyncio.to_thread() cannot stop a blocking network retry.
            # run() terminates and waits for this isolated worker on timeout.
            response = subprocess.run(
                [sys.executable, "-B", str(_CLS_WORKER)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                check=True, timeout=_CLS_TIMEOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            payload = json.loads(response.stdout)
            frame = pd.DataFrame(payload["data"], columns=payload["columns"])
            if frame.empty:
                raise ValueError("Empty CLS response")
        except Exception:
            _cls_frame = None
            _cls_next_attempt = time.monotonic() + 15.0
            raise
        _cls_frame = frame
        _cls_next_attempt = time.monotonic() + 30.0
        return frame.copy()
    finally:
        _cls_lock.release()


def _fetch_akshare_cls_sync() -> Dict[str, Any]:
    """Fetch latest live Cailian Press (财联社) global financial newsflash via AKShare."""
    df = _get_cls_frame()
    title_col = next((c for c in df.columns if "标题" in str(c) or "title" in str(c).lower()), df.columns[0])
    content_col = next((c for c in df.columns if "内容" in str(c) or "content" in str(c).lower()), df.columns[min(1, len(df.columns) - 1)])
    time_col = next((c for c in df.columns if "时间" in str(c) or "time" in str(c).lower()), None)

    top = df.head(6).copy()
    texts = top[title_col].fillna("").astype(str) + " " + top[content_col].fillna("").astype(str)
    scores = score_sentiment_series(texts, lang="zh")
    items: List[Dict[str, Any]] = []
    for idx, (_, r) in enumerate(top.iterrows()):
        title = str(r.get(title_col, "") or str(r.get(content_col, ""))[:60]).strip()
        items.append(
            {
                "time": str(r.get(time_col, "")) if time_col else "",
                "title": title[:90],
                "sentiment": float(scores[idx]),
            }
        )
    return {
        "name": "AKShare · 财联社全球实时财经快讯 (akfamily/akshare)",
        "url": "https://github.com/akfamily/akshare",
        "status": "LIVE",
        "avg_sentiment": round(float(scores.mean()), 4),
        "latest_items": items,
    }


_cls_live_cache: Dict[str, Any] = {"ts": 0.0, "items": []}


def fetch_live_cls_corpus(keyword: Optional[str] = None, limit: int = 50) -> Dict[str, Any]:
    """Fetch full live Cailian Press 7x24 telegraph batch (cached 60s) with keyword search & hourly chart series."""
    now = time.monotonic()
    items: List[Dict[str, Any]] = _cls_live_cache["items"]
    status = "LIVE"
    if not items or (now - _cls_live_cache["ts"]) > 60.0:
        try:
            df = _get_cls_frame()
            title_col = next((c for c in df.columns if "标题" in str(c) or "title" in str(c).lower()), df.columns[0])
            content_col = next((c for c in df.columns if "内容" in str(c) or "content" in str(c).lower()), df.columns[min(1, len(df.columns) - 1)])
            date_col = next((c for c in df.columns if "日期" in str(c) or "date" in str(c).lower()), None)
            time_col = next((c for c in df.columns if "时间" in str(c) or "time" in str(c).lower()), None)

            top = df.head(80).copy()
            from pipeline.sentiment_nlp import annotate_sentiment_doc
            today_str = time.strftime("%Y-%m-%d")
            fresh: List[Dict[str, Any]] = []
            for idx, (_, r) in enumerate(top.iterrows()):
                d_part = str(r.get(date_col, "")).strip() if date_col else today_str
                t_part = str(r.get(time_col, "")).strip() if time_col else ""
                pub = f"{d_part} {t_part}".strip() if t_part else d_part
                title = str(r.get(title_col, "") or "").strip()
                content = str(r.get(content_col, "") or "").strip()
                if not title:
                    title = content[:70]
                ann = annotate_sentiment_doc(title, content, lang="zh")
                fresh.append(
                    {
                        "publish_date": pub,
                        "hour_bucket": (t_part[:2] + ":00") if len(t_part) >= 2 else "今日",
                        "source": "财联社 7×24 实时电报",
                        "title": title[:180],
                        "content": content[:500],
                        "sentiment_score": ann["sentiment_score"],
                        "sentiment_label": ann["sentiment_label"],
                        "signal_tags": ann["signal_tags"],
                    }
                )
            items = fresh
            _cls_live_cache["ts"] = now
            _cls_live_cache["items"] = items
        except Exception:
            status = "OFFLINE_FALLBACK"

    kw = (keyword or "").strip().lower()
    filtered = [
        it for it in items
        if not kw or kw in it["title"].lower() or kw in it["content"].lower()
    ]
    # Build hourly bucket series for the chart
    buckets: Dict[str, List[float]] = {}
    for it in filtered:
        buckets.setdefault(it["hour_bucket"], []).append(float(it["sentiment_score"]))
    daily = [
        {
            "trade_date": h,
            "doc_count": len(vals),
            "avg_sentiment": round(sum(vals) / max(len(vals), 1), 4),
        }
        for h, vals in sorted(buckets.items())
    ]
    from pipeline.sentiment_nlp import summarize_financial_narratives

    return {
        "status": status,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(filtered),
        "page": 1,
        "page_size": limit,
        "daily": daily,
        "narrative_summary": summarize_financial_narratives(filtered[:limit], top_k_evidence=3),
        "items": filtered[:limit],
    }


async def fetch_external_alt_data() -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "sources": [],
    }
    # 1. Alternative.me Fear & Greed Index
    try:
        async with httpx.AsyncClient(timeout=3.5) as client:
            r = await client.get("https://api.alternative.me/fng/?limit=7&format=json")
            r.raise_for_status()
            if not r.json().get("data"):
                raise ValueError("empty Fear & Greed response")
            if r.json()["data"]:
                payload = r.json()["data"]
                latest = payload[0]
                result["sources"].append(
                    {
                        "name": "Alternative.me 比特币市场恐惧与贪婪指数（Crypto Fear & Greed）",
                        "url": "https://api.alternative.me/fng/",
                        "status": "LIVE",
                        "latest_value": int(latest["value"]),
                        "classification": latest["value_classification"],
                        "history_7d": [int(x["value"]) for x in reversed(payload)],
                    }
                )
    except Exception:
        result["sources"].append(
            {
                "name": "Alternative.me 比特币市场恐惧与贪婪指数（Crypto Fear & Greed）",
                "url": "https://api.alternative.me/fng/",
                "status": "UNAVAILABLE",
                "latest_value": None,
                "classification": "暂无数据",
                "history_7d": [],
            }
        )

    # 2. AKShare Live Cailian Press (财联社) Global Newsflash
    cls_data: Dict[str, Any]
    try:
        cls_data = await asyncio.wait_for(asyncio.to_thread(_fetch_akshare_cls_sync), timeout=6.0)
        result["sources"].append(cls_data)
    except Exception:
        cls_data = {
            "name": "AKShare · 财联社全球实时财经快讯 (akfamily/akshare)",
            "url": "https://github.com/akfamily/akshare",
            "status": "OFFLINE_FALLBACK",
            "avg_sentiment": 0.0,
            "latest_items": [],
        }
        result["sources"].append(cls_data)

    # Attach AI attribution summary to Fear & Greed source when value is available
    crypto_src = None
    for src in result["sources"]:
        if "Alternative.me" in src.get("name", ""):
            if src.get("latest_value") is not None:
                src["ai_analysis"] = _build_fng_ai_attribution(
                    latest_val=int(src["latest_value"]),
                    classification=str(src.get("classification", "")),
                    history_7d=list(src.get("history_7d") or []),
                    cls_data=cls_data,
                )
            crypto_src = src

    # Compute A-Share (CN) & US Equity Fear & Greed Indices (0-100)
    try:
        eq_fng = await asyncio.to_thread(_compute_equity_fng_sync, cls_data)
    except Exception:
        eq_fng = {}
    result["fng_markets"] = {
        "cn": eq_fng.get("cn"),
        "us": eq_fng.get("us"),
        "crypto": crypto_src,
    }
    return result

"""External Open-Source Alternative Data Connector:
1. Alternative.me Bitcoin / Crypto Fear & Greed Index
2. AKShare (akfamily/akshare) 财联社实时全球财经电报 + 实时中文金融情绪打分
"""
from __future__ import annotations

import asyncio
import json
import math
import time
from typing import Any, Dict, List, Optional

import httpx
import numpy as np
import pandas as pd

from pipeline.cleaner_core import score_sentiment_series
from pipeline.database import DATA_DIR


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


def _fetch_akshare_cls_sync() -> Dict[str, Any]:
    """Fetch latest live Cailian Press (财联社) global financial newsflash via AKShare."""
    import akshare as ak

    df = ak.stock_news_global_cls()
    if df is None or df.empty:
        raise RuntimeError("empty cls response")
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
    for src in result["sources"]:
        if "Alternative.me" in src.get("name", "") and src.get("latest_value") is not None:
            src["ai_analysis"] = _build_fng_ai_attribution(
                latest_val=int(src["latest_value"]),
                classification=str(src.get("classification", "")),
                history_7d=list(src.get("history_7d") or []),
                cls_data=cls_data,
            )
    return result

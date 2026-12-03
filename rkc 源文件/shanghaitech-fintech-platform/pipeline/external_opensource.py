"""External Open-Source Alternative Data Connector:
1. Alternative.me Bitcoin / Crypto Fear & Greed Index
2. AKShare (akfamily/akshare) 财联社实时全球财经电报 + 实时中文金融情绪打分
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List

import httpx
import pandas as pd

from pipeline.cleaner_core import score_sentiment_series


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
    try:
        cls_data = await asyncio.wait_for(asyncio.to_thread(_fetch_akshare_cls_sync), timeout=6.0)
        result["sources"].append(cls_data)
    except Exception:
        result["sources"].append(
            {
                "name": "AKShare · 财联社全球实时财经快讯 (akfamily/akshare)",
                "url": "https://github.com/akfamily/akshare",
                "status": "OFFLINE_FALLBACK",
                "avg_sentiment": 0.0,
                "latest_items": [],
            }
        )
    return result

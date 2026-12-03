"""Core data cleaning engine (upgraded from competition_cleaning.py) & sentiment scorer."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

KINDS = ["价格", "国债收益率", "宏观指标"]
RATE_UNITS = {"百分数（2 表示 2%）": 100, "小数（0.02 表示 2%）": 10000}

DATE_REGEX = re.compile(r"^\d{4}(?:[-/]\d{1,2}[-/]\d{1,2}|\d{4})(?: 00:00:00)?$")
HTML_TAG_RE = re.compile(r"<[^>]+>")

# Financial sentiment lexicons (Chinese & English) for high-throughput vectorized scoring
POS_ZH = (
    "上涨", "增长", "回暖", "突破", "利好", "反弹", "强劲", "超预期", "流入", "净买入",
    "扩张", "景气", "降息", "宽松", "复苏", "创新高", "增持", "乐观", "改善", "走强",
)
NEG_ZH = (
    "下跌", "下滑", "暴跌", "回撤", "利空", "承压", "不及预期", "流出", "净卖出", "赎回",
    "萎缩", "加息", "紧缩", "衰退", "违约", "风险", "恐慌", "通胀", "走弱", "贬值",
)
POS_EN = (
    "bull", "bullish", "rally", "surge", "growth", "beat", "strong", "upside", "inflow",
    "expansion", "cut", "dovish", "breakout", "record high", "outperform", "upgrade",
)
NEG_EN = (
    "bear", "bearish", "crash", "drop", "plunge", "miss", "weak", "downside", "outflow",
    "recession", "hike", "hawkish", "inflation", "default", "risk", "selloff", "downgrade",
)

TOPIC_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "全球权益": ("美股", "标普", "纳斯达克", "A股", "港股", "股票", "权益", "股市", "MSCI"),
    "债券利率": ("国债", "美债", "收益率", "利率", "美联储", "央行", "降息", "加息", "债券"),
    "大宗商品": ("黄金", "原油", "铜", "大宗", "商品", "金属", "能源", "天然气"),
    "外汇汇率": ("美元", "人民币", "日元", "欧元", "汇率", "外汇", "DXY"),
    "资金流向": ("资金流", "流入", "流出", "赎回", "仓位", "ETF", "基金", "配置"),
    "宏观周期": ("通胀", "CPI", "PMI", "GDP", "非农", "就业", "衰退", "复苏"),
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def price_factors(close: pd.Series) -> Dict[str, pd.Series]:
    """Unranked baseline factors on a session-indexed close series."""
    ret = close.pct_change(fill_method=None)
    return {
        "momentum20": close.pct_change(20, fill_method=None),
        "reversal5": -close.pct_change(5, fill_method=None),
        "low_vol20": -ret.rolling(20, min_periods=20).std(),
    }


def clean_series(
    frame: pd.DataFrame,
    date_col: str,
    value_col: str,
    code: str,
    kind: str,
    unit: str,
    calendar: Optional[set] = None,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Strict competition cleaner inherited from competition_cleaning.py.

    Returns (good_df, quarantined_df, duplicates_df, gaps_df).
    """
    if date_col == value_col or not code.strip() or kind not in KINDS or not unit.strip():
        raise ValueError("请确认序列代码、类型、单位及两个不同的映射字段。")
    if kind == "国债收益率" and unit not in RATE_UNITS:
        raise ValueError("请选择收益率的原始单位。")

    raw = frame.reset_index(drop=True)
    text = raw[date_col].astype(str).str.strip()
    supported = text.str.fullmatch(r"\d{4}(?:[-/]\d{1,2}[-/]\d{1,2}|\d{4})(?: 00:00:00)?")
    dates = pd.to_datetime(text.where(supported), format="mixed", errors="coerce").dt.strftime("%Y-%m-%d")
    numbers = pd.to_numeric(raw[value_col], errors="coerce")

    rows = pd.DataFrame(
        {
            "源行号": raw.index + 2,
            "序列": code.strip(),
            "原始日期": raw[date_col],
            "原始值": raw[value_col],
            "日期": dates,
            "数值": numbers,
        }
    )
    reason = pd.Series("", index=rows.index)
    reason.loc[dates.isna()] = "日期无效"
    reason.loc[~np.isfinite(numbers)] = "缺失或无效数值"
    if calendar is not None:
        if not calendar:
            raise ValueError("参考日历没有交易日。")
        reason.loc[dates.notna() & ~dates.isin(calendar)] = "不在该市场参考日历"

    conflicts = rows.groupby("日期")["数值"].transform("nunique", dropna=False).gt(1)
    reason.loc[conflicts] = "同日数值冲突"

    bad_mask = reason.ne("")
    bad = rows.loc[bad_mask].assign(原因=reason.loc[bad_mask])
    valid = rows.loc[~bad_mask]
    copies = valid.loc[valid.duplicated("日期")].assign(原因="同日同值重复")
    good = valid.drop_duplicates("日期").sort_values("日期").set_index("日期")

    gaps: List[str] = []
    if calendar is not None and dates.notna().any() and not good.empty:
        sessions = sorted(d for d in calendar if good.index.min() <= d <= good.index.max())
        gaps = sorted(set(sessions) - set(good.index))
        values = good["数值"].reindex(sessions)
        if kind == "价格":
            positive = values.where(values.gt(0))
            for name, factor in price_factors(positive).items():
                n = 6 if name == "reversal5" else 21
                good[name] = factor.where(positive.rolling(n).count().eq(n))
        elif kind == "国债收益率":
            good["日变化（bp）"] = values.diff() * RATE_UNITS[unit]

    return good.reset_index(), bad, copies, pd.DataFrame({"缺失交易日": gaps})


def build_repair_suggestions(
    input_rows: int,
    quarantined_rows: int,
    duplicate_rows: int,
    missing_gaps: int,
    bad_reasons: Optional[Dict[str, int]] = None,
) -> List[str]:
    """Generate automated data quality repair suggestions (bonus feature)."""
    suggestions: List[str] = []
    if input_rows == 0:
        return ["源文件为空，请核查上游采集任务。"]
    q_rate = quarantined_rows / max(input_rows, 1)
    if quarantined_rows > 0:
        detail = ""
        if bad_reasons:
            detail = "（" + "，".join(f"{k}:{v}条" for k, v in bad_reasons.items()) + "）"
        suggestions.append(f"隔离 {quarantined_rows} 条异常记录{detail}，建议在 DWD 层剔除并在上游核对空值/格式。")
    if duplicate_rows > 0:
        suggestions.append(f"检测到 {duplicate_rows} 条同日同值重复记录，已自动幂等去重。")
    if missing_gaps > 0:
        suggestions.append(f"相对交易日历存在 {missing_gaps} 个缺失日，跨资产建模时建议采用前向填充（ffill）并限制最大填充窗口<=5日。")
    if q_rate == 0 and duplicate_rows == 0 and missing_gaps == 0:
        suggestions.append("数据完整性与一致性达到 100%，无需人工修复。")
    return suggestions


def strip_html(text: str) -> str:
    if not isinstance(text, str):
        return ""
    return HTML_TAG_RE.sub(" ", text).strip()


def score_sentiment_series(texts: pd.Series, lang: str = "zh") -> np.ndarray:
    """Fast vectorized sentiment score in [-1, 1] for Chinese or English financial text."""
    s = texts.fillna("").astype(str)
    if lang == "en":
        s_low = s.str.lower()
        pos_pat = "|".join(re.escape(w) for w in POS_EN)
        neg_pat = "|".join(re.escape(w) for w in NEG_EN)
        pos = s_low.str.count(pos_pat).to_numpy(dtype=np.float64)
        neg = s_low.str.count(neg_pat).to_numpy(dtype=np.float64)
    else:
        pos_pat = "|".join(re.escape(w) for w in POS_ZH)
        neg_pat = "|".join(re.escape(w) for w in NEG_ZH)
        pos = s.str.count(pos_pat).to_numpy(dtype=np.float64)
        neg = s.str.count(neg_pat).to_numpy(dtype=np.float64)
    total = pos + neg
    score = np.where(total > 0, (pos - neg) / (total + 1.0), 0.0)
    return np.round(score, 4)


def detect_topics(text: str) -> List[str]:
    if not text:
        return ["综合宏观"]
    found = [topic for topic, kws in TOPIC_KEYWORDS.items() if any(kw in text for kw in kws)]
    return found if found else ["综合宏观"]

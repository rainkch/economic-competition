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
    """Syntactic & negation-aware financial sentiment score in [-1, 1] for Chinese or English text.

    Uses exact multi-clause contrastive/negation/expectation-failure parsing for interactive & medium batches
    (<= 8,000 docs, <25ms) and vectorized syntactic-correction regexes for 100k+ bulk ingestion.
    """
    from pipeline.sentiment_nlp import (
        CONTRAST_BEAR_VEC_RE,
        CONTRAST_BULL_VEC_RE,
        FAILED_POS_VEC_RE,
        NEGATED_PANIC_VEC_RE,
        NEGATED_POS_VEC_RE,
        QA_PROMPT_RE,
        score_clause_syntactic_en,
        score_clause_syntactic_zh,
    )

    s = texts.fillna("").astype(str)
    n = len(s)
    if n == 0:
        return np.zeros(0, dtype=np.float64)

    if n <= 8000:
        if lang == "en":
            return np.array([score_clause_syntactic_en(t)[0] for t in s.tolist()], dtype=np.float64)
        return np.array([score_clause_syntactic_zh(t)[0] for t in s.tolist()], dtype=np.float64)

    if lang == "en":
        s_low = s.str.lower()
        pos_pat = "|".join(re.escape(w) for w in POS_EN)
        neg_pat = "|".join(re.escape(w) for w in NEG_EN)
        en_neg_pos = s_low.str.count(r"(?:not|no|never|haven't|didn't|without|fail to)\s+(?:\w+\s+){0,2}(?:bull|rally|growth|strong|beat)").to_numpy(dtype=np.float64)
        pos = np.maximum(0.0, s_low.str.count(pos_pat).to_numpy(dtype=np.float64) - en_neg_pos)
        neg = s_low.str.count(neg_pat).to_numpy(dtype=np.float64) + en_neg_pos
    else:
        s_clean = s.str.replace(QA_PROMPT_RE, " ", regex=True)
        pos_pat = "|".join(re.escape(w) for w in POS_ZH)
        neg_pat = "|".join(re.escape(w) for w in NEG_ZH)
        neg_p = s_clean.str.count(NEGATED_PANIC_VEC_RE).to_numpy(dtype=np.float64)
        neg_o = s_clean.str.count(NEGATED_POS_VEC_RE).to_numpy(dtype=np.float64)
        fail_o = s_clean.str.count(FAILED_POS_VEC_RE).to_numpy(dtype=np.float64)
        c_bear = s_clean.str.count(CONTRAST_BEAR_VEC_RE).to_numpy(dtype=np.float64)
        c_bull = s_clean.str.count(CONTRAST_BULL_VEC_RE).to_numpy(dtype=np.float64)
        pos = np.maximum(0.0, s_clean.str.count(pos_pat).to_numpy(dtype=np.float64) - neg_o - fail_o) + 0.3 * neg_p + 0.85 * c_bull
        neg = np.maximum(0.0, s_clean.str.count(neg_pat).to_numpy(dtype=np.float64) - neg_p) + 0.85 * neg_o + 1.0 * fail_o + 0.85 * c_bear
    total = pos + neg
    score = np.where(total > 0, (pos - neg) / (total + 1.0), 0.0)
    return np.round(score, 4)


def detect_topics(text: str) -> List[str]:
    if not text:
        return ["综合宏观"]
    found = [topic for topic, kws in TOPIC_KEYWORDS.items() if any(kw in text for kw in kws)]
    return found if found else ["综合宏观"]


# Multi-dimensional structured financial text regex patterns (Chinese & English domain filtering)
MACRO_FILTER_ZH_RE = re.compile(
    r"央行|美联储|降息|降准|加息|国债|利率|通胀|CPI|PMI|GDP|非农|汇率|人民币|美元|A股|沪指|标普|纳指|港股|外资|北向|ETF|流动性|关税|政策|财政|专项债|房地产|金价|原油"
)
TAIL_PANIC_ZH_RE = re.compile(
    r"暴跌|大跌|重挫|跳水|闪崩|熔断|恐慌|抛售|流出|赎回|违约|爆仓|衰退|危机|恶化|跌停|下调|警告|制裁|冲击|承压|破位|新低"
)
RISK_ON_ZH_RE = re.compile(
    r"大涨|暴涨|突破|反弹|回暖|走强|新高|复苏|流入|净买入|超预期|景气|提振|利好|上调|回升|企稳|扩张"
)
POLICY_DOVE_ZH_RE = re.compile(
    r"降准|降息|宽松|释放流动性|专项债|特别国债|刺激|托底|稳增长|增持|回购|平准|救市|减税|补贴"
)
POLICY_HAWK_ZH_RE = re.compile(r"加息|缩表|紧缩|鹰派|控通胀|去杠杆|监管收紧|处罚|立案")
CORP_POS_ZH_RE = re.compile(r"回购|增持|预增|扭亏|中标|分红|获批|满产|大单|净利增长")
CORP_NEG_ZH_RE = re.compile(r"减持|预亏|亏损|违约|质押|立案|警示函|退市|下修|裁员|逾期")

TECH_DOMAIN_EN_RE = re.compile(
    r"\bai\b|\bllm\b|gpu|nvidia|chip|compute|capex|market|stock|fed|rate|inflation|recession|tariff|economy|growth|valuation|bubble|crash|rally|earnings|cloud|agent|openai|anthropic"
)


def extract_structured_text_dimensions(texts: pd.Series, lang: str = "zh") -> pd.DataFrame:
    """Extract multi-dimensional syntactic financial sentiment factors from raw text batches.

    Dimensions returned per document:
      - is_domain_macro: 1.0 if macro/market/AI-industry relevant (filters out trivia/movie reviews), else 0.0
      - polarity_score: syntactic clause-weighted net risk-appetite polarity in [-1, 1]
      - panic_hits: negation-corrected tail-panic & credit-stress intensity (capped at 4)
      - policy_net: monetary/fiscal easing minus tightening tone in [-1, 1]
      - corp_breadth: micro corporate buyback/upgrade (+1) vs reduction/default (-1) signal
    """
    from pipeline.sentiment_nlp import PR_FLUFF_RE, score_clause_syntactic_en, score_clause_syntactic_zh

    s = texts.fillna("").astype(str)
    if lang == "en":
        s_low = s.str.lower()
        is_dom = s_low.str.contains(TECH_DOMAIN_EN_RE, regex=True).to_numpy(dtype=np.float64)
        if len(s) <= 8000:
            parsed = [score_clause_syntactic_en(t) if d > 0 else (0.0, 0.0) for t, d in zip(s.tolist(), is_dom)]
            pol = np.array([p[0] for p in parsed], dtype=np.float64)
            pan = np.array([p[1] for p in parsed], dtype=np.float64)
        else:
            pos = s_low.str.count(r"breakthrough|growth|strong|bull|rally|surge|beat|accelerate|boom|optimis|record|demand|efficient|scaling").to_numpy(dtype=np.float64)
            neg = s_low.str.count(r"crash|bubble|drop|plunge|risk|attack|vulnerability|recession|layoff|slowdown|tariff|fear|overhyped|bear|selloff|warning").to_numpy(dtype=np.float64)
            pol = np.where(is_dom > 0, (pos - 1.2 * neg) / (pos + neg + 1.0), 0.0)
            pan = np.minimum(neg * is_dom, 4.0)
        return pd.DataFrame(
            {
                "is_domain_macro": is_dom,
                "polarity_score": np.round(pol, 4),
                "panic_hits": np.minimum(pan * is_dom, 4.0),
                "policy_net": np.zeros(len(s), dtype=np.float64),
                "corp_breadth": np.zeros(len(s), dtype=np.float64),
            },
            index=texts.index,
        )

    is_pr = s.str.contains(PR_FLUFF_RE, regex=True).to_numpy()
    is_macro = (s.str.contains(MACRO_FILTER_ZH_RE, regex=True).to_numpy() & (~is_pr)).astype(np.float64)
    if len(s) <= 8000:
        parsed_zh = [score_clause_syntactic_zh(t) for t in s.tolist()]
        return pd.DataFrame(
            {
                "is_domain_macro": is_macro,
                "polarity_score": np.array([x[0] for x in parsed_zh], dtype=np.float64),
                "panic_hits": np.array([x[1] for x in parsed_zh], dtype=np.float64),
                "policy_net": np.array([x[2] for x in parsed_zh], dtype=np.float64),
                "corp_breadth": np.array([x[3] for x in parsed_zh], dtype=np.float64),
            },
            index=texts.index,
        )

    p_cnt = s.str.count(TAIL_PANIC_ZH_RE).to_numpy(dtype=np.float64)
    o_cnt = s.str.count(RISK_ON_ZH_RE).to_numpy(dtype=np.float64)
    dv_cnt = np.minimum(s.str.count(POLICY_DOVE_ZH_RE).to_numpy(dtype=np.float64), 3.0)
    hk_cnt = np.minimum(s.str.count(POLICY_HAWK_ZH_RE).to_numpy(dtype=np.float64), 3.0)
    cp_cnt = s.str.count(CORP_POS_ZH_RE).to_numpy(dtype=np.float64)
    cn_cnt = s.str.count(CORP_NEG_ZH_RE).to_numpy(dtype=np.float64)

    pol_score = (o_cnt + 0.6 * cp_cnt - 1.2 * p_cnt - 0.6 * cn_cnt) / (1.0 + o_cnt + p_cnt + cp_cnt + cn_cnt)
    policy_net = (dv_cnt - hk_cnt) / (dv_cnt + hk_cnt + 1.0)
    corp_net = np.sign(cp_cnt - cn_cnt)
    return pd.DataFrame(
        {
            "is_domain_macro": is_macro,
            "polarity_score": np.round(pol_score, 4),
            "panic_hits": np.minimum(p_cnt, 4.0),
            "policy_net": np.round(policy_net, 4),
            "corp_breadth": corp_net,
        },
        index=texts.index,
    )


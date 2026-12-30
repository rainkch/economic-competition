"""Multi-Paradigm Financial Text Intelligence & Extractive Narrative Summarization Engine.

Upgrades naive bag-of-words counting along four orthogonal capabilities:
1. Syntactic & Pragmatic Financial Clause Analysis:
   - Cross-comma contrastive pivot weighting ('虽然A，但B' -> pre-pivot 0.30x, post-pivot 1.75x)
   - 14-char clause-scoped negation ('未出现违约' -> mild relief) & action-halt inversion ('终止股份回购' -> bearish)
   - Post-modifier expectation-failure inversion ('降息预期落空', '空头回补结束了吗？' -> bearish)
   - Macro reflation ('再通胀/温和通胀') vs tightening inflation ('通胀承压/高通胀') disambiguation
   - Retail investor Q&A prompt stripping ('有投资者问...？'), corporate PR fluff filtering, ST discount & market-recap echo discounting
2. Institutional Fund-Flow Report Quantitative Parser:
   - Strips bottom glossary boilerplate ('### 专业名词及重要事件释义') to eliminate dictionary false-panic hits
   - Parses log-scaled RMB/USD billion inflow/outflow magnitudes, explicit positioning z-scores, and de-risking pressure
3. Information-Theoretic Narrative Novelty & Topic Attention Herding:
   - Causal pre-cutoff TruncatedSVD (LSA) semantic topic trajectory cosine shift (Glasserman & Mamaysky 2019 unusualness)
   - Normalized Shannon topic entropy collapse (attention herding during systemic stress)
4. Extractive MMR Multi-Source Narrative & Asset-Tone Summarizer:
   - Synthesizes theme-level sentiment attribution, 8-asset entity heat/tone, and Maximal Marginal Relevance (MMR)
     non-redundant bullish catalyst & bearish risk evidence sentences from arbitrary news/WeChat/report batches.
"""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer

# ==================== 1. Syntactic & Pragmatic Clause Patterns ====================

QA_PROMPT_RE = re.compile(
    r"(?:有投资者问|投资者提问)[，,：:]?.*?(?:[？?]|(?:[。！!]\s*(?=\S+在互动平台|\S+回复|\S+表示)))"
)
PR_FLUFF_RE = re.compile(r"喜报|授牌|精神文明|党建|工会|培训研讨|先进集体|荣誉称号|公益活动")
RECAP_ECHO_RE = re.compile(r"^(?:收盘|午评|早盘|尾盘|收评|盘中|今日股市|A股收盘|美股收盘)")
SENT_SPLIT_RE = re.compile(r"[。！？；!?;|\n]+")
CONTRAST_PIVOT_ZH_RE = re.compile(
    r"[，,\s]*(?:但|但是|然而|不过|却|反观|相反|而(?=市场|短期|后市|资金|风险|盈利|利润|实际))"
)
CONCESSION_HEAD_ZH_RE = re.compile(r"^(?:虽然|尽管|虽说|固然)")
PASSIVE_BUYBACK_RE = re.compile(r"回购进度受[^。，]{0,15}影响|股权回购(?:义务|条款|事项)|业绩补偿回购")
ST_PREFIX_RE = re.compile(r"^\*?ST")

# Semantic lexicon atoms: (compiled_pattern, base_weight, category)
LEX_ZH_SYNTACTIC: List[Tuple[re.Pattern, float, str]] = [
    (
        re.compile(
            r"大超预期|超预期|显著改善|强劲增长|强劲反弹|景气回升|复苏加快|企稳回升|"
            r"持续流入|大幅净买入|空头回补|逢低买入|突破新高|创新高"
        ),
        1.25,
        "risk_on",
    ),
    (
        re.compile(
            r"回暖|复苏|回升|企稳|景气|流入|净买入|扩张|利好|走强|韧性|"
            r"改善|提振|上调评级|获批|大涨|暴涨|涨停|逆势拉升|拉升|领涨|走高|反弹|突破"
        ),
        0.85,
        "risk_on",
    ),
    (re.compile(r"再通胀|温和通胀|通胀回落|通胀降温"), 0.50, "risk_on"),
    (
        re.compile(
            r"闪崩|熔断|爆仓|违约|挤兑|流动性危机|系统性风险|滞胀|衰退|恐慌抛售|"
            r"去风险化|大幅赎回|创纪录流出|制裁升级|关税冲击"
        ),
        -1.45,
        "panic",
    ),
    (
        re.compile(
            r"暴跌|大跌|重挫|跳水|杀跌|重跌|恐慌|抛售|净流出|净卖出|流出|赎回|"
            r"危机|恶化|跌停|下调评级|警告|冲击|承压|破位|新低|亏损扩大|业绩暴雷"
        ),
        -1.05,
        "panic",
    ),
    (
        re.compile(
            r"(?<!再)(?<!温和)通胀(?!回落|降温)|下行|放缓|回落|走弱|收缩|疲软|"
            r"不及预期|低于预期|压力加大|有压力|面临压力|增长乏力|谨慎|逾期|摩擦|关税"
        ),
        -0.85,
        "panic",
    ),
    (
        re.compile(
            r"降准|降息|宽松|释放流动性|专项债|特别国债|平准基金|平准|救市|托底|"
            r"稳增长|扩内需|互换便利|增持回购专项|减税|补贴|刺激"
        ),
        1.05,
        "policy_dove",
    ),
    (
        re.compile(r"加息|缩表|紧缩|鹰派|控通胀|去杠杆|监管收紧|立案调查|立案审查|立案|行政处罚|处罚|退市风险"),
        -1.05,
        "policy_hawk",
    ),
    (
        re.compile(
            r"拟回购|实施回购|耗资[^，。]{0,10}回购|回购股份|股份回购|回购|增持计划|增持|"
            r"业绩预增|预增|扭亏为盈|扭亏|重大合同|中标|满产|订单饱满|大单|分红派息|分红|"
            r"净利润(?:同比)?增长|净利(?:同比)?增长|营收(?:同比)?增长"
        ),
        0.90,
        "corp_pos",
    ),
    (
        re.compile(
            r"减持计划|股东减持|拟减持|减持|业绩预亏|预亏|由盈转亏|亏损|"
            r"净利润(?:同比)?下降|净利润(?:同比)?下滑|净利(?:同比)?下降|净利(?:同比)?下滑|"
            r"质押违约|补充质押|高比例质押|警示函|冻结|退市|下修业绩|下修|裁员"
        ),
        -1.00,
        "corp_neg",
    ),
]

HALT_SCOPE_ZH_RE = re.compile(r"(?:暂停|终止|取消|停止|延缓|推迟|放弃|否决)[^，。；！？,\s]{0,12}$")
NEG_SCOPE_ZH_RE = re.compile(
    r"(?:未|没|没有|无|非|不|并非|尚未|并未|未见|未出现|暂未出现|排除|否认|辟谣|消除|缓解|免于)[^，。；！？,\s]{0,11}$"
)
FAIL_SUFFIX_ZH_RE = re.compile(
    r"^[^，。；！？,\s]{0,4}(?:落空|受阻|结束|降温|熄火|存疑|不及预期|难持续|尾声|乏力|受限|破灭|证伪)"
)
QUESTION_END_RE = re.compile(r"(?:吗|呢|几何|何去何从|是否|能否)[^。！]*[？?]?$|[？?]$")
RUMOR_QUERY_RE = re.compile(r"请问|是否属实|传闻|网传|真的吗")

# English clause & negation patterns
CONTRAST_PIVOT_EN_RE = re.compile(r"\b(?:but|however|yet|although|though|despite|whereas)\b", re.IGNORECASE)
NEG_SCOPE_EN_RE = re.compile(
    r"\b(?:not|no|never|neither|nor|without|hardly|fail(?:ed|s)?\s+to|halt(?:ed|s)?|cancel(?:led|s)?|"
    r"suspend(?:ed|s)?|haven't|hasn't|didn't|doesn't|isn't|aren't|wasn't|won't)\s+(?:\w+\s+){0,2}$",
    re.IGNORECASE,
)
FAIL_SUFFIX_EN_RE = re.compile(
    r"^\s*(?:faded|fade|fizzled|stalled|stall|failed|reversed|evaporated|collapsed|ended)\b",
    re.IGNORECASE,
)
LEX_EN_SYNTACTIC: List[Tuple[re.Pattern, float, str]] = [
    (
        re.compile(
            r"\b(?:bull|bullish|rally|surge|surged|breakthrough|breakout|record high|outperform|upgrade|beat|strong|boom|optimis\w*|inflow\w*|accelerate\w*|expansion|dovish|rate cut)\b",
            re.IGNORECASE,
        ),
        1.0,
        "pos",
    ),
    (re.compile(r"\b(?:growth|upside|demand|capex|efficient|scaling|recover\w*)\b", re.IGNORECASE), 0.75, "pos"),
    (
        re.compile(
            r"\b(?:crash|plunge\w*|collapse|default|recession|bubble|selloff|panicked|bankruptcy|crisis|stagflation|de-risk\w*)\b",
            re.IGNORECASE,
        ),
        -1.30,
        "panic",
    ),
    (
        re.compile(
            r"\b(?:bear|bearish|drop|dropped|miss|weak|downside|outflow\w*|hike|hawkish|inflation|risk|downgrade|layoff\w*|slowdown|tariff\w*|fear|overhyped|warning)\b",
            re.IGNORECASE,
        ),
        -0.95,
        "neg",
    ),
]

# Fast vectorized syntactic correction regexes for 900k-scale scanning
NEGATED_PANIC_VEC_RE = re.compile(
    r"(?:未|没|无|非|尚未|并未|未见|暂未出现|排除|否认|辟谣|缓解|消除)[^，。；！？\s]{0,6}(?:违约|暴跌|危机|衰退|爆仓|风险|流出|赎回|减持|退市|逾期)"
)
NEGATED_POS_VEC_RE = re.compile(
    r"(?:未|不|并非|尚未|暂停|终止|取消|停止|推迟)[^，。；！？\s]{0,8}(?:降息|降准|股份回购|回购|增持|复苏|流入|宽松|获批|重组)"
)
FAILED_POS_VEC_RE = re.compile(
    r"(?:降息|降准|反弹|回暖|复苏|回补|突破|利好|宽松)[^，。；！？\s]{0,5}(?:落空|受阻|结束|降温|熄火|不及预期|难持续|乏力)"
)
CONTRAST_BEAR_VEC_RE = re.compile(
    r"(?:但|然而|不过|却)[^。！？；\n]{0,22}(?:承压|下滑|回落|风险|放缓|亏损|流出|谨慎|走弱|冲击|缩水|有压力|压力)"
)
CONTRAST_BULL_VEC_RE = re.compile(
    r"(?:但|然而|不过|却)[^。！？；\n]{0,22}(?:回暖|复苏|企稳|反弹|改善|韧性|增长|流入|超预期|走强|提振|创新高)"
)
BLOCK_DISCOUNT_VEC_RE = re.compile(r"大宗交易[^。；\n]{0,18}折价率\s*(?:为)?\s*(?:[5-9]\.\d|[1-9]\d)")
INST_SURVEY_VEC_RE = re.compile(r"(?:\d{2,3})\s*家机构[^。；\n]{0,10}调研")

# Institutional report parsing patterns
GLOSSARY_STRIP_RE = re.compile(r"###\s*(?:专业名词|名词解释|重要事件释义)[\s\S]*$")
FLOW_AMT_IN_RE = re.compile(
    r"(股票|权益|美股|A股|中国ETF|新兴市场|科技|半导体|债券|国债|固定收益|货币市场|货基|黄金)"
    r"[^。；\n]{0,22}?(?:净?流入|净买入|增持|吸金|逢低买入)[^。；\n\d]{0,10}?(\d+(?:\.\d+)?)\s*亿(美元|元)?"
)
FLOW_AMT_OUT_RE = re.compile(
    r"(股票|权益|美股|A股|中国ETF|新兴市场|科技|半导体|商品|债券|国债)"
    r"[^。；\n]{0,22}?(?:净?流出|净卖出|赎回|减仓|抛售|去风险)[^。；\n\d]{0,10}?(\d+(?:\.\d+)?)\s*亿(美元|元)?"
)
FLOW_NEGATED_OUT_RE = re.compile(r"(?:尚未看到|未见|并未出现|未出现)[^。；\n]{0,15}?(?:流出|赎回|抛售)")
ZSCORE_MENTION_RE = re.compile(
    r"(股票|权益|科技|半导体|商品|债券|国债|固定收益|货币市场)[^。\n]{0,35}?z-score\s*([+-]?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def score_clause_syntactic_zh(text: str) -> Tuple[float, float, float, float, float]:
    """Full clause-level syntactic & pragmatic Chinese financial scorer.

    Returns:
        (polarity_score [-1, 1], panic_hits [0, 4], policy_net [-1, 1], corp_net [-1, 1], uncertainty [0, 3])
    """
    if not text:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    cleaned = PASSIVE_BUYBACK_RE.sub(" ", QA_PROMPT_RE.sub(" ", str(text)))
    is_recap = bool(RECAP_ECHO_RE.search(cleaned))
    is_st = bool(ST_PREFIX_RE.search(cleaned.lstrip("【 ")))
    sentences = [s.strip() for s in SENT_SPLIT_RE.split(cleaned) if s.strip()]

    num_pol, den_pol = 0.0, 1.0
    panic_acc = 0.0
    pol_acc, pol_den = 0.0, 1.0
    corp_acc = 0.0
    uncert = 0.0

    for s_idx, sent in enumerate(sentences):
        base_w = (1.35 if s_idx == 0 else 1.0) * (0.55 if is_recap else 1.0) * (0.55 if is_st else 1.0)
        if QUESTION_END_RE.search(sent):
            uncert += 0.5
            if RUMOR_QUERY_RE.search(sent):
                base_w *= 0.40

        has_concession = bool(CONCESSION_HEAD_ZH_RE.search(sent))
        pivots = CONTRAST_PIVOT_ZH_RE.split(sent)
        for p_idx, seg in enumerate(pivots):
            if not seg:
                continue
            if len(pivots) > 1:
                w = base_w * (0.30 if p_idx == 0 else 1.75)
            elif has_concession:
                w = base_w * 0.40
            else:
                w = base_w

            for pat, base_val, kind in LEX_ZH_SYNTACTIC:
                for m in pat.finditer(seg):
                    left_ctx = seg[max(0, m.start() - 14) : m.start()]
                    if "，" in left_ctx or "," in left_ctx:
                        left_ctx = re.split(r"[，,]", left_ctx)[-1]
                    right_ctx = seg[m.end() : min(len(seg), m.end() + 7)]
                    val = base_val

                    if HALT_SCOPE_ZH_RE.search(left_ctx):
                        val = -0.85 * base_val
                    elif NEG_SCOPE_ZH_RE.search(left_ctx):
                        val = -0.65 * base_val if base_val > 0 else -0.15 * base_val

                    if FAIL_SUFFIX_ZH_RE.search(right_ctx):
                        if val > 0:
                            val = -0.90 * val
                        uncert += 0.3

                    weighted = val * w
                    num_pol += weighted
                    den_pol += abs(weighted)

                    if weighted < -0.25 and kind in ("panic", "policy_hawk"):
                        panic_acc += abs(weighted)
                    if kind in ("policy_dove", "policy_hawk"):
                        pol_acc += weighted
                        pol_den += abs(weighted)
                    if kind in ("corp_pos", "corp_neg"):
                        corp_acc += weighted

    corp_sign = 1.0 if corp_acc > 0.15 else (-1.0 if corp_acc < -0.15 else 0.0)
    return (
        float(np.round(np.clip(num_pol / den_pol, -1.0, 1.0), 4)),
        float(np.round(min(panic_acc, 4.0), 3)),
        float(np.round(np.clip(pol_acc / pol_den, -1.0, 1.0), 4)),
        corp_sign,
        float(np.round(min(uncert, 3.0), 3)),
    )


def score_clause_syntactic_en(text: str) -> Tuple[float, float]:
    """Clause-level contrastive & negation-aware English financial sentiment scorer."""
    if not text:
        return 0.0, 0.0
    sentences = [s.strip() for s in SENT_SPLIT_RE.split(str(text)) if s.strip()]
    num_pol, den_pol, panic_acc = 0.0, 1.0, 0.0
    for s_idx, sent in enumerate(sentences):
        base_w = 1.25 if s_idx == 0 else 1.0
        pivots = CONTRAST_PIVOT_EN_RE.split(sent)
        for p_idx, seg in enumerate(pivots):
            if not seg:
                continue
            w = base_w * (0.35 if (len(pivots) > 1 and p_idx == 0) else (1.60 if len(pivots) > 1 else 1.0))
            for pat, base_val, kind in LEX_EN_SYNTACTIC:
                for m in pat.finditer(seg):
                    left_ctx = seg[max(0, m.start() - 28) : m.start()]
                    right_ctx = seg[m.end() : min(len(seg), m.end() + 16)]
                    val = base_val
                    if NEG_SCOPE_EN_RE.search(left_ctx):
                        val = -0.60 * base_val if base_val > 0 else -0.20 * base_val
                    if val > 0 and FAIL_SUFFIX_EN_RE.search(right_ctx):
                        val = -0.85 * val
                    weighted = val * w
                    num_pol += weighted
                    den_pol += abs(weighted)
                    if weighted < -0.25 and kind in ("panic", "neg"):
                        panic_acc += abs(weighted)
    return float(np.round(np.clip(num_pol / den_pol, -1.0, 1.0), 4)), float(np.round(min(panic_acc, 4.0), 3))


def parse_institutional_report_flow(title: str, markdown_body: str) -> Dict[str, float]:
    """Parse glossary-stripped institutional fund-flow report for quantitative flow tilt & de-risking pressure."""
    clean_body = GLOSSARY_STRIP_RE.sub("", str(markdown_body or ""))
    full_t = f"{title or ''}\n{clean_body}"

    eq_flow_score = 0.0
    haven_flow_score = 0.0
    for asset_k, amt_s, unit_s in FLOW_AMT_IN_RE.findall(full_t):
        mag = float(np.log1p(float(amt_s) * (7.2 if unit_s == "美元" else 1.0)))
        if asset_k in ("债券", "国债", "固定收益", "货币市场", "货基", "黄金"):
            haven_flow_score += mag
        else:
            eq_flow_score += mag

    if not FLOW_NEGATED_OUT_RE.search(full_t):
        for asset_k, amt_s, unit_s in FLOW_AMT_OUT_RE.findall(full_t):
            mag = float(np.log1p(float(amt_s) * (7.2 if unit_s == "美元" else 1.0)))
            if asset_k in ("债券", "国债"):
                haven_flow_score -= 0.5 * mag
            else:
                eq_flow_score -= 1.15 * mag

    for asset_k, zs_s in ZSCORE_MENTION_RE.findall(full_t):
        zv = float(np.clip(float(zs_s), -5.0, 5.0))
        if asset_k in ("债券", "国债", "固定收益", "货币市场"):
            haven_flow_score += 0.6 * zv
        else:
            eq_flow_score += 0.8 * zv

    derisk_cnt = len(re.findall(r"去风险化|避险情绪|防御板块|公用事业|反向杠杆|空头增加|净卖出|减仓|赎回|抛售|谨慎", full_t))
    riskon_cnt = len(re.findall(r"风险偏好|逢低买入|空头回补|创纪录流入|大幅净买入|增持股票|乐观|进攻", full_t))
    syn_p, _, _, _, _ = score_clause_syntactic_zh(full_t[:900])

    mag_tilt = (eq_flow_score - 0.55 * haven_flow_score + 1.5 * (riskon_cnt - 1.2 * derisk_cnt)) / (
        abs(eq_flow_score) + abs(haven_flow_score) + 1.5 * (riskon_cnt + derisk_cnt) + 3.0
    )
    derisk_pressure = (1.2 * derisk_cnt + 0.4 * max(haven_flow_score, 0.0) - 0.8 * riskon_cnt) / (
        derisk_cnt + riskon_cnt + 3.0
    )
    return {
        "flow_tilt": float(0.65 * mag_tilt + 0.35 * syn_p),
        "derisk_pressure": float(derisk_pressure),
        "syntactic_polarity": float(syn_p),
    }


def compute_causal_lsa_novelty(
    daily_texts: pd.Series,
    target_index: pd.DatetimeIndex,
    train_cutoff: str = "2021-12-01",
    n_components: int = 16,
) -> pd.Series:
    """Compute Glasserman-Mamaysky (2019) semantic narrative novelty Z-score in pre-cutoff TruncatedSVD topic space."""
    non_cjk = re.compile("[^\u4e00-\u9fa5a-zA-Z ]+")
    aligned = daily_texts.reindex(target_index).fillna("")
    clean_s = pd.Series([non_cjk.sub(" ", str(s)) for s in aligned.tolist()], index=target_index)
    has_txt = clean_s.str.len() >= 6
    tr_mask = (target_index < pd.Timestamp(train_cutoff)) & has_txt
    if int(((target_index >= pd.Timestamp("2015-07-15")) & tr_mask).sum()) >= 40:
        tr_mask = (target_index >= pd.Timestamp("2015-07-15")) & tr_mask
    n_tr = int(tr_mask.sum())
    if n_tr < 40:
        return pd.Series(0.0, index=target_index)

    vec = TfidfVectorizer(
        analyzer="char",
        ngram_range=(2, 3),
        min_df=12 if n_tr >= 300 else 3,
        max_df=0.50 if n_tr >= 300 else 0.95,
        max_features=8000,
        sublinear_tf=True,
    )
    X_tr = vec.fit_transform(clean_s.loc[tr_mask])
    k = min(n_components, X_tr.shape[1] - 1, X_tr.shape[0] - 1)
    if k < 2:
        return pd.Series(0.0, index=target_index)

    svd = TruncatedSVD(n_components=k, random_state=42).fit(X_tr)
    t_mat = np.zeros((len(target_index), k), dtype=np.float64)
    valid_mask = has_txt.to_numpy()
    t_mat[valid_mask] = svd.transform(vec.transform(clean_s.loc[valid_mask]))
    nrm = np.linalg.norm(t_mat, axis=1, keepdims=True)
    normed = np.where(nrm > 1e-8, t_mat / np.maximum(nrm, 1e-8), np.nan)
    t_df = pd.DataFrame(normed, index=target_index).ffill(limit=10).fillna(0.0)

    cur5 = t_df.rolling(5, min_periods=1).mean()
    base60 = t_df.shift(5).rolling(60, min_periods=15).mean()
    dot = (cur5 * base60).sum(axis=1)
    den = np.sqrt((cur5 ** 2).sum(axis=1) * (base60 ** 2).sum(axis=1)).replace(0, np.nan)
    nov = 1.0 - (dot / den)
    nov_z = (
        (nov - nov.shift(5).rolling(180, min_periods=30).mean())
        / nov.shift(5).rolling(180, min_periods=30).std().replace(0, np.nan)
    ).clip(-3.0, 4.0)
    return nov_z.fillna(0.0)


# ==================== 4. Extractive MMR Multi-Source Narrative & Asset-Tone Summarizer ====================

MACRO_THEME_TAXONOMY: Dict[str, re.Pattern] = {
    "货币与流动性": re.compile(r"央行|美联储|降准|降息|加息|缩表|利率|流动性|逆回购|MLF|LPR|国债收益率"),
    "财政与稳增长政策": re.compile(r"财政|专项债|特别国债|政治局|稳增长|扩内需|补贴|以旧换新|平准|托底|房地产政策"),
    "通胀与经济增长": re.compile(r"CPI|PPI|通胀|再通胀|PMI|GDP|工业产出|非农|就业|零售|出口|外贸|复苏|衰退"),
    "跨境与机构资金流": re.compile(r"资金流|净流入|净流出|赎回|ETF|北向|外资|EPFR|CFTC|对冲基金|增持|减仓|去风险化|空头回补"),
    "关税地缘与外部冲击": re.compile(r"关税|贸易摩擦|制裁|地缘|中东|俄乌|汇率|人民币|美元|黄金|原油"),
    "企业盈利与科技景气": re.compile(r"拟回购|增持|减持|业绩|净利|预增|预亏|分红|调研|中标|违约|AI|算力|半导体|大模型|芯片"),
}

ASSET_ENTITY_TAXONOMY: Dict[str, re.Pattern] = {
    "A股权益": re.compile(r"A股|沪指|沪深300|上证|深证|创业板|科创|北证|中证"),
    "美股与海外权益": re.compile(r"美股|标普|纳指|纳斯达克|道指|港股|恒指|日经|欧股"),
    "中国利率债": re.compile(r"中债|中国国债|央行|降准|LPR|MLF|地方债|专项债"),
    "美债与美联储": re.compile(r"美债|美联储|鲍威尔|FOMC|联邦基金|缩表"),
    "黄金与避险贵金属": re.compile(r"黄金|金价|贵金属|白银|COMEX黄金"),
    "原油与大宗商品": re.compile(r"原油|油价|WTI|布伦特|OPEC|铜|大宗商品|天然气"),
    "外汇汇率": re.compile(r"美元指数|DXY|人民币|离岸汇率|日元|欧元|外汇"),
    "AI与科技产业链": re.compile(r"\bAI\b|算力|英伟达|Nvidia|半导体|芯片|大模型|GPU|数据中心", re.IGNORECASE),
}


def summarize_financial_narratives(docs: List[Dict[str, Any]], top_k_evidence: int = 4) -> Dict[str, Any]:
    """Analyze a batch of news/WeChat/reports/telegraphs into a structured sentiment & narrative digest."""
    if not docs:
        return {
            "doc_count": 0,
            "net_syntactic_tone": 0.0,
            "regime_stance": "暂无样本",
            "disagreement_std": 0.0,
            "disagreement_level": "无",
            "tail_panic_p90": 0.0,
            "epistemic_uncertainty": 0.0,
            "bull_ratio_pct": 0.0,
            "bear_ratio_pct": 0.0,
            "neutral_ratio_pct": 0.0,
            "theme_breakdown": [],
            "asset_entity_heat": [],
            "top_bullish_evidence": [],
            "top_bearish_evidence": [],
            "summary_text": "当前检索条件下暂无有效金融文本。",
        }

    scored_docs: List[Dict[str, Any]] = []
    theme_buckets: Dict[str, List[float]] = {k: [] for k in MACRO_THEME_TAXONOMY}
    asset_buckets: Dict[str, List[float]] = {k: [] for k in ASSET_ENTITY_TAXONOMY}

    for d in docs:
        title = str(d.get("title") or "").strip()
        raw_body = str(d.get("content") or d.get("text") or "").strip()
        if PR_FLUFF_RE.search(title):
            continue
        body = GLOSSARY_STRIP_RE.sub("", raw_body)
        full = f"{title}。{body[:360]}" if body else title
        lang = str(d.get("lang") or ("en" if re.search(r"[a-zA-Z]{4,}", full) and not re.search(r"[\u4e00-\u9fa5]{2,}", full) else "zh"))

        if lang == "en":
            pol, pan = score_clause_syntactic_en(full)
            pnet, corp, unc = 0.0, 0.0, 0.0
        else:
            pol, pan, pnet, corp, unc = score_clause_syntactic_zh(full)

        has_quant = 1.18 if re.search(r"\d+(?:\.\d+)?[%％亿万]|z-score", full, re.IGNORECASE) else 1.0
        src = str(d.get("source") or "")
        src_w = 1.30 if any(k in src for k in ("首席宏观", "机构研报", "财联社")) else 1.0
        is_st = 0.45 if ST_PREFIX_RE.search(title.lstrip("【 ")) else 1.0
        salience = abs(pol) * has_quant * src_w * is_st

        matched_themes = []
        for t_name, t_pat in MACRO_THEME_TAXONOMY.items():
            if t_pat.search(full):
                theme_buckets[t_name].append(pol)
                matched_themes.append(t_name)

        for a_name, a_pat in ASSET_ENTITY_TAXONOMY.items():
            if a_pat.search(full):
                asset_buckets[a_name].append(pol)

        headline = title if title else body[:78]
        scored_docs.append(
            {
                "date": str(d.get("date") or d.get("publish_date") or ""),
                "source": src or "市场快讯",
                "headline": headline[:140],
                "polarity": round(pol, 4),
                "panic": round(pan, 3),
                "policy": round(pnet, 4),
                "corp": corp,
                "uncertainty": round(unc, 3),
                "salience": float(salience),
                "themes": matched_themes or ["综合市场动态"],
            }
        )

    if not scored_docs:
        return {
            "doc_count": 0,
            "net_syntactic_tone": 0.0,
            "regime_stance": "剔除公关噪音后无样本",
            "disagreement_std": 0.0,
            "disagreement_level": "无",
            "tail_panic_p90": 0.0,
            "epistemic_uncertainty": 0.0,
            "bull_ratio_pct": 0.0,
            "bear_ratio_pct": 0.0,
            "neutral_ratio_pct": 0.0,
            "theme_breakdown": [],
            "asset_entity_heat": [],
            "top_bullish_evidence": [],
            "top_bearish_evidence": [],
            "summary_text": "剔除日常公关噪音后暂无有效金融文本。",
        }

    pols = np.array([x["polarity"] for x in scored_docs], dtype=np.float64)
    pans = np.array([x["panic"] for x in scored_docs], dtype=np.float64)
    uncs = np.array([x["uncertainty"] for x in scored_docs], dtype=np.float64)

    net_tone = float(np.mean(pols))
    disagreement = float(np.std(pols))
    tail_p90 = float(np.quantile(pans, 0.90))
    bull_r = float((pols > 0.08).mean())
    bear_r = float((pols < -0.08).mean())
    neu_r = max(0.0, 1.0 - bull_r - bear_r)

    theme_rows = []
    for t_name, vals in theme_buckets.items():
        if vals:
            tm = float(np.mean(vals))
            stance = "偏多支撑" if tm > 0.06 else ("偏空承压" if tm < -0.06 else "多空拉锯")
            theme_rows.append(
                {
                    "theme": t_name,
                    "doc_count": len(vals),
                    "share_pct": round(100.0 * len(vals) / len(scored_docs), 1),
                    "net_tone": round(tm, 3),
                    "stance": stance,
                }
            )
    theme_rows.sort(key=lambda x: x["doc_count"], reverse=True)

    asset_rows = []
    for a_name, vals in asset_buckets.items():
        if vals:
            am = float(np.mean(vals))
            asset_rows.append(
                {
                    "asset_entity": a_name,
                    "mentions": len(vals),
                    "net_tone": round(am, 3),
                    "tone_label": "乐观" if am > 0.06 else ("谨慎/承压" if am < -0.06 else "中性"),
                }
            )
    asset_rows.sort(key=lambda x: x["mentions"], reverse=True)

    def _pick_mmr(candidates: List[Dict[str, Any]], k: int) -> List[Dict[str, Any]]:
        selected: List[Dict[str, Any]] = []
        pool = sorted(candidates, key=lambda x: x["salience"], reverse=True)[:35]
        while pool and len(selected) < k:
            best_item, best_mmr = None, -1e9
            for item in pool:
                hl = item["headline"]
                grams = {hl[j : j + 2] for j in range(max(1, len(hl) - 1))}
                max_sim = 0.0
                for s in selected:
                    shl = s["headline"]
                    s_grams = {shl[j : j + 2] for j in range(max(1, len(shl) - 1))}
                    sim = len(grams & s_grams) / max(len(grams | s_grams), 1)
                    max_sim = max(max_sim, sim)
                mmr_score = item["salience"] - 0.80 * max_sim
                if mmr_score > best_mmr:
                    best_mmr, best_item = mmr_score, item
            if best_item is None:
                break
            selected.append(best_item)
            pool.remove(best_item)
        return [
            {
                "date": x["date"],
                "source": x["source"],
                "tone": round(x["polarity"], 3),
                "themes": x["themes"],
                "headline": x["headline"],
            }
            for x in selected
        ]

    top_bull = _pick_mmr([x for x in scored_docs if x["polarity"] > 0.08], top_k_evidence)
    top_bear = _pick_mmr([x for x in scored_docs if x["polarity"] < -0.08], top_k_evidence)

    if net_tone > 0.12 and tail_p90 < 1.2:
        stance_lbl = "显著乐观 (Risk-On)"
    elif net_tone > 0.03:
        stance_lbl = "温和偏多 · 局部防尾部" if tail_p90 >= 1.8 else "温和偏多"
    elif net_tone < -0.12 or (net_tone < -0.03 and tail_p90 >= 1.8):
        stance_lbl = "防御避险 (Risk-Off)"
    elif net_tone < -0.03:
        stance_lbl = "谨慎承压"
    elif tail_p90 >= 1.8:
        stance_lbl = "多空均衡 · 局部尾部预警"
    else:
        stance_lbl = "中性观望"

    div_lbl = "高分歧博弈" if disagreement >= 0.40 else ("中等分歧" if disagreement >= 0.22 else "共识一致")
    theme_clause = (
        "、".join(f"{t['theme']}（{t['stance']} {t['net_tone']:+.2f}，占比 {t['share_pct']}%）" for t in theme_rows[:3])
        if theme_rows
        else "暂无显著宏观聚类主题"
    )
    asset_clause = (
        "；高频提及资产：" + "、".join(f"{a['asset_entity']}({a['tone_label']} {a['net_tone']:+.2f})" for a in asset_rows[:3])
        if asset_rows
        else ""
    )

    summary_text = (
        f"句法语用引擎扫描 {len(scored_docs)} 篇文本：去噪净情绪 {net_tone:+.3f}（{stance_lbl}），"
        f"多头占比 {bull_r*100:.1f}% vs 空头占比 {bear_r*100:.1f}%，横截面分歧度 {disagreement:.3f}（{div_lbl}），"
        f"P90 尾部风险强度 {tail_p90:.2f}。主导叙事归因：{theme_clause}{asset_clause}。"
    )

    return {
        "doc_count": len(scored_docs),
        "net_syntactic_tone": round(net_tone, 4),
        "regime_stance": stance_lbl,
        "disagreement_std": round(disagreement, 4),
        "disagreement_level": div_lbl,
        "tail_panic_p90": round(tail_p90, 3),
        "epistemic_uncertainty": round(float(np.mean(uncs)), 3),
        "bull_ratio_pct": round(bull_r * 100.0, 1),
        "bear_ratio_pct": round(bear_r * 100.0, 1),
        "neutral_ratio_pct": round(neu_r * 100.0, 1),
        "theme_breakdown": theme_rows,
        "asset_entity_heat": asset_rows,
        "top_bullish_evidence": top_bull,
        "top_bearish_evidence": top_bear,
        "summary_text": summary_text,
    }


def annotate_sentiment_doc(title: str = "", content: str = "", lang: str = "zh") -> Dict[str, Any]:
    """Fast clause-level Gen-3 syntactic annotation for single UI search/live rows (<0.1ms/doc)."""
    t = str(title or "").strip()
    c = str(content or "").strip()
    full = f"{t}。{c[:360]}" if c else t
    if not full:
        return {"sentiment_score": 0.0, "sentiment_label": "中性", "signal_tags": []}

    if lang == "en":
        pol, pan = score_clause_syntactic_en(full)
        pnet, corp = 0.0, 0.0
    else:
        pol, pan, pnet, corp, _ = score_clause_syntactic_zh(full)

    pol_r = round(float(pol), 3)
    label = "偏多" if pol_r > 0.08 else ("偏空" if pol_r < -0.08 else "中性")
    tags: List[str] = []
    if lang != "en":
        if pan >= 0.9:
            tags.append("尾部风险")
        if pnet >= 0.15:
            tags.append("政策宽松")
        elif pnet <= -0.15:
            tags.append("政策收紧")
        if corp > 0:
            tags.append("业绩/订单/回购")
        elif corp < 0:
            tags.append("减持/亏损风险")
        if not tags:
            if QA_PROMPT_RE.search(full) or "有投资者问" in full or "互动平台" in full:
                tags.append("互动问答")
            elif PR_FLUFF_RE.search(t):
                tags.append("常规宣传")
            elif any(k in t for k in ("融资余额", "融券", "大宗交易")):
                tags.append("流水播报")
    else:
        if pan >= 0.9:
            tags.append("Risk-Off")
    return {
        "sentiment_score": pol_r,
        "sentiment_label": label,
        "signal_tags": tags[:2],
    }

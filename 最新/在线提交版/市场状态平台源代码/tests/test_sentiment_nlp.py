"""Unit & Integration Tests for Gen-3 Syntactic Financial NLP, Causal LSA Novelty & MMR Narrative Summarizer."""
from __future__ import annotations

import pandas as pd
from fastapi.testclient import TestClient

from pipeline.cleaner_core import extract_structured_text_dimensions, score_sentiment_series
from pipeline.sentiment_nlp import (
    compute_causal_lsa_novelty,
    parse_institutional_report_flow,
    score_clause_syntactic_en,
    score_clause_syntactic_zh,
    summarize_financial_narratives,
)
from services.api_gateway.main import app, read_app

client = TestClient(app)
reader = TestClient(read_app)


def test_syntactic_12_financial_linguistic_traps():
    cases = [
        ("美股短期空头回补结束了吗？", "bearish_or_neutral"),
        ("5%：再通胀下的新轨迹", "bullish_or_neutral"),
        ("万科经营安全没问题，但短期利润确实有压力", "bearish"),
        ("虽然早盘一度跳水大跌，但午后买盘涌入强势反弹创新高", "bullish"),
        ("降息预期落空，市场风险偏好显著降温", "bearish"),
        ("公司公告：终止此前披露的股份回购与增持计划", "bearish"),
        ("央行辟谣流动性危机传闻，目前未出现任何信用违约风险", "non_bearish"),
        ("有投资者问：战投机构八月份是否还在继续减持公司股票？公司回复：经营正常。", "non_bearish"),
        ("尽管近期波动加大，但我们尚未看到资金从股票市场流出，反而逢低买入强劲", "bullish"),
        ("早盘冲高突破，但尾盘恐慌跳水暴跌收绿", "bearish"),
        ("半导体ETF遭遇显著去风险化，单周大幅赎回40亿美元", "bearish"),
        ("央行宣布降准0.5个百分点释放长期流动性，专项债发行提速稳增长", "bullish"),
    ]
    scores = score_sentiment_series(pd.Series([c[0] for c in cases]), lang="zh")
    dims = extract_structured_text_dimensions(pd.Series([c[0] for c in cases]), lang="zh")
    for idx_c, (txt, exp) in enumerate(cases):
        sc = float(scores[idx_c])
        dp = float(dims.loc[idx_c, "polarity_score"])
        assert abs(sc - dp) < 1e-6
        if exp == "bearish":
            assert sc < -0.05, f"Expected bearish on '{txt}', got {sc}"
        elif exp == "bullish":
            assert sc > 0.05, f"Expected bullish on '{txt}', got {sc}"
        elif exp == "bearish_or_neutral":
            assert sc <= 0.05, f"Expected <=0.05 on '{txt}', got {sc}"
        else:
            assert sc >= -0.05, f"Expected >=-0.05 on '{txt}', got {sc}"

    # English negation & contrast
    en_bull, _ = score_clause_syntactic_en("We haven't seen any recession or crash, but AI capex demand surged strongly")
    en_bear, _ = score_clause_syntactic_en("Early rally faded; not bullish as tariff fears triggered heavy selloff")
    assert en_bull > 0.15
    assert en_bear < -0.15


def test_report_glossary_stripping_and_magnitude_flow():
    md_pos = (
        "### 主要观点\n中国ETF连续净流入120亿美元（z-score 2.9），风险偏好显著回升，空头回补强劲。\n"
        "### 专业名词及重要事件释义\n- **VIX波动率指数**：被称为恐慌指数，用于衡量暴跌与市场危机恐慌。"
    )
    md_neg = (
        "### 主要观点\n半导体ETF遭遇显著去风险化，单周大幅净流出45亿美元（z-score -2.6），固定收益货币市场避险流入210亿美元。\n"
        "### 专业名词及重要事件释义\n- **ETF**：交易所交易基金。"
    )
    res_pos = parse_institutional_report_flow("全球股票基金大幅吸金", md_pos)
    res_neg = parse_institutional_report_flow("科技板块显著去风险化", md_neg)
    assert res_pos["flow_tilt"] > 0.15
    assert res_neg["flow_tilt"] < -0.15
    assert res_neg["derisk_pressure"] > res_pos["derisk_pressure"]


def test_causal_lsa_novelty_strict_no_lookahead():
    idx = pd.date_range("2021-01-01", periods=260, freq="B")
    base_texts = ["央行流动性平稳 利率温和 股市窄幅震荡 经济复苏" if i % 2 == 0 else "国债收益率稳定 外汇平稳 制造业景气" for i in range(260)]
    base_texts[230] = "突发全球关税摩擦升级 半导体出口管制 地缘冲突避险黄金飙升"
    s1 = pd.Series(base_texts, index=idx)
    nov1 = compute_causal_lsa_novelty(s1, idx, train_cutoff="2021-10-01", n_components=4)

    # Mutate future dates (>230) drastically; historical novelty up to index 230 must stay bit-identical!
    s2 = s1.copy()
    for k in range(235, 260):
        s2.iloc[k] = "极端金融危机 熔断暴跌 全面违约 系统性崩盘"
    nov2 = compute_causal_lsa_novelty(s2, idx, train_cutoff="2021-10-01", n_components=4)
    pd.testing.assert_series_equal(nov1.iloc[:231], nov2.iloc[:231])


def test_narrative_summarizer_and_gateway_endpoints():
    sample_docs = [
        {"date": "2026-10-12", "source": "财联社", "title": "央行宣布降准0.5个百分点释放长期流动性，A股强劲反弹", "content": ""},
        {"date": "2026-10-12", "source": "机构研报", "title": "科技半导体ETF遭遇去风险化，单周净流出40亿美元", "content": ""},
        {"date": "2026-10-12", "source": "企业公关", "title": "喜报｜某公司获评省级精神文明先进集体荣誉称号", "content": ""},
    ]
    digest = summarize_financial_narratives(sample_docs, top_k_evidence=2)
    assert digest["doc_count"] == 2  # PR fluff filtered out!
    assert len(digest["theme_breakdown"]) >= 2
    assert len(digest["asset_entity_heat"]) >= 2
    assert len(digest["top_bullish_evidence"]) >= 1
    assert len(digest["top_bearish_evidence"]) >= 1

    # Verify REST API endpoints on primary & read-replica gateways
    r_sum = reader.get("/api/v1/data/sentiment/narrative-summary?source_type=all&limit=60")
    assert r_sum.status_code == 200
    b_sum = r_sum.json()
    assert b_sum["doc_count"] > 0
    assert "summary_text" in b_sum and len(b_sum["theme_breakdown"]) > 0

    r_an = client.post(
        "/api/v1/data/sentiment/analyze",
        json={
            "texts": [
                "虽然早盘一度大跌，但午后买盘涌入强势反弹创新高",
                "公司公告：终止此前披露的股份回购计划，且大股东拟减持",
            ]
        },
    )
    assert r_an.status_code == 200
    items = r_an.json()["items"]
    assert items[0]["polarity_score"] > 0.10
    assert items[1]["polarity_score"] < -0.10

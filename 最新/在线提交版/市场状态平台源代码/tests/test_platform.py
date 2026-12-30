"""Comprehensive Unit & Integration Test Suite (Pipeline, Flink CEP, Security, REST, GraphQL, WebSocket, Perf)."""
from __future__ import annotations

import os
import time

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from flink_jobs.realtime_feature_job import StreamingWindowFeatureEngine
from pipeline.cleaner_core import (
    build_repair_suggestions,
    clean_series,
    detect_topics,
    score_sentiment_series,
    strip_html,
)
from pipeline.database import hash_password, verify_password
from services.api_gateway.main import app, read_app
from services.common.security import LocalTTLCache, SlidingWindowRateLimiter, create_access_token, decode_access_token

client = TestClient(app)


# ==================== 1. Cleaning Core Unit Tests ====================
def test_clean_series_price_conflict_duplicate_and_gaps():
    df = pd.DataFrame(
        {
            "date": ["2025-01-02", "2025-01-02", "2025-01-03", "2025-01-03", "bad-date", "2025-01-06"],
            "close": [100.0, 100.0, 101.0, 105.0, 102.0, 104.0],
        }
    )
    cal = {"2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07"}
    good, bad, copies, gaps = clean_series(df, "date", "close", "000300.SH", "价格", "指数点", calendar=cal)
    assert len(good) == 2  # 2025-01-02 and 2025-01-06
    assert len(copies) == 1  # exact duplicate 2025-01-02
    assert len(bad) == 3  # 2 conflict rows on 01-03 + 1 bad-date
    assert list(gaps["缺失交易日"]) == ["2025-01-03"]


def test_clean_series_bond_yield_bp():
    df = pd.DataFrame({"date": ["2025-01-02", "2025-01-03"], "yield": [2.10, 2.15]})
    cal = {"2025-01-02", "2025-01-03"}
    good, bad, copies, gaps = clean_series(df, "date", "yield", "CN10Y", "国债收益率", "百分数（2 表示 2%）", calendar=cal)
    assert len(good) == 2
    assert pytest.approx(good["日变化（bp）"].iloc[1], abs=1e-6) == 5.0


def test_sentiment_and_repair_suggestions():
    scores_zh = score_sentiment_series(pd.Series(["股市强劲上涨突破新高", "通胀风险导致市场暴跌回撤"]), lang="zh")
    assert scores_zh[0] > 0 and scores_zh[1] < 0
    scores_en = score_sentiment_series(pd.Series(["Bullish rally and strong growth", "Bearish crash recession risk"]), lang="en")
    assert scores_en[0] > 0 and scores_en[1] < 0
    assert "全球权益" in detect_topics("美股标普500资金流入创新高")
    assert strip_html("<p>Hello <b>World</b></p>") == "Hello  World"
    sugg = build_repair_suggestions(100, 5, 2, 3, {"日期无效": 5})
    assert len(sugg) == 3


# ==================== 2. Flink Streaming CEP Unit Tests ====================
def test_flink_streaming_window_and_cep_alert():
    eng = StreamingWindowFeatureEngine(window_size=10, vol_threshold=0.25, z_threshold=2.0)
    prices = [100, 100.2, 100.1, 100.3, 100.4, 100.2, 100.5, 85.0]  # sudden -15% crash!
    last_out = None
    for i, p in enumerate(prices):
        last_out = eng.process_event({"asset_code": "000300.SH", "trade_date": f"2026-05-0{i+1}", "value": p})
    assert last_out is not None
    assert last_out["ann_vol20"] > 0.25
    assert last_out["cep_alert"] is not None
    assert last_out["cep_alert"]["rule_code"] == "FLINK_CEP_VOL_ANOMALY"


# ==================== 3. Security, Cache & Rate Limiter Tests ====================
def test_security_jwt_cache_and_ratelimit():
    hashed = hash_password("Secret@123")
    assert verify_password("Secret@123", hashed)
    assert not verify_password("WrongPass", hashed)

    tok = create_access_token("tester", "admin")
    payload = decode_access_token(tok)
    assert payload["sub"] == "tester" and payload["role"] == "admin"

    c = LocalTTLCache(maxsize=2, default_ttl=5.0)
    c.set("k1", 1)
    c.set("k2", 2)
    assert c.get("k1") == 1
    c.set("k3", 3)  # evicts k2 (LRU)
    assert c.get("k2") is None
    assert c.stats()["hits"] >= 1

    rl = SlidingWindowRateLimiter(max_requests=2, window_seconds=60)
    assert rl.allow("127.0.0.1") and rl.allow("127.0.0.1")
    assert not rl.allow("127.0.0.1")


# ==================== 4. Gateway REST, GraphQL, WebSocket & Perf Tests ====================
def test_gateway_five_datasets_and_regime_endpoints():
    r_ov = client.get("/api/v1/data/overview")
    assert r_ov.status_code == 200
    ov = r_ov.json()
    assert ov["assets"] >= 39
    assert ov["derived_sheets"] >= 31
    assert ov["macro_calendar_rows"] > 100_000
    assert ov["news_total_scanned"] > 500_000
    assert ov["research_reports"] >= 1000

    # Asset series
    assets = client.get("/api/v1/data/assets").json()
    first_code = assets[0]["asset_code"]
    r_ser = client.get(f"/api/v1/data/assets/{first_code}/series?limit=30")
    assert r_ser.status_code == 200 and len(r_ser.json()["series"]) > 0

    # Derived, Calendar, Sentiment, Reports, Quality, Lineage
    assert len(client.get("/api/v1/data/derived/sheets").json()) >= 31
    assert client.get("/api/v1/data/calendar?keyword=CPI&limit=5").json()["total"] > 0
    assert len(client.get("/api/v1/data/sentiment/daily?source_type=news&limit=10").json()) > 0
    reps = client.get("/api/v1/data/reports?limit=5").json()
    assert reps["total"] == 1000
    rep_detail = client.get(f"/api/v1/data/reports/{reps['items'][0]['id']}").json()
    assert len(rep_detail["content_markdown"]) > 20
    assert client.get("/api/v1/data/quality").json()["summary"]["files_audited"] >= 70
    assert len(client.get("/api/v1/data/lineage").json()) >= 6

    # Feature & Regime & Diagnostics
    reg = client.get("/api/v1/regimes/current").json()
    assert reg["regime_id"] in (0, 1, 2, 3)
    diag = client.get("/api/v1/features/diagnostics").json()
    assert diag["backtest"]["strategy_metrics"]["sharpe"] > diag["backtest"]["benchmark_metrics"]["sharpe"]


def test_auth_protected_alert_crud_and_sql_injection_safety():
    # Unauthenticated write must be rejected
    r_unauth = client.post(
        "/api/v1/alerts/rules",
        json={"rule_code": "R_TEST", "rule_name": "Test", "severity": "INFO", "condition_json": {"metric": "spx_vol20", "op": ">", "threshold": 0.9}},
    )
    assert r_unauth.status_code == 401

    # Login via JWT using an ephemeral test admin token (zero hardcoded passwords in tests!)
    headers = {"Authorization": f"Bearer {create_access_token('pytest_admin', 'admin')}"}

    # Create & soft-delete rule
    r_create = client.post(
        "/api/v1/alerts/rules",
        headers=headers,
        json={"rule_code": "R_UNIT_TEST", "rule_name": "UnitTest", "severity": "INFO", "condition_json": {"metric": "spx_vol20", "op": ">", "threshold": 0.99}},
    )
    assert r_create.status_code == 200
    r_del = client.delete("/api/v1/alerts/rules/R_UNIT_TEST", headers=headers)
    assert r_del.status_code == 200

    # Parameterized query resists SQL injection payload cleanly
    r_sqli = client.get("/api/v1/data/calendar?keyword=' OR '1'='1")
    assert r_sqli.status_code == 200 and r_sqli.json()["total"] == 0

    # RBAC: analyst role must be rejected (403) on admin-only write endpoints
    analyst_tok = create_access_token("analyst_user", "analyst")
    r_forbid = client.delete("/api/v1/alerts/rules/R_REGIME_RISK_OFF", headers={"Authorization": f"Bearer {analyst_tok}"})
    assert r_forbid.status_code == 403


def test_clean_preview_handles_nan_and_invalid_dates_without_500():
    r = client.post(
        "/api/v1/data/clean/preview",
        json={
            "code": "000300.SH", "kind": "价格", "unit": "指数点", "date_col": "date", "value_col": "close",
            "rows": [
                {"date": "2026-05-04", "close": 3650.2},
                {"date": "2026-05-05", "close": 3660.0},
                {"date": "2026-05-05", "close": 3710.5},
                {"date": "invalid-date", "close": 3670.0},
            ],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["accepted"] == 1 and body["quarantined"] == 3


def test_graphql_websocket_and_cached_latency_under_50ms():
    r_gql = client.post("/graphql", json={"query": "{ currentRegime { tradeDate regimeLabel confidence } recentAlerts(limit: 3) { ruleCode severity } }"})
    assert r_gql.status_code == 200
    assert "currentRegime" in r_gql.json()["data"]

    with client.websocket_connect("/ws/realtime") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "regime_heartbeat"
        assert "current_regime" in msg

    # Warm cache then measure 20 consecutive API calls (must be < 50ms avg)
    client.get("/api/v1/regimes/current")
    t0 = time.perf_counter()
    for _ in range(20):
        assert client.get("/api/v1/regimes/current").status_code == 200
    avg_ms = (time.perf_counter() - t0) * 1000.0 / 20.0
    assert avg_ms < 50.0, f"Expected <50ms cached response, got {avg_ms:.2f}ms"


def test_read_gateway_accepts_queries_and_keeps_stream_on_primary():
    reader = TestClient(read_app)
    response = reader.get("/api/v1/features/diagnostics")
    assert response.status_code == 200
    assert float(response.headers["X-Response-Time-Ms"]) >= 0

    query = {"query": "{ currentRegime { tradeDate } recentAlerts(limit: 3) { ruleCode } }"}
    assert reader.post("/graphql", json=query).json()["data"]["currentRegime"]["tradeDate"]
    assert reader.post("/graphql", json={"query": "{ missingField }"}).json()["errors"]
    assert reader.post("/api/v1/stream/stop").status_code == 404
    assert reader.get("/api/v1/alerts/events").status_code == 404


def test_what_if_simulator_and_service_registry():
    r_sim = client.post(
        "/api/v1/regimes/simulate",
        json={"overrides": {"spx_vol20": 0.60, "hs300_ret20": -0.22, "us10y_chg20": -0.50, "gold_mom20": 0.14}},
    )
    assert r_sim.status_code == 200
    sim = r_sim.json()
    assert sim["predicted_regime_id"] == 3, f"Extreme crash should predict Risk-Off (3), got {sim}"
    assert abs(sum(sim["recommended_allocation_pct"].values()) - 100.0) < 0.5

    r_svc = client.get("/api/v1/system/services")
    assert r_svc.status_code == 200
    assert len(r_svc.json()["services"]) == 4


def test_realtime_stream_ms_latency_and_100k_eps_benchmark():
    # 1. Verify single-tick O(1) incremental feature + online Regime + CEP compute < 10ms
    r_tick = client.post(
        "/api/v1/alerts/stream/simulate",
        headers={"Authorization": f"Bearer {create_access_token('test', 'admin')}"},
        json={"asset_code": "000300.SH", "trade_date": "2026-05-04", "value": 3680.5},
    )
    assert r_tick.status_code == 200
    ev = r_tick.json()
    assert ev["type"] == "stream_tick"
    assert ev["compute_ms"] < 20.0
    assert "regime_label" in ev["regime"]

    # 2. Verify 100,000-event vectorized streaming throughput > 100,000 events/sec
    r_bench = client.post("/api/v1/stream/benchmark?n_events=100000", headers={"Authorization": f"Bearer {create_access_token('test', 'admin')}"})
    assert r_bench.status_code == 200
    b = r_bench.json()
    assert b["events_tested"] == 100_000
    assert b["meets_100k_eps_target"] is True
    assert b["throughput_events_per_sec"] >= 100_000


def test_explainability_model_comparison_external_and_csv_export(monkeypatch):
    # Exercise both external failure paths without waiting for the provider's network retries.
    from pipeline import external_opensource as external

    def offline(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(external, "_fetch_akshare_cls_sync", offline)
    monkeypatch.setattr(external.httpx.AsyncClient, "get", offline)
    diag = client.get("/api/v1/features/diagnostics").json()
    assert "model_comparison" in diag and len(diag["model_comparison"]) == 4
    assert any("Jump Model" in m["model"] for m in diag["model_comparison"])
    assert "explainability" in diag and len(diag["explainability"]["drivers"]) >= 5

    r_ext = client.get("/api/v1/data/external")
    assert r_ext.status_code == 200 and [s["status"] for s in r_ext.json()["sources"]] == ["UNAVAILABLE", "OFFLINE_FALLBACK"]

    r_csv = client.get("/api/v1/regimes/export.csv?limit=50")
    assert r_csv.status_code == 200 and "trade_date,regime_id" in r_csv.text


def test_jump_model_breakpoints_and_daily_brief():
    import numpy as np
    from pipeline.jump_model import StatisticalJumpModel, detect_structural_breakpoints

    rng = np.random.default_rng(7)
    X = np.vstack([
        rng.normal(0.0, 0.3, size=(80, 4)),
        rng.normal(2.5, 0.4, size=(80, 4)),
        rng.normal(-2.0, 0.4, size=(80, 4)),
    ])
    jm = StatisticalJumpModel(n_states=3, jump_penalty=5.0, max_iter=10).fit(X)
    preds = jm.predict_causal(X)
    assert len(preds) == len(X)
    assert len(set(preds.tolist())) >= 2

    dates = [f"2024-01-{i%28+1:02d}" for i in range(len(X))]
    bkps = detect_structural_breakpoints(dates, X[:, 0], n_bkps=3)
    assert len(bkps) == 3

    r_brief = client.get("/api/v1/reports/daily-brief")
    assert r_brief.status_code == 200
    assert "# 市场状态投研简报" in r_brief.json()["markdown"]


def test_full_corpus_sentiment_search_and_middleware_probe():
    r_news = client.get("/api/v1/data/sentiment/search?source_type=news&page=1&page_size=10")
    assert r_news.status_code == 200
    body_n = r_news.json()
    assert body_n["total"] > 900_000, f"Expected >900k full news rows, got {body_n['total']}"
    assert len(body_n["items"]) == 10

    r_kw = client.get("/api/v1/data/sentiment/search?source_type=news&keyword=降息&page=1&page_size=5")
    assert r_kw.status_code == 200
    assert r_kw.json()["total"] > 0

    # Verify body-only keywords (present in HTML content column of 新闻.zip, not in title) match!
    r_body = client.get("/api/v1/data/sentiment/search?source_type=news&keyword=会上董秘&page=1&page_size=5")
    assert r_body.status_code == 200
    assert r_body.json()["total"] > 0, "Expected news body content search to hit 会上董秘"

    r_tech = client.get("/api/v1/data/sentiment/search?source_type=tech_x&page=1&page_size=10")
    assert r_tech.status_code == 200
    assert r_tech.json()["total"] > 40_000

    r_svc = client.get("/api/v1/system/services").json()
    assert "middleware" in r_svc and len(r_svc["middleware"]["components"]) >= 4
    assert "backend" in r_svc["cache"]


def test_streaming_bar_freq_isolation_flink_river_and_notify_units():
    from flink_jobs.realtime_feature_job import StreamingWindowFeatureEngine
    from services.common.realtime_engine import RealtimeStreamEngine

    # 1. Flink operator: 1d annualizes with sqrt(252), tick reports bps without sqrt(252) and isolates state
    flk = StreamingWindowFeatureEngine(window_size=20)
    for i, v in enumerate([100, 102, 98, 103, 97, 104, 96]):
        out_1d = flk.process_event({"asset_code": "BTCUSDT", "trade_date": f"2026-05-0{i+1}", "value": v, "bar_freq": "1d"})
        out_tk = flk.process_event({"asset_code": "BTCUSDT", "trade_date": "2026-12-04", "value": 60000 + i * 10 * (-1) ** i, "bar_freq": "tick"})
    assert out_1d["bar_freq"] == "1d" and out_1d["ann_vol20"] is not None and out_1d["tick_vol_bps"] is None
    assert out_tk["bar_freq"] == "tick" and out_tk["ann_vol20"] is None and out_tk["tick_vol_bps"] is not None
    assert "BTCUSDT:1d" in flk.price_buffers and "BTCUSDT:tick" in flk.price_buffers

    # 2. Local engine: explicit bar_freq + isolated River state keys + tick alert unit check
    eng = RealtimeStreamEngine()
    for i, v in enumerate([100, 101, 99, 102, 98, 103, 97]):
        ev_1d = eng.process_tick("BTCUSDT", f"2026-05-0{i+1}", v, source="manual_feed", bar_freq="1d")
        ev_tk = eng.process_tick("BTCUSDT", "2026-12-04", 60000 + i * 20 * (-1) ** i, source="manual_feed", bar_freq="tick")
    assert ev_1d["bar_freq"] == "1d" and ev_1d["ann_vol20_pct"] is not None and ev_1d["tick_vol_bps"] is None
    assert ev_tk["bar_freq"] == "tick" and ev_tk["ann_vol20_pct"] is None and ev_tk["tick_vol_bps"] is not None
    assert "BTCUSDT:1d" in eng._river_hst and "BTCUSDT:tick" in eng._river_hst

    # 3. API endpoint explicit bar_freq="tick"
    r_api = client.post(
        "/api/v1/alerts/stream/simulate",
        headers={"Authorization": f"Bearer {create_access_token('test', 'admin')}"},
        json={"asset_code": "BTCUSDT", "trade_date": "2026-12-04", "value": 60120.5, "bar_freq": "tick"},
    )
    assert r_api.status_code == 200
    assert r_api.json()["bar_freq"] == "tick" and r_api.json()["ann_vol20_pct"] is None


def test_flink_wrapper_state_save_restore_and_notify_payload(monkeypatch):
    import json
    from flink_jobs.realtime_feature_job import make_state_key, process_keyed_json
    from services.common import notifier
    from services.common.realtime_engine import RealtimeStreamEngine

    # 1. Verify Flink KeyedProcessFunction wrapper save/restore with composite key `asset:bar_freq`
    assert make_state_key({"asset_code": "BTCUSDT", "bar_freq": "tick"}) == "BTCUSDT:tick"
    state_json = None
    last_out = None
    for i, val in enumerate([60000, 60010, 59990, 60020, 59980, 60030, 59970]):
        raw = json.dumps({"asset_code": "BTCUSDT", "trade_date": "2026-12-04", "value": val, "bar_freq": "tick"})
        out_json, state_json = process_keyed_json(raw, state_json)
        last_out = json.loads(out_json)
    assert last_out["bar_freq"] == "tick"
    assert last_out["ann_vol20"] is None and last_out["tick_vol_bps"] is not None
    prices_saved, returns_saved, _ = json.loads(state_json)
    assert len(prices_saved) == 7 and len(returns_saved) == 6

    # 2. Capture actual dispatch_alert_async payloads for both `tick` and `1d` CEP alerts
    captured = []
    monkeypatch.setattr(notifier, "dispatch_alert_async", lambda **kw: captured.append(kw))
    eng = RealtimeStreamEngine()
    # Trigger a 1d volatility alert
    for i, val in enumerate([100, 108, 92, 109, 91, 112, 88]):
        eng.process_tick("000300.SH", f"2026-05-0{i+1}", val, source="replay_2020", bar_freq="1d")
    # Trigger a tick tail Z-score alert (10 calm baseline ticks then sharp jump -> zscore > 2.5)
    for i, val in enumerate([60000, 60001, 60000, 60001, 60000, 60001, 60000, 60001, 60000, 60001, 60500]):
        eng.process_tick("BTCUSDT", "2026-12-04", val, source="binance_live", bar_freq="tick")

    d1_alerts = [c["detail"] for c in captured if c["detail"].get("标的") == "000300.SH"]
    tk_alerts = [c["detail"] for c in captured if c["detail"].get("标的") == "BTCUSDT"]
    assert d1_alerts, "Expected at least one 1d CEP alert notification"
    assert tk_alerts, "Expected at least one tick CEP alert notification"
    assert "20日年化波动率" in d1_alerts[0] and d1_alerts[0]["20日年化波动率"].endswith("%")
    assert "20-Tick 滚动波动率" in tk_alerts[0] and tk_alerts[0]["20-Tick 滚动波动率"].endswith("bps")
    assert "20日年化波动率" not in tk_alerts[0]


def test_multimodal_text_dimensions_and_allocation_advice_endpoints():
    from pipeline.cleaner_core import extract_structured_text_dimensions

    zh_dims = extract_structured_text_dimensions(
        pd.Series(
            [
                "央行宣布降准释放流动性，A股强劲反弹大涨，多家龙头公司公告大额回购增持",
                "市场恐慌抛售引发暴跌，某房企债券违约并遭大股东减持预亏",
                "某医疗器械子公司获批一项普通外观设计证书",
            ]
        ),
        lang="zh",
    )
    assert zh_dims.loc[0, "is_domain_macro"] == 1.0 and zh_dims.loc[0, "policy_net"] > 0 and zh_dims.loc[0, "corp_breadth"] > 0
    assert zh_dims.loc[1, "panic_hits"] >= 2.0 and zh_dims.loc[1, "polarity_score"] < 0 and zh_dims.loc[1, "corp_breadth"] < 0
    assert zh_dims.loc[2, "is_domain_macro"] == 0.0

    en_dims = extract_structured_text_dimensions(
        pd.Series(["My Gladiator 2 movie review was strong", "Nvidia GPU AI capex demand surge and market rally"]),
        lang="en",
    )
    assert en_dims.loc[0, "is_domain_macro"] == 0.0 and en_dims.loc[0, "polarity_score"] == 0.0
    assert en_dims.loc[1, "is_domain_macro"] == 1.0 and en_dims.loc[1, "polarity_score"] > 0.0

    read_client = TestClient(read_app)
    for m in ("2x2", "gmm"):
        r_adv = read_client.get(f"/api/v1/regimes/allocation-advice?model={m}")
        assert r_adv.status_code == 200
        adv = r_adv.json()
        items = adv["allocation_reference"]["items"]
        assert len(items) == 5
        assert abs(sum(it["target_pct"] for it in items) - 100.0) <= 0.2
        assert adv["macro_compass"]["regime_id"] in (0, 1, 2, 3)

    r_csv = read_client.get("/api/v1/regimes/allocation-advice.csv?model=2x2")
    assert r_csv.status_code == 200 and "target_weight_pct" in r_csv.text

    r_abl = read_client.get("/api/v1/features/multimodal-ablation")
    assert r_abl.status_code == 200
    abl = r_abl.json()
    assert len(abl["dataset_utility"]) == 5 and len(abl["text_dimensions"]) == 6
    codes = {row["code"]: row for row in abl["ablation_full_oos"]}
    assert codes["M4_NEW_6D"]["oos_auc"] > codes["EARLY_LR"]["oos_auc"]


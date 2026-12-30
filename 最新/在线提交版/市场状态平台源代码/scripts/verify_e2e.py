"""End-to-End (E2E) Live Delivery Verifier across all 6 stages of the Market Regime Platform.

Verifies against a running stack (default http://127.0.0.1:3100):
  Stage 1: Distributed Service Health & Storage Governance
  Stage 2: 5 Competition Datasets (1.73M rows), MinIO Full-Text Reports, FTS5 Search & Lineage
  Stage 3: Dual-Model Causal Inference (2x2 & GMM) + 5-Dataset Modality Orthogonality & 6D Text Ablation
  Stage 4: Executive Asset Allocation Advice (sum=100%), CSV Rebalance Sheet, Custom Sandbox & Daily Brief
  Stage 5: Real-Time Stream Engine, CEP Alert Rules/Events & Cross-5-Dataset Historical Time-Machine
  Stage 6: Concurrent REST + GraphQL Latency Gate (P95 < 50 ms, 0% Error)
"""
from __future__ import annotations

import argparse
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request


def _req(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: Any = None,
    timeout: float = 8.0,
    extra_headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Any, float]:
    url = base_url.rstrip("/") + path
    data = None
    headers = {"Accept": "application/json, text/csv, */*"}
    if extra_headers:
        headers.update(extra_headers)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        ctype = resp.headers.get("Content-Type", "")
        if "json" in ctype:
            body = json.loads(raw.decode("utf-8"))
        else:
            body = raw.decode("utf-8", errors="replace")
        return resp.status, body, elapsed_ms


def run_e2e(base_url: str) -> int:
    results: List[Tuple[str, bool, str]] = []

    def step(stage_name: str, fn: Callable[[], str]) -> None:
        try:
            detail = fn()
            results.append((stage_name, True, detail))
            print(f"[PASS] {stage_name}: {detail}")
        except Exception as exc:
            results.append((stage_name, False, str(exc)))
            print(f"[FAIL] {stage_name}: {exc}")

    # Stage 1: Health & Microservice Governance
    def s1() -> str:
        code, svcs, ms = _req(base_url, "/api/v1/system/services")
        assert code == 200 and isinstance(svcs, dict), f"unexpected /system/services response: {code}"
        svc_list = svcs.get("services") or []
        up_cnt = sum(1 for s in svc_list if s.get("status") == "UP")
        assert up_cnt == len(svc_list) and up_cnt == 4, f"unhealthy services: {svc_list}"
        components = svcs["middleware"]["components"]
        assert len(components) == 5 and all(c["status"] == "UP" for c in components), components
        return f"{up_cnt}/{len(svc_list)} 核心服务在线 ({svcs.get('architecture_mode', 'OK')}, {ms:.1f}ms)"

    # Stage 2: 5 Datasets Full Ingestion, FTS5, MinIO Report & Lineage
    def s2() -> str:
        _, ov, _ = _req(base_url, "/api/v1/data/overview")
        _, dq, _ = _req(base_url, "/api/v1/data/quality")
        _, lin, _ = _req(base_url, "/api/v1/data/lineage")
        _, reps, _ = _req(base_url, "/api/v1/data/reports?limit=2")
        _, srch, _ = _req(base_url, "/api/v1/data/sentiment/search?source_type=news&page=1&page_size=5")
        assert ov["assets"] >= 39 and ov["derived_sheets"] >= 31, f"incomplete price/derived: {ov}"
        assert ov["macro_calendar_rows"] >= 180_000 and ov["news_total_scanned"] >= 900_000 and ov["research_reports"] >= 1000
        first_rep_id = reps["items"][0]["id"]
        _, rep_md, _ = _req(base_url, f"/api/v1/data/reports/{first_rep_id}")
        assert len(rep_md.get("content_markdown", "")) > 100, "MinIO report markdown empty"
        assert len(lin) >= 6 and srch.get("total", 0) >= 900_000
        total_rows = (
            ov["asset_price_rows"] + ov["derived_rows"] + ov["macro_calendar_rows"]
            + ov["news_total_scanned"] + ov["tech_total_scanned"] + ov["wechat_articles"] + ov["research_reports"]
        )
        return (
            f"五类数据共 {total_rows:,} 条 | 完整率 {dq['summary']['overall_completeness_pct']}% | "
            f"MinIO 全文研报与 FTS5 检索就绪 | 血缘节点边 {len(lin)} 条"
        )

    # Stage 3: Dual-Model Causal Inference & 5-Dataset Multimodal Text Ablation
    def s3() -> str:
        _, r2, _ = _req(base_url, "/api/v1/regimes/current?model=2x2")
        _, rg, _ = _req(base_url, "/api/v1/regimes/current?model=gmm")
        _, mm, _ = _req(base_url, "/api/v1/features/multimodal-ablation")
        assert r2["regime_id"] in (0, 1, 2, 3) and rg["regime_id"] in (0, 1, 2, 3)
        ladder = {r["code"]: r for r in mm.get("ablation_full_oos", [])}
        assert "M4_NEW_6D" in ladder and "EARLY_LR" in ladder, "missing ablation ladder rows"
        auc_6d = ladder["M4_NEW_6D"]["oos_auc"]
        auc_early = ladder["EARLY_LR"]["oos_auc"]
        assert auc_6d > auc_early and auc_6d >= 0.59, f"ablation AUC unexpected: {auc_6d} vs {auc_early}"
        assert len(mm.get("text_dimensions", [])) == 6 and len(mm.get("dataset_utility", [])) == 5
        return (
            f"2×2={r2['regime_label']} | GMM={rg['regime_label']} | "
            f"分模态+6D文本 OOS AUC={auc_6d:.4f} (优于单模型宽表 {auc_early:.4f})"
        )

    # Stage 4: Executive Asset Allocation Advice, CSV Export, Custom Backtest Sandbox & Daily Brief
    def s4() -> str:
        _, adv, _ = _req(base_url, "/api/v1/regimes/allocation-advice?model=2x2")
        _, csv_txt, _ = _req(base_url, "/api/v1/regimes/allocation-advice.csv?model=2x2")
        _, bt, _ = _req(base_url, "/api/v1/regimes/backtest-custom", method="POST", payload={"model": "2x2", "tc_bps": 10.0, "preset": "balanced"})
        _, brf, _ = _req(base_url, "/api/v1/reports/daily-brief?model=2x2")
        items = adv["allocation_reference"]["items"]
        w_sum = round(sum(float(x["target_pct"]) for x in items), 1)
        assert len(items) == 5 and abs(w_sum - 100.0) <= 0.2, f"weights sum != 100%: {w_sum}"
        assert "target_weight_pct" in csv_txt and len(csv_txt.strip().splitlines()) == 6
        assert bt["strategy_metrics"]["ann_return_pct"] is not None
        assert len(brf.get("markdown", "")) > 400 and "协同" in brf["markdown"]
        top_over = max(items, key=lambda x: x["active_delta_pct"])
        return (
            f"五资产权重合计 {w_sum:.1f}% (最大超配: {top_over['asset']} {top_over['active_delta_pct']:+.1f}%) | "
            f"CSV调仓单/回测沙盒/晨报 ({len(brf['markdown'])}字) 全通"
        )

    # Stage 5: Stream Engine, RBAC Auth Gate, Alert CEP & Cross-5-Dataset Time-Machine
    def s5() -> str:
        _, st, _ = _req(base_url, "/api/v1/stream/status")
        _, rules, _ = _req(base_url, "/api/v1/alerts/rules")
        _, events, _ = _req(base_url, "/api/v1/alerts/events?limit=5")
        _, snap, _ = _req(base_url, "/api/v1/regimes/snapshot?trade_date=2008-10-15")
        assert "feed_mode" in st and len(rules) >= 4 and isinstance(events, list)
        assert snap["trade_date"].startswith("2008-10") and len(snap.get("top_features", [])) >= 10

        # If local .env generated by init-secrets/gen_env exists, authenticate via JWT and verify live stream push
        env_path = Path(__file__).resolve().parent.parent / ".env"
        admin_pw = os.getenv("ADMIN_DEFAULT_PASSWORD", "")
        if not admin_pw and env_path.is_file() and urllib.parse.urlsplit(base_url).hostname in {"localhost", "127.0.0.1", "::1"}:
            for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("ADMIN_DEFAULT_PASSWORD="):
                    admin_pw = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
        assert st.get("kafka_ready") is True, "Kafka 未就绪或当前使用本地模式"
        stream_note = "Kafka 消费者就绪，未配置管理员凭据，未测流写入"
        if admin_pw:
            _, login_res, _ = _req(
                base_url,
                "/api/v1/auth/login",
                method="POST",
                payload={"username": "admin", "password": admin_pw},
            )
            tok = login_res["access_token"]
            asset = "SPX.AUDIT" + uuid.uuid4().hex[:8]
            _, sim, sim_ms = _req(
                base_url,
                "/api/v1/alerts/stream/simulate",
                method="POST",
                payload={"asset_code": asset, "trade_date": "2026-12-10", "value": 98500.0, "bar_freq": "tick"},
                extra_headers={"Authorization": f"Bearer {tok}"},
            )
            assert sim.get("asset_code") == asset and sim.get("pipeline") == "kafka-flink"
            _, hot, _ = _req(base_url, f"/api/v1/features/latest?asset_code={asset}&bar_freq=tick")
            assert hot["event_id"] == sim["event_id"], "Redis 热特征与实时事件不一致"
            stream_note = "Kafka → Flink → 网关 → Redis 同一事件校验通过"
            stream_note = f"{stream_note} + JWT鉴权流推演 ({sim_ms:.1f}ms)"
        return (
            f"{stream_note} | CEP 规则 {len(rules)} 条 (历史预警 {len(events)}+ 条) | "
            f"时光机 (2008-10-15) 跨五源特征 {len(snap['top_features'])} 项"
        )

    # Stage 6: Concurrent REST + GraphQL Latency Gate (HTTP/1.1 Keep-Alive, P95 < 50ms)
    def s6() -> str:
        parsed = urllib.parse.urlparse(base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        endpoints = [
            ("GET", "/api/v1/regimes/current?model=2x2", None),
            ("GET", "/api/v1/regimes/allocation-advice?model=2x2", None),
            ("GET", "/api/v1/features/multimodal-ablation", None),
            ("GET", "/api/v1/data/overview", None),
            ("POST", "/graphql", json.dumps({"query": "{ currentRegime(model: \"2x2\") { tradeDate regimeLabel confidence } }"}).encode("utf-8")),
        ]
        tls_local = threading.local()

        def _ka_req(item: Tuple[str, str, Any]) -> float:
            conn = getattr(tls_local, "conn", None)
            if conn is None:
                conn = (http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection)(host, port, timeout=8.0)
                tls_local.conn = conn
            hdrs = {"Connection": "keep-alive", "Accept": "application/json"}
            if item[2] is not None:
                hdrs["Content-Type"] = "application/json"
            t0 = time.perf_counter()
            conn.request(item[0], item[1], body=item[2], headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            if item[1] == "/graphql":
                obj = json.loads(raw)
                assert not obj.get("errors") and obj["data"]["currentRegime"]["tradeDate"]
            ms = (time.perf_counter() - t0) * 1000.0
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status} on {item[1]}")
            return ms

        with ThreadPoolExecutor(max_workers=20) as pool:
            # Warm all 6 read-gateway workers & keep-alive sockets
            list(pool.map(_ka_req, endpoints * 8))
            tasks = endpoints * 30  # 150 requests across 20 threads
            latencies = list(pool.map(_ka_req, tasks))

        lat_sorted = sorted(latencies)
        p50 = lat_sorted[len(lat_sorted) // 2]
        p95 = lat_sorted[int(len(lat_sorted) * 0.95)]
        assert p95 < 50.0, f"P95 {p95:.2f}ms >= 50ms threshold"
        return f"20 线程共 150 次请求 0 错误 | P50={p50:.2f}ms, P95={p95:.2f}ms (< 50ms 达标)"

    print(f"=== 开始端到端 (End-to-End) 六阶段全链路活体验收 [{base_url}] ===")
    step("Stage 1/6 分布式服务与存储探活", s1)
    step("Stage 2/6 五类173.3万数据/MinIO/FTS5/血缘", s2)
    step("Stage 3/6 双模型推理与五模态6D文本消融", s3)
    step("Stage 4/6 资产配置参考单/沙盒/晨报交付", s4)
    step("Stage 5/6 实时流CEP预警与历史时光机", s5)
    step("Stage 6/6 REST+GraphQL 20线程响应检查", s6)

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n=== 端到端全链路验收汇总: {passed}/{len(results)} 阶段通过 ===")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verify End-to-End Market Regime Platform Delivery.")
    parser.add_argument("--url", default="http://127.0.0.1:3100", help="Target platform base URL")
    args = parser.parse_args()
    try:
        sys.exit(run_e2e(args.url))
    except urllib.error.URLError as e:
        print(f"[ERROR] 无法连接目标服务 {args.url}: {e}", file=sys.stderr)
        sys.exit(2)

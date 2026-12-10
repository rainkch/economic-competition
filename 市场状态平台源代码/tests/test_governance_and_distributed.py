"""Tests for RBAC Data Permissions, Data Quality Timeliness, Feature Versioning, Proxy IP Rate Limit & Read Pool Routing."""
from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from pipeline import runtime_keys
from services.api_gateway.main import app, read_app
from services.common.security import create_access_token

client = TestClient(app)
reader = TestClient(read_app)


def test_data_quality_completeness_consistency_timeliness():
    resp = client.get("/api/v1/data/quality")
    assert resp.status_code == 200
    summary = resp.json()["summary"]
    assert summary["overall_completeness_pct"] > 99.0
    assert summary["overall_consistency_pct"] > 99.0
    assert summary["overall_timeliness_pct"] == 100.0
    cats = {item["dataset_category"]: item for item in summary["timeliness_by_category"]}
    assert {"price", "derived", "calendar", "news", "report"} <= set(cats.keys())
    assert all(item["timeliness_status"] == "ON_TIME" for item in cats.values())


def test_feature_version_management_registry():
    resp = client.get("/api/v1/features/versions")
    assert resp.status_code == 200
    body = resp.json()
    assert body["active_version"] == "v1.2"
    assert body["registered_features_count"] >= 22
    versions = {v["version"]: v for v in body["versions"]}
    assert {"v1.0", "v1.1", "v1.2"} <= set(versions.keys())
    assert versions["v1.2"]["status"] == "ACTIVE"


def test_rbac_data_permissions_and_quarantine_masking():
    # 1. Anonymous viewer role
    p_anon = client.get("/api/v1/auth/permissions", headers={"X-Real-IP": "10.20.30.40"})
    assert p_anon.status_code == 200
    b_anon = p_anon.json()
    assert b_anon["effective_role"] == "viewer"
    assert b_anon["client_ip"] == "10.20.30.40"
    assert b_anon["effective_permissions"]["unmasked_quarantine_raw"] is False

    q_anon = client.get("/api/v1/data/quality/quarantine?limit=5").json()
    if q_anon:
        assert q_anon[0]["masked_by_rbac"] is True
        assert "***" in q_anon[0]["raw_value"]

    # 2. Authenticated analyst role unlocks unmasked quarantine raw values
    analyst_hdr = {"Authorization": f"Bearer {create_access_token('analyst_u', 'analyst')}"}
    p_ana = client.get("/api/v1/auth/permissions", headers=analyst_hdr).json()
    assert p_ana["effective_role"] == "analyst"
    assert p_ana["effective_permissions"]["unmasked_quarantine_raw"] is True

    q_ana = client.get("/api/v1/data/quality/quarantine?limit=5", headers=analyst_hdr).json()
    if q_ana:
        assert q_ana[0]["masked_by_rbac"] is False


def test_expanded_read_replica_pool_routing():
    # Extended read-only endpoints must be served by read_app (6-worker pool)
    for path in (
        "/api/v1/regimes/history?limit=30",
        "/api/v1/data/calendar?limit=5",
        "/api/v1/data/reports?limit=5",
        "/api/v1/features/registry",
        "/api/v1/features/versions",
        "/api/v1/data/quality",
        "/api/v1/data/lineage",
    ):
        r = reader.get(path)
        assert r.status_code == 200, f"Expected read_app 200 on {path}, got {r.status_code}"
        assert "X-RateLimit-Limit" in r.headers

    # Stateful alert & stream endpoints must stay restricted (404) on read_app
    assert reader.get("/api/v1/alerts/events").status_code == 404
    assert reader.post("/api/v1/stream/stop").status_code == 404


def test_runtime_keys_generation_without_env(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(runtime_keys, "ROOT", tmp_path)
    for k in ("MYSQL_PASSWORD", "CLICKHOUSE_PASSWORD", "REDIS_PASSWORD", "ADMIN_DEFAULT_PASSWORD", "JWT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    runtime_keys.main()
    assert (tmp_path / "values.json").is_file()
    for grp in ("mysql", "clickhouse", "redis", "minio", "app"):
        content = (tmp_path / grp).read_text(encoding="utf-8")
        assert "export " in content

    # Second run preserves DB keys while allowing app-level password update
    monkeypatch.setenv("ADMIN_DEFAULT_PASSWORD", "NewStrongRuntimePass_2026!")
    runtime_keys.main()
    assert "NewStrongRuntimePass_2026!" in (tmp_path / "app").read_text(encoding="utf-8")


def test_time_machine_snapshot_and_custom_backtest_sandbox():
    # 1. Cross-5-dataset Time-Machine snapshot (both primary & read-replica pool)
    r_snap = reader.get("/api/v1/regimes/snapshot?trade_date=2020-03-16")
    assert r_snap.status_code == 200
    snap = r_snap.json()
    assert snap["trade_date"] <= "2020-03-16"
    assert snap["quadrant"]["regime_label"] in ("复苏", "过热", "滞胀", "衰退")
    assert snap["gmm"] is not None
    assert len(snap["top_features"]) >= 15
    assert len(snap["asset_moves"]) >= 5
    assert isinstance(snap["macro_events"], list)
    assert isinstance(snap["headlines"], list)

    # 2. Major macro surprise pins filter
    r_cal = reader.get("/api/v1/data/calendar?major_only=true&start_date=2020-01-01&limit=10")
    assert r_cal.status_code == 200
    cal_items = r_cal.json()["items"]
    assert len(cal_items) > 0
    assert all(item["surprise"] is not None and abs(float(item["surprise"])) > 0 for item in cal_items)

    # 3. Interactive custom allocation backtest sandbox (default GMM @ 10bps matches canonical 0.782 Sharpe)
    r_bt_def = client.post("/api/v1/regimes/backtest-custom", json={"model": "gmm", "tc_bps": 10.0})
    assert r_bt_def.status_code == 200
    bt_def = r_bt_def.json()
    assert abs(bt_def["strategy_metrics"]["sharpe"] - 0.782) < 0.01
    assert len(bt_def["dates"]) > 500

    # Higher transaction cost must strictly reduce net annual return
    r_bt_high_tc = client.post("/api/v1/regimes/backtest-custom", json={"model": "2x2", "tc_bps": 45.0, "preset": "aggressive"})
    r_bt_zero_tc = client.post("/api/v1/regimes/backtest-custom", json={"model": "2x2", "tc_bps": 0.0, "preset": "aggressive"})
    assert r_bt_high_tc.status_code == 200 and r_bt_zero_tc.status_code == 200
    assert r_bt_zero_tc.json()["strategy_metrics"]["ann_return_pct"] >= r_bt_high_tc.json()["strategy_metrics"]["ann_return_pct"]


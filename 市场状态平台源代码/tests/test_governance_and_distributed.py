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

"""Unit & API tests for Email/Feishu alert notification and Fear & Greed AI attribution."""
from __future__ import annotations

from fastapi.testclient import TestClient

from pipeline.external_opensource import _build_fng_ai_attribution
from services.api_gateway.main import app
from services.common import notifier
from services.common.security import create_access_token

client = TestClient(app)


def _admin_headers() -> dict:
    return {"Authorization": f"Bearer {create_access_token('admin', 'admin')}"}


def test_fng_ai_attribution_structure():
    res = _build_fng_ai_attribution(
        latest_val=18,
        classification="Extreme Fear",
        history_7d=[25, 22, 20, 19, 17, 16, 18],
        cls_data={"status": "LIVE", "avg_sentiment": -0.12, "latest_items": [{"title": "测试电报"}]},
    )
    assert "极度恐慌" in res["regime_tag"]
    assert "18" in res["summary"]
    assert len(res["drivers"]) >= 2


def test_recipient_validation_and_dual_channel_dry_run():
    # Unauthenticated read/write/control calls must be rejected (401)
    assert client.get("/api/v1/alerts/recipients").status_code == 401
    assert client.get("/api/v1/alerts/dispatches?limit=10").status_code == 401
    assert client.post("/api/v1/alerts/recipients", json={"name": "NoAuth", "email": "noauth@example.com"}).status_code == 401
    assert client.post("/api/v1/alerts/notify/test", json={"email": "noauth@example.com", "channel": "email"}).status_code == 401
    assert client.post("/api/v1/stream/start", json={"mode": "replay_2020", "interval_ms": 200}).status_code == 401
    assert client.post("/api/v1/stream/stop").status_code == 401

    hdrs = _admin_headers()

    # Reject invalid email
    r_bad = client.post("/api/v1/alerts/recipients", json={"name": "Bad", "email": "not-an-email"}, headers=hdrs)
    assert r_bad.status_code == 400

    # Reject invalid Feishu URL
    r_bad_wh = client.post(
        "/api/v1/alerts/recipients",
        json={"name": "BadWH", "email": "unit_test_notify@example.com", "feishu_webhook": "http://evil.example.com/hook"},
        headers=hdrs,
    )
    assert r_bad_wh.status_code == 400

    # Create valid recipient with valid Feishu hook format
    r_ok = client.post(
        "/api/v1/alerts/recipients",
        json={
            "name": "单测风控员",
            "email": "unit_test_notify@example.com",
            "feishu_webhook": "",
            "min_severity": "WARNING",
        },
        headers=hdrs,
    )
    assert r_ok.status_code == 200
    rec_id = r_ok.json()["id"]

    try:
        r_list = client.get("/api/v1/alerts/recipients", headers=hdrs)
        assert r_list.status_code == 200
        body = r_list.json()
        assert "smtp" in body and "feishu" in body
        assert any(it["email"] == "unit_test_notify@example.com" for it in body["items"])

        # Test email channel dispatch (DRY_RUN when SMTP unset)
        r_test = client.post(
            "/api/v1/alerts/notify/test",
            json={"email": "unit_test_notify@example.com", "channel": "email"},
            headers=hdrs,
        )
        assert r_test.status_code == 200
        assert r_test.json()["dispatched"] >= 1

        # Test feishu channel dispatch (DRY_RUN when webhook unset)
        r_fs = client.post(
            "/api/v1/alerts/notify/test",
            json={"email": "unit_test_notify@example.com", "channel": "feishu"},
            headers=hdrs,
        )
        assert r_fs.status_code == 200
        assert r_fs.json()["dispatched"] >= 1

        r_logs = client.get("/api/v1/alerts/dispatches?limit=10", headers=hdrs)
        assert r_logs.status_code == 200
        assert len(r_logs.json()) >= 2
    finally:
        r_del = client.delete(f"/api/v1/alerts/recipients/{rec_id}", headers=hdrs)
        assert r_del.status_code == 200
        assert notifier.smtp_status()["mode"] in ("SMTP_LIVE", "DRY_RUN")

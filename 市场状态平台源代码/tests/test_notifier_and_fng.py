"""Unit & API tests for Feishu Webhook alert notification and Fear & Greed AI attribution."""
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


def test_feishu_recipient_validation_and_dispatch_audit(monkeypatch):
    # Unauthenticated read/write/control calls must be rejected (401)
    assert client.get("/api/v1/alerts/recipients").status_code == 401
    assert client.get("/api/v1/alerts/dispatches?limit=10").status_code == 401
    assert (
        client.post(
            "/api/v1/alerts/recipients",
            json={"name": "NoAuth", "feishu_webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/test_token_123"},
        ).status_code
        == 401
    )
    assert client.post("/api/v1/alerts/notify/test", json={}).status_code == 401
    assert client.post("/api/v1/stream/start", json={"mode": "replay_2020", "interval_ms": 200}).status_code == 401
    assert client.post("/api/v1/stream/stop").status_code == 401

    hdrs = _admin_headers()

    # Reject empty or non-Feishu SSRF URL
    r_bad_wh = client.post(
        "/api/v1/alerts/recipients",
        json={"name": "BadWH", "feishu_webhook": "http://evil.example.com/hook"},
        headers=hdrs,
    )
    assert r_bad_wh.status_code == 400

    # Test DRY_RUN fallback when no target is configured
    r_dry = client.post("/api/v1/alerts/notify/test", json={}, headers=hdrs)
    assert r_dry.status_code == 200
    assert r_dry.json()["results"][0]["status"] == "DRY_RUN"

    # Mock outbound _send_feishu_card so unit tests stay deterministic & offline-safe
    sent_calls = []

    def _fake_send(webhook_url, alert_code, severity, title, detail, recipient_name, target_secret=""):
        sent_calls.append((webhook_url, alert_code, severity, recipient_name, target_secret))

    monkeypatch.setattr(notifier, "_send_feishu_card", _fake_send)

    # Create valid Feishu robot target (zero email required!)
    valid_hook = "https://open.feishu.cn/open-apis/bot/v2/hook/unit_test_feishu_hook_2026"
    r_ok = client.post(
        "/api/v1/alerts/recipients",
        json={
            "name": "单测飞书风控群",
            "feishu_webhook": valid_hook,
            "feishu_secret": "sec_123",
            "min_severity": "WARNING",
        },
        headers=hdrs,
    )
    assert r_ok.status_code == 200
    rec_id = r_ok.json()["id"]
    assert r_ok.json()["signed"] is True

    try:
        r_list = client.get("/api/v1/alerts/recipients", headers=hdrs)
        assert r_list.status_code == 200
        body = r_list.json()
        assert "feishu" in body and "smtp" not in body
        assert body["feishu"]["mode"] == "FEISHU_LIVE"
        assert any(it["name"] == "单测飞书风控群" for it in body["items"])

        # Dispatch test Feishu card
        r_fs = client.post("/api/v1/alerts/notify/test", json={"target_id": rec_id}, headers=hdrs)
        assert r_fs.status_code == 200
        assert r_fs.json()["dispatched"] == 1
        assert r_fs.json()["results"][0]["status"] == "SENT"
        assert len(sent_calls) == 1 and sent_calls[0][4] == "sec_123"

        r_logs = client.get("/api/v1/alerts/dispatches?limit=10", headers=hdrs)
        assert r_logs.status_code == 200
        assert any(lg["status"] == "SENT" and lg["recipient_name"] == "单测飞书风控群" for lg in r_logs.json())

        # Verify Feishu API error code (e.g. code=19001 invalid token) is accurately recorded as FAILED, never false SENT
        class _FakeResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"code": 19001, "msg": "incoming webhook access token invalid"}

        monkeypatch.undo()
        monkeypatch.setattr(notifier.httpx, "post", lambda *a, **kw: _FakeResp())
        r_fail = client.post("/api/v1/alerts/notify/test", json={"target_id": rec_id}, headers=hdrs)
        assert r_fail.status_code == 200
        assert r_fail.json()["results"][0]["status"] == "FAILED"
        assert "19001" in r_fail.json()["results"][0]["detail"]
    finally:
        r_del = client.delete(f"/api/v1/alerts/recipients/{rec_id}", headers=hdrs)
        assert r_del.status_code == 200
        assert notifier.feishu_status()["mode"] in ("FEISHU_LIVE", "DRY_RUN")

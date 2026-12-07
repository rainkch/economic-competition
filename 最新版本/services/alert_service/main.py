"""Alert & CEP Rule Engine Microservice (port 8003)."""
from __future__ import annotations

import json
from typing import Any, Dict, List

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from flink_jobs.realtime_feature_job import StreamingWindowFeatureEngine
from pipeline import quadrant_state as q
from pipeline.database import DB_PATH, db_cursor, get_connection
from pipeline.feature_regime import evaluate_alert_rules
from services.common import notifier

app = FastAPI(title="Market Regime Alert & CEP Service", version="1.0.0")
_stream_engine = StreamingWindowFeatureEngine()


class RuleCreateRequest(BaseModel):
    rule_code: str
    rule_name: str
    severity: str = "WARNING"
    condition_json: Dict[str, Any]
    enabled: bool = True


class RecipientCreateRequest(BaseModel):
    name: str
    email: str
    feishu_webhook: str = ""
    min_severity: str = "WARNING"
    enabled: bool = True


class TestEmailRequest(BaseModel):
    email: str | None = None
    channel: str = "all"  # all | email | feishu
    severity: str = "WARNING"
    title: str = "测试预警：市场波动率突破阈值"


class StreamTickRequest(BaseModel):
    asset_code: str
    trade_date: str
    value: float
    bar_freq: str = "1d"  # "1d" (daily bar) | "tick" (intraday tick)


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "service": "alert-service"}


@app.get("/rules")
def list_rules(model: q.Mode=q.DEFAULT) -> List[Dict[str, Any]]:
    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute("SELECT * FROM alert_rule WHERE is_deleted = 0 AND rule_code != ? ORDER BY id",
            ("R_REGIME_RISK_OFF" if model=="2x2" else "R_QUADRANT_STAGFLATION",)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["condition_json"] = json.loads(d["condition_json"] or "{}")
            out.append(d)
        return out
    finally:
        conn.close()


@app.post("/rules")
def create_rule(req: RuleCreateRequest) -> Dict[str, Any]:
    if req.severity not in ("INFO", "WARNING", "CRITICAL"):
        raise HTTPException(status_code=400, detail="severity 必须为 INFO / WARNING / CRITICAL")
    with db_cursor(DB_PATH) as cur:
        cur.execute(
            """
            INSERT OR REPLACE INTO alert_rule
            (rule_code, rule_name, severity, condition_json, enabled, is_deleted, updated_at)
            VALUES (?, ?, ?, ?, ?, 0, datetime('now'))
            """,
            (req.rule_code.strip(), req.rule_name.strip(), req.severity, json.dumps(req.condition_json, ensure_ascii=False), 1 if req.enabled else 0),
        )
    return {"status": "saved", "rule_code": req.rule_code}


@app.delete("/rules/{rule_code}")
def soft_delete_rule(rule_code: str) -> Dict[str, Any]:
    with db_cursor(DB_PATH) as cur:
        res = cur.execute(
            "UPDATE alert_rule SET is_deleted = 1, updated_at = datetime('now') WHERE rule_code = ? AND is_deleted = 0",
            (rule_code,),
        )
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="规则不存在")
    return {"status": "deleted", "rule_code": rule_code}


@app.get("/events")
def list_events(limit: int = 50, model: q.Mode=q.DEFAULT) -> List[Dict[str, Any]]:
    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT * FROM alert_event WHERE is_deleted = 0 AND rule_code != ? ORDER BY trade_date DESC, id DESC LIMIT ?",
            ("R_REGIME_RISK_OFF" if model=="2x2" else "R_QUADRANT_STAGFLATION",limit),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d.pop("detail_json") or "{}")
            out.append(d)
        return out
    finally:
        conn.close()


@app.post("/events/{event_id}/ack")
def ack_event(event_id: int) -> Dict[str, Any]:
    with db_cursor(DB_PATH) as cur:
        res = cur.execute("UPDATE alert_event SET acknowledged = 1 WHERE id = ? AND is_deleted = 0", (event_id,))
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="预警记录不存在")
    return {"status": "acknowledged", "id": event_id}


@app.post("/evaluate")
def trigger_evaluation() -> Dict[str, Any]:
    return evaluate_alert_rules(DB_PATH)


@app.post("/stream/simulate")
def simulate_stream_tick(req: StreamTickRequest) -> Dict[str, Any]:
    """Simulate real-time Flink CEP feature & anomaly evaluation on an incoming market tick."""
    return _stream_engine.process_event(req.model_dump())


@app.get("/recipients")
def list_recipients() -> Dict[str, Any]:
    return notifier.list_recipients(DB_PATH)


@app.post("/recipients")
def create_recipient(req: RecipientCreateRequest) -> Dict[str, Any]:
    try:
        return notifier.upsert_recipient(req.name, req.email, req.min_severity, req.enabled, req.feishu_webhook, DB_PATH)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/recipients/{recipient_id}")
def delete_recipient(recipient_id: int) -> Dict[str, Any]:
    try:
        return notifier.soft_delete_recipient(recipient_id, DB_PATH)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/dispatches")
def list_dispatches(limit: int = 30) -> List[Dict[str, Any]]:
    return notifier.list_dispatch_logs(limit=limit, db_path=DB_PATH)


@app.post("/notify/test")
def send_test_email(req: TestEmailRequest) -> Dict[str, Any]:
    results = notifier.dispatch_alert_sync(
        alert_code="TEST_NOTIFY_ALERT",
        severity=req.severity,
        title=req.title,
        detail={"触发方式": "人工一键测试", "渠道": req.channel, "来源": "Market Regime Platform"},
        bypass_cooldown=True,
        target_email=req.email,
        channel=req.channel,
        db_path=DB_PATH,
    )
    return {"smtp": notifier.smtp_status(), "feishu": notifier.feishu_status(), "dispatched": len(results), "results": results}

"""Alert & CEP Rule Engine Microservice (port 8003): Dual-Mode MySQL 8.0 + Local Operational Store."""
from __future__ import annotations

import json
from typing import Any, Dict, List

from fastapi import Depends, FastAPI, HTTPException
from services.common.security import require_admin, require_auth
from datetime import date
from typing import Literal
from pydantic import field_validator
from pydantic import BaseModel, Field

from flink_jobs.realtime_feature_job import StreamingWindowFeatureEngine
from pipeline import quadrant_state as q
from pipeline.database import DB_PATH, db_cursor, get_connection
from pipeline.feature_regime import evaluate_alert_rules
from services.common import notifier
from services.common.storage_adapters import is_docker_mode, mysql_execute, mysql_query_all

app = FastAPI(title="Market Regime Alert & CEP Service", version="1.2.0")
_stream_engine = StreamingWindowFeatureEngine()


class RuleCreateRequest(BaseModel):
    rule_code: str
    rule_name: str
    severity: str = "WARNING"
    condition_json: Dict[str, Any]
    enabled: bool = True


class RecipientCreateRequest(BaseModel):
    name: str
    feishu_webhook: str
    feishu_secret: str = ""
    min_severity: str = "WARNING"
    enabled: bool = True


class TestNotifyRequest(BaseModel):
    target_id: int | None = None
    severity: str = "WARNING"
    title: str = "测试预警：市场波动率突破阈值"


class StreamTickRequest(BaseModel):
    asset_code: str = Field(pattern=r"^[A-Za-z0-9_./^=-]{1,64}$")
    trade_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    value: float = Field(allow_inf_nan=False)
    bar_freq: Literal["1d", "tick"] = "1d"

    @field_validator("trade_date")
    @classmethod
    def valid_day(cls, value: str) -> str:
        return date.fromisoformat(value).isoformat()


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "service": "alert-service", "docker_distributed": is_docker_mode()}


@app.get("/rules")
def list_rules(model: q.Mode = q.DEFAULT) -> List[Dict[str, Any]]:
    excluded = "R_REGIME_RISK_OFF" if model == "2x2" else "R_QUADRANT_STAGFLATION"
    if is_docker_mode():
        mrows = mysql_query_all(
            "SELECT * FROM alert_rule WHERE is_deleted = 0 AND rule_code != %s ORDER BY id",
            (excluded,),
        )
        if mrows is not None:
            out = []
            for d in mrows:
                raw_c = d.get("condition_json")
                d["condition_json"] = json.loads(raw_c or "{}") if isinstance(raw_c, str) else (raw_c or {})
                out.append(d)
            return out

    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT * FROM alert_rule WHERE is_deleted = 0 AND rule_code != ? ORDER BY id",
            (excluded,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["condition_json"] = json.loads(d["condition_json"] or "{}")
            out.append(d)
        return out
    finally:
        conn.close()


@app.post("/rules", dependencies=[Depends(require_admin)])
def create_rule(req: RuleCreateRequest) -> Dict[str, Any]:
    if req.severity not in ("INFO", "WARNING", "CRITICAL"):
        raise HTTPException(status_code=400, detail="severity 必须为 INFO / WARNING / CRITICAL")
    code = req.rule_code.strip()
    name = req.rule_name.strip()
    cond_str = json.dumps(req.condition_json, ensure_ascii=False)
    en_int = 1 if req.enabled else 0
    with db_cursor(DB_PATH) as cur:
        cur.execute(
            """
            INSERT OR REPLACE INTO alert_rule
            (rule_code, rule_name, severity, condition_json, enabled, is_deleted, updated_at)
            VALUES (?, ?, ?, ?, ?, 0, datetime('now'))
            """,
            (code, name, req.severity, cond_str, en_int),
        )
    if is_docker_mode():
        mysql_execute(
            """
            INSERT INTO alert_rule (rule_code, rule_name, severity, condition_json, enabled, is_deleted)
            VALUES (%s, %s, %s, %s, %s, 0)
            ON DUPLICATE KEY UPDATE
                rule_name = VALUES(rule_name),
                severity = VALUES(severity),
                condition_json = VALUES(condition_json),
                enabled = VALUES(enabled),
                is_deleted = 0
            """,
            (code, name, req.severity, cond_str, en_int),
        )
    return {"status": "saved", "rule_code": code}


@app.delete("/rules/{rule_code}", dependencies=[Depends(require_admin)])
def soft_delete_rule(rule_code: str) -> Dict[str, Any]:
    deleted = 0
    if is_docker_mode():
        m_res = mysql_execute(
            "UPDATE alert_rule SET is_deleted = 1 WHERE rule_code = %s AND is_deleted = 0",
            (rule_code,),
        )
        if m_res:
            deleted = m_res
    with db_cursor(DB_PATH) as cur:
        res = cur.execute(
            "UPDATE alert_rule SET is_deleted = 1, updated_at = datetime('now') WHERE rule_code = ? AND is_deleted = 0",
            (rule_code,),
        )
        deleted = max(deleted, res.rowcount)
    if deleted == 0:
        raise HTTPException(status_code=404, detail="规则不存在")
    return {"status": "deleted", "rule_code": rule_code}


@app.get("/events")
def list_events(limit: int = 50, model: q.Mode = q.DEFAULT) -> List[Dict[str, Any]]:
    excluded = "R_REGIME_RISK_OFF" if model == "2x2" else "R_QUADRANT_STAGFLATION"
    if is_docker_mode():
        mrows = mysql_query_all(
            "SELECT * FROM alert_event WHERE is_deleted = 0 AND rule_code != %s ORDER BY trade_date DESC, id DESC LIMIT %s",
            (excluded, int(limit)),
        )
        if mrows is not None:
            out = []
            for d in mrows:
                raw_det = d.pop("detail_json", "{}")
                d["detail"] = json.loads(raw_det or "{}") if isinstance(raw_det, str) else (raw_det or {})
                out.append(d)
            return out

    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT * FROM alert_event WHERE is_deleted = 0 AND rule_code != ? ORDER BY trade_date DESC, id DESC LIMIT ?",
            (excluded, limit),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d.pop("detail_json") or "{}")
            out.append(d)
        return out
    finally:
        conn.close()


class EventAckRequest(BaseModel):
    ids: List[int] = Field(min_length=1, max_length=1000)


@app.post("/events/ack", dependencies=[Depends(require_auth)])
def ack_events(req: EventAckRequest) -> Dict[str, Any]:
    """Acknowledge every event of a merged run in one call."""
    ids = sorted(set(req.ids))
    acked = 0
    if is_docker_mode():
        marks = ",".join(["%s"] * len(ids))
        acked = mysql_execute(f"UPDATE alert_event SET acknowledged = 1 WHERE is_deleted = 0 AND id IN ({marks})", ids) or 0
    with db_cursor(DB_PATH) as cur:
        marks = ",".join("?" * len(ids))
        res = cur.execute(f"UPDATE alert_event SET acknowledged = 1 WHERE is_deleted = 0 AND id IN ({marks})", ids)
        acked = max(acked, res.rowcount)
    if acked == 0:
        raise HTTPException(status_code=404, detail="预警记录不存在")
    return {"status": "acknowledged", "count": acked}


@app.post("/events/{event_id}/ack", dependencies=[Depends(require_auth)])
def ack_event(event_id: int) -> Dict[str, Any]:
    acked = 0
    if is_docker_mode():
        m_res = mysql_execute("UPDATE alert_event SET acknowledged = 1 WHERE id = %s AND is_deleted = 0", (event_id,))
        if m_res:
            acked = m_res
    with db_cursor(DB_PATH) as cur:
        res = cur.execute("UPDATE alert_event SET acknowledged = 1 WHERE id = ? AND is_deleted = 0", (event_id,))
        acked = max(acked, res.rowcount)
    if acked == 0:
        raise HTTPException(status_code=404, detail="预警记录不存在")
    return {"status": "acknowledged", "id": event_id}


@app.post("/evaluate", dependencies=[Depends(require_admin)])
def trigger_evaluation() -> Dict[str, Any]:
    res = evaluate_alert_rules(DB_PATH)
    if is_docker_mode():
        from services.common.storage_adapters import sync_metadata_to_mysql

        with db_cursor(DB_PATH) as cur:
            dim_rows = [
                tuple(r)
                for r in cur.execute(
                    "SELECT asset_code, asset_name, asset_class, field_type, trading_calendar, start_date, end_date, record_count, remark FROM dim_asset"
                ).fetchall()
            ]
        sync_metadata_to_mysql(dim_rows, db_path=DB_PATH)
    latest_ev = res.get("latest_event")
    if res.get("generated", 0) > 0 and isinstance(latest_ev, dict):
        notifier.dispatch_alert_async(
            alert_code=latest_ev["rule_code"],
            severity=latest_ev["severity"],
            title=latest_ev["title"],
            detail={
                "触发方式": "JSON 规则引擎批量评估",
                "本次新增命中数": f"{res['generated']} 条",
                "交易日期": latest_ev.get("trade_date", "--"),
                "触发详情": latest_ev.get("summary", ""),
            },
            db_path=DB_PATH,
        )
    return res


@app.post("/stream/simulate", dependencies=[Depends(require_admin)])
def simulate_stream_tick(req: StreamTickRequest) -> Dict[str, Any]:
    """Simulate real-time Flink CEP feature & anomaly evaluation on an incoming market tick."""
    return _stream_engine.process_event(req.model_dump())


@app.get("/recipients", dependencies=[Depends(require_admin)])
def list_recipients() -> Dict[str, Any]:
    return notifier.list_recipients(DB_PATH)


@app.post("/recipients", dependencies=[Depends(require_admin)])
def create_recipient(req: RecipientCreateRequest) -> Dict[str, Any]:
    try:
        return notifier.upsert_recipient(
            req.name,
            req.feishu_webhook,
            req.min_severity,
            req.enabled,
            req.feishu_secret,
            DB_PATH,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/recipients/{recipient_id}", dependencies=[Depends(require_admin)])
def delete_recipient(recipient_id: int) -> Dict[str, Any]:
    try:
        return notifier.soft_delete_recipient(recipient_id, DB_PATH)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/dispatches", dependencies=[Depends(require_admin)])
def list_dispatches(limit: int = 30) -> List[Dict[str, Any]]:
    return notifier.list_dispatch_logs(limit=limit, db_path=DB_PATH)


@app.post("/notify/test", dependencies=[Depends(require_admin)])
def send_test_notify(req: TestNotifyRequest) -> Dict[str, Any]:
    results = notifier.dispatch_alert_sync(
        alert_code="TEST_FEISHU_ALERT",
        severity=req.severity,
        title=req.title,
        detail={"触发方式": "人工一键测发飞书", "渠道": "飞书群自定义机器人 Webhook", "来源": "Market Regime Platform"},
        bypass_cooldown=True,
        target_id=req.target_id,
        db_path=DB_PATH,
    )
    return {"feishu": notifier.feishu_status(DB_PATH), "dispatched": len(results), "results": results}

"""Feature & Market Regime Microservice (port 8002)."""
from __future__ import annotations

import json
import sqlite3
from pipeline import quadrant_state as q
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from pipeline.database import DB_PATH, get_connection
from pipeline.feature_regime import CORE_COLS, REGIME_META, simulate_what_if_regime

app = FastAPI(title="Market Regime Feature & Model Service", version="1.1.0")


class WhatIfRequest(BaseModel):
    overrides: Dict[str, float]
    model: Optional[q.Mode] = None


@app.post("/regimes/simulate")
def simulate_regime(req: WhatIfRequest) -> Dict[str, Any]:
    try:
        mode = req.model or ("gmm" if req.overrides and set(req.overrides).issubset(CORE_COLS) else q.DEFAULT)
        if mode == "2x2":
            return q.simulate(req.overrides, get_current_regime("2x2"))
        if set(req.overrides) & {"inflation","growth"}:
            raise ValueError("GMM 模拟器使用跨资产特征；增长/通胀轴需选择 2x2")
        return dict(simulate_what_if_regime(req.overrides, db_path=DB_PATH),model="gmm")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "service": "feature-service"}


@app.get("/features/registry")
def list_features() -> List[Dict[str, Any]]:
    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT * FROM meta_feature WHERE is_deleted = 0 ORDER BY importance_score DESC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.get("/features/series")
def get_feature_series(
    feature_code: str,
    limit: int = Query(default=500, ge=10, le=2000),
) -> List[Dict[str, Any]]:
    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT trade_date, feature_value, zscore_value FROM dws_daily_features "
            "WHERE feature_code = ? ORDER BY trade_date DESC LIMIT ?",
            (feature_code, limit),
        ).fetchall()
        return list(reversed([dict(r) for r in rows]))
    finally:
        conn.close()


@app.get("/features/diagnostics")
def get_diagnostics() -> Dict[str, Any]:
    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute("SELECT diag_key, payload_json FROM ads_model_diagnostics").fetchall()
        data = {r["diag_key"]: json.loads(r["payload_json"]) for r in rows}
        if "backtest" in data:
            data["backtest"]["ratio_method"] = "历史兼容字段 sharpe 为几何年化收益/年化波动；扣息超额夏普见 /api/v1/regimes/macro 的 execution"
        for row in data.get("model_comparison", []):
            if row["model"].startswith("GMM"):
                row["note"] = "跨资产画像；先验配置"
            elif row["model"].startswith("规则"):
                row["note"] = "规则执行对照"
        quad=data.get("quadrant",{})
        checks=dict(quad.get("shared_alerts",{}))
        checks["R_REGIME_RISK_OFF"]=quad.get("alert_validation",{}).get("GMM避险")
        for alert in data.get("alert_backtest",[]):
            stats=checks.get(alert["rule_code"])
            if stats: alert.update({k:stats[k] for k in ("base_rate","precision","lift","early_warnings","episodes","median_lead")})
        return data
    finally:
        conn.close()


@app.get("/regimes/current")
def get_current_regime(model: q.Mode = q.DEFAULT) -> Dict[str, Any]:
    conn = get_connection(DB_PATH)
    try:
        table = q.TABLE if model == "2x2" else "ads_market_regime"
        row = conn.execute(
            f"SELECT * FROM {table} ORDER BY trade_date DESC LIMIT 1"
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="尚未生成市场状态预测数据")
        d = dict(row)
        k=int(d["regime_id"])
        d["model"]=model
        d["meta"] = {"label":q.LABELS[k],"color":q.COLORS[k]} if model=="2x2" else REGIME_META[k]
        return d
    except sqlite3.OperationalError as exc:
        if model=="2x2" and "no such table" in str(exc):
            raise HTTPException(503,"请运行 python -m pipeline.quadrant_state") from exc
        raise
    finally:
        conn.close()


@app.get("/regimes/history")
def get_regime_history(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = Query(default=1500, ge=1, le=15000),
    model: q.Mode = q.DEFAULT,
) -> List[Dict[str, Any]]:
    conn = get_connection(DB_PATH)
    try:
        table = q.TABLE if model == "2x2" else "ads_market_regime"
        clauses = ["1=1"]
        params: List[Any] = []
        if start_date:
            clauses.append("trade_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("trade_date <= ?")
            params.append(end_date)
        rows = conn.execute(
            f"SELECT trade_date, regime_id, regime_label, prob_r0, prob_r1, prob_r2, prob_r3, confidence, dataset_split "
            f"FROM {table} WHERE {' AND '.join(clauses)} ORDER BY trade_date DESC LIMIT ?",
            params + [limit],
        ).fetchall()
        return list(reversed([dict(r,model=model) for r in rows]))
    except sqlite3.OperationalError as exc:
        if model=="2x2" and "no such table" in str(exc):
            raise HTTPException(503,"请运行 python -m pipeline.quadrant_state") from exc
        raise
    finally:
        conn.close()

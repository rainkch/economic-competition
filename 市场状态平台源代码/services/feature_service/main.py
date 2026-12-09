"""Feature & Market Regime Microservice (port 8002): MySQL Feature Metadata & Versioning + ClickHouse Feature/Regime Time-Series."""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from pipeline import quadrant_state as q
from pipeline.database import DB_PATH, get_connection
from pipeline.feature_regime import CORE_COLS, REGIME_META, simulate_what_if_regime
from services.common.storage_adapters import clickhouse_query_all, is_docker_mode, mysql_query_all

app = FastAPI(title="Market Regime Feature & Model Service", version="1.2.0")


class WhatIfRequest(BaseModel):
    overrides: Dict[str, float]
    model: Optional[q.Mode] = None


@app.post("/regimes/simulate")
def simulate_regime(req: WhatIfRequest) -> Dict[str, Any]:
    try:
        mode = req.model or ("gmm" if req.overrides and set(req.overrides).issubset(CORE_COLS) else q.DEFAULT)
        if mode == "2x2":
            return q.simulate(req.overrides, get_current_regime("2x2"))
        if set(req.overrides) & {"inflation", "growth"}:
            raise ValueError("GMM 模拟器使用跨资产特征；增长/通胀轴需选择 2x2")
        return dict(simulate_what_if_regime(req.overrides, db_path=DB_PATH), model="gmm")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "service": "feature-service", "docker_distributed": is_docker_mode()}


@app.get("/features/registry")
def list_features() -> List[Dict[str, Any]]:
    if is_docker_mode():
        rows = mysql_query_all("SELECT * FROM meta_feature WHERE is_deleted = 0 ORDER BY importance_score DESC")
        if rows is not None:
            for r in rows:
                r["importance_score"] = float(r.get("importance_score") or 0.0)
            return rows

    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT * FROM meta_feature WHERE is_deleted = 0 ORDER BY importance_score DESC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.get("/features/versions")
def list_feature_versions() -> Dict[str, Any]:
    """Feature Version Management Registry backed by MySQL `meta_feature` + causal release lineage."""
    feats = list_features()
    by_group: Dict[str, int] = {}
    for f in feats:
        g = str(f.get("feature_group", "other"))
        by_group[g] = by_group.get(g, 0) + 1
    return {
        "active_version": "v1.2",
        "storage_backend": "MySQL 8.0 (meta_feature) + Redis L2 Hot Cache" if is_docker_mode() else "SQLite + L1 TTL Hot Cache",
        "registered_features_count": len(feats),
        "feature_groups": by_group,
        "versions": [
            {
                "version": "v1.0",
                "released_at": "2026-10-25",
                "feature_count": 20,
                "status": "ARCHIVED",
                "changelog": "初始 20 维跨资产动量、波动率、期限利差、宏观预期差与多源舆情特征体系。",
            },
            {
                "version": "v1.1",
                "released_at": "2026-11-18",
                "feature_count": 22,
                "status": "COMPATIBLE",
                "changelog": "新增脱敏指标集 (X01–X31) 训练集严格因果拟合主成分 PC1 / PC2，服务跨资产 GMM 画像。",
            },
            {
                "version": "v1.2",
                "released_at": "2026-12-05",
                "feature_count": 22,
                "status": "ACTIVE",
                "changelog": "升级发布日对齐（Point-in-Time）中美增长 × 通胀 14 项合成原语及 VIX/QVIX 期权隐含风险层。",
            },
        ],
    }


@app.get("/features/series")
def get_feature_series(
    feature_code: str,
    limit: int = Query(default=500, ge=10, le=2000),
) -> List[Dict[str, Any]]:
    if is_docker_mode():
        ch_rows = clickhouse_query_all(
            "SELECT toString(trade_date) AS trade_date, feature_value, zscore_value "
            "FROM dws_daily_features FINAL WHERE feature_code = {fc:String} "
            "ORDER BY trade_date DESC LIMIT {lim:UInt32}",
            {"fc": feature_code, "lim": int(limit)},
        )
        if ch_rows is not None:
            return list(reversed(ch_rows))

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
        quad = data.get("quadrant", {})
        checks = dict(quad.get("shared_alerts", {}))
        checks["R_REGIME_RISK_OFF"] = quad.get("alert_validation", {}).get("GMM避险")
        for alert in data.get("alert_backtest", []):
            stats = checks.get(alert["rule_code"])
            if stats:
                alert.update({k: stats[k] for k in ("base_rate", "precision", "lift", "early_warnings", "episodes", "median_lead")})
        return data
    finally:
        conn.close()


@app.get("/regimes/current")
def get_current_regime(model: q.Mode = q.DEFAULT) -> Dict[str, Any]:
    table = q.TABLE if model == "2x2" else "ads_market_regime"
    if is_docker_mode():
        ch_sql = (
            f"SELECT toString(trade_date) AS trade_date, regime_id, regime_label, prob_r0, prob_r1, prob_r2, prob_r3, "
            f"confidence, growth, inflation, growth_sign, inflation_sign, growth_inputs, inflation_inputs, dataset_split, model "
            f"FROM {table} FINAL ORDER BY trade_date DESC LIMIT 1"
            if model == "2x2"
            else f"SELECT toString(trade_date) AS trade_date, regime_id, regime_label, prob_r0, prob_r1, prob_r2, prob_r3, "
                 f"confidence, dataset_split, model_version FROM {table} FINAL ORDER BY trade_date DESC LIMIT 1"
        )
        ch_rows = clickhouse_query_all(ch_sql)
        if ch_rows:
            d = dict(ch_rows[0])
            k = int(d["regime_id"])
            d["model"] = model
            d["meta"] = {"label": q.LABELS[k], "color": q.COLORS[k]} if model == "2x2" else REGIME_META[k]
            return d

    conn = get_connection(DB_PATH)
    try:
        row = conn.execute(f"SELECT * FROM {table} ORDER BY trade_date DESC LIMIT 1").fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="尚未生成市场状态预测数据")
        d = dict(row)
        k = int(d["regime_id"])
        d["model"] = model
        d["meta"] = {"label": q.LABELS[k], "color": q.COLORS[k]} if model == "2x2" else REGIME_META[k]
        return d
    except sqlite3.OperationalError as exc:
        if model == "2x2" and "no such table" in str(exc):
            raise HTTPException(503, "请运行 python -m pipeline.quadrant_state") from exc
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
    table = q.TABLE if model == "2x2" else "ads_market_regime"
    if is_docker_mode():
        conds = ["1=1"]
        params: Dict[str, Any] = {"lim": int(limit)}
        if start_date:
            conds.append("trade_date >= toDate({sd:String})")
            params["sd"] = start_date[:10]
        if end_date:
            conds.append("trade_date <= toDate({ed:String})")
            params["ed"] = end_date[:10]
        ch_rows = clickhouse_query_all(
            f"SELECT toString(trade_date) AS trade_date, regime_id, regime_label, prob_r0, prob_r1, prob_r2, prob_r3, "
            f"confidence, dataset_split FROM {table} FINAL WHERE {' AND '.join(conds)} "
            f"ORDER BY trade_date DESC LIMIT {{lim:UInt32}}",
            params,
        )
        if ch_rows is not None:
            return list(reversed([dict(r, model=model) for r in ch_rows]))

    conn = get_connection(DB_PATH)
    try:
        clauses = ["1=1"]
        s_params: List[Any] = []
        if start_date:
            clauses.append("trade_date >= ?")
            s_params.append(start_date)
        if end_date:
            clauses.append("trade_date <= ?")
            s_params.append(end_date)
        rows = conn.execute(
            f"SELECT trade_date, regime_id, regime_label, prob_r0, prob_r1, prob_r2, prob_r3, confidence, dataset_split "
            f"FROM {table} WHERE {' AND '.join(clauses)} ORDER BY trade_date DESC LIMIT ?",
            s_params + [limit],
        ).fetchall()
        return list(reversed([dict(r, model=model) for r in rows]))
    except sqlite3.OperationalError as exc:
        if model == "2x2" and "no such table" in str(exc):
            raise HTTPException(503, "请运行 python -m pipeline.quadrant_state") from exc
        raise
    finally:
        conn.close()

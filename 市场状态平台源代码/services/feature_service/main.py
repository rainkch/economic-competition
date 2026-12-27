"""Feature & Market Regime Microservice (port 8002): MySQL Feature Metadata & Versioning + ClickHouse Feature/Regime Time-Series."""
from __future__ import annotations

from datetime import datetime, timedelta
from contextlib import asynccontextmanager
import threading
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Literal

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from pipeline import quadrant_state as q
from pipeline import portfolio as pf
from pipeline.database import DB_PATH, get_connection
from pipeline.feature_regime import ALLOC_WEIGHTS, CORE_COLS, REGIME_META, _load_price_panel, simulate_what_if_regime
from services.common.storage_adapters import clickhouse_query_all, is_docker_mode, mysql_query_all

@asynccontextmanager
async def _lifespan(app):
    warm_backtest_panel()
    yield


app = FastAPI(title="Market Regime Feature & Model Service", version="1.2.0", lifespan=_lifespan)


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
                "feature_count": len(feats),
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
        data["calendar_note"] = pf.CALENDAR_NOTE
        for record in data.get("model_comparison", []):
            record["model"] = record["model"].replace(" (本平台主模型)", "（跨资产风险画像）")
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
        recent = dict(quad.get("shared_alerts_oos", {}))
        recent["R_REGIME_RISK_OFF"] = quad.get("alert_validation_oos", {}).get("GMM避险")
        for alert in data.get("alert_backtest", []):
            alert["oos"] = recent.get(alert["rule_code"])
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


# ==================== Time-Machine Cross-5-Dataset Snapshot ====================
_SNAPSHOT_ASSETS = (
    "沪深300",
    "标普500",
    "纳斯达克100",
    "恒生指数",
    "COMEX黄金期货",
    "WTI原油",
    "美元指数DXY",
    "中国10年国债收益率",
    "美国10年期国债收益率",
)


def _compute_historical_features_at(conn: sqlite3.Connection, as_of: str, feat_meta: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Windowed fallback for pre-2022 dates not stored in the 1,500-day dws_daily_features rolling table."""
    dt = datetime.strptime(as_of, "%Y-%m-%d")
    start_w = (dt - timedelta(days=220)).strftime("%Y-%m-%d")
    df = pd.read_sql_query(
        "SELECT trade_date, asset_name, value FROM dwd_asset_price WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date",
        conn,
        params=(start_w, as_of),
    )
    if df.empty:
        return []
    panel = df.pivot_table(index="trade_date", columns="asset_name", values="value", aggfunc="last")
    panel.index = pd.to_datetime(panel.index)
    panel = panel.sort_index().ffill(limit=5)

    def col_like(kw: str) -> pd.Series:
        for c in panel.columns:
            if kw in c:
                return panel[c]
        return pd.Series(np.nan, index=panel.index)

    hs300, spx, ndx, hsi = col_like("沪深300"), col_like("标普500"), col_like("纳斯达克100"), col_like("恒生指数")
    gold, oil, copper, dxy = col_like("COMEX黄金"), col_like("WTI原油"), col_like("COMEX铜"), col_like("美元指数")
    us10y, cn10y, cn1y = col_like("美国10年期国债"), col_like("中国10年国债"), col_like("中国1年国债")
    hs_r, spx_r = hs300.ffill().pct_change(fill_method=None), spx.ffill().pct_change(fill_method=None)
    eq_blend = (hs300 / max(float(hs300.bfill().iloc[0]), 1e-6) + spx / max(float(spx.bfill().iloc[0]), 1e-6)) / 2.0

    f_df = pd.DataFrame(index=panel.index)
    f_df["hs300_ret20"] = hs300.pct_change(20, fill_method=None)
    f_df["spx_ret20"] = spx.pct_change(20, fill_method=None)
    f_df["ndx_ret20"] = ndx.pct_change(20, fill_method=None)
    f_df["hsi_ret20"] = hsi.pct_change(20, fill_method=None)
    f_df["hs300_vol20"] = pf.realized_vol(hs_r)
    f_df["spx_vol20"] = pf.realized_vol(spx_r)
    f_df["global_eq_dd60"] = eq_blend / eq_blend.rolling(60, min_periods=20).max() - 1.0
    f_df["gold_mom20"] = gold.pct_change(20, fill_method=None)
    f_df["oil_mom20"] = oil.pct_change(20, fill_method=None)
    f_df["copper_gold_mom20"] = (copper / gold.replace(0, np.nan)).pct_change(20, fill_method=None)
    f_df["dxy_mom20"] = dxy.pct_change(20, fill_method=None)
    f_df["us10y_chg20"] = us10y.diff(20)
    f_df["cn10y_chg20"] = cn10y.diff(20)
    f_df["cn_us_10y_spread"] = cn10y - us10y
    f_df["cn_term_spread"] = cn10y - cn1y
    f_df["eq_bond_corr60"] = spx_r.rolling(60, min_periods=20).corr(us10y.diff())
    disp_cols = [c for c in ("沪深300", "标普500", "恒生指数", "COMEX黄金期货", "WTI原油", "美元指数DXY") if c in panel.columns]
    if disp_cols:
        f_df["cross_asset_disp20"] = panel[disp_cols].pct_change(20, fill_method=None).std(axis=1)
    f_df = f_df.replace([np.inf, -np.inf], np.nan).ffill().fillna(0.0)
    if f_df.empty:
        return []

    om_row = conn.execute("SELECT payload_json FROM ads_model_diagnostics WHERE diag_key='online_model'").fetchone()
    scaler_map: Dict[str, tuple[float, float]] = {}
    if om_row:
        om = json.loads(om_row[0])
        for c, mu, sc in zip(om.get("core_cols", []), om.get("scaler_mean", []), om.get("scaler_scale", [])):
            scaler_map[c] = (float(mu), max(float(sc), 1e-6))

    last_s = f_df.iloc[-1]
    out: List[Dict[str, Any]] = []
    for fc, val in last_s.items():
        v_f = float(val)
        if fc in scaler_map:
            mu, sc = scaler_map[fc]
            zv = float(np.clip((v_f - mu) / sc, -4.0, 4.0))
        else:
            col_s = f_df[fc]
            sd = float(col_s.std())
            zv = float(np.clip((v_f - float(col_s.mean())) / (sd if sd > 1e-6 else 1.0), -4.0, 4.0))
        m = feat_meta.get(fc, {})
        out.append(
            {
                "feature_code": fc,
                "feature_name": m.get("feature_name", fc),
                "feature_group": m.get("feature_group", "other"),
                "formula_desc": m.get("formula_desc", ""),
                "feature_value": round(v_f, 4),
                "zscore_value": round(zv, 3),
            }
        )
    return out


@app.get("/regimes/snapshot")
def get_regime_snapshot(trade_date: Optional[str] = None) -> Dict[str, Any]:
    """Date-close information only. Ex-post outcomes have a separate, opt-in route."""
    req_date = (trade_date or "").strip() or None
    if req_date:
        try:
            if datetime.strptime(req_date, "%Y-%m-%d").date().isoformat() != req_date:
                raise ValueError
        except ValueError as exc:
            raise HTTPException(422, "请提供有效日期 YYYY-MM-DD") from exc
    conn = get_connection(DB_PATH)
    try:
        if req_date:
            q_row = conn.execute(
                "SELECT * FROM ads_quadrant_daily WHERE trade_date <= ? ORDER BY trade_date DESC LIMIT 1",
                (req_date,),
            ).fetchone()
            if not q_row:
                q_row = conn.execute("SELECT * FROM ads_quadrant_daily ORDER BY trade_date ASC LIMIT 1").fetchone()
        else:
            q_row = conn.execute("SELECT * FROM ads_quadrant_daily ORDER BY trade_date DESC LIMIT 1").fetchone()
        if not q_row:
            raise HTTPException(status_code=404, detail="尚未生成市场状态序列")

        as_of = str(q_row["trade_date"])[:10]
        bounds = conn.execute("SELECT MIN(trade_date), MAX(trade_date) FROM ads_quadrant_daily").fetchone()
        alignment = "exact"
        if req_date and req_date != as_of:
            alignment = "after_sample" if req_date > bounds[1] else "before_sample" if req_date < bounds[0] else "missing_project_date"
        g_row = conn.execute(
            "SELECT * FROM ads_market_regime WHERE trade_date <= ? ORDER BY trade_date DESC LIMIT 1",
            (as_of,),
        ).fetchone()

        q_dict = dict(q_row)
        qk = int(q_dict["regime_id"])
        q_dict["meta"] = {"label": q.LABELS[qk], "color": q.COLORS[qk]}

        g_dict = dict(g_row) if g_row else None
        if g_dict:
            gk = int(g_dict["regime_id"])
            g_dict["meta"] = REGIME_META.get(gk, {"label": g_dict.get("regime_label", ""), "color": "#38bdf8"})

        feat_meta = {
            r["feature_code"]: dict(r)
            for r in conn.execute("SELECT feature_code, feature_name, feature_group, formula_desc FROM meta_feature WHERE is_deleted = 0").fetchall()
        }
        feat_rows = conn.execute(
            "SELECT feature_code, feature_value, zscore_value FROM dws_daily_features WHERE trade_date = ?",
            (as_of,),
        ).fetchall()
        features_out = []
        for fr in feat_rows:
            fc = fr["feature_code"]
            m = feat_meta.get(fc, {})
            zv = float(fr["zscore_value"]) if fr["zscore_value"] is not None else 0.0
            features_out.append(
                {
                    "feature_code": fc,
                    "feature_name": m.get("feature_name", fc),
                    "feature_group": m.get("feature_group", "other"),
                    "formula_desc": m.get("formula_desc", ""),
                    "feature_value": round(float(fr["feature_value"]), 4) if fr["feature_value"] is not None else None,
                    "zscore_value": round(zv, 3),
                }
            )
        if not features_out:
            features_out = _compute_historical_features_at(conn, as_of, feat_meta)
        features_out.sort(key=lambda x: abs(x["zscore_value"]), reverse=True)

        placeholders = ",".join("?" for _ in _SNAPSHOT_ASSETS)
        asset_rows = conn.execute(
            f"""
            SELECT asset_code, asset_name, asset_class, field_type, trade_date, value, daily_return
            FROM dwd_asset_price
            WHERE asset_name IN ({placeholders}) AND trade_date <= ? AND trade_date >= date(?, '-10 days')
            ORDER BY trade_date DESC
            """,
            [*_SNAPSHOT_ASSETS, as_of, as_of],
        ).fetchall()
        seen_assets = set()
        assets_out = []
        for ar in asset_rows:
            aname = ar["asset_name"]
            if aname in seen_assets:
                continue
            seen_assets.add(aname)
            dr = float(ar["daily_return"]) * 100.0 if ar["daily_return"] is not None else None
            assets_out.append(
                {
                    "asset_code": ar["asset_code"],
                    "asset_name": aname,
                    "asset_class": ar["asset_class"],
                    "field_type": ar["field_type"],
                    "trade_date": ar["trade_date"],
                    "value": round(float(ar["value"]), 4),
                    "daily_return_pct": round(dr, 2) if dr is not None else None,
                }
            )

        dt = datetime.strptime(as_of, "%Y-%m-%d")
        d_m3 = (dt - timedelta(days=3)).strftime("%Y-%m-%d")
        d_m2 = (dt - timedelta(days=2)).strftime("%Y-%m-%d")
        d_m25 = (dt - timedelta(days=25)).strftime("%Y-%m-%d")

        cal_rows = conn.execute(
            """
            SELECT occur_date, occur_time, country_code, indicator_name, former_val, forecast_val, fact_val, surprise
            FROM dwd_macro_calendar
            WHERE occur_date BETWEEN ? AND ?
            ORDER BY ABS(COALESCE(surprise, 0)) DESC, occur_date DESC
            LIMIT 8
            """,
            (d_m3, as_of),
        ).fetchall()

        news_rows = conn.execute(
            """
            SELECT publish_date, title, source, sentiment_score
            FROM dwd_news_full
            WHERE publish_date BETWEEN ? AND ?
            ORDER BY ABS(COALESCE(sentiment_score, 0)) DESC, id DESC
            LIMIT 5
            """,
            (d_m2, as_of),
        ).fetchall()
        wx_rows = conn.execute(
            """
            SELECT publish_date, title, account_name AS source, sentiment_score
            FROM dwd_wechat_articles
            WHERE publish_date BETWEEN ? AND ?
            ORDER BY ABS(COALESCE(sentiment_score, 0)) DESC, id DESC
            LIMIT 3
            """,
            (d_m25, as_of),
        ).fetchall()
        headlines = [dict(r, channel="news") for r in news_rows] + [dict(r, channel="wechat") for r in wx_rows]

        rep_rows = conn.execute(
            """
            SELECT id, report_date, institution, title, topics_json, sentiment_score
            FROM dwd_research_reports
            WHERE report_date BETWEEN ? AND ?
            ORDER BY ABS(julianday(report_date) - julianday(?)) ASC, id DESC
            LIMIT 4
            """,
            (d_m25, as_of, as_of),
        ).fetchall()
        reports_out = []
        for rr in rep_rows:
            rd = dict(rr)
            rd["topics"] = json.loads(rd.pop("topics_json") or "[]")
            reports_out.append(rd)

        return {
            "requested_date": req_date or as_of,
            "alignment": alignment, "sample_start": bounds[0], "sample_end": bounds[1],
            "trade_date": as_of,
            "quadrant": q_dict,
            "gmm": g_dict,
            "top_features": features_out,
            "asset_moves": assets_out,
            "macro_events": [dict(r) for r in cal_rows],
            "headlines": headlines[:6],
            "related_reports": reports_out,
        }
    finally:
        conn.close()


# ==================== Interactive Custom Allocation Backtest Sandbox ====================
_BT_ASSETS = list(q.ASSETS)  # ["沪深300", "标普500", "COMEX黄金", "中债10Y", "美债10Y"]
_BT_PRESETS: Dict[str, Dict[str, Dict[int, Dict[str, float]]]] = {
    "conservative": {
        "2x2": {
            0: {"沪深300": 0.15, "标普500": 0.20, "COMEX黄金": 0.15, "中债10Y": 0.30, "美债10Y": 0.20},
            1: {"沪深300": 0.10, "标普500": 0.15, "COMEX黄金": 0.25, "中债10Y": 0.30, "美债10Y": 0.20},
            2: {"沪深300": 0.05, "标普500": 0.05, "COMEX黄金": 0.35, "中债10Y": 0.35, "美债10Y": 0.20},
            3: {"沪深300": 0.05, "标普500": 0.05, "COMEX黄金": 0.20, "中债10Y": 0.40, "美债10Y": 0.30},
        },
        "gmm": {
            0: {"沪深300": 0.15, "标普500": 0.20, "COMEX黄金": 0.15, "中债10Y": 0.30, "美债10Y": 0.20},
            1: {"沪深300": 0.10, "标普500": 0.15, "COMEX黄金": 0.20, "中债10Y": 0.30, "美债10Y": 0.25},
            2: {"沪深300": 0.05, "标普500": 0.05, "COMEX黄金": 0.35, "中债10Y": 0.35, "美债10Y": 0.20},
            3: {"沪深300": 0.00, "标普500": 0.05, "COMEX黄金": 0.25, "中债10Y": 0.40, "美债10Y": 0.30},
        },
    },
    "balanced": {
        "2x2": {
            0: {"沪深300": 0.25, "标普500": 0.30, "COMEX黄金": 0.15, "中债10Y": 0.15, "美债10Y": 0.15},
            1: {"沪深300": 0.20, "标普500": 0.25, "COMEX黄金": 0.25, "中债10Y": 0.15, "美债10Y": 0.15},
            2: {"沪深300": 0.10, "标普500": 0.10, "COMEX黄金": 0.40, "中债10Y": 0.20, "美债10Y": 0.20},
            3: {"沪深300": 0.10, "标普500": 0.10, "COMEX黄金": 0.25, "中债10Y": 0.30, "美债10Y": 0.25},
        },
        "gmm": {
            0: {"沪深300": 0.25, "标普500": 0.30, "COMEX黄金": 0.15, "中债10Y": 0.15, "美债10Y": 0.15},
            1: {"沪深300": 0.20, "标普500": 0.20, "COMEX黄金": 0.20, "中债10Y": 0.20, "美债10Y": 0.20},
            2: {"沪深300": 0.10, "标普500": 0.10, "COMEX黄金": 0.40, "中债10Y": 0.25, "美债10Y": 0.15},
            3: {"沪深300": 0.05, "标普500": 0.05, "COMEX黄金": 0.30, "中债10Y": 0.35, "美债10Y": 0.25},
        },
    },
    "aggressive": {
        "2x2": {
            0: {"沪深300": 0.45, "标普500": 0.45, "COMEX黄金": 0.05, "中债10Y": 0.05, "美债10Y": 0.00},
            1: {"沪深300": 0.30, "标普500": 0.35, "COMEX黄金": 0.25, "中债10Y": 0.05, "美债10Y": 0.05},
            2: {"沪深300": 0.05, "标普500": 0.10, "COMEX黄金": 0.55, "中债10Y": 0.15, "美债10Y": 0.15},
            3: {"沪深300": 0.00, "标普500": 0.05, "COMEX黄金": 0.40, "中债10Y": 0.30, "美债10Y": 0.25},
        },
        "gmm": {
            0: {"沪深300": 0.45, "标普500": 0.45, "COMEX黄金": 0.05, "中债10Y": 0.05, "美债10Y": 0.00},
            1: {"沪深300": 0.30, "标普500": 0.30, "COMEX黄金": 0.20, "中债10Y": 0.10, "美债10Y": 0.10},
            2: {"沪深300": 0.10, "标普500": 0.10, "COMEX黄金": 0.55, "中债10Y": 0.15, "美债10Y": 0.10},
            3: {"沪深300": 0.00, "标普500": 0.05, "COMEX黄金": 0.45, "中债10Y": 0.30, "美债10Y": 0.20},
        },
    },
}
_BT_MEMO: Dict[str, Any] = {}
_BT_LOCK = threading.Lock()


def warm_backtest_panel():
    if not DB_PATH.is_file():
        return
    try:
        _ensure_backtest_panel()
    except (HTTPException, sqlite3.Error, pd.errors.DatabaseError, ValueError, KeyError):
        # Empty development warehouses still need the other health/diagnostic routes.
        return


def _ensure_backtest_panel() -> Dict[str, Any]:
    # At most one cold load. Replace the mapping rather than modifying an in-flight backtest.
    global _BT_MEMO
    with _BT_LOCK:
        key = (str(DB_PATH), DB_PATH.stat().st_mtime_ns, pf.VERSION)
        if _BT_MEMO.get("key") != key:
            _BT_MEMO = _build_panel(key)
        return _BT_MEMO


def _build_panel(key):
    conn = get_connection(DB_PATH)
    try:
        conn.execute("BEGIN")
        # Only the five marked assets are needed. Retain all regime dates, even without quotes.
        marks = pd.read_sql_query(
            "SELECT trade_date,asset_name,value FROM dwd_asset_price WHERE asset_name IN (?,?,?,?,?)",
            conn, params=pf.QUOTES, parse_dates=["trade_date"])
        panel = marks.pivot_table(index="trade_date", columns="asset_name", values="value", aggfunc="last")
        df = pd.read_sql_query(
            "SELECT g.trade_date, g.regime_id AS gmm, q.regime_id AS quadrant "
            "FROM ads_market_regime g LEFT JOIN ads_quadrant_daily q ON q.trade_date=g.trade_date "
            "ORDER BY g.trade_date", conn, parse_dates=["trade_date"], index_col="trade_date")
        idx = df.index
        if df.isna().any().any() or not len(idx):
            raise HTTPException(503, "两种状态序列尚未对齐，请先重建模型")
        marked = panel.reindex(index=idx, columns=pf.QUOTES)
        joint = marked.notna().all(axis=1).to_numpy() & (idx.dayofweek < 5)
        score = pd.Series(dtype=float)
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ads_fusion_signal'").fetchone():
            score = pd.read_sql_query(
                "SELECT trade_date, stress_score FROM ads_fusion_signal WHERE calculation_version=? ORDER BY trade_date",
                conn, params=(pf.VERSION,), parse_dates=["trade_date"], index_col="trade_date")["stress_score"]
    finally:
        conn.close()
    # Raw marks still govern execution. Valuation needs the close before the first project date too.
    values = panel.ffill().reindex(idx, method="ffill").reindex(columns=pf.QUOTES)
    stocks = values.iloc[:, :2]
    equity = (stocks / stocks.iloc[0]).mean(axis=1, skipna=False)
    return dict(
        key=key, idx=idx, joint=joint, equity=equity.to_numpy(),
        ret_mat=pf.asset_returns(values).to_numpy(),
        gmm=df.gmm.to_numpy(int), quadrant=df.quadrant.to_numpy(int),
        scores=score.reindex(idx).to_numpy(), oos_mask=np.asarray(idx >= pf.SPLIT),
    )


@app.get("/regimes/outcome")
def get_regime_outcome(trade_date: str):
    """Realized 20-project-day label for retrospective inspection only."""
    memo = _ensure_backtest_panel()
    idx = memo["idx"]
    try:
        stamp = datetime.strptime(trade_date, "%Y-%m-%d")
        if stamp.date().isoformat() != trade_date or pd.Timestamp(stamp) not in idx:
            raise ValueError
        pos = int(idx.get_loc(stamp))
    except (ValueError, OverflowError):
        raise HTTPException(422, "请选择正式样本内有效的项目日期") from None
    future = memo["equity"][pos+1:pos+21]
    initial = memo["equity"][pos]
    complete = bool(len(future)==20 and np.isfinite(future).all() and np.isfinite(initial) and initial>0)
    result = {
        "trade_date": trade_date, "complete": complete, "available_days": len(future),
        "horizon": 20, "threshold_pct": -3.0, "gmm_risk_off": int(memo["gmm"][pos]) == 3,
        "quadrant": q.LABELS[int(memo["quadrant"][pos])],
        "end_date": None, "low_date": None, "min_return_pct": None, "hit": None,
    }
    if complete:
        lowest = int(np.argmin(future))
        loss = float(future[lowest] / initial - 1)
        result.update(end_date=idx[pos+20].date().isoformat(), low_date=idx[pos+1+lowest].date().isoformat(),
                      min_return_pct=round(100*loss, 4), hit=bool(loss <= -.03))
    return result


def _default_weights(mode: q.Mode) -> Dict[int, Dict[str, float]]:
    if mode == "2x2":
        return {k: dict(zip(_BT_ASSETS, q.WEIGHTS[k])) for k in range(4)}
    return {k: {a: float(ALLOC_WEIGHTS[k][a]) for a in _BT_ASSETS} for k in range(4)}


class CustomBacktestRequest(BaseModel):
    model: q.Mode = "2x2"
    strategy: Literal["fixed", "dynamic"] = "fixed"
    tc_bps: float = Field(default=10.0, ge=0.0, le=100.0)
    preset: Optional[str] = None  # default | conservative | balanced | aggressive
    weights: Optional[Dict[str, Dict[str, float]]] = None


@app.post("/regimes/backtest-custom")
def run_custom_backtest(req: CustomBacktestRequest) -> Dict[str, Any]:
    """Run causal t-1 regime allocation backtest with custom weights & transaction cost."""
    memo = _ensure_backtest_panel()
    if req.strategy == "dynamic":
        if req.weights is not None or req.preset is not None:
            raise HTTPException(422, "动态融合按逐日信号定权，请勿同时传入固定权重或预设")
        use = memo["oos_mask"]
        score = memo["scores"][use]
        if not score.size or not np.isfinite(score).all():
            raise HTTPException(503, "缺少当前版本的逐日风险分，需运行完整模型重建")
        q_rows = np.asarray(q.WEIGHTS)[memo["quadrant"][use]]
        g_rows = np.array([[ALLOC_WEIGHTS[k][a] for a in _BT_ASSETS] for k in range(4)])[memo["gmm"][use]]
        primary, other = (q_rows, g_rows) if req.model == "2x2" else (g_rows, q_rows)
        targets = pf.fusion_targets(primary, other, score)
        result = pf.backtest(memo["idx"][use], memo["ret_mat"][use], targets, memo["joint"][use], req.tc_bps)
        return {
            **result, "model": req.model, "strategy": "dynamic", "assets": _BT_ASSETS,
            "state_labels": [], "applied_weights_pct": {},
            "latest_target_pct": dict(zip(_BT_ASSETS, (targets[-1] * 100).round(1).tolist())),
            "method": "样本外逐日重算主模型 78% 与互补模型 22%，再按当日五类风险分调整。首期持有 60/40。",
        }
    base_w = _default_weights(req.model)
    if req.preset and req.preset in _BT_PRESETS:
        mode_presets = _BT_PRESETS[req.preset]
        preset_map = mode_presets.get(req.model) or mode_presets["2x2"]
        base_w = {k: dict(preset_map[k]) for k in range(4)}

    w_mat = np.zeros((4, len(_BT_ASSETS)), dtype=float)
    applied_pct: Dict[str, Dict[str, float]] = {}
    for k in range(4):
        raw_row = (req.weights or {}).get(str(k)) if req.weights else None
        if raw_row:
            vals = np.array([max(0.0, float(raw_row.get(a, 0.0))) for a in _BT_ASSETS], dtype=float)
        else:
            vals = np.array([max(0.0, float(base_w[k][a])) for a in _BT_ASSETS], dtype=float)
        tot = float(vals.sum())
        if tot <= 1e-9:
            vals = np.array([base_w[k][a] for a in _BT_ASSETS], dtype=float)
            tot = float(vals.sum())
        norm_v = vals / tot
        w_mat[k] = norm_v
        applied_pct[str(k)] = {a: round(float(norm_v[j] * 100.0), 1) for j, a in enumerate(_BT_ASSETS)}

    ids = memo["quadrant" if req.model == "2x2" else "gmm"]
    result = pf.backtest(memo["idx"], memo["ret_mat"], w_mat[ids], memo["joint"], req.tc_bps)
    labels = list(q.LABELS) if req.model == "2x2" else [REGIME_META[k]["label"] for k in range(4)]
    return {
        **result, "model": req.model, "strategy": "fixed", "state_labels": labels,
        "assets": _BT_ASSETS, "applied_weights_pct": applied_pct,
        "method": "固定情景，每次遇到相同状态使用同一行假设权重。按历史状态切换，不重算当日融合信号。",
    }


# ==================== Executive Macro & Dual-Model Multimodal Asset Allocation Advice ====================
_BENCHMARK_60_40: Dict[str, float] = {
    "沪深300": 30.0,
    "标普500": 30.0,
    "COMEX黄金": 0.0,
    "中债10Y": 20.0,
    "美债10Y": 20.0,
}

_ASSET_ROLE_META: Dict[str, str] = {
    "沪深300": "境内核心权益",
    "标普500": "海外发达权益",
    "COMEX黄金": "抗通胀实物与避险",
    "中债10Y": "境内利率久期防御",
    "美债10Y": "海外主权久期对冲",
}

_QUADRANT_EXECUTIVE_SUMMARY: Dict[int, str] = {
    0: "增长温和扩张且通胀压力受控，权益盈利修复具备顺风支撑，宜战略超配中美核心股票资产并低配长久期债券。",
    1: "经济扩张与通胀升温并存，名义增长韧性较强但利率上行压制长久期估值，宜均衡配置股票与黄金实物资产。",
    2: "通胀黏性高于阈值而增长动能受抑，股债易受滞胀双杀扰动，战略底仓宜显著超配黄金与高评级利率债控制回撤。",
    3: "增长与通胀同步回落进入防御区间，货币宽松预期利好债券久期，宜以境内外高等级国债与黄金构建稳健防御底仓。",
}


@app.get("/features/multimodal-ablation")
def get_multimodal_ablation() -> Dict[str, Any]:
    """Return empirical 5-dataset utility, inter-modality orthogonality & 6D structured text ablation metrics."""
    conn = get_connection(DB_PATH)
    try:
        row = conn.execute(
            "SELECT payload_json FROM ads_model_diagnostics WHERE diag_key = 'multimodal_ablation'"
        ).fetchone()
    finally:
        conn.close()
    if row:
        from pipeline.multimodal_ablation import apply_measured_findings

        return apply_measured_findings(json.loads(row["payload_json"]))
    from pipeline.multimodal_ablation import run_multimodal_ablation_pipeline

    return run_multimodal_ablation_pipeline(DB_PATH)


@app.get("/regimes/allocation-advice")
def get_allocation_advice(model: q.Mode = q.DEFAULT) -> Dict[str, Any]:
    """Synthesize Executive Macro Compass, Dual-Model + 5-Modality Synergy, and Actionable Asset Allocation Reference."""
    reg_2x2 = get_current_regime("2x2")
    reg_gmm = get_current_regime("gmm")
    diag = get_diagnostics()
    quad_diag = diag.get("quadrant", {})
    mm_diag = diag.get("multimodal_ablation") or {}

    # Sample 6 trailing points (~3 months trajectory, every 12 trading days) for the 2x2 Macro Compass
    conn = get_connection(DB_PATH)
    try:
        trail_rows = conn.execute(
            "SELECT trade_date, regime_id, regime_label, growth, inflation "
            "FROM ads_quadrant_daily ORDER BY trade_date DESC LIMIT 65"
        ).fetchall()
    finally:
        conn.close()
    sampled_trail = list(reversed(trail_rows[::12][:6])) if trail_rows else []
    trail = [
        {
            "trade_date": str(r["trade_date"])[:10],
            "regime_id": int(r["regime_id"]),
            "regime_label": str(r["regime_label"]),
            "growth": round(float(r["growth"] or 0.0), 3),
            "inflation": round(float(r["inflation"] or 0.0), 3),
        }
        for r in sampled_trail
    ]

    # External U.S. monthly macro & option VIX layer if available
    ref_file = Path(__file__).resolve().parent.parent.parent / "data" / "reference" / "market_layers.json"
    ext_macro: Dict[str, Any] = {}
    if ref_file.is_file():
        ml = json.loads(ref_file.read_text(encoding="utf-8"))
        last_ext = (ml.get("last_five") or [{}])[-1]
        ext_macro = {
            "as_of": ml.get("as_of"),
            "us_quadrant_label": last_ext.get("label"),
            "vix": last_ext.get("vix"),
            "vix_percentile_pct": round(float(last_ext.get("vix_percentile") or 0.0) * 100.0, 1)
            if last_ext.get("vix_percentile") is not None
            else None,
            "ip_mom_3m_pct": last_ext.get("ip_score"),
            "cpi_accel_pp": last_ext.get("cpi_score"),
        }

    # The project's own 2x2 model continued past the official sample end, on whichever inputs are still updating.
    extended_2x2: Dict[str, Any] = {}
    el = quad_diag.get("extended_latest")
    if el:
        prims = quad_diag.get("axis_primitives") or {}
        extended_2x2 = {
            "as_of": quad_diag.get("extended_as_of"),
            "regime_label": el["regime_label"],
            "growth": round(float(el["growth"]), 3),
            "inflation": round(float(el["inflation"]), 3),
            "inputs_used": int(el["growth_inputs"]) + int(el["inflation_inputs"]),
            "inputs_total": len(prims.get("growth") or []) + len(prims.get("inflation") or []),
        }

    qid = int(reg_2x2["regime_id"])
    gid = int(reg_gmm["regime_id"])
    w_2x2 = {a: float(v) for a, v in zip(q.ASSETS, q.WEIGHTS[qid])}
    w_gmm = {a: float(ALLOC_WEIGHTS[gid][a]) for a in q.ASSETS}

    # Multimodal 5-dataset forward 20d drawdown stress probability (neutral = 50%)
    mm_prob_pct = float(mm_diag.get("latest_ensemble_stress_prob_pct", 50.0))
    mm_prob = mm_prob_pct / 100.0

    # Dual-model + 5-modality tactical tilt:
    # Base anchor follows user-selected model (78% selected model + 22% complementary model),
    # plus bounded tactical risk shield from the 5-modality ensemble stress probability.
    primary_w = w_2x2 if model == "2x2" else w_gmm
    secondary_w = w_gmm if model == "2x2" else w_2x2
    weights = pf.fusion_targets([primary_w[a] for a in q.ASSETS], [secondary_w[a] for a in q.ASSETS], mm_prob)
    synergy_pct = dict(zip(q.ASSETS, (100 * weights).round(1).tolist()))

    # Synergy state classification for intuitive executive briefing
    macro_bull = qid in (0, 1)
    mkt_stress = gid in (2, 3) or mm_prob_pct >= 58.0
    if macro_bull and not mkt_stress:
        res_code = "BULL_RESONANCE"
        res_title = "顺周期双模型共振 · 积极配置"
        res_action = "宏观增长具备韧性且跨资产波动温和，建议积极执行顺周期权益与商品超配方案。"
    elif (not macro_bull) and mkt_stress:
        res_code = "DEFENSIVE_RESONANCE"
        res_title = "宏观与市场双重防御 · 严格控回撤"
        res_action = "宏观处于滞胀/衰退象限且高频风险信号偏高，建议压降权益敞口，聚焦黄金与高等级国债避险。"
    elif macro_bull and mkt_stress:
        res_code = "MACRO_BULL_TACTICAL_SHIELD"
        res_title = "宏观顺风但短期波动升温 · 战术保护"
        res_action = "中期宏观基本面仍处扩张区间，但跨资产/舆情风险脉冲抬升，建议保留核心底仓并用黄金/短久期适度对冲。"
    else:
        res_code = "MACRO_DEFENSIVE_MKT_CALM"
        res_title = "宏观滞胀约束底仓 · 市场波动平稳"
        res_action = "宏观通胀黏性制约战略激进加仓，但当前跨资产交易情绪平稳（GMM 处低波扩张态），宜以黄金+利率债做稳健底仓，辅以适度中美优质权益增强收益。"

    # Historical conditional return lookup for the selected model's active state
    hist_ret_map: Dict[str, float] = {}
    if model == "2x2":
        for p in quad_diag.get("profiles", []):
            if int(p.get("id", -1)) == qid:
                hist_ret_map = {k: float(v) for k, v in (p.get("ann_return_pct") or {}).items()}
                break
    else:
        for p in diag.get("profiles", []):
            if int(p.get("regime_id", -1)) == gid:
                hist_ret_map = {k: float(v) for k, v in (p.get("ann_returns") or {}).items()}
                break

    alloc_rows: List[Dict[str, Any]] = []
    for a in q.ASSETS:
        tgt = synergy_pct[a]
        bench = _BENCHMARK_60_40[a]
        delta = round(tgt - bench, 1)
        stance = "超配" if delta >= 3.0 else ("低配" if delta <= -3.0 else "标配")
        alloc_rows.append(
            {
                "asset": a,
                "role": _ASSET_ROLE_META[a],
                "target_pct": tgt,
                "strategic_2x2_pct": round(w_2x2[a] * 100.0, 1),
                "tactical_gmm_pct": round(w_gmm[a] * 100.0, 1),
                "benchmark_60_40_pct": bench,
                "active_delta_pct": delta,
                "stance": stance,
                "hist_regime_ann_return_pct": round(hist_ret_map.get(a, 0.0), 2),
            }
        )

    mf = (quad_diag.get("markov_forecast") if model == "2x2" else diag.get("markov_forecast")) or {}
    t20_note = ""
    if mf.get("labels") and mf.get("t20"):
        pairs = sorted(zip(mf["labels"], mf["t20"]), key=lambda x: x[1], reverse=True)
        t20_note = f"未来 20 个项目日马尔可夫状态概率分布：{' / '.join(f'{k} {v:.1f}%' for k, v in pairs[:3])}。"

    factors = (quad_diag.get("latest_factor_breakdown") or [])[:4]
    bt_q = quad_diag.get("backtest", {})
    bt_g = diag.get("backtest", {})

    # Build 4-state sandbox preset where current active state uses the synthesized target weights
    base_matrix = _default_weights(model)
    active_state_idx = qid if model == "2x2" else gid
    sandbox_matrix: Dict[str, Dict[str, float]] = {}
    for k in range(4):
        if k == active_state_idx:
            sandbox_matrix[str(k)] = {a: synergy_pct[a] for a in q.ASSETS}
        else:
            sandbox_matrix[str(k)] = {a: round(base_matrix[k][a] * 100.0, 1) for a in q.ASSETS}

    return {
        "as_of": str(reg_2x2["trade_date"])[:10],
        "selected_model": model,
        "calculation_version": mm_diag.get("calculation_version"),
        "dynamic_available": mm_diag.get("calculation_version") == pf.VERSION and mm_diag.get("as_of") == str(reg_2x2["trade_date"])[:10],
        "macro_compass": {
            "regime_id": qid,
            "regime_label": reg_2x2["regime_label"],
            "color": reg_2x2["meta"]["color"],
            "confidence_pct": round(float(reg_2x2["confidence"]) * 100, 1),
            "growth": round(float(reg_2x2.get("growth") or 0.0), 3),
            "inflation": round(float(reg_2x2.get("inflation") or 0.0), 3),
            "hysteresis_band": q.THRESHOLD,
            "executive_summary": _QUADRANT_EXECUTIVE_SUMMARY.get(qid, ""),
            "top_drivers": factors,
            "trail": trail,
            "external_macro": ext_macro,
            "extended_2x2": extended_2x2,
        },
        "synergy": {
            "code": res_code,
            "headline": res_title,
            "action_advice": res_action,
            "strategic_2x2": {
                "regime_id": qid,
                "label": reg_2x2["regime_label"],
                "color": reg_2x2["meta"]["color"],
                "duty": "宏观定战略底仓",
            },
            "tactical_gmm": {
                "regime_id": gid,
                "label": reg_gmm["regime_label"],
                "color": reg_gmm["meta"]["color"],
                "confidence_pct": round(float(reg_gmm.get("confidence") or 0.0) * 100.0, 1),
                "duty": "跨资产定战术风控",
            },
            "multimodal_stress_prob_pct": round(mm_prob_pct, 1),
            "modality_breakdown": [
                {"id": m["id"], "name": m["dataset"].split(" ")[0], "stress_prob_pct": m["latest_stress_prob_pct"]}
                for m in (mm_diag.get("dataset_utility") or [])
            ],
            "forward_20d_risk_note": t20_note,
        },
        "allocation_reference": {
            "methodology": "主模型 78% + 互补模型 22%，再按五类风险分调整。动态回放采用共同报价日收盘信号，下一期生效。",
            "benchmark_name": "全球 60/40 股债基准 (30%沪深300 + 30%标普500 + 20%中债10Y + 20%美债10Y)",
            "items": alloc_rows,
            "sandbox_weights_pct": sandbox_matrix,
            "track_record": {
                "gmm_full_sharpe": bt_g.get("strategy_metrics", {}).get("sharpe"),
                "bench_full_sharpe": bt_g.get("benchmark_metrics", {}).get("sharpe"),
                "gmm_max_dd_pct": bt_g.get("strategy_metrics", {}).get("max_drawdown_pct"),
                "bench_max_dd_pct": bt_g.get("benchmark_metrics", {}).get("max_drawdown_pct"),
                "quadrant_oos_excess_sharpe": bt_q.get("oos_strategy", {}).get("excess_sharpe"),
                "bench_oos_excess_sharpe": bt_q.get("oos_benchmark", {}).get("excess_sharpe"),
                "multimodal_oos_auc": next(
                    (r["oos_auc"] for r in (mm_diag.get("ablation_full_oos") or []) if r["code"] == "M1_M5_FULL"),
                    None,
                ),
            },
        },
    }

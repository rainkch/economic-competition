"""Feature & Market Regime Microservice (port 8002): MySQL Feature Metadata & Versioning + ClickHouse Feature/Regime Time-Series."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import sqlite3
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from pipeline import quadrant_state as q
from pipeline.database import DB_PATH, get_connection
from pipeline.feature_regime import ALLOC_WEIGHTS, CORE_COLS, REGIME_META, _load_price_panel, simulate_what_if_regime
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
    """Fast 2ms windowed fallback for pre-2022 dates not stored in the 1,500-day dws_daily_features rolling table."""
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
    hs_r, spx_r = hs300.pct_change(fill_method=None), spx.pct_change(fill_method=None)
    eq_blend = (hs300 / max(float(hs300.bfill().iloc[0]), 1e-6) + spx / max(float(spx.bfill().iloc[0]), 1e-6)) / 2.0

    f_df = pd.DataFrame(index=panel.index)
    f_df["hs300_ret20"] = hs300.pct_change(20, fill_method=None)
    f_df["spx_ret20"] = spx.pct_change(20, fill_method=None)
    f_df["ndx_ret20"] = ndx.pct_change(20, fill_method=None)
    f_df["hsi_ret20"] = hsi.pct_change(20, fill_method=None)
    f_df["hs300_vol20"] = hs_r.rolling(20, min_periods=10).std() * np.sqrt(252.0)
    f_df["spx_vol20"] = spx_r.rolling(20, min_periods=10).std() * np.sqrt(252.0)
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
    """Cross-5-dataset historical time-machine snapshot for any trading date (2005-2026)."""
    req_date = (trade_date or "").strip()[:10] or None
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
        d_p3 = (dt + timedelta(days=3)).strftime("%Y-%m-%d")
        d_m2 = (dt - timedelta(days=2)).strftime("%Y-%m-%d")
        d_m25 = (dt - timedelta(days=25)).strftime("%Y-%m-%d")
        d_p5 = (dt + timedelta(days=5)).strftime("%Y-%m-%d")

        cal_rows = conn.execute(
            """
            SELECT occur_date, occur_time, country_code, indicator_name, former_val, forecast_val, fact_val, surprise
            FROM dwd_macro_calendar
            WHERE occur_date BETWEEN ? AND ?
            ORDER BY ABS(COALESCE(surprise, 0)) DESC, occur_date DESC
            LIMIT 8
            """,
            (d_m3, d_p3),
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
            (d_m25, d_p3),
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
            (d_m25, d_p5, as_of),
        ).fetchall()
        reports_out = []
        for rr in rep_rows:
            rd = dict(rr)
            rd["topics"] = json.loads(rd.pop("topics_json") or "[]")
            reports_out.append(rd)

        return {
            "requested_date": req_date or as_of,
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


def _ensure_backtest_panel() -> Dict[str, Any]:
    if _BT_MEMO:
        return _BT_MEMO
    conn = get_connection(DB_PATH)
    try:
        panel = _load_price_panel(conn)
        q_df = pd.read_sql_query("SELECT trade_date, regime_id FROM ads_quadrant_daily ORDER BY trade_date", conn)
        g_df = pd.read_sql_query("SELECT trade_date, regime_id FROM ads_market_regime ORDER BY trade_date", conn)
    finally:
        conn.close()

    g_df["dt"] = pd.to_datetime(g_df["trade_date"])
    q_df["dt"] = pd.to_datetime(q_df["trade_date"])
    idx = pd.DatetimeIndex(g_df["dt"])
    panel = panel.reindex(idx)
    ret_df = (
        pd.DataFrame(
            {
                "沪深300": panel["沪深300"].pct_change(fill_method=None),
                "标普500": panel["标普500"].pct_change(fill_method=None),
                "COMEX黄金": panel["COMEX黄金期货"].pct_change(fill_method=None),
                "中债10Y": -panel["中国10年国债收益率"].diff() * 0.08,
                "美债10Y": -panel["美国10年期国债收益率"].diff() * 0.08,
            },
            index=idx,
        )
        .replace([np.inf, -np.inf], np.nan)
        .fillna(0.0)
        .clip(-0.15, 0.15)
    )
    g_prev = pd.Series(g_df["regime_id"].to_numpy(), index=idx).shift(1).fillna(1).astype(int).to_numpy()
    q_ser = pd.Series(q_df["regime_id"].to_numpy(), index=pd.DatetimeIndex(q_df["dt"])).reindex(idx).ffill().fillna(0).astype(int)
    q_prev = q_ser.shift(1).fillna(int(q_ser.iloc[0])).astype(int).to_numpy()
    ret_mat = ret_df[_BT_ASSETS].to_numpy(dtype=float)
    bench_ret = (0.30 * ret_df["沪深300"] + 0.30 * ret_df["标普500"] + 0.20 * ret_df["中债10Y"] + 0.20 * ret_df["美债10Y"]).to_numpy(dtype=float)

    _BT_MEMO.update(
        idx=idx,
        ret_mat=ret_mat,
        bench_ret=bench_ret,
        prev_gmm=g_prev,
        prev_2x2=q_prev,
        oos_mask=np.asarray(idx >= pd.Timestamp("2022-01-01"), dtype=bool),
    )
    return _BT_MEMO


def _default_weights(mode: q.Mode) -> Dict[int, Dict[str, float]]:
    if mode == "2x2":
        return {k: dict(zip(_BT_ASSETS, q.WEIGHTS[k])) for k in range(4)}
    return {k: {a: float(ALLOC_WEIGHTS[k][a]) for a in _BT_ASSETS} for k in range(4)}


class CustomBacktestRequest(BaseModel):
    model: q.Mode = "2x2"
    tc_bps: float = Field(default=10.0, ge=0.0, le=100.0)
    preset: Optional[str] = None  # default | conservative | balanced | aggressive
    weights: Optional[Dict[str, Dict[str, float]]] = None


@app.post("/regimes/backtest-custom")
def run_custom_backtest(req: CustomBacktestRequest) -> Dict[str, Any]:
    """Run causal t-1 regime allocation backtest in <2ms with custom weights & transaction cost."""
    memo = _ensure_backtest_panel()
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

    prev_reg = memo["prev_2x2"] if req.model == "2x2" else memo["prev_gmm"]
    ret_mat = memo["ret_mat"]
    bench_ret = memo["bench_ret"]
    idx = memo["idx"]
    oos_mask = memo["oos_mask"]

    daily_w = w_mat[prev_reg]  # shape (N, 5)
    init_w = w_mat[1 if req.model == "gmm" else int(prev_reg[0])]
    prev_daily_w = np.vstack([init_w[None, :], daily_w[:-1]])
    turnovers = 0.5 * np.abs(daily_w - prev_daily_w).sum(axis=1)
    tc_rate = float(req.tc_bps) * 1e-4
    strat_ret = (daily_w * ret_mat).sum(axis=1) - turnovers * tc_rate

    strat_nav = pd.Series(np.cumprod(1.0 + strat_ret), index=idx)
    bench_nav = pd.Series(np.cumprod(1.0 + bench_ret), index=idx)
    oos_strat_nav = pd.Series(np.cumprod(1.0 + strat_ret[oos_mask]), index=idx[oos_mask])
    oos_bench_nav = pd.Series(np.cumprod(1.0 + bench_ret[oos_mask]), index=idx[oos_mask])

    def _perf(r_arr: np.ndarray, nav: pd.Series) -> Dict[str, float]:
        ann_ret = float((nav.iloc[-1] ** (252.0 / len(nav)) - 1.0) * 100.0)
        ann_vol = float(np.std(r_arr) * np.sqrt(252.0) * 100.0)
        sharpe = round(ann_ret / max(ann_vol, 1e-6), 3)
        mdd = float(((nav / nav.cummax()) - 1.0).min() * 100.0)
        return {
            "ann_return_pct": round(ann_ret, 2),
            "ann_vol_pct": round(ann_vol, 2),
            "sharpe": sharpe,
            "max_drawdown_pct": round(mdd, 2),
        }

    strat_dd = (strat_nav / strat_nav.cummax() - 1.0) * 100.0
    bench_dd = (bench_nav / bench_nav.cummax() - 1.0) * 100.0
    weekly = (
        pd.DataFrame(
            {
                "strategy": strat_nav,
                "benchmark": bench_nav,
                "strategy_dd": strat_dd,
                "benchmark_dd": bench_dd,
            }
        )
        .resample("W-FRI")
        .last()
        .dropna()
    )

    labels = list(q.LABELS) if req.model == "2x2" else [REGIME_META[k]["label"] for k in range(4)]
    return {
        "model": req.model,
        "state_labels": labels,
        "assets": _BT_ASSETS,
        "tc_bps": round(float(req.tc_bps), 1),
        "applied_weights_pct": applied_pct,
        "annual_turnover": round(float(turnovers.sum()) / (len(idx) / 252.0), 2),
        "strategy_metrics": _perf(strat_ret, strat_nav),
        "benchmark_metrics": _perf(bench_ret, bench_nav),
        "oos_strategy_metrics": _perf(strat_ret[oos_mask], oos_strat_nav),
        "oos_benchmark_metrics": _perf(bench_ret[oos_mask], oos_bench_nav),
        "dates": [d.strftime("%Y-%m-%d") for d in weekly.index],
        "strategy_nav": [round(float(x), 4) for x in weekly["strategy"]],
        "benchmark_nav": [round(float(x), 4) for x in weekly["benchmark"]],
        "strategy_dd": [round(float(x), 2) for x in weekly["strategy_dd"]],
        "benchmark_dd": [round(float(x), 2) for x in weekly["benchmark_dd"]],
    }

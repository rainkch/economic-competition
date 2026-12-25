"""Cross-Asset Feature Engineering, Market Regime Recognition, What-If Simulator & Alert Backtest Engine."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

try:
    import lightgbm as lgb
except ImportError:
    lgb = None  # type: ignore[assignment]
from sklearn.ensemble import GradientBoostingClassifier
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.metrics import accuracy_score, silhouette_score
from sklearn.mixture import GaussianMixture
from sklearn.preprocessing import StandardScaler

from pipeline.database import DB_PATH, db_cursor, get_connection
from pipeline.jump_model import StatisticalJumpModel, detect_structural_breakpoints

REGIME_META = {
    0: {"label": "Risk-On 增长扩张", "color": "#10b981", "desc": "全球权益稳步上行，波动率处于低位，铜金比与风险偏好占优。"},
    1: {"label": "震荡轮动/分化", "color": "#3b82f6", "desc": "资产涨跌分化、温和波动，适合结构性选股与中性对冲策略。"},
    2: {"label": "通胀/紧缩压力", "color": "#f59e0b", "desc": "利率抬升与顺周期再通胀轮动，商品与周期价值活跃，高估值久期资产承压。"},
    3: {"label": "Risk-Off 避险冲击", "color": "#ef4444", "desc": "高波动、权益显著回撤、跨资产相关性飙升，黄金与国债避险属性凸显。"},
}

ALLOC_WEIGHTS = {
    0: {"沪深300": 0.35, "标普500": 0.45, "COMEX黄金": 0.10, "中债10Y": 0.05, "美债10Y": 0.05},
    1: {"沪深300": 0.20, "标普500": 0.25, "COMEX黄金": 0.20, "中债10Y": 0.20, "美债10Y": 0.15},
    2: {"沪深300": 0.10, "标普500": 0.15, "COMEX黄金": 0.35, "中债10Y": 0.25, "美债10Y": 0.15},
    3: {"沪深300": 0.05, "标普500": 0.05, "COMEX黄金": 0.35, "中债10Y": 0.30, "美债10Y": 0.25},
}

HISTORICAL_EVENTS = [
    {"name": "2008 全球金融危机 (GFC)", "start": "2008-09-01", "end": "2009-03-31", "expected": "Risk-Off 避险冲击"},
    {"name": "2015 A股杠杆牛与股灾", "start": "2015-06-15", "end": "2016-02-29", "expected": "Risk-Off 避险冲击"},
    {"name": "2020 全球新冠流动性冲击", "start": "2020-02-20", "end": "2020-04-30", "expected": "Risk-Off 避险冲击"},
    {"name": "2022 美联储激进加息周期", "start": "2022-03-01", "end": "2022-11-30", "expected": "通胀/紧缩压力"},
    {"name": "2024-2025 全球AI与降息周期", "start": "2024-09-01", "end": "2025-12-31", "expected": "Risk-On 增长扩张"},
]

FEATURE_REGISTRY = [
    ("hs300_ret20", "沪深300 20日动量", "momentum", "pct_change(HS300, 20)"),
    ("spx_ret20", "标普500 20日动量", "momentum", "pct_change(SPX, 20)"),
    ("ndx_ret20", "纳斯达克100 20日动量", "momentum", "pct_change(NDX, 20)"),
    ("hsi_ret20", "恒生指数 20日动量", "momentum", "pct_change(HSI, 20)"),
    ("hs300_vol20", "沪深300 20日年化波动率", "volatility", "std(ret_HS300, 20) * sqrt(252)"),
    ("spx_vol20", "标普500 20日年化波动率", "volatility", "std(ret_SPX, 20) * sqrt(252)"),
    ("global_eq_dd60", "全球权益相对60日高点回撤", "volatility", "eq_index / roll_max(60) - 1"),
    ("gold_mom20", "COMEX黄金 20日动量", "momentum", "pct_change(Gold, 20)"),
    ("oil_mom20", "WTI原油 20日动量", "momentum", "pct_change(WTI, 20)"),
    ("copper_gold_mom20", "铜金比 20日变化 (增长晴雨表)", "spread", "pct_change(Copper / Gold, 20)"),
    ("dxy_mom20", "美元指数DXY 20日动量", "momentum", "pct_change(DXY, 20)"),
    ("us10y_chg20", "美债10Y收益率 20日变化", "spread", "diff(US10Y, 20)"),
    ("cn10y_chg20", "中债10Y收益率 20日变化", "spread", "diff(CN10Y, 20)"),
    ("cn_us_10y_spread", "中美10Y国债利差", "spread", "CN10Y - US10Y"),
    ("cn_us_spread_chg20", "中美10Y国债利差20日变化", "spread", "diff(CN10Y - US10Y, 20)"),
    ("cn_term_spread", "中国10Y-1Y期限利差", "spread", "CN10Y - CN1Y"),
    ("eq_bond_corr60", "股债60日滚动相关性", "correlation", "corr(ret_SPX, diff_US10Y, 60)"),
    ("cross_asset_disp20", "跨资产20日收益离散度", "correlation", "cross_sectional_std(ret20)"),
    ("macro_surprise_20d", "全球宏观预期差20日均值", "macro", "rolling_mean(norm_surprise, 20)"),
    ("news_sentiment_5d", "舆情综合情绪5日均值", "sentiment", "rolling_mean(news+x+wechat+report, 5)"),
    ("futures_turnover_ratio", "商品期货成交额趋势比", "macro", "turnover / rolling_mean(turnover, 60)"),
    ("derived_x_pc1", "脱敏指标集(X01-X31) 主成分PC1", "derived", "PCA_1(standardized X01..X31)"),
    ("derived_x_pc2", "脱敏指标集(X01-X31) 主成分PC2", "derived", "PCA_2(standardized X01..X31)"),
]

CORE_COLS = [
    "hs300_ret20", "spx_ret20", "ndx_ret20", "hsi_ret20",
    "hs300_vol20", "spx_vol20", "global_eq_dd60",
    "gold_mom20", "oil_mom20", "copper_gold_mom20",
    "dxy_mom20", "us10y_chg20", "cn10y_chg20",
    "cn_us_spread_chg20", "eq_bond_corr60", "cross_asset_disp20",
]


def _load_price_panel(conn) -> pd.DataFrame:
    df = pd.read_sql_query(
        "SELECT trade_date, asset_name, value FROM dwd_asset_price ORDER BY trade_date",
        conn,
    )
    panel = df.pivot_table(index="trade_date", columns="asset_name", values="value", aggfunc="last")
    panel.index = pd.to_datetime(panel.index)
    panel = panel.sort_index().ffill(limit=5)
    return panel


def _extract_derived_pca(conn, target_index: pd.DatetimeIndex) -> Tuple[pd.Series, pd.Series]:
    """Extract causal PC1 & PC2 from anonymized 指标集1 (X01..X31) sheets."""
    df = pd.read_sql_query(
        "SELECT trade_date, sheet_name || '_' || series_name AS col_id, value "
        "FROM dwd_derived_indicator WHERE sheet_name LIKE 'X%'",
        conn,
    )
    if df.empty:
        zeros = pd.Series(0.0, index=target_index)
        return zeros, zeros
    piv = df.pivot_table(index="trade_date", columns="col_id", values="value", aggfunc="last")
    piv.index = pd.to_datetime(piv.index)
    piv = piv.sort_index().reindex(target_index).ffill()
    # Keep series with >= 50% coverage and compute 20d standardized changes
    valid_cols = [c for c in piv.columns if piv[c].notna().mean() >= 0.4]
    if len(valid_cols) < 2:
        zeros = pd.Series(0.0, index=target_index)
        return zeros, zeros
    sub = piv[valid_cols].diff(20).replace([np.inf, -np.inf], np.nan).fillna(0.0)
    train_mask = sub.index < pd.Timestamp("2022-01-01")
    scaler = StandardScaler()
    X_tr = np.clip(scaler.fit_transform(sub.loc[train_mask]), -4.0, 4.0)
    X_all = np.clip(scaler.transform(sub), -4.0, 4.0)
    pca = PCA(n_components=2, random_state=42)
    pca.fit(X_tr)
    pcs = pca.transform(X_all)
    return pd.Series(pcs[:, 0], index=target_index), pd.Series(pcs[:, 1], index=target_index)


def build_feature_matrix(conn) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Build daily cross-asset + derived PCA + macro + sentiment feature DataFrame from 2005-01-01 onwards."""
    panel = _load_price_panel(conn)
    panel = panel.loc[panel.index >= "2004-06-01"].copy()

    def col_like(keyword: str) -> pd.Series:
        for c in panel.columns:
            if keyword in c:
                return panel[c]
        return pd.Series(np.nan, index=panel.index)

    hs300 = col_like("沪深300")
    spx = col_like("标普500")
    ndx = col_like("纳斯达克100")
    hsi = col_like("恒生指数")
    gold = col_like("COMEX黄金")
    oil = col_like("WTI原油")
    copper = col_like("COMEX铜")
    dxy = col_like("美元指数")
    us10y = col_like("美国10年期国债")
    cn10y = col_like("中国10年国债")
    cn1y = col_like("中国1年国债")

    feats = pd.DataFrame(index=panel.index)
    feats["hs300_ret20"] = hs300.pct_change(20, fill_method=None)
    feats["spx_ret20"] = spx.pct_change(20, fill_method=None)
    feats["ndx_ret20"] = ndx.pct_change(20, fill_method=None)
    feats["hsi_ret20"] = hsi.pct_change(20, fill_method=None)

    hs_r = hs300.pct_change(fill_method=None)
    spx_r = spx.pct_change(fill_method=None)
    feats["hs300_vol20"] = hs_r.rolling(20, min_periods=10).std() * np.sqrt(252.0)
    feats["spx_vol20"] = spx_r.rolling(20, min_periods=10).std() * np.sqrt(252.0)

    eq_blend = (hs300 / hs300.bfill().iloc[0] + spx / spx.bfill().iloc[0]) / 2.0
    feats["global_eq_dd60"] = eq_blend / eq_blend.rolling(60, min_periods=20).max() - 1.0

    feats["gold_mom20"] = gold.pct_change(20, fill_method=None)
    feats["oil_mom20"] = oil.pct_change(20, fill_method=None)
    cg_ratio = copper / gold.replace(0, np.nan)
    feats["copper_gold_mom20"] = cg_ratio.pct_change(20, fill_method=None)
    feats["dxy_mom20"] = dxy.pct_change(20, fill_method=None)

    feats["us10y_chg20"] = us10y.diff(20)
    feats["cn10y_chg20"] = cn10y.diff(20)
    feats["cn_us_10y_spread"] = cn10y - us10y
    feats["cn_us_spread_chg20"] = (cn10y - us10y).diff(20)
    feats["cn_term_spread"] = cn10y - cn1y
    feats["eq_bond_corr60"] = spx_r.rolling(60, min_periods=20).corr(us10y.diff())

    ret20_panel = panel[["沪深300", "标普500", "恒生指数", "COMEX黄金期货", "WTI原油", "美元指数DXY"]].pct_change(20, fill_method=None)
    feats["cross_asset_disp20"] = ret20_panel.std(axis=1)

    cal_df = pd.read_sql_query(
        "SELECT occur_date, AVG(CASE WHEN forecast_val IS NOT NULL AND ABS(forecast_val) > 1e-6 "
        "THEN (fact_val - forecast_val) / ABS(forecast_val) ELSE 0 END) AS surp "
        "FROM dwd_macro_calendar WHERE fact_val IS NOT NULL GROUP BY occur_date",
        conn,
    )
    if not cal_df.empty:
        cal_s = pd.Series(cal_df["surp"].to_numpy(), index=pd.to_datetime(cal_df["occur_date"])).clip(-2, 2)
        feats["macro_surprise_20d"] = cal_s.reindex(feats.index).fillna(0.0).rolling(20, min_periods=1).mean()
    else:
        feats["macro_surprise_20d"] = 0.0

    sent_df = pd.read_sql_query(
        "SELECT trade_date, AVG(avg_sentiment) AS avg_s FROM dws_sentiment_daily GROUP BY trade_date",
        conn,
    )
    if not sent_df.empty:
        sent_s = pd.Series(sent_df["avg_s"].to_numpy(), index=pd.to_datetime(sent_df["trade_date"]))
        feats["news_sentiment_5d"] = sent_s.reindex(feats.index).fillna(0.0).rolling(5, min_periods=1).mean()
    else:
        feats["news_sentiment_5d"] = 0.0

    fut_df = pd.read_sql_query(
        "SELECT trade_date, value FROM dwd_derived_indicator WHERE sheet_name = '商品期货日成交额' ORDER BY trade_date",
        conn,
    )
    if not fut_df.empty:
        fut_s = pd.Series(fut_df["value"].to_numpy(), index=pd.to_datetime(fut_df["trade_date"]))
        fut_aligned = fut_s.reindex(feats.index).ffill()
        ratio = fut_aligned / fut_aligned.rolling(60, min_periods=10).mean()
        feats["futures_turnover_ratio"] = ratio.fillna(1.0)
    else:
        feats["futures_turnover_ratio"] = 1.0

    # Strictly causal filling (NO bfill lookahead!)
    feats = feats.loc[feats.index >= "2005-01-01"].replace([np.inf, -np.inf], np.nan)
    feats = feats.ffill().fillna(0.0)

    # Derived X01-X31 PCA factors (strictly fitted on <2022)
    pc1, pc2 = _extract_derived_pca(conn, feats.index)
    feats["derived_x_pc1"] = pc1
    feats["derived_x_pc2"] = pc2

    return feats, panel.loc[feats.index]


def _order_regimes_economically(gmm: GaussianMixture, X_train: np.ndarray, feats_train: pd.DataFrame) -> Dict[int, int]:
    raw_labels = gmm.predict(X_train)
    stats = []
    for k in range(4):
        mask = raw_labels == k
        sub = feats_train.loc[mask]
        vol = float(sub["spx_vol20"].mean() + sub["hs300_vol20"].mean()) if not sub.empty else 0.0
        dd = float(sub["global_eq_dd60"].mean()) if not sub.empty else 0.0
        ret = float(sub["spx_ret20"].mean() + sub["hs300_ret20"].mean()) if not sub.empty else 0.0
        tight = float(sub["us10y_chg20"].mean() + sub["dxy_mom20"].mean() + sub["oil_mom20"].mean()) if not sub.empty else 0.0
        stats.append({"k": k, "vol": vol, "dd": dd, "ret": ret, "tight": tight})

    risk_off = max(stats, key=lambda x: x["vol"] - 2.0 * x["dd"])["k"]
    rem = [s for s in stats if s["k"] != risk_off]
    risk_on = max(rem, key=lambda x: x["ret"] - 0.5 * x["vol"])["k"]
    rem2 = [s for s in rem if s["k"] != risk_on]
    inflation = max(rem2, key=lambda x: x["tight"])["k"]
    range_k = [s["k"] for s in rem2 if s["k"] != inflation][0]
    return {risk_on: 0, range_k: 1, inflation: 2, risk_off: 3}


def _backtest_alert_rules(feats: pd.DataFrame, regime_ids: np.ndarray, panel: pd.DataFrame) -> List[Dict[str, Any]]:
    """Backtest historical precision/drawdown capture of key alert signals (bonus item)."""
    eq_idx = (panel["沪深300"] / panel["沪深300"].bfill().iloc[0] + panel["标普500"] / panel["标普500"].bfill().iloc[0]) / 2.0
    fwd_min_20 = eq_idx.shift(-1).rolling(20).min().shift(-19) / eq_idx - 1.0
    fwd_ret_20 = eq_idx.shift(-20) / eq_idx - 1.0
    reg_s = pd.Series(regime_ids, index=feats.index)

    test_specs = [
        ("R_REGIME_RISK_OFF", "Risk-Off 避险状态预警", reg_s == 3),
        ("R_VOL_SPIKE_HS300", "沪深300 波动率突破28%", feats["hs300_vol20"] > 0.28),
        ("R_VOL_SPIKE_SPX", "标普500 波动率突破25%", feats["spx_vol20"] > 0.25),
        ("R_GOLD_SAFE_HAVEN", "黄金20日避险急涨 (>8%)", feats["gold_mom20"] > 0.08),
    ]
    results = []
    for code, name, mask in test_specs:
        valid_m = mask & fwd_min_20.notna()
        triggers = int(valid_m.sum())
        if triggers == 0:
            results.append({"rule_code": code, "rule_name": name, "triggers": 0, "drawdown_hit_rate_pct": 0.0, "avg_fwd_20d_dd_pct": 0.0, "avg_fwd_20d_ret_pct": 0.0})
            continue
        # Hit = forward 20d max drawdown exceeds -3% (true stress environment)
        hit_rate = float((fwd_min_20.loc[valid_m] <= -0.03).mean() * 100.0)
        avg_dd = float(fwd_min_20.loc[valid_m].mean() * 100.0)
        avg_ret = float(fwd_ret_20.loc[valid_m].mean() * 100.0)
        results.append(
            {
                "rule_code": code,
                "rule_name": name,
                "triggers": triggers,
                "drawdown_hit_rate_pct": round(hit_rate, 1),
                "avg_fwd_20d_dd_pct": round(avg_dd, 2),
                "avg_fwd_20d_ret_pct": round(avg_ret, 2),
            }
        )
    return results


def simulate_what_if_regime(overrides: Dict[str, float], db_path: Path = DB_PATH) -> Dict[str, Any]:
    """Interactive Macro Stress-Test Simulator using stored canonical centroids & scaler."""
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT payload_json FROM ads_model_diagnostics WHERE diag_key = 'simulator_params'").fetchone()
    finally:
        conn.close()
    if not row:
        raise ValueError("模型参数尚未初始化，请先运行特征与状态建模流水线。")
    params = json.loads(row["payload_json"])
    cols = params["core_cols"]
    # Start from neutral historical mean so user stress-test sliders cleanly move the state without 2026 anchor bias
    base_vec = np.array(params["scaler_mean"], dtype=float)
    mean_v = np.array(params["scaler_mean"], dtype=float)
    scale_v = np.array(params["scaler_scale"], dtype=float)
    centroids = np.array(params["centroids"], dtype=float)  # shape (4, d)

    # Apply user stress-test overrides + coupled cross-market stress propagation
    applied = {}
    for i, c in enumerate(cols):
        if c in overrides and overrides[c] is not None:
            base_vec[i] = float(overrides[c])
            applied[c] = float(overrides[c])
    # Propagate equity shock coherently to coupled equity features so stress scenarios reflect real market covariance
    if "spx_vol20" in applied and "hs300_vol20" not in applied:
        base_vec[cols.index("hs300_vol20")] = applied["spx_vol20"] * 1.1
    if "hs300_ret20" in applied and "spx_ret20" not in applied:
        base_vec[cols.index("spx_ret20")] = applied["hs300_ret20"] * 0.85
        base_vec[cols.index("ndx_ret20")] = applied["hs300_ret20"] * 1.0
        base_vec[cols.index("global_eq_dd60")] = min(0.0, applied["hs300_ret20"] * 1.1)

    z_vec = np.clip((base_vec - mean_v) / np.where(scale_v > 1e-9, scale_v, 1.0), -4.0, 4.0)
    dists = np.linalg.norm(centroids - z_vec[None, :], axis=1)
    logits = -0.85 * (dists ** 2)
    logits -= logits.max()
    probs = np.exp(logits)
    probs = probs / probs.sum()
    pred_id = int(probs.argmax())

    # Probability-weighted dynamic asset allocation recommendation
    rec_alloc: Dict[str, float] = {}
    for asset in ALLOC_WEIGHTS[0].keys():
        rec_alloc[asset] = round(sum(float(probs[k]) * ALLOC_WEIGHTS[k][asset] for k in range(4)) * 100.0, 1)

    return {
        "predicted_regime_id": pred_id,
        "predicted_regime_label": REGIME_META[pred_id]["label"],
        "probabilities": {REGIME_META[k]["label"]: round(float(probs[k]) * 100.0, 2) for k in range(4)},
        "recommended_allocation_pct": rec_alloc,
        "applied_overrides": applied,
    }


def run_feature_and_regime_pipeline(db_path: Path = DB_PATH) -> Dict[str, Any]:
    t0 = time.perf_counter()
    conn = get_connection(db_path)
    try:
        feats, panel = build_feature_matrix(conn)
    finally:
        conn.close()

    split_date = pd.Timestamp("2022-01-01")
    train_mask = feats.index < split_date
    test_mask = feats.index >= split_date

    scaler = StandardScaler()
    X_train = np.clip(scaler.fit_transform(feats.loc[train_mask, CORE_COLS]), -4.0, 4.0)
    X_test = np.clip(scaler.transform(feats.loc[test_mask, CORE_COLS]), -4.0, 4.0)
    X_all = np.vstack([X_train, X_test])

    # 1. PCA Variance Analysis
    pca = PCA(n_components=6, random_state=42)
    pca.fit(X_train)
    pca_payload = {
        "components": [f"PC{i+1}" for i in range(6)],
        "explained_variance_ratio": [round(float(x), 4) for x in pca.explained_variance_ratio_],
        "cumulative_variance": [round(float(x), 4) for x in np.cumsum(pca.explained_variance_ratio_)],
        "top_loadings": [
            {
                "component": f"PC{i+1}",
                "features": sorted(
                    [{"feature": c, "loading": round(float(v), 4)} for c, v in zip(CORE_COLS, pca.components_[i])],
                    key=lambda item: abs(item["loading"]),
                    reverse=True,
                )[:5],
            }
            for i in range(3)
        ],
    }

    # 2. Unsupervised GMM + Causal Markov Smoothing (reg_covar=1e-3 for robust 4-state separation)
    gmm = GaussianMixture(n_components=4, covariance_type="full", reg_covar=1e-3, n_init=10, random_state=42)
    gmm.fit(X_train)
    mapping = _order_regimes_economically(gmm, X_train, feats.loc[train_mask])

    raw_probs = gmm.predict_proba(X_all)
    ordered_probs = np.zeros_like(raw_probs)
    ordered_centroids = np.zeros((4, len(CORE_COLS)))
    for raw_k, canon_k in mapping.items():
        ordered_probs[:, canon_k] = raw_probs[:, raw_k]
        ordered_centroids[canon_k] = gmm.means_[raw_k]

    smooth_probs = np.zeros_like(ordered_probs)
    alpha = 0.25
    smooth_probs[0] = ordered_probs[0]
    for i in range(1, len(ordered_probs)):
        smooth_probs[i] = alpha * ordered_probs[i] + (1.0 - alpha) * smooth_probs[i - 1]
    smooth_probs = smooth_probs / smooth_probs.sum(axis=1, keepdims=True)
    regime_ids = smooth_probs.argmax(axis=1)
    confidences = smooth_probs.max(axis=1)

    # 3. Overfitting Diagnostics via LightGBM Surrogate Classifier
    y_train = regime_ids[: train_mask.sum()]
    y_test = regime_ids[train_mask.sum() :]
    if lgb is not None:
        clf = lgb.LGBMClassifier(
            n_estimators=120, max_depth=4, learning_rate=0.05,
            subsample=0.8, colsample_bytree=0.8, random_state=42, verbose=-1,
        )
    else:
        clf = GradientBoostingClassifier(
            n_estimators=120, max_depth=4, learning_rate=0.05,
            subsample=0.8, random_state=42,
        )
    clf.fit(feats.loc[train_mask], y_train)
    train_acc = float(accuracy_score(y_train, clf.predict(feats.loc[train_mask])))
    test_acc = float(accuracy_score(y_test, clf.predict(feats.loc[test_mask])))
    sil_train = float(silhouette_score(X_train[::3], y_train[::3]))
    sil_test = float(silhouette_score(X_test, y_test))

    imp_raw = clf.feature_importances_.astype(float)
    imp_norm = imp_raw / max(imp_raw.sum(), 1.0)
    importance_map = {col: round(float(val), 6) for col, val in zip(feats.columns, imp_norm)}

    # 4. Markov Transition Matrix & Multi-Horizon Forward Forecast (T+5d, T+20d)
    trans = np.zeros((4, 4), dtype=float)
    for a, b in zip(regime_ids[:-1], regime_ids[1:]):
        trans[a, b] += 1.0
    trans_prob = np.divide(trans, trans.sum(axis=1, keepdims=True), out=np.zeros_like(trans), where=trans.sum(axis=1, keepdims=True) > 0)

    curr_p = smooth_probs[-1]
    p_t5 = curr_p @ np.linalg.matrix_power(trans_prob, 5)
    p_t20 = curr_p @ np.linalg.matrix_power(trans_prob, 20)
    markov_forecast = {
        "labels": [REGIME_META[k]["label"] for k in range(4)],
        "t0": [round(float(x) * 100.0, 2) for x in curr_p],
        "t5": [round(float(x) * 100.0, 2) for x in p_t5],
        "t20": [round(float(x) * 100.0, 2) for x in p_t20],
    }

    ret_df = pd.DataFrame(
        {
            "沪深300": panel["沪深300"].pct_change(fill_method=None),
            "标普500": panel["标普500"].pct_change(fill_method=None),
            "COMEX黄金": panel["COMEX黄金期货"].pct_change(fill_method=None),
            "WTI原油": panel["WTI原油"].pct_change(fill_method=None),
            "中债10Y": -panel["中国10年国债收益率"].diff() * 0.08,
            "美债10Y": -panel["美国10年期国债收益率"].diff() * 0.08,
        },
        index=feats.index,
    ).replace([np.inf, -np.inf], np.nan).fillna(0.0).clip(-0.15, 0.15)  # Winsorize negative-oil 2020-04-20 outlier

    regime_profiles = []
    for k in range(4):
        m = regime_ids == k
        sub_r = ret_df.loc[m]
        regime_profiles.append(
            {
                "regime_id": k,
                "label": REGIME_META[k]["label"],
                "color": REGIME_META[k]["color"],
                "desc": REGIME_META[k]["desc"],
                "days": int(m.sum()),
                "pct": round(100.0 * float(m.mean()), 2),
                "ann_returns": {col: round(float(sub_r[col].mean() * 252.0 * 100.0), 2) for col in ret_df.columns},
                "win_rates_pct": {
                    col: round(float((sub_r[col] > 0).sum() / max(int((sub_r[col] != 0).sum()), 1) * 100.0), 1)
                    for col in ret_df.columns
                },
                "avg_spx_vol": round(float(feats.loc[m, "spx_vol20"].mean() * 100.0), 2),
                "avg_hs300_vol": round(float(feats.loc[m, "hs300_vol20"].mean() * 100.0), 2),
            }
        )

    # 5. Historical Event Verification
    regime_series = pd.Series(regime_ids, index=feats.index)
    event_checks = []
    for ev in HISTORICAL_EVENTS:
        sub = regime_series.loc[ev["start"] : ev["end"]]
        if sub.empty:
            continue
        dom_id = int(sub.mode().iloc[0])
        event_checks.append(
            {
                "event": ev["name"],
                "period": f"{ev['start']} ~ {ev['end']}",
                "expected": ev["expected"],
                "detected_regime": REGIME_META[dom_id]["label"],
                "risk_off_or_tight_pct": round(100.0 * float(sub.isin([2, 3]).mean()), 1),
                "risk_on_pct": round(100.0 * float((sub == 0).mean()), 1),
            }
        )

    # 6. Dynamic Regime-Driven Asset Allocation Backtest (with 10bps transaction cost & OOS metrics)
    prev_regime = pd.Series(regime_ids, index=feats.index).shift(1).fillna(1).astype(int)
    strat_ret = np.zeros(len(feats))
    bench_ret = (0.30 * ret_df["沪深300"] + 0.30 * ret_df["标普500"] + 0.20 * ret_df["中债10Y"] + 0.20 * ret_df["美债10Y"]).to_numpy()
    prev_w = ALLOC_WEIGHTS[1]
    total_turnover = 0.0
    tc_rate = 0.0010  # 10 bps per one-way unit turnover
    for i, r_id in enumerate(prev_regime):
        w = ALLOC_WEIGHTS[int(r_id)]
        turnover = 0.5 * sum(abs(w[a] - prev_w[a]) for a in w)
        total_turnover += turnover
        strat_ret[i] = sum(w[a] * ret_df[a].iloc[i] for a in w) - turnover * tc_rate
        prev_w = w

    strat_nav = pd.Series((1.0 + strat_ret).cumprod(), index=feats.index)
    bench_nav = pd.Series((1.0 + bench_ret).cumprod(), index=feats.index)
    oos_idx = feats.index >= split_date
    oos_strat_nav = pd.Series((1.0 + strat_ret[oos_idx]).cumprod(), index=feats.index[oos_idx])
    oos_bench_nav = pd.Series((1.0 + bench_ret[oos_idx]).cumprod(), index=feats.index[oos_idx])

    def _perf(r_arr: np.ndarray, nav: pd.Series) -> Dict[str, float]:
        ann_ret = float((nav.iloc[-1] ** (252.0 / len(nav)) - 1.0) * 100.0)
        ann_vol = float(np.std(r_arr) * np.sqrt(252.0) * 100.0)
        sharpe = round(ann_ret / max(ann_vol, 1e-6), 3)
        mdd = float(((nav / nav.cummax()) - 1.0).min() * 100.0)
        return {"ann_return_pct": round(ann_ret, 2), "ann_vol_pct": round(ann_vol, 2), "sharpe": sharpe, "max_drawdown_pct": round(mdd, 2)}

    strat_dd = (strat_nav / strat_nav.cummax() - 1.0) * 100.0
    bench_dd = (bench_nav / bench_nav.cummax() - 1.0) * 100.0
    nav_weekly = pd.DataFrame({
        "strategy": strat_nav, "benchmark": bench_nav,
        "strategy_dd": strat_dd, "benchmark_dd": bench_dd,
    }).resample("W-FRI").last().dropna()
    backtest_payload = {
        "strategy_metrics": _perf(strat_ret, strat_nav),
        "benchmark_metrics": _perf(bench_ret, bench_nav),
        "oos_strategy_metrics": _perf(strat_ret[oos_idx], oos_strat_nav),
        "oos_benchmark_metrics": _perf(bench_ret[oos_idx], oos_bench_nav),
        "annual_turnover": round(total_turnover / (len(feats) / 252.0), 2),
        "tc_bps": 10,
        "ratio_method": "Legacy geometric annual return / annual volatility; see /api/v1/regimes/macro for excess Sharpe",
        "dates": [d.strftime("%Y-%m-%d") for d in nav_weekly.index],
        "strategy_nav": [round(float(x), 4) for x in nav_weekly["strategy"]],
        "benchmark_nav": [round(float(x), 4) for x in nav_weekly["benchmark"]],
        "strategy_dd": [round(float(x), 2) for x in nav_weekly["strategy_dd"]],
        "benchmark_dd": [round(float(x), 2) for x in nav_weekly["benchmark_dd"]],
    }

    # 7. Cross-Asset Correlation Matrix (Latest 252d + Regime-Conditional Correlation Shift!)
    corr_assets = ["沪深300", "标普500", "纳斯达克100", "恒生指数", "COMEX黄金期货", "WTI原油", "美元指数DXY", "中国10年国债收益率", "美国10年期国债收益率"]
    avail = [a for a in corr_assets if a in panel.columns]
    ret_all_corr = panel[avail].pct_change(fill_method=None)
    corr_mat = ret_all_corr.tail(252).corr().fillna(0.0)
    by_regime_corr: Dict[str, List[List[float]]] = {
        "latest_252d": [[round(float(corr_mat.loc[r, c]), 3) for c in avail] for r in avail]
    }
    for k in range(4):
        m_k = regime_ids == k
        cm_k = ret_all_corr.loc[m_k].corr().fillna(0.0) if m_k.sum() >= 30 else corr_mat
        by_regime_corr[f"regime_{k}"] = [[round(float(cm_k.loc[r, c]), 3) for c in avail] for r in avail]
    corr_payload = {
        "assets": avail,
        "matrix": by_regime_corr["latest_252d"],
        "by_regime": by_regime_corr,
    }
    alert_backtest = _backtest_alert_rules(feats, regime_ids, panel)

    # 7.1 Multi-Model Out-of-Sample Benchmark (2022-2026) — ALL models net of 10bps transaction cost!
    def _eval_regime_model(name: str, r_ids: np.ndarray, note: str = "") -> Dict[str, Any]:
        # Full-sample net drawdown & Sharpe (2005-2026)
        r_full = pd.Series(r_ids, index=feats.index)
        prev_full = r_full.shift(1).fillna(1).astype(int)
        f_ret = np.zeros(len(prev_full))
        pw_f = ALLOC_WEIGHTS[1]
        for i in range(len(prev_full)):
            w = ALLOC_WEIGHTS[int(prev_full.iloc[i])]
            to = 0.5 * sum(abs(w[a] - pw_f[a]) for a in w)
            f_ret[i] = sum(w[a] * ret_df[a].iloc[i] for a in w) - to * 0.0010
            pw_f = w
        f_nav = pd.Series((1.0 + f_ret).cumprod(), index=feats.index)
        fm = _perf(f_ret, f_nav)

        te_mask = feats.index >= split_date
        r_te = pd.Series(r_ids[te_mask], index=feats.index[te_mask])
        prev_r = r_te.shift(1).fillna(1).astype(int)
        sub_ret_df = ret_df.loc[te_mask]
        s_ret = np.zeros(len(prev_r))
        prev_w = ALLOC_WEIGHTS[1]
        for i in range(len(prev_r)):
            w = ALLOC_WEIGHTS[int(prev_r.iloc[i])]
            to = 0.5 * sum(abs(w[a] - prev_w[a]) for a in w)
            s_ret[i] = sum(w[a] * sub_ret_df[a].iloc[i] for a in w) - to * 0.0010
            prev_w = w
        nav = pd.Series((1.0 + s_ret).cumprod(), index=r_te.index)
        m = _perf(s_ret, nav)
        flips = int((r_te.diff().fillna(0) != 0).sum())
        avg_hold = round(len(r_te) / max(flips, 1), 1)
        calmar = round(m["ann_return_pct"] / max(abs(m["max_drawdown_pct"]), 1e-6), 3)
        return {
            "model": name,
            "full_sharpe": fm["sharpe"],
            "full_max_dd_pct": fm["max_drawdown_pct"],
            "oos_ann_return_pct": m["ann_return_pct"],
            "oos_sharpe": m["sharpe"],
            "oos_max_dd_pct": m["max_drawdown_pct"],
            "oos_calmar": calmar,
            "regime_flips": flips,
            "avg_holding_days": avg_hold,
            "note": note,
        }

    km = KMeans(n_clusters=4, n_init=10, random_state=42).fit(X_train)
    km_raw = km.predict(X_all)
    # Map K-Means clusters by volatility stress
    km_vols = {k: float(feats.loc[train_mask].loc[km_raw[: train_mask.sum()] == k, "spx_vol20"].mean()) for k in range(4)}
    km_sorted = [k for k, _ in sorted(km_vols.items(), key=lambda kv: kv[1])]
    km_map = {km_sorted[0]: 0, km_sorted[1]: 1, km_sorted[2]: 2, km_sorted[3]: 3}
    km_ids = np.array([km_map[x] for x in km_raw])

    # Statistical Jump Model (Bemporad 2018 / Nystrup 2020) - strictly fitted on train, causal online inference
    jm = StatisticalJumpModel(n_states=4, jump_penalty=18.0, max_iter=15, random_state=42).fit(X_train)
    jm_raw = jm.predict_causal(X_all)
    jm_vols = {k: float(feats.loc[train_mask].loc[jm_raw[: train_mask.sum()] == k, "spx_vol20"].mean()) if np.any(jm_raw[: train_mask.sum()] == k) else 0.0 for k in range(4)}
    jm_sorted = [k for k, _ in sorted(jm_vols.items(), key=lambda kv: kv[1])]
    jm_map = {jm_sorted[0]: 0, jm_sorted[1]: 1, jm_sorted[2]: 2, jm_sorted[3]: 3}
    jm_ids = np.array([jm_map[x] for x in jm_raw])

    # Rule-based volatility/trend baseline
    rule_ids = np.where(
        feats["spx_vol20"] > 0.25, 3,
        np.where(feats["us10y_chg20"] > 0.25, 2, np.where(feats["spx_ret20"] > 0.02, 0, 1))
    )
    model_comparison = [
        _eval_regime_model("GMM + 因果马尔可夫平滑 (本平台主模型)", regime_ids, "跨资产聚类画像 · 固定先验配置"),
        _eval_regime_model("Statistical Jump Model (顶刊跳跃惩罚模型 λ=18)", jm_ids, "极低换手 · 长周期持有稳定度最高"),
        _eval_regime_model("K-Means 无监督聚类 (k=4)", km_ids, "无概率置信度 · 抗噪能力较弱"),
        _eval_regime_model("规则阈值基准 (波动率+利率+趋势)", rule_ids, "阈值策略回测 · 交易成本随换手计入"),
    ]
    structural_breakpoints = detect_structural_breakpoints(
        [d.strftime("%Y-%m-%d") for d in feats.index],
        feats["spx_vol20"].to_numpy(),
        n_bkps=6,
    )

    # 7.2 Explainable Attribution for Latest Trading Day ("为什么今天是当前状态？")
    feat_name_map = {c: n for c, n, _, _ in FEATURE_REGISTRY}
    latest_z = X_all[-1]
    latest_rid = int(regime_ids[-1])
    centroid_diff = ordered_centroids[latest_rid] - ordered_centroids.mean(axis=0)
    contrib = latest_z * centroid_diff
    top_drivers = sorted(
        [
            {
                "feature_code": CORE_COLS[i],
                "feature_name": feat_name_map.get(CORE_COLS[i], CORE_COLS[i]),
                "raw_value": round(float(feats[CORE_COLS[i]].iloc[-1]), 4),
                "zscore": round(float(latest_z[i]), 2),
                "contribution": round(float(contrib[i]), 3),
                "direction": "推升当前状态" if contrib[i] >= 0 else "反向缓冲",
            }
            for i in range(len(CORE_COLS))
        ],
        key=lambda x: abs(x["contribution"]),
        reverse=True,
    )[:6]
    explainability = {
        "trade_date": feats.index[-1].strftime("%Y-%m-%d"),
        "regime_id": latest_rid,
        "regime_label": REGIME_META[latest_rid]["label"],
        "confidence": round(float(confidences[-1]), 4),
        "confidence_methodology": "GMM 4状态后验概率经因果指数平滑（α=0.25）后的最大类后验概率，反映模型归属置信度而非监督分类准确率。",
        "summary_cn": (
            f"最近一期历史数据截至 {feats.index[-1].strftime('%Y-%m-%d')}，模型判定处于【{REGIME_META[latest_rid]['label']}】"
            f"（平滑后验概率 {round(float(confidences[-1])*100,1)}%），核心驱动因子为："
            + "、".join(f"{d['feature_name']}({d['zscore']:+.2f}σ)" for d in top_drivers[:3])
            + "。"
        ),
        "drivers": top_drivers,
    }

    # 7.3 Concrete Historical Regime Transition Case Studies (strictly sustained episodes >= 15 trading days!)
    transition_cases: List[Dict[str, Any]] = []
    change_positions = [i for i in range(1, len(regime_ids)) if regime_ids[i] != regime_ids[i - 1]]

    def _episode_duration(p: int) -> int:
        rid = int(regime_ids[p])
        end_p = p
        while end_p + 1 < len(regime_ids) and int(regime_ids[end_p + 1]) == rid:
            end_p += 1
        return end_p - p + 1

    sustained_positions = [p for p in change_positions if _episode_duration(p) >= 15]
    selected_indices: List[int] = []
    for target_year, target_rid in [(2020, 3), (2022, 2)]:
        for pos in sustained_positions:
            if feats.index[pos].year == target_year and int(regime_ids[pos]) == target_rid:
                selected_indices.append(pos)
                break
    for pos in reversed(sustained_positions):
        if pos not in selected_indices and pos < len(regime_ids) - 15:
            selected_indices.append(pos)
            break

    # 7.4 Monthly Regime Probability Heatmap (4 states × Year-Month, 2016–2026)
    hm_df = pd.DataFrame(smooth_probs, index=feats.index, columns=["r0", "r1", "r2", "r3"]).loc["2016-01-01":].resample("ME").mean()
    regime_heatmap = {
        "months": [d.strftime("%Y-%m") for d in hm_df.index],
        "states": [REGIME_META[k]["label"] for k in range(4)],
        "values": [
            [m_idx, s_idx, round(float(hm_df.iloc[m_idx, s_idx]) * 100.0, 1)]
            for m_idx in range(len(hm_df))
            for s_idx in range(4)
        ],
    }

    for pos in selected_indices:
        prev_rid = int(regime_ids[pos - 1])
        new_rid = int(regime_ids[pos])
        # Compute duration of this regime episode
        end_pos = pos
        while end_pos + 1 < len(regime_ids) and regime_ids[end_pos + 1] == new_rid:
            end_pos += 1
        duration_days = end_pos - pos + 1

        # Top-3 trigger drivers on switch date
        z_day = X_all[pos]
        cdiff = ordered_centroids[new_rid] - ordered_centroids.mean(axis=0)
        day_drivers = sorted(
            [
                f"{feat_name_map.get(CORE_COLS[j], CORE_COLS[j])} ({z_day[j]:+.2f}σ)"
                for j in range(len(CORE_COLS))
            ],
            key=lambda s: abs(float(s.split("(")[-1].replace("σ)", ""))),
            reverse=True,
        )[:3]

        # Subsequent 20-trading-day & episode asset performance
        fwd_end = min(pos + 20, len(feats) - 1)
        fwd_perf = {}
        for asset_col in ["沪深300", "标普500", "COMEX黄金", "美债10Y"]:
            cum_r = float((1.0 + ret_df[asset_col].iloc[pos : fwd_end + 1]).prod() - 1.0) * 100.0
            fwd_perf[asset_col] = round(cum_r, 2)

        transition_cases.append(
            {
                "switch_date": feats.index[pos].strftime("%Y-%m-%d"),
                "from_regime": REGIME_META[prev_rid]["label"],
                "to_regime": REGIME_META[new_rid]["label"],
                "duration_days": int(duration_days),
                "triggers": day_drivers,
                "fwd_20d_returns_pct": fwd_perf,
            }
        )

    # 8. Persist to warehouse
    z_feats = (feats - feats.loc[train_mask].mean()) / feats.loc[train_mask].std().replace(0, 1.0)
    with db_cursor(db_path) as cur:
        cur.execute("DELETE FROM meta_feature")
        cur.executemany(
            "INSERT INTO meta_feature (feature_code, feature_name, feature_group, formula_desc, importance_score) VALUES (?, ?, ?, ?, ?)",
            [(code, name, grp, formula, importance_map.get(code, 0.0)) for code, name, grp, formula in FEATURE_REGISTRY],
        )

        recent_feats = feats.tail(1500)
        recent_z = z_feats.tail(1500)
        cur.execute("DELETE FROM dws_daily_features")
        feat_rows = [
            (dt_idx.strftime("%Y-%m-%d"), col, round(float(recent_feats.loc[dt_idx, col]), 6), round(float(recent_z.loc[dt_idx, col]), 4))
            for dt_idx in recent_feats.index
            for col in recent_feats.columns
        ]
        cur.executemany(
            "INSERT OR REPLACE INTO dws_daily_features (trade_date, feature_code, feature_value, zscore_value) VALUES (?, ?, ?, ?)",
            feat_rows,
        )

        cur.execute("DELETE FROM ads_market_regime")
        regime_rows = [
            (
                dt_idx.strftime("%Y-%m-%d"),
                int(regime_ids[i]),
                REGIME_META[int(regime_ids[i])]["label"],
                round(float(smooth_probs[i, 0]), 4),
                round(float(smooth_probs[i, 1]), 4),
                round(float(smooth_probs[i, 2]), 4),
                round(float(smooth_probs[i, 3]), 4),
                round(float(confidences[i]), 4),
                "train" if dt_idx < split_date else "test",
                "v1.1",
            )
            for i, dt_idx in enumerate(feats.index)
        ]
        cur.executemany(
            """
            INSERT OR REPLACE INTO ads_market_regime
            (trade_date, regime_id, regime_label, prob_r0, prob_r1, prob_r2, prob_r3, confidence, dataset_split, model_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            regime_rows,
        )

        diagnostics = {
            "pca": pca_payload,
            "correlation": corr_payload,
            "profiles": regime_profiles,
            "transition_matrix": [[round(float(v), 4) for v in row] for row in trans_prob],
            "markov_forecast": markov_forecast,
            "event_verification": event_checks,
            "backtest": backtest_payload,
            "alert_backtest": alert_backtest,
            "model_comparison": model_comparison,
            "structural_breakpoints": structural_breakpoints,
            "explainability": explainability,
            "transition_cases": transition_cases,
            "regime_heatmap": regime_heatmap,
            "simulator_params": {
                "core_cols": CORE_COLS,
                "latest_raw": [round(float(feats[c].iloc[-1]), 6) for c in CORE_COLS],
                "scaler_mean": [round(float(x), 6) for x in scaler.mean_],
                "scaler_scale": [round(float(x), 6) for x in scaler.scale_],
                "centroids": [[round(float(v), 6) for v in row] for row in ordered_centroids],
            },
            "validation": {
                "split_date": "2022-01-01",
                "train_samples": int(train_mask.sum()),
                "test_samples": int(test_mask.sum()),
                "surrogate_train_accuracy": round(train_acc, 4),
                "surrogate_test_accuracy": round(test_acc, 4),
                "overfit_gap": round(train_acc - test_acc, 4),
                "silhouette_train": round(sil_train, 4),
                "silhouette_test": round(sil_test, 4),
            },
        }
        for k, v in diagnostics.items():
            cur.execute("INSERT OR REPLACE INTO ads_model_diagnostics (diag_key, payload_json) VALUES (?, ?)", (k, json.dumps(v, ensure_ascii=False)))

    from pipeline.quadrant_state import DEFAULT, rebuild
    quadrant = rebuild(db_path)
    alert_summary = evaluate_alert_rules(db_path=db_path)
    out = {
        "rows_modeled": len(feats),
        "features_count": len(FEATURE_REGISTRY),
        "latest_date": feats.index[-1].strftime("%Y-%m-%d"),
        "latest_gmm": REGIME_META[int(regime_ids[-1])]["label"],
        "latest_regime": quadrant["latest"]["regime_label"] if DEFAULT=="2x2" else REGIME_META[int(regime_ids[-1])]["label"],
        "active_model":DEFAULT, "quadrant_backtest":quadrant["backtest"],
        "legacy_metric_note":"backtest_sharpe / benchmark_sharpe are the original GMM and benchmark return-to-volatility ratios",
        "validation": diagnostics["validation"],
        "backtest_sharpe": backtest_payload["strategy_metrics"]["sharpe"],
        "benchmark_sharpe": backtest_payload["benchmark_metrics"]["sharpe"],
        "alert_backtest": alert_backtest,
        "alerts_generated": alert_summary["generated"],
        "elapsed_sec": round(time.perf_counter() - t0, 2),
    }
    print("[MODEL v1.1]", json.dumps(out, ensure_ascii=False))
    return out


def evaluate_alert_rules(db_path: Path = DB_PATH, only_rule: str | None = None) -> Dict[str, Any]:
    with db_cursor(db_path) as cur:
        rules = cur.execute("SELECT * FROM alert_rule WHERE enabled = 1 AND is_deleted = 0 AND (? IS NULL OR rule_code=?)",(only_rule,only_rule)).fetchall()
        regimes = cur.execute(
            "SELECT trade_date, regime_id, regime_label, confidence FROM ads_market_regime ORDER BY trade_date DESC LIMIT 120"
        ).fetchall()
        feats = cur.execute(
            "SELECT trade_date, feature_code, feature_value FROM dws_daily_features "
            "WHERE trade_date >= (SELECT MIN(trade_date) FROM (SELECT trade_date FROM ads_market_regime ORDER BY trade_date DESC LIMIT 120))"
        ).fetchall()

        feat_by_date: Dict[str, Dict[str, float]] = {}
        for r in feats:
            feat_by_date.setdefault(r["trade_date"], {})[r["feature_code"]] = float(r["feature_value"])

        quad = {r["trade_date"]:r for r in cur.execute("SELECT trade_date,regime_id,regime_label FROM ads_quadrant_daily ORDER BY trade_date DESC LIMIT 120")}
        # Keep acknowledged events and stable event ids across re-evaluations.
        existing={(r[0],r[1]) for r in cur.execute("SELECT rule_code,trade_date FROM alert_event WHERE rule_code IN (SELECT rule_code FROM alert_rule)")}
        events_to_insert = []
        for reg in regimes:
            dt = reg["trade_date"]
            metrics = dict(feat_by_date.get(dt, {}))
            metrics["regime_id"] = float(reg["regime_id"])
            if dt in quad:
                metrics["quadrant_id"] = float(quad[dt]["regime_id"])
            metrics["confidence"] = float(reg["confidence"])

            for rule in rules:
                cond = json.loads(rule["condition_json"])
                m_key, op, thr = cond.get("metric"), cond.get("op"), float(cond.get("threshold", 0))
                if m_key not in metrics:
                    continue
                val = metrics[m_key]
                hit = (
                    (op == ">" and val > thr) or (op == "<" and val < thr)
                    or (op == ">=" and val >= thr) or (op == "<=" and val <= thr)
                    or (op == "==" and abs(val - thr) < 1e-9)
                )
                if hit and (rule["rule_code"],dt) not in existing:
                    events_to_insert.append(
                        (
                            rule["rule_code"], dt, rule["severity"], f"{rule['rule_name']} ({dt})",
                            json.dumps({"metric": m_key, "value": round(val, 4), "threshold": thr, "regime_label": quad[dt]["regime_label"] if m_key=="quadrant_id" else reg["regime_label"],"model":"2x2" if m_key=="quadrant_id" else "gmm"}, ensure_ascii=False),
                        )
                    )
        cur.executemany(
            "INSERT INTO alert_event (rule_code, trade_date, severity, title, detail_json) VALUES (?, ?, ?, ?, ?)",
            events_to_insert,
        )
    latest_event = None
    if events_to_insert:
        top = max(events_to_insert, key=lambda x: x[1])
        d_obj = json.loads(top[4])
        latest_event = {
            "rule_code": top[0],
            "trade_date": top[1],
            "severity": top[2],
            "title": top[3],
            "summary": f"{d_obj.get('metric')}={d_obj.get('value')} (阈值 {d_obj.get('threshold')}, 状态: {d_obj.get('regime_label')})",
        }
    return {"generated": len(events_to_insert), "latest_event": latest_event}


if __name__ == "__main__":
    run_feature_and_regime_pipeline()

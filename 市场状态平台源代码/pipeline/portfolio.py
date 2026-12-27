"""Common valuation and self-financing allocation conventions for batch and API."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

DAYS_PER_YEAR = 365.2425
SPLIT = pd.Timestamp("2022-01-01")
VERSION = "2026.12-holiday-v2"
ASSETS = ("沪深300", "标普500", "COMEX黄金", "中债10Y", "美债10Y")
QUOTES = ("沪深300", "标普500", "COMEX黄金期货", "中国10年国债收益率", "美国10年期国债收益率")
BENCH = np.array([.30, .30, 0., .20, .20])
CALENDAR_NOTE = "按项目日估值，年化按实际日历时长，五项均有报价的工作日收盘信号用于下一期，休市持仓随市值变动"


def years(index):
    """Inclusive daily series. The first return covers one day from the previous close."""
    if not len(index) or not index.is_monotonic_increasing or not index.is_unique:
        raise ValueError("Expected unique, increasing project dates")
    return ((index[-1] - index[0]).days + 1) / DAYS_PER_YEAR


def frequency(index):
    return len(index) / years(index)


def realized_vol(returns, window=20):
    """Scale volatility by the observed density of each trailing window, without future dates."""
    values = returns.rolling(window, min_periods=10)
    dates = returns.index.to_series()
    days = (dates - dates.shift(window)).dt.days
    days = days.fillna((dates - dates.iloc[0]).dt.days + 1)
    return values.std() * np.sqrt(values.count() * DAYS_PER_YEAR / days)


def joint_closes(conn, index):
    # Only raw observations can authorize a rebalance, never carried marks.
    rows = conn.execute(
        "SELECT trade_date FROM dwd_asset_price WHERE asset_name IN (?,?,?,?,?) "
        "AND value IS NOT NULL GROUP BY trade_date HAVING COUNT(DISTINCT asset_name)=5",
        QUOTES,
    )
    dates = pd.to_datetime([r[0] for r in rows])
    return pd.Series(index.isin(dates) & (index.dayofweek < 5), index=index)


def asset_returns(prices):
    """Forward carry for valuation only. A reopening quote earns the entire close-to-close move."""
    p = prices.loc[:, list(QUOTES)].ffill()
    change = p.iloc[:, :3].pct_change(fill_method=None)
    bonds = -.08 * p.iloc[:, 3:].diff()  # 8-year duration proxy, yield quoted in percentage points
    frame = pd.concat([change, bonds], axis=1)
    frame.columns = ASSETS
    if np.isinf(frame.to_numpy()).any() or (frame <= -1).any().any():
        raise ValueError("Invalid portfolio quote, inspect raw marks before modeling")
    return frame.fillna(0.0)


def drawdown(nav):
    # Include opening capital even when the first return of an OOS slice is negative.
    return nav / np.maximum(1.0, np.maximum.accumulate(np.asarray(nav))) - 1.0


def metrics(returns, nav):
    r = np.asarray(returns)
    scale = frequency(nav.index)
    ann = float(np.expm1(np.log1p(r).sum() / years(nav.index)) * 100)
    vol = float(np.std(r) * np.sqrt(scale) * 100)
    ratio = round(ann / vol, 3) if vol > 1e-9 else 0.0
    return {
        "ann_return_pct": round(ann, 2), "ann_vol_pct": round(vol, 2),
        "sharpe": ratio, "return_vol_ratio": ratio,
        "max_drawdown_pct": round(float(drawdown(nav).min()) * 100, 2),
        "terminal_nav": round(float(nav.iloc[-1]), 6),
        "calendar_days": int((nav.index[-1] - nav.index[0]).days + 1),
        "observations": len(r),
    }


@dataclass(frozen=True)
class Account:
    net: np.ndarray
    turnover: np.ndarray
    exposure: np.ndarray


def simulate(returns, targets, tradable, tc_bps=10.0, initial=BENCH):
    """Apply close t targets from t+1. Mark holdings on every row, trade only on joint closes.

    Segment wealth is valued relative to the last eligible close. Holdings drift when
    markets are shut. A trade pays half-L1 turnover relative to pre-trade holdings.
    Both strategy and benchmark use the same rules and fees. No terminal rebalance.
    """
    r = np.asarray(returns, dtype=float)
    n = len(r)
    weights = np.broadcast_to(np.asarray(targets, dtype=float), r.shape)
    ok = np.asarray(tradable, dtype=bool)
    if r.shape != (n, 5) or ok.shape != (n,) or not n:
        raise ValueError("Mismatched portfolio calendar")
    if not np.isfinite(r).all() or (r <= -1).any():
        raise ValueError("Invalid asset return")
    if not np.isfinite(weights).all() or (weights < 0).any() or not np.allclose(weights.sum(axis=1), 1.0):
        raise ValueError("Targets must be non-negative and fully invested")
    # Prefix 0 is the initial portfolio. For interval i the newest usable close is i-1.
    starts = np.maximum.accumulate(np.r_[0, np.where(ok[:-1], np.arange(1, n), 0)])
    marks = np.vstack([np.ones(5), np.cumprod(1.0 + r, axis=0)])
    units = np.vstack([initial, weights])[starts] / marks[starts]
    opening = units * marks[:-1]
    closing = units * marks[1:]
    exposure = opening / opening.sum(axis=1, keepdims=True)
    prior = np.vstack([initial, closing[:-1] / closing[:-1].sum(axis=1, keepdims=True)])
    turn = .5 * np.abs(exposure - prior).sum(axis=1)
    turn[~np.r_[False, ok[:-1]]] = 0.0
    gross = np.sum(exposure * r, axis=1)
    return Account((1.0 + gross) * (1.0 - turn * tc_bps * 1e-4) - 1.0, turn, exposure)


def fusion_targets(primary, secondary, stress_score):
    """Exactly the homepage weights, including 0.1 percentage point display rounding."""
    primary, secondary = np.asarray(primary, float), np.asarray(secondary, float)
    score = np.asarray(stress_score, float)
    if not np.isfinite(score).all() or ((score < 0) | (score > 1)).any():
        raise ValueError("Missing or invalid multimodal risk score")
    tilt = np.clip((np.round(score, 3) - .50) * .40, -.08, .16)
    raw = np.maximum(0., .78 * primary + .22 * secondary + tilt[..., None] * np.array([-.55, -.45, .45, .30, .25]))
    units = np.rint(raw / raw.sum(axis=-1, keepdims=True) * 1000).astype(int)
    largest = units.argmax(axis=-1, keepdims=True)
    np.put_along_axis(units, largest, np.take_along_axis(units, largest, axis=-1) + 1000 - units.sum(axis=-1, keepdims=True), axis=-1)
    return units / 1000.0


def weekly_points(frame):
    """Use actual observation dates, including the final incomplete week."""
    return frame.loc[~frame.index.to_period("W-FRI").duplicated(keep="last")]


def backtest(index, returns, targets, tradable, tc_bps=10.0):
    """One calculation for all offline and interactive risk/return curves."""
    strategy = simulate(returns, targets, tradable, tc_bps)
    benchmark = simulate(returns, BENCH, tradable, tc_bps)
    oos = index >= SPLIT
    if not np.any(oos):
        raise ValueError("No out-of-sample observations")
    out = {
        "annual_turnover": round(float(strategy.turnover.sum() / years(index)), 3),
        "tc_bps": float(tc_bps), "calendar_note": CALENDAR_NOTE, "version": VERSION,
        "start": str(index[0].date()), "end": str(index[-1].date()),
        "oos_start": str(index[oos][0].date()),
        "joint_signal_days": int(np.sum(np.asarray(tradable)[:-1])),
        "rebalances": int((strategy.turnover > 1e-10).sum()),
        "ratio_method": "几何年化净收益 / 年化波动，非扣息夏普",
    }
    curves = pd.DataFrame(index=index)
    for name, account in [("strategy", strategy), ("benchmark", benchmark)]:
        r = account.net
        nav = pd.Series((1 + r).cumprod(), index=index)
        curves[name + "_nav"] = nav
        curves[name + "_dd"] = drawdown(nav) * 100.
        out[name + "_metrics"] = metrics(r, nav)
        out["oos_" + name + "_metrics"] = metrics(r[oos], pd.Series((1 + r[oos]).cumprod(), index=index[oos]))
    weekly = weekly_points(curves)
    out["dates"] = weekly.index.strftime("%Y-%m-%d").tolist()
    for key in weekly:
        out[key] = weekly[key].round(5 if key.endswith("nav") else 2).tolist()
    return out

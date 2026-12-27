"""Financial conventions shared by the offline model, HTTP service and sandbox."""
import sqlite3
from contextlib import closing

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from pipeline import portfolio as pf
from pipeline.alert_evidence import alert_evidence, forward_loss
from pipeline.database import DB_PATH
from pipeline.feature_regime import _load_price_panel
from services.feature_service import main as svc


def test_reopening_uses_last_mark_even_after_the_feature_freshness_limit():
    d = pd.date_range("2024-09-30", "2024-10-08")
    p = pd.DataFrame(index=d, columns=pf.QUOTES, dtype=float)
    p.iloc[0] = [4017.8545, 100, 20, 2.0, 4.]
    p.iloc[-1] = [4256.0962, 95, 20, 2.041, 4.]
    r = pf.asset_returns(p.ffill(limit=5))
    assert not r.iloc[:-1].to_numpy().any()
    assert r.iloc[-1, 0] == pytest.approx(.059295751)
    assert r.iloc[-1, 1] == pytest.approx(-.05)
    assert r.iloc[-1, 3] == pytest.approx(-.00328)
    assert pf.asset_returns(p.iloc[:-1]).equals(r.iloc[:-1])


def test_all_reopening_returns_match_the_underlying_independent_quote_series():
    with closing(sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        daily = _load_price_panel(conn).loc["2005":]
        corrected = pf.asset_returns(daily)
        raw = pd.read_sql_query(
            "SELECT trade_date,asset_name,value FROM dwd_asset_price WHERE asset_name IN (?,?,?,?,?)",
            conn, params=pf.QUOTES, parse_dates=["trade_date"])
    raw = raw.pivot(index="trade_date", columns="asset_name", values="value").sort_index()
    for i, quote in enumerate(pf.QUOTES):
        underlying = raw[quote].dropna()
        expected = underlying.pct_change(fill_method=None) if i < 3 else -.08 * underlying.diff()
        actual = corrected.iloc[:, i].loc["2022":]
        np.testing.assert_allclose(actual, expected.reindex(actual.index).fillna(0), atol=1e-12)
    assert corrected.loc["2024-10-08", "沪深300"] == pytest.approx(.059295751)


def test_calendar_year_and_drawdown_include_first_observation():
    dates = pd.date_range("2022-01-01", "2026-04-30")
    r = np.zeros(len(dates))
    r[0], r[-1] = -.10, 1.365986 / .90 - 1
    result = pf.metrics(r, pd.Series((1 + r).cumprod(), index=dates))
    assert result["calendar_days"] == 1581
    assert result["ann_return_pct"] == 7.47
    assert result["max_drawdown_pct"] == -10
    assert result["return_vol_ratio"] == result["sharpe"]
    assert pf.years(pd.to_datetime(["2024-01-01","2024-12-31"])) == pytest.approx(366 / pf.DAYS_PER_YEAR)
    assert pf.weekly_points(pd.DataFrame({"a": r}, index=dates)).index[-1] == dates[-1]


def test_only_fresh_joint_closes_can_rebalance():
    days = pd.date_range("2025-01-02", periods=4)
    with closing(sqlite3.connect(":memory:")) as c:
        c.execute("CREATE TABLE dwd_asset_price(trade_date TEXT, asset_name TEXT, value REAL)")
        c.executemany("INSERT INTO dwd_asset_price VALUES (?,?,?)",[
            (str(day.date()),name,100) for j,day in enumerate(days) for name in pf.QUOTES
            if not (j == 1 and name == "沪深300")])
        assert pf.joint_closes(c,days).tolist() == [True,False,False,False]


def test_closed_market_holds_units_and_preserves_next_open_return():
    r = np.zeros((5, 5))
    r[1,1],r[2,0] = .10, .20
    w = np.array([[.5,.5,0,0,0],[0,0,1,0,0],[1,0,0,0,0],[0,1,0,0,0],[0,0,0,0,1]])
    a = pf.simulate(r, w, [True,False,True,False,True], tc_bps=0)
    # The non-tradable gold signal never trades. Opening weights reflect price drift.
    np.testing.assert_allclose(a.exposure[0], pf.BENCH)
    np.testing.assert_allclose(a.exposure[1], w[0])
    assert a.exposure[2,0] == pytest.approx(1/2.1)
    assert a.turnover[2] == 0
    assert np.prod(1+a.net) == pytest.approx(1.15)
    np.testing.assert_allclose(a.exposure[3], w[2])
    assert a.turnover[3] == pytest.approx(1-1.2/2.3)
    b = pf.simulate(r, w, [True,False,True,False,True], tc_bps=10)
    assert np.prod(1+b.net) < np.prod(1+a.net)
    w[-1] = [0,0,1,0,0]
    np.testing.assert_allclose(pf.simulate(r,w,[True,False,True,False,True],0).net, a.net)


def test_forward_labels_exclude_today_and_incomplete_windows():
    idx = pd.date_range("2022-01-01", periods=61)
    x = pd.Series(100., index=idx)
    x.iloc[21] = 94.
    loss = forward_loss(x)
    assert loss.iloc[0] == 0 and loss.iloc[1] == pytest.approx(-.06)
    assert loss.iloc[21] > 0 and loss.tail(20).isna().all()
    flag = pd.Series(False, index=idx)
    flag.iloc[[1,2,3,27,55]] = True
    stats = alert_evidence(x, {"a":flag,"b":~flag & flag})
    a = stats["a"]
    assert (a["eligible"],a["triggers"],a["hits"],a["censored_triggers"]) == (41,4,3,1)
    assert (a["signal_runs"],a["run_hits"]) == (2,1)
    assert stats["b"]["precision"] is None and stats["b"]["lift"] is None


def test_oos_alerts_are_computed_on_oos_data_not_a_copy_of_full_history():
    q = svc.get_diagnostics()["quadrant"]
    for name, row in q["alert_validation_oos"].items():
        assert row["start"] == "2022-01-01"
        assert row["last_evaluable"] == "2026-04-10"
        assert row["eligible"] == 1561 < q["alert_validation"][name]["eligible"]
        assert row["signal_runs"] <= row["triggers"] and row["run_hits"] <= row["hits"]
        assert row["base_rate"] == pytest.approx(row["base_hits"]/row["eligible"], abs=1e-6)
    assert q["alert_validation_oos"]["GMM避险"]["triggers"] != q["alert_validation"]["GMM避险"]["triggers"]


@pytest.mark.parametrize("model",["2x2","gmm"])
def test_dynamic_matches_advice_and_responds_to_costs(model):
    request = svc.CustomBacktestRequest
    run = svc.run_custom_backtest
    advice = svc.get_allocation_advice(model)
    d = run(request(model=model,strategy="dynamic"))
    assert d["latest_target_pct"] == {x["asset"]:x["target_pct"] for x in advice["allocation_reference"]["items"]}
    assert sum(d["latest_target_pct"].values()) == pytest.approx(100.)
    assert d["start"] == d["oos_start"] == "2022-01-01"
    assert d["dates"][-1] == advice["as_of"]
    assert d["rebalances"] <= d["joint_signal_days"] < d["strategy_metrics"]["observations"]
    assert d["strategy_metrics"] == d["oos_strategy_metrics"]
    high = run(request(model=model,strategy="dynamic",tc_bps=50))
    assert high["strategy_metrics"]["terminal_nav"] < d["strategy_metrics"]["terminal_nav"]
    fixed = run(request(model=model,weights=advice["allocation_reference"]["sandbox_weights_pct"]))
    assert fixed["oos_strategy_metrics"]["terminal_nav"] != d["strategy_metrics"]["terminal_nav"]
    with pytest.raises(HTTPException) as exc:
        run(request(model=model,strategy="dynamic",preset="default"))
    assert exc.value.status_code == 422


def test_missing_scores_cannot_silently_turn_into_static_results(monkeypatch):
    monkeypatch.setattr(svc, "_ensure_backtest_panel",
                        lambda: {"oos_mask":np.array([True]),"scores":np.array([np.nan])})
    with pytest.raises(HTTPException) as exc:
        svc.run_custom_backtest(svc.CustomBacktestRequest(strategy="dynamic"))
    assert exc.value.status_code == 503


def test_snapshot_reports_real_sample_boundaries():
    d = svc.get_regime_snapshot("2026-12-04")
    assert d["trade_date"] == d["sample_end"] == "2026-04-30"
    assert d["requested_date"] == "2026-12-04" and d["alignment"] == "after_sample"
    assert svc.get_regime_snapshot("2001-01-01")["alignment"] == "before_sample"
    assert svc.get_regime_snapshot("2026-04-26")["alignment"] == "exact"
    with pytest.raises(HTTPException) as exc:
        svc.get_regime_snapshot("2026-02-30")
    assert exc.value.status_code == 422

def test_time_machine_limits_observable_inputs_and_checks_realized_outcomes():
    for day in ("2025-04-09", "2025-04-11", "2024-04-02", "2026-04-30"):
        record=svc.get_regime_snapshot(day)
        for name, date in (("asset_moves","trade_date"),("headlines","publish_date"),
                           ("macro_events","occur_date"),("related_reports","report_date")):
            assert all(row[date] <= day for row in record[name]), (day,name)
        assert "outcome" not in record
    incomplete=svc.get_regime_outcome("2026-04-30")
    assert incomplete["hit"] is None and not incomplete["complete"]
    risk=svc.get_regime_outcome("2025-04-11")
    assert risk["gmm_risk_off"] and risk["hit"] is False
    assert risk["min_return_pct"] == -1.6598
    assert svc.get_regime_outcome("2024-04-02")["hit"] is True
    with pytest.raises(svc.HTTPException):
        svc.get_regime_outcome("2026-05-02")


def test_outcome_totals_match_published_alert_evidence():
    from pipeline.alert_evidence import forward_loss
    memo=svc._ensure_backtest_panel()
    level=pd.Series(memo["equity"],index=memo["idx"])
    hit=forward_loss(level)<=-.03
    diag=svc.get_diagnostics()["quadrant"]
    for key,mask in [("alert_validation",np.ones(len(level),dtype=bool)),
                     ("alert_validation_oos",memo["oos_mask"])]:
        assert int(hit[mask].sum())==diag[key]["GMM避险"]["base_hits"]
        assert int(hit[mask & (memo["gmm"]==3)].sum())==diag[key]["GMM避险"]["hits"]


def test_paired_auc_resampling_preserves_ties_and_direction():
    from scripts.ablation_uncertainty import paired_auc
    y=pd.Series([1,0,1,1,0,0]*25)
    scores=pd.DataFrame({"price":1-y,"structured":.5,"text":y,"matched_no_m5":y,"full":y})
    result=paired_auc(y,scores,trials=80)
    for block in result["blocks"].values():
        assert block["full-matched_no_m5"]["ci95"] == [0.,0.]
        assert block["text-structured"]["ci95"] == [.5,.5]
        assert block["full-price"]["ci95"] == [1.,1.]
    with pytest.raises(ValueError):
        paired_auc(y.iloc[::-1],scores,trials=5)

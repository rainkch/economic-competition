"""Export allowlisted, reproducible aggregates for the submission. No secrets, contacts or raw sources."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from pipeline.database import DB_PATH
from pipeline.model_upgrade import is_current
from pipeline.portfolio import VERSION
from services.data_service.main import get_data_quality, get_data_lineage
from services.feature_service.main import (get_allocation_advice, get_diagnostics, get_regime_outcome,
                                           run_custom_backtest, CustomBacktestRequest)
from scripts.summarize_benchmarks import build
from scripts.release_validation import parse_test_result


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT/"docs"/"evidence"


def compact_bt(row, include_curve=False):
    metrics={k:row[k] for k in (
        "annual_turnover","start","end","joint_signal_days","rebalances","strategy_metrics",
        "benchmark_metrics","oos_strategy_metrics","oos_benchmark_metrics","tc_bps")}
    if include_curve:
        metrics.update({key:row[key] for key in ("dates","strategy_nav","benchmark_nav")})
    return metrics


def export():
    if not is_current(DB_PATH):
        raise ValueError("Model and database versions differ")
    with closing(sqlite3.connect(DB_PATH.resolve().as_uri()+"?mode=ro",uri=True)) as c:
        tables=["dwd_asset_price","dwd_derived_indicator","dwd_macro_calendar","dwd_news_full","dwd_tech_full",
                "dwd_wechat_articles","dwd_research_reports","dws_daily_features","dws_sentiment_daily","meta_feature",
                "ads_market_regime","ads_quadrant_daily","ads_fusion_signal","dim_asset","dq_audit_report",
                "dq_quarantine_sample"]
        counts={k:c.execute(f"SELECT count(*) FROM {k}").fetchone()[0] for k in tables}
        gmm=c.execute("SELECT trade_date,regime_label,confidence FROM ads_market_regime ORDER BY trade_date DESC LIMIT 1").fetchone()
    d=get_diagnostics()
    q=d["quadrant"]
    mm=d["multimodal_ablation"]
    perf=build(EVIDENCE)
    ctext=(EVIDENCE/"pytest.txt").read_text(encoding="utf-8")
    tests = parse_test_result(ctext)
    data={
        "date":"2026-12-27","version":VERSION,"units":"收益、回撤、波动均为百分比，时延为毫秒",
        "data":{"tables":counts,"quality":get_data_quality()["summary"],"lineage_defined":len(get_data_lineage())},
        "gmm":{"date":gmm[0],"label":gmm[1],"confidence":gmm[2]},
        "quadrant":{k:q[k] for k in (
            "start","end","labels","latest","profiles","rows","switches","mean_holding","without_hysteresis",
            "backtest","alert_validation","alert_validation_oos","extended_as_of","extended_latest")},
        "validation":d["validation"],"pca_variance":d["pca"]["cumulative_variance"],
        "events":d["event_verification"],"model_comparison":d["model_comparison"],
        "multimodal_ablation":mm,"backtests":{},"allocation":{},
        "examples":{dt:get_regime_outcome(dt) for dt in ["2024-04-02","2025-04-11","2026-04-30"]},
        "windows_tests":tests,
        "performance":perf,
        "auc_paired":json.loads((EVIDENCE/"auc-paired.json").read_text(encoding="utf-8")),
        "historical_reference":"evidence/20261225/verification.json",
    }
    assert round(data["auc_paired"]["auc"]["full"],4)==mm["fusion_oos_auc"]
    for model in ["2x2","gmm"]:
        advice=get_allocation_advice(model)["allocation_reference"]
        data["allocation"][model]={i["asset"]:i["target_pct"] for i in advice["items"]}
        benchmark={i["asset"]:i["benchmark_60_40_pct"] for i in advice["items"]}
        if data.setdefault("benchmark_weights", benchmark) != benchmark:
            raise ValueError("两套模型的比较基准不一致")
        for strategy in ["fixed","dynamic","homepage_fixed"]:
            fees=[10] if strategy=="homepage_fixed" else [0,10,50]
            weights=advice["sandbox_weights_pct"] if strategy=="homepage_fixed" else None
            for fee in fees:
                req=CustomBacktestRequest(model=model, strategy="fixed" if weights else strategy,tc_bps=fee,weights=weights)
                bt=run_custom_backtest(req)
                data["backtests"][f"{model}/{strategy}/{fee}"]=compact_bt(bt, strategy=="dynamic" and fee==10)
    return data


if __name__=="__main__":
    destination=ROOT/"docs"/"verification.json"
    doc=export()
    destination.write_text(json.dumps(doc,ensure_ascii=False,allow_nan=False,indent=2)+"\n",encoding="utf-8")
    print(doc["version"],doc["data"]["tables"],doc["windows_tests"])

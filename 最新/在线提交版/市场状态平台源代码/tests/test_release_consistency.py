"""Regression checks connecting the public UI, reports and independently computed data."""
from copy import deepcopy
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from pipeline.source_inventory import physical_source
from scripts.release_validation import check_numbers, parse_test_result
from services.api_gateway.main import app, _recent_alert_summary


DOCS = Path(__file__).resolve().parents[1] / "docs"
client = TestClient(app)


def load(rel):
    return json.loads((DOCS / rel).read_text(encoding="utf-8"))


def test_audit_units_and_names():
    assert physical_source("甲.xlsx[工作表1]") == "甲.xlsx"
    assert physical_source("a.ZIP\\folder/x.csv") == "a.ZIP"
    assert physical_source("日历数据.xlsx") == "日历数据.xlsx"
    assert physical_source("子目录/甲.xlsx[X2]") == "子目录/甲.xlsx"
    assert physical_source("子目录/甲.csv") != physical_source("甲.csv")
    data = client.get("/api/v1/data/quality").json()
    summary = data["summary"]
    assert summary["physical_files"] == len({physical_source(r["source_file"]) for r in data["items"]}) == 47
    assert summary["audit_items"] == summary["files_audited"] == len(data["items"]) == 77


def test_release_calendar_distinguishes_values_from_schedule():
    actual = client.get("/api/v1/data/calendar?released_only=true&limit=10").json()
    complete = client.get("/api/v1/data/calendar?released_only=false&limit=10").json()
    assert actual["total"] == 183663 and complete["total"] == 185753
    assert all(r["fact_val"] is not None for r in actual["items"])
    assert actual["items"][0]["occur_date"] == "2026-04-24"
    assert complete["items"][0]["occur_date"] == "2026-05-23"


@pytest.mark.parametrize(("model", "rate"), [("2x2", "27/214"), ("gmm", "0/14")])
def test_briefs_use_same_window_and_explicit_units(model, rate):
    data = client.get(f"/api/v1/reports/daily-brief?model={model}").json()
    assert data["model"] == model and data["trade_date"] == "2026-04-30"
    doc = data["markdown"]
    for value in [rate, "347/1561", "2026-04-10", "22.23%", "个百分点", "80%", "47 份原始文件", "77 项审计"]:
        assert value in doc
    assert "1.124×" not in doc


def test_missing_alert_history_is_not_a_zero_percent_hit_rate():
    assert "尚无" in _recent_alert_summary({}, "滞胀")
    row = {"start": "2022-01-01", "last_evaluable": "2022-01-20", "triggers": 0,
           "base_hits": 2, "eligible": 20, "base_rate": .1}
    assert "不可评价" in _recent_alert_summary({"quadrant": {"alert_validation_oos": {"滞胀": row}}}, "滞胀")


def test_evidence_parser_rejects_a_failed_final_run():
    text = "Total coverage: 42.00%\n4 passed, 1 skipped in 1s\n"
    assert parse_test_result(text)["passed"] == 4
    assert parse_test_result(text + "5 passed in 1s")["skipped"] == 0
    with pytest.raises(ValueError):
        parse_test_result(text + "1 failed, 5 passed in 2s")


def test_release_validation_flags_inconsistent_denominators_and_deltas():
    release = load("verification.json")
    external = load("evidence/external-volatility.json")
    assert not check_numbers(release, external)
    bad = deepcopy(release)
    bad["data"]["quality"]["overall_timeliness_pct"] = 100
    bad["auc_paired"]["blocks"]["20"]["full-text"]["delta"] += .01
    bad["backtests"]["2x2/dynamic/10"]["tc_bps"] = 0
    errors = check_numbers(bad, external)
    assert any("时效分母" in problem for problem in errors)
    assert any("full-text" in problem for problem in errors)
    assert any("费率" in problem for problem in errors)


def test_release_rejects_drift_in_benchmark_rates_and_chart():
    data = load("verification.json")
    data["benchmark_weights"]["COMEX黄金"] = 1
    data["quadrant"]["alert_validation_oos"]["滞胀"]["precision"] = .99
    data["backtests"]["gmm/dynamic/10"]["benchmark_nav"][-1] += .001
    dates = data["data"]["quality"]["timeliness_by_category"]
    next(r for r in dates if r["dataset_category"] == "calendar")["scheduled_through"] = "2014-01-01"
    issues = " ".join(check_numbers(data, load("evidence/external-volatility.json")))
    for term in ("基准权重", "预警样本", "净值图", "排期"):
        assert term in issues


def test_followup_load_uses_round_medians_and_detects_invalid_counts(tmp_path):
    from shutil import copytree
    from scripts.release_validation import LOCAL, local_metrics
    dest = tmp_path / LOCAL
    copytree(DOCS / LOCAL, dest)
    metrics = local_metrics(tmp_path)
    assert metrics["total"] == 15000
    assert metrics["median"] == sorted(metrics["rounds"])[2]
    file = dest / "burst3.json"
    report = json.loads(file.read_text(encoding="utf-8"))
    report["overall"]["total"] += 1
    file.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="第 3 轮"):
        local_metrics(tmp_path)


def test_independent_auc_control_detects_swapped_intervals(tmp_path):
    from shutil import copyfile
    from scripts.release_validation import OUTPUTS, check_documents, record_outputs
    for item in OUTPUTS:
        target = tmp_path / item
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(DOCS / item, target)
    core = tmp_path / "PRODUCT_FULL_REPORT.html"
    tested = load("evidence/auc-paired.json")["blocks"]["20"]
    def fmt(pair):
        low, high = tested[pair]["ci95"]
        return f"[{low:+.4f}, {high:+.4f}]"
    report = core.read_text(encoding="utf-8")
    assert fmt("full-text") in report
    core.write_text(report.replace(fmt("full-text"), fmt("full-matched_no_m5")), encoding="utf-8")
    # Even a fresh manifest must not mask a mismatch against the underlying experiment.
    record_outputs(tmp_path)
    assert "AUC 对照与置信区间 full-text" in check_documents(tmp_path, load("verification.json"))

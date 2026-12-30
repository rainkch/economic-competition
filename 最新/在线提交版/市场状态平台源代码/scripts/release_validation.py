"""Check the published numbers and document set against their original measurements."""
from __future__ import annotations

from datetime import date
import hashlib
import json
import math
from pathlib import Path
import re


REPORTS = ("PRODUCT_FULL_REPORT", "COMPETITION_SUBMISSION_REPORT", "BONUS_REPORTS", "VIDEO_GUIDE")
LOCAL = "evidence/20261227-local"
SCREENSHOTS = ("cockpit", "gmm", "inspector", "history", "history_hit", "governance", "alerts",
               "features", "date_alignment", "monitoring", "monitoring_mobile", "dynamic", "alert_evidence")
OUTPUTS = [f"{base}.{ext}" for base in REPORTS for ext in ("html", "pdf")] + [
    "DEMO_SCRIPT_AND_QA.md", "VIDEO_REHEARSAL.html", "verification.json",
    "evidence/external-volatility.json", "evidence/auc-paired.json", "evidence/pytest.txt",
    "evidence/calendar-comparison.json", "evidence/benchmark-summary.json",
    *[f"screenshots/{s}.png" for s in SCREENSHOTS],
    *[f"{LOCAL}/burst{i}.json" for i in range(1, 6)],
    *[f"{LOCAL}/{name}.json" for name in ("monitoring-readings", "shell-check", "ui-check", "ui-timings")],
]


def parse_test_result(text):
    """Parse the final pytest result only. A previous passing run cannot mask failures."""
    last = next((line.strip() for line in reversed(text.splitlines())
                 if line.strip() and not line.strip().startswith(("Warning:", "SKIPPED ["))), "")
    passed = re.search(r"\b(\d+) passed\b", last)
    skipped = re.search(r"\b(\d+) skipped\b", last)
    coverage = re.findall(r"Total coverage: ([0-9.]+)%", text)
    if not passed or not coverage or re.search(r"\b(?:failed|errors?|xpassed)\b", last, re.I):
        raise ValueError("未找到成功的 pytest 末行与覆盖率，或本轮仍有失败")
    return {"passed": int(passed[1]), "skipped": int(skipped[1]) if skipped else 0, "coverage": float(coverage[-1])}


def check_numbers(d, external):
    """Return every disagreement together, so one rerun can fix all of them."""
    problems = []

    def require(valid, field):
        if not valid:
            problems.append(field)

    data, q, mm, paired = d["data"], d["quadrant"], d["multimodal_ablation"], d["auc_paired"]
    s, counts = data["quality"], data["tables"]
    business = sum(counts[name] for name in (
        "dwd_asset_price", "dwd_derived_indicator", "dwd_macro_calendar",
        "dwd_news_full", "dwd_tech_full", "dwd_wechat_articles", "dwd_research_reports"))
    require(business == s["accepted_business_rows"], "业务表合计")
    require(business + s["accepted_reference_rows"] == s["total_accepted_rows"], "接收行数")
    require(s["total_accepted_rows"] + s["total_quarantined_rows"] + s["total_duplicate_rows"] ==
            s["total_input_rows"], "原始输入去向")
    require(s["physical_files"] == 47 and s["audit_items"] == counts["dq_audit_report"] == 77, "文件 / 审计项")
    require(s["total_input_rows"] > 0 and s["total_quarantined_rows"] == counts["dq_quarantine_sample"] and
            round(100 * s["total_accepted_rows"] / s["total_input_rows"], 4) == s["overall_completeness_pct"],
            "接收完整率与隔离数")
    rows = s["timeliness_by_category"]
    good = 0
    for row in rows:
        lag = None if not row["latest_date"] else max(0, (
            date.fromisoformat(row["target_cutoff_date"]) - date.fromisoformat(row["latest_date"])).days)
        state = "MISSING" if lag is None else "DELAYED" if lag > s["timeliness_tolerance_days"] else "ON_TIME"
        good += int(state == "ON_TIME")
        require(lag == row["lag_days"] and state == row["timeliness_status"], row["dataset_category"] + " 时效")
    require(len({r["dataset_category"] for r in rows}) == len(rows) == s["category_count"] == 5 and
            good == s["on_time_categories"] and s["overall_timeliness_pct"] == round(100 * good / 5, 2), "时效分母")
    cal = next(row for row in rows if row["dataset_category"] == "calendar")
    require(cal["observed_rows"] + cal["rows_without_value"] == counts["dwd_macro_calendar"], "日历有值与无值")
    require(0 < cal["observed_rows"] and 0 <= cal["rows_without_value"] and
            cal["latest_date"] <= cal["scheduled_through"] and s["timeliness_tolerance_days"] == 5,
            "日历实际值、排期和时效容限")
    require(cal["target_cutoff_date"] == q["end"] == d["gmm"]["date"] == mm["as_of"], "正式截止日")
    require(q["rows"] == counts["ads_market_regime"] == counts["ads_quadrant_daily"] ==
            d["validation"]["train_samples"] + d["validation"]["test_samples"], "状态与训练切分")
    require(mm["signal_days"] == counts["ads_fusion_signal"] == d["validation"]["test_samples"] ==
            paired["n"] + 20, "完整的 20 日观察窗")
    require(paired["to"] == mm["evaluated_to"] and paired["from"] == mm["signal_from"] and
            all(paired[k] == external[k] for k in ("n", "positive", "from", "to")), "模型对照样本")
    require(round(paired["auc"]["full"], 4) == mm["fusion_oos_auc"] and
            math.isclose(paired["auc"]["price"], external["auc"]["price"], abs_tol=1e-8), "模型 AUC")
    stages = {r["code"]: r["oos_auc"] for r in mm["ablation_full_oos"]}
    for source, code in (("price", "M1_PRICE"), ("structured", "M1_M3_CAL"),
                         ("text", "M4_NEW_6D"), ("full", "M1_M5_FULL")):
        require(round(paired["auc"][source], 4) == stages.get(code), "AUC 组别 " + code)
    for study in (paired, external):
        for span, pairs in study["blocks"].items():
            for pair, stats in pairs.items():
                left, right = pair.split("-")
                delta = study["auc"][left] - study["auc"][right]
                low, high = stats["ci95"]
                require(abs(delta - stats["delta"]) < 1e-6 and low <= high and stats["valid"] > 0,
                        f"{span} 日 {pair} 的配对检验")
    for key, eligible in (("alert_validation", q["rows"] - 20), ("alert_validation_oos", paired["n"])):
        alerts = q[key]
        base_hits = sum(alerts[k]["hits"] for k in q["labels"])
        require(sum(alerts[k]["triggers"] for k in q["labels"]) == eligible, key + " 四象限日期覆盖")
        for name, val in alerts.items():
            n, h = val["triggers"], val["hits"]
            require(val["eligible"] == eligible and val["last_evaluable"] == paired["to"] and
                    0 <= h <= n <= eligible and val["base_hits"] == base_hits and
                    math.isclose(val["base_rate"], base_hits / eligible, abs_tol=1e-6) and
                    (not n or math.isclose(val["precision"], h / n, abs_tol=1e-6)) and
                    0 <= val["run_hits"] <= val["signal_runs"] <= n and
                    0 <= val["early_warnings"] <= val["episodes"], name + " 预警样本或基准")
    require(q["extended_latest"]["trade_date"] == q["extended_as_of"] > q["end"], "延伸日期与正式样本")
    require(d["benchmark_weights"] == {"沪深300": 30, "标普500": 30, "COMEX黄金": 0,
                                      "中债10Y": 20, "美债10Y": 20}, "60/40 基准权重")
    for model in ("2x2", "gmm"):
        weights = d["allocation"][model]
        require(set(weights) == set(d["benchmark_weights"]) and
                abs(sum(weights.values()) - 100) <= .2 and min(weights.values()) >= 0, model + " 配置权重")
        for mode, fees in (("dynamic", (0, 10, 50)), ("fixed", (0, 10, 50)), ("homepage_fixed", (10,))):
            after_costs = []
            for fee in fees:
                result = d["backtests"][f"{model}/{mode}/{fee}"]
                metrics = result["oos_strategy_metrics"]
                require(result["tc_bps"] == fee and result["end"] == q["end"] and
                        result["start"] == (mm["signal_from"] if mode == "dynamic" else q["start"]) and
                        metrics["observations"] == mm["signal_days"], model + " 费率和日期 " + mode)
                after_costs.append(metrics["terminal_nav"])
            require(after_costs == sorted(after_costs, reverse=True), model + " 成本敏感性 " + mode)
        chart = d["backtests"][f"{model}/dynamic/10"]
        dates = chart["dates"]
        require(dates and dates == sorted(set(dates)) and dates[-1] == q["end"] and
                all(len(chart[leg+"_nav"]) == len(dates) and
                    abs(chart[leg+"_nav"][-1] - chart[f"oos_{leg}_metrics"]["terminal_nav"]) < 1e-5
                    for leg in ("strategy", "benchmark")), model + " 净值图与表格末值")
    for day, result in d["examples"].items():
        expect = (result["min_return_pct"] <= result["threshold_pct"]) if result["complete"] else None
        require(result["trade_date"] == day and result.get("hit") == expect and
                result["horizon"] == 20 and result["threshold_pct"] == -3 and
                result["complete"] == (result["available_days"] >= result["horizon"]), day + " 事后验证")
    return problems


def local_metrics(docs: Path):
    """Recompute the follow-up test. Do not combine it with the earlier benchmark."""
    import statistics
    folder = docs / LOCAL
    def read(name):
        return json.loads((folder / (name + ".json")).read_text(encoding="utf-8"))
    samples = [read(f"burst{i}") for i in range(1, 6)]
    latencies = []
    total = passed = under = 0
    for i, sample in enumerate(samples, 1):
        r, points = sample["overall"], list(sample["endpoints"].values())
        if not (sample["users"] == 120 and sample["rounds_per_user"] == 25 and
                sample["interval_ms"] == 200 and sample["target_ms"] == 50 and
                r["total"] == sum(p["total"] for p in points) == 3000 and len(points) == 5 and
                r["under_target"] == sum(p["under_target"] for p in points) and
                r["ok"] == sum(p["ok"] for p in points) == r["status"].get("200", 0) and
                0 <= r["under_target"] <= r["total"] and sample["warmup_status"] == {"200": 120}):
            raise ValueError(f"第 {i} 轮突发测试分母或参数不一致")
        good = (all(p["ok"] == p["total"] > 0 and 0 <= p["client_p95"] < 50 for p in points + [r]))
        if good != sample["passed"]:
            raise ValueError(f"第 {i} 轮达标结果与原始测量不一致")
        total += r["total"]
        under += r["under_target"]
        passed += int(good)
        latencies.append(r["client_p95"])
    shell, ui, monitor = read("shell-check"), read("ui-check"), read("monitoring-readings")
    if (shell["errors"] or ui["errors"] or ui["modules"] != 6 or len(shell["visible_ms"]) != 5 or
            sum(ui[k]["weights_verified"] for k in ("2x2", "gmm")) != 40):
        raise ValueError("本轮界面检查记录不完整")
    return dict(monitor=monitor, total=total, passed=passed, under=under, rounds=latencies,
                median=statistics.median(latencies), first=shell["visible_ms"],
                first_median=statistics.median(shell["visible_ms"]))


def file_hash(path):
    # Git checkouts may convert text between LF and CRLF. Keep PDFs byte-exact.
    if path.suffix in (".md", ".txt", ".json", ".html"):
        return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def record_outputs(docs: Path):
    # Only a complete build may refresh this record. Never bless a partial HTML export.
    evidence = {name: file_hash(docs / name) for name in OUTPUTS}
    (docs / "evidence/report-files.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")


def check_documents(docs: Path, release):
    hashes = json.loads((docs / "evidence/report-files.json").read_text(encoding="utf-8"))
    wrong = [name for name in OUTPUTS if not (docs / name).is_file() or file_hash(docs / name) != hashes.get(name)]
    if set(hashes) != set(OUTPUTS):
        wrong.append("输出清单")
    if wrong:
        return wrong
    video = (docs / "VIDEO_REHEARSAL.html").read_text(encoding="utf-8")
    script = (docs / "DEMO_SCRIPT_AND_QA.md").read_text(encoding="utf-8")
    scenes, _ = json.JSONDecoder().raw_decode(video.split("const scenes=", 1)[1])
    if len(scenes) != 13 or scenes[0]["start"] != 0 or scenes[-1]["end"] != 285:
        wrong.append("录制段数或时长")
    for i, scene in enumerate(scenes):
        if (scene["start"] >= scene["end"] or (i and scenes[i-1]["end"] != scene["start"])
                or any(scene[k] not in script for k in ("when", "action", "spoken"))):
            wrong.append(f"分镜 {i+1}")
    main = (docs / "PRODUCT_FULL_REPORT.html").read_text(encoding="utf-8")
    independent = json.loads((docs / "evidence/auc-paired.json").read_text(encoding="utf-8"))
    if independent != release["auc_paired"]:
        wrong.append("配对抽样与随包快照")
    cal = next(row for row in release["data"]["quality"]["timeliness_by_category"] if row["dataset_category"] == "calendar")
    for v in (cal["latest_date"], cal["scheduled_through"], f'{release["windows_tests"]["coverage"]:.2f}%',
              f'{release["data"]["quality"]["overall_timeliness_pct"]:g}%', release["version"]):
        if v not in main:
            wrong.append("报告缺少 " + v)
    for pair in ("full-text", "full-matched_no_m5"):
        measured = independent["blocks"]["20"][pair]
        low, high = measured["ci95"]
        expected = f'{measured["delta"]:+.4f}，' + ("20 日" if pair == "full-text" else "") + f'区间 [{low:+.4f}, {high:+.4f}]'
        if expected not in main or (pair == "full-text" and f'[{low:+.4f}, {high:+.4f}]' not in script):
            wrong.append("AUC 对照与置信区间 " + pair)
    local = local_metrics(docs)
    monitor = local["monitor"]
    bonus = (docs / "BONUS_REPORTS.html").read_text(encoding="utf-8")
    for v in (monitor["captured"], monitor["requests"], monitor["p95"], monitor["range"],
              monitor["hits"], f'{local["median"]:.2f} ms', f'{local["first_median"]:.1f} ms'):
        if v not in bonus:
            wrong.append("加分报告缺少 " + v)
    return wrong

"""Automated Pre-Submission Competition Red-Line & Deliverable Auditor."""
from __future__ import annotations

import json
import re
import os
import sqlite3
import sys
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))


def verify_sources(conn, directory: Path):
    """Hash each physical source once, even when the sheet audit has multiple records."""
    import hashlib
    from pipeline.source_inventory import physical_source
    root = directory.resolve()
    expected = conn.execute("SELECT source_file,source_sha256 FROM dq_audit_report WHERE is_deleted=0").fetchall()
    observed = {}
    matched = 0
    for name, sha in expected:
        rel = physical_source(name)
        path = (root / rel).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        if path not in observed:
            with path.open("rb") as f:
                observed[path] = hashlib.file_digest(f, "sha256").hexdigest()
        matched += observed[path] == sha
    return matched == len(expected) == 77 and len(observed) == 47, (
        f"独立原始文件 {len(observed)} 份，逐项匹配 {matched} / {len(expected)}"
    )


def pdf_pages(path):
    data = path.read_bytes() if path.is_file() else b""
    return len(re.findall(rb"/Type\s*/Page\b",data)) if data.startswith(b"%PDF-") and b"%%EOF" in data[-64:] else 0



def run_audit() -> int:
    checks = []

    def check(name: str, ok: bool, detail: str):
        checks.append((name, ok, detail))
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] {name}: {detail}")

    # 1. docker-compose.yml syntax & required infrastructure
    dc = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    svcs = set(dc.get("services", {}).keys())
    req_svcs = {"mysql", "clickhouse", "redis", "kafka", "minio", "flink-jobmanager", "data-service", "feature-service", "alert-service", "api-gateway", "web-frontend", "init-data", "init-secrets", "flink-taskmanager", "flink-submit", "api-gateway-read"}
    check("Docker Compose 服务清单（静态）", req_svcs == svcs, f"包含 {len(svcs)} 个服务，缺少 {sorted(req_svcs - svcs)}")

    # 2. Regression scan for known sample credentials, not a security certification
    leaked = []
    for rel in ["frontend/public/standalone.html", "pipeline/database.py", "services/common/security.py", "docker-compose.yml", ".env.example", "README.md"]:
        t = (ROOT / rel).read_text(encoding="utf-8")
        for tok in ("FinTech@2026", "Analyst@2026", "ChangeMe@2026", "fintech_root_pass", "change-me-to-a-32"):
            if tok in t:
                leaked.append(rel)
    check("已知示例密码回归检查", len(leaked) == 0, "抽查的 6 个文件未出现已知示例密码" if not leaked else f"发现残留: {leaked}")

    # 3. Local bundled ECharts (zero external CDN dependency)
    html_txt = (ROOT / "frontend/public/standalone.html").read_text(encoding="utf-8")
    echarts_local = (ROOT / "frontend/public/vendor/echarts.min.js").exists() and "cdn.jsdelivr.net" not in html_txt
    check("图表离线本地打包", echarts_local, "echarts.min.js 已本地化且无外部 CDN 引用")

    # 4. OpenSpec 4-piece suite + Competition Docs
    os_dir = ROOT / "openspec/changes/market-regime-platform"
    docs_ok = all((os_dir / f).exists() for f in ["proposal.md", "design.md", "tasks.md", "specs/platform-spec.md"]) and (ROOT / "docs/COMPETITION_SUBMISSION_REPORT.html").exists()
    pdf = ROOT / "docs/PRODUCT_FULL_REPORT.pdf"
    pages = pdf_pages(pdf)
    docs_ok = docs_ok and (ROOT / "docs/PRODUCT_FULL_REPORT.html").is_file()
    check("OpenSpec 与主报告", docs_ok and 0 < pages <= 40,
          f"OpenSpec 与 HTML={docs_ok}，主 PDF 页数={pages}（Chrome 导出）")

    # 5. .gitignore protects confidential raw dataset & .env
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
    check("保密数据与密钥防泄露 (.gitignore)", "data/raw/" in gi and ".env" in gi, "已忽略原始数据集与 .env")


    # 5b. Local-only report and evidence checks. These do not claim a successful cluster test.
    docs = ROOT / "docs"
    extra = {key: pdf_pages(docs/(key+".pdf")) for key in
             ("COMPETITION_SUBMISSION_REPORT", "BONUS_REPORTS", "VIDEO_GUIDE")}
    bundles = ["PERFORMANCE_OPTIMIZATION_REPORT.md", "JMETER_STRESS_REPORT.md", "ADR.md", "MONITORING.md",
               "VIDEO_REHEARSAL.html", "DEMO_SCRIPT_AND_QA.md", "screenshots/monitoring.png"]
    parts = all((docs/name).is_file() and (docs/name).stat().st_size > 0 for name in bundles)
    check("加分项、摘要与录制流程", parts and all(0 < n <= 40 for n in extra.values()),
          f"附件齐全={parts}，PDF 页数 {extra}")
    from scripts.summarize_benchmarks import build
    release = json.loads((docs/"verification.json").read_text(encoding="utf-8"))
    result = build(docs/"evidence")
    p = result["jmeter"]["standard"]["all"]
    check("原始压测汇总与报告一致", result == release["performance"]
          and result == json.loads((docs/"evidence/benchmark-summary.json").read_text(encoding="utf-8"))
          and p["active"] > 100 and p["failed"] == 0 and p["p95"] < 50,
          f'标准依赖下 JMeter 新版 {p["requests"]} 请求，{p["failed"]} 失败，P95={p["p95"]} ms')
    suite = release["windows_tests"]
    audit = (docs/"evidence/pytest.txt").read_text(encoding="utf-8")
    from scripts.release_validation import check_documents, check_numbers, parse_test_result
    try:
        verified_tests = parse_test_result(audit)
        ok = suite == verified_tests and suite["coverage"] > 30
    except ValueError:
        ok = False
    check("随包测试记录与覆盖率", ok,
          f'已归档 Windows 记录 {suite["passed"]} 项通过，{suite["skipped"]} 项跳过，覆盖率 {suite["coverage"]:.2f}%')
    try:
        external = json.loads((docs/"evidence/external-volatility.json").read_text(encoding="utf-8"))
        mismatch = check_numbers(release, external)
        counter = json.loads((docs/"evidence/calendar-comparison.json").read_text(encoding="utf-8"))
        cal = next(x for x in release["data"]["quality"]["timeliness_by_category"] if x["dataset_category"] == "calendar")
        if (counter["removed"] != cal["rows_without_value"] or counter["diagnostic_diff"] or
                counter["diagnostics_total"] != 17 or len(counter["tables"]) != 5 or
                any([n, fwd, rev] != [release["data"]["tables"][t], 0, 0]
                    for t, (n, fwd, rev) in counter["tables"].items())):
            mismatch.append("日历无值行剔除实验")
    except (ValueError, KeyError, OSError, StopIteration, TypeError) as error:
        mismatch = [str(error)]
    check("数据去向、时点与统计口径", not mismatch,
          "业务表对账、可评价日期、AUC 配对、预警样本及日历剔除实验一致" if not mismatch else str(mismatch))
    try:
        wrong = check_documents(docs, release)
    except (ValueError, KeyError, OSError, StopIteration, TypeError, IndexError) as error:
        wrong = [str(error)]
    check("报告、口播与提词器", not wrong,
          "四份报告及证据指纹一致，13 段操作与口播连续至 04:45" if not wrong else str(wrong))

    # 6. Warehouse 5-dataset full ingestion verification
    db = Path(os.getenv("LOCAL_DB_PATH", str(ROOT / "data/warehouse/fintech_platform.db")))
    if not db.is_file():
        print("[FAIL] 未找到本地数仓。Docker 用户请按 README 在数据卷中运行本脚本。")
        return 1
    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    c_assets = conn.execute("SELECT COUNT(*) FROM dim_asset").fetchone()[0]
    c_derived = conn.execute("SELECT COUNT(DISTINCT sheet_name) FROM dwd_derived_indicator").fetchone()[0]
    c_cal = conn.execute("SELECT COUNT(*) FROM dwd_macro_calendar").fetchone()[0]
    counts = {name: conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in (
        "dwd_asset_price", "dwd_derived_indicator", "dwd_news_full", "dwd_tech_full",
        "dwd_wechat_articles", "dwd_research_reports", "ads_market_regime", "ads_quadrant_daily")}
    corr = json.loads(conn.execute("SELECT payload_json FROM ads_model_diagnostics WHERE diag_key='correlation'").fetchone()[0])
    from pipeline.model_upgrade import is_current
    from pipeline.portfolio import VERSION
    ready = is_current(db)
    consistent = False
    if ready:
        current = conn.execute("SELECT trade_date,regime_label,confidence FROM ads_market_regime ORDER BY trade_date DESC LIMIT 1").fetchone()
        signals = conn.execute("SELECT COUNT(*) FROM ads_fusion_signal").fetchone()[0]
        mm = json.loads(conn.execute("SELECT payload_json FROM ads_model_diagnostics WHERE diag_key='multimodal_ablation'").fetchone()[0])
        gmm = release["gmm"]
        # Calendar events may be scheduled beyond the last available actual value.
        cal_date, schedule, observed = conn.execute(
            "SELECT MAX(CASE WHEN fact_val IS NOT NULL THEN occur_date END), "
            "MAX(occur_date), COUNT(fact_val) FROM dwd_macro_calendar"
        ).fetchone()
        cal_ref = next((r for r in release["data"]["quality"]["timeliness_by_category"] if r["dataset_category"] == "calendar"), {})
        # Rebuilds with a different library chain can vary slightly. Keep differences visible.
        consistent = ((cal_date, schedule, observed) == (cal_ref.get("latest_date"), cal_ref.get("scheduled_through"), cal_ref.get("observed_rows"))
                      and release["version"] == VERSION and current[:2] == (gmm["date"], gmm["label"])
                      and abs(current[2] - gmm["confidence"]) <= .001
                      and signals == release["data"]["tables"]["ads_fusion_signal"]
                      and abs(mm["fusion_oos_auc"]-release["multimodal_ablation"]["fusion_oos_auc"]) <= .001)
    check("仓库、口径与报告对齐", ready and consistent,
          f"计算版本 {VERSION}，状态和信号校验={ready}，报告数字一致={consistent}")
    if "--check-sources" in sys.argv:
        directory = Path(os.getenv("RAW_DATA_DIR", str(ROOT/"data/raw")))
        check("官方源文件指纹", *verify_sources(conn, directory))
    conn.close()
    expected = (314318, 283090, 900703, 41413, 7218, 1000, 6552, 6552)
    all_5 = (c_assets, c_derived, c_cal) == (39, 32, 185753) and tuple(counts.values()) == expected
    check("五类业务表与双模型行数", all_5, f"资产={c_assets}, 衍生表={c_derived}, 日历={c_cal:,}, {counts}")
    check("市场状态条件相关性矩阵", "by_regime" in corr and len(corr["by_regime"]) == 5, f"支持 {len(corr.get('by_regime', {}))} 种状态视图切换")

    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"\n=== 终审总计: {passed}/{len(checks)} 项通过（不含完整集群、成片与现场验收） ===")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    if "--snapshot-tests" not in sys.argv:
        sys.exit(run_audit())

    # Use SQLite backup to include committed WAL pages. Keep test writes off the live volume.
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        original = Path(os.getenv("LOCAL_DB_PATH", str(ROOT/"data/warehouse/fintech_platform.db")))
        snapshot = Path(tmp) / "snapshot.db"
        source = sqlite3.connect(original.resolve().as_uri() + "?mode=ro", uri=True)
        target = sqlite3.connect(snapshot)
        try:
            source.backup(target)
            if target.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alert_feishu_target'").fetchone():
                target.execute("DELETE FROM alert_feishu_target")
                target.commit()
        finally:
            target.close()
            source.close()
        for key in ("PYTEST_LIVE_DOCKER","REDIS_HOST","DATA_SERVICE_URL","FEATURE_SERVICE_URL","ALERT_SERVICE_URL",
                    "ADMIN_DEFAULT_PASSWORD","ANALYST_DEFAULT_PASSWORD"):
            os.environ.pop(key, None)
        module_path = os.pathsep.join(filter(None, (str(ROOT), os.getenv("PYTHONPATH"))))
        os.environ.update(LOCAL_DB_PATH=str(snapshot), STORAGE_MODE="local", PYTHONPATH=module_path,
                          API_RATE_LIMIT_PER_MIN="6000", FEISHU_WEBHOOK_URL="", FEISHU_WEBHOOK_SECRET="",
                          PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                          COVERAGE_FILE=str(Path(tmp) / ".coverage"), PYTHONDONTWRITEBYTECODE="1")
        if run_audit():
            sys.exit(1)
        print("以下为本次在独立副本上重新执行的测试，结果与上述归档记录分别列出。")
        sys.stdout.flush()
        sys.exit(subprocess.call([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "pytest_cov.plugin",
                                  "--cov=pipeline", "--cov=services", "--cov=flink_jobs",
                                  "--cov-fail-under=31"], cwd=ROOT))

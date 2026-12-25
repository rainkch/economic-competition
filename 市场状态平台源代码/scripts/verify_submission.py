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
    check("Docker Compose 全栈 16 服务", req_svcs <= svcs, f"包含 {len(svcs)} 个服务，缺少 {sorted(req_svcs - svcs)}")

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
    raw = pdf.read_bytes() if pdf.exists() else b""
    pages = len(re.findall(rb"/Type\s*/Page\b", raw))
    check("OpenSpec 与主报告", docs_ok and raw.startswith(b"%PDF-") and 0 < pages <= 40,
          f"OpenSpec 与 HTML={docs_ok}，主 PDF 页数={pages}（Chrome 导出）")

    # 5. .gitignore protects confidential raw dataset & .env
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
    check("保密数据与密钥防泄露 (.gitignore)", "data/raw/" in gi and ".env" in gi, "已忽略原始数据集与 .env")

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
    conn.close()
    expected = (314318, 283090, 900703, 41413, 7218, 1000, 6552, 6552)
    all_5 = (c_assets, c_derived, c_cal) == (39, 32, 185753) and tuple(counts.values()) == expected
    check("五类业务表与双模型行数", all_5, f"资产={c_assets}, 衍生表={c_derived}, 日历={c_cal:,}, {counts}")
    check("市场状态条件相关性矩阵", "by_regime" in corr and len(corr["by_regime"]) == 5, f"支持 {len(corr.get('by_regime', {}))} 种状态视图切换")

    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"\n=== 终审总计: {passed}/{len(checks)} 项通过（不含视频与现场验收） ===")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    if "--snapshot-tests" not in sys.argv:
        sys.exit(run_audit())

    # Use SQLite backup to include committed WAL pages. Keep test writes off the live volume.
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        original = Path(os.getenv("LOCAL_DB_PATH", "/app/data/warehouse/fintech_platform.db"))
        snapshot = Path(tmp) / "snapshot.db"
        source = sqlite3.connect(original.resolve().as_uri() + "?mode=ro", uri=True)
        target = sqlite3.connect(snapshot)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        os.environ.update(LOCAL_DB_PATH=str(snapshot), STORAGE_MODE="local", PYTHONPATH=str(ROOT),
                          COVERAGE_FILE=str(Path(tmp) / ".coverage"), PYTHONDONTWRITEBYTECODE="1")
        if run_audit():
            sys.exit(1)
        sys.stdout.flush()
        sys.exit(subprocess.call([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                  "--cov=pipeline", "--cov=services", "--cov=flink_jobs",
                                  "--cov-fail-under=31"], cwd=ROOT))

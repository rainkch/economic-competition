"""Check whether empty calendar releases affect features, states or risk scores on an isolated copy."""
from __future__ import annotations
from contextlib import closing, redirect_stdout
from pathlib import Path
import argparse
import json
import os
import runpy
import sqlite3
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TABLES = ("dws_daily_features", "ads_market_regime", "ads_quadrant_daily", "ads_fusion_signal",
          "dws_sentiment_daily")


def normalized(value):
    if isinstance(value, dict):
        return {k: normalized(v) for k, v in value.items() if k not in ("elapsed_sec", "updated_at")}
    if isinstance(value, list):
        return [normalized(v) for v in value]
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(os.getenv("LOCAL_DB_PATH", ROOT / "data/warehouse/fintech_platform.db")))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".json" or args.output.resolve() == args.source.resolve():
        parser.error("请选择独立的 JSON 输出路径")
    with tempfile.TemporaryDirectory(prefix="calendar-check-") as temp:
        snapshot = Path(temp) / "observed.db"
        source_uri = args.source.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True)) as src, closing(sqlite3.connect(snapshot)) as copy:
            src.backup(copy)
            removed = copy.execute("DELETE FROM dwd_macro_calendar WHERE fact_val IS NULL").rowcount
            if copy.execute("SELECT 1 FROM sqlite_master WHERE name='alert_feishu_target'").fetchone():
                copy.execute("DELETE FROM alert_feishu_target")
            copy.commit()
        os.environ.update(LOCAL_DB_PATH=str(snapshot), STORAGE_MODE="local", FEISHU_WEBHOOK_URL="",
                          FEISHU_WEBHOOK_SECRET="", REDIS_HOST="", LOCAL_MINIO_DIR=str(Path(temp)/"mirror"))
        from pipeline.database import DB_PATH
        if DB_PATH.resolve() != snapshot.resolve():
            raise RuntimeError("请使用独立的 python -m scripts.check_calendar_cutoff 进程")
        with redirect_stdout(sys.stderr):
            for entry in ("pipeline.feature_regime", "pipeline.multimodal_ablation"):
                runpy.run_module(entry, run_name="__main__")
        checks = {}
        with closing(sqlite3.connect(source_uri, uri=True)) as src:
            src.execute("ATTACH DATABASE ? AS alt", (snapshot.resolve().as_uri()+"?mode=ro",))
            for table in TABLES:
                def diff(left, right):
                    sql = f"SELECT count(*) FROM (SELECT * FROM {left}.{table} EXCEPT SELECT * FROM {right}.{table})"
                    return src.execute(sql).fetchone()[0]
                n, m = [src.execute(f"SELECT count(*) FROM {db}.{table}").fetchone()[0] for db in ("main", "alt")]
                if n != m:
                    raise ValueError(f"{table} 行数变化 {n} / {m}")
                checks[table] = [n, diff("main", "alt"), diff("alt", "main")]

            def read(db):
                rows = src.execute(f"SELECT diag_key,payload_json FROM {db}.ads_model_diagnostics")
                return {k: normalized(json.loads(v)) for k,v in rows}

            before, after = read("main"), read("alt")
            changes = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    result = {"removed": removed, "tables": checks, "diagnostics_total": len(before), "diagnostic_diff": changes}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    if changes or any(left or right for _, left, right in checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

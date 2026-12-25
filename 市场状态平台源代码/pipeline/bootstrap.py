"""Initialize a new Linux volume exactly once, never writing to the delivery snapshot."""
import hashlib
import os
import shutil
from pathlib import Path
from zipfile import ZipFile

from kafka.admin import KafkaAdminClient, NewTopic
from kafka.errors import TopicAlreadyExistsError

from pipeline.database import DB_PATH, RAW_DIR, db_cursor, init_database
from services.common.storage_adapters import MINIO_BUCKET, _get_minio_client, upload_report_object


def ensure_topics():
    client = KafkaAdminClient(bootstrap_servers=os.environ["KAFKA_BOOTSTRAP_SERVERS"])
    try:
        for topic in ("market.price.dwd", "market.features.dwd", "regime.alert.ads"):
            try:
                client.create_topics([NewTopic(topic, num_partitions=4, replication_factor=1)])
            except TopicAlreadyExistsError:
                pass
    finally:
        client.close()


def ensure_reports(db):
    client = _get_minio_client()
    if client is None:
        raise RuntimeError("MinIO is unavailable")
    with db_cursor(db) as cur:
        expected = {row[0] for row in cur.execute("SELECT object_key FROM dwd_research_reports")}
    if not expected:
        raise RuntimeError("No report metadata")
    missing = expected - {obj.object_name for obj in client.list_objects(MINIO_BUCKET)}
    if missing:
        by_hash = {key.split("_")[-1]: key for key in missing}
        with ZipFile(RAW_DIR / "全球资金信息摘要.zip") as archive:
            for info in archive.infolist():
                if not info.filename.lower().endswith(".md"):
                    continue
                data = archive.read(info)
                key = by_hash.get(hashlib.sha256(data).hexdigest()[:10] + ".md")
                if key in missing and upload_report_object(key, data).startswith("s3://"):
                    missing.remove(key)
    if missing:
        raise RuntimeError(f"{len(missing)} reports missing from MinIO. Check data/raw and MinIO.")
    print(f"[READY] {len(expected)} reports in MinIO")


def initialize(db):
    from pipeline.feature_regime import evaluate_alert_rules, run_feature_and_regime_pipeline
    from pipeline.ingest_all import mirror_warehouse, run_full_ingestion
    from pipeline.quadrant_state import rebuild

    seed = Path("/app/seed") / DB_PATH.name
    if seed.is_file() and seed.stat().st_size:
        wal = seed.with_name(seed.name + "-wal")
        if wal.exists() and wal.stat().st_size:
            raise RuntimeError("Close the local warehouse writer and checkpoint the seed WAL before copying.")
        print("[INIT] Copying read-only warehouse to Docker volume")
        shutil.copyfile(seed, db)
        with db_cursor(db) as cur:
            cur.execute("DELETE FROM sys_user")
            cur.execute("DELETE FROM alert_event WHERE rule_code='R_QUADRANT_STAGFLATION'")
        init_database(db)
        print("[INIT] Rebuilding quadrant states from snapshot")
        rebuild(db)
        evaluate_alert_rules(db, only_rule="R_QUADRANT_STAGFLATION")
        mirrors = mirror_warehouse(db)
    elif (RAW_DIR / "目标资产价格变量").is_dir():
        from pipeline.multimodal_ablation import run_multimodal_ablation_pipeline

        run_full_ingestion(db_path=db)
        run_feature_and_regime_pipeline(db_path=db)
        rebuild(db)
        run_multimodal_ablation_pipeline(db_path=db)
        # run_full_ingestion mirrors before the feature/regime tables exist, so mirror again once models are built.
        mirrors = mirror_warehouse(db)
    else:
        raise RuntimeError("Provide data/warehouse/fintech_platform.db or the five datasets in data/raw.")
    for key in ("mysql_mirror", "clickhouse_mirror"):
        if not mirrors[key]["synced"]:
            raise RuntimeError(f"{key} failed: {mirrors[key]}")
    ensure_reports(db)
    with db_cursor(db) as cur:
        row = cur.execute("SELECT count(*),max(trade_date) FROM ads_quadrant_daily").fetchone()
        if not row[0]:
            raise RuntimeError("No market states")
        print(f"[READY] {row[0]} states through {row[1]}")


def sync_spread_feature(db):
    """Older snapshots contain the time series but omitted its metadata."""
    from pipeline.feature_regime import FEATURE_REGISTRY
    from services.common.storage_adapters import mysql_execute

    row = next(f for f in FEATURE_REGISTRY if f[0] == "cn_us_spread_chg20")
    with db_cursor(db) as cur:
        if not cur.execute("SELECT 1 FROM dws_daily_features WHERE feature_code=? LIMIT 1", (row[0],)).fetchone():
            raise RuntimeError("Missing spread feature series")
        cur.execute("INSERT OR IGNORE INTO meta_feature(feature_code,feature_name,feature_group,formula_desc) VALUES(?,?,?,?)", row)
    if mysql_execute("INSERT IGNORE INTO meta_feature(feature_code,feature_name,feature_group,formula_desc) VALUES(%s,%s,%s,%s)", row) is None:
        raise RuntimeError("Cannot synchronize feature registry")


def main():
    ensure_topics()
    if DB_PATH.exists():
        ensure_reports(DB_PATH)
        sync_spread_feature(DB_PATH)
        print("[READY] Reusing initialized warehouse")
        return
    # A failed import must never look like a completed warehouse on retry.
    stage = DB_PATH.with_suffix(".building")
    for suffix in ("", "-wal", "-shm"):
        Path(str(stage) + suffix).unlink(missing_ok=True)
    initialize(stage)
    sync_spread_feature(stage)
    with db_cursor(stage) as cur:
        if cur.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
            raise RuntimeError("Warehouse is busy")
    stage.replace(DB_PATH)
    print("[READY] Warehouse initialized")


if __name__ == "__main__":
    main()

"""Initialize a new Linux volume exactly once, never writing to the delivery snapshot."""
import hashlib
import os
import shutil
from pathlib import Path

from kafka.admin import KafkaAdminClient, NewTopic
from kafka.errors import TopicAlreadyExistsError

from pipeline.database import DB_PATH, MINIO_MIRROR_DIR, RAW_DIR, db_cursor, init_database
from pipeline.model_upgrade import refresh_models
from pipeline.portfolio import VERSION
from pipeline.report_archive import report_bytes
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
    MINIO_MIRROR_DIR.mkdir(parents=True, exist_ok=True)
    archive = RAW_DIR / "全球资金信息摘要.zip"
    # A seed-only deployment may have MinIO objects but an empty local mirror.
    if not archive.is_file():
        for key in expected - missing:
            if Path(key).name != key or not key.endswith(".md"):
                raise ValueError("Invalid report key")
            path = MINIO_MIRROR_DIR / key
            suffix = key.split("_")[-1]
            if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()[:10] + ".md" == suffix:
                continue
            stream = client.get_object(MINIO_BUCKET, key)
            try:
                data = stream.read()
            finally:
                stream.close()
                stream.release_conn()
            if hashlib.sha256(data).hexdigest()[:10] + ".md" != suffix:
                raise RuntimeError("Unexpected report hash in MinIO")
            path.write_bytes(data)
    for key, data in report_bytes(expected, MINIO_MIRROR_DIR, archive):
        if key in missing:
            if upload_report_object(key, data).startswith("s3://"):
                missing.remove(key)
        else:
            path = MINIO_MIRROR_DIR / key
            if not path.is_file() or path.read_bytes() != data:
                path.write_bytes(data)
    if missing:
        raise RuntimeError(f"{len(missing)} reports missing from MinIO. Check data/raw and MinIO.")
    print(f"[READY] {len(expected)} reports in MinIO")


def initialize(db):
    from pipeline.feature_regime import run_feature_and_regime_pipeline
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
            # Private delivery settings belong to the original installation.
            for table in ("alert_feishu_target", "alert_feishu_log", "alert_dispatch_log"):
                if cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    cur.execute(f"DELETE FROM {table}")
        init_database(db)
        ensure_reports(db)
        refresh_models(db)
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
    if not seed.is_file() or not seed.stat().st_size:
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


def record_mirror_version(db):
    with db_cursor(db) as cur:
        cur.execute("CREATE TABLE IF NOT EXISTS runtime_release (component TEXT PRIMARY KEY, version TEXT)")
        cur.execute("INSERT OR REPLACE INTO runtime_release VALUES ('models', ?)", (VERSION,))


def refresh_existing(db, seed):
    """Preserve operational tables in a reused volume. Retry any unfinished mirrors on boot."""
    from services.common.storage_adapters import mysql_execute, sync_prices_to_clickhouse

    changed = refresh_models(db, seed)
    with db_cursor(db) as cur:
        cur.execute("CREATE TABLE IF NOT EXISTS runtime_release (component TEXT PRIMARY KEY, version TEXT)")
        done = cur.execute("SELECT version FROM runtime_release WHERE component='models'").fetchone()
        if not changed and done and done[0] == VERSION:
            return
        cur.execute("DELETE FROM runtime_release WHERE component='models'")
        features = cur.execute(
            "SELECT feature_code,feature_name,feature_group,formula_desc,version,importance_score "
            "FROM meta_feature WHERE feature_code IN (SELECT DISTINCT feature_code FROM dws_daily_features)"
        ).fetchall()
    for row in features:
        if mysql_execute(
            "INSERT INTO meta_feature(feature_code,feature_name,feature_group,formula_desc,version,importance_score) "
            "VALUES(%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE feature_name=VALUES(feature_name),"
            "feature_group=VALUES(feature_group),formula_desc=VALUES(formula_desc),"
            "version=VALUES(version),importance_score=VALUES(importance_score)", tuple(row)
        ) is None:
            raise RuntimeError("Cannot synchronize the model feature registry")
    result = sync_prices_to_clickhouse([], db, model_only=True)
    expected = {"dws_sentiment_daily", "dws_daily_features", "ads_market_regime", "ads_quadrant_daily"}
    if not result.get("synced") or set(result.get("tables", {})) != expected:
        raise RuntimeError(f"Cannot synchronize model tables: {result}")
    record_mirror_version(db)


def record_origin(db, origin):
    with db_cursor(db) as cur:
        cur.execute("INSERT OR REPLACE INTO runtime_release VALUES ('warehouse_origin', ?)", (origin,))
        last = cur.execute("SELECT MAX(trade_date) FROM ads_market_regime").fetchone()[0]
    print(f"[READY] Warehouse={origin} | model={VERSION} | as_of={last}")


def main():
    ensure_topics()
    if DB_PATH.exists():
        ensure_reports(DB_PATH)
        refresh_existing(DB_PATH, Path("/app/seed") / DB_PATH.name)
        sync_spread_feature(DB_PATH)
        record_origin(DB_PATH, "volume")
        return
    # A failed import must never look like a completed warehouse on retry.
    stage = DB_PATH.with_suffix(".building")
    for suffix in ("", "-wal", "-shm"):
        Path(str(stage) + suffix).unlink(missing_ok=True)
    initialize(stage)
    sync_spread_feature(stage)
    record_mirror_version(stage)
    seed = Path("/app/seed") / DB_PATH.name
    record_origin(stage, "seed" if seed.is_file() and seed.stat().st_size else "raw")
    with db_cursor(stage) as cur:
        if cur.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
            raise RuntimeError("Warehouse is busy")
    stage.replace(DB_PATH)
    print("[READY] Warehouse initialized")


if __name__ == "__main__":
    main()

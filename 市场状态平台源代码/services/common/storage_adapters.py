"""Dual-mode Distributed Storage & Middleware Adapters (Docker: MySQL/ClickHouse/MinIO/Kafka; Local: SQLite/Filesystem)."""
from __future__ import annotations

import io
import json
import os
import sqlite3
import socket
import threading
from datetime import date, datetime
from itertools import groupby
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pipeline.database import DB_PATH, MINIO_MIRROR_DIR, db_cursor

STORAGE_MODE = os.getenv("STORAGE_MODE", "local").lower()
MINIO_BUCKET = os.getenv("MINIO_BUCKET", "research-reports")

_minio_client = None
_kafka_producer = None
_ch_local = threading.local()


def is_docker_mode() -> bool:
    return os.getenv("STORAGE_MODE", "local").lower() == "docker"


def _to_date(val: Any) -> Optional[date]:
    if val is None or val == "":
        return None
    if isinstance(val, date):
        return val
    s = str(val).strip()[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _json_ready(val: Any) -> Any:
    if isinstance(val, (date, datetime)):
        return val.isoformat()
    return val


# ==================== MinIO S3 Object Storage ====================
def _get_minio_client():
    global _minio_client
    if _minio_client is not None:
        return _minio_client
    endpoint = os.getenv("MINIO_ENDPOINT", "").strip()
    user = os.getenv("MINIO_ROOT_USER", "").strip()
    pwd = os.getenv("MINIO_ROOT_PASSWORD", "").strip()
    if not (is_docker_mode() and endpoint and user and pwd):
        return None
    try:
        from minio import Minio

        client = Minio(endpoint, access_key=user, secret_key=pwd, secure=False)
        if not client.bucket_exists(MINIO_BUCKET):
            client.make_bucket(MINIO_BUCKET)
        _minio_client = client
        return _minio_client
    except Exception:
        return None


def upload_report_object(object_key: str, raw_bytes: bytes, mirror_dir: Path = MINIO_MIRROR_DIR) -> str:
    """Persist report Markdown to MinIO S3 when in docker mode, and always keep local mirror fallback."""
    mirror_dir.mkdir(parents=True, exist_ok=True)
    (mirror_dir / object_key).write_bytes(raw_bytes)
    client = _get_minio_client()
    if client is not None:
        try:
            client.put_object(
                MINIO_BUCKET,
                object_key,
                io.BytesIO(raw_bytes),
                length=len(raw_bytes),
                content_type="text/markdown; charset=utf-8",
            )
            return f"s3://{MINIO_BUCKET}/{object_key}"
        except Exception:
            pass
    return f"local://{object_key}"


def read_report_objects(keys, mirror_dir: Path = MINIO_MIRROR_DIR, archive: Optional[Path] = None) -> Dict[str, str]:
    """Return verified Markdown by key. Recover all missing objects in one pass through the ZIP."""
    import hashlib
    from zipfile import BadZipFile
    from pipeline.report_archive import report_bytes, report_digest

    client = _get_minio_client()
    contents = {}
    remaining = set(keys)
    for key in sorted(remaining):
        digest = report_digest(key)
        if client is None:
            continue
        resp = None
        try:
            resp = client.get_object(MINIO_BUCKET, key)
            data = resp.read()
            if hashlib.sha256(data).hexdigest()[:10] == digest:
                contents[key] = data.decode("utf-8", errors="replace")
                remaining.remove(key)
        except Exception:
            # The validated mirror and the original archive are independent fallbacks.
            pass
        finally:
            if resp is not None:
                try:
                    resp.close()
                    resp.release_conn()
                except Exception:
                    pass
    try:
        for key, raw in report_bytes(remaining, mirror_dir, archive):
            contents[key] = raw.decode("utf-8", errors="replace")
    except (OSError, RuntimeError, BadZipFile):
        # Callers expose a separate, explicitly marked summary for unavailable objects.
        pass
    return contents


def read_report_object(object_key: str, mirror_dir: Path = MINIO_MIRROR_DIR) -> Optional[str]:
    return read_report_objects([object_key], mirror_dir).get(object_key)


# ==================== MySQL 8.0 Live Client & Full 7-Table Sync ====================
def _mysql_conn():
    host = os.getenv("MYSQL_HOST", "").strip()
    pwd = os.getenv("MYSQL_PASSWORD", "").strip()
    if not (is_docker_mode() and host and pwd):
        return None
    import pymysql
    from pymysql.cursors import DictCursor

    return pymysql.connect(
        host=host,
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv("MYSQL_USER", "fintech_user"),
        password=pwd,
        database=os.getenv("MYSQL_DATABASE", "fintech_regime"),
        charset="utf8mb4",
        cursorclass=DictCursor,
        connect_timeout=3,
        read_timeout=5,
        write_timeout=5,
        autocommit=True,
    )


def mysql_query_all(sql: str, params: Sequence[Any] = ()) -> Optional[List[Dict[str, Any]]]:
    """Execute parameterized SELECT against MySQL 8.0 in docker mode; return None if unavailable."""
    conn = None
    try:
        conn = _mysql_conn()
        if conn is None:
            return None
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
            out = []
            for r in rows:
                out.append({k: (_json_ready(v) if not isinstance(v, (int, float, str, type(None))) else v) for k, v in r.items()})
            return out
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def mysql_execute(sql: str, params: Sequence[Any] = ()) -> Optional[int]:
    """Execute parameterized INSERT/UPDATE/DELETE against MySQL 8.0 in docker mode."""
    conn = None
    try:
        conn = _mysql_conn()
        if conn is None:
            return None
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            return cur.rowcount
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def sync_metadata_to_mysql(dim_assets: Sequence[Tuple], db_path: Path = DB_PATH) -> Dict[str, Any]:
    """Sync ALL 7 operational & metadata tables into MySQL 8.0 when STORAGE_MODE=docker."""
    conn = None
    try:
        conn = _mysql_conn()
        if conn is None:
            return {"synced": False, "mode": "local_sqlite"}

        table_counts: Dict[str, int] = {}
        with conn.cursor() as mcur:
            # 1. dim_asset
            mcur.execute("DELETE FROM dim_asset")
            if dim_assets:
                mcur.executemany(
                    """
                    INSERT INTO dim_asset
                    (asset_code, asset_name, asset_class, field_type, trading_calendar,
                     start_date, end_date, record_count, remark)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    list(dim_assets),
                )
            table_counts["dim_asset"] = len(dim_assets)

            if db_path and Path(db_path).exists():
                with db_cursor(db_path) as scur:
                    # 2. dq_audit_report
                    dq_rows = [
                        (
                            r["batch_id"],
                            r["dataset_category"],
                            r["source_file"],
                            r["source_sha256"],
                            int(r["input_rows"]),
                            int(r["accepted_rows"]),
                            int(r["quarantined_rows"]),
                            int(r["duplicate_rows"]),
                            int(r["missing_gaps"]),
                            float(r["completeness_pct"]),
                            r["repair_suggestion"] or "[]",
                            int(r["is_deleted"]),
                        )
                        for r in scur.execute("SELECT * FROM dq_audit_report").fetchall()
                    ]
                    mcur.execute("DELETE FROM dq_audit_report")
                    if dq_rows:
                        mcur.executemany(
                            """
                            INSERT INTO dq_audit_report
                            (batch_id, dataset_category, source_file, source_sha256, input_rows,
                             accepted_rows, quarantined_rows, duplicate_rows, missing_gaps,
                             completeness_pct, repair_suggestion, is_deleted)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            """,
                            dq_rows,
                        )
                    table_counts["dq_audit_report"] = len(dq_rows)

                    # 3. data_lineage
                    lin_rows = [
                        (r["source_node"], r["source_layer"], r["target_node"], r["target_layer"], r["transform_desc"], int(r["is_deleted"]))
                        for r in scur.execute("SELECT * FROM data_lineage").fetchall()
                    ]
                    mcur.execute("DELETE FROM data_lineage")
                    if lin_rows:
                        mcur.executemany(
                            """
                            INSERT INTO data_lineage
                            (source_node, source_layer, target_node, target_layer, transform_desc, is_deleted)
                            VALUES (%s, %s, %s, %s, %s, %s)
                            """,
                            lin_rows,
                        )
                    table_counts["data_lineage"] = len(lin_rows)

                    # 4. meta_feature
                    feat_rows = [
                        (
                            r["feature_code"],
                            r["feature_name"],
                            r["feature_group"],
                            r["formula_desc"],
                            r["version"],
                            float(r["importance_score"] or 0.0),
                            int(r["is_deleted"]),
                        )
                        for r in scur.execute("SELECT * FROM meta_feature").fetchall()
                    ]
                    mcur.execute("DELETE FROM meta_feature")
                    if feat_rows:
                        mcur.executemany(
                            """
                            INSERT INTO meta_feature
                            (feature_code, feature_name, feature_group, formula_desc, version, importance_score, is_deleted)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)
                            """,
                            feat_rows,
                        )
                    table_counts["meta_feature"] = len(feat_rows)

                    # 5. alert_rule
                    rule_rows = [
                        (
                            r["rule_code"],
                            r["rule_name"],
                            r["severity"],
                            r["condition_json"] or "{}",
                            int(r["enabled"]),
                            int(r["is_deleted"]),
                        )
                        for r in scur.execute("SELECT * FROM alert_rule").fetchall()
                    ]
                    mcur.execute("DELETE FROM alert_rule")
                    if rule_rows:
                        mcur.executemany(
                            """
                            INSERT INTO alert_rule
                            (rule_code, rule_name, severity, condition_json, enabled, is_deleted)
                            VALUES (%s, %s, %s, %s, %s, %s)
                            """,
                            rule_rows,
                        )
                    table_counts["alert_rule"] = len(rule_rows)

                    # 6. alert_event (preserve explicit id so /events/{id}/ack matches)
                    ev_rows = [
                        (
                            int(r["id"]),
                            r["rule_code"],
                            str(r["trade_date"])[:10],
                            r["severity"],
                            r["title"],
                            r["detail_json"] or "{}",
                            int(r["acknowledged"]),
                            int(r["is_deleted"]),
                        )
                        for r in scur.execute("SELECT * FROM alert_event").fetchall()
                    ]
                    mcur.execute("DELETE FROM alert_event")
                    if ev_rows:
                        mcur.executemany(
                            """
                            INSERT INTO alert_event
                            (id, rule_code, trade_date, severity, title, detail_json, acknowledged, is_deleted)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                            """,
                            ev_rows,
                        )
                    table_counts["alert_event"] = len(ev_rows)

                    # 7. sys_user
                    usr_rows = [
                        (r["username"], r["password_hash"], r["role"], int(r["is_deleted"]))
                        for r in scur.execute("SELECT * FROM sys_user").fetchall()
                    ]
                    mcur.execute("DELETE FROM sys_user")
                    if usr_rows:
                        mcur.executemany(
                            """
                            INSERT INTO sys_user (username, password_hash, role, is_deleted)
                            VALUES (%s, %s, %s, %s)
                            """,
                            usr_rows,
                        )
                    table_counts["sys_user"] = len(usr_rows)

        return {
            "synced": True,
            "tables": table_counts,
            "rows": sum(table_counts.values()),
            "target": f"mysql://{os.getenv('MYSQL_HOST', 'mysql')}",
        }
    except Exception as exc:
        return {"synced": False, "error": str(exc)}
    finally:
        if conn is not None:
            conn.close()


# ==================== ClickHouse 24.8 Live Client & Full 7-Table Sync ====================
def _clickhouse_client():
    host = os.getenv("CLICKHOUSE_HOST", "").strip()
    pwd = os.getenv("CLICKHOUSE_PASSWORD", "").strip()
    if not (is_docker_mode() and host and pwd):
        return None
    client = getattr(_ch_local, "client", None)
    if client is not None:
        return client
    import clickhouse_connect

    client = clickhouse_connect.get_client(
        host=host,
        port=int(os.getenv("CLICKHOUSE_PORT", "8123")),
        username=os.getenv("CLICKHOUSE_USER", "default"),
        password=pwd,
        database=os.getenv("CLICKHOUSE_DB", "fintech_ts"),
        connect_timeout=4,
        send_receive_timeout=15,
    )
    _ch_local.client = client
    return client


def clickhouse_query_all(sql: str, parameters: Optional[Dict[str, Any]] = None) -> Optional[List[Dict[str, Any]]]:
    """Execute parameterized SELECT against ClickHouse 24.8 in docker mode; return None if unavailable."""
    try:
        client = _clickhouse_client()
        if client is None:
            return None
        res = client.query(sql, parameters=parameters or {})
        cols = list(res.column_names)
        out = []
        for row in res.result_rows:
            out.append({c: _json_ready(v) for c, v in zip(cols, row)})
        return out
    except Exception:
        _ch_local.client = None
        return None


def _ch_insert_partitioned(client, table: str, rows: Sequence[Tuple], columns: List[str], date_idx: int = 0) -> int:
    client.command(f"TRUNCATE TABLE IF EXISTS {table}")
    if not rows:
        return 0
    settings = {"max_partitions_per_insert_block": 1000}
    sorted_rows = sorted(rows, key=lambda r: str(r[date_idx]))
    for _, yr_grp in groupby(sorted_rows, key=lambda r: str(r[date_idx])[:4]):
        grp_list = list(yr_grp)
        for i in range(0, len(grp_list), 50_000):
            client.insert(table, grp_list[i : i + 50_000], column_names=columns, settings=settings)
    return len(rows)


def _exchange_derived(client, table, rows, columns):
    """Leave each previous table available until its entire replacement has been verified."""
    from uuid import uuid4

    if table not in {"dws_sentiment_daily", "dws_daily_features", "ads_market_regime", "ads_quadrant_daily"} or not rows:
        raise ValueError("Expected a non-empty derived table")
    stage = f"{table}_refresh_{uuid4().hex}"
    client.command(f"CREATE TABLE {stage} AS {table}")
    try:
        count = _ch_insert_partitioned(client, stage, rows, columns)
        if client.query(f"SELECT count() FROM {stage}").result_rows[0][0] != count:
            raise RuntimeError(f"Failed count check for {table}")
        client.command(f"EXCHANGE TABLES {table} AND {stage}")
        return count
    finally:
        client.command(f"DROP TABLE IF EXISTS {stage}")


def sync_prices_to_clickhouse(price_rows: Sequence[Tuple], db_path: Path = DB_PATH, *, model_only=False) -> Dict[str, Any]:
    """Mirror the warehouse or only the four derived series during a version upgrade."""
    try:
        client = _clickhouse_client()
        if client is None:
            return {"synced": False, "mode": "local_sqlite"}

        # Ensure ads_quadrant_daily exists even if an older ClickHouse volume was reused
        client.command(
            """
            CREATE TABLE IF NOT EXISTS ads_quadrant_daily (
                trade_date Date,
                regime_id Int8,
                regime_label LowCardinality(String),
                prob_r0 Float64,
                prob_r1 Float64,
                prob_r2 Float64,
                prob_r3 Float64,
                confidence Float64,
                growth Float64,
                inflation Float64,
                growth_sign Int8,
                inflation_sign Int8,
                growth_inputs Int16,
                inflation_inputs Int16,
                dataset_split LowCardinality(String),
                model LowCardinality(String),
                ingested_at DateTime DEFAULT now()
            ) ENGINE = ReplacingMergeTree(ingested_at)
            PARTITION BY toYYYYMM(trade_date)
            ORDER BY (trade_date)
            """
        )

        table_counts: Dict[str, int] = {}

        if not model_only:
            # 1. dwd_asset_price
            p_formatted = [
                (_to_date(r[0]), str(r[1]), str(r[2]), str(r[3]), str(r[4]), float(r[5]), float(r[6]) if r[6] is not None else None)
                for r in price_rows
                if _to_date(r[0]) is not None
            ]
            table_counts["dwd_asset_price"] = _ch_insert_partitioned(
                client,
                "dwd_asset_price",
                p_formatted,
                ["trade_date", "asset_code", "asset_name", "asset_class", "field_type", "value", "daily_return"],
            )

        if db_path and Path(db_path).exists():
            with db_cursor(db_path) as scur:
                if not model_only:
                    # 2. dwd_derived_indicator (283k rows)
                    drv = [
                        (_to_date(r[0]), str(r[1]), str(r[2]), float(r[3]), str(r[4] or ""))
                        for r in scur.execute("SELECT trade_date, sheet_name, series_name, value, unit FROM dwd_derived_indicator").fetchall()
                        if _to_date(r[0]) is not None
                    ]
                    table_counts["dwd_derived_indicator"] = _ch_insert_partitioned(
                        client, "dwd_derived_indicator", drv, ["trade_date", "sheet_name", "series_name", "value", "unit"]
                    )

                    # 3. dwd_macro_calendar (185k rows)
                    cal = [
                        (
                            _to_date(r[0]),
                            str(r[1] or ""),
                            int(r[2] if r[2] is not None else -1),
                            str(r[3]),
                            float(r[4]) if r[4] is not None else None,
                            float(r[5]) if r[5] is not None else None,
                            float(r[6]) if r[6] is not None else None,
                            float(r[7]) if r[7] is not None else None,
                        )
                        for r in scur.execute(
                            "SELECT occur_date, occur_time, country_code, indicator_name, former_val, forecast_val, fact_val, surprise FROM dwd_macro_calendar"
                        ).fetchall()
                        if _to_date(r[0]) is not None
                    ]
                    table_counts["dwd_macro_calendar"] = _ch_insert_partitioned(
                        client,
                        "dwd_macro_calendar",
                        cal,
                        ["occur_date", "occur_time", "country_code", "indicator_name", "former_val", "forecast_val", "fact_val", "surprise"],
                    )

                publish = _exchange_derived if model_only else _ch_insert_partitioned
                # 4. dws_sentiment_daily
                sent = [
                    (_to_date(r[0]), str(r[1]), int(r[2]), float(r[3]), float(r[4]), float(r[5]), float(r[6]))
                    for r in scur.execute(
                        "SELECT trade_date, source_type, doc_count, avg_sentiment, pos_ratio, neg_ratio, engagement_score FROM dws_sentiment_daily"
                    ).fetchall()
                    if _to_date(r[0]) is not None
                ]
                table_counts["dws_sentiment_daily"] = publish(
                    client,
                    "dws_sentiment_daily",
                    sent,
                    ["trade_date", "source_type", "doc_count", "avg_sentiment", "pos_ratio", "neg_ratio", "engagement_score"],
                )

                # 5. dws_daily_features
                feats = [
                    (_to_date(r[0]), str(r[1]), float(r[2]), float(r[3]) if r[3] is not None else None)
                    for r in scur.execute("SELECT trade_date, feature_code, feature_value, zscore_value FROM dws_daily_features").fetchall()
                    if _to_date(r[0]) is not None
                ]
                table_counts["dws_daily_features"] = publish(
                    client, "dws_daily_features", feats, ["trade_date", "feature_code", "feature_value", "zscore_value"]
                )

                # 6. ads_market_regime
                reg = [
                    (
                        _to_date(r[0]),
                        int(r[1]),
                        str(r[2]),
                        float(r[3]),
                        float(r[4]),
                        float(r[5]),
                        float(r[6]),
                        float(r[7]),
                        str(r[8]),
                        str(r[9]),
                    )
                    for r in scur.execute(
                        "SELECT trade_date, regime_id, regime_label, prob_r0, prob_r1, prob_r2, prob_r3, confidence, dataset_split, model_version FROM ads_market_regime"
                    ).fetchall()
                    if _to_date(r[0]) is not None
                ]
                table_counts["ads_market_regime"] = publish(
                    client,
                    "ads_market_regime",
                    reg,
                    ["trade_date", "regime_id", "regime_label", "prob_r0", "prob_r1", "prob_r2", "prob_r3", "confidence", "dataset_split", "model_version"],
                )

                # 7. ads_quadrant_daily
                has_quad = scur.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='ads_quadrant_daily'").fetchone()[0]
                if has_quad:
                    quad = [
                        (
                            _to_date(r[0]),
                            int(r[1]),
                            str(r[2]),
                            float(r[3]),
                            float(r[4]),
                            float(r[5]),
                            float(r[6]),
                            float(r[7]),
                            float(r[8]),
                            float(r[9]),
                            int(r[10]),
                            int(r[11]),
                            int(r[12]),
                            int(r[13]),
                            str(r[14]),
                            str(r[15]),
                        )
                        for r in scur.execute(
                            "SELECT trade_date, regime_id, regime_label, prob_r0, prob_r1, prob_r2, prob_r3, confidence, growth, inflation, growth_sign, inflation_sign, growth_inputs, inflation_inputs, dataset_split, model FROM ads_quadrant_daily"
                        ).fetchall()
                        if _to_date(r[0]) is not None
                    ]
                    table_counts["ads_quadrant_daily"] = publish(
                        client,
                        "ads_quadrant_daily",
                        quad,
                        [
                            "trade_date",
                            "regime_id",
                            "regime_label",
                            "prob_r0",
                            "prob_r1",
                            "prob_r2",
                            "prob_r3",
                            "confidence",
                            "growth",
                            "inflation",
                            "growth_sign",
                            "inflation_sign",
                            "growth_inputs",
                            "inflation_inputs",
                            "dataset_split",
                            "model",
                        ],
                    )

        return {
            "synced": True,
            "tables": table_counts,
            "rows": sum(table_counts.values()),
            "target": f"clickhouse://{os.getenv('CLICKHOUSE_HOST', 'clickhouse')}",
        }
    except Exception as exc:
        _ch_local.client = None
        return {"synced": False, "error": str(exc)}


# ==================== Kafka Event Publisher (Docker Mode) ====================
def publish_kafka_event(topic: str, payload: Dict[str, Any]) -> bool:
    """Publish real-time tick / CEP alert to Kafka in docker mode (no-op in local mode)."""
    global _kafka_producer
    bootstrap = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "").strip()
    if not (is_docker_mode() and bootstrap):
        return False
    try:
        if _kafka_producer is None:
            from kafka import KafkaProducer

            _kafka_producer = KafkaProducer(
                bootstrap_servers=bootstrap.split(","),
                value_serializer=lambda v: json.dumps(v, ensure_ascii=False).encode("utf-8"),
                request_timeout_ms=1500,
                max_block_ms=1500,
            )
        key = str(payload["asset_code"]).encode("utf-8") if "asset_code" in payload else None
        _kafka_producer.send(topic, payload, key=key)
        return True
    except Exception:
        return False


# ==================== Live Middleware Health Probe ====================
def _tcp_probe(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def probe_middleware_status() -> Dict[str, Any]:
    """Return honest runtime status & table population counts of distributed middleware stack."""
    mode = "docker" if is_docker_mode() else "local"
    if mode != "docker":
        try:
            if not DB_PATH.is_file():
                raise FileNotFoundError("Missing warehouse")
            with db_cursor(DB_PATH) as cur:
                expected = {r[0] for r in cur.execute("SELECT object_key FROM dwd_research_reports")}
                warehouse = bool(cur.execute("SELECT 1 FROM ads_market_regime LIMIT 1").fetchone())
            mirrors = {p.name for p in MINIO_MIRROR_DIR.glob("*.md") if p.is_file()}
            present = len(expected & mirrors)
        except (OSError, sqlite3.Error):
            expected, warehouse, present = set(), False, 0
        return {
            "storage_mode": "local",
            "components": [
                {"name": "SQLite WAL + FTS5 Warehouse", "role": "Unified Local Store", "status": "ACTIVE" if warehouse else "MISSING"},
                {"name": "L1 In-Memory TTL Cache", "role": "Hot Feature & API Cache", "status": "ACTIVE"},
                {"name": "Local MinIO Mirror", "role": f"{present:,} / {len(expected):,} Research MDs", "status": "ACTIVE" if expected and present == len(expected) else "INCOMPLETE"},
                {"name": "MySQL / ClickHouse / Redis / Kafka", "role": "Docker Distributed Stack", "status": "STANDBY (Set STORAGE_MODE=docker)"},
            ],
        }
    checks = [
        ("MySQL 8.0", "Metadata, DQ, Lineage, Rules & RBAC (7 Tables)", os.getenv("MYSQL_HOST", "mysql"), int(os.getenv("MYSQL_PORT", "3306"))),
        ("ClickHouse 24.8", "Partitioned Time-Series & Regimes (7 Tables)", os.getenv("CLICKHOUSE_HOST", "clickhouse"), int(os.getenv("CLICKHOUSE_PORT", "8123"))),
        ("Redis 7.4", "L2 Distributed Cache & Live Features", os.getenv("REDIS_HOST", "redis"), int(os.getenv("REDIS_PORT", "6379"))),
        ("MinIO S3", "Unstructured Research MDs (1,000 Objects)", os.getenv("MINIO_ENDPOINT", "minio:9000").split(":")[0], int(os.getenv("MINIO_ENDPOINT", "minio:9000").split(":")[-1])),
        ("Kafka 3.8", "Real-Time Event Bus (4 Partitions)", os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092").split(":")[0], int(os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092").split(":")[-1])),
    ]
    comps = []
    for name, role, host, port in checks:
        ok = _tcp_probe(host, port)
        comps.append({"name": name, "role": role, "endpoint": f"{host}:{port}", "status": "UP" if ok else "UNREACHABLE"})
    return {"storage_mode": "docker", "components": comps}

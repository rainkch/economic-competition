"""Dual-mode Distributed Storage & Middleware Adapters (Docker: MySQL/ClickHouse/MinIO/Kafka; Local: SQLite/Filesystem)."""
from __future__ import annotations

import io
import json
import os
import socket
from datetime import date
from itertools import groupby
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pipeline.database import MINIO_MIRROR_DIR

STORAGE_MODE = os.getenv("STORAGE_MODE", "local").lower()
MINIO_BUCKET = os.getenv("MINIO_BUCKET", "research-reports")

_minio_client = None
_kafka_producer = None


def is_docker_mode() -> bool:
    return os.getenv("STORAGE_MODE", "local").lower() == "docker"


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


def read_report_object(object_key: str, mirror_dir: Path = MINIO_MIRROR_DIR) -> Optional[str]:
    """Read report Markdown from MinIO S3 in docker mode, falling back cleanly to local mirror."""
    client = _get_minio_client()
    if client is not None:
        resp = None
        try:
            resp = client.get_object(MINIO_BUCKET, object_key)
            return resp.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        finally:
            if resp is not None:
                try:
                    resp.close()
                    resp.release_conn()
                except Exception:
                    pass
    md_path = mirror_dir / object_key
    if md_path.exists():
        return md_path.read_text(encoding="utf-8", errors="replace")
    return None


# ==================== MySQL Metadata Mirror (Docker Mode) ====================
def sync_metadata_to_mysql(dim_assets: Sequence[Tuple]) -> Dict[str, Any]:
    """Mirror dim_asset catalog into MySQL 8.0 when STORAGE_MODE=docker."""
    host = os.getenv("MYSQL_HOST", "").strip()
    pwd = os.getenv("MYSQL_PASSWORD", "").strip()
    if not (is_docker_mode() and host and pwd):
        return {"synced": False, "mode": "local_sqlite"}
    try:
        import pymysql

        conn = pymysql.connect(
            host=host,
            port=int(os.getenv("MYSQL_PORT", "3306")),
            user=os.getenv("MYSQL_USER", "fintech_user"),
            password=pwd,
            database=os.getenv("MYSQL_DATABASE", "fintech_regime"),
            connect_timeout=5,
            autocommit=True,
        )
        try:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO dim_asset
                    (asset_code, asset_name, asset_class, field_type, trading_calendar,
                     start_date, end_date, record_count, remark)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        asset_name=VALUES(asset_name),
                        end_date=VALUES(end_date),
                        record_count=VALUES(record_count)
                    """,
                    list(dim_assets),
                )
            return {"synced": True, "rows": len(dim_assets), "target": f"mysql://{host}"}
        finally:
            conn.close()
    except Exception as exc:
        return {"synced": False, "error": str(exc)}


# ==================== ClickHouse Time-Series Mirror (Docker Mode) ====================
def sync_prices_to_clickhouse(price_rows: Sequence[Tuple]) -> Dict[str, Any]:
    """Mirror partitioned time-series rows into ClickHouse MergeTree when STORAGE_MODE=docker."""
    host = os.getenv("CLICKHOUSE_HOST", "").strip()
    pwd = os.getenv("CLICKHOUSE_PASSWORD", "").strip()
    if not (is_docker_mode() and host and pwd):
        return {"synced": False, "mode": "local_sqlite"}
    try:
        import clickhouse_connect

        client = clickhouse_connect.get_client(
            host=host,
            port=int(os.getenv("CLICKHOUSE_PORT", "8123")),
            username=os.getenv("CLICKHOUSE_USER", "default"),
            password=pwd,
            database=os.getenv("CLICKHOUSE_DB", "fintech_ts"),
            connect_timeout=5,
        )
        client.command("TRUNCATE TABLE IF EXISTS dwd_asset_price")
        # ClickHouse partitions by month. A year touches at most 12 partitions.
        for _, year in groupby(sorted(price_rows, key=lambda r: r[0]), key=lambda r: str(r[0])[:4]):
            batch = [
                (date.fromisoformat(str(r[0])), r[1], r[2], r[3], r[4], float(r[5]),
                 float(r[6]) if r[6] is not None else None)
                for r in year
            ]
            client.insert(
                "dwd_asset_price",
                batch,
                column_names=["trade_date", "asset_code", "asset_name", "asset_class", "field_type", "value", "daily_return"],
            )
        return {"synced": True, "rows": len(price_rows), "target": f"clickhouse://{host}"}
    except Exception as exc:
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
        _kafka_producer.send(topic, payload, key=str(payload["asset_code"]).encode() if "asset_code" in payload else None)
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
    """Return honest runtime status of distributed middleware stack."""
    mode = "docker" if is_docker_mode() else "local"
    if mode != "docker":
        return {
            "storage_mode": "local",
            "components": [
                {"name": "SQLite WAL Warehouse", "role": "Unified Local Store", "status": "ACTIVE"},
                {"name": "L1 In-Memory TTL Cache", "role": "Hot Feature & API Cache", "status": "ACTIVE"},
                {"name": "Local MinIO Mirror", "role": "1,000 Research MDs", "status": "ACTIVE"},
                {"name": "MySQL / ClickHouse / Redis / Kafka", "role": "Docker Distributed Stack", "status": "STANDBY (Set STORAGE_MODE=docker)"},
            ],
        }
    checks = [
        ("MySQL 8.0", "Metadata & RBAC", os.getenv("MYSQL_HOST", "mysql"), int(os.getenv("MYSQL_PORT", "3306"))),
        ("ClickHouse 24.8", "Partitioned Time-Series", os.getenv("CLICKHOUSE_HOST", "clickhouse"), int(os.getenv("CLICKHOUSE_PORT", "8123"))),
        ("Redis 7.4", "L2 Distributed Cache", os.getenv("REDIS_HOST", "redis"), int(os.getenv("REDIS_PORT", "6379"))),
        ("MinIO S3", "Unstructured Research MDs", os.getenv("MINIO_ENDPOINT", "minio:9000").split(":")[0], int(os.getenv("MINIO_ENDPOINT", "minio:9000").split(":")[-1])),
        ("Kafka 3.8", "Real-Time Event Bus", os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092").split(":")[0], int(os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092").split(":")[-1])),
    ]
    comps = []
    for name, role, host, port in checks:
        ok = _tcp_probe(host, port)
        comps.append({"name": name, "role": role, "endpoint": f"{host}:{port}", "status": "UP" if ok else "UNREACHABLE"})
    return {"storage_mode": "docker", "components": comps}

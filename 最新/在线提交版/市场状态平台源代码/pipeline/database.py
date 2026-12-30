"""Unified SQLite + Docker storage helper with 100% parameterized queries."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
WAREHOUSE_DIR = DATA_DIR / "warehouse"
MINIO_MIRROR_DIR = Path(os.getenv("LOCAL_MINIO_DIR", str(DATA_DIR / "minio" / "research-reports")))
DB_PATH = Path(os.getenv("LOCAL_DB_PATH", str(WAREHOUSE_DIR / "fintech_platform.db")))


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt, hex_hash = stored.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return secrets.compare_digest(dk.hex(), hex_hash)
    except Exception:
        return False


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


@contextmanager
def db_cursor(db_path: Path = DB_PATH):
    conn = get_connection(db_path)
    try:
        cur = conn.cursor()
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
-- 1. Asset Master Catalog
CREATE TABLE IF NOT EXISTS dim_asset (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_code TEXT NOT NULL UNIQUE,
    asset_name TEXT NOT NULL,
    asset_class TEXT NOT NULL,
    field_type TEXT NOT NULL,
    trading_calendar TEXT DEFAULT '',
    start_date TEXT,
    end_date TEXT,
    record_count INTEGER DEFAULT 0,
    remark TEXT DEFAULT '',
    is_deleted INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL DEFAULT 'pipeline',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_by TEXT NOT NULL DEFAULT 'pipeline',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 2. DWD Asset Daily Prices & Yields (39 global assets)
CREATE TABLE IF NOT EXISTS dwd_asset_price (
    trade_date TEXT NOT NULL,
    asset_code TEXT NOT NULL,
    asset_name TEXT NOT NULL,
    asset_class TEXT NOT NULL,
    field_type TEXT NOT NULL,
    value REAL NOT NULL,
    daily_return REAL,
    PRIMARY KEY (asset_code, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_price_date ON dwd_asset_price(trade_date);
CREATE INDEX IF NOT EXISTS idx_price_class ON dwd_asset_price(asset_class);

-- 3. DWD Derived Indicators (指标集1 X01-X31 + 商品期货日成交额)
CREATE TABLE IF NOT EXISTS dwd_derived_indicator (
    trade_date TEXT NOT NULL,
    sheet_name TEXT NOT NULL,
    series_name TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT DEFAULT '',
    PRIMARY KEY (sheet_name, series_name, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_derived_sheet ON dwd_derived_indicator(sheet_name, series_name);

-- 4. DWD Macro Calendar Events (日历数据.xlsx ~180k rows)
CREATE TABLE IF NOT EXISTS dwd_macro_calendar (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    occur_date TEXT NOT NULL,
    occur_time TEXT DEFAULT '',
    country_code INTEGER,
    indicator_name TEXT NOT NULL,
    former_val REAL,
    forecast_val REAL,
    fact_val REAL,
    surprise REAL
);
CREATE INDEX IF NOT EXISTS idx_cal_date ON dwd_macro_calendar(occur_date);
CREATE INDEX IF NOT EXISTS idx_cal_country ON dwd_macro_calendar(country_code);

-- 5. DWS Daily Sentiment & Buzz (news / tech_x / wechat / report)
CREATE TABLE IF NOT EXISTS dws_sentiment_daily (
    trade_date TEXT NOT NULL,
    source_type TEXT NOT NULL,
    doc_count INTEGER NOT NULL DEFAULT 0,
    avg_sentiment REAL NOT NULL DEFAULT 0.0,
    pos_ratio REAL NOT NULL DEFAULT 0.0,
    neg_ratio REAL NOT NULL DEFAULT 0.0,
    engagement_score REAL NOT NULL DEFAULT 0.0,
    PRIMARY KEY (source_type, trade_date)
);

-- 6. Full News Corpus (~900k rows from 新闻.zip, title + cleaned body content) + Curated High-Signal Sample
CREATE TABLE IF NOT EXISTS dwd_news_full (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    news_id TEXT,
    publish_date TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT DEFAULT '',
    source TEXT DEFAULT '',
    stocks_json TEXT DEFAULT '',
    sentiment_score REAL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS idx_news_full_date ON dwd_news_full(publish_date DESC);
CREATE INDEX IF NOT EXISTS idx_news_full_src_date ON dwd_news_full(source, publish_date DESC, id DESC);
CREATE VIRTUAL TABLE IF NOT EXISTS dwd_news_fts USING fts5(
    title,
    content,
    content='dwd_news_full',
    content_rowid='id',
    tokenize='trigram'
);

CREATE TABLE IF NOT EXISTS dwd_news_sample (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    news_id TEXT,
    publish_date TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT DEFAULT '',
    stocks_json TEXT DEFAULT '',
    sentiment_score REAL DEFAULT 0.0,
    snippet TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_news_date ON dwd_news_sample(publish_date);

-- 7. Full Tech X Tweets (~41k rows from 科技.csv) + Curated Top Sample
CREATE TABLE IF NOT EXISTS dwd_tech_full (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tweet_id TEXT,
    publish_date TEXT NOT NULL,
    author TEXT NOT NULL,
    text TEXT NOT NULL,
    like_count INTEGER DEFAULT 0,
    retweet_count INTEGER DEFAULT 0,
    view_count INTEGER DEFAULT 0,
    sentiment_score REAL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS idx_tech_full_date ON dwd_tech_full(publish_date DESC);
CREATE INDEX IF NOT EXISTS idx_tech_full_views ON dwd_tech_full(view_count DESC);

CREATE TABLE IF NOT EXISTS dwd_tech_sample (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tweet_id TEXT,
    publish_date TEXT NOT NULL,
    author TEXT NOT NULL,
    text TEXT NOT NULL,
    like_count INTEGER DEFAULT 0,
    retweet_count INTEGER DEFAULT 0,
    view_count INTEGER DEFAULT 0,
    sentiment_score REAL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS idx_tech_date ON dwd_tech_sample(publish_date);

-- 8. WeChat Macro Research Index (ALL 7,218 rows from 公众号.xlsx)
CREATE TABLE IF NOT EXISTS dwd_wechat_articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    publish_date TEXT NOT NULL,
    title TEXT NOT NULL,
    account_name TEXT DEFAULT '',
    url TEXT DEFAULT '',
    sentiment_score REAL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS idx_wechat_date ON dwd_wechat_articles(publish_date);

-- 9. Research Reports Metadata & Content Pointer (ALL 1,000 MDs from 全球资金信息摘要.zip)
CREATE TABLE IF NOT EXISTS dwd_research_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date TEXT NOT NULL,
    institution TEXT NOT NULL,
    title TEXT NOT NULL,
    object_key TEXT NOT NULL UNIQUE,
    topics_json TEXT DEFAULT '[]',
    sentiment_score REAL DEFAULT 0.0,
    char_count INTEGER DEFAULT 0,
    summary_preview TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_report_date ON dwd_research_reports(report_date);

-- 10. Data Quality Audit Reports & Quarantined Row Drill-Down
CREATE TABLE IF NOT EXISTS dq_audit_report (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    dataset_category TEXT NOT NULL,
    source_file TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    input_rows INTEGER NOT NULL DEFAULT 0,
    accepted_rows INTEGER NOT NULL DEFAULT 0,
    quarantined_rows INTEGER NOT NULL DEFAULT 0,
    duplicate_rows INTEGER NOT NULL DEFAULT 0,
    missing_gaps INTEGER NOT NULL DEFAULT 0,
    completeness_pct REAL NOT NULL DEFAULT 100.0,
    repair_suggestion TEXT DEFAULT '[]',
    is_deleted INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL DEFAULT 'pipeline',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS dq_quarantine_sample (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    dataset_category TEXT NOT NULL,
    source_file TEXT NOT NULL,
    source_row INTEGER,
    raw_date TEXT DEFAULT '',
    raw_value TEXT DEFAULT '',
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 11. Data Lineage Graph
CREATE TABLE IF NOT EXISTS data_lineage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_node TEXT NOT NULL,
    source_layer TEXT NOT NULL,
    target_node TEXT NOT NULL,
    target_layer TEXT NOT NULL,
    transform_desc TEXT NOT NULL,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 12. Feature Registry & Daily Features
CREATE TABLE IF NOT EXISTS meta_feature (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feature_code TEXT NOT NULL UNIQUE,
    feature_name TEXT NOT NULL,
    feature_group TEXT NOT NULL,
    formula_desc TEXT NOT NULL,
    version TEXT NOT NULL DEFAULT 'v1.0',
    importance_score REAL DEFAULT 0.0,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL DEFAULT 'pipeline',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_by TEXT NOT NULL DEFAULT 'pipeline',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS dws_daily_features (
    trade_date TEXT NOT NULL,
    feature_code TEXT NOT NULL,
    feature_value REAL NOT NULL,
    zscore_value REAL,
    PRIMARY KEY (feature_code, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_feat_date ON dws_daily_features(trade_date);

-- 13. Market Regime Predictions & Diagnostics
CREATE TABLE IF NOT EXISTS ads_market_regime (
    trade_date TEXT NOT NULL,
    regime_id INTEGER NOT NULL,
    regime_label TEXT NOT NULL,
    prob_r0 REAL NOT NULL,
    prob_r1 REAL NOT NULL,
    prob_r2 REAL NOT NULL,
    prob_r3 REAL NOT NULL,
    confidence REAL NOT NULL,
    dataset_split TEXT NOT NULL,
    model_version TEXT NOT NULL DEFAULT 'v1.0',
    PRIMARY KEY (model_version, trade_date)
);

CREATE TABLE IF NOT EXISTS ads_model_diagnostics (
    diag_key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 14. Configurable Alert Rules & Triggered Events
CREATE TABLE IF NOT EXISTS alert_rule (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_code TEXT NOT NULL UNIQUE,
    rule_name TEXT NOT NULL,
    severity TEXT NOT NULL,
    condition_json TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_by TEXT NOT NULL DEFAULT 'system',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS alert_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    severity TEXT NOT NULL,
    title TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    acknowledged INTEGER NOT NULL DEFAULT 0,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_alert_date ON alert_event(trade_date);

-- 15. System Users (RBAC)
CREATE TABLE IF NOT EXISTS sys_user (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'analyst',
    is_deleted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def init_database(db_path: Path = DB_PATH) -> None:
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        # Schema migration: ensure dwd_news_full has `content` column on existing DBs
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(dwd_news_full)").fetchall()}
        if "content" not in cols:
            conn.execute("ALTER TABLE dwd_news_full ADD COLUMN content TEXT DEFAULT ''")
        # Seed default accounts strictly from env vars; if unset, generate random runtime password (zero hardcoded literals!)
        for uname, env_key, role in [
            ("admin", "ADMIN_DEFAULT_PASSWORD", "admin"),
            ("analyst", "ANALYST_DEFAULT_PASSWORD", "analyst"),
        ]:
            env_pw = (os.getenv(env_key) or "").strip()
            existing = conn.execute("SELECT id, password_hash FROM sys_user WHERE username = ?", (uname,)).fetchone()
            new_hash = None
            if not existing:
                pw = env_pw or secrets.token_urlsafe(12)
                new_hash = hash_password(pw)
                conn.execute(
                    "INSERT INTO sys_user (username, password_hash, role) VALUES (?, ?, ?)",
                    (uname, new_hash, role),
                )
            elif env_pw and not verify_password(env_pw, existing["password_hash"]):
                new_hash = hash_password(env_pw)
                conn.execute(
                    "UPDATE sys_user SET password_hash = ?, is_deleted = 0 WHERE username = ?",
                    (new_hash, uname),
                )
            if new_hash and os.getenv("STORAGE_MODE", "local").lower() == "docker" and os.getenv("MYSQL_HOST"):
                try:
                    from services.common.storage_adapters import mysql_execute

                    mysql_execute(
                        "INSERT INTO sys_user (username, password_hash, role, is_deleted) VALUES (%s, %s, %s, 0) "
                        "ON DUPLICATE KEY UPDATE password_hash = VALUES(password_hash), role = VALUES(role), is_deleted = 0",
                        (uname, new_hash, role),
                    )
                except Exception:
                    pass
        conn.commit()
    finally:
        conn.close()

-- MySQL 8.0 Metadata & Operational Schema (UDM + Audit + Logical Delete)
CREATE DATABASE IF NOT EXISTS fintech_regime DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE fintech_regime;

-- 1. Asset Master Catalog (from 目标资产价格变量/代码对照.csv)
CREATE TABLE IF NOT EXISTS dim_asset (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    asset_code VARCHAR(64) NOT NULL UNIQUE,
    asset_name VARCHAR(128) NOT NULL,
    asset_class VARCHAR(64) NOT NULL,
    field_type VARCHAR(32) NOT NULL COMMENT 'close or yield',
    trading_calendar VARCHAR(128) DEFAULT '',
    start_date DATE NULL,
    end_date DATE NULL,
    record_count INT DEFAULT 0,
    remark VARCHAR(512) DEFAULT '',
    is_deleted TINYINT(1) NOT NULL DEFAULT 0,
    created_by VARCHAR(64) NOT NULL DEFAULT 'system',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(64) NOT NULL DEFAULT 'system',
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_asset_class (asset_class),
    INDEX idx_deleted (is_deleted)
) ENGINE=InnoDB;

-- 2. Data Quality Audit Reports (ODS -> DWD ingestion receipts, SHA256 traceable)
CREATE TABLE IF NOT EXISTS dq_audit_report (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    batch_id VARCHAR(64) NOT NULL,
    dataset_category VARCHAR(64) NOT NULL COMMENT 'price|derived|calendar|news|report',
    source_file VARCHAR(255) NOT NULL,
    source_sha256 VARCHAR(64) NOT NULL,
    input_rows BIGINT NOT NULL DEFAULT 0,
    accepted_rows BIGINT NOT NULL DEFAULT 0,
    quarantined_rows BIGINT NOT NULL DEFAULT 0,
    duplicate_rows BIGINT NOT NULL DEFAULT 0,
    missing_gaps INT NOT NULL DEFAULT 0,
    completeness_pct DECIMAL(6,2) NOT NULL DEFAULT 100.00,
    repair_suggestion JSON NULL,
    is_deleted TINYINT(1) NOT NULL DEFAULT 0,
    created_by VARCHAR(64) NOT NULL DEFAULT 'pipeline',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_batch (batch_id),
    INDEX idx_category (dataset_category)
) ENGINE=InnoDB;

-- 3. Data Lineage Graph (ODS -> DWD -> DWS -> ADS)
CREATE TABLE IF NOT EXISTS data_lineage (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    source_node VARCHAR(128) NOT NULL,
    source_layer VARCHAR(16) NOT NULL COMMENT 'RAW|ODS|DWD|DWS|ADS|API',
    target_node VARCHAR(128) NOT NULL,
    target_layer VARCHAR(16) NOT NULL,
    transform_desc VARCHAR(512) NOT NULL,
    is_deleted TINYINT(1) NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- 4. Feature Registry (Feature Platform Metadata)
CREATE TABLE IF NOT EXISTS meta_feature (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    feature_code VARCHAR(128) NOT NULL UNIQUE,
    feature_name VARCHAR(128) NOT NULL,
    feature_group VARCHAR(64) NOT NULL COMMENT 'return|volatility|momentum|spread|macro|sentiment',
    formula_desc VARCHAR(512) NOT NULL,
    version VARCHAR(32) NOT NULL DEFAULT 'v1.0',
    importance_score DECIMAL(10,6) DEFAULT 0.0,
    is_deleted TINYINT(1) NOT NULL DEFAULT 0,
    created_by VARCHAR(64) NOT NULL DEFAULT 'system',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(64) NOT NULL DEFAULT 'system',
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- 5. Configurable Alert Rules (JSON condition engine + audit versioning)
CREATE TABLE IF NOT EXISTS alert_rule (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    rule_code VARCHAR(64) NOT NULL UNIQUE,
    rule_name VARCHAR(128) NOT NULL,
    severity VARCHAR(16) NOT NULL COMMENT 'INFO|WARNING|CRITICAL',
    condition_json JSON NOT NULL COMMENT 'Structured CEP / threshold rule expression',
    enabled TINYINT(1) NOT NULL DEFAULT 1,
    is_deleted TINYINT(1) NOT NULL DEFAULT 0,
    created_by VARCHAR(64) NOT NULL DEFAULT 'system',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(64) NOT NULL DEFAULT 'system',
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- 6. Triggered Alert Events
CREATE TABLE IF NOT EXISTS alert_event (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    rule_code VARCHAR(64) NOT NULL,
    trade_date DATE NOT NULL,
    severity VARCHAR(16) NOT NULL,
    title VARCHAR(255) NOT NULL,
    detail_json JSON NOT NULL,
    acknowledged TINYINT(1) NOT NULL DEFAULT 0,
    is_deleted TINYINT(1) NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_trade_date (trade_date),
    INDEX idx_severity (severity)
) ENGINE=InnoDB;

-- 7. System Users (RBAC)
CREATE TABLE IF NOT EXISTS sys_user (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(64) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role VARCHAR(32) NOT NULL DEFAULT 'analyst' COMMENT 'admin|analyst|viewer',
    is_deleted TINYINT(1) NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

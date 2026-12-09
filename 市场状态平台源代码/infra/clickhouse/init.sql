-- ClickHouse Columnar Time-Series Warehouse (ODS -> DWD -> DWS -> ADS)
CREATE DATABASE IF NOT EXISTS fintech_ts;

-- DWD: Multi-Asset Daily Price & Yield (39 global assets)
CREATE TABLE IF NOT EXISTS fintech_ts.dwd_asset_price (
    trade_date Date,
    asset_code LowCardinality(String),
    asset_name String,
    asset_class LowCardinality(String),
    field_type LowCardinality(String),
    value Float64,
    daily_return Nullable(Float64),
    ingested_at DateTime DEFAULT now()
) ENGINE = ReplacingMergeTree(ingested_at)
PARTITION BY toYYYYMM(trade_date)
ORDER BY (asset_code, trade_date);

-- DWD: Derived Indicators (指标集1 X01-X31 + 商品期货日成交额)
CREATE TABLE IF NOT EXISTS fintech_ts.dwd_derived_indicator (
    trade_date Date,
    sheet_name LowCardinality(String),
    series_name LowCardinality(String),
    value Float64,
    unit LowCardinality(String),
    ingested_at DateTime DEFAULT now()
) ENGINE = ReplacingMergeTree(ingested_at)
PARTITION BY toYYYYMM(trade_date)
ORDER BY (sheet_name, series_name, trade_date);

-- DWD: Global Macro Calendar Events (日历数据.xlsx ~180k rows)
CREATE TABLE IF NOT EXISTS fintech_ts.dwd_macro_calendar (
    occur_date Date,
    occur_time String,
    country_code Int32,
    indicator_name String,
    former_val Nullable(Float64),
    forecast_val Nullable(Float64),
    fact_val Nullable(Float64),
    surprise Nullable(Float64),
    ingested_at DateTime DEFAULT now()
) ENGINE = MergeTree()
PARTITION BY toYYYYMM(occur_date)
ORDER BY (occur_date, country_code, indicator_name);

-- DWS: Daily Unstructured Sentiment & Buzz (新闻 90万 + 科技推文 4万 + 公众号 7218)
CREATE TABLE IF NOT EXISTS fintech_ts.dws_sentiment_daily (
    trade_date Date,
    source_type LowCardinality(String) COMMENT 'news|tech_x|wechat|report',
    doc_count UInt64,
    avg_sentiment Float64,
    pos_ratio Float64,
    neg_ratio Float64,
    engagement_score Float64,
    ingested_at DateTime DEFAULT now()
) ENGINE = ReplacingMergeTree(ingested_at)
PARTITION BY toYYYYMM(trade_date)
ORDER BY (source_type, trade_date);

-- DWS: Cross-Asset Daily Engineered Features
CREATE TABLE IF NOT EXISTS fintech_ts.dws_daily_features (
    trade_date Date,
    feature_code LowCardinality(String),
    feature_value Float64,
    zscore_value Nullable(Float64),
    ingested_at DateTime DEFAULT now()
) ENGINE = ReplacingMergeTree(ingested_at)
PARTITION BY toYYYYMM(trade_date)
ORDER BY (feature_code, trade_date);

-- ADS: Market Regime Identification Results (GMM)
CREATE TABLE IF NOT EXISTS fintech_ts.ads_market_regime (
    trade_date Date,
    regime_id Int8,
    regime_label LowCardinality(String),
    prob_r0 Float64,
    prob_r1 Float64,
    prob_r2 Float64,
    prob_r3 Float64,
    confidence Float64,
    dataset_split LowCardinality(String) COMMENT 'train|test',
    model_version LowCardinality(String),
    ingested_at DateTime DEFAULT now()
) ENGINE = ReplacingMergeTree(ingested_at)
PARTITION BY toYYYYMM(trade_date)
ORDER BY (model_version, trade_date);

-- ADS: Cross-Market 2x2 Growth x Inflation Quadrant States
CREATE TABLE IF NOT EXISTS fintech_ts.ads_quadrant_daily (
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
ORDER BY (trade_date);

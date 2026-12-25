# 分布式金融市场状态监控平台 — 产品与技术方案报告

> 完整图文排版与矢量数据库 ER 图、批流一体数据流图请查阅同目录导出的 **[PRODUCT_FULL_REPORT.pdf](./PRODUCT_FULL_REPORT.pdf)**（及源文件 `PRODUCT_FULL_REPORT.html`，由 `python scripts/build_product_report.py` 一键构建）。

## 1. 项目概述与业务目标
在宏观周期切换与突发流动性冲击频发的金融市场中，单一静态资产配置难以应对股债相关性转正等结构性风险。本项目围绕**市场状态（Market Regime）识别、归因解释、回测验证与毫秒级流式预警**，面向券商自营、资管与风控团队打造集**五类多源数据治理、分布式分层数仓、Flink 1.19 实时流计算、双模型（2×2 宏观象限 + 因果平滑 GMM）状态识别、读写分离微服务网关与 React 18 模块化终端**于一体的金融科技平台。

## 2. 分布式系统架构与 16 服务编排
- **零配置安全初始化层（2 服务）**：`init-secrets`（首次启动自动在持久密钥卷生成随机密钥，全仓零硬编码密码）+ `init-data`（自动完成五类数据清洗建模与 MySQL/ClickHouse/MinIO 全表镜像同步）。
- **多模存储与消息总线层（5 服务）**：`MySQL 8.0`（7 张元数据与业务事务表）+ `ClickHouse 24.8`（7 张月度分区时序数仓表）+ `MinIO`（1,000 篇 Markdown 研报对象存储）+ `Redis 7.4`（L2 热缓存与流式特征）+ `Kafka 3.8 KRaft`（无 ZooKeeper 4 分区事件总线）；支持 `STORAGE_MODE=local` 使用 SQLite WAL + FTS5。
- **实时流计算与建模层（3 服务）**：`Apache Flink 1.19`（`JobManager` + 4-Slot `TaskManager` + `flink-submit` 原生 Java 作业 `MarketJob`，4 并行度 + 10s Checkpoint（作业状态 `EXACTLY_ONCE`，写回 Kafka `AT_LEAST_ONCE`））+ `RealtimeStreamEngine`（`online-ml/river` ADWIN 概念漂移与在线质心推断）。
- **微服务与读写分离网关层（5 服务）**：`data-service(:8001)`、`feature-service(:8002)`、`alert-service(:8003)`、主网关 `api-gateway(:8000)`（写操作、告警与 `/ws/realtime` 枢纽）+ `api-gateway-read(:8000, 6 Workers)`（高并发只读 REST/GraphQL 查询池）。
- **接入与前端层（1 服务）**：`web-frontend`（Nginx Gzip 反代分流 + React 18 模块化组件 + 本地离线打包 ECharts 5）。

## 3. 完整批流一体数据流与 ODS/DWD/DWS/ADS 存储分层
1. **批处理数仓链路**：`五类官方原始数据的 77 项审计 (1,733,536 行)` → `ingest_all.py 多源清洗适配器 + SHA-256 审计 (dq_audit_report) + 异常隔离 (dq_quarantine_sample, RBAC 动态脱敏)` → `ClickHouse DWD 明细层 (dwd_asset_price 314,318 / dwd_derived_indicator 283,090 / dwd_macro_calendar 185,753) + MinIO 研报桶 (1,000 篇) + FTS5 全文倒排 (949,334 条)` → `DWS 特征与情绪聚合 (dws_daily_features 34,500 / dws_sentiment_daily 5,196)` → `ADS 双模型状态输出 (ads_market_regime 6,552 / ads_quadrant_daily 6,552)`。
2. **毫秒级实时流链路**：`实时行情 / 历史危机回放 (标记 bar_freq=1d|tick)` → `Kafka market.price.dwd (4 Partitions)` → `Flink 1.19 MarketJob (Parallelism=4, 复合键 series:asset_code 按日聚合、历史 20 收盘特征 + CEP 规则检测)` → `Kafka market.features.dwd` → `Gateway 在线状态推断 + WebSocket 广播 + MySQL alert_event 双写 + 可选飞书机器人 Webhook 告警推送`。

## 4. 数据库核心实体关系（ER 概览）
- **MySQL 8.0 (`fintech_regime`，7 表)**：`dim_asset`（`UK: asset_code`）`1:N` 逻辑关联 ClickHouse `dwd_asset_price`；`meta_feature`（`UK: feature_code`）`1:N` 逻辑关联 ClickHouse `dws_daily_features`；`alert_rule`（`UK: rule_code`）`1:N` 关联 `alert_event`（`FK: rule_code`）；配套 `dq_audit_report`、`data_lineage` 与 `sys_user`（`admin|analyst|viewer`）。
- **ClickHouse 24.8 (`fintech_ts`，7 分区表)**：`dwd_asset_price`、`dwd_derived_indicator`、`dwd_macro_calendar`、`dws_sentiment_daily`、`dws_daily_features`、`ads_market_regime`、`ads_quadrant_daily`，统一按 `toYYYYMM(trade_date/occur_date)` 月度分区，`ads_market_regime` 与 `ads_quadrant_daily` 按 `trade_date` `1:1` 对齐。

## 5. 选型、数据和复现

[产品与技术方案](PRODUCT_FULL_REPORT.pdf) 包含批流数据流图、ER 图、存储分层、选型与模型对照。[试验快照](verification.json) 对应 2026-12-25 的原始数据重建和分组压测。[性能报告](PERFORMANCE_LOAD_TEST_REPORT.md) 包含测试边界。复现命令见 [README](../README.md)。

局部限制包括单机 SQLite 建模底表、按进程限流、Docker DNS 发现与静态配置。L1 使用 Python TTL/LRU，未引入 Java Caffeine。可选外部消息发送仅用测试替身验证。线上压力近似与正式日频模型分开显示。

# Design: 系统架构、数仓分层与核心接口设计

## 1. 总体技术架构
采用「存储计算分离 + 事件驱动 + 微服务网关 + 前后端分离」架构：
- **MySQL 8.0（元数据库/业务库）**：存储资产主数据（`dim_asset`）、用户权限（`sys_user`）、特征元数据（`meta_feature`）、预警规则（`alert_rule`，JSON 存复杂条件）、预警历史（`alert_event`）、数据质量报告（`dq_audit_report`）与数据血缘（`data_lineage`）。所有业务表均含逻辑删除（`is_deleted`）与审计字段（`created_by`, `created_at`, `updated_by`, `updated_at`）。
- **ClickHouse（时序分析数仓）**：按 `toYYYYMM(trade_date)` 分区，分层构建 `dwd_asset_price`、`dwd_derived_indicator`、`dwd_macro_calendar`、`dws_sentiment_daily`、`dws_daily_features`、`ads_market_regime`。
- **MinIO（对象存储）**：存储 `全球资金信息摘要` 1,000 篇 Markdown 研报原文。
- **Kafka（消息总线，KRaft 模式）**：解耦接入、计算与预警（Topics: `market.price.dwd`, `market.features.dwd`, `regime.alert.ads`）。
- **Apache Flink（流计算引擎）**：消费 Kafka 主题，计算 日内 OHLC 和 20 日滚动指标、波动率、Z-Score 异常与 CEP 状态跃迁，开启 Checkpoint 容错。
- **Redis + 本地 LRU/TTL 缓存**：缓存常用对象和实时特征。网关执行进程内限流与 WebSocket 广播，延迟按具体负载测量。

## 2. 双模式运行抽象（Docker / Local）
在 `services/common/storage_adapters.py` 中抽象统一仓储接口：
- `STORAGE_MODE=docker`：直连 Docker Compose 中的 MySQL + ClickHouse + Redis + Kafka + MinIO。
- `STORAGE_MODE=local`：使用 SQLite（结构化元数据 + 时序分析表）+ 本地 MinIO 目录镜像 + 进程内 TTL 缓存，确保开发机无 Docker 时仍可端到端运行真实全量数据、模型训练、API 与前端验证。

## 3. 市场状态（Market Regime）建模设计

默认增长 × 通胀采用两条轴各自 ±0.5 滞回，状态为复苏、过热、滞胀、衰退。以下 GMM 分支使用独立的风险标签与权重。
1. **特征集**：
   - 跨资产收益与趋势：沪深300、标普500、纳斯达克100、恒生指数、黄金、原油、铜、美元指数 DXY、中美 10Y 国债收益率、BTC 的 5d/20d/60d 动量、20d 波动率、回撤与均线偏离。
   - 跨资产相关性与利差：中美 10Y 利差、中国 10Y-1Y 期限利差、铜金比（增长/避险晴雨表）、股债 60 日滚动相关性、商品期货成交额 20d/250d 趋势比。
   - 衍生指标与宏观预期差：`指标集1` 主成分（PCA）+ 宏观日历 `(actual - forecast) / std` 标准化意外指数（Macro Surprise Index）。
   - 非结构化舆情与研报：新闻/推文/公众号日频情绪得分、热度突增（Buzz Z-Score）及研报主题分布。
2. **状态识别与防过拟合**：
   - 使用 **时间切分（2005–2021 训练集 vs 2022–2026 样本外测试集）** 进行滚动标准化（严格杜绝未来函数/前视偏差）。
   - 采用 **Gaussian Mixture Model (GMM) + 因果指数平滑（α=0.25）** 识别 4 个具有明确金融经济学含义的市场状态：
     - `Regime 0: Risk-On 增长扩张`（权益上行、低波、铜金比走强）
     - `Regime 1: 震荡分化/结构轮动`（温和波动、跨资产低相关）
     - `Regime 2: 通胀/紧缩压力`（利率上行、美元/大宗偏强、估值承压）
     - `Regime 3: Risk-Off 避险/危机冲击`（高波动、权益回撤、黄金/美债避险）
   - 结合 LightGBM 代理分类器输出特征重要性与样本内外一致度指标（Train/Test Accuracy & Silhouette Score），并以历史大事件（2008 金融危机、2015 股灾、2020 疫情、2022 美联储激进加息）做状态回测验证。

## 4. 微服务接口契约
- **API Gateway (`:8000`)**：`/api/v1/auth/login`, `/api/v1/data/*`, `/api/v1/features/*`, `/api/v1/regimes/*`, `/api/v1/alerts/*`, `/graphql`, `/ws/realtime`, `/metrics`, `/docs`
- **Data Service (`:8001`)**：5 类全量数据查询、质量监控报告、血缘图、单序列在线清洗接口（复用现有 `competition_cleaning` 核心引擎）
- **Feature & Regime Service (`:8002`)**：特征矩阵、相关性热力图、PCA、特征重要性、Regime 历史与实时推断、状态资产配置回测
- **Alert Service (`:8003`)**：JSON 预警规则 CRUD、CEP 预警触发记录、规则回测评估

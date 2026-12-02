# 分布式金融市场状态监控平台 (Market Regime Intelligence Platform)

**2026年上海科技大学第一届金融科技竞赛（国元证券杯）参赛作品**

本平台围绕金融市场**市场状态（Market Regime）识别、刻画与智能预警**，构建了从**五类多源异构数据接入清洗 → 分层数仓与对象存储 → Flink 实时计算与 ML 状态建模 → 微服务网关（REST + GraphQL + WebSocket） → 自研 Web 可视化监控平台**的端到端生产级系统。

---

## 一、核心亮点与全量数据覆盖

1. **五类官方竞赛数据 100% 行级与正文全量入库与看板展示**（总计 **173.3 万条**真实记录，含 90 万条新闻标题+去标签正文与 4.1 万条科技推文全量分页检索）：
   - **行情价格**：`目标资产价格变量/` 全部 39 个全球资产 CSV + `代码对照.csv`（314,318 行）
   - **衍生指标**：`指标集1_数据.xlsx` 全部 31 个 Sheet（X01–X31）+ `商品期货日成交额.xlsx`（283,090 行）
   - **事件日历**：`日历数据.xlsx` 全部 185,753 条全球宏观日历与自动预期差（`Fact - Forecast`）
   - **新闻舆情**：`新闻.zip` 全量 900,703 条（含清洗去 HTML 标签正文 `content`）+ `科技.csv` 全量 41,413 条海外 X 推文 + `公众号.xlsx` 全量 7,218 篇
   - **研报文本**：`全球资金信息摘要.zip` 全部 1,000 篇 Markdown 研报落盘 MinIO 对象存储并支持看板全文阅读
2. **数据治理与创新加分**：
   - 复用严格日期正则、冲突隔离、同日去重、SHA256 归档收据引擎，自动生成**数据质量修复建议**与 **RAW→ODS→DWD→DWS→ADS→API 数据血缘图**。
3. **严格因果 Market Regime 建模与扣费回测验证**：
   - 严格按时间切分（2005–2021 训练 vs 2022–2026 样本外测试），采用 **GMM + 因果 EMA 平滑 + 转移矩阵** 与顶刊 **Statistical Jump Model** 识别 4 大市场状态，**5/5 重大历史事件（含 2008/2015/2020/2022/2024–2025）全部精准命中**。
   - LightGBM 代理分类器复现状态标签测试准确率 **80.33%**（训练轮廓系数 `0.0513` / 测试 `0.0844`）；计入 **10 bps 交易成本**后，动态资产配置全样本净夏普 **0.782**（基准 **0.566**，最大回撤 **-17.23%** 显著优于规则基准 `-26.99%`）、样本外 OOS(2022–2026) 净夏普 **0.348**（跑赢 OOS 基准 **0.218**）。
   - 全仓库（代码、Docker Compose、`.env.example`、前端与文档）零默认密码，**14/14** 自动化单测通过（全量覆盖率 **50%** > 30% 达标）。
4. **工程规范与双模运行架构**：
   - **Docker 分布式模式（`STORAGE_MODE=docker`）**：`docker-compose.yml` 一键拉起 MySQL + ClickHouse + Redis L2 + Kafka + MinIO + Flink + `init-data` 自动初始化 + 微服务 HTTP RPC（8001/8002/8003）+ 前端；
   - **本地轻量模式（`STORAGE_MODE=local`）**：单机 SQLite WAL + 进程内模块化服务 + 离线打包 ECharts + `asyncio` 实时流演示引擎，零依赖秒级启动；
   - 全量参数化 SQL（零 SQL 注入）、PBKDF2 密码哈希 + JWT RBAC、环境变量密钥管理、L1/L2 多级缓存 + 滑动窗口限流、REST + GraphQL + WebSocket 多协议支持、可拖拽自定义看板。

---

## 二、一键启动指南

### 方式 A：Docker Compose 分布式全栈一键启动（需本机安装 Docker）
```bash
# 1. 自动生成高强度随机密钥与数据库密码至 .env（零硬编码）
python scripts/gen_env.py
# 2. 将官方数据集解压至 ./data/raw 目录后一键拉起全部 14 容器（含 init-data 自动初始化 + flink-submit 自动提交实时流作业）
docker compose up -d --build
```
> 说明：`docker-compose.yml` 默认以 `STORAGE_MODE=docker` 运行（启用 Redis L2、MinIO 对象存储、MySQL/ClickHouse 同步与 8001/8002/8003 HTTP 微服务路由）；`flink-submit` 会在 Flink 1.19 集群健康后自动执行 `flink run -d -m flink-jobmanager:8081 -py /opt/flink/usrlib/jobs/realtime_feature_job.py` 提交 `FlinkRealtimeMarketFeatureAndCEPJob`（可在 `http://localhost:8081` 查看运行中作业与 Checkpoint）；本地无 Docker 环境则以 `STORAGE_MODE=local` + `asyncio` 实时流引擎演示。
启动后访问：
- 自研 Web 可视化平台：`http://localhost:3000`
- API Gateway Swagger 文档：`http://localhost:8000/docs`
- GraphQL Playground：`http://localhost:8000/graphql`
- Flink Web UI：`http://localhost:8081`
- MinIO Console：`http://localhost:9001`

### 方式 B：本地快速运行与验收（无需 Docker）
```bash
python -m pip install -r services/requirements.txt
# 1. 全量清洗并入库五类竞赛数据
python -m pipeline.ingest_all
# 2. 运行特征工程、Market Regime 建模与预警评估
python -m pipeline.feature_regime
# 3. 启动 API Gateway（同时托管完整 Web 看板）
uvicorn services.api_gateway.main:app --host 127.0.0.1 --port 8000
```
打开浏览器访问 `http://127.0.0.1:8000/` 即可查看完整 6 大功能模块。公开浏览模式默认拥有全部只读权限；写操作（新增/删除预警规则等）需先在环境变量中配置 `ADMIN_DEFAULT_PASSWORD` 与 `JWT_SECRET`（代码库与前端均零硬编码密码）。

---

## 三、验证 API 并发与运行单元测试

Docker 前端的 `3000` 端口会把市场状态、数据概览、资产目录、特征诊断和 GraphQL 查询送往读进程池。用 `API_READ_WORKERS` 调整进程数，默认 6。WebSocket、实时流控制、预警写入和其余路由由单进程完整网关处理。直接访问 `8000` 可使用完整网关。

```bash
python scripts/load_test.py --url http://127.0.0.1:3000 --users 120 --rounds 66 --interval-ms 1000
```

压测按客户端收完整响应的时间报告混合与逐接口 P95，同时列出 HTTP 状态和 GraphQL 错误。超过 100 并发、全部请求成功且每个接口 P95 严格低于 50 ms 才返回通过。可用 `--output` 保存 JSON，用 `--interval-ms 0` 测持续满负荷。单机开发模式可以把目标地址改为 8000。

功能回归与覆盖率
```bash
pytest --cov=pipeline --cov=services --cov=flink_jobs --cov-report=term-missing
```

---

## 四、目录结构
```text
├── docker-compose.yml          # 全栈一键编排（MySQL/ClickHouse/Redis/Kafka/MinIO/Flink/微服务/前端）
├── .env.example                # 环境变量模板（无硬编码密钥）
├── openspec/                   # OpenSpec 四件套（proposal / design / tasks / specs）
├── docs/                       # 技术方案报告与架构决策记录 (ADR)
├── infra/                      # MySQL & ClickHouse 分层建表 SQL
├── pipeline/                   # 五类数据适配器、清洗核心引擎、特征工程与 Regime ML 模型
├── flink_jobs/                 # Apache Flink 实时滑动窗口与 CEP 异常检测作业
├── services/                   # API Gateway (GraphQL/WS/JWT/Cache) + Data/Feature/Alert 微服务
├── frontend/                   # React 18 + Vite + ECharts 自研可视化平台
└── tests/                      # 单元与集成测试套件
```

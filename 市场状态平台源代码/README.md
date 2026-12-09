# 分布式金融市场状态监控平台 (Market Regime Intelligence Platform)

## 竞赛主状态与模型开关

默认用跨市场增长 × 通胀四象限识别竞赛样本。页首下拉框可切换到原 GMM，URL 中的 model 会随当前页面的历史、导出、模拟器、简报和状态告警传递。服务默认由 REGIME_MODEL=2x2 或 gmm 控制。REST 参数 model 同名；GraphQL 支持 currentRegime(model: "gmm")。在线流里的四象限读数标明日频来源日期；单个盘中 tick 不重算月度经济数据。下面独立的美国月度观察层覆盖官方样本之后的外部发布日期。

先运行原特征建模会同时生成两套状态。已有竞赛数仓可单独执行：

~~~shell
python -m pipeline.quadrant_state
~~~

核心公式和先验配置见 pipeline/quadrant_state.py。增长轴由 8 项分量等权合成（铜金比 20 日变化、中国 10Y-1Y 与美国 10Y-3M 期限利差、已发布美国工业产出月率、中国官方/美国 ISM 制造业 PMI、中国 M2 增速加速度及中美增长宏观预期差）；通胀轴由 6 项分量等权合成（WTI 正价格端点 20 日动量、已发布中美 CPI/PPI 加速度及中美通胀宏观预期差）。各分量与合成轴均严格按前序最多 756 个项目日因果标准化（至少 100 个值），再经 20 个项目日指数平滑。轴到 ±0.5 才换向，靠近零沿用上次方向。证据权重未经概率校准，可能低于另一格；状态由轴滞回决定。2×2 使用独立先验权重，GMM 保留原先验配置。编号依次为复苏、过热、滞胀、衰退。历史接口中的 model 明确区分两套编号。2×2 What‑If 接受 growth 与 inflation（标准化轴分数），GMM 接受跨资产冲击。原客户端未标 model 的旧版冲击载荷继续按 GMM 解读。

`/api/v1/features/diagnostics` 的 quadrant 对象含完整样本统计、所有配置、模拟器锚点、去掉滞回的对照、年度结构、成对收益差和区间。R_QUADRANT_STAGFLATION 使用 quadrant_id=2；原 R_REGIME_RISK_OFF 只用于 GMM。告警按同一可评价日期集计算命中率、基准率与 lift；20 日窗口重叠，推断以时间块重采样为主。项目产品报告首页由复算库生成，原版报告附在后面。

## 增长、通胀与期权风险

打开首页看“美国增长 × 通胀”，进入第 3 页查看最近五期、预警提前量和配置对照，第 4 页查看特征组对样本外分类的影响。原 GMM 保留为跨资产画像。竞赛行情和外部续接在第 2 页分开标明日期。宏观与期权快照随项目提供，启动看板无需联网。

增长轴取美国工业产出环比的近三个月均值。通胀轴取美国季调总体 CPI 环比近三个月均值减前三个月均值。每个输入都从发布日期开始使用；连续月份不足、或发布距观察日超过 45 天时显示资料不足。轴分数达到 ±0.10 个百分点进入对应方向，中间带沿用上一方向并标出边界。工业产出是增长代理，标签描述美国经济环境。原始竞赛日历缺少逐版本修订档案；样本末日以后的宏观补充逐条列出 BLS / 美联储发布链接。GMM 核心输入 16 个，平台注册特征 22 个；核心使用中美十年期利差的 20 日变化。

风险层分别保留 VIX、VIX/VIX3M−1、VIX9D/VIX、(VIX/100)²−过去 20 日实际年化波动率² 和中国 50ETF QVIX。方差差是后视实现波动作基准的代理量。滚动分位取最近 756 个交易日，至少 504 个有效观察。中国报价单列交易日期。外部 Crypto Fear & Greed 专指比特币情绪。

配置比较按前一交易日信号再平衡，报告 5/10/20bps 成本。以美国三个月国债收益率作为现金利率代理、按相邻收盘实际间隔计息；超额日收益算术均值除以样本标准差再乘 √252。组合沿用不同市场本币收益，债券使用久期 8 的收益率变动近似，未计息票和汇兑。训练期估计权重使用 2022 年以前的条件收益收缩、Ledoit-Wolf 协方差和长仓约束，单资产上限 65%。历史兼容接口中的 sharpe 字段保留原口径。完整新检查位于 `/api/v1/regimes/macro`，包含年度占比、四格转移、资产收益差区间、配对夏普差和告警倍数。修订产品报告的历史附录保留原版口径。

复算命令（从项目根目录运行）：

~~~shell
python -m pipeline.refresh_market_sources
python -m pipeline.market_layers
~~~

第一条更新日行情并核对外部报价与竞赛样本的交集。月度宏观增量按 `data/reference/releases.csv` 中的统计月、首次公布日期、首发值和原文 URL 追加。第二条不联网，原子替换市场快照。固定竞赛库、外部行情及历史回测的截止日分别保留。真实 Kafka/Flink 吞吐须用集群链路测量；页面单进程 NumPy 微批数据仅反映计算内核。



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
   - GMM 拟合 2022 年前的核心特征，用于跨资产画像；Jump Model 和 K-Means 作历史比较。五个预先选取的历史区间用于案例展示。
   - 代理分类复现率与轮廓系数衡量标签复现和聚类分离度。新回测的绩效、基准率、提前覆盖、分组置换与置信区间见第 3、4 页。
   - 全仓库（代码、Docker Compose、`.env.example`、前端与文档）零默认密码，**25/25** 自动化单测通过（`pipeline + services + flink_jobs` 覆盖率 **48%** > 30% 达标）。
4. **工程规范与双模运行架构**：
   - **Docker 分布式模式（`STORAGE_MODE=docker`）**：`docker-compose.yml` 一键拉起 MySQL + ClickHouse + Redis L2 + Kafka + MinIO + Flink + `init-data` 自动初始化 + 微服务 HTTP RPC（8001/8002/8003）+ 前端；
   - **本地轻量模式（`STORAGE_MODE=local`）**：单机 SQLite WAL + 进程内模块化服务 + 离线打包 ECharts + `asyncio` 实时流演示引擎，零依赖秒级启动；
   - 全量参数化 SQL（零 SQL 注入）、PBKDF2 密码哈希 + JWT RBAC、环境变量密钥管理、L1/L2 多级缓存 + 滑动窗口限流、REST + GraphQL + WebSocket 多协议支持、可拖拽自定义看板。

---

## 二、一键启动指南

### 方式 A　Docker Compose 全栈

本目录有独立的 Compose 项目、端口和数据卷，可与旧目录并行。Windows 可双击 `start.cmd`。命令行启动时，先准备官方原始数据，再执行：

```shell
python scripts/gen_env.py
docker compose up -d --build --wait
```

- [看板](http://127.0.0.1:3100)
- [API 文档](http://127.0.0.1:8100/docs)和 [GraphQL](http://127.0.0.1:8100/graphql)
- [Flink 控制台](http://127.0.0.1:8181)和 [MinIO 控制台](http://127.0.0.1:9101)

初始化用预构建数仓或官方原始数据；随附研报归档用于恢复全文。Compose 把种子数仓和原始数据只读挂载，实际写入独立数据卷。网关将行情通过 Kafka 发给 Flink，等待计算结果后经 WebSocket 推送。管理操作使用本目录生成的账号配置。

### 方式 B：本地快速运行与验收（无需 Docker）
> **数据准备前提（必读）**：出于竞赛数据保密要求，源码版本控制排除原始数据包与预构建 `.db` 数仓。本机补齐后的目录已附有独立的数据副本。若在空库环境首次启动，请先从官方竞赛渠道获取数据包并解压至 `./data/raw/`（需包含 `目标资产价格变量/`、`指标集1_数据.xlsx`、`日历数据.xlsx`、`新闻.zip`、`科技.csv`、`公众号.xlsx`、`全球资金信息摘要.zip`），随后按下方步骤初始化数仓；若已获得线下预构建的 `fintech_platform.db` 与 `data/minio/`，放入对应目录或通过 `LOCAL_DB_PATH` 指定即可直接跳至第 4 步启动。

```bash
python -m pip install -r services/requirements.txt
# 1. 全量清洗并入库五类竞赛数据（含 90 万新闻正文 FTS5 索引与 1,000 篇研报）
python -m pipeline.ingest_all
# 2. 运行特征工程、GMM 跨资产画像与历史回测
python -m pipeline.feature_regime
# 3. 运行 2×2 增长 × 通胀四象限主状态建模
python -m pipeline.quadrant_state
# 4. 启动 API Gateway（同时托管完整 6 页签双主题 Web 看板）
STORAGE_MODE=local uvicorn services.api_gateway.main:app --host 127.0.0.1 --port 8765
```
Windows PowerShell 先执行 `$env:STORAGE_MODE = "local"`，再运行同一条 Uvicorn 命令（去掉开头的 `STORAGE_MODE=local`）。打开浏览器访问 `http://127.0.0.1:8765/` 即可查看完整 6 大功能模块。公开浏览模式默认拥有全部只读权限；写操作（新增/删除预警规则等）需先在环境变量中配置 `ADMIN_DEFAULT_PASSWORD` 与 `JWT_SECRET`（代码库与前端均零硬编码密码）。

---

## 三、验证 API 并发与运行单元测试

Docker 前端的 `3100` 端口会把市场状态、数据概览、资产目录、特征诊断和 GraphQL 查询送往读进程池。用 `API_READ_WORKERS` 调整进程数，默认 6。WebSocket、实时流控制、预警写入和其余路由由单进程完整网关处理。直接访问 `8100` 可使用完整网关。

```bash
python scripts/load_test.py --url http://127.0.0.1:3100 --users 120 --rounds 66 --interval-ms 1000
```

压测按客户端收完整响应的时间报告混合与逐接口 P95，同时列出 HTTP 状态和 GraphQL 错误。超过 100 并发、全部请求成功且每个接口 P95 严格低于 50 ms 才返回通过。可用 `--output` 保存 JSON，用 `--interval-ms 0` 测持续满负荷。单机开发模式可以把目标地址改为 8765。

功能回归与覆盖率
```bash
pytest --cov=pipeline --cov=services --cov=flink_jobs --cov-report=term-missing
```

---

## 四、核心 API 文档速查（在线交互文档：`/docs` & `/graphql`）

| 协议 / 模块 | 方法与路径 | 说明与权限 |
| :--- | :--- | :--- |
| **认证与数据权限** | `POST /api/v1/auth/login` | JWT 登录认证（Docker 模式直连 `MySQL sys_user`），返回角色与数据权限矩阵 |
| | `GET /api/v1/auth/me` | 获取当前登录用户及角色（需 Bearer JWT） |
| | `GET /api/v1/auth/permissions` | 查看当前生效的 RBAC 数据权限层级（`viewer` / `analyst` / `admin`）与脱敏策略 |
| **多源数据服务** | `GET /api/v1/data/overview` | 五类数据全量入库统计（`MySQL` + `ClickHouse` + `MinIO` + `FTS5`） |
| | `GET /api/v1/data/assets` | 39 项全球资产主数据目录（`MySQL dim_asset`） |
| | `GET /api/v1/data/assets/{code}/series` | 指定资产历史日频价格/收益率序列（`ClickHouse dwd_asset_price`） |
| | `GET /api/v1/data/derived/sheets` / `series` | 衍生指标集（`X01`–`X31` + 期货成交额，`ClickHouse dwd_derived_indicator`） |
| | `GET /api/v1/data/calendar` | 18.5 万条宏观经济日历与预期差检索（`ClickHouse dwd_macro_calendar`） |
| | `GET /api/v1/data/sentiment/daily` / `search` | 日频舆情聚合与 90 万新闻 + 4.1 万推文 + 7,218 公众号全文分页检索 |
| | `GET /api/v1/data/reports` / `reports/{id}` | 1,000 篇机构研报索引与 `MinIO` S3 Markdown 原文读取 |
| | `GET /api/v1/data/quality` / `quarantine` | 数据质量报告（**完整性/一致性/时效性**三维监控）与按角色脱敏隔离样本 |
| | `GET /api/v1/data/lineage` | `RAW → ODS → DWD → DWS → ADS → API` 数据血缘图（`MySQL data_lineage`） |
| **特征与状态模型** | `GET /api/v1/features/registry` / `versions` | 22 维特征注册表与 `v1.0 → v1.2` 特征多版本管理谱系（`MySQL meta_feature`） |
| | `GET /api/v1/features/series` / `diagnostics` | 特征日频序列（`ClickHouse`）、防过拟合样本外回测与四模型对比诊断 |
| | `GET /api/v1/regimes/current` / `history` | 当前与历史市场状态（支持 `model=2x2` 四象限与 `model=gmm` 切换） |
| | `POST /api/v1/regimes/simulate` | What-If 宏观轴或跨资产冲击状态模拟器与资产配置权重推荐 |
| **智能预警与实时流** | `GET/POST/DELETE /api/v1/alerts/rules` | JSON 可配置预警规则查询与增删（写操作需 `admin` JWT，双写 `MySQL`） |
| | `GET /api/v1/alerts/events` / `POST .../ack` | 预警触发历史与人工确认（确认需登录 JWT） |
| | `POST /api/v1/alerts/stream/simulate` | 发送实时行情事件经 `Kafka → Flink 1.19 → WebSocket` 全链路计算推送 |
| **GraphQL & WS** | `POST /graphql` | Strawberry GraphQL 聚合查询（`currentRegime`、`assets`、`recentAlerts`） |
| | `WS /ws/realtime` | 毫秒级事件驱动 WebSocket 实时状态心跳、流式特征与 CEP 预警推送 |

---

## 五、目录结构
```text
├── docker-compose.yml          # 全栈一键编排（init-secrets/MySQL/ClickHouse/Redis/Kafka/MinIO/Flink/微服务/前端）
├── .env.example                # 环境变量模板（零硬编码密钥，支持无 .env 自动生成运行时强随机密钥）
├── openspec/                   # OpenSpec 四件套（proposal / design / tasks / specs）
├── docs/                       # 技术方案报告与架构决策记录 (ADR)
├── infra/                      # MySQL & ClickHouse 分层分区建表 SQL
├── pipeline/                   # 五类数据适配器、清洗核心引擎、特征工程与 Regime ML 模型
├── flink/ & flink_jobs/        # Apache Flink 1.19 实时窗口算子、CEP 异常检测与集群吞吐基准
├── services/                   # API Gateway (GraphQL/WS/JWT/RBAC/Cache/RateLimit) + Data/Feature/Alert 微服务
├── frontend/                   # React 18 + Vite + ECharts 自研组件化可视化平台
└── tests/                      # 单元与集成测试套件
```

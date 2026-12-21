# 分布式金融市场状态智能监控与资产配置决策平台
**Market Regime Intelligence & Asset Allocation Platform · 2026 第一届上海科技大学金融科技竞赛（国元证券杯）参赛作品**

本平台面向券商**资产配置委员会（领导宏观汇报视角）**与**量化/宏观投研团队（深度归因与沙盒验证视角）**双层受众，构建了从**五类多源异构原始数据清洗治理 → 分布式多模数仓（MySQL 8.0 + ClickHouse 24.8 + MinIO + Redis 7.4 + FTS5） → 五类数据分模态专属子模型 & 六维结构化文本因子 + 双模型（2×2 增长×通胀 + 因果平滑 GMM）状态识别 → 大类资产配置参考单与扣费回测沙盒 → Kafka 3.8 + Flink 1.19 实时流计算与飞书机器人告警闭环 → 6-Worker 读写分离高并发网关（REST + GraphQL + WebSocket）与响应式双主题工作台**的端到端生产级系统。

---

## 一、核心业务价值与端到端六层交付闭环

1. **自然分层的金融投决动线（宏观直观总览 + 投研全链路深钻）**：
   - **首屏三步投决动线（`1. 宏观与配置总览`）**：顶部 44px 金融行情指标带一眼呈现核心状态、VIX 风险分位、超额夏普与数据完整率；下方按 **`01 宏观定位与大类资产配置`（45/55 一体双栏：2×2 轨迹罗盘 + 五大类资产标准配置表）→ `02 驱动归因与跨市场风险` → `03 策略业绩与历史拐点复盘`** 自上而下引导阅读，并支持一键导出 UTF-8 BOM 调仓配置单 CSV 或打印四章节《投研晨报》。
   - **投研全链路深钻（模块 2–6）**：完整覆盖五类 173.3 万条数据检索与归一化比价、跨五源「历史截面还原（2005–2026）」、黑天鹅压力推演、自定义费率（0–50 bps）组合回测沙盒、跨资产因子与相关性监控（底部折叠模型校验与五模态消融报告）、A 股实时盘口与 Flink CEP 飞书预警，以及 RAW→API 数据质量血缘审计。
2. **可用于真实大类资产配置参考（战略 × 战术 × 多模态风险保护）**：
   - **宏观定战略底仓（`2×2 增长×通胀`）**：由发布日对齐（Point-in-Time）的中美工业产出、制造业 PMI、CPI/PPI 加速度、期限利差、铜金比与宏观预期差等 14 项原语因果标准化合成，采用 `±0.5σ` 轴级滞回防抖，大幅降低无效换手。
   - **跨资产与多模态定战术风控（`GMM 风险画像` + `VIX/QVIX 期权层` + `五类分模态尾部风险概率`）**：严格按 `t-1` 收盘可观测信号定 `t` 日仓位（沪深300 / 标普500 / COMEX黄金 / 中债10Y / 美债10Y），经单边 `5/10/20 bps` 换手成本与样本外（2022–2026）超额夏普检验。
3. **五类官方竞赛数据 100% 行级与全文落库治理（共 173.35 万条记录，完整率 99.9999%）**：
   - **① 目标资产价格**：`目标资产价格变量/` 39 个全球资产 CSV + `代码对照.csv`（314,318 行，ClickHouse 月度分区）。
   - **② 衍生与微观指标**：`指标集1_数据.xlsx` 全部 31 个 Sheet（`X01`–`X31`）+ `商品期货日成交额.xlsx`（283,090 行）。
   - **③ 全球宏观日历**：`日历数据.xlsx` 185,753 条全球宏观发布记录与预期差（`Fact - Forecast`）。
   - **④ 多源新闻与社交舆情**：`新闻.zip` 全量 900,703 条去 HTML 正文 + `科技.csv` 41,413 条海外 X 推文 + `公众号.xlsx` 7,218 篇卖方首席宏观评论（共 94.9 万条 FTS5 毫秒级全文检索）。
   - **⑤ 机构研报全文**：`全球资金信息摘要.zip` 全部 1,000 篇 Markdown 研报落盘 MinIO S3 对象存储并支持结构化资金流解析与安全富排版阅读。

---

## 二、五类数据价值验证、六维文本结构化与分模态消融实证

针对五类数据典型的**阶梯式起始时间非对称（Ragged-Start Panel：价格 1970+、衍生 2000+、日历 2012+、首席宏观公众号 2015+、90 万新闻正文 2023.08+、研报与海外推文 2024.05+）**，平台通过 `python -m pipeline.multimodal_ablation` 在严格 20 交易日因果 Embargo 隔离带下完成了完整样本外（2022–2026）实证：

1. **为什么按数据类型分别训练子模型再融合（Late-Fusion）？**
   - 五类数据起始时间不同，分别按有效时段训练，可以避免早年缺失数据填零。五个子模型预测的两两相关系数绝对值最高 `0.353`（舆情×研报），其余均不超过 `0.264`。
   - 样本外（2022–2026）AUC：五类数据直接拼宽表为 **`0.6040`（LR）/ `0.6078`（GBDT）**，单价格基线 `0.5936`，五类融合 **`0.6174`**，融合模型最高，但领先拼宽表约 `1 pp`。
   - 战术叠加扣 `10 bps` 费率后，收益波动比由单价格基线的 `0.612` 升至 `0.643`；2024–2026 五类数据重叠期 Top-25% 尾部风险预警 Lift 为 **`1.94×`**。
2. **文本因子消融对比**（融合模型样本外 AUC）：
   - 在价格、衍生与日历（`0.5914`）基础上，加入旧版 1D 标题词频为 `0.5907`（无增益），词袋正则为 `0.6029`，句法与叙事因子为 **`0.6204`**。
   - 再加入研报与海外推文后为 `0.6174`，全样本外没有进一步提升。4.14 万条海外推文中约 `76%` 与金融科技无关，已过滤。

> 以上数字来自 `ads_model_diagnostics` 的 `multimodal_ablation` 记录。重跑后可能有千分位差异，以平台接口 `/api/v1/features/multimodal-ablation` 为准。

---

## 三、零配置一键启动指南（端到端开箱即用）

### 方式 A：Docker Compose 16 服务分布式全栈（推荐评审验收）

**启动前先放入官方数据**：`data/raw/` 不随 Git 提交，请把五类原始数据放到以下位置（文件名保持不变），否则初始化会报错退出。

```text
data/raw/
├── 目标资产价格变量/          # 40 个 CSV
├── 指标集1_数据.xlsx
├── 商品期货日成交额.xlsx
├── 日历数据.xlsx
├── 新闻.zip
├── 科技.csv
├── 公众号.xlsx
└── 全球资金信息摘要.zip
```

首次启动会构建镜像并完成入库与建模，耗时取决于网络与机器性能（入库与建模在 2 核环境实测约 7 分钟）；之后启动会复用已初始化的数据。前端依赖默认从 npmmirror 下载，可用构建参数 `NPM_REGISTRY` 更换。

无需手动编写 `.env`（全仓零硬编码默认密码，`init-secrets` 容器首次启动自动生成高熵随机密钥与 `MySQL/ClickHouse/Redis/MinIO/JWT` 凭据）。Windows 可直接双击 [`start.cmd`](start.cmd)，或执行：

```powershell
docker compose up -d --build
```

启动完成后直接访问：
- **双视角 Web 投研与汇报终端**：http://127.0.0.1:3100
- **OpenAPI 交互文档 (`/docs`)**：http://127.0.0.1:8100/docs
- **Strawberry GraphQL 查询台**：http://127.0.0.1:8100/graphql
- **Apache Flink 1.19 Web UI**：http://127.0.0.1:8181
- **MinIO 对象存储控制台**：http://127.0.0.1:9101

> 如需执行管理员写操作（新增 CEP 预警规则、配置飞书机器人 Webhook、触发流吞吐压测），请用 `start.cmd` 启动（需本机有 Python），或先运行 `python scripts/gen_env.py` 再启动：管理员与分析师密码会写入项目根目录的 `.env`。直接执行 `docker compose up` 时，随机密码只保存在容器密钥卷中，不会生成 `.env`。

### 方式 B：本地轻量单机模式（无需 Docker）

若在空库环境首次运行，将官方五类原始数据放入 `./data/raw/`（若已有预构建 `data/warehouse/fintech_platform.db` 与 `data/minio/` 可直接跳至最后一行启动）：

```powershell
python -m pip install -r services/requirements.txt
python -m pipeline.ingest_all            # 1. 五类 173.3 万条数据清洗治理、FTS5 建索引与研报落盘
python -m pipeline.feature_regime        # 2. 22 维因果特征工程、GMM 画像与历史危机检验
python -m pipeline.quadrant_state        # 3. 2×2 增长×通胀宏观象限与滞回配置回测
python -m pipeline.multimodal_ablation   # 4. 五类数据分模态子模型与六维结构化文本消融实验
$env:STORAGE_MODE = "local"
uvicorn services.api_gateway.main:app --host 127.0.0.1 --port 8765
```

---

## 四、端到端全链路验收、并发压测与自动化测试

```powershell
# 1. 端到端 6 阶段活体全链路验收（容器探活 → 5类数据 → 双模型与文本消融 → 配置参考与沙盒 → 实时流预警 → 并发 P95 < 50ms）
python scripts/verify_e2e.py --url http://127.0.0.1:3100

# 2. 赛题交付物与零硬编码密钥红线静态终审（7/7 项核查）
python scripts/verify_submission.py

# 3. 120 并发用户（>100 并发要求）REST + GraphQL 压测（严格校验全部接口 0 错误且 P95 < 50ms）
python scripts/load_test.py --url http://127.0.0.1:3100 --users 120 --rounds 25 --interval-ms 200

# 4. 自动化单元与集成测试套件（覆盖清洗、文本六维提取、Flink CEP、RBAC 脱敏、配置决策、飞书推送、读写隔离）
pytest -q
```

---

## 五、投研与宏观决策功能导览

1. **首屏直观决策（`1. 宏观与配置总览`）**：顶部行情指标带浓缩核心状态与业绩指标；**01 宏观定位与大类资产配置**直接呈现增长×通胀轨迹罗盘、双模型×五模态研判与五大类资产相对 `60/40` 基准的超配/低配配置表，支持一键点击 **`带入沙盒回测`**、**`导出配置单`** 或 **`投研晨报`** 输出标准化投决材料。
2. **深度投研与实时风控（模块 2–6）**：通过顶栏模型胶囊在 `< 30ms` 内无刷新切换 `2×2 增长×通胀` 与 `跨资产因果 GMM`；点击任意历史拐点唤出**「历史截面还原」**横跨五类数据复盘当日行情、极值因子、宏观日历、头条舆情与机构研报；在**模块 3** 自定义权重与交易费率沙盒回测；在**模块 4（跨资产因子与相关性）**监控六维情绪资金流、跨资产相关性迁移与单因子极值（底部可按需展开模型方法论与样本外验证）；在**模块 5** 监控 A 股实时分时盘口与 `Kafka → Flink 1.19 → WebSocket + 飞书机器人 Webhook` 毫秒级极端行情预警闭环。

---

## 六、核心 API 速查表

| 模块领域 | 方法与路径 | 说明与权限 |
| :--- | :--- | :--- |
| **资产配置与宏观总览** | `GET /api/v1/regimes/allocation-advice` | **核心决策接口**：输出 2×2 轨迹罗盘、双模型×五模态协同信号与五资产目标配置及 60/40 偏离 |
| | `GET /api/v1/regimes/allocation-advice.csv` | 一键导出当期大类资产调仓参考单 CSV（UTF-8 BOM） |
| | `POST /api/v1/regimes/backtest-custom` | 交互式组合配置回测沙盒（自定义四状态五资产权重矩阵与 `0–100 bps` 费率） |
| | `GET /api/v1/reports/daily-brief` | 自动生成双模型同源四章节 Markdown《市场状态与资产配置投研晨报》 |
| **状态识别与多模态消融** | `GET /api/v1/regimes/current` / `history` | 当前与历史市场状态序列（支持 `model=2x2` 或 `model=gmm`） |
| | `GET /api/v1/regimes/snapshot` | 跨五类数据历史任意交易日「历史截面还原」全景快照 |
| | `POST /api/v1/regimes/simulate` | What-If 宏观双轴或跨资产黑天鹅冲击实时推演 |
| | `GET /api/v1/features/multimodal-ablation` | **五类数据价值验证、5×5 正交矩阵与六维结构化文本消融实验报告** |
| | `GET /api/v1/features/registry` / `versions` / `diagnostics` | 22 维特征注册表、`v1.0→v1.2` 版本谱系、防过拟合与马尔可夫转移诊断 |
| **五类数据与质量治理** | `GET /api/v1/data/overview` / `assets` / `derived/*` | 五类数据全量统计、39 全球资产序列（ClickHouse）与 32 张衍生指标表 |
| | `GET /api/v1/data/calendar` / `sentiment/search` / `reports/{id}` | 18.5 万宏观日历、94.9 万 FTS5 舆情全文检索与 1,000 篇 MinIO 研报原文 |
| | `GET /api/v1/data/quality` / `quality/quarantine` / `lineage` | 三维数据质量监控、按角色动态脱敏异常隔离样本与 `RAW→API` 血缘图 |
| **实时流、飞书告警与鉴权** | `POST /api/v1/auth/login` / `GET .../permissions` | PBKDF2 + JWT 登录认证与 `viewer / analyst / admin` 三级 RBAC 权限矩阵 |
| | `GET/POST/DELETE /api/v1/alerts/rules` / `events` | JSON CEP 预警规则管理、告警历史与人工确认归档（写操作需 `admin` JWT） |
| | `GET/POST /api/v1/alerts/recipients` / `notify/test` | 飞书群自定义机器人 Webhook（支持 HMAC-SHA256 签名）配置、测发与审计日志 |
| | `POST /api/v1/alerts/stream/simulate` & `WS /ws/realtime` | `POST → Kafka → Flink 1.19 → WebSocket + 飞书` 毫秒级流式特征与冲击预警闭环 |
| **多协议聚合** | `POST /graphql` | Strawberry GraphQL 聚合查询（`currentRegime`、`assets`、`recentAlerts`） |

---

## 七、项目目录结构

```text
├── docker-compose.yml              # 16 服务分布式编排（init-secrets/MySQL/ClickHouse/Redis/Kafka/MinIO/Flink/微服务/前端）
├── start.cmd                       # Windows 零配置一键启动脚本
├── .env.example                    # 环境变量模板（零硬编码密码）
├── docs/                           # 产品及技术方案报告（PRODUCT_FULL_REPORT.pdf，<=40页）与架构决策 ADR
├── openspec/                       # OpenSpec 工程规范四件套（proposal / design / tasks / specs）
├── infra/                          # MySQL 8.0 与 ClickHouse 24.8 分层分区初始化 SQL
├── pipeline/                       # 五类数据清洗核心、2×2 四象限、GMM 画像、六维文本提取与分模态消融引擎
├── flink/ & flink_jobs/            # Apache Flink 1.19 实时流窗口算子、CEP 异常检测与吞吐基准
├── services/                       # 读写分离 API Gateway + Data / Feature / Alert 三大微服务 + 飞书通知器
├── frontend/                       # React 18 + Apple 浅/深双主题响应式可视化工作台 + Nginx 读写分流配置
├── scripts/                        # verify_e2e.py 全链路验收、verify_submission.py 终审、load_test.py 压测与 PDF 构建
└── tests/                          # 自动化单元与集成测试套件
```

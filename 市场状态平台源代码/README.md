# 分布式金融市场状态监控与资产配置平台

面向宏观研究和风险管理。六个页面覆盖配置总览、行情和文本检索、状态推演与回测、特征分析、实时预警、质量与血缘。完整架构、数据流、ER 图和选型见 [产品与技术方案](docs/PRODUCT_FULL_REPORT.pdf)。[性能报告](docs/PERFORMANCE_LOAD_TEST_REPORT.md) 记录不同负载的差异，分项数据见 [本次验收快照](docs/verification.json)。

## 一、环境与复现范围

使用 Linux 容器、Docker Engine 和支持 `up --wait` 的 Compose v2。Windows 使用 Docker Desktop。实测 Docker 可用 12 个逻辑核和约 15.4 GiB 内存，这是一组验收配置。准备足够空间容纳镜像、数据库和检查点，并确保 3100、8100、8181、9101 端口可用。首次构建需镜像及软件包下载环境或对应缓存。已有镜像时，本地核心演示可使用赛题文件。外部行情和飞书需要单独的网络或配置。

Docker 部署无需宿主机 Python。可选单机开发环境为 Python 3.12。压测计划使用 JMeter 5.6.3。重印 PDF 需要 Python 以及 Chrome 或 Edge，支持 `CHROME_BIN`。

## 二、如何读数据

各类输入、有效数、隔离原因及截止日见 [质量监控报告](docs/DATA_QUALITY_REPORT.md)。77 项为审计记录，包含工作表和压缩包。

正式价格样本为 2005-01-03 至 2026-04-30 的 6,552 个项目日期，2022 年起样本外。默认 2×2 将增长和通胀按各自 ±0.5 滞回分为复苏、过热、滞胀和衰退。GMM 采用 16 个跨资产输入，保留独立权重、风险标签和规则。注册表共 23 项。VIX、QVIX 和加密市场情绪为辅助观察，延伸数据有单独日期。

空卷重建得到期末过热 50.8%、GMM Risk-On 90.7%。原始 1,733,536 条中隔离 1 条，余下包括 40 条代码参考和 1,733,495 条业务记录。五类融合压力识别的样本外 AUC 为 0.6182，宽表 LR 为 0.6063，结构化文本组为 0.6213。各模型与基准、样本内外、收益波动比与超额夏普请分开阅读。

## 三、启动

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

原始文件按赛题提供的目录放置。复现本次报告时使用新项目卷，且 `data/warehouse/` 内不放本地数据库。初始化按已有卷、本地快照、原始文件的顺序取数据。更新镜像不会自动覆盖已有数仓。请保留已有数据卷，避免在原有环境用删除卷的方式重测。

在本目录执行以下命令。首次部署会构建镜像、生成密钥、清洗数据、训练模型并启动服务，需等数分钟。本轮仅五类导入就用了约 303 秒。

```powershell
docker compose up -d --build --wait
docker compose ps -a
```

Windows 可双击 [start.cmd](start.cmd)。已有旧镜像且源代码更新时用 `.\start.cmd --build`。有宿主机 Python 且首次使用启动脚本时会生成本地 `.env`。直接 Compose 启动或无 Python 时，凭据由 init-secrets 持久化到密钥卷。账号为 admin 和 analyst，默认访客可只读使用。不要提交 `.env`、本地数据库、研报镜像和原始文件。

正常结果是 init-data、init-secrets 均 Exited (0)，14 个常驻容器 healthy。若失败，先运行 `docker compose logs --tail 80 init-data flink-submit web-frontend`，核对数据路径、磁盘空间、端口和容器健康。

启动完成后直接访问：
- **双视角 Web 投研与汇报终端**：http://127.0.0.1:3100
- **OpenAPI 交互文档 (`/docs`)**：http://127.0.0.1:8100/docs
- **Strawberry GraphQL 查询台**：http://127.0.0.1:8100/graphql
- **Apache Flink 1.19 Web UI**：http://127.0.0.1:8181
- **MinIO 对象存储控制台**：http://127.0.0.1:9101

### 方式 B：本地轻量单机模式（无需 Docker）

若在空库环境首次运行，将官方五类原始数据放入 `./data/raw/`（若已有预构建 `data/warehouse/fintech_platform.db` 与 `data/minio/` 可直接跳至最后一行启动）：

```powershell
python -m pip install -r services/requirements.txt
python -m pipeline.ingest_all            # 1. 五类 173.3 万条数据清洗治理、FTS5 建索引与研报落盘
python -m pipeline.feature_regime        # 2. 23 项因果特征工程、GMM 画像与历史危机检验
python -m pipeline.quadrant_state        # 3. 2×2 增长×通胀宏观象限与滞回配置回测
python -m pipeline.multimodal_ablation   # 4. 五类数据分模态子模型与六维结构化文本消融实验
$env:STORAGE_MODE = "local"
uvicorn services.api_gateway.main:app --host 127.0.0.1 --port 8765
```

---

## 四、验收和压测

下列命令在项目根目录执行。第一条命令使用 SQLite 在线备份创建独立临时副本，检查交付项、行数、Python 测试与语句覆盖率。退出后销毁测试副本。第二条通过容器内密钥完成管理员登录，会写入一条独立的模拟行情，建议用于测试环境。

```powershell
docker compose run --rm --no-deps -v ".:/work:ro" --entrypoint python api-gateway /work/scripts/verify_submission.py --snapshot-tests
Get-Content -Raw scripts/verify_e2e.py | docker compose exec -T api-gateway sh -c '. /run/keys/app; exec python - --url http://web-frontend'
```

六阶段验收包含 20 个线程共 150 次轻量请求。120 用户另测。JMeter 结果文件需要使用未占用的新文件名。

```powershell
jmeter -n -t scripts/dashboard.jmx -l dashboard.jtl
python scripts/load_test.py --url http://127.0.0.1:3100 --users 120 --rounds 25 --interval-ms 200
docker compose exec -T flink-jobmanager java -cp '/opt/flink/lib/*:/opt/flink/usrlib/job.jar' FlinkClusterBench 1000000
```

最新版实测及边界见 [性能复测](docs/PERFORMANCE_LOAD_TEST_REPORT.md) 与 [分项数据](docs/verification.json) 的 `performance_update`。原 JMeter 计划请求完整诊断。要复测看板，在计划副本的诊断路径末尾加 `?view=cockpit`，保留其余参数。三档流量测试分别传入 `150000`、`300000`、`1000000`。

流量测试使用合成键并写入 Kafka，在隔离实例执行。JMeter 分散访问与 Python 同步突发使用相同五类请求，结果不可混用。完整主报告与摘要以 `docs/verification.json` 和生成脚本中的文字为本次发布记录，重新测量后应同步校对。用 `python scripts/build_product_report.py` 重印。

## 五、演示顺序

1. 首屏检查截止日、双模型差异、配置参考和晨报，拖拽指标并刷新确认顺序。
2. 在多源数据页检索行情、日历、新闻、研报，查看来源与日期。
3. 切换模型，调整轴或风险冲击，检查组合、费率以及状态热力图。
4. 查看特征版本、PCA、重要性、样本外指标与消融组。
5. 到实时监控页检查行情来源、回放和事件记录，写操作需要管理员身份。
6. 在治理页核对 77 条质量记录、23 条血缘关系与脱敏差异。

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
| | `GET /api/v1/features/multimodal-ablation` | **五类数据价值验证、5×5 相关矩阵与六维结构化文本消融实验报告** |
| | `GET /api/v1/features/registry` / `versions` / `diagnostics` | 23 项特征注册表、`v1.0→v1.2` 版本谱系、防过拟合与马尔可夫转移诊断 |
| **五类数据与质量治理** | `GET /api/v1/data/overview` / `assets` / `derived/*` | 五类数据全量统计、39 全球资产序列（ClickHouse）与 32 张衍生指标表 |
| | `GET /api/v1/data/calendar` / `sentiment/search` / `reports/{id}` | 18.5 万宏观日历、94.9 万 FTS5 舆情全文检索与 1,000 篇 MinIO 研报原文 |
| | `GET /api/v1/data/quality` / `quality/quarantine` / `lineage` | 三维数据质量监控、按角色动态脱敏异常隔离样本与 `RAW→API` 血缘图 |
| **实时流、飞书告警与鉴权** | `POST /api/v1/auth/login` / `GET .../permissions` | PBKDF2 + JWT 登录认证与 `viewer / analyst / admin` 三级 RBAC 权限矩阵 |
| | `GET/POST/DELETE /api/v1/alerts/rules` / `events` | JSON CEP 预警规则管理、告警历史与人工确认归档（写操作需 `admin` JWT） |
| | `GET/POST /api/v1/alerts/recipients` / `notify/test` | 飞书群自定义机器人 Webhook（支持 HMAC-SHA256 签名）配置、测发与审计日志 |
| | `POST /api/v1/alerts/stream/simulate` & `WS /ws/realtime` | `POST → Kafka → Flink 1.19 → WebSocket + 飞书` 流式特征与冲击预警，飞书需配置 |
| **缓存** | `GET /api/v1/features/latest?asset_code=SPX&bar_freq=1d` | 查询最近写入的对应热特征，须先有匹配的事件 |
| **多协议聚合** | `POST /graphql` | Strawberry GraphQL 聚合查询（`currentRegime`、`assets`、`recentAlerts`） |

---

## 七、项目目录结构

```text
├── docker-compose.yml              # 16 服务分布式编排（init-secrets/MySQL/ClickHouse/Redis/Kafka/MinIO/Flink/微服务/前端）
├── start.cmd                       # Windows 启动脚本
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

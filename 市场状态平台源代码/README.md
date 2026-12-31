# 分布式金融市场状态监控与资产配置平台

正式提交版见[评审指南](../正式提交/00_评审指南.txt)。主报告第 19 页的部署命令以本页和评审指南为准。本目录的打包工具仅用于生成中间源码包。

## 评审首次在线启动

需要能运行 Linux x86-64 容器的 Docker 引擎和 Compose V2。首次部署要下载依赖并从官方原始文件建库，请留出足够磁盘空间。使用新的独立目录解压源码。

- Windows 把赛方原版 `上科大数据合集.zip` 或解压后的 `上科大数据合集` 放在 `start.cmd` 旁，双击 `start.cmd`。支持目录再嵌套一层同名文件夹。若已将数据放在 `data/raw`，优先用该目录。
- Linux 将解压好的数据放在 `data/raw`，进项目根目录执行 `sh start.sh`。也可将赛方压缩包放在脚本旁边，需安装 unzip。自定义路径可在启动前设置环境变量 `FINTECH_RAW_DIR`，指向直接含有新闻.zip、科技.csv 和目标资产价格变量的目录。
- 两个启动脚本默认依次尝试 DaoCloud、1ms 和 Docker Hub。脚本用实际拉取和构建结果判定是否切换。自有镜像代理可设置环境变量 `FINTECH_REGISTRY` 为仓库主机名，不带协议或末尾斜杠。项目固定校验所需镜像摘要，不改动 Docker Desktop 全局设置。
- 已把数据放进 `data/raw` 或设置好 `FINTECH_RAW_DIR` 时，也可直接运行 `docker compose up -d --build --wait`。该命令默认使用 DaoCloud，跨源自动重试及文件自动定位由启动脚本提供。
- 首次出现 init-data Waiting 时在同目录运行 `docker compose logs -f init-data` 查看导入和训练进度。成功后访问 http://127.0.0.1:3100/ 。已有数据卷优先，替换原始文件不会自动清空原库。若所有源均不可访问且本机没有缓存，源码无法完成首次安装。

## 提交与跨电脑运行

**邮件提交源码**。在 Git 工作区用 Python 运行 `python scripts/package_submission.py D:\FintechSubmission`，目标须为尚不存在的新目录。生成的文件夹和同名 ZIP 只含程序与报告。最终邮件材料还需演示视频和按模板填写的项目申报书。不要把整个工作区、.git、比赛数据、清洗结果、数据库、虚拟环境、JAR、DEB、node_modules 或 Docker 镜像一并提交。保留 Dockerfile、requirements.txt、package.json 和锁文件，它们是构建说明。评审首次从源码运行时先放入赛题原始文件，须能访问基础镜像与依赖仓库。正式模型使用的原始美债利率文件 data/reference/rates.csv 随源码提供。可选外部快照不随邮件提供，相关扩展页面可能缺少数据。

**新电脑运行**。使用 GitHub Actions 中 Windows offline runtime 成功构建的对应提交产物，解压并放入授权的 data/raw 后双击 start.cmd。GitHub 的 Code → Download ZIP 只下载源码。工作流位于仓库根目录 .github/workflows/offline.yml，需要随代码一起提交，且仓库允许 Actions 运行。产物保留 7 天，过期可手动重新运行。参考 [离线运行说明](OFFLINE.md)。

**仅供本人跨机使用**。在有 Docker、Python 3.11+ 和完整比赛原始数据的打包机执行 `python scripts/package_offline.py D:\FintechPrivate --include-raw --zip`，打包机会联网构建。若 Windows 本机已有经 start.cmd 构建且与当前源码一致的全部镜像，可追加 `--local`。新电脑只需要能运行 Linux 容器的 Docker Desktop。私人 ZIP 包含原始数据和依赖，不能提交或上传。本机离线包不包含已清洗数据库，首次启动要重新导入和训练。

市场研究、配置试算与风险复核共用一个工作台。本版计算标识为 `2026.12-holiday-v2`。正式样本截至 2026-04-30。五份加分材料、测试证据和录屏指引均可在本地查看。

| 需要做什么 | 入口 |
|---|---|
| 在这台 Windows 电脑演示 | 双击 [start-local.cmd](start-local.cmd)，进入 [本机工作台](http://127.0.0.1:8765)。保持终端开启，结束时按 Ctrl+C。 |
| 部署 16 服务 | 准备授权数据，双击 [start.cmd](start.cmd) 或按下文运行 Compose。浏览器端口为 3100。 |
| 阅读主报告 | [产品与技术方案 PDF](docs/PRODUCT_FULL_REPORT.pdf) · [技术细节](docs/TECHNICAL_REPORT.md) |
| 查看加分项 | [图文合订版](docs/BONUS_REPORTS.pdf) · [性能优化](docs/PERFORMANCE_OPTIMIZATION_REPORT.md) · [JMeter](docs/JMETER_STRESS_REPORT.md) · [ADR](docs/ADR.md) · [监控原图](docs/screenshots/monitoring.png) |
| 准备演示视频 | [逐段操作和口播](docs/VIDEO_GUIDE.pdf) · [离线提词器](docs/VIDEO_REHEARSAL.html) · [答辩备查](docs/DEMO_SCRIPT_AND_QA.md) · 将成片拖至 [check-video.cmd](check-video.cmd) 核对 MP4 头信息 |
| 核验证据 | [数据质量](docs/DATA_QUALITY_REPORT.md) · [模型与性能快照](docs/verification.json) · [外部数据实验](docs/EXTERNAL_DATA_VALIDATION.md) · [AI 协作记录](docs/AI_COLLABORATION_LOG.md) |

## 一、环境与复现范围

- **本机演示**使用已有的 SQLite 仓库、研报镜像及 Python。双击前可在本目录运行 `.\start-local.cmd --check`。正确输出含模型版本、2026-04-30、1,581 个信号和工作台类型。端口被占时使用 `.\start-local.cmd --port 8877`。启动器只绑定回环地址。开发环境建议 Python 3.12，本轮在 Windows 11 AMD64、Python 3.14.6 上复测。
- **分布式部署**使用 Linux 容器、Docker Engine 及支持 `up --wait` 的 Compose v2，Windows 使用 Docker Desktop。项目旧版验收环境约 12 个逻辑核和 15.4 GiB 容器内存。为镜像、数据库、临时升级副本和检查点预留空间，确保 3100、8100、8181、9101 可用。首次构建需要镜像和依赖下载环境或相应缓存，无需宿主机 Python。
- **本轮验证范围**包括从原始输入重建、本机服务与浏览器、同步突发、自动化测试和 Compose 静态检查。JMeter 和单连接推送采用 12 月 27 日早先记录。当前运行环境对 Docker 引擎管理管道的访问受限，新版集群还需要执行空卷与原卷兼容性验收。12 月 25 日旧版记录单独放在 [历史证据](docs/evidence/20261225)。

## 二、如何读数据

数据按 [质量报告](docs/DATA_QUALITY_REPORT.md) 核对。47 个物理文件对应 77 项审计，涉及工作表与压缩包。输入 1,733,536 行，其中 1,733,495 行业务数据、40 行代码对照，1 行隔离。接口当前返回 29 条血缘关系。

接收完整率为 99.9999%，时效达标率为 **80%（4/5 类）**。日历排期到 2026-05-23，有实际值的最近日期为 2026-04-24，相对 4 月 30 日落后 6 天，超过 5 天容限。去掉 2,090 条无实际值记录重算后，[五张表和 17 份诊断](docs/evidence/calendar-comparison.json)保持一致。

价格样本从 2005-01-03 到 2026-04-30，共 6,552 个项目日，2022 年起为样本外。23 项特征中 16 项用于跨资产 GMM。期末宏观象限为过热，证据度 50.8%。同时 GMM 为 Risk-On，平滑后验权重约 55.6%。两个读数含义不同。12 月延伸观察使用自己的截止日和覆盖度。

- 估值按前次有效报价计算。五资产均有新报价的工作日收盘才确定调仓，下一期执行。年化使用实际日历跨度，休市仍保留项目日。
- “固定权重试算”只替换当前状态对应的一行。“动态回放”使用当期双模型和当期风险分。单边 10 bp 下，2×2 默认固定、带入末日权重、逐日融合三种样本外年化净收益分别为 7.92%、7.11%、6.86%。
- 状态预警检验未来 20 个项目日相对触发日下跌 3%。GMM 避险样本外命中 0/14 日，只有两段。2×2 滞胀为 27/214 日，同期基准为 347/1,561 日（22.23%）。多模态模型采用另一个 3.5% 标签，五类融合 AUC 为 0.6105，宽表 LR 为 0.5926，结构化文本组为 0.6121。结果用于历史研究。

## 三、启动

### 方式 A　Docker Compose 16 服务分布式全栈（推荐评审验收）

**先准备官方数据**　`data/raw/` 不随 Git 提交，请把五类原始数据放到以下位置（文件名保持不变），否则初始化会报错退出。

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

在本目录执行下列命令。初始化需要等待导入、文本索引和模型训练完成，速度取决于设备和缓存。

```powershell
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps -a
```


双击 [rebuild.cmd](rebuild.cmd) 或运行 `start.cmd --build` 可强制执行四个镜像的构建，仍使用 Docker 层缓存。仅在确认镜像与源码一致时用 `start.cmd --reuse` 跳过源码核对。追加 `--no-browser` 可关闭自动打开浏览器和失败暂停。所有模式都要通过容器健康检查和数仓版本校验。

若需要宿主机生成 .env，脚本会在首次启动且有 Python 时创建。直接 Compose 启动或无 Python 时由 init-secrets 在持久卷中生成密钥。默认访客可只读使用。admin 和 analyst 的配置不能随源码提交。

正常目标为 init-data、init-secrets 均以 0 退出，14 个常驻容器健康。若失败，先运行 `docker compose logs --tail 80 init-data flink-submit web-frontend`。查看 `/api/v1/system/release` 的 `origin`、`aligned` 和 `model_version`。来源依次可能为现有卷 volume、本地快照 seed、原始导入 raw。初次复用旧卷可能需要在独立副本中重算模型并同步分析表，务必保留完整备份和充足空间。用 `docker compose stop` 暂停，避免删除数据卷。

| 服务 | 地址 |
|---|---|
| 投研工作台 | [3100](http://127.0.0.1:3100) |
| OpenAPI 与 GraphQL | [交互式文档](http://127.0.0.1:8100/docs) · [GraphQL](http://127.0.0.1:8100/graphql) |
| 运行监控 | [分布式入口](http://127.0.0.1:3100/static/monitoring.html) · [本机入口](http://127.0.0.1:8765/static/monitoring.html) |
| Flink 与 MinIO | [Flink](http://127.0.0.1:8181) · [MinIO](http://127.0.0.1:9101) |

### 方式 B　本机预览与独立重建

此电脑已备好数据时只需运行 `.\start-local.cmd`。新机器的源码包不含原始数据、SQLite、研报镜像或密码。独立重建应使用新的工作目录，事先将授权文件放到上方位置。不要在原工作库上直接重复全量导入。

```powershell
python -m pip install -r services/requirements.txt
$env:STORAGE_MODE = "local"
python -m pipeline.ingest_all
python -m pipeline.feature_regime
python -m pipeline.multimodal_ablation
.\start-local.cmd --check
.\start-local.cmd
```

`pipeline.feature_regime` 同时生成 GMM 和 2×2 状态。若已有独立仓库但口径较旧，先停止写入并完整备份，在**副本**上设置 `$env:LOCAL_DB_PATH = (Resolve-Path '.\test-copy.db').Path`，再运行 `python -c "from pipeline.model_upgrade import refresh_models, is_current, DB_PATH; refresh_models(); print(is_current(DB_PATH))"`。核对结果无误后，保持该变量指向经验证的副本即可使用本机启动器。恢复原有默认路径可在新终端启动。

本机若无前端构建产物，将使用独立工作台。要显示带“投研工作台 / 架构与接口”顶栏的完整 React 界面，使用 Node.js 20 或兼容版本，在项目根目录执行以下命令后再启动本机服务。

```powershell
npm --prefix frontend ci --no-audit --no-fund
npm --prefix frontend run build
```

其他系统可用 `python -m scripts.serve_local --no-browser`。脚本检测版本，并且不重新设置已有账户口令。仅在授权的独立演示环境测试模拟写入和消息投递。

## 四、验收和压测

本机终审可运行 `python scripts/verify_submission.py --check-sources --snapshot-tests`。它会创建包含已提交 WAL 页的临时 SQLite 副本，清除副本中的外发目标，核验 47 份输入与 77 项审计的对应关系，核对模型、报告及提词器，再运行 Python 测试。若本地仅有数仓，省略 `--check-sources`。安装完整测试依赖并预留额外磁盘。

下列命令适用于**独立的分布式验收项目**。第一条从卷内数据库备份至临时文件。第二条使用容器密钥鉴权并写入模拟行情，执行前确认测试卷没有真实通知对象。

```powershell
docker compose run --rm --no-deps -v ".:/work:ro" --entrypoint python api-gateway /work/scripts/verify_submission.py --snapshot-tests
Get-Content -Raw scripts/verify_e2e.py | docker compose exec -T api-gateway sh -c '. /run/keys/app; exec python - --url http://web-frontend'
```

六阶段验收包含 20 个线程共 150 次轻量请求。120 用户另测。JMeter 结果文件需要使用未占用的新文件名。下方默认使用独立的 3100 测试入口。本机 8765 的单进程限额默认为每分钟 6,000 次，复现本机压测时仅在隔离终端临时设置 `$env:API_RATE_LIMIT_PER_MIN = "36000"` 后启动测试网关，JMeter 追加 `-Jport=8765`，同步脚本也改用 8765。两组分开运行。

```powershell
jmeter -n -t scripts/dashboard.jmx -l dashboard.jtl
python scripts/load_test.py --url http://127.0.0.1:3100 --users 120 --rounds 25 --interval-ms 200
docker compose exec -T flink-jobmanager java -cp '/opt/flink/lib/*:/opt/flink/usrlib/job.jar' FlinkClusterBench 1000000
```

[本次复测](docs/evidence/20261227-local)共 15,000 次同步请求，5 轮客户端 P95 的中位数为 21.65 ms，首屏可读中位数为 396.0 ms。[汇总快照](docs/verification.json) 的 `performance` 保留同日早先的网关对照。两组用途见[性能索引](docs/PERFORMANCE_LOAD_TEST_REPORT.md)。原 JMeter 计划请求完整诊断。要复测看板，在计划副本的诊断路径末尾加 `?view=cockpit`，保留其余参数。三档流量测试分别传入 `150000`、`300000`、`1000000`。

流量测试使用合成键并写入 Kafka，在隔离实例执行。JMeter 分散访问与 Python 同步突发使用相同五类请求，结果不可混用。完整主报告与摘要以 `docs/verification.json` 和生成脚本中的文字为本次发布记录，重新测量后应同步校对。重建材料需要运行 `python -m pip install playwright` 并配置 Chrome、Edge 或 `CHROME_BIN`。单独分析运行 `python -m scripts.ablation_uncertainty` 和 `python -m scripts.external_evidence`，再运行 `python -m scripts.export_release_evidence` 导出当前仓库指标。`python scripts/build_product_report.py` 由聚合结果重印 4 份 HTML 和 PDF，并生成提词器。新实验要同步校对截图、环境和手写说明，避免覆盖原始记录。

## 五、演示顺序

1. 首屏检查截止日、双模型差异、配置参考和晨报，拖拽指标并刷新确认顺序。
2. 在多源数据页检索行情、日历、新闻、研报，查看来源与日期。
3. 切换模型，调整轴或风险冲击，检查组合、费率以及状态热力图。
4. 查看特征版本、PCA、重要性、样本外指标与消融组。
5. 到实时监控页检查行情来源、回放和事件记录，写操作需要管理员身份。
6. 在治理页核对 47 份文件、77 项审计、4/5 类时效达标、29 条血缘关系与脱敏差异。

## 六、核心 API 速查表

| 模块领域 | 方法与路径 | 说明与权限 |
| :--- | :--- | :--- |
| **资产配置与宏观总览** | `GET /api/v1/regimes/allocation-advice` | 输出 2×2 轨迹罗盘、双模型×五模态协同信号与五资产目标配置及 60/40 偏离 |
| | `GET /api/v1/regimes/allocation-advice.csv` | 一键导出当期大类资产调仓参考单 CSV（UTF-8 BOM） |
| | `POST /api/v1/regimes/backtest-custom` | 交互式组合配置回测沙盒（自定义四状态五资产权重矩阵与 `0–100 bps` 接口费率，前端滑块范围 `0–50 bps`） |
| | `GET /api/v1/reports/daily-brief` | 自动生成双模型同源四章节 Markdown《市场状态与资产配置投研晨报》 |
| **状态识别与多模态消融** | `GET /api/v1/regimes/current` / `history` | 当前与历史市场状态序列（支持 `model=2x2` 或 `model=gmm`） |
| | `GET /api/v1/regimes/snapshot` | 按项目日对齐的历史截面。超出正式样本时单独提示 |
| | `GET /api/v1/regimes/outcome?trade_date=2025-04-11` | 独立的事后验证，窗口不完整时不计入命中率 |
| | `POST /api/v1/regimes/simulate` | What-If 宏观双轴或跨资产黑天鹅冲击实时推演 |
| | `GET /api/v1/features/multimodal-ablation` | **五类数据价值验证、5×5 相关矩阵与六维结构化文本消融实验报告** |
| | `GET /api/v1/features/registry` / `versions` / `diagnostics` | 23 项特征注册表、`v1.0→v1.2` 版本谱系、防过拟合与马尔可夫转移诊断 |
| **五类数据与质量治理** | `GET /api/v1/data/overview` / `assets` / `derived/*` | 五类数据全量统计、39 全球资产序列（ClickHouse）与 32 张衍生指标表 |
| | `GET /api/v1/data/calendar` / `sentiment/search` / `reports/{id}` | 185,753 条日历、949,334 条舆情（其中新闻 900,703 条建有 FTS5 索引）与 1,000 篇研报原文 |
| | `GET /api/v1/data/quality` / `quality/quarantine` / `lineage` | 三维数据质量监控、按角色动态脱敏异常隔离样本与 `RAW→API` 血缘图 |
| | `GET /api/v1/data/reports?page=2&page_size=50` | 稳定翻页，支持标题、摘要和主题检索。详情字段 `full_text_available` 表示是否取得原文。 |
| **实时流、飞书告警与鉴权** | `POST /api/v1/auth/login` / `GET .../permissions` | PBKDF2 + JWT 登录认证与 `viewer / analyst / admin` 三级 RBAC 权限矩阵 |
| | `GET/POST/DELETE /api/v1/alerts/rules` / `events` | JSON CEP 预警规则管理、告警历史与人工确认归档（写操作需 `admin` JWT） |
| | `GET/POST /api/v1/alerts/recipients` / `notify/test` | 飞书群自定义机器人 Webhook（支持 HMAC-SHA256 签名）配置、测发与审计日志 |
| | `POST /api/v1/alerts/stream/simulate` & `WS /ws/realtime` | `POST → Kafka → Flink 1.19 → WebSocket + 飞书` 流式特征与冲击预警，飞书需配置 |
| **运行监控** | `GET /api/v1/system/release` / `GET /metrics` | 仓库来源、版本和末日、请求计时、响应缓存、错误及回退计数 |
| **缓存** | `GET /api/v1/features/latest?asset_code=SPX&bar_freq=1d` | 查询最近写入的对应热特征，须先有匹配的事件 |
| **多协议聚合** | `POST /graphql` | Strawberry GraphQL 聚合查询（`currentRegime`、`assets`、`recentAlerts`） |

---

## 七、项目目录结构

```text
├── docker-compose.yml              # 16 服务分布式编排（init-secrets/MySQL/ClickHouse/Redis/Kafka/MinIO/Flink/微服务/前端）
├── start.cmd                       # Windows 分布式启动
├── start-local.cmd                 # 本机工作台
├── check-video.cmd                 # 录制完成后的文件检查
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

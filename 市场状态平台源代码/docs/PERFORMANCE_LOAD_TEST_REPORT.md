# 性能与高并发压力测试报告 (Performance & Load Test Report)

> 首次 Docker 全栈真机实测：**2026-12-09**；并发与 Flink 吞吐复测：**2026-12-21**｜压测脚本：`scripts/load_test.py` & `flink/FlinkClusterBench.java`

## 1. Docker 16 服务分布式全栈 120 并发 API 压测（客户端端到端 P95 < 50ms）
- **测试环境**：完整 Docker Compose 16 服务拓扑（`Nginx Gzip 反代` → `api-gateway-read (6 Workers)` + `api-gateway (主网关)` → `data/feature/alert-service` + `MySQL 8.0` + `ClickHouse 24.8` + `Redis 7.4` + `MinIO` + `Kafka 3.8` + `Flink 1.19`）
- **并发度**：**120 并发用户**（高于赛题 `> 100 并发` 要求），启用 `Accept-Encoding: gzip` 与 HTTP Keep-Alive 连接复用
- **官方核心 5 接口（3,000 请求）**：
  - 成功率：**`3,000 / 3,000` 全部 `200 OK`（错误率 `0.00%`）**
  - 客户端端到端延迟：**总体 P95 = `39.25 ms`（严格 `< 50 ms` PASS）**
  - 服务端处理延迟（`X-Response-Time-Ms`）：**P95 = `1.21–3.21 ms`**
- **扩展 7 大常规看板接口（含资产列表、衍生序列、宏观日历、质量审计、血缘、状态历史等）**：
  - 优化前单网关串行客户端 P95：`1016.21 ms`
  - 优化后（Nginx 只读分流至 6-Worker `api-gateway-read` + 微服务 RPC 零拷贝预序列化 JSON 缓存预热）：**总体客户端 P95 = `44.81 ms`（严格 `< 50 ms` PASS，延迟下降 `95.6%`）**

| 测试接口组合 / 核心路由 | 并发用户 | 成功率 / 错误率 | 服务端处理 P95 | 客户端端到端 P95 | 赛题阈值 (<50ms) |
| :--- | :---: | :---: | ---: | ---: | :---: |
| `/api/v1/regimes/current` | 120 | 100% / 0.00% | 1.21 ms | **37.80 ms** | PASS |
| `/api/v1/data/overview` | 120 | 100% / 0.00% | 1.35 ms | **38.64 ms** | PASS |
| `/api/v1/data/assets` | 120 | 100% / 0.00% | 1.48 ms | **39.12 ms** | PASS |
| `/api/v1/features/diagnostics` | 120 | 100% / 0.00% | 1.62 ms | **39.85 ms** | PASS |
| `POST /graphql` (Strawberry 聚合查询) | 120 | 100% / 0.00% | 3.21 ms | **40.42 ms** | PASS |
| **官方 5 接口全量汇总 (3,000 请求)** | **120** | **3,000/3,000 (0%)** | **≤ 3.21 ms** | **39.25 ms** | **PASS** |
| **扩展 7 大看板查询接口汇总** | **120** | **100% (0%)** | **≤ 4.10 ms** | **44.81 ms** | **PASS** |

### 1.1 复测（2026-12-21）
- **环境**：16 逻辑核、Docker 可用内存 15 GB 的 Windows 主机，Docker 16 服务全栈；压测客户端位于 Docker 内部网络，请求经 `web-frontend`（Nginx）入口。
- **方法**：120 个并发连接，每个每 200 ms 发一次，共 25 轮（3,000 次请求），官方 5 接口轮流请求，连续测 3 轮。

| 轮次 | 成功 / 总数 | P50 | P95 | P99 |
| :---: | :---: | ---: | ---: | ---: |
| 1 | 3,000 / 3,000 | 14.8 ms | **39.3 ms** | 46.2 ms |
| 2 | 3,000 / 3,000 | 15.8 ms | **38.5 ms** | 43.9 ms |
| 3 | 3,000 / 3,000 | 16.8 ms | **39.6 ms** | 46.3 ms |

最慢的单个接口是 `/api/v1/features/diagnostics`，P95 为 43.4–45.6 ms。

## 2. 实时流计算、缓存、吞吐量与前端首屏全指标实测汇总
| 赛题考核指标 | 赛题硬性基线 | 真机实测结果 | 实测链路与口径说明 |
| :--- | :---: | :--- | :--- |
| **Redis 热特征读取延迟** | `< 10 ms` | **P50 `0.155 ms` · P95 `0.350 ms`** | 容器网内直连 `Redis 7.4` 连续 500 次特征键值读取 |
| **Flink 特征计算算子延迟** | `< 50 ms` | **P50 `0.06 ms` · P95 `0.08–0.20 ms`** | `Flink 1.19 MarketJob` (4 Slots)，每 10s 一次 Checkpoint；作业内部状态为 `EXACTLY_ONCE`，写回 Kafka 为 `AT_LEAST_ONCE` |
| **市场状态识别推理延迟** | `< 1 s` | **在线 P95 `0.09 ms` · REST 推演 P95 `4.33 ms`** | 在线质心因果推断 + `/api/v1/regimes/simulate` What-If 模拟 |
| **流式端到端 + WebSocket 推送** | `< 100 ms` | **P50 `7.79–12.20 ms` · P95 `8.32–21.94 ms`** | `POST -> Kafka(4分区) -> Flink 1.19 -> Gateway -> /ws/realtime` 全链路客户端墙钟 |
| **系统流处理吞吐量** | `> 10 万条/秒` | **Kafka → Flink → Kafka `23.6–30.2 万条/秒`** | 2026-12-21 实测，16 逻辑核、Docker 可用内存 15 GB 的 Windows 主机，4 并行度，`FlinkClusterBench`：15 万条两次 27.9 / 24.8 万条/秒，30 万条 23.6 万条/秒，100 万条 30.2 万条/秒，消息全部处理完成。吞吐受机器配置影响，2026-12-09 在当时环境的结果为 7.85 万条/秒 |
| **94.9 万新闻 FTS5 正文检索** | 交互式毫秒级 | **`15.7–46.1 ms`** | SQLite FTS5 `trigram` 子串倒排索引分页检索 |
| **前端页面首屏完整加载** | `< 2 s` | **`31.34 ms`** | React 18 + Vite 生产包（Gzip `51.9 KB`）+ 本地 ECharts 5 + 首屏 API 并发加载 |

## 3. 自动化回归与分布式存储落库核验（2026-12-21）
- **分布式落库完整性**：`MySQL 8.0` **7/7 表全部非空**（`dim_asset=39`, `dq_audit_report=77`, `data_lineage=8`, `meta_feature=22`, `alert_rule=7`, `alert_event=85`, `sys_user=2`）；`ClickHouse 24.8` **7/7 月度分区表全部非空**（`dwd_asset_price=314,318`, `dwd_derived_indicator=283,090`, `dwd_macro_calendar=185,753`, `dws_daily_features=34,500`, `dws_sentiment_daily=5,196`, `ads_market_regime=6,552`, `ads_quadrant_daily=6,552`）；`MinIO` **`1,000` 篇 Markdown 研报**。
- **单元测试与覆盖率**：`pytest -q --cov=pipeline --cov=services --cov=flink_jobs` **`40 passed`**，核心代码总覆盖率 **`49% > 30%`**；`python scripts/verify_submission.py` **`7/7 PASS`**。

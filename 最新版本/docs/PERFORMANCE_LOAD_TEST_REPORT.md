# 性能与高并发压力测试报告 (Performance & Load Test Report)

> 最新实测日期：**2026-12-04**｜压测脚本：`scripts/load_test.py`｜原始 66 秒持续压测 JSON 留证：`docs/latest_load_test.json`

## 1. 66 秒持续 120 并发压测实测（7,920 次请求）
- **测试命令**：`python scripts/load_test.py --url http://127.0.0.1:8008 --users 120 --rounds 66 --interval-ms 1000 --output docs/latest_load_test.json`
- **测试目标**：单进程 Uvicorn API Gateway（零拷贝预序列化 JSON L1 缓存 + REST / Strawberry GraphQL + 滑动窗口限流 `600 req/min/IP`）
- **持续时长与总量**：**66 秒持续压测**，120 并发长连接用户 × 66 轮 = **7,920 次请求**（+ 120 次预热）
- **服务端错误率（5xx）**：**`0.00%`**（`0` 次服务端异常）
- **HTTP 状态分布**：`200 OK` = **`6,992`**，**`429 Too Many Requests` = `928`**（全部来自挂有限流中间件的 `/data/overview` 与 `/data/assets`——因 120 个模拟用户共用同一本机回环 IP `127.0.0.1`，60 秒内请求量超过单 IP `600 req/min` 限流阈值而按预期触发限流；因此该轮严格 `passed` 判定为 `false`，需在多源 IP 或按需调高 `RATE_LIMIT` 阈值后于 Docker `:3000` 入口复测）
- **客户端端到端延迟（200 响应）**：P50 = **`31.55 ms`** ｜ **P95 = `40.10 ms`**（全部 5 接口均 `< 41 ms < 50 ms`）｜ P99 = **`83.61 ms`**
- **服务端处理延迟（`X-Response-Time-Ms`）**：总体 P95 = **`0.52 ms`** ｜ 核心均值 = **`0.779 ms`** ｜ L1 缓存命中率 **`96.01%`**

## 2. 66 秒持续压测分接口延迟明细
| 接口路径 | 200 成功 / 总数 | 429 限流触发 | 服务端 P95 (ms) | 客户端 P50 (ms) | 客户端 P95 (ms) | 客户端 P95 < 50ms |
| :--- | ---: | ---: | ---: | ---: | ---: | :---: |
| `/api/v1/regimes/current` | 1,584 / 1,584 | 0 | 0.12 | 31.24 | **39.22** | PASS |
| `/api/v1/data/overview` | 1,121 / 1,584 | 463 (单IP限流) | 0.11 | 31.26 | **40.69** | PASS |
| `/api/v1/data/assets` | 1,119 / 1,584 | 465 (单IP限流) | 0.14 | 31.55 | **40.37** | PASS |
| `/api/v1/features/diagnostics` | 1,584 / 1,584 | 0 | 0.10 | 30.90 | **40.01** | PASS |
| `/graphql` | 1,584 / 1,584 | 0 | 27.49 | 32.29 | **40.90** | PASS |

> 附：短时 120 并发爆发测试（10 轮 × 200ms = 1,200 次，未触发单 IP 每分钟限流窗口）实测 **`1,200 / 1,200` 全部 `200 OK`**，总体客户端 P95 = **`42.87 ms`**（`passed: true`）。

## 3. WebSocket、全文检索与计算内核口径边界
| 指标类别 | 实测口径与环境 | 数值 | 说明 |
| :--- | :--- | :--- | :--- |
| WebSocket 握手 + 首条心跳 | `/ws/realtime` 建连至收到首个 `regime_heartbeat` | **`25.94 ms`** | 仅衡量建连与初始心跳，不代表高频行情吞吐 |
| WebSocket 真实事件端到端推送 | 120 并发 HTTP 压力下，`POST /alerts/stream/simulate` → 客户端收到 `stream_tick`（5 次实测） | 均值 **`7.70 ms`**（热态 `1.48–2.10 ms`，最大 `31.69 ms`） | 单条 `bar_freq="tick"` 真实事件端到端推送实测 |
| 90 万条新闻 FTS5 正文检索 | SQLite FTS5 `trigram` 倒排索引（如 `会上董秘` 338 条） | **`15.7–46.1 ms`** | 独立于核心缓存均值统计 |
| 纯计算内核微批吞吐 | 单进程 NumPy 10 万条微批（`run_throughput_benchmark`） | `>100,000 events/s` | 仅反映纯计算内核，非 Kafka+Flink 全链路实测 |
| Docker 交付入口复测 | `http://127.0.0.1:3000`（Nginx + 6 读副本池） | 待 Docker 环境实测 | 部署到含 Docker 机器后按 README 命令复测 |

## 4. 实时流口径与自动化测试回归（2026-12-04）
- **频率口径全链路贯通**：`bar_freq`（`1d` 日频 / `tick` 盘中逐笔）已贯穿 API 请求、`RealtimeStreamEngine`、Kafka `market.price.dwd`、Flink `StreamingWindowFeatureEngine` 与 `KeyedProcessFunction` 包装层（统一复合键 `asset_code:bar_freq`）、`online-ml/river` 状态键与邮件/飞书通知单位（日频 `%` / 逐笔 `bps` / 缺失显示 `暂无`）。
- **在线推断口径区分**：在线流 GMM 路径显式返回 `inference_method="online_centroid_approx"` 并在页面标注 `[在线质心近似]`，与离线完整协方差 GMM 后验严格区分。
- **完整三包回归与覆盖率**：`pytest --cov=pipeline --cov=services --cov=flink_jobs` **`25/25 PASS`**（8.15s），总覆盖率 **`48%`**（`flink_jobs` 72%、核心微服务 75%–89%，高于赛题 >30% 要求）。

# JMeter 压力测试报告

**2026-12-27 · 本机回环 · 完整诊断 · 每组 12,000 请求**

标准依赖下，新版 120 个活跃用户、峰值 120 个线程，12,000 次请求均成功，客户端 P95 为 3 ms、P99 为 5 ms，实际吞吐 547.85 次/秒。7 次耗时达到或超过 50 ms。只验证本次短时分散访问。

## 1　方法

使用 [dashboard.jmx](../scripts/dashboard.jmx) 和 JMeter 5.6.3 非图形模式。2 秒内逐步启动 120 个线程，每线程循环 20 次，每轮顺序请求五个接口。每个请求前等待 200 ms，使用持久连接和 gzip，不给诊断接口增加轻量参数。预期样本数为 120 × 20 × 5。

HTTP 200 和对应内容断言都通过才算成功。分位数包含全部请求，按耗时排序后取向上取整的秩次。吞吐分母为最早请求的开始至最晚请求的完成时间。活跃用户数不代表每个瞬间同时在途的请求数。测试机与隔离策略见[性能优化报告](PERFORMANCE_OPTIMIZATION_REPORT.md)。

## 2　四组原始样本

延迟单位为毫秒。基线为旧网关入口和本次业务服务、数据，使用相同的单进程限流额度。每行链接指向压缩 JTL。

| 方案 | 时长 / 秒 | 请求 / 秒 | P50 | P95 | P99 | 最大 | 失败 | 低于 50 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| [httptools 基线](evidence/stdref.jtl.gz) | 21.980 | 545.95 | 1 | 5 | 10 | 85 | 0 | 11,977 |
| [httptools 新版](evidence/standard.jtl.gz) | 21.904 | 547.85 | 1 | 3 | 5 | 51 | 0 | 11,993 |
| [h11 基线](evidence/reference.jtl.gz) | 21.992 | 545.65 | 1 | 4 | 21 | 129 | 0 | 11,957 |
| [h11 新版](evidence/final.jtl.gz) | 21.931 | 547.17 | 1 | 2 | 4 | 52 | 0 | 11,998 |

## 3　标准依赖下的新版分项

| 路径 | 内容断言 | 请求 | P95 / ms | P99 / ms | 最大 / ms | 失败 | ≥ 50 ms |
|---|---|---:|---:|---:|---:|---:|---:|
| GET /api/v1/regimes/current | regime_label | 2,400 | 2 | 6 | 33 | 0 | 0 |
| GET /api/v1/data/overview | asset_price_rows | 2,400 | 2 | 6 | 51 | 0 | 7 |
| GET /api/v1/data/assets | asset_code | 2,400 | 2 | 5 | 13 | 0 | 0 |
| GET /api/v1/features/diagnostics | quadrant | 2,400 | 3 | 5 | 14 | 0 | 0 |
| POST /graphql | currentRegime | 2,400 | 2 | 4 | 9 | 0 | 0 |

7 个较慢请求占全组 0.058%，均在数据概览。内容断言仅检查关键字段，业务数值另由自动化测试核对。

## 4　独立复测

在项目根目录运行。先使用独立测试仓库副本，关闭一切真实外发。命令以 Windows PowerShell 为例。JMeter 与 Java 需要可用。以下修改只影响第一个终端启动的测试进程。

```powershell
$env:LOCAL_DB_PATH = (Resolve-Path '.\test-copy.db').Path
$env:API_RATE_LIMIT_PER_MIN = '36000'
$env:FEISHU_WEBHOOK_URL = ''
$env:FEISHU_WEBHOOK_SECRET = ''
.\start-local.cmd --no-browser
```

在第二个终端使用新的空结果文件名。若要复验标准依赖，确认当前 Python 已装 httptools。保留每次结果，不覆盖已归档样本。

```powershell
jmeter -n -t scripts/dashboard.jmx -Jhost=127.0.0.1 -Jport=8765 -Jloops=20 -l run01.jtl
python scripts/summarize_benchmarks.py run01.jtl
python scripts/summarize_benchmarks.py docs/evidence/standard.jtl.gz
```

同步突发另起实验，每轮等待限流窗口恢复或以相同的独立网关进程复测，五轮分别输出 burst01 至 burst05。

```powershell
python scripts/load_test.py --url http://127.0.0.1:8765 --users 120 --rounds 25 --interval-ms 200 --output burst01.json
```

对比时按相同解析器、网关模块、数据、额度、缓存状态和客户端方式分组。20 份逐轮 JSON 位于 [evidence](evidence)，文件名前缀与四份 JTL 相同。`latest_load_test.json` 为新版标准组第 2 轮，其 P95 等于五轮中位数。完整汇总见 [benchmark-summary.json](evidence/benchmark-summary.json)。

## 5　旧部署异常与下一次全栈验证

旧版 Docker 入口 3100 在首个完整汇总窗口内约 30 秒收到 720 次请求，出现 200 次错误，占 27.78%。随后停止试验。保留[原摘要](evidence/old-docker-incomplete.txt)，不能作为新版或完整 12,000 次基准。

待可管理 Docker 的环境就绪后，使用独立项目和空卷重建。核对网关与仓库版本、Flink 作业及存储健康，再使用 3100 端口执行相同 JMX，并单独记录 8100 直连、分布式链路与推送结果。失败批次和成功批次均保留。

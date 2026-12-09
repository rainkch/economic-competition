# Platform Specification (真理之源)

## Requirement 1: 五类数据全覆盖入库与展示
- **Scenario: 行情价格入库**：39 个全球资产 CSV 与 `代码对照.csv` 全部经日期正则校验、冲突/重复隔离后写入 `dwd_asset_price` 与 `dim_asset`，支持按资产大类筛选与曲线查询。
- **Scenario: 衍生指标入库**：`指标集1_数据.xlsx` 全部 31 个 Sheet（X01-X31）与 `商品期货日成交额.xlsx` 全部标准化落库并支持多指标对比。
- **Scenario: 宏观事件日历入库**：`日历数据.xlsx` 约 18 万条记录按国家/指标/公布日期落库，自动计算 `surprise = actual - forecast`。
- **Scenario: 新闻舆情入库**：`新闻.zip`、`科技.csv`、`公众号.xlsx` 全量流式扫描清洗、计算情绪得分与热度聚合指标落库，并保留代表性明细供看板检索。
- **Scenario: 研报文本入库**：`全球资金信息摘要.zip` 全部 ~1,000 篇 Markdown 原文写入 MinIO 对象存储（及本地镜像），提取日期、标题、主题标签、情绪分落库并支持看板全文阅读。

## Requirement 2: 市场状态识别与预警
- **Scenario: 样本外一致性验证**：Regime 模型必须严格按时间切分训练/测试集，禁止未来数据泄露，并输出训练集与测试集评估指标及历史金融危机事件对照表。
- **Scenario: 智能预警规则引擎**：支持通过 JSON 规则动态配置阈值与组合条件（如波动率分位 > 90% 且 Regime 切换至 Risk-Off），触发后写入 `alert_event` 并经 WebSocket 推送前端。

## Requirement 3: 接口、安全与性能
- **Scenario: 认证与安全**：管理与写接口强制 JWT 认证；所有数据库查询必须参数化，禁止字符串拼接 SQL；所有密钥/密码从环境变量读取。
- **Scenario: 多协议支持**：Gateway 同时暴露 RESTful `/api/v1/*`、GraphQL `/graphql`、WebSocket `/ws/realtime` 与 OpenAPI `/docs`。

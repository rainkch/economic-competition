# Tasks: 落地任务清单

- [x] **T1**: 解压并盘点全部 5 类竞赛数据源与字段口径
- [x] **T2**: 完成 OpenSpec 四件套与数据库初始化 SQL（MySQL + ClickHouse）
- [x] **T3**: 编写 `docker-compose.yml` 与各服务 `Dockerfile`（一键启动全栈）
- [x] **T4**: 升级数据清洗与多源适配器（复用 `competition_cleaning` 校验逻辑，支持全部 5 类数据批量清洗、SHA256 归档、质量监控与血缘落库）
- [x] **T5**: 实现 PyFlink 流式特征计算作业（滚动窗口 + CEP + Checkpoint 配置）
- [x] **T6**: 实现多维度特征工程、Market Regime 识别模型、防过拟合验证与资产配置回测
- [x] **T7**: 实现微服务群（Data / Feature / Alert / API Gateway + JWT + 限流 + 二级缓存 + GraphQL + WebSocket）
- [x] **T8**: 实现自研 React 18 + ECharts 前端可视化平台（覆盖 5 类全量数据、Regime 工作室、预警中心、血缘治理与拖拽看板）
- [x] **T9**: 编写单元测试与集成测试（Python 核心语句覆盖率约 48%，要求 >30%），完成性能验证与交付文档（README + 架构决策 ADR + 方案报告）

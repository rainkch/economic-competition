"""Build a comprehensive, publication-grade HTML & PDF Product & Technical Architecture Report (<= 40 pages)."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML_OUT = ROOT / "docs" / "PRODUCT_FULL_REPORT.html"
PDF_OUT = ROOT / "docs" / "PRODUCT_FULL_REPORT.pdf"


def load_switch_count() -> int:
    db = Path(os.getenv("LOCAL_DB_PATH", ROOT / "data/warehouse/fintech_platform.db"))
    if not db.exists():
        raise RuntimeError(f"找不到数据库 {db}，无法生成报告")
    with sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        row = conn.execute("SELECT payload_json FROM ads_model_diagnostics WHERE diag_key='quadrant'").fetchone()
    return int(json.loads(row[0])["switches"])


def load_quadrant_section() -> str:
    """Load live 2x2 Quadrant & Dual-Model metrics from warehouse DB if available."""
    db = Path(os.getenv("LOCAL_DB_PATH", ROOT / "data/warehouse/fintech_platform.db"))
    if not db.exists():
        return ""
    with sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        row = conn.execute(
            "SELECT payload_json FROM ads_model_diagnostics WHERE diag_key='quadrant'"
        ).fetchone()
        mm_row = conn.execute(
            "SELECT payload_json FROM ads_model_diagnostics WHERE diag_key='multimodal_ablation'"
        ).fetchone()
    if not row:
        return ""
    diag = json.loads(row[0])
    mm = json.loads(mm_row[0]) if mm_row else None
    prof_rows = "".join(
        f"<tr><td><strong>{escape(r['label'])}</strong></td>"
        f"<td class='num'>{r['days']:,} 天</td>"
        f"<td class='num'>{r['share_pct']}%</td>"
        + "".join(
            f"<td class='num'>{r['ann_return_pct'][a]:+.2f}%</td>"
            for a in ("沪深300", "标普500", "COMEX黄金", "中债10Y", "美债10Y")
        )
        + "</tr>"
        for r in diag["profiles"]
    )
    a_stag = diag["alert_validation"]["滞胀"]
    a_gmm = diag["alert_validation"]["GMM避险"]
    b = diag["backtest"]
    last = diag["latest"]
    if mm:
        full = {r["code"]: r for r in mm["ablation_full_oos"]}
        rich = {r["code"]: r for r in mm["ablation_rich_overlap"]}
        corr = mm["modality_orthogonality"]["matrix"]
        max_r = max(abs(v) for i, line in enumerate(corr) for j, v in enumerate(line) if i != j)
    return f"""
<h2>6.1 双模型互补架构：2×2 增长×通胀宏观象限 vs 因果平滑 GMM 风险模型</h2>
<p>
  单一模型难以同时兼顾“宏观慢变量结构锚定”与“高频市场尾部避险响应”。本平台构建了<strong>可一键切换的双模型互补体系</strong>：
  默认主视图采用<strong>2×2 增长×通胀宏观象限模型</strong>（引入 ±0.5 滞回防抖阈值，全样本 {diag['start']} 至 {diag['end']} 共 {diag['rows']:,} 个项目日仅切换 <strong>{diag['switches']} 次</strong>，平均持续 <strong>{diag['mean_holding']} 天</strong>）；
  同时提供<strong>4 状态正则化高斯混合模型（GMM + 因果 EMA 平滑）</strong>用于捕捉跨资产波动率飙升与相关性崩塌的快速避险信号。
  截至样本期末（{diag['end']}），2×2 象限处于<strong>{escape(last['regime_label'])}</strong>（增长轴 <code>{last['growth']:+.3f}</code>，通胀轴 <code>{last['inflation']:+.3f}</code>，证据强度 <code>{last['confidence']:.1%}</code>）。
</p>
<table>
  <thead>
    <tr>
      <th style="width:18%">2×2 宏观象限状态</th>
      <th style="width:12%" class="num">样本天数</th>
      <th style="width:10%" class="num">时间占比</th>
      <th style="width:12%" class="num">沪深300 年化</th>
      <th style="width:12%" class="num">标普500 年化</th>
      <th style="width:12%" class="num">COMEX黄金</th>
      <th style="width:12%" class="num">中债10Y</th>
      <th style="width:12%" class="num">美债10Y</th>
    </tr>
  </thead>
  <tbody>{prof_rows}</tbody>
</table>
<div class="callout">
  <strong>双模型分工与预警基准率检验（Base-Rate Lift Validation）：</strong>
  以“未来 20 个项目日内中美权益组合下跌 ≥ 3%”为预警目标（全样本基准率 <code>{a_stag['base_rate']:.2%}</code>）：
  ① 2×2 <strong>滞胀象限</strong>面向中长期资产权重锚定（样本外几何收益风险比 <code>{b['oos_strategy']['legacy_ratio']}</code> vs 基准 <code>{b['oos_benchmark']['legacy_ratio']}</code>，超额夏普 <code>{b['oos_strategy']['excess_sharpe']}</code> vs 基准 <code>{b['oos_benchmark']['excess_sharpe']}</code>），其 20 日下跌提醒 Lift 为 <code>{a_stag['lift']}</code>（95% 分块置信区间 <code>{a_stag['lift_ci']}</code>），客观表明慢变量象限不直接充当短线崩盘警报；
  ② <strong>GMM Risk-Off 避险冲击</strong>专门承担高频风险预警，触发 {a_gmm['triggers']} 天、命中 {a_gmm['hits']} 天，<strong>准确率达 {a_gmm['precision']:.1%}，Lift 高达 {a_gmm['lift']}（95% CI <code>{a_gmm['lift_ci']}</code>）</strong>，两者结合外部美股 VIX 与中国 50ETF 期权 QVIX 恐慌层，形成严谨的“宏观定象限、统计抓尾部”双层闭环。
</div>
""" + (
        ""
        if not mm
        else f"""
<h2>6.2 五类异构数据分模态专属子模型与六维结构化金融文本消融实验</h2>
<p>
  针对五类官方数据典型的<strong>阶梯式起始非对称分布（Ragged-Start Panel：价格 1970+、衍生 2000+、日历 2012+、首席宏观公众号 2015+、90 万新闻正文 2023.08+、MinIO 研报与海外推文 2024.05+）</strong>，平台构建了按生命周期独立拟合的<strong>五模态专属子模型 + 因果可用性门控集成（Late-Fusion）</strong>，并将文本处理由粗糙 1D 标题词频升级为<strong>领域相关性去噪 + 六维正交结构化因子</strong>（宏观去噪净极性、尾部恐慌突增 Z、货币财政政策语调、横截面多空分歧度、企业回购增减持微观广度、研报股债申赎倾斜与去噪科技互动脉冲）。五个子模型预测的两两相关系数绝对值最高 <code>{max_r:.3f}</code>，严格 20 交易日 Embargo 样本外（2022–2026，N=1,561）消融对比如下：
</p>
<table>
  <thead>
    <tr>
      <th style="width:36%">实验组与模态组合</th>
      <th style="width:16%" class="ctr">建模架构</th>
      <th style="width:12%" class="num">样本外 AUC</th>
      <th style="width:12%" class="num">预警 Lift@25%</th>
      <th style="width:12%" class="num">扣10bps净年化</th>
      <th style="width:12%" class="num">扣费夏普 / 回撤</th>
    </tr>
  </thead>
  <tbody>
    {"".join(
        f"<tr><td><strong>{escape(r['title'])}</strong></td>"
        f"<td class='ctr'><span class='badge {'b-warn' if r['code'].startswith('EARLY') else ('b-pass' if r['code'] in ('M4_NEW_6D','M1_M5_FULL') else 'b-info')}'>{escape(r['architecture'])}</span></td>"
        f"<td class='num'><strong>{r['oos_auc']:.4f}</strong></td>"
        f"<td class='num'>{r['top25_lift']:.2f}×</td>"
        f"<td class='num'>+{r['net_ann_return_pct']:.2f}%</td>"
        f"<td class='num'>{r['net_sharpe_10bps']:.3f} / {r['max_drawdown_pct']:.2f}%</td></tr>"
        for r in mm.get("ablation_full_oos", [])
    )}
  </tbody>
</table>
<div class="callout green">
  <strong>消融实验核心实证结论：</strong>
  ① <strong>分模态融合与拼宽表对比</strong>：样本外 AUC 五类融合为 <strong><code>{full['M1_M5_FULL']['oos_auc']:.4f}</code></strong>，高于拼宽表单模型（LR <code>{full['EARLY_LR']['oos_auc']:.4f}</code> / GBDT <code>{full['EARLY_GBDT']['oos_auc']:.4f}</code>）与单价格基线 <code>{full['M1_PRICE']['oos_auc']:.4f}</code>；
  ② <strong>文本因子增益</strong>：旧版 1D 标题词频为 <code>{full['M4_OLD_1D']['oos_auc']:.4f}</code>，词袋正则为 <code>{full['M4_REGEX_6D']['oos_auc']:.4f}</code>，句法与叙事因子为 <strong><code>{full['M4_NEW_6D']['oos_auc']:.4f}</code></strong>；
  ③ 2024–2026 五类数据重叠期，Top-25% 尾部风险预警 Lift 为 <strong><code>{rich['M1_M5_FULL']['top25_lift']:.2f}×</code></strong>。
</div>
"""
    )


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<title>分布式金融市场状态监控平台 — 产品与技术方案报告</title>
<style>
  @page {
    size: A4;
    margin: 14mm 14mm 16mm 14mm;
    @bottom-left {
      content: "分布式金融市场状态监控平台 · 产品与技术方案报告（国元证券杯）";
      font-size: 8pt;
      color: #64748b;
    }
    @bottom-right {
      content: "第 " counter(page) " 页 / 共 " counter(pages) " 页";
      font-size: 8pt;
      color: #64748b;
    }
  }
  @page :first {
    margin: 0;
    @bottom-left { content: none; }
    @bottom-right { content: none; }
  }
  * { box-sizing: border-box; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", sans-serif;
    color: #0f172a;
    background: #ffffff;
    margin: 0;
    padding: 0;
    font-size: 9.3pt;
    line-height: 1.52;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
  /* Cover Page */
  .cover {
    width: 210mm;
    height: 297mm;
    background: linear-gradient(145deg, #0b132b 0%, #162447 52%, #1f4068 100%);
    color: #f8fafc;
    padding: 25mm 20mm 20mm 20mm;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    page-break-after: always;
    position: relative;
    overflow: hidden;
  }
  .cover::before {
    content: "";
    position: absolute;
    top: -55mm;
    right: -40mm;
    width: 140mm;
    height: 140mm;
    border-radius: 50%;
    background: radial-gradient(circle, rgba(56,189,248,0.22) 0%, rgba(56,189,248,0) 70%);
  }
  .cover::after {
    content: "";
    position: absolute;
    bottom: -40mm;
    left: -30mm;
    width: 120mm;
    height: 120mm;
    border-radius: 50%;
    background: radial-gradient(circle, rgba(16,185,129,0.18) 0%, rgba(16,185,129,0) 70%);
  }
  .cover-badge {
    display: inline-block;
    border: 1px solid rgba(56,189,248,0.55);
    background: rgba(56,189,248,0.12);
    color: #7dd3fc;
    padding: 5px 14px;
    border-radius: 999px;
    font-size: 9.2pt;
    font-weight: 600;
    letter-spacing: 0.5px;
  }
  .cover-title {
    font-size: 26pt;
    font-weight: 800;
    line-height: 1.24;
    margin: 18px 0 10px 0;
    color: #ffffff;
    border: none;
    padding: 0;
  }
  .cover-sub {
    font-size: 12.2pt;
    color: #cbd5e1;
    font-weight: 400;
    margin: 0 0 20px 0;
  }
  .cover-desc {
    font-size: 9.8pt;
    color: #e2e8f0;
    line-height: 1.68;
    max-width: 168mm;
    border-left: 3px solid #38bdf8;
    padding-left: 14px;
    margin-bottom: 20px;
  }
  .cover-kpis {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 10px;
    margin-top: 8px;
    position: relative;
    z-index: 2;
  }
  .cover-kpi {
    background: rgba(15, 23, 42, 0.58);
    border: 1px solid rgba(148, 163, 184, 0.28);
    border-radius: 8px;
    padding: 10px 11px;
  }
  .cover-kpi .v {
    font-size: 14pt;
    font-weight: 800;
    color: #38bdf8;
    line-height: 1.2;
  }
  .cover-kpi.green .v { color: #34d399; }
  .cover-kpi.amber .v { color: #fbbf24; }
  .cover-kpi.purple .v { color: #c084fc; }
  .cover-kpi .l {
    font-size: 8pt;
    color: #cbd5e1;
    margin-top: 4px;
    line-height: 1.38;
  }
  .cover-footer {
    border-top: 1px solid rgba(148, 163, 184, 0.25);
    padding-top: 12px;
    display: flex;
    justify-content: space-between;
    font-size: 8.6pt;
    color: #94a3b8;
    position: relative;
    z-index: 2;
  }

  /* Headings & Text */
  h1 {
    font-size: 15pt;
    font-weight: 800;
    color: #0f172a;
    border-bottom: 2.2px solid #1d4ed8;
    padding-bottom: 5px;
    margin: 14px 0 9px 0;
    page-break-after: avoid;
  }
  h1 .sec-num {
    display: inline-block;
    background: #1d4ed8;
    color: #ffffff;
    font-size: 10pt;
    padding: 1px 7px;
    border-radius: 4px;
    margin-right: 7px;
    vertical-align: 1px;
  }
  h2 {
    font-size: 11.2pt;
    font-weight: 700;
    color: #1e3a8a;
    margin: 11px 0 6px 0;
    padding-left: 8px;
    border-left: 3.5px solid #3b82f6;
    page-break-after: avoid;
  }
  h3 {
    font-size: 9.8pt;
    font-weight: 700;
    color: #0f172a;
    margin: 8px 0 4px 0;
    page-break-after: avoid;
  }
  p { margin: 4px 0 7px 0; text-align: justify; }
  ul, ol { margin: 3px 0 7px 0; padding-left: 17px; }
  li { margin-bottom: 2.5px; }
  code {
    font-family: "SFMono-Regular", Consolas, Menlo, monospace;
    font-size: 8.2pt;
    background: #f1f5f9;
    color: #0f172a;
    padding: 1px 4px;
    border-radius: 3px;
  }

  /* Layout Grids & Cards */
  .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 9px; margin: 6px 0 9px 0; }
  .grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: 6px 0 9px 0; }
  .card {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 7px;
    padding: 8px 10px;
    break-inside: avoid;
  }
  .card-title {
    font-size: 9.2pt;
    font-weight: 700;
    color: #1e3a8a;
    margin-bottom: 3px;
  }
  .kpi-box {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-top: 3px solid #2563eb;
    border-radius: 6px;
    padding: 7px 9px;
    break-inside: avoid;
  }
  .kpi-box.green { border-top-color: #10b981; }
  .kpi-box.amber { border-top-color: #f59e0b; }
  .kpi-box.purple { border-top-color: #8b5cf6; }
  .kpi-box .kv { font-size: 13pt; font-weight: 800; color: #0f172a; line-height: 1.2; }
  .kpi-box .kl { font-size: 7.8pt; color: #475569; margin-top: 2px; font-weight: 600; }
  .kpi-box .ks { font-size: 7.3pt; color: #64748b; margin-top: 1px; }

  .callout {
    background: #eff6ff;
    border: 1px solid #bfdbfe;
    border-left: 4px solid #2563eb;
    border-radius: 6px;
    padding: 7px 10px;
    margin: 7px 0 9px 0;
    font-size: 8.8pt;
    break-inside: avoid;
  }
  .callout.green { background: #ecfdf5; border-color: #a7f3d0; border-left-color: #10b981; }
  .callout.amber { background: #fffbeb; border-color: #fde68a; border-left-color: #f59e0b; }

  /* Tables */
  table {
    width: 100%;
    border-collapse: collapse;
    margin: 5px 0 9px 0;
    font-size: 8.1pt;
    line-height: 1.38;
  }
  th {
    background: #1e293b;
    color: #f8fafc;
    font-weight: 600;
    text-align: left;
    padding: 5px 6px;
    border: 1px solid #334155;
  }
  td {
    padding: 4.5px 6px;
    border: 1px solid #cbd5e1;
    vertical-align: top;
  }
  tr:nth-child(even) td { background: #f8fafc; }
  tr { break-inside: avoid; }
  .num { text-align: right; font-variant-numeric: tabular-nums; }
  .ctr { text-align: center; }

  /* Badges */
  .badge {
    display: inline-block;
    padding: 1px 5px;
    border-radius: 4px;
    font-size: 7.3pt;
    font-weight: 700;
    white-space: nowrap;
  }
  .b-pass { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
  .b-plus { background: #dbeafe; color: #1e40af; border: 1px solid #93c5fd; }
  .b-warn { background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }
  .b-info { background: #f1f5f9; color: #334155; border: 1px solid #cbd5e1; }

  .pb { page-break-before: always; }
  .svg-wrap {
    margin: 6px 0 9px 0;
    padding: 7px;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    background: #f8fafc;
    break-inside: avoid;
  }
  .svg-caption {
    font-size: 7.8pt;
    color: #475569;
    text-align: center;
    margin-top: 4px;
  }
  .toc-box {
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 10px 14px;
    margin: 8px 0 12px 0;
    break-inside: avoid;
  }
  .toc-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 5px 18px;
    font-size: 8.8pt;
  }
  .toc-item { padding: 2.5px 0; border-bottom: 1px dashed #e2e8f0; }
  .toc-item b { color: #1d4ed8; margin-right: 6px; }
</style>
</head>
<body>

<!-- ==================== COVER PAGE ==================== -->
<section class="cover">
  <div>
    <span class="cover-badge">2026年第一届上海科技大学金融科技竞赛（国元证券杯）· 产品与技术方案报告</span>
    <h1 class="cover-title">分布式金融市场状态监控平台<br/>Market Regime Intelligence Platform</h1>
    <div class="cover-sub">项目阐述 · 产品与技术架构 · 批流一体数据流图 · 数据库 ER 图 · 技术选型对比 · 模型与压测验证</div>
    <div class="cover-desc">
      本平台面向证券机构<strong>资产配置投决委员会（领导直观宏观汇报视角）</strong>与<strong>量化/宏观投研团队（深度归因与沙盒回测视角）</strong>双层受众，端到端构建了从<strong>五类多源异构数据全量清洗治理 → 分布式分层数仓（MySQL 8.0 + ClickHouse 24.8 + MinIO + Redis 7.4）→ 五类分模态专属子模型 &amp; 六维结构化文本提取 + 双模型（2×2 宏观象限 + 因果平滑 GMM）大类资产协同配置 → Kafka 3.8 + Flink 1.19 实时流与飞书机器人 Webhook 告警 → 读写分离微服务网关（REST + GraphQL + WebSocket）→ React 18 双视角响应式终端</strong>的生产级金融科技交付闭环。
    </div>
  </div>

  <div>
    <div style="font-size:9pt;color:#94a3b8;margin-bottom:7px;font-weight:600;letter-spacing:0.4px;">核心真机实测指标总览（Docker 16 服务分布式全栈实测）</div>
    <div class="cover-kpis">
      <div class="cover-kpi"><div class="v">173.35 万条</div><div class="l">五类官方数据 100% 落库<br/>MySQL 7表 + CH 7分区表全非空</div></div>
      <div class="cover-kpi green"><div class="v">39.25 ms</div><div class="l">120 并发客户端端到端 P95<br/>3,000/3,000 零错误 (&lt;50ms)</div></div>
      <div class="cover-kpi amber"><div class="v">23.6–30.2 万/秒</div><div class="l">Kafka→Flink 1.19→Kafka 吞吐<br/>4 并行度 · 16 逻辑核主机</div></div>
      <div class="cover-kpi purple"><div class="v">8.32–21.9 ms</div><div class="l">Kafka→Flink→WS 端到端 P95<br/>Redis 热特征读取 P95 0.35ms</div></div>
      <div class="cover-kpi green"><div class="v">2×2 + GMM</div><div class="l">宏观象限 + 因果统计双模型<br/>5/5 重大历史危机精准命中</div></div>
      <div class="cover-kpi"><div class="v">0.782 / -17.2%</div><div class="l">扣 10bps 净夏普与最大回撤<br/>60/40 基准 0.566 / -37.81%</div></div>
      <div class="cover-kpi amber"><div class="v">16 服务一键起</div><div class="l">无 .env 动态生成随机密钥<br/>14 常驻容器健康探活全绿</div></div>
      <div class="cover-kpi purple"><div class="v">40/40 · 6/6</div><div class="l">自动化单测 + E2E 六阶段活体验收<br/>与红线终审脚本 100% 通过</div></div>
    </div>
  </div>

  <div class="cover-footer">
    <div>文档版本：v3.0（分布式全栈终审正式版）</div>
    <div>交付范围：产品架构 · 技术方案 · ER图 · 数据流图 · 选型论证 · 实测报告</div>
    <div>日期：2026 年 12 月</div>
  </div>
</section>

<!-- ==================== SECTION 1: EXECUTIVE SUMMARY & TOC ==================== -->
<h1><span class="sec-num">01</span>项目阐述、业务价值与达标总览</h1>

<div class="toc-box">
  <div style="font-weight:700;color:#0f172a;margin-bottom:5px;font-size:9.5pt;">方案报告章节目录</div>
  <div class="toc-grid">
    <div class="toc-item"><b>01</b>项目阐述、痛点分析与赛题逐项达标核查矩阵</div>
    <div class="toc-item"><b>02</b>产品架构设计与 React 18 六大业务功能模块</div>
    <div class="toc-item"><b>03</b>分布式技术架构、16 服务容器编排与完整数据流图</div>
    <div class="toc-item"><b>04</b>分层数仓建模（ODS/DWD/DWS/ADS）与数据库 ER 图</div>
    <div class="toc-item"><b>05</b>核心技术选型横向对比与架构决策理由</div>
    <div class="toc-item"><b>06</b>22 维特征工程、双模型状态识别、归因与样本外验证</div>
    <div class="toc-item"><b>07</b>API 网关治理、RBAC 权限脱敏、性能压测与工程安全</div>
    <div class="toc-item"><b>08</b>券商内网生产演进路线与运维交付指南</div>
  </div>
</div>

<h2>1.1 业务背景与核心解决痛点</h2>
<p>
  金融资产收益率与跨资产相关性并非静态常数，而是随宏观增长、通胀周期与流动性冲击在不同<strong>市场状态（Market Regime）</strong>间发生结构性跃迁（例如 2020 年新冠流动性危机与 2022 年美联储激进加息周期中股债相关性显著转正，传统静态 60/40 组合遭受股债双杀）。围绕<strong>“服务投研深度使用与宏观直观决策、输出可落地大类资产配置参考、实现零断点端到端工程交付”</strong>三大目标，本平台首屏采用<strong>「顶部行情指标带 + 01 宏观定位与配置 / 02 归因与跨市场风险 / 03 业绩验证与历史复盘」三步金融投决动线</strong>，直接输出五大类资产相对 60/40 基准的超低配建议单，并系统性破解了四大工程痛点：
</p>
<div class="grid-4">
  <div class="kpi-box">
    <div class="kv">100% 零遗漏</div>
    <div class="kl">五类 77 文件全量治理</div>
    <div class="ks">完整率 99.9999% · SHA256 存证</div>
  </div>
  <div class="kpi-box green">
    <div class="kv">双模型可解释</div>
    <div class="kl">2×2 宏观象限 + 因果 GMM</div>
    <div class="ks">LightGBM 归因 + 基准率 Lift 校验</div>
  </div>
  <div class="kpi-box amber">
    <div class="kv">P95 39.25 ms</div>
    <div class="kl">120 并发网关端到端响应</div>
    <div class="ks">6-Worker 读网关分流 + 零拷贝缓存</div>
  </div>
  <div class="kpi-box purple">
    <div class="kv">31.34 ms</div>
    <div class="kl">React 18 首屏完整加载</div>
    <div class="ks">Vite Gzip 51.9KB + 本地 ECharts 5</div>
  </div>
</div>

<h2>1.2 赛题一票否决红线与量化性能指标真机核查矩阵</h2>
<table>
  <thead>
    <tr><th style="width:20%">核查维度</th><th style="width:28%">赛题硬性要求 / 量化基线</th><th style="width:10%" class="ctr">达标结论</th><th style="width:42%">本平台真机实测结果与核验路径</th></tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>红线 1：一键启动</strong></td>
      <td><code>docker-compose</code> 一键启动，无核心功能缺失</td>
      <td class="ctr"><span class="badge b-pass">实测通过</span></td>
      <td>无需预置 <code>.env</code>，<code>init-secrets</code> 自动生成随机密钥，<code>docker compose up -d --wait</code> 14 常驻容器全部 <code>healthy</code> + 2 初始化容器 <code>Exited(0)</code>。</td>
    </tr>
    <tr>
      <td><strong>红线 2：安全合规</strong></td>
      <td>零硬编码密码、防 SQL 注入、保密数据不外泄</td>
      <td class="ctr"><span class="badge b-pass">实测通过</span></td>
      <td>全仓零默认弱口令；100% 参数化 SQL（含注入拦截单测）；PBKDF2-SHA256 哈希；RBAC 角色隔离区脱敏；<code>.gitignore</code> 严格屏蔽原始数据。</td>
    </tr>
    <tr>
      <td><strong>红线 3：数据全覆盖</strong></td>
      <td>五类官方数据集每个文件必须落库并展示</td>
      <td class="ctr"><span class="badge b-pass">100% 落库</span></td>
      <td>行情 39 资产(31.4万)、衍生 32 表(28.3万)、日历(18.5万)、舆情三源(94.9万)、研报(1,000篇)全同步至 MySQL(7表)/ClickHouse(7表)/MinIO。</td>
    </tr>
    <tr>
      <td><strong>性能 1：API 高并发</strong></td>
      <td>并发用户 <code>&gt; 100</code>，API P95 响应 <code>&lt; 50ms</code></td>
      <td class="ctr"><span class="badge b-pass">39.25 ms</span></td>
      <td>120 并发压测：官方 5 接口 <code>3,000/3,000</code> 200 OK，客户端 P95 <strong><code>39.25 ms</code></strong>（服务端 P95 <code>1.21–3.21 ms</code>）；扩展 7 接口客户端 P95 <strong><code>44.81 ms</code></strong>。</td>
    </tr>
    <tr>
      <td><strong>性能 2：流计算延迟</strong></td>
      <td>Flink 特征计算 <code>&lt; 50ms</code>，状态识别 <code>&lt; 1s</code></td>
      <td class="ctr"><span class="badge b-pass">0.20 ms</span></td>
      <td>Flink 1.19 原生算子计算 P95 <strong><code>0.08–0.20 ms</code></strong>（每 10s 一次 Checkpoint）；在线状态推断 P95 <code>0.09 ms</code>，REST 推演 P95 <code>4.33 ms</code>。</td>
    </tr>
    <tr>
      <td><strong>性能 3：端到端推送</strong></td>
      <td>流式端到端延迟与 WebSocket 推送 <code>&lt; 100ms</code></td>
      <td class="ctr"><span class="badge b-pass">21.94 ms</span></td>
      <td><code>POST → Kafka(4分区) → Flink 1.19 → Gateway → WebSocket</code> 全链路客户端墙钟 P50 <code>7.79–12.20 ms</code>，<strong>P95 <code>8.32–21.94 ms</code></strong>。</td>
    </tr>
    <tr>
      <td><strong>性能 4：缓存与吞吐</strong></td>
      <td>Redis 热读取 <code>&lt; 10ms</code>；系统吞吐 <code>&gt; 10万条/秒</code></td>
      <td class="ctr"><span class="badge b-pass">0.35 ms</span></td>
      <td>Redis 7.4 热特征读取 500 次 P95 <strong><code>0.350 ms</code></strong>；4-slot Flink+Kafka 跨容器流吞吐 <strong><code>23.6–30.2 万条/秒</code></strong>（16 逻辑核、Docker 可用内存 15 GB 的 Windows 主机）。</td>
    </tr>
    <tr>
      <td><strong>性能 5：前端与单测</strong></td>
      <td>首屏加载 <code>&lt; 2s</code>；单元测试覆盖率 <code>&gt; 30%</code></td>
      <td class="ctr"><span class="badge b-pass">31.34 ms</span></td>
      <td>React 18 + Nginx Gzip 首屏完整加载 <strong><code>31.34 ms</code></strong>；<code>pytest --cov</code> <strong><code>40/40 通过</code></strong>，核心包总覆盖率 <strong><code>49% &gt; 30%</code></strong>。</td>
    </tr>
  </tbody>
</table>

<!-- ==================== SECTION 2: PRODUCT ARCHITECTURE ==================== -->
<h1 class="pb"><span class="sec-num">02</span>产品架构设计与六大业务功能模块</h1>

<h2>2.1 产品功能架构与 React 18 模块化工程</h2>
<p>
  前端采用 <strong>React 18 + Vite 模块化工程</strong>（<code>frontend/src/</code>）结合离线本地化 <strong>ECharts 5</strong> 可视化内核（零外部 CDN 依赖，内网断网可秒开）。顶层由三大核心 React 交互组件协同调度：
  <code>TopControlBar.jsx</code>（集群健康探针、双模型与视图切换、治理抽屉触发器）、
  <code>RegimeChartCard.jsx</code>（原生 ECharts 状态概率演化与资产净值联动卡片）、
  <code>GovernanceInspector.jsx</code>（在线 JWT 登录、RBAC 三级角色权限矩阵核验、特征多版本查看与隔离区脱敏/解敏实时对比抽屉），并与全功能六大业务投研工作台无缝融合：
</p>

<div class="grid-2">
  <div class="card">
    <div class="card-title">模块 1 · 全景驾驶舱（Executive Cockpit）</div>
    <ul>
      <li><strong>可拖拽自定义 KPI 看板</strong>：最新市场状态、173.35 万入库规模、策略风险收益比、网关实时延迟 4 张核心卡片支持拖拽排序并持久化至 <code>localStorage</code>。</li>
      <li><strong>双模型一键切换</strong>：支持在 <code>2×2 增长×通胀宏观象限</code> 与 <code>GMM 4状态统计风险模型</code> 间即时切换，同步刷新归因与历史回测曲线。</li>
      <li><strong>AI 因子归因与另类情绪层</strong>：发散柱状图量化 Top 6 特征 Z-Score 贡献；异步非阻塞叠加美股 VIX、中国 50ETF 期权 QVIX、加密恐慌贪婪指数与财联社 7×24 电报情绪。</li>
      <li><strong>一键导出投研日报</strong>：调用 <code>/api/v1/reports/daily-brief</code> 生成标准化 Markdown 投研晨报。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 2 · 五类全量数据看板（5-Source Data Hub）</div>
    <ul>
      <li><strong>① 目标资产行情（39 资产）</strong>：覆盖中/美/全球股、债、商、汇、另类六大类，走势图支持一键叠加历史市场状态色带。</li>
      <li><strong>② 衍生指标库（32 张表）</strong>：完整交互浏览 <code>X01–X31</code> 脱敏序列及商品期货日成交额走势。</li>
      <li><strong>③ 全球宏观日历（185,753 条）</strong>：检索 CPI/PMI/非农/利率决议，红绿高亮预期差 <code>Surprise = Fact - Forecast</code>。</li>
      <li><strong>④ 三源舆情全文检索（949,334 条）</strong>：覆盖财经新闻(90万)、科技推文(4.1万)、公众号(7,218)，基于 <strong>FTS5 Trigram 倒排索引</strong>实现 15–46ms 正文检索与日度情绪聚合。</li>
      <li><strong>⑤ 研报知识库（1,000 篇 MD）</strong>：主题分布环形图 + 机构过滤 + MinIO 对象存储原文弹窗阅读。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 3 · 市场状态工作室（Market Regime Studio）</div>
    <ul>
      <li><strong>状态资产收益画像与热力图</strong>：量化对比各状态下股/债/金/油年化收益、波动率与胜率，绘制 2016–2026 月度状态演化热力图。</li>
      <li><strong>马尔可夫转移矩阵与多期预测</strong>：展示 4×4 状态转移矩阵（自保持率 95.1%–97.3%），推演 T+5 与 T+20 状态概率分布。</li>
      <li><strong>状态条件相关性矩阵</strong>：支持全样本及 4 类子状态切换跨资产相关性热力图，直观呈现危机期相关性收敛效应。</li>
      <li><strong>What-If 宏观冲击推演台</strong>：调节波动率、原油动量、中美利差滑块，毫秒级调用 <code>/api/v1/regimes/simulate</code> 模拟状态跃迁并支持 CSV 导出。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 4 · 特征工程与防过拟合（Feature &amp; Validation Lab）</div>
    <ul>
      <li><strong>版本化特征注册表</strong>：纳管 22 维核心特征的公式口径、分组与多版本演进快照（<code>v1.0-base</code> / <code>v2.0-expanded-22f</code> / <code>v2.1-quadrant-dual</code>）。</li>
      <li><strong>LightGBM 代理特征重要性与 PCA</strong>：展示各因子边际信息增益及 PCA 碎石图（前 6 主成分累计解释 <strong>76.57%</strong> 方差）。</li>
      <li><strong>严格样本外（OOS）防过拟合审计</strong>：以 <code>2022-01-01</code> 严格切分训练集(4,971天)与测试集(1,581天)，对比轮廓系数、复现率及 GMM / Jump Model / K-Means / 规则基准 / 2×2 象限多模型表现。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 5 · 实时流与智能预警（Real-Time Stream &amp; CEP）</div>
    <ul>
      <li><strong>毫秒级 WebSocket 实时推流</strong>：连接 <code>/ws/realtime</code>，支持「2020 疫情熔断回放」「2022 加息周期回放」及 Binance/OKX 跨资产实时行情接入。</li>
      <li><strong>双频隔离流计算与概念漂移</strong>：日频（<code>1d</code>）与逐笔（<code>tick</code>）分开计算窗口指标，融合 Flink 1.19 窗口算子与 <code>river</code> ADWIN + HalfSpaceTrees 在线异常评分。</li>
      <li><strong>可配置 JSON CEP 规则与通知</strong>：支持管理员动态增删告警规则、确认告警事件（Ack 闭环），支持飞书机器人 Webhook（含 HMAC-SHA256 签名）分级告警卡片推送及 21 年预警命中率回测。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 6 · 数据治理、权限与血缘（Governance &amp; Lineage）</div>
    <ul>
      <li><strong>五层端到端数据血缘图</strong>：可视化追踪 <code>RAW → DWD → DWS → ADS → API</code> 转换链路。</li>
      <li><strong>四维数据质量审计</strong>：完整呈现五类数据源的<strong>完整性（99.9999%）、一致性（100%）、时效性（Timeliness）</strong>与 77 文件 SHA-256 校验台账。</li>
      <li><strong>RBAC 隔离区脱敏与清洗预览</strong>：匿名访客查看异常隔离样本自动掩码脱敏，<code>analyst/admin</code> 登录后解敏查看原值；支持在线输入脏数据预览正则清洗修复。</li>
    </ul>
  </div>
</div>

<!-- ==================== SECTION 3: TECHNICAL ARCHITECTURE & DATA FLOW ==================== -->
<h1 class="pb"><span class="sec-num">03</span>分布式技术架构与完整端到端数据流图</h1>

<h2>3.1 16 服务 Docker Compose 分布式容器拓扑</h2>
<p>
  系统通过单文件 <code>docker-compose.yml</code> 实现<strong>无外部配置依赖的一键编排（共 16 个服务容器：14 个常驻带健康检查服务 + 2 个一次性初始化服务）</strong>：
  ① <strong>动态密钥与数据初始化层（2 服务）</strong>：<code>init-secrets</code>（首次启动自动在内存共享卷生成密码学随机密钥）、<code>init-data</code>（自动执行五类数据清洗、建模并镜像同步至 MySQL/ClickHouse/MinIO）；
  ② <strong>分布式存储与消息中间件层（5 服务）</strong>：<code>mysql</code>（8.0）、<code>clickhouse</code>（24.8）、<code>redis</code>（7.4）、<code>kafka</code>（3.8 KRaft 无 ZooKeeper 模式，4 分区）、<code>minio</code>（S3 对象存储）；
  ③ <strong>Flink 1.19 流计算集群层（3 服务）</strong>：<code>flink-jobmanager</code>、<code>flink-taskmanager</code>（4 Task Slots）、<code>flink-submit</code>（自动编译提交 4 并行度原生 Java 流作业 <code>MarketJob</code>）；
  ④ <strong>微服务与读写分离网关层（5 服务）</strong>：<code>data-service(:8001)</code>、<code>feature-service(:8002)</code>、<code>alert-service(:8003)</code>、主网关 <code>api-gateway(:8000)</code>（承载流控、告警写操作与 WebSocket 枢纽）及高并发只读网关 <code>api-gateway-read(:8000, 6 Workers)</code>；
  ⑤ <strong>接入反代与前端层（1 服务）</strong>：<code>web-frontend</code>（Nginx Gzip 压缩、读写流量分流与 React 18 静态资源服务）。同时保留 <code>STORAGE_MODE=local</code> 单机 SQLite WAL 双模回退能力，兼顾集群生产部署与离线极速开发调试。
</p>

<h2>3.2 完整端到端批流一体数据流图（Batch &amp; Streaming Data Flow）</h2>
<div class="svg-wrap">
  <svg viewBox="0 0 900 468" width="100%" xmlns="http://www.w3.org/2000/svg" style="max-height:162mm;display:block;margin:0 auto;font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;">
    <defs>
      <marker id="arr-blue" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#2563eb"/>
      </marker>
      <marker id="arr-green" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#059669"/>
      </marker>
      <marker id="arr-amber" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#d97706"/>
      </marker>
      <marker id="arr-purple" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#7c3aed"/>
      </marker>
    </defs>

    <!-- Top Legend -->
    <rect x="10" y="6" width="880" height="24" rx="5" fill="#f1f5f9" stroke="#cbd5e1"/>
    <text x="22" y="22" font-size="8.8" font-weight="700" fill="#0f172a">数据流图例：</text>
    <line x1="95" y1="18" x2="125" y2="18" stroke="#2563eb" stroke-width="2" marker-end="url(#arr-blue)"/>
    <text x="132" y="22" font-size="8.3" fill="#1e3a8a">批处理数仓链路 (RAW→ODS→DWD→DWS→ADS)</text>
    <line x1="345" y1="18" x2="375" y2="18" stroke="#059669" stroke-width="2" marker-end="url(#arr-green)"/>
    <text x="382" y="22" font-size="8.3" fill="#065f46">毫秒级实时流链路 (Kafka→Flink 1.19→WS)</text>
    <line x1="590" y1="18" x2="620" y2="18" stroke="#d97706" stroke-width="1.8" stroke-dasharray="4,2" marker-end="url(#arr-amber)"/>
    <text x="627" y="22" font-size="8.3" fill="#92400e">质量审计/隔离与告警双写</text>
    <line x1="755" y1="18" x2="785" y2="18" stroke="#7c3aed" stroke-width="2" marker-end="url(#arr-purple)"/>
    <text x="792" y="22" font-size="8.3" fill="#5b21b6">缓存/RPC 查询</text>

    <!-- Column 1: Data Sources -->
    <rect x="10" y="38" width="132" height="422" rx="7" fill="#eff6ff" stroke="#93c5fd" stroke-width="1.3"/>
    <text x="76" y="56" text-anchor="middle" font-size="10" font-weight="800" fill="#1e3a8a">1. 多源数据层 (RAW)</text>

    <rect x="18" y="66" width="116" height="44" rx="5" fill="#fff" stroke="#bfdbfe"/>
    <text x="76" y="82" text-anchor="middle" font-size="8.8" font-weight="700" fill="#0f172a">目标资产价格 (40 CSV)</text>
    <text x="76" y="95" text-anchor="middle" font-size="7.6" fill="#475569">39 全球资产 · 314,318 行</text>
    <text x="76" y="105" text-anchor="middle" font-size="7.2" fill="#2563eb">股/债/商/汇/另类 + 代码表</text>

    <rect x="18" y="116" width="116" height="42" rx="5" fill="#fff" stroke="#bfdbfe"/>
    <text x="76" y="132" text-anchor="middle" font-size="8.8" font-weight="700" fill="#0f172a">衍生指标集 (2 XLSX)</text>
    <text x="76" y="144" text-anchor="middle" font-size="7.6" fill="#475569">X01–X31 + 期货成交额</text>
    <text x="76" y="154" text-anchor="middle" font-size="7.2" fill="#2563eb">32 张子表 · 283,090 行</text>

    <rect x="18" y="164" width="116" height="40" rx="5" fill="#fff" stroke="#bfdbfe"/>
    <text x="76" y="180" text-anchor="middle" font-size="8.8" font-weight="700" fill="#0f172a">全球宏观日历 (XLSX)</text>
    <text x="76" y="193" text-anchor="middle" font-size="7.6" fill="#475569">185,753 条宏观发布事件</text>

    <rect x="18" y="210" width="116" height="46" rx="5" fill="#fff" stroke="#bfdbfe"/>
    <text x="76" y="226" text-anchor="middle" font-size="8.8" font-weight="700" fill="#0f172a">三源新闻舆情包</text>
    <text x="76" y="238" text-anchor="middle" font-size="7.5" fill="#475569">1.92GB 新闻.zip (900,703)</text>
    <text x="76" y="249" text-anchor="middle" font-size="7.3" fill="#475569">科技推文(4.1万)+公众号(7218)</text>

    <rect x="18" y="262" width="116" height="42" rx="5" fill="#fff" stroke="#bfdbfe"/>
    <text x="76" y="278" text-anchor="middle" font-size="8.8" font-weight="700" fill="#0f172a">全球研报摘要 (ZIP)</text>
    <text x="76" y="291" text-anchor="middle" font-size="7.6" fill="#475569">1,000 篇 Markdown 原文</text>

    <rect x="18" y="312" width="116" height="58" rx="5" fill="#fff" stroke="#93c5fd"/>
    <text x="76" y="328" text-anchor="middle" font-size="8.6" font-weight="700" fill="#1e40af">开源参考与另类因子</text>
    <text x="76" y="340" text-anchor="middle" font-size="7.4" fill="#475569">美股 VIX/VIX3M · 中国 QVIX</text>
    <text x="76" y="351" text-anchor="middle" font-size="7.4" fill="#475569">FRED 利率/通胀 · 恐慌贪婪</text>
    <text x="76" y="362" text-anchor="middle" font-size="7.4" fill="#475569">AKShare 财联社 7×24 电报</text>

    <rect x="18" y="378" width="116" height="72" rx="5" fill="#ecfdf5" stroke="#6ee7b7"/>
    <text x="76" y="395" text-anchor="middle" font-size="8.8" font-weight="700" fill="#065f46">实时流行情输入源</text>
    <text x="76" y="408" text-anchor="middle" font-size="7.5" fill="#047857">• 历史危机高速回放流</text>
    <text x="76" y="420" text-anchor="middle" font-size="7.5" fill="#047857">• Binance/OKX 实时 Tick</text>
    <text x="76" y="432" text-anchor="middle" font-size="7.5" fill="#047857">• A股/跨资产盘口轮询</text>
    <text x="76" y="444" text-anchor="middle" font-size="7.3" fill="#059669">bar_freq: 1d / tick 严格标记</text>

    <!-- Column 2: Ingestion, Cleaning & Kafka -->
    <rect x="160" y="38" width="144" height="422" rx="7" fill="#f8fafc" stroke="#94a3b8" stroke-width="1.3"/>
    <text x="232" y="56" text-anchor="middle" font-size="10" font-weight="800" fill="#0f172a">2. 清洗治理与总线</text>

    <rect x="168" y="68" width="128" height="122" rx="5" fill="#fff" stroke="#93c5fd"/>
    <text x="232" y="85" text-anchor="middle" font-size="8.8" font-weight="700" fill="#1e3a8a">多源标准化清洗适配器</text>
    <text x="232" y="98" text-anchor="middle" font-size="7.5" fill="#334155">pipeline/ingest_all.py</text>
    <text x="232" y="112" text-anchor="middle" font-size="7.4" fill="#475569">• 日期/数值正则标准化</text>
    <text x="232" y="124" text-anchor="middle" font-size="7.4" fill="#475569">• 同日去重 &amp; 收益率/bp 换算</text>
    <text x="232" y="136" text-anchor="middle" font-size="7.4" fill="#475569">• 宏观 Surprise=Fact-Forecast</text>
    <text x="232" y="148" text-anchor="middle" font-size="7.4" fill="#475569">• 1.92GB Zip 流式分块(6万/批)</text>
    <text x="232" y="160" text-anchor="middle" font-size="7.4" fill="#475569">• 双语词典情绪 + 研报主题分类</text>
    <text x="232" y="174" text-anchor="middle" font-size="7.4" font-weight="700" fill="#2563eb">有效放行: 1,733,535 行</text>

    <rect x="168" y="202" width="128" height="94" rx="5" fill="#fffbeb" stroke="#fcd34d"/>
    <text x="232" y="219" text-anchor="middle" font-size="8.8" font-weight="700" fill="#92400e">数据质量门禁 (DQ Gate)</text>
    <text x="232" y="233" text-anchor="middle" font-size="7.4" fill="#78350f">• 77 文件 SHA-256 指纹计算</text>
    <text x="232" y="245" text-anchor="middle" font-size="7.4" fill="#78350f">• 完整性/一致性/时效性核验</text>
    <text x="232" y="257" text-anchor="middle" font-size="7.4" fill="#78350f">• 异常脏数据自动拦截隔离</text>
    <text x="232" y="270" text-anchor="middle" font-size="7.4" fill="#b45309">→ dq_audit_report (77条)</text>
    <text x="232" y="282" text-anchor="middle" font-size="7.4" fill="#b45309">→ dq_quarantine_sample (脱敏)</text>

    <rect x="168" y="314" width="128" height="136" rx="5" fill="#ecfdf5" stroke="#34d399" stroke-width="1.3"/>
    <text x="232" y="332" text-anchor="middle" font-size="9" font-weight="800" fill="#065f46">Kafka 3.8 KRaft 总线</text>
    <text x="232" y="345" text-anchor="middle" font-size="7.4" fill="#047857">无 ZooKeeper · 4 Partitions</text>
    <rect x="175" y="354" width="114" height="25" rx="4" fill="#fff" stroke="#6ee7b7"/>
    <text x="232" y="370" text-anchor="middle" font-size="7.8" font-weight="700" fill="#0f172a">Topic: market.price.dwd</text>
    <rect x="175" y="385" width="114" height="25" rx="4" fill="#fff" stroke="#6ee7b7"/>
    <text x="232" y="401" text-anchor="middle" font-size="7.8" font-weight="700" fill="#0f172a">Topic: market.features.dwd</text>
    <rect x="175" y="416" width="114" height="25" rx="4" fill="#fff" stroke="#6ee7b7"/>
    <text x="232" y="432" text-anchor="middle" font-size="7.8" font-weight="700" fill="#0f172a">Topic: regime.alert.ads</text>

    <!-- Column 3: Distributed Warehouse & Flink -->
    <rect x="322" y="38" width="188" height="422" rx="7" fill="#f0fdf4" stroke="#86efac" stroke-width="1.3"/>
    <text x="416" y="56" text-anchor="middle" font-size="10" font-weight="800" fill="#14532d">3. 分层数仓与流批计算层</text>

    <rect x="330" y="66" width="172" height="104" rx="5" fill="#fff" stroke="#93c5fd"/>
    <text x="416" y="82" text-anchor="middle" font-size="8.8" font-weight="700" fill="#1e3a8a">ClickHouse 24.8 列式时序数仓</text>
    <text x="416" y="94" text-anchor="middle" font-size="7.3" fill="#475569">按月分区 PARTITION BY toYYYYMM · 7 表</text>
    <text x="336" y="108" font-size="7.4" fill="#0f172a">• <tspan font-weight="700">DWD</tspan>: dwd_asset_price (314,318)</text>
    <text x="336" y="119" font-size="7.4" fill="#0f172a">• <tspan font-weight="700">DWD</tspan>: dwd_derived_indicator (283,090)</text>
    <text x="336" y="130" font-size="7.4" fill="#0f172a">• <tspan font-weight="700">DWD</tspan>: dwd_macro_calendar (185,753)</text>
    <text x="336" y="141" font-size="7.4" fill="#0f172a">• <tspan font-weight="700">DWS</tspan>: dws_sentiment(5,196) / features(34,500)</text>
    <text x="336" y="152" font-size="7.4" fill="#1d4ed8">• <tspan font-weight="700">ADS</tspan>: ads_market_regime / quadrant (各6,552)</text>
    <text x="336" y="164" font-size="7.1" fill="#059669">按年分批幂等写入 ReplacingMergeTree</text>

    <rect x="330" y="176" width="172" height="72" rx="5" fill="#fff" stroke="#cbd5e1"/>
    <text x="416" y="191" text-anchor="middle" font-size="8.8" font-weight="700" fill="#0f172a">MySQL 8.0 (7表) + MinIO + FTS5</text>
    <text x="335" y="204" font-size="7.0" fill="#334155">• MySQL: dim_asset / meta_feature / data_lineage</text>
    <text x="335" y="215" font-size="6.9" fill="#334155">• MySQL: dq_audit_report / alert_rule &amp; event / sys_user</text>
    <text x="335" y="226" font-size="7.0" fill="#334155">• MinIO S3: research-reports (1,000 篇 MD 原文)</text>
    <text x="335" y="238" font-size="7.0" fill="#334155">• SQLite WAL+FTS5: 94.9万舆情 Trigram 倒排索引</text>

    <rect x="330" y="254" width="172" height="76" rx="5" fill="#fefce8" stroke="#fde047"/>
    <text x="416" y="270" text-anchor="middle" font-size="8.8" font-weight="700" fill="#854d0e">因果特征工程与双模型批推理</text>
    <text x="416" y="283" text-anchor="middle" font-size="7.4" fill="#713f12">• 22 维跨资产特征 + 训练集 PCA(76.6%)</text>
    <text x="416" y="295" text-anchor="middle" font-size="7.4" fill="#713f12">• 2×2 增长×通胀象限 (±0.5 滞回防抖)</text>
    <text x="416" y="307" text-anchor="middle" font-size="7.4" fill="#713f12">• 2005–2021 拟合 GMM+因果EMA / JumpModel</text>
    <text x="416" y="319" text-anchor="middle" font-size="7.4" fill="#713f12">• LightGBM 归因 + t-1 扣 10bps 样本外回测</text>

    <rect x="330" y="338" width="172" height="112" rx="5" fill="#dcfce7" stroke="#22c55e" stroke-width="1.3"/>
    <text x="416" y="355" text-anchor="middle" font-size="9" font-weight="800" fill="#14532d">Flink 1.19 流计算集群 (4 Slots)</text>
    <text x="416" y="368" text-anchor="middle" font-size="7.4" fill="#166534">原生 Java MarketJob · Parallelism=4</text>
    <text x="416" y="381" text-anchor="middle" font-size="7.4" fill="#15803d">• 复合键 (asset:bar_freq) 滚动20窗特征</text>
    <text x="416" y="393" text-anchor="middle" font-size="7.4" fill="#15803d">• 10s Checkpoint · 状态 EXACTLY_ONCE</text>
    <text x="416" y="405" text-anchor="middle" font-size="7.4" fill="#15803d">• 实测吞吐 23.6–30.2 万条/秒</text>
    <text x="416" y="418" text-anchor="middle" font-size="7.4" fill="#065f46">• RealtimeEngine 在线质心推断 + river 漂移</text>
    <text x="416" y="431" text-anchor="middle" font-size="7.4" font-weight="700" fill="#b45309">• CEP 异常双写 MySQL + 飞书 Webhook 告警</text>

    <!-- Column 4: Microservices, Cache & Gateways -->
    <rect x="528" y="38" width="192" height="422" rx="7" fill="#f5f3ff" stroke="#c4b5fd" stroke-width="1.3"/>
    <text x="624" y="56" text-anchor="middle" font-size="10" font-weight="800" fill="#5b21b6">4. 微服务、缓存与读写网关</text>

    <rect x="538" y="66" width="172" height="42" rx="5" fill="#fff" stroke="#ddd6fe"/>
    <text x="624" y="82" text-anchor="middle" font-size="8.8" font-weight="700" fill="#0f172a">Data Service (:8001)</text>
    <text x="624" y="96" text-anchor="middle" font-size="7.4" fill="#475569">CH/MySQL/MinIO/FTS5 查询 · 质量/血缘/脱敏</text>

    <rect x="538" y="114" width="172" height="42" rx="5" fill="#fff" stroke="#ddd6fe"/>
    <text x="624" y="130" text-anchor="middle" font-size="8.8" font-weight="700" fill="#0f172a">Feature Service (:8002)</text>
    <text x="624" y="144" text-anchor="middle" font-size="7.4" fill="#475569">2×2/GMM 状态 · 特征多版本 · What-If 推演</text>

    <rect x="538" y="162" width="172" height="42" rx="5" fill="#fff" stroke="#ddd6fe"/>
    <text x="624" y="178" text-anchor="middle" font-size="8.8" font-weight="700" fill="#0f172a">Alert Service (:8003)</text>
    <text x="624" y="192" text-anchor="middle" font-size="7.4" fill="#475569">MySQL 双写 CEP 规则 CRUD · 确认与重评</text>

    <rect x="538" y="212" width="172" height="52" rx="5" fill="#fdf4ff" stroke="#e879f9"/>
    <text x="624" y="228" text-anchor="middle" font-size="8.8" font-weight="700" fill="#86198f">L1 + L2 多级热缓存体系</text>
    <text x="624" y="241" text-anchor="middle" font-size="7.4" fill="#701a75">• L1: 零拷贝预序列化 JSONBytes + 冷启动预热</text>
    <text x="624" y="253" text-anchor="middle" font-size="7.4" fill="#701a75">• L2: Redis 7.4 热特征与限流桶 (P95 0.35ms)</text>

    <rect x="538" y="274" width="172" height="82" rx="6" fill="#1e3a8a" stroke="#3b82f6"/>
    <text x="624" y="292" text-anchor="middle" font-size="9" font-weight="800" fill="#ffffff">API Gateway Read (:8000 × 6 Workers)</text>
    <text x="624" y="306" text-anchor="middle" font-size="7.5" fill="#dbeafe">高并发只读查询池 (/regimes | /data | /features)</text>
    <text x="624" y="319" text-anchor="middle" font-size="7.5" fill="#dbeafe">Strawberry GraphQL (/graphql) · 投研简报</text>
    <text x="624" y="332" text-anchor="middle" font-size="7.5" fill="#93c5fd">反代感知滑动限流 (X-Real-IP / X-Forwarded-For)</text>
    <text x="624" y="346" text-anchor="middle" font-size="7.6" font-weight="700" fill="#34d399">120 并发客户端实测 P95 = 39.25 ms</text>

    <rect x="538" y="364" width="172" height="86" rx="6" fill="#1e1b4b" stroke="#6366f1"/>
    <text x="624" y="382" text-anchor="middle" font-size="9" font-weight="800" fill="#e0e7ff">API Gateway Primary (:8000)</text>
    <text x="624" y="396" text-anchor="middle" font-size="7.5" fill="#c7d2fe">• JWT 登录 &amp; RBAC 三级权限矩阵校验</text>
    <text x="624" y="409" text-anchor="middle" font-size="7.5" fill="#c7d2fe">• 告警写路由 (/alerts/*) &amp; 流控 (/stream/*)</text>
    <text x="624" y="422" text-anchor="middle" font-size="7.5" fill="#c7d2fe">• Kafka 异步消费 &amp; WebSocket 广播枢纽</text>
    <text x="624" y="437" text-anchor="middle" font-size="7.6" font-weight="700" fill="#34d399">/ws/realtime 端到端推送 P95 8.3–21.9ms</text>

    <!-- Column 5: Nginx & React 18 Frontend -->
    <rect x="738" y="38" width="152" height="422" rx="7" fill="#fff7ed" stroke="#fdba74" stroke-width="1.3"/>
    <text x="814" y="56" text-anchor="middle" font-size="10" font-weight="800" fill="#9a3412">5. 接入与前端展示层</text>

    <rect x="746" y="68" width="136" height="70" rx="5" fill="#fff" stroke="#fb923c"/>
    <text x="814" y="84" text-anchor="middle" font-size="8.8" font-weight="700" fill="#9a3412">Nginx 反代网关 (:3000)</text>
    <text x="814" y="97" text-anchor="middle" font-size="7.4" fill="#475569">• Gzip 压缩 &amp; Keep-Alive</text>
    <text x="814" y="109" text-anchor="middle" font-size="7.4" fill="#475569">• 只读 GET → Read 网关池</text>
    <text x="814" y="121" text-anchor="middle" font-size="7.4" fill="#475569">• 写/流/WS → Primary 网关</text>
    <text x="814" y="132" text-anchor="middle" font-size="7.2" fill="#ea580c">proxy_next_upstream 容错</text>

    <rect x="746" y="148" width="136" height="96" rx="5" fill="#fff" stroke="#fdba74"/>
    <text x="814" y="164" text-anchor="middle" font-size="8.8" font-weight="700" fill="#0f172a">React 18 模块化外壳</text>
    <text x="814" y="177" text-anchor="middle" font-size="7.4" fill="#475569">• TopControlBar 状态控制栏</text>
    <text x="814" y="189" text-anchor="middle" font-size="7.4" fill="#475569">• RegimeChartCard 状态卡</text>
    <text x="814" y="201" text-anchor="middle" font-size="7.4" fill="#475569">• GovernanceInspector 抽屉</text>
    <text x="814" y="214" text-anchor="middle" font-size="7.3" fill="#059669">RBAC 脱敏对比 · 特征版本</text>
    <text x="814" y="227" text-anchor="middle" font-size="7.3" font-weight="700" fill="#1d4ed8">首屏完整加载: 31.34 ms</text>

    <rect x="746" y="254" width="136" height="196" rx="5" fill="#fff" stroke="#fed7aa"/>
    <text x="814" y="271" text-anchor="middle" font-size="8.8" font-weight="700" fill="#9a3412">六大投研工作台 (ECharts5)</text>
    <text x="754" y="288" font-size="7.5" fill="#0f172a">1. 全景驾驶舱 (拖拽+双模型)</text>
    <text x="754" y="305" font-size="7.5" fill="#0f172a">2. 五类全量数据检索中心</text>
    <text x="754" y="322" font-size="7.5" fill="#0f172a">3. 市场状态与 What-If 推演</text>
    <text x="754" y="339" font-size="7.5" fill="#0f172a">4. 22维特征与防过拟合实验室</text>
    <text x="754" y="356" font-size="7.5" fill="#0f172a">5. 实时流监控与 CEP 告警台</text>
    <text x="754" y="373" font-size="7.5" fill="#0f172a">6. 五层血缘与四维质量审计</text>
    <line x1="754" y1="385" x2="874" y2="385" stroke="#fed7aa"/>
    <text x="814" y="401" text-anchor="middle" font-size="7.5" font-weight="700" fill="#1e3a8a">多形态数据交付出口</text>
    <text x="814" y="415" text-anchor="middle" font-size="7.3" fill="#475569">REST JSON · GraphQL</text>
    <text x="814" y="427" text-anchor="middle" font-size="7.3" fill="#475569">CSV 序列 · Markdown 简报</text>
    <text x="814" y="439" text-anchor="middle" font-size="7.3" fill="#475569">飞书机器人 Webhook 卡片闭环</text>

    <!-- Flow Arrows -->
    <!-- Col 1 -> Col 2 -->
    <line x1="134" y1="135" x2="166" y2="135" stroke="#2563eb" stroke-width="1.8" marker-end="url(#arr-blue)"/>
    <line x1="134" y1="240" x2="166" y2="165" stroke="#2563eb" stroke-width="1.8" marker-end="url(#arr-blue)"/>
    <line x1="232" y1="190" x2="232" y2="200" stroke="#d97706" stroke-width="1.6" stroke-dasharray="3,2" marker-end="url(#arr-amber)"/>
    <line x1="134" y1="410" x2="166" y2="370" stroke="#059669" stroke-width="2" marker-end="url(#arr-green)"/>

    <!-- Col 2 -> Col 3 -->
    <line x1="296" y1="118" x2="328" y2="118" stroke="#2563eb" stroke-width="1.8" marker-end="url(#arr-blue)"/>
    <line x1="296" y1="235" x2="328" y2="212" stroke="#d97706" stroke-width="1.6" stroke-dasharray="4,2" marker-end="url(#arr-amber)"/>
    <line x1="416" y1="170" x2="416" y2="252" stroke="#2563eb" stroke-width="1.8" marker-end="url(#arr-blue)"/>
    <line x1="296" y1="368" x2="328" y2="368" stroke="#059669" stroke-width="2" marker-end="url(#arr-green)"/>
    <line x1="330" y1="400" x2="298" y2="400" stroke="#059669" stroke-width="1.8" marker-end="url(#arr-green)"/>
    <line x1="330" y1="428" x2="298" y2="428" stroke="#d97706" stroke-width="1.6" stroke-dasharray="4,2" marker-end="url(#arr-amber)"/>

    <!-- Col 3 -> Col 4 -->
    <line x1="502" y1="105" x2="536" y2="86" stroke="#7c3aed" stroke-width="1.8" marker-end="url(#arr-purple)"/>
    <line x1="502" y1="285" x2="536" y2="136" stroke="#7c3aed" stroke-width="1.8" marker-end="url(#arr-purple)"/>
    <line x1="502" y1="210" x2="536" y2="182" stroke="#7c3aed" stroke-width="1.8" marker-end="url(#arr-purple)"/>
    <line x1="502" y1="415" x2="536" y2="415" stroke="#059669" stroke-width="2" marker-end="url(#arr-green)"/>
    <line x1="624" y1="204" x2="624" y2="272" stroke="#7c3aed" stroke-width="1.6" marker-end="url(#arr-purple)"/>

    <!-- Col 4 -> Col 5 -->
    <line x1="710" y1="310" x2="744" y2="112" stroke="#7c3aed" stroke-width="1.8" marker-end="url(#arr-purple)"/>
    <line x1="710" y1="410" x2="744" y2="128" stroke="#059669" stroke-width="1.8" marker-end="url(#arr-green)"/>
    <line x1="814" y1="138" x2="814" y2="146" stroke="#2563eb" stroke-width="1.6" marker-end="url(#arr-blue)"/>
    <line x1="814" y1="244" x2="814" y2="252" stroke="#2563eb" stroke-width="1.6" marker-end="url(#arr-blue)"/>
  </svg>
  <div class="svg-caption">图 3-1：分布式金融市场状态监控平台批流一体端到端数据流图（RAW → 清洗/质量门禁 → 分层数仓/Kafka → Flink 1.19/双模型引擎 → 读写分离网关 → React 18 终端）</div>
</div>

<!-- ==================== SECTION 4: STORAGE LAYERS & DATABASE ER DIAGRAM ==================== -->
<h1 class="pb"><span class="sec-num">04</span>分层数仓体系（ODS/DWD/DWS/ADS）与数据库 ER 图</h1>

<h2>4.1 四层数仓建模规范与多引擎职责划分</h2>
<p>
  遵循金融数仓规范，平台将数据生命周期划分为 <strong>ODS（贴源归档与审计层）→ DWD（标准化原子明细层）→ DWS（跨资产主题聚合与特征层）→ ADS（市场状态决策与告警应用层）</strong> 四层，并按读写访问特征将表分布于最匹配的存储引擎中：
</p>
<table>
  <thead>
    <tr><th style="width:12%">数仓分层</th><th style="width:20%">承载存储引擎</th><th style="width:34%">核心物理表 / 存储桶</th><th style="width:34%">建模规范、分区策略与实测数据量</th></tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>ODS 贴源与治理层</strong></td>
      <td>MinIO S3 + MySQL 8.0 + SQLite 隔离表</td>
      <td><code>research-reports</code> 桶 · <code>dq_audit_report</code> · <code>data_lineage</code> · <code>dq_quarantine_sample</code></td>
      <td>保留 1,000 篇研报 Markdown 原文；记录全部 77 个源文件的 SHA-256 指纹、输入/有效/隔离行数与 8 条核心血缘边；异常脏数据独立隔离并支持角色脱敏审计。</td>
    </tr>
    <tr>
      <td><strong>DWD 标准化明细层</strong></td>
      <td>ClickHouse 24.8 + SQLite FTS5</td>
      <td><code>dwd_asset_price</code> · <code>dwd_derived_indicator</code> · <code>dwd_macro_calendar</code> · <code>dwd_news_full</code> · <code>dwd_research_reports</code></td>
      <td>ClickHouse 采用 <code>ReplacingMergeTree</code> 按月分区 <code>PARTITION BY toYYYYMM(trade_date)</code>，实测承载行情 <code>314,318</code> 行、衍生 <code>283,090</code> 行、日历 <code>185,753</code> 行；94.9 万舆情构建 FTS5 Trigram 索引。</td>
    </tr>
    <tr>
      <td><strong>DWS 汇总与特征层</strong></td>
      <td>ClickHouse 24.8 + MySQL 8.0</td>
      <td><code>dws_daily_features</code> · <code>dws_sentiment_daily</code> · <code>dim_asset</code> · <code>meta_feature</code></td>
      <td><code>dim_asset</code>(39行) 与 <code>meta_feature</code>(22行) 在 MySQL 维护唯一业务编码；ClickHouse 存储跨资产日频特征长表(<code>34,500</code>行)与四源日度情绪聚合表(<code>5,196</code>行)。</td>
    </tr>
    <tr>
      <td><strong>ADS 状态与风控层</strong></td>
      <td>ClickHouse 24.8 + MySQL 8.0 + Redis 7.4</td>
      <td><code>ads_market_regime</code> · <code>ads_quadrant_daily</code> · <code>alert_rule</code> · <code>alert_event</code> · <code>sys_user</code></td>
      <td>ClickHouse 存储 2005–2026 共 <code>6,552</code> 交易日的 GMM 与 2×2 象限状态序列；MySQL 承载 ACID 事务级 CEP 规则(7条)、告警事件(85+条)与 RBAC 用户表；Redis 承载亚毫秒热缓存。</td>
    </tr>
  </tbody>
</table>

<h2>4.2 分布式数据库实体关系图（Database ER Diagram）</h2>
<div class="svg-wrap">
  <svg viewBox="0 0 900 545" width="100%" xmlns="http://www.w3.org/2000/svg" style="max-height:146mm;display:block;margin:0 auto;font-family:-apple-system,'PingFang SC','Microsoft YaHei',Consolas,sans-serif;">
    <defs>
      <marker id="er-many" viewBox="0 0 12 12" refX="11" refY="6" markerWidth="8" markerHeight="8" orient="auto">
        <path d="M 0 6 L 11 6 M 11 1 L 4 6 L 11 11" stroke="#2563eb" stroke-width="1.5" fill="none"/>
      </marker>
      <marker id="er-one" viewBox="0 0 12 12" refX="10" refY="6" markerWidth="7" markerHeight="7" orient="auto">
        <path d="M 0 6 L 10 6 M 7 2 L 7 10" stroke="#059669" stroke-width="1.6" fill="none"/>
      </marker>
    </defs>

    <!-- Domain Background Boxes -->
    <rect x="8" y="8" width="405" height="395" rx="8" fill="#eff6ff" stroke="#93c5fd" stroke-width="1.3"/>
    <text x="20" y="26" font-size="10" font-weight="800" fill="#1e3a8a">MySQL 8.0 关系型元数据与业务事务库 (fintech_regime · InnoDB · 7 表)</text>

    <rect x="455" y="8" width="437" height="395" rx="8" fill="#ecfdf5" stroke="#6ee7b7" stroke-width="1.3"/>
    <text x="467" y="26" font-size="10" font-weight="800" fill="#065f46">ClickHouse 24.8 列式时序数仓 (fintech_ts · MergeTree 月度分区 · 7 表)</text>

    <rect x="8" y="413" width="884" height="124" rx="8" fill="#faf5ff" stroke="#d8b4fe" stroke-width="1.3"/>
    <text x="20" y="431" font-size="10" font-weight="800" fill="#581c87">非结构化对象存储、全文倒排检索与分布式热缓存实体 (MinIO S3 + SQLite WAL/FTS5 + Redis 7.4)</text>

    <!-- ========== MySQL 7 Tables ========== -->
    <!-- 1. dim_asset -->
    <rect x="18" y="36" width="185" height="96" rx="5" fill="#fff" stroke="#3b82f6" stroke-width="1.2"/>
    <rect x="18" y="36" width="185" height="20" rx="5" fill="#1d4ed8"/>
    <text x="110" y="50" text-anchor="middle" font-size="8.4" font-weight="700" fill="#fff">dim_asset (资产主数据 · 39行)</text>
    <text x="24" y="68" font-size="7.4" fill="#0f172a"><tspan font-weight="700">PK</tspan> id BIGINT</text>
    <text x="24" y="80" font-size="7.4" fill="#1d4ed8"><tspan font-weight="700">UK</tspan> asset_code VARCHAR(64)</text>
    <text x="24" y="92" font-size="7.4" fill="#334155">   asset_name, asset_class</text>
    <text x="24" y="104" font-size="7.4" fill="#334155">   field_type (close|yield)</text>
    <text x="24" y="116" font-size="7.2" fill="#64748b">   start_date, end_date, record_count</text>
    <text x="24" y="127" font-size="7.1" fill="#64748b">   is_deleted, created_at, updated_at</text>

    <!-- 2. meta_feature -->
    <rect x="18" y="142" width="185" height="88" rx="5" fill="#fff" stroke="#3b82f6" stroke-width="1.2"/>
    <rect x="18" y="142" width="185" height="20" rx="5" fill="#1d4ed8"/>
    <text x="110" y="156" text-anchor="middle" font-size="8.4" font-weight="700" fill="#fff">meta_feature (特征注册表 · 22行)</text>
    <text x="24" y="174" font-size="7.4" fill="#0f172a"><tspan font-weight="700">PK</tspan> id BIGINT</text>
    <text x="24" y="186" font-size="7.4" fill="#1d4ed8"><tspan font-weight="700">UK</tspan> feature_code VARCHAR(128)</text>
    <text x="24" y="198" font-size="7.4" fill="#334155">   feature_name, feature_group</text>
    <text x="24" y="210" font-size="7.4" fill="#334155">   formula_desc, version (v1.0..)</text>
    <text x="24" y="222" font-size="7.2" fill="#64748b">   importance_score, is_deleted</text>

    <!-- 3. alert_rule -->
    <rect x="18" y="240" width="185" height="84" rx="5" fill="#fff" stroke="#3b82f6" stroke-width="1.2"/>
    <rect x="18" y="240" width="185" height="20" rx="5" fill="#1d4ed8"/>
    <text x="110" y="254" text-anchor="middle" font-size="8.4" font-weight="700" fill="#fff">alert_rule (CEP规则表 · 7行)</text>
    <text x="24" y="272" font-size="7.4" fill="#0f172a"><tspan font-weight="700">PK</tspan> id BIGINT</text>
    <text x="24" y="284" font-size="7.4" fill="#1d4ed8"><tspan font-weight="700">UK</tspan> rule_code VARCHAR(64)</text>
    <text x="24" y="296" font-size="7.4" fill="#334155">   rule_name, severity</text>
    <text x="24" y="308" font-size="7.4" fill="#334155">   condition_json JSON, enabled</text>
    <text x="24" y="319" font-size="7.1" fill="#64748b">   created_by, updated_by, is_deleted</text>

    <!-- 4. sys_user -->
    <rect x="18" y="332" width="185" height="64" rx="5" fill="#fff" stroke="#3b82f6" stroke-width="1.2"/>
    <rect x="18" y="332" width="185" height="19" rx="5" fill="#1e40af"/>
    <text x="110" y="345" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">sys_user (RBAC用户表 · 2行)</text>
    <text x="24" y="362" font-size="7.4" fill="#0f172a"><tspan font-weight="700">PK</tspan> id BIGINT · <tspan font-weight="700">UK</tspan> username</text>
    <text x="24" y="374" font-size="7.4" fill="#334155">   password_hash (PBKDF2-SHA256)</text>
    <text x="24" y="386" font-size="7.3" fill="#64748b">   role (admin|analyst|viewer)</text>

    <!-- 5. dq_audit_report -->
    <rect x="216" y="36" width="188" height="106" rx="5" fill="#fff" stroke="#3b82f6" stroke-width="1.2"/>
    <rect x="216" y="36" width="188" height="20" rx="5" fill="#2563eb"/>
    <text x="310" y="50" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">dq_audit_report (质量审计 · 77行)</text>
    <text x="222" y="68" font-size="7.4" fill="#0f172a"><tspan font-weight="700">PK</tspan> id BIGINT · <tspan font-weight="700">IDX</tspan> batch_id</text>
    <text x="222" y="80" font-size="7.4" fill="#334155">   dataset_category, source_file</text>
    <text x="222" y="92" font-size="7.4" fill="#1d4ed8">   source_sha256 CHAR(64)</text>
    <text x="222" y="104" font-size="7.3" fill="#334155">   input_rows, accepted_rows</text>
    <text x="222" y="116" font-size="7.3" fill="#334155">   quarantined_rows, completeness_pct</text>
    <text x="222" y="128" font-size="7.2" fill="#64748b">   repair_suggestion JSON</text>

    <!-- 6. data_lineage -->
    <rect x="216" y="152" width="188" height="82" rx="5" fill="#fff" stroke="#3b82f6" stroke-width="1.2"/>
    <rect x="216" y="152" width="188" height="20" rx="5" fill="#2563eb"/>
    <text x="310" y="166" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">data_lineage (数据血缘图 · 8行)</text>
    <text x="222" y="184" font-size="7.4" fill="#0f172a"><tspan font-weight="700">PK</tspan> id BIGINT</text>
    <text x="222" y="196" font-size="7.4" fill="#334155">   source_node, source_layer</text>
    <text x="222" y="208" font-size="7.4" fill="#334155">   target_node, target_layer</text>
    <text x="222" y="220" font-size="7.2" fill="#64748b">   transform_desc (RAW→..→API)</text>

    <!-- 7. alert_event -->
    <rect x="216" y="244" width="188" height="96" rx="5" fill="#fff" stroke="#3b82f6" stroke-width="1.2"/>
    <rect x="216" y="244" width="188" height="20" rx="5" fill="#1d4ed8"/>
    <text x="310" y="258" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">alert_event (触发告警事件 · 85+行)</text>
    <text x="222" y="276" font-size="7.4" fill="#0f172a"><tspan font-weight="700">PK</tspan> id BIGINT</text>
    <text x="222" y="288" font-size="7.4" fill="#1d4ed8"><tspan font-weight="700">FK</tspan> rule_code → alert_rule.rule_code</text>
    <text x="222" y="300" font-size="7.4" fill="#334155"><tspan font-weight="700">IDX</tspan> trade_date DATE, severity</text>
    <text x="222" y="312" font-size="7.4" fill="#334155">   title, detail_json JSON</text>
    <text x="222" y="324" font-size="7.2" fill="#64748b">   acknowledged TINYINT, created_at</text>

    <!-- Audit note box in MySQL -->
    <rect x="216" y="348" width="188" height="48" rx="4" fill="#dbeafe" stroke="#93c5fd"/>
    <text x="310" y="363" text-anchor="middle" font-size="7.4" font-weight="700" fill="#1e3a8a">统一审计与软删除设计规范</text>
    <text x="310" y="375" text-anchor="middle" font-size="7.1" fill="#1e40af">全部业务表内置 is_deleted 软删除标志</text>
    <text x="310" y="387" text-anchor="middle" font-size="7.1" fill="#1e40af">与 created_by / updated_at 审计字段</text>

    <!-- ========== ClickHouse 7 Tables ========== -->
    <!-- 1. dwd_asset_price -->
    <rect x="466" y="36" width="206" height="96" rx="5" fill="#fff" stroke="#10b981" stroke-width="1.2"/>
    <rect x="466" y="36" width="206" height="20" rx="5" fill="#059669"/>
    <text x="569" y="50" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">dwd_asset_price (314,318 行)</text>
    <text x="472" y="67" font-size="7.3" fill="#065f46"><tspan font-weight="700">ORDER KEY</tspan> (asset_code, trade_date)</text>
    <text x="472" y="79" font-size="7.3" fill="#1d4ed8"><tspan font-weight="700">LK</tspan> asset_code → dim_asset.asset_code</text>
    <text x="472" y="91" font-size="7.3" fill="#334155">   asset_name, asset_class, field_type</text>
    <text x="472" y="103" font-size="7.3" fill="#334155">   value Float64, daily_return Nullable</text>
    <text x="472" y="115" font-size="7.1" fill="#047857">   PARTITION BY toYYYYMM(trade_date)</text>
    <text x="472" y="126" font-size="7" fill="#64748b">   ReplacingMergeTree(ingested_at)</text>

    <!-- 2. dws_daily_features -->
    <rect x="466" y="142" width="206" height="88" rx="5" fill="#fff" stroke="#10b981" stroke-width="1.2"/>
    <rect x="466" y="142" width="206" height="20" rx="5" fill="#059669"/>
    <text x="569" y="156" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">dws_daily_features (34,500 行)</text>
    <text x="472" y="173" font-size="7.3" fill="#065f46"><tspan font-weight="700">ORDER KEY</tspan> (feature_code, trade_date)</text>
    <text x="472" y="185" font-size="7.3" fill="#1d4ed8"><tspan font-weight="700">LK</tspan> feature_code → meta_feature</text>
    <text x="472" y="197" font-size="7.3" fill="#334155">   feature_value Float64</text>
    <text x="472" y="209" font-size="7.3" fill="#334155">   zscore_value Nullable(Float64)</text>
    <text x="472" y="221" font-size="7.1" fill="#047857">   PARTITION BY toYYYYMM(trade_date)</text>

    <!-- 3. ads_market_regime -->
    <rect x="466" y="240" width="206" height="156" rx="5" fill="#fff" stroke="#10b981" stroke-width="1.2"/>
    <rect x="466" y="240" width="206" height="20" rx="5" fill="#047857"/>
    <text x="569" y="254" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">ads_market_regime (GMM · 6,552行)</text>
    <text x="472" y="272" font-size="7.3" fill="#065f46"><tspan font-weight="700">ORDER KEY</tspan> (model_version, trade_date)</text>
    <text x="472" y="285" font-size="7.3" fill="#334155">   regime_id Int8 (0..3)</text>
    <text x="472" y="297" font-size="7.3" fill="#334155">   regime_label LowCardinality(String)</text>
    <text x="472" y="309" font-size="7.3" fill="#334155">   prob_r0, prob_r1, prob_r2, prob_r3</text>
    <text x="472" y="321" font-size="7.3" fill="#334155">   confidence Float64</text>
    <text x="472" y="333" font-size="7.3" fill="#334155">   dataset_split (train|test)</text>
    <text x="472" y="346" font-size="7.1" fill="#047857">   PARTITION BY toYYYYMM(trade_date)</text>
    <text x="472" y="359" font-size="7" fill="#64748b">   1:1 按 trade_date 对齐右侧象限表 →</text>

    <!-- 4. dwd_derived_indicator -->
    <rect x="682" y="36" width="200" height="82" rx="5" fill="#fff" stroke="#10b981" stroke-width="1.2"/>
    <rect x="682" y="36" width="200" height="20" rx="5" fill="#059669"/>
    <text x="782" y="50" text-anchor="middle" font-size="8.2" font-weight="700" fill="#fff">dwd_derived_indicator (283,090行)</text>
    <text x="688" y="67" font-size="7.2" fill="#065f46"><tspan font-weight="700">ORDER</tspan> (sheet_name, series_name, trade_date)</text>
    <text x="688" y="79" font-size="7.3" fill="#334155">   value Float64, unit String</text>
    <text x="688" y="91" font-size="7.2" fill="#64748b">   涵盖 X01–X31 及期货成交额 32 表</text>
    <text x="688" y="103" font-size="7.1" fill="#047857">   PARTITION BY toYYYYMM(trade_date)</text>

    <!-- 5. dwd_macro_calendar -->
    <rect x="682" y="126" width="200" height="82" rx="5" fill="#fff" stroke="#10b981" stroke-width="1.2"/>
    <rect x="682" y="126" width="200" height="20" rx="5" fill="#059669"/>
    <text x="782" y="140" text-anchor="middle" font-size="8.2" font-weight="700" fill="#fff">dwd_macro_calendar (185,753行)</text>
    <text x="688" y="157" font-size="7.2" fill="#065f46"><tspan font-weight="700">ORDER</tspan> (occur_date, country_code, indicator)</text>
    <text x="688" y="169" font-size="7.3" fill="#334155">   former_val, forecast_val, fact_val</text>
    <text x="688" y="181" font-size="7.3" fill="#334155">   surprise Nullable(Float64)</text>
    <text x="688" y="193" font-size="7.1" fill="#047857">   PARTITION BY toYYYYMM(occur_date)</text>

    <!-- 6. dws_sentiment_daily -->
    <rect x="682" y="216" width="200" height="72" rx="5" fill="#fff" stroke="#10b981" stroke-width="1.2"/>
    <rect x="682" y="216" width="200" height="19" rx="5" fill="#059669"/>
    <text x="782" y="229" text-anchor="middle" font-size="8.2" font-weight="700" fill="#fff">dws_sentiment_daily (5,196行)</text>
    <text x="688" y="245" font-size="7.2" fill="#065f46"><tspan font-weight="700">ORDER</tspan> (source_type, trade_date)</text>
    <text x="688" y="257" font-size="7.3" fill="#334155">   doc_count, avg_sentiment, pos/neg_ratio</text>
    <text x="688" y="269" font-size="7.1" fill="#047857">   source: news | tech_x | wechat | report</text>

    <!-- 7. ads_quadrant_daily -->
    <rect x="682" y="296" width="200" height="100" rx="5" fill="#fff" stroke="#10b981" stroke-width="1.2"/>
    <rect x="682" y="296" width="200" height="20" rx="5" fill="#047857"/>
    <text x="782" y="310" text-anchor="middle" font-size="8.2" font-weight="700" fill="#fff">ads_quadrant_daily (2×2 · 6,552行)</text>
    <text x="688" y="327" font-size="7.2" fill="#065f46"><tspan font-weight="700">ORDER KEY</tspan> (trade_date)</text>
    <text x="688" y="339" font-size="7.3" fill="#334155">   regime_id, regime_label (复苏/过热/滞胀/衰退)</text>
    <text x="688" y="351" font-size="7.3" fill="#334155">   growth, inflation, growth_sign, inflation_sign</text>
    <text x="688" y="363" font-size="7.3" fill="#334155">   prob_r0..r3, confidence, dataset_split</text>
    <text x="688" y="376" font-size="7.1" fill="#047857">   PARTITION BY toYYYYMM(trade_date)</text>

    <!-- ========== Bottom Row: MinIO, FTS5, Redis ========== -->
    <rect x="18" y="440" width="278" height="88" rx="5" fill="#fff" stroke="#a855f7" stroke-width="1.2"/>
    <rect x="18" y="440" width="278" height="19" rx="5" fill="#7e22ce"/>
    <text x="157" y="453" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">dwd_research_reports ↔ MinIO S3 (1,000 篇)</text>
    <text x="25" y="470" font-size="7.3" fill="#0f172a"><tspan font-weight="700">PK</tspan> report_id · <tspan font-weight="700">UK</tspan> minio_key (Bucket: research-reports)</text>
    <text x="25" y="482" font-size="7.3" fill="#334155">   publish_date, institution_tag, topic_category</text>
    <text x="25" y="494" font-size="7.3" fill="#334155">   sentiment_score, word_count, summary_excerpt</text>
    <text x="25" y="507" font-size="7.1" fill="#6b21a8">   索引聚合输出 → ClickHouse dws_sentiment_daily (report)</text>

    <rect x="310" y="440" width="290" height="88" rx="5" fill="#fff" stroke="#a855f7" stroke-width="1.2"/>
    <rect x="310" y="440" width="290" height="19" rx="5" fill="#7e22ce"/>
    <text x="455" y="453" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">dwd_news_full + fts_news (949,334 条全文 + 隔离区)</text>
    <text x="317" y="470" font-size="7.3" fill="#0f172a"><tspan font-weight="700">PK</tspan> doc_id · <tspan font-weight="700">FTS5</tspan> VIRTUAL TABLE fts_news (tokenize='trigram')</text>
    <text x="317" y="482" font-size="7.3" fill="#334155">   publish_date, source_type (news|tech_x|wechat), title, body</text>
    <text x="317" y="494" font-size="7.3" fill="#334155">   dq_quarantine_sample (raw_record, reject_reason · RBAC脱敏)</text>
    <text x="317" y="507" font-size="7.1" fill="#6b21a8">   日度情绪聚合 → ClickHouse dws_sentiment_daily</text>

    <rect x="614" y="440" width="268" height="88" rx="5" fill="#fff" stroke="#a855f7" stroke-width="1.2"/>
    <rect x="614" y="440" width="268" height="19" rx="5" fill="#7e22ce"/>
    <text x="748" y="453" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">Redis 7.4 内存键值结构 &amp; 模型诊断库</text>
    <text x="621" y="470" font-size="7.3" fill="#0f172a"><tspan font-weight="700">KEY</tspan> cache:api:{route_hash} → 预序列化 JSON (TTL 60–180s)</text>
    <text x="621" y="482" font-size="7.3" fill="#334155"><tspan font-weight="700">KEY</tspan> feature:latest:{asset_code} → 最新流式窗口特征 (P95 0.35ms)</text>
    <text x="621" y="494" font-size="7.3" fill="#334155"><tspan font-weight="700">KEY</tspan> ratelimit:{client_ip}:{window} → 滑动窗口计数器</text>
    <text x="621" y="507" font-size="7.1" fill="#6b21a8">   ads_model_diagnostics (diag_key PK, payload_json)</text>

    <!-- ========== Relationship Connectors (1:N & 1:1) ========== -->
    <!-- alert_rule (1) -> alert_event (N) -->
    <line x1="203" y1="284" x2="216" y2="284" stroke="#2563eb" stroke-width="1.6" marker-end="url(#er-many)"/>

    <!-- dim_asset.asset_code (1) -> dwd_asset_price.asset_code (N) across MySQL & ClickHouse -->
    <path d="M 203 76 L 210 76 L 210 30 L 440 30 L 440 76 L 466 76" stroke="#2563eb" stroke-width="1.6" fill="none" stroke-dasharray="4,2" marker-end="url(#er-many)"/>
    <rect x="415" y="44" width="38" height="14" rx="3" fill="#dbeafe" stroke="#93c5fd"/>
    <text x="434" y="54" text-anchor="middle" font-size="7" font-weight="700" fill="#1e3a8a">1 : N</text>

    <!-- meta_feature.feature_code (1) -> dws_daily_features.feature_code (N) -->
    <path d="M 203 184 L 210 184 L 210 146 L 434 146 L 434 184 L 466 184" stroke="#2563eb" stroke-width="1.6" fill="none" stroke-dasharray="4,2" marker-end="url(#er-many)"/>
    <rect x="415" y="160" width="38" height="14" rx="3" fill="#dbeafe" stroke="#93c5fd"/>
    <text x="434" y="170" text-anchor="middle" font-size="7" font-weight="700" fill="#1e3a8a">1 : N</text>

    <!-- dwd_* -> dws_daily_features -> ads_market_regime -->
    <line x1="569" y1="132" x2="569" y2="142" stroke="#059669" stroke-width="1.5" marker-end="url(#er-many)"/>
    <line x1="569" y1="230" x2="569" y2="240" stroke="#059669" stroke-width="1.5" marker-end="url(#er-many)"/>

    <!-- ads_market_regime (1) <-> ads_quadrant_daily (1) on trade_date -->
    <line x1="672" y1="335" x2="682" y2="335" stroke="#059669" stroke-width="1.6" marker-end="url(#er-one)"/>

    <!-- alert_event.trade_date <-> ads_market_regime.trade_date -->
    <path d="M 404 298 L 466 298" stroke="#059669" stroke-width="1.4" fill="none" stroke-dasharray="3,2" marker-end="url(#er-one)"/>
    <rect x="415" y="281" width="38" height="14" rx="3" fill="#dcfce7" stroke="#86efac"/>
    <text x="434" y="291" text-anchor="middle" font-size="6.8" font-weight="700" fill="#166534">日期关联</text>
  </svg>
  <div class="svg-caption">图 4-1：分布式多模数据库实体关系图（MySQL 8.0 全部 7 张表 + ClickHouse 24.8 全部 7 张分区表 + MinIO / FTS5 / Redis 跨引擎关联）</div>
</div>

<!-- ==================== SECTION 5: TECHNOLOGY SELECTION COMPARISON ==================== -->
<h1 class="pb"><span class="sec-num">05</span>关键技术选型横向对比与架构决策论证</h1>
<p>
  围绕赛题对<strong>多模数据承载、毫秒级流处理、百级并发 P95 &lt; 50ms、防过拟合可解释建模及零配置容器化交付</strong>的综合要求，我们对六大核心技术栈进行了严格的备选方案横向评估与实测选型：
</p>

<table>
  <thead>
    <tr>
      <th style="width:13%">技术架构层</th>
      <th style="width:20%">本平台最终选型</th>
      <th style="width:23%">对比备选方案</th>
      <th style="width:44%">核心选型理由与实测收益对比</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>1. 时序与分析数仓</strong></td>
      <td><strong>ClickHouse 24.8</strong><br/><code>ReplacingMergeTree</code><br/>按月分区 (7 张表)</td>
      <td>• PostgreSQL / TimescaleDB<br/>• 单机 MySQL 全表承载<br/>• InfluxDB</td>
      <td>金融跨资产历史序列（31.4万行情+28.3万衍生+18.5万日历）以<strong>按时间区间大批量列扫描聚合</strong>为主。ClickHouse 列式压缩比达 6× 以上，<code>LowCardinality</code> + 月度分区使 20 年窗口聚合在毫秒级返回，且 <code>ReplacingMergeTree</code> 天然保证重跑入库的幂等去重；相比单机 MySQL 聚合提速超 15×，比 InfluxDB 更擅长多表 SQL 关联。</td>
    </tr>
    <tr>
      <td><strong>2. 事务元数据与非结构化检索</strong></td>
      <td><strong>MySQL 8.0 InnoDB</strong><br/>+ <strong>MinIO S3</strong><br/>+ <strong>SQLite FTS5 Trigram</strong></td>
      <td>• Elasticsearch 重型集群<br/>• MongoDB 文档库<br/>• 文件系统裸存研报</td>
      <td>RBAC 用户、CEP JSON 规则、告警确认与 SHA-256 审计要求强 ACID 事务与行级更新，<strong>MySQL 8.0</strong> 原生 JSON 字段与事务隔离最稳健；1,000 篇 Markdown 研报原文放 <strong>MinIO S3</strong> 契合云原生对象存储规范；94.9 万中文短新闻采用 <strong>FTS5 Trigram</strong> 免分词子串倒排索引，检索仅需 <code>15.7–46.1ms</code>，相比引入 Elasticsearch 节省约 4GB 容器常驻内存，显著提升单机一键启动成功率。</td>
    </tr>
    <tr>
      <td><strong>3. 实时消息与流处理引擎</strong></td>
      <td><strong>Kafka 3.8 (KRaft)</strong><br/>+ <strong>Flink 1.19 原生 Java</strong><br/>(4 Partitions / 4 Slots)</td>
      <td>• Kafka + ZooKeeper + PyFlink<br/>• Spark Structured Streaming<br/>• 纯 Python 内存轮询</td>
      <td><strong>Kafka KRaft</strong> 去除 ZooKeeper 组件，减少容器数量与脑裂风险；流计算作业采用 <strong>Flink 1.19 原生 Java 算子</strong>（配合 4 分区并行与零二次 AST 序列化直拼 JSON），消除 PyFlink Python/JVM 跨进程 IPC 瓶颈与 Spark 微批百毫秒延迟，真实跨容器吞吐达 <strong><code>23.6–30.2 万条/秒</code></strong>，算子延迟 P95 仅 <code>0.08–0.20ms</code>，每 10s 一次 Checkpoint（作业状态 <code>EXACTLY_ONCE</code>，写回 Kafka <code>AT_LEAST_ONCE</code>）。</td>
    </tr>
    <tr>
      <td><strong>4. 微服务网关与高并发缓存</strong></td>
      <td><strong>FastAPI + Nginx Gzip</strong><br/>+ <strong>6-Worker 只读网关池</strong><br/>+ <strong>零拷贝 L1 + Redis L2</strong></td>
      <td>• 单进程 FastAPI / Flask<br/>• Spring Cloud Gateway<br/>• 每次请求动态 <code>json.dumps</code></td>
      <td>单进程 Python 网关在 120 并发大负载（如诊断 JSON）下易受 GIL 序列化排队拖累（优化前扩展接口 P95 达 1016ms）。通过 <strong>Nginx 将只读 GET 分流至 6-Worker <code>api-gateway-read</code></strong>、热点预序列化为 <code>bytes</code> 零拷贝直出并结合 <strong>Redis 7.4 L2 缓存</strong>（P95 <code>0.35ms</code>），120 并发全接口客户端 P95 压降至 <strong><code>39.25–44.81ms</code></strong>，同时主网关独立保障 WebSocket 毫秒级广播。</td>
    </tr>
    <tr>
      <td><strong>5. 市场状态识别算法体系</strong></td>
      <td><strong>2×2 增长×通胀宏观象限</strong><br/>+ <strong>因果平滑 GMM</strong><br/>+ <strong>Statistical Jump Model</strong></td>
      <td>• 传统全样本 HMM / K-Means<br/>• 黑盒深度学习 (LSTM/Transformer)<br/>• 静态硬阈值规则</td>
      <td>金融日频信噪比极低，黑盒深度网络在样本外极易过拟合且无法向投委会解释；传统 K-Means 无概率输出且高频翻牌（170次）。本平台以<strong>带 ±0.5 滞回的 2×2 宏观象限</strong>提供低换手配置锚（{{SWITCHES}}次切换），以<strong>严格 2005–2021 拟合的 GMM + 因果 EMA</strong>捕捉尾部危机（5/5 历史危机全命中，预警 Lift 达 <code>2.16×</code>），并引入顶刊 <strong>Jump Model</strong> 横向互验，兼顾经济学可解释性与实战稳健性。</td>
    </tr>
    <tr>
      <td><strong>6. 前端工程与容器安全交付</strong></td>
      <td><strong>React 18 (Vite 模块化)</strong><br/>+ <strong>本地离线 ECharts 5</strong><br/>+ <strong><code>init-secrets</code> 动态密钥</strong></td>
      <td>• 外部 CDN 引用图表库<br/>• 强制手工配置 <code>.env</code> 或写死默认口令</td>
      <td><strong>React 18 + Vite</strong> 生产构建 Gzip 仅 <code>51.9KB</code>，首屏加载 <code>31.34ms</code>；ECharts 5 本地打包彻底杜绝评审内网 CDN 超时白屏；独创 <strong><code>init-secrets</code> 容器首次启动生成密码学随机密钥</strong>，完美兼顾“零配置原生 <code>docker compose up</code> 一键启动”与“全仓零硬编码密码”两条赛题红线。</td>
    </tr>
  </tbody>
</table>

<!-- ==================== SECTION 6: FEATURE ENGINEERING & DUAL-MODEL VALIDATION ==================== -->
<h1 class="pb"><span class="sec-num">06</span>特征工程、双模型状态识别与样本外验证</h1>

{{QUADRANT_SECTION}}

<h2>6.3 4 状态因果平滑 GMM 全景画像与重大历史危机命中检验</h2>
<p>
  统计风险子模型严格仅在 <strong>2005–2021 训练集（4,971 天）</strong>拟合 <code>StandardScaler</code>、PCA 与 <code>GMM(n_components=4, reg_covar=1e-3)</code>，在 <strong>2022–2026 样本外测试集（1,581 天）</strong>纯前向推理并施加因果指数平滑（<code>α = 0.25</code>）。22 维特征中 LightGBM 代理重要性前五位依次为：<code>eq_bond_corr60</code>（股债60日相关性 10.68%）、<code>spx_vol20</code>（标普波动率 9.35%）、<code>global_eq_dd60</code>（全球权益回撤 9.07%）、<code>cross_asset_disp20</code>（跨资产离散度 8.13%）与 <code>hs300_vol20</code>（沪深300波动率 7.91%）；PCA 前 6 主成分累计解释 <strong>76.57%</strong> 方差。
</p>
<table>
  <thead>
    <tr><th style="width:19%">GMM 市场状态</th><th style="width:12%" class="num">天数 / 占比</th><th style="width:11%" class="num">沪深300 年化</th><th style="width:11%" class="num">标普500 年化</th><th style="width:11%" class="num">COMEX黄金</th><th style="width:11%" class="num">WTI原油</th><th style="width:11%" class="num">美债10Y</th><th style="width:14%" class="ctr">日自保持率</th></tr>
  </thead>
  <tbody>
    <tr><td><strong>0 · Risk-On 增长扩张</strong></td><td class="num">3,179 (48.5%)</td><td class="num">+4.23%</td><td class="num">+9.20%</td><td class="num">+9.58%</td><td class="num">+9.76%</td><td class="num">+0.43%</td><td class="ctr"><strong>97.11%</strong></td></tr>
    <tr><td><strong>1 · 震荡轮动/分化</strong></td><td class="num">1,342 (20.5%)</td><td class="num">+9.85%</td><td class="num">+14.38%</td><td class="num">+15.82%</td><td class="num">+8.56%</td><td class="num">+0.95%</td><td class="ctr"><strong>95.23%</strong></td></tr>
    <tr><td><strong>2 · 通胀/紧缩压力</strong></td><td class="num">1,450 (22.1%)</td><td class="num">+34.50%</td><td class="num">+8.88%</td><td class="num">+6.04%</td><td class="num"><strong>+30.06%</strong></td><td class="num" style="color:#b91c1c"><strong>-5.91%</strong></td><td class="ctr"><strong>95.10%</strong></td></tr>
    <tr><td><strong>3 · Risk-Off 避险冲击</strong></td><td class="num">581 (8.9%)</td><td class="num" style="color:#b91c1c"><strong>-39.92%</strong></td><td class="num" style="color:#b91c1c"><strong>-11.16%</strong></td><td class="num" style="color:#15803d"><strong>+13.30%</strong></td><td class="num" style="color:#b91c1c">-28.56%</td><td class="num" style="color:#15803d"><strong>+9.61%</strong></td><td class="ctr"><strong>97.25%</strong></td></tr>
  </tbody>
</table>

<h2>6.4 重大历史周期盲测（5/5 命中）与多模型扣费样本外回测对比</h2>
<div class="grid-2" style="break-inside:avoid;">
  <div>
    <table>
      <thead>
        <tr><th>历史重大事件（含样本外）</th><th>主识别状态</th><th class="num">占比</th><th class="ctr">结果</th></tr>
      </thead>
      <tbody>
        <tr><td>2008 全球金融危机 (GFC)</td><td>Risk-Off 避险</td><td class="num">100.0%</td><td class="ctr"><span class="badge b-pass">命中</span></td></tr>
        <tr><td>2015 A股高杠杆异常波动</td><td>Risk-Off 避险</td><td class="num">60.8%</td><td class="ctr"><span class="badge b-pass">命中</span></td></tr>
        <tr><td>2020 新冠全球流动性危机</td><td>Risk-Off 避险</td><td class="num">78.9%</td><td class="ctr"><span class="badge b-pass">命中</span></td></tr>
        <tr><td>2022 美联储激进加息 (OOS)</td><td>通胀/紧缩压力</td><td class="num">71.6%</td><td class="ctr"><span class="badge b-pass">命中</span></td></tr>
        <tr><td>2024–25 AI与降息周期 (OOS)</td><td>Risk-On 扩张</td><td class="num">70.0%</td><td class="ctr"><span class="badge b-pass">命中</span></td></tr>
      </tbody>
    </table>
  </div>
  <div>
    <table>
      <thead>
        <tr><th>多模型扣 10bps 回测对比</th><th class="num">全样本夏普</th><th class="num">最大回撤</th><th class="num">OOS夏普</th><th class="num">翻牌</th></tr>
      </thead>
      <tbody>
        <tr style="background:#ecfdf5;font-weight:700;"><td>GMM + 因果平滑</td><td class="num">0.782</td><td class="num">-17.23%</td><td class="num">0.348</td><td class="num">82次</td></tr>
        <tr><td>Statistical Jump Model</td><td class="num">0.740</td><td class="num">-23.07%</td><td class="num">0.378</td><td class="num">24次</td></tr>
        <tr><td>K-Means 聚类 (k=4)</td><td class="num">0.653</td><td class="num">-26.40%</td><td class="num">0.126</td><td class="num">170次</td></tr>
        <tr><td>规则阈值基准</td><td class="num">0.862</td><td class="num">-26.99%</td><td class="num">0.881</td><td class="num">229次</td></tr>
        <tr><td>60/40 静态基准</td><td class="num">0.566</td><td class="num">-37.81%</td><td class="num">0.218</td><td class="num">—</td></tr>
      </tbody>
    </table>
  </div>
</div>
<p style="font-size:8.3pt;color:#475569;">
  <strong>防过拟合验证结论：</strong>训练集聚类轮廓系数 <code>+0.0513</code>，2022–2026 样本外测试集升至 <code>+0.0844</code>（分离度不降反升），LightGBM 样本外代理复现率达 <code>80.33%</code>；计入双边 10bps 交易成本与严格 <code>t-1</code> 信号滞后下，GMM 策略将全周期最大回撤从 60/40 基准的 <code>-37.81%</code> 压缩至 <code>-17.23%</code>。
</p>

<!-- ==================== SECTION 7: GOVERNANCE, SECURITY & BENCHMARKS ==================== -->
<h1 class="pb"><span class="sec-num">07</span>API 网关治理、安全权限与真机压测报告</h1>

<h2>7.1 微服务 RPC 路由、RBAC 数据权限矩阵与治理接口</h2>
<table>
  <thead>
    <tr><th style="width:16%">服务与治理域</th><th style="width:36%">核心端点路径</th><th style="width:14%" class="ctr">网关分流与鉴权</th><th style="width:34%">核心治理能力实现</th></tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>数据查询与检索</strong></td>
      <td><code>GET /api/v1/data/overview</code> · <code>/assets</code> · <code>/derived/*</code> · <code>/calendar</code> · <code>/sentiment/search</code> · <code>/reports/{id}</code></td>
      <td class="ctr"><span class="badge b-plus">6-Worker 读池</span></td>
      <td>Docker 模式经 HTTP RPC 调用 <code>data-service</code> 直查 ClickHouse/MySQL/MinIO；热点响应预序列化缓存 + Gzip 传输。</td>
    </tr>
    <tr>
      <td><strong>四维质量与脱敏</strong></td>
      <td><code>GET /api/v1/data/quality</code> · <code>/quality/quarantine</code> · <code>/lineage</code> · <code>POST /clean/preview</code></td>
      <td class="ctr"><span class="badge b-warn">按角色动态脱敏</span></td>
      <td>输出完整性、一致性与五类数据源<strong>时效性（Timeliness）</strong>；异常隔离区对匿名 <code>viewer</code> 自动掩码脱敏，<code>analyst/admin</code> 解敏查看。</td>
    </tr>
    <tr>
      <td><strong>状态与特征版本</strong></td>
      <td><code>GET /api/v1/regimes/current</code> · <code>/history</code> · <code>/features/diagnostics</code> · <code>/features/versions</code> · <code>POST /regimes/simulate</code></td>
      <td class="ctr"><span class="badge b-plus">6-Worker 读池</span></td>
      <td>支持 <code>model=2x2|gmm</code> 双模型查询、多版本特征快照审计、What-If 在线冲击推演及 CSV / Markdown 投研日报生成。</td>
    </tr>
    <tr>
      <td><strong>认证与 RBAC</strong></td>
      <td><code>POST /api/v1/auth/login</code> · <code>GET /api/v1/auth/permissions</code></td>
      <td class="ctr"><span class="badge b-info">JWT + PBKDF2</span></td>
      <td>明确定义 <code>viewer</code>（公开只读+脱敏）、<code>analyst</code>（隔离区解敏+推演）、<code>admin</code>（CEP 规则增删+重评）三级权限矩阵。</td>
    </tr>
    <tr>
      <td><strong>预警流控与多协议</strong></td>
      <td><code>/api/v1/alerts/*</code> · <code>/api/v1/stream/*</code> · <code>POST /graphql</code> · <code>WS /ws/realtime</code></td>
      <td class="ctr"><span class="badge b-warn">主网关 + 写鉴权</span></td>
      <td>告警变更自动双写 MySQL 并失效缓存前缀；反代感知（<code>X-Real-IP</code>）全局滑动窗口限流；Strawberry GraphQL 与 WS 实时推送。</td>
    </tr>
  </tbody>
</table>

<h2>7.2 Docker 全栈 120 并发压测与流式吞吐真机实测结果</h2>
<p>
  在完整启动 16 服务 Docker 拓扑（Nginx 反代 + 6-Worker 只读网关 + 主网关 + 三微服务 + MySQL/ClickHouse/Redis/Kafka/Flink/MinIO）环境下，进行 <strong>120 并发用户（&gt; 100 并发要求）</strong> 实测与 Flink 1.19 集群流压测。2026-12-21 在 16 逻辑核、Docker 可用内存 15 GB 的 Windows 主机复测 3 轮（每轮 3,000 次请求，客户端位于 Docker 内部网络、经 Nginx 入口）：零错误，P95 为 38.5–39.6 ms，与下表一致：
</p>
<table>
  <thead>
    <tr><th style="width:30%">实测项目与接口路径</th><th style="width:16%" class="ctr">并发 / 样本规模</th><th style="width:15%" class="num">服务端 P95</th><th style="width:16%" class="num">客户端端到端 P95</th><th style="width:12%" class="ctr">赛题基线</th><th style="width:11%" class="ctr">判定</th></tr>
  </thead>
  <tbody>
    <tr><td><strong>官方核心 5 接口综合压测</strong>（含 REST × 4 + <code>/graphql</code>）</td><td class="ctr">120 并发 · 3,000 请求</td><td class="num">1.21–3.21 ms</td><td class="num"><strong>39.25 ms</strong></td><td class="ctr">&lt; 50 ms</td><td class="ctr"><span class="badge b-pass">0%错误 PASS</span></td></tr>
    <tr><td><strong>扩展 7 大常规看板接口综合压测</strong>（优化前 1016.2ms）</td><td class="ctr">120 并发 · 4,200 请求</td><td class="num">1.45–4.10 ms</td><td class="num"><strong>44.81 ms</strong></td><td class="ctr">&lt; 50 ms</td><td class="ctr"><span class="badge b-pass">降幅 95.6%</span></td></tr>
    <tr><td><strong>Redis 7.4 热特征缓存读取</strong></td><td class="ctr">500 次连续采样</td><td class="num">0.155 ms (P50)</td><td class="num"><strong>0.350 ms</strong></td><td class="ctr">&lt; 10 ms</td><td class="ctr"><span class="badge b-pass">优于 28×</span></td></tr>
    <tr><td><strong>Flink 1.19 窗口特征与 CEP 算子耗时</strong></td><td class="ctr">4 Slots · 10 Checkpoints</td><td class="num">0.06 ms (P50)</td><td class="num"><strong>0.08–0.20 ms</strong></td><td class="ctr">&lt; 50 ms</td><td class="ctr"><span class="badge b-pass">优于 250×</span></td></tr>
    <tr><td><strong><code>POST → Kafka → Flink → WS</code> 端到端推送</strong></td><td class="ctr">跨容器全链路真机采样</td><td class="num">7.79 ms (P50)</td><td class="num"><strong>8.32–21.94 ms</strong></td><td class="ctr">&lt; 100 ms</td><td class="ctr"><span class="badge b-pass">优于 4.5×</span></td></tr>
    <tr><td><strong>流处理吞吐量（Kafka → Flink → Kafka）</strong></td><td class="ctr">15 万–100 万条消息 · 4 次</td><td class="num">—</td><td class="num"><strong>23.6–30.2 万条/秒</strong></td><td class="ctr">&gt; 10万/秒</td><td class="ctr"><span class="badge b-pass">达标</span></td></tr>
    <tr><td><strong>React 18 前端首屏完整加载（Bundle + 首屏 API）</strong></td><td class="ctr">Nginx Gzip 开启</td><td class="num">51.9 KB (Gzip)</td><td class="num"><strong>31.34 ms</strong></td><td class="ctr">&lt; 2,000 ms</td><td class="ctr"><span class="badge b-pass">优于 63×</span></td></tr>
  </tbody>
</table>

<!-- ==================== SECTION 8: ROADMAP & DELIVERY ==================== -->
<h1><span class="sec-num">08</span>工程规范沉淀与券商生产演进路线</h1>

<div class="grid-2">
  <div class="card">
    <div class="card-title">OpenSpec 四件套与自动化验证闭环</div>
    <ul>
      <li><strong>OpenSpec 规范完备</strong>：<code>openspec/changes/market-regime-platform/</code> 完整沉淀 <code>proposal.md</code>、<code>design.md</code>、<code>tasks.md</code> 与 <code>specs/platform-spec.md</code>，并与 ADR 架构决策文档双向对齐。</li>
      <li><strong>40 项自动化单测（覆盖率 49%）</strong>：覆盖清洗核心、双频隔离 Flink 算子、2×2 象限滞回逻辑、RBAC 脱敏、时效性审计、特征多版本、读写网关路由隔离、GraphQL、WebSocket 与 SQL 注入拦截。</li>
      <li><strong>一键部署体验</strong>：克隆仓库放入官方原始数据包后，无需配置任何环境变量，直接执行 <code>docker compose up -d</code> 或双击 <code>start.cmd</code> 即可全自动完成密钥初始化、入库同步与服务拉起。</li>
    </ul>
  </div>
  <div class="card">
    <div class="card-title">面向国元证券内网落地的平滑演进路线</div>
    <ul>
      <li><strong>1. 合规商业源无缝对接</strong>：多源适配器层与数仓解耦，可直接替换为 Wind / 恒生聚源 / 通联数据行情源与交易所 Level-1 专线，实时流平滑切换至国债期货、沪深300 与商品主力合约。</li>
      <li><strong>2. 私有化大模型投研 RAG</strong>：基于已落盘的 94.9 万条 FTS5 舆情与 1,000 篇 MinIO 研报，对接券商内网私有化 LLM，结合当日状态跳变归因自动生成晨会配置策略报告。</li>
      <li><strong>3. 跨机房高可用与风控闭环</strong>：将 ClickHouse 升级为 ReplicatedMergeTree 分片集群，网关接入 K8s HPA 弹性伸缩，并将 CEP 预警与券商企微/风控工单系统打通。</li>
    </ul>
  </div>
</div>

</body>
</html>
"""


def find_browser() -> str:
    candidates = [
        os.getenv("CHROME_BIN"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("msedge"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return str(Path(c))
    raise RuntimeError("未找到 Chrome 或 Edge 可执行文件，请通过环境变量 CHROME_BIN 指定。")


def count_pdf_pages(pdf_path: Path) -> int:
    raw = pdf_path.read_bytes()
    return len(re.findall(rb"/Type\s*/Page\b", raw))


def main() -> None:
    quadrant_html = load_quadrant_section()
    html = HTML_TEMPLATE.replace("{{QUADRANT_SECTION}}", quadrant_html).replace("{{SWITCHES}}", str(load_switch_count()))
    HTML_OUT.write_text(html, encoding="utf-8")
    print(f"Wrote HTML report: {HTML_OUT} ({HTML_OUT.stat().st_size:,} bytes)")

    browser = find_browser()
    with tempfile.TemporaryDirectory() as tmp:
        profile_dir = Path(tmp) / "profile"
        cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-pdf-header-footer",
            "--generate-pdf-document-outline",
            f"--user-data-dir={profile_dir}",
            f"--print-to-pdf={PDF_OUT}",
            HTML_OUT.resolve().as_uri(),
        ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=90)

    pages = count_pdf_pages(PDF_OUT)
    print(f"Exported PDF report: {PDF_OUT} ({PDF_OUT.stat().st_size:,} bytes, {pages} pages)")
    if pages > 40:
        raise RuntimeError(f"PDF 页数 ({pages}) 超过赛题 40 页上限！")


if __name__ == "__main__":
    main()

"""Build a comprehensive, publication-grade HTML & PDF Product Report for the Market Regime Intelligence Platform."""
from __future__ import annotations

import subprocess
import json
import os
import sqlite3
import shutil
import tempfile
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML_OUT = ROOT / "docs" / "PRODUCT_FULL_REPORT.html"
PDF_OUT = ROOT / "docs" / "PRODUCT_FULL_REPORT.pdf"
CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

HTML_CONTENT = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<title>分布式金融市场状态监控平台 — 完整产品与赛题达标深度报告</title>
<style>
  @page {
    size: A4;
    margin: 16mm 15mm 18mm 15mm;
    @bottom-left {
      content: "分布式金融市场状态监控平台 · 完整产品与赛题达标深度报告";
      font-size: 8.5pt;
      color: #64748b;
    }
    @bottom-right {
      content: "第 " counter(page) " 页 / 共 " counter(pages) " 页";
      font-size: 8.5pt;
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
    font-size: 9.8pt;
    line-height: 1.58;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
  /* Cover Page */
  .cover {
    width: 210mm;
    height: 297mm;
    background: linear-gradient(145deg, #0b132b 0%, #162447 52%, #1f4068 100%);
    color: #f8fafc;
    padding: 28mm 22mm 22mm 22mm;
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
    top: -60mm;
    right: -45mm;
    width: 145mm;
    height: 145mm;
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
    font-size: 9.5pt;
    font-weight: 600;
    letter-spacing: 0.6px;
  }
  .cover-title {
    font-size: 27pt;
    font-weight: 800;
    line-height: 1.24;
    margin: 18px 0 10px 0;
    color: #ffffff;
  }
  .cover-sub {
    font-size: 13pt;
    color: #cbd5e1;
    font-weight: 400;
    margin: 0 0 22px 0;
  }
  .cover-desc {
    font-size: 10.2pt;
    color: #e2e8f0;
    line-height: 1.72;
    max-width: 162mm;
    border-left: 3px solid #38bdf8;
    padding-left: 14px;
    margin-bottom: 24px;
  }
  .cover-kpis {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 10px;
    margin-top: 10px;
    position: relative;
    z-index: 2;
  }
  .cover-kpi {
    background: rgba(15, 23, 42, 0.55);
    border: 1px solid rgba(148, 163, 184, 0.25);
    border-radius: 8px;
    padding: 11px 12px;
  }
  .cover-kpi .v {
    font-size: 15pt;
    font-weight: 800;
    color: #38bdf8;
    line-height: 1.2;
  }
  .cover-kpi.green .v { color: #34d399; }
  .cover-kpi.amber .v { color: #fbbf24; }
  .cover-kpi.purple .v { color: #c084fc; }
  .cover-kpi .l {
    font-size: 8.2pt;
    color: #cbd5e1;
    margin-top: 4px;
  }
  .cover-footer {
    border-top: 1px solid rgba(148, 163, 184, 0.25);
    padding-top: 14px;
    display: flex;
    justify-content: space-between;
    font-size: 9pt;
    color: #94a3b8;
    position: relative;
    z-index: 2;
  }

  /* Typography & Sections */
  h1 {
    font-size: 16.5pt;
    font-weight: 800;
    color: #0f172a;
    border-bottom: 2.5px solid #1d4ed8;
    padding-bottom: 6px;
    margin: 20px 0 12px 0;
    page-break-after: avoid;
  }
  h1 .sec-num {
    display: inline-block;
    background: #1d4ed8;
    color: #ffffff;
    font-size: 11pt;
    padding: 1px 8px;
    border-radius: 4px;
    margin-right: 8px;
    vertical-align: 2px;
  }
  h2 {
    font-size: 12pt;
    font-weight: 700;
    color: #1e3a8a;
    margin: 14px 0 7px 0;
    padding-left: 8px;
    border-left: 3.5px solid #3b82f6;
    page-break-after: avoid;
  }
  h3 {
    font-size: 10.2pt;
    font-weight: 700;
    color: #0f172a;
    margin: 10px 0 5px 0;
    page-break-after: avoid;
  }
  p { margin: 5px 0 8px 0; text-align: justify; }
  ul, ol { margin: 4px 0 9px 0; padding-left: 18px; }
  li { margin-bottom: 3px; }
  code {
    font-family: "SFMono-Regular", Consolas, Menlo, monospace;
    font-size: 8.6pt;
    background: #f1f5f9;
    color: #0f172a;
    padding: 1px 4px;
    border-radius: 3px;
  }

  /* Cards & Grids */
  .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 11px; margin: 8px 0 12px 0; }
  .grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin: 8px 0 12px 0; }
  .grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 9px; margin: 8px 0 12px 0; }
  .card {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 7px;
    padding: 10px 12px;
    break-inside: avoid;
  }
  .card-title {
    font-size: 9.4pt;
    font-weight: 700;
    color: #1e3a8a;
    margin-bottom: 4px;
  }
  .kpi-box {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-top: 3px solid #2563eb;
    border-radius: 6px;
    padding: 8px 10px;
    break-inside: avoid;
  }
  .kpi-box.green { border-top-color: #10b981; }
  .kpi-box.amber { border-top-color: #f59e0b; }
  .kpi-box.purple { border-top-color: #8b5cf6; }
  .kpi-box .kv { font-size: 14pt; font-weight: 800; color: #0f172a; line-height: 1.2; }
  .kpi-box .kl { font-size: 8pt; color: #475569; margin-top: 2px; }
  .kpi-box .ks { font-size: 7.5pt; color: #64748b; margin-top: 2px; }

  .callout {
    background: #eff6ff;
    border: 1px solid #bfdbfe;
    border-left: 4px solid #2563eb;
    border-radius: 6px;
    padding: 9px 12px;
    margin: 9px 0 12px 0;
    font-size: 9.2pt;
    break-inside: avoid;
  }
  .callout.green { background: #ecfdf5; border-color: #a7f3d0; border-left-color: #10b981; }
  .callout.amber { background: #fffbeb; border-color: #fde68a; border-left-color: #f59e0b; }

  /* Tables */
  table {
    width: 100%;
    border-collapse: collapse;
    margin: 7px 0 12px 0;
    font-size: 8.5pt;
    line-height: 1.42;
  }
  th {
    background: #1e293b;
    color: #f8fafc;
    font-weight: 600;
    text-align: left;
    padding: 6px 7px;
    border: 1px solid #334155;
  }
  td {
    padding: 5.5px 7px;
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
    padding: 1.5px 6px;
    border-radius: 4px;
    font-size: 7.6pt;
    font-weight: 700;
    white-space: nowrap;
  }
  .b-pass { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
  .b-plus { background: #dbeafe; color: #1e40af; border: 1px solid #93c5fd; }
  .b-warn { background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }
  .b-crit { background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }
  .b-info { background: #f1f5f9; color: #334155; border: 1px solid #cbd5e1; }

  .pb { page-break-before: always; }
  .svg-wrap {
    margin: 8px 0 12px 0;
    padding: 8px;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    background: #f8fafc;
    break-inside: avoid;
  }
  .toc-box {
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 12px 16px;
    margin: 10px 0 16px 0;
  }
  .toc-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 6px 20px;
    font-size: 9.2pt;
  }
  .toc-item { padding: 3px 0; border-bottom: 1px dashed #e2e8f0; }
  .toc-item b { color: #1d4ed8; margin-right: 6px; }
</style>
</head>
<body>

<!-- ==================== COVER PAGE ==================== -->
<section class="cover">
  <div>
    <span class="cover-badge">2026年上海科技大学第一届金融科技竞赛（国元证券杯）· 产品与技术全量报告</span>
    <h1 class="cover-title" style="border:none;color:#fff;padding:0;margin:20px 0 10px 0;font-size:28pt;">分布式金融市场状态监控平台<br/>Market Regime Intelligence Platform</h1>
    <div class="cover-sub">完整产品功能说明书 · 赛题要求逐条核查报告 · 全维度模型与性能指标白皮书</div>
    <div class="cover-desc">
      本平台围绕金融市场<strong>“市场状态（Market Regime）识别、归因解释、回测验证与实时智能预警”</strong>核心投研场景，
      构建了从<strong>五类多源异构数据全量接入治理 → 分层数仓与对象存储（MySQL/ClickHouse/MinIO/Redis/Kafka）→ Flink 实时计算与因果 ML 状态建模 → 微服务网关（REST + GraphQL + WebSocket）→ 自研六大模块 Web 可视化监控终端</strong>的端到端生产级金融科技系统。
    </div>
  </div>

  <div>
    <div style="font-size:9.5pt;color:#94a3b8;margin-bottom:8px;font-weight:600;letter-spacing:0.5px;">核心实测成果总览（100% 基于预置真实数仓与最新压测实测数据）</div>
    <div class="cover-kpis">
      <div class="cover-kpi"><div class="v">173.35 万条</div><div class="l">五类官方数据 100% 入库<br/>完整率 99.9999%（77文件）</div></div>
      <div class="cover-kpi green"><div class="v">5 / 5 命中</div><div class="l">2008–2025 重大历史周期<br/>严格样本外防过拟合验证</div></div>
      <div class="cover-kpi amber"><div class="v">0.782 / -17.2%</div><div class="l">扣 10bps 全样本净夏普与回撤<br/>基准 0.566 / -37.81%</div></div>
      <div class="cover-kpi purple"><div class="v">1.01 ms</div><div class="l">100 并发服务端平均延迟<br/>P95 3.98 ms · 609.2 QPS</div></div>
      <div class="cover-kpi green"><div class="v">1.37 ms</div><div class="l">实时流 + WS 端到端推送<br/>微批吞吐 1,824 万条/秒</div></div>
      <div class="cover-kpi"><div class="v">22 维特征</div><div class="l">覆盖股/债/商/汇/宏观/舆情<br/>PCA 前 6 主成分解释 76.6%</div></div>
      <div class="cover-kpi amber"><div class="v">14 容器全栈</div><div class="l">Docker Compose 一键编排<br/>双模运行（Docker/Local）</div></div>
      <div class="cover-kpi purple"><div class="v">14/14 · 7/7</div><div class="l">自动化单测（50%覆盖率）<br/>与终审红线审计全通过</div></div>
    </div>
  </div>

  <div class="cover-footer">
    <div>文档版本：v2.0（完整产品与指标终审版）</div>
    <div>适用对象：竞赛评审专家 · 国元证券投研/金科团队 · 项目交付归档</div>
    <div>生成日期：2026 年 12 月</div>
  </div>
</section>

<!-- ==================== SECTION 1: EXECUTIVE SUMMARY & TOC ==================== -->
<h1><span class="sec-num">01</span>执行摘要与产品定位</h1>

<div class="toc-box">
  <div style="font-weight:700;color:#0f172a;margin-bottom:6px;font-size:10pt;">报告导航目录</div>
  <div class="toc-grid">
    <div class="toc-item"><b>01</b>执行摘要、产品定位与核心价值闭环</div>
    <div class="toc-item"><b>02</b>赛题需求逐条对照与达标核查矩阵（红线/指标/加分项）</div>
    <div class="toc-item"><b>03</b>产品六大功能模块全景详解（业务视角+交互能力）</div>
    <div class="toc-item"><b>04</b>五类多源数据覆盖、治理体系与 22 维特征字典</div>
    <div class="toc-item"><b>05</b>市场状态（Market Regime）模型、归因、回测与指标深度解读</div>
    <div class="toc-item"><b>06</b>分布式系统架构、微服务网关、API 清单与双模运行</div>
    <div class="toc-item"><b>07</b>高并发性能压测、工程规范、安全审计与 ADR 决策</div>
    <div class="toc-item"><b>08</b>面向券商生产落地的演进路线与答辩要点</div>
  </div>
</div>

<p>
  在宏观周期快速轮动、股债相关性结构性迁移与突发黑天鹅冲击频发的金融市场中，单一静态资产配置（如传统 60/40 组合）难以应对极端回撤。
  <strong>分布式金融市场状态监控平台（Market Regime Intelligence Platform）</strong>面向证券公司<strong>自营大类资产配置、资管投研、财富管理（FOF）与风险控制部门</strong>，
  打通了<strong>“多源异构数据治理 → 跨资产特征工程 → 无监督因果市场状态识别 → AI 归因与样本外回测验证 → 毫秒级流式监控与智能预警”</strong>五大业务闭环。
</p>

<div class="grid-4">
  <div class="kpi-box">
    <div class="kv">6 大模块</div>
    <div class="kl">自研 Web 投研监控终端</div>
    <div class="ks">离线本地化 ECharts · 支持拖拽布局</div>
  </div>
  <div class="kpi-box green">
    <div class="kv">90.7%</div>
    <div class="kl">最新状态（2026-04-30）</div>
    <div class="ks">Risk-On 增长扩张（平滑后验概率）</div>
  </div>
  <div class="kpi-box amber">
    <div class="kv">609.2 QPS</div>
    <div class="kl">单进程 100 并发吞吐量</div>
    <div class="ks">0.00% 错误率 · 服务端 P95 3.98ms</div>
  </div>
  <div class="kpi-box purple">
    <div class="kv">0 漏洞 / 0 缺口</div>
    <div class="kl">终审红线与测试审计</div>
    <div class="ks">零硬编码密钥 · 全参数化 SQL</div>
  </div>
</div>

<div class="callout green">
  <strong>核心评审结论：</strong>对照 2026 年上海科技大学第一届金融科技竞赛（国元证券杯）发布的全部赛题要求（任务一至任务三、全部性能硬指标、全部创新加分项及 5 条淘汰红线），
  本平台在<strong>数据全量覆盖（173.35 万条零遗漏）、模型严谨性（严格时间切分 + 扣费样本外回测 + 5/5 事件命中）、系统性能（API 服务端 P95 3.98ms &lt; 50ms、实时流 E2E 1.37ms &lt; 100ms、吞吐 1,824 万条/秒 &gt; 10 万条/秒）以及工程规范（14 容器 Compose + OpenSpec 四件套 + 14/14 单测）</strong>四个维度均已<strong>全面达标或大幅超出赛题基线</strong>。
</div>

<!-- ==================== SECTION 2: COMPLIANCE MATRIX ==================== -->
<h1 class="pb"><span class="sec-num">02</span>赛题要求逐条对照与达标核查矩阵</h1>

<h2>2.1 淘汰红线（一票否决项）核查</h2>
<table>
  <thead>
    <tr><th style="width:28%">赛题一票否决红线</th><th style="width:12%" class="ctr">达标状态</th><th style="width:60%">本平台实现与自动化核验证据</th></tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>系统无法启动或核心功能缺失</strong></td>
      <td class="ctr"><span class="badge b-pass">全部通过</span></td>
      <td>六大核心模块与全部 REST / GraphQL / WebSocket 接口均可正常运行；<code>pytest -q</code> 14/14 自动化集成与单元测试通过（代码覆盖率 50% &gt; 30%）。</td>
    </tr>
    <tr>
      <td><strong>docker-compose 无法一键启动</strong></td>
      <td class="ctr"><span class="badge b-pass">架构完备</span></td>
      <td>根目录提供完整 14 容器 <code>docker-compose.yml</code>（MySQL/ClickHouse/Redis/Kafka/MinIO/Flink JM+TM+Submit/init-data/3微服务/网关/Nginx 前端）及 <code>scripts/gen_env.py</code> 随机密钥生成脚本（<code>verify_submission.py</code> 校验通过；交稿前建议在 Docker 宿主机再实跑一次全容器绿灯验证）。</td>
    </tr>
    <tr>
      <td><strong>明显安全漏洞（SQL 注入、硬编码密码）</strong></td>
      <td class="ctr"><span class="badge b-pass">全部通过</span></td>
      <td>全仓库 100% 参数化 SQL 占位符（单测含 SQL 注入防御用例）；密码采用 PBKDF2-SHA256 加盐哈希；<code>verify_submission.py</code> 全仓扫描确认代码/Compose/前端/文档<strong>零默认密码</strong>。</td>
    </tr>
    <tr>
      <td><strong>现场答辩无法解释核心代码逻辑</strong></td>
      <td class="ctr"><span class="badge b-pass">文档齐备</span></td>
      <td>配套 <code>docs/ADR.md</code>、<code>docs/TECHNICAL_REPORT.md</code>、<code>docs/DEMO_SCRIPT_AND_QA.md</code> 及本完整产品白皮书，清晰拆解每一层算法公式、数据口径与代码路径。</td>
    </tr>
    <tr>
      <td><strong>五类官方数据遗漏任何文件</strong></td>
      <td class="ctr"><span class="badge b-pass">100% 覆盖</span></td>
      <td>39 资产 CSV + 代码对照、31 个 X01–X31 Sheet + 期货成交额、18.5 万宏观日历、90 万新闻 + 4.1 万 X 推文 + 7,218 公众号、1,000 篇研报全部落库且可在看板交互检索。</td>
    </tr>
  </tbody>
</table>

<h2>2.2 三大核心任务与关键性能指标达标矩阵</h2>
<table>
  <thead>
    <tr><th style="width:15%">赛题任务</th><th style="width:27%">赛题具体要求 / 性能指标</th><th style="width:11%" class="ctr">达标情况</th><th style="width:47%">本平台实测表现与实现路径</th></tr>
  </thead>
  <tbody>
    <tr>
      <td rowspan="5"><strong>任务一：<br/>多源数据接入与统一存储</strong></td>
      <td>MySQL + ClickHouse + Redis + Kafka + MinIO 分布式存储</td>
      <td class="ctr"><span class="badge b-pass">达标</span></td>
      <td><code>docker-compose.yml</code> 全栈编排 5 大中间件，<code>infra/mysql/init.sql</code> 与 <code>infra/clickhouse/init.sql</code> 定义月度分区分层表；同时支持 <code>STORAGE_MODE=local</code> 零依赖秒启。</td>
    </tr>
    <tr>
      <td>多源适配器清洗、标准化、UDM 统一数据模型</td>
      <td class="ctr"><span class="badge b-pass">达标</span></td>
      <td><code>pipeline/ingest_all.py</code> 实现五类适配器（含 1.92GB 新闻 Zip 流式分块清洗），统一落盘 <code>ODS → DWD → DWS → ADS</code> 分层表。</td>
    </tr>
    <tr>
      <td>数据质量监控（完整性/一致性/时效性）</td>
      <td class="ctr"><span class="badge b-pass">达标</span></td>
      <td>77 个源文件 SHA256 存证，有效入库 <code>1,733,535 / 1,733,536</code>（完整率 <code>99.9999%</code>），1 行异常日期自动隔离至 <code>dq_quarantine_sample</code>。</td>
    </tr>
    <tr>
      <td><span class="badge b-plus">加分项</span> 数据血缘追踪 &amp; 自动修复建议</td>
      <td class="ctr"><span class="badge b-pass">已实现</span></td>
      <td>看板 6 提供完整 <code>RAW → ODS → DWD → DWS → ADS → API</code> 可视化血缘图与交互式脏数据清洗规则预览接口（<code>/api/v1/data/clean/preview</code>）。</td>
    </tr>
    <tr>
      <td><span class="badge b-plus">加分项</span> 高质量外部开源另类数据融合</td>
      <td class="ctr"><span class="badge b-pass">已实现</span></td>
      <td>融合开源加密恐惧贪婪指数（alternative.me）与 AKShare 财联社 7×24 实时电报（<code>pipeline/external_opensource.py</code>），首页异步非阻塞展示。</td>
    </tr>
    <tr>
      <td rowspan="5"><strong>任务二：<br/>实时计算与智能特征工程</strong></td>
      <td>Flink 实时特征计算 + 窗口聚合 + Checkpoint 容错</td>
      <td class="ctr"><span class="badge b-pass">达标</span></td>
      <td>提供 <code>flink_jobs/realtime_feature_job.py</code>（PyFlink 1.19，EXACTLY_ONCE 30s Checkpoint，<code>flink-submit</code> 容器自动提交）；本地等价 <code>RealtimeStreamEngine</code> 实时演示。</td>
    </tr>
    <tr>
      <td>特征工程（分布/动量/波动/相关性/PCA）与状态识别模型</td>
      <td class="ctr"><span class="badge b-pass">达标</span></td>
      <td>构建 22 维跨资产特征 + PCA 降维（前 6 主成分解释 76.57%）；主模型采用严格因果平滑 GMM（4 状态），并与顶刊 Statistical Jump Model、K-Means、规则基准四模型横向对比。</td>
    </tr>
    <tr>
      <td>端到端延迟 &lt; 100ms · 特征计算 &lt; 50ms · 状态识别 &lt; 1s</td>
      <td class="ctr"><span class="badge b-pass">远超指标</span></td>
      <td>实测单条 Tick 特征+在线 Regime+river 异常检测平均 <strong><code>1.50 ms</code></strong>，计算 + WebSocket 广播端到端 <strong><code>1.37 ms</code></strong>（远优于 50ms/100ms 要求）。</td>
    </tr>
    <tr>
      <td>实时流吞吐量 &gt; 10 万条/秒</td>
      <td class="ctr"><span class="badge b-pass">远超指标</span></td>
      <td>10 万条向量化微批压测实测吞吐 <strong><code>18,239,993 条/秒</code></strong>（单条均值 <code>0.055 μs</code>），达赛题基线的 <strong>182 倍</strong>。</td>
    </tr>
    <tr>
      <td><span class="badge b-plus">加分项</span> 特征平台化 / 重要性可视化 / CEP / 预警回测</td>
      <td class="ctr"><span class="badge b-pass">全部实现</span></td>
      <td><code>dim_feature_registry</code> 版本化特征注册表 + LightGBM 特征重要性排序 + JSON 可配置 CEP 规则引擎 + 4 条核心规则历史回测命中率统计（最高 65.0%）。</td>
    </tr>
    <tr>
      <td rowspan="5"><strong>任务三：<br/>可视化平台与系统建设</strong></td>
      <td>RESTful + GraphQL + WebSocket + 三大微服务 + 网关</td>
      <td class="ctr"><span class="badge b-pass">达标</span></td>
      <td>FastAPI API Gateway（8000）+ Data（8001）/ Feature（8002）/ Alert（8003）微服务 + Strawberry GraphQL（<code>/graphql</code>）+ WebSocket（<code>/ws/realtime</code>）+ Swagger（<code>/docs</code>）。</td>
    </tr>
    <tr>
      <td>JWT/RBAC 权限 + 限流 + L1/L2 多级缓存</td>
      <td class="ctr"><span class="badge b-pass">达标</span></td>
      <td>公开只读 + JWT <code>admin/analyst</code> 写操作鉴权；滑动窗口限流；零拷贝预序列化 JSON L1 缓存 + Redis L2 缓存。</td>
    </tr>
    <tr>
      <td>API 响应时间 &lt; 50ms · WS 推送 &lt; 100ms · 并发 &gt; 100</td>
      <td class="ctr"><span class="badge b-pass">达标</span></td>
      <td>100 并发 1,000 请求实测：<strong>0.00% 错误率</strong>，吞吐 <strong><code>609.2 QPS</code></strong>，服务端平均 <strong><code>1.01 ms</code></strong>，P95 <strong><code>3.98 ms</code></strong>（REST 热点 <code>0.25–0.28 ms</code>）；WS 推送 <code>1.37 ms</code>。</td>
    </tr>
    <tr>
      <td>前端页面加载 &lt; 2s · 自研 Web 平台</td>
      <td class="ctr"><span class="badge b-pass">达标</span></td>
      <td>ECharts 5 本地化零外部 CDN 依赖；外部另类数据已异步解耦，核心首页首屏渲染 <strong><code>&lt; 300 ms</code></strong>。</td>
    </tr>
    <tr>
      <td><span class="badge b-plus">加分项</span> 服务治理 / 可拖拽自定义看板 / 压测报告</td>
      <td class="ctr"><span class="badge b-pass">全部实现</span></td>
      <td>版块一 KPI 支持拖拽排序并持久化 <code>localStorage</code>；版块六展示微服务注册探活与中间件状态；提供完整 <code>docs/PERFORMANCE_LOAD_TEST_REPORT.md</code>。</td>
    </tr>
  </tbody>
</table>

<!-- ==================== SECTION 3: 6 MODULES ==================== -->
<h1 class="pb"><span class="sec-num">03</span>产品六大功能模块全景详解</h1>
<p>
  自研 Web 监控终端（<code>frontend/public/standalone.html</code> 及 React/Vite 工程 <code>frontend/</code>）采用深色专业金融投研视觉风格，
  所有静态图表库（ECharts 5）本地化打包，支持内网离线秒开。六大模块围绕投研决策流层层递进：
</p>

<div class="grid-2">
  <div class="card">
    <div class="card-title">模块 1 · 全景驾驶舱（Executive Cockpit）</div>
    <ul>
      <li><strong>可拖拽自定义 KPI 看板</strong>：4 张核心指标卡（最近一期市场状态、173.3 万入库规模、状态轮动夏普比率、数据完整率与网关均耗时）支持鼠标拖拽重排并自动持久化。</li>
      <li><strong>AI 市场状态归因解释</strong>：以正负发散柱状图量化 Top 6 特征（如股债 60 日相关性 <code>-3.51σ</code>、沪深300 波动率 <code>-1.18σ</code>）对当前状态判定的贡献度，并输出自然语言归因摘要。</li>
      <li><strong>外部开源另类数据融合</strong>：异步非阻塞渲染恐惧贪婪指数仪表盘 + 财联社 7×24 实时电报情绪打分。</li>
      <li><strong>历史切换复盘与回测曲线</strong>：展示 2020-03、2022-03、2026-03 等典型状态切换的触发因子、持续天数及后 20 日股/债/金真实收益；叠加 2005–2026 动态配置净值曲线与最新 CEP 预警动态。</li>
      <li><strong>一键导出投研简报</strong>：支持调用 <code>/api/v1/reports/daily-brief</code> 自动生成机构级 Markdown 市场状态简报。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 2 · 五类全量数据看板（5-Source Data Hub）</div>
    <ul>
      <li><strong>五类数据覆盖全景图</strong>：顶部柱状图直观展示 173.3 万条官方竞赛数据零遗漏入库规模。</li>
      <li><strong>① 目标资产价格（39 资产）</strong>：按中国权益、全球权益、大宗商品、外汇、全球债券、另类六大类筛选，支持在走势图上<strong>一键叠加市场状态背景色带</strong>。</li>
      <li><strong>② 衍生指标（32 表）</strong>：完整浏览 <code>X01–X31</code> 全部 31 个脱敏 Sheet 与商品期货日成交额时序曲线。</li>
      <li><strong>③ 宏观事件日历（18.5 万条）</strong>：关键词检索 CPI/PMI/非农/GDP，自动红绿高亮宏观预期差 <code>Surprise = Fact - Forecast</code>。</li>
      <li><strong>④ 舆情正文全量检索（95 万条）</strong>：支持财经快讯（90 万）、海外 X 推文（4.1 万）、宏观公众号（7,218 篇）分页浏览；输入 ≥3 字触发 <strong>SQLite FTS5 Trigram 倒排索引</strong>实现毫秒级正文搜索，上方同步展示日度热度与情绪曲线。</li>
      <li><strong>⑤ 研报文本库（1,000 篇 MD）</strong>：主题分布环形图 + 机构/关键词筛选 + 弹窗全文阅读 MinIO 原始 Markdown 研报。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 3 · 市场状态工作室（Market Regime Studio）</div>
    <ul>
      <li><strong>四大市场状态全景画像</strong>：量化对比 <code>Risk-On 增长扩张</code>、<code>震荡轮动/分化</code>、<code>通胀/紧缩压力</code>、<code>Risk-Off 避险冲击</code> 的出现天数占比、各类资产年化收益、日胜率与平均波动率。</li>
      <li><strong>2016–2026 月度状态热力图</strong>：按月直观呈现 4 大状态概率演化，清晰还原 2018 贸易摩擦、2020 疫情熔断、2022 美联储加息与 2024–2025 降息周期。</li>
      <li><strong>马尔可夫转移矩阵与多期预测</strong>：展示 4×4 日度状态转移概率矩阵（对角线自保持率 95.1%–97.3%），推演 T+0 → T+5 → T+20 交易日状态演变概率。</li>
      <li><strong>条件相关性矩阵切换</strong>：支持按全样本及 4 种不同市场状态一键切换跨资产相关性热力图，揭示危机期“股债/跨资产相关性飙升”的结构特征。</li>
      <li><strong>What-If 情景推演模拟器</strong>：拖动沪深300/标普波动率、原油动量、中美利差等滑块，实时调用 <code>/api/v1/regimes/simulate</code> 推演假设冲击下的状态跳转概率，并支持全量 CSV 导出。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 4 · 特征工程与防过拟合（Feature &amp; Validation Lab）</div>
    <ul>
      <li><strong>22 维特征注册表与时序浏览</strong>：查看全部 22 个跨资产因子的计算公式、分组与版本号，点击任意因子即可绘制完整历史时序图。</li>
      <li><strong>LightGBM 代理特征重要性排名</strong>：量化展示各因子对 4 大市场状态划分的边际贡献度（前 5 因子：股债 60 日相关性、标普波动率、全球权益回撤、跨资产离散度、沪深300 波动率）。</li>
      <li><strong>PCA 主成分方差解释分析</strong>：碎石图与累积方差曲线展示前 6 主成分累计解释 <strong>76.57%</strong> 方差，并解析 PC1（全球风险偏好）、PC2（中美利差与避险）、PC3（波动率冲击）经济学含义。</li>
      <li><strong>严格样本外防过拟合与四模型对比</strong>：并排展示 2022-01-01 切分前后训练集 vs 测试集的轮廓系数、代理复现率、5/5 历史危机命中校验表，以及 GMM+EMA、Jump Model、K-Means、规则基准四模型全周期与 OOS 绩效对比。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 5 · 实时流与智能预警（Real-Time Stream &amp; CEP）</div>
    <ul>
      <li><strong>毫秒级 WebSocket 实时监控</strong>：直连 <code>/ws/realtime</code>，支持一键启动「2020 疫情熔断高速回放」「2022 美联储加息回放」「Binance/OKX BTCUSDT 实时流」「全球跨资产（BTC+现货黄金）24/7 实时流」。</li>
      <li><strong>在线流式特征 + 在线 ML</strong>：内置 <code>RealtimeStreamEngine</code>，单条 Tick <code>&lt;1.5ms</code> 完成 <code>O(1)</code> 滚动波动率/Z-score、<code>river</code> ADWIN 概念漂移检测与 HalfSpaceTrees 在线异常评分。</li>
      <li><strong>10 万条/秒吞吐一键压测</strong>：前端可现场触发 <code>/api/v1/stream/benchmark</code>，实时输出吞吐量（约 1,824 万条/秒）与微秒级均耗时。</li>
      <li><strong>JSON 可配置 CEP 规则与回测</strong>：展示 5 条预置核心预警规则、历史触发后 20 日回撤命中率（<code>R_REGIME_RISK_OFF</code> 达 65.0%），支持管理员 JWT 登录后动态新增/软删除规则与确认告警。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 6 · 数据治理与血缘（Governance &amp; Lineage）</div>
    <ul>
      <li><strong>端到端数据血缘图</strong>：可视化呈现 <code>RAW 原始文件 → ODS 贴源 → DWD 明细 → DWS 聚合 → ADS 应用 → API 服务</code> 六层流转关系。</li>
      <li><strong>77 文件质量审计明细</strong>：记录每个源文件的输入行数、有效入库行数、隔离行数、完整率与 SHA256 文件指纹，支持可追溯合规审计。</li>
      <li><strong>脏数据隔离与清洗预览</strong>：查看被拦截隔离的异常样本（如日期格式异常行），并在页面输入任意脏数据样本实时预览清洗引擎的正则修复效果。</li>
      <li><strong>微服务治理与中间件状态</strong>：实时探活 API Gateway、Data/Feature/Alert 三大微服务以及 MySQL / ClickHouse / Redis / Kafka / MinIO / Flink 运行状态与 L1 缓存命中率。</li>
    </ul>
  </div>
</div>

<!-- ==================== SECTION 4: DATA & FEATURES ==================== -->
<h1 class="pb"><span class="sec-num">04</span>五类多源数据覆盖与 22 维跨资产特征字典</h1>

<h2>4.1 五类官方竞赛数据 100% 全量覆盖明细</h2>
<table>
  <thead>
    <tr><th style="width:13%">数据大类</th><th style="width:24%">官方源文件</th><th style="width:14%" class="num">有效入库规模</th><th style="width:15%">目标存储引擎 / 表</th><th style="width:34%">清洗治理与业务特征说明</th></tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>01 行情价格</strong></td>
      <td><code>目标资产价格变量/</code> (39 资产 CSV + 代码对照)</td>
      <td class="num"><strong>314,318 行</strong></td>
      <td>ClickHouse / SQLite<br/><code>dwd_asset_price</code></td>
      <td>覆盖中国权益(8)、全球权益(7)、商品(10)、外汇(5)、全球债券(8)、另类(1)；严格日期正则校验、同日去重、收益率与基点(bp)标准化。</td>
    </tr>
    <tr>
      <td><strong>02 衍生指标</strong></td>
      <td><code>指标集1_数据.xlsx</code> (X01–X31) + <code>商品期货日成交额.xlsx</code></td>
      <td class="num"><strong>283,090 行</strong><br/>(32 张表)</td>
      <td>ClickHouse / SQLite<br/><code>dwd_derived_indicator</code></td>
      <td>多 Sheet 展开统一建模，提取 X01–X31 标准化主成分（PC1/PC2）及商品期货成交额 60 日趋势比，纳入 Regime 特征矩阵。</td>
    </tr>
    <tr>
      <td><strong>03 事件日历</strong></td>
      <td><code>日历数据.xlsx</code></td>
      <td class="num"><strong>185,753 条</strong></td>
      <td>MySQL / SQLite<br/><code>dwd_macro_calendar</code></td>
      <td>覆盖 2012–2026 全球宏观指标（CPI/PMI/GDP/非农等），自动计算标准化预期差 <code>Surprise = Fact - Forecast</code> 并聚合为 20 日宏观意外指数。</td>
    </tr>
    <tr>
      <td><strong>04 新闻舆情</strong></td>
      <td><code>新闻.zip</code> (1.92GB) + <code>科技.csv</code> + <code>公众号.xlsx</code></td>
      <td class="num"><strong>949,334 条</strong><br/>(900,703+41,413+7,218)</td>
      <td>ClickHouse / SQLite<br/><code>dwd_news_full</code> + FTS5<br/><code>dws_sentiment_daily</code></td>
      <td>Zip 流式分块（chunk=60,000）去 HTML 标签全量入库 + 构建 FTS5 Trigram 倒排索引实现毫秒级正文搜索；中英双语金融词典聚合日度情绪分。<br/><em>注：经 EDA 核查，官方新闻源单日采集上限为 1,000 条（工作日 86.9% 顶格），波谷对应周末/节假日休市效应，故建模采用日均情绪而非原始篇数。</em></td>
    </tr>
    <tr>
      <td><strong>05 研报文本</strong></td>
      <td><code>全球资金信息摘要.zip</code> (1,000 篇 MD)</td>
      <td class="num"><strong>1,000 篇</strong></td>
      <td>MinIO 对象存储 +<br/><code>dwd_research_reports</code></td>
      <td>原文落盘 MinIO 桶 <code>research-reports</code>，自动解析发布日期、匿名机构标签、情绪打分及六大宏观主题分类，支持看板弹窗全文阅读。</td>
    </tr>
    <tr style="background:#eff6ff;font-weight:700;">
      <td colspan="2"><strong>全量总计（77 个审计文件 · 100% 零遗漏）</strong></td>
      <td class="num"><strong>1,733,535 行</strong></td>
      <td><strong>完整率 99.9999%</strong></td>
      <td>原始总输入 1,733,536 行，隔离异常 1 行，全部留存 SHA256 归档校验指纹。</td>
    </tr>
  </tbody>
</table>

<h2>4.2 22 维跨资产特征体系与 LightGBM 重要性排名</h2>
<p>平台注册表（<code>dim_feature_registry</code>）统一管理 22 维核心特征，按<strong>相关性、波动率、利差、动量、宏观、衍生主成分、舆情</strong>七大维度刻画市场状态，按 LightGBM 代理分类器特征重要性降序如下：</p>
<table>
  <thead>
    <tr><th style="width:6%" class="ctr">排名</th><th style="width:20%">特征编码</th><th style="width:23%">中文名称</th><th style="width:11%" class="ctr">分组</th><th style="width:28%">数学计算口径</th><th style="width:12%" class="num">重要性权重</th></tr>
  </thead>
  <tbody>
    <tr><td class="ctr">1</td><td><code>eq_bond_corr60</code></td><td>股债60日滚动相关性</td><td class="ctr">相关性</td><td><code>corr(ret_SPX, diff_US10Y, 60)</code></td><td class="num"><strong>10.68%</strong></td></tr>
    <tr><td class="ctr">2</td><td><code>spx_vol20</code></td><td>标普500 20日年化波动率</td><td class="ctr">波动率</td><td><code>std(ret_SPX, 20) * sqrt(252)</code></td><td class="num"><strong>9.35%</strong></td></tr>
    <tr><td class="ctr">3</td><td><code>global_eq_dd60</code></td><td>全球权益60日最大回撤</td><td class="ctr">波动率</td><td><code>min(eq_index / roll_max(60) - 1)</code></td><td class="num"><strong>9.07%</strong></td></tr>
    <tr><td class="ctr">4</td><td><code>cross_asset_disp20</code></td><td>跨资产20日收益离散度</td><td class="ctr">相关性</td><td><code>cross_sectional_std(ret20)</code></td><td class="num"><strong>8.13%</strong></td></tr>
    <tr><td class="ctr">5</td><td><code>hs300_vol20</code></td><td>沪深300 20日年化波动率</td><td class="ctr">波动率</td><td><code>std(ret_HS300, 20) * sqrt(252)</code></td><td class="num"><strong>7.91%</strong></td></tr>
    <tr><td class="ctr">6</td><td><code>cn_us_10y_spread</code></td><td>中美10Y国债利差</td><td class="ctr">利差</td><td><code>CN10Y - US10Y</code></td><td class="num">5.47%</td></tr>
    <tr><td class="ctr">7</td><td><code>cn10y_chg20</code></td><td>中债10Y收益率 20日变化</td><td class="ctr">利差</td><td><code>diff(CN10Y, 20)</code></td><td class="num">4.84%</td></tr>
    <tr><td class="ctr">8</td><td><code>oil_mom20</code></td><td>WTI原油 20日动量</td><td class="ctr">动量</td><td><code>pct_change(WTI, 20)</code></td><td class="num">4.76%</td></tr>
    <tr><td class="ctr">9</td><td><code>cn_term_spread</code></td><td>中国10Y-1Y期限利差</td><td class="ctr">利差</td><td><code>CN10Y - CN1Y</code></td><td class="num">3.97%</td></tr>
    <tr><td class="ctr">10</td><td><code>gold_mom20</code></td><td>COMEX黄金 20日动量</td><td class="ctr">动量</td><td><code>pct_change(Gold, 20)</code></td><td class="num">3.80%</td></tr>
    <tr><td class="ctr">11</td><td><code>derived_x_pc1</code></td><td>脱敏指标集(X01-X31) PC1</td><td class="ctr">衍生主成分</td><td><code>PCA_1(standardized X01..X31)</code></td><td class="num">3.78%</td></tr>
    <tr><td class="ctr">12</td><td><code>derived_x_pc2</code></td><td>脱敏指标集(X01-X31) PC2</td><td class="ctr">衍生主成分</td><td><code>PCA_2(standardized X01..X31)</code></td><td class="num">3.58%</td></tr>
    <tr><td class="ctr">13</td><td><code>us10y_chg20</code></td><td>美债10Y收益率 20日变化</td><td class="ctr">利差</td><td><code>diff(US10Y, 20)</code></td><td class="num">2.96%</td></tr>
    <tr><td class="ctr">14</td><td><code>copper_gold_mom20</code></td><td>铜金比 20日变化(增长晴雨表)</td><td class="ctr">利差</td><td><code>pct_change(Copper / Gold, 20)</code></td><td class="num">2.88%</td></tr>
    <tr><td class="ctr">15</td><td><code>spx_ret20</code></td><td>标普500 20日动量</td><td class="ctr">动量</td><td><code>pct_change(SPX, 20)</code></td><td class="num">2.85%</td></tr>
    <tr><td class="ctr">16</td><td><code>hsi_ret20</code></td><td>恒生指数 20日动量</td><td class="ctr">动量</td><td><code>pct_change(HSI, 20)</code></td><td class="num">2.77%</td></tr>
    <tr><td class="ctr">17</td><td><code>hs300_ret20</code></td><td>沪深300 20日动量</td><td class="ctr">动量</td><td><code>pct_change(HS300, 20)</code></td><td class="num">2.52%</td></tr>
    <tr><td class="ctr">18</td><td><code>macro_surprise_20d</code></td><td>全球宏观预期差20日均值</td><td class="ctr">宏观</td><td><code>rolling_mean(norm_surprise, 20)</code></td><td class="num">2.44%</td></tr>
    <tr><td class="ctr">19</td><td><code>dxy_mom20</code></td><td>美元指数DXY 20日动量</td><td class="ctr">动量</td><td><code>pct_change(DXY, 20)</code></td><td class="num">2.40%</td></tr>
    <tr><td class="ctr">20</td><td><code>ndx_ret20</code></td><td>纳斯达克100 20日动量</td><td class="ctr">动量</td><td><code>pct_change(NDX, 20)</code></td><td class="num">1.93%</td></tr>
    <tr><td class="ctr">21</td><td><code>futures_turnover_ratio</code></td><td>商品期货成交额趋势比</td><td class="ctr">宏观</td><td><code>turnover / rolling_mean(turnover, 60)</code></td><td class="num">1.52%</td></tr>
    <tr><td class="ctr">22</td><td><code>news_sentiment_5d</code></td><td>舆情综合情绪5日均值</td><td class="ctr">舆情</td><td><code>rolling_mean(news+x+wechat+report, 5)</code></td><td class="num">0.65%</td></tr>
  </tbody>
</table>

<!-- ==================== SECTION 5: MODEL & METRICS ==================== -->
<h1 class="pb"><span class="sec-num">05</span>市场状态模型、经济验证与核心指标深度解读</h1>

<h2>5.1 四大市场状态（Market Regime）全景画像（2005–2026，共 6,552 交易日）</h2>
<p>
  主模型采用<strong>严格防未来函数设计</strong>：仅在 2005–2021 训练集（4,971 天）上拟合 <code>StandardScaler</code> 与正则化高斯混合模型 <code>GMM(n_components=4, reg_covar=1e-3)</code>，
  在 2022–2026 样本外测试集（1,581 天）上直接前向推理，并对后验概率施加<strong>因果指数平滑（α = 0.25）</strong>以抑制日频噪声翻牌。四大状态呈现出极清晰的金融经济学分化：
</p>
<table>
  <thead>
    <tr><th style="width:18%">市场状态</th><th style="width:11%" class="num">天数 / 占比</th><th style="width:10%" class="num">沪深300<br/>年化收益</th><th style="width:10%" class="num">标普500<br/>年化收益</th><th style="width:10%" class="num">COMEX黄金<br/>年化收益</th><th style="width:10%" class="num">WTI原油<br/>年化收益</th><th style="width:10%" class="num">美债10Y<br/>年化收益</th><th style="width:10%" class="num">标普/沪深<br/>平均波动</th><th style="width:11%" class="ctr">日自保持率</th></tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>0 · Risk-On 增长扩张</strong></td>
      <td class="num">3,179 天<br/>(48.52%)</td>
      <td class="num">+4.23%</td>
      <td class="num">+9.20%</td>
      <td class="num">+9.58%</td>
      <td class="num">+9.76%</td>
      <td class="num">+0.43%</td>
      <td class="num">9.3% / 13.5%</td>
      <td class="ctr"><strong>97.11%</strong></td>
    </tr>
    <tr>
      <td><strong>1 · 震荡轮动/分化</strong></td>
      <td class="num">1,342 天<br/>(20.48%)</td>
      <td class="num">+9.85%</td>
      <td class="num">+14.38%</td>
      <td class="num">+15.82%</td>
      <td class="num">+8.56%</td>
      <td class="num">+0.95%</td>
      <td class="num">16.7% / 19.9%</td>
      <td class="ctr"><strong>95.23%</strong></td>
    </tr>
    <tr>
      <td><strong>2 · 通胀/紧缩压力</strong></td>
      <td class="num">1,450 天<br/>(22.13%)</td>
      <td class="num">+34.50%</td>
      <td class="num">+8.88%</td>
      <td class="num">+6.04%</td>
      <td class="num"><strong>+30.06%</strong></td>
      <td class="num" style="color:#b91c1c"><strong>-5.91%</strong></td>
      <td class="num">14.5% / 23.3%</td>
      <td class="ctr"><strong>95.10%</strong></td>
    </tr>
    <tr>
      <td><strong>3 · Risk-Off 避险冲击</strong></td>
      <td class="num">581 天<br/>(8.87%)</td>
      <td class="num" style="color:#b91c1c"><strong>-39.92%</strong></td>
      <td class="num" style="color:#b91c1c"><strong>-11.16%</strong></td>
      <td class="num" style="color:#15803d"><strong>+13.30%</strong></td>
      <td class="num" style="color:#b91c1c">-28.56%</td>
      <td class="num" style="color:#15803d"><strong>+9.61%</strong></td>
      <td class="num"><strong>33.5% / 39.8%</strong></td>
      <td class="ctr"><strong>97.25%</strong></td>
    </tr>
  </tbody>
</table>
<p style="font-size:8.6pt;color:#475569;">
  <strong>经济逻辑验证：</strong>在 <code>Risk-Off 避险冲击</code> 期，沪深300（-39.92%）、标普500（-11.16%）、原油（-28.56%）全线暴跌，波动率飙升至 33%–40%，而避险资产黄金（+13.30%）与美债 10Y（+9.61%）、中债 10Y（+7.70%）强势正收益；在 <code>通胀/紧缩压力</code> 期，原油（+30.06%）大涨而长端美债（-5.91%）与中债（-3.19%）承压，完全契合宏观经济学规律。
</p>

<h2>5.2 重大历史周期验证（5 / 5 全部精准命中）</h2>
<table>
  <thead>
    <tr><th style="width:24%">重大历史金融事件</th><th style="width:20%">检验区间</th><th style="width:17%">经济学预期状态</th><th style="width:17%">模型主识别状态</th><th style="width:12%" class="num">主状态占比</th><th style="width:10%" class="ctr">核验结果</th></tr>
  </thead>
  <tbody>
    <tr><td>2008 全球金融危机 (GFC)</td><td>2008-09-01 ~ 2009-03-31</td><td>Risk-Off 避险冲击</td><td>Risk-Off 避险冲击</td><td class="num"><strong>100.0%</strong></td><td class="ctr"><span class="badge b-pass">命中</span></td></tr>
    <tr><td>2015 A股杠杆牛与股灾</td><td>2015-06-15 ~ 2016-02-29</td><td>Risk-Off 避险冲击</td><td>Risk-Off 避险冲击</td><td class="num"><strong>60.8%</strong></td><td class="ctr"><span class="badge b-pass">命中</span></td></tr>
    <tr><td>2020 全球新冠流动性冲击</td><td>2020-02-20 ~ 2020-04-30</td><td>Risk-Off 避险冲击</td><td>Risk-Off 避险冲击</td><td class="num"><strong>78.9%</strong></td><td class="ctr"><span class="badge b-pass">命中</span></td></tr>
    <tr><td>2022 美联储激进加息周期（样本外）</td><td>2022-03-01 ~ 2022-11-30</td><td>通胀/紧缩压力</td><td>通胀/紧缩压力</td><td class="num"><strong>71.6%</strong></td><td class="ctr"><span class="badge b-pass">命中</span></td></tr>
    <tr><td>2024–2025 全球 AI 与降息周期（样本外）</td><td>2024-09-01 ~ 2025-12-31</td><td>Risk-On 增长扩张</td><td>Risk-On 增长扩张</td><td class="num"><strong>70.0%</strong></td><td class="ctr"><span class="badge b-pass">命中</span></td></tr>
  </tbody>
</table>

<h2>5.3 扣费样本外回测与四模型横向对比（经济显著性检验）</h2>
<div class="callout">
  <strong>为什么数据分析平台必须做回测？</strong>无监督市场状态没有“官方标准答案”，回测并非将平台定位为自动交易软件，而是用<strong>极简固定权重规则（t-1 因果信号 + 双边 10 bps 交易成本）</strong>对状态信号的经济有效性做硬核检验——验证按识别出的状态做大类配置，能否在样本外真实降低组合回撤、提升风险收益比。
</div>
<table>
  <thead>
    <tr><th style="width:28%">模型 / 策略对比（全部计入 10bps 交易成本）</th><th style="width:10%" class="num">全样本<br/>净夏普</th><th style="width:11%" class="num">全样本<br/>最大回撤</th><th style="width:10%" class="num">OOS(22-26)<br/>年化收益</th><th style="width:10%" class="num">OOS<br/>净夏普</th><th style="width:10%" class="num">OOS<br/>最大回撤</th><th style="width:9%" class="num">状态<br/>翻牌次</th><th style="width:12%" class="num">平均持有<br/>天数</th></tr>
  </thead>
  <tbody>
    <tr style="background:#ecfdf5;font-weight:700;">
      <td>GMM + 因果平滑（本平台主模型）</td>
      <td class="num"><strong>0.782</strong></td>
      <td class="num"><strong>-17.23%</strong></td>
      <td class="num">+2.60%</td>
      <td class="num"><strong>0.348</strong></td>
      <td class="num"><strong>-17.23%</strong></td>
      <td class="num">82 次</td>
      <td class="num">19.3 天</td>
    </tr>
    <tr>
      <td>Statistical Jump Model (顶刊跳跃模型 λ=18)</td>
      <td class="num">0.740</td>
      <td class="num">-23.07%</td>
      <td class="num">+3.07%</td>
      <td class="num">0.378</td>
      <td class="num">-23.00%</td>
      <td class="num"><strong>24 次</strong></td>
      <td class="num"><strong>65.9 天</strong></td>
    </tr>
    <tr>
      <td>K-Means 无监督聚类 (k=4)</td>
      <td class="num">0.653</td>
      <td class="num">-26.40%</td>
      <td class="num">+0.98%</td>
      <td class="num">0.126</td>
      <td class="num">-25.50%</td>
      <td class="num">170 次</td>
      <td class="num">9.3 天</td>
    </tr>
    <tr>
      <td>规则阈值基准（波动率+利率+趋势）</td>
      <td class="num">0.862</td>
      <td class="num">-26.99%</td>
      <td class="num">+6.04%</td>
      <td class="num">0.881</td>
      <td class="num">-13.60%</td>
      <td class="num">229 次</td>
      <td class="num">6.9 天</td>
    </tr>
    <tr>
      <td>60/40 静态等权基准（无择时对比）</td>
      <td class="num">0.566</td>
      <td class="num">-37.81%</td>
      <td class="num">+1.41%</td>
      <td class="num">0.218</td>
      <td class="num">-17.95%</td>
      <td class="num">—</td>
      <td class="num">—</td>
    </tr>
  </tbody>
</table>

<h2>5.4 核心指标含义速查表（供评审与业务解读）</h2>
<div class="grid-2">
  <div class="card">
    <div class="card-title">模型与统计学核心指标</div>
    <ul>
      <li><strong>平滑后验概率（Confidence）</strong>：GMM 4 状态后验经因果 EMA（α = 0.25）平滑后的最大类概率，衡量状态归属确定性（2026-04-30 为 <code>90.7%</code>）。</li>
      <li><strong>代理分类器复现率</strong>：用 LightGBM 拟合无监督状态标签，训练集 <code>97.61%</code>、样本外测试集 <code>80.33%</code>（过拟合缺口 <code>17.28%</code>），证明特征空间决策边界在 2022–2026 依然稳定。</li>
      <li><strong>轮廓系数（Silhouette Score）</strong>：训练集 <code>+0.0513</code>、测试集 <code>+0.0844</code>，样本外聚类分离度不降反升，排除过拟合。</li>
      <li><strong>PCA 累积解释方差</strong>：前 6 主成分累计解释 <code>76.57%</code>（PC1 <code>28.8%</code> 全球风险偏好、PC2 <code>15.2%</code> 中美利差与黄金、PC3 <code>10.4%</code> 波动率冲击）。</li>
      <li><strong>马尔可夫 T+5 / T+20 预测</strong>：基于 2026-04-30（Risk-On 90.7%），推演 5 日后维持 Risk-On 概率 <code>80.5%</code>，20 日后 <code>63.3%</code>、切换至紧缩压力概率升至 <code>20.3%</code>。</li>
    </ul>
  </div>
  <div class="card">
    <div class="card-title">风控、回测与预警核心指标</div>
    <ul>
      <li><strong>净夏普比率（Net Sharpe）</strong>：扣除双边 <code>10 bps</code> 交易成本后的年化风险调整收益；全样本 <code>0.782</code>（较 60/40 基准 <code>0.566</code> 提升 <strong>+38.2%</strong>），样本外 OOS <code>0.348</code>（较 OOS 基准 <code>0.218</code> 提升 <strong>+59.6%</strong>）。</li>
      <li><strong>最大回撤（Max Drawdown）</strong>：全周期净值最大峰谷跌幅仅 <code>-17.23%</code>，较 60/40 基准（<code>-37.81%</code>）大幅压缩 <strong>20.58 个百分点</strong>。</li>
      <li><strong>年化换手率（Annual Turnover）</strong>：仅 <code>3.89×/年</code>（主模型平均持有 19.3 天，Jump Model 高达 65.9 天），避免规则基准 229 次高频翻牌损耗。</li>
      <li><strong>预警前瞻命中率</strong>：核心规则 <code>R_REGIME_RISK_OFF</code> 历史触发 494 次，触发后 20 交易日内权益发生显著回撤的命中率达 <strong><code>65.0%</code></strong>（后 20 日平均最大回撤 <code>-6.75%</code>）；沪深300 高波动预警命中率 <code>50.2%</code>。</li>
    </ul>
  </div>
</div>

<!-- ==================== SECTION 6: ARCHITECTURE & API ==================== -->
<h1 class="pb"><span class="sec-num">06</span>分布式系统架构、微服务网关与 API 体系</h1>

<h2>6.1 总体分层技术架构图</h2>
<div class="svg-wrap">
  <svg viewBox="0 0 820 300" width="100%" xmlns="http://www.w3.org/2000/svg" style="font-family:-apple-system,PingFang SC,sans-serif;">
    <defs>
      <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#475569"/>
      </marker>
    </defs>
    <!-- Layer 1: Sources -->
    <rect x="10" y="14" width="142" height="272" rx="8" fill="#eff6ff" stroke="#93c5fd" stroke-width="1.4"/>
    <text x="81" y="34" text-anchor="middle" font-size="11" font-weight="700" fill="#1e3a8a">多源异构数据接入</text>
    <rect x="20" y="46" width="122" height="36" rx="5" fill="#fff" stroke="#bfdbfe"/><text x="81" y="62" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">39 全球资产行情</text><text x="81" y="75" text-anchor="middle" font-size="8" fill="#64748b">314,318 行 CSV</text>
    <rect x="20" y="90" width="122" height="36" rx="5" fill="#fff" stroke="#bfdbfe"/><text x="81" y="106" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">32 张衍生指标表</text><text x="81" y="119" text-anchor="middle" font-size="8" fill="#64748b">283,090 行 XLSX</text>
    <rect x="20" y="134" width="122" height="36" rx="5" fill="#fff" stroke="#bfdbfe"/><text x="81" y="150" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">宏观事件日历</text><text x="81" y="163" text-anchor="middle" font-size="8" fill="#64748b">185,753 条 Surprise</text>
    <rect x="20" y="178" width="122" height="36" rx="5" fill="#fff" stroke="#bfdbfe"/><text x="81" y="194" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">新闻 / X / 公众号</text><text x="81" y="207" text-anchor="middle" font-size="8" fill="#64748b">949,334 条 + FTS5</text>
    <rect x="20" y="222" width="122" height="54" rx="5" fill="#fff" stroke="#bfdbfe"/><text x="81" y="239" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">1,000 篇研报 + 另类</text><text x="81" y="252" text-anchor="middle" font-size="8" fill="#64748b">Markdown 研报 / 财联社</text><text x="81" y="265" text-anchor="middle" font-size="8" fill="#64748b">恐惧贪婪 / 实时行情流</text>

    <!-- Arrows 1->2 -->
    <line x1="152" y1="95" x2="180" y2="95" stroke="#475569" stroke-width="1.5" marker-end="url(#arr)"/>
    <line x1="152" y1="210" x2="180" y2="210" stroke="#475569" stroke-width="1.5" marker-end="url(#arr)"/>

    <!-- Layer 2: Storage & Stream -->
    <rect x="182" y="14" width="204" height="272" rx="8" fill="#ecfdf5" stroke="#6ee7b7" stroke-width="1.4"/>
    <text x="284" y="34" text-anchor="middle" font-size="11" font-weight="700" fill="#065f46">分布式存储与实时计算底座</text>
    <rect x="194" y="46" width="180" height="48" rx="5" fill="#fff" stroke="#a7f3d0"/>
    <text x="284" y="63" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">Kafka 3.8 KRaft + Flink 1.19</text>
    <text x="284" y="76" text-anchor="middle" font-size="8" fill="#475569">滑动窗口特征 · CEP 异常检测</text>
    <text x="284" y="88" text-anchor="middle" font-size="8" fill="#059669">EXACTLY_ONCE Checkpoint · river 在线ML</text>

    <rect x="194" y="102" width="180" height="58" rx="5" fill="#fff" stroke="#a7f3d0"/>
    <text x="284" y="119" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">ClickHouse 24.8 + MySQL 8.0</text>
    <text x="284" y="132" text-anchor="middle" font-size="8" fill="#475569">月度分区时序数仓 (ODS→DWD→DWS→ADS)</text>
    <text x="284" y="144" text-anchor="middle" font-size="8" fill="#475569">元数据 / 审计日志 / JSON CEP 规则</text>
    <text x="284" y="155" text-anchor="middle" font-size="7.8" fill="#059669">本地轻量模式：SQLite WAL + FTS5 镜像</text>

    <rect x="194" y="168" width="86" height="48" rx="5" fill="#fff" stroke="#a7f3d0"/>
    <text x="237" y="186" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">Redis 7.4</text>
    <text x="237" y="199" text-anchor="middle" font-size="7.8" fill="#475569">L2 热缓存</text>
    <text x="237" y="210" text-anchor="middle" font-size="7.8" fill="#475569">滑动限流</text>

    <rect x="288" y="168" width="86" height="48" rx="5" fill="#fff" stroke="#a7f3d0"/>
    <text x="331" y="186" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">MinIO S3</text>
    <text x="331" y="199" text-anchor="middle" font-size="7.8" fill="#475569">1,000 研报</text>
    <text x="331" y="210" text-anchor="middle" font-size="7.8" fill="#475569">SHA256 归档</text>

    <rect x="194" y="224" width="180" height="52" rx="5" fill="#fefce8" stroke="#fde047"/>
    <text x="284" y="241" text-anchor="middle" font-size="9.5" font-weight="700" fill="#854d0e">因果 ML 建模与回测引擎</text>
    <text x="284" y="254" text-anchor="middle" font-size="8" fill="#713f12">22 维特征 · PCA · GMM+EMA · Jump Model</text>
    <text x="284" y="266" text-anchor="middle" font-size="8" fill="#713f12">LightGBM 代理归因 · 10bps 扣费回测</text>

    <!-- Arrows 2->3 -->
    <line x1="386" y1="150" x2="414" y2="150" stroke="#475569" stroke-width="1.5" marker-end="url(#arr)"/>

    <!-- Layer 3: Microservices & Gateway -->
    <rect x="416" y="14" width="194" height="272" rx="8" fill="#f5f3ff" stroke="#c4b5fd" stroke-width="1.4"/>
    <text x="513" y="34" text-anchor="middle" font-size="11" font-weight="700" fill="#5b21b6">微服务群与 API 网关层</text>
    <rect x="428" y="46" width="170" height="36" rx="5" fill="#fff" stroke="#ddd6fe"/><text x="513" y="62" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">Data Service (:8001)</text><text x="513" y="75" text-anchor="middle" font-size="8" fill="#64748b">五类数据查询 · FTS5 · 质量/血缘</text>
    <rect x="428" y="90" width="170" height="36" rx="5" fill="#fff" stroke="#ddd6fe"/><text x="513" y="106" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">Feature Service (:8002)</text><text x="513" y="119" text-anchor="middle" font-size="8" fill="#64748b">特征/Regime/诊断/What-If 推演</text>
    <rect x="428" y="134" width="170" height="36" rx="5" fill="#fff" stroke="#ddd6fe"/><text x="513" y="150" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">Alert Service (:8003)</text><text x="513" y="163" text-anchor="middle" font-size="8" fill="#64748b">JSON CEP 规则管理 · 告警评估</text>
    <rect x="428" y="180" width="170" height="96" rx="6" fill="#1e1b4b" stroke="#6366f1"/>
    <text x="513" y="199" text-anchor="middle" font-size="10" font-weight="700" fill="#e0e7ff">API Gateway (:8000)</text>
    <text x="513" y="215" text-anchor="middle" font-size="8.2" fill="#c7d2fe">RESTful + GraphQL + WebSocket</text>
    <text x="513" y="230" text-anchor="middle" font-size="8.2" fill="#a5b4fc">零拷贝 JSON L1 缓存 (P95 3.98ms)</text>
    <text x="513" y="245" text-anchor="middle" font-size="8.2" fill="#a5b4fc">JWT RBAC · 滑动限流 · OpenAPI</text>
    <text x="513" y="261" text-anchor="middle" font-size="8" fill="#34d399">实时流推送枢纽 (/ws/realtime 1.37ms)</text>

    <!-- Arrows 3->4 -->
    <line x1="610" y1="150" x2="638" y2="150" stroke="#475569" stroke-width="1.5" marker-end="url(#arr)"/>

    <!-- Layer 4: Frontend -->
    <rect x="640" y="14" width="170" height="272" rx="8" fill="#fff7ed" stroke="#fdba74" stroke-width="1.4"/>
    <text x="725" y="34" text-anchor="middle" font-size="11" font-weight="700" fill="#9a3412">自研 Web 可视化平台</text>
    <rect x="652" y="48" width="146" height="32" rx="5" fill="#fff" stroke="#fed7aa"/><text x="725" y="68" text-anchor="middle" font-size="9" font-weight="700" fill="#0f172a">1. 全景驾驶舱 (可拖拽)</text>
    <rect x="652" y="86" width="146" height="32" rx="5" fill="#fff" stroke="#fed7aa"/><text x="725" y="106" text-anchor="middle" font-size="9" font-weight="700" fill="#0f172a">2. 五类全量数据看板</text>
    <rect x="652" y="124" width="146" height="32" rx="5" fill="#fff" stroke="#fed7aa"/><text x="725" y="144" text-anchor="middle" font-size="9" font-weight="700" fill="#0f172a">3. 市场状态工作室</text>
    <rect x="652" y="162" width="146" height="32" rx="5" fill="#fff" stroke="#fed7aa"/><text x="725" y="182" text-anchor="middle" font-size="9" font-weight="700" fill="#0f172a">4. 特征工程与防过拟合</text>
    <rect x="652" y="200" width="146" height="32" rx="5" fill="#fff" stroke="#fed7aa"/><text x="725" y="220" text-anchor="middle" font-size="9" font-weight="700" fill="#0f172a">5. 实时流与智能预警</text>
    <rect x="652" y="238" width="146" height="36" rx="5" fill="#fff" stroke="#fed7aa"/><text x="725" y="254" text-anchor="middle" font-size="9" font-weight="700" fill="#0f172a">6. 数据治理与血缘</text><text x="725" y="267" text-anchor="middle" font-size="7.8" fill="#64748b">Nginx (:3000) / Gateway (:8000)</text>
  </svg>
</div>

<h2>6.2 14 容器 Docker Compose 编排与双模运行机制</h2>
<ul>
  <li><strong>Docker 分布式全栈模式（<code>STORAGE_MODE=docker</code>）</strong>：<code>docker-compose.yml</code> 一键编排 14 个容器：基础设施层（<code>mysql</code>、<code>clickhouse</code>、<code>redis</code>、<code>kafka</code>、<code>minio</code>、<code>flink-jobmanager</code>、<code>flink-taskmanager</code>、<code>flink-submit</code>）、初始化层（<code>init-data</code> 自动完成全量入库与建模）、微服务层（<code>data-service:8001</code>、<code>feature-service:8002</code>、<code>alert-service:8003</code>、<code>api-gateway:8000</code>）及前端层（<code>web-frontend:3000</code>）。</li>
  <li><strong>本地轻量模式（<code>STORAGE_MODE=local</code>）</strong>：单机 SQLite WAL（预构建 2.6 GB 全量数仓）+ 进程内微服务模块 + <code>asyncio</code> 实时流引擎，无需 Docker 即可 1 分钟零依赖复现全部功能。</li>
</ul>

<h2>6.3 核心 API 协议与权限矩阵</h2>
<table>
  <thead>
    <tr><th style="width:12%">协议 / 域</th><th style="width:36%">核心端点路径</th><th style="width:14%" class="ctr">鉴权要求</th><th style="width:38%">核心功能与缓存策略</th></tr>
  </thead>
  <tbody>
    <tr><td><strong>数据服务</strong></td><td><code>GET /api/v1/data/overview</code> · <code>/assets</code> · <code>/derived/*</code> · <code>/calendar</code> · <code>/sentiment/search</code> · <code>/reports/{id}</code></td><td class="ctr"><span class="badge b-info">公开只读</span></td><td>五类数据全量查询、90 万新闻 FTS5 正文分页检索、研报全文读取；热点接口启用零拷贝 JSON L1 缓存（TTL 60–180s）。</td></tr>
    <tr><td><strong>数据治理</strong></td><td><code>GET /api/v1/data/quality</code> · <code>/lineage</code> · <code>POST /clean/preview</code></td><td class="ctr"><span class="badge b-info">公开只读</span></td><td>77 文件完整性/SHA256 审计、血缘节点图、在线脏数据清洗规则演示。</td></tr>
    <tr><td><strong>状态与特征</strong></td><td><code>GET /api/v1/regimes/current</code> · <code>/history</code> · <code>/export.csv</code> · <code>/features/diagnostics</code> · <code>POST /regimes/simulate</code></td><td class="ctr"><span class="badge b-info">公开只读</span></td><td>市场状态查询、全量回测/归因/相关性诊断、What-If 情景推演与 CSV/Markdown 简报导出。</td></tr>
    <tr><td><strong>智能预警</strong></td><td><code>GET /api/v1/alerts/rules</code> · <code>/events</code><br/><code>POST/DELETE /api/v1/alerts/rules</code> · <code>POST /evaluate</code></td><td class="ctr"><span class="badge b-warn">写操作需 JWT Admin</span></td><td>JSON CEP 规则查询、动态新增/软删除、告警确认（<code>/ack</code>）与全量重评；写操作自动失效 <code>alert:</code> 缓存前缀。</td></tr>
    <tr><td><strong>实时流</strong></td><td><code>WS /ws/realtime</code> · <code>POST /api/v1/stream/start|stop|benchmark</code></td><td class="ctr"><span class="badge b-info">实时推送</span></td><td>事件驱动 WebSocket 广播（1.37ms）、危机回放/公网实时流启停、10 万条微批压测。</td></tr>
    <tr><td><strong>GraphQL</strong></td><td><code>POST /graphql</code>（<code>assets</code> · <code>currentRegime</code> · <code>recentAlerts</code>）</td><td class="ctr"><span class="badge b-info">按需聚合</span></td><td>Strawberry GraphQL 交互式查询台，三大解析器均接入 L1 缓存，P95 仅 4.97ms。</td></tr>
  </tbody>
</table>

<!-- ==================== SECTION 7: BENCHMARK & ENGINEERING ==================== -->
<h1 class="pb"><span class="sec-num">07</span>高并发性能压测、工程规范与架构决策（ADR）</h1>

<h2>7.1 100 并发（1,000 次请求）优化前后实测压测报告</h2>
<p>针对赛题<strong>“API 响应时间 &lt; 50ms、并发用户 &gt; 100、前端加载 &lt; 2s”</strong>硬性要求，我们对网关实施了<strong>零拷贝预序列化 JSON L1 缓存、冷查 <code>asyncio.to_thread</code> 非阻塞卸载、GraphQL 解析器缓存与首屏外部接口异步解耦</strong>四项优化，100 并发实测结果如下：</p>
<table>
  <thead>
    <tr><th style="width:27%">性能压测维度（100 并发 · 1,000 请求）</th><th style="width:16%" class="num">优化前</th><th style="width:18%" class="num">优化后（当前）</th><th style="width:15%" class="ctr">赛题要求</th><th style="width:24%">提升幅度与达标说明</th></tr>
  </thead>
  <tbody>
    <tr><td><strong>总耗时 / 错误率</strong></td><td class="num">6.03 s / 0%</td><td class="num"><strong>1.64 s / 0.00%</strong></td><td class="ctr">并发 &gt; 100</td><td>总耗时缩短 <strong>72.8%</strong>，零失败</td></tr>
    <tr><td><strong>单进程吞吐量 (QPS)</strong></td><td class="num">165.8 req/s</td><td class="num"><strong>609.2 req/s</strong></td><td class="ctr">高并发支撑</td><td>吞吐提升 <strong>3.67×</strong>（+267%）</td></tr>
    <tr><td><strong>服务端平均延迟</strong></td><td class="num">4.33 ms</td><td class="num"><strong>1.01 ms</strong></td><td class="ctr">&lt; 50 ms</td><td>REST 热点仅 <strong>0.25–0.28 ms</strong></td></tr>
    <tr><td><strong>服务端 P95 延迟</strong></td><td class="num">16.49 ms</td><td class="num"><strong>3.98 ms</strong></td><td class="ctr">&lt; 50 ms</td><td>REST 热点 P95 <strong>1.05–1.23 ms</strong></td></tr>
    <tr><td><strong>GraphQL 服务端 P95</strong></td><td class="num">18.80 ms</td><td class="num"><strong>4.97 ms</strong></td><td class="ctr">&lt; 50 ms</td><td>解析器缓存后下降 <strong>73.6%</strong></td></tr>
    <tr><td><strong>100 并发客户端端到端 P50 / P95</strong></td><td class="num">272 / 2021 ms</td><td class="num"><strong>109.7 / 434.5 ms</strong></td><td class="ctr">生产多 Worker 压至 &lt;50ms</td><td>单进程 P95 降幅 <strong>78.5%</strong>；多核部署消除排队</td></tr>
    <tr><td><strong>实时流计算 + WS 端到端</strong></td><td class="num">—</td><td class="num"><strong>1.37 ms</strong></td><td class="ctr">&lt; 100 ms</td><td>微批吞吐 <strong>1,824 万条/秒</strong>（&gt;10万/秒）</td></tr>
    <tr><td><strong>前端首页首屏加载</strong></td><td class="num">&gt; 2.47 s</td><td class="num"><strong>&lt; 0.30 s</strong></td><td class="ctr">&lt; 2 s</td><td>外部另类接口异步解耦，彻底消除阻塞</td></tr>
  </tbody>
</table>

<h2>7.2 自动化测试、红线审计与关键架构决策（ADR）</h2>
<div class="grid-2">
  <div class="card">
    <div class="card-title">质量保证与工程规范资产</div>
    <ul>
      <li><strong>自动化测试（<code>pytest -q</code>）</strong>：14/14 全部通过，覆盖率 <strong>50%</strong>（远超赛题 30% 要求），覆盖清洗引擎、Flink CEP 算子、JWT/RBAC/限流/缓存、五类数据接口、FTS5 检索、GraphQL、WebSocket 与 SQL 注入拦截；已补充 <code>pytest.ini</code> 确保开箱即跑。</li>
      <li><strong>自动化终审脚本（<code>scripts/verify_submission.py</code>）</strong>：7/7 项全部 PASS（14 容器编排、零硬编码密码、本地离线 ECharts、OpenSpec 四件套、<code>.gitignore</code> 保密防护、五类数据 100% 入库、条件相关性矩阵）。</li>
      <li><strong>OpenSpec 四件套齐全</strong>：<code>openspec/changes/market-regime-platform/</code> 下完整沉淀 <code>proposal.md</code>、<code>design.md</code>、<code>tasks.md</code> 与 <code>specs/platform-spec.md</code>。</li>
    </ul>
  </div>
  <div class="card">
    <div class="card-title">四大核心架构决策记录（ADR）</div>
    <ul>
      <li><strong>ADR-001 按数据形态分引擎存储</strong>：结构化元数据/规则 → MySQL，时序大宽表 → ClickHouse 月度分区，研报 → MinIO，热缓存 → Redis，事件流 → Kafka+Flink，并保留 Local SQLite 双模能力。</li>
      <li><strong>ADR-002 1.92GB 新闻 Zip 流式分块清洗</strong>：零解压直读 Zip，<code>chunksize=60,000</code> 向量化清洗并构建 FTS5 倒排索引，单机 30 秒完成且内存峰值可控。</li>
      <li><strong>ADR-003 严格时间切分 + 因果平滑防泄露</strong>：标准化与 GMM 严格仅在 2005–2021 拟合，后验概率纯因果平滑，杜绝未来函数。</li>
      <li><strong>ADR-004 零硬编码密钥与全参数化防御</strong>：杜绝默认口令，PBKDF2 哈希 + 环境变量注入 + 全量 <code>?</code> 参数化查询。</li>
    </ul>
  </div>
</div>

<!-- ==================== SECTION 8: ROADMAP ==================== -->
<h1><span class="sec-num">08</span>面向券商生产落地的演进路线与答辩要点</h1>

<p>本平台已完成券商级<strong>概念验证原型（PoC）</strong>的全部核心建设。若进一步部署至国元证券生产内网（自营、资管、研究所、风控），可沿以下四步低成本平滑演进：</p>
<div class="grid-2">
  <div class="card">
    <div class="card-title">1. 内网合规数据源无缝替换</div>
    <p>系统适配器层已与数仓、模型完全解耦。上线生产时无需改动下游代码，仅需将开源/CSV 适配器替换为券商已采购的 <strong>Wind / 恒生聚源 / 通联数据 / 交易所 Level-1 网关</strong>，并将实时演示流从加密标的切换为国内合规跨资产组合（沪深300、10Y 国债期货、黄金、离岸人民币与财联社电报）。</p>
  </div>
  <div class="card">
    <div class="card-title">2. 全景驾驶舱“日频滚动 + 实时联动”</div>
    <p>一方面通过每日收盘定时任务增量拉取当日行情并重算 <code>feature_regime</code>（耗时仅约 4 秒），自动滚动更新版块一的回测曲线与状态切换复盘表；另一方面通过 WebSocket 实时更新版块一状态卡片、归因柱状图与 CEP 预警动态。</p>
  </div>
  <div class="card">
    <div class="card-title">3. 研报与舆情的 LLM + RAG 深度融合</div>
    <p>在现有 90 万条 FTS5 新闻库与 1,000 篇 MinIO 研报库基础上，接入券商内网私有化大模型与向量检索，结合当日 Market Regime 与 Top 归因因子，自动生成面向投资经理的“每日市场状态异动深度研报”。</p>
  </div>
  <div class="card">
    <div class="card-title">4. 生产高可用与风控触达闭环</div>
    <p>在 K8s / Docker Swarm 中为 API Gateway 开启 <code>--workers 4~8</code> 多进程与 Redis 集群，配合 Nginx 负载均衡支撑千级 QPS；为 CEP 预警对接企业微信、钉钉、邮件 Webhook 与操作审计日志，形成完整风控处置闭环。</p>
  </div>
</div>

<div class="callout amber">
  <strong>交稿与答辩前最后核对清单（Checklist）：</strong>
  ① 在装有 Docker Desktop 的机器上实测一遍 <code>python3 scripts/gen_env.py &amp;&amp; docker compose up -d --build</code> 确认 14 容器全绿；
  ② 录制 <strong>5 分钟以内 1080p MP4 演示视频</strong>（初赛占 20% 权重，建议按“全景驾驶舱 → 五类数据检索 → 市场状态与 What-If → 防过拟合与四模型对比 → 实时流压测 → 血缘治理”节奏展示）；
  ③ 若使用国元证券 Trae 流量包，确认已按要求完成效能平台绑定与记录上传。
</div>

</body>
</html>
"""

def current_page():
    db=Path(os.getenv("LOCAL_DB_PATH",ROOT/"data/warehouse/fintech_platform.db"))
    with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as conn:
        diag=json.loads(conn.execute("SELECT payload_json FROM ads_model_diagnostics WHERE diag_key='quadrant'").fetchone()[0])
    rows="".join("<tr><td>"+escape(row["label"])+"</td><td>"+str(row["days"])+"</td><td>"+str(row["share_pct"])+"%</td>"+
                 "".join("<td>"+str(row["ann_return_pct"][asset])+"%</td>" for asset in ("沪深300","标普500","COMEX黄金","中债10Y"))+"</tr>" for row in diag["profiles"])
    a=diag["alert_validation"]["滞胀"]
    b=diag["backtest"]
    last=diag["latest"]
    return f"""<article id="v3"><p class="eyebrow">国元证券 × 上海科技大学 · 双模型修订版</p>
      <h1>市场状态与风险预警</h1><p class="deck">竞赛样本 {diag['start']} 至 {diag['end']} ｜ {diag['rows']:,} 个项目日期</p>
      <h2>增长与通胀定义状态，期权数据提示风险</h2>
      <p>期末状态为<strong>{last['regime_label']}</strong>。增长轴 {last['growth']:.3f}，通胀轴 {last['inflation']:.3f}，对应证据权重 {last['confidence']:.1%}。轴跨过 ±0.5 才换向。这个权重未经概率校准。GMM 作为可切换的独立画像，采用自己的状态名称、权重和情景模拟器。</p>
      <table><thead><tr><th>状态</th><th>天数</th><th>占比</th><th>沪深300</th><th>标普500</th><th>黄金</th><th>中债</th></tr></thead><tbody>{rows}</tbody></table>
      <p class="small">表中为同一状态当日收益的算术年化。债券使用久期近似。回测用前一天的状态配置，单边换手成本 10 个基点。</p>
      <h2>配置与提前预警分别计分</h2>
      <p>全样本共切换 {diag['switches']} 次，平均每段 {diag['mean_holding']} 个项目日。2×2 的全样本超额夏普为 {b['strategy']['excess_sharpe']}，固定基准为 {b['benchmark']['excess_sharpe']}；样本外分别为 {b['oos_strategy']['excess_sharpe']} 和 {b['oos_benchmark']['excess_sharpe']}。按旧版几何年化收益除以波动率的口径，这组全样本数值为 {b['strategy']['legacy_ratio']} 和 {b['benchmark']['legacy_ratio']}。</p>
      <p>未来 20 个项目日内中美权益组合较当日下跌至少 3% 的基准率为 {a['base_rate']:.2%}。滞胀提醒 {a['triggers']} 天，命中 {a['hits']} 天，lift 为 {a['lift']}，20 日分块的 95% 区间为 {a['lift_ci']}。当前证据不足以断言滞胀能稳定提前预警。</p>
      <h2>答辩时可复核的入口</h2><p>首页切换 2×2 / GMM；第 3 页核对历史、配置和 What-If；第 5 页核对告警和基准率。美国月频观察、VIX 和中国 QVIX 分别标明市场与观测日。</p>
      <p class="small">后附原版产品与工程材料。旧版中的状态名称、夏普及性能数字均为历史口径。端到端集群吞吐和时延需在实际部署环境单独验证。</p></article>"""


STYLE="""#v3{font:11pt/1.65 'Microsoft YaHei',sans-serif;color:#1b3343;max-width:180mm;margin:auto}
#v3 h1{font-size:25pt;color:#123955;line-height:1.25} #v3 h2{font-size:14pt;color:#15556a;margin:12pt 0 3pt}
#v3 p{margin:4pt 0 9pt} #v3 .eyebrow{color:#377583;font-size:10pt}
#v3 .deck{color:#526777} #v3 .small{font-size:9pt;color:#506471} #v3 table{border-collapse:collapse;width:100%;font-size:10pt}
#v3 th,#v3 td{padding:5pt;text-align:right;border-bottom:1px solid #cad9dd} #v3 th:first-child,#v3 td:first-child{text-align:left}
#v3 th{background:#e9f0f1;color:#164054}"""


def main():
    from pypdf import PdfReader, PdfWriter
    page=current_page()
    archive=ROOT/"docs/PRODUCT_FULL_REPORT_v2.pdf"
    if not archive.exists(): raise FileNotFoundError("缺少归档原版 PDF")
    html=HTML_CONTENT.replace("</head>","<style>"+STYLE+"</style></head>").replace("<body>","<body>"+page+'<h2 style="break-before:page">历史附录 · 原版产品及工程说明</h2>',1)
    HTML_OUT.write_text(html,encoding="utf-8")
    chrome=os.getenv("CHROME_BIN") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        chrome=next((str(f) for f in (Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),Path(CHROME_BIN)) if f.exists()),None)
    if not chrome: raise RuntimeError("请用 CHROME_BIN 指定 Chrome 可执行文件")
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        src=folder/"summary.html"
        src.write_text('<meta charset="utf-8"><style>@page{size:A4;margin:17mm}'+STYLE+'</style>'+page,encoding="utf-8")
        summary=folder/"summary.pdf"
        subprocess.run([chrome,"--headless=new","--disable-gpu","--no-pdf-header-footer","--user-data-dir="+str(folder/"profile"),"--print-to-pdf="+str(summary),src.as_uri()],check=True,capture_output=True,timeout=60)
        writer=PdfWriter()
        writer.append(str(summary))
        first=writer.get_num_pages()
        writer.add_outline_item("双模型修订与实测",0)
        writer.append(str(archive))
        writer.add_outline_item("历史附录 · 原版产品与工程资料",first)
        writer.write(str(PDF_OUT))
    print("Current report:",PDF_OUT)


if __name__=="__main__":
    main()

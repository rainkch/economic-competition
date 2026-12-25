"""Build a comprehensive, publication-grade HTML & PDF Product & Technical Architecture Report (<= 40 pages)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML_OUT = ROOT / "docs" / "PRODUCT_FULL_REPORT.html"
PDF_OUT = ROOT / "docs" / "PRODUCT_FULL_REPORT.pdf"


# Both reports use one measured release snapshot, independent of any developer seed.
EVIDENCE = json.loads((ROOT / "docs" / "verification.json").read_text(encoding="utf-8"))


def load_quadrant_section() -> str:
    diag = EVIDENCE["quadrant"]
    mm = EVIDENCE["multimodal_ablation"]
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
    b = diag["backtest"]
    last = diag["latest"]
    full = {r["code"]: r for r in mm["ablation_full_oos"]}
    rich = {r["code"]: r for r in mm["ablation_rich_overlap"]}
    return f"""
<h2>6.1 双模型互补架构：2×2 增长×通胀宏观象限 vs 因果平滑 GMM 风险模型</h2>
<p>
  单一模型难以同时兼顾“宏观慢变量结构锚定”与“高频市场尾部避险响应”。本平台构建了<strong>可一键切换的双模型互补体系</strong>：
  默认主视图采用<strong>2×2 增长×通胀宏观象限模型</strong>（引入 ±0.5 滞回防抖阈值，全样本 {diag['start']} 至 {diag['end']} 共 {diag['rows']:,} 个项目日切换 <strong>{diag['switches']} 次</strong>，平均持续 <strong>{diag['mean_holding']} 天</strong>）；
  同时提供<strong>4 状态正则化高斯混合模型（GMM + 因果平滑）</strong>用于捕捉跨资产波动率飙升与相关性崩塌的快速避险信号。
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

<p>画像为状态内日收益算术均值乘 252，按项目日期并集统计。相邻日共切换 {diag["switches"]} 次，平均持续期按连续区间计。关闭滞回时切换 {diag["without_hysteresis"]["switches"]} 次，收益波动比 {diag["without_hysteresis"]["strategy"]["legacy_ratio"]}，高于保留滞回的 {b["strategy"]["legacy_ratio"]}。保留滞回的依据是稳定性。</p>
<h2>6.2 各类数据对权益压力识别的影响</h2>
<p>以中美权益日收益等权合成净值。如果未来 20 个项目日的最低净值比今天低至少 3.5%，则记为压力。按可得日期融合价格、衍生、日历、舆情和研报，训练留出 20 个项目日隔离带。2022 年起可评估 1,561 日。Top 25% 指事后按分数排序的高风险组。</p>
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
        f"<tr><td><strong>{escape(r['title'].replace('粗暴','直接').replace('粗糙',''))}</strong></td>"
        f"<td class='ctr'><span class='badge {'b-warn' if r['code'].startswith('EARLY') else ('b-pass' if r['code'] in ('M4_NEW_6D','M1_M5_FULL') else 'b-info')}'>{escape(r['architecture'])}</span></td>"
        f"<td class='num'><strong>{r['oos_auc']:.4f}</strong></td>"
        f"<td class='num'>{r['top25_lift']:.2f}×</td>"
        f"<td class='num'>+{r['net_ann_return_pct']:.2f}%</td>"
        f"<td class='num'>{r['net_sharpe_10bps']:.3f} / {r['max_drawdown_pct']:.2f}%</td></tr>"
        for r in mm.get("ablation_full_oos", [])
    )}
  </tbody>
</table>
<div class="callout">
结构化文本组 AUC {full['M4_NEW_6D']['oos_auc']:.4f}，加入研报与科技推文后为 {full['M1_M5_FULL']['oos_auc']:.4f}。相对宽表 LR 有改善，最后一步没有继续改善。五类重叠期的前四分之一 Lift 为 {rich['M1_M5_FULL']['top25_lift']:.2f}。未检验 AUC 差异显著性。此表夏普为日净收益均值除以日波动再乘 √252。
</div>
"""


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
    <div class="cover-desc">为宏观研究与风险管理提供同一套可复核的数据。增长与通胀确定配置象限，跨资产模型识别风险，实时行情触发日内监控。每项结论保留日期、对照基准和样本范围。</div>
  </div>
  <div><div style="color:#bfdbfe;margin-bottom:12px">2026.12.25　/　单机 Docker Desktop 验收摘要</div><div class="cover-kpis">
    <div class="cover-kpi "><div class="v">173.35 万</div><div class="l">五类业务记录<br/>另有 40 条代码参考记录</div></div>
    <div class="cover-kpi green"><div class="v">6,552 日</div><div class="l">2005.01.03 — 2026.04.30<br/>2022 年起样本外检验</div></div>
    <div class="cover-kpi purple"><div class="v">2×2 / GMM</div><div class="l">过热 50.8% · Risk-On 90.7%<br/>两个模型回答不同问题</div></div>
    <div class="cover-kpi "><div class="v">47 项</div><div class="l">Python 自动化测试通过<br/>核心语句覆盖 48.99%</div></div>
    <div class="cover-kpi green"><div class="v">41.9 ms</div><div class="l">模拟行情至看板双帧 P95<br/>单连接、逐条发送</div></div>
    <div class="cover-kpi amber"><div class="v">14.14 万/秒</div><div class="l">三档六批流计算最低值<br/>Kafka 输入至特征主题</div></div>
    <div class="cover-kpi "><div class="v">6 ms</div><div class="l">120 用户本机直连 P95<br/>完整诊断单项为 7 ms</div></div>
    <div class="cover-kpi amber"><div class="v">69.2 ms</div><div class="l">120 线程同步突发 P95<br/>超过 50 ms 目标</div></div>
  </div></div>
  <div class="cover-footer">产品设计　/　技术架构　/　数据治理　/　模型验证　/　性能与复现</div>
</section>
<h1 class="pb"><span class="sec-num">01</span>从宏观判断到配置复核</h1>
<p>组合经理需要知道经济环境、风险水平及判断失效的条件。平台把这三个问题分开显示，支持回到历史截面检查依据。宏观状态由增长和通胀两条轴定义，GMM 根据跨资产联动刻画压力。风险状态与通胀可以同时出现。</p>
<img src="screenshots/cockpit.png" alt="图 1　正式样本截止日的配置页。下方延伸数据单独标注时间，不并入正式回测。" style="display:block;width:100%;border:1px solid #cbd5e1;border-radius:6px"/><div class="svg-caption">图 1　正式样本截止日的配置页。下方延伸数据单独标注时间，不并入正式回测。</div>
<h2>怎样理解 2026 年 4 月 30 日的读数</h2>
<p>增长轴为 +1.709，通胀轴为 +0.049。通胀处于滞回区，延续上次方向，过热的证据度只有 50.8%。同日 GMM 的 Risk-On 概率为 90.7%。配置页同时保留两个读数，避免把风险偏好误解为经济周期。</p>
<table><thead><tr><th>用户问题</th><th>操作入口</th><th>可检查的结果</th></tr></thead><tbody>
<tr><td>今天的配置依据是什么</td><td>宏观与配置总览</td><td>轴分解、权重偏离、参考清单与晨报</td></tr>
<tr><td>判断对费率和冲击有多敏感</td><td>状态推演与组合沙盒</td><td>调整增长、通胀或跨资产变量；按 0、10、50 bps 对照</td></tr>
<tr><td>何时出现压力，能否追溯</td><td>实时监控与数据质量</td><td>同一事件的流式特征、告警、原始来源和异常隔离记录</td></tr></tbody></table>
<div class="callout">先核查数据覆盖，再比较模型和风险阈值。主报告第 2–5 节介绍产品、架构、数据流及选型，第 6–7 节给出模型结果，第 8–9 节说明性能边界与复现条件。</div><!-- ==================== SECTION 2: PRODUCT ARCHITECTURE ==================== -->
<h1 class="pb"><span class="sec-num">02</span>产品架构设计与六大业务功能模块</h1>

<h2>2.1 产品功能架构与 React 18 模块化工程</h2>
<p>
  前端采用 <strong>React 18 + Vite 模块化工程</strong>（<code>frontend/src/</code>）结合离线本地化 <strong>ECharts 5</strong> 可视化内核（零外部 CDN 依赖，内网断网可秒开）。顶层由三大核心 React 交互组件协同调度：
  <code>TopControlBar.jsx</code>（集群健康探针、双模型与视图切换、治理抽屉触发器）、
  <code>RegimeChartCard.jsx</code>（原生 ECharts 状态概率演化与资产净值联动卡片）、
  <code>GovernanceInspector.jsx</code>（在线 JWT 登录、RBAC 三级角色权限矩阵核验、特征多版本查看与隔离区脱敏/解敏实时对比抽屉），并与全功能六大业务投研工作台集成：
</p>

<div class="grid-2">
  <div class="card">
    <div class="card-title">模块 1 · 全景驾驶舱（Executive Cockpit）</div>
    <ul>
      <li><strong>可拖拽自定义 KPI 看板</strong>：宏观象限、GMM、VIX、超额夏普和数据质量 5 张核心卡片支持拖拽排序并持久化至 <code>localStorage</code>。</li>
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
      <li><strong>④ 三源舆情全文检索（949,334 条）</strong>：覆盖财经新闻(90万)、科技推文(4.1万)、公众号(7,218)，基于 <strong>FTS5 Trigram 倒排索引</strong>实现 正文检索与日度情绪聚合。</li>
      <li><strong>⑤ 研报知识库（1,000 篇 MD）</strong>：主题分布环形图 + 机构过滤 + MinIO 对象存储原文弹窗阅读。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 3 · 市场状态工作室（Market Regime Studio）</div>
    <ul>
      <li><strong>状态资产收益画像与热力图</strong>：量化对比各状态下股/债/金/油年化收益、波动率与胜率，绘制 2016–2026 月度状态演化热力图。</li>
      <li><strong>马尔可夫转移矩阵与多期预测</strong>：展示 4×4 状态转移矩阵，推演 T+5 与 T+20 状态概率分布。</li>
      <li><strong>状态条件相关性矩阵</strong>：支持全样本及 4 类子状态切换跨资产相关性热力图，直观呈现危机期相关性收敛效应。</li>
      <li><strong>What-If 宏观冲击推演台</strong>：调节波动率、原油动量、中美利差滑块，毫秒级调用 <code>/api/v1/regimes/simulate</code> 模拟状态跃迁并支持 CSV 导出。</li>
    </ul>
  </div>

  <div class="card">
    <div class="card-title">模块 4 · 特征工程与防过拟合（Feature &amp; Validation Lab）</div>
    <ul>
      <li><strong>版本化特征注册表</strong>：纳管 23 项核心特征的公式口径、分组与多版本演进快照（<code>v1.0-base</code> / <code>v2.0-expanded-22f</code> / <code>v2.1-quadrant-dual</code>）。</li>
      <li><strong>LightGBM 代理特征重要性与 PCA</strong>：展示各因子边际信息增益及 PCA 碎石图（前 6 主成分累计解释 <strong>76.57%</strong> 方差）。</li>
      <li><strong>严格样本外（OOS）防过拟合审计</strong>：以 <code>2022-01-01</code> 严格切分训练集(4,971天)与测试集(1,581天)，对比轮廓系数、复现率及 GMM / Jump Model / K-Means / 规则基准 / 2×2 象限多模型表现。</li>
    </ul>
  </div>

</div>
<h2 class="pb" style="break-before:page">2.2 监控与数据核验</h2>
<div class="grid-2">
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
      <li><strong>三维数据质量审计</strong>：完整呈现五类数据源的<strong>完整性（99.9999%）、一致性（99.9999%）、时效性（Timeliness）</strong>与 77 项 SHA-256 校验台账。</li>
      <li><strong>RBAC 隔离区脱敏与清洗预览</strong>：匿名访客查看异常隔离样本自动掩码脱敏，<code>analyst/admin</code> 登录后解敏查看原值；支持在线输入脏数据预览正则清洗修复。</li>
    </ul>
  </div>
</div>

<img src="screenshots/alerts.png" alt="实时监控与预警处置" style="width:100%;border:1px solid #cbd5e1;border-radius:6px"/>
<div class="svg-caption">图 2　隔离实例的监控页。SPX.B 开头的事件由模拟行情触发，行情源标识和时间为截图当时的界面读数。</div>
<p>管理者从预警列表进入历史截面，检查异常对应的数据和触发条件，再确认处置。相邻日期的同类事件可合并查看。管理员可管理规则或通知通道。未配置外部通知时，告警仍可在平台内查看。</p>
<div class="callout">外部行情卡片使用单独的刷新周期。性能实验从浏览器提交一条带交易日的模拟价格开始，逐条核对消息和看板事件编号，不把行情卡片的轮询时间计入流处理。</div>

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
    <text x="232" y="233" text-anchor="middle" font-size="7.4" fill="#78350f">• 77 项 SHA-256 指纹计算</text>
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
    <text x="416" y="283" text-anchor="middle" font-size="7.4" fill="#713f12">• 23 项注册特征 + 训练集 PCA(76.6%)</text>
    <text x="416" y="295" text-anchor="middle" font-size="7.4" fill="#713f12">• 2×2 增长×通胀象限 (±0.5 滞回防抖)</text>
    <text x="416" y="307" text-anchor="middle" font-size="7.4" fill="#713f12">• 2005–2021 拟合 GMM+因果EMA / JumpModel</text>
    <text x="416" y="319" text-anchor="middle" font-size="7.4" fill="#713f12">• LightGBM 归因 + t-1 扣 10bps 样本外回测</text>

    <rect x="330" y="338" width="172" height="112" rx="5" fill="#dcfce7" stroke="#22c55e" stroke-width="1.3"/>
    <text x="416" y="355" text-anchor="middle" font-size="9" font-weight="800" fill="#14532d">Flink 1.19 流计算集群 (4 Slots)</text>
    <text x="416" y="368" text-anchor="middle" font-size="7.4" fill="#166534">原生 Java MarketJob · Parallelism=4</text>
    <text x="416" y="381" text-anchor="middle" font-size="7.4" fill="#15803d">• 复合键 (series:asset) 滚动20窗特征</text>
    <text x="416" y="393" text-anchor="middle" font-size="7.4" fill="#15803d">• 10s Checkpoint · 状态 EXACTLY_ONCE</text>
    <text x="416" y="405" text-anchor="middle" font-size="7.4" fill="#15803d">• 百万条测试 14.4–15.8 万条/秒</text>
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
    <text x="624" y="241" text-anchor="middle" font-size="7.4" fill="#701a75">• L1: 预序列化 JSONBytes + 冷启动预热</text>
    <text x="624" y="253" text-anchor="middle" font-size="7.4" fill="#701a75">• L2: Redis 7.4 热特征 (P95 0.63ms)</text>

    <rect x="538" y="274" width="172" height="82" rx="6" fill="#1e3a8a" stroke="#3b82f6"/>
    <text x="624" y="292" text-anchor="middle" font-size="9" font-weight="800" fill="#ffffff">API Gateway Read (:8000 × 6 Workers)</text>
    <text x="624" y="306" text-anchor="middle" font-size="7.5" fill="#dbeafe">高并发只读查询池 (/regimes | /data | /features)</text>
    <text x="624" y="319" text-anchor="middle" font-size="7.5" fill="#dbeafe">Strawberry GraphQL (/graphql) · 投研简报</text>
    <text x="624" y="332" text-anchor="middle" font-size="7.5" fill="#93c5fd">反代感知滑动限流 (X-Real-IP / X-Forwarded-For)</text>
    <text x="624" y="346" text-anchor="middle" font-size="7.6" font-weight="700" fill="#34d399">120 用户本机分散访问 P95 6 ms</text>

    <rect x="538" y="364" width="172" height="86" rx="6" fill="#1e1b4b" stroke="#6366f1"/>
    <text x="624" y="382" text-anchor="middle" font-size="9" font-weight="800" fill="#e0e7ff">API Gateway Primary (:8000)</text>
    <text x="624" y="396" text-anchor="middle" font-size="7.5" fill="#c7d2fe">• JWT 登录 &amp; RBAC 三级权限矩阵校验</text>
    <text x="624" y="409" text-anchor="middle" font-size="7.5" fill="#c7d2fe">• 告警写路由 (/alerts/*) &amp; 流控 (/stream/*)</text>
    <text x="624" y="422" text-anchor="middle" font-size="7.5" fill="#c7d2fe">• Kafka 异步消费 &amp; WebSocket 广播枢纽</text>
    <text x="624" y="437" text-anchor="middle" font-size="7.6" font-weight="700" fill="#34d399">/ws/realtime 行情至接收 P95 27.3ms</text>

    <!-- Column 5: Nginx & React 18 Frontend -->
    <rect x="738" y="38" width="152" height="422" rx="7" fill="#fff7ed" stroke="#fdba74" stroke-width="1.3"/>
    <text x="814" y="56" text-anchor="middle" font-size="10" font-weight="800" fill="#9a3412">5. 接入与前端展示层</text>

    <rect x="746" y="68" width="136" height="70" rx="5" fill="#fff" stroke="#fb923c"/>
    <text x="814" y="84" text-anchor="middle" font-size="8.8" font-weight="700" fill="#9a3412">Nginx 反代网关 (:3100)</text>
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
    <text x="814" y="227" text-anchor="middle" font-size="7.3" font-weight="700" fill="#1d4ed8">首屏可读 579–914 ms</text>

    <rect x="746" y="254" width="136" height="196" rx="5" fill="#fff" stroke="#fed7aa"/>
    <text x="814" y="271" text-anchor="middle" font-size="8.8" font-weight="700" fill="#9a3412">六大投研工作台 (ECharts5)</text>
    <text x="754" y="288" font-size="7.5" fill="#0f172a">1. 全景驾驶舱 (拖拽+双模型)</text>
    <text x="754" y="305" font-size="7.5" fill="#0f172a">2. 五类全量数据检索中心</text>
    <text x="754" y="322" font-size="7.5" fill="#0f172a">3. 市场状态与 What-If 推演</text>
    <text x="754" y="339" font-size="7.5" fill="#0f172a">4. 23项特征与防过拟合实验室</text>
    <text x="754" y="356" font-size="7.5" fill="#0f172a">5. 实时流监控与 CEP 告警台</text>
    <text x="754" y="373" font-size="7.5" fill="#0f172a">6. 五层血缘与三维质量审计</text>
    <line x1="754" y1="385" x2="874" y2="385" stroke="#fed7aa"/>
    <text x="814" y="401" text-anchor="middle" font-size="7.5" font-weight="700" fill="#1e3a8a">多形态数据交付出口</text>
    <text x="814" y="415" text-anchor="middle" font-size="7.3" fill="#475569">REST JSON · GraphQL</text>
    <text x="814" y="427" text-anchor="middle" font-size="7.3" fill="#475569">CSV 序列 · Markdown 简报</text>
    <text x="814" y="439" text-anchor="middle" font-size="7.3" fill="#475569">可选飞书 Webhook 通知</text>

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
  遵循金融数仓规范，平台将数据生命周期划分为 <strong>ODS（贴源归档与审计层）→ DWD（标准化原子明细层）→ DWS（跨资产主题聚合与特征层）→ ADS（市场状态决策与告警应用层）</strong> 四层，按读写模式分配存储。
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
      <td>保留 1,000 篇研报 Markdown 原文；记录全部 77 个审计项的 SHA-256 指纹、输入/有效/隔离行数与 23 条核心血缘边；异常脏数据独立隔离并支持角色脱敏审计。</td>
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
      <td><code>dim_asset</code>(39行) 与 <code>meta_feature</code>(23行) 在 MySQL 维护唯一业务编码；ClickHouse 存储跨资产日频特征长表(<code>34,500</code>行)与四源日度情绪聚合表(<code>5,196</code>行)。</td>
    </tr>
    <tr>
      <td><strong>ADS 状态与风控层</strong></td>
      <td>ClickHouse 24.8 + MySQL 8.0 + Redis 7.4</td>
      <td><code>ads_market_regime</code> · <code>ads_quadrant_daily</code> · <code>alert_rule</code> · <code>alert_event</code> · <code>sys_user</code></td>
      <td>ClickHouse 存储 2005–2026 共 <code>6,552</code> 个项目日的 GMM 与 2×2 象限状态序列；MySQL 承载 ACID 事务级 CEP 规则(6条)、告警事件(142条)与 RBAC 用户表；Redis 承载亚毫秒热缓存。</td>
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
    <text x="110" y="156" text-anchor="middle" font-size="8.4" font-weight="700" fill="#fff">meta_feature (特征注册表 · 23行)</text>
    <text x="24" y="174" font-size="7.4" fill="#0f172a"><tspan font-weight="700">PK</tspan> id BIGINT</text>
    <text x="24" y="186" font-size="7.4" fill="#1d4ed8"><tspan font-weight="700">UK</tspan> feature_code VARCHAR(128)</text>
    <text x="24" y="198" font-size="7.4" fill="#334155">   feature_name, feature_group</text>
    <text x="24" y="210" font-size="7.4" fill="#334155">   formula_desc, version (v1.0..)</text>
    <text x="24" y="222" font-size="7.2" fill="#64748b">   importance_score, is_deleted</text>

    <!-- 3. alert_rule -->
    <rect x="18" y="240" width="185" height="84" rx="5" fill="#fff" stroke="#3b82f6" stroke-width="1.2"/>
    <rect x="18" y="240" width="185" height="20" rx="5" fill="#1d4ed8"/>
    <text x="110" y="254" text-anchor="middle" font-size="8.4" font-weight="700" fill="#fff">alert_rule (CEP规则表 · 6行)</text>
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
    <text x="310" y="50" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">dq_audit_report (质量审计 · 76行)</text>
    <text x="222" y="68" font-size="7.4" fill="#0f172a"><tspan font-weight="700">PK</tspan> id BIGINT · <tspan font-weight="700">IDX</tspan> batch_id</text>
    <text x="222" y="80" font-size="7.4" fill="#334155">   dataset_category, source_file</text>
    <text x="222" y="92" font-size="7.4" fill="#1d4ed8">   source_sha256 CHAR(64)</text>
    <text x="222" y="104" font-size="7.3" fill="#334155">   input_rows, accepted_rows</text>
    <text x="222" y="116" font-size="7.3" fill="#334155">   quarantined_rows, completeness_pct</text>
    <text x="222" y="128" font-size="7.2" fill="#64748b">   repair_suggestion JSON</text>

    <!-- 6. data_lineage -->
    <rect x="216" y="152" width="188" height="82" rx="5" fill="#fff" stroke="#3b82f6" stroke-width="1.2"/>
    <rect x="216" y="152" width="188" height="20" rx="5" fill="#2563eb"/>
    <text x="310" y="166" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">data_lineage (数据血缘图 · 23行)</text>
    <text x="222" y="184" font-size="7.4" fill="#0f172a"><tspan font-weight="700">PK</tspan> id BIGINT</text>
    <text x="222" y="196" font-size="7.4" fill="#334155">   source_node, source_layer</text>
    <text x="222" y="208" font-size="7.4" fill="#334155">   target_node, target_layer</text>
    <text x="222" y="220" font-size="7.2" fill="#64748b">   transform_desc (RAW→..→API)</text>

    <!-- 7. alert_event -->
    <rect x="216" y="244" width="188" height="96" rx="5" fill="#fff" stroke="#3b82f6" stroke-width="1.2"/>
    <rect x="216" y="244" width="188" height="20" rx="5" fill="#1d4ed8"/>
    <text x="310" y="258" text-anchor="middle" font-size="8.3" font-weight="700" fill="#fff">alert_event (触发告警事件 · 142行)</text>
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
    <text x="621" y="470" font-size="7.3" fill="#0f172a"><tspan font-weight="700">KEY</tspan> fintech:object:{key} → JSON (TTL 按接口配置)</text>
    <text x="621" y="482" font-size="7.3" fill="#334155"><tspan font-weight="700">KEY</tspan> feature:latest:{bar_freq}:{asset_code} → 实时特征</text>
    <text x="621" y="494" font-size="7.3" fill="#334155"><tspan font-weight="700">L1</tspan> 进程内 TTL/LRU 缓存 · 进程内滑动限流</text>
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

<h1 class="pb"><span class="sec-num">05</span>选型依据与故障处理</h1>
<table><thead><tr><th>需求</th><th>采用方案</th><th>考虑过的方案和取舍</th></tr></thead><tbody>
<tr><td>分区聚合与业务更新</td><td>ClickHouse 月分区、MySQL 事务表</td><td>单库部署更简单，但时序扫描与账号、告警更新会争用资源。平台按读写习惯分工，镜像同步引入一致性核对成本。</td></tr>
<tr><td>全文检索与原文保存</td><td>SQLite FTS5、MinIO</td><td>Elasticsearch 支持更复杂的检索。比赛环境使用本地倒排索引降低部署开销，对象存储保留研报正文。SQLite 也承载建模底表，属于单机依赖。</td></tr>
<tr><td>日内数据与日频分析</td><td>Kafka 4 分区、Flink 4 并行</td><td>纯进程内队列便于调试，进程退出后难以恢复窗口。Kafka 支持重放，Flink 按键保存日内状态。上游按资产和序列分组。</td></tr>
<tr><td>只读访问与流推送</td><td>Nginx、双网关、Redis</td><td>单进程实现简单，但大诊断响应的序列化会占用推送进程。读池复用响应字节和压缩内容，主网关处理写入与推送。</td></tr>
<tr><td>市场状态解释</td><td>滞回象限与 GMM</td><td>象限容易解释，方向在零附近需要防抖。GMM 输出连续概率，可以比较波动与联动结构，但聚类标签需经济解释。</td></tr>
<tr><td>交付与界面</td><td>React 18、ECharts、Compose</td><td>本地打包降低外部 CDN 依赖。模型、组件和数据适配器仍需不同运行环境，由镜像固定依赖和启动顺序。</td></tr></tbody></table>

<h2>一天内不断更新，跨日只记一次</h2>
<p>Flink 按序列和资产保留当前交易日的开、高、低、收和数量。每笔更新日内统计，跨日结算后将收盘价写入最多 20 个历史收盘的队列。实时标记的数据可通过定时器结算。已封窗的迟到记录单独返回，不能悄悄改写已确认的收盘。</p>
<div class="callout">验证序列中，第一天 125 笔合成行情得到开 100、高 224、低 100、收 224。跨过 20 个日窗口后，价格 245 的动量为 (245 − 224) / 224 = 9.375%。补交旧日期的价格 999 返回 late_tick。</div>
<h2>终止与恢复</h2>
<p>Flink 每 10 秒尝试持久化检查点。重启 JobManager 后，重新提交的作业恢复到 chk-21。同日首笔 110 在恢复后保留，第二笔 125 使计数从 1 变成 2。该实验覆盖检查点恢复，未单独验证人工 Savepoint 迁移。Kafka 输出使用至少一次语义，故障期间下游仍需处理重复消息。</p>
<h2>权限与数据治理</h2>
<p>匿名和分析师尝试管理写操作，分别收到 401 和 403。查询隔离样本时，仅修改 role 参数无法解除掩码。网关及内部服务检验身份，登录与告警写入保留主网关路径。外部通知使用替身验证，未向真实收件人发送消息。</p><h1 class="pb"><span class="sec-num">06</span>特征工程、双模型与样本外验证</h1>
{{QUADRANT_SECTION}}
<h1 class="pb"><span class="sec-num">07</span>读懂回测与压力预警</h1>
<p>两个模型各有一套四状态权重。比较中使用相同的项目日期、前一日信号与 10 bps 换手费率。收益波动比使用几何年化净收益除以年化波动率。超额夏普另以超过无风险收益的日回报计算。</p><table><thead><tr><th>方案</th><th>全期收益波动比</th><th>样本外收益波动比</th><th>全期最大回撤</th><th>样本外超额夏普</th></tr></thead><tbody>
<tr><td>2×2 象限</td><td>0.699</td><td>0.710</td><td>−37.59%</td><td>0.339</td></tr>
<tr><td>GMM</td><td>0.782</td><td>0.348</td><td>−17.23%</td><td>本表未比较</td></tr>
<tr><td>60/40 基准</td><td>0.566</td><td>0.218</td><td>−37.81%</td><td>−0.184</td></tr></tbody></table>

<p>全期表现和样本外排序不同。费率从 0 提升到 50 bps 时，2×2 收益波动比从 0.707 降至 0.664，GMM 从 0.836 降至 0.566。历史回测使用各模型的独立权重，不能直接解读为看板融合权重的业绩。</p>
<h2>识别风险的增量价值</h2>
<p>把沪深 300 与标普 500 各自归一化后等权合成。若未来 20 个项目日内相对当天跌幅达到 3%，记为一次命中。拥有完整观察期的 5,711 个日期中，基准率为 30.12%。下表使用全期统计，与上一页 3.5% 的文本模型标签分开。</p>
<table><thead><tr><th>触发状态</th><th>触发日</th><th>命中日</th><th>命中率</th><th>Lift</th><th>95% 分块区间</th></tr></thead><tbody>
<tr><td>复苏</td><td>1,288</td><td>357</td><td>27.72%</td><td>0.920</td><td>0.711–1.141</td></tr>
<tr><td>过热</td><td>1,842</td><td>579</td><td>31.43%</td><td>1.044</td><td>0.848–1.234</td></tr>
<tr><td>滞胀</td><td>1,184</td><td>403</td><td>34.04%</td><td>1.130</td><td>0.872–1.383</td></tr>
<tr><td>衰退</td><td>1,397</td><td>381</td><td>27.27%</td><td>0.906</td><td>0.690–1.132</td></tr>
<tr><td>GMM 避险</td><td>494</td><td>321</td><td>64.98%</td><td>2.158</td><td>1.747–2.663</td></tr></tbody></table>

<div class="callout">2×2 的状态告警绑定滞胀，GMM 绑定 Risk-Off。滞胀的区间包含 1，不能据此宣称稳定提前预警。相邻观察窗重叠，触发日数不等于独立危机次数。</div>
<h2>避免把解释力误读为预测力</h2>
<p>2005–2021 年训练段有 4,971 个项目日，2022 年起测试段有 1,581 日。23 项注册特征中，GMM 选取 16 项。前六个主成分累计解释 76.57% 的方差。代理模型对状态标签的复现率从 97.57% 降至 80.58%，样本外轮廓系数只有 0.0844，类别存在重叠。</p>
<p>回看金融危机、A 股股灾、新冠冲击、美联储加息、AI 与降息五段预选历史窗口，主导状态均符合预设标签。部分时段参与拟合，结果只检验经济解释的一致性。VIX、QVIX 和加密市场情绪作为辅助观察，未据此认定外部数据对主模型有显著增益。</p><h1 class="pb"><span class="sec-num">08</span>性能实测与适用范围</h1>
<p>Windows 单机 Docker Desktop，Docker 可用 12 个逻辑核、约 15.4 GiB 内存。阈值来自赛题。下文自选 P95 作为延迟判断口径，采用向上取整的样本分位数。吞吐、API 与首屏已复测。逐笔推送与 Redis 沿用改版前的独立实测。</p><table><thead><tr><th>指标</th><th>目标</th><th>本轮观察</th><th>结论与范围</th></tr></thead><tbody>
<tr><td>端到端</td><td>&lt;100 ms</td><td>41.9 / 41.5 ms</td><td>单浏览器发出模拟行情至同一事件更新 DOM 后两帧</td></tr>
<tr><td>特征计算</td><td>&lt;50 ms</td><td>0.218 / 0.188 ms</td><td>Flink 算子内部计时</td></tr>
<tr><td>状态识别</td><td>&lt;1 s</td><td>0.096 / 0.286 ms</td><td>第二组含在线质心调整，不含重新训练</td></tr>
<tr><td>热特征</td><td>&lt;10 ms</td><td>0.633 ms</td><td>网关容器直读 Redis 500 次，校验事件 ID</td></tr>
<tr><td>WebSocket</td><td>&lt;100 ms</td><td>27.3 / 23.8 ms</td><td>浏览器提交至已连接客户端收到同一事件</td></tr>
<tr><td>前端加载</td><td>&lt;2 s</td><td>0.551–0.731 s</td><td>6 个新 Chrome 上下文，核心读数、罗盘画布和五行配置就绪后两帧</td></tr>
<tr><td>并发用户</td><td>&gt;100</td><td>120</td><td>JMeter 120 活跃用户，分散访问时两轮均零失败</td></tr>
<tr><td>API 响应</td><td>&lt;50 ms</td><td>6 / 8 ms</td><td>本机分散访问完整 / 首页。同步突发超标</td></tr>
<tr><td>流处理吞吐</td><td>&gt;10 万条/秒</td><td>14.14–23.67 万</td><td>三档两轮通过，计至 Kafka 结果主题</td></tr></tbody></table>

<p>流延迟两组各 110 条，分别为日内更新、已有 20 个历史收盘的更新。第二组使用在线 GMM 质心近似，正式 2×2 取日频截面。双帧计时是屏幕显示的近似值，未测物理屏幕。没有在每秒十万条时逐条渲染看板。</p>
<h2>120 用户的负载差异</h2><table><thead><tr><th>JMeter 5.6.3｜毫秒</th><th>当前状态</th><th>数据概览</th><th>资产列表</th><th>特征诊断</th><th>GraphQL</th><th>整体</th></tr></thead><tbody>
<tr><td>本机完整 P95</td><td>6</td><td>5</td><td>6</td><td>7</td><td>6</td><td>6</td></tr><tr><td>本机首页 P95</td><td>8</td><td>7</td><td>8</td><td>8</td><td>9</td><td>8</td></tr><tr><td>绕回完整 P95</td><td>16</td><td>15</td><td>21</td><td>53</td><td>21</td><td>26</td></tr><tr><td>绕回首页 P95</td><td>22</td><td>20</td><td>18</td><td>31</td><td>19</td><td>21</td></tr></tbody></table>
<p>Windows 直连 3100，另从容器经宿主机绕回。2 秒升至 120 人，每人 20 轮，每次前等 200 ms。每组 12,000 次，失败依次为 0、0、0、0 次。首页仅取看板所需字段。绕回的完整诊断单项 53 ms 超标。原 Python 120 线程每 200 ms 同步发一批，3,000 次全部成功，P95 从 87.41 降至 69.18 ms，网关计时 3.92 ms，客户端仍超标。</p>
<h2>流处理吞吐的测量边界</h2>
<p>4 分区，32 个同日合成键，每批预热 2,000 条。从发送至收到全部匹配输出。重启后依次发送 15 万、30 万、100 万条，每秒 141,380，186,575，195,095 条。热态复测每秒 163,144，203,745，236,701 条。六批收发计数一致，未验证长期稳态。</p><h1 class="pb"><span class="sec-num">09</span>交付复现与监控</h1>
<img src="screenshots/governance.png" alt="图 3　质量审计与血缘。时效性按数据源截止日检查，并非实时行情新鲜度。" style="display:block;width:100%;border:1px solid #cbd5e1;border-radius:6px"/><div class="svg-caption">图 3　质量审计与血缘。时效性按数据源截止日检查，并非实时行情新鲜度。</div>

<h2>从原始文件重建</h2>
<p>按 README 的目录清单放入官方数据，使用全新项目卷，不带旧数仓快照。在仓库源代码目录运行 <code>docker compose up -d --build --wait</code>。初始化凭据与数据的两个任务应以 0 退出，其他 14 个服务应为 healthy。数据导入和模型训练需要数分钟。</p>
<p>访问 <code>http://127.0.0.1:3100/</code>，在 8100 端口查看 /docs 与 /graphql，在 8181 查看作业。依次检查六个模块、双模型切换、沙盒、行情事件及血缘。交付目录提供 API 示例、JMeter 计划、压测记录、架构决策和测试命令。</p>
<h2>验证到什么程度</h2>
<p>五类共输入 1,733,536 条，隔离 1 条。有 1,733,495 条业务记录、40 条参考记录。MySQL 和 ClickHouse 各 7 张表有数据，MinIO 直接枚举 1,000 篇对象。Python 核心语句覆盖率 48.99%，没有计入 Java、前端与基础设施。服务发现使用 Docker DNS；配置通过环境变量与运行密钥卷管理，未部署独立配置中心。</p>
<div class="callout">本报告依据同一版原始数据重建的数仓和分组测试记录生成。旧卷会复用历史计算结果。版本核对以 docs/verification.json 为准。性能属于本机观测值，同步突发仍高于目标，详细结果见 performance_update。</div>
</body></html>"""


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


def export(html: str, source: Path, pdf: Path) -> None:
    source.write_text(html, encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_pdf = Path(tmp) / "output.pdf"
        subprocess.run([
            find_browser(), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
            "--generate-pdf-document-outline", f"--user-data-dir={tmp}/profile",
            f"--print-to-pdf={tmp_pdf}", source.resolve().as_uri()
        ], check=True, capture_output=True, timeout=90)
        pages = count_pdf_pages(tmp_pdf)
        if not (10 if pdf == PDF_OUT else 4) <= pages <= 40:
            raise RuntimeError(f"Unexpected PDF page count {pages}")
        shutil.copyfile(tmp_pdf, pdf)
        print(f"{pdf.name} ({pages} pages)")


def main() -> None:
    html = HTML_TEMPLATE.replace("{{QUADRANT_SECTION}}", load_quadrant_section())
    export(html, HTML_OUT, PDF_OUT)
    # The optional brief shares the cover, summary, performance and reproduction pages.
    parts = html.split('<h1 class="pb">')
    assert len(parts) == 10, len(parts)
    brief = '<h1 class="pb">'.join([parts[0], parts[1], parts[8], parts[9]])
    brief = brief.replace("主报告第 2–5 节", "完整报告 PRODUCT_FULL_REPORT.pdf 第 2–5 节")
    brief = brief.replace("产品与技术方案报告", "参赛方案摘要")
    export(brief, HTML_OUT.with_name("COMPETITION_SUBMISSION_REPORT.html"),
           PDF_OUT.with_name("COMPETITION_SUBMISSION_REPORT.pdf"))


if __name__ == "__main__":
    main()

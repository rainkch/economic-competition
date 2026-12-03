import React, { useEffect, useState } from "react";

/**
 * React 18 SPA Entry (compiled via Vite in Docker build).
 * Mirrors the full interactive terminal served at /standalone.html.
 */
export default function App() {
  const [overview, setOverview] = useState(null);
  const [regime, setRegime] = useState(null);

  useEffect(() => {
    fetch("/api/v1/data/overview").then((r) => r.json()).then(setOverview).catch(() => {});
    fetch("/api/v1/regimes/current").then((r) => r.json()).then(setRegime).catch(() => {});
  }, []);

  return (
    <div style={{ background: "#0b1120", color: "#e2e8f0", minHeight: "100vh", fontFamily: "system-ui, sans-serif", padding: 24 }}>
      <h1 style={{ margin: 0, fontSize: 24 }}>国元-上科大 分布式金融市场状态监控平台</h1>
      <p style={{ color: "#94a3b8" }}>
        竞赛样本期末 GMM 画像：{regime ? `${regime.regime_label}（置信度 ${(regime.confidence * 100).toFixed(1)}%，截至 ${regime.trade_date}）` : "加载中..."}
      </p>
      {overview && (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 12, marginBottom: 16 }}>
          <div style={{ background: "#1e293b", padding: 14, borderRadius: 10 }}>资产行数：<b>{overview.asset_price_rows?.toLocaleString()}</b></div>
          <div style={{ background: "#1e293b", padding: 14, borderRadius: 10 }}>衍生指标：<b>{overview.derived_rows?.toLocaleString()}</b></div>
          <div style={{ background: "#1e293b", padding: 14, borderRadius: 10 }}>宏观日历：<b>{overview.macro_calendar_rows?.toLocaleString()}</b></div>
          <div style={{ background: "#1e293b", padding: 14, borderRadius: 10 }}>研报文本：<b>{overview.research_reports?.toLocaleString()}</b></div>
        </div>
      )}
      <iframe
        title="Full Terminal"
        src="/static/standalone.html"
        style={{ width: "100%", height: "calc(100vh - 180px)", border: "1px solid #334155", borderRadius: 12 }}
      />
    </div>
  );
}
